"""Authoritative unit deployment, drop-to-stack ranking, and planning repositioning service."""

from app.domain import HexCoordinate, Match, Unit, UnitSpecialization, UnitTier
from app.services.draft_service import DraftService
from app.services.formation_validator import (
    MAX_DEPLOYMENTS_PER_ROUND,
    DraftOffer,
    FormationValidator,
    PlanningSessionState,
    PlanningValidationError,
)


class DeploymentService:
    """Handles validated unit placement, drop-to-stack upgrades, and planning repositioning."""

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
        """Deploy one drafted unit onto a legal cell or stack onto an identical friendly unit."""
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
        existing_match = FormationValidator.validate_deployment_target(
            match=match,
            player_side=player_state.side,
            coord=target_coord,
            allow_stack_unit_type=chosen_type,
        )

        slot_num = player_state.deployments_used + 1
        board = round_state.board

        if existing_match is not None:
            new_tier = UnitTier(int(existing_match.tier) + 1)
            upgraded = Unit.create_with_tier(
                unit_id=existing_match.unit_id,
                owner_id=player_id,
                owner_side=player_state.side,
                unit_type=chosen_type,
                tier=new_tier,
                specialization=UnitSpecialization.NONE,
            )
            board.remove_unit(existing_match.unit_id)
            board.place_unit(upgraded, target_coord, allow_common_overlap=True)
            player_state.deployments_used = slot_num
            player_state.match_merges_performed += 1

            session.record_event(
                round_number=round_state.round_number,
                event_type="UNIT_STACK_UPGRADED",
                player_side=player_state.side,
                payload={
                    "unit_id": upgraded.unit_id,
                    "unit_type": upgraded.unit_type.value,
                    "new_tier": int(upgraded.tier),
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
            return upgraded, next_offer

        unit_id = f"r{round_state.round_number}_p{player_state.side.value}_u{slot_num}"
        unit = Unit.create_tier1(
            unit_id=unit_id,
            owner_id=player_id,
            owner_side=player_state.side,
            unit_type=chosen_type,
        )
        board.place_unit(unit, target_coord, allow_common_overlap=True)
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
        is_legal = round_state.board.has_cell(destination) and (
            round_state.board.is_legal_deployment_cell(destination, player_state.side)
        )
        if not is_legal:
            # Validate zone & emptiness explicitly (reposition requires an empty cell)
            FormationValidator.validate_deployment_target(
                match=match,
                player_side=player_state.side,
                coord=destination,
            )

        previous = unit.position
        round_state.board.move_unit(unit_id, destination, allow_common_overlap=True)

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

    def swap_units(
        self,
        match: Match,
        session: PlanningSessionState,
        player_id: str,
        unit_a_id: str,
        unit_b_id: str,
    ) -> tuple[Unit, Unit]:
        """Swap board coordinates of two placed friendly units during planning."""
        round_state, player_state = FormationValidator.require_planning_and_unlocked(
            match, player_id
        )
        if unit_a_id == unit_b_id:
            raise PlanningValidationError("SAME_UNIT", "Cannot swap a unit with itself.")

        unit_a = FormationValidator.validate_unit_ownership(match, player_id, unit_a_id)
        unit_b = FormationValidator.validate_unit_ownership(match, player_id, unit_b_id)
        if unit_a.position is None or unit_b.position is None:
            raise PlanningValidationError("UNIT_UNPLACED", "Both units must be placed on board.")

        pos_a = unit_a.position
        pos_b = unit_b.position
        board = round_state.board
        if board.cells[pos_a].occupant_unit_id == unit_a.unit_id:
            board.cells[pos_a].occupant_unit_id = unit_b.unit_id
        if board.cells[pos_b].occupant_unit_id == unit_b.unit_id:
            board.cells[pos_b].occupant_unit_id = unit_a.unit_id
        unit_a.position = pos_b
        unit_b.position = pos_a

        session.record_event(
            round_number=round_state.round_number,
            event_type="UNITS_SWAPPED",
            player_side=player_state.side,
            payload={
                "unit_a_id": unit_a.unit_id,
                "unit_b_id": unit_b.unit_id,
                "pos_a": pos_a.to_dict(),
                "pos_b": pos_b.to_dict(),
            },
        )
        return unit_a, unit_b
