"""Centralized axial hexagonal coordinate system and grid utilities.

Conventions (matching docs/HEX_GRID_SPECIFICATION.md and Godot HexGridUtility):
- Pointy-topped hexagons with axial coordinates (q, r) and implicit s = -q - r.
- 9x9 rectangular hex grid (81 total cells): r in -4..4, col in -4..4 where q = col - (r // 2).
- Divided into nine 3x3 tactical sectors (sr in 0..2, sc in 0..2):
  * Player A exclusive (4 x 3x3 = 36 cells): corners (0,0), (0,2), (2,0), (2,2).
  * Player B exclusive (4 x 3x3 = 36 cells): edges (0,1), (1,0), (1,2), (2,1).
  * Common contested center (1 x 3x3 = 9 cells): center (1,1) available to both sides.
- Reversible 180-degree board reflection: (col, r) -> (-col, -r).
"""

from dataclasses import dataclass
from enum import Enum

from app.domain.enums import PlayerSide

BOARD_RADIUS: int = 4
GRID_DIM: int = 9
SECTOR_DIM: int = 3
TOTAL_BOARD_CELLS: int = 81
PLAYER_A_MAX_DEPLOY_R: int = 4
PLAYER_B_MIN_DEPLOY_R: int = -4
_PLAYER_A_SECTORS: frozenset[tuple[int, int]] = frozenset({(0, 0), (0, 2), (2, 0), (2, 2)})
_PLAYER_B_SECTORS: frozenset[tuple[int, int]] = frozenset({(0, 1), (1, 0), (1, 2), (2, 1)})
_COMMON_SECTOR: tuple[int, int] = (1, 1)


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
    def from_offset(col: int, row: int) -> HexCoordinate:
        """Convert centered offset (col in -4..4, row in -4..4) to axial HexCoordinate."""
        return HexCoordinate(q=col - (row // 2), r=row)

    @staticmethod
    def to_offset(coord: HexCoordinate) -> tuple[int, int]:
        """Convert axial HexCoordinate to centered offset (col, row)."""
        return (coord.q + (coord.r // 2), coord.r)

    @staticmethod
    def is_valid(coord: HexCoordinate) -> bool:
        """Return True iff coord lies inside the 9x9 (81-cell) hexagonal grid."""
        if abs(coord.r) > BOARD_RADIUS:
            return False
        col = coord.q + (coord.r // 2)
        return abs(col) <= BOARD_RADIUS

    @staticmethod
    def require_valid(coord: HexCoordinate) -> HexCoordinate:
        """Validate coord and raise ValueError if outside the 81-cell board."""
        if not HexGridUtility.is_valid(coord):
            raise ValueError(f"Coordinate ({coord.q}, {coord.r}) is outside the 9x9 hex board.")
        return coord

    @staticmethod
    def get_sector_coords(coord: HexCoordinate) -> tuple[int, int]:
        """Return (sector_row, sector_col) in 0..2 for a valid 9x9 coordinate."""
        HexGridUtility.require_valid(coord)
        col, row = HexGridUtility.to_offset(coord)
        sr = (row + BOARD_RADIUS) // SECTOR_DIM
        sc = (col + BOARD_RADIUS) // SECTOR_DIM
        return (sr, sc)

    @staticmethod
    def get_sector_owner(coord: HexCoordinate) -> str:
        """Return 'A', 'B', or 'COMMON' identifying which 3x3 sector owns coord."""
        sector = HexGridUtility.get_sector_coords(coord)
        if sector == _COMMON_SECTOR:
            return "COMMON"
        if sector in _PLAYER_A_SECTORS:
            return "A"
        return "B"

    @staticmethod
    def is_common_zone(coord: HexCoordinate) -> bool:
        """Return True iff coord belongs to the shared center 3x3 sector."""
        return (
            HexGridUtility.is_valid(coord)
            and HexGridUtility.get_sector_coords(coord) == _COMMON_SECTOR
        )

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
        """Enumerate all 81 valid 9x9 board coordinates deterministically by (r, col)."""
        coords: list[HexCoordinate] = []
        for r in range(-BOARD_RADIUS, BOARD_RADIUS + 1):
            for col in range(-BOARD_RADIUS, BOARD_RADIUS + 1):
                coords.append(HexGridUtility.from_offset(col, r))
        return tuple(coords)

    @staticmethod
    def row_coordinates(r: int) -> tuple[HexCoordinate, ...]:
        """Return all valid coordinates in row r ordered by ascending q."""
        if abs(r) > BOARD_RADIUS:
            return ()
        return tuple(
            HexGridUtility.from_offset(col, r) for col in range(-BOARD_RADIUS, BOARD_RADIUS + 1)
        )

    @staticmethod
    def rotate_180(coord: HexCoordinate) -> HexCoordinate:
        """Apply reversible 180-degree board reflection on the 9x9 offset grid."""
        HexGridUtility.require_valid(coord)
        col, row = HexGridUtility.to_offset(coord)
        return HexGridUtility.from_offset(-col, -row)

    @staticmethod
    def to_player_view(coord: HexCoordinate, _side: PlayerSide) -> HexCoordinate:
        """Canonical coordinates keep fixed checkerboard sector orientation on the 9x9 board."""
        return HexGridUtility.require_valid(coord)

    @staticmethod
    def from_player_view(view_coord: HexCoordinate, _side: PlayerSide) -> HexCoordinate:
        """Canonical coordinates map directly back on the 9x9 checkerboard sector board."""
        return HexGridUtility.require_valid(view_coord)

    @staticmethod
    def is_in_deployment_zone(coord: HexCoordinate, side: PlayerSide) -> bool:
        """Return True iff coord is in side's 4 exclusive 3x3 sectors or the shared center 3x3."""
        if not HexGridUtility.is_valid(coord):
            return False
        owner = HexGridUtility.get_sector_owner(coord)
        return owner == side.value or owner == "COMMON"

    @staticmethod
    def deployment_zone(side: PlayerSide) -> tuple[HexCoordinate, ...]:
        """Return all 45 valid deployment coordinates (36 exclusive + 9 common) for side."""
        return tuple(
            coord
            for coord in HexGridUtility.all_coordinates()
            if HexGridUtility.is_in_deployment_zone(coord, side)
        )
