"""Core Pydantic data models for ClearNet batch auctions and execution plans."""

from __future__ import annotations

import math
from typing import Literal
from pydantic import BaseModel, Field, field_validator, model_validator


class TokenInfo(BaseModel):
    symbol: str
    decimals: int = Field(ge=0, le=18)
    price_usdc: float = Field(gt=0)

    @field_validator("price_usdc")
    @classmethod
    def check_finite_positive_price(cls, v: float) -> float:
        if not math.isfinite(v) or v <= 0.0:
            raise ValueError("price_usdc must be finite and strictly positive")
        return v


class UniswapV2Pool(BaseModel):
    pool_id: str
    token0: str
    token1: str
    reserve0: int = Field(gt=0)
    reserve1: int = Field(gt=0)
    fee_bps: int = Field(default=30, ge=0, lt=10_000)


class V3TickRange(BaseModel):
    tick_lower: int
    tick_upper: int
    sqrt_price_lower: str  # raw-unit Decimal string: sqrt(amount1_raw / amount0_raw)
    sqrt_price_upper: str  # raw-unit Decimal string
    liquidity: int = Field(ge=0)

    @field_validator("tick_upper")
    @classmethod
    def check_tick_order(cls, v: int, info) -> int:
        tl = info.data.get("tick_lower")
        if tl is not None and v <= tl:
            raise ValueError("tick_upper must be strictly greater than tick_lower")
        return v


class UniswapV3Pool(BaseModel):
    pool_id: str
    token0: str
    token1: str
    sqrt_price_x96: str  # int encoded as str: floor(sqrt_price * 2**96)
    current_tick: int
    fee_bps: int = Field(default=5, ge=0, lt=10_000)
    ticks: list[V3TickRange] = Field(min_length=1)
    sqrt_price: str | None = None  # exact high-precision raw-unit sqrt price override


class CurveStablePool(BaseModel):
    pool_id: str
    tokens: list[str] = Field(min_length=2)
    decimals: list[int] = Field(min_length=2)
    balances: list[int] = Field(min_length=2)
    amplification: int = Field(gt=0)
    fee_bps: int = Field(default=4, ge=0, lt=10_000)
    rates: list[int] | None = None  # optional 1e18-scaled exchange rates for non-1:1 assets (e.g. wstETH)

    @field_validator("decimals")
    @classmethod
    def check_decimals(cls, v: list[int]) -> list[int]:
        if any(d < 0 or d > 18 for d in v):
            raise ValueError("decimals must be between 0 and 18")
        return v


class SwapIntent(BaseModel):
    intent_id: str
    user_id: str
    token_in: str
    token_out: str
    amount_in: int = Field(gt=0)
    min_amount_out: int = Field(ge=0)
    allow_partial: bool = False
    signer: str | None = None
    nonce: int | None = Field(default=None, ge=0)
    deadline: int | None = Field(default=None, ge=0)
    signature: str | None = None


class BatchProblem(BaseModel):
    round_id: str
    seed: int
    block_ref: int = 0
    numeraire: str = "USDC"
    gas_price_usdc: dict[str, int] = Field(
        default_factory=lambda: {
            "cow": 500_000,      # $0.50 per CoW peer-to-peer transfer
            "v2": 2_200_000,     # $2.20 per Uniswap V2 leg
            "v3": 3_100_000,     # $3.10 per Uniswap V3 leg
            "curve": 2_800_000,  # $2.80 per Curve StableSwap leg
        }
    )
    tokens: dict[str, TokenInfo]
    v2_pools: list[UniswapV2Pool] = Field(default_factory=list)
    v3_pools: list[UniswapV3Pool] = Field(default_factory=list)
    curve_pools: list[CurveStablePool] = Field(default_factory=list)
    intents: list[SwapIntent] = Field(min_length=1)
    require_intent_signatures: bool = False
    chain_id: int = Field(default=1, gt=0)
    verifying_contract: str = "0x000000000000000000000000000000000000c1eA"
    timestamp: int | None = Field(default=None, ge=0)
    token_addresses: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_problem_references(self) -> "BatchProblem":
        if not self.tokens:
            raise ValueError("tokens must not be empty")
        for g_k, g_v in self.gas_price_usdc.items():
            if g_v < 0:
                raise ValueError(f"gas_price_usdc[{g_k}] must be non-negative")
        seen_intents: set[str] = set()
        seen_signer_nonces: set[tuple[str, int]] = set()
        for idx, it in enumerate(self.intents):
            if it.intent_id in seen_intents:
                raise ValueError(f"duplicate intent_id {it.intent_id!r}")
            seen_intents.add(it.intent_id)
            if it.signer and it.nonce is not None:
                sn_key = (it.signer.lower(), int(it.nonce))
                if sn_key in seen_signer_nonces:
                    raise ValueError(f"duplicate signer nonce ({it.signer}, {it.nonce})")
                seen_signer_nonces.add(sn_key)
            if it.token_in not in self.tokens:
                raise ValueError(f"intents[{idx}].token_in {it.token_in!r} not in problem.tokens")
            if it.token_out not in self.tokens:
                raise ValueError(f"intents[{idx}].token_out {it.token_out!r} not in problem.tokens")
            if it.token_in == it.token_out:
                raise ValueError(f"intents[{idx}] token_in == token_out ({it.token_in!r})")
        seen_pools: set[str] = set()
        for p in self.v2_pools:
            if p.pool_id in seen_pools:
                raise ValueError(f"duplicate pool_id {p.pool_id!r}")
            seen_pools.add(p.pool_id)
            if p.token0 not in self.tokens or p.token1 not in self.tokens:
                raise ValueError(f"v2_pool {p.pool_id!r} references unknown token")
        for p in self.v3_pools:
            if p.pool_id in seen_pools:
                raise ValueError(f"duplicate pool_id {p.pool_id!r}")
            seen_pools.add(p.pool_id)
            if p.token0 not in self.tokens or p.token1 not in self.tokens:
                raise ValueError(f"v3_pool {p.pool_id!r} references unknown token")
        for p in self.curve_pools:
            if p.pool_id in seen_pools:
                raise ValueError(f"duplicate pool_id {p.pool_id!r}")
            seen_pools.add(p.pool_id)
            if any(tok not in self.tokens for tok in p.tokens):
                raise ValueError(f"curve_pool {p.pool_id!r} references unknown token")
        return self


class IntentFill(BaseModel):
    intent_id: str
    amount_in_filled: int = Field(gt=0)
    amount_out_received: int = Field(ge=0)


class CowTransfer(BaseModel):
    from_intent_id: str
    to_intent_id: str
    token: str
    amount: int = Field(gt=0)


class AmmSwapLeg(BaseModel):
    intent_id: str | None = None
    pool_id: str
    pool_type: Literal["v2", "v3", "curve"]
    token_in: str
    token_out: str
    amount_in: int = Field(gt=0)
    expected_amount_out: int = Field(ge=0)


class ExecutionPlan(BaseModel):
    round_id: str
    fills: list[IntentFill] = Field(default_factory=list)
    cow_transfers: list[CowTransfer] = Field(default_factory=list)
    amm_legs: list[AmmSwapLeg] = Field(default_factory=list)


class VerificationResult(BaseModel):
    valid: bool
    reason: str
    gross_surplus_usdc: int = 0
    gas_cost_usdc: int = 0
    net_surplus_usdc: int = 0
    cow_volume_usdc: int = 0
    amm_volume_usdc: int = 0
    filled_intents: int = 0
    total_intents: int = 0
    dust_usdc: int = 0
