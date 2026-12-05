"""Match, Round, and Player domain models."""

from dataclasses import dataclass, field
from typing import Any

from app.domain.board import HexBoard
from app.domain.enums import (
    MatchMode,
    MatchStatus,
    ObjectiveId,
    PlayerSide,
    RoundPhase,
    TacticalCommandType,
)
from app.domain.unit_stats import RULESET_VERSION

MAX_ROUNDS: int = 5
WINS_TO_WIN_MATCH: int = 3


@dataclass(frozen=True)
class Player:
    """Domain identity representation of a Gridfront participant."""

    public_id: str
    display_name: str
    mmr: int = 1000
    is_bot: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "public_id": self.public_id,
            "display_name": self.display_name,
            "mmr": self.mmr,
            "is_bot": self.is_bot,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Player":
        return cls(
            public_id=str(data["public_id"]),
            display_name=str(data["display_name"]),
            mmr=int(data.get("mmr", 1000)),
            is_bot=bool(data.get("is_bot", False)),
        )


@dataclass
class PlayerState:
    """Mutable per-match and per-round state for one player slot."""

    player: Player
    side: PlayerSide
    round_wins: int = 0
    deployments_used: int = 0
    rerolls_remaining: int = 1
    selected_command: TacticalCommandType = TacticalCommandType.OVERDRIVE
    selected_command_target: ObjectiveId | None = None
    command_used_in_round: bool = False
    locked: bool = False
    connected: bool = True
    objective_points: int = 0
    match_units_purchased: int = 0
    match_merges_performed: int = 0

    @property
    def player_id(self) -> str:
        return self.player.public_id

    def reset_for_round(self) -> None:
        """Reset per-round planning and battle tracking at the start of a new round."""
        self.deployments_used = 0
        self.rerolls_remaining = 1
        self.selected_command = TacticalCommandType.OVERDRIVE
        self.selected_command_target = None
        self.command_used_in_round = False
        self.locked = False
        self.objective_points = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "player": self.player.to_dict(),
            "side": self.side.value,
            "round_wins": self.round_wins,
            "deployments_used": self.deployments_used,
            "rerolls_remaining": self.rerolls_remaining,
            "selected_command": self.selected_command.value,
            "selected_command_target": (
                self.selected_command_target.value
                if self.selected_command_target is not None
                else None
            ),
            "command_used_in_round": self.command_used_in_round,
            "locked": self.locked,
            "connected": self.connected,
            "objective_points": self.objective_points,
            "match_units_purchased": self.match_units_purchased,
            "match_merges_performed": self.match_merges_performed,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PlayerState":
        target_raw = data.get("selected_command_target")
        return cls(
            player=Player.from_dict(data["player"]),
            side=PlayerSide(data["side"]),
            round_wins=int(data.get("round_wins", 0)),
            deployments_used=int(data.get("deployments_used", 0)),
            rerolls_remaining=int(data.get("rerolls_remaining", 1)),
            selected_command=TacticalCommandType(
                data.get("selected_command", TacticalCommandType.OVERDRIVE.value)
            ),
            selected_command_target=(
                ObjectiveId(target_raw) if target_raw is not None else None
            ),
            command_used_in_round=bool(data.get("command_used_in_round", False)),
            locked=bool(data.get("locked", False)),
            connected=bool(data.get("connected", True)),
            objective_points=int(data.get("objective_points", 0)),
            match_units_purchased=int(data.get("match_units_purchased", 0)),
            match_merges_performed=int(data.get("match_merges_performed", 0)),
        )


