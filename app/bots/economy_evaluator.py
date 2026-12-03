"""Economy and reroll budget evaluator for bot preparation decisions."""

from dataclasses import dataclass

from app.bots.difficulty import DifficultyProfile


@dataclass(frozen=True)
class EconomyDecision:
    """Result of evaluating affordability, saving, and reroll priority."""

    can_afford: bool
    should_save: bool
    should_reroll: bool
    reason: str


class EconomyEvaluator:
    """Evaluates currency/slot budgets, reserve thresholds, and reroll discipline."""

    @staticmethod
    def can_afford(available_currency: int, cost: int) -> bool:
        """Check whether budget covers cost."""
        if cost < 0:
            raise ValueError("cost cannot be negative.")
        return available_currency >= cost

    @staticmethod
    def should_save(
        available_currency: int,
        cost: int,
        offer_score: float,
        profile: DifficultyProfile,
    ) -> bool:
        """Return True when conserving budget above reserve_threshold outweighs buying now."""
        if not EconomyEvaluator.can_afford(available_currency, cost):
            return True
        remaining_after = available_currency - cost
        if remaining_after < profile.reserve_threshold and offer_score < 50.0:
            return True
        return False

    @staticmethod
    def should_reroll(
        *,
        rerolls_remaining: int,
        best_offer_score: float,
        slot_index: int,
        profile: DifficultyProfile,
    ) -> bool:
        """Decide whether to spend a reroll on the current offer or save it."""
        if not profile.use_rerolls or rerolls_remaining <= 0:
            return False
        # Conserve reroll on slot 1 unless the offer is notably weak for our plan
        effective_threshold = profile.reroll_min_score
        if slot_index == 1 and profile.difficulty.value in {"HARD", "EXPERT"}:
            effective_threshold -= 6.0
        return best_offer_score < effective_threshold

    def evaluate(
        self,
        *,
        available_currency: int,
        unit_cost: int,
        rerolls_remaining: int,
        best_offer_score: float,
        slot_index: int,
        profile: DifficultyProfile,
    ) -> EconomyDecision:
        """Produce a complete EconomyDecision with rationale."""
        affordable = self.can_afford(available_currency, unit_cost)
        if not affordable:
            return EconomyDecision(
                can_afford=False,
                should_save=True,
                should_reroll=False,
                reason=f"Insufficient budget ({available_currency} < {unit_cost}).",
            )

        reroll = self.should_reroll(
            rerolls_remaining=rerolls_remaining,
            best_offer_score=best_offer_score,
            slot_index=slot_index,
            profile=profile,
        )
        if reroll:
            return EconomyDecision(
                can_afford=True,
                should_save=False,
                should_reroll=True,
                reason=(
                    f"Best offer score {best_offer_score:.1f} below threshold "
                    f"{profile.reroll_min_score:.1f}; spending reroll."
                ),
            )

        save = self.should_save(available_currency, unit_cost, best_offer_score, profile)
        return EconomyDecision(
            can_afford=True,
            should_save=save,
            should_reroll=False,
            reason="Saving above reserve threshold." if save else "Budget cleared for deployment.",
        )
