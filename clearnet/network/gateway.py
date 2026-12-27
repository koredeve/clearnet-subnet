"""ClearNet Consumer Gateway & Telemetry API (aggregators/wallets POST /v1/solve + live demo rounds)."""

from __future__ import annotations

import asyncio
from collections import defaultdict, deque
import hmac
import json
import os
from pathlib import Path
import time
from typing import Any

from eth_utils import to_checksum_address
import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from clearnet.chain.subtensor import create_ephemeral_keypair, sign_message
from clearnet.engine.generator import fetch_live_spot_prices, generate_batch
from clearnet.engine.types import BatchProblem, ExecutionPlan, VerificationResult
from clearnet.engine.verifier import USDC_MICRO, raw_to_usdc_micro, verify_plan
from clearnet.network.http_limits import BodySizeLimitMiddleware
from clearnet.network.miner_server import create_miner_app, install_safe_validation_handler
from clearnet.network.validator_node import MinerEndpoint, ValidatorEngine
from clearnet.scoring.mechanism import IncentiveMechanism
from clearnet.settlement import NonceReplayGuard, SettlementBundle, encode_settle_batch_calldata
from clearnet.solvers.attacks import (
    ConservationCheaterSolver,
    DoubleSpendPoolSolver,
    SybilCopierSolver,
    TamperedRevealSolver,
)
from clearnet.solvers.baseline import BaselineGreedySolver
from clearnet.solvers.cow_hybrid_solver import CowRingHybridSolver
from clearnet.solvers.split_solver import MultiPoolSplitSolver

DEFAULT_OWNER_COLDKEY = "5E2GMiBzSNmWjgguriTMxdzYbxWoS1QNUNQYLYuq9ifWidBs"
DEFAULT_TESTNET_WALLETS: dict[str, dict[str, str | None]] = {
    "owner": {"coldkey": DEFAULT_OWNER_COLDKEY, "hotkey": None},
    "validator": {
        "coldkey": "5CcJLpnsFMg92xaCRUJ7FHbgYyUCbgebnVqyveSVEp2EMiD9",
        "hotkey": "5DtJvv5au6P7bGVypMtni881AxEkha9tHr9TeZAnuz9iTdAp",
    },
    "miner1": {
        "coldkey": "5FsPkKZpiXR2yKCT3FtTNAuGR8L7x8qy7YidpFVJtdmBGESy",
        "hotkey": "5D59Ze1nRrz4K5uxoj9f5gf8DeZoeVFUZ5HULrPYEYdiTk1b",
    },
    "miner2": {
        "coldkey": "5GipEbegmq9Fgr6owWT5KdMGPWWjSiaBXfhGCyYCWjjY4orQ",
        "hotkey": "5FKhKrNvGnJrLLgCDhz8c5tLPdcoW8beoVF3ntFjx715gTD4",
    },
}

UID_SOLVER_NAMES: dict[int, str] = {
    0: "baseline_greedy",
    1: "multipool_split",
    2: "cow_ring_hybrid",
    3: "attack_conservation",
    4: "attack_double_spend",
    5: "attack_tamper_reveal",
    6: "sybil_split_copy_a",
    7: "sybil_split_copy_b",
    8: "sybil_split_copy_c",
}


class SolveResponse(BaseModel):
    plan: ExecutionPlan
    verification: VerificationResult
    baseline_net_surplus_usdc: float
    excess_surplus_usdc: float
    settlement_bundle: SettlementBundle | None = None


class SettlementEncodeRequest(BaseModel):
    problem: BatchProblem
    plan: ExecutionPlan
    adapter_addresses: dict[str, str] | None = None


