"""Orchestrator for the complete Gridfront planning phase."""

from typing import Any

from app.domain import (
    WINS_TO_WIN_MATCH,
    HexCoordinate,
    HexGridUtility,
    Match,
    MatchStatus,
    ObjectiveId,
    PlayerSide,
    RoundPhase,
    TacticalCommandType,
    Unit,
    UnitSpecialization,
    UnitTier,
    UnitType,
    get_unit_definition,
)
from app.services.deployment_service import DeploymentService
from app.services.draft_service import DraftService
from app.services.formation_validator import (
    MAX_BOARD_UNITS,
    MAX_DEPLOYMENTS_PER_ROUND,
    DraftOffer,
    FormationValidator,
    PlanningSessionState,
)
from app.services.merge_service import MergeService


class PlanningPhaseService:
    """High-level authoritative planning service coordinating draft, deploy, merge, and lock."""

    def __init__(
        self,
        draft_service: DraftService | None = None,
        deployment_service: DeploymentService | None = None,
        merge_service: MergeService | None = None,
    ) -> None:
        self.draft_service = draft_service or DraftService()
        self.deployment_service = deployment_service or DeploymentService(self.draft_service)
        self.merge_service = merge_service or MergeService()

    def start_planning(
        self,
        match: Match,
        match_seed: str,
        player_decks: dict[PlayerSide, tuple[UnitType, ...]] | None = None,
    ) -> PlanningSessionState:
        """Initialize planning state and Slot-1 draft offers for the current round."""
        session = PlanningSessionState(
            match_seed=match_seed,
            player_decks=dict(player_decks or {}),
        )
        self.draft_service.ensure_initial_offers(match, session)
        return session

    def deploy_unit(
        self,
        match: Match,
        session: PlanningSessionState,
        player_id: str,
        offer_choice_index: int,
        target_coord: HexCoordinate,
    ) -> tuple[Unit, DraftOffer | None]:
        result = self.deployment_service.deploy_unit(
            match=match,
            session=session,
            player_id=player_id,
            offer_choice_index=offer_choice_index,
            target_coord=target_coord,
        )
        ps = match.get_player_state(player_id)
        ps.match_units_purchased += 1
        return result

    def reroll_draft(
        self,
        match: Match,
        session: PlanningSessionState,
        player_id: str,
    ) -> DraftOffer:
        return self.draft_service.reroll(match=match, session=session, player_id=player_id)

    def reposition_unit(
        self,
        match: Match,
        session: PlanningSessionState,
        player_id: str,
        unit_id: str,
        destination: HexCoordinate,
    ) -> Unit:
        return self.deployment_service.reposition_unit(
            match=match,
            session=session,
            player_id=player_id,
            unit_id=unit_id,
            destination=destination,
        )

    def swap_units(
        self,
        match: Match,
        session: PlanningSessionState,
        player_id: str,
        unit_a_id: str,
        unit_b_id: str,
    ) -> tuple[Unit, Unit]:
        return self.deployment_service.swap_units(
            match=match,
            session=session,
            player_id=player_id,
            unit_a_id=unit_a_id,
            unit_b_id=unit_b_id,
        )

    def merge_units(
        self,
        match: Match,
        session: PlanningSessionState,
        player_id: str,
        unit_a_id: str,
        unit_b_id: str,
        specialization: UnitSpecialization,
        survivor_cell: HexCoordinate,
    ) -> Unit:
        merged = self.merge_service.merge_units(
            match=match,
            session=session,
            player_id=player_id,
            unit_a_id=unit_a_id,
            unit_b_id=unit_b_id,
            specialization=specialization,
            survivor_cell=survivor_cell,
        )
        ps = match.get_player_state(player_id)
        ps.match_merges_performed += 1
        return merged

    def select_command(
        self,
        match: Match,
        session: PlanningSessionState,
        player_id: str,
        command_type: TacticalCommandType,
        target_objective: ObjectiveId | None = None,
    ) -> None:
        """Validate and store the player's selected tactical command for the round."""
        round_state, player_state = FormationValidator.require_planning_and_unlocked(
            match, player_id
        )
        validated_target = FormationValidator.validate_command_selection(
            command_type=command_type,
            target_objective=target_objective,
        )
        player_state.selected_command = command_type
        player_state.selected_command_target = validated_target

        session.record_event(
            round_number=round_state.round_number,
            event_type="COMMAND_SELECTED",
            player_side=player_state.side,
            payload={
                "command_type": command_type.value,
                "target_objective": validated_target.value if validated_target else None,
            },
        )

    def lock_formation(
        self,
        match: Match,
        session: PlanningSessionState,
        player_id: str,
    ) -> RoundPhase:
        """Lock a player's formation; advances phase when both players have locked."""
        round_state, player_state = FormationValidator.require_planning_and_unlocked(
            match, player_id
        )
        player_state.locked = True
        session.record_event(
            round_number=round_state.round_number,
            event_type="FORMATION_LOCKED",
            player_side=player_state.side,
            payload={"units_count": len(round_state.board.units_for_side(player_state.side))},
        )

        if all(ps.locked for ps in match.state.players.values()):
            return self._resolve_planning_completion(match, session, timed_out=False)
        return round_state.phase

    def handle_planning_timeout(
        self,
        match: Match,
        session: PlanningSessionState,
    ) -> RoundPhase:
        """Expire planning timer, preserve valid deployments, and apply zero-unit forfeit rules."""
        round_state = match.current_round
        if round_state.phase != RoundPhase.PLANNING:
            return round_state.phase
        for ps in match.state.players.values():
            ps.locked = True
        session.record_event(
            round_number=round_state.round_number,
            event_type="PLANNING_TIMEOUT",
            player_side=None,
            payload={},
        )
        return self._resolve_planning_completion(match, session, timed_out=True)

    def _resolve_planning_completion(
        self,
        match: Match,
        session: PlanningSessionState,
        timed_out: bool,
    ) -> RoundPhase:
        round_state = match.current_round
        units_a = round_state.board.units_for_side(PlayerSide.A)
        units_b = round_state.board.units_for_side(PlayerSide.B)
        count_a = len(units_a)
        count_b = len(units_b)

        if count_a == 0 and count_b == 0:
            round_state.phase = RoundPhase.ROUND_END
            round_state.winner_side = None
            session.round_resolution_reason = "BOTH_ZERO_UNITS_DRAW"
            session.record_event(
                round_number=round_state.round_number,
                event_type="ROUND_ENDED_EARLY",
                player_side=None,
                payload={"reason": session.round_resolution_reason, "winner_side": None},
            )
            return round_state.phase

        if count_a == 0 or count_b == 0:
            winner = PlayerSide.B if count_a == 0 else PlayerSide.A
            round_state.phase = RoundPhase.ROUND_END
            round_state.winner_side = winner
            match.state.players[winner].round_wins += 1
            session.round_resolution_reason = "ZERO_UNIT_FORFEIT"
            if match.state.players[winner].round_wins >= WINS_TO_WIN_MATCH:
                match.state.status = MatchStatus.COMPLETED
                match.state.winner_side = winner
            session.record_event(
                round_number=round_state.round_number,
                event_type="ROUND_ENDED_EARLY",
                player_side=winner,
                payload={
                    "reason": session.round_resolution_reason,
                    "winner_side": winner.value,
                    "timed_out": timed_out,
                },
            )
            return round_state.phase

        relocated = round_state.board.resolve_common_collisions(round_state.round_number)
        round_state.phase = RoundPhase.REVEAL
        session.round_resolution_reason = "FORMATIONS_REVEALED"
        session.record_event(
            round_number=round_state.round_number,
            event_type="FORMATION_REVEALED",
            player_side=None,
            payload={
                "count_a": count_a,
                "count_b": count_b,
                "timed_out": timed_out,
                "relocated": relocated,
            },
        )
        return round_state.phase

    def get_mergeable_pairs(self, match: Match, player_id: str) -> list[tuple[str, str]]:
        """Return all valid same-type, same-tier (< Tier 3) unit pairs owned by player_id."""
        player_state = match.get_player_state(player_id)
        units = match.current_round.board.units_for_side(player_state.side)
        pairs: list[tuple[str, str]] = []
        for idx, u1 in enumerate(units):
            if int(u1.tier) >= int(UnitTier.TIER_3) or u1.position is None:
                continue
            for u2 in units[idx + 1 :]:
                if int(u2.tier) >= int(UnitTier.TIER_3) or u2.position is None:
                    continue
                if u1.unit_type == u2.unit_type and u1.tier == u2.tier:
                    pairs.append((u1.unit_id, u2.unit_id))
        return pairs

    def get_player_view(
        self,
        match: Match,
        session: PlanningSessionState,
        player_id: str,
    ) -> dict[str, Any]:
        """Build authoritative player-filtered view (hides opponent units during PLANNING)."""
        round_state = match.current_round
        player_state = match.get_player_state(player_id)
        side = player_state.side
        opponent_state = match.state.players[side.opponent]

        if round_state.phase == RoundPhase.PLANNING:
            visible_units = [u.to_dict() for u in round_state.board.units_for_side(side)]
        else:
            visible_units = [
                round_state.board.units[uid].to_dict()
                for uid in sorted(round_state.board.units.keys())
            ]

        active_offer = session.active_offers.get(side)
        offer_payload: dict[str, Any] | None = None
        if active_offer is not None:
            offer_payload = {
                "slot_index": active_offer.slot_index,
                "reroll_index": active_offer.reroll_index,
                "options": [
                    get_unit_definition(unit_type).to_dict()
                    for unit_type in active_offer.options
                ],
            }

        return {
            "match_id": match.state.match_id,
            "match_status": match.state.status.value,
            "match_winner_side": (
                match.state.winner_side.value if match.state.winner_side else None
            ),
            "round_number": round_state.round_number,
            "phase": round_state.phase.value,
            "round_winner_side": (
                round_state.winner_side.value if round_state.winner_side else None
            ),
            "resolution_reason": session.round_resolution_reason,
            "player_side": side.value,
            "player_id": player_id,
            "deployments_used": player_state.deployments_used,
            "deployments_remaining": MAX_DEPLOYMENTS_PER_ROUND - player_state.deployments_used,
            "max_deployments_per_round": MAX_DEPLOYMENTS_PER_ROUND,
            "board_units_count": len(round_state.board.units_for_side(side)),
            "max_board_units": MAX_BOARD_UNITS,
            "enable_objectives": False,
            "rerolls_remaining": player_state.rerolls_remaining,
            "locked": player_state.locked,
            "opponent_locked": opponent_state.locked,
            "selected_command": player_state.selected_command.value,
            "selected_command_target": (
                player_state.selected_command_target.value
                if player_state.selected_command_target
                else None
            ),
            "active_offer": offer_payload,
            "visible_units": visible_units,
            "mergeable_pairs": [list(p) for p in self.get_mergeable_pairs(match, player_id)],
            "legal_deployment_cells": [
                c.to_dict()
                for c in HexGridUtility.deployment_zone(side)
                if round_state.board.is_legal_deployment_cell(c, side)
            ],
        }
