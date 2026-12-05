"""BotController executing bounded decision steps through authoritative PlanningPhaseService."""

import logging

from app.bots.ai_debugger import AIDebugger
from app.bots.decision_engine import AIActionProposal, DecisionEngine
from app.bots.difficulty import BotDifficulty, DifficultyProfile, get_difficulty_profile
from app.bots.opponent_analyzer import OpponentAnalysis
from app.domain import Match, PlayerSide, RoundPhase
from app.services.formation_validator import PlanningSessionState, PlanningValidationError
from app.services.planning_phase_service import PlanningPhaseService

logger = logging.getLogger(__name__)


class BotController:
    """Drives one bot participant through the authoritative planning pipeline."""

    def __init__(
        self,
        *,
        bot_id: str,
        side: PlayerSide,
        difficulty: BotDifficulty | str,
        decision_engine: DecisionEngine | None = None,
    ) -> None:
        self.bot_id = bot_id
        self.side = side
        self.profile: DifficultyProfile = get_difficulty_profile(difficulty)
        self.engine = decision_engine or DecisionEngine()
        self.debugger = AIDebugger(bot_id=bot_id, difficulty=self.profile.difficulty.value)

    def execute_preparation(
        self,
        *,
        match: Match,
        session: PlanningSessionState,
        planning_service: PlanningPhaseService,
        opponent_analysis: OpponentAnalysis,
    ) -> RoundPhase:
        """Run bounded decision steps until bot locks or iteration limit is reached."""
        round_num = match.current_round.round_number
        repositions_used = 0
        steps = 0

        while steps < self.profile.max_iterations:
            if match.current_round.phase != RoundPhase.PLANNING:
                break
            if match.state.players[self.side].locked:
                break

            steps += 1
            proposal = self.engine.decide_next_action(
                match=match,
                session=session,
                bot_side=self.side,
                profile=self.profile,
                opponent_analysis=opponent_analysis,
                debugger=self.debugger,
                repositions_used=repositions_used,
                step=steps,
            )
            if proposal is None:
                break

            try:
                self._apply_proposal(match, session, planning_service, proposal)
                if proposal.action_type in ("REPOSITION_UNIT", "SWAP_UNITS"):
                    repositions_used += 1
                self.debugger.record_decision(
                    round_number=round_num,
                    step=steps,
                    action_type=proposal.action_type,
                    score=proposal.score,
                    reason=proposal.reason,
                    payload={k: str(v) for k, v in proposal.payload.items()},
                )
            except PlanningValidationError as exc:
                logger.warning(
                    "Bot action rejected safely without corrupting match state",
                    extra={
                        "bot_id": self.bot_id,
                        "action": proposal.action_type,
                        "code": exc.code,
                        "reason": exc.message,
                    },
                )
                self.debugger.record_decision(
                    round_number=round_num,
                    step=steps,
                    action_type=f"REJECTED:{proposal.action_type}",
                    score=0.0,
                    reason=f"{exc.code}: {exc.message}",
                )
                # Safe recovery: lock valid formation if stuck
                if not match.state.players[self.side].locked:
                    planning_service.lock_formation(match, session, self.bot_id)
                break

        # Guarantee bot locks within planning if iteration budget exhausted
        if (
            match.current_round.phase == RoundPhase.PLANNING
            and not match.state.players[self.side].locked
        ):
            planning_service.lock_formation(match, session, self.bot_id)
            self.debugger.record_decision(
                round_number=round_num,
                step=steps + 1,
                action_type="LOCK_DEPLOYMENT",
                score=0.0,
                reason="Iteration budget reached; locked valid formation safely.",
            )

        return match.current_round.phase

    def _apply_proposal(
        self,
        match: Match,
        session: PlanningSessionState,
        planning_service: PlanningPhaseService,
        proposal: AIActionProposal,
    ) -> None:
        if proposal.action_type == "DEPLOY_UNIT":
            planning_service.deploy_unit(
                match,
                session,
                self.bot_id,
                int(proposal.payload["offer_choice_index"]),
                proposal.payload["coord"],
            )
        elif proposal.action_type == "REROLL_DRAFT":
            planning_service.reroll_draft(match, session, self.bot_id)
        elif proposal.action_type == "MERGE_UNITS":
            planning_service.merge_units(
                match,
                session,
                self.bot_id,
                str(proposal.payload["unit_a_id"]),
                str(proposal.payload["unit_b_id"]),
                proposal.payload["specialization"],
                proposal.payload["survivor_cell"],
            )
        elif proposal.action_type == "REPOSITION_UNIT":
            planning_service.reposition_unit(
                match,
                session,
                self.bot_id,
                str(proposal.payload["unit_id"]),
                proposal.payload["coord"],
            )
        elif proposal.action_type == "SWAP_UNITS":
            planning_service.swap_units(
                match,
                session,
                self.bot_id,
                str(proposal.payload["unit_a_id"]),
                str(proposal.payload["unit_b_id"]),
            )
        elif proposal.action_type == "SELECT_COMMAND":
            planning_service.select_command(
                match,
                session,
                self.bot_id,
                proposal.payload["command_type"],
                proposal.payload.get("target_objective"),
            )
        elif proposal.action_type == "LOCK_DEPLOYMENT":
            planning_service.lock_formation(match, session, self.bot_id)
        else:
            raise PlanningValidationError(
                "UNKNOWN_AI_ACTION", f"Unsupported AI action '{proposal.action_type}'."
            )
