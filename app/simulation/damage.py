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
    ) -> tuple[int, int, bool]:
        """Compute (raw_after_crit, final_mitigated_damage, is_critical) deterministically."""
        raw_damage = attacker.stats.attack_damage
        is_critical = DamageSystem._roll_crit(
            battle_seed=battle_seed,
            tick=tick,
            attacker_id=attacker.unit_id,
            attack_seq=attack_seq,
            crit_chance_fp=attacker.stats.crit_chance_fp,
        )
        if is_critical:
            raw_damage = round_half_up(raw_damage * attacker.stats.crit_damage_mult_fp, FP_SCALE)

        if attacker.stats.attack_type == AttackType.MAGICAL:
            resistance = max(0, target.stats.magic_resistance)
        else:
            resistance = max(0, target.stats.armor)

        mitigation_fp = round_half_up(100 * FP_SCALE, 100 + resistance)
        after_res = round_half_up(raw_damage * mitigation_fp, FP_SCALE)
        after_incoming = round_half_up(after_res * target.stats.incoming_damage_mult_fp, FP_SCALE)
        final_damage = max(1, after_incoming) if attacker.stats.attack_damage > 0 else 0
        return raw_damage, final_damage, is_critical

    def apply_attack(
        self,
        attacker: CombatUnit,
        target: CombatUnit,
        state: CombatState,
    ) -> DamageResolution | None:
        """Execute an authoritative attack from attacker to target and emit combat events."""
        if not attacker.alive or not target.alive:
            return None

        attacker.attack_count += 1
        state.emit(
            "AttackStarted",
            player_side=attacker.owner_side,
            unit_ids=(attacker.unit_id, target.unit_id),
            coords=(attacker.position, target.position),
            payload={
                "attacker_id": attacker.unit_id,
                "target_id": target.unit_id,
                "attack_type": attacker.stats.attack_type.value,
            },
        )

        raw_damage, final_damage, is_critical = self.calculate_damage(
            attacker,
            target,
            battle_seed=state.config.battle_seed,
            tick=state.current_tick,
            attack_seq=attacker.attack_count,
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

        target.stats.current_hp = max(0, target.stats.current_hp - final_damage)
        state.emit(
            "DamageApplied",
            player_side=attacker.owner_side,
            unit_ids=(attacker.unit_id, target.unit_id),
            coords=(target.position,),
            payload={
                "attacker_id": attacker.unit_id,
                "target_id": target.unit_id,
                "attack_type": attacker.stats.attack_type.value,
                "raw_damage": raw_damage,
                "damage": final_damage,
                "is_critical": is_critical,
                "remaining_hp": target.stats.current_hp,
                "max_hp": target.stats.max_hp,
            },
        )
        return DamageResolution(
            raw_damage=raw_damage,
            final_damage=final_damage,
            is_critical=is_critical,
            attack_type=attacker.stats.attack_type,
            target_remaining_hp=target.stats.current_hp,
        )
