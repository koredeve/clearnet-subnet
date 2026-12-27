"""Unit tests for ClearNet's incentive mechanism, commit-reveal, Sybil penalty, and EMA slash."""

from __future__ import annotations

from hashlib import sha256

import pytest

from clearnet.engine.generator import canonical_epoch_prices, generate_batch
from clearnet.scoring.canonical import canonicalize_plan, compute_commitment
from clearnet.scoring.mechanism import IncentiveMechanism, MinerSubmission
from clearnet.solvers.attacks import ConservationCheaterSolver
from clearnet.solvers.baseline import BaselineGreedySolver
from clearnet.solvers.cow_hybrid_solver import CowRingHybridSolver
from clearnet.solvers.split_solver import MultiPoolSplitSolver


def _mk_sub(
    uid: int,
    hk: str,
    problem,
    plan,
    salt: str = "s1",
    lat_ms: float = 200.0,
    coldkey: str | None = None,
) -> MinerSubmission:
    c = compute_commitment(canonicalize_plan(plan), salt, hk, problem.round_id)
    return MinerSubmission(
        uid=uid,
        hotkey=hk,
        coldkey=coldkey if coldkey is not None else f"ck_{uid}",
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

    # Three Sybil submissions. Use identical commit latency so the cryptographic
    # tie-break picks one deterministic representative; all non-representatives zero.
    mech_sybil = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve, sybil_exponent=1.5)
    sybil_subs = [
        _mk_sub(1, "hk_s1", problem, plan, salt="a"),
        _mk_sub(2, "hk_s2", problem, plan, salt="b"),
        _mk_sub(3, "hk_s3", problem, plan, salt="c"),
    ]
    res_sybil = mech_sybil.score_round(problem, sybil_subs)
    total_sybil_raw = sum(d.raw_score for d in res_sybil.details)

    assert all(d.cluster_size == 3 for d in res_sybil.details)
    # Exact duplicates use the WTA cap: total equals one solo miner, never amplified.
    assert total_sybil_raw == pytest.approx(solo_raw, rel=1e-6)
    assert sum(1 for d in res_sybil.details if d.raw_score > 0.0) == 1
    assert sum(1 for d in res_sybil.details if d.sybil_penalty == 1.0) == 1


def test_same_coldkey_hotkeys_cannot_zero_rivals_before_cap():
    """One coldkey's hotkey portfolio cannot win multiple clusters and zero rivals before the cap runs.

    Six solver settings from six hotkeys under one coldkey previously took 100% of this round:
    all three rivals were zeroed by cluster WTA, then all but one of the portfolio's hotkeys were
    removed by the later coldkey cap. With the pre-cap only the strongest plan enters the clusters,
    so the rival split plan survives and is paid.
    """
    seed = int.from_bytes(sha256(b"clearnet-160").digest()[:6], "big")
    problem = generate_batch(round_id=f"epoch_{seed}", seed=seed, live_prices=canonical_epoch_prices(seed))
    solvers = {
        "cow 16": CowRingHybridSolver(16),
        "cow 8": CowRingHybridSolver(8),
        "cow 4": CowRingHybridSolver(4),
        "split 20": MultiPoolSplitSolver(20),
        "split 12": MultiPoolSplitSolver(12),
        "split 4": MultiPoolSplitSolver(4),
    }
    plans = {name: solver.solve(problem) for name, solver in solvers.items()}
    rival_names = ("split 4", "split 12", "cow 8")
    subs = [
        _mk_sub(uid, f"attacker-{uid}", problem, plans[name], salt=f"a{uid}", lat_ms=500.0, coldkey="attacker-coldkey")
        for uid, name in enumerate(solvers)
    ]
    subs += [
        _mk_sub(len(solvers) + i, f"rival-{i}", problem, plans[name], salt=f"r{i}", lat_ms=1000.0, coldkey=f"rival-coldkey-{i}")
        for i, name in enumerate(rival_names)
    ]

    mech = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    res = mech.score_round(problem, subs)
    details = {d.uid: d for d in res.details}

    attacker_positive = [uid for uid in range(len(solvers)) if details[uid].raw_score > 0.0]
    assert len(attacker_positive) <= 1
    capped = [uid for uid in range(len(solvers)) if details[uid].reason == "coldkey_duplicate_capped"]
    assert len(capped) == len(solvers) - 1
    assert all(not details[uid].slashed for uid in range(len(solvers)))

    rival_positive = [uid for uid in range(len(solvers), len(subs)) if details[uid].raw_score > 0.0]
    assert rival_positive, "rival in the other strategy family must survive the pre-cap"
    attacker_share = sum(res.weights[uid] for uid in range(len(solvers)))
    assert attacker_share < 0.6  # was 1.0 before the fix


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


