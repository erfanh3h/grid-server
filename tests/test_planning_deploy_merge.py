"""Tests for authoritative deployment, repositioning, and merging (PROMPT 3)."""

import pytest

from app.domain import (
    FP_SCALE,
    HexCoordinate,
    Match,
    MatchMode,
    Player,
    PlayerSide,
    Unit,
    UnitSpecialization,
    UnitTier,
    UnitType,
    get_unit_definition,
)
from app.services import PlanningPhaseService, PlanningValidationError


def _make_match() -> Match:
    pa = Player(public_id="player_a", display_name="Alpha")
    pb = Player(public_id="player_b", display_name="Beta")
    return Match.create("match-deploy-1", MatchMode.RANKED, pa, pb)


def test_valid_deployments_and_zone_restrictions() -> None:
    match = _make_match()
    planning = PlanningPhaseService()
    session = planning.start_planning(match, "seed-zones")

    # Valid Player A (r <= -2) and Player B (r >= 2)
    u_a, _ = planning.deploy_unit(match, session, "player_a", 0, HexCoordinate(-1, -2))
    u_b, _ = planning.deploy_unit(match, session, "player_b", 0, HexCoordinate(1, 2))
    assert u_a.position == HexCoordinate(-1, -2)
    assert u_b.position == HexCoordinate(1, 2)

    # Player A cannot deploy in neutral row or Player B zone
    for bad_coord in (HexCoordinate(0, 0), HexCoordinate(0, -1), HexCoordinate(0, 2)):
        with pytest.raises(PlanningValidationError) as exc_info:
            planning.deploy_unit(match, session, "player_a", 0, bad_coord)
        assert exc_info.value.code == "OUTSIDE_DEPLOYMENT_ZONE"

    # Player B cannot deploy in Player A zone
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.deploy_unit(match, session, "player_b", 0, HexCoordinate(0, -3))
    assert exc_info.value.code == "OUTSIDE_DEPLOYMENT_ZONE"

    # Invalid board coordinate rejected
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.deploy_unit(match, session, "player_a", 0, HexCoordinate(4, -3))
    assert exc_info.value.code == "INVALID_COORDINATE"

    # Occupied cell rejected
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.deploy_unit(match, session, "player_a", 0, HexCoordinate(-1, -2))
    assert exc_info.value.code == "CELL_OCCUPIED"


def test_repositioning_and_ownership_validation() -> None:
    match = _make_match()
    planning = PlanningPhaseService()
    session = planning.start_planning(match, "seed-reposition")

    u_a1, _ = planning.deploy_unit(match, session, "player_a", 0, HexCoordinate(0, -2))
    u_a2, _ = planning.deploy_unit(match, session, "player_a", 0, HexCoordinate(1, -2))

    # Valid reposition to empty legal cell
    moved = planning.reposition_unit(match, session, "player_a", u_a1.unit_id, HexCoordinate(2, -3))
    assert moved.position == HexCoordinate(2, -3)
    assert match.current_round.board.is_occupied(HexCoordinate(0, -2)) is False

    # Cannot reposition onto occupied cell
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.reposition_unit(match, session, "player_a", u_a1.unit_id, HexCoordinate(1, -2))
    assert exc_info.value.code == "CELL_OCCUPIED"

    # Cannot reposition outside own deployment zone
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.reposition_unit(match, session, "player_a", u_a1.unit_id, HexCoordinate(0, 0))
    assert exc_info.value.code == "OUTSIDE_DEPLOYMENT_ZONE"

    # Cannot reposition opponent's unit
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.reposition_unit(match, session, "player_b", u_a2.unit_id, HexCoordinate(0, 2))
    assert exc_info.value.code == "UNIT_NOT_OWNED"


