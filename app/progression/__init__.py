"""Permanent progression, economy, rewards, unlocks, achievements, and localization exports."""

from app.progression.definitions import (
    ACHIEVEMENT_CATALOG,
    CURRENCY_PREMIUM,
    CURRENCY_SOFT,
    DAILY_REWARD_SCHEDULE,
    DEFAULT_LOCALE,
    DEFAULT_XP_CURVE,
    MATCH_REWARD_TABLE,
    SUPPORTED_LOCALES,
    UNLOCK_CATALOG,
    XPCurveConfig,
    calculate_level_progress,
)
from app.progression.repository import ProgressionError, ProgressionRepository
from app.progression.service import ProgressionService

__all__ = [
    "ACHIEVEMENT_CATALOG",
    "CURRENCY_PREMIUM",
    "CURRENCY_SOFT",
    "DAILY_REWARD_SCHEDULE",
    "DEFAULT_LOCALE",
    "DEFAULT_XP_CURVE",
    "MATCH_REWARD_TABLE",
    "ProgressionError",
    "ProgressionRepository",
    "ProgressionService",
    "SUPPORTED_LOCALES",
    "UNLOCK_CATALOG",
    "XPCurveConfig",
    "calculate_level_progress",
]
