"""Matchmaking unit and REST integration tests (PROMPT 7)."""

import pytest
from httpx import AsyncClient

from app.matchmaking.matchmaking_service import MatchmakingError, MatchmakingService


def test_matchmaking_pair_cancel_duplicate_timeout_and_disconnect() -> None:
    created: list[tuple[str, str]] = []
    active: dict[str, str] = {}

    def _factory(p1: str, _n1: str, p2: str, _n2: str) -> str:
        mid = f"m_{len(created) + 1}"
        created.append((p1, p2))
        active[p1] = mid
        active[p2] = mid
        return mid

    mm = MatchmakingService(
        queue_timeout_seconds=30.0,
        active_match_checker=lambda pid: active.get(pid),
        match_factory=_factory,
    )

    # First player enters queue
    res1 = mm.join_queue(player_id="p1", display_name="One", now=100.0)
    assert res1["status"] == "QUEUED"

    # Duplicate queue entry rejected
    with pytest.raises(MatchmakingError) as dup_exc:
        mm.join_queue(player_id="p1", display_name="One", now=101.0)
    assert dup_exc.value.code == "ALREADY_IN_QUEUE"

    # Cancel and verify IDLE
    cancel_res = mm.cancel_queue("p1")
    assert cancel_res["cancelled"] is True
    assert mm.get_status("p1", now=102.0)["status"] == "IDLE"

    # Disconnected player is pruned before pairing
    mm.join_queue(player_id="p1", display_name="One", now=103.0)
    mm.handle_disconnect("p1")
    assert mm.get_status("p1", now=104.0)["status"] == "IDLE"

    # Timed-out player is pruned
    mm.join_queue(player_id="p1", display_name="One", now=105.0)
    assert mm.get_status("p1", now=150.0)["status"] == "IDLE"

    # Two active players pair into a match, and cannot join another queue while in active match
    mm.join_queue(player_id="p1", display_name="One", now=200.0)
    res2 = mm.join_queue(player_id="p2", display_name="Two", now=201.0)
    assert res2["status"] == "MATCH_FOUND"
    assert res2["match_id"] == "m_1"
    assert mm.get_status("p1", now=202.0)["match_id"] == "m_1"

    with pytest.raises(MatchmakingError) as in_match_exc:
        mm.join_queue(player_id="p1", display_name="One", now=203.0)
    assert in_match_exc.value.code == "ALREADY_IN_MATCH"


async def test_fastapi_guest_auth_and_two_player_matchmaking_flow(client: AsyncClient) -> None:
    g1 = (await client.post("/api/v1/auth/guest", json={"display_name": "Alice"})).json()
    g2 = (await client.post("/api/v1/auth/guest", json={"display_name": "Bob"})).json()
    h1 = {"Authorization": f"Bearer {g1['access_token']}"}
    h2 = {"Authorization": f"Bearer {g2['access_token']}"}

    q1 = await client.post("/api/v1/matchmaking/queue", json={"mode": "CASUAL"}, headers=h1)
    assert q1.status_code == 200
    assert q1.json()["status"] == "QUEUED"

    # Duplicate queue check via REST
    dup = await client.post("/api/v1/matchmaking/queue", json={"mode": "CASUAL"}, headers=h1)
    assert dup.status_code == 409

    # Second player pairs both into a unique PvP match
    q2 = await client.post("/api/v1/matchmaking/queue", json={"mode": "CASUAL"}, headers=h2)
    assert q2.status_code == 200
    assert q2.json()["status"] == "MATCH_FOUND"
    match_id = q2.json()["match_id"]

    # First player polls status -> receives MATCH_FOUND with same match_id
    st1 = await client.get("/api/v1/matchmaking/status", headers=h1)
    assert st1.status_code == 200
    assert st1.json()["status"] == "MATCH_FOUND"
    assert st1.json()["match_id"] == match_id