def _place_direct_pair(
    match: Match,
    unit_type: UnitType,
    pos1: HexCoordinate,
    pos2: HexCoordinate,
    side: PlayerSide = PlayerSide.A,
    unit_id_prefix: str = "test",
) -> tuple[Unit, Unit]:
    owner_id = "player_a" if side == PlayerSide.A else "player_b"
    u1 = Unit.create_tier1(f"{unit_id_prefix}_1", owner_id, side, unit_type)
    u2 = Unit.create_tier1(f"{unit_id_prefix}_2", owner_id, side, unit_type)
    match.current_round.board.place_unit(u1, pos1)
    match.current_round.board.place_unit(u2, pos2)
    return u1, u2


def test_offensive_and_defensive_merge_stats_and_survivor_cell() -> None:
    match = _make_match()
    planning = PlanningPhaseService()
    session = planning.start_planning(match, "seed-merge-stats")

    # Offensive Guardian merge: base HP=180, DMG=18, interval=1250ms
    # Offensive: HP=round(180*1.25)=225, DMG=round(18*1.50)=27, interval=round(1250*0.90)=1125
    g1, g2 = _place_direct_pair(
        match, UnitType.GUARDIAN, HexCoordinate(0, -2), HexCoordinate(1, -2), PlayerSide.A, "g"
    )
    merged_off = planning.merge_units(
        match,
        session,
        "player_a",
        g1.unit_id,
        g2.unit_id,
        UnitSpecialization.OFFENSIVE,
        HexCoordinate(1, -2),
    )
    assert merged_off.tier == UnitTier.TIER_2
    assert merged_off.specialization == UnitSpecialization.OFFENSIVE
    assert merged_off.max_hp == 225
    assert merged_off.current_hp == 225
    assert merged_off.damage == 27
    assert merged_off.attack_interval_ms == 1125
    assert merged_off.incoming_damage_mult_fp == FP_SCALE
    assert merged_off.position == HexCoordinate(1, -2)
    assert match.current_round.board.is_occupied(HexCoordinate(0, -2)) is False

    # Defensive Ranger merge: base HP=95, DMG=22, interval=1500ms
    # Defensive: HP=round_half_up(95*1.70=161.5)=162, DMG=round_half_up(22*1.15=25.3)=25
    r1, r2 = _place_direct_pair(
        match, UnitType.RANGER, HexCoordinate(0, -3), HexCoordinate(1, -3), PlayerSide.A, "r"
    )
    merged_def = planning.merge_units(
        match,
        session,
        "player_a",
        r1.unit_id,
        r2.unit_id,
        UnitSpecialization.DEFENSIVE,
        HexCoordinate(0, -3),
    )
    assert merged_def.tier == UnitTier.TIER_2
    assert merged_def.specialization == UnitSpecialization.DEFENSIVE
    assert merged_def.max_hp == 162  # 161.5 rounded half-up -> 162
    assert merged_def.current_hp == 162
    assert merged_def.damage == 25  # 25.3 -> 25
    assert merged_def.attack_interval_ms == get_unit_definition(UnitType.RANGER).attack_interval_ms
    assert merged_def.incoming_damage_mult_fp == 8_000
    assert merged_def.position == HexCoordinate(0, -3)
    assert match.current_round.board.is_occupied(HexCoordinate(1, -3)) is False


