"""Configurable battle victory and draw resolution system."""

from app.domain import FP_SCALE, ObjectiveControlState, PlayerSide
from app.simulation.models import BattleResult, CombatState


class VictorySystem:
    """Evaluates elimination, timeout, objective scores, and normalized-HP tie-breakers."""

    @staticmethod
    def _normalized_hp(state: CombatState, side: PlayerSide) -> int:
        return sum(
            (u.stats.current_hp * FP_SCALE) // u.stats.max_hp
            for u in state.units.values()
            if u.alive and u.owner_side == side
        )

    @staticmethod
    def _controlled_objectives(state: CombatState, side: PlayerSide) -> int:
        return sum(
            1
            for obj in state.board.objectives.values()
            if obj.control_state == ObjectiveControlState.CONTROLLED and obj.owner_side == side
        )

    @staticmethod
    def _build_result(
        state: CombatState,
        winner_side: PlayerSide | None,
        reason: str,
        alive_a: int,
        alive_b: int,
    ) -> BattleResult:
        ctrl_a = VictorySystem._controlled_objectives(state, PlayerSide.A)
        ctrl_b = VictorySystem._controlled_objectives(state, PlayerSide.B)
        hp_a = VictorySystem._normalized_hp(state, PlayerSide.A)
        hp_b = VictorySystem._normalized_hp(state, PlayerSide.B)
        return BattleResult(
            winner_side=winner_side,
            outcome="WIN" if winner_side is not None else "DRAW",
            reason=reason,
            total_ticks=state.current_tick,
            surviving_counts={"A": alive_a, "B": alive_b},
            objective_scores={
                "A": state.objective_scores[PlayerSide.A],
                "B": state.objective_scores[PlayerSide.B],
            },
            objectives_controlled={"A": ctrl_a, "B": ctrl_b},
            normalized_hp={"A": hp_a, "B": hp_b},
        )

    def evaluate(self, state: CombatState) -> BattleResult | None:
        """Return BattleResult if battle has ended, or None if combat continues."""
        alive_a = sum(1 for u in state.units.values() if u.alive and u.owner_side == PlayerSide.A)
        alive_b = sum(1 for u in state.units.values() if u.alive and u.owner_side == PlayerSide.B)

        if state.config.eliminate_ends_battle:
            if alive_a == 0 and alive_b == 0:
                return self._build_result(
                    state, None, "SIMULTANEOUS_ELIMINATION", alive_a, alive_b
                )
            if alive_a == 0:
                return self._build_result(state, PlayerSide.B, "ELIMINATION", alive_a, alive_b)
            if alive_b == 0:
                return self._build_result(state, PlayerSide.A, "ELIMINATION", alive_a, alive_b)

        if state.current_tick < state.config.max_ticks:
            return None

        # Timeout reached -> resolve via objective scores, controlled count, normalized HP, or draw
        if state.config.enable_objectives:
            score_a = state.objective_scores[PlayerSide.A]
            score_b = state.objective_scores[PlayerSide.B]
            if score_a != score_b:
                winner = PlayerSide.A if score_a > score_b else PlayerSide.B
                return self._build_result(state, winner, "OBJECTIVE_SCORE", alive_a, alive_b)

            ctrl_a = self._controlled_objectives(state, PlayerSide.A)
            ctrl_b = self._controlled_objectives(state, PlayerSide.B)
            if ctrl_a != ctrl_b:
                winner = PlayerSide.A if ctrl_a > ctrl_b else PlayerSide.B
                return self._build_result(state, winner, "OBJECTIVES_CONTROLLED", alive_a, alive_b)
        else:
            if alive_a != alive_b:
                winner = PlayerSide.A if alive_a > alive_b else PlayerSide.B
                return self._build_result(state, winner, "SURVIVING_UNITS", alive_a, alive_b)

        hp_a = self._normalized_hp(state, PlayerSide.A)
        hp_b = self._normalized_hp(state, PlayerSide.B)
        if hp_a != hp_b:
            winner = PlayerSide.A if hp_a > hp_b else PlayerSide.B
            return self._build_result(state, winner, "NORMALIZED_HP", alive_a, alive_b)

        return self._build_result(state, None, "TIMEOUT_DRAW", alive_a, alive_b)
