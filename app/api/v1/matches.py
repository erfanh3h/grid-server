"""REST endpoints for both Practice test matches and PvP multiplayer matches."""

from fastapi import APIRouter, Header, Query, Request, status
from fastapi.responses import JSONResponse

from app.core.exceptions import AppError
from app.multiplayer import MatchManager, MatchManagerError, PlayerSessionManager, SessionAuthError
from app.schemas.match import CreateTestMatchRequest, MatchActionRequest
from app.services.match_session_service import MatchSessionError, MatchSessionManager

router = APIRouter(prefix="/matches", tags=["matches"])


def _get_practice_manager(request: Request) -> MatchSessionManager:
    return request.app.state.match_manager


def _get_pvp_manager(request: Request) -> MatchManager:
    return request.app.state.pvp_match_manager


@router.post("/test", status_code=status.HTTP_201_CREATED)
async def create_test_match(
    payload: CreateTestMatchRequest,
    request: Request,
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    """Create a complete practice match session starting in Round 1 PLANNING."""
    manager = _get_practice_manager(request)
    resolved_deck = payload.player_deck
    if resolved_deck is None and authorization and authorization.startswith("Bearer "):
        try:
            sess_mgr: PlayerSessionManager = request.app.state.session_manager
            pid = sess_mgr.verify_token(authorization.removeprefix("Bearer ").strip()).player_id
            prog_svc = getattr(request.app.state, "progression_service", None)
            if prog_svc is not None:
                deck_data = await prog_svc.get_hero_deck(pid)
                resolved_deck = deck_data.get("deck_unit_types")
        except Exception:
            resolved_deck = None
    try:
        session = manager.create_match(
            player_a_id=payload.player_a_id,
            player_b_id=payload.player_b_id,
            match_seed=payload.match_seed,
            planning_seconds=payload.planning_seconds,
            auto_opponent=payload.auto_opponent,
            bot_difficulty=payload.bot_difficulty,
            auto_timers=payload.auto_timers,
            player_a_deck=resolved_deck,
        )
    except MatchSessionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc
    except ValueError as exc:
        raise AppError(
            code="INVALID_BOT_DIFFICULTY",
            message=str(exc),
            status_code=status.HTTP_400_BAD_REQUEST,
        ) from exc
    snap = manager.build_snapshot(session.match.state.match_id, payload.player_a_id)
    return JSONResponse(status_code=status.HTTP_201_CREATED, content=snap)


@router.get("/{match_id}")
async def get_match_snapshot(
    match_id: str,
    request: Request,
    player_id: str = Query(default="player_a", min_length=1),
    after_sequence: int = Query(default=0, ge=0),
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    """Return authoritative player-filtered match snapshot (PvP or Practice)."""
    pvp_mgr = _get_pvp_manager(request)
    if match_id in pvp_mgr._matches:
        resolved_player_id = player_id
        if authorization and authorization.startswith("Bearer "):
            sess_mgr: PlayerSessionManager = request.app.state.session_manager
            try:
                resolved_player_id = sess_mgr.verify_token(
                    authorization.removeprefix("Bearer ").strip()
                ).player_id
            except SessionAuthError as exc:
                raise AppError(exc.code, exc.message, exc.status_code) from exc
        else:
            raise AppError(
                "MISSING_AUTH_TOKEN",
                "PvP match snapshot requires Bearer token.",
                status.HTTP_401_UNAUTHORIZED,
            )
        try:
            snap = pvp_mgr.build_snapshot_for_player(match_id, resolved_player_id)
            return JSONResponse(status_code=status.HTTP_200_OK, content=snap)
        except MatchManagerError as exc:
            raise AppError(exc.code, exc.message, exc.status_code) from exc

    manager = _get_practice_manager(request)
    try:
        snap = manager.build_snapshot(match_id, player_id, after_sequence=after_sequence)
        return JSONResponse(status_code=status.HTTP_200_OK, content=snap)
    except MatchSessionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.post("/{match_id}/actions")
async def submit_match_action(
    match_id: str,
    payload: MatchActionRequest,
    request: Request,
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    """Submit a validated match action over REST (PvP or Practice)."""
    extra = payload.model_extra or {}
    merged = {**payload.payload, **extra}
    pvp_mgr = _get_pvp_manager(request)
    if match_id in pvp_mgr._matches:
        if not authorization or not authorization.startswith("Bearer "):
            raise AppError(
                "MISSING_AUTH_TOKEN",
                "PvP match action requires Bearer token.",
                status.HTTP_401_UNAUTHORIZED,
            )
        sess_mgr: PlayerSessionManager = request.app.state.session_manager
        try:
            sess = sess_mgr.verify_token(authorization.removeprefix("Bearer ").strip())
            snap = await pvp_mgr.process_player_action(
                match_id=match_id,
                player_id=sess.player_id,
                msg_match_id=merged.get("match_id"),
                action_type=payload.action_type,
                payload=merged,
                request_id=payload.request_id,
                action_seq=merged.get("action_seq"),
            )
            return JSONResponse(status_code=status.HTTP_200_OK, content={"ok": True, "view": snap})
        except (SessionAuthError, MatchManagerError) as exc:
            code = getattr(exc, "code", "ACTION_REJECTED")
            status_code = getattr(exc, "status_code", 400)
            raise AppError(code=code, message=str(exc), status_code=status_code) from exc

    manager = _get_practice_manager(request)
    try:
        result = await manager.process_action(
            match_id=match_id,
            player_id=payload.player_id,
            action_type=payload.action_type,
            payload=merged,
            request_id=payload.request_id,
        )
        return JSONResponse(status_code=status.HTTP_200_OK, content=result)
    except MatchSessionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.get("/{match_id}/ai-debug")
async def get_ai_debug_telemetry(match_id: str, request: Request) -> JSONResponse:
    """Development-only endpoint exposing bot strategic decisions (disabled in prod/staging)."""
    settings = request.app.state.settings
    if settings.app_env not in {"development", "test"}:
        raise AppError(
            code="DEBUG_ENDPOINT_DISABLED",
            message="AI debug telemetry is disabled outside development/test environments.",
            status_code=status.HTTP_403_FORBIDDEN,
        )
    manager = _get_practice_manager(request)
    try:
        report = manager.get_ai_debug_report(match_id)
    except MatchSessionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={"available": report is not None, "report": report},
    )
