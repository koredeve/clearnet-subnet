"""Regression tests for the post-submission gateway/validator/scoring security audit."""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat

from pydantic import ValidationError

import httpx
import pytest

from clearnet.chain.subtensor import ChainClient, ChainNeuron, create_ephemeral_keypair, sign_message
from clearnet.engine.generator import canonical_epoch_prices, generate_batch
from clearnet.network.gateway import _initial_round_counter, create_gateway_app
from clearnet.network.miner_server import create_miner_app
from clearnet.network.validator_node import MinerEndpoint, ValidatorEngine
from clearnet.scoring.canonical import canonicalize_plan, compute_commitment
from clearnet.scoring.mechanism import IncentiveMechanism, MinerSubmission
from clearnet.settlement import NonceReplayGuard, encode_settle_batch_calldata
from clearnet.settlement.eip712 import sign_intent_eip712
from clearnet.solvers.baseline import BaselineGreedySolver
from clearnet.solvers.cow_hybrid_solver import CowRingHybridSolver
from scripts.run_validator import (
    discover_miners_from_metagraph,
    hydrate_explicit_miners_or_fail,
    parse_miners,
)

_TEST_PK = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
_SECOND_PK = "0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d"


def _sub(uid: int, hk: str, prob, plan, *, coldkey: str | None = None, salt: str | None = None, lat: float = 100.0):
    s = salt or f"s_{uid}"
    return MinerSubmission(
        uid=uid,
        hotkey=hk,
        coldkey=f"ck_{uid}" if coldkey is None else coldkey,
        commit_hash=compute_commitment(canonicalize_plan(plan), s, hk, prob.round_id),
        commit_latency_ms=lat,
        reveal_plan=plan,
        reveal_salt=s,
        reveal_latency_ms=100.0,
        signature_valid=True,
    )


def test_scoring_empty_coldkey_fails_closed():
    prob = generate_batch("empty_ck", seed=101)
    plan = CowRingHybridSolver(n_chunks=8).solve(prob)
    mech = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    res = mech.score_round(prob, [_sub(1, "hk_no_ck", prob, plan, coldkey="")])
    assert res.details[0].valid is False
    assert res.details[0].slashed is True
    assert res.details[0].reason == "missing_coldkey"
    assert res.weights[1] == 0.0


def test_scoring_duplicate_uid_cannot_double_update_ema():
    prob = generate_batch("dup_uid", seed=101)
    cow = CowRingHybridSolver(n_chunks=8).solve(prob)
    split = CowRingHybridSolver(n_chunks=4).solve(prob)
    single_sub = _sub(1, "hk_single", prob, cow, salt="s_a")
    dup_sub = _sub(1, "hk_dup", prob, split, salt="s_b")

    mech_single = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    res_single = mech_single.score_round(prob, [single_sub])

    mech_dup = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    res_dup = mech_dup.score_round(prob, [single_sub, dup_sub])
    assert len(res_dup.details) == 2
    assert any(d.reason == "duplicate_uid_or_hotkey" and d.slashed for d in res_dup.details)
    assert mech_dup.ema_scores[1] == pytest.approx(mech_single.ema_scores[1], rel=1e-12)
    assert res_dup.weights[1] == pytest.approx(res_single.weights[1], rel=1e-12)


def test_ema_state_corrupt_fails_closed_and_save_is_atomic(tmp_path: Path):
    state = tmp_path / "ema_state.json"
    state.write_text("{broken", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid EMA state file"):
        IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve, state_path=state)

    good = tmp_path / "good_state.json"
    mech = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve, state_path=good)
    mech.ema_scores = {7: 0.5}
    mech.last_hotkey_by_uid = {7: "hk7"}
    mech.save_state()
    assert good.exists()
    assert not good.with_suffix(good.suffix + ".tmp").exists()
    mech2 = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve, state_path=good)
    assert mech2.ema_scores == {7: 0.5}
    assert mech2.last_hotkey_by_uid == {7: "hk7"}


