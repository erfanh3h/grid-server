"""Matchmaking queue REST endpoints (join, cancel, status)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api.v1.auth import get_authenticated_session
from app.core.exceptions import AppError
from app.matchmaking.matchmaking_service import MatchmakingError, MatchmakingService
from app.multiplayer import PlayerSession

router = APIRouter(prefix="/matchmaking", tags=["matchmaking"])
SessionDep = Annotated[PlayerSession, Depends(get_authenticated_session)]


class JoinQueueRequest(BaseModel):
    """Validated queue join request."""

    model_config = ConfigDict(extra="forbid")

    mode: str = Field(default="CASUAL", pattern="^(CASUAL)$")


@router.post("/queue")
async def join_queue(
    payload: JoinQueueRequest,
    request: Request,
    session: SessionDep,
) -> JSONResponse:
    """Enter matchmaking queue or pair immediately with a waiting opponent."""
    mm: MatchmakingService = request.app.state.matchmaking_service
    try:
        result = mm.join_queue(
            player_id=session.player_id,
            display_name=session.display_name,
            mode=payload.mode,
        )
        return JSONResponse(status_code=status.HTTP_200_OK, content=result)
    except MatchmakingError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.delete("/queue")
async def cancel_queue(
    request: Request,
    session: SessionDep,
) -> JSONResponse:
    """Cancel active matchmaking queue search."""
    mm: MatchmakingService = request.app.state.matchmaking_service
    result = mm.cancel_queue(session.player_id)
    return JSONResponse(status_code=status.HTTP_200_OK, content=result)


@router.get("/status")
async def queue_status(
    request: Request,
    session: SessionDep,
) -> JSONResponse:
    """Poll current matchmaking queue status (IDLE, QUEUED, MATCH_FOUND)."""
    mm: MatchmakingService = request.app.state.matchmaking_service
    result = mm.get_status(session.player_id)
    return JSONResponse(status_code=status.HTTP_200_OK, content=result)
