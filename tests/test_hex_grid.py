"""Comprehensive unit tests for Gridfront axial hexagonal grid rules."""

import pytest

from app.domain import (
    BOARD_RADIUS,
    CANONICAL_DIRECTIONS,
    OBJECTIVE_COORDINATES,
    TOTAL_BOARD_CELLS,
    HexCoordinate,
    HexDirection,
    HexGridUtility,
    ObjectiveId,
    PlayerSide,
)


def test_board_contains_exact_81_unique_cells() -> None:
    coords = HexGridUtility.all_coordinates()
    assert len(coords) == TOTAL_BOARD_CELLS == 81
    assert len(set(coords)) == 81


def test_exact_nine_by_nine_row_distribution() -> None:
    total = 0
    for r in range(-4, 5):
        row = HexGridUtility.row_coordinates(r)
        assert len(row) == 9
        assert all(c.r == r and HexGridUtility.is_valid(c) for c in row)
        total += len(row)
    assert total == 81
    assert HexGridUtility.row_coordinates(-5) == ()
    assert HexGridUtility.row_coordinates(5) == ()


def test_coordinate_validity_boundaries() -> None:
    # Brute-force bounding offset box [-6, 6] x [-6, 6]
    valid_from_scan: set[HexCoordinate] = set()
    for row in range(-6, 7):
        for col in range(-6, 7):
            coord = HexGridUtility.from_offset(col, row)
            expected = abs(row) <= BOARD_RADIUS and abs(col) <= BOARD_RADIUS
            assert HexGridUtility.is_valid(coord) is expected
            if expected:
                valid_from_scan.add(coord)
    assert valid_from_scan == set(HexGridUtility.all_coordinates())

    # Specific boundary invalid cases
    invalid_samples = [
        HexCoordinate(6, 0),
        HexCoordinate(-6, 0),
        HexCoordinate(0, 5),
        HexCoordinate(0, -5),
        HexCoordinate(7, -4),
    ]
    for bad in invalid_samples:
        assert HexGridUtility.is_valid(bad) is False
        with pytest.raises(ValueError):
            HexGridUtility.require_valid(bad)
        with pytest.raises(ValueError):
            HexGridUtility.neighbors(bad)


def test_coordinate_rejects_non_int_and_bool() -> None:
    with pytest.raises(TypeError):
        HexCoordinate(True, 0)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        HexCoordinate(0, 1.5)  # type: ignore[arg-type]


def test_six_canonical_directions_and_neighbor_counts() -> None:
    expected_deltas = {(1, 0), (-1, 0), (0, 1), (0, -1), (1, -1), (-1, 1)}
    assert {d.value for d in CANONICAL_DIRECTIONS} == expected_deltas
    assert len(HexDirection) == 6

    center_neighbors = HexGridUtility.neighbors(HexCoordinate(0, 0))
    assert len(center_neighbors) == 6
    assert [(c.q, c.r) for c in center_neighbors] == [
        (1, 0),
        (-1, 0),
        (0, 1),
        (0, -1),
        (1, -1),
        (-1, 1),
    ]

    assert len(HexGridUtility.neighbors(HexGridUtility.from_offset(-4, -4))) == 2
    assert len(HexGridUtility.neighbors(HexGridUtility.from_offset(4, 4))) == 3


def test_neighbor_symmetry_across_entire_board() -> None:
    for cell in HexGridUtility.all_coordinates():
        nbrs = HexGridUtility.neighbors(cell)
        assert 2 <= len(nbrs) <= 6
        for nbr in nbrs:
            assert HexGridUtility.is_valid(nbr)
            assert HexGridUtility.is_adjacent(cell, nbr)
            assert HexGridUtility.distance(cell, nbr) == 1
            assert cell in HexGridUtility.neighbors(nbr)


def test_hex_distance_properties_and_known_vectors() -> None:
    all_cells = HexGridUtility.all_coordinates()
    for a in all_cells:
        assert HexGridUtility.distance(a, a) == 0
        for b in all_cells:
            d_ab = HexGridUtility.distance(a, b)
            d_ba = HexGridUtility.distance(b, a)
            assert d_ab == d_ba
            assert 0 <= d_ab <= 12

    # Known shared parity vectors (must match Godot HexGridUtility tests)
    assert HexGridUtility.distance(HexCoordinate(-2, 0), HexCoordinate(2, 0)) == 4
    assert HexGridUtility.distance(HexCoordinate(-2, 0), HexCoordinate(0, 0)) == 2
    assert HexGridUtility.distance(HexCoordinate(1, -1), HexCoordinate(-1, 1)) == 2
    assert HexGridUtility.distance(HexCoordinate(-1, 0), HexCoordinate(-2, 0)) == 1
    assert HexGridUtility.distance(HexCoordinate(-1, 0), HexCoordinate(0, 0)) == 1


def test_objectives_are_valid_and_symmetrical() -> None:
    assert OBJECTIVE_COORDINATES[ObjectiveId.LEFT] == HexCoordinate(-2, 0)
    assert OBJECTIVE_COORDINATES[ObjectiveId.CENTER] == HexCoordinate(0, 0)
    assert OBJECTIVE_COORDINATES[ObjectiveId.RIGHT] == HexCoordinate(2, 0)
    for coord in OBJECTIVE_COORDINATES.values():
        assert HexGridUtility.is_valid(coord)
    assert (
        HexGridUtility.rotate_180(OBJECTIVE_COORDINATES[ObjectiveId.LEFT])
        == OBJECTIVE_COORDINATES[ObjectiveId.RIGHT]
    )
    assert (
        HexGridUtility.rotate_180(OBJECTIVE_COORDINATES[ObjectiveId.CENTER])
        == OBJECTIVE_COORDINATES[ObjectiveId.CENTER]
    )


def test_deployment_zones_and_symmetry() -> None:
    zone_a = HexGridUtility.deployment_zone(PlayerSide.A)
    zone_b = HexGridUtility.deployment_zone(PlayerSide.B)
    # 4 exclusive 3x3 sectors (36) + 1 common 3x3 sector (9) = 45 cells each
    assert len(zone_a) == 45
    assert len(zone_b) == 45

    excl_a = {c for c in zone_a if HexGridUtility.get_sector_owner(c) == "A"}
    excl_b = {c for c in zone_b if HexGridUtility.get_sector_owner(c) == "B"}
    common = {c for c in HexGridUtility.all_coordinates() if HexGridUtility.is_common_zone(c)}
    assert len(excl_a) == 36
    assert len(excl_b) == 36
    assert len(common) == 9
    assert excl_a.isdisjoint(excl_b)
    assert common <= set(zone_a) and common <= set(zone_b)


def test_player_side_rotation_is_reversible_and_valid() -> None:
    for coord in HexGridUtility.all_coordinates():
        rotated = HexGridUtility.rotate_180(coord)
        assert HexGridUtility.is_valid(rotated)
        assert HexGridUtility.rotate_180(rotated) == coord

        view_a = HexGridUtility.to_player_view(coord, PlayerSide.A)
        view_b = HexGridUtility.to_player_view(coord, PlayerSide.B)
        assert view_a == coord
        assert view_b == coord
        assert HexGridUtility.from_player_view(view_a, PlayerSide.A) == coord
        assert HexGridUtility.from_player_view(view_b, PlayerSide.B) == coord
