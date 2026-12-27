#!/usr/bin/env python3
"""Deploy ClearNetSettlement and concrete AMM adapters via Foundry (dry-run by default).

Example adapter config JSON:
{
  "adapters": {
    "v2": {
      "router": "0x...",
      "factory": "0x...",
      "pools": {"v2_weth_usdc": "0x...pair..."}
    },
    "v3": {
      "router": "0x...",
      "factory": "0x...",
      "pools": {"v3_weth_usdc_5": {"pool": "0x...pool...", "fee": 500}}
    },
    "curve": {
      "pools": {"curve_3pool": "0x...pool..."}
    }
  }
}

Dry run (default):
    PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B scripts/deploy_settlement.py \
        --attester 0x... --config config/settlement_adapters.example.json

Broadcast:
    EVM_RPC_URL=... EVM_DEPLOYER_PRIVATE_KEY=... CLEARNET_SETTLEMENT_ATTESTER_KEY=... \
      PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B scripts/deploy_settlement.py --execute
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Iterator

from eth_account import Account
from eth_utils import is_address, keccak, to_checksum_address

ROOT = Path(__file__).resolve().parent.parent
CONTRACTS_DIR = ROOT / "contracts"
DEFAULT_OUTPUT = ROOT / "data" / "settlement_deployment.json"


def _tool(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    fallback = Path.home() / ".foundry" / "bin" / name
    if fallback.exists():
        return str(fallback)
    raise RuntimeError(f"required Foundry tool {name!r} not found on PATH")


def _checksum(value: Any, label: str) -> str:
    if not isinstance(value, str) or not is_address(value):
        raise ValueError(f"{label} must be a valid 20-byte address, got {value!r}")
    return to_checksum_address(value)


def _pool_hash(pool_id: str) -> str:
    if not isinstance(pool_id, str) or not pool_id:
        raise ValueError(f"pool id must be a non-empty string, got {pool_id!r}")
    return "0x" + keccak(text=pool_id).hex()


def normalize_adapter_config(raw: Any) -> dict[str, dict[str, Any]]:
    """Validate adapter deployment/registration config and return checksummed structures."""
    if isinstance(raw, dict) and "adapters" in raw:
        raw = raw["adapters"]
    if not isinstance(raw, dict):
        raise ValueError("adapter config must be a JSON object")
    unknown = set(raw) - {"v2", "v3", "curve"}
    if unknown:
        raise ValueError(f"unknown adapter sections: {sorted(unknown)}")

    out: dict[str, dict[str, Any]] = {}
    if "v2" in raw:
        sec = raw["v2"]
        if not isinstance(sec, dict):
            raise ValueError("v2 adapter config must be an object")
        router = _checksum(sec.get("router"), "v2.router")
        factory = _checksum(sec.get("factory"), "v2.factory")
        pools_raw = sec.get("pools") or {}
        if not isinstance(pools_raw, dict):
            raise ValueError("v2.pools must be an object of pool_id -> pair address")
        pools = []
        for pool_id, pair in pools_raw.items():
            pools.append(
                {"pool_id": pool_id, "pool_hash": _pool_hash(pool_id), "pair": _checksum(pair, f"v2.pools[{pool_id!r}]")}
            )
        out["v2"] = {"router": router, "factory": factory, "pools": pools}

    if "v3" in raw:
        sec = raw["v3"]
        if not isinstance(sec, dict):
            raise ValueError("v3 adapter config must be an object")
        router = _checksum(sec.get("router"), "v3.router")
        factory = _checksum(sec.get("factory"), "v3.factory")
        pools_raw = sec.get("pools") or {}
        if not isinstance(pools_raw, dict):
            raise ValueError("v3.pools must be an object of pool_id -> {pool, fee}")
        pools = []
        for pool_id, item in pools_raw.items():
            if not isinstance(item, dict):
                raise ValueError(f"v3.pools[{pool_id!r}] must be an object with pool and fee")
            pool = _checksum(item.get("pool"), f"v3.pools[{pool_id!r}].pool")
            fee = item.get("fee")
            if isinstance(fee, bool) or not isinstance(fee, int) or not (0 <= fee <= 0xFFFFFF):
                raise ValueError(f"v3.pools[{pool_id!r}].fee must be a uint24 integer")
            pools.append({"pool_id": pool_id, "pool_hash": _pool_hash(pool_id), "pool": pool, "fee": fee})
        out["v3"] = {"router": router, "factory": factory, "pools": pools}

    if "curve" in raw:
        sec = raw["curve"]
        if not isinstance(sec, dict):
            raise ValueError("curve adapter config must be an object")
        pools_raw = sec.get("pools") or {}
        if not isinstance(pools_raw, dict):
            raise ValueError("curve.pools must be an object of pool_id -> Curve pool address")
        pools = []
        for pool_id, pool in pools_raw.items():
            pools.append(
                {"pool_id": pool_id, "pool_hash": _pool_hash(pool_id), "pool": _checksum(pool, f"curve.pools[{pool_id!r}]")}
            )
        out["curve"] = {"pools": pools}

    return out


def load_adapter_config(path: Path | str | None) -> dict[str, dict[str, Any]]:
    if path is None or str(path).strip() == "":
        return {}
    config_path = Path(path)
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"adapter config file not found: {config_path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in adapter config {config_path}: {exc}") from exc
    return normalize_adapter_config(raw)


def build_deployment_plan(
    attester: str,
    adapters: dict[str, dict[str, Any]],
    chain_id: int | None = None,
    deployer: str | None = None,
) -> dict[str, Any]:
    plan: dict[str, Any] = {
        "mode": "dry-run",
        "chain_id": chain_id,
        "deployer": deployer,
        "attester": _checksum(attester, "attester"),
        "contracts": {
            "settlement": {
                "source": "src/ClearNetSettlement.sol:ClearNetSettlement",
                "constructor_args": [_checksum(attester, "attester")],
            }
        },
        "adapters": {},
        "transactions": [],
    }
    if "v2" in adapters:
        sec = adapters["v2"]
        plan["contracts"]["uniswap_v2_adapter"] = {
            "source": "src/amm/UniswapV2Adapter.sol:UniswapV2Adapter",
            "constructor_args": [sec["router"], sec["factory"]],
        }
        plan["adapters"]["v2"] = {"router": sec["router"], "factory": sec["factory"], "pools": sec["pools"]}
    if "v3" in adapters:
        sec = adapters["v3"]
        plan["contracts"]["uniswap_v3_adapter"] = {
            "source": "src/amm/UniswapV3Adapter.sol:UniswapV3Adapter",
            "constructor_args": [sec["router"], sec["factory"]],
        }
        plan["adapters"]["v3"] = {"router": sec["router"], "factory": sec["factory"], "pools": sec["pools"]}
    if "curve" in adapters:
        sec = adapters["curve"]
        plan["contracts"]["curve_adapter"] = {
            "source": "src/amm/CurveAdapter.sol:CurveAdapter",
            "constructor_args": [],
        }
        plan["adapters"]["curve"] = {"pools": sec["pools"]}
    return plan


def _run(cmd: list[str], *, cwd: Path | None = None) -> str:
    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True)
    if proc.returncode != 0:
        # Never echo the command line (it may include private keys).
        raise RuntimeError(
            f"command failed ({proc.returncode}): {Path(cmd[0]).name} {cmd[1] if len(cmd) > 1 else ''}\n"
            f"{proc.stdout}\n{proc.stderr}"
        )
    return proc.stdout


def _write_private_file(path: Path, text: str) -> None:
    """Create a 0600 file without exposing its contents in argv or world-readable mode."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)


