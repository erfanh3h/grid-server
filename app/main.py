"""FastAPI application bootstrap and lifespan management for Gridfront."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.health import router as health_router
from app.api.v1.router import api_v1_router
from app.config.settings import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.database.client import MongoDatabaseManager
from app.database.indexes import ensure_indexes
from app.matchmaking.matchmaking_service import MatchmakingService
from app.multiplayer import MatchManager, PlayerSessionManager
from app.progression import ProgressionRepository, ProgressionService
from app.repositories.match_repository import MatchRepository
from app.services.match_session_service import MatchSessionManager
from app.simulation import BattleManager
from app.websocket.battles import router as battle_ws_router
from app.websocket.matches import router as match_ws_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Connect MongoDB, attach persistence repository, and clean up cleanly on shutdown."""
    settings: Settings = app.state.settings
    db_manager = MongoDatabaseManager(settings)
    battle_manager = app.state.battle_manager
    match_manager = app.state.match_manager
    pvp_match_manager: MatchManager = app.state.pvp_match_manager
    app.state.db_manager = db_manager
    await db_manager.connect()
    topology = await db_manager.check_topology()
    progression_service: ProgressionService = app.state.progression_service
    if topology.connected:
        await ensure_indexes(db_manager.database)
        pvp_match_manager.results.set_repository(MatchRepository(db_manager.database))
        progression_service.set_repository(ProgressionRepository(db_manager.database))
        pvp_match_manager.results.set_progression_service(progression_service)
        match_manager.set_progression_service(progression_service)
        await pvp_match_manager.recover_unfinished_matches()
    try:
        yield
    finally:
        await pvp_match_manager.shutdown()
        await match_manager.shutdown()
        await battle_manager.shutdown()
        await db_manager.close()


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construct and configure the FastAPI application."""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)

    app = FastAPI(
        title=f"{resolved_settings.app_name} API",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.battle_manager = BattleManager()
    app.state.match_manager = MatchSessionManager(app.state.battle_manager)
    app.state.progression_service = ProgressionService()
    app.state.session_manager = PlayerSessionManager(resolved_settings.jwt_secret_key)
    pvp_mgr = MatchManager(
        battle_manager=app.state.battle_manager,
        reconnect_window_seconds=resolved_settings.reconnect_window_seconds,
    )
    app.state.pvp_match_manager = pvp_mgr
    mm_service = MatchmakingService(
        active_match_checker=pvp_mgr.get_active_match_for_player,
        match_factory=lambda p1_id, p1_name, p2_id, p2_name: pvp_mgr.create_pvp_match(
            player_a_id=p1_id,
            player_a_name=p1_name,
            player_b_id=p2_id,
            player_b_name=p2_name,
        ).match_id,
    )
    app.state.matchmaking_service = mm_service

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def attach_request_id(request: Request, call_next) -> Response:
        request_id = request.headers.get("X-Request-ID") or f"req_{uuid4().hex[:12]}"
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response

    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(api_v1_router)
    app.include_router(battle_ws_router)
    app.include_router(match_ws_router)
    return app


app = create_app()
