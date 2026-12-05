"""Configurable progression, economy, unlock, achievement, and daily reward definitions."""

from dataclasses import dataclass

SUPPORTED_LOCALES: tuple[str, ...] = ("fa-IR", "en-US")
DEFAULT_LOCALE: str = "fa-IR"

CURRENCY_SOFT: str = "SOFT"
CURRENCY_PREMIUM: str = "PREMIUM"


@dataclass(frozen=True)
class XPCurveConfig:
    """Configurable progression XP curve (rebalance-friendly)."""

    base_xp: int = 100
    step_xp: int = 50
    max_level: int = 100
    level_up_soft_reward: int = 25
    milestone_interval: int = 5
    milestone_premium_reward: int = 5

    def xp_required_for_next(self, level: int) -> int:
        if level >= self.max_level:
            return 0
        return self.base_xp + (max(1, level) - 1) * self.step_xp


DEFAULT_XP_CURVE = XPCurveConfig()


def calculate_level_progress(
    total_xp: int,
    curve: XPCurveConfig = DEFAULT_XP_CURVE,
) -> tuple[int, int, int]:
    """Compute (level, xp_into_level, xp_for_next_level) deterministically from total_xp."""
    remaining = max(0, int(total_xp))
    level = 1
    while level < curve.max_level:
        req = curve.xp_required_for_next(level)
        if remaining < req:
            return level, remaining, req
        remaining -= req
        level += 1
    return curve.max_level, remaining, 0


MATCH_REWARD_TABLE: dict[str, dict[str, dict[str, int]]] = {
    "CASUAL": {
        "WIN": {"xp": 60, "soft": 40, "premium": 0},
        "DRAW": {"xp": 35, "soft": 20, "premium": 0},
        "LOSS": {"xp": 25, "soft": 15, "premium": 0},
        "ABANDONED": {"xp": 0, "soft": 0, "premium": 0},
    },
    "PRACTICE": {
        "WIN": {"xp": 30, "soft": 20, "premium": 0},
        "DRAW": {"xp": 15, "soft": 10, "premium": 0},
        "LOSS": {"xp": 10, "soft": 5, "premium": 0},
        "ABANDONED": {"xp": 0, "soft": 0, "premium": 0},
    },
}


@dataclass(frozen=True)
class UnlockDefinition:
    """Cosmetic or customization unlock item (never alters combat stats)."""

    unlock_id: str
    category: str
    name_key: str
    desc_key: str
    soft_cost: int = 0
    min_level: int = 1
    is_default: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "unlock_id": self.unlock_id,
            "category": self.category,
            "name_key": self.name_key,
            "desc_key": self.desc_key,
            "soft_cost": self.soft_cost,
            "min_level": self.min_level,
            "is_default": self.is_default,
        }


