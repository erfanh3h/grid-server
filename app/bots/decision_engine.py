"""Stateless rule-based AI decision engine."""

from dataclasses import dataclass, field
from typing import Any

from app.bots.ai_debugger import AIDebugger
from app.bots.deployment_planner import DeploymentPlanner
from app.bots.difficulty import DifficultyProfile
from app.bots.economy_evaluator import EconomyEvaluator
from app.bots.formation_planner import FormationPlanner
from app.bots.merge_planner import MergePlanner
from app.bots.opponent_analyzer import OpponentAnalysis
from app.bots.shop_evaluator import ShopEvaluator
from app.domain import Match, PlayerSide, RoundPhase
from app.services.formation_validator import PlanningSessionState


@dataclass(frozen=True)
class AIActionProposal:
    """Next validated action proposed by DecisionEngine for execution."""

    # MERGE_UNITS, REROLL_DRAFT, DEPLOY_UNIT, REPOSITION_UNIT, SELECT_COMMAND, LOCK_DEPLOYMENT
    action_type: str
    score: float
    reason: str
    payload: dict[str, Any] = field(default_factory=dict)


class DecisionEngine:
    """Evaluates authoritative planning state and proposes the highest-priority valid action."""

    def __init__(
        self,
        economy_eval: EconomyEvaluator | None = None,
        shop_eval: ShopEvaluator | None = None,
        merge_planner: MergePlanner | None = None,
        formation_planner: FormationPlanner | None = None,
        deployment_planner: DeploymentPlanner | None = None,
    ) -> None:
        self.economy = economy_eval or EconomyEvaluator()
        self.shop = shop_eval or ShopEvaluator()
        self.merge_planner = merge_planner or MergePlanner()
        self.formation_planner = formation_planner or FormationPlanner()
        self.deployment_planner = deployment_planner or DeploymentPlanner()

    def decide_next_action(
        self,
        *,
        match: Match,
        session: PlanningSessionState,
        bot_side: PlayerSide,
        profile: DifficultyProfile,
        opponent_analysis: OpponentAnalysis,
        debugger: AIDebugger | None = None,
        repositions_used: int = 0,
        step: int = 1,
    ) -> AIActionProposal | None:
        """Select the best valid preparation action from current authoritative state."""
        round_state = match.current_round
        if round_state.phase != RoundPhase.PLANNING:
            return None
        player_state = match.state.players[bot_side]
        if player_state.locked:
            return None

        owned_units = round_state.board.units_for_side(bot_side)
        formation = self.formation_planner.choose_formation(
            owned_units=owned_units,
            opponent_analysis=opponent_analysis,
            profile=profile,
        )
        if debugger is not None:
            debugger.set_strategy(formation.strategy.value, formation.primary_objective.value)

        deployments_remaining = 4 - player_state.deployments_used

        # 1) Check valuable Tier-1 -> Tier-2 merge opportunity
        merge_plan = self.merge_planner.plan_best_merge(
            owned_units=owned_units,
            deployments_remaining=deployments_remaining,
            primary_objective=formation.primary_objective,
            profile=profile,
        )
        if merge_plan is not None:
            return AIActionProposal(
                action_type="MERGE_UNITS",
                score=merge_plan.score,
                reason=merge_plan.reason,
                payload={
                    "unit_a_id": merge_plan.unit_a_id,
                    "unit_b_id": merge_plan.unit_b_id,
                    "specialization": merge_plan.specialization,
                    "survivor_cell": merge_plan.survivor_cell,
                },
            )

        # 2) Evaluate active draft offer & economy reroll vs deployment
        active_offer = session.active_offers.get(bot_side)
        if active_offer is not None and deployments_remaining > 0:
            ranked_cards = self.shop.evaluate_offer(
                active_offer.options,
                owned_units=owned_units,
                profile=profile,
                opponent_analysis=opponent_analysis,
                seed=f"{session.match_seed}|r{round_state.round_number}|p{bot_side.value}",
                slot_index=active_offer.slot_index,
            )
            if debugger is not None:
                debugger.record_scores(
                    [
                        {
                            "choice_index": c.choice_index,
                            "unit_type": c.unit_type.value,
                            "score": round(c.final_score, 2),
                            "merge_bonus": round(c.evaluation.merge_bonus, 2),
                            "synergy_bonus": round(c.evaluation.synergy_bonus, 2),
                        }
                        for c in ranked_cards
                    ]
                )

            best_card = ranked_cards[0]
            econ = self.economy.evaluate(
                available_currency=deployments_remaining,
                unit_cost=1,
                rerolls_remaining=player_state.rerolls_remaining,
                best_offer_score=best_card.final_score,
                slot_index=active_offer.slot_index,
                profile=profile,
            )
            if econ.should_reroll:
                return AIActionProposal(
                    action_type="REROLL_DRAFT",
                    score=best_card.final_score,
                    reason=econ.reason,
                )

            placement = self.deployment_planner.choose_deployment_cell(
                board=round_state.board,
                side=bot_side,
                unit_type=best_card.unit_type,
                owned_units=owned_units,
                formation=formation,
                opponent_analysis=opponent_analysis,
                profile=profile,
                seed=f"{session.match_seed}|r{round_state.round_number}|p{bot_side.value}",
                step=step,
            )
            if placement is not None:
                if debugger is not None:
                    debugger.record_deployment(
                        best_card.unit_type.value,
                        placement.coord.q,
                        placement.coord.r,
                        placement.score,
                    )
                return AIActionProposal(
                    action_type="DEPLOY_UNIT",
                    score=best_card.final_score + placement.score,
                    reason=(
                        f"Picked {best_card.unit_type.value} ({best_card.final_score:.1f}) "
                        f"at ({placement.coord.q},{placement.coord.r}) [{placement.reason}]"
                    ),
                    payload={
                        "offer_choice_index": best_card.choice_index,
                        "coord": placement.coord,
                    },
                )

        # 3) Evaluate bounded synergy/aura repositioning after deployments complete
        if repositions_used < 2:
            repo = self.deployment_planner.plan_reposition(
                board=round_state.board,
                side=bot_side,
                owned_units=owned_units,
                formation=formation,
                opponent_analysis=opponent_analysis,
                profile=profile,
            )
            if repo is not None:
                unit, dest_eval = repo
                return AIActionProposal(
                    action_type="REPOSITION_UNIT",
                    score=dest_eval.score,
                    reason=f"Repositioning {unit.unit_type.value} for {dest_eval.reason}.",
                    payload={"unit_id": unit.unit_id, "coord": dest_eval.coord},
                )

        # 4) Align tactical command with selected formation
        if (
            player_state.selected_command != formation.command_type
            or player_state.selected_command_target != formation.command_target
        ):
            return AIActionProposal(
                action_type="SELECT_COMMAND",
                score=40.0,
                reason=f"Selected {formation.command_type.value} for {formation.strategy.value}.",
                payload={
                    "command_type": formation.command_type,
                    "target_objective": formation.command_target,
                },
            )

        # 5) Complete preparation and lock formation
        return AIActionProposal(
            action_type="LOCK_DEPLOYMENT",
            score=100.0,
            reason=f"Preparation complete ({len(owned_units)} unit(s) ready).",
        )
