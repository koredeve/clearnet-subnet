"""CowRingHybridSolver: direct opposing & 3-way CoW ring netting + residual AMM split routing."""

from __future__ import annotations

from decimal import Decimal, ROUND_FLOOR, localcontext

from clearnet.engine.types import (
    AmmSwapLeg,
    BatchProblem,
    CowTransfer,
    ExecutionPlan,
    IntentFill,
    SwapIntent,
)
from clearnet.engine.verifier import USDC_MICRO, raw_to_usdc_micro, verify_plan
from .base import BaseSolver, PoolState
from .split_solver import MultiPoolSplitSolver, optimize_single_intent_amm


def _usdc_micro_to_raw(usdc_micro: int, decimals: int, price_usdc: float) -> int:
    with localcontext() as ctx:
        ctx.prec = 40
        val = (
            Decimal(usdc_micro)
            * (Decimal(10) ** decimals)
            / (Decimal(str(price_usdc)) * Decimal(USDC_MICRO))
        )
        return max(0, int(val.to_integral_value(rounding=ROUND_FLOOR)))


def _rate_ok(intent: SwapIntent, amt_in: int, amt_out: int) -> bool:
    """Exact integer cross-multiplication check: amt_out / amt_in >= min_out / intent.amount_in."""
    if amt_in <= 0:
        return False
    return amt_out * intent.amount_in >= intent.min_amount_out * amt_in