UNLOCK_CATALOG: dict[str, UnlockDefinition] = {
    "avatar_commander_default": UnlockDefinition(
        unlock_id="avatar_commander_default",
        category="AVATAR",
        name_key="UNLOCK_AVATAR_COMMANDER_NAME",
        desc_key="UNLOCK_AVATAR_COMMANDER_DESC",
        is_default=True,
    ),
    "avatar_guardian_crest": UnlockDefinition(
        unlock_id="avatar_guardian_crest",
        category="AVATAR",
        name_key="UNLOCK_AVATAR_GUARDIAN_NAME",
        desc_key="UNLOCK_AVATAR_GUARDIAN_DESC",
        soft_cost=100,
    ),
    "avatar_artillery_star": UnlockDefinition(
        unlock_id="avatar_artillery_star",
        category="AVATAR",
        name_key="UNLOCK_AVATAR_ARTILLERY_NAME",
        desc_key="UNLOCK_AVATAR_ARTILLERY_DESC",
        soft_cost=200,
        min_level=3,
    ),
    "decoration_none": UnlockDefinition(
        unlock_id="decoration_none",
        category="PROFILE_DECORATION",
        name_key="UNLOCK_DEC_NONE_NAME",
        desc_key="UNLOCK_DEC_NONE_DESC",
        is_default=True,
    ),
    "decoration_gold_laurel": UnlockDefinition(
        unlock_id="decoration_gold_laurel",
        category="PROFILE_DECORATION",
        name_key="UNLOCK_DEC_LAUREL_NAME",
        desc_key="UNLOCK_DEC_LAUREL_DESC",
        soft_cost=150,
        min_level=2,
    ),
    "board_default": UnlockDefinition(
        unlock_id="board_default",
        category="BOARD_THEME",
        name_key="UNLOCK_BOARD_DEFAULT_NAME",
        desc_key="UNLOCK_BOARD_DEFAULT_DESC",
        is_default=True,
    ),
    "board_obsidian_citadel": UnlockDefinition(
        unlock_id="board_obsidian_citadel",
        category="BOARD_THEME",
        name_key="UNLOCK_BOARD_OBSIDIAN_NAME",
        desc_key="UNLOCK_BOARD_OBSIDIAN_DESC",
        soft_cost=250,
    ),
    "unit_skin_default": UnlockDefinition(
        unlock_id="unit_skin_default",
        category="UNIT_SKIN",
        name_key="UNLOCK_SKIN_DEFAULT_NAME",
        desc_key="UNLOCK_SKIN_DEFAULT_DESC",
        is_default=True,
    ),
    "unit_skin_azure_vanguard": UnlockDefinition(
        unlock_id="unit_skin_azure_vanguard",
        category="UNIT_SKIN",
        name_key="UNLOCK_SKIN_AZURE_NAME",
        desc_key="UNLOCK_SKIN_AZURE_DESC",
        soft_cost=180,
    ),
    "effect_default": UnlockDefinition(
        unlock_id="effect_default",
        category="COMBAT_EFFECT",
        name_key="UNLOCK_EFFECT_DEFAULT_NAME",
        desc_key="UNLOCK_EFFECT_DEFAULT_DESC",
        is_default=True,
    ),
    "effect_solar_burst": UnlockDefinition(
        unlock_id="effect_solar_burst",
        category="COMBAT_EFFECT",
        name_key="UNLOCK_EFFECT_SOLAR_NAME",
        desc_key="UNLOCK_EFFECT_SOLAR_DESC",
        soft_cost=160,
    ),
    "emote_salute": UnlockDefinition(
        unlock_id="emote_salute",
        category="EMOTE",
        name_key="UNLOCK_EMOTE_SALUTE_NAME",
        desc_key="UNLOCK_EMOTE_SALUTE_DESC",
        is_default=True,
    ),
    "emote_gg": UnlockDefinition(
        unlock_id="emote_gg",
        category="EMOTE",
        name_key="UNLOCK_EMOTE_GG_NAME",
        desc_key="UNLOCK_EMOTE_GG_DESC",
        soft_cost=80,
    ),
}


@dataclass(frozen=True)
class AchievementDefinition:
    """Configurable achievement definition using stable localization keys."""

    achievement_id: str
    title_key: str
    desc_key: str
    metric: str
    target: int
    soft_reward: int = 0
    premium_reward: int = 0
    xp_reward: int = 0

    def to_dict(self) -> dict[str, object]:
        return {
            "achievement_id": self.achievement_id,
            "title_key": self.title_key,
            "desc_key": self.desc_key,
            "metric": self.metric,
            "target": self.target,
            "soft_reward": self.soft_reward,
            "premium_reward": self.premium_reward,
            "xp_reward": self.xp_reward,
        }


