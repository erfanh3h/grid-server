"""Unit instance domain model with ownership validation and serialization."""

from dataclasses import dataclass
from typing import Any

from app.domain.enums import PlayerSide, UnitSpecialization, UnitTier, UnitType
from app.domain.hex_grid import HexCoordinate
from app.domain.unit_stats import FP_SCALE, compute_tier_stats, get_unit_definition


@dataclass
class Unit:
    """Represents a concrete unit placed on the Gridfront battlefield."""

    unit_id: str
    owner_id: str
    owner_side: PlayerSide
    unit_type: UnitType
    tier: UnitTier
    specialization: UnitSpecialization
    position: HexCoordinate | None
    max_hp: int
    current_hp: int
    damage: int
    attack_range: int
    attack_interval_ms: int
    move_speed_fp: int
    incoming_damage_mult_fp: int = FP_SCALE

    def __post_init__(self) -> None:
        if not self.unit_id:
            raise ValueError("unit_id must be non-empty.")
        if not self.owner_id:
            raise ValueError("owner_id must be non-empty.")
        if self.max_hp <= 0:
            raise ValueError("max_hp must be positive.")
        if self.current_hp < 0 or self.current_hp > self.max_hp:
            raise ValueError("current_hp must satisfy 0 <= current_hp <= max_hp.")

    @property
    def is_alive(self) -> bool:
        """Return True while unit has remaining health."""
        return self.current_hp > 0

    def validate_owner(self, player_id: str) -> bool:
        """Verify whether the given player owns this unit."""
        return self.owner_id == player_id

    @classmethod
    def create_tier1(
        cls,
        unit_id: str,
        owner_id: str,
        owner_side: PlayerSide,
        unit_type: UnitType,
        position: HexCoordinate | None = None,
    ) -> "Unit":
        """Create a full-health Tier-1 unit using centralized baseline stats."""
        definition = get_unit_definition(unit_type)
        return cls(
            unit_id=unit_id,
            owner_id=owner_id,
            owner_side=owner_side,
            unit_type=unit_type,
            tier=UnitTier.TIER_1,
            specialization=UnitSpecialization.NONE,
            position=position,
            max_hp=definition.max_hp,
            current_hp=definition.max_hp,
            damage=definition.damage,
            attack_range=definition.attack_range,
            attack_interval_ms=definition.attack_interval_ms,
            move_speed_fp=definition.move_speed_fp,
            incoming_damage_mult_fp=FP_SCALE,
        )

    @classmethod
    def create_with_tier(
        cls,
        *,
        unit_id: str,
        owner_id: str,
        owner_side: PlayerSide,
        unit_type: UnitType,
        tier: UnitTier,
        specialization: UnitSpecialization = UnitSpecialization.NONE,
        position: HexCoordinate | None = None,
    ) -> "Unit":
        """Create a full-health unit scaled to the given star tier."""
        definition = get_unit_definition(unit_type)
        max_hp, damage, interval_ms, incoming_fp = compute_tier_stats(
            unit_type, tier, specialization
        )
        return cls(
            unit_id=unit_id,
            owner_id=owner_id,
            owner_side=owner_side,
            unit_type=unit_type,
            tier=tier,
            specialization=specialization,
            position=position,
            max_hp=max_hp,
            current_hp=max_hp,
            damage=damage,
            attack_range=definition.attack_range,
            attack_interval_ms=interval_ms,
            move_speed_fp=definition.move_speed_fp,
            incoming_damage_mult_fp=incoming_fp,
        )

    def clone_full_hp(self) -> "Unit":
        """Return a fresh full-HP copy preserving identity, position, and star tier."""
        return Unit(
            unit_id=self.unit_id,
            owner_id=self.owner_id,
            owner_side=self.owner_side,
            unit_type=self.unit_type,
            tier=self.tier,
            specialization=self.specialization,
            position=self.position,
            max_hp=self.max_hp,
            current_hp=self.max_hp,
            damage=self.damage,
            attack_range=self.attack_range,
            attack_interval_ms=self.attack_interval_ms,
            move_speed_fp=self.move_speed_fp,
            incoming_damage_mult_fp=self.incoming_damage_mult_fp,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize unit state into a JSON-safe dictionary."""
        return {
            "unit_id": self.unit_id,
            "owner_id": self.owner_id,
            "owner_side": self.owner_side.value,
            "unit_type": self.unit_type.value,
            "tier": int(self.tier),
            "specialization": self.specialization.value,
            "position": self.position.to_dict() if self.position is not None else None,
            "max_hp": self.max_hp,
            "current_hp": self.current_hp,
            "damage": self.damage,
            "attack_range": self.attack_range,
            "attack_interval_ms": self.attack_interval_ms,
            "move_speed_fp": self.move_speed_fp,
            "incoming_damage_mult_fp": self.incoming_damage_mult_fp,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Unit":
        """Deserialize a Unit from a dictionary."""
        pos_data = data.get("position")
        return cls(
            unit_id=str(data["unit_id"]),
            owner_id=str(data["owner_id"]),
            owner_side=PlayerSide(data["owner_side"]),
            unit_type=UnitType(data["unit_type"]),
            tier=UnitTier(int(data["tier"])),
            specialization=UnitSpecialization(data["specialization"]),
            position=HexCoordinate.from_dict(pos_data) if pos_data is not None else None,
            max_hp=int(data["max_hp"]),
            current_hp=int(data["current_hp"]),
            damage=int(data["damage"]),
            attack_range=int(data["attack_range"]),
            attack_interval_ms=int(data["attack_interval_ms"]),
            move_speed_fp=int(data["move_speed_fp"]),
            incoming_damage_mult_fp=int(data.get("incoming_damage_mult_fp", FP_SCALE)),
        )