def test_below_baseline_camper_decays_like_absent_uid():
    prob = generate_batch("baseline_camp", seed=101)
    baseline = BaselineGreedySolver().solve(prob)
    mech = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve, slash_penalty=0.35)
    mech.ema_scores = {1: 1.0, 2: 1.0}
    res = mech.score_round(prob, [_sub(1, "hk_camper", prob, baseline)])
    by_uid = {d.uid: d for d in res.details}
    assert by_uid[1].valid and not by_uid[1].slashed
    assert by_uid[1].reason == "below_or_equal_baseline"
    # UID 1 camps on the zero-excess baseline; UID 2 is absent. Both must decay at 0.65.
    assert mech.ema_scores[1] == pytest.approx(0.65, rel=1e-12)
    assert mech.ema_scores[2] == pytest.approx(0.65, rel=1e-12)


@pytest.mark.asyncio
async def test_malformed_miner_commit_does_not_abort_validator_round():
    prob = generate_batch("malformed_commit", seed=101)
    bad_tp = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={"problem_hash": "wrong", "hotkey": "bad", "commitment": [], "signature": {}},
        )
    )
    bad_endpoint = MinerEndpoint(
        uid=1,
        hotkey="hk_bad",
        name="bad",
        base_url="http://bad.local",
        coldkey="ck_bad",
        transport=bad_tp,
    )
    kp = create_ephemeral_keypair()
    honest_app = create_miner_app(
        solver=CowRingHybridSolver(n_chunks=8),
        hotkey_signer=lambda msg, k=kp: sign_message(k, msg),
        hotkey_ss58=kp.ss58_address,
    )
    good_endpoint = MinerEndpoint(
        uid=2,
        hotkey=kp.ss58_address,
        name="honest",
        base_url="http://honest.local",
        coldkey="ck_honest",
        transport=httpx.ASGITransport(app=honest_app),
    )
    validator = ValidatorEngine(
        miners=[bad_endpoint, good_endpoint],
        mechanism=IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve),
        verify_signatures=True,
    )
    tele = await validator.run_round(prob)
    by_uid = {d.uid: d for d in tele.scoring.details}
    assert not by_uid[1].valid and by_uid[1].slashed
    assert by_uid[2].valid and by_uid[2].raw_score > 0.0
    assert tele.scoring.weights[2] == pytest.approx(1.0, rel=1e-9)


@pytest.mark.asyncio
async def test_oversized_or_huge_json_miner_response_is_bounded():
    prob = generate_batch("huge_resp", seed=101)
    big_tp = httpx.MockTransport(lambda request: httpx.Response(200, content=b"x" * 5000))
    big_endpoint = MinerEndpoint(
        uid=1,
        hotkey="hk_big",
        name="big",
        base_url="http://big.local",
        coldkey="ck_big",
        transport=big_tp,
    )
    validator = ValidatorEngine(
        miners=[big_endpoint],
        mechanism=IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve),
        verify_signatures=False,
        max_response_bytes=512,
    )
    _, c_data, _, sig_ok = await validator._commit_one(big_endpoint, prob, "p_hash")
    assert c_data is None and not sig_ok
    tele = await validator.run_round(prob)
    assert tele.scoring.details[0].slashed


@pytest.mark.asyncio
async def test_http_services_reject_oversized_bodies(tmp_path: Path):
    kp = create_ephemeral_keypair()
    miner_app = create_miner_app(
        solver=BaselineGreedySolver(),
        hotkey_signer=lambda msg: sign_message(kp, msg),
        hotkey_ss58=kp.ss58_address,
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=miner_app), base_url="http://miner") as c:
        r = await c.post("/v1/commit", content=b"x" * 1_100_000, headers={"content-type": "application/json"})
        assert r.status_code == 413

    gw_app = create_gateway_app(telemetry_path=tmp_path / "rounds.jsonl")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=gw_app), base_url="http://gw") as c:
        r = await c.post("/v1/solve", content=b"x" * 2_100_000, headers={"content-type": "application/json"})
        assert r.status_code == 413


