"""Exact deterministic AMM math for Uniswap V2, Uniswap V3 multi-tick, and Curve StableSwap."""

from __future__ import annotations

from decimal import Decimal, ROUND_FLOOR, localcontext
import math
from typing import Mapping

from .types import AmmSwapLeg, CurveStablePool, UniswapV2Pool, UniswapV3Pool

BPS_DENOM = 10_000
Q96 = 1 << 96
DECIMAL_PREC = 60
CURVE_PRECISION = 10**18
RATE_SCALE = 10**18
LN_1_0001 = math.log(1.0001)


def _tick_from_sqrt_price(cur_sqrt: Decimal) -> int:
    price_f = float(cur_sqrt * cur_sqrt)
    if price_f <= 0:
        return -887_272
    return int(math.floor(math.log(price_f) / LN_1_0001))


class AmmError(ValueError):
    """Raised when an AMM swap leg is invalid or exceeds available liquidity."""


def quote_and_apply_v2(
    pool: UniswapV2Pool,
    token_in: str,
    amount_in: int,
    token_out: str | None = None,
) -> int:
    """Execute exact Uniswap V2 constant-product swap, mutating pool reserves in-place."""
    if amount_in <= 0:
        raise AmmError("v2 amount_in must be > 0")

    if token_in == pool.token0:
        expected_out_token = pool.token1
        reserve_in, reserve_out = pool.reserve0, pool.reserve1
        zero_for_one = True
    elif token_in == pool.token1:
        expected_out_token = pool.token0
        reserve_in, reserve_out = pool.reserve1, pool.reserve0
        zero_for_one = False
    else:
        raise AmmError(f"token_in {token_in} not in v2 pool {pool.pool_id}")

    if token_out is not None and token_out != expected_out_token:
        raise AmmError(
            f"token_out mismatch on v2 pool {pool.pool_id}: got {token_out}, expected {expected_out_token}"
        )

    if reserve_in <= 0 or reserve_out <= 0:
        raise AmmError(f"v2 pool {pool.pool_id} has zero reserve")

    amount_in_with_fee = amount_in * (BPS_DENOM - pool.fee_bps)
    numerator = amount_in_with_fee * reserve_out
    denominator = reserve_in * BPS_DENOM + amount_in_with_fee
    amount_out = numerator // denominator

    if amount_out <= 0:
        raise AmmError(f"v2 swap on {pool.pool_id} produced zero output")
    if amount_out >= reserve_out:
        raise AmmError(f"v2 swap on {pool.pool_id} drained reserve")

    if zero_for_one:
        pool.reserve0 += amount_in
        pool.reserve1 -= amount_out
    else:
        pool.reserve1 += amount_in
        pool.reserve0 -= amount_out

    return amount_out


def _get_v3_sqrt_price(pool: UniswapV3Pool) -> Decimal:
    if pool.sqrt_price is not None:
        return Decimal(pool.sqrt_price)
    return Decimal(int(pool.sqrt_price_x96)) / Decimal(Q96)


def _set_v3_sqrt_price(pool: UniswapV3Pool, new_sqrt: Decimal) -> None:
    pool.sqrt_price = format(new_sqrt, "f")
    x96 = int((new_sqrt * Decimal(Q96)).to_integral_value(rounding=ROUND_FLOOR))
    pool.sqrt_price_x96 = str(max(1, x96))


