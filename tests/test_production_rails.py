"""Regression tests for EIP-712 signed intents, EVM settlement calldata, validator/gateway auth & dual-validator consensus."""

from __future__ import annotations

import asyncio
from copy import deepcopy
import json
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
    recover_address,
    settlement_approval_digest,
    sign_intent_eip712,
    sign_settlement_attestation,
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
        attester_private_key=_TEST_PKS[0],
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw") as client:
        r1 = await client.post("/v1/solve", json=prob.model_dump())
        assert r1.status_code == 200, r1.text
        body = r1.json()
        assert body["verification"]["valid"] is True
        assert body["settlement_bundle"] is not None
        assert body["settlement_bundle"]["filled_count"] == len(prob.intents)
        assert body["settlement_bundle"]["attester"] == recover_address(
            bytes.fromhex(body["settlement_bundle"]["settlement_digest"][2:]),
            bytes.fromhex(body["settlement_bundle"]["attestation_hex"][2:]),
        )
        assert body["settlement_bundle"]["calldata_hex"].startswith("0x")

        r_replay = await client.post("/v1/solve", json=prob.model_dump())
        assert r_replay.status_code == 409
        assert "nonce_already_consumed" in r_replay.json()["detail"]


@pytest.mark.asyncio
async def test_evm_settlement_calldata_encoding_and_gateway_endpoint(tmp_path: Path):
    """encode_settle_batch_calldata and POST /v1/settlement/encode produce valid ABI-decodable calldata."""
    prob = _make_signed_problem("encode_ok", seed=202, deadline=2_000_000_000)
    plan = CowRingHybridSolver(n_chunks=8).solve(prob)
    with pytest.raises(ValueError, match="attestation required"):
        encode_settle_batch_calldata(prob, plan)
    bundle = encode_settle_batch_calldata(prob, plan, attester_private_key=_TEST_PKS[0])

    assert bundle.verifying_contract == DEFAULT_VERIFIER_CONTRACT
    assert bundle.round_id_hash == "0x" + keccak(text=prob.round_id).hex()
    assert bundle.filled_count == len(plan.fills)
    assert bundle.amm_legs_count == len(plan.amm_legs)
    assert bundle.attester == "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"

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
            "bytes",
        ],
        raw_cd[4:],
    )
    assert len(decoded[1]) == len(plan.fills)
    assert len(decoded[2]) == len(plan.fills)
    assert len(decoded[3]) == len(plan.fills)
    assert len(decoded[4]) == len(plan.amm_legs)
    assert len(decoded[5]) == 65
    assert "0x" + decoded[5].hex() == bundle.attestation_hex
    digest = bytes.fromhex(bundle.settlement_digest[2:])
    assert recover_address(digest, decoded[5]) == bundle.attester
    # Digest recomputed from decoded batch components matches Python's bundle digest.
    recomputed = settlement_approval_digest(
        round_id_hash=decoded[0],
        filled_tuples=[tuple(row) for row in decoded[1]],
        fills_call=[(int(f[0]), int(f[1]), int(f[2])) for f in decoded[3]],
        amm_swaps=[
            (s[0], bytes(s[1]), s[2], s[3], int(s[4]), int(s[5])) for s in decoded[4]
        ],
        chain_id=prob.chain_id,
        verifying_contract=prob.verifying_contract,
    )
    assert recomputed == digest

    # Endpoint refuses to emit unattested calldata when no attester key is configured.
    unconfigured = create_gateway_app(
        telemetry_path=tmp_path / "rounds_no_key.jsonl",
        deployment_path=tmp_path / "deploy_no_key.json",
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=unconfigured), base_url="http://gw"
    ) as client:
        resp = await client.post(
            "/v1/settlement/encode",
            json={"problem": prob.model_dump(), "plan": plan.model_dump()},
        )
        assert resp.status_code == 503
        # Signed solve must fail closed rather than return a plan with no settlement path.
        solve_resp = await client.post("/v1/solve", json=prob.model_dump())
        assert solve_resp.status_code == 503

    app = create_gateway_app(
        telemetry_path=tmp_path / "rounds.jsonl",
        deployment_path=tmp_path / "deploy.json",
        attester_private_key=_TEST_PKS[0],
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw") as client:
        resp = await client.post(
            "/v1/settlement/encode",
            json={"problem": prob.model_dump(), "plan": plan.model_dump()},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["calldata_hex"] == bundle.calldata_hex
        assert resp.json()["settlement_digest"] == bundle.settlement_digest
        assert resp.json()["attestation_hex"] == bundle.attestation_hex


def test_python_settlement_attestation_matches_foundry_cross_language_vector():
    """Lock the Python digest/signature to the exact values asserted by the Foundry cross-language test."""
    settlement = "0x29ced945BB6A5acc52d2A29C7c7e8E5f84Cf299d"
    adapter = "0x2fB4bEC86aBEB9724c036c544313F58a535F1af4"
    py_signer = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
    weth = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"
    usdc = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"

    digest = settlement_approval_digest(
        round_id_hash=keccak(text="py_cross_lang"),
        filled_tuples=[(py_signer, weth, usdc, 10**18, 2_000 * 10**6, 42, 2_000_000_000, False)],
        fills_call=[(0, 10**18, 2_050 * 10**6)],
        amm_swaps=[(adapter, keccak(text="v2_weth_usdc"), weth, usdc, 10**18, 2_050 * 10**6)],
        chain_id=1,
        verifying_contract=settlement,
    )
    assert digest.hex() == "903eb55613632f5492b7288bfd36563af5e35bb04626d0aa281b0be96d7fc4ac"
    attester, sig = sign_settlement_attestation(digest, _TEST_PKS[0])
    assert attester == py_signer
    assert sig.hex() == (
        "fd1ee30de38b2c03268a6073987bbc780b337a917e8e8f273f8f63422caf0a0e"
        "2d8983be987f7694157aa3ceec838b59ece293f21f8c27d496f61cd88b90f7e600"
    )
    assert recover_address(digest, sig) == py_signer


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


@pytest.mark.asyncio
async def test_gateway_concurrent_signed_replay_reserved_and_persisted(tmp_path: Path):
    """Concurrent duplicate signed solves yield exactly one 200 + one 409; state persists across restart."""
    prob = _make_signed_problem("concurrent_replay", seed=303, deadline=2_000_000_000)
    telemetry = tmp_path / "rounds.jsonl"
    deploy = tmp_path / "deploy.json"
    app = create_gateway_app(
        telemetry_path=telemetry,
        deployment_path=deploy,
        attester_private_key=_TEST_PKS[0],
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw") as client:
        r1, r2 = await asyncio.gather(
            client.post("/v1/solve", json=prob.model_dump()),
            client.post("/v1/solve", json=prob.model_dump()),
        )
    assert sorted([r1.status_code, r2.status_code]) == [200, 409]
    ok = r1 if r1.status_code == 200 else r2
    assert ok.json()["settlement_bundle"] is not None
    assert (tmp_path / "nonce_replay_guard.json").exists()

    # A fresh gateway process sharing the same directory must reject the already-settled nonce.
    app2 = create_gateway_app(
        telemetry_path=telemetry,
        deployment_path=deploy,
        attester_private_key=_TEST_PKS[0],
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app2), base_url="http://gw") as client:
        r3 = await client.post("/v1/solve", json=prob.model_dump())
    assert r3.status_code == 409
    assert "nonce_already_consumed" in r3.json()["detail"]


def test_corrupt_nonce_replay_journal_fails_closed(tmp_path: Path):
    """A corrupted persisted replay journal must raise on load instead of silently allowing replays."""
    bad = tmp_path / "nonce_replay_guard.json"
    bad.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid nonce replay state file"):
        NonceReplayGuard(state_path=bad)


@pytest.mark.asyncio
async def test_gateway_default_and_override_adapter_addresses_in_bundles(tmp_path: Path):
    """Configured adapter addresses are used for /v1/solve bundles and can be overridden per /settlement/encode request."""
    adapters = {
        "v2": "0x1111111111111111111111111111111111111111",
        "v3": "0x2222222222222222222222222222222222222222",
        "curve": "0x3333333333333333333333333333333333333333",
    }
    prob = _make_signed_problem("adapter_wiring", seed=404, deadline=2_000_000_000)
    plan = CowRingHybridSolver(n_chunks=12).solve(prob)
    app = create_gateway_app(
        telemetry_path=tmp_path / "rounds.jsonl",
        deployment_path=tmp_path / "deploy.json",
        attester_private_key=_TEST_PKS[0],
        default_adapter_addresses=adapters,
    )
    tuple_types = [
        "bytes32",
        "(address,address,address,uint256,uint256,uint256,uint256,bool)[]",
        "bytes[]",
        "(uint256,uint256,uint256)[]",
        "(address,bytes32,address,address,uint256,uint256)[]",
        "bytes",
    ]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw") as client:
        r = await client.post("/v1/solve", json=prob.model_dump())
        assert r.status_code == 200, r.text
        bundle = r.json()["settlement_bundle"]
        assert bundle is not None
        decoded = abi_decode(tuple_types, bytes.fromhex(bundle["calldata_hex"][2:])[4:])
        swaps = decoded[4]
        assert len(swaps) == len(plan.amm_legs)
        assert plan.amm_legs, "expected AMM legs in test plan"
        for leg, swap in zip(plan.amm_legs, swaps):
            assert swap[0].lower() == adapters[leg.pool_type].lower()

        override_v2 = "0x4444444444444444444444444444444444444444"
        r2 = await client.post(
            "/v1/settlement/encode",
            json={
                "problem": prob.model_dump(),
                "plan": plan.model_dump(),
                "adapter_addresses": {"v2": override_v2},
            },
        )
        assert r2.status_code == 200, r2.text
        decoded2 = abi_decode(tuple_types, bytes.fromhex(r2.json()["calldata_hex"][2:])[4:])
        for leg, swap in zip(plan.amm_legs, decoded2[4]):
            expected = override_v2 if leg.pool_type == "v2" else adapters[leg.pool_type]
            assert swap[0].lower() == expected.lower()

        bad = await client.post(
            "/v1/settlement/encode",
            json={
                "problem": prob.model_dump(),
                "plan": plan.model_dump(),
                "adapter_addresses": {"v2": "not-an-address"},
            },
        )
        assert bad.status_code == 422


def test_gateway_rejects_invalid_adapter_addresses_env(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("CLEARNET_SETTLEMENT_ADAPTERS_JSON", "{bad")
    with pytest.raises(ValueError, match="invalid CLEARNET_SETTLEMENT_ADAPTERS_JSON"):
        create_gateway_app(telemetry_path=tmp_path / "rounds.jsonl")

    monkeypatch.setenv(
        "CLEARNET_SETTLEMENT_ADAPTERS_JSON", json.dumps({"v2": "not-an-address"})
    )
    with pytest.raises(ValueError, match="invalid adapter address"):
        create_gateway_app(telemetry_path=tmp_path / "rounds.jsonl")
