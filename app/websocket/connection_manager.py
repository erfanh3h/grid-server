"""Single-session-per-player WebSocket ConnectionManager with slow-client protection."""

import asyncio
from dataclasses import dataclass
from typing import Any


@dataclass
class ClientConnection:
    """Active subscriber queue bound to an event loop for one player in one match."""

    match_id: str
    player_id: str
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[dict[str, Any]]
    overflowed: bool = False


class ConnectionManager:
    """Manages active WebSocket sessions, prevents duplicate sessions, and broadcasts safely."""

    def __init__(self, max_queue_size: int = 256) -> None:
        self._max_queue_size = max_queue_size
        # Keyed by (match_id, player_id) -> enforces single active connection per player per match
        self._connections: dict[tuple[str, str], ClientConnection] = {}

    def connect(self, match_id: str, player_id: str) -> ClientConnection:
        """Register a player's WebSocket connection, evicting any stale duplicate connection."""
        key = (match_id, player_id)
        existing = self._connections.get(key)
        if existing is not None:
            self._enqueue(
                existing,
                {"_control": "CLOSE_DUPLICATE", "reason": "Replaced by new session connection."},
            )
        conn = ClientConnection(
            match_id=match_id,
            player_id=player_id,
            loop=asyncio.get_running_loop(),
            queue=asyncio.Queue(maxsize=self._max_queue_size),
        )
        self._connections[key] = conn
        return conn

    def disconnect(self, conn: ClientConnection) -> bool:
        """Unregister connection iff it is still the active one; returns True if removed."""
        key = (conn.match_id, conn.player_id)
        current = self._connections.get(key)
        if current is conn:
            self._connections.pop(key, None)
            return True
        return False

    def is_connected(self, match_id: str, player_id: str) -> bool:
        return (match_id, player_id) in self._connections

    def send_to_player(self, match_id: str, player_id: str, message: dict[str, Any]) -> None:
        conn = self._connections.get((match_id, player_id))
        if conn is not None:
            self._enqueue(conn, message)

    def broadcast_match(self, match_id: str, message: dict[str, Any]) -> None:
        for (m_id, _pid), conn in list(self._connections.items()):
            if m_id == match_id:
                self._enqueue(conn, message)

    @staticmethod
    def _enqueue(conn: ClientConnection, message: dict[str, Any]) -> None:
        def _put() -> None:
            try:
                conn.queue.put_nowait(message)
            except asyncio.QueueFull:
                conn.overflowed = True

        if conn.loop.is_running():
            conn.loop.call_soon_threadsafe(_put)
        else:
            _put()
