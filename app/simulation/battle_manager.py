"""In-memory authoritative BattleManager coordinating server simulations and client sync."""

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from app.domain import HexBoard, HexCoordinate, PlayerSide, Unit, UnitType
from app.simulation.models import (
    AttackType,
    BattleResult,
    CombatAction,
    CombatConfig,
    CombatState,
    CombatUnit,
)
from app.simulation.simulator import CombatSimulator

logger = logging.getLogger(__name__)

_FORBIDDEN_CLIENT_FIELDS = frozenset(
    {"damage", "hp", "current_hp", "winner", "winner_side", "victory"}
)


class BattleManagerError(ValueError):
    """Structured error raised by BattleManager for invalid or unauthorized battle actions."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass
class ManagedBattle:
    """Runtime container for an active or completed server-managed battle."""

    battle_id: str
    participant_ids: dict[PlayerSide, str]
    state: CombatState
    queued_actions: dict[int, list[CombatAction]] = field(default_factory=dict)
    seen_action_ids: set[str] = field(default_factory=set)
    connected_players: set[str] = field(default_factory=set)
    disconnected_players: set[str] = field(default_factory=set)
    task: asyncio.Task[None] | None = None
    subscribers: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]] = field(
        default_factory=set
    )


class BattleManager:
    """Maintains authoritative battles, processes actions safely, and streams ordered events."""

    def __init__(self, simulator: CombatSimulator | None = None) -> None:
        self._simulator = simulator or CombatSimulator()
        self._battles: dict[str, ManagedBattle] = {}

    def create_battle(
        self,
        *,
        player_a_id: str,
        player_b_id: str,
        units: list[CombatUnit],
        board: HexBoard | None = None,
        config: CombatConfig | None = None,
        battle_id: str | None = None,
        round_number: int = 1,
    ) -> ManagedBattle:
        """Create and register a new authoritative battle in memory."""
        resolved_id = battle_id or f"bat_{uuid4().hex[:12]}"
        if resolved_id in self._battles:
            raise BattleManagerError("BATTLE_EXISTS", f"Battle '{resolved_id}' already exists.")
        resolved_board = board or HexBoard()
        state = self._simulator.create_state(
            match_id=resolved_id,
            round_number=round_number,
            board=resolved_board,
            units=units,
            config=config,
        )
        managed = ManagedBattle(
            battle_id=resolved_id,
            participant_ids={PlayerSide.A: player_a_id, PlayerSide.B: player_b_id},
            state=state,
        )
        self._battles[resolved_id] = managed
        return managed

    def create_default_test_battle(
        self,
        *,
        player_a_id: str = "player_a",
        player_b_id: str = "player_b",
        config: CombatConfig | None = None,
    ) -> ManagedBattle:
        """Create a balanced 3v3 demo battle on the 37-hex board for testing & visualization."""
        board = HexBoard()
        specs = [
            (
                "a_guard", player_a_id, PlayerSide.A, UnitType.GUARDIAN,
                HexCoordinate(0, -2), 15, 0, 1000, AttackType.PHYSICAL,
            ),
            (
                "a_ranger", player_a_id, PlayerSide.A, UnitType.RANGER,
                HexCoordinate(1, -3), 0, 5, 2000, AttackType.PHYSICAL,
            ),
            (
                "a_disrupt", player_a_id, PlayerSide.A, UnitType.DISRUPTOR,
                HexCoordinate(-1, -2), 5, 10, 1500, AttackType.MAGICAL,
            ),
            (
                "b_guard", player_b_id, PlayerSide.B, UnitType.GUARDIAN,
                HexCoordinate(0, 2), 15, 0, 1000, AttackType.PHYSICAL,
            ),
            (
                "b_runner", player_b_id, PlayerSide.B, UnitType.RUNNER,
                HexCoordinate(-1, 2), 0, 5, 2500, AttackType.PHYSICAL,
            ),
            (
                "b_artillery", player_b_id, PlayerSide.B, UnitType.ARTILLERY,
                HexCoordinate(-1, 3), 5, 10, 1500, AttackType.MAGICAL,
            ),
        ]
        combat_units: list[CombatUnit] = []
        for uid, owner_id, side, utype, coord, armor, mr, crit, atk_type in specs:
            domain_unit = Unit.create_tier1(uid, owner_id, side, utype, position=coord)
            combat_units.append(
                CombatUnit.from_domain_unit(
                    domain_unit,
                    armor=armor,
                    magic_resistance=mr,
                    crit_chance_fp=crit,
                    attack_type=atk_type,
                )
            )
        return self.create_battle(
            player_a_id=player_a_id,
            player_b_id=player_b_id,
            units=combat_units,
            board=board,
            config=config,
        )

    def get_battle(self, battle_id: str) -> ManagedBattle:
        if battle_id not in self._battles:
            raise BattleManagerError("BATTLE_NOT_FOUND", f"Battle '{battle_id}' not found.", 404)
        return self._battles[battle_id]

    def require_participant(self, battle_id: str, player_id: str) -> ManagedBattle:
        managed = self.get_battle(battle_id)
        if player_id not in managed.participant_ids.values():
            raise BattleManagerError(
                "FORBIDDEN_PARTICIPANT",
                f"Player '{player_id}' is not a participant in battle '{battle_id}'.",
                403,
            )
        return managed

    def submit_action(
        self,
        *,
        battle_id: str,
        player_id: str,
        action_id: str,
        action_type: str,
        payload: dict[str, Any] | None = None,
    ) -> CombatAction:
        """Validate and queue a client action; rejects duplicate IDs and fabricated outcomes."""
        managed = self.require_participant(battle_id, player_id)
        if managed.state.finished:
            raise BattleManagerError("BATTLE_FINISHED", "Cannot submit actions after battle ended.")

        clean_payload = payload or {}
        if action_type.upper() in {"DECLARE_VICTORY", "APPLY_DAMAGE", "SET_HP"} or any(
            k in clean_payload for k in _FORBIDDEN_CLIENT_FIELDS
        ):
            raise BattleManagerError(
                "FORBIDDEN_CLIENT_AUTHORITY",
                "Clients cannot submit damage, health, or victory results.",
                403,
            )

        if action_id in managed.seen_action_ids:
            raise BattleManagerError(
                "DUPLICATE_ACTION",
                f"Action '{action_id}' was already submitted.",
                409,
            )

        managed.seen_action_ids.add(action_id)
        scheduled_tick = managed.state.current_tick + 1
        action = CombatAction(
            action_id=action_id,
            player_id=player_id,
            action_type=action_type,
            scheduled_tick=scheduled_tick,
            payload=clean_payload,
        )
        managed.queued_actions.setdefault(scheduled_tick, []).append(action)
        return action

    def step_battle(self, battle_id: str) -> BattleResult | None:
        """Synchronously advance one tick and notify connected WebSocket subscribers."""
        managed = self.get_battle(battle_id)
        prev_len = len(managed.state.events)
        next_tick = managed.state.current_tick + 1
        actions = managed.queued_actions.pop(next_tick, None)
        result = self._simulator.step_tick(managed.state, actions=actions)
        new_events = [e.to_dict() for e in managed.state.events[prev_len:]]
        if new_events:
            msg = {
                "protocol_version": "1.0",
                "type": "BATTLE_EVENT_BATCH",
                "match_id": battle_id,
                "round_id": managed.state.round_number,
                "sequence": managed.state.events[-1].sequence,
                "payload": {
                    "tick": managed.state.current_tick,
                    "events": new_events,
                },
            }
            for loop, queue in list(managed.subscribers):
                if loop.is_running():
                    loop.call_soon_threadsafe(queue.put_nowait, msg)
                else:
                    queue.put_nowait(msg)
        return result

    async def start_background_loop(self, battle_id: str) -> None:
        """Run the authoritative battle tick loop independently of client frame rates."""
        managed = self.get_battle(battle_id)
        if managed.task is not None and not managed.task.done():
            return

        async def _loop() -> None:
            tick_sec = managed.state.config.tick_ms / 1000.0
            while not managed.state.finished:
                await asyncio.sleep(tick_sec)
                self.step_battle(battle_id)

        managed.task = asyncio.create_task(_loop())

    def handle_connect(self, battle_id: str, player_id: str) -> asyncio.Queue[dict[str, Any]]:
        managed = self.require_participant(battle_id, player_id)
        managed.disconnected_players.discard(player_id)
        managed.connected_players.add(player_id)
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        loop = asyncio.get_running_loop()
        managed.subscribers.add((loop, queue))
        return queue

    def handle_disconnect(
        self,
        battle_id: str,
        player_id: str,
        queue: asyncio.Queue[dict[str, Any]],
    ) -> None:
        if battle_id not in self._battles:
            return
        managed = self._battles[battle_id]
        managed.subscribers = {sub for sub in managed.subscribers if sub[1] is not queue}
        managed.connected_players.discard(player_id)
        managed.disconnected_players.add(player_id)

    def get_snapshot(
        self,
        battle_id: str,
        player_id: str,
        after_sequence: int = 0,
    ) -> dict[str, Any]:
        """Return authoritative battle snapshot + missed ordered events for connect/reconnect."""
        managed = self.require_participant(battle_id, player_id)
        state = managed.state
        missed = [e.to_dict() for e in state.events if e.sequence > after_sequence]
        latest_seq = state.events[-1].sequence if state.events else 0
        return {
            "battle_id": battle_id,
            "tick": state.current_tick,
            "tick_ms": state.config.tick_ms,
            "max_ticks": state.config.max_ticks,
            "finished": state.finished,
            "latest_sequence": latest_seq,
            "objective_scores": {
                "A": state.objective_scores[PlayerSide.A],
                "B": state.objective_scores[PlayerSide.B],
            },
            "objectives": {
                k.value: v.to_dict() for k, v in state.board.objectives.items()
            },
            "units": [
                state.units[uid].to_snapshot_dict() for uid in sorted(state.units.keys())
            ],
            "result": state.result.to_dict() if state.result else None,
            "missed_events": missed,
        }

    async def shutdown(self) -> None:
        """Cancel any active simulation background tasks on server shutdown."""
        for managed in self._battles.values():
            if managed.task is not None and not managed.task.done():
                managed.task.cancel()
                try:
                    await managed.task
                except asyncio.CancelledError:
                    pass
