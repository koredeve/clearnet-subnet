"""Python ABI calldata encoder and EIP-712 settlement attestation helpers for ClearNetSettlement.sol."""

from __future__ import annotations

from eth_abi import encode as abi_encode
from eth_keys import keys
from eth_utils import keccak, to_checksum_address
from pydantic import BaseModel

from clearnet.engine.types import BatchProblem, ExecutionPlan
from .eip712 import EIP712_DOMAIN_NAME, EIP712_DOMAIN_VERSION, eip712_intent_digest, resolve_token_address

SETTLE_BATCH_SIGNATURE = (
    "settleBatch("
    "bytes32,"
    "(address,address,address,uint256,uint256,uint256,uint256,bool)[],"
    "bytes[],"
    "(uint256,uint256,uint256)[],"
    "(address,bytes32,address,address,uint256,uint256)[],"
    "bytes"
    ")"
)

DOMAIN_TYPEHASH = keccak(text="EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)")
NAME_HASH = keccak(text=EIP712_DOMAIN_NAME)
VERSION_HASH = keccak(text=EIP712_DOMAIN_VERSION)
SETTLEMENT_APPROVAL_TYPEHASH = keccak(
    text="SettlementApproval(bytes32 roundIdHash,bytes32 intentsHash,bytes32 fillsHash,bytes32 ammSwapsHash)"
)
INTENTS_HASH_SEED = keccak(text="ClearNetSettlement.Intents.v1")
FILLS_HASH_SEED = keccak(text="ClearNetSettlement.Fills.v1")
SWAPS_HASH_SEED = keccak(text="ClearNetSettlement.Swaps.v1")

INTENTS_HASH_ABI_TYPES = [
    "bytes32",
    "uint256",
    "address",
    "address",
    "address",
    "uint256",
    "uint256",
    "uint256",
    "uint256",
    "bool",
]
FILLS_HASH_ABI_TYPES = ["bytes32", "uint256", "uint256", "uint256", "uint256"]
SWAPS_HASH_ABI_TYPES = [
    "bytes32",
    "uint256",
    "address",
    "bytes32",
    "address",
    "address",
    "uint256",
    "uint256",
]


class SettlementBundle(BaseModel):
    chain_id: int
    verifying_contract: str
    round_id_hash: str
    attester: str
    settlement_digest: str
    attestation_hex: str
    function_signature: str
    function_selector: str
    calldata_hex: str
    intent_digests: dict[str, str]
    filled_count: int
    amm_legs_count: int


def hash_intents(filled_tuples: list[tuple[str, str, str, int, int, int, int, bool]]) -> bytes:
    """Match ClearNetSettlement.hashIntents sequential abi.encode hash chain."""
    h = INTENTS_HASH_SEED
    for i, tup in enumerate(filled_tuples):
        signer, token_in, token_out, amount_in, min_out, nonce, deadline, allow_partial = tup
        h = keccak(
            abi_encode(
                INTENTS_HASH_ABI_TYPES,
                [
                    h,
                    i,
                    signer,
                    token_in,
                    token_out,
                    int(amount_in),
                    int(min_out),
                    int(nonce),
                    int(deadline),
                    bool(allow_partial),
                ],
            )
        )
    return h


def hash_fills(fills_call: list[tuple[int, int, int]]) -> bytes:
    """Match ClearNetSettlement.hashFills sequential abi.encode hash chain."""
    h = FILLS_HASH_SEED
    for i, (intent_index, amount_in_filled, amount_out_received) in enumerate(fills_call):
        h = keccak(
            abi_encode(
                FILLS_HASH_ABI_TYPES,
                [h, i, int(intent_index), int(amount_in_filled), int(amount_out_received)],
            )
        )
    return h


def hash_amm_swaps(amm_swaps: list[tuple[str, bytes, str, str, int, int]]) -> bytes:
    """Match ClearNetSettlement.hashSwaps sequential abi.encode hash chain."""
    h = SWAPS_HASH_SEED
    for i, (adapter, pool_hash, token_in, token_out, amount_in, expected_out) in enumerate(amm_swaps):
        h = keccak(
            abi_encode(
                SWAPS_HASH_ABI_TYPES,
                [
                    h,
                    i,
                    adapter,
                    pool_hash,
                    token_in,
                    token_out,
                    int(amount_in),
                    int(expected_out),
                ],
            )
        )
    return h


def domain_separator(chain_id: int, verifying_contract: str) -> bytes:
    """Match ClearNetSettlement.DOMAIN_SEPARATOR()."""
    return keccak(
        abi_encode(
            ["bytes32", "bytes32", "bytes32", "uint256", "address"],
            [
                DOMAIN_TYPEHASH,
                NAME_HASH,
                VERSION_HASH,
                int(chain_id),
                to_checksum_address(verifying_contract),
            ],
        )
    )


def settlement_approval_digest(
    round_id_hash: bytes,
    filled_tuples: list[tuple[str, str, str, int, int, int, int, bool]],
    fills_call: list[tuple[int, int, int]],
    amm_swaps: list[tuple[str, bytes, str, str, int, int]],
    chain_id: int,
    verifying_contract: str,
) -> bytes:
    """EIP-712 digest the settlement attester signs (must match settlementDigest in Solidity)."""
    struct_hash = keccak(
        abi_encode(
            ["bytes32", "bytes32", "bytes32", "bytes32", "bytes32"],
            [
                SETTLEMENT_APPROVAL_TYPEHASH,
                round_id_hash,
                hash_intents(filled_tuples),
                hash_fills(fills_call),
                hash_amm_swaps(amm_swaps),
            ],
        )
    )
    return keccak(b"\x19\x01" + domain_separator(chain_id, verifying_contract) + struct_hash)