def _signed_problem(round_id: str, deadline: int):
    prob = generate_batch(round_id, seed=101, live_prices=canonical_epoch_prices(101))
    signed = []
    for i, it in enumerate(prob.intents):
        signed.append(
            sign_intent_eip712(
                it,
                private_key=_TEST_PK if i % 2 == 0 else _SECOND_PK,
                chain_id=prob.chain_id,
                verifying_contract=prob.verifying_contract,
                nonce=i + 1,
                deadline=deadline,
            )
        )
    return prob.model_copy(
        update={"intents": signed, "require_intent_signatures": True, "timestamp": 1_700_000_000}
    )


@pytest.mark.asyncio
async def test_settlement_encode_consumes_nonce_and_uses_wall_clock_deadline(tmp_path: Path):
    prob = _signed_problem("encode_replay", deadline=2_000_000_000)
    plan = CowRingHybridSolver(n_chunks=8).solve(prob)
    app = create_gateway_app(
        telemetry_path=tmp_path / "rounds.jsonl",
        deployment_path=tmp_path / "deploy.json",
        attester_private_key=_TEST_PK,
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw") as c:
        r1 = await c.post("/v1/settlement/encode", json={"problem": prob.model_dump(), "plan": plan.model_dump()})
        assert r1.status_code == 200, r1.text
        r2 = await c.post("/v1/settlement/encode", json={"problem": prob.model_dump(), "plan": plan.model_dump()})
        assert r2.status_code == 409
        assert "nonce_already_consumed" in r2.json()["detail"]

    expired = _signed_problem("encode_expired", deadline=1_000_000_000)
    expired_plan = CowRingHybridSolver(n_chunks=8).solve(expired)
    # Caller-supplied problem.timestamp cannot revive expired intents: gateway checks current wall clock.
    expired_plan = expired_plan.model_copy(update={"round_id": expired.round_id})
    with pytest.raises(ValueError, match="expired intent deadline"):
        encode_settle_batch_calldata(
            expired, expired_plan, attester_private_key=_TEST_PK, now_ts=1_900_000_000
        )
    app2 = create_gateway_app(
        telemetry_path=tmp_path / "rounds2.jsonl",
        deployment_path=tmp_path / "deploy2.json",
        attester_private_key=_TEST_PK,
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app2), base_url="http://gw") as c:
        r_exp = await c.post(
            "/v1/settlement/encode",
            json={"problem": expired.model_dump(), "plan": expired_plan.model_dump()},
        )
        assert r_exp.status_code == 422


def test_unsigned_intent_cannot_consume_victim_nonce_in_replay_guard():
    prob = generate_batch("unsigned_nonce", seed=101)
    unsigned = prob.model_copy(
        update={
            "intents": [
                it.model_copy(update={"signer": "0x0000000000000000000000000000000000000001", "nonce": 7})
                for it in prob.intents
                if it.intent_id == prob.intents[0].intent_id
            ]
        }
    )
    guard = NonceReplayGuard()
    ok, _ = guard.reserve_batch(unsigned)
    assert ok
    guard.commit_reserved(unsigned, {unsigned.intents[0].intent_id})
    signed = prob.model_copy(
        update={
            "intents": [
                it.model_copy(
                    update={"signer": "0x0000000000000000000000000000000000000001", "nonce": 7, "signature": "0x" + "11" * 65}
                )
                for it in prob.intents
                if it.intent_id == prob.intents[0].intent_id
            ]
        }
    )
    ok2, reason = guard.check_batch(signed)
    assert ok2, reason


def test_nat_loopback_only_maps_explicitly_allowed_ports_and_missing_coldkey_skipped():
    class MockChain(ChainClient):
        def __init__(self):
            super().__init__(network="test", netuid=776, dry_run=True)

        @property
        def wallet(self):
            raise RuntimeError("no wallet")

        def get_metagraph_neurons(self):
            return [
                ChainNeuron(uid=1, hotkey="hk1", coldkey="ck1", axon_ip="34.133.225.204", axon_port=8091),
                ChainNeuron(uid=2, hotkey="hk2", coldkey="ck2", axon_ip="34.133.225.204", axon_port=22),
                ChainNeuron(uid=3, hotkey="hk3", coldkey="", axon_ip="8.8.8.8", axon_port=8093),
            ]

    eps = discover_miners_from_metagraph(
        MockChain(), nat_loopback_ip="34.133.225.204", nat_loopback_ports={8091}
    )
    assert [e.uid for e in eps] == [1]
    assert eps[0].base_url == "http://127.0.0.1:8091"
    assert eps[0].coldkey == "ck1"


