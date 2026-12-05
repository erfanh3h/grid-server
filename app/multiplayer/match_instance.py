"""Isolated per-match state container for concurrent multiplayer matches."""

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

from app.domain import Match, MatchMode, MatchStatus, Player, PlayerSide, Round, RoundPhase
from app.multiplayer.player_match_state import build_player_match_state
from app.multiplayer.state_manager import MatchLifecycleState, MatchStateManager
from app.multiplayer.sync_manager import SynchronizationManager
from app.services.formation_validator import PlanningSessionState
from app.services.planning_phase_service import PlanningPhaseService


@dataclass
class MatchInstance:
    """Isolated runtime instance for one authoritative 2-player match."""

    match_id: str
    match: Match
    planning_session: PlanningSessionState
    planning_service: PlanningPhaseService
    state_manager: MatchStateManager
    sync_manager: SynchronizationManager
    planning_seconds: int = 20
    planning_remaining_ms: int = 20_000
    battle_id: str | None = None
    round_summaries: list[dict[str, Any]] = field(default_factory=list)
    seen_request_ids: set[str] = field(default_factory=set)
    last_action_seq: dict[str, int] = field(default_factory=dict)
    created_timestamp: float = field(default_factory=time.time)
    preparation_task: asyncio.Task[None] | None = None
    combat_task: asyncio.Task[None] | None = None

    @classmethod
    def create(
        cls,
        *,
        match_id: str,
        player_a: Player,
        player_b: Player,
        match_seed: str,
        planning_seconds: int = 20,
        mode: MatchMode = MatchMode.CASUAL,
    ) -> "MatchInstance":
        planning_service = PlanningPhaseService()
        match = Match.create(match_id=match_id, mode=mode, player_a=player_a, player_b=player_b)
        planning_session = planning_service.start_planning(match, match_seed=match_seed)
        state_manager = MatchStateManager(MatchLifecycleState.MATCH_FOUND)
        sync_manager = SynchronizationManager(match_id=match_id)
        return cls(
            match_id=match_id,
            match=match,
            planning_session=planning_session,
            planning_service=planning_service,
            state_manager=state_manager,
            sync_manager=sync_manager,
            planning_seconds=planning_seconds,
            planning_remaining_ms=planning_seconds * 1000,
        )

    def is_participant(self, player_id: str) -> bool:
        return any(ps.player_id == player_id for ps in self.match.state.players.values())

    def get_side(self, player_id: str) -> PlayerSide:
        return self.match.get_player_state(player_id).side

    def build_player_snapshot(
        self,
        player_id: str,
        battle_snapshot: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build isolated player-specific snapshot reflecting current lifecycle state."""
        pms = build_player_match_state(
            self.match, self.planning_session, self.planning_service, player_id
        ).to_dict()
        lifecycle = self.state_manager.state.value
        phase_map = {
            MatchLifecycleState.PREPARATION.value: "PLANNING",
            MatchLifecycleState.COMBAT.value: "BATTLE",
            MatchLifecycleState.ROUND_RESULT.value: "ROUND_END",
            MatchLifecycleState.FINISHED.value: "ROUND_END",
            MatchLifecycleState.CANCELLED.value: "ROUND_END",
        }
        pms.update(
            {
                "lifecycle_state": lifecycle,
                "phase": phase_map.get(lifecycle, lifecycle),
                "planning_remaining_ms": self.planning_remaining_ms,
                "state_version": self.sync_manager.state_version,
                "latest_sequence": self.sync_manager.next_sequence - 1,
                "round_wins": {
                    "A": self.match.state.players[PlayerSide.A].round_wins,
                    "B": self.match.state.players[PlayerSide.B].round_wins,
                },
                "battle": battle_snapshot,
                "last_round_result": self.round_summaries[-1] if self.round_summaries else None,
                "match_status": self.match.state.status.value,
                "match_winner_side": (
                    self.match.state.winner_side.value if self.match.state.winner_side else None
                ),
            }
        )
        return pms

    def advance_to_next_round(self) -> int:
        """Advance state machine to next round cleanly with duplicate-round protection."""
        next_num = self.match.state.current_round_number + 1
        self.state_manager.transition_to(MatchLifecycleState.NEXT_ROUND)
        self.state_manager.mark_round_initialized(next_num)

        previous_board = self.match.current_round.board
        for ps in self.match.state.players.values():
            ps.reset_for_round()
        self.match.state.current_round_number = next_num
        self.match.state.rounds.append(Round.create(next_num, previous_board=previous_board).state)
        self.battle_id = None
        self.planning_remaining_ms = self.planning_seconds * 1000
        self.planning_session = self.planning_service.start_planning(
            self.match, match_seed=self.planning_session.match_seed
        )
        self.state_manager.transition_to(MatchLifecycleState.PREPARATION)
        self.sync_manager.bump_version()
        return next_num

    def export_recovery_state(self) -> dict[str, Any]:
        """Serialize recoverable match state for MongoDB active_match_snapshots."""
        return {
            "match_id": self.match_id,
            "lifecycle_state": self.state_manager.state.value,
            "planning_seconds": self.planning_seconds,
            "planning_remaining_ms": self.planning_remaining_ms,
            "battle_id": self.battle_id,
            "round_summaries": self.round_summaries,
            "state_version": self.sync_manager.state_version,
            "match": self.match.to_dict(),
            "planning_session": self.planning_session.to_dict(),
        }

    @classmethod
    def from_recovery_state(cls, data: dict[str, Any]) -> "MatchInstance":
        """Reconstruct a MatchInstance safely from a MongoDB snapshot."""
        match = Match.from_dict(data["match"])
        planning_session = PlanningSessionState.from_dict(data["planning_session"])
        planning_service = PlanningPhaseService()
        lifecycle = MatchLifecycleState(data["lifecycle_state"])
        if lifecycle == MatchLifecycleState.COMBAT:
            # Combat ticks live in memory; restore interrupted rounds to planning.
            lifecycle = MatchLifecycleState.PREPARATION
            match.current_round.phase = RoundPhase.PLANNING
            for ps in match.state.players.values():
                ps.locked = False

        state_manager = MatchStateManager(lifecycle)
        for r in match.state.rounds:
            state_manager._initialized_rounds.add(r.round_number)
        sync_manager = SynchronizationManager(
            match_id=match.state.match_id,
            state_version=int(data.get("state_version", 1)),
        )
        if match.state.status != MatchStatus.IN_PROGRESS:
            match.state.status = MatchStatus.IN_PROGRESS
        return cls(
            match_id=match.state.match_id,
            match=match,
            planning_session=planning_session,
            planning_service=planning_service,
            state_manager=state_manager,
            sync_manager=sync_manager,
            planning_seconds=int(data.get("planning_seconds", 20)),
            planning_remaining_ms=int(data.get("planning_remaining_ms", 20_000)),
            battle_id=data.get("battle_id"),
            round_summaries=list(data.get("round_summaries", [])),
        )
