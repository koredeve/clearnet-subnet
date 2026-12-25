"""Deterministic canonical serialization, commitment hashing, and pool-agnostic Sybil clustering."""

from __future__ import annotations

import hashlib
import json

from clearnet.engine.types import BatchProblem, ExecutionPlan
from clearnet.engine.verifier import raw_to_usdc_micro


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
            "intent_id": leg.intent_id,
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
    """Quantize positive integers to 2 significant digits (~1-10% width)."""
    if val <= 0:
        return 0
    _ = bucket_bps
    digits = len(str(val))
    if digits <= 2:
        return val
    step = 10 ** (digits - 2)
    return ((val + step // 2) // step) * step


def fingerprint_plan(plan: ExecutionPlan, bucket_bps: int = 100) -> str:
    """Compute a pool- and fill-attribution-agnostic economic-flow fingerprint.

    Aggregates AMM flow by (token_in, token_out) and quantizes the total —
    intentionally omitting pool_id, fills, and cow_transfers. Pool splitting,
    CoW jitter, and redistributing fills/surplus between intents without changing
    the AMM routing therefore produce the exact same fingerprint.
    """
    amm_pair_agg: dict[tuple[str, str], int] = {}
    for leg in plan.amm_legs:
        key = (leg.token_in, leg.token_out)
        amm_pair_agg[key] = amm_pair_agg.get(key, 0) + leg.amount_in
    amm_sig = sorted(
        (k[0], k[1], _quantize_int(v, bucket_bps))
        for k, v in amm_pair_agg.items()
    )
    blob = json.dumps(
        {"a": amm_sig},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:24]


def problem_hash(problem: BatchProblem) -> str:
    """Canonical SHA-256 hex digest binding exact BatchProblem state & intents."""
    blob = json.dumps(problem.model_dump(), sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def fill_surplus_vector(problem: BatchProblem, plan: ExecutionPlan) -> dict[str, int]:
    """Hop-agnostic per-intent surplus vector in integer USDC micro-units."""
    vec: dict[str, int] = {}
    intent_map = {it.intent_id: it for it in problem.intents}
    for f in plan.fills:
        it = intent_map.get(f.intent_id)
        if it is None:
            continue
        tok = problem.tokens[it.token_out]
        min_req = (
            it.min_amount_out
            if not it.allow_partial
            else (it.min_amount_out * f.amount_in_filled + it.amount_in - 1) // it.amount_in
        )
        surplus = max(0, f.amount_out_received - min_req)
        vec[f"sur:{f.intent_id}"] = raw_to_usdc_micro(surplus, tok.decimals, tok.price_usdc)
    return vec


def intent_fill_overlap(plan_a: ExecutionPlan, plan_b: ExecutionPlan, tol: float = 0.001) -> float:
    """Fraction of filled intents matching within relative tolerance `tol`."""
    m_a = {f.intent_id: f.amount_out_received for f in plan_a.fills}
    m_b = {f.intent_id: f.amount_out_received for f in plan_b.fills}
    keys = set(m_a) | set(m_b)
    if not keys:
        return 0.0
    matches = 0
    for k in keys:
        a = m_a.get(k, 0)
        b = m_b.get(k, 0)
        hi = max(a, b)
        if hi > 0 and abs(a - b) / hi <= tol:
            matches += 1
    return matches / len(keys)


def amm_pair_vector(problem: BatchProblem, plan: ExecutionPlan) -> dict[str, int]:
    """Pool-agnostic AMM flow per directed token pair in integer USDC micro-units."""
    vec: dict[str, int] = {}
    for leg in plan.amm_legs:
        tok = problem.tokens.get(leg.token_in)
        if tok is None:
            continue
        key = f"amm:{leg.token_in}->{leg.token_out}"
        vec[key] = vec.get(key, 0) + raw_to_usdc_micro(leg.amount_in, tok.decimals, tok.price_usdc)
    return vec


def amm_leg_jaccard(plan_a: ExecutionPlan, plan_b: ExecutionPlan) -> float:
    """Jaccard similarity over exact AMM leg tuples (intent, pool, pair, amount)."""
    legs_a = {(l.intent_id, l.pool_id, l.token_in, l.token_out, l.amount_in) for l in plan_a.amm_legs}
    legs_b = {(l.intent_id, l.pool_id, l.token_in, l.token_out, l.amount_in) for l in plan_b.amm_legs}
    union = legs_a | legs_b
    if not union:
        return 1.0 if (not legs_a and not legs_b) else 0.0
    return len(legs_a & legs_b) / len(union)


def economic_flow_vector(problem: BatchProblem, plan: ExecutionPlan) -> dict[str, int]:
    """Pool-agnostic economic flow vector in integer USDC micro-units per (token_in, token_out) pair.

    Captures:
    - Net AMM flow per directed token pair (pool_id-independent -> catches V3<->V2 pool splits!)
    - Net surplus per intent above min_amount_out
    Never collapses distinct CoW-netting vs pure-AMM solvers together.
    """
    vec = fill_surplus_vector(problem, plan)
    vec.update(amm_pair_vector(problem, plan))
    return vec


def outcome_l1_distance(vec_a: dict[str, int], vec_b: dict[str, int]) -> float:
    """Relative L1 distance between two economic flow/surplus vectors."""
    keys = set(vec_a) | set(vec_b)
    if not keys:
        return 0.0
    diff = sum(abs(vec_a.get(k, 0) - vec_b.get(k, 0)) for k in keys)
    denom = sum(max(vec_a.get(k, 0), vec_b.get(k, 0)) for k in keys)
    if denom <= 0:
        return 0.0
    return diff / denom
