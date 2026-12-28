#!/usr/bin/env python3
"""Read-only verifier for the live Arbitrum Sepolia ClearNet settlement proof.

Checks the recorded deployment and attested settleBatch transaction against:
- the submitted public proof/deployment artifacts and EIP-712 signatures;
- Arbitrum Sepolia JSON-RPC receipts, calldata, logs and contract state;
- historical ERC-20 balances before settlement, after settlement, and after rescue.

It never signs, broadcasts, or rewrites any artifact and never reads private keys.
Run with `--offline` to validate only the local bundle, digest and signatures.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import urllib.request
from typing import Any

from eth_abi import decode as abi_decode, encode as abi_encode
from eth_account import Account
from eth_account.messages import encode_typed_data
from eth_utils import keccak, to_checksum_address

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clearnet.settlement.eip712 import (
    EIP712_DOMAIN_NAME,
    EIP712_DOMAIN_VERSION,
    EIP712_INTENT_TYPES,
)
from clearnet.settlement.evm_adapter import recover_address, settlement_approval_digest

PROOF_PATH = ROOT / "data" / "arbitrum_sepolia_settlement_proof.json"
DEPLOYMENT_PATH = ROOT / "data" / "arbitrum_sepolia_settlement_deployment.json"

BATCH_SETTLED_TOPIC = "0x" + keccak(text="BatchSettled(bytes32,bytes32,uint256,uint256)").hex()
INTENT_SETTLED_TOPIC = "0x" + keccak(
    text="IntentSettled(bytes32,address,address,address,uint256,uint256,uint256)"
).hex()
TOKEN_RESCUED_TOPIC = "0x" + keccak(text="TokenRescued(address,address,uint256)").hex()

SETTLE_BATCH_TYPES = [
    "bytes32",
    "(address,address,address,uint256,uint256,uint256,uint256,bool)[]",
    "bytes[]",
    "(uint256,uint256,uint256)[]",
    "(address,bytes32,address,address,uint256,uint256)[]",
    "bytes",
]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _hex_int(value: Any) -> int:
    if isinstance(value, str):
        return int(value, 16) if value.startswith(("0x", "0X")) else int(value)
    return int(value)


def _selector(signature: str) -> str:
    return "0x" + keccak(text=signature)[:4].hex()


def rpc(rpc_url: str, method: str, params: list[Any]) -> Any:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
    request = urllib.request.Request(
        rpc_url,
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": "clearnet-settlement-proof-verifier/1.0"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if payload.get("error"):
        raise RuntimeError(f"RPC {method} error: {payload['error']}")
    return payload["result"]


def eth_call(rpc_url: str, to: str, data: str, block: str = "latest") -> str:
    return rpc(rpc_url, "eth_call", [{"to": to, "data": data}, block])


def call_address(rpc_url: str, to: str, signature: str) -> str:
    raw = eth_call(rpc_url, to, _selector(signature))
    return to_checksum_address(abi_decode(["address"], bytes.fromhex(raw[2:]))[0])


def erc20_balance(rpc_url: str, token: str, holder: str, block_number: int | None = None) -> int:
    data = _selector("balanceOf(address)") + abi_encode(["address"], [holder]).hex()
    block = hex(block_number) if block_number is not None else "latest"
    raw = eth_call(rpc_url, token, data, block)
    return int(abi_decode(["uint256"], bytes.fromhex(raw[2:]))[0])


def _decode_bundle(proof: dict[str, Any]) -> dict[str, Any]:
    bundle = proof["bundle"]
    calldata_hex = bundle["calldata_hex"]
    _require(calldata_hex.startswith("0x") and len(calldata_hex) > 10, "bundle calldata missing")
    calldata = bytes.fromhex(calldata_hex[2:])
    expected_selector = _selector(bundle["function_signature"])
    _require(
        "0x" + calldata[:4].hex() == expected_selector == bundle["function_selector"],
        "bundle function selector mismatch",
    )
    round_id_hash, intents, signatures, fills, swaps, attestation = abi_decode(SETTLE_BATCH_TYPES, calldata[4:])
    return {
        "round_id_hash": bytes(round_id_hash),
        "intents": [tuple(row) for row in intents],
        "signatures": [bytes(sig) for sig in signatures],
        "fills": [(int(row[0]), int(row[1]), int(row[2])) for row in fills],
        "swaps": [
            (
                to_checksum_address(row[0]),
                bytes(row[1]),
                to_checksum_address(row[2]),
                to_checksum_address(row[3]),
                int(row[4]),
                int(row[5]),
            )
            for row in swaps
        ],
        "attestation": bytes(attestation),
    }


def _intent_typed_data(row: tuple[Any, ...], chain_id: int, verifying_contract: str):
    domain_data = {
        "name": EIP712_DOMAIN_NAME,
        "version": EIP712_DOMAIN_VERSION,
        "chainId": int(chain_id),
        "verifyingContract": to_checksum_address(verifying_contract),
    }
    message_data = {
        "signer": to_checksum_address(row[0]),
        "tokenIn": to_checksum_address(row[1]),
        "tokenOut": to_checksum_address(row[2]),
        "amountIn": int(row[3]),
        "minAmountOut": int(row[4]),
        "nonce": int(row[5]),
        "deadline": int(row[6]),
        "allowPartial": bool(row[7]),
    }
    return encode_typed_data(
        domain_data=domain_data,
        message_types=EIP712_INTENT_TYPES,
        message_data=message_data,
    )


def verify_local(proof: dict[str, Any], deployment: dict[str, Any]) -> dict[str, Any]:
    """Verify artifact consistency and all EIP-712 signatures without network access."""
    chain_id = int(proof["chain_id"])
    settlement = to_checksum_address(proof["settlement_contract"])
    attester = to_checksum_address(proof["attester"])
    bundle = proof["bundle"]
    adapter = proof["adapter"]

    # Deployment record consistency.
    _require(int(deployment["chain_id"]) == chain_id, "deployment chain_id mismatch")
    _require(int(deployment["rpc_url_chain_id"]) == chain_id, "deployment rpc chain_id mismatch")
    _require(to_checksum_address(deployment["settlement"]) == settlement, "deployment settlement mismatch")
    _require(to_checksum_address(deployment["deployer"]) == to_checksum_address(proof["deployer"]), "deployer mismatch")
    _require(to_checksum_address(deployment["attester"]) == attester, "deployment attester mismatch")
    _require(
        to_checksum_address(deployment["adapter_addresses"]["v3"]) == to_checksum_address(adapter["address"]),
        "deployment v3 adapter mismatch",
    )
    dep_v3 = deployment["adapters"]["v3"]
    _require(to_checksum_address(dep_v3["router"]) == to_checksum_address(adapter["router"]), "router mismatch")
    _require(to_checksum_address(dep_v3["factory"]) == to_checksum_address(adapter["factory"]), "factory mismatch")
    _require(len(dep_v3["pools"]) == 1, "expected one registered v3 pool")
    dep_pool = dep_v3["pools"][0]
    _require(dep_pool["pool_id"] == adapter["pool_id"], "pool_id mismatch")
    _require(dep_pool["pool_hash"].lower() == adapter["pool_hash"].lower(), "pool_hash mismatch")
    _require(to_checksum_address(dep_pool["pool"]) == to_checksum_address(adapter["pool"]), "pool address mismatch")
    _require(int(dep_pool["fee"]) == int(adapter["fee"]), "pool fee mismatch")
    _require(
        [x["tx_hash"] for x in deployment["transactions"]] == proof["deployment_tx_hashes"],
        "deployment transaction list mismatch",
    )
    _require(
        int(proof["settlement_tx"]["block_number"]) > 0,
        "settlement block number missing",
    )

    decoded = _decode_bundle(proof)
    round_id_hash = decoded["round_id_hash"]
    round_id_hex = "0x" + round_id_hash.hex()
    _require("0x" + keccak(text=proof["round_id"]).hex() == round_id_hex, "round_id_hash does not match round_id")
    _require(round_id_hex == proof["round_id_hash"].lower(), "proof round_id_hash mismatch")
    _require(round_id_hex == bundle["round_id_hash"].lower(), "bundle round_id_hash mismatch")

    intents = decoded["intents"]
    fills = decoded["fills"]
    swaps = decoded["swaps"]
    signatures = decoded["signatures"]
    attestation = decoded["attestation"]
    _require(len(intents) == len(signatures) == 1, "proof expected exactly one signed intent")
    _require(len(fills) == 1 and len(swaps) == 1, "proof expected exactly one fill and one AMM leg")
    _require(bundle["filled_count"] == len(fills), "filled_count mismatch")
    _require(bundle["amm_legs_count"] == len(swaps), "amm_legs_count mismatch")
    _require(int(bundle["chain_id"]) == chain_id, "bundle chain_id mismatch")
    _require(to_checksum_address(bundle["verifying_contract"]) == settlement, "bundle verifying_contract mismatch")
    _require(to_checksum_address(bundle["attester"]) == attester, "bundle attester mismatch")

    expected_attestation = "0x" + attestation.hex()
    _require(proof["attestation"].lower() == expected_attestation, "proof attestation mismatch")
    _require(bundle["attestation_hex"].lower() == expected_attestation, "bundle attestation mismatch")

    digest = settlement_approval_digest(round_id_hash, intents, fills, swaps, chain_id, settlement)
    _require("0x" + digest.hex() == proof["settlement_digest"].lower(), "settlement digest mismatch")
    _require("0x" + digest.hex() == bundle["settlement_digest"].lower(), "bundle settlement digest mismatch")
    recovered_attester = recover_address(digest, attestation)
    _require(recovered_attester == attester, f"attester signature recovers {recovered_attester}, not {attester}")

    intent = intents[0]
    fill = fills[0]
    swap = swaps[0]
    for idx, row in enumerate(intents):
        sig = signatures[idx]
        _require(len(sig) == 65, "intent signature must be 65 bytes")
        typed = _intent_typed_data(row, chain_id, settlement)
        digest_intent = keccak(b"\x19\x01" + typed.header + typed.body)
        recovered = Account.recover_message(typed, signature=sig)
        _require(
            to_checksum_address(recovered) == to_checksum_address(row[0]),
            f"intent {idx} signature does not recover its signer",
        )
        intent_ids = list(bundle.get("intent_digests", {}).keys())
        if idx < len(intent_ids):
            _require(
                bundle["intent_digests"][intent_ids[idx]].lower() == "0x" + digest_intent.hex(),
                f"intent digest {intent_ids[idx]} mismatch",
            )

    _require(fill[0] == 0, "fill must reference intent index 0")
    _require(0 < fill[1] <= int(intent[3]), "fill amount_in_filled outside intent amount")
    _require(fill[2] <= swap[5], "fill output exceeds AMM expected output")
    _require(swap[0] == to_checksum_address(adapter["address"]), "swap adapter mismatch")
    _require(swap[1].hex() == keccak(text=adapter["pool_id"]).hex(), "swap pool hash mismatch")
    _require(swap[1].hex() == adapter["pool_hash"][2:].lower(), "adapter pool hash mismatch")
    _require(swap[2] == to_checksum_address(proof["tokens"]["WETH"]), "swap tokenIn mismatch")
    _require(swap[3] == to_checksum_address(proof["tokens"]["USDC"]), "swap tokenOut mismatch")
    _require(swap[4] == fill[1] == int(proof["amount_in_weth"]), "swap/fill amountIn mismatch")
    _require(swap[5] == fill[2] == int(proof["expected_amount_out"]), "swap/fill expected output mismatch")
    _require(to_checksum_address(intent[0]) == to_checksum_address(proof["intent_user"]), "intent signer mismatch")
    _require(to_checksum_address(intent[1]) == to_checksum_address(proof["tokens"]["WETH"]), "intent tokenIn mismatch")
    _require(to_checksum_address(intent[2]) == to_checksum_address(proof["tokens"]["USDC"]), "intent tokenOut mismatch")
    _require(int(intent[3]) == int(proof["amount_in_weth"]), "intent amount_in mismatch")
    _require(int(intent[4]) == int(proof["min_amount_out"]), "intent min_amount_out mismatch")
    _require(int(intent[5]) == int(proof["intent_nonce"]), "intent nonce mismatch")
    _require(int(intent[6]) == int(proof["intent_deadline"]), "intent deadline mismatch")
    _require(bool(intent[7]) is False, "proof intent should not be partial")
    _require(int(proof["min_amount_out"]) <= int(proof["expected_amount_out"]), "min output exceeds expected output")
    _require(int(proof["router_quote_usdc_raw"]) >= int(proof["expected_amount_out"]), "quote below expected output")

    post_mid = proof["balance_checks"]["post_settle_before_rescue"]
    post_final = proof["balance_checks"]["post_rescue"]
    pre = proof["balance_checks"]["pre"]
    reserve_fee = int(post_mid["settlement_usdc"])
    _require(reserve_fee > 0, "expected positive settlement surplus/reserve before rescue")
    _require(post_mid["settlement_weth"] == 0, "settlement WETH not fully used")
    _require(post_mid["user_weth"] == 0, "user WETH not fully used")
    _require(post_mid["user_usdc"] == fill[2], "user received amount mismatch")
    _require(post_final["settlement_usdc"] == 0 and post_final["settlement_weth"] == 0, "post-rescue residual")
    _require(post_final["user_usdc"] == post_mid["user_usdc"] + reserve_fee, "rescue amount mismatch")
    _require(post_final["user_weth"] == 0, "post-rescue user WETH mismatch")
    _require(pre["user_weth"] == fill[1] and pre["user_usdc"] == 0, "pre balance mismatch")
    _require(pre["settlement_weth"] == 0 and pre["settlement_usdc"] == 0, "pre settlement balance mismatch")

    return {
        "decoded": decoded,
        "settlement": settlement,
        "attester": attester,
        "adapter": adapter,
        "intent": intent,
        "fill": fill,
        "swap": swap,
        "reserve_fee_usdc_raw": reserve_fee,
    }


def verify_online(proof: dict[str, Any], deployment: dict[str, Any], local: dict[str, Any], rpc_url: str) -> dict[str, Any]:
    chain_id = int(proof["chain_id"])
    settlement = local["settlement"]
    attester = local["attester"]
    adapter = local["adapter"]
    bundle = proof["bundle"]
    intent = local["intent"]
    fill = local["fill"]
    swap = local["swap"]
    tokens = {name: to_checksum_address(addr) for name, addr in proof["tokens"].items()}

    on_chain_chain_id = _hex_int(rpc(rpc_url, "eth_chainId", []))
    _require(on_chain_chain_id == chain_id, f"RPC chain id {on_chain_chain_id} != proof {chain_id}")

    # Deployment and pool registration transactions.
    deployment_receipts: list[dict[str, Any]] = []
    for item in deployment["transactions"]:
        tx_hash = item["tx_hash"]
        receipt = rpc(rpc_url, "eth_getTransactionReceipt", [tx_hash])
        _require(receipt is not None and _hex_int(receipt["status"]) == 1, f"deployment tx failed: {tx_hash}")
        if str(item["action"]).startswith("deploy_"):
            _require(
                to_checksum_address(receipt["contractAddress"]) == to_checksum_address(item["contract"]),
                f"deployed contract mismatch for {tx_hash}",
            )
        deployment_receipts.append(
            {
                "action": item["action"],
                "tx_hash": tx_hash,
                "block_number": _hex_int(receipt["blockNumber"]),
                "status": "0x1",
            }
        )
    for address in (settlement, to_checksum_address(adapter["address"])):
        code = rpc(rpc_url, "eth_getCode", [address, "latest"])
        _require(isinstance(code, str) and len(code) > 2, f"no contract code at {address}")

    _require(call_address(rpc_url, settlement, "attester()") == attester, "on-chain attester mismatch")
    _require(call_address(rpc_url, settlement, "owner()") == to_checksum_address(proof["deployer"]), "on-chain owner mismatch")
    _require(call_address(rpc_url, adapter["address"], "router()") == to_checksum_address(adapter["router"]), "adapter router mismatch")
    _require(call_address(rpc_url, adapter["address"], "factory()") == to_checksum_address(adapter["factory"]), "adapter factory mismatch")
    pool_cfg_raw = eth_call(
        rpc_url,
        adapter["address"],
        _selector("poolConfig(bytes32)") + abi_encode(["bytes32"], [bytes.fromhex(adapter["pool_hash"][2:])]).hex(),
    )
    onchain_pool, onchain_fee = abi_decode(["address", "uint24"], bytes.fromhex(pool_cfg_raw[2:]))
    _require(to_checksum_address(onchain_pool) == to_checksum_address(adapter["pool"]), "on-chain pool config mismatch")
    _require(int(onchain_fee) == int(adapter["fee"]), "on-chain pool fee mismatch")

    # Settlement transaction calldata, receipt, block and events.
    settle_hash = proof["settlement_tx"]["hash"]
    settle_tx = rpc(rpc_url, "eth_getTransactionByHash", [settle_hash])
    settle_receipt = rpc(rpc_url, "eth_getTransactionReceipt", [settle_hash])
    _require(settle_tx is not None and settle_receipt is not None, "settlement tx not found")
    _require(to_checksum_address(settle_tx["to"]) == settlement, "settlement tx `to` mismatch")
    _require(to_checksum_address(settle_tx["from"]) == to_checksum_address(proof["deployer"]), "settlement tx `from` mismatch")
    _require(settle_tx["input"].lower() == bundle["calldata_hex"].lower(), "on-chain calldata differs from proof bundle")
    _require(_hex_int(settle_receipt["status"]) == 1, "settlement tx reverted")
    settle_block = _hex_int(settle_receipt["blockNumber"])
    _require(settle_block == int(proof["settlement_tx"]["block_number"]), "settlement block mismatch")
    settle_block_data = rpc(rpc_url, "eth_getBlockByNumber", [hex(settle_block), False])
    block_timestamp = _hex_int(settle_block_data["timestamp"])
    _require(int(intent[6]) >= block_timestamp, "intent was expired at settlement block")

    batch_logs = [
        log for log in settle_receipt["logs"]
        if to_checksum_address(log["address"]) == settlement
        and log["topics"]
        and log["topics"][0].lower() == BATCH_SETTLED_TOPIC
    ]
    _require(len(batch_logs) == 1, "expected one BatchSettled log")
    batch_log = batch_logs[0]
    _require(len(batch_log["topics"]) == 3, "BatchSettled topic count mismatch")
    _require(batch_log["topics"][1].lower() == proof["round_id_hash"].lower(), "BatchSettled roundIdHash mismatch")
    _require(batch_log["topics"][2].lower() == proof["settlement_digest"].lower(), "BatchSettled digest mismatch")
    fills_count, swaps_count = abi_decode(["uint256", "uint256"], bytes.fromhex(batch_log["data"][2:]))
    _require(int(fills_count) == len(local["decoded"]["fills"]), "BatchSettled fills count mismatch")
    _require(int(swaps_count) == len(local["decoded"]["swaps"]), "BatchSettled swaps count mismatch")

    intent_logs = [
        log for log in settle_receipt["logs"]
        if to_checksum_address(log["address"]) == settlement
        and log["topics"]
        and log["topics"][0].lower() == INTENT_SETTLED_TOPIC
    ]
    _require(len(intent_logs) == len(local["decoded"]["fills"]), "IntentSettled log count mismatch")
    for log in intent_logs:
        _require(log["topics"][1].lower() == proof["round_id_hash"].lower(), "IntentSettled roundIdHash mismatch")
        _require("0x" + log["topics"][2][-40:].lower() == to_checksum_address(intent[0]).lower(), "IntentSettled signer mismatch")
        _require("0x" + log["topics"][3][-40:].lower() == to_checksum_address(intent[1]).lower(), "IntentSettled tokenIn mismatch")
        token_out, amount_in_filled, amount_out_received, nonce = abi_decode(
            ["address", "uint256", "uint256", "uint256"],
            bytes.fromhex(log["data"][2:]),
        )
        _require(to_checksum_address(token_out) == to_checksum_address(intent[2]), "IntentSettled tokenOut mismatch")
        _require(int(amount_in_filled) == fill[1] and int(amount_out_received) == fill[2], "IntentSettled amounts mismatch")
        _require(int(nonce) == int(intent[5]), "IntentSettled nonce mismatch")

    nonce_raw = eth_call(
        rpc_url,
        settlement,
        _selector("usedNonces(address,uint256)") + abi_encode(["address", "uint256"], [intent[0], int(intent[5])]).hex(),
    )
    _require(bool(abi_decode(["bool"], bytes.fromhex(nonce_raw[2:]))[0]) is True, "intent nonce not marked used on-chain")

    # Rescue transaction and TokenRescued event.
    rescue_hash = proof.get("rescue_tx_hash")
    rescue_block = settle_block
    if rescue_hash:
        rescue_tx = rpc(rpc_url, "eth_getTransactionByHash", [rescue_hash])
        rescue_receipt = rpc(rpc_url, "eth_getTransactionReceipt", [rescue_hash])
        _require(rescue_tx is not None and rescue_receipt is not None, "rescue tx not found")
        _require(to_checksum_address(rescue_tx["to"]) == settlement, "rescue tx `to` mismatch")
        _require(_hex_int(rescue_receipt["status"]) == 1, "rescue tx reverted")
        rescue_block = _hex_int(rescue_receipt["blockNumber"])
        rescued_logs = [
            log for log in rescue_receipt["logs"]
            if to_checksum_address(log["address"]) == settlement
            and log["topics"]
            and log["topics"][0].lower() == TOKEN_RESCUED_TOPIC
        ]
        _require(len(rescued_logs) == 1, "expected one TokenRescued log")
        rescued_log = rescued_logs[0]
        _require(len(rescued_log["topics"]) == 3, "TokenRescued topic count mismatch")
        _require("0x" + rescued_log["topics"][1][-40:].lower() == tokens["USDC"].lower(), "rescued token mismatch")
        _require("0x" + rescued_log["topics"][2][-40:].lower() == to_checksum_address(proof["intent_user"]).lower(), "rescued recipient mismatch")
        rescued_amount = int(abi_decode(["uint256"], bytes.fromhex(rescued_log["data"][2:]))[0])
        _require(rescued_amount == local["reserve_fee_usdc_raw"], "rescued amount mismatch")

    sweep_hash = proof.get("ephemeral_user_eth_sweep_tx_hash")
    if sweep_hash:
        sweep_tx = rpc(rpc_url, "eth_getTransactionByHash", [sweep_hash])
        sweep_receipt = rpc(rpc_url, "eth_getTransactionReceipt", [sweep_hash])
        _require(sweep_tx is not None and sweep_receipt is not None, "native ETH sweep tx not found")
        _require(to_checksum_address(sweep_tx["to"]) == to_checksum_address(proof["deployer"]), "sweep tx recipient mismatch")
        _require(_hex_int(sweep_receipt["status"]) == 1, "native ETH sweep tx failed")

    # Historical token balances at pre-settlement, settlement, and post-rescue blocks.
    user = to_checksum_address(proof["intent_user"])
    def snapshot(block_number: int) -> dict[str, int]:
        return {
            "user_weth": erc20_balance(rpc_url, tokens["WETH"], user, block_number),
            "user_usdc": erc20_balance(rpc_url, tokens["USDC"], user, block_number),
            "settlement_weth": erc20_balance(rpc_url, tokens["WETH"], settlement, block_number),
            "settlement_usdc": erc20_balance(rpc_url, tokens["USDC"], settlement, block_number),
        }

    _require(settle_block > 0, "no pre-settlement block")
    snapshots = {
        "pre": snapshot(settle_block - 1),
        "post_settle_before_rescue": snapshot(settle_block),
        "post_rescue": snapshot(rescue_block),
    }
    for key, observed in snapshots.items():
        expected = {k: int(v) for k, v in proof["balance_checks"][key].items()}
        _require(observed == expected, f"historical {key} balances differ: observed={observed} proof={expected}")

    return {
        "rpc_chain_id": on_chain_chain_id,
        "latest_block": _hex_int(rpc(rpc_url, "eth_blockNumber", [])),
        "on_chain_attester": call_address(rpc_url, settlement, "attester()"),
        "on_chain_pool_config": {"pool": to_checksum_address(onchain_pool), "fee": int(onchain_fee)},
        "deployment_receipts": deployment_receipts,
        "settlement_block": settle_block,
        "settlement_block_timestamp": block_timestamp,
        "settlement_tx_calldata_matches_bundle": True,
        "batch_settled_event": {
            "round_id_hash": batch_log["topics"][1],
            "settlement_digest": batch_log["topics"][2],
            "fills_count": int(fills_count),
            "amm_swaps_count": int(swaps_count),
        },
        "intent_logs_verified": len(intent_logs),
        "intent_nonce_used_on_chain": True,
        "rescue_block": rescue_block,
        "historical_balances": snapshots,
        "native_sweep_tx_verified": bool(sweep_hash),
    }


def _display_path(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--proof", type=Path, default=PROOF_PATH)
    parser.add_argument("--deployment", type=Path, default=DEPLOYMENT_PATH)
    parser.add_argument("--rpc-url", default="", help="Override RPC URL recorded in the proof")
    parser.add_argument("--offline", action="store_true", help="Skip all JSON-RPC checks")
    args = parser.parse_args()

    proof = json.loads(args.proof.read_text(encoding="utf-8"))
    deployment = json.loads(args.deployment.read_text(encoding="utf-8"))
    local = verify_local(proof, deployment)

    report: dict[str, Any] = {
        "artifact": _display_path(args.proof),
        "local_bundle": {
            "chain_id": int(proof["chain_id"]),
            "network": proof["network"],
            "settlement_contract": local["settlement"],
            "attester": local["attester"],
            "adapter": local["adapter"]["address"],
            "round_id": proof["round_id"],
            "round_id_hash": proof["round_id_hash"],
            "settlement_digest": proof["settlement_digest"],
            "attester_signature_valid": True,
            "intent_signatures_valid": len(local["decoded"]["intents"]),
            "calldata_selector": proof["bundle"]["function_selector"],
            "attested_fills_count": len(local["decoded"]["fills"]),
            "attested_amm_swaps_count": len(local["decoded"]["swaps"]),
            "amount_in_weth": int(proof["amount_in_weth"]),
            "expected_amount_out_usdc_raw": int(proof["expected_amount_out"]),
        },
    }
    if not args.offline:
        rpc_url = args.rpc_url or proof["rpc_url"]
        report["online_verification"] = verify_online(proof, deployment, local, rpc_url)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
