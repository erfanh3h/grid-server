"""Configurable AI difficulty profiles (affect decision quality, never combat stats)."""

from dataclasses import dataclass
from enum import Enum


class BotDifficulty(str, Enum):
    """Supported bot intelligence tiers."""

    EASY = "EASY"
    NORMAL = "NORMAL"
    HARD = "HARD"
    EXPERT = "EXPERT"

    @classmethod
    def from_str(cls, raw: str) -> "BotDifficulty":
        normalized = raw.strip().upper()
        aliases = {
            "BEGINNER": cls.EASY,
            "INTERMEDIATE": cls.NORMAL,
            "ADVANCED": cls.HARD,
        }
        if normalized in aliases:
            return aliases[normalized]
        return cls(normalized)


@dataclass(frozen=True)
class DifficultyProfile:
    """Strategic weights and heuristics parameterizing a bot's decision engine."""

    difficulty: BotDifficulty
    suboptimal_noise_bp: int          # Random score jitter in basis points (0 = purely optimal)
    use_rerolls: bool
    reroll_min_score: float           # Reroll if best card scores below this threshold
    evaluate_merges: bool
    merge_min_score: float            # Minimum merge utility required to consolidate 2->1
    merge_priority_weight: float
    reposition_for_synergy: bool
    analyze_opponent: bool
    reserve_threshold: int            # Economy reserve threshold
    decision_interval_ms: int = 100
    max_iterations: int = 16


DIFFICULTY_PROFILES: dict[BotDifficulty, DifficultyProfile] = {
    BotDifficulty.EASY: DifficultyProfile(
        difficulty=BotDifficulty.EASY,
        suboptimal_noise_bp=3500,  # +/- 35% decision jitter
        use_rerolls=False,
        reroll_min_score=0.0,
        evaluate_merges=False,
        merge_min_score=999.0,
        merge_priority_weight=0.0,
        reposition_for_synergy=False,
        analyze_opponent=False,
        reserve_threshold=0,
        max_iterations=10,
    ),
    BotDifficulty.NORMAL: DifficultyProfile(
        difficulty=BotDifficulty.NORMAL,
        suboptimal_noise_bp=800,
        use_rerolls=True,
        reroll_min_score=48.0,
        evaluate_merges=True,
        merge_min_score=30.0,
        merge_priority_weight=0.85,
        reposition_for_synergy=False,
        analyze_opponent=False,
        reserve_threshold=1,
        max_iterations=14,
    ),
    BotDifficulty.HARD: DifficultyProfile(
        difficulty=BotDifficulty.HARD,
        suboptimal_noise_bp=0,
        use_rerolls=True,
        reroll_min_score=58.0,
        evaluate_merges=True,
        merge_min_score=22.0,
        merge_priority_weight=1.15,
        reposition_for_synergy=True,
        analyze_opponent=True,
        reserve_threshold=2,
        max_iterations=16,
    ),
    BotDifficulty.EXPERT: DifficultyProfile(
        difficulty=BotDifficulty.EXPERT,
        suboptimal_noise_bp=0,
        use_rerolls=True,
        reroll_min_score=64.0,
        evaluate_merges=True,
        merge_min_score=18.0,
        merge_priority_weight=1.35,
        reposition_for_synergy=True,
        analyze_opponent=True,
        reserve_threshold=2,
        max_iterations=20,
    ),
}


def get_difficulty_profile(difficulty: BotDifficulty | str) -> DifficultyProfile:
    """Resolve a DifficultyProfile by enum or string name/alias."""
    resolved = (
        difficulty
        if isinstance(difficulty, BotDifficulty)
        else BotDifficulty.from_str(difficulty)
    )
    return DIFFICULTY_PROFILES[resolved]
