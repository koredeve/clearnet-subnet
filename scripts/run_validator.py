"""Standalone ClearNet validator CLI driving live HTTP miners and Bittensor v11 SetWeights."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clearnet.chain.subtensor import ChainClient
from clearnet.engine.generator import fetch_live_spot_prices, generate_batch
from clearnet.network.validator_node import MinerEndpoint, ValidatorEngine


def parse_miners(spec: str) -> list[MinerEndpoint]:
    endpoints: list[MinerEndpoint] = []
    for raw in spec.split(","):
        item = raw.strip()
        if not item:
            continue
        parts = item.split(":", 3)
        if len(parts) != 4:
            raise ValueError(f"Invalid miner spec '{item}'. Expected uid:hotkey:name:url")
        uid_s, hotkey, name, url = parts
        endpoints.append(MinerEndpoint(uid=int(uid_s), hotkey=hotkey, name=name, base_url=url))
    return endpoints


async def main() -> None:
    parser = argparse.ArgumentParser(description="Run the ClearNet validator round loop.")
    parser.add_argument(
        "--miners",
        required=True,
        help="Comma-separated uid:hotkey:name:url list",
    )
    parser.add_argument("--rounds", type=int, default=10, help="Number of rounds (0 = run continuously)")
    parser.add_argument("--interval", type=float, default=12.0, help="Seconds between rounds")
    parser.add_argument("--network", default="test", help="Bittensor network (test/finney/local)")
    parser.add_argument("--netuid", type=int, default=0, help="Subnet NetUID (0 = dry-run)")
    parser.add_argument("--wallet", default="clearnet_test_validator")
    parser.add_argument("--hotkey", default="default")
    parser.add_argument("--live-weights", action="store_true", help="Submit real SetWeights extrinsics on-chain")
    parser.add_argument("--telemetry", default="data/rounds.jsonl")
    parser.add_argument("--base-seed", type=int, default=2026_1224)
    args = parser.parse_args()

    miners = parse_miners(args.miners)
    if not miners:
        raise SystemExit("No miners configured.")

    dry_run = (not args.live_weights) or args.netuid <= 0
    chain = ChainClient(
        network=args.network,
        netuid=args.netuid,
        wallet_name=args.wallet,
        hotkey_name=args.hotkey,
        dry_run=dry_run,
    )
    validator = ValidatorEngine(
        miners=miners,
        chain_client=chain,
        telemetry_path=ROOT / args.telemetry,
        verify_signatures=True,
    )
    prices = fetch_live_spot_prices(timeout_s=3.0)
    print(
        f"Validator starting: network={args.network} netuid={args.netuid} "
        f"dry_run={dry_run} miners={len(miners)}"
    )

    idx = 0
    while args.rounds == 0 or idx < args.rounds:
        idx += 1
        problem = generate_batch(
            round_id=f"round_{idx:03d}",
            seed=args.base_seed + idx * 7919,
            live_prices=prices,
        )
        res = await validator.run_round(problem, submit_weights=True)
        print(
            f"[{res.round_id}] baseline=${res.baseline_surplus_usdc:,.2f} "
            f"weights={res.scoring.weights} "
            f"chain_submitted={res.chain_submit.submitted if res.chain_submit else False}"
        )
        if args.rounds == 0 or idx < args.rounds:
            await asyncio.sleep(args.interval)


if __name__ == "__main__":
    asyncio.run(main())