def quote_and_apply_v3(
    pool: UniswapV3Pool,
    token_in: str,
    amount_in: int,
    token_out: str | None = None,
) -> int:
    """Execute exact multi-tick Uniswap V3 concentrated-liquidity swap in-place.

    Uses Decimal(prec=60) and floor-rounds the output to int so miners can never
    exploit rounding drift. Steps sequentially across adjacent tick ranges and
    updates sqrt_price in-place to prevent double-spending top-of-book ticks.
    """
    if amount_in <= 0:
        raise AmmError("v3 amount_in must be > 0")

    if token_in == pool.token0:
        expected_out_token = pool.token1
        zero_for_one = True
    elif token_in == pool.token1:
        expected_out_token = pool.token0
        zero_for_one = False
    else:
        raise AmmError(f"token_in {token_in} not in v3 pool {pool.pool_id}")

    if token_out is not None and token_out != expected_out_token:
        raise AmmError(
            f"token_out mismatch on v3 pool {pool.pool_id}: got {token_out}, expected {expected_out_token}"
        )

    if not pool.ticks:
        raise AmmError(f"v3 pool {pool.pool_id} has no tick ranges")

    with localcontext() as ctx:
        ctx.prec = DECIMAL_PREC
        ranges = sorted(
            (
                Decimal(r.sqrt_price_lower),
                Decimal(r.sqrt_price_upper),
                Decimal(r.liquidity),
                r.tick_lower,
                r.tick_upper,
            )
            for r in pool.ticks
        )

        # Apply exact fee upfront on input (floor to integer raw units)
        fee_factor = Decimal(BPS_DENOM - pool.fee_bps) / Decimal(BPS_DENOM)
        remaining_in = Decimal(amount_in) * fee_factor
        cur_sqrt = _get_v3_sqrt_price(pool)
        total_out = Decimal(0)
        new_tick = pool.current_tick

        eps = Decimal("1e-45")

        if zero_for_one:
            # token0 -> token1: sqrt_price decreases across ranges [low, high]
            # Traverse from highest range down, consuming any segment with low < cur_sqrt
            for low, high, liq, t_low, t_high in reversed(ranges):
                if remaining_in <= Decimal(0):
                    break
                if cur_sqrt <= low + eps:
                    continue
                if cur_sqrt > high:
                    # Price above this range (rare gap) — clamp into range top
                    cur_sqrt = high
                if liq <= 0:
                    cur_sqrt = low
                    new_tick = t_low
                    continue

                # dx = L * (1/low - 1/cur_sqrt)
                inv_cur = Decimal(1) / cur_sqrt
                inv_low = Decimal(1) / low
                max_dx = liq * (inv_low - inv_cur)

                if remaining_in <= max_dx:
                    new_inv = inv_cur + remaining_in / liq
                    next_sqrt = Decimal(1) / new_inv
                    # Clamp defensively against precision overshoot
                    if next_sqrt < low:
                        next_sqrt = low
                    dy = liq * (cur_sqrt - next_sqrt)
                    total_out += dy
                    cur_sqrt = next_sqrt
                    remaining_in = Decimal(0)
                    new_tick = t_low if cur_sqrt <= low + eps else min(max(t_low, pool.current_tick), t_high)
                    break
                else:
                    dy = liq * (cur_sqrt - low)
                    total_out += dy
                    remaining_in -= max_dx
                    cur_sqrt = low
                    new_tick = t_low
        else:
            # token1 -> token0: sqrt_price increases across ranges [low, high]
            for low, high, liq, t_low, t_high in ranges:
                if remaining_in <= Decimal(0):
                    break
                if cur_sqrt >= high - eps:
                    continue
                if cur_sqrt < low:
                    cur_sqrt = low
                if liq <= 0:
                    cur_sqrt = high
                    new_tick = t_high
                    continue

                # dy = L * (high - cur_sqrt)
                max_dy = liq * (high - cur_sqrt)

                if remaining_in <= max_dy:
                    next_sqrt = cur_sqrt + remaining_in / liq
                    if next_sqrt > high:
                        next_sqrt = high
                    dx = liq * (Decimal(1) / cur_sqrt - Decimal(1) / next_sqrt)
                    total_out += dx
                    cur_sqrt = next_sqrt
                    remaining_in = Decimal(0)
                    new_tick = t_high if cur_sqrt >= high - eps else min(max(t_low, pool.current_tick), t_high)
                    break
                else:
                    dx = liq * (Decimal(1) / cur_sqrt - Decimal(1) / high)
                    total_out += dx
                    remaining_in -= max_dy
                    cur_sqrt = high
                    new_tick = t_high

        if remaining_in > Decimal("1e-6"):
            raise AmmError(f"v3 pool {pool.pool_id} ran out of tick liquidity")

        amount_out = int(total_out.to_integral_value(rounding=ROUND_FLOOR))
        if amount_out <= 0:
            raise AmmError(f"v3 swap on {pool.pool_id} produced zero output")

        _set_v3_sqrt_price(pool, cur_sqrt)
        pool.current_tick = _tick_from_sqrt_price(cur_sqrt)
        return amount_out


def _curve_get_d(xp: list[int], amp: int) -> int:
    """Exact Curve StableSwap invariant D using integer Newton-Raphson."""
    n = len(xp)
    s = sum(xp)
    if s == 0:
        return 0
    ann = amp * n
    d = s
    for _ in range(255):
        d_p = d
        for x in xp:
            if x <= 0:
                raise AmmError("curve pool has non-positive balance")
            d_p = (d_p * d) // (x * n)
        d_prev = d
        numerator = (ann * s + d_p * n) * d
        denominator = (ann - 1) * d + (n + 1) * d_p
        d = numerator // denominator
        if abs(d - d_prev) <= 1:
            return d
    raise AmmError("curve get_D failed to converge")


