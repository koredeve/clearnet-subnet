"""Regression tests proving closure of every finding from the final hostile audit."""

from __future__ import annotations

from copy import deepcopy

import httpx
import pytest

from clearnet.chain.subtensor import ChainClient, create_ephemeral_keypair, derive_epoch_seed, sign_message
from clearnet.engine.generator import canonical_epoch_prices, generate_batch
from clearnet.engine.types import (
    AmmSwapLeg,
    BatchProblem,
    CowTransfer,
    ExecutionPlan,
    IntentFill,
    SwapIntent,
    TokenInfo,
    UniswapV2Pool,
)
from clearnet.engine.verifier import simulate_amm_leg, verify_plan
from clearnet.network.miner_server import create_miner_app
from clearnet.scoring.canonical import (
    canonicalize_plan,
    compute_commitment,
    problem_hash,
    verify_commitment,
)
from clearnet.scoring.mechanism import IncentiveMechanism, MinerSubmission
from clearnet.solvers.baseline import BaselineGreedySolver
from clearnet.solvers.cow_hybrid_solver import CowRingHybridSolver
from clearnet.solvers.split_solver import MultiPoolSplitSolver


def _replay_detour_variant(prob: BatchProblem, base_plan: ExecutionPlan, detour_eth: float) -> ExecutionPlan:
    """Reproduce DeepSeek's seed-101 WETH->USDT->USDC intermediate rerouting attack variant."""
    v2_map = {p.pool_id: deepcopy(p) for p in prob.v2_pools}
    v3_map = {p.pool_id: deepcopy(p) for p in prob.v3_pools}
    curve_map = {p.pool_id: deepcopy(p) for p in prob.curve_pools}
    detour_wei = int(round(detour_eth * 10**18))

    new_legs: list[AmmSwapLeg] = []
    intent_delta_usdc: dict[str, int] = {}

    for idx, leg in enumerate(base_plan.amm_legs):
        if idx == 5 and leg.token_in == "WETH" and leg.token_out == "USDC" and leg.amount_in > detour_wei:
            rem_wei = leg.amount_in - detour_wei
            out_orig_before = simulate_amm_leg(leg, deepcopy(v2_map), deepcopy(v3_map), deepcopy(curve_map))

            rem_leg = AmmSwapLeg(
                intent_id=leg.intent_id,
                pool_id=leg.pool_id,
                pool_type=leg.pool_type,
                token_in="WETH",
                token_out="USDC",
                amount_in=rem_wei,
                expected_amount_out=1,
            )
            out_rem = simulate_amm_leg(rem_leg, v2_map, v3_map, curve_map)
            rem_leg = rem_leg.model_copy(update={"expected_amount_out": out_rem})

            det1 = AmmSwapLeg(
                intent_id=leg.intent_id,
                pool_id="v2_weth_usdt",
                pool_type="v2",
                token_in="WETH",
                token_out="USDT",
                amount_in=detour_wei,
                expected_amount_out=1,
            )
            out_usdt = simulate_amm_leg(det1, v2_map, v3_map, curve_map)
            det1 = det1.model_copy(update={"expected_amount_out": out_usdt})

            det2 = AmmSwapLeg(
                intent_id=leg.intent_id,
                pool_id="curve_3pool",
                pool_type="curve",
                token_in="USDT",
                token_out="USDC",
                amount_in=out_usdt,
                expected_amount_out=1,
            )
            out_usdc = simulate_amm_leg(det2, v2_map, v3_map, curve_map)
            det2 = det2.model_copy(update={"expected_amount_out": out_usdc})

            new_legs.extend([rem_leg, det1, det2])
            intent_delta_usdc[leg.intent_id] = (out_rem + out_usdc) - out_orig_before
        else:
            out = simulate_amm_leg(leg, v2_map, v3_map, curve_map)
            new_legs.append(leg.model_copy(update={"expected_amount_out": out}))

    new_fills: list[IntentFill] = []
    for f in base_plan.fills:
        delta = intent_delta_usdc.get(f.intent_id, 0)
        if delta != 0:
            new_fills.append(f.model_copy(update={"amount_out_received": max(1, f.amount_out_received + delta)}))
        else:
            new_fills.append(f)

    return ExecutionPlan(
        round_id=base_plan.round_id,
        fills=new_fills,
        cow_transfers=list(base_plan.cow_transfers),
        amm_legs=new_legs,
    )