def _normalize_adapter_addresses(raw: dict[str, str] | None) -> dict[str, str]:
    """Validate and checksum pool_type -> adapter address mappings."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("adapter_addresses must be a JSON object of pool_type -> address")
    out: dict[str, str] = {}
    for pool_type, address in raw.items():
        if not isinstance(pool_type, str) or not pool_type.strip():
            raise ValueError("adapter pool_type must be a non-empty string")
        if not isinstance(address, str) or not address.strip():
            raise ValueError(f"adapter address for {pool_type!r} must be a non-empty string")
        try:
            out[pool_type.strip().lower()] = to_checksum_address(address.strip())
        except Exception as exc:
            raise ValueError(f"invalid adapter address for {pool_type!r}: {address!r}") from exc
    return out


def _read_jsonl(path: Path, limit: int = 50, max_bytes: int = 8_000_000) -> list[dict[str, Any]]:
    """Read only the tail of a JSONL telemetry file so telemetry cannot grow into a DoS."""
    if not path.exists():
        return []
    with path.open("rb") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        start = max(0, size - max_bytes)
        fh.seek(start)
        raw = fh.read()
    lines = raw.decode("utf-8", errors="ignore").splitlines()
    if start > 0 and lines:
        # Drop a potentially partial first line from the middle of a record.
        lines = lines[1:]
    out: list[dict[str, Any]] = []
    for line in lines[-limit:]:
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _initial_round_counter(path: Path) -> int:
    """Resume demo round numbering from telemetry without the old 500-row cap bug."""
    rows = _read_jsonl(path, limit=1)
    if rows:
        round_id = str(rows[-1].get("round_id", ""))
        if round_id.startswith("round_"):
            suffix = round_id[len("round_"):]
            if suffix.isdigit():
                return int(suffix)
    if not path.exists():
        return 0
    # Fallback for legacy/non-standard telemetry: count non-empty lines streaming.
    count = 0
    with path.open("rb") as fh:
        for line in fh:
            if line.strip():
                count += 1
    return count


def _build_topology_payload(
    problem: BatchProblem,
    plan: ExecutionPlan,
    ver: VerificationResult,
    base_usdc: float,
    miner_names: dict[int, str],
) -> dict[str, Any]:
    intent_map = {it.intent_id: it for it in problem.intents}
    cow_usdc_rows: list[dict[str, Any]] = []
    for tr in plan.cow_transfers:
        tok = problem.tokens.get(tr.token)
        usd = (
            raw_to_usdc_micro(tr.amount, tok.decimals, tok.price_usdc) / USDC_MICRO
            if tok
            else 0.0
        )
        cow_usdc_rows.append(
            {
                "from_intent_id": tr.from_intent_id,
                "to_intent_id": tr.to_intent_id,
                "from_token": intent_map[tr.from_intent_id].token_in if tr.from_intent_id in intent_map else tr.token,
                "to_token": intent_map[tr.to_intent_id].token_in if tr.to_intent_id in intent_map else "",
                "token": tr.token,
                "amount": str(tr.amount),
                "amount_usdc": round(usd, 2),
            }
        )

    amm_rows: list[dict[str, Any]] = []
    for leg in plan.amm_legs:
        tok = problem.tokens.get(leg.token_in)
        usd = (
            raw_to_usdc_micro(leg.amount_in, tok.decimals, tok.price_usdc) / USDC_MICRO
            if tok
            else 0.0
        )
        amm_rows.append(
            {
                "pool_id": leg.pool_id,
                "pool_type": leg.pool_type,
                "token_in": leg.token_in,
                "token_out": leg.token_out,
                "amount_in": str(leg.amount_in),
                "expected_amount_out": str(leg.expected_amount_out),
                "amount_usdc": round(usd, 2),
            }
        )

    intents_rows: list[dict[str, Any]] = []
    for it in problem.intents:
        tok = problem.tokens.get(it.token_in)
        usd = (
            raw_to_usdc_micro(it.amount_in, tok.decimals, tok.price_usdc) / USDC_MICRO
            if tok
            else 0.0
        )
        intents_rows.append(
            {
                "intent_id": it.intent_id,
                "user_id": it.user_id,
                "token_in": it.token_in,
                "token_out": it.token_out,
                "amount_in": str(it.amount_in),
                "amount_usdc": round(usd, 2),
            }
        )

    cow_usdc = (ver.net_surplus_usdc / USDC_MICRO) if ver.valid else 0.0
    return {
        "round_id": problem.round_id,
        "seed": problem.seed,
        "tokens": {sym: {"symbol": t.symbol, "decimals": t.decimals, "price_usdc": t.price_usdc} for sym, t in problem.tokens.items()},
        "intents": intents_rows,
        "cow_transfers": cow_usdc_rows,
        "amm_legs": amm_rows,
        "baseline_surplus_usdc": round(base_usdc, 2),
        "cow_surplus_usdc": round(cow_usdc, 2),
        "excess_surplus_usdc": round(max(0.0, cow_usdc - base_usdc), 2),
        "cow_volume_usdc": round(ver.cow_volume_usdc / USDC_MICRO, 2),
        "amm_volume_usdc": round(ver.amm_volume_usdc / USDC_MICRO, 2),
        "filled_intents": ver.filled_intents,
        "total_intents": ver.total_intents,
        "miner_names": {str(k): v for k, v in miner_names.items()},
    }


def _make_demo_endpoint(uid: int, name: str, solver: Any) -> MinerEndpoint:
    kp = create_ephemeral_keypair()
    miner_app = create_miner_app(
        solver=solver,
        hotkey_signer=lambda msg, k=kp: sign_message(k, msg),
        hotkey_ss58=kp.ss58_address,
    )
    return MinerEndpoint(
        uid=uid,
        hotkey=kp.ss58_address,
        name=name,
        base_url=f"http://{name}.clearnet.local",
        coldkey=f"demo_coldkey_{uid}",
        transport=httpx.ASGITransport(app=miner_app),
    )


def create_gateway_app(
    telemetry_path: Path | str = "data/rounds.jsonl",
    deployment_path: Path | str | None = None,
    api_key: str | None = None,
    nonce_guard: NonceReplayGuard | None = None,
    attester_private_key: str | None = None,
    default_adapter_addresses: dict[str, str] | None = None,
) -> FastAPI:
    app = FastAPI(title="ClearNet Consumer Gateway", version="0.2.0")
    install_safe_validation_handler(app)
    app.add_middleware(BodySizeLimitMiddleware, max_body_bytes=2_000_000)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:4173",
            "http://127.0.0.1:4173",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    t_path = Path(telemetry_path)
    d_path = Path(deployment_path) if deployment_path is not None else t_path.parent / "testnet_deployment.json"
    configured_api_key = api_key if api_key is not None else (os.environ.get("CLEARNET_GATEWAY_API_KEY") or None)
    configured_attester_key = (
        attester_private_key
        if attester_private_key is not None
        else (os.environ.get("CLEARNET_SETTLEMENT_ATTESTER_KEY") or None)
    )
    raw_adapter_config = default_adapter_addresses
    if raw_adapter_config is None:
        raw_env_adapters = os.environ.get("CLEARNET_SETTLEMENT_ADAPTERS_JSON")
        if raw_env_adapters:
            try:
                raw_adapter_config = json.loads(raw_env_adapters)
            except json.JSONDecodeError as exc:
                raise ValueError(f"invalid CLEARNET_SETTLEMENT_ADAPTERS_JSON: {exc}") from exc
    configured_adapter_addresses = _normalize_adapter_addresses(raw_adapter_config)
    # Persist nonce consumption next to telemetry so replay protection survives restarts.
    replay_guard = nonce_guard or NonceReplayGuard(state_path=t_path.parent / "nonce_replay_guard.json")

    flagship = CowRingHybridSolver(n_chunks=12)
    baseline = BaselineGreedySolver()

    # Lazy persistent state for interactive 9-miner demo rounds
    state: dict[str, Any] = {
        "validator": None,
        "miner_names": dict(UID_SOLVER_NAMES),
        "prices": None,
        "round_counter": 0,
        "latest_topology": None,
    }
    demo_lock = asyncio.Lock()

    def _get_validator() -> ValidatorEngine:
        if state["validator"] is None:
            cow = CowRingHybridSolver(n_chunks=8)
            split = MultiPoolSplitSolver(n_chunks=8)
            base = BaselineGreedySolver()
            miners = [
                _make_demo_endpoint(0, "baseline_greedy", base),
                _make_demo_endpoint(1, "multipool_split", split),
                _make_demo_endpoint(2, "cow_ring_hybrid", cow),
                _make_demo_endpoint(3, "attack_conservation", ConservationCheaterSolver(cow)),
                _make_demo_endpoint(4, "attack_double_spend", DoubleSpendPoolSolver()),
                _make_demo_endpoint(5, "attack_tamper_reveal", TamperedRevealSolver(cow)),
                _make_demo_endpoint(6, "sybil_split_copy_a", SybilCopierSolver(split)),
                _make_demo_endpoint(7, "sybil_split_copy_b", SybilCopierSolver(split)),
                _make_demo_endpoint(8, "sybil_split_copy_c", SybilCopierSolver(split)),
            ]
            state["miner_names"] = {m.uid: m.name for m in miners}
            mech = IncentiveMechanism(
                baseline_solver_fn=BaselineGreedySolver().solve,
                alpha=0.25,
                slash_penalty=0.35,
                sybil_exponent=1.5,
            )
            state["validator"] = ValidatorEngine(
                miners=miners,
                mechanism=mech,
                telemetry_path=t_path,
                verify_signatures=True,
            )
            state["round_counter"] = _initial_round_counter(t_path)
        return state["validator"]

    def _get_prices() -> dict[str, float]:
        if state["prices"] is None:
            state["prices"] = fetch_live_spot_prices(timeout_s=2.0)
        return state["prices"]

    def _enrich_round(row: dict[str, Any]) -> dict[str, Any]:
        names = state["miner_names"]
        scoring = row.get("scoring", {})
        details = scoring.get("details", [])
        for d in details:
            if "solver_name" not in d:
                d["solver_name"] = names.get(int(d.get("uid", -1)), f"uid_{d.get('uid')}")
        return row

    rate_windows: dict[str, deque[float]] = {}
    max_rate_keys = 4096

    def _enforce_api_key(request: Request) -> None:
        if not configured_api_key:
            return
        supplied = request.headers.get("X-API-Key") or ""
        if not supplied or not hmac.compare_digest(supplied, configured_api_key):
            raise HTTPException(status_code=401, detail="invalid or missing X-API-Key")

    def _enforce_rate_limit(request: Request, limit_per_min: int = 60) -> None:
        now = time.monotonic()
        client_ip = request.client.host if request.client else "unknown"
        win = rate_windows.get(client_ip)
        if win is None:
            if len(rate_windows) >= max_rate_keys:
                for key in [k for k, v in rate_windows.items() if not v or now - v[-1] > 60.0]:
                    rate_windows.pop(key, None)
                if len(rate_windows) >= max_rate_keys:
                    raise HTTPException(status_code=429, detail="gateway rate-limit capacity reached")
            win = deque()
            rate_windows[client_ip] = win
        while win and now - win[0] > 60.0:
            win.popleft()
        if len(win) >= limit_per_min:
            raise HTTPException(status_code=429, detail="gateway rate limit exceeded")
        win.append(now)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "clearnet-gateway"}

    @app.post("/v1/solve", response_model=SolveResponse)
    async def solve(problem: BatchProblem, request: Request) -> SolveResponse:
        _enforce_api_key(request)
        _enforce_rate_limit(request, limit_per_min=60)
        if problem.require_intent_signatures and not configured_attester_key:
            raise HTTPException(
                status_code=503,
                detail="settlement attester key not configured (CLEARNET_SETTLEMENT_ATTESTER_KEY)",
            )
        ok_nonce, nonce_err = replay_guard.check_batch(problem)
        if not ok_nonce:
            raise HTTPException(status_code=409, detail=nonce_err)
        wall_now = int(time.time())
        try:
            try:
                plan = await asyncio.to_thread(flagship.solve, problem)
                base_plan = await asyncio.to_thread(baseline.solve, problem)
                ver = verify_plan(problem, plan, now_ts=wall_now)
                base_ver = verify_plan(problem, base_plan, now_ts=wall_now)
            except (ValueError, KeyError) as exc:
                raise HTTPException(status_code=422, detail=f"invalid problem inputs: {exc}") from exc
            if problem.require_intent_signatures and not ver.valid:
                raise HTTPException(status_code=422, detail=ver.reason)
            base_usdc = (base_ver.net_surplus_usdc / USDC_MICRO) if base_ver.valid else 0.0
            cur_usdc = (ver.net_surplus_usdc / USDC_MICRO) if ver.valid else 0.0

            bundle: SettlementBundle | None = None
            # Reserve and consume signed-intent nonces only after a valid plan exists,
            # and commit them in the same synchronous step (no await between reserve/commit).
            ok_reserve, reserve_err = replay_guard.reserve_batch(problem)
            if not ok_reserve:
                raise HTTPException(status_code=409, detail=reserve_err)
            try:
                if ver.valid and problem.require_intent_signatures:
                    bundle = encode_settle_batch_calldata(
                        problem,
                        plan,
                        adapter_addresses=configured_adapter_addresses or None,
                        attester_private_key=configured_attester_key,
                        now_ts=wall_now,
                    )
                if ver.valid:
                    replay_guard.commit_reserved(problem, {f.intent_id for f in plan.fills})
                else:
                    replay_guard.release_reserved(problem)
            except BaseException:
                replay_guard.release_reserved(problem)
                raise

            return SolveResponse(
                plan=plan,
                verification=ver,
                baseline_net_surplus_usdc=round(base_usdc, 4),
                excess_surplus_usdc=round(max(0.0, cur_usdc - base_usdc), 4),
                settlement_bundle=bundle,
            )
        except BaseException:
            replay_guard.release_reserved(problem)
            raise

    @app.post("/v1/settlement/encode", response_model=SettlementBundle)
    async def encode_settlement(req: SettlementEncodeRequest, request: Request) -> SettlementBundle:
        _enforce_api_key(request)
        _enforce_rate_limit(request, limit_per_min=60)
        if not configured_attester_key:
            raise HTTPException(
                status_code=503,
                detail="settlement attester key not configured (CLEARNET_SETTLEMENT_ATTESTER_KEY)",
            )
        if req.adapter_addresses:
            raise HTTPException(
                status_code=422,
                detail=(
                    "per-request adapter_addresses are disabled; configure "
                    "CLEARNET_SETTLEMENT_ADAPTERS_JSON on the gateway"
                ),
            )
        wall_now = int(time.time())
        ver = verify_plan(req.problem, req.plan, now_ts=wall_now)
        if not ver.valid:
            raise HTTPException(status_code=422, detail=f"invalid execution plan: {ver.reason}")
        ok_nonce, nonce_err = replay_guard.check_batch(req.problem)
        if not ok_nonce:
            raise HTTPException(status_code=409, detail=nonce_err)
        try:
            ok_reserve, reserve_err = replay_guard.reserve_batch(req.problem)
            if not ok_reserve:
                raise HTTPException(status_code=409, detail=reserve_err)
            try:
                bundle = encode_settle_batch_calldata(
                    req.problem,
                    req.plan,
                    adapter_addresses=configured_adapter_addresses or None,
                    attester_private_key=configured_attester_key,
                    now_ts=wall_now,
                )
                replay_guard.commit_reserved(
                    req.problem, {f.intent_id for f in req.plan.fills}
                )
                return bundle
            except BaseException:
                replay_guard.release_reserved(req.problem)
                raise
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/v1/demo-round")
    async def demo_round(request: Request) -> dict[str, Any]:
        _enforce_api_key(request)
        _enforce_rate_limit(request, limit_per_min=60)
        # Serialize expensive demo rounds so concurrent requests cannot interleave
        # round IDs/seed numbering or append out-of-order telemetry.
        async with demo_lock:
            validator = _get_validator()
            state["round_counter"] += 1
            idx = state["round_counter"]
            seed = 2026_1224 + idx * 7919
            prices = await asyncio.to_thread(_get_prices)
            problem = generate_batch(
                round_id=f"round_{idx:03d}",
                seed=seed,
                live_prices=prices,
            )
            telemetry = await validator.run_round(problem, submit_weights=False)
            cow_plan = await asyncio.to_thread(CowRingHybridSolver(n_chunks=8).solve, problem)
            cow_ver = await asyncio.to_thread(verify_plan, problem, cow_plan)
            topology = _build_topology_payload(
                problem=problem,
                plan=cow_plan,
                ver=cow_ver,
                base_usdc=telemetry.baseline_surplus_usdc,
                miner_names=state["miner_names"],
            )
            state["latest_topology"] = topology
            tel_dict = _enrich_round(telemetry.model_dump())
            return {"telemetry": tel_dict, "topology": topology}

    def _compute_latest_topology() -> dict[str, Any]:
        if state["latest_topology"] is not None:
            return state["latest_topology"]
        rows = _read_jsonl(t_path, limit=5)
        if not rows:
            return {"available": False, "detail": "No rounds recorded yet. Trigger POST /v1/demo-round."}
        last = rows[-1]
        seed = int(last.get("seed", 2026_1224))
        round_id = str(last.get("round_id", "round_001"))
        problem = generate_batch(round_id=round_id, seed=seed, live_prices=_get_prices())
        cow_plan = CowRingHybridSolver(n_chunks=8).solve(problem)
        cow_ver = verify_plan(problem, cow_plan)
        base_usdc = float(last.get("baseline_surplus_usdc", 0.0))
        topology = _build_topology_payload(
            problem=problem,
            plan=cow_plan,
            ver=cow_ver,
            base_usdc=base_usdc,
            miner_names=state["miner_names"],
        )
        state["latest_topology"] = topology
        return topology

    @app.get("/v1/latest-topology")
    async def latest_topology() -> dict[str, Any]:
        # Offload topology reconstruction/pricing so a cold cache read cannot block the event loop.
        return await asyncio.to_thread(_compute_latest_topology)

    @app.get("/v1/testnet-status")
    async def testnet_status() -> dict[str, Any]:
        if d_path.exists():
            try:
                data = json.loads(d_path.read_text(encoding="utf-8"))
                return {"deployed": bool(data.get("netuid")), **data}
            except json.JSONDecodeError:
                pass
        return {
            "deployed": False,
            "network": "test",
            "netuid": None,
            "owner_coldkey": DEFAULT_OWNER_COLDKEY,
            "registration_cost_tao": 1.0,
            "wallets": DEFAULT_TESTNET_WALLETS,
        }

    @app.get("/v1/rounds")
    async def rounds(limit: int = 25) -> dict[str, Any]:
        rows = [_enrich_round(r) for r in _read_jsonl(t_path, limit=max(1, min(limit, 200)))]
        return {"count": len(rows), "rounds": rows}

    @app.get("/v1/leaderboard")
    async def leaderboard() -> dict[str, Any]:
        rows = _read_jsonl(t_path, limit=500)
        if not rows:
            return {"rounds_indexed": 0, "leaderboard": []}
        latest = _enrich_round(rows[-1])
        scoring = latest.get("scoring", {})
        details = scoring.get("details", [])
        weights = scoring.get("weights", {})
        names = state["miner_names"]
        board = sorted(
            (
                {
                    "uid": d["uid"],
                    "solver_name": d.get("solver_name") or names.get(int(d["uid"]), f"uid_{d['uid']}"),
                    "hotkey": d["hotkey"],
                    "weight": weights.get(str(d["uid"]), weights.get(d["uid"], 0.0)),
                    "ema_score": d.get("ema_score", 0.0),
                    "last_valid": d.get("valid", False),
                    "last_slashed": d.get("slashed", False),
                    "cluster_size": d.get("cluster_size", 1),
                    "sybil_penalty": d.get("sybil_penalty", 1.0),
                    "last_excess_surplus_usdc": d.get("excess_surplus_usdc", 0.0),
                    "last_cow_volume_usdc": d.get("cow_volume_usdc", 0.0),
                    "last_latency_ms": d.get("commit_latency_ms", 0.0),
                    "last_reason": d.get("reason", ""),
                }
                for d in details
            ),
            key=lambda x: x["weight"],
            reverse=True,
        )
        return {
            "rounds_indexed": len(rows),
            "latest_round_id": latest.get("round_id"),
            "baseline_surplus_usdc": latest.get("baseline_surplus_usdc", 0.0),
            "leaderboard": board,
        }

    return app
