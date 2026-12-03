"""Pydantic request/response schemas for server-authoritative battles."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class BattleUnitInput(BaseModel):
    """Optional validated deployment input for starting a custom test battle."""

    model_config = ConfigDict(extra="forbid")

    unit_id: str = Field(min_length=1, max_length=64)
    owner_side: str = Field(pattern="^(A|B)$")
    unit_type: str
    q: int = Field(ge=-3, le=3)
    r: int = Field(ge=-3, le=3)


class StartBattleRequest(BaseModel):
    """Request payload to start an authoritative server battle."""

    model_config = ConfigDict(extra="forbid")

    player_a_id: str = Field(default="player_a", min_length=1, max_length=64)
    player_b_id: str = Field(default="player_b", min_length=1, max_length=64)
    tick_ms: int = Field(default=250, ge=50, le=2000)
    max_ticks: int = Field(default=180, ge=1, le=600)
    battle_seed: str = Field(default="default-battle-seed", min_length=1, max_length=128)
    auto_run: bool = True
    units: list[BattleUnitInput] | None = None


class SubmitBattleActionRequest(BaseModel):
    """Validated client action submitted during an active battle."""

    model_config = ConfigDict(extra="allow")

    player_id: str = Field(min_length=1, max_length=64)
    action_id: str = Field(min_length=1, max_length=64)
    action_type: str = Field(min_length=1, max_length=64)
    payload: dict[str, Any] = Field(default_factory=dict)