@contextmanager
def _ephemeral_signer_args(private_key: str) -> Iterator[list[str]]:
    """Expose the signing key to Foundry only via a short-lived encrypted keystore.

    Passing ``--private-key`` to ``forge``/``cast`` would leak the raw key in the
    process argument list (visible to other local users / process monitors). Instead
    write an ephemeral encrypted keystore + password file inside a 0700 temp dir and
    pass only file paths; the directory is deleted as soon as execution finishes.
    """
    Account.from_key(private_key)  # validate key shape early
    with tempfile.TemporaryDirectory(prefix="clearnet-signer-") as tmp:
        root = Path(tmp)
        try:
            os.chmod(root, 0o700)
        except OSError:
            pass
        password = secrets.token_urlsafe(32)
        keystore_path = root / "keystore.json"
        password_path = root / "password"
        _write_private_file(keystore_path, json.dumps(Account.encrypt(private_key, password)))
        _write_private_file(password_path, password)
        yield ["--keystore", str(keystore_path), "--password-file", str(password_path)]


def _derive_address(private_key: str) -> str:
    return to_checksum_address(Account.from_key(private_key).address)


def _chain_id(rpc_url: str) -> int:
    out = _run([_tool("cast"), "chain-id", "--rpc-url", rpc_url]).strip()
    return int(out, 0)


