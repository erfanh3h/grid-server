"""Unit tests for Economy, Unit, Shop evaluators, MergePlanner, and DeploymentPlanner."""

from app.bots import (
    BotDifficulty,
    DeploymentPlanner,
    EconomyEvaluator,
    FormationPlan,
    FormationStrategy,
    MergePlanner,
    OpponentAnalysis,
    OpponentAnalyzer,
    ShopEvaluator,
    UnitEvaluator,
    get_difficulty_profile,
)
from app.domain import (
    HexBoard,
    HexCoordinate,
    HexGridUtility,
    Match,
    MatchMode,
    ObjectiveId,
    Player,
    PlayerSide,
    TacticalCommandType,
    Unit,
    UnitSpecialization,
    UnitTier,
    UnitType,
    get_unit_definition,
)


def test_economy_affordability_saving_and_reroll_thresholds() -> None:
    econ = EconomyEvaluator()
    hard = get_difficulty_profile(BotDifficulty.HARD)
    easy = get_difficulty_profile(BotDifficulty.EASY)

    assert econ.can_afford(3, 1) is True
    assert econ.can_afford(0, 1) is False

    # Insufficient currency -> save=True, can_afford=False
    dec_broke = econ.evaluate(
        available_currency=0,
        unit_cost=1,
        rerolls_remaining=1,
        best_offer_score=70.0,
        slot_index=1,
        profile=hard,
    )
    assert dec_broke.can_afford is False
    assert dec_broke.should_save is True

    # Low-value offer below reserve threshold triggers saving
    assert econ.should_save(available_currency=2, cost=1, offer_score=40.0, profile=hard) is True
    assert econ.should_save(available_currency=2, cost=1, offer_score=75.0, profile=hard) is False

    # Hard bot spends reroll on weak offer; Easy bot never rerolls
    dec_reroll = econ.evaluate(
        available_currency=3,
        unit_cost=1,
        rerolls_remaining=1,
        best_offer_score=40.0,
        slot_index=2,
        profile=hard,
    )
    assert dec_reroll.should_reroll is True

    dec_easy = econ.evaluate(
        available_currency=3,
        unit_cost=1,
        rerolls_remaining=1,
        best_offer_score=40.0,
        slot_index=2,
        profile=easy,
    )
    assert dec_easy.should_reroll is False


def test_shop_and_unit_evaluation_tiers_synergy_and_merge_potential() -> None:
    unit_eval = UnitEvaluator()
    shop_eval = ShopEvaluator(unit_eval)
    hard = get_difficulty_profile(BotDifficulty.HARD)
    opp = OpponentAnalysis.empty()

    # Higher tier scores higher than Tier 1 for same unit type
    t1 = unit_eval.score_unit(
        UnitType.RANGER, owned_units=[], profile=hard, opponent_analysis=opp, unit_tier=1
    )
    t2 = unit_eval.score_unit(
        UnitType.RANGER, owned_units=[], profile=hard, opponent_analysis=opp, unit_tier=2
    )
    assert t2.total_score > t1.total_score

    # Existing DPS grants Relay synergy bonus
    owned_ranger = Unit.create_tier1(
        "u1", "bot", PlayerSide.B, UnitType.RANGER, position=HexCoordinate(0, 3)
    )
    relay_with_dps = unit_eval.score_unit(
        UnitType.RELAY, owned_units=[owned_ranger], profile=hard, opponent_analysis=opp
    )
    relay_alone = unit_eval.score_unit(
        UnitType.RELAY, owned_units=[], profile=hard, opponent_analysis=opp
    )
    assert relay_with_dps.synergy_bonus > relay_alone.synergy_bonus

    # Owning a Tier-1 Guardian gives Guardian high merge potential bonus in ShopEvaluator
    owned_guard = Unit.create_tier1(
        "g1", "bot", PlayerSide.B, UnitType.GUARDIAN, position=HexCoordinate(0, 2)
    )
    ranked = shop_eval.evaluate_offer(
        (UnitType.DISRUPTOR, UnitType.GUARDIAN, UnitType.RELAY),
        owned_units=[owned_guard],
        profile=hard,
        opponent_analysis=opp,
        seed="shop-seed",
        slot_index=2,
    )
    assert ranked[0].unit_type == UnitType.GUARDIAN
    assert ranked[0].evaluation.merge_bonus > 0.0


