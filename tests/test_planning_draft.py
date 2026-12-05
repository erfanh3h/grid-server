"""Tests for deterministic server-side drafting and rerolls (PROMPT 3)."""

import pytest

from app.domain import HexCoordinate, Match, MatchMode, Player, PlayerSide
from app.services import (
    DRAFT_OFFER_SIZE,
    MAX_DEPLOYMENTS_PER_ROUND,
    DraftService,
    PlanningPhaseService,
    PlanningValidationError,
)


def _make_match() -> Match:
    pa = Player(public_id="player_a", display_name="Alpha")
    pb = Player(public_id="player_b", display_name="Beta")
    return Match.create("match-draft-1", MatchMode.CASUAL, pa, pb)


def test_deterministic_draft_generation_same_seed_same_offers() -> None:
    svc = DraftService()
    for slot in range(1, MAX_DEPLOYMENTS_PER_ROUND + 1):
        offer1 = svc.generate_offer("seed-xyz", 1, PlayerSide.A, slot, reroll_index=0)
        offer2 = svc.generate_offer("seed-xyz", 1, PlayerSide.A, slot, reroll_index=0)
        assert offer1 == offer2
        assert len(offer1.options) == DRAFT_OFFER_SIZE
        assert len(set(offer1.options)) == DRAFT_OFFER_SIZE  # Three distinct options


def test_player_a_and_b_receive_independent_offers() -> None:
    svc = DraftService()
    offers_a = [
        svc.generate_offer("seed-shared", 1, PlayerSide.A, s)
        for s in range(1, MAX_DEPLOYMENTS_PER_ROUND + 1)
    ]
    offers_b = [
        svc.generate_offer("seed-shared", 1, PlayerSide.B, s)
        for s in range(1, MAX_DEPLOYMENTS_PER_ROUND + 1)
    ]
    assert offers_a != offers_b


def test_three_selections_per_player_and_completion() -> None:
    match = _make_match()
    planning = PlanningPhaseService()
    session = planning.start_planning(match, "seed-3-units")

    deploy_coords_a = [
        HexCoordinate(-1, -2),
        HexCoordinate(-2, -2),
        HexCoordinate(-3, -2),
    ]
    for idx, coord in enumerate(deploy_coords_a):
        unit, next_offer = planning.deploy_unit(match, session, "player_a", 0, coord)
        assert unit.owner_id == "player_a"
        if idx < MAX_DEPLOYMENTS_PER_ROUND - 1:
            assert next_offer is not None
            assert next_offer.slot_index == idx + 2
            assert len(set(next_offer.options)) == 3
        else:
            assert next_offer is None

    # Attempting a 4th deployment in the same round must fail
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.deploy_unit(match, session, "player_a", 0, HexCoordinate(-1, -3))
    assert exc_info.value.code == "MAX_DEPLOYMENTS_REACHED"


def test_one_reroll_per_round_and_invalid_reroll_rejection() -> None:
    match = _make_match()
    planning = PlanningPhaseService()
    session = planning.start_planning(match, "seed-reroll")

    first_offer = session.active_offers[PlayerSide.A]
    assert first_offer is not None

    rerolled_offer = planning.reroll_draft(match, session, "player_a")
    assert rerolled_offer.slot_index == first_offer.slot_index
    assert rerolled_offer.reroll_index == 1
    assert len(set(rerolled_offer.options)) == 3
    assert rerolled_offer.options != first_offer.options
    assert match.get_player_state("player_a").rerolls_remaining == 0

    # Second reroll in the same round is rejected
    with pytest.raises(PlanningValidationError) as exc_info:
        planning.reroll_draft(match, session, "player_a")
    assert exc_info.value.code == "NO_REROLLS_REMAINING"

    # Player B still has their own independent reroll
    assert match.get_player_state("player_b").rerolls_remaining == 1
    rerolled_b = planning.reroll_draft(match, session, "player_b")
    assert rerolled_b.reroll_index == 1


def test_invalid_draft_selection_index_rejected() -> None:
    match = _make_match()
    planning = PlanningPhaseService()
    session = planning.start_planning(match, "seed-bad-choice")

    for bad_idx in (-1, 3, 99):
        with pytest.raises(PlanningValidationError) as exc_info:
            planning.deploy_unit(match, session, "player_a", bad_idx, HexCoordinate(0, -2))
        assert exc_info.value.code == "INVALID_DRAFT_CHOICE"

    with pytest.raises(PlanningValidationError) as exc_info:
        planning.deploy_unit(match, session, "player_a", True, HexCoordinate(0, -2))  # type: ignore[arg-type]
    assert exc_info.value.code == "INVALID_DRAFT_CHOICE"
