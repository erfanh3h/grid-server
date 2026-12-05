"""Unit tests for MovementSystem, TargetingSystem, DamageSystem, and DeathSystem (PROMPT 4)."""

from app.domain import FP_SCALE, HexBoard, HexCoordinate, PlayerSide
from app.simulation import (
    AttackType,
    CombatConfig,
    CombatSimulator,
    CombatStats,
    CombatUnit,
    DamageSystem,
    DeathSystem,
    MovementSystem,
    TargetingPolicy,
    TargetingSystem,
)


def _unit(
    unit_id: str,
    side: PlayerSide,
    pos: HexCoordinate,
    *,
    hp: int = 100,
    dmg: int = 20,
    rng: int = 1,
    interval_ms: int = 1000,
    move_speed_fp: int = 40_000,  # 4 hex/s -> 1 step per 250ms tick
    armor: int = 0,
    mr: int = 0,
    crit_fp: int = 0,
    crit_mult_fp: int = 15_000,
    attack_type: AttackType = AttackType.PHYSICAL,
) -> CombatUnit:
    return CombatUnit(
        unit_id=unit_id,
        owner_id=f"player_{side.value.lower()}",
        owner_side=side,
        unit_type="TEST_UNIT",
        position=pos,
        stats=CombatStats(
            max_hp=hp,
            current_hp=hp,
            attack_damage=dmg,
            attack_range=rng,
            attack_interval_ms=interval_ms,
            move_speed_fp=move_speed_fp,
            armor=armor,
            magic_resistance=mr,
            crit_chance_fp=crit_fp,
            crit_damage_mult_fp=crit_mult_fp,
            attack_type=attack_type,
        ),
    )


def test_astar_pathfinding_neighbors_blockers_invalid_and_unreachable() -> None:
    # Neighbor movement
    path = MovementSystem.find_path(set(), HexCoordinate(0, 0), HexCoordinate(1, 0))
    assert path == [HexCoordinate(1, 0)]

    # Invalid coordinates return empty path
    assert MovementSystem.find_path(set(), HexCoordinate(0, 0), HexCoordinate(6, 0)) == []
    assert MovementSystem.find_path(set(), HexCoordinate(6, 0), HexCoordinate(0, 0)) == []

    # Occupied destination cannot be entered
    assert (
        MovementSystem.find_path({HexCoordinate(1, 0)}, HexCoordinate(0, 0), HexCoordinate(1, 0))
        == []
    )

    # Pathfinding detours around occupied tiles
    blockers = {HexCoordinate(0, -1), HexCoordinate(1, -1)}
    detour = MovementSystem.find_path(blockers, HexCoordinate(0, -2), HexCoordinate(0, 0))
    assert len(detour) >= 3
    assert detour[-1] == HexCoordinate(0, 0)
    assert all(step not in blockers for step in detour)

    # Unreachable target completely walled off by all 6 neighbors
    wall = {
        HexCoordinate(1, 0),
        HexCoordinate(-1, 0),
        HexCoordinate(0, 1),
        HexCoordinate(0, -1),
        HexCoordinate(1, -1),
        HexCoordinate(-1, 1),
    }
    assert MovementSystem.find_path(wall, HexCoordinate(0, -2), HexCoordinate(0, 0)) == []


def test_unit_does_not_move_when_already_in_attack_range() -> None:
    board = HexBoard()
    ranger = _unit("a_rng", PlayerSide.A, HexCoordinate(0, -2), rng=3, move_speed_fp=40_000)
    enemy = _unit("b_trg", PlayerSide.B, HexCoordinate(0, 1), rng=1)  # distance == 3
    state = CombatSimulator.create_state(
        match_id="m_nomove",
        round_number=1,
        board=board,
        units=[ranger, enemy],
        config=CombatConfig(enable_objectives=True),
    )
    MovementSystem().step(state)
    assert ranger.position == HexCoordinate(0, -2)