ACHIEVEMENT_CATALOG: dict[str, AchievementDefinition] = {
    "ach_first_match": AchievementDefinition(
        achievement_id="ach_first_match",
        title_key="ACH_FIRST_MATCH_TITLE",
        desc_key="ACH_FIRST_MATCH_DESC",
        metric="total_matches",
        target=1,
        soft_reward=50,
        xp_reward=25,
    ),
    "ach_first_win": AchievementDefinition(
        achievement_id="ach_first_win",
        title_key="ACH_FIRST_WIN_TITLE",
        desc_key="ACH_FIRST_WIN_DESC",
        metric="wins",
        target=1,
        soft_reward=75,
        xp_reward=50,
    ),
    "ach_win_10": AchievementDefinition(
        achievement_id="ach_win_10",
        title_key="ACH_WIN_10_TITLE",
        desc_key="ACH_WIN_10_DESC",
        metric="wins",
        target=10,
        soft_reward=250,
        premium_reward=10,
        xp_reward=150,
    ),
    "ach_matches_100": AchievementDefinition(
        achievement_id="ach_matches_100",
        title_key="ACH_MATCHES_100_TITLE",
        desc_key="ACH_MATCHES_100_DESC",
        metric="total_matches",
        target=100,
        soft_reward=500,
        premium_reward=20,
        xp_reward=300,
    ),
    "ach_first_merge": AchievementDefinition(
        achievement_id="ach_first_merge",
        title_key="ACH_FIRST_MERGE_TITLE",
        desc_key="ACH_FIRST_MERGE_DESC",
        metric="total_merges",
        target=1,
        soft_reward=50,
        xp_reward=25,
    ),
    "ach_merge_100": AchievementDefinition(
        achievement_id="ach_merge_100",
        title_key="ACH_MERGE_100_TITLE",
        desc_key="ACH_MERGE_100_DESC",
        metric="total_merges",
        target=100,
        soft_reward=300,
        premium_reward=10,
        xp_reward=200,
    ),
    "ach_level_5": AchievementDefinition(
        achievement_id="ach_level_5",
        title_key="ACH_LEVEL_5_TITLE",
        desc_key="ACH_LEVEL_5_DESC",
        metric="account_level",
        target=5,
        soft_reward=150,
        premium_reward=10,
    ),
    "ach_streak_3": AchievementDefinition(
        achievement_id="ach_streak_3",
        title_key="ACH_STREAK_3_TITLE",
        desc_key="ACH_STREAK_3_DESC",
        metric="best_win_streak",
        target=3,
        soft_reward=150,
        premium_reward=5,
        xp_reward=100,
    ),
}


DAILY_REWARD_SCHEDULE: tuple[dict[str, int], ...] = (
    {"day": 1, "soft": 50, "premium": 0, "xp": 20},
    {"day": 2, "soft": 75, "premium": 0, "xp": 25},
    {"day": 3, "soft": 100, "premium": 0, "xp": 35},
    {"day": 4, "soft": 125, "premium": 0, "xp": 40},
    {"day": 5, "soft": 150, "premium": 5, "xp": 50},
    {"day": 6, "soft": 200, "premium": 0, "xp": 60},
    {"day": 7, "soft": 300, "premium": 10, "xp": 100},
)

DECK_SIZE: int = 5
CANONICAL_HERO_IDS: tuple[str, ...] = (
    "GUARDIAN",
    "RUNNER",
    "RANGER",
    "ARTILLERY",
    "RELAY",
    "DISRUPTOR",
)
DEFAULT_HERO_DECK: tuple[str, ...] = (
    "GUARDIAN",
    "RUNNER",
    "RANGER",
    "ARTILLERY",
    "RELAY",
)

