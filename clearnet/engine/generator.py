"""Randomized multi-venue DeFi batch-auction problem generator."""

from __future__ import annotations

from decimal import Decimal, localcontext
import math
import random
from typing import Mapping

import httpx

from .amm_math import Q96, quote_and_apply_curve, quote_and_apply_v2, quote_and_apply_v3
from .types import (
    BatchProblem,
    CurveStablePool,
    SwapIntent,
    TokenInfo,
    UniswapV2Pool,
    UniswapV3Pool,
    V3TickRange,
)

DEFAULT_PRICES_USDC: dict[str, float] = {
    "USDC": 1.0,
    "USDT": 1.0,
    "DAI": 1.0,
    "WETH": 2_400.0,
    "WBTC": 88_000.0,
    "wstETH": 2_856.0,  # ~1.19x WETH staking ratio
}

TOKEN_DECIMALS: dict[str, int] = {
    "USDC": 6,
    "USDT": 6,
    "DAI": 18,
    "WETH": 18,
    "WBTC": 8,
    "wstETH": 18,
}


def canonical_epoch_prices(seed: int) -> dict[str, float]:
    """Derive deterministic oracle prices purely from chain-anchored seed (zero external drift)."""
    rng = random.Random(int(seed) ^ 0x434C_4541_524E_4554)
    return {
        "USDC": 1.0,
        "USDT": round(DEFAULT_PRICES_USDC["USDT"] * rng.uniform(0.9995, 1.0005), 6),
        "DAI": round(DEFAULT_PRICES_USDC["DAI"] * rng.uniform(0.9995, 1.0005), 6),
        "WETH": round(DEFAULT_PRICES_USDC["WETH"] * rng.uniform(0.97, 1.03), 4),
        "WBTC": round(DEFAULT_PRICES_USDC["WBTC"] * rng.uniform(0.97, 1.03), 2),
        "wstETH": round(DEFAULT_PRICES_USDC["wstETH"] * rng.uniform(0.97, 1.03), 4),
    }


def fetch_live_spot_prices(timeout_s: float = 3.0) -> dict[str, float]:
    """Fetch live spot prices from CoinGecko with clean fallback to defaults."""
    prices = dict(DEFAULT_PRICES_USDC)
    url = (
        "https://api.coingecko.com/api/v3/simple/price"
        "?ids=ethereum,wrapped-bitcoin,wrapped-steth,tether,dai&vs_currencies=usd"
    )
    try:
        resp = httpx.get(url, timeout=timeout_s)
        if resp.status_code == 200:
            data = resp.json()
            if "ethereum" in data and "usd" in data["ethereum"]:
                prices["WETH"] = float(data["ethereum"]["usd"])
            if "wrapped-bitcoin" in data and "usd" in data["wrapped-bitcoin"]:
                prices["WBTC"] = float(data["wrapped-bitcoin"]["usd"])
            if "wrapped-steth" in data and "usd" in data["wrapped-steth"]:
                prices["wstETH"] = float(data["wrapped-steth"]["usd"])
            if "tether" in data and "usd" in data["tether"]:
                prices["USDT"] = float(data["tether"]["usd"])
            if "dai" in data and "usd" in data["dai"]:
                prices["DAI"] = float(data["dai"]["usd"])
    except Exception:
        pass
    return prices


def _to_raw(amount_float: float, decimals: int) -> int:
    return max(1, int(round(amount_float * (10**decimals))))


def _make_v2_pool(
    pool_id: str,
    t0: str,
    t1: str,
    tvl_per_side_usdc: float,
    prices: Mapping[str, float],
    fee_bps: int = 30,
    price_jitter: float = 1.0,
) -> UniswapV2Pool:
    p0 = prices[t0] * price_jitter
    p1 = prices[t1]
    r0 = _to_raw(tvl_per_side_usdc / p0, TOKEN_DECIMALS[t0])
    r1 = _to_raw(tvl_per_side_usdc / p1, TOKEN_DECIMALS[t1])
    return UniswapV2Pool(
        pool_id=pool_id,
        token0=t0,
        token1=t1,
        reserve0=r0,
        reserve1=r1,
        fee_bps=fee_bps,
    )


