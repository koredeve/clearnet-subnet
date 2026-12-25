"""FastAPI miner server exposing /health, /v1/commit, and /v1/reveal with sr25519 signing."""

from __future__ import annotations

import secrets
import time
from collections import OrderedDict
from typing import Callable

from fastapi import FastAPI, HTTPException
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


def create_miner_app(
    solver: BaseSolver,
    hotkey_signer: Callable[[bytes], str],
    hotkey_ss58: str,
) -> FastAPI:
    """Create a FastAPI miner app backed by any BaseSolver and sr25519 signer callable."""
    app = FastAPI(title=f"ClearNet Miner ({solver.name})", version="0.1.0")
    round_cache: OrderedDict[tuple[str, str], tuple[ExecutionPlan, str, CommitResponse]] = OrderedDict()
    max_cache_entries = 512

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "solver": solver.name, "hotkey": hotkey_ss58}

    @app.post("/v1/commit", response_model=CommitResponse)
    async def commit(problem: BatchProblem) -> CommitResponse:
        p_hash = problem_hash(problem)
        cache_key = (problem.round_id, p_hash)
        if cache_key in round_cache:
            round_cache.move_to_end(cache_key)
            return round_cache[cache_key][2]

        t0 = time.perf_counter()
        plan = solver.solve(problem)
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

        # Bound memory in long-running miners by evicting the least-recently-used cached entry.
        # Never reject a new canonical problem merely because unrelated problems were
        # posted for the same round_id (prevents predictable-round cache-fill DoS).
        if len(round_cache) >= max_cache_entries:
            round_cache.popitem(last=False)
        round_cache[cache_key] = (plan, salt, resp)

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
        plan, salt, _resp = cached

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
