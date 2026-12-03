"""Authoritative Tier-1 -> Tier-2 unit merging service."""

from app.domain import (
    FP_SCALE,
    HexCoordinate,
    Match,
    Unit,
    UnitSpecialization,
    UnitTier,
    get_unit_definition,
)
from app.services.formation_validator import (
    FormationValidator,
    PlanningSessionState,
    round_half_up,
)

# Specialization multipliers scaled by 100 for exact integer arithmetic.
_OFFENSIVE_HP_PCT = 125
_OFFENSIVE_DMG_PCT = 150
_OFFENSIVE_INTERVAL_PCT = 90
_OFFENSIVE_INCOMING_FP = FP_SCALE

_DEFENSIVE_HP_PCT = 170
_DEFENSIVE_DMG_PCT = 115
_DEFENSIVE_INTERVAL_PCT = 100
_DEFENSIVE_INCOMING_FP = 8_000


class MergeService:
    """Combines two identical adjacent Tier-1 units into one Tier-2 specialist."""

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
        """Validate and execute a Tier-1 -> Tier-2 unit merge."""
        round_state, player_state = FormationValidator.require_planning_and_unlocked(
            match, player_id
        )
        unit_a, unit_b = FormationValidator.validate_merge_request(
            match=match,
            player_id=player_id,
            unit_a_id=unit_a_id,
            unit_b_id=unit_b_id,
            specialization=specialization,
            survivor_cell=survivor_cell,
        )

        base_def = get_unit_definition(unit_a.unit_type)
        if specialization == UnitSpecialization.OFFENSIVE:
            new_max_hp = round_half_up(base_def.max_hp * _OFFENSIVE_HP_PCT, 100)
            new_damage = round_half_up(base_def.damage * _OFFENSIVE_DMG_PCT, 100)
            new_interval_ms = round_half_up(
                base_def.attack_interval_ms * _OFFENSIVE_INTERVAL_PCT, 100
            )
            new_incoming_fp = _OFFENSIVE_INCOMING_FP
        else:
            new_max_hp = round_half_up(base_def.max_hp * _DEFENSIVE_HP_PCT, 100)
            new_damage = round_half_up(base_def.damage * _DEFENSIVE_DMG_PCT, 100)
            new_interval_ms = round_half_up(
                base_def.attack_interval_ms * _DEFENSIVE_INTERVAL_PCT, 100
            )
            new_incoming_fp = _DEFENSIVE_INCOMING_FP

        # Average original health percentages using deterministic fixed-point basis points.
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
            tier=UnitTier.TIER_2,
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
        board.place_unit(merged_unit, survivor_cell)

        vacated_cell = pos_b if survivor_cell == pos_a else pos_a
        session.record_event(
            round_number=round_state.round_number,
            event_type="UNIT_MERGED",
            player_side=side,
            payload={
                "source_unit_ids": [unit_a.unit_id, unit_b.unit_id],
                "merged_unit_id": merged_unit.unit_id,
                "unit_type": merged_unit.unit_type.value,
                "specialization": specialization.value,
                "survivor_cell": survivor_cell.to_dict(),
                "vacated_cell": vacated_cell.to_dict() if vacated_cell is not None else None,
                "new_max_hp": new_max_hp,
                "new_current_hp": new_current_hp,
                "new_damage": new_damage,
                "new_attack_interval_ms": new_interval_ms,
                "incoming_damage_mult_fp": new_incoming_fp,
            },
        )
        return merged_unit
