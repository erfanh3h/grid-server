"""Authoritative Star-Tier stack-merge service (Tier 1 -> Tier 2 -> Tier 3)."""

from app.domain import (
    FP_SCALE,
    HexCoordinate,
    Match,
    Unit,
    UnitSpecialization,
    UnitTier,
    compute_tier_stats,
    get_unit_definition,
)
from app.services.formation_validator import (
    FormationValidator,
    PlanningSessionState,
    round_half_up,
)


class MergeService:
    """Combines two identical same-tier units into a higher star tier (Tier 2 or Tier 3)."""

    def merge_units(
        self,
        match: Match,
        session: PlanningSessionState,
        player_id: str,
        unit_a_id: str,
        unit_b_id: str,
        specialization: UnitSpecialization = UnitSpecialization.NONE,
        survivor_cell: HexCoordinate | None = None,
    ) -> Unit:
        """Validate and execute a stack-merge upgrade (Tier 1->2 or Tier 2->3)."""
        round_state, player_state = FormationValidator.require_planning_and_unlocked(
            match, player_id
        )
        unit_a_preview = FormationValidator.validate_unit_ownership(match, player_id, unit_a_id)
        resolved_cell = survivor_cell or unit_a_preview.position
        assert resolved_cell is not None

        unit_a, unit_b = FormationValidator.validate_merge_request(
            match=match,
            player_id=player_id,
            unit_a_id=unit_a_id,
            unit_b_id=unit_b_id,
            specialization=specialization,
            survivor_cell=resolved_cell,
        )

        new_tier = UnitTier(int(unit_a.tier) + 1)
        base_def = get_unit_definition(unit_a.unit_type)
        new_max_hp, new_damage, new_interval_ms, new_incoming_fp = compute_tier_stats(
            unit_a.unit_type, new_tier, specialization
        )

        pct_a_fp = (unit_a.current_hp * FP_SCALE) // unit_a.max_hp
        pct_b_fp = (unit_b.current_hp * FP_SCALE) // unit_b.max_hp
        avg_pct_fp = (pct_a_fp + pct_b_fp) // 2
        new_current_hp = max(1, min(new_max_hp, round_half_up(new_max_hp * avg_pct_fp, FP_SCALE)))

        side = player_state.side
        session.merge_counter[side] += 1
        sorted_ids = sorted((unit_a.unit_id, unit_b.unit_id))
        merged_id = (
            f"r{round_state.round_number}_p{side.value}_m{session.merge_counter[side]}"
            f"_{sorted_ids[0]}_{sorted_ids[1]}"
        )

        merged_unit = Unit(
            unit_id=merged_id,
            owner_id=player_id,
            owner_side=side,
            unit_type=unit_a.unit_type,
            tier=new_tier,
            specialization=specialization,
            position=None,
            max_hp=new_max_hp,
            current_hp=new_current_hp,
            damage=new_damage,
            attack_range=base_def.attack_range,
            attack_interval_ms=new_interval_ms,
            move_speed_fp=base_def.move_speed_fp,
            incoming_damage_mult_fp=new_incoming_fp,
        )

        pos_a = unit_a.position
        pos_b = unit_b.position
        board = round_state.board
        board.remove_unit(unit_a.unit_id)
        board.remove_unit(unit_b.unit_id)
        board.place_unit(merged_unit, resolved_cell)

        vacated_cell = pos_b if resolved_cell == pos_a else pos_a
        session.record_event(
            round_number=round_state.round_number,
            event_type="UNIT_MERGED",
            player_side=side,
            payload={
                "source_unit_ids": [unit_a.unit_id, unit_b.unit_id],
                "merged_unit_id": merged_unit.unit_id,
                "unit_type": merged_unit.unit_type.value,
                "new_tier": int(new_tier),
                "specialization": specialization.value,
                "survivor_cell": resolved_cell.to_dict(),
                "vacated_cell": vacated_cell.to_dict() if vacated_cell is not None else None,
                "new_max_hp": new_max_hp,
                "new_current_hp": new_current_hp,
                "new_damage": new_damage,
                "new_attack_interval_ms": new_interval_ms,
                "incoming_damage_mult_fp": new_incoming_fp,
            },
        )
        return merged_unit
