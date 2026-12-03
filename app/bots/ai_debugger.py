"""Development-only AI decision logging and inspection utility."""

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class AIDecisionRecord:
    """Single logged AI decision step for debugging and balance tuning."""

    round_number: int
    step: int
    action_type: str
    score: float
    reason: str
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "round_number": self.round_number,
            "step": self.step,
            "action_type": self.action_type,
            "score": round(self.score, 2),
            "reason": self.reason,
            "payload": self.payload,
        }


class AIDebugger:
    """Collects structured decision rationale, formation plans, and scores for dev inspection."""

    def __init__(self, bot_id: str, difficulty: str) -> None:
        self.bot_id = bot_id
        self.difficulty = difficulty
        self.selected_formation: str = "BALANCED"
        self.strategic_objective: str = "CENTER"
        self.deployment_plan: list[dict[str, Any]] = []
        self.latest_scores: list[dict[str, Any]] = []
        self.decisions: list[AIDecisionRecord] = []

    def set_strategy(self, formation: str, objective: str) -> None:
        self.selected_formation = formation
        self.strategic_objective = objective

    def record_scores(self, scores: list[dict[str, Any]]) -> None:
        self.latest_scores = scores

    def record_deployment(self, unit_type: str, q: int, r: int, score: float) -> None:
        self.deployment_plan.append(
            {"unit_type": unit_type, "q": q, "r": r, "score": round(score, 2)}
        )

    def record_decision(
        self,
        *,
        round_number: int,
        step: int,
        action_type: str,
        score: float,
        reason: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        self.decisions.append(
            AIDecisionRecord(
                round_number=round_number,
                step=step,
                action_type=action_type,
                score=score,
                reason=reason,
                payload=payload or {},
            )
        )

    def export_report(self) -> dict[str, Any]:
        return {
            "bot_id": self.bot_id,
            "difficulty": self.difficulty,
            "selected_formation": self.selected_formation,
            "strategic_objective": self.strategic_objective,
            "deployment_plan": list(self.deployment_plan),
            "latest_scores": list(self.latest_scores),
            "recent_decisions": [d.to_dict() for d in self.decisions[-12:]],
        }
