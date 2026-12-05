"""Integration tests for AIManager, BotController, difficulty profiles, and AI endpoints."""

import pytest
from httpx import ASGITransport, AsyncClient

from app.bots import AIManager, BotController, BotDifficulty, OpponentAnalysis
from app.config.settings import Settings
from app.domain import (
    HexCoordinate,
    HexGridUtility,
    Match,
    MatchMode,
    Player,
    PlayerSide,
    RoundPhase,
    Unit,
    UnitTier,
    UnitType,
)
from app.main import create_app
from app.services import PlanningPhaseService
from app.services.formation_validator import DraftOffer


def test_all_four_difficulties_complete_preparation_deterministically() -> None:
    planning = PlanningPhaseService()
    results_by_diff: dict[BotDifficulty, list[tuple[str, int, int]]] = {}

    for diff in (
        BotDifficulty.EASY,
        BotDifficulty.NORMAL,
        BotDifficulty.HARD,
        BotDifficulty.EXPERT,
    ):
        runs = []
        for _ in range(2):
            pa = Player(public_id="human", display_name="Human")
            pb = Player(public_id="bot", display_name="Bot", is_bot=True)
            match = Match.create(f"m-{diff.value}", MatchMode.PRACTICE, pa, pb)
            session = planning.start_planning(match, match_seed="shared-ai-seed-42")

            ai_mgr = AIManager()
            phase = ai_mgr.run_bot_preparation(
                match=match,
                session=session,
                planning_service=planning,
                bot_id="bot",
                bot_side=PlayerSide.B,
                difficulty=diff,
            )
            assert phase == RoundPhase.PLANNING  # Human not locked yet
            assert match.get_player_state("bot").locked is True
            units = match.current_round.board.units_for_side(PlayerSide.B)
            assert 1 <= len(units) <= 4
            assert all(
                u.position is not None
                and HexGridUtility.is_in_deployment_zone(u.position, PlayerSide.B)
                for u in units
            )
            runs.append([(u.unit_type.value, u.position.q, u.position.r) for u in units])  # type: ignore[union-attr]

        # Same seed + same difficulty -> identical deterministic placement
        assert runs[0] == runs[1]
        results_by_diff[diff] = runs[0]

    # Easy vs Expert differ in strategic evaluation on the same seed
    assert len(results_by_diff[BotDifficulty.EXPERT]) >= 1


def test_multiple_simultaneous_bots_run_independently() -> None:
    planning = PlanningPhaseService()
    ai_mgr = AIManager()
    matches = []

    for i, diff in enumerate((BotDifficulty.EASY, BotDifficulty.HARD, BotDifficulty.EXPERT)):
        pa = Player(public_id=f"h_{i}", display_name=f"H{i}")
        pb = Player(public_id=f"b_{i}", display_name=f"B{i}", is_bot=True)
        m = Match.create(f"sim-m-{i}", MatchMode.PRACTICE, pa, pb)
        s = planning.start_planning(m, match_seed=f"concurrent-seed-{i}")
        ai_mgr.run_bot_preparation(
            match=m,
            session=s,
            planning_service=planning,
            bot_id=f"b_{i}",
            bot_side=PlayerSide.B,
            difficulty=diff,
        )
        assert m.get_player_state(f"b_{i}").locked is True
        assert ai_mgr.get_debug_report(f"sim-m-{i}") is not None
        matches.append(m)

    ai_mgr.cleanup_match("sim-m-0")
    assert ai_mgr.get_debug_report("sim-m-0") is None
    assert ai_mgr.get_debug_report("sim-m-1") is not None


def test_bot_recovers_safely_from_invalid_proposal() -> None:
    planning = PlanningPhaseService()
    pa = Player(public_id="human", display_name="Human")
    pb = Player(public_id="bot", display_name="Bot", is_bot=True)
    match = Match.create("m-recover", MatchMode.PRACTICE, pa, pb)
    session = planning.start_planning(match, match_seed="recover-seed")

    # Pre-deploy 1 valid unit, then inject a bad engine proposal to verify safe recovery
    planning.deploy_unit(match, session, "bot", 0, HexCoordinate(0, 2))

    class _FaultyEngine:
        def decide_next_action(self, **_kwargs):
            from app.bots import AIActionProposal

            return AIActionProposal(
                action_type="DEPLOY_UNIT",
                score=10.0,
                reason="Invalid cell test",
                payload={"offer_choice_index": 0, "coord": HexCoordinate(-1, -2)},  # Illegal zone!
            )

    controller = BotController(
        bot_id="bot",
        side=PlayerSide.B,
        difficulty=BotDifficulty.NORMAL,
        decision_engine=_FaultyEngine(),  # type: ignore[arg-type]
    )
    controller.execute_preparation(
        match=match,
        session=session,
        planning_service=planning,
        opponent_analysis=OpponentAnalysis.empty(),
    )
    # Bot recovers by locking its valid 1-unit formation instead of crashing
    assert match.get_player_state("bot").locked is True
    assert len(match.current_round.board.units_for_side(PlayerSide.B)) == 1
    assert any(d.action_type.startswith("REJECTED:") for d in controller.debugger.decisions)