@dataclass
class RoundState:
    """Serializable state of a single round on a fresh 37-cell board."""

    round_number: int
    phase: RoundPhase = RoundPhase.PLANNING
    board: HexBoard = field(default_factory=HexBoard)
    current_tick: int = 0
    winner_side: PlayerSide | None = None
    objective_scores: dict[PlayerSide, int] = field(
        default_factory=lambda: {PlayerSide.A: 0, PlayerSide.B: 0}
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "round_number": self.round_number,
            "phase": self.phase.value,
            "board": self.board.to_dict(),
            "current_tick": self.current_tick,
            "winner_side": self.winner_side.value if self.winner_side is not None else None,
            "objective_scores": {
                side.value: score for side, score in self.objective_scores.items()
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RoundState":
        winner_raw = data.get("winner_side")
        scores_raw = data.get("objective_scores", {})
        return cls(
            round_number=int(data["round_number"]),
            phase=RoundPhase(data["phase"]),
            board=HexBoard.from_dict(data["board"]),
            current_tick=int(data.get("current_tick", 0)),
            winner_side=PlayerSide(winner_raw) if winner_raw is not None else None,
            objective_scores={
                PlayerSide.A: int(scores_raw.get("A", 0)),
                PlayerSide.B: int(scores_raw.get("B", 0)),
            },
        )


@dataclass
class Round:
    """Domain entity wrapping a single Gridfront match round."""

    state: RoundState

    @classmethod
    def create(cls, round_number: int, previous_board: HexBoard | None = None) -> "Round":
        if round_number < 1 or round_number > MAX_ROUNDS:
            raise ValueError(f"round_number must be between 1 and {MAX_ROUNDS}.")
        next_board = HexBoard()
        if previous_board is not None:
            for unit in previous_board.units_for_side(PlayerSide.A) + previous_board.units_for_side(
                PlayerSide.B
            ):
                if unit.position is not None:
                    next_board.place_unit(unit.clone_full_hp(), unit.position)
        return cls(state=RoundState(round_number=round_number, board=next_board))


@dataclass
class MatchState:
    """Serializable authoritative match state."""

    match_id: str
    mode: MatchMode
    players: dict[PlayerSide, PlayerState]
    status: MatchStatus = MatchStatus.CREATED
    ruleset_version: str = RULESET_VERSION
    current_round_number: int = 1
    rounds: list[RoundState] = field(default_factory=list)
    winner_side: PlayerSide | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "match_id": self.match_id,
            "mode": self.mode.value,
            "status": self.status.value,
            "ruleset_version": self.ruleset_version,
            "current_round_number": self.current_round_number,
            "players": {side.value: ps.to_dict() for side, ps in self.players.items()},
            "rounds": [r.to_dict() for r in self.rounds],
            "winner_side": self.winner_side.value if self.winner_side is not None else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MatchState":
        winner_raw = data.get("winner_side")
        players_raw = data["players"]
        return cls(
            match_id=str(data["match_id"]),
            mode=MatchMode(data["mode"]),
            status=MatchStatus(data["status"]),
            ruleset_version=str(data.get("ruleset_version", RULESET_VERSION)),
            current_round_number=int(data.get("current_round_number", 1)),
            players={
                PlayerSide.A: PlayerState.from_dict(players_raw["A"]),
                PlayerSide.B: PlayerState.from_dict(players_raw["B"]),
            },
            rounds=[RoundState.from_dict(r) for r in data.get("rounds", [])],
            winner_side=PlayerSide(winner_raw) if winner_raw is not None else None,
        )


class Match:
    """Aggregate domain model for a 1v1 Gridfront match."""

    def __init__(self, state: MatchState) -> None:
        self.state = state

    @classmethod
    def create(
        cls,
        match_id: str,
        mode: MatchMode,
        player_a: Player,
        player_b: Player,
    ) -> "Match":
        """Create a new match initialized at Round 1 Planning."""
        if player_a.public_id == player_b.public_id:
            raise ValueError("Match requires two distinct players.")
        players = {
            PlayerSide.A: PlayerState(player=player_a, side=PlayerSide.A),
            PlayerSide.B: PlayerState(player=player_b, side=PlayerSide.B),
        }
        round_one = Round.create(1).state
        state = MatchState(
            match_id=match_id,
            mode=mode,
            players=players,
            status=MatchStatus.IN_PROGRESS,
            current_round_number=1,
            rounds=[round_one],
        )
        return cls(state=state)

    @property
    def current_round(self) -> RoundState:
        return self.state.rounds[self.state.current_round_number - 1]

    def get_player_state(self, player_id: str) -> PlayerState:
        """Resolve a participant's PlayerState or raise PermissionError."""
        for player_state in self.state.players.values():
            if player_state.player_id == player_id:
                return player_state
        raise PermissionError(
            f"Player '{player_id}' is not a participant in match '{self.state.match_id}'."
        )

    def to_dict(self) -> dict[str, Any]:
        return self.state.to_dict()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Match":
        return cls(state=MatchState.from_dict(data))
