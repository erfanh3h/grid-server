"""WebSocket reconnection, security, anti-cheat, and abandonment tests (PROMPT 7)."""

from fastapi.testclient import TestClient

from app.config.settings import Settings
from app.main import create_app
from app.multiplayer import MatchLifecycleState


def _pair_two_players(sync_client: TestClient) -> tuple[str, dict, dict]:
    g1 = sync_client.post("/api/v1/auth/guest", json={"display_name": "Alice"}).json()
    g2 = sync_client.post("/api/v1/auth/guest", json={"display_name": "Bob"}).json()
    h1 = {"Authorization": f"Bearer {g1['access_token']}"}
    h2 = {"Authorization": f"Bearer {g2['access_token']}"}
    sync_client.post("/api/v1/matchmaking/queue", json={"mode": "CASUAL"}, headers=h1)
    q2 = sync_client.post("/api/v1/matchmaking/queue", json={"mode": "CASUAL"}, headers=h2).json()
    return q2["match_id"], g1, g2


def test_pvp_websocket_security_reconnect_and_abandonment() -> None:
    settings = Settings(app_env="test", mongodb_db_name="gridfront_test", log_level="WARNING")
    app = create_app(settings)

    with TestClient(app) as client:
        match_id, g1, g2 = _pair_two_players(client)
        g3 = client.post("/api/v1/auth/guest", json={"display_name": "Eve"}).json()

        # Unauthorized third player cannot access match snapshot
        unauth = client.get(
            f"/api/v1/matches/{match_id}",
            headers={"Authorization": f"Bearer {g3['access_token']}"},
        )
        assert unauth.status_code == 403

        # Connect both players via authenticated WebSocket
        with (
            client.websocket_connect(
                f"/ws/v1/matches/{match_id}",
                headers={"Authorization": f"Bearer {g1['access_token']}"},
            ) as ws1,
            client.websocket_connect(
                f"/ws/v1/matches/{match_id}",
                headers={"Authorization": f"Bearer {g2['access_token']}"},
            ) as ws2,
        ):
            snap1 = ws1.receive_json()
            snap2 = ws2.receive_json()
            assert snap1["type"] == "STATE_SNAPSHOT"
            assert snap2["type"] == "STATE_SNAPSHOT"

            # 1) Cross-match request rejected
            ws1.send_json(
                {
                    "type": "DEPLOY_UNIT",
                    "request_id": "cross-1",
                    "match_id": "other_match_id",
                    "sequence": 1,
                    "payload": {"offer_choice_index": 0, "q": 0, "r": -2},
                }
            )
            rej_cross = ws1.receive_json()
            assert rej_cross["type"] == "ACTION_REJECTED"
            assert rej_cross["payload"]["code"] == "CROSS_MATCH_REQUEST"

            # 2) Fabricated results rejected
            ws1.send_json(
                {
                    "type": "DECLARE_VICTORY",
                    "request_id": "cheat-1",
                    "match_id": match_id,
                    "sequence": 2,
                    "payload": {"winner": "A"},
                }
            )
            rej_cheat = ws1.receive_json()
            assert rej_cheat["type"] == "ACTION_REJECTED"
            assert rej_cheat["payload"]["code"] == "FORBIDDEN_CLIENT_AUTHORITY"

            # 3) Valid deploy -> ACTION_ACCEPTED + STATE_DELTA, then replay request_id rejected
            ws1.send_json(
                {
                    "type": "DEPLOY_UNIT",
                    "request_id": "dep-1",
                    "match_id": match_id,
                    "sequence": 3,
                    "payload": {"offer_choice_index": 0, "q": -1, "r": -2},
                }
            )
            acc = ws1.receive_json()
            delta = ws1.receive_json()
            assert acc["type"] == "ACTION_ACCEPTED"
            assert delta["type"] == "STATE_DELTA"
            last_seq_a = delta["sequence"]

            # Replay same request_id
            ws1.send_json(
                {
                    "type": "DEPLOY_UNIT",
                    "request_id": "dep-1",
                    "match_id": match_id,
                    "sequence": 4,
                    "payload": {"offer_choice_index": 0, "q": -2, "r": -2},
                }
            )
            rej_dup = ws1.receive_json()
            assert rej_dup["type"] == "ACTION_REJECTED"
            assert rej_dup["payload"]["code"] == "DUPLICATE_REQUEST"

            # Stale action sequence (<= 3) rejected
            ws1.send_json(
                {
                    "type": "REROLL_DRAFT",
                    "request_id": "stale-1",
                    "match_id": match_id,
                    "sequence": 2,
                    "payload": {},
                }
            )
            rej_stale = ws1.receive_json()
            assert rej_stale["type"] == "ACTION_REJECTED"
            assert rej_stale["payload"]["code"] == "STALE_ACTION"

        # Both disconnected briefly; reconnect Alice with after_sequence and verify missed events
        with client.websocket_connect(
            f"/ws/v1/matches/{match_id}?after_sequence={last_seq_a}",
            headers={"Authorization": f"Bearer {g1['access_token']}"},
        ) as ws1_re:
            re_snap = ws1_re.receive_json()
            assert re_snap["type"] == "STATE_SNAPSHOT"
            assert re_snap["payload"]["player_id"] == g1["player_id"]
            assert len(re_snap["payload"]["owned_units"]) == 1

        # Trigger abandonment when Bob never returns -> match settles as CANCELLED
        pvp_mgr = app.state.pvp_match_manager
        import asyncio

        asyncio.run(
            pvp_mgr.handle_abandonment(
                match_id=match_id,
                abandoned_player_id=g2["player_id"],
            )
        )
        assert pvp_mgr.get_match(match_id).state_manager.state == MatchLifecycleState.CANCELLED
