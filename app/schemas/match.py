"""Pydantic request schemas for authoritative match lifecycle routes."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class CreateTestMatchRequest(BaseModel):
    """Creates a full playable 1v1 match (Planning -> Battle -> Results)."""

    model_config = ConfigDict(extra="forbid")

    player_a_id: str = Field(default="player_a", min_length=1, max_length=64)
    player_b_id: str = Field(default="bot_practice", min_length=1, max_length=64)
    planning_seconds: int = Field(default=20, ge=5, le=120)
    match_seed: str | None = Field(default=None, max_length=128)
    auto_opponent: bool = True
    bot_difficulty: str = Field(default="NORMAL", min_length=1, max_length=32)
    auto_timers: bool = True
    player_deck: list[str] | None = Field(default=None, min_length=5, max_length=5)


class MatchActionRequest(BaseModel):
    """Validated client action for planning or round transition."""

    model_config = ConfigDict(extra="allow")

    player_id: str = Field(min_length=1, max_length=64)
    request_id: str = Field(min_length=1, max_length=64)
    action_type: str = Field(min_length=1, max_length=64)
    payload: dict[str, Any] = Field(default_factory=dict)
