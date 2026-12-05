"""Strict server-authoritative action validation for multiplayer matches."""

from typing import Any

from app.domain import HexCoordinate, ObjectiveId, TacticalCommandType, UnitSpecialization
from app.multiplayer.state_manager import MatchLifecycleState
from app.services.formation_validator import PlanningValidationError

_FORBIDDEN_FIELDS = frozenset(
    {"damage", "hp", "current_hp", "winner", "winner_side", "victory", "currency", "mmr"}
)
_FORBIDDEN_ACTIONS = frozenset({"APPLY_DAMAGE", "DECLARE_VICTORY", "SET_HP", "GRANT_CURRENCY"})


class ActionValidationError(ValueError):
    """Structured rejection raised by MatchActionHandler."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class MatchActionHandler:
    """Validates untrusted client actions before mutating authoritative MatchInstance state."""

    @staticmethod
    def validate_envelope(
        *,
        instance: Any,
        player_id: str,
        msg_match_id: str | None,
        request_id: str,
        action_type: str,
        payload: dict[str, Any],
        action_seq: int | None = None,
    ) -> None:
        if msg_match_id is not None and msg_match_id != instance.match_id:
            raise ActionValidationError(
                "CROSS_MATCH_REQUEST",
                f"Action targets match '{msg_match_id}' instead of '{instance.match_id}'.",
                403,
            )

        if not instance.is_participant(player_id):
            raise ActionValidationError(
                "UNAUTHORIZED_PLAYER",
                f"Player '{player_id}' is not a participant in match '{instance.match_id}'.",
                403,
            )

        if not request_id:
            raise ActionValidationError("MISSING_REQUEST_ID", "request_id is required.", 400)

        if request_id in instance.seen_request_ids:
            raise ActionValidationError(
                "DUPLICATE_REQUEST",
                f"Duplicate request_id '{request_id}' rejected.",
                409,
            )

        if not isinstance(payload, dict):
            raise ActionValidationError(
                "INVALID_PAYLOAD",
                "Action payload must be a JSON object.",
                400,
            )
        if action_type in _FORBIDDEN_ACTIONS or any(k in payload for k in _FORBIDDEN_FIELDS):
            raise ActionValidationError(
                "FORBIDDEN_CLIENT_AUTHORITY",
                "Clients cannot submit fabricated damage, health, currency, or victory results.",
                403,
            )

        if action_seq is not None:
            last_seq = instance.last_action_seq.get(player_id, 0)
            if action_seq <= last_seq:
                raise ActionValidationError(
                    "STALE_ACTION",
                    f"Action sequence {action_seq} is stale (last={last_seq}).",
                    409,
                )

    @staticmethod
    def execute_planning_action(
        *,
        instance: Any,
        player_id: str,
        action_type: str,
        payload: dict[str, Any],
    ) -> str:
        """Execute validated planning or round-advance action on MatchInstance."""
        planning = instance.planning_service
        match = instance.match
        ps_session = instance.planning_session
        lifecycle = instance.state_manager.state

        if action_type == "NEXT_ROUND":
            if lifecycle != MatchLifecycleState.ROUND_RESULT:
                raise ActionValidationError(
                    "INVALID_PHASE",
                    f"NEXT_ROUND requires ROUND_RESULT, got {lifecycle.value}.",
                )
            return "NEXT_ROUND"

        if lifecycle != MatchLifecycleState.PREPARATION:
            raise ActionValidationError(
                "INVALID_PHASE",
                f"Action '{action_type}' requires PREPARATION phase, got {lifecycle.value}.",
            )

        try:
            if action_type == "DEPLOY_UNIT":
                planning.deploy_unit(
                    match,
                    ps_session,
                    player_id,
                    int(payload["offer_choice_index"]),
                    HexCoordinate(int(payload["q"]), int(payload["r"])),
                )
                return "DEPLOY_UNIT"
            if action_type == "REPOSITION_UNIT":
                planning.reposition_unit(
                    match,
                    ps_session,
                    player_id,
                    str(payload["unit_id"]),
                    HexCoordinate(int(payload["q"]), int(payload["r"])),
                )
                return "REPOSITION_UNIT"
            if action_type == "SWAP_UNITS":
                planning.swap_units(
                    match,
                    ps_session,
                    player_id,
                    str(payload["unit_a_id"]),
                    str(payload["unit_b_id"]),
                )
                return "SWAP_UNITS"
            if action_type == "REROLL_DRAFT":
                planning.reroll_draft(match, ps_session, player_id)
                return "REROLL_DRAFT"
            if action_type == "MERGE_UNITS":
                planning.merge_units(
                    match,
                    ps_session,
                    player_id,
                    str(payload["unit_a_id"]),
                    str(payload["unit_b_id"]),
                    UnitSpecialization(str(payload.get("specialization", "NONE"))),
                    HexCoordinate(int(payload["target_q"]), int(payload["target_r"])),
                )
                return "MERGE_UNITS"
            if action_type == "SELECT_COMMAND":
                target_raw = payload.get("target_objective")
                target = ObjectiveId(str(target_raw)) if target_raw else None
                planning.select_command(
                    match,
                    ps_session,
                    player_id,
                    TacticalCommandType(str(payload["command_type"])),
                    target,
                )
                return "SELECT_COMMAND"
            if action_type == "LOCK_DEPLOYMENT":
                planning.lock_formation(match, ps_session, player_id)
                return "LOCK_DEPLOYMENT"
        except (PlanningValidationError, KeyError, ValueError, TypeError) as exc:
            code = getattr(exc, "code", "INVALID_ACTION_PAYLOAD")
            raise ActionValidationError(code, str(exc), 400) from exc

        raise ActionValidationError("UNKNOWN_ACTION", f"Unsupported action '{action_type}'.", 400)
