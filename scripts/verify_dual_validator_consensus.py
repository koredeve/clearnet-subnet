"""Verify dual independent ClearNet validators converge on identical problem hashes, scores, and u16 weights."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clearnet.chain.subtensor import create_ephemeral_keypair, derive_epoch_seed, sign_message
from clearnet.engine.generator import canonical_epoch_prices, generate_batch
from clearnet.network.miner_server import create_miner_app
from clearnet.network.validator_node import MinerEndpoint, ValidatorEngine
from clearnet.scoring.canonical import problem_hash
from clearnet.scoring.mechanism import IncentiveMechanism
from clearnet.solvers.baseline import BaselineGreedySolver
from clearnet.solvers.cow_hybrid_solver import CowRingHybridSolver
from clearnet.solvers.split_solver import MultiPoolSplitSolver


async def verify_dual_validator_consensus() -> dict[str, Any]:
    """Run two independent validators against authenticated ASGI miners and assert exact agreement."""
    val1_kp = create_ephemeral_keypair()
    val2_kp = create_ephemeral_keypair()
    attacker_kp = create_ephemeral_keypair()

    allowlist = {val1_kp.ss58_address, val2_kp.ss58_address}

    miner_defs = [
        (1, "cow_ring_hybrid", CowRingHybridSolver(n_chunks=8)),
        (2, "multipool_split", MultiPoolSplitSolver(n_chunks=8)),
    ]

    endpoints_v1: list[MinerEndpoint] = []
    endpoints_v2: list[MinerEndpoint] = []
    miner_apps: list[Any] = []
    for uid, name, solver in miner_defs:
        mkp = create_ephemeral_keypair()
        app = create_miner_app(
            solver=solver,
            hotkey_signer=lambda msg, k=mkp: sign_message(k, msg),
            hotkey_ss58=mkp.ss58_address,
            allowed_validators=allowlist,
            require_validator_auth=True,
        )
        miner_apps.append(app)
        endpoints_v1.append(
            MinerEndpoint(
                uid=uid,
                hotkey=mkp.ss58_address,
                name=name,
                base_url=f"http://{name}.clearnet.local",
                coldkey=f"ck_{uid}",
                transport=httpx.ASGITransport(app=app),
            )
        )
        endpoints_v2.append(
            MinerEndpoint(
                uid=uid,
                hotkey=mkp.ss58_address,
                name=name,
                base_url=f"http://{name}.clearnet.local",
                coldkey=f"ck_{uid}",
                transport=httpx.ASGITransport(app=app),
            )
        )

    v1 = ValidatorEngine(
        miners=endpoints_v1,
        mechanism=IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve),
        verify_signatures=True,
        validator_hotkey=val1_kp.ss58_address,
        validator_signer=lambda msg, k=val1_kp: sign_message(k, msg),
    )
    v2 = ValidatorEngine(
        miners=endpoints_v2,
        mechanism=IncentiveMechanism(baseline_solver_fn=BaselineGreedySolver().solve),
        verify_signatures=True,
        validator_hotkey=val2_kp.ss58_address,
        validator_signer=lambda msg, k=val2_kp: sign_message(k, msg),
    )

    block_number = 8736005
    epoch_hash = "0x9b8c7d6e5f4a3b2c1d0e9f8a7b6c5d4e3f2a1b0c9d8e7f6a5b4c3d2e1f0a9b8c"
    round_id, seed, epoch_block = derive_epoch_seed(
        network="test",
        netuid=776,
        block_number=block_number,
        block_hash=epoch_hash,
        epoch_length_blocks=10,
    )

    problem_v1 = generate_batch(
        round_id=round_id,
        seed=seed,
        live_prices=canonical_epoch_prices(seed),
        block_ref=epoch_block,
    )
    problem_v2 = generate_batch(
        round_id=round_id,
        seed=seed,
        live_prices=canonical_epoch_prices(seed),
        block_ref=epoch_block,
    )
    ph1 = problem_hash(problem_v1)
    ph2 = problem_hash(problem_v2)
    if ph1 != ph2:
        raise AssertionError(f"canonical problem_hash divergence: {ph1} != {ph2}")

    tel1, tel2 = await asyncio.gather(
        v1.run_round(problem_v1, submit_weights=False),
        v2.run_round(problem_v2, submit_weights=False),
    )

    if abs(tel1.baseline_surplus_usdc - tel2.baseline_surplus_usdc) > 1e-9:
        raise AssertionError("baseline_surplus_usdc divergence between validators")

    scores1 = {d.uid: round(d.excess_surplus_usdc, 6) for d in tel1.scoring.details}
    scores2 = {d.uid: round(d.excess_surplus_usdc, 6) for d in tel2.scoring.details}
    if scores1 != scores2:
        raise AssertionError(f"per-miner excess surplus mismatch: {scores1} != {scores2}")

    u16_v1 = v1.mechanism.u16_weights()
    u16_v2 = v2.mechanism.u16_weights()
    if u16_v1 != u16_v2:
        raise AssertionError(f"u16 weight vector divergence: {u16_v1} != {u16_v2}")

    # Confirm non-allowlisted validator cannot access authenticated miners
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=miner_apps[0]),
        base_url="http://miner1",
    ) as client:
        unauth_resp = await client.post("/v1/commit", json=problem_v1.model_dump())
        if unauth_resp.status_code != 401:
            raise AssertionError(f"expected 401 unauthenticated, got {unauth_resp.status_code}")

        from clearnet.network.miner_server import build_validator_request_sign_bytes
        import time

        ts_s = int(time.time())
        att_sig = sign_message(
            attacker_kp,
            build_validator_request_sign_bytes("/v1/commit", round_id, ph1, ts_s),
        )
        forbidden_resp = await client.post(
            "/v1/commit",
            json=problem_v1.model_dump(),
            headers={
                "X-ClearNet-Validator": attacker_kp.ss58_address,
                "X-ClearNet-Timestamp": str(ts_s),
                "X-ClearNet-Signature": att_sig,
            },
        )
        if forbidden_resp.status_code != 403:
            raise AssertionError(f"expected 403 non-allowlisted hotkey, got {forbidden_resp.status_code}")

    return {
        "round_id": round_id,
        "problem_hash": ph1,
        "baseline_surplus_usdc": tel1.baseline_surplus_usdc,
        "excess_surplus_by_uid": scores1,
        "u16_weights_v1": {"uids": u16_v1[0], "weights": u16_v1[1]},
        "u16_weights_v2": {"uids": u16_v2[0], "weights": u16_v2[1]},
        "consensus_identical": True,
        "unauthenticated_status": 401,
        "non_allowlisted_validator_status": 403,
    }


def main() -> None:
    report = asyncio.run(verify_dual_validator_consensus())
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