def test_merge_planner_compatible_groups_and_prioritization() -> None:
    planner = MergePlanner()
    hard = get_difficulty_profile(BotDifficulty.HARD)
    easy = get_difficulty_profile(BotDifficulty.EASY)

    g1 = Unit.create_tier1("g1", "bot", PlayerSide.B, UnitType.GUARDIAN, HexCoordinate(0, 2))
    g2 = Unit.create_tier1("g2", "bot", PlayerSide.B, UnitType.GUARDIAN, HexCoordinate(1, 2))
    g3 = Unit.create_tier1("g3", "bot", PlayerSide.B, UnitType.GUARDIAN, HexCoordinate(-1, 2))
    r1 = Unit.create_tier1("r1", "bot", PlayerSide.B, UnitType.RANGER, HexCoordinate(0, 3))

    # Compatible group detection supports 3-unit group checks as well as 2-unit Gridfront pairs
    groups_3 = planner.find_compatible_groups([g1, g2, g3, r1], required_count=3)
    assert len(groups_3) == 1
    assert len(groups_3[0]) == 3

    # Non-adjacent same-type pair CAN stack-merge under Phase A rules
    far1 = Unit.create_tier1("f1", "bot", PlayerSide.B, UnitType.RANGER, HexCoordinate(-3, 3))
    far2 = Unit.create_tier1("f2", "bot", PlayerSide.B, UnitType.RANGER, HexCoordinate(0, 3))
    far_plan = planner.plan_best_merge(
        owned_units=[far1, far2],
        deployments_remaining=2,
        primary_objective=ObjectiveId.CENTER,
        profile=hard,
    )
    assert far_plan is not None
    assert far_plan.unit_type == UnitType.RANGER

    # Easy ignores merge; Hard selects stack-merge for Guardians at center-most cell
    assert (
        planner.plan_best_merge(
            owned_units=[g1, g2],
            deployments_remaining=2,
            primary_objective=ObjectiveId.CENTER,
            profile=easy,
        )
        is None
    )
    plan = planner.plan_best_merge(
        owned_units=[g1, g2],
        deployments_remaining=2,
        primary_objective=ObjectiveId.CENTER,
        profile=hard,
    )
    assert plan is not None
    assert plan.specialization == UnitSpecialization.NONE
    assert plan.survivor_cell == HexCoordinate(0, 2)


def test_deployment_planner_roles_occupied_tiles_and_range() -> None:
    board = HexBoard()
    dp = DeploymentPlanner()
    expert = get_difficulty_profile(BotDifficulty.EXPERT)
    formation = FormationPlan(
        strategy=FormationStrategy.BALANCED,
        primary_objective=ObjectiveId.CENTER,
        command_type=TacticalCommandType.FOCUS_FIRE,
        command_target=ObjectiveId.CENTER,
    )

    # Frontline Guardian chooses a legal Player B cell (border/common sector)
    guard_pos = dp.choose_deployment_cell(
        board=board,
        side=PlayerSide.B,
        unit_type=UnitType.GUARDIAN,
        owned_units=[],
        formation=formation,
        opponent_analysis=OpponentAnalysis.empty(),
        profile=expert,
        seed="dep-seed",
        step=1,
    )
    assert guard_pos is not None
    assert HexGridUtility.is_in_deployment_zone(guard_pos.coord, PlayerSide.B)
    assert dp._is_sector_border(guard_pos.coord, PlayerSide.B) or HexGridUtility.is_common_zone(
        guard_pos.coord
    )

    # Occupy that cell -> Ranger picks a distinct unoccupied Player B cell
    u_guard = Unit.create_tier1("g1", "bot", PlayerSide.B, UnitType.GUARDIAN)
    board.place_unit(u_guard, guard_pos.coord)
    ranger_pos = dp.choose_deployment_cell(
        board=board,
        side=PlayerSide.B,
        unit_type=UnitType.RANGER,
        owned_units=[u_guard],
        formation=formation,
        opponent_analysis=OpponentAnalysis.empty(),
        profile=expert,
        seed="dep-seed",
        step=2,
    )
    assert ranger_pos is not None
    assert ranger_pos.coord != guard_pos.coord
    assert HexGridUtility.is_in_deployment_zone(ranger_pos.coord, PlayerSide.B)