def test_absent_uid_is_slashed_and_loses_weight():
    """UID absent from submissions decays like a slashed miner, not keeping stale weight."""
    mech = IncentiveMechanism(
        baseline_solver_fn=BaselineGreedySolver().solve,
        slash_penalty=0.9,
    )
    p1 = generate_batch("absent_1", seed=101)
    cow1 = CowRingHybridSolver(n_chunks=8).solve(p1)
    split1 = MultiPoolSplitSolver(n_chunks=8).solve(p1)
    r1 = mech.score_round(
        p1,
        [
            _mk_sub(10, "hk10", p1, cow1, salt="s10"),
            _mk_sub(11, "hk11", p1, split1, salt="s11"),
        ],
    )
    assert r1.weights[10] > 0.0 and r1.weights[11] > 0.0
    ema10_r1 = mech.ema_scores[10]
    assert ema10_r1 > 0.0

    # UID 10 disappears from submissions (as if dropped from metagraph discovery).
    r_last = None
    for i in range(9):
        p = generate_batch(f"absent_{i + 2}", seed=200 + i)
        plan = CowRingHybridSolver(n_chunks=8).solve(p)
        r_last = mech.score_round(p, [_mk_sub(11, "hk11", p, plan, salt=f"s{i + 12}")])
        if i == 0:
            assert mech.ema_scores[10] == pytest.approx(ema10_r1 * 0.1, rel=1e-12)
            assert mech.ema_scores[11] > 0.0

    assert r_last is not None
    assert 10 not in {d.uid for d in r_last.details}
    assert mech.ema_scores[10] == 0.0
    assert mech.normalized_weights()[10] == 0.0
    uids, _ = mech.u16_weights()
    assert 10 not in uids
    assert 11 in uids


def test_hotkey_rotation_after_absence_still_resets_ema():
    """Retaining last_hotkey through absent rounds preserves the rotation reset invariant."""
    mech = IncentiveMechanism(
        baseline_solver_fn=BaselineGreedySolver().solve,
        slash_penalty=0.5,
    )
    p1 = generate_batch("rot_abs_1", seed=301)
    plan1 = CowRingHybridSolver(n_chunks=8).solve(p1)
    mech.score_round(p1, [_mk_sub(7, "hk_old", p1, plan1, salt="s1")])
    ema_before = mech.ema_scores[7]
    assert ema_before > 0.0

    p2 = generate_batch("rot_abs_2", seed=302)
    mech.score_round(p2, [])
    assert mech.ema_scores[7] == pytest.approx(ema_before * 0.5, rel=1e-12)
    assert mech.last_hotkey_by_uid[7] == "hk_old"

    p3 = generate_batch("rot_abs_3", seed=303)
    base3 = BaselineGreedySolver().solve(p3)
    r3 = mech.score_round(p3, [_mk_sub(7, "hk_new", p3, base3, salt="s3")])
    assert r3.details[0].ema_score == 0.0
    assert mech.normalized_weights()[7] == 0.0


def test_absent_uid_decay_persists_across_restart(tmp_path):
    state_file = tmp_path / "ema_absent_state.json"
    p1 = generate_batch("absent_state_1", seed=401)
    plan1 = CowRingHybridSolver(n_chunks=8).solve(p1)
    mech1 = IncentiveMechanism(
        baseline_solver_fn=BaselineGreedySolver().solve,
        state_path=state_file,
        slash_penalty=0.5,
    )
    mech1.score_round(p1, [_mk_sub(5, "hk5", p1, plan1, salt="s1")])
    ema_before = mech1.ema_scores[5]
    assert ema_before > 0.0

    p2 = generate_batch("absent_state_2", seed=402)
    mech1.score_round(p2, [])
    assert mech1.ema_scores[5] == pytest.approx(ema_before * 0.5, rel=1e-12)

    mech2 = IncentiveMechanism(
        baseline_solver_fn=BaselineGreedySolver().solve,
        state_path=state_file,
        slash_penalty=0.5,
    )
    assert mech2.ema_scores[5] == pytest.approx(ema_before * 0.5, rel=1e-12)
