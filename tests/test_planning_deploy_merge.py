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

    # Valid Player A (sector (0,0)/(2,2)) and Player B (sector (2,1))
    u_a, _ = planning.deploy_unit(match, session, "player_a", 0, HexCoordinate(-1, -2))
    u_b, _ = planning.deploy_unit(match, session, "player_b", 0, HexCoordinate(0, 2))
    assert u_a.position == HexCoordinate(-1, -2)
    assert u_b.position == HexCoordinate(0, 2)

    # Player A cannot deploy inside Player B exclusive sectors ((0,1), (1,0), (1,2), (2,1))
    for bad_coord in (HexCoordinate(0, -2), HexCoordinate(-2, 0), HexCoordinate(0, 2)):
        with pytest.raises(PlanningValidationError) as exc_info:
            planning.deploy_unit(match, session, "player_a", 0, bad_coord)
        assert exc_info.value.code == "OUTSIDE_DEPLOYMENT_ZONE"

    # Player B cannot deploy in Player A exclusive sector (0,0)
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.deploy_unit(match, session, "player_b", 0, HexCoordinate(-1, -2))
    assert exc_info.value.code == "OUTSIDE_DEPLOYMENT_ZONE"

    # Invalid board coordinate rejected
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.deploy_unit(match, session, "player_a", 0, HexCoordinate(6, 0))
    assert exc_info.value.code == "INVALID_COORDINATE"

    # Occupied cell rejected
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.deploy_unit(match, session, "player_a", 0, HexCoordinate(-1, -2))
    assert exc_info.value.code == "CELL_OCCUPIED"


def test_repositioning_and_ownership_validation() -> None:
    match = _make_match()
    planning = PlanningPhaseService()
    session = planning.start_planning(match, "seed-reposition")

    u_a1, _ = planning.deploy_unit(match, session, "player_a", 0, HexCoordinate(-1, -2))
    u_a2, _ = planning.deploy_unit(match, session, "player_a", 0, HexCoordinate(-2, -2))

    # Valid reposition to empty legal cell in Player A sector
    moved = planning.reposition_unit(
        match, session, "player_a", u_a1.unit_id, HexCoordinate(-1, -3)
    )
    assert moved.position == HexCoordinate(-1, -3)
    assert match.current_round.board.is_occupied(HexCoordinate(-1, -2)) is False

    # Cannot reposition onto occupied cell
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.reposition_unit(match, session, "player_a", u_a1.unit_id, HexCoordinate(-2, -2))
    assert exc_info.value.code == "CELL_OCCUPIED"

    # Cannot reposition outside own deployment zone (into Player B's sector (0, -2))
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.reposition_unit(match, session, "player_a", u_a1.unit_id, HexCoordinate(0, -2))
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

    # Non-adjacent pair (distance 2) CAN stack-merge under Phase A rules
    g1, g2 = _place_direct_pair(
        match, UnitType.GUARDIAN, HexCoordinate(-1, -2), HexCoordinate(1, -2), PlayerSide.A, "na"
    )
    merged_non_adj = planning.merge_units(
        match,
        session,
        "player_a",
        g1.unit_id,
        g2.unit_id,
        UnitSpecialization.NONE,
        HexCoordinate(-1, -2),
    )
    assert merged_non_adj.tier == UnitTier.TIER_2

    # Tier mismatch (Tier-2 + Tier-1) must be rejected
    g_extra = Unit.create_tier1("extra_g", "player_a", PlayerSide.A, UnitType.GUARDIAN)
    match.current_round.board.place_unit(g_extra, HexCoordinate(1, -2))
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.merge_units(
            match,
            session,
            "player_a",
            merged_non_adj.unit_id,
            g_extra.unit_id,
            UnitSpecialization.NONE,
            HexCoordinate(-1, -2),
        )
    assert exc_info.value.code == "TIER_MISMATCH"

    # Different unit types
    r1 = Unit.create_tier1("diff_r", "player_a", PlayerSide.A, UnitType.RUNNER)
    match.current_round.board.place_unit(r1, HexCoordinate(0, -2))
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.merge_units(
            match,
            session,
            "player_a",
            g_extra.unit_id,
            r1.unit_id,
            UnitSpecialization.NONE,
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
            g_extra.unit_id,
            gb.unit_id,
            UnitSpecialization.NONE,
            HexCoordinate(1, -2),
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
            g_extra.unit_id,
            g3.unit_id,
            UnitSpecialization.DEFENSIVE,
            HexCoordinate(2, -2),
        )
    assert exc_info.value.code == "INVALID_SURVIVOR_CELL"

    # Tier-2 + Tier-2 merges into Tier-3, and Tier-3 cannot merge further
    merged_t2_b = planning.merge_units(
        match,
        session,
        "player_a",
        g_extra.unit_id,
        g3.unit_id,
        UnitSpecialization.NONE,
        HexCoordinate(0, -3),
    )
    assert merged_t2_b.tier == UnitTier.TIER_2

    merged_t3 = planning.merge_units(
        match,
        session,
        "player_a",
        merged_non_adj.unit_id,
        merged_t2_b.unit_id,
        UnitSpecialization.NONE,
        HexCoordinate(-1, -2),
    )
    assert merged_t3.tier == UnitTier.TIER_3
    assert merged_t3.max_hp == 432  # 180 * 2.40

    g4 = Unit.create_tier1("adj_g4", "player_a", PlayerSide.A, UnitType.GUARDIAN)
    match.current_round.board.place_unit(g4, HexCoordinate(1, -3))
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.merge_units(
            match,
            session,
            "player_a",
            merged_t3.unit_id,
            g4.unit_id,
            UnitSpecialization.NONE,
            HexCoordinate(-1, -2),
        )
    assert exc_info.value.code == "TIER_MISMATCH"

    # Two Tier-3 units cannot merge further
    g5_t3 = Unit.create_with_tier(
        unit_id="t3_b",
        owner_id="player_a",
        owner_side=PlayerSide.A,
        unit_type=UnitType.GUARDIAN,
        tier=UnitTier.TIER_3,
    )
    match.current_round.board.place_unit(g5_t3, HexCoordinate(2, -3))
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.merge_units(
            match,
            session,
            "player_a",
            merged_t3.unit_id,
            g5_t3.unit_id,
            UnitSpecialization.NONE,
            HexCoordinate(-1, -2),
        )
    assert exc_info.value.code == "INVALID_TIER"


