"""Hexagonal battlefield, cells, objectives, and unit occupancy domain models."""

from dataclasses import dataclass
from typing import Any

from app.domain.enums import ObjectiveControlState, ObjectiveId, PlayerSide
from app.domain.hex_grid import HexCoordinate, HexGridUtility
from app.domain.units import Unit

OBJECTIVE_COORDINATES: dict[ObjectiveId, HexCoordinate] = {
    ObjectiveId.LEFT: HexCoordinate(-2, 0),
    ObjectiveId.CENTER: HexCoordinate(0, 0),
    ObjectiveId.RIGHT: HexCoordinate(2, 0),
}

COORDINATE_TO_OBJECTIVE: dict[HexCoordinate, ObjectiveId] = {
    coord: obj_id for obj_id, coord in OBJECTIVE_COORDINATES.items()
}


@dataclass(frozen=True)
class Objective:
    """Static definition of a strategic battlefield objective."""

    objective_id: ObjectiveId
    coordinate: HexCoordinate


@dataclass
class ObjectiveState:
    """Dynamic control and scoring timer state for a battlefield objective."""

    objective: Objective
    control_state: ObjectiveControlState = ObjectiveControlState.NEUTRAL
    owner_side: PlayerSide | None = None
    control_ticks: int = 0

    @property
    def objective_id(self) -> ObjectiveId:
        return self.objective.objective_id

    @property
    def coordinate(self) -> HexCoordinate:
        return self.objective.coordinate

    def to_dict(self) -> dict[str, Any]:
        return {
            "objective_id": self.objective_id.value,
            "coordinate": self.coordinate.to_dict(),
            "control_state": self.control_state.value,
            "owner_side": self.owner_side.value if self.owner_side is not None else None,
            "control_ticks": self.control_ticks,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ObjectiveState":
        obj_id = ObjectiveId(data["objective_id"])
        coord = HexCoordinate.from_dict(data["coordinate"])
        owner_raw = data.get("owner_side")
        return cls(
            objective=Objective(objective_id=obj_id, coordinate=coord),
            control_state=ObjectiveControlState(data["control_state"]),
            owner_side=PlayerSide(owner_raw) if owner_raw is not None else None,
            control_ticks=int(data["control_ticks"]),
        )


@dataclass
class HexCell:
    """Represents one playable cell on the 37-hex battlefield."""

    coordinate: HexCoordinate
    objective_id: ObjectiveId | None = None
    occupant_unit_id: str | None = None

    @property
    def is_occupied(self) -> bool:
        return self.occupant_unit_id is not None

    @property
    def is_objective(self) -> bool:
        return self.objective_id is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "coordinate": self.coordinate.to_dict(),
            "objective_id": self.objective_id.value if self.objective_id is not None else None,
            "occupant_unit_id": self.occupant_unit_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "HexCell":
        obj_raw = data.get("objective_id")
        return cls(
            coordinate=HexCoordinate.from_dict(data["coordinate"]),
            objective_id=ObjectiveId(obj_raw) if obj_raw is not None else None,
            occupant_unit_id=data.get("occupant_unit_id"),
        )


class HexBoard:
    """Programmatically generated 37-cell hexagonal battlefield with unit occupancy."""

    def __init__(self) -> None:
        self._cells: dict[HexCoordinate, HexCell] = {
            coord: HexCell(
                coordinate=coord,
                objective_id=COORDINATE_TO_OBJECTIVE.get(coord),
            )
            for coord in HexGridUtility.all_coordinates()
        }
        self._objectives: dict[ObjectiveId, ObjectiveState] = {
            obj_id: ObjectiveState(objective=Objective(objective_id=obj_id, coordinate=coord))
            for obj_id, coord in OBJECTIVE_COORDINATES.items()
        }
        self._units: dict[str, Unit] = {}

    @property
    def cell_count(self) -> int:
        return len(self._cells)

    @property
    def cells(self) -> dict[HexCoordinate, HexCell]:
        return self._cells

    @property
    def objectives(self) -> dict[ObjectiveId, ObjectiveState]:
        return self._objectives

    @property
    def units(self) -> dict[str, Unit]:
        return self._units

    def has_cell(self, coord: HexCoordinate) -> bool:
        return coord in self._cells

    def get_cell(self, coord: HexCoordinate) -> HexCell:
        if coord not in self._cells:
            raise ValueError(f"Coordinate ({coord.q}, {coord.r}) does not exist on HexBoard.")
        return self._cells[coord]

    def is_occupied(self, coord: HexCoordinate) -> bool:
        return self.get_cell(coord).is_occupied

    def is_legal_deployment_cell(self, coord: HexCoordinate, side: PlayerSide) -> bool:
        """Return True iff coord is in the player's deployment zone and currently empty."""
        return (
            HexGridUtility.is_in_deployment_zone(coord, side)
            and self.has_cell(coord)
            and not self.is_occupied(coord)
        )

    def place_unit(self, unit: Unit, coord: HexCoordinate) -> None:
        """Place unit on an unoccupied board cell and synchronize occupancy state."""
        cell = self.get_cell(coord)
        if unit.unit_id in self._units:
            raise ValueError(f"Unit '{unit.unit_id}' is already placed on the board.")
        if cell.is_occupied:
            raise ValueError(
                f"Cell ({coord.q}, {coord.r}) is already occupied by '{cell.occupant_unit_id}'."
            )
        cell.occupant_unit_id = unit.unit_id
        unit.position = coord
        self._units[unit.unit_id] = unit

    def remove_unit(self, unit_id: str) -> Unit:
        """Remove a unit from the board and clear its cell occupancy."""
        if unit_id not in self._units:
            raise KeyError(f"Unit '{unit_id}' is not on the board.")
        unit = self._units.pop(unit_id)
        if unit.position is not None and unit.position in self._cells:
            cell = self._cells[unit.position]
            if cell.occupant_unit_id == unit_id:
                cell.occupant_unit_id = None
        unit.position = None
        return unit

    def move_unit(self, unit_id: str, destination: HexCoordinate) -> None:
        """Move an existing unit to an adjacent or target unoccupied cell."""
        if unit_id not in self._units:
            raise KeyError(f"Unit '{unit_id}' is not on the board.")
        dest_cell = self.get_cell(destination)
        if dest_cell.is_occupied:
            raise ValueError(
                f"Destination ({destination.q}, {destination.r}) is occupied "
                f"by '{dest_cell.occupant_unit_id}'."
            )
        unit = self._units[unit_id]
        if unit.position is not None:
            self._cells[unit.position].occupant_unit_id = None
        dest_cell.occupant_unit_id = unit_id
        unit.position = destination

    def get_unit(self, unit_id: str) -> Unit | None:
        return self._units.get(unit_id)

    def get_unit_at(self, coord: HexCoordinate) -> Unit | None:
        cell = self.get_cell(coord)
        if cell.occupant_unit_id is None:
            return None
        return self._units.get(cell.occupant_unit_id)

    def units_for_side(self, side: PlayerSide) -> list[Unit]:
        """Return units belonging to side in deterministic unit_id order."""
        return sorted(
            (unit for unit in self._units.values() if unit.owner_side == side),
            key=lambda u: u.unit_id,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "cells": [self._cells[c].to_dict() for c in HexGridUtility.all_coordinates()],
            "objectives": {
                obj_id.value: obj_state.to_dict() for obj_id, obj_state in self._objectives.items()
            },
            "units": [self._units[uid].to_dict() for uid in sorted(self._units.keys())],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "HexBoard":
        board = cls()
        for cell_data in data.get("cells", []):
            cell = HexCell.from_dict(cell_data)
            if cell.coordinate not in board._cells:
                raise ValueError(f"Invalid board cell coordinate: {cell.coordinate}")
            board._cells[cell.coordinate] = cell

        for obj_key, obj_data in data.get("objectives", {}).items():
            obj_id = ObjectiveId(obj_key)
            board._objectives[obj_id] = ObjectiveState.from_dict(obj_data)

        for unit_data in data.get("units", []):
            unit = Unit.from_dict(unit_data)
            board._units[unit.unit_id] = unit
            if unit.position is not None:
                cell = board.get_cell(unit.position)
                if cell.occupant_unit_id not in (None, unit.unit_id):
                    raise ValueError(
                        f"Occupancy conflict at ({unit.position.q}, {unit.position.r})."
                    )
                cell.occupant_unit_id = unit.unit_id

        return board
