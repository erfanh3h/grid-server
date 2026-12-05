"""Tests for complete planning phase lifecycle, commands, locking, hidden info, and forfeits."""

import pytest

from app.domain import (
    HexCoordinate,
    Match,
    MatchMode,
    MatchStatus,
    ObjectiveId,
    Player,
    PlayerSide,
    RoundPhase,
    TacticalCommandType,
    UnitType,
)
from app.services import PlanningPhaseService, PlanningValidationError


def _make_match() -> Match:
    pa = Player(public_id="player_a", display_name="Alpha")
    pb = Player(public_id="player_b", display_name="Beta")
    return Match.create("match-phase-1", MatchMode.CASUAL, pa, pb)


def test_hidden_enemy_formation_during_planning_and_reveal_on_lock() -> None:
    match = _make_match()
    planning = PlanningPhaseService()
    session = planning.start_planning(match, "seed-visibility")

    planning.deploy_unit(match, session, "player_a", 0, HexCoordinate(-1, -2))
    planning.deploy_unit(match, session, "player_b", 0, HexCoordinate(0, 2))

    # During PLANNING, each player sees only their own units
    view_a = planning.get_player_view(match, session, "player_a")
    view_b = planning.get_player_view(match, session, "player_b")
    assert len(view_a["visible_units"]) == 1
    assert view_a["visible_units"][0]["owner_side"] == "A"
    assert len(view_b["visible_units"]) == 1
    assert view_b["visible_units"][0]["owner_side"] == "B"

    # Locking one player keeps phase in PLANNING and blocks further edits for that player
    phase = planning.lock_formation(match, session, "player_a")
    assert phase == RoundPhase.PLANNING
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.deploy_unit(match, session, "player_a", 0, HexCoordinate(-2, -2))
    assert exc_info.value.code == "FORMATION_LOCKED"

    # Locking second player transitions to REVEAL and exposes both formations
    phase = planning.lock_formation(match, session, "player_b")
    assert phase == RoundPhase.REVEAL
    revealed_view_a = planning.get_player_view(match, session, "player_a")
    assert len(revealed_view_a["visible_units"]) == 2


def test_command_selection_validation_and_default_overdrive() -> None:
    match = _make_match()
    planning = PlanningPhaseService()
    session = planning.start_planning(match, "seed-cmd")

    assert match.get_player_state("player_a").selected_command == TacticalCommandType.OVERDRIVE

    with pytest.raises(PlanningValidationError) as exc_info:
        planning.select_command(match, session, "player_a", TacticalCommandType.FOCUS_FIRE, None)
    assert exc_info.value.code == "MISSING_COMMAND_TARGET"

    planning.select_command(
        match, session, "player_a", TacticalCommandType.FORTIFY, ObjectiveId.CENTER
    )
    ps_a = match.get_player_state("player_a")
    assert ps_a.selected_command == TacticalCommandType.FORTIFY
    assert ps_a.selected_command_target == ObjectiveId.CENTER


def test_planning_timeout_preserves_incomplete_formation_and_handles_forfeits() -> None:
    # Incomplete valid formations (1 vs 2) proceed to REVEAL
    match = _make_match()
    planning = PlanningPhaseService()
    session = planning.start_planning(match, "seed-timeout-ok")
    planning.deploy_unit(match, session, "player_a", 0, HexCoordinate(-1, -2))
    planning.deploy_unit(match, session, "player_b", 0, HexCoordinate(0, 2))
    planning.deploy_unit(match, session, "player_b", 0, HexCoordinate(-1, 2))
    phase = planning.handle_planning_timeout(match, session)
    assert phase == RoundPhase.REVEAL
    assert len(match.current_round.board.units) == 3

    # Zero units for Player A -> Player B wins round by forfeit
    match_forfeit = _make_match()
    session_f = planning.start_planning(match_forfeit, "seed-forfeit")
    planning.deploy_unit(match_forfeit, session_f, "player_b", 0, HexCoordinate(0, 2))
    phase_f = planning.handle_planning_timeout(match_forfeit, session_f)
    assert phase_f == RoundPhase.ROUND_END
    assert match_forfeit.current_round.winner_side == PlayerSide.B
    assert match_forfeit.get_player_state("player_b").round_wins == 1

    # Both players zero units -> Round Draw
    match_draw = _make_match()
    session_d = planning.start_planning(match_draw, "seed-draw")
    phase_d = planning.handle_planning_timeout(match_draw, session_d)
    assert phase_d == RoundPhase.ROUND_END
    assert match_draw.current_round.winner_side is None
    assert match_draw.state.status == MatchStatus.IN_PROGRESS


def test_custom_hero_deck_constrains_draft_pool() -> None:
    """Draft offers sample strictly from a player's configured 5-hero Battle Deck."""
    deck = (
        UnitType.RUNNER,
        UnitType.RANGER,
        UnitType.ARTILLERY,
        UnitType.RELAY,
        UnitType.DISRUPTOR,
    )
    match = _make_match()
    planning = PlanningPhaseService()
    session = planning.start_planning(
        match, "seed-custom-deck", player_decks={PlayerSide.A: deck}
    )

    slot1 = session.active_offers[PlayerSide.A]
    assert slot1 is not None
    assert all(opt in deck for opt in slot1.options)

    rerolled = planning.reroll_draft(match, session, "player_a")
    assert all(opt in deck for opt in rerolled.options)

    _, next_offer = planning.deploy_unit(match, session, "player_a", 0, HexCoordinate(-1, -2))
    assert next_offer is not None
    assert all(opt in deck for opt in next_offer.options)


def test_hidden_common_zone_placement_and_reveal_collision_resolution() -> None:
    """Both players can pick the same Common center cell unseen; REVEAL resolves cleanly."""
    match = _make_match()
    planning = PlanningPhaseService()
    session = planning.start_planning(match, "seed-common-collision")

    common_center = HexCoordinate(0, 0)
    ua, _ = planning.deploy_unit(match, session, "player_a", 0, common_center)
    # Player B does not see Player A's hidden Common placement and can also pick (0, 0)
    assert common_center in [
        HexCoordinate.from_dict(c)
        for c in planning.get_player_view(match, session, "player_b")["legal_deployment_cells"]
    ]
    ub, _ = planning.deploy_unit(match, session, "player_b", 0, common_center)

    planning.lock_formation(match, session, "player_a")
    phase = planning.lock_formation(match, session, "player_b")
    assert phase == RoundPhase.REVEAL
    assert ua.position != ub.position
    assert match.current_round.board.get_unit_at(ua.position) is ua
    assert match.current_round.board.get_unit_at(ub.position) is ub
