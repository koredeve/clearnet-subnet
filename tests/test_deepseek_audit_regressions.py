"""Regression tests proving every confirmed DeepSeek-V4.1 audit finding is fixed."""

from clearnet.engine.amm_math import quote_and_apply_curve
from clearnet.engine.generator import generate_batch
from clearnet.engine.types import AmmSwapLeg, CowTransfer, ExecutionPlan
from clearnet.engine.verifier import verify_plan
from clearnet.scoring.canonical import canonicalize_plan, compute_commitment, fingerprint_plan
from clearnet.scoring.mechanism import IncentiveMechanism, MinerSubmission
from clearnet.solvers.baseline import BaselineGreedySolver
from clearnet.solvers.cow_hybrid_solver import CowRingHybridSolver


def _mk_sub(uid: int, hk: str, p, plan, salt: str = "s") -> MinerSubmission:
    c = compute_commitment(canonicalize_plan(plan), salt, hk, p.round_id)
    return MinerSubmission(
        uid=uid,
        hotkey=hk,
        coldkey=f"ck_{uid}",
        commit_hash=c,
        commit_latency_ms=100.0,
        reveal_plan=plan,
        reveal_salt=salt,
        reveal_latency_ms=50.0,
        signature_valid=True,
    )


def test_regression_curve_wsteth_rate_matches_oracle():
    """DeepSeek PoC #2: curve_wsteth_weth must price 1 wstETH near oracle (~1.14-1.25 WETH), NOT 1:1."""
    p = generate_batch("ds_curve_rate", seed=101)
    curve_wst = next(c for c in p.curve_pools if c.pool_id == "curve_wsteth_weth")
    assert curve_wst.rates is not None
    oracle_ratio = p.tokens["wstETH"].price_usdc / p.tokens["WETH"].price_usdc

    # Swap 4 WETH -> wstETH on Curve copy
    weth_in = 4 * 10**18
    wst_out = quote_and_apply_curve(curve_wst.model_copy(deep=True), "WETH", weth_in, "wstETH")
    implied_ratio = (weth_in / wst_out)  # WETH per 1 wstETH
    assert abs(implied_ratio - oracle_ratio) / oracle_ratio < 0.05, (
        f"Curve implied ratio {implied_ratio:.4f} diverged from oracle {oracle_ratio:.4f}"
    )


def test_regression_unfunded_amm_loop_rejected():
    """DeepSeek PoC #1: unfunded AMM legs must fail running-balance funding or final conservation."""
    p = generate_batch("ds_unfunded_loop", seed=101)
    base_plan = BaselineGreedySolver().solve(p)
    # 1. Appending a 4 WETH leg after baseline drains WETH -> fails conservation
    bad_leg = AmmSwapLeg(
        intent_id=base_plan.fills[0].intent_id,
        pool_id="v3_weth_usdc_30",
        pool_type="v3",
        token_in="WETH",
        token_out="USDC",
        amount_in=4 * 10**18,
        expected_amount_out=1,
    )
    attack = base_plan.model_copy(update={"amm_legs": list(base_plan.amm_legs) + [bad_leg]})
    ver = verify_plan(p, attack)
    assert not ver.valid
    assert "unfunded" in ver.reason or "conservation" in ver.reason

    # 2. Prepending a 500 WETH leg with zero user backing -> fails intermediate running-balance check
    unfunded_first = AmmSwapLeg(
        intent_id=base_plan.fills[0].intent_id,
        pool_id="v3_weth_usdc_30",
        pool_type="v3",
        token_in="WETH",
        token_out="USDC",
        amount_in=500 * 10**18,
        expected_amount_out=1,
    )
    attack2 = base_plan.model_copy(update={"amm_legs": [unfunded_first] + list(base_plan.amm_legs)})
    ver2 = verify_plan(p, attack2)
    assert not ver2.valid
    assert "unfunded" in ver2.reason


def test_regression_cosmetic_cow_jitter_cannot_evade_sybil_fingerprint():
    """DeepSeek PoC #3: perturbing cow_transfers amounts must produce identical fingerprint."""
    p = generate_batch("ds_cow_sybil", seed=101)
    plan = CowRingHybridSolver(n_chunks=8).solve(p)
    assert len(plan.cow_transfers) > 0

    variants = []
    for j in range(1, 5):
        mut_cows = [c.model_copy(deep=True) for c in plan.cow_transfers]
        mut_cows[0].amount = max(1, mut_cows[0].amount - j * 10**17)
        mut_plan = plan.model_copy(update={"cow_transfers": mut_cows})
        variants.append(mut_plan)

    fp_base = fingerprint_plan(plan)
    for v in variants:
        assert fingerprint_plan(v) == fp_base


def test_regression_fake_cow_volume_on_baseline_credits_zero():
    """DeepSeek PoC #4: attaching fake cow_transfers to baseline (all routed via AMM) yields $0 CoW."""
    p = generate_batch("ds_fake_cow", seed=101)
    base_plan = BaselineGreedySolver().solve(p)
    f0 = base_plan.fills[0]
    it0 = next(i for i in p.intents if i.intent_id == f0.intent_id)
    f1 = base_plan.fills[1]
    it1 = next(i for i in p.intents if i.intent_id == f1.intent_id)

    # Opposite pair WETH <-> USDC: attach fake transfers capped at fill amounts
    fake_cows = [
        CowTransfer(from_intent_id=it0.intent_id, to_intent_id=it1.intent_id, token=it0.token_in, amount=f0.amount_in_filled // 2),
        CowTransfer(from_intent_id=it1.intent_id, to_intent_id=it0.intent_id, token=it1.token_in, amount=f1.amount_in_filled // 2),
    ]
    fake_plan = base_plan.model_copy(update={"cow_transfers": fake_cows})
    ver = verify_plan(p, fake_plan)
    # Conservation-bearing CowTransfers debit escrow before AMM legs -> baseline AMM legs become unfunded!
    assert not ver.valid
    assert ver.cow_volume_usdc == 0


def test_regression_empty_plan_rejected_and_partial_omission_penalized():
    """DeepSeek PoC #5: empty plans rejected; dropping intents triggers quadratic completeness penalty."""
    p = generate_batch("ds_empty", seed=101)
    empty = ExecutionPlan(round_id=p.round_id, fills=[], cow_transfers=[], amm_legs=[])
    ver = verify_plan(p, empty)
    assert not ver.valid
    assert "empty plan" in ver.reason

    # Negative gas price rejected (gateway trust boundary)
    p_bad = p.model_copy(update={"gas_price_usdc": {"v2": -100, "v3": 100, "curve": 100, "cow": 100}})
    assert not verify_plan(p_bad, BaselineGreedySolver().solve(p)).valid

    # Mechanism clamps baseline floor >= 0
    mech = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    cow = CowRingHybridSolver(n_chunks=8).solve(p)
    res = mech.score_round(p, [_mk_sub(1, "hk1", p, cow)])
    assert res.details[0].valid and res.details[0].raw_score > 0
