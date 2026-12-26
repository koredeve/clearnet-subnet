"""EIP-712 typed-data signing, verification, and nonce replay guard for SwapIntents."""

from __future__ import annotations

import json
from pathlib import Path
import time
from typing import TYPE_CHECKING, Any

from eth_account import Account
from eth_account.messages import SignableMessage, encode_typed_data
from eth_utils import keccak, to_checksum_address

if TYPE_CHECKING:
    from clearnet.engine.types import BatchProblem, SwapIntent

EIP712_DOMAIN_NAME = "ClearNetSettlement"
EIP712_DOMAIN_VERSION = "1"
DEFAULT_VERIFIER_CONTRACT = "0x000000000000000000000000000000000000c1eA"

DEFAULT_TOKEN_ADDRESSES: dict[str, str] = {
    "WETH": "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2",
    "USDC": "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
    "USDT": "0xdAC17F958D2ee523a2206206994597C13D831ec7",
    "WBTC": "0x2260FAC5E5542a773Aa44fBCfeDf7C193bc2C599",
    "wstETH": "0x7f39C581F595B53c5cb19bD0b3f8dA6c935E2Ca0",
    "DAI": "0x6B175474E89094C44Da98b954EedeAC495271d0F",
}

EIP712_INTENT_TYPES: dict[str, list[dict[str, str]]] = {
    "SwapIntent": [
        {"name": "signer", "type": "address"},
        {"name": "tokenIn", "type": "address"},
        {"name": "tokenOut", "type": "address"},
        {"name": "amountIn", "type": "uint256"},
        {"name": "minAmountOut", "type": "uint256"},
        {"name": "nonce", "type": "uint256"},
        {"name": "deadline", "type": "uint256"},
        {"name": "allowPartial", "type": "bool"},
    ]
}


def resolve_token_address(symbol: str, overrides: dict[str, str] | None = None) -> str:
    """Resolve an ERC-20 token address from overrides, canonical mainnet defaults, or deterministic hash."""
    if overrides and symbol in overrides:
        return to_checksum_address(overrides[symbol])
    if symbol in DEFAULT_TOKEN_ADDRESSES:
        return to_checksum_address(DEFAULT_TOKEN_ADDRESSES[symbol])
    return to_checksum_address(keccak(text=f"clearnet:token:{symbol}")[-20:])


def _intent_message_data(
    intent: "SwapIntent",
    token_addresses: dict[str, str] | None = None,
) -> dict[str, Any]:
    if not intent.signer:
        raise ValueError("intent signer missing")
    if intent.nonce is None or intent.nonce < 0:
        raise ValueError("intent nonce missing or negative")
    if intent.deadline is None or intent.deadline < 0:
        raise ValueError("intent deadline missing or negative")
    return {
        "signer": to_checksum_address(intent.signer),
        "tokenIn": resolve_token_address(intent.token_in, token_addresses),
        "tokenOut": resolve_token_address(intent.token_out, token_addresses),
        "amountIn": int(intent.amount_in),
        "minAmountOut": int(intent.min_amount_out),
        "nonce": int(intent.nonce),
        "deadline": int(intent.deadline),
        "allowPartial": bool(intent.allow_partial),
    }


def build_eip712_signable(
    intent: "SwapIntent",
    chain_id: int = 1,
    verifying_contract: str = DEFAULT_VERIFIER_CONTRACT,
    token_addresses: dict[str, str] | None = None,
) -> SignableMessage:
    """Construct the exact EIP-712 SignableMessage matching ClearNetSettlement.sol."""
    domain_data = {
        "name": EIP712_DOMAIN_NAME,
        "version": EIP712_DOMAIN_VERSION,
        "chainId": int(chain_id),
        "verifyingContract": to_checksum_address(verifying_contract),
    }
    message_data = _intent_message_data(intent, token_addresses=token_addresses)
    return encode_typed_data(
        domain_data=domain_data,
        message_types=EIP712_INTENT_TYPES,
        message_data=message_data,
    )


def eip712_intent_digest(
    intent: "SwapIntent",
    chain_id: int = 1,
    verifying_contract: str = DEFAULT_VERIFIER_CONTRACT,
    token_addresses: dict[str, str] | None = None,
) -> bytes:
    """Compute the 32-byte keccak256 EIP-712 digest (0x1901 || domainSeparator || structHash)."""
    signable = build_eip712_signable(
        intent,
        chain_id=chain_id,
        verifying_contract=verifying_contract,
        token_addresses=token_addresses,
    )
    return keccak(b"\x19\x01" + signable.header + signable.body)


def sign_intent_eip712(
    intent: "SwapIntent",
    private_key: str,
    chain_id: int = 1,
    verifying_contract: str = DEFAULT_VERIFIER_CONTRACT,
    token_addresses: dict[str, str] | None = None,
    nonce: int | None = None,
    deadline: int | None = None,
) -> "SwapIntent":
    """Return a copy of SwapIntent signed with EIP-712 ClearNetSettlement typed data."""
    acct = Account.from_key(private_key)
    resolved_nonce = int(nonce if nonce is not None else (intent.nonce if intent.nonce is not None else 0))
    resolved_deadline = int(
        deadline if deadline is not None else (intent.deadline if intent.deadline is not None else int(time.time()) + 3600)
    )
    updated = intent.model_copy(
        update={
            "signer": to_checksum_address(acct.address),
            "nonce": resolved_nonce,
            "deadline": resolved_deadline,
        }
    )
    signable = build_eip712_signable(
        updated,
        chain_id=chain_id,
        verifying_contract=verifying_contract,
        token_addresses=token_addresses,
    )
    signed = Account.sign_message(signable, private_key)
    sig_hex = "0x" + bytes(signed.signature).hex()
    return updated.model_copy(update={"signature": sig_hex})


