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


def test_board_contains_exact_37_unique_cells() -> None:
    coords = HexGridUtility.all_coordinates()
    assert len(coords) == TOTAL_BOARD_CELLS == 37
    assert len(set(coords)) == 37


def test_exact_seven_row_distribution() -> None:
    expected_counts = {
        -3: 4,
        -2: 5,
        -1: 6,
        0: 7,
        1: 6,
        2: 5,
        3: 4,
    }
    total = 0
    for r, expected_count in expected_counts.items():
        row = HexGridUtility.row_coordinates(r)
        assert len(row) == expected_count
        assert all(c.r == r and HexGridUtility.is_valid(c) for c in row)
        total += len(row)
    assert total == 37
    assert HexGridUtility.row_coordinates(-4) == ()
    assert HexGridUtility.row_coordinates(4) == ()


def test_coordinate_validity_boundaries() -> None:
    # Brute-force bounding box [-5, 5] x [-5, 5]
    valid_from_scan: set[HexCoordinate] = set()
    for q in range(-5, 6):
        for r in range(-5, 6):
            coord = HexCoordinate(q, r)
            expected = max(abs(q), abs(r), abs(q + r)) <= BOARD_RADIUS
            assert HexGridUtility.is_valid(coord) is expected
            if expected:
                valid_from_scan.add(coord)
    assert valid_from_scan == set(HexGridUtility.all_coordinates())

    # Specific boundary invalid cases
    invalid_samples = [
        HexCoordinate(4, 0),
        HexCoordinate(-4, 0),
        HexCoordinate(0, 4),
        HexCoordinate(0, -4),
        HexCoordinate(3, 1),
        HexCoordinate(-3, -1),
        HexCoordinate(2, 2),
        HexCoordinate(-2, -2),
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

    # Six corners have exactly 3 valid neighbors
    corners = [
        HexCoordinate(3, 0),
        HexCoordinate(0, 3),
        HexCoordinate(-3, 3),
        HexCoordinate(-3, 0),
        HexCoordinate(0, -3),
        HexCoordinate(3, -3),
    ]
    for corner in corners:
        assert len(HexGridUtility.neighbors(corner)) == 3

    # Non-corner perimeter edge cells have exactly 4 valid neighbors
    non_corner_edges = [
        HexCoordinate(1, -3),
        HexCoordinate(2, -3),
        HexCoordinate(3, -2),
        HexCoordinate(-1, 3),
    ]
    for edge in non_corner_edges:
        assert len(HexGridUtility.neighbors(edge)) == 4


def test_neighbor_symmetry_across_entire_board() -> None:
    for cell in HexGridUtility.all_coordinates():
        nbrs = HexGridUtility.neighbors(cell)
        assert 3 <= len(nbrs) <= 6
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
            assert 0 <= d_ab <= 6

    # Known shared parity vectors (must match Godot HexGridUtility tests)
    assert HexGridUtility.distance(HexCoordinate(-2, 0), HexCoordinate(2, 0)) == 4
    assert HexGridUtility.distance(HexCoordinate(-2, 0), HexCoordinate(0, 0)) == 2
    assert HexGridUtility.distance(HexCoordinate(1, -1), HexCoordinate(-1, 1)) == 2
    assert HexGridUtility.distance(HexCoordinate(3, -3), HexCoordinate(-3, 3)) == 6
    assert HexGridUtility.distance(HexCoordinate(0, -3), HexCoordinate(0, 3)) == 6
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
    assert len(zone_a) == 9
    assert len(zone_b) == 9
    assert set(zone_a).isdisjoint(set(zone_b))
    assert all(c.r <= -2 for c in zone_a)
    assert all(c.r >= 2 for c in zone_b)

    # Objective row r=0 and adjacent rows r=-1, r=1 are outside both deployment zones
    for obj_coord in OBJECTIVE_COORDINATES.values():
        assert not HexGridUtility.is_in_deployment_zone(obj_coord, PlayerSide.A)
        assert not HexGridUtility.is_in_deployment_zone(obj_coord, PlayerSide.B)

    # Rotating every Player A deployment cell produces Player B's zone
    assert {HexGridUtility.rotate_180(c) for c in zone_a} == set(zone_b)


def test_player_side_rotation_is_reversible_and_valid() -> None:
    for coord in HexGridUtility.all_coordinates():
        rotated = HexGridUtility.rotate_180(coord)
        assert HexGridUtility.is_valid(rotated)
        assert HexGridUtility.rotate_180(rotated) == coord

        view_a = HexGridUtility.to_player_view(coord, PlayerSide.A)
        assert view_a == coord
        assert HexGridUtility.from_player_view(view_a, PlayerSide.A) == coord

        view_b = HexGridUtility.to_player_view(coord, PlayerSide.B)
        assert view_b == HexCoordinate(-coord.q, -coord.r)
        assert HexGridUtility.from_player_view(view_b, PlayerSide.B) == coord
