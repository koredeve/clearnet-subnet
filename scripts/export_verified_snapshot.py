"""Export real rounds from data/rounds.jsonl into a static verified telemetry bundle for the hosted dashboard."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clearnet.engine.generator import generate_batch
from clearnet.engine.verifier import verify_plan
from clearnet.network.gateway import (
    DEFAULT_OWNER_COLDKEY,
    DEFAULT_TESTNET_WALLETS,
    UID_SOLVER_NAMES,
    _build_topology_payload,
)
from clearnet.solvers.cow_hybrid_solver import CowRingHybridSolver


def main() -> None:
    rounds_path = ROOT / "data" / "rounds.jsonl"
    out_path = ROOT / "dashboard" / "public" / "verified-telemetry.json"
    deploy_path = ROOT / "data" / "testnet_deployment.json"

    if not rounds_path.exists():
        raise SystemExit(f"Missing {rounds_path}. Run scripts/run_benchmark.py first.")

    rows: list[dict[str, Any]] = []
    for line in rounds_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rows.append(json.loads(line))

    solver = CowRingHybridSolver(n_chunks=8)
    topologies: dict[str, Any] = {}
    for row in rows:
        round_id = str(row["round_id"])
        seed = int(row["seed"])
        scoring = row.get("scoring", {})
        for d in scoring.get("details", []):
            if "solver_name" not in d:
                d["solver_name"] = UID_SOLVER_NAMES.get(int(d.get("uid", -1)), f"uid_{d.get('uid')}")

        problem = generate_batch(round_id=round_id, seed=seed)
        plan = solver.solve(problem)
        ver = verify_plan(problem, plan)
        base_usdc = float(row.get("baseline_surplus_usdc", 0.0))
        topologies[round_id] = _build_topology_payload(
            problem=problem,
            plan=plan,
            ver=ver,
            base_usdc=base_usdc,
            miner_names=UID_SOLVER_NAMES,
        )

    if deploy_path.exists():
        net_data = json.loads(deploy_path.read_text(encoding="utf-8"))
        testnet_status = {"deployed": bool(net_data.get("netuid")), **net_data}
    else:
        testnet_status = {
            "deployed": False,
            "network": "test",
            "netuid": None,
            "owner_coldkey": DEFAULT_OWNER_COLDKEY,
            "registration_cost_tao": 1.0,
            "wallets": DEFAULT_TESTNET_WALLETS,
        }

    bundle = {
        "generated_from": "data/rounds.jsonl",
        "round_count": len(rows),
        "testnet_status": testnet_status,
        "rounds": rows,
        "topologies_by_round_id": topologies,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(bundle, separators=(",", ":")), encoding="utf-8")
    size_kb = out_path.stat().st_size / 1024
    print(f"Exported {len(rows)} verified rounds to {out_path} ({size_kb:.1f} KB)")


if __name__ == "__main__":
    main()
