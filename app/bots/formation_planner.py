"""Formation strategy and tactical objective planner."""

from dataclasses import dataclass
from enum import Enum

from app.bots.difficulty import DifficultyProfile
from app.bots.opponent_analyzer import OpponentAnalysis
from app.domain import ObjectiveId, TacticalCommandType, Unit, UnitType


class FormationStrategy(str, Enum):
    """High-level formation postures supported by the AI."""

    MELEE_FRONTLINE = "MELEE_FRONTLINE"
    RANGED_BACKLINE = "RANGED_BACKLINE"
    BALANCED = "BALANCED"
    DEFENSIVE = "DEFENSIVE"
    AGGRESSIVE = "AGGRESSIVE"


@dataclass(frozen=True)
class FormationPlan:
    """Selected formation posture, target objective, and matching tactical command."""

    strategy: FormationStrategy
    primary_objective: ObjectiveId
    command_type: TacticalCommandType
    command_target: ObjectiveId | None


class FormationPlanner:
    """Selects formation posture and objective focus based on army and opponent info."""

    def choose_formation(
        self,
        *,
        owned_units: list[Unit],
        opponent_analysis: OpponentAnalysis,
        profile: DifficultyProfile,
    ) -> FormationPlan:
        """Pick formation strategy, target objective, and tactical command."""
        frontline = sum(
            1 for u in owned_units if u.unit_type in (UnitType.GUARDIAN, UnitType.RUNNER)
        )
        ranged = sum(
            1 for u in owned_units if u.unit_type in (UnitType.RANGER, UnitType.ARTILLERY)
        )
        runners = sum(1 for u in owned_units if u.unit_type == UnitType.RUNNER)
        supports = sum(
            1 for u in owned_units if u.unit_type in (UnitType.RELAY, UnitType.GUARDIAN)
        )

        # Target objective selection
        primary_objective = ObjectiveId.CENTER
        if profile.analyze_opponent and opponent_analysis.observed_units > 0:
            # Contest opponent's strong lane or flank an undefended side when fast
            if runners >= 2 and opponent_analysis.preferred_lane == ObjectiveId.CENTER:
                primary_objective = ObjectiveId.LEFT
            else:
                primary_objective = opponent_analysis.preferred_lane

        # Strategy classification
        if runners >= 2 or (frontline >= 2 and ranged == 0):
            strategy = (
                FormationStrategy.AGGRESSIVE
                if runners >= 2
                else FormationStrategy.MELEE_FRONTLINE
            )
            cmd = TacticalCommandType.OVERDRIVE
            cmd_target = None
        elif ranged >= 2 and frontline <= 1:
            strategy = FormationStrategy.RANGED_BACKLINE
            cmd = TacticalCommandType.FOCUS_FIRE
            cmd_target = primary_objective
        elif supports >= 2 and (
            profile.analyze_opponent and opponent_analysis.frontline_strength >= 2
        ):
            strategy = FormationStrategy.DEFENSIVE
            cmd = TacticalCommandType.FORTIFY
            cmd_target = primary_objective
        else:
            strategy = FormationStrategy.BALANCED
            if ranged >= 1:
                cmd = TacticalCommandType.FOCUS_FIRE
                cmd_target = primary_objective
            else:
                cmd = TacticalCommandType.OVERDRIVE
                cmd_target = None

        return FormationPlan(
            strategy=strategy,
            primary_objective=primary_objective,
            command_type=cmd,
            command_target=cmd_target,
        )
