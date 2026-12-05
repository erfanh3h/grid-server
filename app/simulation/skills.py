"""Deterministic Hero energy, shield, aura, and signature active skill system."""

from app.domain import FP_SCALE, HexGridUtility
from app.services.formation_validator import round_half_up
from app.simulation.damage import DamageSystem
from app.simulation.models import AttackType, CombatState, CombatUnit

SKILL_NAMES: dict[str, str] = {
    "GUARDIAN": "AEGIS_BULWARK",
    "RUNNER": "SHADOW_DASH",
    "RANGER": "TWIN_VOLLEY",
    "ARTILLERY": "SIEGE_BARRAGE",
    "RELAY": "SOLAR_PULSE",
    "DISRUPTOR": "STASIS_NOVA",
}


class SkillSystem:
    """Manages per-tick buffs/auras, energy charging, and Hero signature active skills."""

    @staticmethod
    def refresh_tick_effects(state: CombatState) -> None:
        """Decrement temporary timers and recompute Guardian/Relay spatial auras."""
        alive_units = sorted(
            (u for u in state.units.values() if u.alive),
            key=lambda u: u.unit_id,
        )
        for u in alive_units:
            if u.stats.slow_ticks > 0:
                u.stats.slow_ticks -= 1
            if u.stats.shield_ticks > 0:
                u.stats.shield_ticks -= 1
                if u.stats.shield_ticks == 0:
                    u.stats.shield_hp = 0

            # Recompute Relay attack-speed aura (+10% atk speed if adjacent friendly Relay)
            has_relay_aura = any(
                ally.unit_id != u.unit_id
                and ally.owner_side == u.owner_side
                and ally.unit_type == "RELAY"
                and HexGridUtility.distance(u.position, ally.position) == 1
                for ally in alive_units
            )
            base_as = 11_000 if has_relay_aura else FP_SCALE
            if u.stats.slow_ticks > 0 and not state.config.enable_movement:
                u.stats.attack_speed_fp = round_half_up(base_as * 7_500, FP_SCALE)
            else:
                u.stats.attack_speed_fp = base_as

            # Recompute Guardian defense aura (-10% dmg if adjacent friendly Guardian)
            has_guardian_aura = any(
                ally.unit_id != u.unit_id
                and ally.owner_side == u.owner_side
                and ally.unit_type == "GUARDIAN"
                and HexGridUtility.distance(u.position, ally.position) == 1
                for ally in alive_units
            )
            base_inc = u.stats.modifiers.get("base_incoming_fp", u.stats.incoming_damage_mult_fp)
            u.stats.modifiers["base_incoming_fp"] = base_inc
            u.stats.incoming_damage_mult_fp = (
                round_half_up(base_inc * 9_000, FP_SCALE) if has_guardian_aura else base_inc
            )

    @staticmethod
    def can_cast_skill(unit: CombatUnit) -> bool:
        return (
            unit.alive
            and unit.stats.max_energy > 0
            and unit.stats.current_energy >= unit.stats.max_energy
            and unit.unit_type in SKILL_NAMES
        )

    @staticmethod
    def cast_signature_skill(
        caster: CombatUnit,
        primary_target: CombatUnit,
        combat_snapshot: list[CombatUnit],
        damage_system: DamageSystem,
        state: CombatState,
    ) -> None:
        """Execute caster's Hero signature skill and reset energy to 0."""
        caster.stats.current_energy = 0
        skill_name = SKILL_NAMES[caster.unit_type]
        tier = max(1, caster.tier)
        affected: list[str] = []

        if caster.unit_type == "GUARDIAN":
            shield_amt = 45 + (tier - 1) * 30
            shield_range = max(1, caster.stats.attack_range)
            for ally in combat_snapshot:
                if (
                    ally.alive
                    and ally.owner_side == caster.owner_side
                    and HexGridUtility.distance(caster.position, ally.position) <= shield_range
                ):
                    ally.stats.shield_hp = max(ally.stats.shield_hp, shield_amt)
                    ally.stats.shield_ticks = 16
                    affected.append(ally.unit_id)

        elif caster.unit_type == "RUNNER":
            # Heavy strike + flank hop (when movement enabled) on empty neighbor tile
            damage_system.apply_attack(caster, primary_target, state, damage_mult_pct=175)
            affected.append(primary_target.unit_id)
            if state.config.enable_movement:
                occupied = {u.position for u in state.units.values() if u.alive}
                for nbr in HexGridUtility.neighbors(primary_target.position):
                    if nbr not in occupied and HexGridUtility.distance(caster.position, nbr) == 1:
                        prev = caster.position
                        if state.board.has_cell(prev):
                            state.board.get_cell(prev).occupant_unit_id = None
                        if state.board.has_cell(nbr):
                            state.board.get_cell(nbr).occupant_unit_id = caster.unit_id
                        caster.position = nbr
                        state.emit(
                            "UnitMoved",
                            player_side=caster.owner_side,
                            unit_ids=(caster.unit_id,),
                            coords=(prev, nbr),
                            payload={
                                "unit_id": caster.unit_id,
                                "from": prev.to_dict(),
                                "to": nbr.to_dict(),
                            },
                        )
                        break

        elif caster.unit_type == "RANGER":
            # Twin piercing shot: primary + second closest in range
            damage_system.apply_attack(caster, primary_target, state, damage_mult_pct=125)
            affected.append(primary_target.unit_id)
            extra = next(
                (
                    u
                    for u in sorted(
                        combat_snapshot,
                        key=lambda x: (
                            HexGridUtility.distance(caster.position, x.position),
                            x.unit_id,
                        ),
                    )
                    if u.alive
                    and u.owner_side != caster.owner_side
                    and u.unit_id != primary_target.unit_id
                    and HexGridUtility.distance(caster.position, u.position)
                    <= caster.stats.attack_range
                ),
                None,
            )
            if extra is not None:
                damage_system.apply_attack(caster, extra, state, damage_mult_pct=115)
                affected.append(extra.unit_id)

        elif caster.unit_type == "ARTILLERY":
            # Heavy Siege Barrage + 50% AoE splash around target
            res = damage_system.apply_attack(caster, primary_target, state, damage_mult_pct=150)
            affected.append(primary_target.unit_id)
            if res is not None:
                splash = max(1, round_half_up(res.final_damage * 50, 100))
                for enemy in combat_snapshot:
                    if (
                        enemy.alive
                        and enemy.owner_side != caster.owner_side
                        and enemy.unit_id != primary_target.unit_id
                        and HexGridUtility.distance(primary_target.position, enemy.position) <= 1
                    ):
                        damage_system.apply_direct_damage(caster, enemy, splash, state)
                        affected.append(enemy.unit_id)

        elif caster.unit_type == "RELAY":
            # Solar Pulse: heal self + allies within ability range
            heal_amt = 25 + (tier - 1) * 18
            heal_range = max(1, caster.stats.attack_range)
            for ally in combat_snapshot:
                if (
                    ally.alive
                    and ally.owner_side == caster.owner_side
                    and HexGridUtility.distance(caster.position, ally.position) <= heal_range
                ):
                    before = ally.stats.current_hp
                    ally.stats.current_hp = min(ally.stats.max_hp, ally.stats.current_hp + heal_amt)
                    gained = ally.stats.current_hp - before
                    affected.append(ally.unit_id)
                    state.emit(
                        "UnitHealed",
                        player_side=caster.owner_side,
                        unit_ids=(caster.unit_id, ally.unit_id),
                        coords=(ally.position,),
                        payload={
                            "caster_id": caster.unit_id,
                            "target_id": ally.unit_id,
                            "amount": gained if gained > 0 else heal_amt,
                            "remaining_hp": ally.stats.current_hp,
                            "max_hp": ally.stats.max_hp,
                        },
                    )

        elif caster.unit_type == "DISRUPTOR":
            # Stasis Nova: magical pulse + slow within distance 1 of primary target
            for enemy in combat_snapshot:
                if (
                    enemy.alive
                    and enemy.owner_side != caster.owner_side
                    and HexGridUtility.distance(primary_target.position, enemy.position) <= 1
                ):
                    damage_system.apply_attack(
                        caster,
                        enemy,
                        state,
                        damage_mult_pct=115,
                        override_attack_type=AttackType.MAGICAL,
                    )
                    enemy.stats.slow_ticks = max(enemy.stats.slow_ticks, 8)
                    affected.append(enemy.unit_id)

        state.emit(
            "SkillCast",
            player_side=caster.owner_side,
            unit_ids=(caster.unit_id, *affected),
            coords=(caster.position,),
            payload={
                "unit_id": caster.unit_id,
                "unit_type": caster.unit_type,
                "skill_name": skill_name,
                "target_id": primary_target.unit_id,
                "affected_ids": affected,
                "energy": caster.stats.current_energy,
                "max_energy": caster.stats.max_energy,
                "shield_hp": caster.stats.shield_hp,
            },
        )
