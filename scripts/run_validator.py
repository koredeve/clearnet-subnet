"""Permissionless ClearNet validator CLI: metagraph discovery, chain-anchored epochs & safe SetWeights."""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
from pathlib import Path
import sys
import time
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clearnet.chain.subtensor import ChainClient, sign_message
from clearnet.engine.generator import canonical_epoch_prices, fetch_live_spot_prices, generate_batch
from clearnet.network.validator_node import MinerEndpoint, ValidatorEngine
from clearnet.scoring.mechanism import IncentiveMechanism
from clearnet.solvers.baseline import BaselineGreedySolver


def is_safe_public_axon_ip(ip_str: str) -> bool:
    """Allow only globally routable unicast IPs (reject loopback, RFC1918, CGNAT, metadata, docs, etc.)."""
    if not ip_str:
        return False
    try:
        ip = ipaddress.ip_address(ip_str.strip())
    except ValueError:
        return False
    # Unwrap IPv4-mapped IPv6 (e.g. ::ffff:100.64.0.1) and validate the embedded IPv4.
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if isinstance(ip, ipaddress.IPv4Address):
        # Defensive explicit blocklist; is_global already covers these on supported Pythons.
        for net in (
            ipaddress.ip_network("0.0.0.0/8"),
            ipaddress.ip_network("10.0.0.0/8"),
            ipaddress.ip_network("100.64.0.0/10"),  # carrier-grade NAT (RFC 6598)
            ipaddress.ip_network("127.0.0.0/8"),
            ipaddress.ip_network("169.254.0.0/16"),  # link-local / cloud metadata
            ipaddress.ip_network("172.16.0.0/12"),
            ipaddress.ip_network("192.0.0.0/24"),
            ipaddress.ip_network("192.0.2.0/24"),
            ipaddress.ip_network("192.168.0.0/16"),
            ipaddress.ip_network("198.18.0.0/15"),
            ipaddress.ip_network("198.51.100.0/24"),
            ipaddress.ip_network("203.0.113.0/24"),
            ipaddress.ip_network("224.0.0.0/4"),
            ipaddress.ip_network("240.0.0.0/4"),
        ):
            if ip in net:
                return False
    return bool(
        ip.is_global
        and not (
            ip.is_loopback
            or ip.is_private
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        )
    )


