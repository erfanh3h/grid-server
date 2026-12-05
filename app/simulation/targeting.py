"""Configurable deterministic targeting system for Gridfront combat."""

from app.domain import HexCoordinate, HexGridUtility
from app.simulation.models import CombatState, CombatUnit, TargetingPolicy


class TargetingSystem:
    """Selects valid targets using range checks (moving mode) or frontline row rules."""

    @staticmethod
    def _is_occupying_objective(coord: HexCoordinate, state: CombatState) -> bool:
        return any(obj.coordinate == coord for obj in state.board.objectives.values())

    @staticmethod
    def _is_threatening_objective(coord: HexCoordinate, state: CombatState) -> bool:
        return any(
            HexGridUtility.distance(coord, obj.coordinate) <= 1
            for obj in state.board.objectives.values()
        )

    def _sort_key(
        self,
        attacker: CombatUnit,
        candidate: CombatUnit,
        state: CombatState,
        policy: TargetingPolicy,
    ) -> tuple[int, int, int, str]:
        dist = HexGridUtility.distance(attacker.position, candidate.position)

        if not state.config.enable_movement:
            # Runner assassin bypasses Guardians to strike fragile carries / supports
            if attacker.unit_type == "RUNNER":
                is_tank = 1 if candidate.unit_type == "GUARDIAN" else 0
                return (is_tank, candidate.stats.current_hp, dist, candidate.unit_id)
            if policy == TargetingPolicy.LOWEST_HP:
                return (0, candidate.stats.current_hp, dist, candidate.unit_id)
            is_non_tank = 0 if candidate.unit_type == "GUARDIAN" else 1
            return (dist, is_non_tank, candidate.stats.current_hp, candidate.unit_id)

        if policy == TargetingPolicy.NEAREST_FIRST:
            return (0, dist, 0, candidate.unit_id)
        if policy == TargetingPolicy.LOWEST_HP:
            return (candidate.stats.current_hp, dist, 0, candidate.unit_id)

        # Default: OBJECTIVE_PRIORITY (occupying -> threatening -> nearest -> stable unit_id)
        if self._is_occupying_objective(candidate.position, state):
            tier_prio = 0
        elif self._is_threatening_objective(candidate.position, state):
            tier_prio = 1
        else:
            tier_prio = 2
        return (tier_prio, dist, 0, candidate.unit_id)

    def select_target(
        self,
        attacker: CombatUnit,
        candidates: list[CombatUnit],
        state: CombatState,
        policy: TargetingPolicy | None = None,
    ) -> CombatUnit | None:
        """Select highest-priority alive enemy strictly within attack range."""
        if not attacker.alive:
            return None

        active_policy = policy or state.config.targeting_policy
        in_range = [
            target
            for target in candidates
            if target.alive
            and target.owner_side != attacker.owner_side
            and HexGridUtility.distance(attacker.position, target.position)
            <= attacker.stats.attack_range
        ]
        if not in_range:
            if attacker.current_target_id is not None:
                attacker.current_target_id = None
            return None

        chosen = min(in_range, key=lambda c: self._sort_key(attacker, c, state, active_policy))
        if attacker.current_target_id != chosen.unit_id:
            attacker.current_target_id = chosen.unit_id
            state.emit(
                "TargetSelected",
                player_side=attacker.owner_side,
                unit_ids=(attacker.unit_id, chosen.unit_id),
                coords=(attacker.position, chosen.position),
                payload={
                    "attacker_id": attacker.unit_id,
                    "target_id": chosen.unit_id,
                    "distance": HexGridUtility.distance(attacker.position, chosen.position),
                    "policy": active_policy.value,
                },
            )
        return chosen
