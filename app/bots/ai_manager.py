"""AIManager coordinating multiple concurrent bot controllers and evaluation caches."""

from typing import Any

from app.bots.bot_controller import BotController
from app.bots.difficulty import BotDifficulty
from app.bots.opponent_analyzer import OpponentAnalysis, OpponentAnalyzer
from app.domain import Match, PlayerSide, RoundPhase, UnitType
from app.services.formation_validator import PlanningSessionState
from app.services.planning_phase_service import PlanningPhaseService

BOT_DECKS_BY_DIFFICULTY: dict[BotDifficulty, tuple[UnitType, ...]] = {
    BotDifficulty.EASY: (
        UnitType.GUARDIAN,
        UnitType.RUNNER,
        UnitType.RANGER,
        UnitType.ARTILLERY,
        UnitType.RELAY,
    ),
    BotDifficulty.NORMAL: (
        UnitType.GUARDIAN,
        UnitType.RUNNER,
        UnitType.RANGER,
        UnitType.ARTILLERY,
        UnitType.RELAY,
    ),
    BotDifficulty.HARD: (
        UnitType.GUARDIAN,
        UnitType.RANGER,
        UnitType.ARTILLERY,
        UnitType.RELAY,
        UnitType.DISRUPTOR,
    ),
    BotDifficulty.EXPERT: (
        UnitType.GUARDIAN,
        UnitType.RUNNER,
        UnitType.ARTILLERY,
        UnitType.RELAY,
        UnitType.DISRUPTOR,
    ),
}


class AIManager:
    """Manages server-side practice bots across concurrent matches."""

    def __init__(self) -> None:
        self._controllers: dict[tuple[str, str], BotController] = {}
        self._analysis_cache: dict[tuple[str, int, str], OpponentAnalysis] = {}
        self._analyzer = OpponentAnalyzer()

    @staticmethod
    def default_bot_deck(difficulty: BotDifficulty | str) -> tuple[UnitType, ...]:
        """Return the deterministic 5-hero Battle Deck for the given bot difficulty."""
        diff = (
            difficulty
            if isinstance(difficulty, BotDifficulty)
            else BotDifficulty.from_str(difficulty)
        )
        return BOT_DECKS_BY_DIFFICULTY[diff]

    def register_bot(
        self,
        *,
        match_id: str,
        bot_id: str,
        side: PlayerSide,
        difficulty: BotDifficulty | str = BotDifficulty.NORMAL,
    ) -> BotController:
        """Register or return a BotController for a match participant."""
        key = (match_id, bot_id)
        if key not in self._controllers:
            self._controllers[key] = BotController(
                bot_id=bot_id,
                side=side,
                difficulty=difficulty,
            )
        return self._controllers[key]

    def get_opponent_analysis(
        self,
        match: Match,
        bot_side: PlayerSide,
    ) -> OpponentAnalysis:
        """Compute and cache legitimate opponent analysis per (match, round, side)."""
        cache_key = (match.state.match_id, match.current_round.round_number, bot_side.value)
        if cache_key not in self._analysis_cache:
            self._analysis_cache[cache_key] = self._analyzer.analyze(match, bot_side)
        return self._analysis_cache[cache_key]

    def run_bot_preparation(
        self,
        *,
        match: Match,
        session: PlanningSessionState,
        planning_service: PlanningPhaseService,
        bot_id: str,
        bot_side: PlayerSide,
        difficulty: BotDifficulty | str = BotDifficulty.NORMAL,
    ) -> RoundPhase:
        """Execute a complete authoritative preparation phase for one bot."""
        controller = self.register_bot(
            match_id=match.state.match_id,
            bot_id=bot_id,
            side=bot_side,
            difficulty=difficulty,
        )
        analysis = self.get_opponent_analysis(match, bot_side)
        return controller.execute_preparation(
            match=match,
            session=session,
            planning_service=planning_service,
            opponent_analysis=analysis,
        )

    def get_debug_report(self, match_id: str, bot_id: str | None = None) -> dict[str, Any] | None:
        """Return AIDebugger report for a match's bot (development-only use)."""
        for (m_id, b_id), controller in self._controllers.items():
            if m_id == match_id and (bot_id is None or b_id == bot_id):
                return controller.debugger.export_report()
        return None

    def cleanup_match(self, match_id: str) -> None:
        """Release cached bot state after a match concludes."""
        self._controllers = {k: v for k, v in self._controllers.items() if k[0] != match_id}
        self._analysis_cache = {
            k: v for k, v in self._analysis_cache.items() if k[0] != match_id
        }