def _make_v3_pool(
    pool_id: str,
    t0: str,
    t1: str,
    active_depth_per_side_usdc: float,
    prices: Mapping[str, float],
    fee_bps: int = 5,
    price_jitter: float = 1.0,
) -> UniswapV3Pool:
    """Create a realistic 5-band multi-tick concentrated Uniswap V3 pool.

    Band widths (relative to spot price):
      [-12%, -3%], [-3%, -0.7%], [-0.7%, +0.7%], [+0.7%, +3%], [+3%, +12%]
    Active band holds deep tight liquidity; outer bands hold thinner liquidity so
    large unsplit single-pool swaps cross ticks and incur sharp slippage.
    """
    d0 = TOKEN_DECIMALS[t0]
    d1 = TOKEN_DECIMALS[t1]
    p0_in_p1 = (prices[t0] * price_jitter) / prices[t1]

    with localcontext() as ctx:
        ctx.prec = 60
        spot_raw = Decimal(str(p0_in_p1)) * (Decimal(10) ** d1) / (Decimal(10) ** d0)
        cur_sqrt = spot_raw.sqrt()

        # Price multipliers around spot
        bounds = [0.88, 0.97, 0.993, 1.007, 1.03, 1.12]
        # Liquidity multipliers relative to active band
        liq_scales = [0.22, 0.55, 1.0, 0.55, 0.22]

        # Calibrate active-band L so a move from spot to +0.7% uses ~active_depth_per_side_usdc
        target_dy_raw = Decimal(str(active_depth_per_side_usdc / prices[t1])) * (Decimal(10) ** d1)
        upper_active_sqrt = (spot_raw * Decimal(str(bounds[3]))).sqrt()
        base_liq = target_dy_raw / (upper_active_sqrt - cur_sqrt)

        ticks: list[V3TickRange] = []
        for idx in range(len(bounds) - 1):
            p_low = spot_raw * Decimal(str(bounds[idx]))
            p_high = spot_raw * Decimal(str(bounds[idx + 1]))
            s_low = p_low.sqrt()
            s_high = p_high.sqrt()
            t_low = int(round(math.log(float(p_low)) / math.log(1.0001)))
            t_high = int(round(math.log(float(p_high)) / math.log(1.0001)))
            liq_int = max(1, int(base_liq * Decimal(str(liq_scales[idx]))))
            ticks.append(
                V3TickRange(
                    tick_lower=t_low,
                    tick_upper=t_high,
                    sqrt_price_lower=format(s_low, "f"),
                    sqrt_price_upper=format(s_high, "f"),
                    liquidity=liq_int,
                )
            )

        cur_tick = int(round(math.log(float(spot_raw)) / math.log(1.0001)))
        x96 = str(max(1, int(cur_sqrt * Decimal(Q96))))
        return UniswapV3Pool(
            pool_id=pool_id,
            token0=t0,
            token1=t1,
            sqrt_price_x96=x96,
            sqrt_price=format(cur_sqrt, "f"),
            current_tick=cur_tick,
            fee_bps=fee_bps,
            ticks=ticks,
        )


def _best_single_direct_quote(problem: BatchProblem, token_in: str, token_out: str, amount_in: int) -> int:
    best = 0
    for p in problem.v2_pools:
        if {p.token0, p.token1} == {token_in, token_out}:
            try:
                out = quote_and_apply_v2(p.model_copy(deep=True), token_in, amount_in, token_out)
                if out > best:
                    best = out
            except ValueError:
                pass
    for p in problem.v3_pools:
        if {p.token0, p.token1} == {token_in, token_out}:
            try:
                out = quote_and_apply_v3(p.model_copy(deep=True), token_in, amount_in, token_out)
                if out > best:
                    best = out
            except ValueError:
                pass
    for p in problem.curve_pools:
        if token_in in p.tokens and token_out in p.tokens:
            try:
                out = quote_and_apply_curve(p.model_copy(deep=True), token_in, amount_in, token_out)
                if out > best:
                    best = out
            except ValueError:
                pass
    return best


