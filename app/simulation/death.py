"""Deterministic simultaneous death resolution system."""

from app.simulation.models import CombatState


class DeathSystem:
    """Marks zero-HP units dead, clears board occupancy, and emits UnitDied events."""

    def process_deaths(self, state: CombatState) -> list[str]:
        """Process all units reaching <= 0 HP in deterministic unit_id order."""
        newly_dead_ids: list[str] = []
        for unit_id in sorted(state.units.keys()):
            unit = state.units[unit_id]
            if unit.alive and unit.stats.current_hp <= 0:
                unit.alive = False
                unit.stats.current_hp = 0
                unit.current_target_id = None
                newly_dead_ids.append(unit_id)

                if state.board.has_cell(unit.position):
                    cell = state.board.get_cell(unit.position)
                    if cell.occupant_unit_id == unit_id:
                        cell.occupant_unit_id = None
                if state.board.get_unit(unit_id) is not None:
                    state.board.remove_unit(unit_id)

                state.emit(
                    "UnitDied",
                    player_side=unit.owner_side,
                    unit_ids=(unit_id,),
                    coords=(unit.position,),
                    payload={
                        "unit_id": unit_id,
                        "owner_side": unit.owner_side.value,
                    },
                )

        if newly_dead_ids:
            dead_set = set(newly_dead_ids)
            for unit in state.units.values():
                if unit.current_target_id in dead_set:
                    unit.current_target_id = None

        return newly_dead_ids
