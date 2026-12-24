"""MultiPoolSplitSolver: multi-hop + discrete marginal-rate split routing across V2, V3, and Curve."""

from __future__ import annotations

from dataclasses import dataclass

from clearnet.engine.amm_math import AmmError
from clearnet.engine.types import (
    AmmSwapLeg,
    BatchProblem,
    ExecutionPlan,
    IntentFill,
    SwapIntent,
)
from clearnet.engine.verifier import raw_to_usdc_micro, verify_plan
from .base import BaseSolver, PoolState, merge_consecutive_legs


@dataclass(frozen=True)
class CandidateRoute:
    hops: tuple[tuple[str, str, str, str], ...]  # (pool_id, pool_type, token_in, token_out)


def discover_routes(state: PoolState, token_in: str, token_out: str) -> list[CandidateRoute]:
    """Find all direct 1-hop pools and 2-hop paths between token_in and token_out."""
    routes: list[CandidateRoute] = []
    for pid, ptype in state.direct_pool_refs(token_in, token_out):
        routes.append(CandidateRoute(hops=((pid, ptype, token_in, token_out),)))

    # Collect all neighbor tokens reachable from token_in
    all_tokens: set[str] = set()
    for p in state.v2.values():
        all_tokens.add(p.token0); all_tokens.add(p.token1)
    for p in state.v3.values():
        all_tokens.add(p.token0); all_tokens.add(p.token1)
    for p in state.curve.values():
        all_tokens.update(p.tokens)

    for mid in sorted(all_tokens):
        if mid == token_in or mid == token_out:
            continue
        first_refs = state.direct_pool_refs(token_in, mid)
        if not first_refs:
            continue
        second_refs = state.direct_pool_refs(mid, token_out)
        if not second_refs:
            continue
        # Cap combinations per intermediate token to keep solving sub-second
        for p1, t1 in first_refs[:2]:
            for p2, t2 in second_refs[:2]:
                if p1 == p2:
                    continue
                routes.append(
                    CandidateRoute(
                        hops=((p1, t1, token_in, mid), (p2, t2, mid, token_out))
                    )
                )
    return routes


def _try_route_on_copy(state: PoolState, route: CandidateRoute, amount_in: int) -> int | None:
    tmp = state.clone()
    cur = amount_in
    for pid, ptype, tin, tout in route.hops:
        try:
            cur = tmp.apply_leg_in_place(pid, ptype, tin, tout, cur)
        except AmmError:
            return None
    return cur


def _apply_route_in_place(
    state: PoolState,
    route: CandidateRoute,
    amount_in: int,
    intent_id: str | None = None,
) -> tuple[int, list[AmmSwapLeg]]:
    cur = amount_in
    legs: list[AmmSwapLeg] = []
    for pid, ptype, tin, tout in route.hops:
        out = state.apply_leg_in_place(pid, ptype, tin, tout, cur)
        legs.append(
            AmmSwapLeg(
                intent_id=intent_id,
                pool_id=pid,
                pool_type=ptype,  # type: ignore[arg-type]
                token_in=tin,
                token_out=tout,
                amount_in=cur,
                expected_amount_out=out,
            )
        )
        cur = out
    return cur, legs


def _route_gas_usdc(problem: BatchProblem, route: CandidateRoute) -> int:
    gas = problem.gas_price_usdc
    return sum(gas.get(ptype, 2_500_000) for _, ptype, _, _ in route.hops)