def test_merge_health_percentage_preservation_and_rounding() -> None:
    match = _make_match()
    planning = PlanningPhaseService()
    session = planning.start_planning(match, "seed-merge-hp")

    # Runner base HP = 80. u1 at 40/80 (50%), u2 at 80/80 (100%) -> avg = 75% (7500 bp)
    # Offensive Runner max_hp = 80 * 1.25 = 100 -> current_hp = 75
    u1, u2 = _place_direct_pair(
        match, UnitType.RUNNER, HexCoordinate(0, -2), HexCoordinate(1, -2), PlayerSide.A, "run"
    )
    u1.current_hp = 40
    merged = planning.merge_units(
        match,
        session,
        "player_a",
        u1.unit_id,
        u2.unit_id,
        UnitSpecialization.OFFENSIVE,
        HexCoordinate(0, -2),
    )
    assert merged.max_hp == 100
    assert merged.current_hp == 75

    # Odd rounding check: Artillery base HP = 110 -> Defensive max_hp = 187.
    # a1 at 1/110 (90 bp), a2 at 2/110 (181 bp) -> avg = 135 bp -> 187 * 135 / 10000 = 2.5245 -> 3
    a1, a2 = _place_direct_pair(
        match, UnitType.ARTILLERY, HexCoordinate(2, -2), HexCoordinate(3, -2), PlayerSide.A, "art"
    )
    a1.current_hp = 1
    a2.current_hp = 2
    merged_art = planning.merge_units(
        match,
        session,
        "player_a",
        a1.unit_id,
        a2.unit_id,
        UnitSpecialization.DEFENSIVE,
        HexCoordinate(2, -2),
    )
    assert merged_art.max_hp == 187
    assert merged_art.current_hp == 3


def test_merge_rejections_all_invalid_cases() -> None:
    match = _make_match()
    planning = PlanningPhaseService()
    session = planning.start_planning(match, "seed-merge-bad")

    # Non-adjacent pair (distance 2)
    g1, g2 = _place_direct_pair(
        match, UnitType.GUARDIAN, HexCoordinate(-1, -2), HexCoordinate(1, -2), PlayerSide.A, "na"
    )
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.merge_units(
            match,
            session,
            "player_a",
            g1.unit_id,
            g2.unit_id,
            UnitSpecialization.OFFENSIVE,
            HexCoordinate(-1, -2),
        )
    assert exc_info.value.code == "UNITS_NOT_ADJACENT"

    # Different unit types adjacent
    r1 = Unit.create_tier1("diff_r", "player_a", PlayerSide.A, UnitType.RUNNER)
    match.current_round.board.place_unit(r1, HexCoordinate(0, -2))
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.merge_units(
            match,
            session,
            "player_a",
            g1.unit_id,
            r1.unit_id,
            UnitSpecialization.OFFENSIVE,
            HexCoordinate(0, -2),
        )
    assert exc_info.value.code == "UNIT_TYPE_MISMATCH"

    # Different players
    gb = Unit.create_tier1("enemy_g", "player_b", PlayerSide.B, UnitType.GUARDIAN)
    match.current_round.board.place_unit(gb, HexCoordinate(0, 2))
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.merge_units(
            match,
            session,
            "player_a",
            g1.unit_id,
            gb.unit_id,
            UnitSpecialization.OFFENSIVE,
            HexCoordinate(-1, -2),
        )
    assert exc_info.value.code == "UNIT_NOT_OWNED"

    # Invalid survivor cell (not one of the two source positions)
    g3 = Unit.create_tier1("adj_g3", "player_a", PlayerSide.A, UnitType.GUARDIAN)
    match.current_round.board.place_unit(g3, HexCoordinate(0, -3))
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.merge_units(
            match,
            session,
            "player_a",
            g1.unit_id,
            g3.unit_id,
            UnitSpecialization.DEFENSIVE,
            HexCoordinate(2, -2),
        )
    assert exc_info.value.code == "INVALID_SURVIVOR_CELL"

    # Valid merge produces Tier-2 unit, which cannot be merged again
    merged_t2 = planning.merge_units(
        match,
        session,
        "player_a",
        g1.unit_id,
        g3.unit_id,
        UnitSpecialization.DEFENSIVE,
        HexCoordinate(0, -3),
    )
    g4 = Unit.create_tier1("adj_g4", "player_a", PlayerSide.A, UnitType.GUARDIAN)
    match.current_round.board.place_unit(g4, HexCoordinate(1, -3))
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.merge_units(
            match,
            session,
            "player_a",
            merged_t2.unit_id,
            g4.unit_id,
            UnitSpecialization.OFFENSIVE,
            HexCoordinate(0, -3),
        )
    assert exc_info.value.code == "INVALID_TIER"
