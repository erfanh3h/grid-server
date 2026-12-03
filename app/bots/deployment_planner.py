"""Intelligent hex deployment and synergy repositioning planner."""

import hashlib
import random
from dataclasses import dataclass

from app.bots.difficulty import DifficultyProfile
from app.bots.formation_planner import FormationPlan, FormationStrategy
from app.bots.opponent_analyzer import OpponentAnalysis
from app.domain import (
    OBJECTIVE_COORDINATES,
    HexBoard,
    HexCoordinate,
    HexGridUtility,
    PlayerSide,
    Unit,
    UnitTier,
    UnitType,
)

_FRONTLINE_TYPES = frozenset({UnitType.GUARDIAN, UnitType.RUNNER})
_BACKLINE_TYPES = frozenset({UnitType.RANGER, UnitType.ARTILLERY})
_SUPPORT_TYPES = frozenset({UnitType.RELAY, UnitType.DISRUPTOR})


@dataclass(frozen=True)
class PlacementScore:
    """Scored candidate hex coordinate for unit deployment or repositioning."""

    coord: HexCoordinate
    score: float
    reason: str


class DeploymentPlanner:
    """Evaluates legal deployment hexes respecting roles, range, auras, and merges."""

    @staticmethod
    def _is_front_row(coord: HexCoordinate, side: PlayerSide) -> bool:
        return coord.r == (-2 if side == PlayerSide.A else 2)

    @staticmethod
    def _is_back_row(coord: HexCoordinate, side: PlayerSide) -> bool:
        return coord.r == (-3 if side == PlayerSide.A else 3)

    def score_cell(
        self,
        *,
        coord: HexCoordinate,
        unit_type: UnitType,
        side: PlayerSide,
        owned_units: list[Unit],
        formation: FormationPlan,
        opponent_analysis: OpponentAnalysis,
        profile: DifficultyProfile,
    ) -> PlacementScore:
        """Score a candidate legal hex for placing unit_type."""
        obj_coord = OBJECTIVE_COORDINATES[formation.primary_objective]
        dist_to_obj = HexGridUtility.distance(coord, obj_coord)
        score = 30.0 - dist_to_obj * 3.5

        is_front = self._is_front_row(coord, side)
        is_back = self._is_back_row(coord, side)

        if unit_type in _FRONTLINE_TYPES:
            score += 18.0 if is_front else -8.0
        elif unit_type in _BACKLINE_TYPES:
            score += 16.0 if is_back else -6.0
            if formation.strategy == FormationStrategy.RANGED_BACKLINE and is_back:
                score += 6.0
        elif unit_type in _SUPPORT_TYPES:
            score += 6.0 if is_front else 4.0

        # Adjacency bonuses: Guardian/Relay auras and Tier-1 merge readiness
        adjacent_allies = 0
        adjacent_same_tier1 = 0
        for ally in owned_units:
            if ally.position is None:
                continue
            if HexGridUtility.distance(coord, ally.position) == 1:
                adjacent_allies += 1
                if ally.unit_type == unit_type and ally.tier == UnitTier.TIER_1:
                    adjacent_same_tier1 += 1

        if unit_type in (UnitType.GUARDIAN, UnitType.RELAY):
            score += adjacent_allies * 9.0
        elif adjacent_allies > 0:
            # Moderate aura synergy, tempered if opponent has Artillery splash threat
            aura_bonus = 6.0 if opponent_analysis.aoe_threats == 0 else 1.0
            score += aura_bonus

        if profile.evaluate_merges and adjacent_same_tier1 > 0:
            score += 22.0 * profile.merge_priority_weight

        # Penalize excessive clustering when opponent was seen fielding Artillery
        if profile.analyze_opponent and opponent_analysis.aoe_threats > 0 and adjacent_allies >= 2:
            score -= 10.0

        # Protect vulnerable backline behind an ally in front row on same/adjacent column
        if unit_type in _BACKLINE_TYPES and is_back:
            has_screen = any(
                a.position is not None
                and self._is_front_row(a.position, side)
                and HexGridUtility.distance(coord, a.position) == 1
                for a in owned_units
            )
            if has_screen:
                score += 12.0

        return PlacementScore(
            coord=coord,
            score=score,
            reason=f"dist_obj={dist_to_obj}, adj={adjacent_allies}, front={is_front}",
        )

    def choose_deployment_cell(
        self,
        *,
        board: HexBoard,
        side: PlayerSide,
        unit_type: UnitType,
        owned_units: list[Unit],
        formation: FormationPlan,
        opponent_analysis: OpponentAnalysis,
        profile: DifficultyProfile,
        seed: str,
        step: int,
    ) -> PlacementScore | None:
        """Return highest-scoring unoccupied legal cell in side's deployment zone."""
        legal = [
            c
            for c in HexGridUtility.deployment_zone(side)
            if board.is_legal_deployment_cell(c, side)
        ]
        if not legal:
            return None

        scored = [
            self.score_cell(
                coord=c,
                unit_type=unit_type,
                side=side,
                owned_units=owned_units,
                formation=formation,
                opponent_analysis=opponent_analysis,
                profile=profile,
            )
            for c in legal
        ]
        scored.sort(key=lambda s: (-s.score, s.coord.q, s.coord.r))

        if profile.suboptimal_noise_bp >= 3000 and len(scored) > 1:
            # Easy bot occasionally picks among top 3 cells deterministically
            digest = hashlib.sha256(f"{seed}|dep|{step}".encode()).digest()
            rng = random.Random(int.from_bytes(digest[:8], "big"))
            top_k = min(3, len(scored))
            return scored[rng.randrange(top_k)]

        return scored[0]

    def plan_reposition(
        self,
        *,
        board: HexBoard,
        side: PlayerSide,
        owned_units: list[Unit],
        formation: FormationPlan,
        opponent_analysis: OpponentAnalysis,
        profile: DifficultyProfile,
    ) -> tuple[Unit, PlacementScore] | None:
        """Find a high-value reposition move (avoiding pointless shuffling)."""
        if not profile.reposition_for_synergy:
            return None

        legal = [
            c
            for c in HexGridUtility.deployment_zone(side)
            if board.is_legal_deployment_cell(c, side)
        ]
        if not legal:
            return None

        best_move: tuple[Unit, PlacementScore, float] | None = None
        for unit in sorted(owned_units, key=lambda u: u.unit_id):
            if unit.position is None:
                continue
            others = [u for u in owned_units if u.unit_id != unit.unit_id]
            current_eval = self.score_cell(
                coord=unit.position,
                unit_type=unit.unit_type,
                side=side,
                owned_units=others,
                formation=formation,
                opponent_analysis=opponent_analysis,
                profile=profile,
            )
            for dest in legal:
                cand_eval = self.score_cell(
                    coord=dest,
                    unit_type=unit.unit_type,
                    side=side,
                    owned_units=others,
                    formation=formation,
                    opponent_analysis=opponent_analysis,
                    profile=profile,
                )
                gain = cand_eval.score - current_eval.score
                if gain >= 14.0:
                    if best_move is None or gain > best_move[2]:
                        best_move = (unit, cand_eval, gain)

        if best_move is None:
            return None
        return best_move[0], best_move[1]
