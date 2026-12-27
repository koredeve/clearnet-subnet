"""Deterministic per-intent clearing-house execution verifier (strict attribution & conservation)."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, ROUND_FLOOR, localcontext

from .amm_math import AmmError, simulate_amm_leg
from .types import BatchProblem, ExecutionPlan, VerificationResult
from clearnet.settlement.eip712 import verify_intent_eip712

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


def verify_plan(
    problem: BatchProblem,
    plan: ExecutionPlan,
    *,
    now_ts: int | None = None,
) -> VerificationResult:
    """Verify an ExecutionPlan against a BatchProblem with strict per-intent conservation.

    Rules enforced:
    1. round_id must match; fills must be non-empty; oracle & gas prices must be valid.
    2. No duplicate intent fills; every intent fill obeys exact integer limit-price math.
    3. Conservation-bearing CoW transfers: each transfer debits sender's per-intent balance
       and credits recipient's per-intent balance before AMM routing.
    4. Strict per-intent AMM attribution & cycle prevention:
       - Every AmmSwapLeg must carry a valid filled intent_id.
       - The intent's own per-intent ledger must hold >= leg.amount_in of leg.token_in.
       - Rejects closed cycles: endpoint reversals (`leg.token_out == intent.token_in`
         or `leg.token_in == intent.token_out`) AND arbitrary intermediate-token cycles
         via per-intent directed token-graph acyclicity.
       - Sequential pool replay blocks double-spending top-of-book ticks or reserves.
    5. Per-intent settlement: each filled intent's ledger balance of intent.token_out must
       be >= fill.amount_out_received (no cross-intent cycle profit siphoning).
    6. Truthful CoW volume: credited CoW volume equals verified unrouted P2P flow.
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

    intent_bal: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    user_in_by_token: dict[str, int] = defaultdict(int)
    user_out_by_token: dict[str, int] = defaultdict(int)
    amm_in_by_token: dict[str, int] = defaultdict(int)
    amm_out_by_token: dict[str, int] = defaultdict(int)

    seen_intents: set[str] = set()
    fill_map = {}
    gross_surplus_usdc = 0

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
        fill_map[fill.intent_id] = fill

        if fill.amount_in_filled <= 0 or fill.amount_out_received < 0:
            return VerificationResult(
                valid=False,
                reason=f"invalid fill amounts for {fill.intent_id}",
                total_intents=total_intents,
            )

        if problem.require_intent_signatures or intent.signature is not None:
            sig_ok, sig_err = verify_intent_eip712(
                intent,
                chain_id=problem.chain_id,
                verifying_contract=problem.verifying_contract,
                now_ts=problem.timestamp if now_ts is None else now_ts,
                token_addresses=problem.token_addresses,
            )
            if not sig_ok:
                return VerificationResult(
                    valid=False,
                    reason=f"invalid_intent_signature:{intent.intent_id}:{sig_err}",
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

        # Seed per-intent escrow with user's supplied input
        intent_bal[fill.intent_id][intent.token_in] += fill.amount_in_filled
        user_in_by_token[intent.token_in] += fill.amount_in_filled
        user_out_by_token[intent.token_out] += fill.amount_out_received

        out_tok = problem.tokens[intent.token_out]
        surplus_raw = fill.amount_out_received - min_required_out
        if surplus_raw > 0:
            gross_surplus_usdc += raw_to_usdc_micro(surplus_raw, out_tok.decimals, out_tok.price_usdc)

    # Apply conservation-bearing CoW transfers between per-intent ledgers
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
        if intent_bal[tr.from_intent_id][tr.token] < tr.amount:
            return VerificationResult(
                valid=False,
                reason=(
                    f"cow_transfer[{idx}] conservation deficit on {tr.from_intent_id} "
                    f"for {tr.token}: have {intent_bal[tr.from_intent_id][tr.token]} < {tr.amount}"
                ),
                total_intents=total_intents,
            )
        intent_bal[tr.from_intent_id][tr.token] -= tr.amount
        intent_bal[tr.to_intent_id][tr.token] += tr.amount
        cow_raw_by_token[tr.token] += tr.amount

    # Replay AMM legs sequentially against shared pools & per-intent escrow
    amm_counts = {"v2": 0, "v3": 0, "curve": 0}
    amm_volume_usdc = 0
    intent_adj: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for idx, leg in enumerate(plan.amm_legs):
        if leg.token_in not in problem.tokens or leg.token_out not in problem.tokens:
            return VerificationResult(
                valid=False,
                reason=f"unknown token in amm_leg[{idx}]",
                total_intents=total_intents,
            )
        if not leg.intent_id or leg.intent_id not in seen_intents:
            return VerificationResult(
                valid=False,
                reason=f"amm_leg[{idx}] missing or unfilled intent_id",
                total_intents=total_intents,
            )
        intent = intent_map[leg.intent_id]
        if leg.token_in == leg.token_out:
            return VerificationResult(
                valid=False,
                reason=f"amm_leg[{idx}] self-loop on {leg.intent_id} ({leg.token_in}->{leg.token_out})",
                total_intents=total_intents,
            )
        if leg.token_out == intent.token_in or leg.token_in == intent.token_out:
            return VerificationResult(
                valid=False,
                reason=f"amm_leg[{idx}] closed cycle / reverse leg on {leg.intent_id} ({leg.token_in}->{leg.token_out})",
                total_intents=total_intents,
            )
        # Per-intent directed token graph acyclicity check (blocks intermediate-token cycles)
        adj = intent_adj[leg.intent_id]
        if leg.token_out in adj:
            stack = [leg.token_out]
            seen_nodes = {leg.token_out}
            while stack:
                cur_tok = stack.pop()
                if cur_tok == leg.token_in:
                    return VerificationResult(
                        valid=False,
                        reason=(
                            f"amm_leg[{idx}] intermediate closed cycle on {leg.intent_id} "
                            f"({leg.token_in}->{leg.token_out})"
                        ),
                        total_intents=total_intents,
                    )
                for nxt in adj.get(cur_tok, ()):
                    if nxt not in seen_nodes:
                        seen_nodes.add(nxt)
                        stack.append(nxt)
        adj[leg.token_in].add(leg.token_out)
        if intent_bal[leg.intent_id][leg.token_in] < leg.amount_in:
            return VerificationResult(
                valid=False,
                reason=(
                    f"amm_leg[{idx}] unfunded {leg.token_in} on {leg.intent_id}: "
                    f"have {intent_bal[leg.intent_id][leg.token_in]} < need {leg.amount_in}"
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

        intent_bal[leg.intent_id][leg.token_in] -= leg.amount_in
        intent_bal[leg.intent_id][leg.token_out] += actual_out
        amm_in_by_token[leg.token_in] += leg.amount_in
        amm_out_by_token[leg.token_out] += actual_out
        amm_counts[leg.pool_type] += 1

        in_tok = problem.tokens[leg.token_in]
        amm_volume_usdc += raw_to_usdc_micro(leg.amount_in, in_tok.decimals, in_tok.price_usdc)

    # Settle each intent's payout from its own ledger & sum remaining dust
    dust_usdc = 0
    for iid in seen_intents:
        intent = intent_map[iid]
        fill = fill_map[iid]
        avail_out = intent_bal[iid][intent.token_out]
        if avail_out < fill.amount_out_received:
            return VerificationResult(
                valid=False,
                reason=(
                    f"conservation violated for {iid} ({intent.token_out}): "
                    f"deficit {fill.amount_out_received - avail_out}"
                ),
                total_intents=total_intents,
            )
        intent_bal[iid][intent.token_out] -= fill.amount_out_received
        for tok_sym, rem in intent_bal[iid].items():
            if rem < 0:
                return VerificationResult(
                    valid=False,
                    reason=f"conservation violated for {tok_sym} on {iid}: deficit {-rem}",
                    total_intents=total_intents,
                )
            if rem > 0 and tok_sym in problem.tokens:
                tok = problem.tokens[tok_sym]
                dust_usdc += raw_to_usdc_micro(rem, tok.decimals, tok.price_usdc)

    # Truthful CoW volume: only token flow bypassing AMMs in both directions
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