def optimize_single_intent_amm(
    problem: BatchProblem,
    state: PoolState,
    token_in: str,
    token_out: str,
    amount_in: int,
    n_chunks: int = 12,
    intent_id: str | None = None,
) -> tuple[int, list[AmmSwapLeg], PoolState]:
    """Find best gas-aware AMM execution (single route vs water-filled split) for one amount."""
    if amount_in <= 0:
        return 0, [], state.clone()

    routes = discover_routes(state, token_in, token_out)
    if not routes:
        return 0, [], state.clone()

    out_tok = problem.tokens[token_out]

    # Candidate A: best single route (1-hop or 2-hop), net of gas
    best_single_net = -10**30
    best_single_out = 0
    best_single_legs: list[AmmSwapLeg] = []
    best_single_state: PoolState | None = None

    for route in routes:
        tmp = state.clone()
        try:
            out, legs = _apply_route_in_place(tmp, route, amount_in, intent_id=intent_id)
        except AmmError:
            continue
        val_usdc = raw_to_usdc_micro(out, out_tok.decimals, out_tok.price_usdc)
        net = val_usdc - _route_gas_usdc(problem, route)
        if net > best_single_net:
            best_single_net = net
            best_single_out = out
            best_single_legs = legs
            best_single_state = tmp

    # Candidate B: marginal-rate water-filling split across top routes
    # Keep top 5 candidate routes ranked by full-amount quote to stay fast
    ranked: list[tuple[int, CandidateRoute]] = []
    for r in routes:
        q = _try_route_on_copy(state, r, amount_in)
        if q is not None:
            ranked.append((q, r))
    ranked.sort(key=lambda x: x[0], reverse=True)
    top_routes = [r for _, r in ranked[:5]]

    # Also include top routes by small-chunk quote (catches deep-narrow V3 or Curve pools)
    probe = max(1, amount_in // n_chunks)
    probe_ranked: list[tuple[int, CandidateRoute]] = []
    for r in routes:
        q = _try_route_on_copy(state, r, probe)
        if q is not None:
            probe_ranked.append((q, r))
    probe_ranked.sort(key=lambda x: x[0], reverse=True)
    seen_r = set(top_routes)
    for _, r in probe_ranked[:4]:
        if r not in seen_r:
            top_routes.append(r)
            seen_r.add(r)

    best_split_net = best_single_net
    best_split_out = best_single_out
    best_split_legs = best_single_legs
    best_split_state = best_single_state

    if len(top_routes) >= 2 and amount_in >= n_chunks:
        chunk_alloc: dict[CandidateRoute, int] = {}
        sim = state.clone()
        rem = amount_in
        base_chunk = amount_in // n_chunks
        ok = True
        for i in range(n_chunks):
            c_amt = rem if i == n_chunks - 1 else base_chunk
            rem -= c_amt
            best_q = -1
            best_r: CandidateRoute | None = None
            for r in top_routes:
                q = _try_route_on_copy(sim, r, c_amt)
                if q is not None and q > best_q:
                    best_q = q
                    best_r = r
            if best_r is None:
                ok = False
                break
            _apply_route_in_place(sim, best_r, c_amt)
            chunk_alloc[best_r] = chunk_alloc.get(best_r, 0) + c_amt

        if ok and chunk_alloc:
            # Replay consolidated per-route allocations (1 set of legs per active route)
            # to minimize gas cost cleanly without redundant chunks.
            replay_state = state.clone()
            split_legs: list[AmmSwapLeg] = []
            split_out = 0
            try:
                for r, r_amt in chunk_alloc.items():
                    if r_amt <= 0:
                        continue
                    out_r, legs_r = _apply_route_in_place(replay_state, r, r_amt, intent_id=intent_id)
                    split_out += out_r
                    split_legs.extend(legs_r)
                split_legs = merge_consecutive_legs(state, split_legs)
                # Re-verify exact output after merging legs
                final_state = state.clone()
                split_out = 0
                for leg in split_legs:
                    leg_out = final_state.apply_leg_in_place(
                        leg.pool_id, leg.pool_type, leg.token_in, leg.token_out, leg.amount_in
                    )
                    leg.expected_amount_out = leg_out
                    if leg.token_out == token_out:
                        split_out += leg_out
                gas_sum = sum(problem.gas_price_usdc.get(l.pool_type, 2_500_000) for l in split_legs)
                val_usdc = raw_to_usdc_micro(split_out, out_tok.decimals, out_tok.price_usdc)
                net_split = val_usdc - gas_sum
                if net_split > best_split_net:
                    best_split_net = net_split
                    best_split_out = split_out
                    best_split_legs = split_legs
                    best_split_state = final_state
            except AmmError:
                pass

    if best_split_state is None:
        return 0, [], state.clone()
    return best_split_out, best_split_legs, best_split_state


class MultiPoolSplitSolver(BaseSolver):
    """Splits orders across V2, V3 multi-tick, Curve, and 2-hop routes to minimize slippage."""

    name = "multipool_split"

    def __init__(self, n_chunks: int = 12) -> None:
        self.n_chunks = n_chunks

    def _solve_order(self, problem: BatchProblem, ordered_intents: list[SwapIntent]) -> ExecutionPlan:
        state = PoolState.from_problem(problem)
        fills: list[IntentFill] = []
        all_legs: list[AmmSwapLeg] = []

        for intent in ordered_intents:
            out_amt, legs, next_state = optimize_single_intent_amm(
                problem,
                state,
                intent.token_in,
                intent.token_out,
                intent.amount_in,
                n_chunks=self.n_chunks,
                intent_id=intent.intent_id,
            )
            if not legs or out_amt < intent.min_amount_out:
                continue
            state = next_state
            all_legs.extend(legs)
            fills.append(
                IntentFill(
                    intent_id=intent.intent_id,
                    amount_in_filled=intent.amount_in,
                    amount_out_received=out_amt,
                )
            )

        return ExecutionPlan(round_id=problem.round_id, fills=fills, cow_transfers=[], amm_legs=all_legs)

    def solve(self, problem: BatchProblem) -> ExecutionPlan:
        # Try original order and largest-first order; pick highest verified net surplus
        largest_first = sorted(
            problem.intents,
            key=lambda it: raw_to_usdc_micro(
                it.amount_in,
                problem.tokens[it.token_in].decimals,
                problem.tokens[it.token_in].price_usdc,
            ),
            reverse=True,
        )
        candidates = [
            self._solve_order(problem, list(problem.intents)),
            self._solve_order(problem, largest_first),
        ]
        best_plan = candidates[0]
        best_score = -10**30
        for plan in candidates:
            ver = verify_plan(problem, plan)
            if ver.valid and ver.net_surplus_usdc > best_score:
                best_score = ver.net_surplus_usdc
                best_plan = plan
        return best_plan
