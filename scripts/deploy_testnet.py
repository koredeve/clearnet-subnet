"""Safe Bittensor Testnet v11 deployment script for ClearNet (defaults to --dry-run)."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(line_buffering=True)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import bittensor as bt
from bittensor.wallet import Wallet

from clearnet.chain.subtensor import parse_metagraph_payload


def _parse_tao(raw: Any) -> float:
    if hasattr(raw, "tao"):
        return float(raw.tao)
    text = str(raw).replace("τ", "").replace('"', "").replace(",", "").strip()
    m = re.search(r"-?\d+(?:\.\d+)?", text)
    return float(m.group(0)) if m else 0.0


def _btcli_json(network: str, *args: str) -> Any:
    btcli_path = ROOT / ".venv" / "bin" / "btcli"
    exe = str(btcli_path) if btcli_path.exists() else "btcli"
    proc = subprocess.run(
        [exe, "-n", network, *args, "--json"],
        capture_output=True,
        text=True,
        timeout=45,
        check=True,
    )
    return json.loads(proc.stdout)


def _query_registration_cost(sub: bt.Subtensor, network: str) -> float:
    try:
        val = sub.read("subnet_registration_cost")
        parsed = _parse_tao(val)
        if parsed > 0:
            return parsed
    except Exception:
        pass
    return _parse_tao(_btcli_json(network, "query", "subnet-registration-cost"))


def _result_record(res: Any) -> dict[str, Any]:
    d = res.to_dict() if hasattr(res, "to_dict") else {}
    return {
        "extrinsic_id": str(getattr(res, "extrinsic_id", None) or d.get("extrinsic_id") or "") or None,
        "block_hash": str(getattr(res, "block_hash", None) or d.get("block_hash") or "") or None,
        "explorer_url": str(getattr(res, "explorer_url", None) or d.get("explorer_url") or "") or None,
        "fee": str(getattr(res, "fee", None) or d.get("fee") or "") or None,
        "message": str(getattr(res, "message", None) or d.get("message") or "") or None,
        "error": str(getattr(res, "error", None) or d.get("error") or "") or None,
        "raw": {k: str(v) for k, v in d.items()} if isinstance(d, dict) else {},
    }


def _find_existing_owned_netuid(sub: bt.Subtensor, owner_ss58: str, scan_tail: int = 15) -> int | None:
    """Scan recent netuids directly via subtensor metagraph to find one owned by owner_ss58."""
    try:
        tot = int(sub.query(("SubtensorModule", "TotalNetworks")))
    except Exception:
        return None
    start = max(1, tot - scan_tail)
    for n in range(tot - 1, start - 1, -1):
        try:
            mg = sub.read("metagraph", netuid=n)
            if isinstance(mg, dict) and mg.get("owner_coldkey") == owner_ss58:
                return n
        except Exception:
            continue
    return None


def _find_netuid_from_result_or_chain(
    sub: bt.Subtensor,
    res: Any,
    network: str,
    owner_ss58: str,
) -> int | None:
    if res is not None:
        rec = _result_record(res)
        raw = rec.get("raw", {})
        if "netuid" in raw:
            try:
                return int(raw["netuid"])
            except ValueError:
                pass
        msg = rec.get("message") or ""
        m = re.search(r"netuid[^\d]*(\d+)", msg, re.IGNORECASE)
        if m:
            return int(m.group(1))
    owned = _find_existing_owned_netuid(sub, owner_ss58)
    if owned is not None:
        return owned
    # Fallback: scan recent subnets via btcli if available
    try:
        subnets = _btcli_json(network, "query", "subnets")
        if isinstance(subnets, list):
            for s in sorted(subnets, key=lambda x: int(x.get("netuid", 0)), reverse=True)[:15]:
                n = s.get("netuid")
                if n is None:
                    continue
                mg = sub.read("metagraph", netuid=int(n))
                if isinstance(mg, dict) and mg.get("owner_coldkey") == owner_ss58:
                    return int(n)
    except Exception:
        pass
    return None


def _registered_hotkeys(sub: bt.Subtensor, netuid: int) -> set[str]:
    try:
        mg = sub.read("metagraph", netuid=netuid)
        neurons = parse_metagraph_payload(mg)
        return {n.hotkey for n in neurons if n.hotkey}
    except Exception:
        return set()


def _parse_money(amount_tao: float) -> Any:
    if hasattr(bt, "tao"):
        return bt.tao(amount_tao)
    return amount_tao


def _next_registration_slot(sub: bt.Subtensor) -> tuple[int, int, int]:
    """Return (current_block, target_block, last_netuid) for global NetworkRateLimit."""
    cur_blk = int(sub.block)
    tot = int(sub.query(("SubtensorModule", "TotalNetworks")))
    last_netuid = max(0, tot - 1)
    last_reg = int(sub.query(("SubtensorModule", "NetworkRegisteredAt"), [last_netuid]))
    rate_lim = int(sub.query(("SubtensorModule", "NetworkRateLimit")))
    return cur_blk, last_reg + rate_lim, last_netuid


def _check_latest_netuid_owner(sub: bt.Subtensor, owner_ss58: str) -> tuple[int, int | None]:
    """Query TotalNetworks and the latest netuid owner in 2 RPC calls."""
    tot = int(sub.query(("SubtensorModule", "TotalNetworks")))
    latest = max(0, tot - 1)
    if latest == 0:
        return 0, None
    mg = sub.read("metagraph", netuid=latest)
    if isinstance(mg, dict) and mg.get("owner_coldkey") == owner_ss58:
        return latest, latest
    return latest, None


def _prepare_signed_register(
    sub: bt.Subtensor,
    reg_intent: bt.RegisterSubnet,
    owner_w: Wallet,
    tip_rao: int,
) -> tuple[Any, bytes, Any, Any]:
    owner_ss58 = owner_w.coldkeypub.ss58_address
    plan = sub.plan(reg_intent, owner_w)
    unsigned = sub.prepare_call(plan.call, address=owner_ss58, period=128, tip=tip_rao)
    sig = owner_w.coldkey.sign(unsigned.payload)
    if len(sig) != 64:
        raise RuntimeError(f"Expected 64-byte sr25519 signature, got {len(sig)} bytes")
    signed_ext = sub._call(sub._client._executor.substrate.raw.attach_signature(unsigned, sig))
    return unsigned, sig, plan, signed_ext


def _prepare_signed_batch(
    sub: bt.Subtensor,
    reg_intent: bt.RegisterSubnet,
    owner_w: Wallet,
    tip_rao: int,
    count: int = 600,
) -> tuple[Any, Any, list[str], float]:
    """Prepare once on RPC, then locally build `count` unique sr25519 SignedExtrinsic payloads."""
    t0 = time.monotonic()
    owner_ss58 = owner_w.coldkeypub.ss58_address
    plan = sub.plan(reg_intent, owner_w)
    unsigned = sub.prepare_call(plan.call, address=owner_ss58, period=128, tip=tip_rao)
    raw = sub._client._executor.substrate.raw
    data_hex_list: list[str] = []
    seen_hashes: set[str] = set()
    for _ in range(count):
        sig = owner_w.coldkey.sign(unsigned.payload)
        if len(sig) != 64:
            raise RuntimeError(f"Expected 64-byte sr25519 signature, got {len(sig)} bytes")
        ext = sub._call(raw.attach_signature(unsigned, sig))
        if ext.extrinsic_hash in seen_hashes:
            raise RuntimeError("Duplicate extrinsic_hash generated in sr25519 batch")
        seen_hashes.add(ext.extrinsic_hash)
        data_hex_list.append(ext.data_hex)
    return unsigned, plan, data_hex_list, time.monotonic() - t0


def _burst_submit_worker(
    worker_idx: int,
    sub_client: bt.Subtensor,
    data_hex_slice: list[str],
    fire_event: threading.Event,
    stop_event: threading.Event,
    fire_time_box: list[float],
    accepted_hex_box: list[str],
    accepted_lock: threading.Lock,
    num_conns: int = 4,
    burst_window_s: float = 15.0,
) -> tuple[bool, str]:
    """Wait for fire_event, then submit a fresh unique-hash raw extrinsic every 100ms (staggered)."""
    while not stop_event.is_set():
        if fire_event.wait(timeout=0.1):
            break
    if stop_event.is_set():
        return False, "stopped"

    if worker_idx > 0:
        time.sleep(worker_idx * (0.100 / max(1, num_conns)))

    deadline = (fire_time_box[0] if fire_time_box else time.monotonic()) + burst_window_s
    last_msg = "no_response"
    raw = sub_client._client._executor.substrate.raw
    for shot_idx, data_hex in enumerate(data_hex_slice):
        if stop_event.is_set() or time.monotonic() >= deadline:
            break
        t0 = time.monotonic()
        try:
            res = sub_client._call(raw.rpc_request("author_submitExtrinsic", [data_hex]))
            ts = datetime.now(timezone.utc).isoformat()
            print(f"    [ACCEPTED conn={worker_idx} shot={shot_idx} @ {ts}] tx={res}", flush=True)
            with accepted_lock:
                if not accepted_hex_box:
                    accepted_hex_box.append(data_hex)
            stop_event.set()
            return True, str(res)
        except Exception as exc:
            msg = str(exc)
            last_msg = msg
            low = msg.lower()
            if "already imported" in low or "priority is too low" in low:
                ts = datetime.now(timezone.utc).isoformat()
                print(f"    [POOL_CONFLICT_OK conn={worker_idx} shot={shot_idx} @ {ts}] {msg}", flush=True)
                stop_event.set()
                return True, msg
            if not any(k in low for k in ("invalid", "custom", "future", "temporarily", "banned", "rate")):
                print(f"    [burst conn={worker_idx} shot={shot_idx}] err={msg}", flush=True)
        elapsed = time.monotonic() - t0
        sleep_rem = 0.100 - elapsed
        if sleep_rem > 0 and not stop_event.is_set():
            time.sleep(sleep_rem)
    return False, f"exhausted_or_timeout({last_msg})"


def _snipe_register_subnet(
    network: str,
    owner_w: Wallet,
    val_hotkey: str,
    tip_tao: float,
    max_slots: int,
    wait_for_slot: bool,
    connections: int = 4,
) -> tuple[Any | None, bt.Subtensor]:
    """Pre-sign 600 unique-hash txs and burst author_submitExtrinsic across N connections at target-1."""
    owner_ss58 = owner_w.coldkeypub.ss58_address
    tip_rao = max(0, int(round(tip_tao * 1_000_000_000)))
    reg_intent = bt.RegisterSubnet(hotkey_ss58=val_hotkey)
    num_conns = max(1, connections)

    if not wait_for_slot:
        sub = bt.Subtensor(network=network)
        unsigned, sig, plan, _ext = _prepare_signed_register(sub, reg_intent, owner_w, tip_rao)
        print(
            f"    prepared RegisterSubnet: fee={getattr(plan, 'fee', 'n/a')}, "
            f"nonce={unsigned.nonce}, tip_rao={tip_rao}"
        )
        res = sub.submit_signature(unsigned, sig, wait_for_inclusion=True, wait_for_finalization=True)
        if hasattr(res, "raise_for_failure"):
            res.raise_for_failure()
        return res, sub

    last_err: Exception | None = None
    for slot_idx in range(max(1, max_slots)):
        sub = bt.Subtensor(network=network)
        while True:
            try:
                cur_blk, target_blk, last_netuid = _next_registration_slot(sub)
            except Exception as exc:
                print(f"    transient RPC query error during slot wait ({exc}); reconnecting in 10s...", flush=True)
                time.sleep(10.0)
                sub = bt.Subtensor(network=network)
                continue
            rem = target_blk - cur_blk
            if rem <= 10:
                break
            sleep_s = min(60.0, max(5.0, (rem - 10) * 6.0))
            print(
                f"    [slot {slot_idx + 1}/{max_slots}] target_block={target_blk} "
                f"(current={cur_blk}, rem={rem} blocks ~{rem * 12 / 60:.1f}m, last_netuid={last_netuid}); "
                f"sleeping {sleep_s:.1f}s...",
                flush=True,
            )
            time.sleep(sleep_s)

        try:
            sub.close()
        except Exception:
            pass

        header_sub = bt.Subtensor(network=network)
        submit_subs: list[bt.Subtensor] = []
        burst_timer: threading.Timer | None = None
        stop_event = threading.Event()
        try:
            latest_netuid, owned = _check_latest_netuid_owner(header_sub, owner_ss58)
            if owned is not None:
                return None, header_sub
            owned = _find_existing_owned_netuid(header_sub, owner_ss58)
            if owned is not None:
                return None, header_sub

            cur_blk, target_blk, last_netuid = _next_registration_slot(header_sub)
            submit_subs = [bt.Subtensor(network=network) for _ in range(num_conns)]
            for s_conn in submit_subs:
                _ = int(s_conn.block)
            print(
                f"    [slot {slot_idx + 1}/{max_slots}] Armed {num_conns} warm RPC connection(s) + block stream: "
                f"current={cur_blk}, target={target_blk}, tip={tip_tao:.4f} TAO ({tip_rao} rao)",
                flush=True,
            )

            batch_bundle: tuple[Any, Any, list[str], float] | None = None
            if cur_blk >= target_blk - 5:
                batch_bundle = _prepare_signed_batch(submit_subs[0], reg_intent, owner_w, tip_rao, count=600)
                u0, _p0, hex_list0, dt0 = batch_bundle
                print(
                    f"    pre-signed {len(hex_list0)} unique sr25519 RegisterSubnet extrinsics in {dt0:.3f}s "
                    f"(block={cur_blk}, target={target_blk}, nonce={u0.nonce}, era={u0.era}, tip_rao={tip_rao})",
                    flush=True,
                )

            fire_event = threading.Event()
            fire_lock = threading.Lock()
            accepted_lock = threading.Lock()
            fire_time_box: list[float] = []
            accepted_hex_box: list[str] = []

            def _trigger_burst(reason: str) -> None:
                with fire_lock:
                    if not fire_event.is_set():
                        fire_time_box.append(time.monotonic())
                        ts_now = datetime.now(timezone.utc).isoformat()
                        print(f"    [BURST START @ {ts_now}] reason={reason}, target={target_blk}", flush=True)
                        fire_event.set()

            if cur_blk >= target_blk - 1 and batch_bundle is not None:
                _trigger_burst(f"joined_at_{cur_blk}")

            with ThreadPoolExecutor(max_workers=num_conns) as pool:
                futures = []
                workers_started = False

                def _ensure_workers() -> None:
                    nonlocal workers_started
                    if workers_started or batch_bundle is None:
                        return
                    hex_list = batch_bundle[2]
                    for i, s_conn in enumerate(submit_subs):
                        futures.append(
                            pool.submit(
                                _burst_submit_worker,
                                i,
                                s_conn,
                                hex_list[i::num_conns],
                                fire_event,
                                stop_event,
                                fire_time_box,
                                accepted_hex_box,
                                accepted_lock,
                                num_conns,
                                15.0,
                            )
                        )
                    workers_started = True

                if cur_blk >= target_blk - 5 and batch_bundle is not None:
                    _ensure_workers()

                if not fire_event.is_set():
                    for hdr in header_sub.blocks():
                        blk_num = int(hdr.number)
                        print(f"    header block={blk_num} (target={target_blk})", flush=True)
                        if blk_num >= target_blk - 5 and batch_bundle is None:
                            batch_bundle = _prepare_signed_batch(
                                submit_subs[0], reg_intent, owner_w, tip_rao, count=600
                            )
                            u0, _p0, hex_list0, dt0 = batch_bundle
                            print(
                                f"    pre-signed {len(hex_list0)} unique sr25519 RegisterSubnet extrinsics in {dt0:.3f}s "
                                f"(block={blk_num}, target={target_blk}, nonce={u0.nonce}, era={u0.era}, tip_rao={tip_rao})",
                                flush=True,
                            )
                            _ensure_workers()
                        if blk_num == target_blk - 2 and burst_timer is None:
                            _ensure_workers()
                            burst_timer = threading.Timer(9.2, lambda: _trigger_burst("pre_block_9.2s_timer"))
                            burst_timer.daemon = True
                            burst_timer.start()
                        if blk_num >= target_blk - 1:
                            if batch_bundle is None:
                                batch_bundle = _prepare_signed_batch(
                                    submit_subs[0], reg_intent, owner_w, tip_rao, count=600
                                )
                            _ensure_workers()
                            _trigger_burst(f"header_block_{blk_num}")
                            break

                burst_results = [f.result() for f in futures]
                accepted_any = any(ok for ok, _ in burst_results)
                if not accepted_any:
                    last_err = RuntimeError(f"Burst not accepted across {num_conns} connections: {burst_results}")
                    print(f"    burst completed without RPC acceptance: {burst_results}", flush=True)

            # Check inclusion across the next few blocks using 2-call owner check
            for hdr in header_sub.blocks():
                blk_num = int(hdr.number)
                latest_netuid, owned = _check_latest_netuid_owner(header_sub, owner_ss58)
                print(
                    f"    post-burst check block={blk_num} (target={target_blk}), "
                    f"latest_netuid={latest_netuid}, ours={owned is not None}",
                    flush=True,
                )
                if owned is not None:
                    print(f"    [WON NetUID {owned} @ block {blk_num}]", flush=True)
                    return None, header_sub
                if latest_netuid > last_netuid or blk_num >= target_blk + 3:
                    print(
                        f"    slot {target_blk} closed without clearnet_test_owner winning "
                        f"(latest_netuid={latest_netuid}, prev={last_netuid}); advancing to next slot.",
                        flush=True,
                    )
                    last_err = RuntimeError(
                        f"Slot {target_blk} claimed by another coldkey (latest_netuid={latest_netuid})"
                    )
                    break
        except Exception as stream_exc:
            last_err = stream_exc
            print(f"    WebSocket slot runner interrupted ({stream_exc}); checking ownership & retrying...", flush=True)
            try:
                chk_sub = bt.Subtensor(network=network)
                if _find_existing_owned_netuid(chk_sub, owner_ss58) is not None:
                    return None, chk_sub
            except Exception:
                pass
            time.sleep(3.0)
        finally:
            stop_event.set()
            if burst_timer is not None:
                burst_timer.cancel()
            for s_conn in submit_subs:
                try:
                    s_conn.close()
                except Exception:
                    pass

    raise RuntimeError(f"RegisterSubnet failed across {max_slots} slot(s): {last_err}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Deploy ClearNet subnet onto Bittensor Testnet (v11).")
    parser.add_argument("--network", default="test")
    parser.add_argument("--owner", default="clearnet_test_owner")
    parser.add_argument("--validator", default="clearnet_test_validator")
    parser.add_argument("--miners", default="clearnet_test_miner1,clearnet_test_miner2")
    parser.add_argument("--hotkey", default="default")
    parser.add_argument("--tip-tao", type=float, default=0.005, help="Substrate priority tip in TAO (default: 0.005)")
    parser.add_argument("--fund-tao", type=float, default=0.20, help="Funding per sub-wallet in TAO (default: 0.20)")
    parser.add_argument("--max-slots", type=int, default=2, help="Consecutive 720-block slots to attempt (default: 2)")
    parser.add_argument("--connections", type=int, default=4, help="Parallel warm RPC connections for burst submit (default: 4)")
    parser.add_argument("--dry-run", action="store_true", help="Run pre-flight checks only (default)")
    parser.add_argument("--execute", action="store_true", help="Broadcast live testnet transactions")
    parser.add_argument("--wait-for-slot", action="store_true", help="Stream blocks and fire pre-signed RegisterSubnet on target-1")
    args = parser.parse_args()
    if args.dry_run and args.execute:
        parser.error("Pass either --dry-run or --execute, not both.")

    sub = bt.Subtensor(network=args.network)
    owner_w = Wallet(name=args.owner, hotkey=args.hotkey)
    val_w = Wallet(name=args.validator, hotkey=args.hotkey)
    miner_names = [m.strip() for m in args.miners.split(",") if m.strip()]
    miner_wallets = [(m, Wallet(name=m, hotkey=args.hotkey)) for m in miner_names]
    fund_targets = [("validator", val_w)] + miner_wallets

    try:
        reg_cost = _query_registration_cost(sub, args.network)
    except Exception as exc:
        print(f"[BLOCKED] Failed to query live subnet registration cost on '{args.network}': {exc}")
        raise SystemExit(2)

    owner_ss58 = owner_w.coldkeypub.ss58_address
    val_hotkey = val_w.hotkeypub.ss58_address
    owner_bal = _parse_tao(sub.read("balance", coldkey_ss58=owner_ss58))

    out_path = ROOT / "data" / "testnet_deployment.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    existing_deploy: dict[str, Any] = {}
    if out_path.exists():
        try:
            existing_deploy = json.loads(out_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            existing_deploy = {}

    existing_netuid: int | None = existing_deploy.get("netuid")
    if existing_netuid is None:
        existing_netuid = _find_existing_owned_netuid(sub, owner_ss58)

    bal_map: dict[str, float] = {}
    for role, w in fund_targets:
        bal_map[role] = _parse_tao(sub.read("balance", coldkey_ss58=w.coldkeypub.ss58_address))

    if existing_netuid is not None:
        pending_fund_tao = sum(args.fund_tao for role, _w in fund_targets if bal_map[role] < 0.1)
        required_tao = (pending_fund_tao + 0.02) if pending_fund_tao > 0 else 0.0
    else:
        # Full budget: registration + priority tip + top-ups for each target coldkey + fee buffer
        required_tao = reg_cost + args.tip_tao + (args.fund_tao * len(fund_targets)) + 0.05

    rows: list[tuple[str, str, str, float]] = [
        ("owner", owner_ss58, "(owner coldkey)", owner_bal),
        (
            "validator",
            val_w.coldkeypub.ss58_address,
            val_hotkey,
            bal_map["validator"],
        ),
    ]
    for m_name, mw in miner_wallets:
        rows.append(
            (
                m_name,
                mw.coldkeypub.ss58_address,
                mw.hotkeypub.ss58_address,
                bal_map[m_name],
            )
        )

    print(f"\n=== ClearNet Bittensor Pre-Flight ({args.network}) ===")
    if existing_netuid is not None:
        print(f"Existing owned NetUID    : {existing_netuid} (resume mode)")
    print(f"Subnet registration cost : τ{reg_cost:.6f}")
    print(f"Recommended owner balance: τ{required_tao:.6f}")
    print(f"Mode                     : {'LIVE EXECUTE' if args.execute else 'DRY-RUN'}\n")
    print(f"{'Role':<20} {'Coldkey SS58':<50} {'Balance':>12}")
    print("-" * 86)
    for role, ck, _hk, bal in rows:
        print(f"{role:<20} {ck:<50} τ{bal:>10.6f}")
    print()

    if not args.execute:
        if owner_bal < required_tao:
            print(f"[NEXT ACTION] Request ≥{required_tao:.1f} Testnet TAO for owner coldkey:")
            print(f"  {owner_ss58}")
            print("Then run: .venv/bin/python scripts/deploy_testnet.py --execute")
        else:
            print("Owner balance is sufficient. Ready to run with --execute.")
        return

    if owner_bal < required_tao:
        print(
            f"[BLOCKED] Insufficient owner balance: τ{owner_bal:.6f} < τ{required_tao:.6f}\n"
            f"Fund {owner_ss58} via Bittensor Discord (#testnet) or hackathon Telegram "
            "(https://t.me/+duYu3Ym-dNIwMzFl) and re-run with --execute."
        )
        raise SystemExit(2)

    tx_log: dict[str, Any] = dict(existing_deploy.get("transactions", {}))

    # 1. Idempotent subnet registration (resume existing netuid if already deployed or owned)
    netuid: int | None = existing_netuid
    if netuid is not None:
        netuid = int(netuid)
        print(f"1/5 Resuming existing deployment on NetUID {netuid} (skipping RegisterSubnet).")
    else:
        print(f"1/5 Registering ClearNet subnet (owner hotkey={val_hotkey}, tip={args.tip_tao:.4f} TAO)...")
        reg_res, sub = _snipe_register_subnet(
            network=args.network,
            owner_w=owner_w,
            val_hotkey=val_hotkey,
            tip_tao=args.tip_tao,
            max_slots=args.max_slots,
            wait_for_slot=args.wait_for_slot,
            connections=args.connections,
        )
        reg_rec = _result_record(reg_res) if reg_res is not None else {"status": "detected_on_chain"}
        netuid = _find_netuid_from_result_or_chain(sub, reg_res, args.network, owner_ss58)
        if netuid is None:
            raise RuntimeError(f"RegisterSubnet succeeded but netuid could not be determined: {reg_rec!r}")
        tx_log["register_subnet"] = {"netuid": netuid, **reg_rec}
        # Persist netuid IMMEDIATELY so retries never double-register
        out_path.write_text(
            json.dumps(
                {
                    "deployed_at_utc": datetime.now(timezone.utc).isoformat(),
                    "network": args.network,
                    "netuid": netuid,
                    "owner_coldkey": owner_ss58,
                    "registration_cost_tao": reg_cost,
                    "transactions": tx_log,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        print(
            f"    -> Registered NetUID {netuid} | ext={reg_rec.get('extrinsic_id')} | "
            f"block={reg_rec.get('block_hash')}"
        )

    # 2. Check start schedule (optional) & attempt StartCall
    print(f"2/5 Checking start schedule & attempting StartCall for NetUID {netuid}...")
    start_schedule: Any = None
    try:
        start_schedule = _btcli_json(args.network, "query", "subnet-start-schedule", "--netuid", str(netuid))
    except Exception as exc:
        start_schedule = {"optional_query_skipped": str(exc)}
    try:
        start_res = sub.execute(bt.StartCall(netuid=netuid), owner_w)
        if hasattr(start_res, "raise_for_failure"):
            start_res.raise_for_failure()
        tx_log["start_call"] = {"status": "activated", "schedule": start_schedule, **_result_record(start_res)}
        print("    -> Subnet activated.")
    except Exception as exc:
        tx_log["start_call"] = {
            "status": "pending_activation_delay",
            "schedule": start_schedule,
            "detail": str(exc),
        }
        print(f"    -> Activation deferred (schedule={start_schedule}): {exc}")

    # 3. Top up validator & miner coldkeys if low
    print(f"3/5 Funding validator and miner coldkeys with τ{args.fund_tao:.2f} if < 0.1 TAO...")
    tx_log["transfers"] = list(tx_log.get("transfers", []))
    for role, target_w in fund_targets:
        dest = target_w.coldkeypub.ss58_address
        cur = _parse_tao(sub.read("balance", coldkey_ss58=dest))
        if cur < 0.1:
            t_res = sub.execute(bt.Transfer(dest_ss58=dest, amount_tao=_parse_money(args.fund_tao)), owner_w)
            if hasattr(t_res, "raise_for_failure"):
                t_res.raise_for_failure()
            t_rec = _result_record(t_res)
            tx_log["transfers"].append({"role": role, "dest": dest, "amount_tao": args.fund_tao, **t_rec})
            print(f"    -> Funded {role} ({dest}) with τ{args.fund_tao:.2f} | ext={t_rec['extrinsic_id']}")
        else:
            print(f"    -> {role} already holds τ{cur:.4f}")

    # 4. Burned-register any hotkeys not already registered on netuid (respect max_regs_per_block=1)
    print(f"4/5 Registering hotkeys on NetUID {netuid}...")
    existing_hks = _registered_hotkeys(sub, netuid)
    tx_log["neurons"] = []
    registered_in_run = 0
    for role, target_w in fund_targets:
        hk = target_w.hotkeypub.ss58_address
        if hk in existing_hks:
            tx_log["neurons"].append(
                {
                    "role": role,
                    "coldkey": target_w.coldkeypub.ss58_address,
                    "hotkey": hk,
                    "status": "already_registered",
                }
            )
            print(f"    -> Skipping {role} hotkey {hk} (already registered on NetUID {netuid})")
            continue
        if registered_in_run > 0:
            print("    -> Waiting 1 block for max_regs_per_block=1 before next registration...")
            sub.wait_for_block()
        try:
            b_res = sub.execute(bt.BurnedRegister(netuid=netuid, hotkey_ss58=hk), target_w)
            if hasattr(b_res, "raise_for_failure"):
                b_res.raise_for_failure()
            registered_in_run += 1
            b_rec = _result_record(b_res)
            tx_log["neurons"].append(
                {
                    "role": role,
                    "coldkey": target_w.coldkeypub.ss58_address,
                    "hotkey": hk,
                    "status": "registered",
                    **b_rec,
                }
            )
            print(f"    -> Registered {role} hotkey {hk} | ext={b_rec['extrinsic_id']}")
        except Exception as exc:
            tx_log["neurons"].append(
                {
                    "role": role,
                    "coldkey": target_w.coldkeypub.ss58_address,
                    "hotkey": hk,
                    "status": "failed",
                    "error": str(exc),
                }
            )
            print(f"    -> Warning: failed to register {role} hotkey {hk}: {exc}")

    # 5. Ensure validator hotkey has stake/permit to submit weights
    print(f"5/5 Checking validator stake & permit on NetUID {netuid}...")
    try:
        neurons_now = parse_metagraph_payload(sub.read("metagraph", netuid=netuid))
        val_neuron = next((n for n in neurons_now if n.hotkey == val_hotkey), None)
        if val_neuron and val_neuron.stake_tao < 0.05:
            val_bal = _parse_tao(sub.read("balance", coldkey_ss58=val_w.coldkeypub.ss58_address))
            if val_bal >= 0.15:
                st_res = sub.execute(
                    bt.AddStake(hotkey_ss58=val_hotkey, netuid=netuid, amount_tao=_parse_money(0.1)),
                    val_w,
                )
                if hasattr(st_res, "raise_for_failure"):
                    st_res.raise_for_failure()
                tx_log["validator_stake"] = _result_record(st_res)
                print(f"    -> Staked τ0.10 to validator hotkey {val_hotkey}")
            else:
                tx_log["validator_stake"] = {"status": "skipped_low_balance", "balance_tao": val_bal}
        else:
            tx_log["validator_stake"] = {
                "status": "ok",
                "stake_tao": val_neuron.stake_tao if val_neuron else 0.0,
                "validator_permit": val_neuron.validator_permit if val_neuron else False,
            }
    except Exception as exc:
        tx_log["validator_stake"] = {"status": "warning", "detail": str(exc)}
        print(f"    -> Warning checking/staking validator: {exc}")

    record = {
        "deployed_at_utc": datetime.now(timezone.utc).isoformat(),
        "network": args.network,
        "netuid": netuid,
        "owner_coldkey": owner_ss58,
        "registration_cost_tao": reg_cost,
        "wallets": {
            "owner": {"coldkey": owner_ss58, "hotkey": None},
            "validator": {
                "coldkey": val_w.coldkeypub.ss58_address,
                "hotkey": val_hotkey,
            },
            **{
                m_name: {
                    "coldkey": mw.coldkeypub.ss58_address,
                    "hotkey": mw.hotkeypub.ss58_address,
                }
                for m_name, mw in miner_wallets
            },
        },
        "transactions": tx_log,
    }
    out_path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    print(f"\nDeployment record saved to {out_path}")
    failed_neurons = [n for n in tx_log.get("neurons", []) if n.get("status") == "failed"]
    if failed_neurons:
        print(f"[ERROR] {len(failed_neurons)} neuron registration(s) failed; re-run safely to resume.")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
