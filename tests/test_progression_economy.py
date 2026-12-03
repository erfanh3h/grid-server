"""Automated tests for Player Profiles, XP Progression, Economy, and Unlocks (PROMPT 8)."""

import asyncio

from fastapi.testclient import TestClient

from app.config.settings import Settings
from app.database.client import MongoDatabaseManager
from app.database.indexes import ensure_indexes
from app.main import create_app
from app.progression import (
    CURRENCY_SOFT,
    ProgressionError,
    ProgressionRepository,
    ProgressionService,
    XPCurveConfig,
    calculate_level_progress,
)


async def test_profiles_xp_economy_and_unlocks_core() -> None:
    settings = Settings(
        app_env="test",
        mongodb_db_name="gridfront_p8_core_test",
        mongodb_require_replica_set=False,
    )
    db_mgr = MongoDatabaseManager(settings)
    await db_mgr.connect()
    try:
        db = db_mgr.database
        await db_mgr.client.drop_database(settings.mongodb_db_name)
        await ensure_indexes(db)

        repo = ProgressionRepository(db)
        curve = XPCurveConfig(
            base_xp=100,
            step_xp=50,
            level_up_soft_reward=25,
            milestone_interval=5,
            milestone_premium_reward=5,
        )
        svc = ProgressionService(repo, xp_curve=curve)

        # Profile creation & default Persian locale (fa-IR)
        await svc.ensure_player_initialized(player_id="p_alpha", display_name="Kaveh")
        await svc.ensure_player_initialized(player_id="p_alpha", display_name="DuplicateIgnored")
        profile_count = await db["player_profiles"].count_documents({"player_id": "p_alpha"})
        assert profile_count == 1
        prof = await svc.get_private_profile("p_alpha")
        assert prof["preferred_language"] == "fa-IR"
        assert prof["account_level"] == 1

        # Public profile excludes private fields (language, currencies)
        pub = await svc.get_public_profile("p_alpha")
        assert "preferred_language" not in pub
        assert "soft_currency" not in pub
        assert "premium_currency" not in pub
        assert pub["display_name"] == "Kaveh"

        # Language persistence & unsupported locale rejection
        await svc.update_language("p_alpha", "en-US")
        prof2 = await svc.get_private_profile("p_alpha")
        assert prof2["preferred_language"] == "en-US"
        try:
            await svc.update_language("p_alpha", "de-DE")
            raise AssertionError("Unsupported locale should be rejected")
        except ProgressionError as exc:
            assert exc.code == "UNSUPPORTED_LOCALE"

        # XP curve math & level-up milestone rewards
        lvl, into, nxt = calculate_level_progress(250, curve)
        assert (lvl, into, nxt) == (3, 0, 200)  # L1->2=100, L2->3=150

        xp_res = await svc.award_xp(
            player_id="p_alpha",
            xp_amount=1250,  # crosses level 5 milestone
            source="TEST",
            reference_id="r1",
            idempotency_key="xp_grant_1",
        )
        assert xp_res["applied"] is True
        assert xp_res["level"] >= 5
        assert xp_res["level_up_soft"] > 0
        assert xp_res["level_up_premium"] >= 5

        # Duplicate XP grant ignored cleanly
        dup_xp = await svc.award_xp(
            player_id="p_alpha",
            xp_amount=1250,
            source="TEST",
            reference_id="r1",
            idempotency_key="xp_grant_1",
        )
        assert dup_xp["applied"] is False
        assert dup_xp["xp_awarded"] == 0

        # Economy: credit, duplicate tx protection, insufficient debit, atomic race
        ok_c, _ = await svc.credit_currency(
            player_id="p_alpha",
            currency_type=CURRENCY_SOFT,
            amount=100,
            source="TEST_BONUS",
            reference_id="b1",
            idempotency_key="credit_b1",
        )
        assert ok_c is True
        ok_dup, _ = await svc.credit_currency(
            player_id="p_alpha",
            currency_type=CURRENCY_SOFT,
            amount=100,
            source="TEST_BONUS",
            reference_id="b1",
            idempotency_key="credit_b1",
        )
        assert ok_dup is False

        wallet_before = await repo.get_wallet("p_alpha")
        assert wallet_before is not None
        bal = int(wallet_before["soft_currency"])
        try:
            await svc.debit_currency(
                player_id="p_alpha",
                currency_type=CURRENCY_SOFT,
                amount=bal + 999,
                source="TEST_OVERDRAFT",
                reference_id="od1",
                idempotency_key="debit_od1",
            )
            raise AssertionError("Overdraft must fail")
        except ProgressionError as exc:
            assert exc.code == "INSUFFICIENT_BALANCE"

        # Atomic concurrent debits: two requests each spending 60% of balance
        half_plus = (bal // 2) + 5
        results = await asyncio.gather(
            svc.debit_currency(
                player_id="p_alpha",
                currency_type=CURRENCY_SOFT,
                amount=half_plus,
                source="RACE",
                reference_id="r_a",
                idempotency_key="race_a",
            ),
            svc.debit_currency(
                player_id="p_alpha",
                currency_type=CURRENCY_SOFT,
                amount=half_plus,
                source="RACE",
                reference_id="r_b",
                idempotency_key="race_b",
            ),
            return_exceptions=True,
        )
        successes = [r for r in results if not isinstance(r, Exception)]
        failures = [r for r in results if isinstance(r, ProgressionError)]
        assert len(successes) == 1
        assert len(failures) == 1
        assert failures[0].code == "INSUFFICIENT_BALANCE"
        wallet_after = await repo.get_wallet("p_alpha")
        assert wallet_after is not None
        assert int(wallet_after["soft_currency"]) >= 0

        # Top up soft currency and test Unlocks (valid, invalid, duplicate, equip)
        await svc.credit_currency(
            player_id="p_alpha",
            currency_type=CURRENCY_SOFT,
            amount=500,
            source="TEST_TOPUP",
            reference_id="t1",
            idempotency_key="credit_topup",
        )
        unlock_res = await svc.acquire_unlock("p_alpha", "avatar_guardian_crest")
        assert unlock_res["unlock_id"] == "avatar_guardian_crest"

        # Duplicate unlock rejected
        try:
            await svc.acquire_unlock("p_alpha", "avatar_guardian_crest")
            raise AssertionError("Duplicate unlock must fail")
        except ProgressionError as exc:
            assert exc.code == "ALREADY_UNLOCKED"

        # Invalid unlock rejected
        try:
            await svc.acquire_unlock("p_alpha", "nonexistent_skin")
            raise AssertionError("Unknown unlock must fail")
        except ProgressionError as exc:
            assert exc.code == "UNLOCK_NOT_FOUND"

        # Unowned avatar equip rejected, owned accepted
        try:
            await svc.update_profile("p_alpha", avatar="avatar_artillery_star")
            raise AssertionError("Unowned avatar equip must fail")
        except ProgressionError as exc:
            assert exc.code == "UNLOCK_NOT_OWNED"

        updated_prof = await svc.update_profile("p_alpha", avatar="avatar_guardian_crest")
        assert updated_prof["avatar"] == "avatar_guardian_crest"
        assert int(updated_prof["premium_currency"]) >= 5
    finally:
        await db_mgr.client.drop_database(settings.mongodb_db_name)
        await db_mgr.close()


def test_fastapi_progression_endpoints_and_security() -> None:
    settings = Settings(
        app_env="test",
        mongodb_db_name="gridfront_p8_api_test",
        mongodb_require_replica_set=False,
    )

    async def _drop_db() -> None:
        mgr = MongoDatabaseManager(settings)
        await mgr.connect()
        await mgr.client.drop_database(settings.mongodb_db_name)
        await mgr.close()

    asyncio.run(_drop_db())
    app = create_app(settings)
    with TestClient(app) as client:
        # Guest login defaults to Persian fa-IR
        g_res = client.post("/api/v1/auth/guest", json={"display_name": "Rostam"})
        assert g_res.status_code == 201
        g = g_res.json()
        assert g["preferred_language"] == "fa-IR"
        headers = {"Authorization": f"Bearer {g['access_token']}"}

        # Unauthenticated rejected
        assert client.get("/api/v1/profile/me").status_code == 401

        # Private profile works & fabricated fields in PATCH are rejected
        me = client.get("/api/v1/profile/me", headers=headers)
        assert me.status_code == 200
        assert me.json()["preferred_language"] == "fa-IR"

        cheat = client.patch(
            "/api/v1/profile/me",
            json={"display_name": "Cheater", "total_xp": 999999},
            headers=headers,
        )
        assert cheat.status_code == 422

        # Daily reward claim via API & duplicate rejection
        daily1 = client.post("/api/v1/rewards/daily/claim", headers=headers)
        assert daily1.status_code == 200
        assert daily1.json()["soft_awarded"] > 0

        daily2 = client.post("/api/v1/rewards/daily/claim", headers=headers)
        assert daily2.status_code == 409
        assert daily2.json()["error"]["code"] == "DAILY_REWARD_ALREADY_CLAIMED"

        # Client-supplied date/clock payload rejected
        daily_cheat = client.post(
            "/api/v1/rewards/daily/claim",
            json={"date_utc": "2099-01-01"},
            headers=headers,
        )
        assert daily_cheat.status_code == 422

        # Language toggle via API
        lang_ok = client.put(
            "/api/v1/profile/me/language",
            json={"preferred_language": "en-US"},
            headers=headers,
        )
        assert lang_ok.status_code == 200
        assert lang_ok.json()["preferred_language"] == "en-US"

        lang_bad = client.put(
            "/api/v1/profile/me/language",
            json={"preferred_language": "es-ES"},
            headers=headers,
        )
        assert lang_bad.status_code == 400
        assert lang_bad.json()["error"]["code"] == "UNSUPPORTED_LOCALE"

        # Clean up test DB synchronously inside app lifespan
        assert client.get("/api/v1/wallet/transactions", headers=headers).status_code == 200
        assert client.get("/api/v1/unlocks/me", headers=headers).status_code == 200
        assert client.get("/api/v1/achievements/me", headers=headers).status_code == 200

        async def _cleanup() -> None:
            await app.state.db_manager.client.drop_database(settings.mongodb_db_name)

        client.portal.call(_cleanup)
