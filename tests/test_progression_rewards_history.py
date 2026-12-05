"""Tests for Match Rewards, History, Stats, Achievements, Daily Rewards, and Locale Parity."""

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.config.settings import Settings
from app.database.client import MongoDatabaseManager
from app.database.indexes import ensure_indexes
from app.multiplayer import MatchManager, MatchResultManager
from app.progression import ProgressionError, ProgressionRepository, ProgressionService
from app.repositories.match_repository import MatchRepository
from app.simulation import BattleManager


async def test_match_rewards_history_stats_achievements_and_daily_boundaries() -> None:
    settings = Settings(
        app_env="test",
        mongodb_db_name="gridfront_p8_rewards_test",
        mongodb_require_replica_set=False,
    )
    db_mgr = MongoDatabaseManager(settings)
    await db_mgr.connect()
    mgr: MatchManager | None = None
    try:
        db = db_mgr.database
        await db_mgr.client.drop_database(settings.mongodb_db_name)
        await ensure_indexes(db)

        match_repo = MatchRepository(db)
        prog_repo = ProgressionRepository(db)
        prog_svc = ProgressionService(prog_repo)
        res_mgr = MatchResultManager(match_repo, progression_service=prog_svc)
        mgr = MatchManager(battle_manager=BattleManager(), result_manager=res_mgr)

        inst = mgr.create_pvp_match(
            player_a_id="alice_prog",
            player_a_name="Alice",
            player_b_id="bob_prog",
            player_b_name="Bob",
            match_seed="prog-seed-1",
            auto_timers=False,
        )
        await res_mgr.record_match_created(inst)

        # Simulate validated gameplay actions for Alice before completion
        from app.domain import HexCoordinate, PlayerSide

        pa_state = inst.match.state.players[PlayerSide.A]
        pa_state.match_units_purchased = 4
        pa_state.match_merges_performed = 2
        inst.round_summaries.append({"round_id": 1, "winner_slot": "A"})

        # First settlement credits both players atomically; second call must be a no-op
        settled1 = await res_mgr.finalize_result(
            instance=inst,
            final_status="COMPLETED",
            winner_id="alice_prog",
            reason="ELIMINATION",
        )
        settled2 = await res_mgr.finalize_result(
            instance=inst,
            final_status="COMPLETED",
            winner_id="alice_prog",
            reason="ELIMINATION",
        )
        assert settled1 is True
        assert settled2 is False

        alice_wallet = await prog_repo.get_wallet("alice_prog")
        bob_wallet = await prog_repo.get_wallet("bob_prog")
        assert alice_wallet is not None and bob_wallet is not None
        assert int(alice_wallet["soft_currency"]) == 40
        assert int(bob_wallet["soft_currency"]) == 15

        # Statistics & achievements for Alice
        alice_stats = await prog_repo.get_statistics("alice_prog")
        assert alice_stats is not None
        assert alice_stats["wins"] == 1
        assert alice_stats["current_win_streak"] == 1
        assert alice_stats["total_units_purchased"] == 4
        assert alice_stats["total_merges"] == 2

        # Phase D: Trophy Road updates + claims
        road = await prog_svc.get_trophy_road("alice_prog")
        assert road["trophies"] == 30
        assert road["highest_trophies"] == 30
        assert road["arena_key"] == "ARENA_SUNSTONE"
        ms_claim = await prog_svc.claim_trophy_milestone("alice_prog", "tr_sunstone")
        assert ms_claim["soft_awarded"] == 50
        try:
            await prog_svc.claim_trophy_milestone("alice_prog", "tr_sunstone")
            raise AssertionError("Duplicate trophy milestone claim must fail")
        except ProgressionError as exc:
            assert exc.code == "MILESTONE_ALREADY_CLAIMED"
        try:
            await prog_svc.claim_trophy_milestone("alice_prog", "tr_citadel")
            raise AssertionError("Locked trophy milestone claim must fail")
        except ProgressionError as exc:
            assert exc.code == "TROPHY_REQUIREMENT_NOT_MET"

        # Phase D: 5-Hero Deck Builder validation & persistence
        deck_res = await prog_svc.get_hero_deck("alice_prog")
        assert len(deck_res["deck_unit_types"]) == 5
        custom_deck = ["RUNNER", "RANGER", "ARTILLERY", "RELAY", "DISRUPTOR"]
        updated_deck = await prog_svc.update_hero_deck("alice_prog", custom_deck)
        assert updated_deck["deck_unit_types"] == custom_deck
        try:
            await prog_svc.update_hero_deck(
                "alice_prog", ["GUARDIAN", "GUARDIAN", "RUNNER", "RANGER", "RELAY"]
            )
            raise AssertionError("Duplicate hero deck must fail")
        except ProgressionError as exc:
            assert exc.code == "INVALID_HERO_DECK"

        achs = await prog_svc.get_achievements("alice_prog")
        by_id = {a["achievement_id"]: a for a in achs}
        assert by_id["ach_first_match"]["completed"] is True
        assert by_id["ach_first_win"]["completed"] is True
        assert by_id["ach_first_merge"]["completed"] is True
        assert by_id["ach_win_10"]["completed"] is False

        # Claim achievement & reject duplicate claim
        claim1 = await prog_svc.claim_achievement_reward("alice_prog", "ach_first_win")
        assert claim1["soft_awarded"] == 75
        try:
            await prog_svc.claim_achievement_reward("alice_prog", "ach_first_win")
            raise AssertionError("Duplicate achievement claim must fail")
        except ProgressionError as exc:
            assert exc.code == "ACHIEVEMENT_ALREADY_CLAIMED"

        # Cancelled match awards 0 XP/soft and keeps wins unchanged
        inst_c = mgr.create_pvp_match(
            player_a_id="alice_prog",
            player_a_name="Alice",
            player_b_id="bob_prog",
            player_b_name="Bob",
            match_seed="prog-seed-cancel",
            auto_timers=False,
        )
        await res_mgr.record_match_created(inst_c)
        await res_mgr.finalize_result(
            instance=inst_c,
            final_status="CANCELLED",
            winner_id="alice_prog",
            reason="ABANDONED",
        )
        stats_after_cancel = await prog_repo.get_statistics("alice_prog")
        assert stats_after_cancel is not None
        assert stats_after_cancel["wins"] == 1

        # Match history pagination test (insert 2 more direct completions for alice_prog)
        for idx in range(2):
            await prog_svc.on_match_settled(
                match_id=f"extra_m_{idx}",
                player_id="alice_prog",
                display_name="Alice",
                mode="CASUAL",
                result="WIN",
                duration_seconds=45.0,
                rounds_played=2,
                units_purchased=2,
                merges_count=1,
                battles_completed=2,
            )
            await db["player_match_history"].insert_one(
                {
                    "player_id": "alice_prog",
                    "match_id": f"extra_m_{idx}",
                    "mode": "CASUAL",
                    "result": "WIN",
                    "completed_at": datetime.now(UTC) + timedelta(seconds=idx + 1),
                }
            )
        p1 = await prog_repo.list_match_history("alice_prog", limit=2, offset=0)
        p2 = await prog_repo.list_match_history("alice_prog", limit=2, offset=2)
        assert p1["total"] >= 4
        assert len(p1["items"]) == 2
        assert len(p2["items"]) == 2
        assert p1["items"][0]["match_id"] != p2["items"][0]["match_id"]

        # Daily rewards: UTC midnight boundary, consecutive day, and missed day reset
        day1_late = datetime(2026, 6, 10, 23, 59, 50, tzinfo=UTC)
        r1 = await prog_svc.claim_daily_reward("alice_prog", now=day1_late)
        assert r1["streak_days"] == 1 and r1["day"] == 1

        try:
            await prog_svc.claim_daily_reward(
                "alice_prog",
                now=datetime(2026, 6, 10, 23, 59, 59, tzinfo=UTC),
            )
            raise AssertionError("Same UTC day claim must fail")
        except ProgressionError as exc:
            assert exc.code == "DAILY_REWARD_ALREADY_CLAIMED"

        day2_early = datetime(2026, 6, 11, 0, 0, 5, tzinfo=UTC)
        r2 = await prog_svc.claim_daily_reward("alice_prog", now=day2_early)
        assert r2["streak_days"] == 2 and r2["day"] == 2

        missed_day = datetime(2026, 6, 13, 12, 0, 0, tzinfo=UTC)  # skipped June 12
        r3 = await prog_svc.claim_daily_reward("alice_prog", now=missed_day)
        assert r3["streak_days"] == 1 and r3["day"] == 1
        assert isinstance(HexCoordinate(0, 0).q, int)
    finally:
        if mgr is not None:
            await mgr.shutdown()
        await db_mgr.client.drop_database(settings.mongodb_db_name)
        await db_mgr.close()


def test_localization_json_key_and_placeholder_parity() -> None:
    loc_dir = Path(__file__).resolve().parents[2] / "client" / "assets" / "localization"
    fa = json.loads((loc_dir / "fa_IR.json").read_text(encoding="utf-8"))
    en = json.loads((loc_dir / "en_US.json").read_text(encoding="utf-8"))

    assert set(fa.keys()) == set(en.keys()), "fa_IR.json and en_US.json keys must match"
    assert len(fa) >= 90

    placeholder_re = re.compile(r"\{[a-zA-Z0-9_]+\}")
    persian_char_re = re.compile(r"[\u0600-\u06FF]")
    for key in fa:
        assert fa[key].strip(), f"Empty Persian string for {key}"
        assert en[key].strip(), f"Empty English string for {key}"
        assert set(placeholder_re.findall(fa[key])) == set(placeholder_re.findall(en[key])), (
            f"Placeholder mismatch on key {key}"
        )
        if key not in ("LANG_EN_US",):
            assert persian_char_re.search(fa[key]) or "GRIDFRONT" in fa[key], (
                f"Expected Persian script in {key}: {fa[key]}"
            )
