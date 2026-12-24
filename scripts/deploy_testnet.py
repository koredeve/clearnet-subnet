"""Safe Bittensor Testnet v11 deployment script for ClearNet (defaults to --dry-run)."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any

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


def _query_registration_cost(network: str) -> float:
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


def _find_netuid_from_result_or_chain(res: Any, network: str, owner_ss58: str) -> int | None:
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
    # Fallback: scan recent subnets' metagraphs matching owner_coldkey
    try:
        subnets = _btcli_json(network, "query", "subnets")
        if isinstance(subnets, list):
            sub = bt.Subtensor(network=network)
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


def _wait_until_slot(sub: bt.Subtensor, max_wait_s: int = 600) -> int:
    """Wait tightly until global NetworkRateLimit block opens and return active block."""
    deadline = time.monotonic() + max_wait_s
    while True:
        cur_blk, target_blk, last_netuid = _next_registration_slot(sub)
        rem = target_blk - cur_blk
        if rem <= 0:
            return cur_blk
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"Timed out waiting for slot at block {target_blk} (current={cur_blk}, last_netuid={last_netuid})"
            )
        sleep_s = 1.5 if rem <= 2 else min(10.0, rem * 6.0)
        print(f"    waiting for block {target_blk} (current={cur_blk}, rem={rem} blocks, sleep={sleep_s:.1f}s)...")
        time.sleep(sleep_s)


def main() -> None:
    parser = argparse.ArgumentParser(description="Deploy ClearNet subnet onto Bittensor Testnet (v11).")
    parser.add_argument("--network", default="test")
    parser.add_argument("--owner", default="clearnet_test_owner")
    parser.add_argument("--validator", default="clearnet_test_validator")
    parser.add_argument("--miners", default="clearnet_test_miner1,clearnet_test_miner2")
    parser.add_argument("--hotkey", default="default")
    parser.add_argument("--dry-run", action="store_true", help="Run pre-flight checks only (default)")
    parser.add_argument("--execute", action="store_true", help="Broadcast live testnet transactions")
    parser.add_argument("--wait-for-slot", action="store_true", help="Wait tightly for global NetworkRateLimit slot before RegisterSubnet")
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
        reg_cost = _query_registration_cost(args.network)
    except Exception as exc:
        print(f"[BLOCKED] Failed to query live subnet registration cost on '{args.network}': {exc}")
        raise SystemExit(2)

    # Full budget: registration + top-ups for each target coldkey + fee buffer
    required_tao = reg_cost + (0.25 * len(fund_targets)) + 0.15

    owner_ss58 = owner_w.coldkeypub.ss58_address
    val_hotkey = val_w.hotkeypub.ss58_address
    owner_bal = _parse_tao(sub.read("balance", coldkey_ss58=owner_ss58))

    rows: list[tuple[str, str, str, float]] = [
        ("owner", owner_ss58, "(owner coldkey)", owner_bal),
        (
            "validator",
            val_w.coldkeypub.ss58_address,
            val_hotkey,
            _parse_tao(sub.read("balance", coldkey_ss58=val_w.coldkeypub.ss58_address)),
        ),
    ]
    for m_name, mw in miner_wallets:
        rows.append(
            (
                m_name,
                mw.coldkeypub.ss58_address,
                mw.hotkeypub.ss58_address,
                _parse_tao(sub.read("balance", coldkey_ss58=mw.coldkeypub.ss58_address)),
            )
        )

    print(f"\n=== ClearNet Bittensor Pre-Flight ({args.network}) ===")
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

    out_path = ROOT / "data" / "testnet_deployment.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    existing_deploy: dict[str, Any] = {}
    if out_path.exists():
        try:
            existing_deploy = json.loads(out_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            existing_deploy = {}

    tx_log: dict[str, Any] = dict(existing_deploy.get("transactions", {}))

    # 1. Idempotent subnet registration (resume existing netuid if already deployed)
    netuid: int | None = existing_deploy.get("netuid")
    if netuid is not None:
        netuid = int(netuid)
        print(f"1/4 Resuming existing deployment on NetUID {netuid} (skipping RegisterSubnet).")
    else:
        if args.wait_for_slot:
            _wait_until_slot(sub, max_wait_s=900)
        print(f"1/4 Registering ClearNet subnet (owner hotkey={val_hotkey})...")
        reg_intent = bt.RegisterSubnet(hotkey_ss58=val_hotkey)
        reg_plan = sub.plan(reg_intent, owner_w)
        print(f"    plan fee={getattr(reg_plan, 'fee', 'n/a')}")
        reg_res = None
        last_err: Exception | None = None
        for attempt in range(4):
            try:
                reg_res = sub.execute(reg_intent, owner_w)
                if hasattr(reg_res, "raise_for_failure"):
                    reg_res.raise_for_failure()
                break
            except Exception as exc:
                last_err = exc
                if args.wait_for_slot and "rate limit" in str(exc).lower() and attempt < 3:
                    print(f"    rate-limit on attempt {attempt + 1}, waiting 3s for next block...")
                    time.sleep(3.0)
                    continue
                raise
        if reg_res is None:
            raise RuntimeError(f"RegisterSubnet failed: {last_err}")
        reg_rec = _result_record(reg_res)
        netuid = _find_netuid_from_result_or_chain(reg_res, args.network, owner_ss58)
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
        print(f"    -> Registered NetUID {netuid} | ext={reg_rec['extrinsic_id']} | block={reg_rec['block_hash']}")

    # 2. Check start schedule & attempt StartCall (graceful if activation delay is pending)
    print(f"2/4 Checking start schedule & attempting StartCall for NetUID {netuid}...")
    start_schedule = None
    try:
        start_schedule = _btcli_json(args.network, "query", "subnet-start-schedule", "--netuid", str(netuid))
    except Exception as exc:
        start_schedule = {"query_error": str(exc)}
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
    print("3/4 Funding validator and miner coldkeys if < 0.1 TAO...")
    tx_log["transfers"] = list(tx_log.get("transfers", []))
    for role, target_w in fund_targets:
        dest = target_w.coldkeypub.ss58_address
        cur = _parse_tao(sub.read("balance", coldkey_ss58=dest))
        if cur < 0.1:
            t_res = sub.execute(bt.Transfer(dest_ss58=dest, amount_tao=_parse_money(0.25)), owner_w)
            if hasattr(t_res, "raise_for_failure"):
                t_res.raise_for_failure()
            t_rec = _result_record(t_res)
            tx_log["transfers"].append({"role": role, "dest": dest, "amount_tao": 0.25, **t_rec})
            print(f"    -> Funded {role} ({dest}) with τ0.25 | ext={t_rec['extrinsic_id']}")
        else:
            print(f"    -> {role} already holds τ{cur:.4f}")

    # 4. Burned-register any hotkeys not already registered on netuid
    print(f"4/4 Registering hotkeys on NetUID {netuid}...")
    existing_hks = _registered_hotkeys(sub, netuid)
    tx_log["neurons"] = []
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
        try:
            b_res = sub.execute(bt.BurnedRegister(netuid=netuid, hotkey_ss58=hk), target_w)
            if hasattr(b_res, "raise_for_failure"):
                b_res.raise_for_failure()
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
