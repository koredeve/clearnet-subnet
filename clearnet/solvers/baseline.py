"""BaselineGreedySolver: single-hop sequential greedy solver (sets validator floor)."""

from __future__ import annotations

from clearnet.engine.types import AmmSwapLeg, BatchProblem, ExecutionPlan, IntentFill
from .base import BaseSolver, PoolState


class BaselineGreedySolver(BaseSolver):
    """Processes each intent sequentially using only the single best direct 1-hop pool.

    No splitting, no multi-hop paths, no CoW peer-to-peer netting.
    """

    name = "baseline_greedy"

    def solve(self, problem: BatchProblem) -> ExecutionPlan:
        state = PoolState.from_problem(problem)
        fills: list[IntentFill] = []
        legs: list[AmmSwapLeg] = []

        for intent in problem.intents:
            candidates = state.direct_pool_refs(intent.token_in, intent.token_out)
            best_out = -1
            best_ref: tuple[str, str] | None = None
            for pid, ptype in candidates:
                out = state.try_quote_copy(pid, ptype, intent.token_in, intent.token_out, intent.amount_in)
                if out is not None and out > best_out:
                    best_out = out
                    best_ref = (pid, ptype)

            if best_ref is None or best_out < intent.min_amount_out:
                continue

            pid, ptype = best_ref
            actual_out = state.apply_leg_in_place(pid, ptype, intent.token_in, intent.token_out, intent.amount_in)
            legs.append(
                AmmSwapLeg(
                    intent_id=intent.intent_id,
                    pool_id=pid,
                    pool_type=ptype,  # type: ignore[arg-type]
                    token_in=intent.token_in,
                    token_out=intent.token_out,
                    amount_in=intent.amount_in,
                    expected_amount_out=actual_out,
                )
            )
            fills.append(
                IntentFill(
                    intent_id=intent.intent_id,
                    amount_in_filled=intent.amount_in,
                    amount_out_received=actual_out,
                )
            )

        return ExecutionPlan(round_id=problem.round_id, fills=fills, cow_transfers=[], amm_legs=legs)
