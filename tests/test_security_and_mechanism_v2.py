"""Regression tests for Step 2-3 security, SSRF, cache TTL, diversity, and tie-breaking fixes."""

from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx
import pytest

from clearnet.chain.subtensor import ChainClient, ChainNeuron, create_ephemeral_keypair, sign_message
from clearnet.engine.generator import canonical_epoch_prices, generate_batch
from clearnet.network.gateway import create_gateway_app
from clearnet.network.miner_server import create_miner_app
from clearnet.scoring.canonical import canonicalize_plan, compute_commitment, problem_hash
from clearnet.scoring.mechanism import IncentiveMechanism, MinerSubmission
from clearnet.solvers.baseline import BaselineGreedySolver
from clearnet.solvers.cow_hybrid_solver import CowRingHybridSolver
from clearnet.solvers.split_solver import MultiPoolSplitSolver
from scripts.run_validator import discover_miners_from_metagraph, is_safe_public_axon_ip


def _mk_sub(uid: int, prob, plan, coldkey: str = "", latency_ms: float = 100.0) -> MinerSubmission:
    hk = create_ephemeral_keypair().ss58_address
    salt = f"s_{uid}"
    return MinerSubmission(
        uid=uid,
        hotkey=hk,
        coldkey=coldkey,
        commit_hash=compute_commitment(canonicalize_plan(plan), salt, hk, prob.round_id),
        commit_latency_ms=latency_ms,
        reveal_plan=plan,
        reveal_salt=salt,
        reveal_latency_ms=100.0,
        signature_valid=True,
    )


def test_near_equivalent_solvers_not_falsely_zeroed_but_variants_cannot_amplify():
    """Live UID1/UID2 chunk variants both score; registering 7 chunk variants as Sybils cannot amplify weight."""
    live_seed = 10148648660270252930
    prob_live = generate_batch(
        "sn776_blk8735410",
        seed=live_seed,
        live_prices=canonical_epoch_prices(live_seed),
        block_ref=8735410,
    )
    mech_live = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    res_live = mech_live.score_round(
        prob_live,
        [
            _mk_sub(1, prob_live, MultiPoolSplitSolver(n_chunks=16).solve(prob_live), coldkey="ck_16", latency_ms=100),
            _mk_sub(2, prob_live, MultiPoolSplitSolver(n_chunks=12).solve(prob_live), coldkey="ck_12", latency_ms=101),
        ],
    )
    assert all(d.valid for d in res_live.details)
    assert res_live.weights[1] > 0.45 and res_live.weights[2] > 0.45
    assert all(d.sybil_penalty > 0 for d in res_live.details)

    # Seven variants of the same solver across seven UIDs must be grouped into one
    # cluster, with only the best representative scoring (WTA cluster cap).
    prob_101 = generate_batch("seed101_7chunks", seed=101)
    variants = {
        n: MultiPoolSplitSolver(n_chunks=n).solve(prob_101) for n in (1, 2, 4, 8, 12, 16, 24)
    }
    cow = CowRingHybridSolver(n_chunks=8).solve(prob_101)

    mech_clean = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    clean = mech_clean.score_round(
        prob_101,
        [
            _mk_sub(10, prob_101, cow, coldkey="ck_cow", latency_ms=100),
            _mk_sub(11, prob_101, variants[1], coldkey="ck_best_split", latency_ms=101),
        ],
    )

    mech_7 = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    subs_7 = [
        _mk_sub(100 + n, prob_101, variants[n], coldkey=f"ck_{n}", latency_ms=200 + n)
        for n in variants
    ] + [_mk_sub(10, prob_101, cow, coldkey="ck_cow", latency_ms=100)]
    res_7 = mech_7.score_round(prob_101, subs_7)

    split_details = [d for d in res_7.details if d.uid >= 100]
    assert all(d.cluster_size == 7 for d in split_details)
    assert sum(1 for d in split_details if d.raw_score > 0.0) == 1
    split_coalition = sum(res_7.weights[100 + n] for n in variants)
    assert split_coalition == pytest.approx(clean.weights[11], rel=1e-6)
    assert res_7.weights[10] == pytest.approx(clean.weights[10], rel=1e-6)