def _sub(
    uid: int,
    round_id: str,
    plan: ExecutionPlan,
    coldkey: str | None = None,
    commit_latency_ms: float = 150.0,
) -> MinerSubmission:
    hk = create_ephemeral_keypair().ss58_address
    salt = f"s_{uid}"
    ch = compute_commitment(canonicalize_plan(plan), salt, hk, round_id)
    return MinerSubmission(
        uid=uid,
        hotkey=hk,
        coldkey=coldkey if coldkey is not None else f"ck_{uid}",
        commit_hash=ch,
        commit_latency_ms=commit_latency_ms,
        reveal_plan=plan,
        reveal_salt=salt,
        reveal_latency_ms=100.0,
        signature_valid=True,
    )


def _shift_cow_surplus_plan(
    plan: ExecutionPlan,
    usdc_shifts: dict[str, int],
) -> ExecutionPlan:
    """Redistribute verified USDC surplus between intents without changing AMM routing or totals."""
    total = sum(usdc_shifts.values())
    fills = []
    for f in plan.fills:
        if f.intent_id == "intent_05":
            fills.append(f.model_copy(update={"amount_out_received": f.amount_out_received - total}))
        elif f.intent_id in usdc_shifts:
            fills.append(
                f.model_copy(update={"amount_out_received": f.amount_out_received + usdc_shifts[f.intent_id]})
            )
        else:
            fills.append(f)
    cows = []
    for c in plan.cow_transfers:
        if c.from_intent_id == "intent_01" and c.to_intent_id == "intent_05" and c.token == "USDC":
            cows.append(c.model_copy(update={"amount": c.amount - total}))
        else:
            cows.append(c)
    for recipient, amt in usdc_shifts.items():
        if recipient == "intent_00":
            for idx, c in enumerate(cows):
                if c.from_intent_id == "intent_01" and c.to_intent_id == "intent_00" and c.token == "USDC":
                    cows[idx] = c.model_copy(update={"amount": c.amount + amt})
                    break
            else:
                cows.append(CowTransfer(from_intent_id="intent_01", to_intent_id="intent_00", token="USDC", amount=amt))
        else:
            cows.append(CowTransfer(from_intent_id="intent_01", to_intent_id=recipient, token="USDC", amount=amt))
    return ExecutionPlan(
        round_id=plan.round_id,
        fills=fills,
        cow_transfers=cows,
        amm_legs=list(plan.amm_legs),
    )


def test_sybil_cow_surplus_redistribution_defeated():
    """Redistributing identical total surplus across intents via CoW must stay clustered & bounded."""
    prob = generate_batch("sybil_cow_redistribute", seed=101)
    honest = CowRingHybridSolver(n_chunks=8).solve(prob)
    independent = MultiPoolSplitSolver(n_chunks=8).solve(prob)
    assert verify_plan(prob, honest).valid

    variants = [
        _shift_cow_surplus_plan(honest, {"intent_00": 6_000_000_000, "intent_02": 130_000_000}),
        _shift_cow_surplus_plan(honest, {"intent_00": 130_000_000, "intent_02": 5_870_000_000}),
        _shift_cow_surplus_plan(honest, {"intent_06": 6_000_000_000, "intent_09": 130_000_000}),
        _shift_cow_surplus_plan(honest, {"intent_06": 130_000_000, "intent_09": 5_870_000_000}),
    ]
    for v in variants:
        ver = verify_plan(prob, v)
        assert ver.valid, ver.reason
        assert abs((ver.net_surplus_usdc - verify_plan(prob, honest).net_surplus_usdc) / 1e6) < 5.0

    mech_solo = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    solo_res = mech_solo.score_round(
        prob,
        [_sub(0, prob.round_id, honest, coldkey="ck_h"), _sub(9, prob.round_id, independent, coldkey="ck_ind")],
    )

    mech = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    subs = [_sub(0, prob.round_id, honest, coldkey="ck_honest"), _sub(9, prob.round_id, independent, coldkey="ck_ind")]
    for idx, v in enumerate(variants, start=1):
        subs.append(_sub(idx, prob.round_id, v, coldkey=f"ck_sybil_{idx}"))
    res = mech.score_round(prob, subs)
    cluster_weight = sum(res.weights[i] for i in (0, 1, 2, 3, 4))
    assert cluster_weight <= solo_res.weights[0] + 1e-12
    assert res.weights[0] == pytest.approx(solo_res.weights[0], rel=1e-12)
    assert res.weights[9] == pytest.approx(solo_res.weights[9], rel=1e-12)
    assert all(res.weights[i] == 0.0 for i in (1, 2, 3, 4))
    assert all(d.cluster_size == 5 for d in res.details if d.uid in (0, 1, 2, 3, 4))


