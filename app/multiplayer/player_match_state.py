"""Independent per-player state builder separating private and public match data."""

from dataclasses import dataclass
from typing import Any

from app.domain import WINS_TO_WIN_MATCH, Match, PlayerSide, RoundPhase
from app.services.formation_validator import (
    MAX_BOARD_UNITS,
    MAX_DEPLOYMENTS_PER_ROUND,
    PlanningSessionState,
)
from app.services.planning_phase_service import PlanningPhaseService


@dataclass(frozen=True)
class PlayerMatchState:
    """Authoritative isolated snapshot for one participant in a multiplayer match."""

    match_id: str
    player_id: str
    player_side: PlayerSide
    opponent_id: str
    opponent_name: str
    opponent_health: int
    opponent_connected: bool
    opponent_ready: bool
    player_health: int
    currency: int  # Remaining deployment budget (MAX_DEPLOYMENTS_PER_ROUND - deployments_used)
    current_round: int
    ready: bool
    shop_state: dict[str, Any] | None
    owned_units: list[dict[str, Any]]
    deployed_units: list[dict[str, Any]]
    all_visible_units: list[dict[str, Any]]
    legal_deployment_cells: list[dict[str, int]]
    mergeable_pairs: list[list[str]]
    selected_command: str
    selected_command_target: str | None
    rerolls_remaining: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "match_id": self.match_id,
            "player_id": self.player_id,
            "player_side": self.player_side.value,
            "opponent_id": self.opponent_id,
            "opponent_name": self.opponent_name,
            "opponent_health": self.opponent_health,
            "opponent_connected": self.opponent_connected,
            "opponent_ready": self.opponent_ready,
            "player_health": self.player_health,
            "currency": self.currency,
            "deployments_used": MAX_DEPLOYMENTS_PER_ROUND - self.currency,
            "deployments_remaining": self.currency,
            "max_deployments_per_round": MAX_DEPLOYMENTS_PER_ROUND,
            "board_units_count": len(self.owned_units),
            "max_board_units": MAX_BOARD_UNITS,
            "enable_objectives": False,
            "current_round": self.current_round,
            "round_number": self.current_round,
            "ready": self.ready,
            "locked": self.ready,
            "opponent_locked": self.opponent_ready,
            "shop_state": self.shop_state,
            "active_offer": self.shop_state,
            "owned_units": self.owned_units,
            "deployed_units": self.deployed_units,
            "visible_units": self.all_visible_units,
            "legal_deployment_cells": self.legal_deployment_cells,
            "mergeable_pairs": self.mergeable_pairs,
            "selected_command": self.selected_command,
            "selected_command_target": self.selected_command_target,
            "rerolls_remaining": self.rerolls_remaining,
        }


def build_player_match_state(
    match: Match,
    planning_session: PlanningSessionState,
    planning_service: PlanningPhaseService,
    player_id: str,
) -> PlayerMatchState:
    """Construct an isolated PlayerMatchState without leaking private opponent state."""
    view = planning_service.get_player_view(match, planning_session, player_id)
    ps = match.get_player_state(player_id)
    opp_side = ps.side.opponent
    opp_ps = match.state.players[opp_side]

    # Player health represents remaining match lives in Best-of-5 (starts at 3, drops on opp win)
    player_health = max(0, WINS_TO_WIN_MATCH - opp_ps.round_wins)
    opponent_health = max(0, WINS_TO_WIN_MATCH - ps.round_wins)

    own_units = [u.to_dict() for u in match.current_round.board.units_for_side(ps.side)]
    visible_units = (
        own_units
        if match.current_round.phase == RoundPhase.PLANNING
        else view["visible_units"]
    )

    return PlayerMatchState(
        match_id=match.state.match_id,
        player_id=player_id,
        player_side=ps.side,
        opponent_id=opp_ps.player_id,
        opponent_name=opp_ps.player.display_name,
        opponent_health=opponent_health,
        opponent_connected=opp_ps.connected,
        opponent_ready=opp_ps.locked,
        player_health=player_health,
        currency=int(view["deployments_remaining"]),
        current_round=match.current_round.round_number,
        ready=ps.locked,
        shop_state=view["active_offer"],
        owned_units=own_units,
        deployed_units=own_units,
        all_visible_units=visible_units,
        legal_deployment_cells=view["legal_deployment_cells"],
        mergeable_pairs=view["mergeable_pairs"],
        selected_command=str(view["selected_command"]),
        selected_command_target=view["selected_command_target"],
        rerolls_remaining=int(view["rerolls_remaining"]),
    )
