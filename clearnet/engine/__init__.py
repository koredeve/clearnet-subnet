"""Deterministic AMM math, batch-problem generation, and execution-plan verification."""

from .types import (
    AmmSwapLeg,
    BatchProblem,
    CowTransfer,
    CurveStablePool,
    ExecutionPlan,
    IntentFill,
    SwapIntent,
    TokenInfo,
    UniswapV2Pool,
    UniswapV3Pool,
    V3TickRange,
    VerificationResult,
)
from .amm_math import (
    quote_and_apply_curve,
    quote_and_apply_v2,
    quote_and_apply_v3,
    simulate_amm_leg,
)
from .verifier import verify_plan
from .generator import DEFAULT_PRICES_USDC, fetch_live_spot_prices, generate_batch

__all__ = [
    "AmmSwapLeg",
    "BatchProblem",
    "CowTransfer",
    "CurveStablePool",
    "DEFAULT_PRICES_USDC",
    "ExecutionPlan",
    "IntentFill",
    "SwapIntent",
    "TokenInfo",
    "UniswapV2Pool",
    "UniswapV3Pool",
    "V3TickRange",
    "VerificationResult",
    "fetch_live_spot_prices",
    "generate_batch",
    "quote_and_apply_curve",
    "quote_and_apply_v2",
    "quote_and_apply_v3",
    "simulate_amm_leg",
    "verify_plan",
]