def generate_batch(
    round_id: str,
    seed: int,
    live_prices: Mapping[str, float] | None = None,
    block_ref: int = 0,
) -> BatchProblem:
    """Generate a cryptographically perturbed multi-venue DeFi batch problem.

    Every batch contains:
    - 6 tokens (USDC, USDT, DAI, WETH, WBTC, wstETH)
    - 5 Uniswap V2 pools, 4 Uniswap V3 multi-tick pools, 2 Curve StableSwap pools
    - 9–12 user intents with opposing CoW pairs, a 3-way CoW ring, and whale trades
      that force tick-crossing slippage unless split intelligently.
    """
    rng = random.Random(seed)
    base_prices = dict(live_prices or DEFAULT_PRICES_USDC)

    # Small per-round spot drift so static lookup tables cannot survive across rounds
    prices = {
        "USDC": 1.0,
        "USDT": base_prices["USDT"] * rng.uniform(0.9992, 1.0008),
        "DAI": base_prices["DAI"] * rng.uniform(0.9990, 1.0010),
        "WETH": base_prices["WETH"] * rng.uniform(0.96, 1.04),
        "WBTC": base_prices["WBTC"] * rng.uniform(0.96, 1.04),
        "wstETH": base_prices["wstETH"] * rng.uniform(0.96, 1.04),
    }

    tokens = {
        sym: TokenInfo(symbol=sym, decimals=TOKEN_DECIMALS[sym], price_usdc=round(prices[sym], 6))
        for sym in TOKEN_DECIMALS
    }

    # Tighter cross-venue jitter (0.999..1.001) to mirror real arb-compressed pools
    v2_pools = [
        _make_v2_pool("v2_weth_usdc", "WETH", "USDC", rng.uniform(220_000, 380_000), prices, 30, rng.uniform(0.999, 1.001)),
        _make_v2_pool("v2_weth_usdt", "WETH", "USDT", rng.uniform(180_000, 320_000), prices, 30, rng.uniform(0.999, 1.001)),
        _make_v2_pool("v2_wbtc_usdc", "WBTC", "USDC", rng.uniform(200_000, 360_000), prices, 30, rng.uniform(0.999, 1.001)),
        _make_v2_pool("v2_wbtc_weth", "WBTC", "WETH", rng.uniform(180_000, 340_000), prices, 30, rng.uniform(0.999, 1.001)),
        _make_v2_pool("v2_wsteth_weth", "wstETH", "WETH", rng.uniform(160_000, 300_000), prices, 30, rng.uniform(0.999, 1.001)),
    ]

    v3_pools = [
        _make_v3_pool("v3_weth_usdc_5", "WETH", "USDC", rng.uniform(60_000, 120_000), prices, 5, rng.uniform(0.999, 1.001)),
        _make_v3_pool("v3_weth_usdc_30", "WETH", "USDC", rng.uniform(90_000, 160_000), prices, 30, rng.uniform(0.999, 1.001)),
        _make_v3_pool("v3_wbtc_usdc_5", "WBTC", "USDC", rng.uniform(70_000, 130_000), prices, 5, rng.uniform(0.999, 1.001)),
        _make_v3_pool("v3_wbtc_weth_5", "WBTC", "WETH", rng.uniform(70_000, 130_000), prices, 5, rng.uniform(0.999, 1.001)),
    ]

    # Curve 3pool (USDC / USDT / DAI) + rate-scaled wstETH / WETH StableSwap
    c3_depth = rng.uniform(1_200_000, 2_200_000)
    wst_depth_weth = rng.uniform(220, 420)
    wst_rate = max(1, int(round((prices["wstETH"] / prices["WETH"]) * 10**18)))
    curve_pools = [
        CurveStablePool(
            pool_id="curve_3pool",
            tokens=["USDC", "USDT", "DAI"],
            decimals=[6, 6, 18],
            balances=[
                _to_raw(c3_depth * rng.uniform(0.94, 1.06), 6),
                _to_raw(c3_depth * rng.uniform(0.94, 1.06), 6),
                _to_raw(c3_depth * rng.uniform(0.94, 1.06), 18),
            ],
            amplification=2000,
            fee_bps=4,
            rates=[10**18, 10**18, 10**18],
        ),
        CurveStablePool(
            pool_id="curve_wsteth_weth",
            tokens=["wstETH", "WETH"],
            decimals=[18, 18],
            balances=[
                _to_raw(wst_depth_weth * (prices["WETH"] / prices["wstETH"]) * rng.uniform(0.96, 1.04), 18),
                _to_raw(wst_depth_weth * rng.uniform(0.96, 1.04), 18),
            ],
            amplification=100,
            fee_bps=4,
            rates=[wst_rate, 10**18],
        ),
    ]

    tmp_problem = BatchProblem(
        round_id=round_id,
        seed=seed,
        block_ref=block_ref,
        tokens=tokens,
        v2_pools=v2_pools,
        v3_pools=v3_pools,
        curve_pools=curve_pools,
        intents=[
            SwapIntent(intent_id="dummy", user_id="u0", token_in="USDC", token_out="USDT", amount_in=1_000_000, min_amount_out=0)
        ],
    )

    def make_intent(idx: int, t_in: str, t_out: str, size_usdc: float, slippage_bps: int = 250) -> SwapIntent:
        amt_in = _to_raw(size_usdc / prices[t_in], TOKEN_DECIMALS[t_in])
        ref = _best_single_direct_quote(tmp_problem, t_in, t_out, amt_in)
        if ref <= 0:
            # 2-hop hub reference via WETH or USDC so multi-hop intents are always feasible
            for hub in ("WETH", "USDC"):
                if hub in (t_in, t_out):
                    continue
                hop1 = _best_single_direct_quote(tmp_problem, t_in, hub, amt_in)
                if hop1 > 0:
                    hop2 = _best_single_direct_quote(tmp_problem, hub, t_out, hop1)
                    if hop2 > ref:
                        ref = hop2
        if ref <= 0:
            spot_q = _to_raw(size_usdc / prices[t_out], TOKEN_DECIMALS[t_out])
            ref = int(spot_q * 0.99)
        # Set min_amount_out comfortably below reference quote so baseline is feasible,
        # while giving large measurable surplus to CoW ring & split-routing solvers.
        min_out = (ref * (10_000 - slippage_bps)) // 10_000
        return SwapIntent(
            intent_id=f"intent_{idx:02d}",
            user_id=f"user_{idx:02d}",
            token_in=t_in,
            token_out=t_out,
            amount_in=amt_in,
            min_amount_out=max(0, min_out),
            allow_partial=False,
        )

    intents: list[SwapIntent] = []
    idx = 0

    # 1. Direct opposing CoW pair: WETH <-> USDC
    pair_size = rng.uniform(28_000, 58_000)
    intents.append(make_intent(idx, "WETH", "USDC", pair_size * rng.uniform(0.9, 1.15), slippage_bps=350)); idx += 1
    intents.append(make_intent(idx, "USDC", "WETH", pair_size * rng.uniform(0.85, 1.1), slippage_bps=350)); idx += 1

    # 2. 3-way CoW ring: WETH -> USDC -> WBTC -> WETH
    ring_size = rng.uniform(22_000, 46_000)
    intents.append(make_intent(idx, "WETH", "USDC", ring_size * rng.uniform(0.92, 1.12), slippage_bps=350)); idx += 1
    intents.append(make_intent(idx, "USDC", "WBTC", ring_size * rng.uniform(0.92, 1.12), slippage_bps=350)); idx += 1
    intents.append(make_intent(idx, "WBTC", "WETH", ring_size * rng.uniform(0.92, 1.12), slippage_bps=350)); idx += 1

    # 3. Whale WETH -> USDC trade (large enough to force tick crossings & reward multi-pool splitting)
    intents.append(make_intent(idx, "WETH", "USDC", rng.uniform(75_000, 125_000), slippage_bps=650)); idx += 1

    # 4. Whale WBTC -> USDC trade
    intents.append(make_intent(idx, "WBTC", "USDC", rng.uniform(55_000, 95_000), slippage_bps=600)); idx += 1

    # 5. Stable / LST intents favoring Curve & 2-hop paths
    intents.append(make_intent(idx, "USDC", "DAI", rng.uniform(35_000, 80_000), slippage_bps=120)); idx += 1
    intents.append(make_intent(idx, "WETH", "USDT", rng.uniform(25_000, 55_000), slippage_bps=400)); idx += 1
    intents.append(make_intent(idx, "wstETH", "USDC", rng.uniform(20_000, 48_000), slippage_bps=500)); idx += 1

    # 6. Optional extra opposing pair or mid-size flow
    if rng.random() > 0.3:
        extra_sz = rng.uniform(14_000, 32_000)
        intents.append(make_intent(idx, "USDT", "USDC", extra_sz, slippage_bps=120)); idx += 1
        intents.append(make_intent(idx, "DAI", "USDT", extra_sz * rng.uniform(0.8, 1.2), slippage_bps=120)); idx += 1

    return BatchProblem(
        round_id=round_id,
        seed=seed,
        block_ref=block_ref,
        tokens=tokens,
        v2_pools=v2_pools,
        v3_pools=v3_pools,
        curve_pools=curve_pools,
        intents=intents,
    )
