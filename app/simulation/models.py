"""Core data models and configuration for Gridfront combat simulation."""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from app.domain import (
    FP_SCALE,
    HexBoard,
    HexCoordinate,
    ObjectiveId,
    PlayerSide,
    Unit,
)


class AttackType(str, Enum):
    """Damage delivery category mitigated by armor or magic resistance."""

    PHYSICAL = "PHYSICAL"
    MAGICAL = "MAGICAL"


class DefenseType(str, Enum):
    """Defensive classification extensible for future unit archetypes."""

    STANDARD = "STANDARD"
    ARMORED = "ARMORED"
    ARCANE = "ARCANE"


class TargetingPolicy(str, Enum):
    """Configurable target selection priority policy."""

    NEAREST_FIRST = "NEAREST_FIRST"
    OBJECTIVE_PRIORITY = "OBJECTIVE_PRIORITY"
    LOWEST_HP = "LOWEST_HP"


@dataclass(frozen=True)
class CombatConfig:
    """Configurable parameters for deterministic battle execution."""

    tick_ms: int = 250
    max_ticks: int = 180
    targeting_policy: TargetingPolicy = TargetingPolicy.NEAREST_FIRST
    eliminate_ends_battle: bool = True
    enable_objectives: bool = False
    enable_movement: bool = False
    objective_score_interval_ms: int = 5000
    battle_seed: str = "default-battle-seed"

    def __post_init__(self) -> None:
        if self.tick_ms <= 0:
            raise ValueError("tick_ms must be positive.")
        if self.max_ticks <= 0:
            raise ValueError("max_ticks must be positive.")

    @property
    def objective_score_ticks(self) -> int:
        return max(1, (self.objective_score_interval_ms + self.tick_ms - 1) // self.tick_ms)


@dataclass
class CombatStats:
    """Extensible unit combat stats using integer and fixed-point (FP_SCALE) values."""

    max_hp: int
    current_hp: int
    attack_damage: int
    attack_range: int
    attack_interval_ms: int
    attack_speed_fp: int = FP_SCALE
    move_speed_fp: int = FP_SCALE
    armor: int = 0
    magic_resistance: int = 0
    crit_chance_fp: int = 0
    crit_damage_mult_fp: int = 15_000
    incoming_damage_mult_fp: int = FP_SCALE
    attack_type: AttackType = AttackType.PHYSICAL
    defense_type: DefenseType = DefenseType.STANDARD
    max_energy: int = 0
    current_energy: int = 0
    shield_hp: int = 0
    shield_ticks: int = 0
    slow_ticks: int = 0
    modifiers: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.max_hp <= 0:
            raise ValueError("max_hp must be positive.")
        if self.current_hp < 0 or self.current_hp > self.max_hp:
            raise ValueError("current_hp must satisfy 0 <= current_hp <= max_hp.")
        if self.attack_damage < 0:
            raise ValueError("attack_damage cannot be negative.")
        if self.attack_range < 1:
            raise ValueError("attack_range must be >= 1.")
        if self.attack_interval_ms <= 0:
            raise ValueError("attack_interval_ms must be positive.")
        if self.crit_chance_fp < 0 or self.crit_chance_fp > FP_SCALE:
            raise ValueError("crit_chance_fp must be in 0..10_000.")


@dataclass
class CombatUnit:
    """Mutable simulation-layer unit participating in an authoritative battle."""

    unit_id: str
    owner_id: str
    owner_side: PlayerSide
    unit_type: str
    position: HexCoordinate
    stats: CombatStats
    tier: int = 1
    specialization: str = "NONE"
    move_progress_fp: int = 0
    attack_cooldown_ms_fp: int = 0
    attack_count: int = 0
    current_target_id: str | None = None
    committed_objective_id: ObjectiveId | None = None
    alive: bool = True

    @classmethod
    def from_domain_unit(
        cls,
        unit: Unit,
        *,
        armor: int = 0,
        magic_resistance: int = 0,
        crit_chance_fp: int = 0,
        crit_damage_mult_fp: int = 15_000,
        attack_type: AttackType = AttackType.PHYSICAL,
        defense_type: DefenseType = DefenseType.STANDARD,
    ) -> "CombatUnit":
        """Adapt a domain Unit into a CombatUnit without duplicating baseline stats."""
        if unit.position is None:
            raise ValueError(f"Unit '{unit.unit_id}' must have a board position to enter combat.")
        hero_energy = 4 if unit.unit_type.value in {
            "GUARDIAN",
            "RUNNER",
            "RANGER",
            "ARTILLERY",
            "RELAY",
            "DISRUPTOR",
        } else 0
        return cls(
            unit_id=unit.unit_id,
            owner_id=unit.owner_id,
            owner_side=unit.owner_side,
            unit_type=unit.unit_type.value,
            position=unit.position,
            tier=int(unit.tier),
            specialization=unit.specialization.value,
            stats=CombatStats(
                max_hp=unit.max_hp,
                current_hp=unit.current_hp,
                attack_damage=unit.damage,
                attack_range=unit.attack_range,
                attack_interval_ms=unit.attack_interval_ms,
                move_speed_fp=unit.move_speed_fp,
                armor=armor,
                magic_resistance=magic_resistance,
                crit_chance_fp=crit_chance_fp,
                crit_damage_mult_fp=crit_damage_mult_fp,
                incoming_damage_mult_fp=unit.incoming_damage_mult_fp,
                attack_type=attack_type,
                defense_type=defense_type,
                max_energy=hero_energy,
            ),
            alive=unit.current_hp > 0,
        )

    def to_snapshot_dict(self) -> dict[str, Any]:
        return {
            "unit_id": self.unit_id,
            "owner_id": self.owner_id,
            "owner_side": self.owner_side.value,
            "unit_type": self.unit_type,
            "tier": self.tier,
            "specialization": self.specialization,
            "q": self.position.q,
            "r": self.position.r,
            "max_hp": self.stats.max_hp,
            "current_hp": self.stats.current_hp,
            "shield_hp": self.stats.shield_hp,
            "energy": self.stats.current_energy,
            "max_energy": self.stats.max_energy,
            "attack_damage": self.stats.attack_damage,
            "attack_range": self.stats.attack_range,
            "attack_interval_ms": self.stats.attack_interval_ms,
            "attack_speed_fp": self.stats.attack_speed_fp,
            "move_speed_fp": self.stats.move_speed_fp,
            "armor": self.stats.armor,
            "magic_resistance": self.stats.magic_resistance,
            "crit_chance_fp": self.stats.crit_chance_fp,
            "attack_type": self.stats.attack_type.value,
            "alive": self.alive,
            "current_target_id": self.current_target_id,
        }


@dataclass(frozen=True)
class CombatAction:
    """Validated server-scheduled action queued during an active battle."""

    action_id: str
    player_id: str
    action_type: str
    scheduled_tick: int
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CombatEvent:
    """Structured simulation event emitted for client visual playback and replays."""

    match_id: str
    round_number: int
    tick: int
    sequence: int
    event_type: str
    player_side: PlayerSide | None = None
    unit_ids: tuple[str, ...] = ()
    coords: tuple[dict[str, int], ...] = ()
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "match_id": self.match_id,
            "round_number": self.round_number,
            "tick": self.tick,
            "sequence": self.sequence,
            "event_type": self.event_type,
            "player_side": self.player_side.value if self.player_side is not None else None,
            "unit_ids": list(self.unit_ids),
            "coords": list(self.coords),
            "payload": self.payload,
        }


