"""Deterministic canonical serialization, commitment hashing, and Sybil fingerprinting."""

from __future__ import annotations

import hashlib
import json

from clearnet.engine.types import ExecutionPlan


def canonicalize_plan(plan: ExecutionPlan) -> bytes:
    """Serialize an ExecutionPlan to deterministic sorted JSON bytes."""
    fills = sorted(
        (
            {
                "intent_id": f.intent_id,
                "amount_in_filled": int(f.amount_in_filled),
                "amount_out_received": int(f.amount_out_received),
            }
            for f in plan.fills
        ),
        key=lambda x: x["intent_id"],
    )
    cow_transfers = sorted(
        (
            {
                "from_intent_id": c.from_intent_id,
                "to_intent_id": c.to_intent_id,
                "token": c.token,
                "amount": int(c.amount),
            }
            for c in plan.cow_transfers
        ),
        key=lambda x: (x["from_intent_id"], x["to_intent_id"], x["token"], x["amount"]),
    )
    # AMM leg order matters for sequential pool mutation, so preserve order.
    amm_legs = [
        {
            "pool_id": leg.pool_id,
            "pool_type": leg.pool_type,
            "token_in": leg.token_in,
            "token_out": leg.token_out,
            "amount_in": int(leg.amount_in),
            "expected_amount_out": int(leg.expected_amount_out),
        }
        for leg in plan.amm_legs
    ]
    payload = {
        "round_id": plan.round_id,
        "fills": fills,
        "cow_transfers": cow_transfers,
        "amm_legs": amm_legs,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def compute_commitment(
    canonical_bytes: bytes,
    salt: str,
    hotkey: str,
    round_id: str,
) -> str:
    """Bind canonical execution plan bytes to salt, miner hotkey, and round_id via SHA-256."""
    h = hashlib.sha256()
    h.update(round_id.encode("utf-8"))
    h.update(b"|")
    h.update(hotkey.encode("utf-8"))
    h.update(b"|")
    h.update(salt.encode("utf-8"))
    h.update(b"|")
    h.update(canonical_bytes)
    return h.hexdigest()


def verify_commitment(
    plan: ExecutionPlan,
    salt: str,
    hotkey: str,
    round_id: str,
    commitment: str,
) -> bool:
    """Verify that a revealed ExecutionPlan + salt matches the committed SHA-256 digest."""
    if not commitment or not salt:
        return False
    expected = compute_commitment(canonicalize_plan(plan), salt, hotkey, round_id)
    return hashlib.sha256(expected.encode("utf-8")).digest() == hashlib.sha256(
        commitment.lower().encode("utf-8")
    ).digest()


def _quantize_int(val: int, bucket_bps: int = 100) -> int:
    """Quantize positive integers into relative-width buckets to defeat tiny-jitter copying."""
    if val <= 0:
        return 0
    # Use log-like / coarse rounding relative to magnitude (~1% default bucket)
    scale = max(1, (val * bucket_bps) // 10_000)
    # Snap scale to nearest power of 10 so close values land in the same bucket
    digits = len(str(scale)) - 1
    step = 10**digits
    return (val // step) * step


def fingerprint_plan(plan: ExecutionPlan, bucket_bps: int = 100) -> str:
    """Compute a structural + quantized-flow fingerprint to detect Sybil copy-clusters."""
    fills_sig = sorted(
        (f.intent_id, _quantize_int(f.amount_in_filled, bucket_bps))
        for f in plan.fills
    )
    cow_sig = sorted(
        (c.from_intent_id, c.to_intent_id, c.token, _quantize_int(c.amount, bucket_bps))
        for c in plan.cow_transfers
    )
    # Aggregate AMM flow per (pool_id, token_in, token_out) so leg reordering cannot evade detection
    amm_agg: dict[tuple[str, str, str], int] = {}
    for leg in plan.amm_legs:
        key = (leg.pool_id, leg.token_in, leg.token_out)
        amm_agg[key] = amm_agg.get(key, 0) + leg.amount_in
    amm_sig = sorted(
        (k[0], k[1], k[2], _quantize_int(v, bucket_bps))
        for k, v in amm_agg.items()
    )
    blob = json.dumps(
        {"f": fills_sig, "c": cow_sig, "a": amm_sig},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:24]
