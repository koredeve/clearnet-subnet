"""Unit tests for the deterministic execution-plan verifier."""

from clearnet.engine.generator import generate_batch
from clearnet.engine.types import ExecutionPlan, IntentFill, SwapIntent
from clearnet.engine.verifier import verify_plan
from clearnet.solvers.attacks import ConservationCheaterSolver, DoubleSpendPoolSolver
from clearnet.solvers.baseline import BaselineGreedySolver
from clearnet.solvers.cow_hybrid_solver import CowRingHybridSolver


def test_honest_plans_pass_conservation():
    problem = generate_batch("test_round_1", seed=42)
    base_plan = BaselineGreedySolver().solve(problem)
    base_ver = verify_plan(problem, base_plan)
    assert base_ver.valid, base_ver.reason
    # Baseline is 1-hop only, so it skips the 2-hop wstETH -> USDC intent
    assert base_ver.filled_intents >= len(problem.intents) - 1

    cow_plan = CowRingHybridSolver().solve(problem)
    cow_ver = verify_plan(problem, cow_plan)
    assert cow_ver.valid, cow_ver.reason
    assert cow_ver.filled_intents == len(problem.intents)
    assert cow_ver.cow_volume_usdc > 0
    assert cow_ver.net_surplus_usdc > base_ver.net_surplus_usdc


def test_conservation_cheater_rejected():
    problem = generate_batch("test_round_2", seed=123)
    bad_plan = ConservationCheaterSolver(BaselineGreedySolver()).solve(problem)
    ver = verify_plan(problem, bad_plan)
    assert not ver.valid
    assert "conservation" in ver.reason


def test_double_spend_pool_rejected():
    problem = generate_batch("test_round_3", seed=999)
    bad_plan = DoubleSpendPoolSolver().solve(problem)
    ver = verify_plan(problem, bad_plan)
    assert not ver.valid
    assert "fake quote" in ver.reason or "conservation" in ver.reason


def test_limit_price_and_round_id_enforced():
    problem = generate_batch("test_round_4", seed=7)
    plan = BaselineGreedySolver().solve(problem)

    # Wrong round_id
    wrong_round = plan.model_copy(update={"round_id": "wrong_round"})
    assert not verify_plan(problem, wrong_round).valid

    # Violated min_amount_out
    broken_fills = list(plan.fills)
    broken_fills[0] = IntentFill(
        intent_id=broken_fills[0].intent_id,
        amount_in_filled=broken_fills[0].amount_in_filled,
        amount_out_received=0,
    )
    bad_limit = plan.model_copy(update={"fills": broken_fills})
    ver = verify_plan(problem, bad_limit)
    assert not ver.valid
    assert "limit violated" in ver.reason


def test_partial_fill_cross_multiplication():
    problem = generate_batch("test_partial", seed=17)
    # Mark first intent as partial-allowed and supply exact 50% fill using a fresh simple plan
    it = problem.intents[0]
    problem.intents[0] = SwapIntent(
        intent_id=it.intent_id,
        user_id=it.user_id,
        token_in=it.token_in,
        token_out=it.token_out,
        amount_in=it.amount_in,
        min_amount_out=it.min_amount_out,
        allow_partial=True,
    )
    base_plan = BaselineGreedySolver().solve(problem)
    first_leg = base_plan.amm_legs[0]
    half_in = it.amount_in // 2
    from clearnet.engine.amm_math import simulate_amm_leg
    v2_m = {p.pool_id: p.model_copy(deep=True) for p in problem.v2_pools}
    v3_m = {p.pool_id: p.model_copy(deep=True) for p in problem.v3_pools}
    c_m = {p.pool_id: p.model_copy(deep=True) for p in problem.curve_pools}
    half_leg = first_leg.model_copy(update={"amount_in": half_in})
    half_out = simulate_amm_leg(half_leg, v2_m, v3_m, c_m)
    half_leg = half_leg.model_copy(update={"expected_amount_out": half_out})

    partial_plan = ExecutionPlan(
        round_id=problem.round_id,
        fills=[IntentFill(intent_id=it.intent_id, amount_in_filled=half_in, amount_out_received=half_out)],
        cow_transfers=[],
        amm_legs=[half_leg],
    )
    ver = verify_plan(problem, partial_plan)
    assert ver.valid, ver.reason
