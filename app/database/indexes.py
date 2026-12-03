"""Idempotent MongoDB collection and index initialization per DATABASE_SCHEMA.md."""

from pymongo import ASCENDING, DESCENDING, IndexModel
from pymongo.asynchronous.database import AsyncDatabase

COLLECTION_INDEXES: dict[str, list[IndexModel]] = {
    "players": [
        IndexModel([("public_id", ASCENDING)], name="uq_players_public_id", unique=True),
        IndexModel([("mmr", DESCENDING), ("updated_at", ASCENDING)], name="idx_players_mmr"),
        IndexModel([("last_active_at", DESCENDING)], name="idx_players_last_active"),
    ],
    "sessions": [
        IndexModel(
            [("refresh_token_hash", ASCENDING)],
            name="uq_sessions_refresh_token_hash",
            unique=True,
        ),
        IndexModel(
            [("player_id", ASCENDING), ("revoked_at", ASCENDING)],
            name="idx_sessions_player_revoked",
        ),
        IndexModel(
            [("expires_at", ASCENDING)],
            name="ttl_sessions_expires_at",
            expireAfterSeconds=0,
        ),
    ],
    "matches": [
        IndexModel([("match_id", ASCENDING)], name="uq_matches_match_id", unique=True),
        IndexModel(
            [("player_ids", ASCENDING), ("completed_at", DESCENDING)],
            name="idx_matches_player_completed",
        ),
        IndexModel(
            [("status", ASCENDING), ("result_processing_status", ASCENDING)],
            name="idx_matches_status_processing",
        ),
        IndexModel([("completed_at", DESCENDING)], name="idx_matches_completed_at"),
    ],
    "match_replays": [
        IndexModel([("match_id", ASCENDING)], name="uq_match_replays_match_id", unique=True),
    ],
    "match_replay_chunks": [
        IndexModel(
            [("match_id", ASCENDING), ("round_number", ASCENDING), ("chunk_index", ASCENDING)],
            name="uq_replay_chunks_match_round_chunk",
            unique=True,
        ),
        IndexModel(
            [("match_id", ASCENDING), ("first_sequence", ASCENDING)],
            name="idx_replay_chunks_sequence",
        ),
    ],
    "player_match_history": [
        IndexModel(
            [("player_id", ASCENDING), ("match_id", ASCENDING)],
            name="uq_history_player_match",
            unique=True,
        ),
        IndexModel(
            [("player_id", ASCENDING), ("completed_at", DESCENDING)],
            name="idx_history_player_completed",
        ),
    ],
    "rating_ledger": [
        IndexModel(
            [("player_id", ASCENDING), ("match_id", ASCENDING)],
            name="uq_rating_ledger_player_match",
            unique=True,
        ),
        IndexModel([("created_at", DESCENDING)], name="idx_rating_ledger_created_at"),
    ],
    "active_match_snapshots": [
        IndexModel([("match_id", ASCENDING)], name="uq_snapshots_match_id", unique=True),
        IndexModel([("updated_at", ASCENDING)], name="idx_snapshots_updated_at"),
    ],
    "player_profiles": [
        IndexModel([("player_id", ASCENDING)], name="uq_profiles_player_id", unique=True),
        IndexModel(
            [("username", ASCENDING)],
            name="uq_profiles_username",
            unique=True,
            sparse=True,
        ),
        IndexModel([("last_active_at", DESCENDING)], name="idx_profiles_last_active"),
    ],
    "player_wallets": [
        IndexModel([("player_id", ASCENDING)], name="uq_wallets_player_id", unique=True),
    ],
    "currency_transactions": [
        IndexModel([("transaction_id", ASCENDING)], name="uq_tx_transaction_id", unique=True),
        IndexModel([("idempotency_key", ASCENDING)], name="uq_tx_idempotency_key", unique=True),
        IndexModel(
            [("player_id", ASCENDING), ("created_at", DESCENDING)],
            name="idx_tx_player_created",
        ),
    ],
    "player_progression": [
        IndexModel([("player_id", ASCENDING)], name="uq_progression_player_id", unique=True),
    ],
    "reward_claims": [
        IndexModel(
            [("idempotency_key", ASCENDING)],
            name="uq_reward_claims_idempotency_key",
            unique=True,
        ),
        IndexModel(
            [("player_id", ASCENDING), ("created_at", DESCENDING)],
            name="idx_reward_claims_player_created",
        ),
    ],
    "player_unlocks": [
        IndexModel(
            [("player_id", ASCENDING), ("unlock_id", ASCENDING)],
            name="uq_unlocks_player_unlock",
            unique=True,
        ),
    ],
    "player_statistics": [
        IndexModel([("player_id", ASCENDING)], name="uq_statistics_player_id", unique=True),
        IndexModel([("wins", DESCENDING)], name="idx_statistics_wins"),
    ],
    "player_achievements": [
        IndexModel(
            [("player_id", ASCENDING), ("achievement_id", ASCENDING)],
            name="uq_achievements_player_ach",
            unique=True,
        ),
    ],
    "daily_rewards": [
        IndexModel([("player_id", ASCENDING)], name="uq_daily_rewards_player_id", unique=True),
    ],
}


async def ensure_indexes(database: AsyncDatabase) -> dict[str, list[str]]:
    """Create collections and indexes idempotently; returns created index names per collection."""
    existing_collections = set(await database.list_collection_names())
    results: dict[str, list[str]] = {}
    for collection_name, indexes in COLLECTION_INDEXES.items():
        if collection_name not in existing_collections:
            await database.create_collection(collection_name)
        created = await database[collection_name].create_indexes(indexes)
        results[collection_name] = created
    return results
