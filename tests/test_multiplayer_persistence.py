"""MongoDB persistence, checkpoint recovery, and idempotent settlement tests (PROMPT 7)."""

from app.config.settings import Settings
from app.database.client import MongoDatabaseManager
from app.database.indexes import ensure_indexes
from app.multiplayer import MatchManager, MatchResultManager
from app.repositories.match_repository import MatchRepository
from app.simulation import BattleManager


async def test_mongodb_match_checkpoints_recovery_and_idempotent_settlement() -> None:
    settings = Settings(
        app_env="test",
        mongodb_db_name="gridfront_p7_test",
        mongodb_require_replica_set=False,
    )
    db_mgr = MongoDatabaseManager(settings)
    await db_mgr.connect()
    mgr = None
    recovered_mgr = None
    try:
        db = db_mgr.database
        await db_mgr.client.drop_database(settings.mongodb_db_name)
        await ensure_indexes(db)

        repo = MatchRepository(db)
        res_mgr = MatchResultManager(repo)
        bm = BattleManager()
        mgr = MatchManager(battle_manager=bm, result_manager=res_mgr)

        inst = mgr.create_pvp_match(
            player_a_id="alice_db",
            player_a_name="Alice",
            player_b_id="bob_db",
            player_b_name="Bob",
            planning_seconds=20,
            match_seed="db-seed-1",
            auto_timers=False,
        )
        await res_mgr.record_match_created(inst)
        await res_mgr.checkpoint_state(inst, last_tick=0)

        # Simulate server restart recovery into a fresh MatchManager
        recovered_mgr = MatchManager(battle_manager=BattleManager(), result_manager=res_mgr)
        restored_count = await recovered_mgr.recover_unfinished_matches()
        assert restored_count == 1
        restored_inst = recovered_mgr.get_match(inst.match_id)
        assert restored_inst.match_id == inst.match_id

        # Idempotent settlement: finalize_result twice settles once with 2 history rows.
        first = await res_mgr.finalize_result(
            instance=restored_inst,
            final_status="COMPLETED",
            winner_id="alice_db",
            reason="ELIMINATION",
        )
        second = await res_mgr.finalize_result(
            instance=restored_inst,
            final_status="COMPLETED",
            winner_id="alice_db",
            reason="ELIMINATION",
        )
        assert first is True
        assert second is False

        history_count = await db["player_match_history"].count_documents(
            {"match_id": inst.match_id}
        )
        assert history_count == 2
        match_doc = await repo.get_match_record(inst.match_id)
        assert match_doc is not None
        assert match_doc["result_processing_status"] == "COMPLETED"
        assert match_doc["winner_id"] == "alice_db"

    finally:
        if mgr is not None:
            await mgr.shutdown()
        if recovered_mgr is not None:
            await recovered_mgr.shutdown()
        await db_mgr.client.drop_database(settings.mongodb_db_name)
        await db_mgr.close()