def recover_address(digest: bytes, signature: bytes) -> str:
    """Recover the checksummed signer address from a 65-byte secp256k1 signature over digest."""
    if len(signature) != 65:
        raise ValueError("signature must be 65 bytes")
    pub = keys.Signature(signature).recover_public_key_from_msg_hash(digest)
    return to_checksum_address(pub.to_address())


def sign_settlement_attestation(digest: bytes, private_key: str) -> tuple[str, bytes]:
    """Sign a settlement digest with the attester ECDSA key; return (checksum address, 65-byte sig)."""
    if len(digest) != 32:
        raise ValueError("settlement digest must be 32 bytes")
    raw_pk = bytes.fromhex(private_key[2:] if private_key.startswith(("0x", "0X")) else private_key)
    if len(raw_pk) != 32:
        raise ValueError("attester private key must be 32 bytes")
    signed = keys.PrivateKey(raw_pk).sign_msg_hash(digest)
    signature = signed.to_bytes()
    recovered = keys.Signature(signature).recover_public_key_from_msg_hash(digest).to_address()
    return to_checksum_address(recovered), signature


def _prepare_settlement_arrays(
    problem: BatchProblem,
    plan: ExecutionPlan,
    adapter_addresses: dict[str, str] | None = None,
) -> tuple[
    list[tuple[str, str, str, int, int, int, int, bool]],
    list[bytes],
    list[tuple[int, int, int]],
    list[tuple[str, bytes, str, str, int, int]],
    dict[str, str],
]:
    intent_by_id = {it.intent_id: it for it in problem.intents}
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
    return filled_tuples, signatures, fills_call, amm_swaps, digests


def _default_adapter_address(pool_type: str) -> str:
    return to_checksum_address(keccak(text=f"clearnet:adapter:{pool_type}")[-20:])


def encode_settle_batch_calldata(
    problem: BatchProblem,
    plan: ExecutionPlan,
    adapter_addresses: dict[str, str] | None = None,
    attester_private_key: str | None = None,
    attestation: bytes | None = None,
    now_ts: int | None = None,
) -> SettlementBundle:
    """Encode an ExecutionPlan into attested ABI calldata for ClearNetSettlement.settleBatch.

    Requires either `attester_private_key` (signs the exact batch digest) or a precomputed
    65-byte `attestation`. Unsigned calldata is never emitted because the contract rejects it.
    When `now_ts` is provided, every filled intent deadline is checked against that timestamp
    (gateway callers pass current wall-clock time so caller-supplied problem timestamps cannot
    revive expired intents).
    """
    if now_ts is not None:
        intent_by_id = {it.intent_id: it for it in problem.intents}
        for fill in plan.fills:
            it = intent_by_id.get(fill.intent_id)
            if it is not None and it.deadline is not None and int(it.deadline) < int(now_ts):
                raise ValueError(f"expired intent deadline: {it.intent_id}")
    (filled_tuples, signatures, fills_call, amm_swaps, digests) = _prepare_settlement_arrays(
        problem, plan, adapter_addresses=adapter_addresses
    )
    round_id_hash = keccak(text=problem.round_id)
    digest = settlement_approval_digest(
        round_id_hash=round_id_hash,
        filled_tuples=filled_tuples,
        fills_call=fills_call,
        amm_swaps=amm_swaps,
        chain_id=problem.chain_id,
        verifying_contract=problem.verifying_contract,
    )

    if attestation is not None:
        att_sig = bytes(attestation)
        if len(att_sig) != 65:
            raise ValueError("attestation must be 65 bytes")
        attester = recover_address(digest, att_sig)
    elif attester_private_key:
        attester, att_sig = sign_settlement_attestation(digest, attester_private_key)
    else:
        raise ValueError(
            "settlement attestation required: pass attester_private_key or a 65-byte attestation"
        )

    selector = keccak(text=SETTLE_BATCH_SIGNATURE)[:4]
    encoded_args = abi_encode(
        [
            "bytes32",
            "(address,address,address,uint256,uint256,uint256,uint256,bool)[]",
            "bytes[]",
            "(uint256,uint256,uint256)[]",
            "(address,bytes32,address,address,uint256,uint256)[]",
            "bytes",
        ],
        [
            round_id_hash,
            filled_tuples,
            signatures,
            fills_call,
            amm_swaps,
            att_sig,
        ],
    )
    calldata = selector + encoded_args

    return SettlementBundle(
        chain_id=problem.chain_id,
        verifying_contract=to_checksum_address(problem.verifying_contract),
        round_id_hash="0x" + round_id_hash.hex(),
        attester=attester,
        settlement_digest="0x" + digest.hex(),
        attestation_hex="0x" + att_sig.hex(),
        function_signature=SETTLE_BATCH_SIGNATURE,
        function_selector="0x" + selector.hex(),
        calldata_hex="0x" + calldata.hex(),
        intent_digests=digests,
        filled_count=len(fills_call),
        amm_legs_count=len(amm_swaps),
    )
