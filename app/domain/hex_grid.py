"""Centralized axial hexagonal coordinate system and grid utilities.

Conventions (matching docs/HEX_GRID_SPECIFICATION.md and Godot HexGridUtility):
- Pointy-topped hexagons with axial coordinates (q, r) and implicit s = -q - r.
- Radius 3 board containing exactly 37 valid cells: max(|q|, |r|, |q + r|) <= 3.
- Row counts for r in -3..3 are 4, 5, 6, 7, 6, 5, 4.
- Player A deployment zone: r <= -2 (9 cells).
- Player B deployment zone: r >= 2 (9 cells).
- 180-degree player perspective rotation: (q, r) -> (-q, -r).
"""

from dataclasses import dataclass
from enum import Enum

from app.domain.enums import PlayerSide

BOARD_RADIUS: int = 3
TOTAL_BOARD_CELLS: int = 37
PLAYER_A_MAX_DEPLOY_R: int = -2
PLAYER_B_MIN_DEPLOY_R: int = 2


class HexDirection(Enum):
    """Six canonical axial neighbor directions (equal movement cost)."""

    EAST = (1, 0)
    WEST = (-1, 0)
    SOUTH_EAST = (0, 1)
    NORTH_WEST = (0, -1)
    NORTH_EAST = (1, -1)
    SOUTH_WEST = (-1, 1)

    @property
    def dq(self) -> int:
        return self.value[0]

    @property
    def dr(self) -> int:
        return self.value[1]


CANONICAL_DIRECTIONS: tuple[HexDirection, ...] = (
    HexDirection.EAST,
    HexDirection.WEST,
    HexDirection.SOUTH_EAST,
    HexDirection.NORTH_WEST,
    HexDirection.NORTH_EAST,
    HexDirection.SOUTH_WEST,
)


@dataclass(frozen=True, order=True)
class HexCoordinate:
    """Immutable integer axial coordinate (q, r) on the hexagonal grid."""

    q: int
    r: int

    def __post_init__(self) -> None:
        if isinstance(self.q, bool) or isinstance(self.r, bool):
            raise TypeError("HexCoordinate q and r must be integers, not bool.")
        if not isinstance(self.q, int) or not isinstance(self.r, int):
            raise TypeError("HexCoordinate q and r must be integers.")

    @property
    def s(self) -> int:
        """Implicit cube z/s coordinate satisfying q + r + s = 0."""
        return -self.q - self.r

    def translated(self, dq: int, dr: int) -> "HexCoordinate":
        """Return a new HexCoordinate shifted by (dq, dr)."""
        return HexCoordinate(self.q + dq, self.r + dr)

    def to_tuple(self) -> tuple[int, int]:
        return (self.q, self.r)

    def to_dict(self) -> dict[str, int]:
        return {"q": self.q, "r": self.r}

    @classmethod
    def from_dict(cls, data: dict[str, int]) -> "HexCoordinate":
        return cls(q=int(data["q"]), r=int(data["r"]))


class HexGridUtility:
    """Pure, stateless hexagonal grid math and boundary rules."""

    RADIUS: int = BOARD_RADIUS

    @staticmethod
    def is_valid(coord: HexCoordinate) -> bool:
        """Return True iff coord lies inside the radius-3 hexagonal board."""
        return max(abs(coord.q), abs(coord.r), abs(coord.q + coord.r)) <= BOARD_RADIUS

    @staticmethod
    def require_valid(coord: HexCoordinate) -> HexCoordinate:
        """Validate coord and raise ValueError if outside the 37-cell board."""
        if not HexGridUtility.is_valid(coord):
            raise ValueError(f"Coordinate ({coord.q}, {coord.r}) is outside the radius-3 board.")
        return coord

    @staticmethod
    def distance(a: HexCoordinate, b: HexCoordinate) -> int:
        """Compute axial hexagonal distance between two coordinates."""
        dq = a.q - b.q
        dr = a.r - b.r
        return (abs(dq) + abs(dr) + abs(dq + dr)) // 2

    @staticmethod
    def is_adjacent(a: HexCoordinate, b: HexCoordinate) -> bool:
        """Return True iff two valid coordinates have hex distance exactly 1."""
        return HexGridUtility.distance(a, b) == 1

    @staticmethod
    def neighbors(coord: HexCoordinate) -> list[HexCoordinate]:
        """Return valid neighboring coordinates in canonical direction order."""
        HexGridUtility.require_valid(coord)
        result: list[HexCoordinate] = []
        for direction in CANONICAL_DIRECTIONS:
            candidate = coord.translated(direction.dq, direction.dr)
            if HexGridUtility.is_valid(candidate):
                result.append(candidate)
        return result

    @staticmethod
    def all_coordinates() -> tuple[HexCoordinate, ...]:
        """Enumerate all 37 valid board coordinates deterministically by (r, q)."""
        coords: list[HexCoordinate] = []
        for r in range(-BOARD_RADIUS, BOARD_RADIUS + 1):
            q_min = max(-BOARD_RADIUS, -BOARD_RADIUS - r)
            q_max = min(BOARD_RADIUS, BOARD_RADIUS - r)
            for q in range(q_min, q_max + 1):
                coords.append(HexCoordinate(q=q, r=r))
        return tuple(coords)

    @staticmethod
    def row_coordinates(r: int) -> tuple[HexCoordinate, ...]:
        """Return all valid coordinates in row r ordered by ascending q."""
        if abs(r) > BOARD_RADIUS:
            return ()
        q_min = max(-BOARD_RADIUS, -BOARD_RADIUS - r)
        q_max = min(BOARD_RADIUS, BOARD_RADIUS - r)
        return tuple(HexCoordinate(q=q, r=r) for q in range(q_min, q_max + 1))

    @staticmethod
    def rotate_180(coord: HexCoordinate) -> HexCoordinate:
        """Apply 180-degree axial perspective transformation (q, r) -> (-q, -r)."""
        HexGridUtility.require_valid(coord)
        return HexCoordinate(q=-coord.q, r=-coord.r)

    @staticmethod
    def to_player_view(coord: HexCoordinate, side: PlayerSide) -> HexCoordinate:
        """Transform canonical board coordinate into player-perspective view coordinate."""
        if side == PlayerSide.B:
            return HexGridUtility.rotate_180(coord)
        return HexGridUtility.require_valid(coord)

    @staticmethod
    def from_player_view(view_coord: HexCoordinate, side: PlayerSide) -> HexCoordinate:
        """Transform player-perspective view coordinate back into canonical board coordinate."""
        if side == PlayerSide.B:
            return HexGridUtility.rotate_180(view_coord)
        return HexGridUtility.require_valid(view_coord)

    @staticmethod
    def is_in_deployment_zone(coord: HexCoordinate, side: PlayerSide) -> bool:
        """Return True iff coord is valid and belongs to the given player's deployment zone."""
        if not HexGridUtility.is_valid(coord):
            return False
        if side == PlayerSide.A:
            return coord.r <= PLAYER_A_MAX_DEPLOY_R
        return coord.r >= PLAYER_B_MIN_DEPLOY_R

    @staticmethod
    def deployment_zone(side: PlayerSide) -> tuple[HexCoordinate, ...]:
        """Return all 9 valid deployment coordinates for the given player side."""
        return tuple(
            coord
            for coord in HexGridUtility.all_coordinates()
            if HexGridUtility.is_in_deployment_zone(coord, side)
        )