def test_explicit_miners_hydration_fails_closed():
    class BrokenChain(ChainClient):
        def __init__(self, neurons=None, fail=False):
            super().__init__(network="test", netuid=776, dry_run=True)
            self._neurons = neurons or []
            self._fail = fail

        def get_metagraph_neurons(self):
            if self._fail:
                raise ConnectionError("rpc down")
            return self._neurons

    miners = parse_miners("1:hk1:miner_a:http://8.8.8.8:8091")
    with pytest.raises(RuntimeError, match="failed to hydrate explicit miner coldkeys"):
        hydrate_explicit_miners_or_fail(BrokenChain(fail=True), miners, max_attempts=1, backoff_s=0)
    with pytest.raises(RuntimeError, match="failed to hydrate explicit miner coldkeys"):
        hydrate_explicit_miners_or_fail(BrokenChain(neurons=[]), miners, max_attempts=1, backoff_s=0)


def test_parse_miners_rejects_non_http_or_credentialed_urls():
    eps = parse_miners("1:hk1:miner_a:http://8.8.8.8:8091")
    assert eps[0].base_url == "http://8.8.8.8:8091"
    for bad in (
        "1:hk:name:file:///etc/passwd",
        "1:hk:name:ftp://8.8.8.8:21",
        "1:hk:name:http://user:pass@8.8.8.8:8091",
        "1:hk:name:http://8.8.8.8:8091?x=1",
        "1:hk:name:not-a-url",
    ):
        with pytest.raises(ValueError, match="Invalid miner URL"):
            parse_miners(bad)


def test_nonce_guard_shared_journal_is_multi_worker_safe(tmp_path: Path):
    prob = _signed_problem("shared_guard", deadline=2_000_000_000)
    path = tmp_path / "nonces.json"
    worker_a = NonceReplayGuard(state_path=path)
    worker_b = NonceReplayGuard(state_path=path)

    ok_a, _ = worker_a.reserve_batch(prob)
    assert ok_a
    ok_b, reason_b = worker_b.reserve_batch(prob)
    assert not ok_b
    assert "nonce_in_flight" in reason_b

    worker_a.commit_reserved(prob, {f.intent_id for f in prob.intents})
    ok_check, reason_check = worker_b.check_batch(prob)
    assert not ok_check
    assert "nonce_already_consumed" in reason_check
    ok_b2, reason_b2 = worker_b.reserve_batch(prob)
    assert not ok_b2
    assert "nonce_already_consumed" in reason_b2

    # A failed/non-settling request releases its lease for other workers.
    prob2 = _signed_problem("shared_guard_release", deadline=2_000_000_000)
    path2 = tmp_path / "nonces_release.json"
    worker_c = NonceReplayGuard(state_path=path2)
    worker_d = NonceReplayGuard(state_path=path2)
    assert worker_c.reserve_batch(prob2)[0]
    assert not worker_d.reserve_batch(prob2)[0]
    worker_c.release_reserved(prob2)
    assert worker_d.reserve_batch(prob2)[0]
    worker_d.release_reserved(prob2)


