"""Disconnect tracking, reconnect grace window, and abandonment handling."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass


@dataclass
class DisconnectRecord:
    """Tracks a temporarily disconnected match participant."""

    match_id: str
    player_id: str
    disconnected_at: float
    deadline_at: float
    timer_task: asyncio.Task[None] | None = None


class ReconnectionManager:
    """Manages reconnect windows and triggers abandonment when players fail to return."""

    def __init__(self, reconnect_window_seconds: int = 30) -> None:
        self.reconnect_window_seconds = reconnect_window_seconds
        self._records: dict[tuple[str, str], DisconnectRecord] = {}

    def mark_disconnected(
        self,
        *,
        match_id: str,
        player_id: str,
        on_timeout: Callable[[str, str], Awaitable[None]] | None = None,
        now: float | None = None,
    ) -> DisconnectRecord:
        """Start reconnect grace timer for (match_id, player_id)."""
        key = (match_id, player_id)
        existing = self._records.get(key)
        if (
            existing is not None
            and existing.timer_task is not None
            and not existing.timer_task.done()
        ):
            existing.timer_task.cancel()

        ts = now if now is not None else time.time()
        record = DisconnectRecord(
            match_id=match_id,
            player_id=player_id,
            disconnected_at=ts,
            deadline_at=ts + self.reconnect_window_seconds,
        )
        if on_timeout is not None:
            try:
                asyncio.get_running_loop()

                async def _wait_timeout() -> None:
                    try:
                        await asyncio.sleep(self.reconnect_window_seconds)
                        if key in self._records:
                            await on_timeout(match_id, player_id)
                    except asyncio.CancelledError:
                        return

                record.timer_task = asyncio.create_task(_wait_timeout())
            except RuntimeError:
                pass
        self._records[key] = record
        return record

    def mark_reconnected(self, match_id: str, player_id: str) -> bool:
        """Cancel pending timeout and restore player; returns True if player was disconnected."""
        key = (match_id, player_id)
        record = self._records.pop(key, None)
        if record is None:
            return False
        if record.timer_task is not None and not record.timer_task.done():
            record.timer_task.cancel()
        return True

    def is_timed_out(self, match_id: str, player_id: str, now: float | None = None) -> bool:
        record = self._records.get((match_id, player_id))
        if record is None:
            return False
        ts = now if now is not None else time.time()
        return ts >= record.deadline_at

    def get_remaining_seconds(self, match_id: str, player_id: str, now: float | None = None) -> int:
        record = self._records.get((match_id, player_id))
        if record is None:
            return self.reconnect_window_seconds
        ts = now if now is not None else time.time()
        return max(0, int(record.deadline_at - ts))

    def cleanup_match(self, match_id: str) -> None:
        for key in [k for k in self._records if k[0] == match_id]:
            rec = self._records.pop(key)
            if rec.timer_task is not None and not rec.timer_task.done():
                rec.timer_task.cancel()
