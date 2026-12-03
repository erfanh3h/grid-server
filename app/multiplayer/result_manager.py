"""Coordinates durable match lifecycle checkpoints, idempotent settlement, and recovery."""

import logging
import time
from typing import TYPE_CHECKING, Any

from pymongo.errors import PyMongoError

from app.domain import PlayerSide
from app.repositories.match_repository import MatchRepository

if TYPE_CHECKING:
    from app.progression.service import ProgressionService

logger = logging.getLogger(__name__)


class MatchResultManager:
    """Safely persists match records, checkpoints, and non-duplicated final results."""

    def __init__(
        self,
        repository: MatchRepository | None = None,
        progression_service: "ProgressionService | None" = None,
    ) -> None:
        self._repo = repository
        self._progression = progression_service
        self._settled_memory: set[str] = set()

    def set_repository(self, repository: MatchRepository | None) -> None:
        self._repo = repository

    def set_progression_service(self, service: "ProgressionService | None") -> None:
        self._progression = service

    async def record_match_created(self, instance: Any) -> None:
        if self._repo is None:
            return
        pa = instance.match.state.players[PlayerSide.A]
        pb = instance.match.state.players[PlayerSide.B]
        try:
            await self._repo.create_match_record(
                {
                    "match_id": instance.match_id,
                    "player_ids": [pa.player_id, pb.player_id],
                    "mode": instance.match.state.mode.value,
                    "status": instance.state_manager.state.value,
                    "ruleset_version": instance.match.state.ruleset_version,
                    "current_round": instance.match.state.current_round_number,
                    "round_summaries": instance.round_summaries,
                    "winner_id": None,
                }
            )
        except PyMongoError as exc:
            logger.warning("MongoDB unavailable during match create", extra={"error": str(exc)})

    async def checkpoint_state(self, instance: Any, last_tick: int = 0) -> None:
        if self._repo is None:
            return
        try:
            await self._repo.update_match_progress(
                match_id=instance.match_id,
                status=instance.state_manager.state.value,
                current_round=instance.match.state.current_round_number,
                round_summaries=instance.round_summaries,
            )
            await self._repo.save_snapshot(
                match_id=instance.match_id,
                state_version=instance.sync_manager.state_version,
                last_simulation_tick=last_tick,
                serialized_state=instance.export_recovery_state(),
            )
        except PyMongoError as exc:
            logger.warning("MongoDB checkpoint failed", extra={"error": str(exc)})

    async def finalize_result(
        self,
        *,
        instance: Any,
        final_status: str,
        winner_id: str | None,
        reason: str,
    ) -> bool:
        """Settle match outcome and player history atomically; idempotent across retries."""
        if instance.match_id in self._settled_memory:
            return False

        if self._repo is None:
            self._settled_memory.add(instance.match_id)
            return True

        pa = instance.match.state.players[PlayerSide.A]
        pb = instance.match.state.players[PlayerSide.B]
        duration_sec = round(
            max(1.0, time.time() - getattr(instance, "created_timestamp", time.time())),
            2,
        )
        rounds_played = len(instance.round_summaries) or instance.match.state.current_round_number
        history_entries = []
        player_outcomes: list[tuple[Any, str]] = []
        for ps, opp in ((pa, pb), (pb, pa)):
            if final_status == "CANCELLED" and (winner_id is None or winner_id != ps.player_id):
                res = "ABANDONED"
            elif winner_id is None:
                res = "DRAW"
            elif winner_id == ps.player_id:
                res = "WIN"
            else:
                res = "LOSS"
            player_outcomes.append((ps, res))
            history_entries.append(
                {
                    "player_id": ps.player_id,
                    "match_id": instance.match_id,
                    "mode": instance.match.state.mode.value,
                    "participants": [pa.player_id, pb.player_id],
                    "result": res,
                    "placement": 1 if res == "WIN" else (2 if res in ("LOSS", "ABANDONED") else 1),
                    "duration_seconds": duration_sec,
                    "rounds_played": rounds_played,
                    "status": final_status,
                    "xp_awarded": 0,
                    "currency_rewards": {"soft": 0, "premium": 0},
                    "mmr_change": 0,
                    "opponent_id": opp.player_id,
                    "statistics": {
                        "round_wins": ps.round_wins,
                        "reason": reason,
                        "units_purchased": ps.match_units_purchased,
                        "merges_count": ps.match_merges_performed,
                    },
                }
            )

        try:
            settled = await self._repo.finalize_match_idempotently(
                match_id=instance.match_id,
                final_status=final_status,
                winner_id=winner_id,
                round_summaries=instance.round_summaries,
                history_entries=history_entries,
            )
            if settled:
                self._settled_memory.add(instance.match_id)
                if self._progression is not None and final_status != "CANCELLED":
                    for ps, res in player_outcomes:
                        if ps.player.is_bot:
                            continue
                        await self._progression.on_match_settled(
                            match_id=instance.match_id,
                            player_id=ps.player_id,
                            display_name=ps.player.display_name,
                            mode=instance.match.state.mode.value,
                            result=res,
                            duration_seconds=duration_sec,
                            rounds_played=rounds_played,
                            units_purchased=ps.match_units_purchased,
                            merges_count=ps.match_merges_performed,
                            battles_completed=rounds_played,
                        )
            return settled
        except PyMongoError as exc:
            logger.warning("MongoDB result settlement failed", extra={"error": str(exc)})
            return False

    async def load_recoverable_snapshots(self) -> list[dict[str, Any]]:
        if self._repo is None:
            return []
        try:
            return await self._repo.list_recoverable_snapshots()
        except PyMongoError:
            return []