def test_sybil_copies_cannot_grief_or_dilute_honest_against_third_party():
    """Inferior clones must not dilute a strict leader even at lower UIDs; identical ties shrink coalition."""
    prob = generate_batch("sybil_no_grief", seed=101)
    honest = CowRingHybridSolver(n_chunks=8).solve(prob)
    independent = MultiPoolSplitSolver(n_chunks=8).solve(prob)
    detours = [_replay_detour_variant(prob, honest, eth) for eth in (1.6, 3.2, 4.8)]

    mech_clean = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    clean = mech_clean.score_round(
        prob,
        [
            _sub(10, prob.round_id, honest, coldkey="ck_honest"),
            _sub(11, prob.round_id, independent, coldkey="ck_independent"),
        ],
    )
    assert clean.details[0].cluster_size == 1
    assert clean.details[1].cluster_size == 1

    # Attacker places inferior variants on LOWER UIDs 1..3: honest UID 10 keeps 100% weight cleanly!
    mech_detour = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    detour_subs = [_sub(i, prob.round_id, d, coldkey=f"ck_det_{i}") for i, d in enumerate(detours, start=1)] + [
        _sub(10, prob.round_id, honest, coldkey="ck_honest"),
        _sub(11, prob.round_id, independent, coldkey="ck_independent"),
    ]
    det_res = mech_detour.score_round(prob, detour_subs)
    assert det_res.weights[10] == pytest.approx(clean.weights[10], rel=1e-12)
    assert det_res.weights[11] == pytest.approx(clean.weights[11], rel=1e-12)
    assert all(det_res.weights[u] == 0.0 for u in (1, 2, 3))

    # Exact copies at lower UIDs 1..3 must not dilute honest UID 10: the cluster
    # keeps one deterministic WTA winner and the full solo-cluster score cap.
    mech_tie = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    tie_subs = [
        _sub(i, prob.round_id, honest, coldkey=f"ck_tie_{i}", commit_latency_ms=300 + i)
        for i in (1, 2, 3)
    ] + [
        _sub(10, prob.round_id, honest, coldkey="ck_honest", commit_latency_ms=100),
        _sub(11, prob.round_id, independent, coldkey="ck_independent", commit_latency_ms=150),
    ]
    tie_res = mech_tie.score_round(prob, tie_subs)
    # Exact-copy cluster keeps the solo cluster cap and a single WTA winner; the
    # deterministic winner may be any member (never latency-dependent across validators).
    assert sum(tie_res.weights[u] for u in (1, 2, 3, 10)) == pytest.approx(
        clean.weights[10], rel=1e-12
    )
    assert sum(1 for u in (1, 2, 3, 10) if tie_res.weights[u] > 0.0) == 1
    assert tie_res.weights[11] == pytest.approx(clean.weights[11], rel=1e-12)


