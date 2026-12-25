"""FastAPI miner server exposing /health, /v1/commit, and /v1/reveal with sr25519 signing."""

from __future__ import annotations

import asyncio
from collections import OrderedDict, defaultdict, deque
import math
import secrets
import time
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from clearnet.engine.types import BatchProblem, ExecutionPlan
from clearnet.scoring.canonical import canonicalize_plan, compute_commitment, problem_hash
from clearnet.solvers.attacks import TamperedRevealSolver
from clearnet.solvers.base import BaseSolver


class CommitResponse(BaseModel):
    round_id: str
    problem_hash: str
    solver_name: str
    hotkey: str
    commitment: str
    signature: str
    solve_ms: float


class RevealRequest(BaseModel):
    round_id: str
    problem_hash: str | None = None


class RevealResponse(BaseModel):
    round_id: str
    problem_hash: str
    solver_name: str
    hotkey: str
    plan: ExecutionPlan
    salt: str
    signature: str


def build_commit_sign_bytes(
    round_id: str,
    hotkey: str,
    commitment: str,
    p_hash: str = "",
) -> bytes:
    if p_hash:
        return f"clearnet:commit:{round_id}:{p_hash}:{hotkey}:{commitment}".encode("utf-8")
    return f"clearnet:commit:{round_id}:{hotkey}:{commitment}".encode("utf-8")


def build_reveal_sign_bytes(
    round_id: str,
    hotkey: str,
    salt: str,
    canonical_plan: bytes,
    p_hash: str = "",
) -> bytes:
    if p_hash:
        return f"clearnet:reveal:{round_id}:{p_hash}:{hotkey}:{salt}:".encode("utf-8") + canonical_plan
    return f"clearnet:reveal:{round_id}:{hotkey}:{salt}:".encode("utf-8") + canonical_plan


def _sanitize_json_value(val: Any) -> Any:
    if isinstance(val, float) and not math.isfinite(val):
        return repr(val)
    if isinstance(val, (str, int, float, bool)) or val is None:
        return val
    if isinstance(val, dict):
        return {str(k): _sanitize_json_value(v) for k, v in val.items()}
    if isinstance(val, (list, tuple)):
        return [_sanitize_json_value(v) for v in val]
    return str(val)


def install_safe_validation_handler(app: FastAPI) -> None:
    """Return strict 422 JSON even when validation errors echo non-finite float inputs."""

    @app.exception_handler(RequestValidationError)
    async def _validation_err_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": _sanitize_json_value(exc.errors())})


def create_miner_app(
    solver: BaseSolver,
    hotkey_signer: Callable[[bytes], str],
    hotkey_ss58: str,
    max_cache_entries: int = 512,
    min_evict_ttl_s: float = 30.0,
    max_commits_per_minute: int = 120,
) -> FastAPI:
    """Create a FastAPI miner app backed by any BaseSolver and sr25519 signer callable."""
    app = FastAPI(title=f"ClearNet Miner ({solver.name})", version="0.1.0")
    install_safe_validation_handler(app)
    round_cache: OrderedDict[tuple[str, str], tuple[ExecutionPlan, str, CommitResponse, float]] = (
        OrderedDict()
    )
    rate_windows: dict[str, deque[float]] = defaultdict(deque)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "solver": solver.name, "hotkey": hotkey_ss58}

    @app.post("/v1/commit", response_model=CommitResponse)
    async def commit(problem: BatchProblem, request: Request) -> CommitResponse:
        now = time.monotonic()
        client_ip = request.client.host if request.client else "unknown"
        win = rate_windows[client_ip]
        while win and now - win[0] > 60.0:
            win.popleft()
        if len(win) >= max_commits_per_minute:
            raise HTTPException(status_code=429, detail="commit rate limit exceeded")
        win.append(now)

        p_hash = problem_hash(problem)
        cache_key = (problem.round_id, p_hash)
        if cache_key in round_cache:
            round_cache.move_to_end(cache_key)
            return round_cache[cache_key][2]

        if len(round_cache) >= max_cache_entries:
            oldest_key, oldest_val = next(iter(round_cache.items()))
            if now - oldest_val[3] < min_evict_ttl_s:
                raise HTTPException(
                    status_code=429,
                    detail="commit cache full with active recent entries; retry after TTL",
                )
            round_cache.pop(oldest_key, None)

        t0 = time.perf_counter()
        plan = await asyncio.to_thread(solver.solve, problem)
        salt = secrets.token_hex(16)
        canon = canonicalize_plan(plan)
        commitment = compute_commitment(canon, salt, hotkey_ss58, problem.round_id)
        sig = hotkey_signer(build_commit_sign_bytes(problem.round_id, hotkey_ss58, commitment, p_hash))
        solve_ms = (time.perf_counter() - t0) * 1000.0

        resp = CommitResponse(
            round_id=problem.round_id,
            problem_hash=p_hash,
            solver_name=solver.name,
            hotkey=hotkey_ss58,
            commitment=commitment,
            signature=sig,
            solve_ms=round(solve_ms, 3),
        )
        round_cache[cache_key] = (plan, salt, resp, time.monotonic())
        return resp

    @app.post("/v1/reveal", response_model=RevealResponse)
    async def reveal(req: RevealRequest) -> RevealResponse:
        if req.problem_hash is not None:
            cache_key = (req.round_id, req.problem_hash)
            cached = round_cache.get(cache_key)
            target_hash = req.problem_hash
        else:
            matches = [k for k in round_cache if k[0] == req.round_id]
            if len(matches) > 1:
                raise HTTPException(
                    status_code=409,
                    detail=f"multiple problem_hashes cached for round {req.round_id}; supply problem_hash",
                )
            cache_key = matches[0] if matches else ("", "")
            cached = round_cache.get(cache_key)
            target_hash = cache_key[1]

        if cached is None:
            raise HTTPException(status_code=404, detail=f"no commit found for round {req.round_id}")
        round_cache.move_to_end(cache_key)
        plan, salt, _resp, _created_at = cached

        # Adversarial attack hook: TamperedRevealSolver mutates its plan AFTER committing!
        if isinstance(solver, TamperedRevealSolver):
            plan = solver.tamper(plan)

        canon = canonicalize_plan(plan)
        sig = hotkey_signer(build_reveal_sign_bytes(req.round_id, hotkey_ss58, salt, canon, target_hash))
        return RevealResponse(
            round_id=req.round_id,
            problem_hash=target_hash,
            solver_name=solver.name,
            hotkey=hotkey_ss58,
            plan=plan,
            salt=salt,
            signature=sig,
        )

    return app
