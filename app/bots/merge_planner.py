"""Merge opportunity detection and strategic stack-merge planning."""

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


@dataclass(frozen=True)
class MergePlan:
    """Authoritative stack-merge proposal ready for PlanningPhaseService.merge_units."""

    unit_a_id: str
    unit_b_id: str
    unit_type: UnitType
    specialization: UnitSpecialization
    survivor_cell: HexCoordinate
    score: float
    reason: str


class MergePlanner:
    """Identifies compatible unit groups and scores Tier-2 / Tier-3 stack-merges."""

    @staticmethod
    def find_compatible_groups(
        units: list[Unit],
        *,
        required_count: int = 2,
    ) -> list[list[Unit]]:
        """Group upgradable same-type, same-tier units meeting required_count."""
        if required_count < 2:
            raise ValueError("required_count must be >= 2.")
        by_key: dict[tuple[UnitType, int], list[Unit]] = {}
        for u in units:
            if int(u.tier) < int(UnitTier.TIER_3):
                by_key.setdefault((u.unit_type, int(u.tier)), []).append(u)

        groups: list[list[Unit]] = []
        for key in sorted(by_key.keys(), key=lambda k: (k[0].value, k[1])):
            bucket = sorted(by_key[key], key=lambda u: u.unit_id)
            if len(bucket) >= required_count:
                groups.append(bucket)
        return groups

    @staticmethod
    def choose_specialization(_unit_type: UnitType) -> UnitSpecialization:
        return UnitSpecialization.NONE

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
        """Select highest-value same-type, same-tier pair to stack-merge."""
        if not profile.evaluate_merges:
            return None

        upgradable = sorted(
            (
                u
                for u in owned_units
                if int(u.tier) < int(UnitTier.TIER_3) and u.position is not None
            ),
            key=lambda u: (-int(u.tier), u.unit_id),
        )
        best: MergePlan | None = None

        for idx, ua in enumerate(upgradable):
            for ub in upgradable[idx + 1 :]:
                if ua.unit_type != ub.unit_type or ua.tier != ub.tier:
                    continue
                assert ua.position is not None and ub.position is not None

                total_after_merge = len(owned_units) - 1
                base_value = (32.0 if int(ua.tier) == 2 else 26.0) * profile.merge_priority_weight
                if total_after_merge == 1 and deployments_remaining == 0:
                    base_value -= 16.0  # Avoid ending round with only 1 unit if out of picks
                if ua.unit_type in (UnitType.GUARDIAN, UnitType.RANGER, UnitType.ARTILLERY):
                    base_value += 6.0

                if base_value < profile.merge_min_score:
                    continue

                survivor = self.choose_survivor_cell(ua.position, ub.position, primary_objective)
                plan = MergePlan(
                    unit_a_id=ua.unit_id,
                    unit_b_id=ub.unit_id,
                    unit_type=ua.unit_type,
                    specialization=UnitSpecialization.NONE,
                    survivor_cell=survivor,
                    score=base_value,
                    reason=(
                        f"Stack {ua.unit_type.value} T{int(ua.tier)} pair to T{int(ua.tier) + 1} "
                        f"at ({survivor.q}, {survivor.r})."
                    ),
                )
                if best is None or plan.score > best.score:
                    best = plan

        return best