def test_drop_to_stack_upgrade_and_five_unit_board_cap() -> None:
    from app.domain import Round

    match = _make_match()
    planning = PlanningPhaseService()
    session = planning.start_planning(match, "seed-stack-drop")

    # Pre-fill 5 Tier-1 units on Player A's board (at cap)
    offer = session.active_offers[PlayerSide.A]
    assert offer is not None
    offered_type = offer.options[0]

    coords = [
        HexCoordinate(-1, -2),
        HexCoordinate(-2, -2),
        HexCoordinate(-3, -2),
        HexCoordinate(-1, -3),
        HexCoordinate(-2, -3),
    ]
    for i, c in enumerate(coords):
        u = Unit.create_tier1(f"pre_{i}", "player_a", PlayerSide.A, offered_type)
        match.current_round.board.place_unit(u, c)

    # Deploying onto an empty cell must be rejected when board has 5 units
    with pytest.raises(PlanningValidationError) as cap_exc:
        planning.deploy_unit(match, session, "player_a", 0, HexCoordinate(-1, -4))
    assert cap_exc.value.code == "MAX_BOARD_UNITS_REACHED"

    # Dropping onto matching unit upgrades it to Tier 2 directly on that hex!
    upgraded, _ = planning.deploy_unit(match, session, "player_a", 0, HexCoordinate(-1, -2))
    assert upgraded.tier == UnitTier.TIER_2
    assert upgraded.position == HexCoordinate(-1, -2)
    assert len(match.current_round.board.units_for_side(PlayerSide.A)) == 5

    # Round carry-over preserves units at full HP onto Round 2..5
    upgraded.current_hp = 10
    r2 = Round.create(2, previous_board=match.current_round.board).state
    carried = r2.board.get_unit(upgraded.unit_id)
    assert carried is not None
    assert carried.tier == UnitTier.TIER_2
    assert carried.current_hp == carried.max_hp


def test_swap_units_and_rejections() -> None:
    match = _make_match()
    planning = PlanningPhaseService()
    session = planning.start_planning(match, "seed-swap")

    ua, _ = planning.deploy_unit(match, session, "player_a", 0, HexCoordinate(-1, -2))
    ub, _ = planning.deploy_unit(match, session, "player_a", 1, HexCoordinate(-2, -2))
    uc, _ = planning.deploy_unit(match, session, "player_b", 0, HexCoordinate(0, 2))

    swapped_a, swapped_b = planning.swap_units(
        match, session, "player_a", ua.unit_id, ub.unit_id
    )
    assert swapped_a.position == HexCoordinate(-2, -2)
    assert swapped_b.position == HexCoordinate(-1, -2)
    assert match.current_round.board.get_unit_at(HexCoordinate(-2, -2)) is ua
    assert match.current_round.board.get_unit_at(HexCoordinate(-1, -2)) is ub

    with pytest.raises(PlanningValidationError) as same_exc:
        planning.swap_units(match, session, "player_a", ua.unit_id, ua.unit_id)
    assert same_exc.value.code == "SAME_UNIT"

    with pytest.raises(PlanningValidationError) as own_exc:
        planning.swap_units(match, session, "player_a", ua.unit_id, uc.unit_id)
    assert own_exc.value.code == "UNIT_NOT_OWNED"
