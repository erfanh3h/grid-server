"""Development-only JSON bridge invoking authoritative PlanningPhaseService for Godot sandbox.

Usage:
  python -m app.services.planning_cli <request_json_path>
Reads a JSON command payload, executes authoritative Python planning logic,
and prints a JSON response containing the updated serialized state and player view.
"""

import json
import sys
from pathlib import Path
from typing import Any

from app.domain import (
    HexCoordinate,
    Match,
    MatchMode,
    ObjectiveId,
    Player,
    PlayerSide,
    TacticalCommandType,
    UnitSpecialization,
)
from app.services.formation_validator import PlanningSessionState, PlanningValidationError
from app.services.planning_phase_service import PlanningPhaseService

_SERVICE = PlanningPhaseService()


def _load_match_and_session(state_data: dict[str, Any]) -> tuple[Match, PlanningSessionState]:
    match = Match.from_dict(state_data["match"])
    session = PlanningSessionState.from_dict(state_data["session"])
    return match, session


def handle_cli_request(payload: dict[str, Any]) -> dict[str, Any]:
    """Execute one authoritative planning command and return JSON-safe result."""
    action = str(payload["action"])
    active_player_id = str(payload.get("player_id", "dev_player_a"))

    if action == "init":
        seed = str(payload.get("seed", "dev-sandbox-seed-1"))
        match_id = str(payload.get("match_id", "dev-sandbox-match"))
        pa = Player(public_id="dev_player_a", display_name="Player A", mmr=1000)
        pb = Player(public_id="dev_player_b", display_name="Player B", mmr=1000)
        match = Match.create(match_id=match_id, mode=MatchMode.PRACTICE, player_a=pa, player_b=pb)
        session = _SERVICE.start_planning(match, match_seed=seed)
        return {
            "ok": True,
            "message": "Initialized new planning round with server seed.",
            "state": {"match": match.to_dict(), "session": session.to_dict()},
            "view": _SERVICE.get_player_view(match, session, active_player_id),
        }

    match, session = _load_match_and_session(payload["state"])
    message = "Action applied."
    try:
        if action == "view":
            message = f"Viewing as {active_player_id}."
        elif action == "deploy":
            unit, _ = _SERVICE.deploy_unit(
                match=match,
                session=session,
                player_id=active_player_id,
                offer_choice_index=int(payload["choice_index"]),
                target_coord=HexCoordinate(int(payload["q"]), int(payload["r"])),
            )
            message = f"Deployed {unit.unit_type.value} at ({unit.position.q}, {unit.position.r})."
        elif action == "reroll":
            _SERVICE.reroll_draft(match=match, session=session, player_id=active_player_id)
            message = "Draft offer rerolled."
        elif action == "reposition":
            unit = _SERVICE.reposition_unit(
                match=match,
                session=session,
                player_id=active_player_id,
                unit_id=str(payload["unit_id"]),
                destination=HexCoordinate(int(payload["q"]), int(payload["r"])),
            )
            message = (
                f"Repositioned {unit.unit_type.value} to "
                f"({unit.position.q}, {unit.position.r})."
            )
        elif action == "merge":
            spec = UnitSpecialization(str(payload["specialization"]))
            merged = _SERVICE.merge_units(
                match=match,
                session=session,
                player_id=active_player_id,
                unit_a_id=str(payload["unit_a_id"]),
                unit_b_id=str(payload["unit_b_id"]),
                specialization=spec,
                survivor_cell=HexCoordinate(int(payload["q"]), int(payload["r"])),
            )
            message = (
                f"Merged into Tier-2 {spec.value} {merged.unit_type.value} "
                f"(HP {merged.current_hp}/{merged.max_hp}, DMG {merged.damage})."
            )
        elif action == "select_command":
            cmd = TacticalCommandType(str(payload["command_type"]))
            target_raw = payload.get("target_objective")
            target = ObjectiveId(str(target_raw)) if target_raw else None
            _SERVICE.select_command(
                match=match,
                session=session,
                player_id=active_player_id,
                command_type=cmd,
                target_objective=target,
            )
            message = f"Selected command {cmd.value}."
        elif action == "lock":
            phase = _SERVICE.lock_formation(
                match=match,
                session=session,
                player_id=active_player_id,
            )
            message = f"Formation locked. Current phase: {phase.value}."
        elif action == "timeout":
            phase = _SERVICE.handle_planning_timeout(match=match, session=session)
            message = f"Planning timer expired. Phase: {phase.value}."
        else:
            return {
                "ok": False,
                "code": "UNKNOWN_ACTION",
                "message": f"Unknown CLI action '{action}'.",
                "state": {"match": match.to_dict(), "session": session.to_dict()},
                "view": _SERVICE.get_player_view(match, session, active_player_id),
            }
    except PlanningValidationError as exc:
        return {
            "ok": False,
            "code": exc.code,
            "message": exc.message,
            "state": {"match": match.to_dict(), "session": session.to_dict()},
            "view": _SERVICE.get_player_view(match, session, active_player_id),
        }

    # Include both sides' views count metadata without leaking hidden units during planning.
    other_side = PlayerSide.B.value if active_player_id == "dev_player_a" else PlayerSide.A.value
    return {
        "ok": True,
        "message": message,
        "state": {"match": match.to_dict(), "session": session.to_dict()},
        "view": _SERVICE.get_player_view(match, session, active_player_id),
        "other_side": other_side,
    }


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        err = {"ok": False, "code": "MISSING_ARG", "message": "Provide request JSON path."}
        print(json.dumps(err))
        return 1
    req_path = Path(argv[1])
    payload = json.loads(req_path.read_text(encoding="utf-8"))
    response = handle_cli_request(payload)
    print(json.dumps(response))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
