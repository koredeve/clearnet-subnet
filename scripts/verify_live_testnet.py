"""Verify ClearNet Testnet proof artifacts against epoch reconstruction and on-chain state.

This script is read-only: it never creates synthetic miner submissions, never signs or
submits extrinsics, and never rewrites proof artifacts. It checks that the recorded
live HTTP round is reproducible from its public seed and canonical epoch prices, then
(unless --offline) queries Subtensor to report whether the recorded SetWeights commit
is still pending, has been revealed/applied, or is stale.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clearnet.engine.generator import canonical_epoch_prices, generate_batch
from clearnet.engine.verifier import verify_plan
from clearnet.solvers.baseline import BaselineGreedySolver

HTTP_PROOF_PATH = ROOT / "data" / "testnet_live_http_proof.json"
COMBINED_PROOF_PATH = ROOT / "data" / "testnet_live_proof.json"


def _flatten_weights(raw: Any) -> dict[int, float]:
    """Normalize Subtensor weights response `{netuid: {uid: weight}}` to `{uid: weight}`."""
    if not isinstance(raw, dict) or not raw:
        return {}
    if all(str(k).lstrip("-").isdigit() for k in raw.keys()):
        first = next(iter(raw.values()))
        if isinstance(first, dict):
            return {int(uid): float(w) for uid, w in first.items()}
        return {int(uid): float(w) for uid, w in raw.items() if isinstance(w, (int, float))}
    return {}


def _weights_match(applied: dict[int, float], expected: dict[int, float], tol: float = 1e-5) -> bool:
    if not applied:
        return False
    keys = set(applied) | set(int(k) for k in expected)
    for uid in keys:
        if abs(applied.get(uid, 0.0) - expected.get(int(uid), 0.0)) > tol:
            return False
    return True


def verify_http_proof_shape(proof: dict[str, Any]) -> dict[str, Any]:
    """Validate internal consistency of the recorded live HTTP -> SetWeights artifact."""
    rh = proof["live_http_round"]
    scoring = rh["scoring"]
    round_id = str(rh["round_id"])
    seed = int(rh["seed"])
    block_ref = int(round_id.rsplit("blk", 1)[-1]) if "blk" in round_id else 0

    problem = generate_batch(
        round_id=round_id,
        seed=seed,
        live_prices=canonical_epoch_prices(seed),
        block_ref=block_ref,
    )
    baseline_plan = BaselineGreedySolver().solve(problem)
    baseline_ver = verify_plan(problem, baseline_plan)
    recomputed_baseline = baseline_ver.net_surplus_usdc / 1_000_000

    recorded_baseline = float(rh["baseline_surplus_usdc"])
    if abs(recomputed_baseline - recorded_baseline) > 1e-4:
        raise AssertionError(
            f"baseline mismatch: recorded={recorded_baseline} recomputed={recomputed_baseline}"
        )
    if abs(float(scoring["baseline_surplus_usdc"]) - recorded_baseline) > 1e-4:
        raise AssertionError("scoring baseline differs from live_http_round baseline")

    details = scoring["details"]
    weights = {int(k): float(v) for k, v in scoring["weights"].items()}
    if not details:
        raise AssertionError("no miner score details recorded")
    if not weights:
        raise AssertionError("no weights recorded")
    if abs(sum(weights.values()) - 1.0) > 1e-6:
        raise AssertionError(f"weights do not sum to 1.0: {sum(weights.values())}")
    if any(not bool(d.get("valid")) for d in details):
        raise AssertionError("recorded live HTTP round contains an invalid submission")
    if all(float(d.get("raw_score", 0.0)) <= 0.0 for d in details):
        raise AssertionError("recorded live HTTP round has no positive raw score")

    submit = rh["chain_submit"]
    submit_uids = [int(u) for u in submit["uids"]]
    submit_weights = [float(w) for w in submit["weights"]]
    if submit_uids != sorted(weights):
        raise AssertionError(f"submitted uids {submit_uids} != scored uids {sorted(weights)}")
    for uid, w in zip(submit_uids, submit_weights):
        if abs(w - weights[uid]) > 1e-9:
            raise AssertionError(f"submitted weight for uid {uid} differs from scoring")
    if not submit.get("submitted") or submit.get("dry_run"):
        raise AssertionError("chain_submit is not a live submitted extrinsic")

    return {
        "round_id": round_id,
        "seed": seed,
        "block_ref": block_ref,
        "num_intents": len(problem.intents),
        "recorded_baseline_usdc": recorded_baseline,
        "recomputed_baseline_usdc": recomputed_baseline,
        "weights": {str(k): v for k, v in sorted(weights.items())},
        "extrinsic_id": submit.get("extrinsic_id"),
        "submit_block": submit.get("block_number"),
    }


def verify_chain_state(
    proof: dict[str, Any],
    network: str | None = None,
    netuid: int | None = None,
) -> dict[str, Any]:
    """Read-only chain check for whether the recorded commit is pending, applied, or stale."""
    import bittensor as bt

    submit = proof["live_http_round"]["chain_submit"]
    expected_weights = {int(k): float(v) for k, v in proof["live_http_round"]["scoring"]["weights"].items()}
    network = network or str(proof.get("network", "test"))
    netuid = int(netuid if netuid is not None else proof["netuid"])

    subtensor = bt.Subtensor(network=network)
    checked_block = int(subtensor.block)
    applied_raw = subtensor.read("weights", netuid=netuid)
    applied = _flatten_weights(applied_raw)
    commits_raw = subtensor.read("timelocked_weight_commits", netuid=netuid) or {}

    commit_block = submit.get("block_number")
    validator_hotkey = ""
    for n in proof.get("metagraph_neurons", []):
        if int(n.get("uid", -1)) == 0:
            validator_hotkey = str(n.get("hotkey", ""))
            break
    pending_commits: list[dict[str, Any]] = []
    target_commit_found = False
    for uid_key, commits in (commits_raw.items() if isinstance(commits_raw, dict) else []):
        for c in commits or []:
            if not isinstance(c, dict):
                continue
            reveals_at = c.get("reveals_at")
            rec = {
                "uid": int(c.get("uid", uid_key)),
                "hotkey": c.get("hotkey"),
                "commit_block": c.get("commit_block"),
                "reveals_at": reveals_at.isoformat() if hasattr(reveals_at, "isoformat") else str(reveals_at),
            }
            pending_commits.append(rec)
            matches_block = (
                commit_block is not None
                and int(c.get("commit_block", -1)) in (int(commit_block), int(commit_block) + 1)
            )
            matches_hotkey = bool(validator_hotkey) and c.get("hotkey") == validator_hotkey
            if matches_block or matches_hotkey:
                target_commit_found = True

    applied_matches = _weights_match(applied, expected_weights)
    if applied_matches and not target_commit_found:
        status = "applied"
    elif target_commit_found or pending_commits:
        status = "pending_reveal"
    elif applied:
        status = "stale_or_not_yet_applied"
    else:
        status = "no_applied_weights"

    return {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "network": network,
        "netuid": netuid,
        "block": checked_block,
        "status": status,
        "applied_weights": {str(k): v for k, v in sorted(applied.items())},
        "expected_weights": {str(k): v for k, v in sorted(expected_weights.items())},
        "applied_matches_proof_weights": applied_matches,
        "pending_commits": pending_commits,
        "target_commit_found_pending": target_commit_found,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Skip Subtensor chain verification")
    parser.add_argument("--require-applied", action="store_true", help="Exit 1 unless proof weights are applied on-chain")
    parser.add_argument("--http-proof", type=Path, default=HTTP_PROOF_PATH)
    args = parser.parse_args()

    proof = json.loads(args.http_proof.read_text(encoding="utf-8"))
    summary = verify_http_proof_shape(proof)
    report: dict[str, Any] = {"artifact": str(args.http_proof.relative_to(ROOT)), "shape_checks": summary}
    if not args.offline:
        report["chain_verification"] = verify_chain_state(proof)

    print(json.dumps(report, indent=2))
    if args.require_applied:
        status = report.get("chain_verification", {}).get("status")
        if status != "applied":
            raise SystemExit(1)


if __name__ == "__main__":
    main()
