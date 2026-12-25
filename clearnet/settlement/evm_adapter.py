"""Python ABI calldata encoder for ClearNetSettlement.sol."""

from __future__ import annotations

from eth_abi import encode as abi_encode
from eth_utils import keccak, to_checksum_address
from pydantic import BaseModel

from clearnet.engine.types import BatchProblem, ExecutionPlan
from .eip712 import eip712_intent_digest, resolve_token_address

SETTLE_BATCH_SIGNATURE = (
    "settleBatch("
    "bytes32,"
    "(address,address,address,uint256,uint256,uint256,uint256,bool)[],"
    "bytes[],"
    "(uint256,uint256,uint256)[],"
    "(address,bytes32,address,address,uint256,uint256)[]"
    ")"
)


class SettlementBundle(BaseModel):
    chain_id: int
    verifying_contract: str
    round_id_hash: str
    function_signature: str
    function_selector: str
    calldata_hex: str
    intent_digests: dict[str, str]
    filled_count: int
    amm_legs_count: int


def _default_adapter_address(pool_type: str) -> str:
    return to_checksum_address(keccak(text=f"clearnet:adapter:{pool_type}")[-20:])


def encode_settle_batch_calldata(
    problem: BatchProblem,
    plan: ExecutionPlan,
    adapter_addresses: dict[str, str] | None = None,
) -> SettlementBundle:
    """Encode an ExecutionPlan into ABI calldata for ClearNetSettlement.settleBatch."""
    intent_by_id = {it.intent_id: it for it in problem.intents}
    round_id_hash = keccak(text=problem.round_id)
    selector = keccak(text=SETTLE_BATCH_SIGNATURE)[:4]

    filled_tuples: list[tuple[str, str, str, int, int, int, int, bool]] = []
    signatures: list[bytes] = []
    fills_call: list[tuple[int, int, int]] = []
    digests: dict[str, str] = {}

    for fill in plan.fills:
        it = intent_by_id.get(fill.intent_id)
        if it is None:
            raise ValueError(f"fill references unknown intent_id {fill.intent_id!r}")
        if not it.signer or it.nonce is None or it.deadline is None or not it.signature:
            raise ValueError(f"intent {it.intent_id!r} missing EIP-712 signer/nonce/deadline/signature")

        raw_sig = it.signature[2:] if it.signature.startswith(("0x", "0X")) else it.signature
        sig_bytes = bytes.fromhex(raw_sig)
        if len(sig_bytes) != 65:
            raise ValueError(f"intent {it.intent_id!r} signature must be 65 bytes")

        idx = len(filled_tuples)
        filled_tuples.append(
            (
                to_checksum_address(it.signer),
                resolve_token_address(it.token_in, problem.token_addresses),
                resolve_token_address(it.token_out, problem.token_addresses),
                int(it.amount_in),
                int(it.min_amount_out),
                int(it.nonce),
                int(it.deadline),
                bool(it.allow_partial),
            )
        )
        signatures.append(sig_bytes)
        fills_call.append((idx, int(fill.amount_in_filled), int(fill.amount_out_received)))
        digests[it.intent_id] = "0x" + eip712_intent_digest(
            it,
            chain_id=problem.chain_id,
            verifying_contract=problem.verifying_contract,
            token_addresses=problem.token_addresses,
        ).hex()

    amm_swaps: list[tuple[str, bytes, str, str, int, int]] = []
    for leg in plan.amm_legs:
        if adapter_addresses and leg.pool_type in adapter_addresses:
            adapter = to_checksum_address(adapter_addresses[leg.pool_type])
        else:
            adapter = _default_adapter_address(leg.pool_type)
        amm_swaps.append(
            (
                adapter,
                keccak(text=leg.pool_id),
                resolve_token_address(leg.token_in, problem.token_addresses),
                resolve_token_address(leg.token_out, problem.token_addresses),
                int(leg.amount_in),
                int(leg.expected_amount_out),
            )
        )

    encoded_args = abi_encode(
        [
            "bytes32",
            "(address,address,address,uint256,uint256,uint256,uint256,bool)[]",
            "bytes[]",
            "(uint256,uint256,uint256)[]",
            "(address,bytes32,address,address,uint256,uint256)[]",
        ],
        [
            round_id_hash,
            filled_tuples,
            signatures,
            fills_call,
            amm_swaps,
        ],
    )
    calldata = selector + encoded_args

    return SettlementBundle(
        chain_id=problem.chain_id,
        verifying_contract=to_checksum_address(problem.verifying_contract),
        round_id_hash="0x" + round_id_hash.hex(),
        function_signature=SETTLE_BATCH_SIGNATURE,
        function_selector="0x" + selector.hex(),
        calldata_hex="0x" + calldata.hex(),
        intent_digests=digests,
        filled_count=len(fills_call),
        amm_legs_count=len(amm_swaps),
    )
