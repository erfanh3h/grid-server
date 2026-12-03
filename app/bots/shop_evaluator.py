"""Draft / shop option evaluator ranking choices deterministically."""

import hashlib
import random
from dataclasses import dataclass

from app.bots.difficulty import DifficultyProfile
from app.bots.opponent_analyzer import OpponentAnalysis
from app.bots.unit_evaluator import UnitEvaluation, UnitEvaluator
from app.domain import Unit, UnitType


@dataclass(frozen=True)
class ShopCandidate:
    """Scored candidate option from an active draft/shop offer."""

    choice_index: int
    unit_type: UnitType
    final_score: float
    evaluation: UnitEvaluation


class ShopEvaluator:
    """Scores and ranks offered unit choices using configurable difficulty profiles."""

    def __init__(self, unit_evaluator: UnitEvaluator | None = None) -> None:
        self._unit_eval = unit_evaluator or UnitEvaluator()

    @staticmethod
    def _noise_factor(seed: str, slot_index: int, choice_index: int, noise_bp: int) -> float:
        if noise_bp <= 0:
            return 1.0
        token = f"{seed}|s{slot_index}|c{choice_index}".encode()
        digest = hashlib.sha256(token).digest()
        rng = random.Random(int.from_bytes(digest[:8], "big"))
        delta_bp = rng.randint(-noise_bp, noise_bp)
        return 1.0 + (delta_bp / 10_000.0)

    def evaluate_offer(
        self,
        options: tuple[UnitType, ...] | list[UnitType],
        *,
        owned_units: list[Unit],
        profile: DifficultyProfile,
        opponent_analysis: OpponentAnalysis,
        seed: str,
        slot_index: int,
        tiers: list[int] | None = None,
        costs: list[int] | None = None,
    ) -> list[ShopCandidate]:
        """Rank all offer choices from highest to lowest final score."""
        ranked: list[ShopCandidate] = []
        for idx, utype in enumerate(options):
            tier = tiers[idx] if tiers is not None else 1
            cost = costs[idx] if costs is not None else 1
            ev = self._unit_eval.score_unit(
                utype,
                owned_units=owned_units,
                profile=profile,
                opponent_analysis=opponent_analysis,
                unit_tier=tier,
                unit_cost=cost,
            )
            jitter = self._noise_factor(seed, slot_index, idx, profile.suboptimal_noise_bp)
            ranked.append(
                ShopCandidate(
                    choice_index=idx,
                    unit_type=utype,
                    final_score=ev.total_score * jitter,
                    evaluation=ev,
                )
            )
        ranked.sort(key=lambda c: (-c.final_score, c.choice_index))
        return ranked
