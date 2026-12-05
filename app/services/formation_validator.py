"""Planning-phase state containers, validation errors, and centralized rules."""

from dataclasses import dataclass, field
from typing import Any

from app.domain import (
    FP_SCALE,
    HexCoordinate,
    HexGridUtility,
    Match,
    ObjectiveId,
    PlayerSide,
    RoundPhase,
    TacticalCommandType,
    Unit,
    UnitSpecialization,
    UnitTier,
    UnitType,
)

MAX_DEPLOYMENTS_PER_ROUND: int = 3
MAX_BOARD_UNITS: int = 5
DRAFT_OFFER_SIZE: int = 3
MAX_REROLLS_PER_ROUND: int = 1


class PlanningValidationError(ValueError):
    """Structured domain validation error for planning-phase actions."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class DraftOffer:
    """Three distinct unit choices offered to one player for a single draft slot."""

    slot_index: int
    reroll_index: int
    options: tuple[UnitType, UnitType, UnitType]

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot_index": self.slot_index,
            "reroll_index": self.reroll_index,
            "options": [opt.value for opt in self.options],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DraftOffer":
        opts = tuple(UnitType(v) for v in data["options"])
        if len(opts) != DRAFT_OFFER_SIZE:
            raise ValueError("DraftOffer must contain exactly 3 options.")
        return cls(
            slot_index=int(data["slot_index"]),
            reroll_index=int(data["reroll_index"]),
            options=(opts[0], opts[1], opts[2]),
        )


@dataclass
class PlanningEvent:
    """Recorded authoritative planning-phase action."""

    sequence: int
    round_number: int
    event_type: str
    player_side: PlayerSide | None
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "round_number": self.round_number,
            "event_type": self.event_type,
            "player_side": self.player_side.value if self.player_side is not None else None,
            "payload": self.payload,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PlanningEvent":
        side_raw = data.get("player_side")
        return cls(
            sequence=int(data["sequence"]),
            round_number=int(data["round_number"]),
            event_type=str(data["event_type"]),
            player_side=PlayerSide(side_raw) if side_raw is not None else None,
            payload=dict(data.get("payload", {})),
        )


@dataclass
class PlanningSessionState:
    """Server-side authoritative planning state for a match round."""

    match_seed: str
    active_offers: dict[PlayerSide, DraftOffer | None] = field(default_factory=dict)
    reroll_counts: dict[PlayerSide, int] = field(
        default_factory=lambda: {PlayerSide.A: 0, PlayerSide.B: 0}
    )
    merge_counter: dict[PlayerSide, int] = field(
        default_factory=lambda: {PlayerSide.A: 0, PlayerSide.B: 0}
    )
    player_decks: dict[PlayerSide, tuple[UnitType, ...]] = field(default_factory=dict)
    events: list[PlanningEvent] = field(default_factory=list)
    next_event_seq: int = 1
    round_resolution_reason: str | None = None

    def record_event(
        self,
        round_number: int,
        event_type: str,
        player_side: PlayerSide | None,
        payload: dict[str, Any] | None = None,
    ) -> PlanningEvent:
        event = PlanningEvent(
            sequence=self.next_event_seq,
            round_number=round_number,
            event_type=event_type,
            player_side=player_side,
            payload=payload or {},
        )
        self.next_event_seq += 1
        self.events.append(event)
        return event

    def to_dict(self) -> dict[str, Any]:
        return {
            "match_seed": self.match_seed,
            "active_offers": {
                side.value: (offer.to_dict() if offer is not None else None)
                for side, offer in self.active_offers.items()
            },
            "reroll_counts": {side.value: count for side, count in self.reroll_counts.items()},
            "merge_counter": {side.value: count for side, count in self.merge_counter.items()},
            "player_decks": {
                side.value: [ut.value for ut in deck]
                for side, deck in self.player_decks.items()
            },
            "events": [e.to_dict() for e in self.events],
            "next_event_seq": self.next_event_seq,
            "round_resolution_reason": self.round_resolution_reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PlanningSessionState":
        offers_raw = data.get("active_offers", {})
        rerolls_raw = data.get("reroll_counts", {})
        merges_raw = data.get("merge_counter", {})
        return cls(
            match_seed=str(data["match_seed"]),
            active_offers={
                PlayerSide(side_k): (
                    DraftOffer.from_dict(offer_v) if offer_v is not None else None
                )
                for side_k, offer_v in offers_raw.items()
            },
            reroll_counts={
                PlayerSide.A: int(rerolls_raw.get("A", 0)),
                PlayerSide.B: int(rerolls_raw.get("B", 0)),
            },
            merge_counter={
                PlayerSide.A: int(merges_raw.get("A", 0)),
                PlayerSide.B: int(merges_raw.get("B", 0)),
            },
            player_decks={
                PlayerSide(side_k): tuple(UnitType(u) for u in deck_v)
                for side_k, deck_v in data.get("player_decks", {}).items()
                if deck_v
            },
            events=[PlanningEvent.from_dict(e) for e in data.get("events", [])],
            next_event_seq=int(data.get("next_event_seq", 1)),
            round_resolution_reason=data.get("round_resolution_reason"),
        )


def round_half_up(numerator: int, denominator: int) -> int:
    """Deterministic positive integer half-up rounding."""
    if denominator <= 0:
        raise ValueError("denominator must be positive.")
    return (numerator + denominator // 2) // denominator


class FormationValidator:
    """Centralized validation rules for drafting, deployment, repositioning, and stack-merging."""

    @staticmethod
    def require_planning_and_unlocked(match: Match, player_id: str):
        """Ensure round is in PLANNING and the requesting participant is unlocked."""
        round_state = match.current_round
        if round_state.phase != RoundPhase.PLANNING:
            raise PlanningValidationError(
                "INVALID_PHASE",
                f"Action requires PLANNING phase, current phase is {round_state.phase.value}.",
            )
        try:
            player_state = match.get_player_state(player_id)
        except PermissionError as exc:
            raise PlanningValidationError("NOT_PARTICIPANT", str(exc)) from exc

        if player_state.locked:
            raise PlanningValidationError(
                "FORMATION_LOCKED",
                "Formation is already locked for this round.",
            )
        return round_state, player_state

    @staticmethod
    def validate_deployment_target(
        match: Match,
        player_side: PlayerSide,
        coord: HexCoordinate,
        *,
        allow_stack_unit_type: UnitType | None = None,
    ) -> Unit | None:
        """Validate deployment cell, squad cap, or drop-to-stack eligibility.

        Returns existing Unit if this placement is a valid stack-upgrade, or None for empty cell.
        """
        if not HexGridUtility.is_valid(coord):
            raise PlanningValidationError(
                "INVALID_COORDINATE",
                f"Coordinate ({coord.q}, {coord.r}) is outside the 9x9 hex board.",
            )
        if not HexGridUtility.is_in_deployment_zone(coord, player_side):
            raise PlanningValidationError(
                "OUTSIDE_DEPLOYMENT_ZONE",
                f"Hex ({coord.q}, {coord.r}) is outside Player {player_side.value} sectors.",
            )

        board = match.current_round.board
        occupant = (
            board.get_unit_at_for_side(coord, player_side)
            if HexGridUtility.is_common_zone(coord)
            else board.get_unit_at(coord)
        )
        if occupant is not None:
            if (
                allow_stack_unit_type is not None
                and occupant.owner_side == player_side
                and occupant.unit_type == allow_stack_unit_type
            ):
                if int(occupant.tier) >= int(UnitTier.TIER_3):
                    raise PlanningValidationError(
                        "MAX_TIER_REACHED",
                        f"Unit '{occupant.unit_id}' is already at maximum rank (Tier 3).",
                    )
                return occupant
            raise PlanningValidationError(
                "CELL_OCCUPIED",
                f"Hex ({coord.q}, {coord.r}) is already occupied.",
            )

        if len(board.units_for_side(player_side)) >= MAX_BOARD_UNITS:
            raise PlanningValidationError(
                "MAX_BOARD_UNITS_REACHED",
                (
                    f"Board squad is full ({MAX_BOARD_UNITS}/{MAX_BOARD_UNITS}); "
                    "drop on a matching unit to rank up."
                ),
            )
        return None

    @staticmethod
    def validate_unit_ownership(match: Match, player_id: str, unit_id: str) -> Unit:
        """Fetch unit from current board and verify ownership."""
        unit = match.current_round.board.get_unit(unit_id)
        if unit is None:
            raise PlanningValidationError("UNIT_NOT_FOUND", f"Unit '{unit_id}' is not on board.")
        if not unit.validate_owner(player_id):
            raise PlanningValidationError(
                "UNIT_NOT_OWNED",
                f"Player '{player_id}' does not own unit '{unit_id}'.",
            )
        return unit

    @staticmethod
    def validate_merge_request(
        match: Match,
        player_id: str,
        unit_a_id: str,
        unit_b_id: str,
        specialization: UnitSpecialization,
        survivor_cell: HexCoordinate,
    ) -> tuple[Unit, Unit]:
        """Validate rules for stack-merging two identical same-tier units (Tier 1->2 or 2->3)."""
        if unit_a_id == unit_b_id:
            raise PlanningValidationError("SAME_UNIT", "Cannot merge a unit with itself.")
        if specialization not in (
            UnitSpecialization.NONE,
            UnitSpecialization.OFFENSIVE,
            UnitSpecialization.DEFENSIVE,
        ):
            raise PlanningValidationError(
                "INVALID_SPECIALIZATION",
                "Invalid merge specialization.",
            )

        unit_a = FormationValidator.validate_unit_ownership(match, player_id, unit_a_id)
        unit_b = FormationValidator.validate_unit_ownership(match, player_id, unit_b_id)

        if unit_a.unit_type != unit_b.unit_type:
            raise PlanningValidationError(
                "UNIT_TYPE_MISMATCH",
                "Merged units must have the same unit type.",
            )
        if unit_a.tier != unit_b.tier:
            raise PlanningValidationError(
                "TIER_MISMATCH",
                "Merged units must have the same star tier.",
            )
        if int(unit_a.tier) >= int(UnitTier.TIER_3):
            raise PlanningValidationError(
                "INVALID_TIER",
                "Tier-3 is already the maximum star rank.",
            )
        if unit_a.position is None or unit_b.position is None:
            raise PlanningValidationError("UNIT_UNPLACED", "Both units must be placed on board.")
        if survivor_cell not in (unit_a.position, unit_b.position):
            raise PlanningValidationError(
                "INVALID_SURVIVOR_CELL",
                "Survivor cell must be one of the two original unit positions.",
            )
        return unit_a, unit_b

    @staticmethod
    def validate_command_selection(
        command_type: TacticalCommandType,
        target_objective: ObjectiveId | None,
    ) -> ObjectiveId | None:
        """Validate tactical command and objective target compatibility."""
        if command_type in (TacticalCommandType.FOCUS_FIRE, TacticalCommandType.FORTIFY):
            if target_objective is None:
                raise PlanningValidationError(
                    "MISSING_COMMAND_TARGET",
                    f"{command_type.value} requires a target objective (LEFT, CENTER, or RIGHT).",
                )
            return target_objective
        return None


__all__ = [
    "DRAFT_OFFER_SIZE",
    "FP_SCALE",
    "DraftOffer",
    "FormationValidator",
    "MAX_BOARD_UNITS",
    "MAX_DEPLOYMENTS_PER_ROUND",
    "MAX_REROLLS_PER_ROUND",
    "PlanningEvent",
    "PlanningSessionState",
    "PlanningValidationError",
    "round_half_up",
]
