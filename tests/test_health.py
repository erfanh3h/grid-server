"""Health endpoint and MongoDB infrastructure tests."""

from httpx import ASGITransport, AsyncClient

from app.config.settings import Settings
from app.database.indexes import COLLECTION_INDEXES, ensure_indexes
from app.main import create_app


async def test_health_endpoint_with_local_mongodb(client: AsyncClient) -> None:
    """GET /health returns 200 and reports MongoDB connectivity."""
    response = await client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["service"] == "Gridfront"
    assert data["database"]["connected"] is True
    assert "X-Request-ID" in response.headers


async def test_health_endpoint_degraded_when_mongodb_unreachable() -> None:
    """GET /health returns 503 degraded when MongoDB is unreachable."""
    bad_settings = Settings(
        _env_file=None,
        app_env="test",
        mongodb_uri="mongodb://127.0.0.1:29999",
        mongodb_server_selection_timeout_ms=500,
    )
    app = create_app(bad_settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            response = await ac.get("/health")
    assert response.status_code == 503
    data = response.json()
    assert data["status"] == "degraded"
    assert data["database"]["connected"] is False


async def test_ensure_indexes_is_idempotent(test_settings: Settings) -> None:
    """Index initialization creates all 8 schema collections and can be safely re-run."""
    app = create_app(test_settings)
    async with app.router.lifespan_context(app):
        db = app.state.db_manager.database
        first_run = await ensure_indexes(db)
        second_run = await ensure_indexes(db)
        assert set(first_run.keys()) == set(COLLECTION_INDEXES.keys())
        assert set(second_run.keys()) == set(COLLECTION_INDEXES.keys())
        await app.state.db_manager.client.drop_database(test_settings.mongodb_db_name)
