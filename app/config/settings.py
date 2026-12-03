"""Centralized environment-driven configuration for Gridfront backend."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    """Application settings loaded from environment variables and root `.env`."""

    model_config = SettingsConfigDict(
        env_file=str(_ROOT_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "Gridfront"
    app_env: Literal["development", "test", "staging", "production"] = "development"
    app_host: str = "127.0.0.1"
    app_port: int = Field(default=8000, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://127.0.0.1:8000", "http://localhost:8000"]
    )

    jwt_secret_key: str = "dev-only-insecure-secret-change-me"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = Field(default=15, ge=1)
    refresh_token_expire_days: int = Field(default=14, ge=1)

    mongodb_uri: str = "mongodb://127.0.0.1:27017"
    mongodb_db_name: str = "gridfront"
    mongodb_server_selection_timeout_ms: int = Field(default=3000, ge=500)
    mongodb_require_replica_set: bool = False

    reconnect_window_seconds: int = Field(default=30, ge=5, le=120)
    snapshot_interval_ticks: int = Field(default=20, ge=1)

    @model_validator(mode="after")
    def validate_production_safety(self) -> "Settings":
        """Reject insecure default secrets outside development/test environments."""
        if self.app_env in {"staging", "production"}:
            if "insecure" in self.jwt_secret_key or len(self.jwt_secret_key) < 32:
                raise ValueError(
                    "JWT_SECRET_KEY must be replaced with a >=32-char secret in staging/production."
                )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
