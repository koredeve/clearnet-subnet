"""Tests for the ClearNetSettlement/AMM adapter deployment planner and config validation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from eth_utils import keccak, to_checksum_address

ROOT = Path(__file__).resolve().parent.parent
# Ensure the repository root is importable when pytest runs as a console script (CI).
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.deploy_settlement import (  # noqa: E402
    build_deployment_plan,
    load_adapter_config,
    normalize_adapter_config,
)

V2_ROUTER = "0x7a250d5630B4cF539739dF2C5dAcb4c659F2488D"
V2_FACTORY = "0x5C69bEe701ef814a2B6a3EDD4B1652CB9cc5aA6f"
V3_ROUTER = "0xE592427A0AEce92De3Edee1F18E0157C05861564"
V3_FACTORY = "0x1F98431c8aD98523631AE4a59f267346ea31F984"
CURVE_POOL = "0xbEbc44782C7dB0a1A60Cb6fe97d0b483032FF1C7"
ATTESTER = "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"


def _config() -> dict:
    return {
        "adapters": {
            "v2": {
                "router": V2_ROUTER,
                "factory": V2_FACTORY,
                "pools": {"v2_weth_usdc": "0x" + "11" * 20},
            },
            "v3": {
                "router": V3_ROUTER,
                "factory": V3_FACTORY,
                "pools": {"v3_weth_usdc_5": {"pool": "0x" + "22" * 20, "fee": 500}},
            },
            "curve": {"pools": {"curve_3pool": CURVE_POOL}},
        }
    }


def test_deploy_adapter_config_validation_and_plan(tmp_path: Path):
    cfg_path = tmp_path / "adapters.json"
    cfg_path.write_text(json.dumps(_config()), encoding="utf-8")
    adapters = load_adapter_config(cfg_path)

    assert adapters["v2"]["router"] == to_checksum_address(V2_ROUTER)
    assert adapters["v2"]["pools"][0]["pool_hash"] == "0x" + keccak(text="v2_weth_usdc").hex()
    assert adapters["v3"]["pools"][0]["fee"] == 500
    assert adapters["curve"]["pools"][0]["pool"] == to_checksum_address(CURVE_POOL)

    plan = build_deployment_plan(ATTESTER, adapters, chain_id=1, deployer=ATTESTER)
    assert plan["mode"] == "dry-run"
    assert plan["contracts"]["settlement"]["constructor_args"] == [to_checksum_address(ATTESTER)]
    assert plan["contracts"]["uniswap_v2_adapter"]["constructor_args"] == [
        to_checksum_address(V2_ROUTER),
        to_checksum_address(V2_FACTORY),
    ]
    assert plan["contracts"]["uniswap_v3_adapter"]["constructor_args"] == [
        to_checksum_address(V3_ROUTER),
        to_checksum_address(V3_FACTORY),
    ]
    assert plan["contracts"]["curve_adapter"]["constructor_args"] == []
    assert plan["transactions"] == []

    with pytest.raises(ValueError, match="unknown adapter sections"):
        normalize_adapter_config({"sushiswap": {}})
    bad_fee = _config()
    bad_fee["adapters"]["v3"]["pools"]["v3_weth_usdc_5"]["fee"] = 0x1000000
    with pytest.raises(ValueError, match="uint24"):
        normalize_adapter_config(bad_fee)
    bad_addr = _config()
    bad_addr["adapters"]["v2"]["pools"]["v2_weth_usdc"] = "not-an-address"
    with pytest.raises(ValueError, match="valid 20-byte address"):
        normalize_adapter_config(bad_addr)
    with pytest.raises(ValueError, match="adapter config file not found"):
        load_adapter_config(tmp_path / "missing.json")


def test_deploy_settlement_cli_dry_run_emits_plan(tmp_path: Path):
    cfg_path = tmp_path / "adapters.json"
    cfg_path.write_text(json.dumps(_config()), encoding="utf-8")
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            str(ROOT / "scripts" / "deploy_settlement.py"),
            "--attester",
            ATTESTER,
            "--chain-id",
            "1",
            "--config",
            str(cfg_path),
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    plan = json.loads(proc.stdout)
    assert plan["mode"] == "dry-run"
    assert plan["attester"] == to_checksum_address(ATTESTER)
    assert set(plan["adapters"]) == {"v2", "v3", "curve"}
    assert not (ROOT / "data" / "settlement_deployment.json").exists()


def _foundry_bin(name: str) -> str | None:
    import shutil

    found = shutil.which(name)
    if found:
        return found
    fallback = Path.home() / ".foundry" / "bin" / name
    return str(fallback) if fallback.exists() else None


def _free_port() -> int:
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_deploy_settlement_execute_against_local_anvil(tmp_path: Path):
    """End-to-end broadcast smoke test of scripts/deploy_settlement.py (skipped without Foundry)."""
    import re
    import socket
    import time

    forge = _foundry_bin("forge")
    anvil = _foundry_bin("anvil")
    cast = _foundry_bin("cast")
    if not (forge and anvil and cast):
        pytest.skip("Foundry (forge/anvil/cast) not installed")

    deployer_pk = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
    port = _free_port()
    proc = subprocess.Popen(
        [anvil, "--port", str(port), "--silent"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    rpc = f"http://127.0.0.1:{port}"
    try:
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("anvil did not start listening")

        def create(source: str, *args: str) -> str:
            cmd = [forge, "create", "--broadcast", "--rpc-url", rpc, "--private-key", deployer_pk, source]
            if args:
                cmd.extend(["--constructor-args", *args])
            out = subprocess.check_output(cmd, cwd=ROOT / "contracts", text=True)
            match = re.search(r"Deployed to:\s*(0x[0-9a-fA-F]{40})", out)
            assert match, out
            return match.group(1)

        v2_factory = create("test/AmmAdapters.t.sol:MockV2Factory")
        v2_router = create("test/AmmAdapters.t.sol:MockV2Router", v2_factory)
        v2_pair = create("test/AmmAdapters.t.sol:MockPair")
        v3_factory = create("test/AmmAdapters.t.sol:MockV3Factory")
        v3_router = create("test/AmmAdapters.t.sol:MockV3Router", v3_factory)
        v3_pool = create("test/AmmAdapters.t.sol:MockPair")
        curve_pool = create("test/AmmAdapters.t.sol:MockPair")

        cfg_path = tmp_path / "adapters.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "adapters": {
                        "v2": {"router": v2_router, "factory": v2_factory, "pools": {"v2_weth_usdc": v2_pair}},
                        "v3": {
                            "router": v3_router,
                            "factory": v3_factory,
                            "pools": {"v3_weth_usdc_5": {"pool": v3_pool, "fee": 500}},
                        },
                        "curve": {"pools": {"curve_3pool": curve_pool}},
                    }
                }
            ),
            encoding="utf-8",
        )
        out_path = tmp_path / "settlement_deployment.json"
        env = dict(
            os.environ,
            EVM_RPC_URL=rpc,
            EVM_DEPLOYER_PRIVATE_KEY=deployer_pk,
            PYTHONDONTWRITEBYTECODE="1",
        )
        cmd = [
            sys.executable,
            "-B",
            str(ROOT / "scripts" / "deploy_settlement.py"),
            "--execute",
            "--attester",
            ATTESTER,
            "--config",
            str(cfg_path),
            "--output",
            str(out_path),
        ]
        script = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, check=False)
        assert script.returncode == 0, script.stderr
        result = json.loads(out_path.read_text(encoding="utf-8"))
        assert result["mode"] == "execute"
        assert set(result["adapter_addresses"]) == {"v2", "v3", "curve"}
        assert len(result["transactions"]) == 7
        assert all(tx["tx_hash"].startswith("0x") for tx in result["transactions"])

        def call(contract: str, signature: str, *args: str) -> list[str]:
            out = subprocess.check_output(
                [cast, "call", "--rpc-url", rpc, contract, signature, *args], text=True
            )
            return [line.strip() for line in out.splitlines() if line.strip()]

        assert call(result["settlement"], "attester()(address)")[0].lower() == ATTESTER.lower()
        v2_hash = "0x" + keccak(text="v2_weth_usdc").hex()
        assert call(result["adapter_addresses"]["v2"], "poolByHash(bytes32)(address)", v2_hash)[0].lower() == v2_pair.lower()
        v3_hash = "0x" + keccak(text="v3_weth_usdc_5").hex()
        v3_config = call(result["adapter_addresses"]["v3"], "poolConfig(bytes32)(address,uint24)", v3_hash)
        assert v3_config[0].lower() == v3_pool.lower()
        assert int(v3_config[1]) == 500
        curve_hash = "0x" + keccak(text="curve_3pool").hex()
        assert call(result["adapter_addresses"]["curve"], "poolByHash(bytes32)(address)", curve_hash)[0].lower() == curve_pool.lower()

        # Existing deployment records are never overwritten without --force.
        retry = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, check=False)
        assert retry.returncode == 1
        assert "refusing to overwrite existing deployment record" in retry.stderr
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
