"""Authoritative unit deployment and planning repositioning service."""

from app.domain import HexCoordinate, Match, Unit
from app.services.draft_service import DraftService
from app.services.formation_validator import (
    MAX_DEPLOYMENTS_PER_ROUND,
    DraftOffer,
    FormationValidator,
    PlanningSessionState,
    PlanningValidationError,
)


class DeploymentService:
    """Handles validated unit placement and planning-phase repositioning."""

    def __init__(self, draft_service: DraftService | None = None) -> None:
        self._draft_service = draft_service or DraftService()

    def deploy_unit(
        self,
        match: Match,
        session: PlanningSessionState,
        player_id: str,
        offer_choice_index: int,
        target_coord: HexCoordinate,
    ) -> tuple[Unit, DraftOffer | None]:
        """Deploy one drafted unit onto a legal cell in the player's deployment zone."""
        round_state, player_state = FormationValidator.require_planning_and_unlocked(
            match, player_id
        )
        if player_state.deployments_used >= MAX_DEPLOYMENTS_PER_ROUND:
            raise PlanningValidationError(
                "MAX_DEPLOYMENTS_REACHED",
                f"Cannot deploy more than {MAX_DEPLOYMENTS_PER_ROUND} units per round.",
            )

        offer, chosen_type = self._draft_service.validate_choice(
            session=session,
            side=player_state.side,
            offer_choice_index=offer_choice_index,
        )
        FormationValidator.validate_deployment_target(
            match=match,
            player_side=player_state.side,
            coord=target_coord,
        )

        slot_num = player_state.deployments_used + 1
        unit_id = f"r{round_state.round_number}_p{player_state.side.value}_u{slot_num}"
        unit = Unit.create_tier1(
            unit_id=unit_id,
            owner_id=player_id,
            owner_side=player_state.side,
            unit_type=chosen_type,
        )
        round_state.board.place_unit(unit, target_coord)
        player_state.deployments_used = slot_num

        session.record_event(
            round_number=round_state.round_number,
            event_type="UNIT_DEPLOYED",
            player_side=player_state.side,
            payload={
                "unit_id": unit.unit_id,
                "unit_type": unit.unit_type.value,
                "slot_index": offer.slot_index,
                "q": target_coord.q,
                "r": target_coord.r,
            },
        )
        next_offer = self._draft_service.advance_after_deployment(
            match=match,
            session=session,
            side=player_state.side,
        )
        return unit, next_offer

    def reposition_unit(
        self,
        match: Match,
        session: PlanningSessionState,
        player_id: str,
        unit_id: str,
        destination: HexCoordinate,
    ) -> Unit:
        """Move an already-placed friendly unit to another unoccupied cell in its zone."""
        round_state, player_state = FormationValidator.require_planning_and_unlocked(
            match, player_id
        )
        unit = FormationValidator.validate_unit_ownership(match, player_id, unit_id)
        if unit.position == destination:
            raise PlanningValidationError(
                "SAME_CELL",
                "Destination hex is already the unit's current cell.",
            )
        FormationValidator.validate_deployment_target(
            match=match,
            player_side=player_state.side,
            coord=destination,
        )

        previous = unit.position
        round_state.board.move_unit(unit_id, destination)

        session.record_event(
            round_number=round_state.round_number,
            event_type="UNIT_REPOSITIONED",
            player_side=player_state.side,
            payload={
                "unit_id": unit.unit_id,
                "from": previous.to_dict() if previous is not None else None,
                "to": destination.to_dict(),
            },
        )
        return unit
