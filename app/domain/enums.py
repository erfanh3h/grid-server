"""Authoritative domain enumerations for Gridfront."""

from enum import Enum


class PlayerSide(str, Enum):
    """Canonical battlefield side assignment."""

    A = "A"
    B = "B"

    @property
    def opponent(self) -> "PlayerSide":
        """Return the opposing player side."""
        return PlayerSide.B if self == PlayerSide.A else PlayerSide.A


class ObjectiveId(str, Enum):
    """Identifiers for the three battlefield objectives."""

    LEFT = "LEFT"
    CENTER = "CENTER"
    RIGHT = "RIGHT"


class ObjectiveControlState(str, Enum):
    """Possible control states for an objective tile."""

    NEUTRAL = "NEUTRAL"
    CONTROLLED = "CONTROLLED"
    CONTESTED = "CONTESTED"


class UnitType(str, Enum):
    """The six initial abstract unit types."""

    GUARDIAN = "GUARDIAN"
    RUNNER = "RUNNER"
    RANGER = "RANGER"
    ARTILLERY = "ARTILLERY"
    RELAY = "RELAY"
    DISRUPTOR = "DISRUPTOR"


class UnitTier(int, Enum):
    """Unit star rank tier (1..3)."""

    TIER_1 = 1
    TIER_2 = 2
    TIER_3 = 3


class UnitSpecialization(str, Enum):
    """Tier-2 merge specialization path."""

    NONE = "NONE"
    OFFENSIVE = "OFFENSIVE"
    DEFENSIVE = "DEFENSIVE"


class TacticalCommandType(str, Enum):
    """Player tactical commands selectable during planning."""

    OVERDRIVE = "OVERDRIVE"
    FOCUS_FIRE = "FOCUS_FIRE"
    FORTIFY = "FORTIFY"


class MatchMode(str, Enum):
    """Supported match modes."""

    PRACTICE = "PRACTICE"
    CASUAL = "CASUAL"
    RANKED = "RANKED"


class MatchStatus(str, Enum):
    """High-level lifecycle status of a match."""

    CREATED = "CREATED"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    ABANDONED = "ABANDONED"
    INTERRUPTED = "INTERRUPTED"


class RoundPhase(str, Enum):
    """Phases within a single match round."""

    PLANNING = "PLANNING"
    REVEAL = "REVEAL"
    BATTLE = "BATTLE"
    ROUND_END = "ROUND_END"