def verify_intent_eip712(
    intent: "SwapIntent",
    chain_id: int = 1,
    verifying_contract: str = DEFAULT_VERIFIER_CONTRACT,
    now_ts: int | None = None,
    token_addresses: dict[str, str] | None = None,
) -> tuple[bool, str]:
    """Verify EIP-712 signer, nonce, expiry deadline, and ECDSA signature for a SwapIntent."""
    if not intent.signer:
        return False, "missing_signer"
    try:
        expected_signer = to_checksum_address(intent.signer)
    except Exception:
        return False, "invalid_signer_address"
    if intent.nonce is None or intent.nonce < 0:
        return False, "invalid_nonce"
    if intent.deadline is None or intent.deadline < 0:
        return False, "invalid_deadline"
    check_ts = int(time.time()) if now_ts is None else int(now_ts)
    if int(intent.deadline) < check_ts:
        return False, "expired_deadline"
    if not intent.signature:
        return False, "missing_signature"
    raw_sig_hex = intent.signature[2:] if intent.signature.startswith(("0x", "0X")) else intent.signature
    try:
        sig_bytes = bytes.fromhex(raw_sig_hex)
    except ValueError:
        return False, "malformed_signature_hex"
    if len(sig_bytes) != 65:
        return False, "invalid_signature_length"
    try:
        signable = build_eip712_signable(
            intent,
            chain_id=chain_id,
            verifying_contract=verifying_contract,
            token_addresses=token_addresses,
        )
        recovered = Account.recover_message(signable, signature=sig_bytes)
    except Exception as exc:
        return False, f"signature_recovery_failed:{exc}"
    if recovered.lower() != expected_signer.lower():
        return False, "signer_mismatch"
    return True, "ok"


class NonceReplayGuard:
    """Stateful replay protection keyed by (chain_id, verifying_contract, signer, nonce)."""

    def __init__(self, state_path: Path | str | None = None) -> None:
        self.state_path = Path(state_path) if state_path is not None else None
        self._used: set[str] = set()
        # Nonces reserved by an in-flight solve request (blocks concurrent replay races).
        self._inflight: set[str] = set()
        self.load()

    @staticmethod
    def _key(chain_id: int, verifying_contract: str, signer: str, nonce: int) -> str:
        return f"{int(chain_id)}:{verifying_contract.lower()}:{signer.lower()}:{int(nonce)}"

    def load(self) -> None:
        if self.state_path is None or not self.state_path.exists():
            return
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            used = data.get("used_nonces")
            if not isinstance(used, list):
                raise ValueError("used_nonces must be a list")
            self._used = {str(x) for x in used}
        except Exception as exc:
            # Fail closed: a corrupt replay journal must never silently reset to empty.
            raise ValueError(f"invalid nonce replay state file {self.state_path}: {exc}") from exc

    def save(self) -> None:
        if self.state_path is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        tmp_path.write_text(
            json.dumps({"used_nonces": sorted(self._used)}, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp_path.replace(self.state_path)

    def _batch_keys(self, problem: "BatchProblem") -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for it in problem.intents:
            if it.signer and it.nonce is not None:
                out.append(
                    (
                        it.intent_id,
                        self._key(problem.chain_id, problem.verifying_contract, it.signer, it.nonce),
                    )
                )
        return out

    def check_batch(self, problem: "BatchProblem") -> tuple[bool, str]:
        """Ensure no signed intent in BatchProblem reuses a consumed, reserved, or in-batch nonce."""
        batch_keys: set[str] = set()
        for iid, k in self._batch_keys(problem):
            if k in self._used:
                return False, f"nonce_already_consumed:{iid}"
            if k in self._inflight:
                return False, f"nonce_in_flight:{iid}"
            if k in batch_keys:
                return False, f"duplicate_batch_nonce:{iid}"
            batch_keys.add(k)
        return True, "ok"

    def reserve_batch(self, problem: "BatchProblem") -> tuple[bool, str]:
        """Atomically check and reserve all signed intent nonces for an in-flight request."""
        ok, reason = self.check_batch(problem)
        if not ok:
            return False, reason
        for _, k in self._batch_keys(problem):
            self._inflight.add(k)
        return True, "ok"

    def commit_reserved(
        self,
        problem: "BatchProblem",
        filled_intent_ids: set[str],
    ) -> None:
        """Persist filled nonces as consumed and release this batch's in-flight reservations."""
        changed = False
        for iid, k in self._batch_keys(problem):
            if iid in filled_intent_ids and k not in self._used:
                self._used.add(k)
                changed = True
        for _, k in self._batch_keys(problem):
            self._inflight.discard(k)
        if changed:
            self.save()

    def release_reserved(self, problem: "BatchProblem") -> None:
        """Release in-flight reservations after a failed/non-settling request."""
        for _, k in self._batch_keys(problem):
            self._inflight.discard(k)

    def mark_consumed(
        self,
        problem: "BatchProblem",
        filled_intent_ids: set[str],
    ) -> None:
        """Mark all filled signed intent nonces in BatchProblem as consumed."""
        changed = False
        for it in problem.intents:
            if it.intent_id in filled_intent_ids and it.signer and it.nonce is not None:
                k = self._key(problem.chain_id, problem.verifying_contract, it.signer, it.nonce)
                if k not in self._used:
                    self._used.add(k)
                    changed = True
        if changed:
            self.save()
