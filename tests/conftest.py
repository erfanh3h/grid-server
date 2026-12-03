"""Shared pytest fixtures for Gridfront backend tests."""

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from app.config.settings import Settings
from app.main import create_app


@pytest.fixture
def test_settings() -> Settings:
    """Settings targeting an isolated test database on local MongoDB."""
    return Settings(
        app_env="test",
        mongodb_db_name="gridfront_test",
        mongodb_require_replica_set=False,
        log_level="WARNING",
    )


@pytest.fixture
async def client(test_settings: Settings) -> AsyncIterator[AsyncClient]:
    """Async HTTP test client with FastAPI lifespan active."""
    app = create_app(test_settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            yield async_client
