"""Deterministic A* hex pathfinding and fixed-point movement system."""

import heapq

from app.domain import (
    FP_SCALE,
    HexBoard,
    HexCoordinate,
    HexGridUtility,
    ObjectiveControlState,
)
from app.simulation.models import CombatState, CombatUnit


class MovementSystem:
    """Resolves deterministic A* pathfinding and hex-step movement for combat units."""

    @staticmethod
    def find_path(
        occupied: set[HexCoordinate],
        start: HexCoordinate,
        goal: HexCoordinate,
    ) -> list[HexCoordinate]:
        """Compute shortest deterministic path [next_step, ..., goal] avoiding occupied cells."""
        if not HexGridUtility.is_valid(start) or not HexGridUtility.is_valid(goal):
            return []
        if start == goal:
            return []
        if goal in occupied:
            return []

        # Heap entries: (f_cost, h_cost, q, r, coord)
        open_heap: list[tuple[int, int, int, int, HexCoordinate]] = []
        h0 = HexGridUtility.distance(start, goal)
        heapq.heappush(open_heap, (h0, h0, start.q, start.r, start))

        g_score: dict[HexCoordinate, int] = {start: 0}
        came_from: dict[HexCoordinate, HexCoordinate] = {}
        closed: set[HexCoordinate] = set()

        while open_heap:
            _, _, _, _, current = heapq.heappop(open_heap)
            if current in closed:
                continue
            if current == goal:
                path: list[HexCoordinate] = []
                node = goal
                while node != start:
                    path.append(node)
                    node = came_from[node]
                path.reverse()
                return path

            closed.add(current)
            next_g = g_score[current] + 1
            for neighbor in HexGridUtility.neighbors(current):
                if neighbor in closed or neighbor in occupied:
                    continue
                if next_g < g_score.get(neighbor, 1_000_000):
                    g_score[neighbor] = next_g
                    came_from[neighbor] = current
                    h = HexGridUtility.distance(neighbor, goal)
                    heapq.heappush(
                        open_heap, (next_g + h, h, neighbor.q, neighbor.r, neighbor)
                    )

        return []

    @staticmethod
    def _has_enemy_in_range(unit: CombatUnit, alive_units: list[CombatUnit]) -> bool:
        for other in alive_units:
            if other.owner_side == unit.owner_side or not other.alive:
                continue
            if HexGridUtility.distance(unit.position, other.position) <= unit.stats.attack_range:
                return True
        return False

    @staticmethod
    def _select_destination_candidates(
        unit: CombatUnit,
        state: CombatState,
        occupied: set[HexCoordinate],
        alive_units: list[CombatUnit],
    ) -> list[HexCoordinate]:
        """Select strategic destination candidates (objectives first, then enemy attack spots)."""
        board = state.board
        enemies = sorted(
            (u for u in alive_units if u.owner_side != unit.owner_side),
            key=lambda u: (HexGridUtility.distance(unit.position, u.position), u.unit_id),
        )
        if not enemies:
            return []

        if state.config.enable_objectives:
            # Priority 1..4 for objectives per GAME_RULES.md §7
            neutral_objs = []
            enemy_objs = []
            contested_objs = []
            threatened_friendly = []
            for obj in board.objectives.values():
                if obj.control_state == ObjectiveControlState.NEUTRAL:
                    neutral_objs.append(obj)
                elif obj.control_state == ObjectiveControlState.CONTROLLED:
                    if obj.owner_side != unit.owner_side:
                        enemy_objs.append(obj)
                    else:
                        # Friendly controlled; check if any enemy is within distance 2 (approaching)
                        if any(
                            HexGridUtility.distance(e.position, obj.coordinate) <= 2
                            for e in enemies
                        ):
                            threatened_friendly.append(obj)
                elif obj.control_state == ObjectiveControlState.CONTESTED:
                    contested_objs.append(obj)

            for bucket in (neutral_objs, enemy_objs, contested_objs, threatened_friendly):
                if not bucket:
                    continue
                bucket.sort(
                    key=lambda o: (
                        HexGridUtility.distance(unit.position, o.coordinate),
                        o.objective_id.value,
                    )
                )
                for obj in bucket:
                    if unit.position == obj.coordinate:
                        return []  # Already holding top-priority objective
                    if obj.coordinate not in occupied:
                        return [obj.coordinate]
                    # If objective hex itself is occupied, pick closest free neighbor
                    free_neighbors = [
                        n for n in HexGridUtility.neighbors(obj.coordinate) if n not in occupied
                    ]
                    if free_neighbors:
                        free_neighbors.sort(
                            key=lambda c: (HexGridUtility.distance(unit.position, c), c.q, c.r)
                        )
                        return free_neighbors

        # Fallback: move toward closest reachable cell within attack_range of nearest enemy
        candidates: list[HexCoordinate] = []
        seen: set[HexCoordinate] = set()
        for enemy in enemies:
            for cell_coord in HexGridUtility.all_coordinates():
                if cell_coord in seen or cell_coord in occupied:
                    continue
                if HexGridUtility.distance(cell_coord, enemy.position) <= unit.stats.attack_range:
                    seen.add(cell_coord)
                    candidates.append(cell_coord)
        candidates.sort(key=lambda c: (HexGridUtility.distance(unit.position, c), c.q, c.r))
        return candidates

    def step(self, state: CombatState) -> None:
        """Advance movement accumulators and resolve deterministic hex steps for one tick."""
        alive_units = sorted(
            (u for u in state.units.values() if u.alive),
            key=lambda u: u.unit_id,
        )
        occupied: set[HexCoordinate] = {u.position for u in alive_units}

        for unit in alive_units:
            # Never move unnecessarily if already in valid attacking position
            if self._has_enemy_in_range(unit, alive_units):
                unit.move_progress_fp = min(unit.move_progress_fp, FP_SCALE)
                continue

            speed_fp = (
                (unit.stats.move_speed_fp * 7_500) // FP_SCALE
                if unit.stats.slow_ticks > 0
                else unit.stats.move_speed_fp
            )
            step_gain_fp = (speed_fp * state.config.tick_ms) // 1000
            # Cap blocked/waiting accumulator so blocked units never hoard infinite movement
            unit.move_progress_fp = min(unit.move_progress_fp + step_gain_fp, FP_SCALE)
            if unit.move_progress_fp < FP_SCALE:
                continue

            candidates = self._select_destination_candidates(unit, state, occupied, alive_units)
            if not candidates:
                continue

            chosen_step: HexCoordinate | None = None
            best_len = 1_000_000
            for dest in candidates[:4]:  # Evaluate top closest candidates to avoid full-board scans
                path = self.find_path(occupied, unit.position, dest)
                if path and len(path) < best_len:
                    best_len = len(path)
                    chosen_step = path[0]
                    if best_len == 1:
                        break

            if chosen_step is None or chosen_step in occupied:
                continue

            previous = unit.position
            occupied.remove(previous)
            occupied.add(chosen_step)
            unit.position = chosen_step
            unit.move_progress_fp -= FP_SCALE

            # Keep HexBoard occupancy synchronized
            self._sync_board_move(state.board, unit.unit_id, previous, chosen_step)

            state.emit(
                "UnitMoved",
                player_side=unit.owner_side,
                unit_ids=(unit.unit_id,),
                coords=(previous, chosen_step),
                payload={
                    "unit_id": unit.unit_id,
                    "from": previous.to_dict(),
                    "to": chosen_step.to_dict(),
                },
            )

    @staticmethod
    def _sync_board_move(
        board: HexBoard,
        unit_id: str,
        previous: HexCoordinate,
        destination: HexCoordinate,
    ) -> None:
        if board.has_cell(previous):
            prev_cell = board.get_cell(previous)
            if prev_cell.occupant_unit_id == unit_id:
                prev_cell.occupant_unit_id = None
        if board.has_cell(destination):
            board.get_cell(destination).occupant_unit_id = unit_id
        domain_unit = board.get_unit(unit_id)
        if domain_unit is not None:
            domain_unit.position = destination
