"""Fixed-timestep deterministic combat simulation loop."""

from app.domain import (
    FP_SCALE,
    HexBoard,
    HexGridUtility,
    ObjectiveControlState,
    PlayerSide,
)
from app.services.formation_validator import round_half_up
from app.simulation.damage import DamageSystem
from app.simulation.death import DeathSystem
from app.simulation.models import (
    BattleResult,
    CombatAction,
    CombatConfig,
    CombatState,
    CombatUnit,
)
from app.simulation.movement import MovementSystem
from app.simulation.skills import SkillSystem
from app.simulation.targeting import TargetingSystem
from app.simulation.victory import VictorySystem


class CombatSimulator:
    """Executes deterministic fixed-tick combat independent of rendering or networking."""

    def __init__(
        self,
        movement_system: MovementSystem | None = None,
        targeting_system: TargetingSystem | None = None,
        damage_system: DamageSystem | None = None,
        death_system: DeathSystem | None = None,
        victory_system: VictorySystem | None = None,
        skill_system: SkillSystem | None = None,
    ) -> None:
        self.movement = movement_system or MovementSystem()
        self.targeting = targeting_system or TargetingSystem()
        self.damage = damage_system or DamageSystem()
        self.death = death_system or DeathSystem()
        self.victory = victory_system or VictorySystem()
        self.skills = skill_system or SkillSystem()

    @staticmethod
    def create_state(
        *,
        match_id: str,
        round_number: int,
        board: HexBoard,
        units: list[CombatUnit],
        config: CombatConfig | None = None,
    ) -> CombatState:
        """Build CombatState, synchronize board occupancy, and emit BattleStarted."""
        resolved_cfg = config or CombatConfig()
        unit_map = {u.unit_id: u for u in units}
        for cell in board.cells.values():
            cell.occupant_unit_id = None
        for u in unit_map.values():
            if u.alive:
                board.get_cell(u.position).occupant_unit_id = u.unit_id

        state = CombatState(
            match_id=match_id,
            round_number=round_number,
            board=board,
            units=unit_map,
            config=resolved_cfg,
        )
        state.emit(
            "BattleStarted",
            payload={
                "tick_ms": resolved_cfg.tick_ms,
                "max_ticks": resolved_cfg.max_ticks,
                "unit_count": len(unit_map),
                "units": [unit_map[uid].to_snapshot_dict() for uid in sorted(unit_map.keys())],
            },
        )
        return state

    def _evaluate_objectives(self, state: CombatState) -> None:
        """Update objective control states and award periodic capture points."""
        if not state.config.enable_objectives:
            return

        alive_units = [u for u in state.units.values() if u.alive]
        units_by_coord = {u.position: u for u in alive_units}
        score_ticks = state.config.objective_score_ticks

        for obj_id in sorted(state.board.objectives.keys(), key=lambda o: o.value):
            obj = state.board.objectives[obj_id]
            occupant = units_by_coord.get(obj.coordinate)
            if occupant is None:
                obj.control_state = ObjectiveControlState.NEUTRAL
                obj.owner_side = None
                obj.control_ticks = 0
                continue

            has_nearby_enemy = any(
                u.owner_side != occupant.owner_side
                and HexGridUtility.distance(u.position, obj.coordinate) <= 1
                for u in alive_units
            )
            if has_nearby_enemy:
                was_contested = obj.control_state == ObjectiveControlState.CONTESTED
                obj.control_state = ObjectiveControlState.CONTESTED
                obj.owner_side = None
                obj.control_ticks = 0
                if not was_contested:
                    state.emit(
                        "ObjectiveContested",
                        coords=(obj.coordinate,),
                        payload={"objective_id": obj.objective_id.value},
                    )
                continue

            previous_owner = obj.owner_side
            previous_state = obj.control_state
            obj.control_state = ObjectiveControlState.CONTROLLED
            obj.owner_side = occupant.owner_side

            was_controlled_by_same = (
                previous_state == ObjectiveControlState.CONTROLLED
                and previous_owner == occupant.owner_side
            )
            if not was_controlled_by_same:
                obj.control_ticks = 1
                state.emit(
                    "ObjectiveCaptured",
                    player_side=occupant.owner_side,
                    unit_ids=(occupant.unit_id,),
                    coords=(obj.coordinate,),
                    payload={
                        "objective_id": obj.objective_id.value,
                        "owner_side": occupant.owner_side.value,
                    },
                )
            else:
                obj.control_ticks += 1

            if obj.control_ticks >= score_ticks:
                obj.control_ticks = 0
                state.objective_scores[occupant.owner_side] += 1
                state.emit(
                    "ObjectiveScored",
                    player_side=occupant.owner_side,
                    coords=(obj.coordinate,),
                    payload={
                        "objective_id": obj.objective_id.value,
                        "owner_side": occupant.owner_side.value,
                        "scores": {
                            "A": state.objective_scores[PlayerSide.A],
                            "B": state.objective_scores[PlayerSide.B],
                        },
                    },
                )

    def step_tick(
        self,
        state: CombatState,
        actions: list[CombatAction] | None = None,
    ) -> BattleResult | None:
        """Advance simulation by exactly one fixed tick; returns BattleResult on completion."""
        if state.finished:
            return state.result

        state.current_tick += 1

        # 1) Deduplicate scheduled actions (reject/skip duplicates)
        if actions:
            for action in actions:
                if action.action_id in state.processed_action_ids:
                    continue
                state.processed_action_ids.add(action.action_id)

        # 2) Effect & aura refresh + optional Movement sub-phase
        self.skills.refresh_tick_effects(state)
        if state.config.enable_movement:
            self.movement.step(state)
            self.skills.refresh_tick_effects(state)

        # 3) Combat sub-phase against start-of-combat alive snapshot (prevents turn-order bias)
        combat_snapshot = sorted(
            (u for u in state.units.values() if u.alive),
            key=lambda u: u.unit_id,
        )
        for attacker in combat_snapshot:
            if not attacker.alive:
                continue
            cooldown_recovery = (state.config.tick_ms * attacker.stats.attack_speed_fp)
            attacker.attack_cooldown_ms_fp = max(
                0, attacker.attack_cooldown_ms_fp - cooldown_recovery
            )
            if attacker.attack_cooldown_ms_fp > 0:
                continue

            target = self.targeting.select_target(attacker, combat_snapshot, state)
            if target is None:
                continue

            if self.skills.can_cast_skill(attacker):
                self.skills.cast_signature_skill(
                    attacker, target, combat_snapshot, self.damage, state
                )
            else:
                res = self.damage.apply_attack(attacker, target, state)
                if res is not None:
                    if attacker.unit_type == "ARTILLERY":
                        splash = max(1, round_half_up(res.final_damage * 35, 100))
                        for enemy in combat_snapshot:
                            if (
                                enemy.alive
                                and enemy.owner_side != attacker.owner_side
                                and enemy.unit_id != target.unit_id
                                and HexGridUtility.distance(target.position, enemy.position) <= 1
                            ):
                                self.damage.apply_direct_damage(attacker, enemy, splash, state)
                    elif attacker.unit_type == "DISRUPTOR":
                        target.stats.slow_ticks = max(target.stats.slow_ticks, 6)
            attacker.attack_cooldown_ms_fp += attacker.stats.attack_interval_ms * FP_SCALE

        # 4) Simultaneous death processing
        self.death.process_deaths(state)

        # 5) Objective control and scoring
        self._evaluate_objectives(state)

        # 6) Victory / timeout check
        result = self.victory.evaluate(state)
        if result is not None:
            state.finished = True
            state.result = result
            state.emit(
                "BattleEnded",
                player_side=result.winner_side,
                payload=result.to_dict(),
            )
        return result

    def run_to_completion(
        self,
        state: CombatState,
        scheduled_actions: dict[int, list[CombatAction]] | None = None,
    ) -> BattleResult:
        """Run deterministic simulation loop until completion or max_ticks."""
        actions_map = scheduled_actions or {}
        # Handle edge case where battle starts with an empty side
        if not state.finished:
            initial_check = self.victory.evaluate(state)
            if initial_check is not None:
                state.finished = True
                state.result = initial_check
                state.emit(
                    "BattleEnded",
                    player_side=initial_check.winner_side,
                    payload=initial_check.to_dict(),
                )
                return initial_check

        while not state.finished:
            tick_actions = actions_map.get(state.current_tick + 1)
            self.step_tick(state, actions=tick_actions)
        assert state.result is not None
        return state.result
