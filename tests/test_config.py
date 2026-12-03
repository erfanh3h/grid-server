"""Configuration and structured error handling tests."""

import pytest

from app.config.settings import Settings


def test_default_development_settings() -> None:
    """Default development settings load cleanly with expected defaults."""
    settings = Settings(_env_file=None)
    assert settings.app_name == "Gridfront"
    assert settings.app_port == 8000
    assert settings.reconnect_window_seconds == 30
    assert settings.mongodb_db_name == "gridfront"


def test_production_rejects_insecure_default_secret() -> None:
    """Staging and production environments must reject default insecure JWT secret."""
    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        Settings(_env_file=None, app_env="production")
