"""Simulation loop, timing, determinism, simultaneous deaths, draw, and timeout tests (PROMPT 4)."""

from app.domain import HexBoard, HexCoordinate, PlayerSide
from app.simulation import (
    CombatConfig,
    CombatSimulator,
    CombatStats,
    CombatUnit,
    TargetingPolicy,
)


def _make_unit(
    uid: str,
    side: PlayerSide,
    pos: HexCoordinate,
    *,
    hp: int = 100,
    dmg: int = 25,
    rng: int = 1,
    interval_ms: int = 500,
    speed_fp: int = 40_000,
    crit_fp: int = 0,
) -> CombatUnit:
    return CombatUnit(
        unit_id=uid,
        owner_id=f"player_{side.value.lower()}",
        owner_side=side,
        unit_type="TEST",
        position=pos,
        stats=CombatStats(
            max_hp=hp,
            current_hp=hp,
            attack_damage=dmg,
            attack_range=rng,
            attack_interval_ms=interval_ms,
            move_speed_fp=speed_fp,
            crit_chance_fp=crit_fp,
        ),
    )


def test_attack_and_movement_timing_and_multi_unit_battle() -> None:
    board = HexBoard()
    # Start 2 hexes apart at speed 1 step per tick (40_000 * 250ms / 1000 = 10_000)
    a1 = _make_unit("a1", PlayerSide.A, HexCoordinate(0, -1), hp=120, dmg=30, interval_ms=500)
    b1 = _make_unit("b1", PlayerSide.B, HexCoordinate(0, 1), hp=60, dmg=10, interval_ms=1000)

    sim = CombatSimulator()
    state = sim.create_state(
        match_id="m_timing",
        round_number=1,
        board=board,
        units=[a1, b1],
        config=CombatConfig(
            tick_ms=250, max_ticks=40, enable_objectives=False, enable_movement=True
        ),
    )

    result = sim.run_to_completion(state)
    assert result.winner_side == PlayerSide.A
    assert result.reason == "ELIMINATION"
    event_types = [e.event_type for e in state.events]
    assert "BattleStarted" in event_types
    assert "UnitMoved" in event_types
    assert "TargetSelected" in event_types
    assert "AttackStarted" in event_types
    assert "DamageApplied" in event_types
    assert "UnitDied" in event_types
    assert event_types[-1] == "BattleEnded"


def test_simultaneous_elimination_produces_draw() -> None:
    board = HexBoard()
    a1 = _make_unit("a1", PlayerSide.A, HexCoordinate(0, 0), hp=50, dmg=50, interval_ms=250)
    b1 = _make_unit("b1", PlayerSide.B, HexCoordinate(1, 0), hp=50, dmg=50, interval_ms=250)

    sim = CombatSimulator()
    state = sim.create_state(
        match_id="m_sim_draw",
        round_number=1,
        board=board,
        units=[a1, b1],
        config=CombatConfig(tick_ms=250, max_ticks=10),
    )
    result = sim.run_to_completion(state)
    assert result.winner_side is None
    assert result.outcome == "DRAW"
    assert result.reason == "SIMULTANEOUS_ELIMINATION"
    assert result.total_ticks == 1


def test_battle_timeout_and_draw_on_equal_state() -> None:
    board = HexBoard()
    # Two units out of range with zero movement speed -> timeout draw
    a1 = _make_unit("a1", PlayerSide.A, HexCoordinate(0, -3), hp=100, dmg=10, speed_fp=0)
    b1 = _make_unit("b1", PlayerSide.B, HexCoordinate(0, 3), hp=100, dmg=10, speed_fp=0)

    sim = CombatSimulator()
    state = sim.create_state(
        match_id="m_timeout",
        round_number=1,
        board=board,
        units=[a1, b1],
        config=CombatConfig(
            tick_ms=250, max_ticks=8, enable_objectives=True, enable_movement=True
        ),
    )
    result = sim.run_to_completion(state)
    assert result.winner_side is None
    assert result.outcome == "DRAW"
    assert result.reason == "TIMEOUT_DRAW"
    assert result.total_ticks == 8


def test_deterministic_simulation_identical_seed_identical_events() -> None:
    def _run_once(seed: str):
        board = HexBoard()
        units = [
            _make_unit("a1", PlayerSide.A, HexCoordinate(-1, -2), hp=150, dmg=20, crit_fp=3500),
            _make_unit(
                "a2", PlayerSide.A, HexCoordinate(1, -2), hp=110, dmg=18, rng=2, crit_fp=2500
            ),
            _make_unit("b1", PlayerSide.B, HexCoordinate(-1, 2), hp=150, dmg=20, crit_fp=3500),
            _make_unit(
                "b2", PlayerSide.B, HexCoordinate(1, 2), hp=110, dmg=18, rng=2, crit_fp=2500
            ),
        ]
        sim = CombatSimulator()
        cfg = CombatConfig(
            tick_ms=250,
            max_ticks=60,
            battle_seed=seed,
            targeting_policy=TargetingPolicy.OBJECTIVE_PRIORITY,
        )
        state = sim.create_state(
            match_id="m_det", round_number=1, board=board, units=units, config=cfg
        )
        result = sim.run_to_completion(state)
        return result.to_dict(), [e.to_dict() for e in state.events]

    res1, events1 = _run_once("det-seed-999")
    res2, events2 = _run_once("det-seed-999")
    assert res1 == res2
    assert events1 == events2


def test_stationary_combat_no_movement_and_range_enforcement() -> None:
    """Zero-movement combat clashes strictly within each unit's attack_range."""
    board = HexBoard()
    # Adjacent frontline clash (distance = 1): guard_a vs front_b
    guard_a = _make_unit("guard_a", PlayerSide.A, HexCoordinate(0, -1), hp=250, dmg=30, rng=1)
    guard_a.unit_type = "GUARDIAN"
    front_b = _make_unit("front_b", PlayerSide.B, HexCoordinate(0, 0), hp=180, dmg=20, rng=1)
    front_b.unit_type = "GUARDIAN"
    # Backline ranger (distance = 3 from guard_a): can snipe guard_a, guard_a cannot reach it
    back_b = _make_unit("back_b", PlayerSide.B, HexCoordinate(0, 2), hp=90, dmg=10, rng=3)
    back_b.unit_type = "RANGER"

    sim = CombatSimulator()
    state = sim.create_state(
        match_id="m_stationary",
        round_number=1,
        board=board,
        units=[guard_a, front_b, back_b],
        config=CombatConfig(tick_ms=250, max_ticks=30),
    )
    # Run 3 ticks -> zero movement, front_b takes hits, back_b stays out of range 1
    for _ in range(3):
        sim.step_tick(state)
    event_types = [e.event_type for e in state.events]
    assert "UnitMoved" not in event_types
    assert front_b.stats.current_hp < 180
    assert back_b.stats.current_hp == 90

    # Range 1 unit cannot target out-of-range enemy; Range 3 Ranger CAN target guard_a from (0, 2)
    assert sim.targeting.select_target(guard_a, [back_b], state) is None
    assert sim.targeting.select_target(back_b, [guard_a], state) is guard_a

    # Range 1 Assassin adjacent to back_b strikes back_b instead of distant frontline
    runner_a = _make_unit("runner_a", PlayerSide.A, HexCoordinate(0, 1), hp=90, dmg=25, rng=1)
    runner_a.unit_type = "RUNNER"
    chosen = sim.targeting.select_target(runner_a, [front_b, back_b], state)
    assert chosen is back_b
