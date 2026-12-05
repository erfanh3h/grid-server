"""Unit tests for Gridfront pure Python domain models (units, board, match, round)."""

import pytest

from app.domain import (
    OBJECTIVE_COORDINATES,
    RULESET_VERSION,
    TOTAL_BOARD_CELLS,
    UNIT_DEFINITIONS,
    HexBoard,
    HexCoordinate,
    Match,
    MatchMode,
    MatchStatus,
    ObjectiveControlState,
    ObjectiveId,
    Player,
    PlayerSide,
    RoundPhase,
    TacticalCommandType,
    Unit,
    UnitSpecialization,
    UnitTier,
    UnitType,
)


def test_centralized_unit_statistics_match_specification() -> None:
    assert RULESET_VERSION == "2.0.0"
    assert len(UNIT_DEFINITIONS) == 6

    expected = {
        UnitType.GUARDIAN: (180, 18, 1, 1250, 7000),
        UnitType.RUNNER: (80, 11, 1, 800, 13500),
        UnitType.RANGER: (95, 22, 3, 1500, 6500),
        UnitType.ARTILLERY: (110, 28, 2, 2000, 5500),
        UnitType.RELAY: (120, 8, 1, 1400, 6500),
        UnitType.DISRUPTOR: (100, 14, 2, 1300, 7000),
    }
    for unit_type, (hp, dmg, rng, interval_ms, speed_fp) in expected.items():
        defn = UNIT_DEFINITIONS[unit_type]
        assert defn.max_hp == hp
        assert defn.damage == dmg
        assert defn.attack_range == rng
        assert defn.attack_interval_ms == interval_ms
        assert defn.move_speed_fp == speed_fp


def test_hex_board_generation_and_objectives() -> None:
    board = HexBoard()
    assert board.cell_count == TOTAL_BOARD_CELLS == 81
    assert len(board.objectives) == 3

    for obj_id, coord in OBJECTIVE_COORDINATES.items():
        cell = board.get_cell(coord)
        assert cell.objective_id == obj_id
        obj_state = board.objectives[obj_id]
        assert obj_state.coordinate == coord
        assert obj_state.control_state == ObjectiveControlState.NEUTRAL
        assert obj_state.owner_side is None
        assert obj_state.control_ticks == 0


def test_board_unit_placement_occupancy_movement_and_removal() -> None:
    board = HexBoard()
    pos_a1 = HexCoordinate(-1, -2)
    pos_a2 = HexCoordinate(-2, -2)
    u1 = Unit.create_tier1("u_a1", "player_a", PlayerSide.A, UnitType.GUARDIAN)
    u2 = Unit.create_tier1("u_a2", "player_a", PlayerSide.A, UnitType.RUNNER)

    assert board.is_legal_deployment_cell(pos_a1, PlayerSide.A) is True
    assert board.is_legal_deployment_cell(pos_a1, PlayerSide.B) is False

    board.place_unit(u1, pos_a1)
    assert board.is_occupied(pos_a1) is True
    assert board.is_legal_deployment_cell(pos_a1, PlayerSide.A) is False
    assert board.get_unit_at(pos_a1) is u1
    assert u1.position == pos_a1

    # Cannot place a second unit onto an occupied cell
    with pytest.raises(ValueError, match="already occupied"):
        board.place_unit(u2, pos_a1)

    # Cannot place duplicate unit_id
    with pytest.raises(ValueError, match="already placed"):
        board.place_unit(u1, pos_a2)

    # Cannot place outside valid 81 cells
    with pytest.raises(ValueError, match="does not exist"):
        board.place_unit(u2, HexCoordinate(6, 0))

    # Move u1 to pos_a2
    board.move_unit("u_a1", pos_a2)
    assert board.is_occupied(pos_a1) is False
    assert board.is_occupied(pos_a2) is True
    assert u1.position == pos_a2

    # Remove u1
    removed = board.remove_unit("u_a1")
    assert removed is u1
    assert u1.position is None
    assert board.is_occupied(pos_a2) is False
    assert board.get_unit("u_a1") is None


def test_unit_ownership_and_serialization_roundtrip() -> None:
    unit = Unit.create_tier1(
        unit_id="u_1",
        owner_id="player_1",
        owner_side=PlayerSide.A,
        unit_type=UnitType.RANGER,
        position=HexCoordinate(1, -3),
    )
    assert unit.tier == UnitTier.TIER_1
    assert unit.specialization == UnitSpecialization.NONE
    assert unit.is_alive is True
    assert unit.validate_owner("player_1") is True
    assert unit.validate_owner("player_2") is False

    raw = unit.to_dict()
    restored = Unit.from_dict(raw)
    assert restored == unit


def test_match_round_and_board_serialization_roundtrip() -> None:
    pa = Player(public_id="uuid-a", display_name="Alice", mmr=1050)
    pb = Player(public_id="uuid-b", display_name="Bob", mmr=980)
    match = Match.create("match-1", MatchMode.RANKED, pa, pb)

    assert match.state.status == MatchStatus.IN_PROGRESS
    assert match.state.current_round_number == 1
    assert match.current_round.phase == RoundPhase.PLANNING
    assert match.get_player_state("uuid-a").selected_command == TacticalCommandType.OVERDRIVE

    with pytest.raises(PermissionError):
        match.get_player_state("intruder-id")

    unit_a = Unit.create_tier1("u_a", "uuid-a", PlayerSide.A, UnitType.RELAY)
    unit_b = Unit.create_tier1("u_b", "uuid-b", PlayerSide.B, UnitType.DISRUPTOR)
    match.current_round.board.place_unit(unit_a, HexCoordinate(0, -2))
    match.current_round.board.place_unit(unit_b, HexCoordinate(0, 2))

    serialized = match.to_dict()
    restored = Match.from_dict(serialized)
    assert restored.to_dict() == serialized
    assert restored.current_round.board.get_unit_at(HexCoordinate(0, -2)) == unit_a
    assert restored.current_round.board.get_unit_at(HexCoordinate(0, 2)) == unit_b
    assert (
        restored.current_round.board.objectives[ObjectiveId.CENTER].coordinate
        == HexCoordinate(0, 0)
    )