class CowRingHybridSolver(BaseSolver):
    """Flagship honest solver combining CoW pairs, 3-way rings, and multi-pool split routing."""

    name = "cow_ring_hybrid"

    def __init__(self, n_chunks: int = 16) -> None:
        self.n_chunks = n_chunks
        self._split_fallback = MultiPoolSplitSolver(n_chunks=n_chunks)

    def _build_cow_plan(self, problem: BatchProblem, order_largest_first: bool = True) -> ExecutionPlan:
        intent_map = {it.intent_id: it for it in problem.intents}
        remaining_in: dict[str, int] = {it.intent_id: it.amount_in for it in problem.intents}
        cow_out_recv: dict[str, int] = {it.intent_id: 0 for it in problem.intents}
        cow_transfers: list[CowTransfer] = []

        ordered = list(problem.intents)
        if order_largest_first:
            ordered.sort(
                key=lambda it: raw_to_usdc_micro(
                    it.amount_in,
                    problem.tokens[it.token_in].decimals,
                    problem.tokens[it.token_in].price_usdc,
                ),
                reverse=True,
            )

        # Phase 1A: Direct opposing pairs (A->B matched against B->A at mid-price)
        for i in range(len(ordered)):
            a = ordered[i]
            if remaining_in[a.intent_id] <= 0:
                continue
            for j in range(i + 1, len(ordered)):
                b = ordered[j]
                if remaining_in[b.intent_id] <= 0:
                    continue
                if a.token_in != b.token_out or a.token_out != b.token_in:
                    continue

                tok_a = problem.tokens[a.token_in]
                tok_b = problem.tokens[b.token_in]
                val_a = raw_to_usdc_micro(remaining_in[a.intent_id], tok_a.decimals, tok_a.price_usdc)
                val_b = raw_to_usdc_micro(remaining_in[b.intent_id], tok_b.decimals, tok_b.price_usdc)
                match_usdc = (min(val_a, val_b) * 999) // 1000
                if match_usdc <= 10 * USDC_MICRO:  # skip tiny dust matches (< $10)
                    continue

                amt_a = min(remaining_in[a.intent_id], _usdc_micro_to_raw(match_usdc, tok_a.decimals, tok_a.price_usdc))
                amt_b = min(remaining_in[b.intent_id], _usdc_micro_to_raw(match_usdc, tok_b.decimals, tok_b.price_usdc))
                if amt_a <= 0 or amt_b <= 0:
                    continue
                if not (_rate_ok(a, amt_a, amt_b) and _rate_ok(b, amt_b, amt_a)):
                    continue

                cow_transfers.append(CowTransfer(from_intent_id=a.intent_id, to_intent_id=b.intent_id, token=a.token_in, amount=amt_a))
                cow_transfers.append(CowTransfer(from_intent_id=b.intent_id, to_intent_id=a.intent_id, token=b.token_in, amount=amt_b))
                remaining_in[a.intent_id] -= amt_a
                remaining_in[b.intent_id] -= amt_b
                cow_out_recv[a.intent_id] += amt_b
                cow_out_recv[b.intent_id] += amt_a

        # Phase 1B: 3-way directed CoW rings (i1: A->B, i2: B->C, i3: C->A)
        n = len(ordered)
        for i in range(n):
            i1 = ordered[i]
            if remaining_in[i1.intent_id] <= 0:
                continue
            for j in range(n):
                if j == i:
                    continue
                i2 = ordered[j]
                if remaining_in[i2.intent_id] <= 0 or i2.token_in != i1.token_out:
                    continue
                for k in range(n):
                    if k == i or k == j:
                        continue
                    i3 = ordered[k]
                    if remaining_in[i3.intent_id] <= 0:
                        continue
                    if i3.token_in != i2.token_out or i3.token_out != i1.token_in:
                        continue

                    t1 = problem.tokens[i1.token_in]
                    t2 = problem.tokens[i2.token_in]
                    t3 = problem.tokens[i3.token_in]
                    v1 = raw_to_usdc_micro(remaining_in[i1.intent_id], t1.decimals, t1.price_usdc)
                    v2 = raw_to_usdc_micro(remaining_in[i2.intent_id], t2.decimals, t2.price_usdc)
                    v3 = raw_to_usdc_micro(remaining_in[i3.intent_id], t3.decimals, t3.price_usdc)
                    match_usdc = (min(v1, v2, v3) * 999) // 1000
                    if match_usdc <= 10 * USDC_MICRO:
                        continue

                    a1 = min(remaining_in[i1.intent_id], _usdc_micro_to_raw(match_usdc, t1.decimals, t1.price_usdc))
                    a2 = min(remaining_in[i2.intent_id], _usdc_micro_to_raw(match_usdc, t2.decimals, t2.price_usdc))
                    a3 = min(remaining_in[i3.intent_id], _usdc_micro_to_raw(match_usdc, t3.decimals, t3.price_usdc))
                    if a1 <= 0 or a2 <= 0 or a3 <= 0:
                        continue
                    if not (
                        _rate_ok(i1, a1, a2)
                        and _rate_ok(i2, a2, a3)
                        and _rate_ok(i3, a3, a1)
                    ):
                        continue

                    # i1 gives A to i3, i2 gives B to i1, i3 gives C to i2
                    cow_transfers.append(CowTransfer(from_intent_id=i1.intent_id, to_intent_id=i3.intent_id, token=i1.token_in, amount=a1))
                    cow_transfers.append(CowTransfer(from_intent_id=i2.intent_id, to_intent_id=i1.intent_id, token=i2.token_in, amount=a2))
                    cow_transfers.append(CowTransfer(from_intent_id=i3.intent_id, to_intent_id=i2.intent_id, token=i3.token_in, amount=a3))
                    remaining_in[i1.intent_id] -= a1
                    remaining_in[i2.intent_id] -= a2
                    remaining_in[i3.intent_id] -= a3
                    cow_out_recv[i1.intent_id] += a2
                    cow_out_recv[i2.intent_id] += a3
                    cow_out_recv[i3.intent_id] += a1

        # Phase 2: Route all residual unmatched amounts via multi-pool AMM split router
        state = PoolState.from_problem(problem)
        all_legs: list[AmmSwapLeg] = []
        fills: list[IntentFill] = []

        for intent in ordered:
            rem = remaining_in[intent.intent_id]
            cow_out = cow_out_recv[intent.intent_id]
            if rem > 0:
                amm_out, legs, next_state = optimize_single_intent_amm(
                    problem,
                    state,
                    intent.token_in,
                    intent.token_out,
                    rem,
                    n_chunks=self.n_chunks,
                    intent_id=intent.intent_id,
                )
                total_out = cow_out + amm_out
                if total_out < intent.min_amount_out:
                    if cow_out > 0:
                        # An intent participating in a CoW transfer couldn't clear its residual
                        return self._split_fallback.solve(problem)
                    # Unmatched intent is infeasible at this point in the ordering; skip it
                    continue
                state = next_state
                all_legs.extend(legs)
                fills.append(
                    IntentFill(
                        intent_id=intent.intent_id,
                        amount_in_filled=intent.amount_in,
                        amount_out_received=total_out,
                    )
                )
            else:
                if cow_out < intent.min_amount_out:
                    return self._split_fallback.solve(problem)
                fills.append(
                    IntentFill(
                        intent_id=intent.intent_id,
                        amount_in_filled=intent.amount_in,
                        amount_out_received=cow_out,
                    )
                )

        # Keep cow_transfers strictly referencing filled intents
        filled_ids = {f.intent_id for f in fills}
        valid_cow = [
            c for c in cow_transfers
            if c.from_intent_id in filled_ids and c.to_intent_id in filled_ids
        ]
        # Verify conservation before returning
        plan = ExecutionPlan(
            round_id=problem.round_id,
            fills=sorted(fills, key=lambda f: f.intent_id),
            cow_transfers=valid_cow,
            amm_legs=all_legs,
        )
        ver = verify_plan(problem, plan)
        if not ver.valid:
            return self._split_fallback.solve(problem)
        return plan

    def solve(self, problem: BatchProblem) -> ExecutionPlan:
        candidates = [
            self._build_cow_plan(problem, order_largest_first=True),
            self._build_cow_plan(problem, order_largest_first=False),
            self._split_fallback.solve(problem),
        ]
        best_plan = candidates[-1]
        best_net = -10**30
        for p in candidates:
            ver = verify_plan(problem, p)
            if ver.valid and ver.net_surplus_usdc > best_net:
                best_net = ver.net_surplus_usdc
                best_plan = p
        return best_plan