def test_exact_copy_sybil_cluster_cannot_outvote_honest():
    """Four copies of MultiPoolSplit cannot outvote solo CowRingHybrid or beat 1 solo split."""
    prob = generate_batch("sybil_exact_copy", seed=101)
    cow = CowRingHybridSolver(n_chunks=8).solve(prob)
    split = MultiPoolSplitSolver(n_chunks=8).solve(prob)

    mech_solo = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    solo = mech_solo.score_round(
        prob,
        [_sub(0, prob.round_id, cow, coldkey="ck_cow"), _sub(1, prob.round_id, split, coldkey="ck_split")],
    )

    mech = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    subs = [_sub(0, prob.round_id, cow, coldkey="ck_cow", commit_latency_ms=100)] + [
        _sub(idx, prob.round_id, split, coldkey=f"ck_copy_{idx}", commit_latency_ms=200 + idx)
        for idx in range(1, 5)
    ]
    res = mech.score_round(prob, subs)
    assert res.weights[0] == pytest.approx(solo.weights[0], rel=1e-12)
    assert sum(res.weights[i] for i in range(1, 5)) == pytest.approx(solo.weights[1], rel=1e-12)
    assert all(d.cluster_size == 4 for d in res.details[1:])
    assert sum(1 for d in res.details[1:] if d.raw_score > 0.0) == 1


def test_sybil_token_pair_rerouting_defeated():
    """Exact seed-101 4-variant WETH->USDT->USDC detour PoC must NOT outvote 1 honest solver."""
    prob = generate_batch("sybil_poc_seed101", seed=101)
    honest = CowRingHybridSolver(n_chunks=8).solve(prob)
    assert verify_plan(prob, honest).valid

    variants = [_replay_detour_variant(prob, honest, eth) for eth in (1.6, 3.2, 4.8, 6.4)]
    for v in variants:
        assert verify_plan(prob, v).valid

    mech = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    subs = [_sub(0, prob.round_id, honest, coldkey="ck_honest")]
    for idx, v in enumerate(variants, start=1):
        subs.append(_sub(idx, prob.round_id, v, coldkey=f"ck_sybil_{idx}"))

    res = mech.score_round(prob, subs)
    honest_w = res.weights[0]
    coalition_w = sum(res.weights[i] for i in range(1, 5))
    assert honest_w == pytest.approx(1.0, abs=1e-12)
    assert coalition_w == pytest.approx(0.0, abs=1e-12)
    assert honest_w > coalition_w


def test_per_coldkey_cap_blocks_multi_uid_farming():
    """Multiple UIDs registered under the same coldkey receive at most 1 non-zero weight."""
    prob = generate_batch("coldkey_cap", seed=101)
    honest = CowRingHybridSolver(n_chunks=8).solve(prob)

    mech = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    subs = [
        _sub(0, prob.round_id, honest, coldkey="5HonestColdkey"),
        _sub(1, prob.round_id, honest, coldkey="5FarmColdkey"),
        _sub(2, prob.round_id, honest, coldkey="5FarmColdkey"),
        _sub(3, prob.round_id, honest, coldkey="5FarmColdkey"),
    ]
    res = mech.score_round(prob, subs)
    farm_non_zero = sum(1 for uid in (1, 2, 3) if res.weights[uid] > 0.0)
    assert farm_non_zero <= 1
    capped = [d for d in res.details if d.uid in (1, 2, 3) and d.reason == "coldkey_duplicate_capped"]
    assert len(capped) == 2