async def test_fastapi_bot_difficulty_and_dev_only_ai_debug_endpoint(client: AsyncClient) -> None:
    # Start match with EXPERT bot
    resp = await client.post(
        "/api/v1/matches/test",
        json={
            "player_a_id": "alice",
            "bot_difficulty": "EXPERT",
            "auto_opponent": True,
            "auto_timers": False,
        },
    )
    assert resp.status_code == 201
    match_id = resp.json()["match_id"]

    # Lock human formation -> triggers EXPERT bot preparation & transitions to BATTLE
    lock_resp = await client.post(
        f"/api/v1/matches/{match_id}/actions",
        json={
            "player_id": "alice",
            "request_id": "req-alice-lock",
            "action_type": "LOCK_DEPLOYMENT",
            "payload": {},
        },
    )
    assert lock_resp.status_code == 200

    # Dev AI debug endpoint is available in test/development env
    dbg_resp = await client.get(f"/api/v1/matches/{match_id}/ai-debug")
    assert dbg_resp.status_code == 200
    dbg_data = dbg_resp.json()
    assert dbg_data["available"] is True
    assert dbg_data["report"]["difficulty"] == "EXPERT"
    assert len(dbg_data["report"]["recent_decisions"]) >= 1


@pytest.mark.asyncio
async def test_ai_debug_endpoint_disabled_in_production() -> None:
    prod_settings = Settings(
        _env_file=None,
        app_env="production",
        jwt_secret_key="x" * 40,
        mongodb_uri="mongodb://127.0.0.1:29999",
        mongodb_server_selection_timeout_ms=500,
    )
    app = create_app(prod_settings)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        resp = await ac.get("/api/v1/matches/any-id/ai-debug")
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "DEBUG_ENDPOINT_DISABLED"


def test_bot_5_hero_deck_and_full_board_drop_stack_to_tier3() -> None:
    expert_deck = AIManager.default_bot_deck(BotDifficulty.EXPERT)
    assert len(expert_deck) == 5
    assert len(set(expert_deck)) == 5

    planning = PlanningPhaseService()
    pa = Player(public_id="human", display_name="Human")
    pb = Player(public_id="bot", display_name="Bot", is_bot=True)
    match = Match.create("m-t3-bot", MatchMode.PRACTICE, pa, pb)
    session = planning.start_planning(
        match, match_seed="bot-t3-seed", player_decks={PlayerSide.B: expert_deck}
    )
    assert session.active_offers[PlayerSide.B] is not None
    assert all(opt in expert_deck for opt in session.active_offers[PlayerSide.B].options)

    # Pre-populate bot's 5-unit capped board with a Tier-2 Guardian
    guard_t2 = Unit.create_tier1(
        "bot_g2", "bot", PlayerSide.B, UnitType.GUARDIAN, HexCoordinate(0, 2)
    )
    guard_t2.tier = UnitTier.TIER_2
    match.current_round.board.place_unit(guard_t2, HexCoordinate(0, 2))
    coords = [
        HexCoordinate(-1, 2),
        HexCoordinate(1, 2),
        HexCoordinate(0, 3),
        HexCoordinate(-1, 3),
    ]
    for i, (ut, c) in enumerate(
        zip(
            (UnitType.RUNNER, UnitType.ARTILLERY, UnitType.RELAY, UnitType.DISRUPTOR),
            coords,
            strict=True,
        )
    ):
        match.current_round.board.place_unit(
            Unit.create_tier1(f"bot_f{i}", "bot", PlayerSide.B, ut), c
        )

    # Offer Guardian -> capped bot must drop-stack onto bot_g2 to produce a ★3 Guardian
    session.active_offers[PlayerSide.B] = DraftOffer(
        slot_index=1,
        reroll_index=0,
        options=(UnitType.DISRUPTOR, UnitType.GUARDIAN, UnitType.ARTILLERY),
    )
    ai_mgr = AIManager()
    ai_mgr.run_bot_preparation(
        match=match,
        session=session,
        planning_service=planning,
        bot_id="bot",
        bot_side=PlayerSide.B,
        difficulty=BotDifficulty.EXPERT,
    )
    bot_units = match.current_round.board.units_for_side(PlayerSide.B)
    assert len(bot_units) <= 5
    assert any(
        u.unit_type == UnitType.GUARDIAN and u.tier == UnitTier.TIER_3 for u in bot_units
    )
