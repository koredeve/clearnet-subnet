"""FastAPI miner server exposing /health, /v1/commit, and /v1/reveal with sr25519 signing."""

from __future__ import annotations

import secrets
import time
from typing import Callable

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from clearnet.engine.types import BatchProblem, ExecutionPlan
from clearnet.scoring.canonical import canonicalize_plan, compute_commitment
from clearnet.solvers.attacks import TamperedRevealSolver
from clearnet.solvers.base import BaseSolver


class CommitResponse(BaseModel):
    round_id: str
    solver_name: str
    hotkey: str
    commitment: str
    signature: str
    solve_ms: float


class RevealRequest(BaseModel):
    round_id: str


class RevealResponse(BaseModel):
    round_id: str
    solver_name: str
    hotkey: str
    plan: ExecutionPlan
    salt: str
    signature: str


def build_commit_sign_bytes(round_id: str, hotkey: str, commitment: str) -> bytes:
    return f"clearnet:commit:{round_id}:{hotkey}:{commitment}".encode("utf-8")


def build_reveal_sign_bytes(round_id: str, hotkey: str, salt: str, canonical_plan: bytes) -> bytes:
    return f"clearnet:reveal:{round_id}:{hotkey}:{salt}:".encode("utf-8") + canonical_plan


def create_miner_app(
    solver: BaseSolver,
    hotkey_signer: Callable[[bytes], str],
    hotkey_ss58: str,
) -> FastAPI:
    """Create a FastAPI miner app backed by any BaseSolver and sr25519 signer callable."""
    app = FastAPI(title=f"ClearNet Miner ({solver.name})", version="0.1.0")
    round_cache: dict[str, tuple[ExecutionPlan, str]] = {}

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "solver": solver.name, "hotkey": hotkey_ss58}

    @app.post("/v1/commit", response_model=CommitResponse)
    async def commit(problem: BatchProblem) -> CommitResponse:
        t0 = time.perf_counter()
        plan = solver.solve(problem)
        salt = secrets.token_hex(16)
        canon = canonicalize_plan(plan)
        commitment = compute_commitment(canon, salt, hotkey_ss58, problem.round_id)
        sig = hotkey_signer(build_commit_sign_bytes(problem.round_id, hotkey_ss58, commitment))
        solve_ms = (time.perf_counter() - t0) * 1000.0

        # Bound memory in long-running miners
        if len(round_cache) > 128:
            oldest = next(iter(round_cache))
            round_cache.pop(oldest, None)
        round_cache[problem.round_id] = (plan, salt)

        return CommitResponse(
            round_id=problem.round_id,
            solver_name=solver.name,
            hotkey=hotkey_ss58,
            commitment=commitment,
            signature=sig,
            solve_ms=round(solve_ms, 3),
        )

    @app.post("/v1/reveal", response_model=RevealResponse)
    async def reveal(req: RevealRequest) -> RevealResponse:
        cached = round_cache.pop(req.round_id, None)
        if cached is None:
            raise HTTPException(status_code=404, detail=f"no commit found for round {req.round_id}")
        plan, salt = cached

        # Adversarial attack hook: TamperedRevealSolver mutates its plan AFTER committing!
        if isinstance(solver, TamperedRevealSolver):
            plan = solver.tamper(plan)

        canon = canonicalize_plan(plan)
        sig = hotkey_signer(build_reveal_sign_bytes(req.round_id, hotkey_ss58, salt, canon))
        return RevealResponse(
            round_id=req.round_id,
            solver_name=solver.name,
            hotkey=hotkey_ss58,
            plan=plan,
            salt=salt,
            signature=sig,
        )

    return app
