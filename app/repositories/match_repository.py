"""Async MongoDB repository for matches, checkpoints, and player match history."""

from datetime import UTC, datetime
from typing import Any

from pymongo import ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError


class MatchRepository:
    """Encapsulates MongoDB persistence for match lifecycle, snapshots, and results."""

    def __init__(self, database: AsyncDatabase) -> None:
        self._db = database

    async def create_match_record(self, doc: dict[str, Any]) -> None:
        """Insert initial match record idempotently."""
        payload = {
            **doc,
            "started_at": doc.get("started_at") or datetime.now(UTC),
            "completed_at": None,
            "result_processing_status": "PENDING",
        }
        await self._db["matches"].update_one(
            {"match_id": doc["match_id"]},
            {"$setOnInsert": payload},
            upsert=True,
        )

    async def update_match_progress(
        self,
        *,
        match_id: str,
        status: str,
        current_round: int,
        round_summaries: list[dict[str, Any]],
    ) -> None:
        """Persist match lifecycle phase and round progress."""
        await self._db["matches"].update_one(
            {"match_id": match_id},
            {
                "$set": {
                    "status": status,
                    "current_round": current_round,
                    "round_summaries": round_summaries,
                }
            },
        )

    async def save_snapshot(
        self,
        *,
        match_id: str,
        state_version: int,
        last_simulation_tick: int,
        serialized_state: dict[str, Any],
    ) -> None:
        """Upsert recoverable match checkpoint off the tick hot path."""
        await self._db["active_match_snapshots"].update_one(
            {"match_id": match_id},
            {
                "$set": {
                    "match_id": match_id,
                    "state_version": state_version,
                    "last_simulation_tick": last_simulation_tick,
                    "serialized_state": serialized_state,
                    "updated_at": datetime.now(UTC),
                }
            },
            upsert=True,
        )

    async def load_snapshot(self, match_id: str) -> dict[str, Any] | None:
        """Fetch latest saved recovery checkpoint for match_id."""
        doc = await self._db["active_match_snapshots"].find_one({"match_id": match_id})
        if doc is None:
            return None
        doc.pop("_id", None)
        return doc

    async def list_recoverable_snapshots(self) -> list[dict[str, Any]]:
        """Return snapshots for unfinished matches that may be safely restored."""
        active_statuses = [
            "INITIALIZING",
            "PREPARATION",
            "COMBAT",
            "ROUND_RESULT",
            "IN_PROGRESS",
        ]
        cursor = self._db["matches"].find({"status": {"$in": active_statuses}})
        unfinished_ids = [doc["match_id"] async for doc in cursor]
        if not unfinished_ids:
            return []
        snap_cursor = self._db["active_match_snapshots"].find(
            {"match_id": {"$in": unfinished_ids}}
        )
        results: list[dict[str, Any]] = []
        async for snap in snap_cursor:
            snap.pop("_id", None)
            results.append(snap)
        return results

    async def finalize_match_idempotently(
        self,
        *,
        match_id: str,
        final_status: str,
        winner_id: str | None,
        round_summaries: list[dict[str, Any]],
        history_entries: list[dict[str, Any]],
    ) -> bool:
        """Atomically settle match result and history once; returns False if already processed."""
        claimed = await self._db["matches"].find_one_and_update(
            {"match_id": match_id, "result_processing_status": "PENDING"},
            {
                "$set": {
                    "status": final_status,
                    "winner_id": winner_id,
                    "round_summaries": round_summaries,
                    "completed_at": datetime.now(UTC),
                    "result_processing_status": "PROCESSING",
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        if claimed is None:
            return False

        for entry in history_entries:
            try:
                await self._db["player_match_history"].insert_one(
                    {
                        **entry,
                        "completed_at": datetime.now(UTC),
                    }
                )
            except DuplicateKeyError:
                pass

        await self._db["matches"].update_one(
            {"match_id": match_id},
            {"$set": {"result_processing_status": "COMPLETED"}},
        )
        await self._db["active_match_snapshots"].delete_one({"match_id": match_id})
        return True

    async def get_match_record(self, match_id: str) -> dict[str, Any] | None:
        doc = await self._db["matches"].find_one({"match_id": match_id})
        if doc is None:
            return None
        doc.pop("_id", None)
        return doc
