"""FastAPI integration, WebSocket streaming, reconnect, and security tests (PROMPT 4)."""

from fastapi.testclient import TestClient
from httpx import AsyncClient

from app.config.settings import Settings
from app.main import create_app


async def test_battle_rest_start_snapshot_and_security_rejections(client: AsyncClient) -> None:
    # Start authoritative battle
    start_resp = await client.post(
        "/api/v1/battles",
        json={
            "player_a_id": "alice",
            "player_b_id": "bob",
            "tick_ms": 250,
            "max_ticks": 40,
            "auto_run": False,
        },
    )
    assert start_resp.status_code == 201
    snap = start_resp.json()
    battle_id = snap["battle_id"]
    assert len(snap["units"]) == 6

    # Non-participant cannot inspect battle snapshot
    intruder_resp = await client.get(f"/api/v1/battles/{battle_id}?player_id=eve")
    assert intruder_resp.status_code == 403

    # Client cannot submit fabricated damage
    bad_dmg = await client.post(
        f"/api/v1/battles/{battle_id}/actions",
        json={
            "player_id": "alice",
            "action_id": "act-1",
            "action_type": "APPLY_DAMAGE",
            "payload": {"damage": 9999},
        },
    )
    assert bad_dmg.status_code == 403
    assert bad_dmg.json()["error"]["code"] == "FORBIDDEN_CLIENT_AUTHORITY"

    # Client cannot declare victory
    bad_win = await client.post(
        f"/api/v1/battles/{battle_id}/actions",
        json={
            "player_id": "alice",
            "action_id": "act-2",
            "action_type": "DECLARE_VICTORY",
            "payload": {"winner_side": "A"},
        },
    )
    assert bad_win.status_code == 403

    # Valid action accepted once, duplicate action_id rejected (409)
    ok_act = await client.post(
        f"/api/v1/battles/{battle_id}/actions",
        json={
            "player_id": "alice",
            "action_id": "act-unique-1",
            "action_type": "PING_TACTICAL",
            "payload": {},
        },
    )
    assert ok_act.status_code == 202

    dup_act = await client.post(
        f"/api/v1/battles/{battle_id}/actions",
        json={
            "player_id": "alice",
            "action_id": "act-unique-1",
            "action_type": "PING_TACTICAL",
            "payload": {},
        },
    )
    assert dup_act.status_code == 409
    assert dup_act.json()["error"]["code"] == "DUPLICATE_ACTION"


def test_websocket_combat_streaming_disconnect_and_reconnect_recovery() -> None:
    settings = Settings(app_env="test", mongodb_db_name="gridfront_test", log_level="WARNING")
    app = create_app(settings)

    with TestClient(app) as sync_client:
        resp = sync_client.post(
            "/api/v1/battles",
            json={
                "player_a_id": "alice",
                "player_b_id": "bob",
                "tick_ms": 250,
                "max_ticks": 30,
                "auto_run": False,
            },
        )
        assert resp.status_code == 201
        battle_id = resp.json()["battle_id"]
        manager = app.state.battle_manager

        # Connect, receive initial MATCH_STATE, advance 3 ticks (Runner moves), then disconnect
        with sync_client.websocket_connect(
            f"/ws/v1/battles/{battle_id}?player_id=alice&after_sequence=0"
        ) as ws:
            init_msg = ws.receive_json()
            assert init_msg["type"] == "MATCH_STATE"
            assert init_msg["payload"]["tick"] == 0

            for _ in range(3):
                manager.step_battle(battle_id)
            batch1 = ws.receive_json()
            assert batch1["type"] == "BATTLE_EVENT_BATCH"
            seen_seq = batch1["sequence"]

            # Reject fabricated WS command
            ws.send_json(
                {
                    "type": "DECLARE_VICTORY",
                    "request_id": "ws-hack-1",
                    "payload": {"winner": "A"},
                }
            )
            rej = ws.receive_json()
            assert rej["type"] == "COMMAND_REJECTED"
            assert rej["payload"]["code"] == "FORBIDDEN_CLIENT_AUTHORITY"

        # While disconnected, server battle continues advancing safely
        for _ in range(8):
            manager.step_battle(battle_id)

        # Reconnect with last_seen_sequence -> receives missed ordered events
        with sync_client.websocket_connect(
            f"/ws/v1/battles/{battle_id}?player_id=alice&after_sequence={seen_seq}"
        ) as ws_re:
            re_msg = ws_re.receive_json()
            assert re_msg["type"] == "MATCH_STATE"
            assert re_msg["payload"]["tick"] == 11
            missed = re_msg["payload"]["missed_events"]
            assert len(missed) > 0
            assert all(ev["sequence"] > seen_seq for ev in missed)