def _forge_create(
    source: str,
    constructor_args: list[str],
    *,
    rpc_url: str,
    signer_args: list[str],
) -> tuple[str, str]:
    cmd = [
        _tool("forge"),
        "create",
        "--broadcast",
        "--rpc-url",
        rpc_url,
        *signer_args,
        source,
    ]
    if constructor_args:
        cmd.extend(["--constructor-args", *constructor_args])
    out = _run(cmd, cwd=CONTRACTS_DIR)
    dep = re.search(r"Deployed to:\s*(0x[0-9a-fA-F]{40})", out)
    tx = re.search(r"Transaction hash:\s*(0x[0-9a-fA-F]{64})", out)
    if not dep:
        raise RuntimeError(f"could not parse deployed address from forge create output:\n{out}")
    return to_checksum_address(dep.group(1)), (tx.group(1) if tx else "")


def _cast_send(
    contract: str,
    signature: str,
    args: list[str],
    *,
    rpc_url: str,
    signer_args: list[str],
) -> str:
    cmd = [
        _tool("cast"),
        "send",
        "--json",
        "--rpc-url",
        rpc_url,
        *signer_args,
        contract,
        signature,
        *args,
    ]
    out = _run(cmd).strip()
    try:
        data = json.loads(out)
        tx_hash = data.get("transactionHash")
        if isinstance(tx_hash, str) and tx_hash.startswith("0x"):
            return tx_hash
    except json.JSONDecodeError:
        pass
    match = re.search(r"0x[0-9a-fA-F]{64}", out)
    if not match:
        raise RuntimeError(f"could not parse transaction hash from cast send output:\n{out}")
    return match.group(0)