def test_targeting_nearest_in_range_out_of_range_dead_and_retarget() -> None:
    board = HexBoard()
    attacker = _unit("a1", PlayerSide.A, HexCoordinate(0, -1), rng=2)
    near_enemy = _unit("b_near", PlayerSide.B, HexCoordinate(0, 0), hp=100)  # dist 1
    mid_enemy = _unit("b_mid", PlayerSide.B, HexCoordinate(0, 1), hp=40)     # dist 2
    far_enemy = _unit("b_far", PlayerSide.B, HexCoordinate(0, 3), hp=10)     # dist 4 (out of range)

    state = CombatSimulator.create_state(
        match_id="m_tgt",
        round_number=1,
        board=board,
        units=[attacker, near_enemy, mid_enemy, far_enemy],
        config=CombatConfig(targeting_policy=TargetingPolicy.NEAREST_FIRST, enable_movement=True),
    )
    ts = TargetingSystem()

    # Nearest policy selects dist 1 enemy
    selected = ts.select_target(attacker, [near_enemy, mid_enemy, far_enemy], state)
    assert selected is near_enemy

    # Lowest HP policy ignores out-of-range b_far and picks mid_enemy
    selected_low = ts.select_target(
        attacker,
        [near_enemy, mid_enemy, far_enemy],
        state,
        policy=TargetingPolicy.LOWEST_HP,
    )
    assert selected_low is mid_enemy

    # Kill current target (mid_enemy) -> DeathSystem clears target and retargets near_enemy
    mid_enemy.stats.current_hp = 0
    DeathSystem().process_deaths(state)
    assert mid_enemy.alive is False
    assert attacker.current_target_id is None
    retargeted = ts.select_target(
        attacker, [near_enemy, mid_enemy, far_enemy], state, policy=TargetingPolicy.NEAREST_FIRST
    )
    assert retargeted is near_enemy


def test_damage_physical_magical_armor_mr_crit_and_zero_hp() -> None:
    board = HexBoard()
    phys_atk = _unit(
        "a_phys",
        PlayerSide.A,
        HexCoordinate(0, 0),
        dmg=100,
        crit_fp=0,
        attack_type=AttackType.PHYSICAL,
    )
    mag_atk = _unit(
        "a_mag",
        PlayerSide.A,
        HexCoordinate(1, 0),
        dmg=100,
        crit_fp=FP_SCALE,  # Guaranteed crit (1.5x -> 150 raw)
        crit_mult_fp=15_000,
        attack_type=AttackType.MAGICAL,
    )
    tank = _unit("b_tank", PlayerSide.B, HexCoordinate(0, 1), hp=300, armor=100, mr=50)

    state = CombatSimulator.create_state(
        match_id="m_dmg",
        round_number=1,
        board=board,
        units=[phys_atk, mag_atk, tank],
    )
    ds = DamageSystem()

    # Physical: 100 * (100 / (100 + 100)) = 50
    res_phys = ds.apply_attack(phys_atk, tank, state)
    assert res_phys is not None
    assert res_phys.is_critical is False
    assert res_phys.final_damage == 50
    assert tank.stats.current_hp == 250

    # Magical Crit: raw 100 * 1.5 = 150; MR=50 -> 100 / 150 = 6667 bp -> 150 * 0.6667 = 100
    res_mag = ds.apply_attack(mag_atk, tank, state)
    assert res_mag is not None
    assert res_mag.is_critical is True
    assert res_mag.final_damage == 100
    assert tank.stats.current_hp == 150

    # Overkill clamps cleanly to 0 HP (never negative) and dead unit cannot attack
    phys_atk.stats.attack_damage = 9999
    ds.apply_attack(phys_atk, tank, state)
    assert tank.stats.current_hp == 0

    DeathSystem().process_deaths(state)
    assert tank.alive is False
    assert ds.apply_attack(tank, phys_atk, state) is None


def test_hero_energy_skills_shield_and_heal() -> None:
    from app.domain import Unit, UnitType

    board = HexBoard()
    guard = CombatUnit.from_domain_unit(
        Unit.create_tier1("a_g", "pa", PlayerSide.A, UnitType.GUARDIAN, HexCoordinate(0, -1))
    )
    relay = CombatUnit.from_domain_unit(
        Unit.create_tier1("a_r", "pa", PlayerSide.A, UnitType.RELAY, HexCoordinate(1, -1))
    )
    enemy = CombatUnit.from_domain_unit(
        Unit.create_tier1("b_g", "pb", PlayerSide.B, UnitType.GUARDIAN, HexCoordinate(0, 0))
    )
    assert guard.stats.max_energy == 4
    relay.stats.current_hp = 60

    # Pre-charge energy to cast on first ready action
    guard.stats.current_energy = 4
    relay.stats.current_energy = 4

    sim = CombatSimulator()
    state = sim.create_state(
        match_id="m_skills",
        round_number=1,
        board=board,
        units=[guard, relay, enemy],
        config=CombatConfig(tick_ms=250, max_ticks=6),
    )
    sim.step_tick(state)

    event_types = [e.event_type for e in state.events]
    assert "SkillCast" in event_types
    assert "UnitHealed" in event_types
    assert guard.stats.shield_hp > 0
    assert relay.stats.current_hp > 60
    assert guard.stats.current_energy < guard.stats.max_energy
