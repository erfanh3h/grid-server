"""Unified WebSocket gateway for PvP multiplayer (MatchManager) and Practice matches."""

import asyncio
import json

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from app.multiplayer import MatchManager, MatchManagerError, PlayerSessionManager, SessionAuthError
from app.services.match_session_service import MatchSessionError, MatchSessionManager

router = APIRouter()


@router.websocket("/ws/v1/matches/{match_id}")
async def match_websocket(
    websocket: WebSocket,
    match_id: str,
    player_id: str = Query(default="player_a"),
    after_sequence: int = Query(default=0, ge=0),
    state_version: int | None = Query(default=None),
    token: str | None = Query(default=None),
) -> None:
    """Stream authoritative snapshots, deltas, combat events, and reconnect recovery."""
    pvp_mgr: MatchManager = websocket.app.state.pvp_match_manager
    if match_id in pvp_mgr._matches:
        await _handle_pvp_ws(
            websocket=websocket,
            pvp_mgr=pvp_mgr,
            match_id=match_id,
            after_sequence=after_sequence,
            state_version=state_version,
            query_token=token,
        )
        return

    await _handle_practice_ws(
        websocket=websocket,
        match_id=match_id,
        player_id=player_id,
        after_sequence=after_sequence,
    )


async def _handle_pvp_ws(
    *,
    websocket: WebSocket,
    pvp_mgr: MatchManager,
    match_id: str,
    after_sequence: int,
    state_version: int | None,
    query_token: str | None,
) -> None:
    auth_header = websocket.headers.get("authorization", "")
    raw_token = (
        auth_header.removeprefix("Bearer ").strip()
        if auth_header.startswith("Bearer ")
        else (query_token or "")
    )
    sess_mgr: PlayerSessionManager = websocket.app.state.session_manager
    try:
        session = sess_mgr.verify_token(raw_token)
        conn, initial_frames = pvp_mgr.handle_player_connect(
            match_id=match_id,
            player_id=session.player_id,
            after_sequence=after_sequence,
            client_state_version=state_version,
        )
    except (SessionAuthError, MatchManagerError) as exc:
        await websocket.close(code=1008, reason=getattr(exc, "code", "UNAUTHORIZED"))
        return

    await websocket.accept()
    try:
        for frame in initial_frames:
            await websocket.send_json(frame)

        async def _sender() -> None:
            while True:
                msg = await conn.queue.get()
                if msg.get("_control") == "CLOSE_DUPLICATE":
                    await websocket.close(code=1008, reason="DUPLICATE_SESSION")
                    return
                await websocket.send_json(msg)

        async def _receiver() -> None:
            try:
                while True:
                    raw_text = await websocket.receive_text()
                    try:
                        data = json.loads(raw_text)
                    except json.JSONDecodeError:
                        await websocket.send_json(
                            {
                                "protocol_version": "1.0",
                                "type": "ACTION_REJECTED",
                                "match_id": match_id,
                                "payload": {
                                    "code": "INVALID_JSON",
                                    "reason": "Invalid JSON frame.",
                                },
                            }
                        )
                        continue

                    msg_type = str(data.get("type", "")) if isinstance(data, dict) else ""
                    if not isinstance(data, dict):
                        await websocket.send_json(
                            {
                                "protocol_version": "1.0",
                                "type": "ACTION_REJECTED",
                                "match_id": match_id,
                                "payload": {
                                    "code": "INVALID_FRAME",
                                    "reason": "Frame must be a JSON object.",
                                },
                            }
                        )
                        continue
                    req_id = str(data.get("request_id") or "")
                    msg_match_id = data.get("match_id")
                    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}

                    if msg_type == "PING":
                        await websocket.send_json(
                            {
                                "protocol_version": "1.0",
                                "type": "PONG",
                                "request_id": req_id,
                                "match_id": match_id,
                                "payload": {"client_time_ms": payload.get("client_time_ms")},
                            }
                        )
                    elif msg_type in {"REQUEST_STATE", "RESYNC_REQUIRED"}:
                        snap = pvp_mgr.build_snapshot_for_player(match_id, session.player_id)
                        inst = pvp_mgr.get_match(match_id)
                        await websocket.send_json(
                            inst.sync_manager.build_envelope(
                                msg_type="STATE_SNAPSHOT",
                                round_id=inst.match.current_round.round_number,
                                payload=snap,
                                request_id=req_id,
                                record=False,
                            )
                        )
                    else:
                        # Support both PLAYER_ACTION wrapper and direct action types
                        action_name = (
                            str(payload.get("action_type", ""))
                            if msg_type == "PLAYER_ACTION"
                            else msg_type
                        )
                        action_payload = (
                            payload.get("data")
                            if msg_type == "PLAYER_ACTION" and isinstance(payload.get("data"), dict)
                            else payload
                        )
                        try:
                            await pvp_mgr.process_player_action(
                                match_id=match_id,
                                player_id=session.player_id,
                                msg_match_id=msg_match_id,
                                action_type=action_name,
                                payload=action_payload,
                                request_id=req_id,
                                action_seq=data.get("sequence"),
                            )
                        except MatchManagerError as exc:
                            await websocket.send_json(
                                {
                                    "protocol_version": "1.0",
                                    "type": "ACTION_REJECTED",
                                    "request_id": req_id,
                                    "match_id": match_id,
                                    "payload": {"code": exc.code, "reason": exc.message},
                                }
                            )
            except WebSocketDisconnect:
                return

        sender_task = asyncio.create_task(_sender())
        receiver_task = asyncio.create_task(_receiver())
        _, pending = await asyncio.wait(
            {sender_task, receiver_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    finally:
        pvp_mgr.handle_player_disconnect(conn)


async def _handle_practice_ws(
    *,
    websocket: WebSocket,
    match_id: str,
    player_id: str,
    after_sequence: int,
) -> None:
    manager: MatchSessionManager = websocket.app.state.match_manager
    try:
        manager.require_participant(match_id, player_id)
    except MatchSessionError as exc:
        await websocket.close(code=1008, reason=exc.code)
        return

    await websocket.accept()
    queue = manager.handle_connect(match_id, player_id)

    try:
        snapshot = manager.build_snapshot(match_id, player_id, after_sequence=after_sequence)
        await websocket.send_json(
            {
                "protocol_version": "1.0",
                "type": "MATCH_STATE",
                "match_id": match_id,
                "round_id": snapshot["round_number"],
                "sequence": snapshot["latest_sequence"],
                "payload": snapshot,
            }
        )

        async def _sender() -> None:
            while True:
                msg = await queue.get()
                await websocket.send_json(msg)

        async def _receiver() -> None:
            try:
                while True:
                    raw_text = await websocket.receive_text()
                    try:
                        data = json.loads(raw_text)
                    except json.JSONDecodeError:
                        await websocket.send_json(
                            {
                                "protocol_version": "1.0",
                                "type": "ERROR",
                                "match_id": match_id,
                                "payload": {
                                    "code": "INVALID_JSON",
                                    "message": "Invalid JSON frame.",
                                },
                            }
                        )
                        continue

                    if not isinstance(data, dict):
                        await websocket.send_json(
                            {
                                "protocol_version": "1.0",
                                "type": "ERROR",
                                "match_id": match_id,
                                "payload": {
                                    "code": "INVALID_FRAME",
                                    "message": "Frame must be a JSON object.",
                                },
                            }
                        )
                        continue

                    msg_type = str(data.get("type", ""))
                    req_id = str(data.get("request_id") or "")
                    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}

                    if msg_type == "PING":
                        await websocket.send_json(
                            {
                                "protocol_version": "1.0",
                                "type": "PONG",
                                "request_id": req_id,
                                "match_id": match_id,
                                "payload": {"client_time_ms": payload.get("client_time_ms")},
                            }
                        )
                    elif msg_type == "REQUEST_STATE":
                        last_seq = int(payload.get("last_seen_sequence", 0))
                        snap = manager.build_snapshot(match_id, player_id, after_sequence=last_seq)
                        await websocket.send_json(
                            {
                                "protocol_version": "1.0",
                                "type": "MATCH_STATE",
                                "request_id": req_id,
                                "match_id": match_id,
                                "round_id": snap["round_number"],
                                "sequence": snap["latest_sequence"],
                                "payload": snap,
                            }
                        )
                    else:
                        try:
                            await manager.process_action(
                                match_id=match_id,
                                player_id=player_id,
                                action_type=msg_type,
                                payload=payload,
                                request_id=req_id,
                            )
                        except MatchSessionError as exc:
                            await websocket.send_json(
                                {
                                    "protocol_version": "1.0",
                                    "type": "COMMAND_REJECTED",
                                    "request_id": req_id,
                                    "match_id": match_id,
                                    "payload": {"code": exc.code, "reason": exc.message},
                                }
                            )
            except WebSocketDisconnect:
                return

        sender_task = asyncio.create_task(_sender())
        receiver_task = asyncio.create_task(_receiver())
        _, pending = await asyncio.wait(
            {sender_task, receiver_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    finally:
        manager.handle_disconnect(match_id, player_id, queue)
