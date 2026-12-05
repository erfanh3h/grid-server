"""Rule-based unit evaluation using centralized definitions, composition, and synergies."""

from dataclasses import dataclass

from app.bots.difficulty import DifficultyProfile
from app.bots.opponent_analyzer import OpponentAnalysis
from app.domain import Unit, UnitTier, UnitType, get_unit_definition
from app.services.formation_validator import MAX_BOARD_UNITS

_ROLE_BASE_SCORES: dict[UnitType, float] = {
    UnitType.GUARDIAN: 54.0,
    UnitType.RUNNER: 52.0,
    UnitType.RANGER: 56.0,
    UnitType.ARTILLERY: 55.0,
    UnitType.RELAY: 48.0,
    UnitType.DISRUPTOR: 51.0,
}


@dataclass(frozen=True)
class UnitEvaluation:
    """Detailed strategic score breakdown for one candidate unit."""

    unit_type: UnitType
    total_score: float
    base_score: float
    merge_bonus: float
    synergy_bonus: float
    counter_bonus: float


class UnitEvaluator:
    """Scores candidate units based on tier, cost, owned units, composition, and opponent info."""

    def score_unit(
        self,
        unit_type: UnitType,
        *,
        owned_units: list[Unit],
        profile: DifficultyProfile,
        opponent_analysis: OpponentAnalysis,
        unit_tier: int = 1,
        unit_cost: int = 1,
    ) -> UnitEvaluation:
        """Compute strategic score for adding unit_type to the current squad."""
        defn = get_unit_definition(unit_type)
        base_score = _ROLE_BASE_SCORES[unit_type] + (unit_tier - 1) * 18.0
        # Slight efficiency weighting from centralized stats (HP + DMG*4)
        stat_value = (defn.max_hp / 40.0) + (defn.damage / 5.0)
        base_score += stat_value - max(0, unit_cost - 1) * 8.0

        same_tier1_count = sum(
            1 for u in owned_units if u.unit_type == unit_type and u.tier == UnitTier.TIER_1
        )
        same_tier2_count = sum(
            1 for u in owned_units if u.unit_type == unit_type and u.tier == UnitTier.TIER_2
        )
        upgradable_count = same_tier1_count + same_tier2_count
        same_total = sum(1 for u in owned_units if u.unit_type == unit_type)

        # Stack-merge potential (★1 -> ★2 -> ★3); prioritize pushing existing ★2 carries to ★3
        merge_bonus = 0.0
        if same_tier2_count >= 1:
            merge_bonus = (32.0 if profile.evaluate_merges else 5.0) * max(
                0.5, profile.merge_priority_weight
            )
        elif same_tier1_count >= 1:
            merge_bonus = 24.0 * profile.merge_priority_weight if profile.evaluate_merges else 4.0

        # When board is at 5-unit cap, non-upgradable picks cannot enter the board
        if len(owned_units) >= MAX_BOARD_UNITS and upgradable_count == 0:
            merge_bonus -= 40.0

        # Composition & Phase C active-skill synergy scoring
        synergy_bonus = 0.0
        frontline_count = sum(
            1 for u in owned_units if u.unit_type in (UnitType.GUARDIAN, UnitType.RUNNER)
        )
        dps_count = sum(
            1 for u in owned_units if u.unit_type in (UnitType.RANGER, UnitType.ARTILLERY)
        )

        if frontline_count == 0 and unit_type == UnitType.GUARDIAN:
            synergy_bonus += 16.0
        if dps_count == 0 and unit_type in (UnitType.RANGER, UnitType.ARTILLERY):
            synergy_bonus += 14.0
        # Relay: Solar Pulse AoE heal + attack speed aura pairs strongly with frontline & DPS
        if unit_type == UnitType.RELAY:
            if dps_count >= 1 or frontline_count >= 1:
                synergy_bonus += 15.0
            if len(owned_units) == 0:
                synergy_bonus -= 10.0
        if same_total >= 2 and upgradable_count == 0:
            synergy_bonus -= 8.0  # Already capped at ★3, avoid redundant copy

        # Opponent adaptation (Hard / Expert only)
        counter_bonus = 0.0
        if profile.analyze_opponent and opponent_analysis.observed_units > 0:
            if opponent_analysis.frontline_strength >= 2 and unit_type in (
                UnitType.ARTILLERY,
                UnitType.DISRUPTOR,
            ):
                counter_bonus += 12.0
            if opponent_analysis.ranged_threats >= 2 and unit_type in (
                UnitType.RUNNER,
                UnitType.GUARDIAN,
            ):
                counter_bonus += 10.0
            if opponent_analysis.aoe_threats >= 1 and unit_type == UnitType.RUNNER:
                counter_bonus += 8.0
            if opponent_analysis.detected_synergy == "SIEGE_CLUSTER" and unit_type in (
                UnitType.ARTILLERY,
                UnitType.DISRUPTOR,
            ):
                counter_bonus += 6.0

        total = base_score + merge_bonus + synergy_bonus + counter_bonus
        return UnitEvaluation(
            unit_type=unit_type,
            total_score=total,
            base_score=base_score,
            merge_bonus=merge_bonus,
            synergy_bonus=synergy_bonus,
            counter_bonus=counter_bonus,
        )
