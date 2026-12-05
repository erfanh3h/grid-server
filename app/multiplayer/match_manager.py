"""MatchManager orchestrating concurrent 2-player matches, sync, reconnection, and persistence."""

import asyncio
import logging
from typing import Any
from uuid import uuid4

from app.domain import (
    MAX_ROUNDS,
    WINS_TO_WIN_MATCH,
    HexBoard,
    MatchMode,
    MatchStatus,
    Player,
    PlayerSide,
    RoundPhase,
)
from app.multiplayer.action_handler import ActionValidationError, MatchActionHandler
from app.multiplayer.match_instance import MatchInstance
from app.multiplayer.reconnection_manager import ReconnectionManager
from app.multiplayer.result_manager import MatchResultManager
from app.multiplayer.state_manager import LifecycleTransitionError, MatchLifecycleState
from app.simulation import BattleManager, BattleResult, CombatConfig, CombatState, CombatUnit
from app.websocket.connection_manager import ClientConnection, ConnectionManager

logger = logging.getLogger(__name__)


class MatchManagerError(ValueError):
    """Structured error raised by MatchManager."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class MatchManager:
    """Coordinates isolated multiplayer matches, matchmaking results, WS sync, and recovery."""

    def __init__(
        self,
        *,
        battle_manager: BattleManager,
        connection_manager: ConnectionManager | None = None,
        reconnection_manager: ReconnectionManager | None = None,
        result_manager: MatchResultManager | None = None,
        reconnect_window_seconds: int = 30,
    ) -> None:
        self._battle_manager = battle_manager
        self.connections = connection_manager or ConnectionManager()
        self.reconnections = reconnection_manager or ReconnectionManager(
            reconnect_window_seconds=reconnect_window_seconds
        )
        self.results = result_manager or MatchResultManager()
        self._matches: dict[str, MatchInstance] = {}
        self._player_active_match: dict[str, str] = {}
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    def get_active_match_for_player(self, player_id: str) -> str | None:
        mid = self._player_active_match.get(player_id)
        if mid is None:
            return None
        inst = self._matches.get(mid)
        if inst is None or inst.state_manager.is_terminal:
            self._player_active_match.pop(player_id, None)
            return None
        return mid

    def get_match(self, match_id: str) -> MatchInstance:
        if match_id not in self._matches:
            raise MatchManagerError("MATCH_NOT_FOUND", f"Match '{match_id}' not found.", 404)
        return self._matches[match_id]

    def create_pvp_match(
        self,
        *,
        player_a_id: str,
        player_a_name: str,
        player_b_id: str,
        player_b_name: str,
        planning_seconds: int = 20,
        match_seed: str | None = None,
        auto_timers: bool = True,
    ) -> MatchInstance:
        """Initialize an authoritative two-player match and enter PREPARATION."""
        match_id = f"pvp_{uuid4().hex[:12]}"
        seed = match_seed or f"pvpseed_{uuid4().hex[:12]}"
        pa = Player(public_id=player_a_id, display_name=player_a_name, mmr=1000)
        pb = Player(public_id=player_b_id, display_name=player_b_name, mmr=1000)

        instance = MatchInstance.create(
            match_id=match_id,
            player_a=pa,
            player_b=pb,
            match_seed=seed,
            planning_seconds=planning_seconds,
            mode=MatchMode.CASUAL,
        )
        instance.state_manager.transition_to(MatchLifecycleState.INITIALIZING)
        instance.state_manager.mark_round_initialized(1)
        instance.state_manager.transition_to(MatchLifecycleState.PREPARATION)

        self._matches[match_id] = instance
        self._player_active_match[player_a_id] = match_id
        self._player_active_match[player_b_id] = match_id

        self._broadcast_envelope(
            instance,
            "MATCH_INITIALIZED",
            {
                "match_id": match_id,
                "round_id": 1,
                "planning_seconds": planning_seconds,
            },
        )
        self._broadcast_envelope(
            instance,
            "PREPARATION_STARTED",
            {
                "round_id": 1,
                "duration_ms": planning_seconds * 1000,
                "phase": "PLANNING",
            },
        )

        if auto_timers:
            self._start_preparation_timer(instance)
        self._schedule_bg(self.results.record_match_created(instance))
        self._schedule_bg(self.results.checkpoint_state(instance, 0))
        return instance

    async def recover_unfinished_matches(self) -> int:
        """Restore valid unfinished matches from MongoDB active_match_snapshots on startup."""
        snapshots = await self.results.load_recoverable_snapshots()
        restored = 0
        for snap in snapshots:
            mid = snap.get("match_id")
            if not mid or mid in self._matches:
                continue
            try:
                raw_state = snap.get("serialized_state", snap)
                inst = MatchInstance.from_recovery_state(raw_state)
                self._matches[mid] = inst
                for ps in inst.match.state.players.values():
                    self._player_active_match[ps.player_id] = mid
                restored += 1
            except Exception as exc:
                logger.warning(
                    "Failed to recover match snapshot",
                    extra={"match_id": mid, "error": str(exc)},
                )
        return restored

    def build_snapshot_for_player(self, match_id: str, player_id: str) -> dict[str, Any]:
        inst = self.get_match(match_id)
        if not inst.is_participant(player_id):
            raise MatchManagerError(
                "UNAUTHORIZED_PLAYER",
                f"Player '{player_id}' does not belong to match '{match_id}'.",
                403,
            )
        battle_snap = None
        if inst.battle_id is not None:
            battle_snap = self._battle_manager.get_snapshot(inst.battle_id, player_id, 0)
        return inst.build_player_snapshot(player_id, battle_snapshot=battle_snap)

    def handle_player_connect(
        self,
        *,
        match_id: str,
        player_id: str,
        after_sequence: int = 0,
        client_state_version: int | None = None,
    ) -> tuple[ClientConnection, list[dict[str, Any]]]:
        """Connect/reconnect a player, handle missed-event recovery or fresh STATE_SNAPSHOT."""
        inst = self.get_match(match_id)
        if not inst.is_participant(player_id):
            raise MatchManagerError(
                "UNAUTHORIZED_PLAYER",
                f"Player '{player_id}' does not belong to match '{match_id}'.",
                403,
            )

        side = inst.get_side(player_id)
        inst.match.state.players[side].connected = True
        was_disconnected = self.reconnections.mark_reconnected(match_id, player_id)
        conn = self.connections.connect(match_id, player_id)

        initial_frames: list[dict[str, Any]] = []
        can_catch_up = inst.sync_manager.check_client_sync(
            client_last_sequence=after_sequence,
            client_state_version=client_state_version,
        )
        if not can_catch_up and after_sequence > 0:
            initial_frames.append(
                inst.sync_manager.build_resync_required(
                    round_id=inst.match.current_round.round_number,
                    reason="Client sequence/version out of sync; sending full STATE_SNAPSHOT.",
                )
            )

        snap = self.build_snapshot_for_player(match_id, player_id)
        initial_frames.append(
            inst.sync_manager.build_envelope(
                msg_type="STATE_SNAPSHOT",
                round_id=inst.match.current_round.round_number,
                payload=snap,
                target_side=side,
                record=False,
            )
        )
        if can_catch_up and after_sequence > 0:
            initial_frames.extend(
                inst.sync_manager.missed_events_for_side(side=side, after_sequence=after_sequence)
            )

        if was_disconnected:
            self._broadcast_envelope(
                inst,
                "PLAYER_RECONNECTED",
                {"player_slot": side.value, "player_id": player_id},
            )
        return conn, initial_frames

    def handle_player_disconnect(self, conn: ClientConnection) -> None:
        if not self.connections.disconnect(conn):
            return  # Stale/evicted duplicate session; active connection remains untouched
        inst = self._matches.get(conn.match_id)
        if inst is None or inst.state_manager.is_terminal:
            return
        side = inst.get_side(conn.player_id)
        inst.match.state.players[side].connected = False
        self.reconnections.mark_disconnected(
            match_id=conn.match_id,
            player_id=conn.player_id,
            on_timeout=self._on_reconnect_timeout,
        )
        self._broadcast_envelope(
            inst,
            "PLAYER_DISCONNECTED",
            {
                "player_slot": side.value,
                "player_id": conn.player_id,
                "reconnect_window_seconds": self.reconnections.reconnect_window_seconds,
            },
        )

    async def _on_reconnect_timeout(self, match_id: str, abandoned_player_id: str) -> None:
        await self.handle_abandonment(match_id=match_id, abandoned_player_id=abandoned_player_id)

    async def handle_abandonment(self, *, match_id: str, abandoned_player_id: str) -> None:
        """End match safely when a player fails to return before reconnect window expires."""
        inst = self._matches.get(match_id)
        if inst is None or inst.state_manager.is_terminal:
            return
        self._cancel_timers(inst)
        abandoned_side = inst.get_side(abandoned_player_id)
        winner_side = abandoned_side.opponent
        winner_ps = inst.match.state.players[winner_side]

        try:
            inst.state_manager.transition_to(MatchLifecycleState.CANCELLED)
        except LifecycleTransitionError:
            return

        # If opponent is also disconnected, cancel as no-winner draw; otherwise opponent wins
        winner_id = winner_ps.player_id if winner_ps.connected else None
        inst.match.state.status = MatchStatus.ABANDONED
        inst.match.state.winner_side = winner_side if winner_id else None
        inst.sync_manager.bump_version()

        self._broadcast_envelope(
            inst,
            "MATCH_FINISHED",
            {
                "winner_slot": winner_side.value if winner_id else None,
                "winner_id": winner_id,
                "reason": "RECONNECT_TIMEOUT_ABANDONED",
                "round_wins": {
                    "A": inst.match.state.players[PlayerSide.A].round_wins,
                    "B": inst.match.state.players[PlayerSide.B].round_wins,
                },
            },
        )
        await self.results.finalize_result(
            instance=inst,
            final_status="CANCELLED",
            winner_id=winner_id,
            reason="RECONNECT_TIMEOUT_ABANDONED",
        )
        self._cleanup_match_refs(inst)

    async def process_player_action(
        self,
        *,
        match_id: str,
        player_id: str,
        msg_match_id: str | None,
        action_type: str,
        payload: dict[str, Any],
        request_id: str,
        action_seq: int | None = None,
    ) -> dict[str, Any]:
        """Validate, apply, delta-sync, and checkpoint one multiplayer action."""
        inst = self.get_match(match_id)
        try:
            MatchActionHandler.validate_envelope(
                instance=inst,
                player_id=player_id,
                msg_match_id=msg_match_id,
                request_id=request_id,
                action_type=action_type,
                payload=payload,
                action_seq=action_seq,
            )
            applied = MatchActionHandler.execute_planning_action(
                instance=inst,
                player_id=player_id,
                action_type=action_type,
                payload=payload,
            )
        except ActionValidationError as exc:
            raise MatchManagerError(exc.code, exc.message, exc.status_code) from exc

        inst.seen_request_ids.add(request_id)
        if action_seq is not None:
            inst.last_action_seq[player_id] = action_seq
        inst.sync_manager.bump_version()

        side = inst.get_side(player_id)
        snap = self.build_snapshot_for_player(match_id, player_id)

        if applied == "NEXT_ROUND":
            next_num = inst.advance_to_next_round()
            self._broadcast_envelope(
                inst,
                "PREPARATION_STARTED",
                {
                    "round_id": next_num,
                    "duration_ms": inst.planning_seconds * 1000,
                    "phase": "PLANNING",
                },
                request_id=request_id,
            )
            self._start_preparation_timer(inst)
            await self.results.checkpoint_state(inst, 0)
            return self.build_snapshot_for_player(match_id, player_id)

        # Send private STATE_DELTA + ACTION_ACCEPTED only to acting player (never leaks to opponent)
        self._send_to_player(
            inst,
            side,
            "ACTION_ACCEPTED",
            {"action": applied, "view": snap},
            request_id=request_id,
        )
        self._send_to_player(
            inst,
            side,
            "STATE_DELTA",
            {
                "action": applied,
                "currency": snap["currency"],
                "ready": snap["ready"],
                "owned_units": snap["owned_units"],
                "shop_state": snap["shop_state"],
                "legal_deployment_cells": snap["legal_deployment_cells"],
                "mergeable_pairs": snap["mergeable_pairs"],
                "selected_command": snap["selected_command"],
                "selected_command_target": snap["selected_command_target"],
                "rerolls_remaining": snap["rerolls_remaining"],
            },
            request_id=request_id,
        )

        if applied == "LOCK_DEPLOYMENT":
            self._broadcast_envelope(
                inst,
                "PLAYER_READY",
                {"player_slot": side.value, "locked": True},
                request_id=request_id,
            )
            if inst.match.current_round.phase != RoundPhase.PLANNING:
                await self._on_preparation_completed(inst)

        return snap

    async def expire_preparation_timer(self, match_id: str) -> None:
        """Expire preparation timer server-side and transition match cleanly."""
        inst = self._matches.get(match_id)
        if inst is None or inst.state_manager.state != MatchLifecycleState.PREPARATION:
            return
        phase = inst.planning_service.handle_planning_timeout(inst.match, inst.planning_session)
        if phase != RoundPhase.PLANNING:
            await self._on_preparation_completed(inst)

    def _start_preparation_timer(self, inst: MatchInstance) -> None:
        if inst.preparation_task is not None and not inst.preparation_task.done():
            inst.preparation_task.cancel()

        async def _tick_prep() -> None:
            try:
                while inst.planning_remaining_ms > 0:
                    if inst.state_manager.state != MatchLifecycleState.PREPARATION:
                        return
                    await asyncio.sleep(0.5)
                    inst.planning_remaining_ms = max(0, inst.planning_remaining_ms - 500)
                await self.expire_preparation_timer(inst.match_id)
            except asyncio.CancelledError:
                return

        try:
            asyncio.get_running_loop()
            inst.preparation_task = asyncio.create_task(_tick_prep())
        except RuntimeError:
            pass

    async def _on_preparation_completed(self, inst: MatchInstance) -> None:
        if inst.preparation_task is not None and not inst.preparation_task.done():
            inst.preparation_task.cancel()

        round_state = inst.match.current_round
        if round_state.phase == RoundPhase.ROUND_END:
            # Zero-unit forfeit or double-zero draw
            inst.state_manager.transition_to(MatchLifecycleState.ROUND_RESULT)
            inst.sync_manager.bump_version()
            summary = {
                "round_id": round_state.round_number,
                "winner_slot": round_state.winner_side.value if round_state.winner_side else None,
                "reason": inst.planning_session.round_resolution_reason or "ZERO_UNIT_FORFEIT",
                "scores": {"A": 0, "B": 0},
                "objectives_controlled": {"A": 0, "B": 0},
                "normalized_hp": {"A": 0, "B": 0},
                "round_wins": {
                    "A": inst.match.state.players[PlayerSide.A].round_wins,
                    "B": inst.match.state.players[PlayerSide.B].round_wins,
                },
            }
            inst.round_summaries.append(summary)
            self._broadcast_envelope(inst, "ROUND_RESULT", summary)
            await self._maybe_finish_match(inst, summary["reason"])
            return

        if round_state.phase == RoundPhase.REVEAL:
            await self._start_combat(inst)

    async def _start_combat(self, inst: MatchInstance) -> None:
        round_state = inst.match.current_round
        round_state.phase = RoundPhase.BATTLE
        inst.state_manager.transition_to(MatchLifecycleState.COMBAT)
        inst.sync_manager.bump_version()

        combat_units = [CombatUnit.from_domain_unit(u) for u in round_state.board.units.values()]
        battle_id = f"{inst.match_id}_r{round_state.round_number}"
        managed = self._battle_manager.create_battle(
            player_a_id=inst.match.state.players[PlayerSide.A].player_id,
            player_b_id=inst.match.state.players[PlayerSide.B].player_id,
            units=combat_units,
            board=HexBoard(),
            config=CombatConfig(
                tick_ms=250,
                max_ticks=180,
                battle_seed=f"{inst.planning_session.match_seed}_r{round_state.round_number}",
            ),
            battle_id=battle_id,
            round_number=round_state.round_number,
        )
        inst.battle_id = battle_id
        snap_a = self._battle_manager.get_snapshot(
            battle_id, inst.match.state.players[PlayerSide.A].player_id, 0
        )
        self._broadcast_envelope(
            inst,
            "COMBAT_STARTED",
            {
                "phase": "BATTLE",
                "round_id": round_state.round_number,
                "battle_id": battle_id,
                "battle_snapshot": snap_a,
            },
        )
        await self.results.checkpoint_state(inst, 0)
        self._start_combat_loop(inst, managed.state)

    def _start_combat_loop(self, inst: MatchInstance, combat_state: CombatState) -> None:
        async def _run() -> None:
            try:
                tick_sec = combat_state.config.tick_ms / 1000.0
                last_ev_idx = len(combat_state.events)
                while not combat_state.finished:
                    await asyncio.sleep(tick_sec)
                    result = self._battle_manager.step_battle(inst.battle_id)  # type: ignore[arg-type]
                    new_events = [e.to_dict() for e in combat_state.events[last_ev_idx:]]
                    last_ev_idx = len(combat_state.events)
                    if new_events:
                        self._broadcast_envelope(
                            inst,
                            "COMBAT_EVENT",
                            {"tick": combat_state.current_tick, "events": new_events},
                        )
                    if result is not None:
                        await self._finalize_combat_round(inst, result)
                        return
            except asyncio.CancelledError:
                return

        try:
            asyncio.get_running_loop()
            inst.combat_task = asyncio.create_task(_run())
        except RuntimeError:
            pass

    async def _finalize_combat_round(self, inst: MatchInstance, result: BattleResult) -> None:
        round_state = inst.match.current_round
        round_state.phase = RoundPhase.ROUND_END
        round_state.winner_side = result.winner_side
        if result.winner_side is not None:
            inst.match.state.players[result.winner_side].round_wins += 1

        inst.state_manager.transition_to(MatchLifecycleState.ROUND_RESULT)
        inst.sync_manager.bump_version()

        summary = {
            "round_id": round_state.round_number,
            "winner_slot": result.winner_side.value if result.winner_side else None,
            "outcome": result.outcome,
            "reason": result.reason,
            "total_ticks": result.total_ticks,
            "surviving_counts": result.surviving_counts,
            "scores": result.objective_scores,
            "objectives_controlled": result.objectives_controlled,
            "normalized_hp": result.normalized_hp,
            "round_wins": {
                "A": inst.match.state.players[PlayerSide.A].round_wins,
                "B": inst.match.state.players[PlayerSide.B].round_wins,
            },
        }
        inst.round_summaries.append(summary)
        self._broadcast_envelope(inst, "ROUND_RESULT", summary)
        await self._maybe_finish_match(inst, result.reason)

    async def _maybe_finish_match(self, inst: MatchInstance, reason: str) -> None:
        wins_a = inst.match.state.players[PlayerSide.A].round_wins
        wins_b = inst.match.state.players[PlayerSide.B].round_wins
        if (
            wins_a >= WINS_TO_WIN_MATCH
            or wins_b >= WINS_TO_WIN_MATCH
            or inst.match.current_round.round_number >= MAX_ROUNDS
        ):
            inst.state_manager.transition_to(MatchLifecycleState.FINISHED)
            inst.match.state.status = MatchStatus.COMPLETED
            if wins_a > wins_b:
                inst.match.state.winner_side = PlayerSide.A
            elif wins_b > wins_a:
                inst.match.state.winner_side = PlayerSide.B
            else:
                inst.match.state.winner_side = None
            winner_id = (
                inst.match.state.players[inst.match.state.winner_side].player_id
                if inst.match.state.winner_side is not None
                else None
            )
            inst.sync_manager.bump_version()
            self._broadcast_envelope(
                inst,
                "MATCH_FINISHED",
                {
                    "winner_slot": (
                        inst.match.state.winner_side.value if inst.match.state.winner_side else None
                    ),
                    "winner_id": winner_id,
                    "round_wins": {"A": wins_a, "B": wins_b},
                    "reason": reason,
                },
            )
            await self.results.finalize_result(
                instance=inst,
                final_status="COMPLETED",
                winner_id=winner_id,
                reason=reason,
            )
            self._cleanup_match_refs(inst)
        else:
            await self.results.checkpoint_state(inst, 0)

    def _send_to_player(
        self,
        inst: MatchInstance,
        side: PlayerSide,
        msg_type: str,
        payload: dict[str, Any],
        request_id: str | None = None,
    ) -> None:
        env = inst.sync_manager.build_envelope(
            msg_type=msg_type,
            round_id=inst.match.current_round.round_number,
            payload=payload,
            request_id=request_id,
            target_side=side,
        )
        player_id = inst.match.state.players[side].player_id
        self.connections.send_to_player(inst.match_id, player_id, env)

    def _broadcast_envelope(
        self,
        inst: MatchInstance,
        msg_type: str,
        payload: dict[str, Any],
        request_id: str | None = None,
    ) -> None:
        env = inst.sync_manager.build_envelope(
            msg_type=msg_type,
            round_id=inst.match.current_round.round_number,
            payload=payload,
            request_id=request_id,
        )
        self.connections.broadcast_match(inst.match_id, env)

    @staticmethod
    def _cancel_timers(inst: MatchInstance) -> None:
        for task in (inst.preparation_task, inst.combat_task):
            if task is not None and not task.done():
                task.cancel()

    def _cleanup_match_refs(self, inst: MatchInstance) -> None:
        self.reconnections.cleanup_match(inst.match_id)
        for ps in inst.match.state.players.values():
            if self._player_active_match.get(ps.player_id) == inst.match_id:
                self._player_active_match.pop(ps.player_id, None)

    def _schedule_bg(self, coro: Any) -> None:
        try:
            task = asyncio.create_task(coro)
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)
        except RuntimeError:
            coro.close()

    async def shutdown(self) -> None:
        for inst in self._matches.values():
            self._cancel_timers(inst)
            self.reconnections.cleanup_match(inst.match_id)
        if self._bg_tasks:
            pending = list(self._bg_tasks)
            await asyncio.gather(*pending, return_exceptions=True)
