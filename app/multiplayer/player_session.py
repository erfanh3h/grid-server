"""Player identity session management with HMAC-SHA256 signed access tokens."""

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from uuid import uuid4


class SessionAuthError(ValueError):
    """Raised when player authentication or token verification fails."""

    def __init__(self, code: str, message: str, status_code: int = 401) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class PlayerSession:
    """Authenticated player session metadata."""

    session_id: str
    player_id: str
    display_name: str
    issued_at: int
    expires_at: int


class PlayerSessionManager:
    """Issues and verifies signed player session tokens without trusting client claims."""

    def __init__(self, secret_key: str, ttl_seconds: int = 3600) -> None:
        self._secret = secret_key.encode("utf-8")
        self._ttl_seconds = ttl_seconds
        self._sessions: dict[str, PlayerSession] = {}

    def _sign(self, payload_b64: str) -> str:
        sig = hmac.new(self._secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")

    def create_guest_session(
        self,
        display_name: str = "Commander",
        player_id: str | None = None,
    ) -> tuple[PlayerSession, str]:
        """Create a guest PlayerSession and return (session, signed_token)."""
        now = int(time.time())
        clean_name = display_name.strip()[:24] or "Commander"
        pid = player_id or f"p_{uuid4().hex[:12]}"
        sid = f"ses_{uuid4().hex[:12]}"
        session = PlayerSession(
            session_id=sid,
            player_id=pid,
            display_name=clean_name,
            issued_at=now,
            expires_at=now + self._ttl_seconds,
        )
        self._sessions[sid] = session

        body = {
            "sid": sid,
            "pid": pid,
            "name": clean_name,
            "iat": session.issued_at,
            "exp": session.expires_at,
        }
        payload_b64 = (
            base64.urlsafe_b64encode(json.dumps(body, separators=(",", ":")).encode("utf-8"))
            .decode("ascii")
            .rstrip("=")
        )
        token = f"{payload_b64}.{self._sign(payload_b64)}"
        return session, token

    def verify_token(self, token: str) -> PlayerSession:
        """Verify HMAC signature, expiry, and session validity."""
        if not token or "." not in token:
            raise SessionAuthError("INVALID_TOKEN", "Malformed session token.")
        payload_b64, sig = token.split(".", 1)
        expected_sig = self._sign(payload_b64)
        if not hmac.compare_digest(sig, expected_sig):
            raise SessionAuthError("INVALID_TOKEN_SIGNATURE", "Session token signature invalid.")

        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        try:
            data = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        except Exception as exc:
            raise SessionAuthError("INVALID_TOKEN_PAYLOAD", "Unreadable token payload.") from exc

        if int(data.get("exp", 0)) < int(time.time()):
            raise SessionAuthError("TOKEN_EXPIRED", "Session token has expired.")

        sid = str(data.get("sid", ""))
        if sid in self._sessions:
            return self._sessions[sid]

        return PlayerSession(
            session_id=sid,
            player_id=str(data["pid"]),
            display_name=str(data.get("name", "Commander")),
            issued_at=int(data["iat"]),
            expires_at=int(data["exp"]),
        )
