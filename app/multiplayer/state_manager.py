"""Strict match lifecycle state machine preventing invalid transitions and duplicate rounds."""

from enum import Enum


class MatchLifecycleState(str, Enum):
    """Authoritative server-controlled multiplayer match states."""

    WAITING = "WAITING"
    MATCH_FOUND = "MATCH_FOUND"
    INITIALIZING = "INITIALIZING"
    PREPARATION = "PREPARATION"
    COMBAT = "COMBAT"
    ROUND_RESULT = "ROUND_RESULT"
    NEXT_ROUND = "NEXT_ROUND"
    FINISHED = "FINISHED"
    CANCELLED = "CANCELLED"


ALLOWED_TRANSITIONS: dict[MatchLifecycleState, frozenset[MatchLifecycleState]] = {
    MatchLifecycleState.WAITING: frozenset(
        {MatchLifecycleState.MATCH_FOUND, MatchLifecycleState.CANCELLED}
    ),
    MatchLifecycleState.MATCH_FOUND: frozenset(
        {MatchLifecycleState.INITIALIZING, MatchLifecycleState.CANCELLED}
    ),
    MatchLifecycleState.INITIALIZING: frozenset(
        {MatchLifecycleState.PREPARATION, MatchLifecycleState.CANCELLED}
    ),
    MatchLifecycleState.PREPARATION: frozenset(
        {
            MatchLifecycleState.COMBAT,
            MatchLifecycleState.ROUND_RESULT,
            MatchLifecycleState.FINISHED,
            MatchLifecycleState.CANCELLED,
        }
    ),
    MatchLifecycleState.COMBAT: frozenset(
        {
            MatchLifecycleState.ROUND_RESULT,
            MatchLifecycleState.FINISHED,
            MatchLifecycleState.CANCELLED,
        }
    ),
    MatchLifecycleState.ROUND_RESULT: frozenset(
        {
            MatchLifecycleState.NEXT_ROUND,
            MatchLifecycleState.FINISHED,
            MatchLifecycleState.CANCELLED,
        }
    ),
    MatchLifecycleState.NEXT_ROUND: frozenset(
        {MatchLifecycleState.PREPARATION, MatchLifecycleState.CANCELLED}
    ),
    MatchLifecycleState.FINISHED: frozenset(),
    MatchLifecycleState.CANCELLED: frozenset(),
}


class LifecycleTransitionError(ValueError):
    """Raised when an invalid lifecycle state transition is attempted."""

    def __init__(self, current: MatchLifecycleState, target: MatchLifecycleState) -> None:
        super().__init__(f"Invalid lifecycle transition: {current.value} -> {target.value}")
        self.code = "INVALID_LIFECYCLE_TRANSITION"
        self.current = current
        self.target = target


class MatchStateManager:
    """Owns and validates match lifecycle transitions and round initialization guards."""

    def __init__(self, initial: MatchLifecycleState = MatchLifecycleState.MATCH_FOUND) -> None:
        self._state: MatchLifecycleState = initial
        self._initialized_rounds: set[int] = set()

    @property
    def state(self) -> MatchLifecycleState:
        return self._state

    @property
    def is_terminal(self) -> bool:
        return self._state in {MatchLifecycleState.FINISHED, MatchLifecycleState.CANCELLED}

    def transition_to(self, target: MatchLifecycleState) -> MatchLifecycleState:
        """Transition atomically to target if allowed by ALLOWED_TRANSITIONS."""
        allowed = ALLOWED_TRANSITIONS[self._state]
        if target not in allowed:
            raise LifecycleTransitionError(self._state, target)
        self._state = target
        return self._state

    def mark_round_initialized(self, round_number: int) -> None:
        """Prevent duplicate initialization of the same round number."""
        if round_number in self._initialized_rounds:
            raise ValueError(f"Round {round_number} has already been initialized.")
        self._initialized_rounds.add(round_number)