HERO_META_CATALOG: tuple[dict[str, object], ...] = (
    {
        "unit_type": "GUARDIAN",
        "name_key": "UNIT_GUARDIAN",
        "role_key": "ROLE_TANK_AND_DEFENSIVE_FORMATION_SUPPORT",
        "skill_id": "AEGIS_BULWARK",
        "skill_key": "SKILL_AEGIS_BULWARK",
        "skill_desc_key": "SKILL_AEGIS_BULWARK_DESC",
    },
    {
        "unit_type": "RUNNER",
        "name_key": "UNIT_RUNNER",
        "role_key": "ROLE_FAST_OBJECTIVE_CONTROL",
        "skill_id": "SHADOW_DASH",
        "skill_key": "SKILL_SHADOW_DASH",
        "skill_desc_key": "SKILL_SHADOW_DASH_DESC",
    },
    {
        "unit_type": "RANGER",
        "name_key": "UNIT_RANGER",
        "role_key": "ROLE_LONG_RANGE_DAMAGE",
        "skill_id": "TWIN_VOLLEY",
        "skill_key": "SKILL_TWIN_VOLLEY",
        "skill_desc_key": "SKILL_TWIN_VOLLEY_DESC",
    },
    {
        "unit_type": "ARTILLERY",
        "name_key": "UNIT_ARTILLERY",
        "role_key": "ROLE_AREA_DAMAGE",
        "skill_id": "SIEGE_BARRAGE",
        "skill_key": "SKILL_SIEGE_BARRAGE",
        "skill_desc_key": "SKILL_SIEGE_BARRAGE_DESC",
    },
    {
        "unit_type": "RELAY",
        "name_key": "UNIT_RELAY",
        "role_key": "ROLE_FORMATION_SUPPORT",
        "skill_id": "SOLAR_PULSE",
        "skill_key": "SKILL_SOLAR_PULSE",
        "skill_desc_key": "SKILL_SOLAR_PULSE_DESC",
    },
    {
        "unit_type": "DISRUPTOR",
        "name_key": "UNIT_DISRUPTOR",
        "role_key": "ROLE_ENEMY_MOVEMENT_DISRUPTION",
        "skill_id": "STASIS_NOVA",
        "skill_key": "SKILL_STASIS_NOVA",
        "skill_desc_key": "SKILL_STASIS_NOVA_DESC",
    },
)

TROPHY_DELTA_TABLE: dict[str, dict[str, int]] = {
    "CASUAL": {"WIN": 30, "DRAW": 5, "LOSS": -12, "ABANDONED": -15},
    "PRACTICE": {"WIN": 10, "DRAW": 2, "LOSS": 0, "ABANDONED": 0},
}


@dataclass(frozen=True)
class TrophyMilestone:
    """Trophy Road arena tier and milestone reward definition."""

    milestone_id: str
    required_trophies: int
    arena_key: str
    soft_reward: int = 0
    premium_reward: int = 0
    xp_reward: int = 0

    def to_dict(self) -> dict[str, object]:
        return {
            "milestone_id": self.milestone_id,
            "required_trophies": self.required_trophies,
            "arena_key": self.arena_key,
            "soft_reward": self.soft_reward,
            "premium_reward": self.premium_reward,
            "xp_reward": self.xp_reward,
        }


TROPHY_ROAD_MILESTONES: tuple[TrophyMilestone, ...] = (
    TrophyMilestone(
        milestone_id="tr_courtyard",
        required_trophies=0,
        arena_key="ARENA_COURTYARD",
        soft_reward=25,
        xp_reward=15,
    ),
    TrophyMilestone(
        milestone_id="tr_sunstone",
        required_trophies=30,
        arena_key="ARENA_SUNSTONE",
        soft_reward=50,
        xp_reward=25,
    ),
    TrophyMilestone(
        milestone_id="tr_emerald",
        required_trophies=80,
        arena_key="ARENA_EMERALD",
        soft_reward=75,
        xp_reward=40,
    ),
    TrophyMilestone(
        milestone_id="tr_citadel",
        required_trophies=150,
        arena_key="ARENA_CITADEL",
        soft_reward=100,
        premium_reward=5,
        xp_reward=60,
    ),
    TrophyMilestone(
        milestone_id="tr_colosseum",
        required_trophies=250,
        arena_key="ARENA_COLOSSEUM",
        soft_reward=125,
        premium_reward=10,
        xp_reward=80,
    ),
    TrophyMilestone(
        milestone_id="tr_grandmaster",
        required_trophies=400,
        arena_key="ARENA_GRANDMASTER",
        soft_reward=150,
        premium_reward=15,
        xp_reward=120,
    ),
)


def compute_arena_key(trophies: int) -> str:
    """Return the highest unlocked Trophy Road arena key for a trophy count."""
    val = max(0, int(trophies))
    current = TROPHY_ROAD_MILESTONES[0].arena_key
    for ms in TROPHY_ROAD_MILESTONES:
        if val >= ms.required_trophies:
            current = ms.arena_key
    return current
