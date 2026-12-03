"""Real-time multiplayer match lifecycle, sync, security, and reconnection package."""

from app.multiplayer.action_handler import ActionValidationError, MatchActionHandler
from app.multiplayer.match_instance import MatchInstance
from app.multiplayer.match_manager import MatchManager, MatchManagerError
from app.multiplayer.player_match_state import PlayerMatchState, build_player_match_state
from app.multiplayer.player_session import PlayerSession, PlayerSessionManager, SessionAuthError
from app.multiplayer.reconnection_manager import ReconnectionManager
from app.multiplayer.result_manager import MatchResultManager
from app.multiplayer.state_manager import (
    ALLOWED_TRANSITIONS,
    LifecycleTransitionError,
    MatchLifecycleState,
    MatchStateManager,
)
from app.multiplayer.sync_manager import SynchronizationManager

__all__ = [
    "ALLOWED_TRANSITIONS",
    "ActionValidationError",
    "LifecycleTransitionError",
    "MatchActionHandler",
    "MatchInstance",
    "MatchLifecycleState",
    "MatchManager",
    "MatchManagerError",
    "MatchResultManager",
    "MatchStateManager",
    "PlayerMatchState",
    "PlayerSession",
    "PlayerSessionManager",
    "ReconnectionManager",
    "SessionAuthError",
    "SynchronizationManager",
    "build_player_match_state",
]
