"""Intelligent hex deployment and synergy repositioning planner."""

import hashlib
import random
from dataclasses import dataclass

from app.bots.difficulty import DifficultyProfile
from app.bots.formation_planner import FormationPlan, FormationStrategy
from app.bots.opponent_analyzer import OpponentAnalysis
from app.domain import (
    HexBoard,
    HexCoordinate,
    HexGridUtility,
    PlayerSide,
    Unit,
    UnitTier,
    UnitType,
    get_unit_definition,
)

_FRONTLINE_TYPES = frozenset({UnitType.GUARDIAN})
_BACKLINE_TYPES = frozenset({UnitType.RANGER, UnitType.ARTILLERY})
_SUPPORT_TYPES = frozenset({UnitType.RELAY, UnitType.RUNNER, UnitType.DISRUPTOR})


@dataclass(frozen=True)
class PlacementScore:
    """Scored candidate hex coordinate for unit deployment or repositioning."""

    coord: HexCoordinate
    score: float
    reason: str


class DeploymentPlanner:
    """Evaluates legal deployment hexes respecting roles, range, auras, and merges."""

    @staticmethod
    def _is_sector_border(coord: HexCoordinate, side: PlayerSide) -> bool:
        enemy_owner = side.opponent.value
        return any(
            HexGridUtility.get_sector_owner(nb) in (enemy_owner, "COMMON")
            for nb in HexGridUtility.neighbors(coord)
        )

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
        """Score a candidate legal hex in a 3x3 sector or the Common center sector."""
        center_coord = HexCoordinate(0, 0)
        dist_center = HexGridUtility.distance(coord, center_coord)
        is_common = HexGridUtility.is_common_zone(coord)
        is_border = self._is_sector_border(coord, side)
        is_interior = not is_border and not is_common
        attack_range = get_unit_definition(unit_type).attack_range
        enemy_owner = side.opponent.value
        reachable_enemy_hexes = sum(
            1
            for c in HexGridUtility.all_coordinates()
            if c != coord
            and HexGridUtility.distance(coord, c) <= attack_range
            and HexGridUtility.get_sector_owner(c) in (enemy_owner, "COMMON")
        )
        score = 32.0 - dist_center * 2.0

        # Prioritize hexes where this unit's attack_range actually reaches enemy/Common tiles
        if reachable_enemy_hexes == 0:
            score -= 28.0
        elif reachable_enemy_hexes == 1:
            score += 8.0
        else:
            score += min(16.0, reachable_enemy_hexes * 3.0)

        if unit_type in _FRONTLINE_TYPES:
            score += 18.0 if is_border else (12.0 if is_common else -6.0)
        elif unit_type in _BACKLINE_TYPES:
            score += 18.0 if is_interior else (-4.0 if is_common else 4.0)
            if formation.strategy == FormationStrategy.RANGED_BACKLINE and is_interior:
                score += 6.0
        elif unit_type in _SUPPORT_TYPES:
            score += 10.0 if (is_common or is_border) else 6.0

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
            # Guardian shields & Relay Solar Pulse heals scale with adjacent allies
            score += adjacent_allies * (11.0 if unit_type == UnitType.RELAY else 9.0)
        elif adjacent_allies > 0:
            aura_bonus = 6.0 if opponent_analysis.aoe_threats == 0 else 1.0
            score += aura_bonus

        if profile.evaluate_merges and adjacent_same_tier1 > 0:
            score += 22.0 * profile.merge_priority_weight

        # Penalize excessive clustering when opponent was seen fielding Artillery
        if profile.analyze_opponent and opponent_analysis.aoe_threats > 0 and adjacent_allies >= 2:
            score -= 12.0

        # Protect vulnerable backline behind a tank/border screen
        if unit_type in _BACKLINE_TYPES and not is_border:
            has_screen = any(
                a.position is not None
                and (
                    self._is_sector_border(a.position, side)
                    or HexGridUtility.is_common_zone(a.position)
                )
                and HexGridUtility.distance(coord, a.position) == 1
                for a in owned_units
            )
            if has_screen:
                score += 12.0

        return PlacementScore(
            coord=coord,
            score=score,
            reason=(
                f"center_d={dist_center}, adj={adjacent_allies}, "
                f"border={is_border}, common={is_common}"
            ),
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

    def plan_swap(
        self,
        *,
        side: PlayerSide,
        owned_units: list[Unit],
        formation: FormationPlan,
        opponent_analysis: OpponentAnalysis,
        profile: DifficultyProfile,
    ) -> tuple[Unit, Unit, float] | None:
        """Swap two placed units when doing so fixes frontline/backline roles on a crowded board."""
        if not profile.reposition_for_synergy or len(owned_units) < 2:
            return None

        units = sorted(
            (u for u in owned_units if u.position is not None),
            key=lambda u: u.unit_id,
        )
        best_swap: tuple[Unit, Unit, float] | None = None
        for idx, ua in enumerate(units):
            for ub in units[idx + 1 :]:
                assert ua.position is not None and ub.position is not None
                if ua.unit_type == ub.unit_type:
                    continue
                others = [u for u in units if u.unit_id not in (ua.unit_id, ub.unit_id)]
                cur_a = self.score_cell(
                    coord=ua.position,
                    unit_type=ua.unit_type,
                    side=side,
                    owned_units=others + [ub],
                    formation=formation,
                    opponent_analysis=opponent_analysis,
                    profile=profile,
                ).score
                cur_b = self.score_cell(
                    coord=ub.position,
                    unit_type=ub.unit_type,
                    side=side,
                    owned_units=others + [ua],
                    formation=formation,
                    opponent_analysis=opponent_analysis,
                    profile=profile,
                ).score
                swapped_a = self.score_cell(
                    coord=ub.position,
                    unit_type=ua.unit_type,
                    side=side,
                    owned_units=others,
                    formation=formation,
                    opponent_analysis=opponent_analysis,
                    profile=profile,
                ).score
                swapped_b = self.score_cell(
                    coord=ua.position,
                    unit_type=ub.unit_type,
                    side=side,
                    owned_units=others,
                    formation=formation,
                    opponent_analysis=opponent_analysis,
                    profile=profile,
                ).score
                gain = (swapped_a + swapped_b) - (cur_a + cur_b)
                if gain >= 16.0 and (best_swap is None or gain > best_swap[2]):
                    best_swap = (ua, ub, gain)

        return best_swap
