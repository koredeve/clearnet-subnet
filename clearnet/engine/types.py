"""Core Pydantic data models for ClearNet batch auctions and execution plans."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field, field_validator


class TokenInfo(BaseModel):
    symbol: str
    decimals: int = Field(ge=0, le=18)
    price_usdc: float = Field(gt=0)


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
