"""Authoritative fixed-timestep combat simulation systems for Gridfront."""

from app.simulation.battle_manager import BattleManager, BattleManagerError, ManagedBattle
from app.simulation.damage import DamageResolution, DamageSystem
from app.simulation.death import DeathSystem
from app.simulation.models import (
    AttackType,
    BattleResult,
    CombatAction,
    CombatConfig,
    CombatEvent,
    CombatState,
    CombatStats,
    CombatUnit,
    DefenseType,
    TargetingPolicy,
)
from app.simulation.movement import MovementSystem
from app.simulation.simulator import CombatSimulator
from app.simulation.skills import SkillSystem
from app.simulation.targeting import TargetingSystem
from app.simulation.victory import VictorySystem

__all__ = [
    "AttackType",
    "BattleManager",
    "BattleManagerError",
    "BattleResult",
    "CombatAction",
    "CombatConfig",
    "CombatEvent",
    "CombatSimulator",
    "CombatState",
    "CombatStats",
    "CombatUnit",
    "DamageResolution",
    "DamageSystem",
    "DeathSystem",
    "DefenseType",
    "ManagedBattle",
    "MovementSystem",
    "SkillSystem",
    "TargetingPolicy",
    "TargetingSystem",
    "VictorySystem",
]