def test_opponent_analyzer_never_reads_hidden_planning_units() -> None:
    pa = Player(public_id="human", display_name="Human")
    pb = Player(public_id="bot", display_name="Bot", is_bot=True)
    match = Match.create("m-secret", MatchMode.PRACTICE, pa, pb)

    # Place hidden human units during Round 1 PLANNING
    secret_unit = Unit.create_tier1("secret", "human", PlayerSide.A, UnitType.ARTILLERY)
    match.current_round.board.place_unit(secret_unit, HexCoordinate(0, -3))

    analysis = OpponentAnalyzer().analyze(match, PlayerSide.B)
    assert analysis.observed_units == 0
    assert analysis.aoe_threats == 0


def test_difficulty_does_not_alter_unit_combat_stats() -> None:
    for diff in BotDifficulty:
        u = Unit.create_tier1(f"u_{diff.value}", "bot", PlayerSide.B, UnitType.GUARDIAN)
        defn = get_unit_definition(UnitType.GUARDIAN)
        assert u.max_hp == defn.max_hp
        assert u.damage == defn.damage


def test_bot_tier3_stack_scoring_board_cap_and_role_swap() -> None:
    unit_eval = UnitEvaluator()
    expert = get_difficulty_profile(BotDifficulty.EXPERT)
    opp = OpponentAnalysis.empty()

    g_t2 = Unit.create_tier1(
        "g2", "bot", PlayerSide.B, UnitType.GUARDIAN, HexCoordinate(0, 2)
    )
    g_t2.tier = UnitTier.TIER_2
    filler = [
        Unit.create_tier1("u2", "bot", PlayerSide.B, UnitType.RUNNER, HexCoordinate(1, 2)),
        Unit.create_tier1("u3", "bot", PlayerSide.B, UnitType.RANGER, HexCoordinate(0, 3)),
        Unit.create_tier1("u4", "bot", PlayerSide.B, UnitType.ARTILLERY, HexCoordinate(-1, 3)),
        Unit.create_tier1("u5", "bot", PlayerSide.B, UnitType.RELAY, HexCoordinate(-1, 2)),
    ]
    full_board = [g_t2] + filler
    ev_stack = unit_eval.score_unit(
        UnitType.GUARDIAN, owned_units=full_board, profile=expert, opponent_analysis=opp
    )
    ev_blocked = unit_eval.score_unit(
        UnitType.DISRUPTOR, owned_units=full_board, profile=expert, opponent_analysis=opp
    )
    assert ev_stack.total_score > ev_blocked.total_score
    assert ev_stack.merge_bonus > 0.0

    # Misplaced Ranger on border & Guardian in sheltered interior -> DeploymentPlanner suggests swap
    dp = DeploymentPlanner()
    misplaced_ranger = Unit.create_tier1(
        "mr", "bot", PlayerSide.B, UnitType.RANGER, HexCoordinate(0, -2)
    )
    misplaced_guard = Unit.create_tier1(
        "mg", "bot", PlayerSide.B, UnitType.GUARDIAN, HexCoordinate(2, -4)
    )
    formation = FormationPlan(
        strategy=FormationStrategy.BALANCED,
        primary_objective=ObjectiveId.CENTER,
        command_type=TacticalCommandType.OVERDRIVE,
        command_target=None,
    )
    swap = dp.plan_swap(
        side=PlayerSide.B,
        owned_units=[misplaced_ranger, misplaced_guard],
        formation=formation,
        opponent_analysis=opp,
        profile=expert,
    )
    assert swap is not None
    assert {swap[0].unit_id, swap[1].unit_id} == {"mr", "mg"}