def test_lower_uid_copy_cannot_hijack_higher_uid_honest_miner():
    """Exact copies at lower UIDs that commit later must NEVER steal weight or zero honest UID 10."""
    prob = generate_batch("uid_hijack", seed=101)
    plan = CowRingHybridSolver(n_chunks=8).solve(prob)
    mech = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    res = mech.score_round(
        prob,
        [
            _mk_sub(1, prob, plan, coldkey="ck_attacker_1", latency_ms=300),
            _mk_sub(2, prob, plan, coldkey="ck_attacker_2", latency_ms=301),
            _mk_sub(10, prob, plan, coldkey="ck_honest_10", latency_ms=100),
        ],
    )
    assert all(d.cluster_size == 3 for d in res.details)
    assert res.weights[10] == pytest.approx(1.0, rel=1e-9)
    assert res.weights[1] == 0.0
    assert res.weights[2] == 0.0


def test_ssrf_private_and_metadata_axons_blocked():
    """Validator metagraph discovery must drop loopback, private, unspecified & cloud-metadata SSRF IPs."""
    assert not is_safe_public_axon_ip("127.0.0.1")
    assert not is_safe_public_axon_ip("169.254.169.254")
    assert not is_safe_public_axon_ip("10.0.0.1")
    assert not is_safe_public_axon_ip("192.168.1.5")
    assert not is_safe_public_axon_ip("0.0.0.0")
    assert is_safe_public_axon_ip("105.127.13.128")

    class MockChain(ChainClient):
        def __init__(self):
            super().__init__(network="test", netuid=776, dry_run=True)

        @property
        def wallet(self):
            raise RuntimeError("no wallet")

        def get_metagraph_neurons(self):
            return [
                ChainNeuron(uid=1, hotkey="hk1", coldkey="ck1", axon_ip="127.0.0.1", axon_port=8091),
                ChainNeuron(uid=2, hotkey="hk2", coldkey="ck2", axon_ip="169.254.169.254", axon_port=80),
                ChainNeuron(uid=3, hotkey="hk3", coldkey="ck3", axon_ip="10.0.0.5", axon_port=8093),
                ChainNeuron(uid=4, hotkey="hk4", coldkey="ck4", axon_ip="105.127.13.128", axon_port=8091),
            ]

    eps = discover_miners_from_metagraph(MockChain())
    assert [e.uid for e in eps] == [4]
    assert eps[0].base_url == "http://105.127.13.128:8091"


@pytest.mark.asyncio
async def test_miner_cache_ttl_eviction_protection():
    """Spam commits must return 429 instead of evicting active cached commits before min_evict_ttl_s."""
    kp = create_ephemeral_keypair()
    app = create_miner_app(
        solver=CowRingHybridSolver(),
        hotkey_signer=lambda msg: sign_message(kp, msg),
        hotkey_ss58=kp.ss58_address,
        max_cache_entries=4,
        min_evict_ttl_s=60.0,
        max_commits_per_minute=200,
    )
    prob0 = generate_batch("ttl_0", seed=101)
    ph0 = problem_hash(prob0)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://miner") as client:
        r0 = await client.post("/v1/commit", json=prob0.model_dump())
        assert r0.status_code == 200
        for i in range(1, 4):
            p_i = generate_batch(f"ttl_{i}", seed=101 + i)
            assert (await client.post("/v1/commit", json=p_i.model_dump())).status_code == 200

        # 5th entry within TTL must return 429 and NOT evict prob0
        p4 = generate_batch("ttl_4", seed=105)
        r4 = await client.post("/v1/commit", json=p4.model_dump())
        assert r4.status_code == 429

        rev = await client.post("/v1/reveal", json={"round_id": "ttl_0", "problem_hash": ph0})
        assert rev.status_code == 200
        assert rev.json()["problem_hash"] == ph0


@pytest.mark.asyncio
async def test_gateway_malformed_and_infinite_price_returns_422_not_500(tmp_path: Path):
    """Missing token references or infinite/NaN oracle prices must fail cleanly with HTTP 422."""
    app = create_gateway_app(
        telemetry_path=tmp_path / "rounds.jsonl",
        deployment_path=tmp_path / "deploy.json",
    )
    prob = generate_batch("gw_bad", seed=101)
    d = prob.model_dump()
    d["intents"][0]["token_out"] = "NONEXISTENT_TOKEN"

    bad_inf = prob.model_dump()
    bad_inf["tokens"]["WETH"]["price_usdc"] = float("inf")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        r1 = await client.post("/v1/solve", json=d)
        assert r1.status_code == 422

        import json

        # json.dumps allows AllowNaN by default -> tests Pydantic / server rejection of Infinity
        r2 = await client.post(
            "/v1/solve",
            content=json.dumps(bad_inf),
            headers={"content-type": "application/json"},
        )
        assert r2.status_code == 422


