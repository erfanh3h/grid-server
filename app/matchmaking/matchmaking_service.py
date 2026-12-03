"""Casual 2-player matchmaking queue service (modular for future ranked queues)."""

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


class MatchmakingError(ValueError):
    """Structured matchmaking validation error."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass
class QueueEntry:
    """Active waiting player in the matchmaking queue."""

    player_id: str
    display_name: str
    mode: str
    joined_at: float
    last_heartbeat_at: float
    connected: bool = True


@dataclass
class MatchedTicket:
    """Notification record for a player who has been paired into a match."""

    match_id: str
    player_id: str
    opponent_id: str
    opponent_name: str
    created_at: float = field(default_factory=time.time)


class MatchmakingService:
    """Manages two-player queue joining, cancellation, timeouts, and match pairing."""

    def __init__(
        self,
        *,
        queue_timeout_seconds: float = 60.0,
        active_match_checker: Callable[[str], str | None] | None = None,
        match_factory: Callable[[str, str, str, str], str] | None = None,
    ) -> None:
        self._timeout_sec = queue_timeout_seconds
        self._active_match_checker = active_match_checker
        self._match_factory = match_factory
        self._queue: list[QueueEntry] = []
        self._matched: dict[str, MatchedTicket] = {}

    def set_callbacks(
        self,
        *,
        active_match_checker: Callable[[str], str | None],
        match_factory: Callable[[str, str, str, str], str],
    ) -> None:
        self._active_match_checker = active_match_checker
        self._match_factory = match_factory

    def prune_stale(self, now: float | None = None) -> list[str]:
        """Remove disconnected or timed-out entries from the queue; returns pruned player_ids."""
        ts = now if now is not None else time.time()
        kept: list[QueueEntry] = []
        removed: list[str] = []
        for entry in self._queue:
            if not entry.connected or (ts - entry.joined_at) > self._timeout_sec:
                removed.append(entry.player_id)
            else:
                kept.append(entry)
        self._queue = kept
        return removed

    def join_queue(
        self,
        *,
        player_id: str,
        display_name: str,
        mode: str = "CASUAL",
        now: float | None = None,
    ) -> dict[str, Any]:
        """Add player to queue or immediately pair with a waiting compatible player."""
        ts = now if now is not None else time.time()
        self.prune_stale(ts)

        if self._active_match_checker is not None:
            active_id = self._active_match_checker(player_id)
            if active_id is not None:
                raise MatchmakingError(
                    "ALREADY_IN_MATCH",
                    f"Player is already in active match '{active_id}'.",
                    409,
                )

        if any(e.player_id == player_id for e in self._queue):
            raise MatchmakingError("ALREADY_IN_QUEUE", "Player is already in queue.", 409)

        if player_id in self._matched:
            ticket = self._matched[player_id]
            if self._active_match_checker is None or self._active_match_checker(player_id):
                return {
                    "status": "MATCH_FOUND",
                    "match_id": ticket.match_id,
                    "opponent_id": ticket.opponent_id,
                    "opponent_name": ticket.opponent_name,
                }
            self._matched.pop(player_id, None)

        entry = QueueEntry(
            player_id=player_id,
            display_name=display_name,
            mode=mode.upper(),
            joined_at=ts,
            last_heartbeat_at=ts,
        )
        self._queue.append(entry)

        # Attempt immediate two-player pairing
        paired = self._try_pair_two_players(ts)
        if paired is not None and player_id in self._matched:
            ticket = self._matched[player_id]
            return {
                "status": "MATCH_FOUND",
                "match_id": ticket.match_id,
                "opponent_id": ticket.opponent_id,
                "opponent_name": ticket.opponent_name,
            }

        return {
            "status": "QUEUED",
            "mode": entry.mode,
            "queue_size": len(self._queue),
            "wait_seconds": 0,
        }

    def _try_pair_two_players(self, now: float) -> str | None:
        if len(self._queue) < 2 or self._match_factory is None:
            return None
        for idx, p1 in enumerate(self._queue):
            for jdx in range(idx + 1, len(self._queue)):
                p2 = self._queue[jdx]
                if p1.mode == p2.mode and p1.player_id != p2.player_id:
                    self._queue.pop(jdx)
                    self._queue.pop(idx)
                    match_id = self._match_factory(
                        p1.player_id, p1.display_name, p2.player_id, p2.display_name
                    )
                    self._matched[p1.player_id] = MatchedTicket(
                        match_id=match_id,
                        player_id=p1.player_id,
                        opponent_id=p2.player_id,
                        opponent_name=p2.display_name,
                        created_at=now,
                    )
                    self._matched[p2.player_id] = MatchedTicket(
                        match_id=match_id,
                        player_id=p2.player_id,
                        opponent_id=p1.player_id,
                        opponent_name=p1.display_name,
                        created_at=now,
                    )
                    return match_id
        return None

    def cancel_queue(self, player_id: str) -> dict[str, Any]:
        """Remove player from waiting queue if present."""
        before = len(self._queue)
        self._queue = [e for e in self._queue if e.player_id != player_id]
        removed = len(self._queue) < before
        return {"cancelled": removed, "status": "IDLE"}

    def handle_disconnect(self, player_id: str) -> None:
        """Mark disconnected player and remove from queue safely."""
        for entry in self._queue:
            if entry.player_id == player_id:
                entry.connected = False
        self.prune_stale()

    def clear_match_ticket(self, player_id: str) -> None:
        self._matched.pop(player_id, None)

    def get_status(self, player_id: str, now: float | None = None) -> dict[str, Any]:
        """Return IDLE, QUEUED, or MATCH_FOUND status for player_id."""
        ts = now if now is not None else time.time()
        self.prune_stale(ts)

        if player_id in self._matched:
            ticket = self._matched[player_id]
            if self._active_match_checker is None or self._active_match_checker(player_id):
                return {
                    "status": "MATCH_FOUND",
                    "match_id": ticket.match_id,
                    "opponent_id": ticket.opponent_id,
                    "opponent_name": ticket.opponent_name,
                }
            self._matched.pop(player_id, None)

        for entry in self._queue:
            if entry.player_id == player_id:
                entry.last_heartbeat_at = ts
                return {
                    "status": "QUEUED",
                    "mode": entry.mode,
                    "queue_size": len(self._queue),
                    "wait_seconds": int(ts - entry.joined_at),
                }

        return {"status": "IDLE", "queue_size": len(self._queue)}
