"""Guest session authentication endpoints and Bearer token dependency."""

from fastapi import APIRouter, Header, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.core.exceptions import AppError
from app.multiplayer import PlayerSession, PlayerSessionManager, SessionAuthError
from app.progression import DEFAULT_LOCALE, ProgressionError, ProgressionService

router = APIRouter(prefix="/auth", tags=["auth"])


class GuestLoginRequest(BaseModel):
    """Creates an anonymous guest session with signed access token."""

    model_config = ConfigDict(extra="forbid")

    display_name: str = Field(default="Commander", min_length=1, max_length=24)
    preferred_language: str | None = None


def get_authenticated_session(
    request: Request,
    authorization: str | None = Header(default=None),
) -> PlayerSession:
    """Validate Bearer token via PlayerSessionManager."""
    if not authorization or not authorization.startswith("Bearer "):
        raise AppError(
            code="MISSING_AUTH_TOKEN",
            message="Authorization: Bearer <token> header is required.",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )
    token = authorization.removeprefix("Bearer ").strip()
    session_mgr: PlayerSessionManager = request.app.state.session_manager
    try:
        return session_mgr.verify_token(token)
    except SessionAuthError as exc:
        raise AppError(
            code=exc.code,
            message=exc.message,
            status_code=exc.status_code,
        ) from exc


@router.post("/guest", status_code=status.HTTP_201_CREATED)
async def create_guest_session(
    payload: GuestLoginRequest,
    request: Request,
) -> JSONResponse:
    """Issue a signed guest player session token and initialize persistent profile."""
    session_mgr: PlayerSessionManager = request.app.state.session_manager
    prog: ProgressionService | None = getattr(request.app.state, "progression_service", None)
    try:
        locale = (
            prog.normalize_locale(payload.preferred_language)
            if prog is not None
            else (payload.preferred_language or DEFAULT_LOCALE)
        )
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc

    session, token = session_mgr.create_guest_session(display_name=payload.display_name)
    if prog is not None:
        await prog.ensure_player_initialized(
            player_id=session.player_id,
            display_name=session.display_name,
            preferred_language=locale,
        )
    return JSONResponse(
        status_code=status.HTTP_201_CREATED,
        content={
            "player_id": session.player_id,
            "display_name": session.display_name,
            "preferred_language": locale,
            "session_id": session.session_id,
            "access_token": token,
            "expires_at": session.expires_at,
        },
    )
