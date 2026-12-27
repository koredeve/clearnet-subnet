"""Expanded adversarial, fuzzing, and AMM/verifier edge-case tests for ClearNet."""

from decimal import Decimal, localcontext
import pytest

from clearnet.engine.amm_math import (
    Q96,
    _curve_get_d,
    quote_and_apply_curve,
    quote_and_apply_v3,
)
from clearnet.engine.generator import generate_batch
from clearnet.engine.types import (
    AmmSwapLeg,
    CowTransfer,
    CurveStablePool,
    ExecutionPlan,
    IntentFill,
    SwapIntent,
    UniswapV3Pool,
    V3TickRange,
)
from clearnet.engine.verifier import verify_plan
from clearnet.scoring.canonical import (
    canonicalize_plan,
    compute_commitment,
    fingerprint_plan,
    verify_commitment,
)
from clearnet.scoring.mechanism import IncentiveMechanism, MinerSubmission
from clearnet.solvers.baseline import BaselineGreedySolver
from clearnet.solvers.cow_hybrid_solver import CowRingHybridSolver
from clearnet.solvers.split_solver import MultiPoolSplitSolver


def _sub(uid: int, hk: str, problem, plan, salt: str = "salt", lat_ms: float = 200.0, coldkey: str | None = None) -> MinerSubmission:
    commit = compute_commitment(canonicalize_plan(plan), salt, hk, problem.round_id)
    return MinerSubmission(
        uid=uid,
        hotkey=hk,
        coldkey=coldkey if coldkey is not None else f"ck_{uid}",
        commit_hash=commit,
        commit_latency_ms=lat_ms,
        reveal_plan=plan,
        reveal_salt=salt,
        reveal_latency_ms=100.0,
        signature_valid=True,
    )


@pytest.mark.parametrize("seed", [10, 21, 32, 43, 54, 65, 76, 87, 98, 109])
def test_10_seed_conservation_and_solver_ordering(seed: int):
    """Across 10 distinct seeds, all honest solvers conserve tokens and Cow >= Split >= Baseline."""
    p = generate_batch(f"fuzz_{seed}", seed=seed)
    base_v = verify_plan(p, BaselineGreedySolver().solve(p))
    split_v = verify_plan(p, MultiPoolSplitSolver(n_chunks=8).solve(p))
    cow_v = verify_plan(p, CowRingHybridSolver(n_chunks=8).solve(p))

    assert base_v.valid, base_v.reason
    assert split_v.valid, split_v.reason
    assert cow_v.valid, cow_v.reason
    assert cow_v.net_surplus_usdc >= split_v.net_surplus_usdc
    assert split_v.net_surplus_usdc >= base_v.net_surplus_usdc


def test_cross_hotkey_commitment_replay_blocked():
    p = generate_batch("replay_1", seed=777)
    plan = CowRingHybridSolver(n_chunks=8).solve(p)
    commit_a = compute_commitment(canonicalize_plan(plan), "salt_a", "hk_miner_A", p.round_id)
    # Miner B tries to replay Miner A's commitment + plan + salt under hk_miner_B
    assert verify_commitment(plan, "salt_a", "hk_miner_A", p.round_id, commit_a) is True
    assert verify_commitment(plan, "salt_a", "hk_miner_B", p.round_id, commit_a) is False


def test_reordered_amm_legs_still_caught_by_sybil_fingerprint():
    p = generate_batch("sybil_reorder", seed=555)
    plan = MultiPoolSplitSolver(n_chunks=8).solve(p)
    assert len(plan.amm_legs) >= 2
    reordered = plan.model_copy(update={"amm_legs": list(reversed(plan.amm_legs))})
    assert fingerprint_plan(plan) == fingerprint_plan(reordered)


