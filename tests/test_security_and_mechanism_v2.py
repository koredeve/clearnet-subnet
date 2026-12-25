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


def _mk_sub(uid: int, prob, plan, coldkey: str = "") -> MinerSubmission:
    hk = create_ephemeral_keypair().ss58_address
    salt = f"s_{uid}"
    return MinerSubmission(
        uid=uid,
        hotkey=hk,
        coldkey=coldkey,
        commit_hash=compute_commitment(canonicalize_plan(plan), salt, hk, prob.round_id),
        commit_latency_ms=100.0,
        reveal_plan=plan,
        reveal_salt=salt,
        reveal_latency_ms=100.0,
        signature_valid=True,
    )


def test_distinct_multipool_split_solvers_not_falsely_merged():
    """MultiPoolSplitSolver(16) vs (12) on live sn776 and all 7 chunk counts on seed 101 stay cluster_size=1."""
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
            _mk_sub(1, prob_live, MultiPoolSplitSolver(n_chunks=16).solve(prob_live), coldkey="ck_16"),
            _mk_sub(2, prob_live, MultiPoolSplitSolver(n_chunks=12).solve(prob_live), coldkey="ck_12"),
        ],
    )
    assert all(d.cluster_size == 1 for d in res_live.details)
    assert res_live.weights[1] > 0.45 and res_live.weights[2] > 0.45

    prob_101 = generate_batch("seed101_7chunks", seed=101)
    mech_7 = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    subs_7 = [
        _mk_sub(n, prob_101, MultiPoolSplitSolver(n_chunks=n).solve(prob_101), coldkey=f"ck_{n}")
        for n in (1, 2, 4, 8, 12, 16, 24)
    ]
    res_7 = mech_7.score_round(prob_101, subs_7)
    assert all(d.cluster_size == 1 for d in res_7.details)
    assert all(res_7.weights[n] > 0.10 for n in (1, 2, 4, 8, 12, 16, 24))


def test_lower_uid_copy_cannot_hijack_higher_uid_honest_miner():
    """Exact copies at lower UIDs (1, 2) must NEVER steal 100% weight or zero honest UID 10."""
    prob = generate_batch("uid_hijack", seed=101)
    plan = CowRingHybridSolver(n_chunks=8).solve(prob)
    mech = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    res = mech.score_round(
        prob,
        [
            _mk_sub(1, prob, plan, coldkey="ck_attacker_1"),
            _mk_sub(2, prob, plan, coldkey="ck_attacker_2"),
            _mk_sub(10, prob, plan, coldkey="ck_honest_10"),
        ],
    )
    assert res.weights[10] == pytest.approx(1.0 / 3.0, rel=1e-9)
    assert res.weights[1] == pytest.approx(res.weights[10], rel=1e-9)
    assert res.weights[2] == pytest.approx(res.weights[10], rel=1e-9)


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
