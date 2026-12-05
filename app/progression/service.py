"""High-level progression, XP, wallet, reward, unlock, achievement, and daily reward service."""

from datetime import UTC, datetime, timedelta
from typing import Any

from app.progression.definitions import (
    ACHIEVEMENT_CATALOG,
    CANONICAL_HERO_IDS,
    CURRENCY_PREMIUM,
    CURRENCY_SOFT,
    DAILY_REWARD_SCHEDULE,
    DECK_SIZE,
    DEFAULT_HERO_DECK,
    DEFAULT_LOCALE,
    DEFAULT_XP_CURVE,
    HERO_META_CATALOG,
    MATCH_REWARD_TABLE,
    SUPPORTED_LOCALES,
    TROPHY_DELTA_TABLE,
    TROPHY_ROAD_MILESTONES,
    UNLOCK_CATALOG,
    XPCurveConfig,
    calculate_level_progress,
    compute_arena_key,
)
from app.progression.repository import ProgressionError, ProgressionRepository


class ProgressionService:
    """Authoritative backend coordinator for player profiles, progression, and economy."""

    def __init__(
        self,
        repository: ProgressionRepository | None = None,
        xp_curve: XPCurveConfig = DEFAULT_XP_CURVE,
    ) -> None:
        self._repo = repository
        self._curve = xp_curve

    def set_repository(self, repository: ProgressionRepository | None) -> None:
        self._repo = repository

    def _require_repo(self) -> ProgressionRepository:
        if self._repo is None:
            raise ProgressionError(
                "DATABASE_UNAVAILABLE",
                "Persistent progression repository is not connected.",
                503,
            )
        return self._repo

    @staticmethod
    def normalize_locale(locale_code: str | None) -> str:
        if locale_code is None:
            return DEFAULT_LOCALE
        cleaned = locale_code.strip()
        if cleaned in SUPPORTED_LOCALES:
            return cleaned
        raise ProgressionError(
            "UNSUPPORTED_LOCALE",
            f"Unsupported locale '{locale_code}'. Supported: {', '.join(SUPPORTED_LOCALES)}.",
            400,
        )

    async def ensure_player_initialized(
        self,
        *,
        player_id: str,
        display_name: str,
        preferred_language: str | None = None,
    ) -> None:
        if self._repo is None or player_id.startswith("bot"):
            return
        locale = self.normalize_locale(preferred_language)
        await self._repo.ensure_player_records(
            player_id=player_id,
            display_name=display_name,
            preferred_language=locale,
        )

    async def get_private_profile(
        self,
        player_id: str,
        display_name: str = "Commander",
    ) -> dict[str, Any]:
        repo = self._require_repo()
        await repo.ensure_player_records(player_id=player_id, display_name=display_name)
        profile = await repo.get_profile(player_id)
        wallet = await repo.get_wallet(player_id)
        prog = await repo.get_progression(player_id)
        if profile is None:
            raise ProgressionError("PROFILE_NOT_FOUND", "Player profile not found.", 404)
        return {
            **profile,
            "trophies": int(profile.get("trophies", 0)),
            "highest_trophies": int(profile.get("highest_trophies", 0)),
            "arena_key": compute_arena_key(int(profile.get("trophies", 0))),
            "deck_unit_types": list(profile.get("deck_unit_types", DEFAULT_HERO_DECK)),
            "soft_currency": int(wallet["soft_currency"]) if wallet else 0,
            "premium_currency": int(wallet["premium_currency"]) if wallet else 0,
            "xp_in_current_level": int(prog["xp_in_current_level"]) if prog else 0,
            "xp_for_next_level": int(prog["xp_for_next_level"]) if prog else 100,
        }

    async def get_public_profile(self, player_id: str) -> dict[str, Any]:
        repo = self._require_repo()
        profile = await repo.get_profile(player_id)
        if profile is None:
            raise ProgressionError("PROFILE_NOT_FOUND", "Player profile not found.", 404)
        return {
            "player_id": profile["player_id"],
            "username": profile.get("username", ""),
            "display_name": profile["display_name"],
            "avatar": profile.get("avatar", "avatar_commander_default"),
            "equipped_decoration": profile.get("equipped_decoration", "decoration_none"),
            "account_level": int(profile.get("account_level", 1)),
            "highest_achieved_level": int(profile.get("highest_achieved_level", 1)),
            "trophies": int(profile.get("trophies", 0)),
            "highest_trophies": int(profile.get("highest_trophies", 0)),
            "arena_key": compute_arena_key(int(profile.get("trophies", 0))),
            "total_matches": int(profile.get("total_matches", 0)),
            "wins": int(profile.get("wins", 0)),
            "losses": int(profile.get("losses", 0)),
            "draws": int(profile.get("draws", 0)),
            "win_rate": float(profile.get("win_rate", 0.0)),
        }

    @staticmethod
    def validate_hero_deck(deck_unit_types: list[str] | tuple[str, ...]) -> list[str]:
        if len(deck_unit_types) != DECK_SIZE:
            raise ProgressionError(
                "INVALID_HERO_DECK",
                f"Battle deck must contain exactly {DECK_SIZE} distinct heroes.",
                400,
            )
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in deck_unit_types:
            ut = str(raw).strip().upper()
            if ut not in CANONICAL_HERO_IDS or ut in seen:
                raise ProgressionError(
                    "INVALID_HERO_DECK",
                    f"Hero '{raw}' is invalid or duplicated in battle deck.",
                    400,
                )
            seen.add(ut)
            cleaned.append(ut)
        return cleaned

    async def get_hero_deck(self, player_id: str) -> dict[str, Any]:
        repo = self._require_repo()
        await repo.ensure_player_records(player_id=player_id, display_name="Commander")
        profile = await repo.get_profile(player_id) or {}
        deck = list(profile.get("deck_unit_types", DEFAULT_HERO_DECK))
        if len(deck) != DECK_SIZE:
            deck = list(DEFAULT_HERO_DECK)
        return {
            "player_id": player_id,
            "deck_size": DECK_SIZE,
            "deck_unit_types": deck,
            "roster": list(HERO_META_CATALOG),
        }

    async def update_hero_deck(
        self,
        player_id: str,
        deck_unit_types: list[str],
    ) -> dict[str, Any]:
        repo = self._require_repo()
        await repo.ensure_player_records(player_id=player_id, display_name="Commander")
        validated = self.validate_hero_deck(deck_unit_types)
        await repo.update_profile_fields(player_id, {"deck_unit_types": validated})
        return await self.get_hero_deck(player_id)

    async def get_trophy_road(self, player_id: str) -> dict[str, Any]:
        repo = self._require_repo()
        await repo.ensure_player_records(player_id=player_id, display_name="Commander")
        profile = await repo.get_profile(player_id) or {}
        trophies = int(profile.get("trophies", 0))
        highest = int(profile.get("highest_trophies", trophies))
        claimed_set = set(profile.get("claimed_trophy_milestones", []))
        milestones: list[dict[str, Any]] = []
        for ms in TROPHY_ROAD_MILESTONES:
            milestones.append(
                {
                    **ms.to_dict(),
                    "unlocked": highest >= ms.required_trophies,
                    "claimed": ms.milestone_id in claimed_set,
                }
            )
        return {
            "player_id": player_id,
            "trophies": trophies,
            "highest_trophies": highest,
            "arena_key": compute_arena_key(trophies),
            "milestones": milestones,
        }

    async def claim_trophy_milestone(
        self,
        player_id: str,
        milestone_id: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        repo = self._require_repo()
        await repo.ensure_player_records(player_id=player_id, display_name="Commander")
        ms = next((m for m in TROPHY_ROAD_MILESTONES if m.milestone_id == milestone_id), None)
        if ms is None:
            raise ProgressionError(
                "TROPHY_MILESTONE_NOT_FOUND",
                f"Unknown trophy milestone '{milestone_id}'.",
                404,
            )
        profile = await repo.get_profile(player_id) or {}
        highest = int(profile.get("highest_trophies", profile.get("trophies", 0)))
        if highest < ms.required_trophies:
            raise ProgressionError(
                "TROPHY_REQUIREMENT_NOT_MET",
                f"Requires {ms.required_trophies} trophies to claim this reward.",
                403,
            )
        claimed_set = set(profile.get("claimed_trophy_milestones", []))
        if milestone_id in claimed_set:
            raise ProgressionError(
                "MILESTONE_ALREADY_CLAIMED",
                f"Trophy milestone '{milestone_id}' already claimed.",
                409,
            )
        marked = await repo.mark_trophy_milestone_claimed(player_id, milestone_id, now=now)
        if not marked:
            raise ProgressionError(
                "MILESTONE_ALREADY_CLAIMED",
                f"Trophy milestone '{milestone_id}' already claimed.",
                409,
            )

        soft_granted = 0
        prem_granted = 0
        if ms.soft_reward > 0:
            ok_s, _ = await repo.apply_wallet_delta(
                player_id=player_id,
                currency_type=CURRENCY_SOFT,
                amount=ms.soft_reward,
                direction="CREDIT",
                source="TROPHY_ROAD",
                reference_id=milestone_id,
                idempotency_key=f"trophy_soft:{player_id}:{milestone_id}",
                now=now,
            )
            if ok_s:
                soft_granted = ms.soft_reward
        if ms.premium_reward > 0:
            ok_p, _ = await repo.apply_wallet_delta(
                player_id=player_id,
                currency_type=CURRENCY_PREMIUM,
                amount=ms.premium_reward,
                direction="CREDIT",
                source="TROPHY_ROAD",
                reference_id=milestone_id,
                idempotency_key=f"trophy_prem:{player_id}:{milestone_id}",
                now=now,
            )
            if ok_p:
                prem_granted = ms.premium_reward
        xp_res = await self.award_xp(
            player_id=player_id,
            xp_amount=ms.xp_reward,
            source="TROPHY_ROAD",
            reference_id=milestone_id,
            idempotency_key=f"trophy_xp:{player_id}:{milestone_id}",
            now=now,
        )
        return {
            "milestone_id": milestone_id,
            "soft_awarded": soft_granted,
            "premium_awarded": prem_granted,
            "xp_awarded": xp_res["xp_awarded"],
            "level": xp_res["level"],
        }

    async def update_profile(
        self,
        player_id: str,
        *,
        display_name: str | None = None,
        avatar: str | None = None,
        equipped_decoration: str | None = None,
        equipped_board_theme: str | None = None,
        equipped_unit_skin: str | None = None,
        equipped_combat_effect: str | None = None,
        equipped_emote: str | None = None,
    ) -> dict[str, Any]:
        repo = self._require_repo()
        await repo.ensure_player_records(player_id=player_id, display_name="Commander")
        updates: dict[str, Any] = {}
        if display_name is not None:
            cleaned = display_name.strip()
            if not 1 <= len(cleaned) <= 24:
                raise ProgressionError(
                    "INVALID_DISPLAY_NAME",
                    "display_name must be between 1 and 24 characters.",
                    400,
                )
            updates["display_name"] = cleaned

        equip_checks = (
            ("avatar", avatar, "AVATAR"),
            ("equipped_decoration", equipped_decoration, "PROFILE_DECORATION"),
            ("equipped_board_theme", equipped_board_theme, "BOARD_THEME"),
            ("equipped_unit_skin", equipped_unit_skin, "UNIT_SKIN"),
            ("equipped_combat_effect", equipped_combat_effect, "COMBAT_EFFECT"),
            ("equipped_emote", equipped_emote, "EMOTE"),
        )
        for field_name, unlock_id, expected_category in equip_checks:
            if unlock_id is None:
                continue
            udef = UNLOCK_CATALOG.get(unlock_id)
            if udef is None or udef.category != expected_category:
                raise ProgressionError(
                    "INVALID_UNLOCK_ITEM",
                    f"Unlock '{unlock_id}' is not valid for {field_name}.",
                    400,
                )
            if not await repo.has_unlock(player_id, unlock_id):
                raise ProgressionError(
                    "UNLOCK_NOT_OWNED",
                    f"Player does not own unlock '{unlock_id}'.",
                    403,
                )
            updates[field_name] = unlock_id

        if updates:
            await repo.update_profile_fields(player_id, updates)
        return await self.get_private_profile(player_id)

    async def update_language(self, player_id: str, preferred_language: str) -> dict[str, Any]:
        repo = self._require_repo()
        await repo.ensure_player_records(player_id=player_id, display_name="Commander")
        locale = self.normalize_locale(preferred_language)
        updated = await repo.update_profile_fields(player_id, {"preferred_language": locale})
        if updated is None:
            raise ProgressionError("PROFILE_NOT_FOUND", "Player profile not found.", 404)
        return {"player_id": player_id, "preferred_language": locale}

    async def award_xp(
        self,
        *,
        player_id: str,
        xp_amount: int,
        source: str,
        reference_id: str,
        idempotency_key: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        repo = self._require_repo()
        if xp_amount <= 0:
            prog = await repo.get_progression(player_id) or {}
            return {
                "applied": False,
                "xp_awarded": 0,
                "level": int(prog.get("level", 1)),
                "levels_gained": 0,
                "level_up_soft": 0,
                "level_up_premium": 0,
            }

        acquired = await repo.acquire_idempotency_key(
            idempotency_key=f"xp:{idempotency_key}",
            player_id=player_id,
            kind="XP_GRANT",
            metadata={"source": source, "reference_id": reference_id, "xp": xp_amount},
            now=now,
        )
        prog = await repo.get_progression(player_id) or {"total_xp": 0, "level": 1}
        if not acquired:
            return {
                "applied": False,
                "xp_awarded": 0,
                "level": int(prog.get("level", 1)),
                "levels_gained": 0,
                "level_up_soft": 0,
                "level_up_premium": 0,
            }

        old_total = int(prog.get("total_xp", 0))
        old_level = int(prog.get("level", 1))
        new_total = old_total + xp_amount
        new_level, xp_into, xp_next = calculate_level_progress(new_total, self._curve)

        await repo.save_progression_and_profile_level(
            player_id=player_id,
            total_xp=new_total,
            level=new_level,
            xp_in_current_level=xp_into,
            xp_for_next_level=xp_next,
            history_entry={
                "source": source,
                "reference_id": reference_id,
                "xp_delta": xp_amount,
                "level_before": old_level,
                "level_after": new_level,
                "created_at": now or datetime.now(UTC),
            },
            now=now,
        )

        lvl_soft = 0
        lvl_prem = 0
        if new_level > old_level:
            for reached in range(old_level + 1, new_level + 1):
                if self._curve.level_up_soft_reward > 0:
                    applied, _ = await repo.apply_wallet_delta(
                        player_id=player_id,
                        currency_type=CURRENCY_SOFT,
                        amount=self._curve.level_up_soft_reward,
                        direction="CREDIT",
                        source="LEVEL_UP",
                        reference_id=f"level:{reached}",
                        idempotency_key=f"level_up_soft:{player_id}:{reached}",
                        now=now,
                    )
                    if applied:
                        lvl_soft += self._curve.level_up_soft_reward
                if (
                    self._curve.milestone_interval > 0
                    and reached % self._curve.milestone_interval == 0
                    and self._curve.milestone_premium_reward > 0
                ):
                    applied_p, _ = await repo.apply_wallet_delta(
                        player_id=player_id,
                        currency_type=CURRENCY_PREMIUM,
                        amount=self._curve.milestone_premium_reward,
                        direction="CREDIT",
                        source="LEVEL_UP_MILESTONE",
                        reference_id=f"level:{reached}",
                        idempotency_key=f"level_up_prem:{player_id}:{reached}",
                        now=now,
                    )
                    if applied_p:
                        lvl_prem += self._curve.milestone_premium_reward

        return {
            "applied": True,
            "xp_awarded": xp_amount,
            "total_xp": new_total,
            "level": new_level,
            "xp_in_current_level": xp_into,
            "xp_for_next_level": xp_next,
            "levels_gained": max(0, new_level - old_level),
            "level_up_soft": lvl_soft,
            "level_up_premium": lvl_prem,
        }

    async def credit_currency(
        self,
        *,
        player_id: str,
        currency_type: str,
        amount: int,
        source: str,
        reference_id: str,
        idempotency_key: str,
        now: datetime | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        repo = self._require_repo()
        return await repo.apply_wallet_delta(
            player_id=player_id,
            currency_type=currency_type,
            amount=amount,
            direction="CREDIT",
            source=source,
            reference_id=reference_id,
            idempotency_key=idempotency_key,
            now=now,
        )

    async def debit_currency(
        self,
        *,
        player_id: str,
        currency_type: str,
        amount: int,
        source: str,
        reference_id: str,
        idempotency_key: str,
        now: datetime | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        repo = self._require_repo()
        return await repo.apply_wallet_delta(
            player_id=player_id,
            currency_type=currency_type,
            amount=amount,
            direction="DEBIT",
            source=source,
            reference_id=reference_id,
            idempotency_key=idempotency_key,
            now=now,
        )

    async def evaluate_achievements(
        self,
        player_id: str,
        *,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        repo = self._require_repo()
        stats = await repo.get_statistics(player_id) or {}
        profile = await repo.get_profile(player_id) or {}
        metrics = {
            "total_matches": int(stats.get("total_matches", 0)),
            "wins": int(stats.get("wins", 0)),
            "losses": int(stats.get("losses", 0)),
            "draws": int(stats.get("draws", 0)),
            "best_win_streak": int(stats.get("best_win_streak", 0)),
            "total_merges": int(stats.get("total_merges", 0)),
            "account_level": int(profile.get("account_level", 1)),
        }
        updated: list[dict[str, Any]] = []
        for ach_id, adef in ACHIEVEMENT_CATALOG.items():
            val = metrics.get(adef.metric, 0)
            row = await repo.upsert_achievement_progress(
                player_id=player_id,
                achievement_id=ach_id,
                progress=val,
                target=adef.target,
                completed=val >= adef.target,
                now=now,
            )
            updated.append({**adef.to_dict(), **row})
        return updated

    async def get_achievements(self, player_id: str) -> list[dict[str, Any]]:
        repo = self._require_repo()
        await repo.ensure_player_records(player_id=player_id, display_name="Commander")
        return await self.evaluate_achievements(player_id)

    async def claim_achievement_reward(
        self,
        player_id: str,
        achievement_id: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        repo = self._require_repo()
        adef = ACHIEVEMENT_CATALOG.get(achievement_id)
        if adef is None:
            raise ProgressionError(
                "ACHIEVEMENT_NOT_FOUND",
                f"Unknown achievement '{achievement_id}'.",
                404,
            )
        await self.evaluate_achievements(player_id, now=now)
        claimed = await repo.mark_achievement_claimed(player_id, achievement_id, now=now)
        if claimed is None:
            existing = (await repo.get_player_achievements(player_id)).get(achievement_id)
            if existing and existing.get("reward_claimed"):
                raise ProgressionError(
                    "ACHIEVEMENT_ALREADY_CLAIMED",
                    "Achievement reward was already claimed.",
                    409,
                )
            raise ProgressionError(
                "ACHIEVEMENT_NOT_COMPLETED",
                "Achievement requirements are not yet satisfied.",
                400,
            )

        soft_granted = 0
        prem_granted = 0
        if adef.soft_reward > 0:
            ok, _ = await repo.apply_wallet_delta(
                player_id=player_id,
                currency_type=CURRENCY_SOFT,
                amount=adef.soft_reward,
                direction="CREDIT",
                source="ACHIEVEMENT",
                reference_id=achievement_id,
                idempotency_key=f"ach_soft:{player_id}:{achievement_id}",
                now=now,
            )
            if ok:
                soft_granted = adef.soft_reward
        if adef.premium_reward > 0:
            ok_p, _ = await repo.apply_wallet_delta(
                player_id=player_id,
                currency_type=CURRENCY_PREMIUM,
                amount=adef.premium_reward,
                direction="CREDIT",
                source="ACHIEVEMENT",
                reference_id=achievement_id,
                idempotency_key=f"ach_prem:{player_id}:{achievement_id}",
                now=now,
            )
            if ok_p:
                prem_granted = adef.premium_reward
        xp_res = await self.award_xp(
            player_id=player_id,
            xp_amount=adef.xp_reward,
            source="ACHIEVEMENT",
            reference_id=achievement_id,
            idempotency_key=f"ach_xp:{player_id}:{achievement_id}",
            now=now,
        )
        return {
            "achievement_id": achievement_id,
            "soft_awarded": soft_granted,
            "premium_awarded": prem_granted,
            "xp_awarded": xp_res["xp_awarded"],
            "level": xp_res["level"],
        }

    async def get_daily_reward_status(
        self,
        player_id: str,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        repo = self._require_repo()
        await repo.ensure_player_records(player_id=player_id, display_name="Commander")
        now_utc = (now or datetime.now(UTC)).astimezone(UTC)
        today_date = now_utc.date()
        today_str = today_date.isoformat()
        yesterday_str = (today_date - timedelta(days=1)).isoformat()

        state = await repo.get_daily_reward_state(player_id)
        streak = int(state.get("streak_days", 0)) if state else 0
        last_date = state.get("last_claim_date") if state else None
        claimed_today = last_date == today_str
        if claimed_today:
            next_day = (streak % len(DAILY_REWARD_SCHEDULE)) + 1
        elif last_date == yesterday_str and streak > 0:
            next_day = (streak % len(DAILY_REWARD_SCHEDULE)) + 1
        else:
            streak = 0 if last_date is not None and last_date != today_str else streak
            next_day = 1

        next_reset = datetime.combine(
            today_date + timedelta(days=1),
            datetime.min.time(),
            tzinfo=UTC,
        )
        return {
            "claimed_today": claimed_today,
            "can_claim": not claimed_today,
            "current_streak_days": streak,
            "next_reward_day": next_day,
            "last_claim_date": last_date,
            "next_reset_utc": next_reset.isoformat(),
            "schedule": list(DAILY_REWARD_SCHEDULE),
        }

    async def claim_daily_reward(
        self,
        player_id: str,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        repo = self._require_repo()
        await repo.ensure_player_records(player_id=player_id, display_name="Commander")
        now_utc = (now or datetime.now(UTC)).astimezone(UTC)
        today_date = now_utc.date()
        today_str = today_date.isoformat()
        yesterday_str = (today_date - timedelta(days=1)).isoformat()

        state = await repo.get_daily_reward_state(player_id)
        if state is not None and state.get("last_claim_date") == today_str:
            raise ProgressionError(
                "DAILY_REWARD_ALREADY_CLAIMED",
                "Today's UTC daily reward has already been claimed.",
                409,
            )

        acquired = await repo.acquire_idempotency_key(
            idempotency_key=f"daily:{player_id}:{today_str}",
            player_id=player_id,
            kind="DAILY_REWARD",
            now=now_utc,
        )
        if not acquired:
            raise ProgressionError(
                "DAILY_REWARD_ALREADY_CLAIMED",
                "Today's UTC daily reward has already been claimed.",
                409,
            )

        prev_streak = int(state.get("streak_days", 0)) if state else 0
        last_date = state.get("last_claim_date") if state else None
        total_claims = int(state.get("total_claims", 0)) if state else 0

        new_streak = (prev_streak + 1) if last_date == yesterday_str else 1
        reward_idx = (new_streak - 1) % len(DAILY_REWARD_SCHEDULE)
        reward_def = DAILY_REWARD_SCHEDULE[reward_idx]

        soft_amt = reward_def["soft"]
        prem_amt = reward_def["premium"]
        xp_amt = reward_def["xp"]
        ref = f"daily:{today_str}:day{reward_def['day']}"

        if soft_amt > 0:
            await repo.apply_wallet_delta(
                player_id=player_id,
                currency_type=CURRENCY_SOFT,
                amount=soft_amt,
                direction="CREDIT",
                source="DAILY_REWARD",
                reference_id=ref,
                idempotency_key=f"daily_soft:{player_id}:{today_str}",
                now=now_utc,
            )
        if prem_amt > 0:
            await repo.apply_wallet_delta(
                player_id=player_id,
                currency_type=CURRENCY_PREMIUM,
                amount=prem_amt,
                direction="CREDIT",
                source="DAILY_REWARD",
                reference_id=ref,
                idempotency_key=f"daily_prem:{player_id}:{today_str}",
                now=now_utc,
            )
        xp_res = await self.award_xp(
            player_id=player_id,
            xp_amount=xp_amt,
            source="DAILY_REWARD",
            reference_id=ref,
            idempotency_key=f"daily_xp:{player_id}:{today_str}",
            now=now_utc,
        )
        await repo.update_daily_reward_state(
            player_id=player_id,
            streak_days=new_streak,
            last_claim_date=today_str,
            total_claims=total_claims + 1,
            claim_record={
                "date_utc": today_str,
                "day": reward_def["day"],
                "soft": soft_amt,
                "premium": prem_amt,
                "xp": xp_amt,
                "claimed_at": now_utc,
            },
        )
        wallet = await repo.get_wallet(player_id) or {}
        return {
            "claimed_date_utc": today_str,
            "day": reward_def["day"],
            "streak_days": new_streak,
            "soft_awarded": soft_amt,
            "premium_awarded": prem_amt,
            "xp_awarded": xp_amt,
            "level": xp_res["level"],
            "soft_currency": int(wallet.get("soft_currency", 0)),
            "premium_currency": int(wallet.get("premium_currency", 0)),
        }

    async def list_unlocks(self, player_id: str) -> dict[str, Any]:
        repo = self._require_repo()
        await repo.ensure_player_records(player_id=player_id, display_name="Commander")
        owned_rows = await repo.get_unlocks(player_id)
        owned_ids = {row["unlock_id"] for row in owned_rows}
        items = [
            {**udef.to_dict(), "owned": uid in owned_ids}
            for uid, udef in UNLOCK_CATALOG.items()
        ]
        return {"owned_ids": sorted(owned_ids), "items": items}

    async def acquire_unlock(
        self,
        player_id: str,
        unlock_id: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        repo = self._require_repo()
        await repo.ensure_player_records(player_id=player_id, display_name="Commander")
        udef = UNLOCK_CATALOG.get(unlock_id)
        if udef is None:
            raise ProgressionError("UNLOCK_NOT_FOUND", f"Unknown unlock '{unlock_id}'.", 404)
        if await repo.has_unlock(player_id, unlock_id):
            raise ProgressionError("ALREADY_UNLOCKED", f"'{unlock_id}' is already owned.", 409)

        profile = await repo.get_profile(player_id) or {}
        level = int(profile.get("account_level", 1))
        if level < udef.min_level:
            raise ProgressionError(
                "UNLOCK_LEVEL_REQUIREMENT",
                f"Requires account level {udef.min_level}.",
                403,
            )

        if udef.soft_cost > 0:
            await repo.apply_wallet_delta(
                player_id=player_id,
                currency_type=CURRENCY_SOFT,
                amount=udef.soft_cost,
                direction="DEBIT",
                source="UNLOCK_PURCHASE",
                reference_id=unlock_id,
                idempotency_key=f"unlock_buy:{player_id}:{unlock_id}",
                now=now,
            )
            via = "SOFT_CURRENCY"
        else:
            via = "LEVEL_REWARD"

        await repo.grant_unlock(
            player_id=player_id,
            unlock_id=unlock_id,
            category=udef.category,
            acquired_via=via,
            now=now,
        )
        wallet = await repo.get_wallet(player_id) or {}
        return {
            "unlock_id": unlock_id,
            "category": udef.category,
            "acquired_via": via,
            "soft_currency": int(wallet.get("soft_currency", 0)),
        }

    async def on_match_settled(
        self,
        *,
        match_id: str,
        player_id: str,
        display_name: str,
        mode: str,
        result: str,
        duration_seconds: float,
        rounds_played: int,
        units_purchased: int,
        merges_count: int,
        battles_completed: int,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Process authoritative progression, rewards, and stats after match settlement."""
        if self._repo is None or player_id.startswith("bot"):
            return {"skipped": True}
        repo = self._repo
        await repo.ensure_player_records(player_id=player_id, display_name=display_name, now=now)

        settled_key = f"match_settle:{match_id}:{player_id}"
        acquired = await repo.acquire_idempotency_key(
            idempotency_key=settled_key,
            player_id=player_id,
            kind="MATCH_SETTLEMENT",
            metadata={"mode": mode, "result": result},
            now=now,
        )
        if not acquired:
            return {"duplicate": True, "xp_awarded": 0, "soft_awarded": 0, "premium_awarded": 0}

        stats = await repo.update_statistics_and_profile(
            player_id=player_id,
            result=result,
            duration_seconds=duration_seconds,
            units_purchased=units_purchased,
            merges_count=merges_count,
            battles_completed=battles_completed,
            now=now,
        )

        mode_table = MATCH_REWARD_TABLE.get(mode, MATCH_REWARD_TABLE["CASUAL"])
        reward_cfg = mode_table.get(result, {"xp": 0, "soft": 0, "premium": 0})
        xp_amt = reward_cfg["xp"]
        soft_amt = reward_cfg["soft"]
        prem_amt = reward_cfg["premium"]

        soft_granted = 0
        prem_granted = 0
        if soft_amt > 0:
            ok, _ = await repo.apply_wallet_delta(
                player_id=player_id,
                currency_type=CURRENCY_SOFT,
                amount=soft_amt,
                direction="CREDIT",
                source=f"MATCH_{result}",
                reference_id=match_id,
                idempotency_key=f"match_soft:{match_id}:{player_id}",
                now=now,
            )
            if ok:
                soft_granted = soft_amt
        if prem_amt > 0:
            ok_p, _ = await repo.apply_wallet_delta(
                player_id=player_id,
                currency_type=CURRENCY_PREMIUM,
                amount=prem_amt,
                direction="CREDIT",
                source=f"MATCH_{result}",
                reference_id=match_id,
                idempotency_key=f"match_prem:{match_id}:{player_id}",
                now=now,
            )
            if ok_p:
                prem_granted = prem_amt

        xp_res = await self.award_xp(
            player_id=player_id,
            xp_amount=xp_amt,
            source=f"MATCH_{result}",
            reference_id=match_id,
            idempotency_key=f"match_xp:{match_id}:{player_id}",
            now=now,
        )
        trophy_delta = TROPHY_DELTA_TABLE.get(mode, TROPHY_DELTA_TABLE["CASUAL"]).get(result, 0)
        trophy_res = await repo.apply_trophy_delta(player_id, trophy_delta, now=now)
        summary = {
            "duplicate": False,
            "xp_awarded": xp_res["xp_awarded"],
            "soft_awarded": soft_granted + xp_res["level_up_soft"],
            "premium_awarded": prem_granted + xp_res["level_up_premium"],
            "level": xp_res["level"],
            "levels_gained": xp_res["levels_gained"],
            "trophies_delta": trophy_res["trophies_delta"],
            "trophies": trophy_res["trophies"],
            "highest_trophies": trophy_res["highest_trophies"],
            "statistics": stats,
        }
        await repo.update_match_history_rewards(
            player_id=player_id,
            match_id=match_id,
            rewards=summary,
            duration_seconds=duration_seconds,
            rounds_played=rounds_played,
        )
        await self.evaluate_achievements(player_id, now=now)
        return summary
