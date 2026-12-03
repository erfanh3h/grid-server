"""Modular server-authoritative AI and bot intelligence package."""

from app.bots.ai_debugger import AIDebugger, AIDecisionRecord
from app.bots.ai_manager import AIManager
from app.bots.bot_controller import BotController
from app.bots.decision_engine import AIActionProposal, DecisionEngine
from app.bots.deployment_planner import DeploymentPlanner, PlacementScore
from app.bots.difficulty import (
    DIFFICULTY_PROFILES,
    BotDifficulty,
    DifficultyProfile,
    get_difficulty_profile,
)
from app.bots.economy_evaluator import EconomyDecision, EconomyEvaluator
from app.bots.formation_planner import FormationPlan, FormationPlanner, FormationStrategy
from app.bots.merge_planner import MergePlan, MergePlanner
from app.bots.opponent_analyzer import OpponentAnalysis, OpponentAnalyzer
from app.bots.shop_evaluator import ShopCandidate, ShopEvaluator
from app.bots.unit_evaluator import UnitEvaluation, UnitEvaluator

__all__ = [
    "AIActionProposal",
    "AIDebugger",
    "AIDecisionRecord",
    "AIManager",
    "BotController",
    "BotDifficulty",
    "DIFFICULTY_PROFILES",
    "DecisionEngine",
    "DeploymentPlanner",
    "DifficultyProfile",
    "EconomyDecision",
    "EconomyEvaluator",
    "FormationPlan",
    "FormationPlanner",
    "FormationStrategy",
    "MergePlan",
    "MergePlanner",
    "OpponentAnalysis",
    "OpponentAnalyzer",
    "PlacementScore",
    "ShopCandidate",
    "ShopEvaluator",
    "UnitEvaluation",
    "UnitEvaluator",
    "get_difficulty_profile",
]
