"""Deterministic server-side drafting service for Gridfront."""

import hashlib
import random

from app.domain import Match, PlayerSide, UnitType
from app.services.formation_validator import (
    DRAFT_OFFER_SIZE,
    MAX_DEPLOYMENTS_PER_ROUND,
    MAX_REROLLS_PER_ROUND,
    DraftOffer,
    FormationValidator,
    PlanningSessionState,
    PlanningValidationError,
)

ALL_UNIT_TYPES: tuple[UnitType, ...] = tuple(UnitType)


class DraftService:
    """Generates and validates seeded 3-option draft offers and rerolls."""

    @staticmethod
    def _build_rng(
        match_seed: str,
        round_number: int,
        side: PlayerSide,
        slot_index: int,
        reroll_index: int,
    ) -> random.Random:
        key = f"{match_seed}|r{round_number}|p{side.value}|s{slot_index}|rr{reroll_index}"
        digest = hashlib.sha256(key.encode("utf-8")).digest()
        seed_int = int.from_bytes(digest, byteorder="big")
        return random.Random(seed_int)

    def generate_offer(
        self,
        match_seed: str,
        round_number: int,
        side: PlayerSide,
        slot_index: int,
        reroll_index: int = 0,
        avoid_options: tuple[UnitType, UnitType, UnitType] | None = None,
        pool: tuple[UnitType, ...] | None = None,
    ) -> DraftOffer:
        """Deterministically sample 3 distinct unit types for the given slot."""
        if slot_index < 1 or slot_index > MAX_DEPLOYMENTS_PER_ROUND:
            raise ValueError(f"slot_index must be in 1..{MAX_DEPLOYMENTS_PER_ROUND}.")
        rng = self._build_rng(match_seed, round_number, side, slot_index, reroll_index)
        candidate_pool = (
            pool if pool is not None and len(pool) >= DRAFT_OFFER_SIZE else ALL_UNIT_TYPES
        )
        sampled = tuple(rng.sample(candidate_pool, DRAFT_OFFER_SIZE))
        if avoid_options is not None and sampled == avoid_options:
            sampled = tuple(rng.sample(candidate_pool, DRAFT_OFFER_SIZE))
        return DraftOffer(
            slot_index=slot_index,
            reroll_index=reroll_index,
            options=(sampled[0], sampled[1], sampled[2]),
        )

    def ensure_initial_offers(
        self, match: Match, session: PlanningSessionState
    ) -> None:
        """Populate Slot-1 offers for both players at the start of a planning round."""
        round_num = match.current_round.round_number
        for side in (PlayerSide.A, PlayerSide.B):
            if session.active_offers.get(side) is None:
                offer = self.generate_offer(
                    match_seed=session.match_seed,
                    round_number=round_num,
                    side=side,
                    slot_index=1,
                    reroll_index=0,
                    pool=session.player_decks.get(side),
                )
                session.active_offers[side] = offer
                session.record_event(
                    round_number=round_num,
                    event_type="DRAFT_OFFER_GENERATED",
                    player_side=side,
                    payload=offer.to_dict(),
                )

    def validate_choice(
        self,
        session: PlanningSessionState,
        side: PlayerSide,
        offer_choice_index: int,
    ) -> tuple[DraftOffer, UnitType]:
        """Validate that an active offer exists and choice index is in 0..2."""
        offer = session.active_offers.get(side)
        if offer is None:
            raise PlanningValidationError(
                "NO_ACTIVE_OFFER",
                "No remaining draft offer is available for this round.",
            )
        if isinstance(offer_choice_index, bool) or not isinstance(offer_choice_index, int):
            raise PlanningValidationError(
                "INVALID_DRAFT_CHOICE",
                "offer_choice_index must be an integer in 0..2.",
            )
        if offer_choice_index < 0 or offer_choice_index >= DRAFT_OFFER_SIZE:
            raise PlanningValidationError(
                "INVALID_DRAFT_CHOICE",
                f"offer_choice_index must be 0..{DRAFT_OFFER_SIZE - 1}.",
            )
        return offer, offer.options[offer_choice_index]

    def advance_after_deployment(
        self,
        match: Match,
        session: PlanningSessionState,
        side: PlayerSide,
    ) -> DraftOffer | None:
        """Issue next slot's offer after a deployment, or clear when all 4 units are drafted."""
        player_state = match.state.players[side]
        if player_state.deployments_used >= MAX_DEPLOYMENTS_PER_ROUND:
            session.active_offers[side] = None
            return None

        next_slot = player_state.deployments_used + 1
        round_num = match.current_round.round_number
        next_offer = self.generate_offer(
            match_seed=session.match_seed,
            round_number=round_num,
            side=side,
            slot_index=next_slot,
            reroll_index=0,
            pool=session.player_decks.get(side),
        )
        session.active_offers[side] = next_offer
        session.record_event(
            round_number=round_num,
            event_type="DRAFT_OFFER_GENERATED",
            player_side=side,
            payload=next_offer.to_dict(),
        )
        return next_offer

    def reroll(
        self,
        match: Match,
        session: PlanningSessionState,
        player_id: str,
    ) -> DraftOffer:
        """Spend the player's single per-round reroll to replace the current offer."""
        round_state, player_state = FormationValidator.require_planning_and_unlocked(
            match, player_id
        )
        side = player_state.side
        current_offer = session.active_offers.get(side)
        if current_offer is None or player_state.deployments_used >= MAX_DEPLOYMENTS_PER_ROUND:
            raise PlanningValidationError(
                "DRAFT_COMPLETE",
                "Cannot reroll after drafting all four units.",
            )
        if (
            player_state.rerolls_remaining <= 0
            or session.reroll_counts[side] >= MAX_REROLLS_PER_ROUND
        ):
            raise PlanningValidationError(
                "NO_REROLLS_REMAINING",
                "Reroll has already been used this round.",
            )

        player_state.rerolls_remaining -= 1
        session.reroll_counts[side] += 1
        new_offer = self.generate_offer(
            match_seed=session.match_seed,
            round_number=round_state.round_number,
            side=side,
            slot_index=current_offer.slot_index,
            reroll_index=session.reroll_counts[side],
            avoid_options=current_offer.options,
            pool=session.player_decks.get(side),
        )
        session.active_offers[side] = new_offer
        session.record_event(
            round_number=round_state.round_number,
            event_type="DRAFT_REROLLED",
            player_side=side,
            payload=new_offer.to_dict(),
        )
        return new_offer
