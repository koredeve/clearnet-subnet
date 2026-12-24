"""Unit tests for Uniswap V2, Uniswap V3 multi-tick, and Curve StableSwap exact math."""

from decimal import Decimal, localcontext
import pytest

from clearnet.engine.amm_math import (
    AmmError,
    Q96,
    _curve_get_d,
    quote_and_apply_curve,
    quote_and_apply_v2,
    quote_and_apply_v3,
)
from clearnet.engine.types import CurveStablePool, UniswapV2Pool, UniswapV3Pool, V3TickRange


def test_v2_exact_formula_and_reserve_depletion():
    pool = UniswapV2Pool(
        pool_id="v2_test",
        token0="WETH",
        token1="USDC",
        reserve0=100 * 10**18,
        reserve1=240_000 * 10**6,
        fee_bps=30,
    )
    amt_in = 1 * 10**18
    k_before = pool.reserve0 * pool.reserve1
    expected = (amt_in * 9970 * pool.reserve1) // (pool.reserve0 * 10_000 + amt_in * 9970)
    out1 = quote_and_apply_v2(pool, "WETH", amt_in, "USDC")
    assert out1 == expected
    assert pool.reserve0 * pool.reserve1 >= k_before  # fee strictly grows k

    # Second identical swap must yield STRICTLY less output (no double-spend)
    out2 = quote_and_apply_v2(pool, "WETH", amt_in, "USDC")
    assert out2 < out1

    # Reverse swap works cleanly
    back = quote_and_apply_v2(pool, "USDC", out2, "WETH")
    assert 0 < back < amt_in


def test_v2_rejects_bad_inputs():
    pool = UniswapV2Pool(
        pool_id="v2_bad",
        token0="A",
        token1="B",
        reserve0=1000,
        reserve1=1000,
        fee_bps=30,
    )
    with pytest.raises(AmmError):
        quote_and_apply_v2(pool, "C", 10)
    with pytest.raises(AmmError):
        quote_and_apply_v2(pool, "A", 0)
    with pytest.raises(AmmError):
        quote_and_apply_v2(pool, "A", 10, "A")


def _build_3band_v3() -> UniswapV3Pool:
    with localcontext() as ctx:
        ctx.prec = 60
        # Spot: 1 WETH (1e18) = 2000 USDC (2000e6) => price_raw = 2e-9
        spot = Decimal("2e-9")
        cur_sqrt = spot.sqrt()
        bounds = [Decimal("0.90"), Decimal("0.98"), Decimal("1.02"), Decimal("1.10")]
        liqs = [5 * 10**18, 2 * 10**19, 5 * 10**18]
        ticks = []
        for i in range(3):
            s_low = (spot * bounds[i]).sqrt()
            s_high = (spot * bounds[i + 1]).sqrt()
            ticks.append(
                V3TickRange(
                    tick_lower=-1000 + i * 500,
                    tick_upper=-500 + i * 500,
                    sqrt_price_lower=format(s_low, "f"),
                    sqrt_price_upper=format(s_high, "f"),
                    liquidity=liqs[i],
                )
            )
        return UniswapV3Pool(
            pool_id="v3_test",
            token0="WETH",
            token1="USDC",
            sqrt_price_x96=str(int(cur_sqrt * Decimal(Q96))),
            sqrt_price=format(cur_sqrt, "f"),
            current_tick=0,
            fee_bps=5,
            ticks=ticks,
        )


def test_v3_multi_tick_crossing_and_price_impact():
    pool = _build_3band_v3()
    start_sqrt = Decimal(pool.sqrt_price)

    # Small swap stays inside middle band
    out_small = quote_and_apply_v3(pool, "WETH", 10 * 10**18, "USDC")
    assert 19_000 * 10**6 < out_small < 20_000 * 10**6
    mid_sqrt = Decimal(pool.sqrt_price)
    assert mid_sqrt < start_sqrt

    # Large swap crosses down into lower tick range -> strictly worse marginal price
    out_large = quote_and_apply_v3(pool, "WETH", 150 * 10**18, "USDC")
    unit_small = out_small / 10.0
    unit_large = out_large / 150.0
    assert unit_large < unit_small
    assert Decimal(pool.sqrt_price) < mid_sqrt

    # Reverse swap (one_for_zero: USDC -> WETH) increases sqrt_price
    sqrt_before_rev = Decimal(pool.sqrt_price)
    eth_back = quote_and_apply_v3(pool, "USDC", 100_000 * 10**6, "WETH")
    assert eth_back > 0
    assert Decimal(pool.sqrt_price) > sqrt_before_rev


def test_v3_exhausting_ticks_raises():
    pool = _build_3band_v3()
    with pytest.raises(AmmError):
        quote_and_apply_v3(pool, "WETH", 10_000 * 10**18, "USDC")


def test_curve_stableswap_conservation_and_low_slippage():
    pool = CurveStablePool(
        pool_id="curve_3pool",
        tokens=["USDC", "USDT", "DAI"],
        decimals=[6, 6, 18],
        balances=[1_000_000 * 10**6, 1_000_000 * 10**6, 1_000_000 * 10**18],
        amplification=2000,
        fee_bps=4,
    )
    xp_before = [
        pool.balances[0] * 10**12,
        pool.balances[1] * 10**12,
        pool.balances[2],
    ]
    d_before = _curve_get_d(xp_before, pool.amplification)

    # Swap 50,000 USDC -> DAI (6 dec -> 18 dec!)
    amt_in = 50_000 * 10**6
    out_dai = quote_and_apply_curve(pool, "USDC", amt_in, "DAI")
    # High amplification -> very tight slippage (~49,970 - 49,990 DAI)
    assert 49_900 * 10**18 < out_dai < 50_000 * 10**18

    xp_after = [
        pool.balances[0] * 10**12,
        pool.balances[1] * 10**12,
        pool.balances[2],
    ]
    d_after = _curve_get_d(xp_after, pool.amplification)
    assert d_after >= d_before  # fee strictly increases invariant D

    # Second identical swap gets strictly less DAI
    out_dai_2 = quote_and_apply_curve(pool, "USDC", amt_in, "DAI")
    assert out_dai_2 < out_dai
