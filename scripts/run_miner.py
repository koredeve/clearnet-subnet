"""Standalone ClearNet miner server CLI with Bittensor v11 sr25519 hotkey & bt.ServeAxon."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bittensor.wallet import Wallet

from clearnet.chain.subtensor import ChainClient, create_ephemeral_keypair, sign_message
from clearnet.network.miner_server import create_miner_app
from clearnet.solvers.baseline import BaselineGreedySolver
from clearnet.solvers.cow_hybrid_solver import CowRingHybridSolver
from clearnet.solvers.split_solver import MultiPoolSplitSolver

SOLVERS = {
    "cow_ring_hybrid": CowRingHybridSolver,
    "multipool_split": MultiPoolSplitSolver,
    "baseline_greedy": BaselineGreedySolver,
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a standalone ClearNet solver miner HTTP server.")
    parser.add_argument("--solver", choices=sorted(SOLVERS), default="cow_ring_hybrid")
    parser.add_argument("--wallet", default="clearnet_test_miner1", help="Bittensor coldkey wallet name")
    parser.add_argument("--hotkey", default="default", help="Bittensor hotkey name")
    parser.add_argument("--network", default="test", help="Bittensor network (test/finney/local)")
    parser.add_argument("--netuid", type=int, default=0, help="Subnet NetUID (required for --serve-axon)")
    parser.add_argument("--serve-axon", action="store_true", help="Publish axon IP:port on Subtensor")
    parser.add_argument("--external-ip", default="", help="Public IPv4 for ServeAxon (auto-detected if omitted)")
    parser.add_argument(
        "--require-validator-auth",
        dest="require_validator_auth",
        action="store_true",
        default=None,
        help="Require sr25519 validator request signatures (default ON when --netuid > 0; metagraph-allowlisted)",
    )
    parser.add_argument(
        "--allow-public-commits",
        dest="require_validator_auth",
        action="store_false",
        help="Explicitly allow unauthenticated public /v1/commit requests (for local/demo use only)",
    )
    parser.add_argument("--ephemeral", action="store_true", help="Use an ephemeral in-memory sr25519 keypair")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8091)
    args = parser.parse_args()
    # Secure default: any chain-registered miner (netuid > 0) requires validator auth
    # unless the operator explicitly opts into public commits for local/demo use.
    require_validator_auth = (
        args.netuid > 0 if args.require_validator_auth is None else bool(args.require_validator_auth)
    )

    solver = SOLVERS[args.solver]()
    if args.ephemeral:
        kp = create_ephemeral_keypair()
        ss58 = kp.ss58_address
        signer = lambda msg, k=kp: sign_message(k, msg)
    else:
        w = Wallet(name=args.wallet, hotkey=args.hotkey)
        kp = w.hotkey
        ss58 = w.hotkeypub.ss58_address
        signer = lambda msg, k=kp: sign_message(k, msg)

    if args.serve_axon:
        if args.netuid <= 0:
            raise SystemExit("--serve-axon requires --netuid > 0")
        ext_ip = args.external_ip.strip()
        if not ext_ip:
            try:
                ext_ip = httpx.get("https://api.ipify.org", timeout=4.0).text.strip()
            except Exception as exc:
                raise SystemExit(f"Failed to auto-detect public IPv4 for ServeAxon: {exc}") from exc
        if not ext_ip or ext_ip.startswith("127."):
            raise SystemExit(f"ServeAxon requires a public routable IPv4, got {ext_ip!r}")
        chain = ChainClient(
            network=args.network,
            netuid=args.netuid,
            wallet_name=args.wallet,
            hotkey_name=args.hotkey,
            dry_run=False,
        )
        axon_res = chain.serve_axon(ip=ext_ip, port=args.port)
        print(f"Published Axon on {args.network} NetUID {args.netuid}: {axon_res}")

    allowed_validators_fn = None
    if require_validator_auth and args.netuid > 0:
        discovery_chain = ChainClient(network=args.network, netuid=args.netuid, dry_run=True)
        cache_state: dict[str, object] = {"ts": 0.0, "keys": set()}

        def _fetch_validators() -> set[str]:
            now = time.monotonic()
            if now - float(cache_state["ts"]) > 60.0 or not cache_state["keys"]:
                neurons = discovery_chain.get_metagraph_neurons()
                cache_state["keys"] = {n.hotkey for n in neurons if n.validator_permit and n.hotkey}
                cache_state["ts"] = now
            return set(cache_state["keys"])  # type: ignore[arg-type]

        allowed_validators_fn = _fetch_validators

    print(f"Starting ClearNet miner [{solver.name}] hotkey={ss58} on http://{args.host}:{args.port}")
    app = create_miner_app(
        solver=solver,
        hotkey_signer=signer,
        hotkey_ss58=ss58,
        allowed_validators=allowed_validators_fn,
        require_validator_auth=require_validator_auth,
    )
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
