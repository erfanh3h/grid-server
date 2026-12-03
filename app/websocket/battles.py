"""Authenticated/validated WebSocket gateway for live authoritative battle streaming."""

import asyncio
import json

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from app.simulation import BattleManager, BattleManagerError

router = APIRouter()


@router.websocket("/ws/v1/battles/{battle_id}")
async def battle_websocket(
    websocket: WebSocket,
    battle_id: str,
    player_id: str = Query(default="player_a"),
    after_sequence: int = Query(default=0, ge=0),
) -> None:
    """Stream ordered server combat events and support reconnect snapshots safely."""
    manager: BattleManager = websocket.app.state.battle_manager
    try:
        manager.require_participant(battle_id, player_id)
    except BattleManagerError as exc:
        await websocket.close(code=1008, reason=exc.code)
        return

    await websocket.accept()
    queue = manager.handle_connect(battle_id, player_id)

    try:
        # Send immediate authoritative snapshot + missed events for connect/reconnect sync
        snapshot = manager.get_snapshot(battle_id, player_id, after_sequence=after_sequence)
        await websocket.send_json(
            {
                "protocol_version": "1.0",
                "type": "MATCH_STATE",
                "match_id": battle_id,
                "round_id": 1,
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
                                "match_id": battle_id,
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
                                "match_id": battle_id,
                                "payload": {
                                    "code": "INVALID_FRAME",
                                    "message": "Frame must be a JSON object.",
                                },
                            }
                        )
                        continue

                    msg_type = str(data.get("type", ""))
                    req_id = data.get("request_id")
                    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}

                    if msg_type == "PING":
                        await websocket.send_json(
                            {
                                "protocol_version": "1.0",
                                "type": "PONG",
                                "request_id": req_id,
                                "match_id": battle_id,
                                "payload": {"client_time_ms": payload.get("client_time_ms")},
                            }
                        )
                    elif msg_type == "REQUEST_STATE":
                        last_seq = int(payload.get("last_seen_sequence", 0))
                        snap = manager.get_snapshot(battle_id, player_id, after_sequence=last_seq)
                        await websocket.send_json(
                            {
                                "protocol_version": "1.0",
                                "type": "MATCH_STATE",
                                "request_id": req_id,
                                "match_id": battle_id,
                                "sequence": snap["latest_sequence"],
                                "payload": snap,
                            }
                        )
                    else:
                        action_id = str(req_id or data.get("action_id") or "")
                        try:
                            if not action_id:
                                raise BattleManagerError(
                                    "MISSING_REQUEST_ID", "request_id required."
                                )
                            action = manager.submit_action(
                                battle_id=battle_id,
                                player_id=player_id,
                                action_id=action_id,
                                action_type=msg_type,
                                payload=payload,
                            )
                            await websocket.send_json(
                                {
                                    "protocol_version": "1.0",
                                    "type": "COMMAND_ACK",
                                    "request_id": req_id,
                                    "match_id": battle_id,
                                    "payload": {
                                        "action": msg_type,
                                        "activation_tick": action.scheduled_tick,
                                    },
                                }
                            )
                        except BattleManagerError as exc:
                            await websocket.send_json(
                                {
                                    "protocol_version": "1.0",
                                    "type": "COMMAND_REJECTED",
                                    "request_id": req_id,
                                    "match_id": battle_id,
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
    except WebSocketDisconnect:
        pass
    finally:
        manager.handle_disconnect(battle_id, player_id, queue)
