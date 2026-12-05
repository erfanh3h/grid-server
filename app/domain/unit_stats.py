"""Centralized, versioned unit statistics and star-tier scaling for Gridfront."""

from dataclasses import dataclass

from app.domain.enums import UnitSpecialization, UnitTier, UnitType

RULESET_VERSION: str = "2.0.0"
FP_SCALE: int = 10_000


def _round_half_up(numerator: int, denominator: int) -> int:
    return (numerator + denominator // 2) // denominator


@dataclass(frozen=True)
class UnitDefinition:
    """Immutable baseline Tier-1 statistics for a unit archetype."""

    unit_type: UnitType
    role: str
    max_hp: int
    damage: int
    attack_range: int
    attack_interval_ms: int
    move_speed_fp: int  # Hex tiles per second * FP_SCALE (10_000)

    def to_dict(self) -> dict[str, int | str]:
        return {
            "unit_type": self.unit_type.value,
            "role": self.role,
            "max_hp": self.max_hp,
            "damage": self.damage,
            "attack_range": self.attack_range,
            "attack_interval_ms": self.attack_interval_ms,
            "move_speed_fp": self.move_speed_fp,
        }


# Tier multipliers (percentage scaled by 100 for exact deterministic integer math).
TIER_STAT_MULTIPLIERS: dict[UnitTier, tuple[int, int, int]] = {
    # (hp_pct, dmg_pct, interval_pct)
    UnitTier.TIER_1: (100, 100, 100),
    UnitTier.TIER_2: (160, 150, 90),
    UnitTier.TIER_3: (240, 215, 80),
}

_SPEC_MULTIPLIERS: dict[UnitSpecialization, tuple[int, int, int, int]] = {
    # (hp_pct, dmg_pct, interval_pct, incoming_damage_mult_fp)
    UnitSpecialization.OFFENSIVE: (125, 150, 90, FP_SCALE),
    UnitSpecialization.DEFENSIVE: (170, 115, 100, 8_000),
}


def compute_tier_stats(
    unit_type: UnitType,
    tier: UnitTier,
    specialization: UnitSpecialization = UnitSpecialization.NONE,
) -> tuple[int, int, int, int]:
    """Return deterministic (max_hp, damage, attack_interval_ms, incoming_damage_mult_fp)."""
    base = get_unit_definition(unit_type)
    if tier == UnitTier.TIER_2 and specialization in _SPEC_MULTIPLIERS:
        hp_pct, dmg_pct, int_pct, incoming_fp = _SPEC_MULTIPLIERS[specialization]
    else:
        hp_pct, dmg_pct, int_pct = TIER_STAT_MULTIPLIERS[tier]
        incoming_fp = FP_SCALE

    return (
        _round_half_up(base.max_hp * hp_pct, 100),
        _round_half_up(base.damage * dmg_pct, 100),
        _round_half_up(base.attack_interval_ms * int_pct, 100),
        incoming_fp,
    )


UNIT_DEFINITIONS: dict[UnitType, UnitDefinition] = {
    UnitType.GUARDIAN: UnitDefinition(
        unit_type=UnitType.GUARDIAN,
        role="Tank and defensive formation support",
        max_hp=180,
        damage=18,
        attack_range=1,
        attack_interval_ms=1250,
        move_speed_fp=7000,
    ),
    UnitType.RUNNER: UnitDefinition(
        unit_type=UnitType.RUNNER,
        role="Fast flanker",
        max_hp=80,
        damage=11,
        attack_range=1,
        attack_interval_ms=800,
        move_speed_fp=13500,
    ),
    UnitType.RANGER: UnitDefinition(
        unit_type=UnitType.RANGER,
        role="Long-range damage",
        max_hp=95,
        damage=22,
        attack_range=3,
        attack_interval_ms=1500,
        move_speed_fp=6500,
    ),
    UnitType.ARTILLERY: UnitDefinition(
        unit_type=UnitType.ARTILLERY,
        role="Area damage",
        max_hp=110,
        damage=28,
        attack_range=2,
        attack_interval_ms=2000,
        move_speed_fp=5500,
    ),
    UnitType.RELAY: UnitDefinition(
        unit_type=UnitType.RELAY,
        role="Formation support",
        max_hp=120,
        damage=8,
        attack_range=1,
        attack_interval_ms=1400,
        move_speed_fp=6500,
    ),
    UnitType.DISRUPTOR: UnitDefinition(
        unit_type=UnitType.DISRUPTOR,
        role="Enemy movement disruption",
        max_hp=100,
        damage=14,
        attack_range=2,
        attack_interval_ms=1300,
        move_speed_fp=7000,
    ),
}


def get_unit_definition(unit_type: UnitType) -> UnitDefinition:
    """Return the centralized Tier-1 baseline definition for unit_type."""
    return UNIT_DEFINITIONS[unit_type]