def test_nonce_guard_corrupt_or_malformed_journal_fails_closed(tmp_path: Path):
    bad_shape = tmp_path / "bad_shape.json"
    bad_shape.write_text(json.dumps({"used_nonces": "not-a-list"}), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid nonce replay state file"):
        NonceReplayGuard(state_path=bad_shape)

    bad_inflight = tmp_path / "bad_inflight.json"
    bad_inflight.write_text(
        json.dumps({"used_nonces": [], "inflight_nonces": {"k": "not-a-timestamp"}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="invalid nonce replay state file"):
        NonceReplayGuard(state_path=bad_inflight)


def test_initial_round_counter_resumes_past_old_500_row_cap(tmp_path: Path):
    path = tmp_path / "rounds.jsonl"
    with path.open("w", encoding="utf-8") as fh:
        for i in range(1, 506):
            fh.write(json.dumps({"round_id": f"round_{i:03d}"}) + "\n")
    assert _initial_round_counter(path) == 505


def test_u16_weights_largest_remainder_stays_within_budget_for_many_uids():
    mech = IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve)
    mech.ema_scores = {uid: 1.0 for uid in range(1000)}
    uids, weights = mech.u16_weights()
    assert len(uids) == 1000
    assert sum(weights) <= 65535
    assert sum(weights) == 65535
    assert all(w >= 1 for w in weights)
    assert min(weights) == 65 and max(weights) == 66

    mech.ema_scores = {}
    assert mech.u16_weights() == ([], [])


def test_problem_and_plan_input_size_limits():
    base = generate_batch("limits", seed=101)
    fill = {"intent_id": "i", "amount_in_filled": 1, "amount_out_received": 1}
    with pytest.raises(ValidationError):
        from clearnet.engine.types import ExecutionPlan

        ExecutionPlan(round_id="r", fills=[fill] * 513)

    from clearnet.engine.types import SwapIntent

    too_many = [
        SwapIntent(
            intent_id=f"i{i}",
            user_id="u",
            token_in=base.intents[0].token_in,
            token_out=base.intents[0].token_out,
            amount_in=1,
            min_amount_out=0,
        )
        for i in range(257)
    ]
    from clearnet.engine.types import BatchProblem

    with pytest.raises(ValidationError):
        BatchProblem.model_validate(
            {**base.model_dump(), "intents": [intent.model_dump() for intent in too_many]}
        )


def test_deploy_script_keystore_never_exposes_raw_key_to_subprocess_argv():
    from scripts.deploy_settlement import _ephemeral_signer_args, _forge_create, _cast_send
    from eth_account import Account

    captured: list[list[str]] = []

    def fake_run(cmd, *, cwd=None):
        captured.append(list(cmd))
        joined = " ".join(cmd)
        if "create" in cmd[:2]:
            return "Deployed to: 0x1111111111111111111111111111111111111111\nTransaction hash: 0x" + "ab" * 32 + "\n"
        return '{"transactionHash":"0x' + "cd" * 32 + '"}'

    import scripts.deploy_settlement as ds

    original_run = ds._run
    original_tool = ds._tool
    try:
        ds._run = fake_run  # type: ignore[assignment]
        ds._tool = lambda name: name  # type: ignore[assignment]
        with _ephemeral_signer_args(_TEST_PK) as signer_args:
            assert "--keystore" in signer_args and "--private-key" not in signer_args
            ks_path = Path(signer_args[signer_args.index("--keystore") + 1])
            pw_path = Path(signer_args[signer_args.index("--password-file") + 1])
            assert stat.S_IMODE(os.stat(ks_path).st_mode) == 0o600
            assert stat.S_IMODE(os.stat(pw_path).st_mode) == 0o600
            keystore = json.loads(ks_path.read_text(encoding="utf-8"))
            password = pw_path.read_text(encoding="utf-8")
            assert Account.decrypt(keystore, password).hex() in _TEST_PK.lower()
            _forge_create("src/X.sol:X", [], rpc_url="http://127.0.0.1:8545", signer_args=signer_args)
            _cast_send("0x1111111111111111111111111111111111111111", "f()", [], rpc_url="http://127.0.0.1:8545", signer_args=signer_args)
        assert not ks_path.exists() and not pw_path.exists()
    finally:
        ds._run = original_run  # type: ignore[assignment]
        ds._tool = original_tool  # type: ignore[assignment]

    assert len(captured) == 2
    raw_key = _TEST_PK.lower().removeprefix("0x")
    for cmd in captured:
        lowered = [part.lower() for part in cmd]
        assert all(raw_key not in part for part in lowered)
        assert "--private-key" not in cmd
        assert "--keystore" in cmd and "--password-file" in cmd
