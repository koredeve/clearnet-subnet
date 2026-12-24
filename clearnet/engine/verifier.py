"""Deterministic clearing-house execution plan verifier (zero-LLM, exact integer conservation)."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, ROUND_FLOOR, localcontext

from .amm_math import AmmError, simulate_amm_leg
from .types import BatchProblem, ExecutionPlan, VerificationResult

USDC_MICRO = 1_000_000


def raw_to_usdc_micro(amount_raw: int, decimals: int, price_usdc: float) -> int:
    """Convert raw token integer units into integer USDC micro-units ($1 = 1_000_000)."""
    if amount_raw == 0:
        return 0
    with localcontext() as ctx:
        ctx.prec = 40
        val = (
            Decimal(amount_raw)
            * Decimal(str(price_usdc))
            * Decimal(USDC_MICRO)
            / (Decimal(10) ** decimals)
        )
        return int(val.to_integral_value(rounding=ROUND_FLOOR))


def verify_plan(problem: BatchProblem, plan: ExecutionPlan) -> VerificationResult:
    """Verify an ExecutionPlan against a BatchProblem with exact conservation invariants.

    Rules enforced:
    1. round_id must match problem.round_id.
    2. No duplicate intent fills; all referenced intent IDs must exist.
    3. Fill constraints:
       - allow_partial=False: exact full fill (amount_in_filled == intent.amount_in) and
         amount_out_received >= intent.min_amount_out.
       - allow_partial=True: 0 < amount_in_filled <= intent.amount_in and exact integer
         cross-multiplied limit price:
         amount_out_received * intent.amount_in >= intent.min_amount_out * amount_in_filled.
    4. Every AmmSwapLeg replays sequentially against deep-copied mutable pools;
       actual_out must be >= leg.expected_amount_out (prevents fake-quote inflation).
    5. Global clearing-house conservation invariant: for EVERY token t,
       sum(user_in[t]) + sum(amm_out[t]) - sum(user_out[t]) - sum(amm_in[t]) >= 0.
    6. CowTransfers must reference filled intents and valid tokens; attributed CoW volume
       is capped by actual peer-to-peer matched token flow (cannot fabricate CoW credits).
    """
    total_intents = len(problem.intents)

    if plan.round_id != problem.round_id:
        return VerificationResult(
            valid=False,
            reason=f"round_id mismatch: {plan.round_id} != {problem.round_id}",
            total_intents=total_intents,
        )

    if not plan.fills:
        return VerificationResult(
            valid=False,
            reason="empty plan: at least one intent fill required",
            total_intents=total_intents,
        )

    for tok_sym, tok_info in problem.tokens.items():
        if tok_info.price_usdc <= 0:
            return VerificationResult(
                valid=False,
                reason=f"invalid non-positive oracle price for {tok_sym}",
                total_intents=total_intents,
            )

    for g_key, g_val in problem.gas_price_usdc.items():
        if g_val < 0:
            return VerificationResult(
                valid=False,
                reason=f"invalid negative gas price for {g_key}",
                total_intents=total_intents,
            )

    intent_map = {it.intent_id: it for it in problem.intents}
    v2_map = {p.pool_id: p.model_copy(deep=True) for p in problem.v2_pools}
    v3_map = {p.pool_id: p.model_copy(deep=True) for p in problem.v3_pools}
    curve_map = {p.pool_id: p.model_copy(deep=True) for p in problem.curve_pools}

    clearing_balance: dict[str, int] = defaultdict(int)
    running_balance: dict[str, int] = defaultdict(int)
    user_in_by_token: dict[str, int] = defaultdict(int)
    user_out_by_token: dict[str, int] = defaultdict(int)
    amm_in_by_token: dict[str, int] = defaultdict(int)
    amm_out_by_token: dict[str, int] = defaultdict(int)

    seen_intents: set[str] = set()
    gross_surplus_usdc = 0
    fill_in_by_intent_token: dict[tuple[str, str], int] = {}
    fill_out_by_intent_token: dict[tuple[str, str], int] = {}

    for fill in plan.fills:
        if fill.intent_id in seen_intents:
            return VerificationResult(
                valid=False,
                reason=f"duplicate fill for intent {fill.intent_id}",
                total_intents=total_intents,
            )
        intent = intent_map.get(fill.intent_id)
        if intent is None:
            return VerificationResult(
                valid=False,
                reason=f"unknown intent_id {fill.intent_id}",
                total_intents=total_intents,
            )
        seen_intents.add(fill.intent_id)

        if fill.amount_in_filled <= 0 or fill.amount_out_received < 0:
            return VerificationResult(
                valid=False,
                reason=f"invalid fill amounts for {fill.intent_id}",
                total_intents=total_intents,
            )

        if not intent.allow_partial:
            if fill.amount_in_filled != intent.amount_in:
                return VerificationResult(
                    valid=False,
                    reason=f"partial fill disallowed for {fill.intent_id}",
                    total_intents=total_intents,
                )
            min_required_out = intent.min_amount_out
            if fill.amount_out_received < min_required_out:
                return VerificationResult(
                    valid=False,
                    reason=(
                        f"limit violated for {fill.intent_id}: "
                        f"got {fill.amount_out_received} < min {min_required_out}"
                    ),
                    total_intents=total_intents,
                )
        else:
            if fill.amount_in_filled > intent.amount_in:
                return VerificationResult(
                    valid=False,
                    reason=f"overfill for {fill.intent_id}",
                    total_intents=total_intents,
                )
            if fill.amount_out_received * intent.amount_in < intent.min_amount_out * fill.amount_in_filled:
                return VerificationResult(
                    valid=False,
                    reason=f"partial limit price violated for {fill.intent_id}",
                    total_intents=total_intents,
                )
            min_required_out = (intent.min_amount_out * fill.amount_in_filled + intent.amount_in - 1) // intent.amount_in

        # User supplies token_in to clearing house and receives token_out
        clearing_balance[intent.token_in] += fill.amount_in_filled
        running_balance[intent.token_in] += fill.amount_in_filled
        clearing_balance[intent.token_out] -= fill.amount_out_received
        user_in_by_token[intent.token_in] += fill.amount_in_filled
        user_out_by_token[intent.token_out] += fill.amount_out_received
        fill_in_by_intent_token[(fill.intent_id, intent.token_in)] = fill.amount_in_filled
        fill_out_by_intent_token[(fill.intent_id, intent.token_out)] = fill.amount_out_received

        out_tok = problem.tokens[intent.token_out]
        surplus_raw = fill.amount_out_received - min_required_out
        if surplus_raw > 0:
            gross_surplus_usdc += raw_to_usdc_micro(surplus_raw, out_tok.decimals, out_tok.price_usdc)

    # Sequential replay of AMM legs against mutated pool copies with strict intermediate funding
    amm_counts = {"v2": 0, "v3": 0, "curve": 0}
    amm_volume_usdc = 0
    for idx, leg in enumerate(plan.amm_legs):
        if leg.token_in not in problem.tokens or leg.token_out not in problem.tokens:
            return VerificationResult(
                valid=False,
                reason=f"unknown token in amm_leg[{idx}]",
                total_intents=total_intents,
            )
        if running_balance[leg.token_in] < leg.amount_in:
            return VerificationResult(
                valid=False,
                reason=(
                    f"amm_leg[{idx}] unfunded {leg.token_in}: "
                    f"have {running_balance[leg.token_in]} < need {leg.amount_in}"
                ),
                total_intents=total_intents,
            )
        try:
            actual_out = simulate_amm_leg(leg, v2_map, v3_map, curve_map)
        except AmmError as exc:
            return VerificationResult(
                valid=False,
                reason=f"amm_leg[{idx}] failed: {exc}",
                total_intents=total_intents,
            )

        if actual_out < leg.expected_amount_out:
            return VerificationResult(
                valid=False,
                reason=(
                    f"amm_leg[{idx}] fake quote on {leg.pool_id}: "
                    f"actual {actual_out} < expected {leg.expected_amount_out}"
                ),
                total_intents=total_intents,
            )

        running_balance[leg.token_in] -= leg.amount_in
        running_balance[leg.token_out] += actual_out
        clearing_balance[leg.token_in] -= leg.amount_in
        clearing_balance[leg.token_out] += actual_out
        amm_in_by_token[leg.token_in] += leg.amount_in
        amm_out_by_token[leg.token_out] += actual_out
        amm_counts[leg.pool_type] += 1

        in_tok = problem.tokens[leg.token_in]
        amm_volume_usdc += raw_to_usdc_micro(leg.amount_in, in_tok.decimals, in_tok.price_usdc)

    # Strict exact integer conservation check for every token
    dust_usdc = 0
    for token, bal in clearing_balance.items():
        if bal < 0:
            return VerificationResult(
                valid=False,
                reason=f"conservation violated for {token}: deficit {-bal}",
                total_intents=total_intents,
            )
        if bal > 0 and token in problem.tokens:
            tok = problem.tokens[token]
            dust_usdc += raw_to_usdc_micro(bal, tok.decimals, tok.price_usdc)

    # Validate CoW transfers (must reference filled intents & not exceed real matched flow)
    cow_sent: dict[tuple[str, str], int] = defaultdict(int)
    cow_recv: dict[tuple[str, str], int] = defaultdict(int)
    cow_raw_by_token: dict[str, int] = defaultdict(int)
    for idx, tr in enumerate(plan.cow_transfers):
        if tr.from_intent_id == tr.to_intent_id:
            return VerificationResult(
                valid=False,
                reason=f"cow_transfer[{idx}] self-transfer disallowed",
                total_intents=total_intents,
            )
        if tr.from_intent_id not in seen_intents or tr.to_intent_id not in seen_intents:
            return VerificationResult(
                valid=False,
                reason=f"cow_transfer[{idx}] references unfilled intent",
                total_intents=total_intents,
            )
        if tr.token not in problem.tokens:
            return VerificationResult(
                valid=False,
                reason=f"cow_transfer[{idx}] unknown token {tr.token}",
                total_intents=total_intents,
            )
        cow_sent[(tr.from_intent_id, tr.token)] += tr.amount
        cow_recv[(tr.to_intent_id, tr.token)] += tr.amount
        cow_raw_by_token[tr.token] += tr.amount

    for key, sent in cow_sent.items():
        avail = fill_in_by_intent_token.get(key, 0)
        if sent > avail:
            return VerificationResult(
                valid=False,
                reason=f"cow_transfer exceeds supplied input for intent/token {key}",
                total_intents=total_intents,
            )
    for key, recv in cow_recv.items():
        avail = fill_out_by_intent_token.get(key, 0)
        if recv > avail:
            return VerificationResult(
                valid=False,
                reason=f"cow_transfer exceeds received output for intent/token {key}",
                total_intents=total_intents,
            )

    # Truthful CoW volume: only token flow that bypassed AMM pools in BOTH directions counts as P2P CoW
    cow_volume_usdc = 0
    for token, claimed_raw in cow_raw_by_token.items():
        unrouted_in = max(0, user_in_by_token[token] - amm_in_by_token[token])
        unrouted_out = max(0, user_out_by_token[token] - amm_out_by_token[token])
        true_p2p = min(unrouted_in, unrouted_out)
        credited_raw = min(claimed_raw, true_p2p)
        tok = problem.tokens[token]
        cow_volume_usdc += raw_to_usdc_micro(credited_raw, tok.decimals, tok.price_usdc)

    gas = problem.gas_price_usdc
    gas_cost_usdc = (
        len(plan.cow_transfers) * gas.get("cow", 500_000)
        + amm_counts["v2"] * gas.get("v2", 2_200_000)
        + amm_counts["v3"] * gas.get("v3", 3_100_000)
        + amm_counts["curve"] * gas.get("curve", 2_800_000)
    )
    net_surplus_usdc = gross_surplus_usdc - gas_cost_usdc

    return VerificationResult(
        valid=True,
        reason="ok",
        gross_surplus_usdc=gross_surplus_usdc,
        gas_cost_usdc=gas_cost_usdc,
        net_surplus_usdc=net_surplus_usdc,
        cow_volume_usdc=cow_volume_usdc,
        amm_volume_usdc=amm_volume_usdc,
        filled_intents=len(seen_intents),
        total_intents=total_intents,
        dust_usdc=dust_usdc,
    )