@dataclass(frozen=True)
class BattleResult:
    """Authoritative final result produced by VictorySystem."""

    winner_side: PlayerSide | None
    outcome: str  # "WIN" or "DRAW"
    reason: str
    total_ticks: int
    surviving_counts: dict[str, int]
    objective_scores: dict[str, int]
    objectives_controlled: dict[str, int]
    normalized_hp: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "winner_side": self.winner_side.value if self.winner_side else None,
            "outcome": self.outcome,
            "reason": self.reason,
            "total_ticks": self.total_ticks,
            "surviving_counts": self.surviving_counts,
            "objective_scores": self.objective_scores,
            "objectives_controlled": self.objectives_controlled,
            "normalized_hp": self.normalized_hp,
        }


@dataclass
class CombatState:
    """Compact mutable state container for one active battle simulation."""

    match_id: str
    round_number: int
    board: HexBoard
    units: dict[str, CombatUnit]
    config: CombatConfig = field(default_factory=CombatConfig)
    current_tick: int = 0
    finished: bool = False
    result: BattleResult | None = None
    objective_scores: dict[PlayerSide, int] = field(
        default_factory=lambda: {PlayerSide.A: 0, PlayerSide.B: 0}
    )
    events: list[CombatEvent] = field(default_factory=list)
    next_sequence: int = 1
    processed_action_ids: set[str] = field(default_factory=set)

    def emit(
        self,
        event_type: str,
        *,
        player_side: PlayerSide | None = None,
        unit_ids: tuple[str, ...] = (),
        coords: tuple[HexCoordinate, ...] = (),
        payload: dict[str, Any] | None = None,
    ) -> CombatEvent:
        event = CombatEvent(
            match_id=self.match_id,
            round_number=self.round_number,
            tick=self.current_tick,
            sequence=self.next_sequence,
            event_type=event_type,
            player_side=player_side,
            unit_ids=unit_ids,
            coords=tuple(c.to_dict() for c in coords),
            payload=payload or {},
        )
        self.next_sequence += 1
        self.events.append(event)
        return event
