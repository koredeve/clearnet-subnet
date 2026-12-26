"""Run a 20-round ClearNet multi-miner & red-team tournament and print a markdown report."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from pathlib import Path
import sys

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clearnet.chain.subtensor import ChainClient, create_ephemeral_keypair, sign_message
from clearnet.engine.generator import fetch_live_spot_prices
from clearnet.network.miner_server import create_miner_app
from clearnet.network.validator_node import MinerEndpoint, ValidatorEngine
from clearnet.scoring.mechanism import IncentiveMechanism
from clearnet.solvers.attacks import (
    ConservationCheaterSolver,
    DoubleSpendPoolSolver,
    SybilCopierSolver,
    TamperedRevealSolver,
)
from clearnet.solvers.baseline import BaselineGreedySolver
from clearnet.solvers.cow_hybrid_solver import CowRingHybridSolver
from clearnet.solvers.split_solver import MultiPoolSplitSolver


def _make_ep(uid: int, name: str, solver) -> MinerEndpoint:
    kp = create_ephemeral_keypair()
    app = create_miner_app(
        solver=solver,
        hotkey_signer=lambda msg, k=kp: sign_message(k, msg),
        hotkey_ss58=kp.ss58_address,
    )
    return MinerEndpoint(
        uid=uid,
        hotkey=kp.ss58_address,
        name=name,
        base_url=f"http://{name}.clearnet.local",
        coldkey=f"bench_coldkey_{uid}",
        transport=httpx.ASGITransport(app=app),
    )


async def main() -> None:
    telemetry_path = ROOT / "data" / "rounds.jsonl"
    if telemetry_path.exists():
        telemetry_path.unlink()

    print("Fetching live spot prices (with fallback)...")
    prices = fetch_live_spot_prices(timeout_s=3.0)
    print(f"Spot prices: WETH=${prices['WETH']:,.2f}  WBTC=${prices['WBTC']:,.2f}  wstETH=${prices['wstETH']:,.2f}")

    cow = CowRingHybridSolver()
    split = MultiPoolSplitSolver()
    base = BaselineGreedySolver()

    miners = [
        _make_ep(0, "baseline_greedy", base),
        _make_ep(1, "multipool_split", split),
        _make_ep(2, "cow_ring_hybrid", cow),
        _make_ep(3, "attack_conservation", ConservationCheaterSolver(cow)),
        _make_ep(4, "attack_double_spend", DoubleSpendPoolSolver()),
        _make_ep(5, "attack_tamper_reveal", TamperedRevealSolver(cow)),
        _make_ep(6, "sybil_split_copy_a", SybilCopierSolver(split)),
        _make_ep(7, "sybil_split_copy_b", SybilCopierSolver(split)),
        _make_ep(8, "sybil_split_copy_c", SybilCopierSolver(split)),
    ]

    mech = IncentiveMechanism(
        baseline_solver_fn=BaselineGreedySolver().solve,
        alpha=0.25,
        slash_penalty=0.35,
        sybil_exponent=1.5,
    )
    chain = ChainClient(network="test", netuid=0, dry_run=True)
    validator = ValidatorEngine(
        miners=miners,
        mechanism=mech,
        chain_client=chain,
        telemetry_path=telemetry_path,
        verify_signatures=True,
    )

    num_rounds = 20
    results = await validator.run_tournament(
        num_rounds=num_rounds,
        base_seed=2026_1224,
        live_prices=prices,
        submit_weights_last=True,
    )

    # Aggregate stats per UID
    valid_cnt: dict[int, int] = defaultdict(int)
    slash_cnt: dict[int, int] = defaultdict(int)
    sum_excess: dict[int, float] = defaultdict(float)
    sum_cow: dict[int, float] = defaultdict(float)
    sum_lat: dict[int, float] = defaultdict(float)

    for r in results:
        for d in r.scoring.details:
            if d.valid:
                valid_cnt[d.uid] += 1
            if d.slashed:
                slash_cnt[d.uid] += 1
            sum_excess[d.uid] += d.excess_surplus_usdc
            sum_cow[d.uid] += d.cow_volume_usdc
            sum_lat[d.uid] += d.commit_latency_ms

    final_weights = results[-1].scoring.weights
    avg_base = sum(r.baseline_surplus_usdc for r in results) / num_rounds
    print(f"\n### ClearNet 20-Round Tournament Benchmark (avg baseline net surplus: ${avg_base:,.2f})\n")
    print("| UID | Solver | Valid / Slashed | Avg Excess Surplus | Avg CoW Vol | Avg Latency | Final Weight |")
    print("|---:|---|:---:|---:|---:|---:|---:|")
    for m in miners:
        u = m.uid
        v = valid_cnt[u]
        s = slash_cnt[u]
        avg_ex = sum_excess[u] / num_rounds
        avg_c = sum_cow[u] / num_rounds
        avg_l = sum_lat[u] / num_rounds
        fw = final_weights.get(u, 0.0)
        print(
            f"| {u} | `{m.name}` | {v}/{s} | ${avg_ex:,.2f} | ${avg_c:,.0f} | {avg_l:.1f} ms | **{fw:.4f}** |"
        )

    clustered_uids = sorted(
        {d.uid for r in results for d in r.scoring.details if d.cluster_size > 1}
    )
    if clustered_uids:
        agg = sum(final_weights.get(u, 0.0) for u in clustered_uids)
        print(
            f"Clustered UIDs {clustered_uids} aggregate EMA weight: {agg:.6f} "
            "(per-round WTA cluster cap: at most one scoring representative across the whole cluster)"
        )

    uids_u16, w_u16 = mech.u16_weights()
    print(f"\nSubtensor u16 weights: uids={uids_u16}, weights={w_u16}")
    print(f"Weight sum check: {sum(final_weights.values()):.6f}")
    print(f"Telemetry saved to: {telemetry_path}")


if __name__ == "__main__":
    asyncio.run(main())
