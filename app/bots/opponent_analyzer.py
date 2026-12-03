"""Legitimate-information opponent composition and threat analyzer."""

from dataclasses import dataclass

from app.domain import Match, ObjectiveId, PlayerSide, RoundPhase, UnitType
from app.simulation.models import CombatState


@dataclass(frozen=True)
class OpponentAnalysis:
    """Summary of legitimately visible opponent tendencies (never reads hidden planning state)."""

    observed_units: int
    frontline_strength: int
    ranged_threats: int
    aoe_threats: int
    preferred_lane: ObjectiveId
    detected_synergy: str

    @classmethod
    def empty(cls) -> "OpponentAnalysis":
        return cls(
            observed_units=0,
            frontline_strength=0,
            ranged_threats=0,
            aoe_threats=0,
            preferred_lane=ObjectiveId.CENTER,
            detected_synergy="UNKNOWN",
        )


class OpponentAnalyzer:
    """Analyzes only revealed opponent formations (never hidden PLANNING placements)."""

    def analyze(self, match: Match, bot_side: PlayerSide) -> OpponentAnalysis:
        """Inspect prior revealed rounds (or current round only if already revealed)."""
        opponent_side = bot_side.opponent
        observed_units = []

        current_round = match.current_round
        # Never read opponent units from current round while still in PLANNING!
        if current_round.phase != RoundPhase.PLANNING:
            observed_units = current_round.board.units_for_side(opponent_side)
        elif len(match.state.rounds) >= 2:
            # Legitimately inspect most recent completed round's revealed formation
            prev_round = match.state.rounds[match.state.current_round_number - 2]
            observed_units = prev_round.board.units_for_side(opponent_side)

        if not observed_units:
            return OpponentAnalysis.empty()

        frontline = sum(
            1 for u in observed_units if u.unit_type in (UnitType.GUARDIAN, UnitType.RUNNER)
        )
        ranged = sum(
            1 for u in observed_units if u.unit_type in (UnitType.RANGER, UnitType.DISRUPTOR)
        )
        aoe = sum(1 for u in observed_units if u.unit_type == UnitType.ARTILLERY)
        supports = sum(1 for u in observed_units if u.unit_type == UnitType.RELAY)

        lane_counts = {ObjectiveId.LEFT: 0, ObjectiveId.CENTER: 0, ObjectiveId.RIGHT: 0}
        for u in observed_units:
            if u.position is None:
                continue
            if u.position.q <= -1:
                lane_counts[ObjectiveId.LEFT] += 1
            elif u.position.q >= 1:
                lane_counts[ObjectiveId.RIGHT] += 1
            else:
                lane_counts[ObjectiveId.CENTER] += 1

        preferred_lane = max(
            (ObjectiveId.CENTER, ObjectiveId.LEFT, ObjectiveId.RIGHT),
            key=lambda oid: lane_counts[oid],
        )

        if aoe > 0 and supports > 0:
            synergy = "SIEGE_CLUSTER"
        elif frontline >= 2:
            synergy = "FRONTLINE_RUSH"
        elif ranged >= 2:
            synergy = "BACKLINE_SNIPER"
        else:
            synergy = "BALANCED"

        return OpponentAnalysis(
            observed_units=len(observed_units),
            frontline_strength=frontline,
            ranged_threats=ranged,
            aoe_threats=aoe,
            preferred_lane=preferred_lane,
            detected_synergy=synergy,
        )

    @staticmethod
    def summarize_combat_state(state: CombatState, bot_side: PlayerSide) -> OpponentAnalysis:
        """Analyze live revealed combat units (useful during battle or scouting hooks)."""
        enemies = [u for u in state.units.values() if u.alive and u.owner_side != bot_side]
        if not enemies:
            return OpponentAnalysis.empty()
        frontline = sum(1 for u in enemies if u.unit_type in ("GUARDIAN", "RUNNER"))
        ranged = sum(1 for u in enemies if u.unit_type in ("RANGER", "DISRUPTOR"))
        aoe = sum(1 for u in enemies if u.unit_type == "ARTILLERY")
        return OpponentAnalysis(
            observed_units=len(enemies),
            frontline_strength=frontline,
            ranged_threats=ranged,
            aoe_threats=aoe,
            preferred_lane=ObjectiveId.CENTER,
            detected_synergy="LIVE_COMBAT",
        )