def parse_miners(spec: str) -> list[MinerEndpoint]:
    """Parse operator-supplied --miners entries (trusted explicit override, not metagraph data).

    URLs must be plain http(s) origins; arbitrary schemes, credentials, queries, and
    fragments are rejected. Loopback/private hosts are allowed here only because they
    come from the trusted local CLI operator (metagraph discovery separately enforces
    public-IP SSRF filtering).
    """
    endpoints: list[MinerEndpoint] = []
    for raw in spec.split(","):
        item = raw.strip()
        if not item:
            continue
        parts = item.split(":", 3)
        if len(parts) != 4:
            raise ValueError(f"Invalid miner spec '{item}'. Expected uid:hotkey:name:url")
        uid_s, hotkey, name, url = parts
        parsed = urlparse(url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(f"Invalid miner URL '{url}': expected http(s)://host[:port]")
        endpoints.append(MinerEndpoint(uid=int(uid_s), hotkey=hotkey, name=name, base_url=url))
    return endpoints


def hydrate_miner_coldkeys(
    miners: list[MinerEndpoint],
    neurons: list[Any],
) -> list[MinerEndpoint]:
    """Refresh explicit --miners coldkeys from the live metagraph by hotkey match."""
    coldkey_by_hotkey = {
        n.hotkey: n.coldkey for n in neurons if getattr(n, "hotkey", "") and getattr(n, "coldkey", "")
    }
    for m in miners:
        if m.hotkey in coldkey_by_hotkey:
            m.coldkey = coldkey_by_hotkey[m.hotkey]
    return miners


def hydrate_explicit_miners_or_fail(
    chain: ChainClient,
    miners: list[MinerEndpoint],
    *,
    max_attempts: int = 3,
    backoff_s: float = 1.0,
) -> list[MinerEndpoint]:
    """Fail closed when explicit --miners cannot be hydrated with live coldkeys."""
    last_err: Exception | None = None
    for attempt in range(max(1, max_attempts)):
        try:
            neurons = chain.get_metagraph_neurons()
            hydrate_miner_coldkeys(miners, neurons)
            missing = [m.uid for m in miners if not m.coldkey]
            if not missing:
                return miners
            last_err = RuntimeError(f"metagraph has no coldkey for miner UIDs {missing}")
        except Exception as exc:
            last_err = exc
        if attempt + 1 < max_attempts:
            time.sleep(backoff_s * (attempt + 1))
    raise RuntimeError(f"failed to hydrate explicit miner coldkeys from metagraph: {last_err}")


def discover_miners_from_metagraph(
    chain: ChainClient,
    nat_loopback_ip: str = "",
    nat_loopback_ports: set[int] | None = None,
) -> list[MinerEndpoint]:
    """Permissionlessly discover active miners with published Axon IP:port from live metagraph.

    Only ports explicitly listed in `nat_loopback_ports` may be rewritten to 127.0.0.1 when a
    neuron advertises the validator's own public NAT IP. A malicious neuron cannot use that IP
    with an arbitrary port to make the validator POST to local services (SSRF).
    """
    allowed_loopback_ports = set(nat_loopback_ports or ())
    own_hk = ""
    try:
        own_hk = chain.wallet.hotkeypub.ss58_address
    except Exception:
        pass
    neurons = chain.get_metagraph_neurons()
    endpoints: list[MinerEndpoint] = []
    for n in neurons:
        if n.hotkey == own_hk:
            continue
        if not n.axon_ip or n.axon_port <= 0:
            continue
        if not is_safe_public_axon_ip(n.axon_ip):
            continue
        coldkey = getattr(n, "coldkey", "")
        if not coldkey:
            # Fail closed: without a coldkey the per-coldkey Sybil pre-cap cannot apply.
            continue
        if nat_loopback_ip and n.axon_ip == nat_loopback_ip:
            if n.axon_port not in allowed_loopback_ports:
                continue
            host = "127.0.0.1"
        else:
            host = n.axon_ip
        url = f"http://{host}:{n.axon_port}"
        endpoints.append(
            MinerEndpoint(
                uid=n.uid,
                hotkey=n.hotkey,
                name=f"uid_{n.uid}",
                base_url=url,
                coldkey=coldkey,
            )
        )
    return endpoints


def parse_port_set(spec: str) -> set[int]:
    ports: set[int] = set()
    for raw in spec.split(","):
        item = raw.strip()
        if not item:
            continue
        port = int(item)
        if port < 1 or port > 65535:
            raise ValueError(f"invalid port {port}; expected 1..65535")
        ports.add(port)
    return ports


async def main() -> None:
    parser = argparse.ArgumentParser(description="Run the ClearNet validator round loop.")
    parser.add_argument(
        "--miners",
        default="",
        help="Optional explicit uid:hotkey:name:url list (coldkeys hydrate from the metagraph when --netuid > 0)",
    )
    parser.add_argument("--rounds", type=int, default=10, help="Number of rounds (0 = run continuously)")
    parser.add_argument("--interval", type=float, default=24.0, help="Seconds between rounds")
    parser.add_argument("--epoch-blocks", type=int, default=10, help="Blocks per chain-anchored round")
    parser.add_argument("--network", default="test", help="Bittensor network (test/finney/local)")
    parser.add_argument("--netuid", type=int, default=0, help="Subnet NetUID (0 = offline/dry-run)")
    parser.add_argument("--wallet", default="clearnet_test_validator")
    parser.add_argument("--hotkey", default="default")
    parser.add_argument("--live-weights", action="store_true", help="Submit real SetWeights extrinsics on-chain")
    parser.add_argument("--live-prices", action="store_true", help="Use CoinGecko spot prices (local/dry-run netuid=0 only)")
    parser.add_argument("--nat-loopback-ip", default="", help="Optional local NAT public IP to route to 127.0.0.1 after metagraph discovery")
    parser.add_argument("--nat-loopback-ports", default="", help="Comma-separated local miner ports allowed to map --nat-loopback-ip to 127.0.0.1 (required when --nat-loopback-ip is set)")
    parser.add_argument("--telemetry", default="data/rounds.jsonl")
    parser.add_argument("--state-file", default="data/validator_ema_state.json", help="Persistent EMA & hotkey state path")
    parser.add_argument("--base-seed", type=int, default=2026_1224)
    args = parser.parse_args()

    if args.live_prices and args.netuid > 0:
        parser.error("--live-prices cannot be used with live --netuid > 0; canonical chain prices are mandatory for validator consensus.")

    nat_loopback_ip = args.nat_loopback_ip.strip()
    try:
        nat_loopback_ports = parse_port_set(args.nat_loopback_ports)
    except ValueError as exc:
        parser.error(f"--nat-loopback-ports: {exc}")
    if nat_loopback_ip and not nat_loopback_ports:
        parser.error("--nat-loopback-ip requires --nat-loopback-ports (comma-separated local miner ports)")

    dry_run = (not args.live_weights) or args.netuid <= 0
    chain = ChainClient(
        network=args.network,
        netuid=args.netuid,
        wallet_name=args.wallet,
        hotkey_name=args.hotkey,
        dry_run=dry_run,
    )

    explicit_miners = bool(args.miners.strip())
    if explicit_miners:
        miners = parse_miners(args.miners)
        if args.netuid > 0:
            try:
                hydrate_explicit_miners_or_fail(chain, miners)
            except Exception as exc:
                raise SystemExit(str(exc)) from exc
    elif args.netuid > 0:
        miners = discover_miners_from_metagraph(
            chain,
            nat_loopback_ip=nat_loopback_ip,
            nat_loopback_ports=nat_loopback_ports,
        )
        print(f"Auto-discovered {len(miners)} axon-serving miners from {args.network} NetUID {args.netuid}")
    else:
        miners = []

    if not miners:
        raise SystemExit("No miners found (pass --miners or register miners with --serve-axon on --netuid).")

    mech = IncentiveMechanism(
        baseline_solver_fn=BaselineGreedySolver().solve,
        state_path=ROOT / args.state_file if args.state_file else None,
    )
    val_hotkey = None
    val_signer = None
    try:
        wallet = chain.wallet
        val_hotkey = wallet.hotkeypub.ss58_address
        kp = wallet.hotkey
        val_signer = lambda msg, k=kp: sign_message(k, msg)
    except Exception:
        pass

    validator = ValidatorEngine(
        miners=miners,
        mechanism=mech,
        chain_client=chain,
        telemetry_path=ROOT / args.telemetry,
        verify_signatures=True,
        validator_hotkey=val_hotkey,
        validator_signer=val_signer,
    )
    prices = fetch_live_spot_prices(timeout_s=3.0) if (args.live_prices or args.netuid <= 0) else None
    print(
        f"Validator starting: network={args.network} netuid={args.netuid} "
        f"dry_run={dry_run} miners={len(miners)}"
    )

    idx = 0
    last_epoch_blk = -1
    while args.rounds == 0 or idx < args.rounds:
        if args.netuid > 0:
            round_id, seed, epoch_blk = chain.get_epoch_seed(epoch_length_blocks=args.epoch_blocks)
            if epoch_blk == last_epoch_blk:
                print(f"[{round_id}] waiting for next {args.epoch_blocks}-block chain epoch...")
                await asyncio.sleep(args.interval)
                continue
            last_epoch_blk = epoch_blk
            if explicit_miners:
                try:
                    hydrate_explicit_miners_or_fail(chain, miners, max_attempts=1, backoff_s=0.0)
                except Exception as exc:
                    print(f"[{round_id}] skipping epoch: {exc}")
                    await asyncio.sleep(args.interval)
                    continue
            elif idx > 0:
                try:
                    refreshed = discover_miners_from_metagraph(
                        chain,
                        nat_loopback_ip=nat_loopback_ip,
                        nat_loopback_ports=nat_loopback_ports,
                    )
                except Exception as exc:
                    print(f"[{round_id}] skipping epoch: metagraph discovery failed: {exc}")
                    await asyncio.sleep(args.interval)
                    continue
                if not refreshed:
                    print(f"[{round_id}] skipping epoch: no valid axon-serving miners discovered")
                    await asyncio.sleep(args.interval)
                    continue
                validator.miners = refreshed
            block_ref = epoch_blk
            epoch_prices = prices if prices is not None else canonical_epoch_prices(seed)
        else:
            round_id = f"round_{idx + 1:03d}"
            seed = args.base_seed + (idx + 1) * 7919
            block_ref = 0
            epoch_prices = prices

        idx += 1
        problem = generate_batch(
            round_id=round_id,
            seed=seed,
            live_prices=epoch_prices,
            block_ref=block_ref,
        )
        res = await validator.run_round(problem, submit_weights=True)
        c_sub = res.chain_submit
        print(
            f"[{res.round_id}] baseline=${res.baseline_surplus_usdc:,.2f} "
            f"weights={res.scoring.weights} "
            f"chain_submitted={c_sub.submitted if c_sub else False} "
            f"detail={c_sub.detail if c_sub else ''}"
        )
        if args.rounds == 0 or idx < args.rounds:
            await asyncio.sleep(args.interval)


if __name__ == "__main__":
    asyncio.run(main())
