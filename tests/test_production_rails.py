"""Regression tests for EIP-712 signed intents, EVM settlement calldata, validator/gateway auth & dual-validator consensus."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eth_abi import decode as abi_decode
from eth_utils import keccak
import httpx
import pytest

from clearnet.chain.subtensor import create_ephemeral_keypair, sign_message
from clearnet.engine.generator import canonical_epoch_prices, generate_batch
from clearnet.engine.types import ExecutionPlan
from clearnet.engine.verifier import verify_plan
from clearnet.network.gateway import create_gateway_app
from clearnet.network.miner_server import (
    build_validator_request_sign_bytes,
    create_miner_app,
)
from clearnet.scoring.canonical import problem_hash
from clearnet.settlement import (
    DEFAULT_VERIFIER_CONTRACT,
    NonceReplayGuard,
    encode_settle_batch_calldata,
    sign_intent_eip712,
)
from clearnet.solvers.cow_hybrid_solver import CowRingHybridSolver
from clearnet.solvers.split_solver import MultiPoolSplitSolver
from scripts.verify_dual_validator_consensus import verify_dual_validator_consensus


_TEST_PKS = [
    "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80",
    "0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d",
    "0x5de4111afa1a4b94908f83103eb1f1706367c2e68ca870fc3fb9a804cdab365a",
    "0x7c852118294e51e653712a81e05800f419141751be58f605c371e15141b007a6",
]


def _make_signed_problem(round_id: str = "eip712_round", seed: int = 101, deadline: int = 2_000_000_000):
    prob = generate_batch(round_id, seed=seed, live_prices=canonical_epoch_prices(seed))
    signed_intents = []
    for i, it in enumerate(prob.intents):
        pk = _TEST_PKS[i % len(_TEST_PKS)]
        signed_intents.append(
            sign_intent_eip712(
                it,
                private_key=pk,
                chain_id=prob.chain_id,
                verifying_contract=prob.verifying_contract,
                nonce=i + 1,
                deadline=deadline,
            )
        )
    return prob.model_copy(
        update={
            "intents": signed_intents,
            "require_intent_signatures": True,
            "timestamp": 1_700_000_000,
        }
    )


@pytest.mark.asyncio
async def test_eip712_signed_intent_valid_expired_forged_and_replay(tmp_path: Path):
    """Valid EIP-712 batch settles and encodes calldata; expired, forged, duplicate, and replayed nonces fail."""
    prob = _make_signed_problem("signed_ok", seed=101, deadline=1_800_000_000)
    plan = CowRingHybridSolver(n_chunks=8).solve(prob)

    ver_ok = verify_plan(prob, plan)
    assert ver_ok.valid, ver_ok.reason

    # Expired deadline rejected
    expired_prob = prob.model_copy(update={"timestamp": 1_800_000_001})
    ver_exp = verify_plan(expired_prob, plan)
    assert not ver_exp.valid
    assert "expired_deadline" in ver_exp.reason

    # Forged / tampered signature rejected
    forged_intents = list(prob.intents)
    forged_intents[0] = forged_intents[0].model_copy(
        update={"signer": "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"}
    )
    forged_prob = prob.model_copy(update={"intents": forged_intents})
    ver_forged = verify_plan(forged_prob, plan)
    assert not ver_forged.valid
    assert "signer_mismatch" in ver_forged.reason

    # Duplicate (signer, nonce) within the same BatchProblem rejected by schema validation
    from pydantic import ValidationError

    dup_intents = list(prob.intents)
    dup_intents[1] = sign_intent_eip712(
        dup_intents[1],
        private_key=_TEST_PKS[0],
        nonce=dup_intents[0].nonce,
        deadline=1_800_000_000,
    )
    with pytest.raises(ValidationError, match="duplicate signer nonce"):
        prob.model_copy(update={"intents": dup_intents})
        from clearnet.engine.types import BatchProblem

        BatchProblem.model_validate(prob.model_copy(update={"intents": dup_intents}).model_dump())

    # Gateway /v1/solve returns 200 + settlement_bundle first time, then 409 on replay
    guard = NonceReplayGuard(state_path=tmp_path / "nonces.json")
    app = create_gateway_app(
        telemetry_path=tmp_path / "rounds.jsonl",
        deployment_path=tmp_path / "deploy.json",
        nonce_guard=guard,
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw") as client:
        r1 = await client.post("/v1/solve", json=prob.model_dump())
        assert r1.status_code == 200, r1.text
        body = r1.json()
        assert body["verification"]["valid"] is True
        assert body["settlement_bundle"] is not None
        assert body["settlement_bundle"]["filled_count"] == len(prob.intents)
        assert body["settlement_bundle"]["calldata_hex"].startswith("0x")

        r_replay = await client.post("/v1/solve", json=prob.model_dump())
        assert r_replay.status_code == 409
        assert "nonce_already_consumed" in r_replay.json()["detail"]


@pytest.mark.asyncio
async def test_evm_settlement_calldata_encoding_and_gateway_endpoint(tmp_path: Path):
    """encode_settle_batch_calldata and POST /v1/settlement/encode produce valid ABI-decodable calldata."""
    prob = _make_signed_problem("encode_ok", seed=202, deadline=2_000_000_000)
    plan = CowRingHybridSolver(n_chunks=8).solve(prob)
    bundle = encode_settle_batch_calldata(prob, plan)

    assert bundle.verifying_contract == DEFAULT_VERIFIER_CONTRACT
    assert bundle.round_id_hash == "0x" + keccak(text=prob.round_id).hex()
    assert bundle.filled_count == len(plan.fills)
    assert bundle.amm_legs_count == len(plan.amm_legs)

    raw_cd = bytes.fromhex(bundle.calldata_hex[2:])
    expected_sel = keccak(text=bundle.function_signature)[:4]
    assert raw_cd[:4] == expected_sel

    decoded = abi_decode(
        [
            "bytes32",
            "(address,address,address,uint256,uint256,uint256,uint256,bool)[]",
            "bytes[]",
            "(uint256,uint256,uint256)[]",
            "(address,bytes32,address,address,uint256,uint256)[]",
        ],
        raw_cd[4:],
    )
    assert len(decoded[1]) == len(plan.fills)
    assert len(decoded[2]) == len(plan.fills)
    assert len(decoded[3]) == len(plan.fills)
    assert len(decoded[4]) == len(plan.amm_legs)

    app = create_gateway_app(
        telemetry_path=tmp_path / "rounds.jsonl",
        deployment_path=tmp_path / "deploy.json",
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw") as client:
        resp = await client.post(
            "/v1/settlement/encode",
            json={"problem": prob.model_dump(), "plan": plan.model_dump()},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["calldata_hex"] == bundle.calldata_hex


@pytest.mark.asyncio
async def test_validator_auth_and_protected_cache_blocks_distributed_flood():
    """Validator sr25519 auth blocks spoofers and isolates authenticated cache from public flood DoS."""
    val_kp = create_ephemeral_keypair()
    rogue_kp = create_ephemeral_keypair()
    miner_kp = create_ephemeral_keypair()

    # 1. Strict mode: unauthenticated -> 401, non-allowlisted -> 403, allowlisted validator -> 200
    strict_app = create_miner_app(
        solver=MultiPoolSplitSolver(n_chunks=8),
        hotkey_signer=lambda msg: sign_message(miner_kp, msg),
        hotkey_ss58=miner_kp.ss58_address,
        allowed_validators={val_kp.ss58_address},
        require_validator_auth=True,
    )
    prob = generate_batch("strict_auth", seed=101)
    ph = problem_hash(prob)
    ts = int(time.time())

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=strict_app), base_url="http://miner") as c:
        assert (await c.post("/v1/commit", json=prob.model_dump())).status_code == 401

        rogue_sig = sign_message(rogue_kp, build_validator_request_sign_bytes("/v1/commit", prob.round_id, ph, ts))
        r_rogue = await c.post(
            "/v1/commit",
            json=prob.model_dump(),
            headers={
                "X-ClearNet-Validator": rogue_kp.ss58_address,
                "X-ClearNet-Timestamp": str(ts),
                "X-ClearNet-Signature": rogue_sig,
            },
        )
        assert r_rogue.status_code == 403

        val_sig = sign_message(val_kp, build_validator_request_sign_bytes("/v1/commit", prob.round_id, ph, ts))
        r_ok = await c.post(
            "/v1/commit",
            json=prob.model_dump(),
            headers={
                "X-ClearNet-Validator": val_kp.ss58_address,
                "X-ClearNet-Timestamp": str(ts),
                "X-ClearNet-Signature": val_sig,
            },
        )
        assert r_ok.status_code == 200

    # 2. Hybrid mode: unauthenticated flood fills public_round_cache to 429,
    #    yet authenticated validator still succeeds with 200 on commit & reveal!
    hybrid_app = create_miner_app(
        solver=CowRingHybridSolver(n_chunks=8),
        hotkey_signer=lambda msg: sign_message(miner_kp, msg),
        hotkey_ss58=miner_kp.ss58_address,
        max_cache_entries=3,
        min_evict_ttl_s=60.0,
        max_commits_per_minute=200,
        allowed_validators={val_kp.ss58_address},
        require_validator_auth=False,
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=hybrid_app), base_url="http://miner") as c:
        for i in range(3):
            spam_p = generate_batch(f"spam_{i}", seed=300 + i)
            assert (await c.post("/v1/commit", json=spam_p.model_dump())).status_code == 200

        spam_overflow = generate_batch("spam_overflow", seed=399)
        assert (await c.post("/v1/commit", json=spam_overflow.model_dump())).status_code == 429

        ts2 = int(time.time())
        c_sig = sign_message(val_kp, build_validator_request_sign_bytes("/v1/commit", prob.round_id, ph, ts2))
        rc = await c.post(
            "/v1/commit",
            json=prob.model_dump(),
            headers={
                "X-ClearNet-Validator": val_kp.ss58_address,
                "X-ClearNet-Timestamp": str(ts2),
                "X-ClearNet-Signature": c_sig,
            },
        )
        assert rc.status_code == 200

        r_sig = sign_message(val_kp, build_validator_request_sign_bytes("/v1/reveal", prob.round_id, ph, ts2))
        rr = await c.post(
            "/v1/reveal",
            json={"round_id": prob.round_id, "problem_hash": ph},
            headers={
                "X-ClearNet-Validator": val_kp.ss58_address,
                "X-ClearNet-Timestamp": str(ts2),
                "X-ClearNet-Signature": r_sig,
            },
        )
        assert rr.status_code == 200
        ExecutionPlan.model_validate(rr.json()["plan"])


@pytest.mark.asyncio
async def test_gateway_api_key_auth_protects_mutating_endpoints(tmp_path: Path):
    """When api_key is configured, mutating Gateway endpoints require exact X-API-Key while /health stays open."""
    app = create_gateway_app(
        telemetry_path=tmp_path / "rounds.jsonl",
        deployment_path=tmp_path / "deploy.json",
        api_key="clearnet-secret-key",
    )
    prob = generate_batch("gw_auth", seed=101)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw") as c:
        assert (await c.get("/health")).status_code == 200
        assert (await c.post("/v1/solve", json=prob.model_dump())).status_code == 401
        assert (await c.post("/v1/solve", json=prob.model_dump(), headers={"X-API-Key": "wrong"})).status_code == 401
        assert (await c.post("/v1/demo-round")).status_code == 401

        ok_solve = await c.post(
            "/v1/solve",
            json=prob.model_dump(),
            headers={"X-API-Key": "clearnet-secret-key"},
        )
        assert ok_solve.status_code == 200

        ok_demo = await c.post(
            "/v1/demo-round",
            headers={"X-API-Key": "clearnet-secret-key"},
        )
        assert ok_demo.status_code == 200


@pytest.mark.asyncio
async def test_dual_independent_validators_reach_identical_u16_weights():
    """Two independent validators with distinct hotkeys converge bit-for-bit on problem_hash, scores & u16 weights."""
    report = await verify_dual_validator_consensus()
    assert report["consensus_identical"] is True
    assert report["u16_weights_v1"] == report["u16_weights_v2"]
    assert report["unauthenticated_status"] == 401
    assert report["non_allowlisted_validator_status"] == 403
