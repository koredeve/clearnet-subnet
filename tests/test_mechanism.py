"""Unit tests for ClearNet's incentive mechanism, commit-reveal, Sybil penalty, and EMA slash."""

from __future__ import annotations

import pytest

from clearnet.engine.generator import generate_batch
from clearnet.scoring.canonical import canonicalize_plan, compute_commitment
from clearnet.scoring.mechanism import IncentiveMechanism, MinerSubmission
from clearnet.solvers.attacks import ConservationCheaterSolver
from clearnet.solvers.baseline import BaselineGreedySolver
from clearnet.solvers.cow_hybrid_solver import CowRingHybridSolver


def _mk_sub(uid: int, hk: str, problem, plan, salt: str = "s1", lat_ms: float = 200.0) -> MinerSubmission:
    c = compute_commitment(canonicalize_plan(plan), salt, hk, problem.round_id)
    return MinerSubmission(
        uid=uid,
        hotkey=hk,
        commit_hash=c,
        commit_latency_ms=lat_ms,
        reveal_plan=plan,
        reveal_salt=salt,
        reveal_latency_ms=50.0,
        signature_valid=True,
    )


def test_baseline_floor_and_cheater_slash():
    problem = generate_batch("mech_1", seed=101)
    mech = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)

    base_plan = BaselineGreedySolver().solve(problem)
    cow_plan = CowRingHybridSolver().solve(problem)
    cheat_plan = ConservationCheaterSolver(cow_plan.__class__ and CowRingHybridSolver()).solve(problem)

    subs = [
        _mk_sub(0, "hk_base", problem, base_plan),
        _mk_sub(1, "hk_cow", problem, cow_plan),
        _mk_sub(2, "hk_cheat", problem, cheat_plan),
    ]
    res = mech.score_round(problem, subs)
    by_uid = {d.uid: d for d in res.details}

    assert by_uid[0].valid and not by_uid[0].slashed
    assert by_uid[0].excess_surplus_usdc == 0.0
    assert by_uid[0].round_norm_score == 0.0

    assert by_uid[1].valid and by_uid[1].round_norm_score == 1.0
    assert by_uid[2].slashed and by_uid[2].round_norm_score == 0.0
    assert res.weights[1] == 1.0
    assert res.weights[0] == 0.0
    assert res.weights[2] == 0.0


def test_tampered_reveal_slashed():
    problem = generate_batch("mech_2", seed=202)
    mech = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    plan = CowRingHybridSolver().solve(problem)
    sub = _mk_sub(1, "hk_tamper", problem, plan, salt="good_salt")
    tampered = plan.model_copy(deep=True)
    tampered.fills[0].amount_out_received += 1
    sub.reveal_plan = tampered

    res = mech.score_round(problem, [sub])
    assert res.details[0].slashed
    assert res.details[0].reason == "commit_mismatch"


def test_sybil_cluster_superlinear_penalty():
    """Copying an identical plan across k=3 UIDs cannot amplify total score above 1 solo miner."""
    problem = generate_batch("mech_3", seed=303)
    mech = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve, sybil_exponent=1.5)
    plan = CowRingHybridSolver().solve(problem)

    # Single honest miner
    res_single = mech.score_round(problem, [_mk_sub(10, "hk_solo", problem, plan)])
    solo_raw = res_single.details[0].raw_score

    # 3 Sybil copies of the exact same plan
    mech_sybil = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve, sybil_exponent=1.5)
    sybil_subs = [
        _mk_sub(1, "hk_s1", problem, plan, salt="a"),
        _mk_sub(2, "hk_s2", problem, plan, salt="b"),
        _mk_sub(3, "hk_s3", problem, plan, salt="c"),
    ]
    res_sybil = mech_sybil.score_round(problem, sybil_subs)
    total_sybil_raw = sum(d.raw_score for d in res_sybil.details)

    assert all(d.cluster_size == 3 for d in res_sybil.details)
    # Symmetric cluster penalty (1 / k^1.5) for identical ties: total sum shrinks by 1/sqrt(3)
    # and all 3 tied UIDs receive equal penalty (never handing 100% to a lower-UID copy).
    assert total_sybil_raw == pytest.approx(solo_raw / (3**0.5), rel=1e-6)
    assert all(d.sybil_penalty == pytest.approx(1.0 / (3**1.5), rel=1e-6) for d in res_sybil.details)
    assert all(res_sybil.weights[u] == pytest.approx(1.0 / 3.0, rel=1e-6) for u in (1, 2, 3))


def test_ema_slash_decays_previously_honest_cheater():
    mech = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve, alpha=0.3, slash_penalty=0.5)
    p1 = generate_batch("ema_1", seed=1)
    cow1 = CowRingHybridSolver().solve(p1)
    mech.score_round(p1, [_mk_sub(1, "hk1", p1, cow1)])
    ema_before = mech.ema_scores[1]
    assert ema_before > 0

    p2 = generate_batch("ema_2", seed=2)
    cheat2 = ConservationCheaterSolver(CowRingHybridSolver()).solve(p2)
    mech.score_round(p2, [_mk_sub(1, "hk1", p2, cheat2)])
    assert mech.ema_scores[1] == ema_before * 0.5
