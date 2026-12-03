"""Merge opportunity detection and strategic merge planning."""

from dataclasses import dataclass

from app.bots.difficulty import DifficultyProfile
from app.domain import (
    OBJECTIVE_COORDINATES,
    HexCoordinate,
    HexGridUtility,
    ObjectiveId,
    Unit,
    UnitSpecialization,
    UnitTier,
    UnitType,
)

_OFFENSIVE_TYPES = frozenset({UnitType.RANGER, UnitType.ARTILLERY, UnitType.RUNNER})


@dataclass(frozen=True)
class MergePlan:
    """Authoritative merge proposal ready for PlanningPhaseService.merge_units."""

    unit_a_id: str
    unit_b_id: str
    unit_type: UnitType
    specialization: UnitSpecialization
    survivor_cell: HexCoordinate
    score: float
    reason: str


class MergePlanner:
    """Identifies compatible unit groups and scores Tier-2 merge trade-offs."""

    @staticmethod
    def find_compatible_groups(
        units: list[Unit],
        *,
        required_count: int = 2,
    ) -> list[list[Unit]]:
        """Group Tier-1 units by identical UnitType meeting required_count."""
        if required_count < 2:
            raise ValueError("required_count must be >= 2.")
        by_type: dict[UnitType, list[Unit]] = {}
        for u in units:
            if u.tier == UnitTier.TIER_1:
                by_type.setdefault(u.unit_type, []).append(u)

        groups: list[list[Unit]] = []
        for utype in sorted(by_type.keys(), key=lambda t: t.value):
            bucket = sorted(by_type[utype], key=lambda u: u.unit_id)
            if len(bucket) >= required_count:
                groups.append(bucket)
        return groups

    @staticmethod
    def choose_specialization(unit_type: UnitType) -> UnitSpecialization:
        if unit_type in _OFFENSIVE_TYPES:
            return UnitSpecialization.OFFENSIVE
        return UnitSpecialization.DEFENSIVE

    @staticmethod
    def choose_survivor_cell(
        pos_a: HexCoordinate,
        pos_b: HexCoordinate,
        primary_objective: ObjectiveId,
    ) -> HexCoordinate:
        obj_coord = OBJECTIVE_COORDINATES[primary_objective]
        dist_a = HexGridUtility.distance(pos_a, obj_coord)
        dist_b = HexGridUtility.distance(pos_b, obj_coord)
        if dist_a != dist_b:
            return pos_a if dist_a < dist_b else pos_b
        return min(pos_a, pos_b)

    def plan_best_merge(
        self,
        *,
        owned_units: list[Unit],
        deployments_remaining: int,
        primary_objective: ObjectiveId,
        profile: DifficultyProfile,
    ) -> MergePlan | None:
        """Select highest-value adjacent Tier-1 pair to merge via authoritative rules."""
        if not profile.evaluate_merges:
            return None

        tier1_units = sorted(
            (u for u in owned_units if u.tier == UnitTier.TIER_1 and u.position is not None),
            key=lambda u: u.unit_id,
        )
        best: MergePlan | None = None

        for idx, ua in enumerate(tier1_units):
            for ub in tier1_units[idx + 1 :]:
                if ua.unit_type != ub.unit_type:
                    continue
                assert ua.position is not None and ub.position is not None
                if HexGridUtility.distance(ua.position, ub.position) != 1:
                    continue

                # Trade-off check: avoid consolidating down to 1 total unit if out of deployments
                total_after_merge = len(owned_units) - 1
                base_value = 26.0 * profile.merge_priority_weight
                if total_after_merge == 1 and deployments_remaining == 0:
                    base_value -= 16.0  # Keeping 2 units preserves objective coverage
                if ua.unit_type in (UnitType.GUARDIAN, UnitType.RANGER, UnitType.ARTILLERY):
                    base_value += 6.0

                if base_value < profile.merge_min_score:
                    continue

                spec = self.choose_specialization(ua.unit_type)
                survivor = self.choose_survivor_cell(ua.position, ub.position, primary_objective)
                plan = MergePlan(
                    unit_a_id=ua.unit_id,
                    unit_b_id=ub.unit_id,
                    unit_type=ua.unit_type,
                    specialization=spec,
                    survivor_cell=survivor,
                    score=base_value,
                    reason=(
                        f"Adjacent Tier-1 {ua.unit_type.value} pair merges to {spec.value} Tier-2 "
                        f"at ({survivor.q}, {survivor.r})."
                    ),
                )
                if best is None or plan.score > best.score:
                    best = plan

        return best