def _curve_get_y(i: int, j: int, x: int, xp: list[int], amp: int, d: int) -> int:
    """Exact Curve StableSwap solve for balance y_j given new balance x_i."""
    n = len(xp)
    ann = amp * n
    c = d
    s_ = 0
    for k in range(n):
        if k == i:
            x_k = x
        elif k == j:
            continue
        else:
            x_k = xp[k]
        if x_k <= 0:
            raise AmmError("curve pool balance became zero")
        s_ += x_k
        c = (c * d) // (x_k * n)

    c = (c * d) // (ann * n)
    b = s_ + d // ann
    y = d
    for _ in range(255):
        y_prev = y
        y = (y * y + c) // (2 * y + b - d)
        if abs(y - y_prev) <= 1:
            return y
    raise AmmError("curve get_y failed to converge")


def quote_and_apply_curve(
    pool: CurveStablePool,
    token_in: str,
    amount_in: int,
    token_out: str,
) -> int:
    """Execute exact Curve StableSwap exchange with decimal normalization in-place."""
    if amount_in <= 0:
        raise AmmError("curve amount_in must be > 0")
    if token_in == token_out:
        raise AmmError("curve token_in and token_out must differ")
    if token_in not in pool.tokens or token_out not in pool.tokens:
        raise AmmError(f"tokens {token_in}/{token_out} not in curve pool {pool.pool_id}")

    i = pool.tokens.index(token_in)
    j = pool.tokens.index(token_out)
    n = len(pool.tokens)
    if len(pool.balances) != n or len(pool.decimals) != n:
        raise AmmError(f"curve pool {pool.pool_id} has mismatched array lengths")

    rates = pool.rates if pool.rates is not None else [RATE_SCALE] * n
    if len(rates) != n or any(r <= 0 for r in rates):
        raise AmmError(f"curve pool {pool.pool_id} has invalid rates")

    mults = [10 ** (18 - d) for d in pool.decimals]
    xp = [(pool.balances[k] * mults[k] * rates[k]) // RATE_SCALE for k in range(n)]

    d = _curve_get_d(xp, pool.amplification)
    x_new = xp[i] + (amount_in * mults[i] * rates[i]) // RATE_SCALE
    y_new = _curve_get_y(i, j, x_new, xp, pool.amplification, d)

    # Subtract 1 wei rounding cushion and apply fee on normalized dy (exact Curve convention)
    dy_scaled = xp[j] - y_new - 1
    if dy_scaled <= 0:
        raise AmmError(f"curve swap on {pool.pool_id} produced zero output")

    dy_fee_scaled = (dy_scaled * pool.fee_bps) // BPS_DENOM
    dy_after_fee_scaled = dy_scaled - dy_fee_scaled
    amount_out = (dy_after_fee_scaled * RATE_SCALE) // (mults[j] * rates[j])

    if amount_out <= 0:
        raise AmmError(f"curve swap on {pool.pool_id} produced zero output after fee")
    if amount_out >= pool.balances[j]:
        raise AmmError(f"curve swap on {pool.pool_id} drained pool balance")

    pool.balances[i] += amount_in
    pool.balances[j] -= amount_out
    return amount_out


def simulate_amm_leg(
    leg: AmmSwapLeg,
    v2_map: Mapping[str, UniswapV2Pool],
    v3_map: Mapping[str, UniswapV3Pool],
    curve_map: Mapping[str, CurveStablePool],
) -> int:
    """Apply a single AmmSwapLeg against the mutable pool maps and return actual raw output."""
    if leg.pool_type == "v2":
        pool = v2_map.get(leg.pool_id)
        if pool is None:
            raise AmmError(f"unknown v2 pool: {leg.pool_id}")
        return quote_and_apply_v2(pool, leg.token_in, leg.amount_in, leg.token_out)
    if leg.pool_type == "v3":
        pool = v3_map.get(leg.pool_id)
        if pool is None:
            raise AmmError(f"unknown v3 pool: {leg.pool_id}")
        return quote_and_apply_v3(pool, leg.token_in, leg.amount_in, leg.token_out)
    if leg.pool_type == "curve":
        pool = curve_map.get(leg.pool_id)
        if pool is None:
            raise AmmError(f"unknown curve pool: {leg.pool_id}")
        return quote_and_apply_curve(pool, leg.token_in, leg.amount_in, leg.token_out)
    raise AmmError(f"unsupported pool_type: {leg.pool_type}")