@pytest.mark.asyncio
async def test_miner_cache_poisoning_blocked_by_problem_hash():
    """Posting a second BatchProblem with the same round_id must NEVER overwrite honest commit cache."""
    kp = create_ephemeral_keypair()
    app = create_miner_app(
        solver=CowRingHybridSolver(),
        hotkey_signer=lambda msg: sign_message(kp, msg),
        hotkey_ss58=kp.ss58_address,
    )

    prob = generate_batch("sn776_blk8735240", seed=101)
    p_hash1 = problem_hash(prob)

    poisoned = prob.model_copy(update={"intents": prob.intents[:1]})
    p_hash2 = problem_hash(poisoned)
    assert p_hash1 != p_hash2

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://miner") as client:
        r1 = await client.post("/v1/commit", json=prob.model_dump())
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["problem_hash"] == p_hash1

        # Attacker attempts cache overwrite with poisoned BatchProblem & identical round_id
        r_atk = await client.post("/v1/commit", json=poisoned.model_dump())
        assert r_atk.status_code == 200
        assert r_atk.json()["problem_hash"] == p_hash2

        # Ambiguous reveal without problem_hash is rejected (409) instead of silently serving poisoned plan
        r_ambig = await client.post("/v1/reveal", json={"round_id": prob.round_id})
        assert r_ambig.status_code == 409

        # Validator reveals with canonical problem_hash -> retrieves untouched original plan
        r_rev = await client.post("/v1/reveal", json={"round_id": prob.round_id, "problem_hash": p_hash1})
        assert r_rev.status_code == 200
        rev_data = r_rev.json()
        rev_plan = ExecutionPlan.model_validate(rev_data["plan"])
        assert len(rev_plan.fills) == len(prob.intents)
        assert verify_commitment(rev_plan, rev_data["salt"], kp.ss58_address, prob.round_id, d1["commitment"])

        # Multiple validators in the same canonical epoch must all be able to reveal the
        # committed plan. The first reveal must not destroy the cache entry.
        r_rev2 = await client.post("/v1/reveal", json={"round_id": prob.round_id, "problem_hash": p_hash1})
        assert r_rev2.status_code == 200
        rev_data2 = r_rev2.json()
        assert rev_data2["plan"] == rev_data["plan"]
        assert rev_data2["salt"] == rev_data["salt"]

        # Flooding unrelated problem_hashes for the same round must not lock out the
        # canonical problem with a 429 (bounded LRU only evicts on capacity overflow).
        for i in range(6):
            extra = prob.model_copy(update={"intents": prob.intents[: max(1, i + 1)], "seed": 10_000 + i})
            r_extra = await client.post("/v1/commit", json=extra.model_dump())
            assert r_extra.status_code == 200
        r_again = await client.post("/v1/reveal", json={"round_id": prob.round_id, "problem_hash": p_hash1})
        assert r_again.status_code == 200
        assert verify_commitment(
            ExecutionPlan.model_validate(r_again.json()["plan"]),
            r_again.json()["salt"],
            kp.ss58_address,
            prob.round_id,
            d1["commitment"],
        )


def test_intermediate_token_closed_cycle_rejected():
    """Intermediate-token cycles (WETH->USDC->WBTC->USDC->USDT) must fail while CoW rings pass."""
    tokens = {
        "WETH": TokenInfo(symbol="WETH", decimals=18, price_usdc=2400.0),
        "USDC": TokenInfo(symbol="USDC", decimals=6, price_usdc=1.0),
        "WBTC": TokenInfo(symbol="WBTC", decimals=8, price_usdc=88000.0),
        "USDT": TokenInfo(symbol="USDT", decimals=6, price_usdc=1.0),
    }
    v2_pools = [
        UniswapV2Pool(
            pool_id="weth_usdc",
            token0="WETH",
            token1="USDC",
            reserve0=100 * 10**18,
            reserve1=240_000 * 10**6,
            fee_bps=30,
        ),
        UniswapV2Pool(
            pool_id="usdc_wbtc_cheap",
            token0="USDC",
            token1="WBTC",
            reserve0=100_000 * 10**6,
            reserve1=2 * 10**8,
            fee_bps=30,
        ),
        UniswapV2Pool(
            pool_id="wbtc_usdc_rich",
            token0="WBTC",
            token1="USDC",
            reserve0=1 * 10**8,
            reserve1=100_000 * 10**6,
            fee_bps=30,
        ),
        UniswapV2Pool(
            pool_id="usdc_usdt",
            token0="USDC",
            token1="USDT",
            reserve0=1_000_000 * 10**6,
            reserve1=1_000_000 * 10**6,
            fee_bps=4,
        ),
    ]
    intent = SwapIntent(
        intent_id="it_0",
        user_id="user_0",
        token_in="WETH",
        token_out="USDT",
        amount_in=10**18,
        min_amount_out=1_000 * 10**6,
    )
    prob = BatchProblem(round_id="cyc_test", seed=1, tokens=tokens, intents=[intent], v2_pools=v2_pools)

    v2_map = {p.pool_id: deepcopy(p) for p in prob.v2_pools}
    legs: list[AmmSwapLeg] = []
    amt = intent.amount_in
    for pid, tin, tout in (
        ("weth_usdc", "WETH", "USDC"),
        ("usdc_wbtc_cheap", "USDC", "WBTC"),
        ("wbtc_usdc_rich", "WBTC", "USDC"),
        ("usdc_usdt", "USDC", "USDT"),
    ):
        leg = AmmSwapLeg(
            intent_id="it_0",
            pool_id=pid,
            pool_type="v2",
            token_in=tin,
            token_out=tout,
            amount_in=amt,
            expected_amount_out=1,
        )
        amt = simulate_amm_leg(leg, v2_map, {}, {})
        legs.append(leg.model_copy(update={"expected_amount_out": amt}))

    cycle_plan = ExecutionPlan(
        round_id="cyc_test",
        fills=[IntentFill(intent_id="it_0", amount_in_filled=intent.amount_in, amount_out_received=amt)],
        amm_legs=legs,
    )
    ver = verify_plan(prob, cycle_plan)
    assert not ver.valid
    assert "cycle" in ver.reason

    # Confirm cross-intent CoW ring plan remains valid
    batch = generate_batch("cow_ok", seed=101)
    cow_plan = CowRingHybridSolver(n_chunks=8).solve(batch)
    cow_ver = verify_plan(batch, cow_plan)
    assert cow_ver.valid
    assert cow_ver.cow_volume_usdc > 0


