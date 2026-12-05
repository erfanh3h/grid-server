"""Async MongoDB repository for permanent progression, economy, unlocks, and history."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pymongo import ASCENDING, DESCENDING, ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from app.progression.definitions import (
    CURRENCY_PREMIUM,
    CURRENCY_SOFT,
    DEFAULT_HERO_DECK,
    DEFAULT_LOCALE,
    DEFAULT_XP_CURVE,
    UNLOCK_CATALOG,
)


def _iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat()


def _sanitize_doc(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    if doc is None:
        return None
    out = dict(doc)
    out.pop("_id", None)
    for k, v in list(out.items()):
        if isinstance(v, datetime):
            out[k] = _iso_utc(v)
        elif isinstance(v, list):
            new_list = []
            for item in v:
                if isinstance(item, dict):
                    new_list.append(
                        {
                            ik: (_iso_utc(iv) if isinstance(iv, datetime) else iv)
                            for ik, iv in item.items()
                        }
                    )
                else:
                    new_list.append(item)
            out[k] = new_list
    return out


class ProgressionError(ValueError):
    """Structured error raised by progression and economy operations."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class ProgressionRepository:
    """Encapsulates atomic MongoDB persistence for permanent player progression."""

    def __init__(self, database: AsyncDatabase) -> None:
        self._db = database

    async def ensure_player_records(
        self,
        *,
        player_id: str,
        display_name: str,
        preferred_language: str = DEFAULT_LOCALE,
        now: datetime | None = None,
    ) -> None:
        """Create initial profile, wallet, progression, stats, and default unlocks idempotently."""
        ts = now or datetime.now(UTC)
        username = f"cmd_{player_id[-8:]}" if len(player_id) >= 8 else f"cmd_{player_id}"
        await self._db["player_profiles"].update_one(
            {"player_id": player_id},
            {
                "$setOnInsert": {
                    "player_id": player_id,
                    "username": username,
                    "display_name": display_name,
                    "avatar": "avatar_commander_default",
                    "equipped_decoration": "decoration_none",
                    "equipped_board_theme": "board_default",
                    "equipped_unit_skin": "unit_skin_default",
                    "equipped_combat_effect": "effect_default",
                    "equipped_emote": "emote_salute",
                    "preferred_language": preferred_language,
                    "account_level": 1,
                    "total_xp": 0,
                    "highest_achieved_level": 1,
                    "total_matches": 0,
                    "wins": 0,
                    "losses": 0,
                    "draws": 0,
                    "win_rate": 0.0,
                    "trophies": 0,
                    "highest_trophies": 0,
                    "deck_unit_types": list(DEFAULT_HERO_DECK),
                    "claimed_trophy_milestones": [],
                    "created_at": ts,
                },
                "$set": {"last_active_at": ts},
            },
            upsert=True,
        )
        await self._db["player_wallets"].update_one(
            {"player_id": player_id},
            {
                "$setOnInsert": {
                    "player_id": player_id,
                    "soft_currency": 0,
                    "premium_currency": 0,
                    "updated_at": ts,
                }
            },
            upsert=True,
        )
        await self._db["player_progression"].update_one(
            {"player_id": player_id},
            {
                "$setOnInsert": {
                    "player_id": player_id,
                    "total_xp": 0,
                    "level": 1,
                    "xp_in_current_level": 0,
                    "xp_for_next_level": DEFAULT_XP_CURVE.xp_required_for_next(1),
                    "history": [],
                    "updated_at": ts,
                }
            },
            upsert=True,
        )
        await self._db["player_statistics"].update_one(
            {"player_id": player_id},
            {
                "$setOnInsert": {
                    "player_id": player_id,
                    "total_matches": 0,
                    "wins": 0,
                    "losses": 0,
                    "draws": 0,
                    "win_rate": 0.0,
                    "current_win_streak": 0,
                    "best_win_streak": 0,
                    "total_duration_seconds": 0.0,
                    "average_match_duration_seconds": 0.0,
                    "total_units_purchased": 0,
                    "total_merges": 0,
                    "total_battles_completed": 0,
                    "updated_at": ts,
                }
            },
            upsert=True,
        )
        for uid, udef in UNLOCK_CATALOG.items():
            if not udef.is_default:
                continue
            try:
                await self._db["player_unlocks"].update_one(
                    {"player_id": player_id, "unlock_id": uid},
                    {
                        "$setOnInsert": {
                            "player_id": player_id,
                            "unlock_id": uid,
                            "category": udef.category,
                            "acquired_via": "DEFAULT",
                            "acquired_at": ts,
                        }
                    },
                    upsert=True,
                )
            except DuplicateKeyError:
                pass

    async def get_profile(self, player_id: str) -> dict[str, Any] | None:
        doc = await self._db["player_profiles"].find_one({"player_id": player_id})
        return _sanitize_doc(doc)

    async def update_profile_fields(
        self,
        player_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any] | None:
        updates_with_ts = {**updates, "last_active_at": datetime.now(UTC)}
        updated_p = await self._db["player_profiles"].find_one_and_update(
            {"player_id": player_id},
            {"$set": updates_with_ts},
            return_document=ReturnDocument.AFTER,
        )
        return _sanitize_doc(updated_p)

    async def apply_trophy_delta(
        self,
        player_id: str,
        delta: int,
        now: datetime | None = None,
    ) -> dict[str, int]:
        ts = now or datetime.now(UTC)
        profile = await self.get_profile(player_id) or {}
        old_trophies = int(profile.get("trophies", 0))
        old_highest = int(profile.get("highest_trophies", old_trophies))
        new_trophies = max(0, old_trophies + int(delta))
        new_highest = max(old_highest, new_trophies)
        await self._db["player_profiles"].update_one(
            {"player_id": player_id},
            {
                "$set": {
                    "trophies": new_trophies,
                    "highest_trophies": new_highest,
                    "last_active_at": ts,
                }
            },
        )
        return {
            "trophies": new_trophies,
            "highest_trophies": new_highest,
            "trophies_delta": new_trophies - old_trophies,
        }

    async def mark_trophy_milestone_claimed(
        self,
        player_id: str,
        milestone_id: str,
        now: datetime | None = None,
    ) -> bool:
        ts = now or datetime.now(UTC)
        res = await self._db["player_profiles"].update_one(
            {
                "player_id": player_id,
                "claimed_trophy_milestones": {"$ne": milestone_id},
            },
            {
                "$addToSet": {"claimed_trophy_milestones": milestone_id},
                "$set": {"last_active_at": ts},
            },
        )
        return res.modified_count > 0

    async def acquire_idempotency_key(
        self,
        *,
        idempotency_key: str,
        player_id: str,
        kind: str,
        metadata: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> bool:
        """Atomically reserve an idempotency key; returns False if already present."""
        ts = now or datetime.now(UTC)
        try:
            await self._db["reward_claims"].insert_one(
                {
                    "idempotency_key": idempotency_key,
                    "player_id": player_id,
                    "kind": kind,
                    "metadata": metadata or {},
                    "created_at": ts,
                }
            )
            return True
        except DuplicateKeyError:
            return False

    async def release_idempotency_key(self, idempotency_key: str) -> None:
        await self._db["reward_claims"].delete_one({"idempotency_key": idempotency_key})

    async def get_wallet(self, player_id: str) -> dict[str, Any] | None:
        doc = await self._db["player_wallets"].find_one({"player_id": player_id})
        return _sanitize_doc(doc)

    async def apply_wallet_delta(
        self,
        *,
        player_id: str,
        currency_type: str,
        amount: int,
        direction: str,
        source: str,
        reference_id: str,
        idempotency_key: str,
        now: datetime | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        """Atomically credit or debit a player wallet with idempotency protection.

        Returns `(applied_new_tx, transaction_or_wallet_summary)`.
        """
        if amount <= 0:
            raise ProgressionError("INVALID_AMOUNT", "Transaction amount must be positive.", 400)
        if currency_type not in (CURRENCY_SOFT, CURRENCY_PREMIUM):
            raise ProgressionError("INVALID_CURRENCY", "Unsupported currency type.", 400)

        field = "soft_currency" if currency_type == CURRENCY_SOFT else "premium_currency"
        ts = now or datetime.now(UTC)
        existing_tx = await self._db["currency_transactions"].find_one(
            {"idempotency_key": idempotency_key}
        )
        if existing_tx is not None:
            wallet = await self.get_wallet(player_id) or {
                "player_id": player_id,
                "soft_currency": 0,
                "premium_currency": 0,
            }
            return False, {"duplicate": True, "wallet": wallet, "tx": _sanitize_doc(existing_tx)}

        delta = amount if direction == "CREDIT" else -amount
        filter_q: dict[str, Any] = {"player_id": player_id}
        if direction == "DEBIT":
            filter_q[field] = {"$gte": amount}

        updated_wallet = await self._db["player_wallets"].find_one_and_update(
            filter_q,
            {"$inc": {field: delta}, "$set": {"updated_at": ts}},
            return_document=ReturnDocument.AFTER,
        )
        if updated_wallet is None:
            raise ProgressionError(
                "INSUFFICIENT_BALANCE",
                f"Insufficient {currency_type} balance.",
                400,
            )

        balance_after = int(updated_wallet[field])
        tx_doc = {
            "transaction_id": f"tx_{uuid4().hex[:14]}",
            "idempotency_key": idempotency_key,
            "player_id": player_id,
            "currency_type": currency_type,
            "direction": direction,
            "amount": amount,
            "balance_after": balance_after,
            "source": source,
            "reference_id": reference_id,
            "created_at": ts,
        }
        try:
            await self._db["currency_transactions"].insert_one(tx_doc)
        except DuplicateKeyError:
            # Roll back optimistic increment/decrement on concurrent idempotent collision
            await self._db["player_wallets"].update_one(
                {"player_id": player_id},
                {"$inc": {field: -delta}, "$set": {"updated_at": ts}},
            )
            wallet = await self.get_wallet(player_id) or {}
            dup_tx = await self._db["currency_transactions"].find_one(
                {"idempotency_key": idempotency_key}
            )
            return False, {"duplicate": True, "wallet": wallet, "tx": _sanitize_doc(dup_tx)}

        wallet_clean = _sanitize_doc(updated_wallet) or {}
        return True, {"duplicate": False, "wallet": wallet_clean, "tx": _sanitize_doc(tx_doc)}

    async def list_transactions(
        self,
        player_id: str,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        total = await self._db["currency_transactions"].count_documents({"player_id": player_id})
        cursor = (
            self._db["currency_transactions"]
            .find({"player_id": player_id})
            .sort("created_at", DESCENDING)
            .skip(max(0, offset))
            .limit(max(1, min(limit, 100)))
        )
        items = [_sanitize_doc(doc) async for doc in cursor]
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    async def get_progression(self, player_id: str) -> dict[str, Any] | None:
        doc = await self._db["player_progression"].find_one({"player_id": player_id})
        return _sanitize_doc(doc)

    async def save_progression_and_profile_level(
        self,
        *,
        player_id: str,
        total_xp: int,
        level: int,
        xp_in_current_level: int,
        xp_for_next_level: int,
        history_entry: dict[str, Any],
        now: datetime | None = None,
    ) -> dict[str, Any]:
        ts = now or datetime.now(UTC)
        doc = await self._db["player_progression"].find_one_and_update(
            {"player_id": player_id},
            {
                "$set": {
                    "total_xp": total_xp,
                    "level": level,
                    "xp_in_current_level": xp_in_current_level,
                    "xp_for_next_level": xp_for_next_level,
                    "updated_at": ts,
                },
                "$push": {"history": {"$each": [history_entry], "$slice": -50}},
            },
            return_document=ReturnDocument.AFTER,
        )
        profile = await self._db["player_profiles"].find_one({"player_id": player_id})
        prev_high = int(profile.get("highest_achieved_level", 1)) if profile else 1
        await self._db["player_profiles"].update_one(
            {"player_id": player_id},
            {
                "$set": {
                    "account_level": level,
                    "total_xp": total_xp,
                    "highest_achieved_level": max(prev_high, level),
                    "last_active_at": ts,
                }
            },
        )
        return _sanitize_doc(doc) or {}

    async def get_unlocks(self, player_id: str) -> list[dict[str, Any]]:
        cursor = self._db["player_unlocks"].find({"player_id": player_id}).sort(
            "acquired_at", ASCENDING
        )
        return [_sanitize_doc(doc) for doc in [d async for d in cursor] if doc is not None]

    async def has_unlock(self, player_id: str, unlock_id: str) -> bool:
        doc = await self._db["player_unlocks"].find_one(
            {"player_id": player_id, "unlock_id": unlock_id}
        )
        return doc is not None

    async def grant_unlock(
        self,
        *,
        player_id: str,
        unlock_id: str,
        category: str,
        acquired_via: str,
        now: datetime | None = None,
    ) -> bool:
        ts = now or datetime.now(UTC)
        try:
            await self._db["player_unlocks"].insert_one(
                {
                    "player_id": player_id,
                    "unlock_id": unlock_id,
                    "category": category,
                    "acquired_via": acquired_via,
                    "acquired_at": ts,
                }
            )
            return True
        except DuplicateKeyError:
            return False

    async def get_statistics(self, player_id: str) -> dict[str, Any] | None:
        doc = await self._db["player_statistics"].find_one({"player_id": player_id})
        return _sanitize_doc(doc)

    async def update_statistics_and_profile(
        self,
        *,
        player_id: str,
        result: str,
        duration_seconds: float,
        units_purchased: int,
        merges_count: int,
        battles_completed: int,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        ts = now or datetime.now(UTC)
        current = await self._db["player_statistics"].find_one({"player_id": player_id})
        if current is None:
            current = {
                "total_matches": 0,
                "wins": 0,
                "losses": 0,
                "draws": 0,
                "current_win_streak": 0,
                "best_win_streak": 0,
                "total_duration_seconds": 0.0,
                "total_units_purchased": 0,
                "total_merges": 0,
                "total_battles_completed": 0,
            }

        is_cancelled = result == "ABANDONED" or result == "CANCELLED"
        total_matches = int(current["total_matches"]) + (0 if is_cancelled else 1)
        wins = int(current["wins"]) + (1 if result == "WIN" else 0)
        losses = int(current["losses"]) + (1 if result == "LOSS" else 0)
        draws = int(current["draws"]) + (1 if result == "DRAW" else 0)
        win_rate = round((wins / total_matches) * 100.0, 2) if total_matches > 0 else 0.0

        cur_streak = int(current["current_win_streak"])
        if result == "WIN":
            cur_streak += 1
        elif result in ("LOSS", "DRAW", "ABANDONED", "CANCELLED"):
            cur_streak = 0
        best_streak = max(int(current["best_win_streak"]), cur_streak)

        tot_dur = float(current["total_duration_seconds"]) + max(0.0, duration_seconds)
        avg_dur = round(tot_dur / total_matches, 2) if total_matches > 0 else 0.0
        tot_units = int(current["total_units_purchased"]) + max(0, units_purchased)
        tot_merges = int(current["total_merges"]) + max(0, merges_count)
        tot_battles = int(current["total_battles_completed"]) + max(0, battles_completed)

        updated = await self._db["player_statistics"].find_one_and_update(
            {"player_id": player_id},
            {
                "$set": {
                    "total_matches": total_matches,
                    "wins": wins,
                    "losses": losses,
                    "draws": draws,
                    "win_rate": win_rate,
                    "current_win_streak": cur_streak,
                    "best_win_streak": best_streak,
                    "total_duration_seconds": round(tot_dur, 2),
                    "average_match_duration_seconds": avg_dur,
                    "total_units_purchased": tot_units,
                    "total_merges": tot_merges,
                    "total_battles_completed": tot_battles,
                    "updated_at": ts,
                }
            },
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        await self._db["player_profiles"].update_one(
            {"player_id": player_id},
            {
                "$set": {
                    "total_matches": total_matches,
                    "wins": wins,
                    "losses": losses,
                    "draws": draws,
                    "win_rate": win_rate,
                    "last_active_at": ts,
                }
            },
        )
        return _sanitize_doc(updated) or {}

    async def get_player_achievements(self, player_id: str) -> dict[str, dict[str, Any]]:
        cursor = self._db["player_achievements"].find({"player_id": player_id})
        out: dict[str, dict[str, Any]] = {}
        async for doc in cursor:
            clean = _sanitize_doc(doc)
            if clean is not None:
                out[clean["achievement_id"]] = clean
        return out

    async def upsert_achievement_progress(
        self,
        *,
        player_id: str,
        achievement_id: str,
        progress: int,
        target: int,
        completed: bool,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        ts = now or datetime.now(UTC)
        existing = await self._db["player_achievements"].find_one(
            {"player_id": player_id, "achievement_id": achievement_id}
        )
        already_completed = bool(existing.get("completed", False)) if existing else False
        already_claimed = bool(existing.get("reward_claimed", False)) if existing else False
        final_completed = already_completed or completed
        completed_at = (
            existing.get("completed_at")
            if existing and existing.get("completed_at") is not None
            else (ts if final_completed else None)
        )
        doc = await self._db["player_achievements"].find_one_and_update(
            {"player_id": player_id, "achievement_id": achievement_id},
            {
                "$set": {
                    "player_id": player_id,
                    "achievement_id": achievement_id,
                    "progress": min(max(0, progress), target),
                    "target": target,
                    "completed": final_completed,
                    "completed_at": completed_at,
                    "reward_claimed": already_claimed,
                    "updated_at": ts,
                },
                "$setOnInsert": {"claimed_at": None},
            },
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        return _sanitize_doc(doc) or {}

    async def mark_achievement_claimed(
        self,
        player_id: str,
        achievement_id: str,
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        ts = now or datetime.now(UTC)
        doc = await self._db["player_achievements"].find_one_and_update(
            {
                "player_id": player_id,
                "achievement_id": achievement_id,
                "completed": True,
                "reward_claimed": False,
            },
            {"$set": {"reward_claimed": True, "claimed_at": ts}},
            return_document=ReturnDocument.AFTER,
        )
        return _sanitize_doc(doc)

    async def get_daily_reward_state(self, player_id: str) -> dict[str, Any] | None:
        doc = await self._db["daily_rewards"].find_one({"player_id": player_id})
        return _sanitize_doc(doc)

    async def update_daily_reward_state(
        self,
        *,
        player_id: str,
        streak_days: int,
        last_claim_date: str,
        total_claims: int,
        claim_record: dict[str, Any],
    ) -> dict[str, Any]:
        doc = await self._db["daily_rewards"].find_one_and_update(
            {"player_id": player_id},
            {
                "$set": {
                    "player_id": player_id,
                    "streak_days": streak_days,
                    "last_claim_date": last_claim_date,
                    "total_claims": total_claims,
                },
                "$push": {"claim_history": {"$each": [claim_record], "$slice": -30}},
            },
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        return _sanitize_doc(doc) or {}

    async def update_match_history_rewards(
        self,
        *,
        player_id: str,
        match_id: str,
        rewards: dict[str, Any],
        duration_seconds: float,
        rounds_played: int,
    ) -> None:
        await self._db["player_match_history"].update_one(
            {"player_id": player_id, "match_id": match_id},
            {
                "$set": {
                    "xp_awarded": int(rewards.get("xp_awarded", 0)),
                    "currency_rewards": {
                        "soft": int(rewards.get("soft_awarded", 0)),
                        "premium": int(rewards.get("premium_awarded", 0)),
                    },
                    "duration_seconds": round(max(0.0, duration_seconds), 2),
                    "rounds_played": rounds_played,
                }
            },
        )

    async def list_match_history(
        self,
        player_id: str,
        *,
        limit: int = 10,
        offset: int = 0,
    ) -> dict[str, Any]:
        total = await self._db["player_match_history"].count_documents({"player_id": player_id})
        cursor = (
            self._db["player_match_history"]
            .find({"player_id": player_id})
            .sort("completed_at", DESCENDING)
            .skip(max(0, offset))
            .limit(max(1, min(limit, 50)))
        )
        items = [_sanitize_doc(doc) async for doc in cursor]
        return {"items": items, "total": total, "limit": limit, "offset": offset}