def test_validator_ema_state_persists_across_restart(tmp_path: Path):
    """Validator IncentiveMechanism restores EMA scores & last hotkeys cleanly from state_path."""
    state_file = tmp_path / "ema_state.json"
    prob = generate_batch("persist_1", seed=101)
    cow = CowRingHybridSolver(n_chunks=8).solve(prob)

    mech1 = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve, state_path=state_file)
    res1 = mech1.score_round(prob, [_mk_sub(7, prob, cow, coldkey="ck_7")])
    assert state_file.exists()
    assert res1.details[0].ema_score > 0.2

    mech2 = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve, state_path=state_file)
    assert mech2.ema_scores[7] == pytest.approx(mech1.ema_scores[7], rel=1e-12)
    assert mech2.last_hotkey_by_uid[7] == mech1.last_hotkey_by_uid[7]


def test_live_http_proof_artifacts_reconstruct_and_match():
    """Committed live HTTP proof must reconstruct from public seed/prices and match combined proof."""
    from copy import deepcopy
    import json

    from scripts.verify_live_testnet import verify_http_proof_shape

    root = Path(__file__).resolve().parent.parent
    http_proof = json.loads((root / "data" / "testnet_live_http_proof.json").read_text(encoding="utf-8"))
    summary = verify_http_proof_shape(http_proof)
    assert summary["round_id"] == "sn776_blk8735670"
    assert summary["num_intents"] == 10
    assert summary["recomputed_baseline_usdc"] == pytest.approx(20706.704499, abs=1e-6)
    assert summary["extrinsic_id"] == "8735675-0007"
    assert summary["weights"] == {
        "1": 0.5153729788785107,
        "2": 0.48462702112148937,
    }

    combined = json.loads((root / "data" / "testnet_live_proof.json").read_text(encoding="utf-8"))
    assert combined["round_id"] == http_proof["live_http_round"]["round_id"]
    assert combined["seed"] == http_proof["live_http_round"]["seed"]
    assert combined["epoch_block"] == 8735670
    assert combined["baseline_surplus_usdc"] == pytest.approx(
        http_proof["live_http_round"]["baseline_surplus_usdc"], abs=1e-9
    )
    assert combined["weights_submitted"] == {
        str(k): v for k, v in http_proof["live_http_round"]["scoring"]["weights"].items()
    }
    assert combined["set_weights_result"]["extrinsic_id"] == "8735675-0007"

    tampered = deepcopy(http_proof)
    tampered["live_http_round"]["baseline_surplus_usdc"] += 1.0
    with pytest.raises(AssertionError):
        verify_http_proof_shape(tampered)


@pytest.mark.asyncio
async def test_duplicate_intent_id_and_pool_id_rejected(tmp_path: Path):
    """BatchProblem and /v1/solve must reject duplicate intent_id and duplicate pool_id with 422."""
    from copy import deepcopy
    from pydantic import ValidationError
    from clearnet.engine.types import BatchProblem

    prob = generate_batch("dup_ids", seed=101)
    base = prob.model_dump()

    dup_intent = deepcopy(base)
    dup_intent["intents"].append(deepcopy(dup_intent["intents"][0]))
    with pytest.raises(ValidationError, match="duplicate intent_id"):
        BatchProblem.model_validate(dup_intent)

    dup_v2_pool = deepcopy(base)
    dup_v2_pool["v2_pools"].append(deepcopy(dup_v2_pool["v2_pools"][0]))
    with pytest.raises(ValidationError, match="duplicate pool_id"):
        BatchProblem.model_validate(dup_v2_pool)

    cross_dup_pool = deepcopy(base)
    cross_dup_pool["v3_pools"][0]["pool_id"] = cross_dup_pool["v2_pools"][0]["pool_id"]
    with pytest.raises(ValidationError, match="duplicate pool_id"):
        BatchProblem.model_validate(cross_dup_pool)

    app = create_gateway_app(
        telemetry_path=tmp_path / "rounds.jsonl",
        deployment_path=tmp_path / "deploy.json",
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        r_intent = await client.post("/v1/solve", json=dup_intent)
        assert r_intent.status_code == 422
        r_pool = await client.post("/v1/solve", json=dup_v2_pool)
        assert r_pool.status_code == 422
        r_cross = await client.post("/v1/solve", json=cross_dup_pool)
        assert r_cross.status_code == 422
