"""Tests for MatchStateManager, player isolation, deltas, and full 2-player sync (PROMPT 7)."""

import pytest

from app.multiplayer import (
    LifecycleTransitionError,
    MatchLifecycleState,
    MatchManager,
    MatchManagerError,
    MatchStateManager,
    SynchronizationManager,
)
from app.simulation import BattleManager


def test_match_lifecycle_valid_invalid_and_duplicate_round_guards() -> None:
    sm = MatchStateManager(MatchLifecycleState.WAITING)
    sm.transition_to(MatchLifecycleState.MATCH_FOUND)
    sm.transition_to(MatchLifecycleState.INITIALIZING)
    sm.mark_round_initialized(1)
    sm.transition_to(MatchLifecycleState.PREPARATION)

    # Cannot skip straight to FINISHED from WAITING or duplicate round init
    with pytest.raises(ValueError, match="already been initialized"):
        sm.mark_round_initialized(1)

    with pytest.raises(LifecycleTransitionError):
        sm.transition_to(MatchLifecycleState.NEXT_ROUND)

    sm.transition_to(MatchLifecycleState.COMBAT)
    sm.transition_to(MatchLifecycleState.ROUND_RESULT)
    sm.transition_to(MatchLifecycleState.NEXT_ROUND)
    sm.mark_round_initialized(2)
    sm.transition_to(MatchLifecycleState.PREPARATION)
    sm.transition_to(MatchLifecycleState.FINISHED)

    # Terminal state rejects further transitions
    with pytest.raises(LifecycleTransitionError):
        sm.transition_to(MatchLifecycleState.PREPARATION)


def test_sync_manager_snapshots_deltas_and_resync_detection() -> None:
    sync = SynchronizationManager(match_id="m_sync")
    for idx in range(5):
        sync.bump_version()
        sync.build_envelope(
            msg_type="STATE_DELTA",
            round_id=1,
            payload={"step": idx},
        )
    # Trim early history to simulate evicted window
    sync.event_history = sync.event_history[3:]
    assert sync.check_client_sync(client_last_sequence=4, client_state_version=sync.state_version)
    # Stale client sequence before retained window -> requires full snapshot resync
    assert not sync.check_client_sync(client_last_sequence=1, client_state_version=2)
    resync = sync.build_resync_required(round_id=1, reason="Gap detected")
    assert resync["type"] == "RESYNC_REQUIRED"


async def test_two_player_isolation_simultaneous_prep_and_combat_completion() -> None:
    bm = BattleManager()
    mgr = MatchManager(battle_manager=bm)
    inst = mgr.create_pvp_match(
        player_a_id="alice",
        player_a_name="Alice",
        player_b_id="bob",
        player_b_name="Bob",
        planning_seconds=20,
        match_seed="pvp-seed-1",
        auto_timers=False,
    )
    mid = inst.match_id

    # Alice deploys 1 unit; Bob cannot see Alice's hidden unit or shop, nor spend Alice's currency
    snap_a = await mgr.process_player_action(
        match_id=mid,
        player_id="alice",
        msg_match_id=mid,
        action_type="DEPLOY_UNIT",
        payload={"offer_choice_index": 0, "q": -1, "r": -2},
        request_id="a-dep-1",
    )
    snap_b = mgr.build_snapshot_for_player(mid, "bob")
    assert snap_a["currency"] == 2
    assert snap_b["currency"] == 3
    assert len(snap_a["visible_units"]) == 1
    assert len(snap_b["visible_units"]) == 0  # Hidden!

    alice_unit_id = snap_a["owned_units"][0]["unit_id"]
    # Bob cannot move Alice's unit
    with pytest.raises(MatchManagerError) as own_exc:
        await mgr.process_player_action(
            match_id=mid,
            player_id="bob",
            msg_match_id=mid,
            action_type="REPOSITION_UNIT",
            payload={"unit_id": alice_unit_id, "q": 0, "r": 2},
            request_id="b-steal-1",
        )
    assert own_exc.value.code == "UNIT_NOT_OWNED"

    # Bob cannot deploy in Alice's exclusive sector
    with pytest.raises(MatchManagerError) as zone_exc:
        await mgr.process_player_action(
            match_id=mid,
            player_id="bob",
            msg_match_id=mid,
            action_type="DEPLOY_UNIT",
            payload={"offer_choice_index": 0, "q": -1, "r": -2},
            request_id="b-zone-1",
        )
    assert zone_exc.value.code == "OUTSIDE_DEPLOYMENT_ZONE"

    # Bob deploys legally and both lock -> transitions automatically to COMBAT
    await mgr.process_player_action(
        match_id=mid,
        player_id="bob",
        msg_match_id=mid,
        action_type="DEPLOY_UNIT",
        payload={"offer_choice_index": 0, "q": 0, "r": 2},
        request_id="b-dep-1",
    )
    await mgr.process_player_action(
        match_id=mid,
        player_id="alice",
        msg_match_id=mid,
        action_type="LOCK_DEPLOYMENT",
        payload={},
        request_id="a-lock-1",
    )
    assert inst.state_manager.state == MatchLifecycleState.PREPARATION

    await mgr.process_player_action(
        match_id=mid,
        player_id="bob",
        msg_match_id=mid,
        action_type="LOCK_DEPLOYMENT",
        payload={},
        request_id="b-lock-1",
    )
    assert inst.state_manager.state == MatchLifecycleState.COMBAT
    assert inst.battle_id is not None

    # Step combat synchronously to round end and verify synchronized ROUND_RESULT
    while True:
        res = bm.step_battle(inst.battle_id)
        if res is not None:
            await mgr._finalize_combat_round(inst, res)
            break
    assert inst.state_manager.state == MatchLifecycleState.ROUND_RESULT
    assert len(inst.round_summaries) == 1
    await mgr.shutdown()


async def test_preparation_countdown_expiration_forfeits_zero_unit_player() -> None:
    bm = BattleManager()
    mgr = MatchManager(battle_manager=bm)
    inst = mgr.create_pvp_match(
        player_a_id="alice",
        player_a_name="Alice",
        player_b_id="bob",
        player_b_name="Bob",
        planning_seconds=5,
        auto_timers=False,
    )
    await mgr.process_player_action(
        match_id=inst.match_id,
        player_id="alice",
        msg_match_id=inst.match_id,
        action_type="DEPLOY_UNIT",
        payload={"offer_choice_index": 0, "q": -1, "r": -2},
        request_id="a-only",
    )
    await mgr.expire_preparation_timer(inst.match_id)
    assert inst.state_manager.state == MatchLifecycleState.ROUND_RESULT
    assert inst.round_summaries[-1]["winner_slot"] == "A"
    await mgr.shutdown()
