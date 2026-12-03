"""Versioned REST endpoints for authoritative battle lifecycle and state recovery."""

from fastapi import APIRouter, Query, Request, status
from fastapi.responses import JSONResponse

from app.core.exceptions import AppError
from app.domain import HexBoard, HexCoordinate, HexGridUtility, PlayerSide, Unit, UnitType
from app.schemas.battle import StartBattleRequest, SubmitBattleActionRequest
from app.simulation import BattleManager, BattleManagerError, CombatConfig, CombatUnit

router = APIRouter(prefix="/battles", tags=["battles"])


def _get_manager(request: Request) -> BattleManager:
    return request.app.state.battle_manager


@router.post("", status_code=status.HTTP_201_CREATED)
async def start_battle(payload: StartBattleRequest, request: Request) -> JSONResponse:
    """Create and start an authoritative server-managed battle."""
    manager = _get_manager(request)
    config = CombatConfig(
        tick_ms=payload.tick_ms,
        max_ticks=payload.max_ticks,
        battle_seed=payload.battle_seed,
    )
    try:
        if payload.units is None:
            managed = manager.create_default_test_battle(
                player_a_id=payload.player_a_id,
                player_b_id=payload.player_b_id,
                config=config,
            )
        else:
            board = HexBoard()
            combat_units: list[CombatUnit] = []
            for item in payload.units:
                side = PlayerSide(item.owner_side)
                coord = HexCoordinate(item.q, item.r)
                if not HexGridUtility.is_valid(coord):
                    raise AppError("INVALID_COORDINATE", f"Invalid hex ({item.q}, {item.r}).")
                owner_id = payload.player_a_id if side == PlayerSide.A else payload.player_b_id
                unit = Unit.create_tier1(
                    item.unit_id,
                    owner_id,
                    side,
                    UnitType(item.unit_type),
                    position=coord,
                )
                combat_units.append(CombatUnit.from_domain_unit(unit))
            managed = manager.create_battle(
                player_a_id=payload.player_a_id,
                player_b_id=payload.player_b_id,
                units=combat_units,
                board=board,
                config=config,
            )

        if payload.auto_run:
            await manager.start_background_loop(managed.battle_id)

        snapshot = manager.get_snapshot(managed.battle_id, payload.player_a_id, after_sequence=0)
        return JSONResponse(status_code=status.HTTP_201_CREATED, content=snapshot)
    except (BattleManagerError, ValueError) as exc:
        code = getattr(exc, "code", "INVALID_BATTLE_REQUEST")
        status_code = getattr(exc, "status_code", status.HTTP_400_BAD_REQUEST)
        raise AppError(code=code, message=str(exc), status_code=status_code) from exc


@router.get("/{battle_id}")
async def get_battle_snapshot(
    battle_id: str,
    request: Request,
    player_id: str = Query(default="player_a", min_length=1),
    after_sequence: int = Query(default=0, ge=0),
) -> JSONResponse:
    """Return authoritative battle snapshot and ordered missed events for reconnect."""
    manager = _get_manager(request)
    try:
        snapshot = manager.get_snapshot(battle_id, player_id, after_sequence=after_sequence)
        return JSONResponse(status_code=status.HTTP_200_OK, content=snapshot)
    except BattleManagerError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc


@router.post("/{battle_id}/actions")
async def submit_battle_action(
    battle_id: str,
    payload: SubmitBattleActionRequest,
    request: Request,
) -> JSONResponse:
    """Validate and queue a client action; rejects duplicate IDs or fabricated outcomes."""
    manager = _get_manager(request)
    extra_fields = payload.model_extra or {}
    merged_payload = {**payload.payload, **extra_fields}
    try:
        action = manager.submit_action(
            battle_id=battle_id,
            player_id=payload.player_id,
            action_id=payload.action_id,
            action_type=payload.action_type,
            payload=merged_payload,
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content={
                "accepted": True,
                "action_id": action.action_id,
                "scheduled_tick": action.scheduled_tick,
            },
        )
    except BattleManagerError as exc:
        raise AppError(code=exc.code, message=exc.message, status_code=exc.status_code) from exc
