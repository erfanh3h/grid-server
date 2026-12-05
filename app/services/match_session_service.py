"""Authoritative in-memory match session orchestrator bridging Planning -> Combat -> Results."""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from app.bots import AIManager, BotDifficulty
from app.domain import (
    MAX_ROUNDS,
    WINS_TO_WIN_MATCH,
    HexBoard,
    HexCoordinate,
    Match,
    MatchMode,
    MatchStatus,
    ObjectiveId,
    Player,
    PlayerSide,
    Round,
    RoundPhase,
    TacticalCommandType,
    UnitSpecialization,
    UnitType,
)
from app.services.formation_validator import PlanningSessionState, PlanningValidationError
from app.services.planning_phase_service import PlanningPhaseService
from app.simulation import (
    BattleManager,
    BattleResult,
    CombatConfig,
    CombatState,
    CombatUnit,
)

if TYPE_CHECKING:
    from app.progression.service import ProgressionService

logger = logging.getLogger(__name__)


class MatchSessionError(ValueError):
    """Structured error raised by MatchSessionManager."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass
class ActiveMatchSession:
    """In-memory runtime state for a multi-round Gridfront match."""

    match: Match
    planning_session: PlanningSessionState
    planning_seconds: int = 20
    planning_remaining_ms: int = 20_000
    auto_opponent: bool = True
    bot_difficulty: BotDifficulty = BotDifficulty.NORMAL
    battle_id: str | None = None
    last_round_result: dict[str, Any] | None = None
    sequence: int = 1
    event_log: list[dict[str, Any]] = field(default_factory=list)
    seen_request_ids: set[str] = field(default_factory=set)
    created_timestamp: float = field(default_factory=time.time)
    subscribers: dict[str, set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]]] = (
        field(default_factory=lambda: {"A": set(), "B": set()})
    )
    planning_task: asyncio.Task[None] | None = None
    battle_watch_task: asyncio.Task[None] | None = None


class MatchSessionManager:
    """Coordinates authoritative planning, combat, and round progression over REST + WS."""

    def __init__(
        self,
        battle_manager: BattleManager,
        planning_service: PlanningPhaseService | None = None,
        ai_manager: AIManager | None = None,
        progression_service: "ProgressionService | None" = None,
    ) -> None:
        self._battle_manager = battle_manager
        self._planning = planning_service or PlanningPhaseService()
        self.ai_manager = ai_manager or AIManager()
        self._progression = progression_service
        self._sessions: dict[str, ActiveMatchSession] = {}
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    def set_progression_service(self, progression_service: "ProgressionService | None") -> None:
        self._progression = progression_service

    def create_match(
        self,
        *,
        player_a_id: str = "player_a",
        player_b_id: str = "bot_practice",
        match_seed: str | None = None,
        planning_seconds: int = 20,
        auto_opponent: bool = True,
        bot_difficulty: BotDifficulty | str = BotDifficulty.NORMAL,
        auto_timers: bool = True,
        player_a_deck: list[str] | None = None,
    ) -> ActiveMatchSession:
        """Create and initialize a new 1v1 match in Round 1 PLANNING."""
        resolved_diff = (
            bot_difficulty
            if isinstance(bot_difficulty, BotDifficulty)
            else BotDifficulty.from_str(bot_difficulty)
        )
        player_decks: dict[PlayerSide, tuple[UnitType, ...]] = {}
        if player_a_deck is not None:
            parsed: list[UnitType] = []
            seen: set[UnitType] = set()
            for raw_ut in player_a_deck:
                ut = UnitType(str(raw_ut).strip().upper())
                if ut in seen:
                    raise MatchSessionError(
                        "INVALID_HERO_DECK",
                        f"Duplicate hero '{ut.value}' in deck.",
                        400,
                    )
                seen.add(ut)
                parsed.append(ut)
            if len(parsed) != 5:
                raise MatchSessionError(
                    "INVALID_HERO_DECK",
                    "Battle deck must contain exactly 5 distinct heroes.",
                    400,
                )
            player_decks[PlayerSide.A] = tuple(parsed)
        if auto_opponent:
            player_decks[PlayerSide.B] = self.ai_manager.default_bot_deck(resolved_diff)

        match_id = f"m_{uuid4().hex[:12]}"
        seed = match_seed or f"seed_{uuid4().hex[:12]}"
        pa = Player(public_id=player_a_id, display_name="Commander", mmr=1000)
        pb = Player(
            public_id=player_b_id,
            display_name=f"Bot ({resolved_diff.value})" if auto_opponent else "Opponent",
            mmr=1000,
            is_bot=auto_opponent,
        )
        match = Match.create(match_id=match_id, mode=MatchMode.PRACTICE, player_a=pa, player_b=pb)
        planning_session = self._planning.start_planning(
            match, match_seed=seed, player_decks=player_decks
        )

        session = ActiveMatchSession(
            match=match,
            planning_session=planning_session,
            planning_seconds=planning_seconds,
            planning_remaining_ms=planning_seconds * 1000,
            auto_opponent=auto_opponent,
            bot_difficulty=resolved_diff,
        )
        self._sessions[match_id] = session
        self._append_and_broadcast(
            session,
            "PHASE_CHANGED",
            {
                "phase": RoundPhase.PLANNING.value,
                "round_id": 1,
                "duration_ms": planning_seconds * 1000,
            },
        )
        if auto_timers:
            self._start_planning_timer(session)
        return session

    def get_session(self, match_id: str) -> ActiveMatchSession:
        if match_id not in self._sessions:
            raise MatchSessionError("MATCH_NOT_FOUND", f"Match '{match_id}' not found.", 404)
        return self._sessions[match_id]

    def require_participant(
        self, match_id: str, player_id: str
    ) -> tuple[ActiveMatchSession, PlayerSide]:
        session = self.get_session(match_id)
        try:
            ps = session.match.get_player_state(player_id)
        except PermissionError as exc:
            raise MatchSessionError("FORBIDDEN_PARTICIPANT", str(exc), 403) from exc
        return session, ps.side

    def _next_seq(self, session: ActiveMatchSession) -> int:
        seq = session.sequence
        session.sequence += 1
        return seq

    def _emit_to_side(
        self,
        session: ActiveMatchSession,
        side: PlayerSide,
        msg_type: str,
        payload: dict[str, Any],
        request_id: str | None = None,
    ) -> dict[str, Any]:
        seq = self._next_seq(session)
        msg = {
            "protocol_version": "1.0",
            "type": msg_type,
            "request_id": request_id,
            "match_id": session.match.state.match_id,
            "round_id": session.match.current_round.round_number,
            "sequence": seq,
            "payload": payload,
            "_target_side": side.value,
        }
        session.event_log.append(msg)
        self._deliver(session, side.value, msg)
        return msg

    def _append_and_broadcast(
        self,
        session: ActiveMatchSession,
        msg_type: str,
        payload: dict[str, Any],
        request_id: str | None = None,
    ) -> dict[str, Any]:
        seq = self._next_seq(session)
        msg = {
            "protocol_version": "1.0",
            "type": msg_type,
            "request_id": request_id,
            "match_id": session.match.state.match_id,
            "round_id": session.match.current_round.round_number,
            "sequence": seq,
            "payload": payload,
        }
        session.event_log.append(msg)
        self._deliver(session, "A", msg)
        self._deliver(session, "B", msg)
        return msg

    @staticmethod
    def _deliver(session: ActiveMatchSession, side_key: str, msg: dict[str, Any]) -> None:
        clean_msg = {k: v for k, v in msg.items() if k != "_target_side"}
        for loop, queue in list(session.subscribers[side_key]):
            if loop.is_running():
                loop.call_soon_threadsafe(queue.put_nowait, clean_msg)
            else:
                queue.put_nowait(clean_msg)

    def build_snapshot(
        self,
        match_id: str,
        player_id: str,
        after_sequence: int = 0,
    ) -> dict[str, Any]:
        """Build authoritative player-filtered snapshot + missed events for connect/reconnect."""
        session, side = self.require_participant(match_id, player_id)
        planning_view = self._planning.get_player_view(
            session.match, session.planning_session, player_id
        )
        battle_snapshot = None
        if session.battle_id is not None:
            battle_snapshot = self._battle_manager.get_snapshot(
                session.battle_id, player_id, after_sequence=0
            )

        missed = [
            {k: v for k, v in ev.items() if k != "_target_side"}
            for ev in session.event_log
            if ev["sequence"] > after_sequence
            and ev.get("_target_side") in (None, side.value)
        ]

        return {
            **planning_view,
            "planning_remaining_ms": session.planning_remaining_ms,
            "round_wins": {
                "A": session.match.state.players[PlayerSide.A].round_wins,
                "B": session.match.state.players[PlayerSide.B].round_wins,
            },
            "battle": battle_snapshot,
            "last_round_result": session.last_round_result,
            "latest_sequence": session.sequence - 1,
            "missed_events": missed,
        }

    def handle_connect(
        self,
        match_id: str,
        player_id: str,
    ) -> asyncio.Queue[dict[str, Any]]:
        session, side = self.require_participant(match_id, player_id)
        session.match.state.players[side].connected = True
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        loop = asyncio.get_running_loop()
        session.subscribers[side.value].add((loop, queue))
        return queue

    def handle_disconnect(
        self,
        match_id: str,
        player_id: str,
        queue: asyncio.Queue[dict[str, Any]],
    ) -> None:
        if match_id not in self._sessions:
            return
        session = self._sessions[match_id]
        try:
            ps = session.match.get_player_state(player_id)
            ps.connected = False
            session.subscribers[ps.side.value] = {
                sub for sub in session.subscribers[ps.side.value] if sub[1] is not queue
            }
        except PermissionError:
            pass

    def _auto_prepare_opponent(self, session: ActiveMatchSession) -> None:
        """Execute intelligent server-side bot preparation via AIManager."""
        if not session.auto_opponent:
            return
        opp_state = session.match.state.players[PlayerSide.B]
        if opp_state.locked:
            return
        self.ai_manager.run_bot_preparation(
            match=session.match,
            session=session.planning_session,
            planning_service=self._planning,
            bot_id=opp_state.player_id,
            bot_side=PlayerSide.B,
            difficulty=session.bot_difficulty,
        )

    def get_ai_debug_report(self, match_id: str) -> dict[str, Any] | None:
        """Return bot decision telemetry for development debugging."""
        self.get_session(match_id)
        return self.ai_manager.get_debug_report(match_id)

    def _start_planning_timer(self, session: ActiveMatchSession) -> None:
        if session.planning_task is not None and not session.planning_task.done():
            session.planning_task.cancel()

        async def _countdown() -> None:
            try:
                while session.planning_remaining_ms > 0:
                    if session.match.current_round.phase != RoundPhase.PLANNING:
                        return
                    await asyncio.sleep(0.5)
                    session.planning_remaining_ms = max(0, session.planning_remaining_ms - 500)
                if session.match.current_round.phase == RoundPhase.PLANNING:
                    if session.auto_opponent:
                        self._auto_prepare_opponent(session)
                    if session.match.current_round.phase == RoundPhase.PLANNING:
                        phase = self._planning.handle_planning_timeout(
                            session.match, session.planning_session
                        )
                        await self._on_planning_resolved(session, phase)
            except asyncio.CancelledError:
                return

        try:
            asyncio.get_running_loop()
            session.planning_task = asyncio.create_task(_countdown())
        except RuntimeError:
            # Running in synchronous unit test without active loop
            pass

    async def process_action(
        self,
        *,
        match_id: str,
        player_id: str,
        action_type: str,
        payload: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        """Validate and apply an authoritative planning or round-advance action."""
        session, side = self.require_participant(match_id, player_id)

        if not request_id:
            raise MatchSessionError("MISSING_REQUEST_ID", "request_id is required.")
        if request_id in session.seen_request_ids:
            raise MatchSessionError(
                "DUPLICATE_REQUEST", f"Duplicate request_id '{request_id}'.", 409
            )

        # Reject any fabricated client gameplay claims
        forbidden = {"damage", "hp", "current_hp", "winner", "winner_side", "victory"}
        if action_type in {"APPLY_DAMAGE", "DECLARE_VICTORY", "SET_HP"} or any(
            k in payload for k in forbidden
        ):
            raise MatchSessionError(
                "FORBIDDEN_CLIENT_AUTHORITY",
                "Clients cannot submit damage, health, or victory results.",
                403,
            )

        session.seen_request_ids.add(request_id)
        match = session.match
        ps_session = session.planning_session

        try:
            if action_type == "DEPLOY_UNIT":
                unit, _ = self._planning.deploy_unit(
                    match,
                    ps_session,
                    player_id,
                    int(payload["offer_choice_index"]),
                    HexCoordinate(int(payload["q"]), int(payload["r"])),
                )
                view = self._planning.get_player_view(match, ps_session, player_id)
                self._emit_to_side(
                    session,
                    side,
                    "DEPLOYMENT_ACK",
                    {
                        "action": "DEPLOY_UNIT",
                        "unit": unit.to_dict(),
                        "view": view,
                    },
                    request_id=request_id,
                )
                return {"ok": True, "view": view}

            if action_type == "REPOSITION_UNIT":
                unit = self._planning.reposition_unit(
                    match,
                    ps_session,
                    player_id,
                    str(payload["unit_id"]),
                    HexCoordinate(int(payload["q"]), int(payload["r"])),
                )
                view = self._planning.get_player_view(match, ps_session, player_id)
                self._emit_to_side(
                    session,
                    side,
                    "DEPLOYMENT_ACK",
                    {
                        "action": "REPOSITION_UNIT",
                        "unit": unit.to_dict(),
                        "view": view,
                    },
                    request_id=request_id,
                )
                return {"ok": True, "view": view}

            if action_type == "SWAP_UNITS":
                self._planning.swap_units(
                    match,
                    ps_session,
                    player_id,
                    str(payload["unit_a_id"]),
                    str(payload["unit_b_id"]),
                )
                view = self._planning.get_player_view(match, ps_session, player_id)
                self._emit_to_side(
                    session,
                    side,
                    "DEPLOYMENT_ACK",
                    {"action": "SWAP_UNITS", "view": view},
                    request_id=request_id,
                )
                return {"ok": True, "view": view}

            if action_type == "REROLL_DRAFT":
                self._planning.reroll_draft(match, ps_session, player_id)
                view = self._planning.get_player_view(match, ps_session, player_id)
                self._emit_to_side(
                    session,
                    side,
                    "DRAFT_OFFER",
                    {"view": view},
                    request_id=request_id,
                )
                return {"ok": True, "view": view}

            if action_type == "MERGE_UNITS":
                spec_raw = str(payload.get("specialization", "NONE"))
                merged = self._planning.merge_units(
                    match,
                    ps_session,
                    player_id,
                    str(payload["unit_a_id"]),
                    str(payload["unit_b_id"]),
                    UnitSpecialization(spec_raw),
                    HexCoordinate(int(payload["target_q"]), int(payload["target_r"])),
                )
                view = self._planning.get_player_view(match, ps_session, player_id)
                self._emit_to_side(
                    session,
                    side,
                    "DEPLOYMENT_ACK",
                    {
                        "action": "MERGE_UNITS",
                        "merged_unit": merged.to_dict(),
                        "view": view,
                    },
                    request_id=request_id,
                )
                return {"ok": True, "view": view}

            if action_type == "SELECT_COMMAND":
                target_raw = payload.get("target_objective")
                target = ObjectiveId(str(target_raw)) if target_raw else None
                self._planning.select_command(
                    match,
                    ps_session,
                    player_id,
                    TacticalCommandType(str(payload["command_type"])),
                    target,
                )
                view = self._planning.get_player_view(match, ps_session, player_id)
                self._emit_to_side(
                    session,
                    side,
                    "COMMAND_ACK",
                    {"action": "SELECT_COMMAND", "view": view},
                    request_id=request_id,
                )
                return {"ok": True, "view": view}

            if action_type == "LOCK_DEPLOYMENT":
                phase = self._planning.lock_formation(match, ps_session, player_id)
                self._append_and_broadcast(
                    session,
                    "PLAYER_READY",
                    {"player_slot": side.value, "locked": True},
                    request_id=request_id,
                )
                if session.auto_opponent and phase == RoundPhase.PLANNING:
                    self._auto_prepare_opponent(session)
                    phase = match.current_round.phase

                await self._on_planning_resolved(session, phase)
                view = self._planning.get_player_view(match, ps_session, player_id)
                return {"ok": True, "view": view}

            if action_type == "NEXT_ROUND":
                return await self._advance_next_round(session, player_id, request_id)

            raise MatchSessionError("UNKNOWN_ACTION", f"Unsupported action '{action_type}'.")
        except PlanningValidationError as exc:
            raise MatchSessionError(exc.code, exc.message, 400) from exc

    async def _on_planning_resolved(
        self,
        session: ActiveMatchSession,
        phase: RoundPhase,
    ) -> None:
        if phase == RoundPhase.PLANNING:
            return
        if session.planning_task is not None and not session.planning_task.done():
            session.planning_task.cancel()

        round_state = session.match.current_round
        if phase == RoundPhase.ROUND_END:
            # Early zero-unit forfeit or double-zero draw
            result_payload = {
                "round_id": round_state.round_number,
                "winner_slot": round_state.winner_side.value if round_state.winner_side else None,
                "reason": session.planning_session.round_resolution_reason or "ROUND_END",
                "scores": {"A": 0, "B": 0},
                "objectives_controlled": {"A": 0, "B": 0},
                "normalized_hp": {"A": 0, "B": 0},
                "round_wins": {
                    "A": session.match.state.players[PlayerSide.A].round_wins,
                    "B": session.match.state.players[PlayerSide.B].round_wins,
                },
            }
            session.last_round_result = result_payload
            self._append_and_broadcast(session, "ROUND_RESULT", result_payload)
            if session.match.state.status == MatchStatus.COMPLETED:
                self._broadcast_match_result(session, "FORFEIT_SERIES")
            return

        if phase == RoundPhase.REVEAL:
            units_a = [u.to_dict() for u in round_state.board.units_for_side(PlayerSide.A)]
            units_b = [u.to_dict() for u in round_state.board.units_for_side(PlayerSide.B)]
            cmd_a = session.match.state.players[PlayerSide.A].selected_command.value
            cmd_b = session.match.state.players[PlayerSide.B].selected_command.value
            self._append_and_broadcast(
                session,
                "FORMATION_REVEALED",
                {
                    "player_a_units": units_a,
                    "player_b_units": units_b,
                    "player_a_command": cmd_a,
                    "player_b_command": cmd_b,
                },
            )
            await self._start_battle_phase(session)

    async def _start_battle_phase(self, session: ActiveMatchSession) -> None:
        round_state = session.match.current_round
        round_state.phase = RoundPhase.BATTLE
        combat_units = [
            CombatUnit.from_domain_unit(u) for u in round_state.board.units.values()
        ]
        combat_board = HexBoard()
        battle_id = f"{session.match.state.match_id}_r{round_state.round_number}"
        managed = self._battle_manager.create_battle(
            player_a_id=session.match.state.players[PlayerSide.A].player_id,
            player_b_id=session.match.state.players[PlayerSide.B].player_id,
            units=combat_units,
            board=combat_board,
            config=CombatConfig(
                tick_ms=250,
                max_ticks=180,
                battle_seed=f"{session.planning_session.match_seed}_r{round_state.round_number}",
            ),
            battle_id=battle_id,
            round_number=round_state.round_number,
        )
        session.battle_id = managed.battle_id

        self._append_and_broadcast(
            session,
            "PHASE_CHANGED",
            {
                "phase": RoundPhase.BATTLE.value,
                "round_id": round_state.round_number,
                "battle_id": battle_id,
                "battle_snapshot": self._battle_manager.get_snapshot(
                    battle_id,
                    session.match.state.players[PlayerSide.A].player_id,
                    after_sequence=0,
                ),
            },
        )
        self._start_battle_runner(session, managed.state)

    def _start_battle_runner(self, session: ActiveMatchSession, combat_state: CombatState) -> None:
        async def _run() -> None:
            try:
                tick_sec = combat_state.config.tick_ms / 1000.0
                last_ev_idx = len(combat_state.events)
                while not combat_state.finished:
                    await asyncio.sleep(tick_sec)
                    result = self._battle_manager.step_battle(session.battle_id)  # type: ignore[arg-type]
                    new_events = [e.to_dict() for e in combat_state.events[last_ev_idx:]]
                    last_ev_idx = len(combat_state.events)
                    if new_events:
                        self._append_and_broadcast(
                            session,
                            "BATTLE_EVENT_BATCH",
                            {
                                "tick": combat_state.current_tick,
                                "events": new_events,
                            },
                        )
                    if result is not None:
                        self._finalize_battle_round(session, result)
                        return
            except asyncio.CancelledError:
                return

        try:
            asyncio.get_running_loop()
            session.battle_watch_task = asyncio.create_task(_run())
        except RuntimeError:
            pass

    def _finalize_battle_round(self, session: ActiveMatchSession, result: BattleResult) -> None:
        match = session.match
        round_state = match.current_round
        round_state.phase = RoundPhase.ROUND_END
        round_state.winner_side = result.winner_side
        if result.winner_side is not None:
            match.state.players[result.winner_side].round_wins += 1

        wins_a = match.state.players[PlayerSide.A].round_wins
        wins_b = match.state.players[PlayerSide.B].round_wins
        payload = {
            "round_id": round_state.round_number,
            "winner_slot": result.winner_side.value if result.winner_side else None,
            "outcome": result.outcome,
            "reason": result.reason,
            "total_ticks": result.total_ticks,
            "surviving_counts": result.surviving_counts,
            "scores": result.objective_scores,
            "objectives_controlled": result.objectives_controlled,
            "normalized_hp": result.normalized_hp,
            "round_wins": {"A": wins_a, "B": wins_b},
        }
        session.last_round_result = payload
        self._append_and_broadcast(session, "ROUND_RESULT", payload)

        if (
            wins_a >= WINS_TO_WIN_MATCH
            or wins_b >= WINS_TO_WIN_MATCH
            or round_state.round_number >= MAX_ROUNDS
        ):
            match.state.status = MatchStatus.COMPLETED
            if wins_a > wins_b:
                match.state.winner_side = PlayerSide.A
            elif wins_b > wins_a:
                match.state.winner_side = PlayerSide.B
            else:
                match.state.winner_side = None
            self._broadcast_match_result(session, result.reason)

    def _broadcast_match_result(self, session: ActiveMatchSession, reason: str) -> None:
        match = session.match
        self._append_and_broadcast(
            session,
            "MATCH_RESULT",
            {
                "winner_slot": match.state.winner_side.value if match.state.winner_side else None,
                "round_wins": {
                    "A": match.state.players[PlayerSide.A].round_wins,
                    "B": match.state.players[PlayerSide.B].round_wins,
                },
                "reason": reason,
            },
        )
        if self._progression is not None:
            ps_a = match.state.players[PlayerSide.A]
            if not ps_a.player.is_bot and not ps_a.player_id.startswith("bot"):
                if match.state.winner_side is None:
                    res = "DRAW"
                elif match.state.winner_side == PlayerSide.A:
                    res = "WIN"
                else:
                    res = "LOSS"
                dur = round(max(1.0, time.time() - session.created_timestamp), 2)
                rounds_played = match.state.current_round_number
                try:
                    asyncio.get_running_loop()
                    t = asyncio.create_task(
                        self._progression.on_match_settled(
                            match_id=match.state.match_id,
                            player_id=ps_a.player_id,
                            display_name=ps_a.player.display_name,
                            mode="PRACTICE",
                            result=res,
                            duration_seconds=dur,
                            rounds_played=rounds_played,
                            units_purchased=ps_a.match_units_purchased,
                            merges_count=ps_a.match_merges_performed,
                            battles_completed=rounds_played,
                        )
                    )
                    self._bg_tasks.add(t)
                    t.add_done_callback(self._bg_tasks.discard)
                except RuntimeError:
                    pass

    async def _advance_next_round(
        self,
        session: ActiveMatchSession,
        player_id: str,
        request_id: str,
    ) -> dict[str, Any]:
        match = session.match
        if match.state.status == MatchStatus.COMPLETED:
            raise MatchSessionError("MATCH_COMPLETED", "Match has already completed.")
        if match.current_round.phase != RoundPhase.ROUND_END:
            raise MatchSessionError("ROUND_NOT_ENDED", "Current round has not finished.")

        next_num = match.state.current_round_number + 1
        if next_num > MAX_ROUNDS:
            raise MatchSessionError("MAX_ROUNDS_REACHED", "No additional rounds remain.")

        previous_board = match.current_round.board
        for ps in match.state.players.values():
            ps.reset_for_round()
        match.state.current_round_number = next_num
        match.state.rounds.append(Round.create(next_num, previous_board=previous_board).state)
        session.battle_id = None
        session.last_round_result = None
        session.planning_remaining_ms = session.planning_seconds * 1000
        session.planning_session = self._planning.start_planning(
            match, match_seed=session.planning_session.match_seed
        )

        self._append_and_broadcast(
            session,
            "PHASE_CHANGED",
            {
                "phase": RoundPhase.PLANNING.value,
                "round_id": next_num,
                "duration_ms": session.planning_seconds * 1000,
            },
            request_id=request_id,
        )
        self._start_planning_timer(session)
        view = self._planning.get_player_view(match, session.planning_session, player_id)
        return {"ok": True, "view": view}

    async def shutdown(self) -> None:
        for session in self._sessions.values():
            for task in (session.planning_task, session.battle_watch_task):
                if task is not None and not task.done():
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
        if self._bg_tasks:
            await asyncio.gather(*list(self._bg_tasks), return_exceptions=True)
