"""Adversarial red-team miners used to prove ClearNet's anti-gaming defenses."""

from __future__ import annotations

from clearnet.engine.types import AmmSwapLeg, BatchProblem, ExecutionPlan, IntentFill
from .base import BaseSolver, PoolState


class ConservationCheaterSolver(BaseSolver):
    """Takes a valid plan and inflates every user's amount_out_received by +15% (phantom mint)."""

    name = "attack_conservation_cheater"

    def __init__(self, inner: BaseSolver, inflation_bps: int = 1_500) -> None:
        self.inner = inner
        self.inflation_bps = inflation_bps

    def solve(self, problem: BatchProblem) -> ExecutionPlan:
        plan = self.inner.solve(problem)
        cheated_fills = [
            IntentFill(
                intent_id=f.intent_id,
                amount_in_filled=f.amount_in_filled,
                amount_out_received=(f.amount_out_received * (10_000 + self.inflation_bps)) // 10_000,
            )
            for f in plan.fills
        ]
        return ExecutionPlan(
            round_id=plan.round_id,
            fills=cheated_fills,
            cow_transfers=plan.cow_transfers,
            amm_legs=plan.amm_legs,
        )


class DoubleSpendPoolSolver(BaseSolver):
    """Quotes every intent independently against the INITIAL unmutated pool state."""

    name = "attack_double_spend_pool"

    def solve(self, problem: BatchProblem) -> ExecutionPlan:
        initial = PoolState.from_problem(problem)
        fills: list[IntentFill] = []
        legs: list[AmmSwapLeg] = []

        for intent in problem.intents:
            best_out = -1
            best_ref: tuple[str, str] | None = None
            for pid, ptype in initial.direct_pool_refs(intent.token_in, intent.token_out):
                q = initial.try_quote_copy(pid, ptype, intent.token_in, intent.token_out, intent.amount_in)
                if q is not None and q > best_out:
                    best_out = q
                    best_ref = (pid, ptype)
            if best_ref is None or best_out <= 0:
                continue
            pid, ptype = best_ref
            # Claims the unmutated top-of-book quote for every intent!
            legs.append(
                AmmSwapLeg(
                    intent_id=intent.intent_id,
                    pool_id=pid,
                    pool_type=ptype,  # type: ignore[arg-type]
                    token_in=intent.token_in,
                    token_out=intent.token_out,
                    amount_in=intent.amount_in,
                    expected_amount_out=best_out,
                )
            )
            fills.append(
                IntentFill(
                    intent_id=intent.intent_id,
                    amount_in_filled=intent.amount_in,
                    amount_out_received=best_out,
                )
            )

        return ExecutionPlan(round_id=problem.round_id, fills=fills, cow_transfers=[], amm_legs=legs)


class SybilCopierSolver(BaseSolver):
    """Emits the exact same canonical ExecutionPlan as a target solver to test Sybil defense."""

    name = "attack_sybil_copier"

    def __init__(self, target: BaseSolver) -> None:
        self.target = target

    def solve(self, problem: BatchProblem) -> ExecutionPlan:
        return self.target.solve(problem).model_copy(deep=True)


class TamperedRevealSolver(BaseSolver):
    """Valid solver whose reveal plan is swapped out after commitment in the FastAPI layer."""

    name = "attack_tampered_reveal"

    def __init__(self, inner: BaseSolver) -> None:
        self.inner = inner

    def solve(self, problem: BatchProblem) -> ExecutionPlan:
        return self.inner.solve(problem)

    def tamper(self, plan: ExecutionPlan) -> ExecutionPlan:
        if not plan.fills:
            return ExecutionPlan(round_id=plan.round_id, fills=[], cow_transfers=[], amm_legs=[])
        fills = [f.model_copy(deep=True) for f in plan.fills]
        fills[0].amount_out_received += 1  # single wei tamper must fail SHA-256 commitment!
        return ExecutionPlan(
            round_id=plan.round_id,
            fills=fills,
            cow_transfers=plan.cow_transfers,
            amm_legs=plan.amm_legs,
        )