def test_tiny_jitter_still_caught_by_sybil_fingerprint():
    p = generate_batch("sybil_jitter", seed=666)
    plan = MultiPoolSplitSolver(n_chunks=8).solve(p)
    jittered_legs = [
        leg.model_copy(update={"amount_in": (leg.amount_in * 10_005) // 10_000})
        for leg in plan.amm_legs
    ]
    jittered = plan.model_copy(update={"amm_legs": jittered_legs})
    assert fingerprint_plan(plan) == fingerprint_plan(jittered)


def test_duplicate_fill_rejected():
    p = generate_batch("dup_fill", seed=11)
    plan = BaselineGreedySolver().solve(p)
    dup = plan.model_copy(update={"fills": [plan.fills[0], plan.fills[0]] + plan.fills[1:]})
    ver = verify_plan(p, dup)
    assert not ver.valid
    assert "duplicate" in ver.reason


def test_self_cow_transfer_and_unfilled_cow_rejected():
    p = generate_batch("bad_cow", seed=22)
    plan = BaselineGreedySolver().solve(p)
    f0 = plan.fills[0]
    it0 = next(i for i in p.intents if i.intent_id == f0.intent_id)

    self_cow = plan.model_copy(
        update={
            "cow_transfers": [
                CowTransfer(from_intent_id=f0.intent_id, to_intent_id=f0.intent_id, token=it0.token_in, amount=100)
            ]
        }
    )
    assert not verify_plan(p, self_cow).valid

    ghost_cow = plan.model_copy(
        update={
            "cow_transfers": [
                CowTransfer(from_intent_id=f0.intent_id, to_intent_id="nonexistent", token=it0.token_in, amount=100)
            ]
        }
    )
    assert not verify_plan(p, ghost_cow).valid


def test_partial_overfill_and_bad_rate_rejected():
    p = generate_batch("bad_partial", seed=33)
    it = p.intents[0]
    p.intents[0] = SwapIntent(
        intent_id=it.intent_id,
        user_id=it.user_id,
        token_in=it.token_in,
        token_out=it.token_out,
        amount_in=it.amount_in,
        min_amount_out=it.min_amount_out,
        allow_partial=True,
    )
    over = ExecutionPlan(
        round_id=p.round_id,
        fills=[IntentFill(intent_id=it.intent_id, amount_in_filled=it.amount_in + 1, amount_out_received=it.min_amount_out * 2)],
    )
    assert "overfill" in verify_plan(p, over).reason

    bad_rate = ExecutionPlan(
        round_id=p.round_id,
        fills=[IntentFill(intent_id=it.intent_id, amount_in_filled=it.amount_in // 2, amount_out_received=1)],
    )
    assert "partial limit price" in verify_plan(p, bad_rate).reason


def test_unknown_pool_and_token_rejected():
    p = generate_batch("unknown_refs", seed=44)
    bad_pool = ExecutionPlan(
        round_id=p.round_id,
        amm_legs=[
            AmmSwapLeg(pool_id="does_not_exist", pool_type="v2", token_in="WETH", token_out="USDC", amount_in=10**18, expected_amount_out=1)
        ],
    )
    assert not verify_plan(p, bad_pool).valid

    bad_tok = ExecutionPlan(
        round_id=p.round_id,
        amm_legs=[
            AmmSwapLeg(pool_id="v2_weth_usdc", pool_type="v2", token_in="SCAM", token_out="USDC", amount_in=10**18, expected_amount_out=1)
        ],
    )
    assert not verify_plan(p, bad_tok).valid


def test_curve_3pool_all_six_directions_preserve_invariant():
    pairs = [
        ("USDC", "USDT", 6),
        ("USDT", "USDC", 6),
        ("USDC", "DAI", 6),
        ("DAI", "USDC", 18),
        ("USDT", "DAI", 6),
        ("DAI", "USDT", 18),
    ]
    for t_in, t_out, dec_in in pairs:
        pool = CurveStablePool(
            pool_id="c3",
            tokens=["USDC", "USDT", "DAI"],
            decimals=[6, 6, 18],
            balances=[1_000_000 * 10**6, 1_000_000 * 10**6, 1_000_000 * 10**18],
            amplification=2000,
            fee_bps=4,
        )
        d0 = _curve_get_d([pool.balances[0] * 10**12, pool.balances[1] * 10**12, pool.balances[2]], 2000)
        out = quote_and_apply_curve(pool, t_in, 25_000 * 10**dec_in, t_out)
        d1 = _curve_get_d([pool.balances[0] * 10**12, pool.balances[1] * 10**12, pool.balances[2]], 2000)
        assert out > 0
        assert d1 >= d0


def test_v3_reverse_multi_tick_crossing():
    with localcontext() as ctx:
        ctx.prec = 60
        spot = Decimal("2e-9")
        cur_sqrt = spot.sqrt()
        bounds = [Decimal("0.92"), Decimal("0.98"), Decimal("1.02"), Decimal("1.08")]
        ticks = [
            V3TickRange(
                tick_lower=i * 100,
                tick_upper=(i + 1) * 100,
                sqrt_price_lower=format((spot * bounds[i]).sqrt(), "f"),
                sqrt_price_upper=format((spot * bounds[i + 1]).sqrt(), "f"),
                liquidity=10**19,
            )
            for i in range(3)
        ]
        pool = UniswapV3Pool(
            pool_id="v3_rev",
            token0="WETH",
            token1="USDC",
            sqrt_price_x96=str(int(cur_sqrt * Decimal(Q96))),
            sqrt_price=format(cur_sqrt, "f"),
            current_tick=150,
            fee_bps=5,
            ticks=ticks,
        )
    s0 = Decimal(pool.sqrt_price)
    o1 = quote_and_apply_v3(pool, "USDC", 20_000 * 10**6, "WETH")
    s1 = Decimal(pool.sqrt_price)
    o2 = quote_and_apply_v3(pool, "USDC", 80_000 * 10**6, "WETH")
    s2 = Decimal(pool.sqrt_price)
    assert s2 > s1 > s0
    assert (o2 / 80_000.0) < (o1 / 20_000.0)


def test_latency_taper_and_u16_weight_bounds():
    mech = IncentiveMechanism(
        baseline_solver_fn=BaselineGreedySolver().solve,
        target_latency_ms=1000.0,
        commit_sla_ms=5000.0,
    )
    assert mech._latency_multiplier(500.0) == 1.0
    assert mech._latency_multiplier(1000.0) == 1.0
    assert abs(mech._latency_multiplier(3000.0) - 0.75) < 1e-9
    assert mech._latency_multiplier(5000.0) == 0.5

    p = generate_batch("u16_test", seed=88)
    cow = CowRingHybridSolver(n_chunks=8).solve(p)
    # Timeout > commit_sla_ms gets slashed
    res = mech.score_round(
        p,
        [
            _sub(1, "hk_fast", p, cow, salt="s1", lat_ms=400.0),
            _sub(2, "hk_late", p, cow, salt="s2", lat_ms=6000.0),
        ],
    )
    by_uid = {d.uid: d for d in res.details}
    assert by_uid[1].valid and not by_uid[1].slashed
    assert by_uid[2].slashed and by_uid[2].reason == "commit_timeout"

    uids, weights = mech.u16_weights()
    assert uids == [1]
    assert weights == [65535]