def execute_deployment(
    *,
    attester: str,
    adapters: dict[str, dict[str, Any]],
    rpc_url: str,
    private_key: str,
    chain_id: int | None,
    forge_build: bool = True,
) -> dict[str, Any]:
    actual_chain_id = _chain_id(rpc_url)
    if chain_id is not None and int(chain_id) != actual_chain_id:
        raise ValueError(f"chain id mismatch: expected {chain_id}, RPC reports {actual_chain_id}")
    deployer = _derive_address(private_key)
    if forge_build:
        _run([_tool("forge"), "build"], cwd=CONTRACTS_DIR)

    output = build_deployment_plan(
        attester=attester, adapters=adapters, chain_id=actual_chain_id, deployer=deployer
    )
    output["mode"] = "execute"
    output["rpc_url_chain_id"] = actual_chain_id

    with _ephemeral_signer_args(private_key) as signer_args:
        settlement_addr, settlement_tx = _forge_create(
            "src/ClearNetSettlement.sol:ClearNetSettlement",
            [to_checksum_address(attester)],
            rpc_url=rpc_url,
            signer_args=signer_args,
        )
        output["settlement"] = settlement_addr
        output["transactions"].append(
            {"action": "deploy_settlement", "contract": settlement_addr, "tx_hash": settlement_tx}
        )

        adapter_addresses: dict[str, str] = {}
        if "v2" in adapters:
            sec = adapters["v2"]
            addr, tx = _forge_create(
                "src/amm/UniswapV2Adapter.sol:UniswapV2Adapter",
                [sec["router"], sec["factory"]],
                rpc_url=rpc_url,
                signer_args=signer_args,
            )
            adapter_addresses["v2"] = addr
            output["transactions"].append({"action": "deploy_v2_adapter", "contract": addr, "tx_hash": tx})
            for pool in sec["pools"]:
                txh = _cast_send(
                    addr,
                    "setPool(bytes32,address)",
                    [pool["pool_hash"], pool["pair"]],
                    rpc_url=rpc_url,
                    signer_args=signer_args,
                )
                output["transactions"].append(
                    {"action": "register_v2_pool", "pool_id": pool["pool_id"], "tx_hash": txh}
                )

        if "v3" in adapters:
            sec = adapters["v3"]
            addr, tx = _forge_create(
                "src/amm/UniswapV3Adapter.sol:UniswapV3Adapter",
                [sec["router"], sec["factory"]],
                rpc_url=rpc_url,
                signer_args=signer_args,
            )
            adapter_addresses["v3"] = addr
            output["transactions"].append({"action": "deploy_v3_adapter", "contract": addr, "tx_hash": tx})
            for pool in sec["pools"]:
                txh = _cast_send(
                    addr,
                    "setPool(bytes32,address,uint24)",
                    [pool["pool_hash"], pool["pool"], str(pool["fee"])],
                    rpc_url=rpc_url,
                    signer_args=signer_args,
                )
                output["transactions"].append(
                    {"action": "register_v3_pool", "pool_id": pool["pool_id"], "tx_hash": txh}
                )

        if "curve" in adapters:
            sec = adapters["curve"]
            addr, tx = _forge_create(
                "src/amm/CurveAdapter.sol:CurveAdapter",
                [],
                rpc_url=rpc_url,
                signer_args=signer_args,
            )
            adapter_addresses["curve"] = addr
            output["transactions"].append({"action": "deploy_curve_adapter", "contract": addr, "tx_hash": tx})
            for pool in sec["pools"]:
                txh = _cast_send(
                    addr,
                    "setPool(bytes32,address)",
                    [pool["pool_hash"], pool["pool"]],
                    rpc_url=rpc_url,
                    signer_args=signer_args,
                )
                output["transactions"].append(
                    {"action": "register_curve_pool", "pool_id": pool["pool_id"], "tx_hash": txh}
                )

        output["adapter_addresses"] = adapter_addresses
        return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--execute", action="store_true", help="Broadcast transactions (default dry-run)")
    parser.add_argument("--rpc-url", default=os.environ.get("EVM_RPC_URL") or os.environ.get("CLEARNET_EVM_RPC_URL") or "")
    parser.add_argument(
        "--private-key",
        default=os.environ.get("EVM_DEPLOYER_PRIVATE_KEY") or os.environ.get("CLEARNET_EVM_DEPLOYER_PRIVATE_KEY") or "",
    )
    parser.add_argument("--attester", default=os.environ.get("CLEARNET_SETTLEMENT_ATTESTER_ADDRESS") or "")
    parser.add_argument("--chain-id", type=int, default=None)
    parser.add_argument("--config", default="", help="Adapter/pool registry JSON config")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--force", action="store_true", help="Allow overwriting an existing --output file")
    parser.add_argument("--skip-build", action="store_true", help="Skip forge build before broadcast")
    args = parser.parse_args()

    try:
        adapters = load_adapter_config(args.config or None)
        attester = args.attester.strip()
        if not attester:
            attester_key = os.environ.get("CLEARNET_SETTLEMENT_ATTESTER_KEY") or ""
            if attester_key:
                attester = _derive_address(attester_key)
        if not args.execute:
            # Dry-run can still show planned constructor args if attester is supplied/derivable.
            if not attester:
                raise ValueError(
                    "attester required: pass --attester or set CLEARNET_SETTLEMENT_ATTESTER_ADDRESS / CLEARNET_SETTLEMENT_ATTESTER_KEY"
                )
            deployer = None
            if args.private_key:
                deployer = _derive_address(args.private_key)
            plan = build_deployment_plan(attester, adapters, chain_id=args.chain_id, deployer=deployer)
            print(json.dumps(plan, indent=2))
            return

        if not args.rpc_url:
            raise ValueError("--execute requires --rpc-url or EVM_RPC_URL")
        if not args.private_key:
            raise ValueError("--execute requires --private-key or EVM_DEPLOYER_PRIVATE_KEY")
        if not attester:
            raise ValueError(
                "--execute requires --attester or CLEARNET_SETTLEMENT_ATTESTER_ADDRESS / CLEARNET_SETTLEMENT_ATTESTER_KEY"
            )
        out_path = Path(args.output)
        if out_path.exists() and not args.force:
            raise ValueError(f"refusing to overwrite existing deployment record {out_path} (pass --force)")
        result = execute_deployment(
            attester=attester,
            adapters=adapters,
            rpc_url=args.rpc_url,
            private_key=args.private_key,
            chain_id=args.chain_id,
            forge_build=not args.skip_build,
        )
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_path.with_suffix(out_path.suffix + ".tmp")
        tmp.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        tmp.replace(out_path)
        print(json.dumps(result, indent=2))
        print(f"\nDeployment record saved to: {out_path}", file=sys.stderr)
    except (ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
