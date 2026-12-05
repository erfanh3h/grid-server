"""Authenticated progression, profile, economy, rewards, unlock, and history APIs."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api.v1.auth import get_authenticated_session
from app.core.exceptions import AppError
from app.multiplayer import PlayerSession
from app.progression import ProgressionError, ProgressionService

router = APIRouter(tags=["progression"])
SessionDep = Annotated[PlayerSession, Depends(get_authenticated_session)]


class UpdateProfileRequest(BaseModel):
    """Permitted player profile mutations (rejects XP/currency/level fields)."""

    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, min_length=1, max_length=24)
    avatar: str | None = None
    equipped_decoration: str | None = None
    equipped_board_theme: str | None = None
    equipped_unit_skin: str | None = None
    equipped_combat_effect: str | None = None
    equipped_emote: str | None = None


class UpdateLanguageRequest(BaseModel):
    """Preferred UI locale update request."""

    model_config = ConfigDict(extra="forbid")

    preferred_language: str


class EmptyClaimRequest(BaseModel):
    """Strict empty body for daily reward claims so clients cannot supply clocks."""

    model_config = ConfigDict(extra="forbid")


class UpdateDeckRequest(BaseModel):
    """Validated 5-hero battle deck configuration request."""

    model_config = ConfigDict(extra="forbid")

    deck_unit_types: list[str] = Field(min_length=5, max_length=5)


def _svc(request: Request) -> ProgressionService:
    return request.app.state.progression_service


@router.get("/profile/me")
async def get_my_profile(request: Request, session: SessionDep) -> JSONResponse:
    svc = _svc(request)
    try:
        data = await svc.get_private_profile(session.player_id, session.display_name)
        return JSONResponse(status_code=status.HTTP_200_OK, content=data)
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.patch("/profile/me")
async def patch_my_profile(
    payload: UpdateProfileRequest,
    request: Request,
    session: SessionDep,
) -> JSONResponse:
    svc = _svc(request)
    try:
        data = await svc.update_profile(
            session.player_id,
            display_name=payload.display_name,
            avatar=payload.avatar,
            equipped_decoration=payload.equipped_decoration,
            equipped_board_theme=payload.equipped_board_theme,
            equipped_unit_skin=payload.equipped_unit_skin,
            equipped_combat_effect=payload.equipped_combat_effect,
            equipped_emote=payload.equipped_emote,
        )
        return JSONResponse(status_code=status.HTTP_200_OK, content=data)
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.put("/profile/me/language")
async def update_my_language(
    payload: UpdateLanguageRequest,
    request: Request,
    session: SessionDep,
) -> JSONResponse:
    svc = _svc(request)
    try:
        data = await svc.update_language(session.player_id, payload.preferred_language)
        return JSONResponse(status_code=status.HTTP_200_OK, content=data)
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.get("/players/{player_id}/public")
async def get_public_profile(
    player_id: str,
    request: Request,
    _session: SessionDep,
) -> JSONResponse:
    svc = _svc(request)
    try:
        data = await svc.get_public_profile(player_id)
        return JSONResponse(status_code=status.HTTP_200_OK, content=data)
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.get("/progression/me")
async def get_my_progression(request: Request, session: SessionDep) -> JSONResponse:
    svc = _svc(request)
    try:
        repo = svc._require_repo()
        await repo.ensure_player_records(
            player_id=session.player_id,
            display_name=session.display_name,
        )
        data = await repo.get_progression(session.player_id)
        return JSONResponse(status_code=status.HTTP_200_OK, content=data or {})
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.get("/wallet/me")
async def get_my_wallet(request: Request, session: SessionDep) -> JSONResponse:
    svc = _svc(request)
    try:
        repo = svc._require_repo()
        await repo.ensure_player_records(
            player_id=session.player_id,
            display_name=session.display_name,
        )
        data = await repo.get_wallet(session.player_id)
        return JSONResponse(status_code=status.HTTP_200_OK, content=data or {})
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.get("/wallet/transactions")
async def get_my_transactions(
    request: Request,
    session: SessionDep,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> JSONResponse:
    svc = _svc(request)
    try:
        repo = svc._require_repo()
        data = await repo.list_transactions(session.player_id, limit=limit, offset=offset)
        return JSONResponse(status_code=status.HTTP_200_OK, content=data)
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.get("/history/me")
async def get_my_match_history(
    request: Request,
    session: SessionDep,
    limit: int = Query(default=10, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
) -> JSONResponse:
    svc = _svc(request)
    try:
        repo = svc._require_repo()
        data = await repo.list_match_history(session.player_id, limit=limit, offset=offset)
        return JSONResponse(status_code=status.HTTP_200_OK, content=data)
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.get("/statistics/me")
async def get_my_statistics(request: Request, session: SessionDep) -> JSONResponse:
    svc = _svc(request)
    try:
        repo = svc._require_repo()
        await repo.ensure_player_records(
            player_id=session.player_id,
            display_name=session.display_name,
        )
        data = await repo.get_statistics(session.player_id)
        return JSONResponse(status_code=status.HTTP_200_OK, content=data or {})
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.get("/achievements/me")
async def get_my_achievements(request: Request, session: SessionDep) -> JSONResponse:
    svc = _svc(request)
    try:
        items = await svc.get_achievements(session.player_id)
        return JSONResponse(status_code=status.HTTP_200_OK, content={"items": items})
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.post("/achievements/{achievement_id}/claim")
async def claim_achievement(
    achievement_id: str,
    request: Request,
    session: SessionDep,
) -> JSONResponse:
    svc = _svc(request)
    try:
        res = await svc.claim_achievement_reward(session.player_id, achievement_id)
        return JSONResponse(status_code=status.HTTP_200_OK, content=res)
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.get("/rewards/daily")
async def get_daily_rewards(request: Request, session: SessionDep) -> JSONResponse:
    svc = _svc(request)
    try:
        res = await svc.get_daily_reward_status(session.player_id)
        return JSONResponse(status_code=status.HTTP_200_OK, content=res)
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.post("/rewards/daily/claim")
async def claim_daily_reward(
    request: Request,
    session: SessionDep,
    _payload: EmptyClaimRequest | None = None,
) -> JSONResponse:
    svc = _svc(request)
    try:
        res = await svc.claim_daily_reward(session.player_id)
        return JSONResponse(status_code=status.HTTP_200_OK, content=res)
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.get("/unlocks/me")
async def get_my_unlocks(request: Request, session: SessionDep) -> JSONResponse:
    svc = _svc(request)
    try:
        res = await svc.list_unlocks(session.player_id)
        return JSONResponse(status_code=status.HTTP_200_OK, content=res)
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.post("/unlocks/{unlock_id}/acquire")
async def acquire_unlock(
    unlock_id: str,
    request: Request,
    session: SessionDep,
) -> JSONResponse:
    svc = _svc(request)
    try:
        res = await svc.acquire_unlock(session.player_id, unlock_id)
        return JSONResponse(status_code=status.HTTP_200_OK, content=res)
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.get("/deck/me")
async def get_my_deck(request: Request, session: SessionDep) -> JSONResponse:
    svc = _svc(request)
    try:
        res = await svc.get_hero_deck(session.player_id)
        return JSONResponse(status_code=status.HTTP_200_OK, content=res)
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.put("/deck/me")
async def update_my_deck(
    payload: UpdateDeckRequest,
    request: Request,
    session: SessionDep,
) -> JSONResponse:
    svc = _svc(request)
    try:
        res = await svc.update_hero_deck(session.player_id, payload.deck_unit_types)
        return JSONResponse(status_code=status.HTTP_200_OK, content=res)
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.get("/trophy-road/me")
async def get_my_trophy_road(request: Request, session: SessionDep) -> JSONResponse:
    svc = _svc(request)
    try:
        res = await svc.get_trophy_road(session.player_id)
        return JSONResponse(status_code=status.HTTP_200_OK, content=res)
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.post("/trophy-road/{milestone_id}/claim")
async def claim_trophy_milestone_route(
    milestone_id: str,
    request: Request,
    session: SessionDep,
) -> JSONResponse:
    svc = _svc(request)
    try:
        res = await svc.claim_trophy_milestone(session.player_id, milestone_id)
        return JSONResponse(status_code=status.HTTP_200_OK, content=res)
    except ProgressionError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc
