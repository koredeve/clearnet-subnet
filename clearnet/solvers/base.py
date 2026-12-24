"""Abstract solver base class and shared pool-cloning/quoting helpers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from clearnet.engine.amm_math import AmmError, quote_and_apply_curve, quote_and_apply_v2, quote_and_apply_v3
from clearnet.engine.types import (
    AmmSwapLeg,
    BatchProblem,
    CurveStablePool,
    ExecutionPlan,
    UniswapV2Pool,
    UniswapV3Pool,
)


@dataclass
class PoolState:
    v2: dict[str, UniswapV2Pool]
    v3: dict[str, UniswapV3Pool]
    curve: dict[str, CurveStablePool]

    @classmethod
    def from_problem(cls, problem: BatchProblem) -> "PoolState":
        return cls(
            v2={p.pool_id: p.model_copy(deep=True) for p in problem.v2_pools},
            v3={p.pool_id: p.model_copy(deep=True) for p in problem.v3_pools},
            curve={p.pool_id: p.model_copy(deep=True) for p in problem.curve_pools},
        )

    def clone(self) -> "PoolState":
        return PoolState(
            v2={k: v.model_copy(deep=True) for k, v in self.v2.items()},
            v3={k: v.model_copy(deep=True) for k, v in self.v3.items()},
            curve={k: v.model_copy(deep=True) for k, v in self.curve.items()},
        )

    def direct_pool_refs(self, token_in: str, token_out: str) -> list[tuple[str, str]]:
        """Return list of (pool_id, pool_type) connecting token_in -> token_out directly."""
        refs: list[tuple[str, str]] = []
        for pid, p in self.v2.items():
            if {p.token0, p.token1} == {token_in, token_out}:
                refs.append((pid, "v2"))
        for pid, p in self.v3.items():
            if {p.token0, p.token1} == {token_in, token_out}:
                refs.append((pid, "v3"))
        for pid, p in self.curve.items():
            if token_in in p.tokens and token_out in p.tokens:
                refs.append((pid, "curve"))
        return refs

    def apply_leg_in_place(
        self,
        pool_id: str,
        pool_type: str,
        token_in: str,
        token_out: str,
        amount_in: int,
    ) -> int:
        if pool_type == "v2":
            return quote_and_apply_v2(self.v2[pool_id], token_in, amount_in, token_out)
        if pool_type == "v3":
            return quote_and_apply_v3(self.v3[pool_id], token_in, amount_in, token_out)
        if pool_type == "curve":
            return quote_and_apply_curve(self.curve[pool_id], token_in, amount_in, token_out)
        raise AmmError(f"unknown pool_type {pool_type}")

    def try_quote_copy(
        self,
        pool_id: str,
        pool_type: str,
        token_in: str,
        token_out: str,
        amount_in: int,
    ) -> int | None:
        try:
            if pool_type == "v2":
                return quote_and_apply_v2(self.v2[pool_id].model_copy(deep=True), token_in, amount_in, token_out)
            if pool_type == "v3":
                return quote_and_apply_v3(self.v3[pool_id].model_copy(deep=True), token_in, amount_in, token_out)
            if pool_type == "curve":
                return quote_and_apply_curve(self.curve[pool_id].model_copy(deep=True), token_in, amount_in, token_out)
        except AmmError:
            return None
        return None


def merge_consecutive_legs(state_initial: PoolState, legs: list[AmmSwapLeg]) -> list[AmmSwapLeg]:
    """Consolidate adjacent legs hitting the same intent, pool, and direction to save gas."""
    if not legs:
        return []
    merged_spec: list[tuple[str | None, str, str, str, str, int]] = []
    for leg in legs:
        key = (leg.intent_id, leg.pool_id, leg.pool_type, leg.token_in, leg.token_out)
        if merged_spec and merged_spec[-1][:5] == key:
            prev = merged_spec[-1]
            merged_spec[-1] = (prev[0], prev[1], prev[2], prev[3], prev[4], prev[5] + leg.amount_in)
        else:
            merged_spec.append((leg.intent_id, leg.pool_id, leg.pool_type, leg.token_in, leg.token_out, leg.amount_in))

    # Replay cleanly to get exact expected outputs
    sim = state_initial.clone()
    out_legs: list[AmmSwapLeg] = []
    for iid, pid, ptype, tin, tout, amt_in in merged_spec:
        actual_out = sim.apply_leg_in_place(pid, ptype, tin, tout, amt_in)
        out_legs.append(
            AmmSwapLeg(
                intent_id=iid,
                pool_id=pid,
                pool_type=ptype,  # type: ignore[arg-type]
                token_in=tin,
                token_out=tout,
                amount_in=amt_in,
                expected_amount_out=actual_out,
            )
        )
    return out_legs


class BaseSolver(ABC):
    """Base interface for all ClearNet solver miners."""

    name: str = "base"

    @abstractmethod
    def solve(self, problem: BatchProblem) -> ExecutionPlan:
        """Compute an ExecutionPlan for the given BatchProblem."""
