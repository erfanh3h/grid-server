"""Monotonic state-version synchronization, snapshot/delta building, and resync detection."""

from dataclasses import dataclass, field
from typing import Any

from app.domain import PlayerSide


@dataclass
class SynchronizationManager:
    """Manages ordered protocol envelopes, state versions, deltas, and resync recovery."""

    match_id: str
    state_version: int = 1
    next_sequence: int = 1
    event_history: list[dict[str, Any]] = field(default_factory=list)

    def bump_version(self) -> int:
        self.state_version += 1
        return self.state_version

    def build_envelope(
        self,
        *,
        msg_type: str,
        round_id: int,
        payload: dict[str, Any],
        request_id: str | None = None,
        target_side: PlayerSide | None = None,
        record: bool = True,
    ) -> dict[str, Any]:
        """Construct a versioned protocol envelope and optionally append to ordered history."""
        seq = self.next_sequence
        self.next_sequence += 1
        envelope: dict[str, Any] = {
            "protocol_version": "1.0",
            "type": msg_type,
            "request_id": request_id,
            "match_id": self.match_id,
            "round_id": round_id,
            "sequence": seq,
            "state_version": self.state_version,
            "payload": payload,
        }
        if record:
            stored = dict(envelope)
            if target_side is not None:
                stored["_target_side"] = target_side.value
            self.event_history.append(stored)
        return envelope

    def check_client_sync(
        self,
        *,
        client_last_sequence: int,
        client_state_version: int | None = None,
    ) -> bool:
        """Return True if client can catch up via missed events, False if full snapshot needed."""
        if client_last_sequence < 0:
            return False
        if client_state_version is not None and client_state_version > self.state_version:
            return False
        if not self.event_history:
            return client_last_sequence == 0
        earliest = self.event_history[0]["sequence"]
        if client_last_sequence > self.next_sequence - 1:
            return False
        if client_last_sequence > 0 and client_last_sequence < earliest - 1:
            return False
        return True

    def missed_events_for_side(
        self,
        *,
        side: PlayerSide,
        after_sequence: int,
    ) -> list[dict[str, Any]]:
        """Return ordered events strictly after after_sequence visible to side."""
        result: list[dict[str, Any]] = []
        for ev in self.event_history:
            if ev["sequence"] <= after_sequence:
                continue
            target = ev.get("_target_side")
            if target is not None and target != side.value:
                continue
            result.append({k: v for k, v in ev.items() if k != "_target_side"})
        return result

    def build_resync_required(self, *, round_id: int, reason: str) -> dict[str, Any]:
        """Create RESYNC_REQUIRED control message prompting full snapshot recovery."""
        return self.build_envelope(
            msg_type="RESYNC_REQUIRED",
            round_id=round_id,
            payload={
                "reason": reason,
                "server_state_version": self.state_version,
                "latest_sequence": self.next_sequence - 1,
            },
            record=False,
        )
