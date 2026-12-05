"""Deterministic damage, mitigation, and seeded critical-hit calculations."""

import hashlib
from dataclasses import dataclass

from app.domain import FP_SCALE
from app.services.formation_validator import round_half_up
from app.simulation.models import AttackType, CombatState, CombatUnit


@dataclass(frozen=True)
class DamageResolution:
    """Result of a single resolved attack hit."""

    raw_damage: int
    final_damage: int
    is_critical: bool
    attack_type: AttackType
    target_remaining_hp: int


class DamageSystem:
    """Centralized, deterministic damage pipeline supporting armor, MR, and crits."""

    @staticmethod
    def _roll_crit(
        battle_seed: str,
        tick: int,
        attacker_id: str,
        attack_seq: int,
        crit_chance_fp: int,
    ) -> bool:
        if crit_chance_fp <= 0:
            return False
        if crit_chance_fp >= FP_SCALE:
            return True
        token = f"{battle_seed}|t{tick}|a{attacker_id}|s{attack_seq}".encode()
        digest = hashlib.sha256(token).digest()
        roll_bp = int.from_bytes(digest[:8], byteorder="big") % FP_SCALE
        return roll_bp < crit_chance_fp

    @staticmethod
    def calculate_damage(
        attacker: CombatUnit,
        target: CombatUnit,
        *,
        battle_seed: str,
        tick: int,
        attack_seq: int,
        damage_mult_pct: int = 100,
        override_attack_type: AttackType | None = None,
    ) -> tuple[int, int, bool]:
        """Compute (raw_after_crit, final_mitigated_damage, is_critical) deterministically."""
        raw_damage = round_half_up(attacker.stats.attack_damage * damage_mult_pct, 100)
        is_critical = DamageSystem._roll_crit(
            battle_seed=battle_seed,
            tick=tick,
            attacker_id=attacker.unit_id,
            attack_seq=attack_seq,
            crit_chance_fp=attacker.stats.crit_chance_fp,
        )
        if is_critical:
            raw_damage = round_half_up(raw_damage * attacker.stats.crit_damage_mult_fp, FP_SCALE)

        atk_type = override_attack_type or attacker.stats.attack_type
        if atk_type == AttackType.MAGICAL:
            resistance = max(0, target.stats.magic_resistance)
        else:
            resistance = max(0, target.stats.armor)

        mitigation_fp = round_half_up(100 * FP_SCALE, 100 + resistance)
        after_res = round_half_up(raw_damage * mitigation_fp, FP_SCALE)
        after_incoming = round_half_up(after_res * target.stats.incoming_damage_mult_fp, FP_SCALE)
        final_damage = max(1, after_incoming) if attacker.stats.attack_damage > 0 else 0
        return raw_damage, final_damage, is_critical

    @staticmethod
    def _consume_shield_and_hp(target: CombatUnit, amount: int) -> None:
        rem = amount
        if target.stats.shield_hp > 0:
            absorbed = min(target.stats.shield_hp, rem)
            target.stats.shield_hp -= absorbed
            rem -= absorbed
            if target.stats.shield_hp == 0:
                target.stats.shield_ticks = 0
        if rem > 0:
            target.stats.current_hp = max(0, target.stats.current_hp - rem)

    def apply_direct_damage(
        self,
        attacker: CombatUnit,
        target: CombatUnit,
        amount: int,
        state: CombatState,
    ) -> None:
        """Apply direct splash/AoE damage cleanly with shield absorption and energy gain."""
        if not target.alive or amount <= 0:
            return
        self._consume_shield_and_hp(target, amount)
        if target.stats.max_energy > 0 and target.stats.current_hp > 0:
            target.stats.current_energy = min(
                target.stats.max_energy, target.stats.current_energy + 1
            )
        state.emit(
            "DamageApplied",
            player_side=attacker.owner_side,
            unit_ids=(attacker.unit_id, target.unit_id),
            coords=(target.position,),
            payload={
                "attacker_id": attacker.unit_id,
                "target_id": target.unit_id,
                "attack_type": attacker.stats.attack_type.value,
                "raw_damage": amount,
                "damage": amount,
                "is_critical": False,
                "remaining_hp": target.stats.current_hp,
                "max_hp": target.stats.max_hp,
                "shield_hp": target.stats.shield_hp,
                "target_energy": target.stats.current_energy,
                "target_max_energy": target.stats.max_energy,
            },
        )

    def apply_attack(
        self,
        attacker: CombatUnit,
        target: CombatUnit,
        state: CombatState,
        *,
        damage_mult_pct: int = 100,
        override_attack_type: AttackType | None = None,
    ) -> DamageResolution | None:
        """Execute an authoritative attack from attacker to target and emit combat events."""
        if not attacker.alive or not target.alive:
            return None

        atk_type = override_attack_type or attacker.stats.attack_type
        attacker.attack_count += 1
        if attacker.stats.max_energy > 0 and damage_mult_pct == 100:
            attacker.stats.current_energy = min(
                attacker.stats.max_energy, attacker.stats.current_energy + 1
            )
        state.emit(
            "AttackStarted",
            player_side=attacker.owner_side,
            unit_ids=(attacker.unit_id, target.unit_id),
            coords=(attacker.position, target.position),
            payload={
                "attacker_id": attacker.unit_id,
                "target_id": target.unit_id,
                "attack_type": atk_type.value,
                "attacker_energy": attacker.stats.current_energy,
                "attacker_max_energy": attacker.stats.max_energy,
            },
        )

        raw_damage, final_damage, is_critical = self.calculate_damage(
            attacker,
            target,
            battle_seed=state.config.battle_seed,
            tick=state.current_tick,
            attack_seq=attacker.attack_count,
            damage_mult_pct=damage_mult_pct,
            override_attack_type=override_attack_type,
        )

        if is_critical:
            state.emit(
                "CriticalHit",
                player_side=attacker.owner_side,
                unit_ids=(attacker.unit_id, target.unit_id),
                coords=(target.position,),
                payload={
                    "attacker_id": attacker.unit_id,
                    "target_id": target.unit_id,
                    "crit_damage": raw_damage,
                },
            )

        self._consume_shield_and_hp(target, final_damage)
        if target.stats.max_energy > 0 and target.stats.current_hp > 0:
            target.stats.current_energy = min(
                target.stats.max_energy, target.stats.current_energy + 1
            )
        state.emit(
            "DamageApplied",
            player_side=attacker.owner_side,
            unit_ids=(attacker.unit_id, target.unit_id),
            coords=(target.position,),
            payload={
                "attacker_id": attacker.unit_id,
                "target_id": target.unit_id,
                "attack_type": atk_type.value,
                "raw_damage": raw_damage,
                "damage": final_damage,
                "is_critical": is_critical,
                "remaining_hp": target.stats.current_hp,
                "max_hp": target.stats.max_hp,
                "shield_hp": target.stats.shield_hp,
                "target_energy": target.stats.current_energy,
                "target_max_energy": target.stats.max_energy,
            },
        )
        return DamageResolution(
            raw_damage=raw_damage,
            final_damage=final_damage,
            is_critical=is_critical,
            attack_type=atk_type,
            target_remaining_hp=target.stats.current_hp,
        )