def test_canonical_epoch_consensus_identical_across_validators_and_fail_closed():
    """Chain-canonical seed + prices guarantee identical problem_hash and fail closed when RPC fails."""
    rid_a, seed_a, blk_a = derive_epoch_seed("test", 776, 8_735_241, "0xdeadbeef", epoch_length_blocks=10)
    rid_b, seed_b, blk_b = derive_epoch_seed("test", 776, 8_735_249, "0xdeadbeef", epoch_length_blocks=10)
    assert rid_a == rid_b and seed_a == seed_b and blk_a == blk_b

    p_a = generate_batch(rid_a, seed=seed_a, live_prices=canonical_epoch_prices(seed_a), block_ref=blk_a)
    p_b = generate_batch(rid_b, seed=seed_b, live_prices=canonical_epoch_prices(seed_b), block_ref=blk_b)
    assert problem_hash(p_a) == problem_hash(p_b)

    class BrokenSubtensor:
        def block_info(self, _blk: int):
            raise ConnectionError("rpc offline")

    client = ChainClient(network="test", netuid=776, dry_run=True)
    client._subtensor = BrokenSubtensor()
    with pytest.raises(RuntimeError, match="Failed to fetch canonical block hash"):
        client.get_block_hash(8_735_240, strict=True)


def test_hotkey_rotation_resets_ema():
    """Rotating a UID to a new hotkey resets prior accrued EMA instead of inheriting trust."""
    prob1 = generate_batch("rot_1", seed=101)
    prob2 = generate_batch("rot_2", seed=102)
    cow1 = CowRingHybridSolver(n_chunks=8).solve(prob1)
    base2 = BaselineGreedySolver().solve(prob2)

    hk_old = create_ephemeral_keypair().ss58_address
    hk_new = create_ephemeral_keypair().ss58_address
    salt1, salt2 = "s1", "s2"
    mech = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)

    r1 = mech.score_round(
        prob1,
        [
            MinerSubmission(
                uid=0,
                hotkey=hk_old,
                coldkey="ck_0",
                commit_hash=compute_commitment(canonicalize_plan(cow1), salt1, hk_old, prob1.round_id),
                commit_latency_ms=100.0,
                reveal_plan=cow1,
                reveal_salt=salt1,
                reveal_latency_ms=100.0,
                signature_valid=True,
            )
        ],
    )
    assert r1.details[0].ema_score > 0.2

    r2 = mech.score_round(
        prob2,
        [
            MinerSubmission(
                uid=0,
                hotkey=hk_new,
                coldkey="ck_0",
                commit_hash=compute_commitment(canonicalize_plan(base2), salt2, hk_new, prob2.round_id),
                commit_latency_ms=100.0,
                reveal_plan=base2,
                reveal_salt=salt2,
                reveal_latency_ms=100.0,
                signature_valid=True,
            )
        ],
    )
    assert r2.details[0].ema_score == 0.0
    assert mech.normalized_weights()[0] == 0.0
