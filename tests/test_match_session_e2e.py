"""End-to-end tests for MatchSessionManager: Planning -> Combat -> Results -> Next Round."""

from fastapi.testclient import TestClient
from httpx import AsyncClient

from app.config.settings import Settings
from app.main import create_app


async def test_match_lifecycle_rest_actions_merge_and_rejections(client: AsyncClient) -> None:
    # 1) Create match
    create_resp = await client.post(
        "/api/v1/matches/test",
        json={
            "player_a_id": "alice",
            "player_b_id": "bot_practice",
            "planning_seconds": 20,
            "match_seed": "e2e-seed-1",
            "auto_opponent": True,
            "auto_timers": False,
        },
    )
    assert create_resp.status_code == 201
    snap = create_resp.json()
    match_id = snap["match_id"]
    assert snap["phase"] == "PLANNING"
    assert len(snap["active_offer"]["options"]) == 3

    # 2) Reroll draft
    reroll_resp = await client.post(
        f"/api/v1/matches/{match_id}/actions",
        json={
            "player_id": "alice",
            "request_id": "req-reroll-1",
            "action_type": "REROLL_DRAFT",
            "payload": {},
        },
    )
    assert reroll_resp.status_code == 200
    assert reroll_resp.json()["view"]["rerolls_remaining"] == 0

    # 3) Deploy unit and reposition it
    deploy_resp = await client.post(
        f"/api/v1/matches/{match_id}/actions",
        json={
            "player_id": "alice",
            "request_id": "req-deploy-1",
            "action_type": "DEPLOY_UNIT",
            "payload": {"offer_choice_index": 0, "q": -1, "r": -2},
        },
    )
    assert deploy_resp.status_code == 200
    u1_id = deploy_resp.json()["view"]["visible_units"][0]["unit_id"]

    move_resp = await client.post(
        f"/api/v1/matches/{match_id}/actions",
        json={
            "player_id": "alice",
            "request_id": "req-move-1",
            "action_type": "REPOSITION_UNIT",
            "payload": {"unit_id": u1_id, "q": -2, "r": -2},
        },
    )
    assert move_resp.status_code == 200
    assert move_resp.json()["view"]["visible_units"][0]["position"] == {"q": -2, "r": -2}

    # 4) Reject duplicate request_id (409) and fabricated damage/victory claims (403)
    dup_resp = await client.post(
        f"/api/v1/matches/{match_id}/actions",
        json={
            "player_id": "alice",
            "request_id": "req-move-1",
            "action_type": "REPOSITION_UNIT",
            "payload": {"unit_id": u1_id, "q": -1, "r": -2},
        },
    )
    assert dup_resp.status_code == 409

    cheat_resp = await client.post(
        f"/api/v1/matches/{match_id}/actions",
        json={
            "player_id": "alice",
            "request_id": "req-cheat-1",
            "action_type": "DECLARE_VICTORY",
            "payload": {"winner_side": "A"},
        },
    )
    assert cheat_resp.status_code == 403

    # 5) Invalid outside-zone placement rejected cleanly (Player B's Top-Mid sector (0, -2))
    bad_deploy = await client.post(
        f"/api/v1/matches/{match_id}/actions",
        json={
            "player_id": "alice",
            "request_id": "req-bad-zone",
            "action_type": "DEPLOY_UNIT",
            "payload": {"offer_choice_index": 0, "q": 0, "r": -2},
        },
    )
    assert bad_deploy.status_code == 400
    assert bad_deploy.json()["error"]["code"] == "OUTSIDE_DEPLOYMENT_ZONE"


def test_match_websocket_planning_to_battle_reconnect_and_results() -> None:
    settings = Settings(app_env="test", mongodb_db_name="gridfront_test", log_level="WARNING")
    app = create_app(settings)

    with TestClient(app) as sync_client:
        resp = sync_client.post(
            "/api/v1/matches/test",
            json={
                "player_a_id": "alice",
                "player_b_id": "bot_practice",
                "planning_seconds": 20,
                "match_seed": "ws-e2e-seed",
                "auto_opponent": True,
                "auto_timers": False,
            },
        )
        assert resp.status_code == 201
        match_id = resp.json()["match_id"]

        with sync_client.websocket_connect(
            f"/ws/v1/matches/{match_id}?player_id=alice&after_sequence=0"
        ) as ws:
            init = ws.receive_json()
            assert init["type"] == "MATCH_STATE"
            assert init["payload"]["phase"] == "PLANNING"

            # Deploy 1 unit then lock formation -> opponent auto-deploys & transitions to BATTLE
            ws.send_json(
                {
                    "type": "DEPLOY_UNIT",
                    "request_id": "ws-dep-1",
                    "payload": {"offer_choice_index": 0, "q": -1, "r": -2},
                }
            )
            ack = ws.receive_json()
            assert ack["type"] == "DEPLOYMENT_ACK"
            seen_seq = ack["sequence"]

            ws.send_json(
                {
                    "type": "LOCK_DEPLOYMENT",
                    "request_id": "ws-lock-1",
                    "payload": {},
                }
            )

            saw_revealed = False
            saw_battle = False
            for _ in range(8):
                msg = ws.receive_json()
                if msg["type"] == "FORMATION_REVEALED":
                    saw_revealed = True
                elif msg["type"] == "PHASE_CHANGED" and msg["payload"].get("phase") == "BATTLE":
                    saw_battle = True
                    break
            assert saw_revealed
            assert saw_battle

        # Reconnect after brief drop -> receives updated snapshot with missed events
        with sync_client.websocket_connect(
            f"/ws/v1/matches/{match_id}?player_id=alice&after_sequence={seen_seq}"
        ) as ws_re:
            re_msg = ws_re.receive_json()
            assert re_msg["type"] == "MATCH_STATE"
            assert re_msg["payload"]["phase"] in {"BATTLE", "ROUND_END"}
            assert len(re_msg["payload"]["missed_events"]) > 0
