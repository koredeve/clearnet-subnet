"""ValidatorEngine: parallel Commit -> Reveal -> Verify -> Score -> JSONL -> SetWeights loop."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from typing import Any, Callable

import httpx
from pydantic import BaseModel

from clearnet.chain.subtensor import ChainClient, WeightSubmitResult, verify_signature
from clearnet.engine.generator import generate_batch
from clearnet.engine.types import BatchProblem, ExecutionPlan
from clearnet.scoring.canonical import canonicalize_plan, problem_hash
from clearnet.scoring.mechanism import IncentiveMechanism, MinerSubmission, RoundScoringResult
from clearnet.solvers.baseline import BaselineGreedySolver
from .miner_server import (
    build_commit_sign_bytes,
    build_reveal_sign_bytes,
    build_validator_request_sign_bytes,
)


@dataclass
class MinerEndpoint:
    uid: int
    hotkey: str
    name: str
    base_url: str
    coldkey: str = ""
    transport: httpx.AsyncBaseTransport | None = None  # allows in-process ASGI FastAPI testing


class RoundTelemetry(BaseModel):
    timestamp_utc: str
    round_id: str
    seed: int
    num_intents: int
    baseline_surplus_usdc: float
    scoring: RoundScoringResult
    chain_submit: WeightSubmitResult | None = None


class ValidatorEngine:
    """Orchestrates parallel commit-reveal rounds across live HTTP or ASGI miners."""

    def __init__(
        self,
        miners: list[MinerEndpoint],
        mechanism: IncentiveMechanism | None = None,
        chain_client: ChainClient | None = None,
        telemetry_path: Path | str | None = None,
        commit_timeout_s: float = 5.0,
        reveal_timeout_s: float = 3.0,
        verify_signatures: bool = True,
        validator_hotkey: str | None = None,
        validator_signer: Callable[[bytes], str] | None = None,
    ) -> None:
        self.miners = miners
        self.mechanism = mechanism or IncentiveMechanism(
            baseline_solver_fn=BaselineGreedySolver().solve,
            commit_sla_ms=commit_timeout_s * 1000.0,
            reveal_sla_ms=reveal_timeout_s * 1000.0,
        )
        self.chain_client = chain_client
        self.telemetry_path = Path(telemetry_path) if telemetry_path else None
        self.commit_timeout_s = commit_timeout_s
        self.reveal_timeout_s = reveal_timeout_s
        self.verify_signatures = verify_signatures
        self.validator_hotkey = validator_hotkey
        self.validator_signer = validator_signer

    def _auth_headers(self, path: str, round_id: str, p_hash: str) -> dict[str, str]:
        if not self.validator_hotkey or self.validator_signer is None:
            return {}
        ts_s = int(time.time())
        msg = build_validator_request_sign_bytes(path, round_id, p_hash, ts_s)
        sig = self.validator_signer(msg)
        return {
            "X-ClearNet-Validator": self.validator_hotkey,
            "X-ClearNet-Timestamp": str(ts_s),
            "X-ClearNet-Signature": sig,
        }

    async def _commit_one(
        self,
        miner: MinerEndpoint,
        problem: BatchProblem,
        p_hash: str,
    ) -> tuple[MinerEndpoint, dict[str, Any] | None, float, bool]:
        t0 = time.perf_counter()
        payload = problem.model_dump()
        headers = self._auth_headers("/v1/commit", problem.round_id, p_hash)
        try:
            async with httpx.AsyncClient(
                base_url=miner.base_url,
                transport=miner.transport,
                timeout=self.commit_timeout_s,
            ) as client:
                resp = await client.post("/v1/commit", json=payload, headers=headers)
            latency_ms = (time.perf_counter() - t0) * 1000.0
            if resp.status_code != 200:
                return miner, None, latency_ms, False
            data = resp.json()
            sig_ok = data.get("problem_hash") == p_hash
            if sig_ok and self.verify_signatures:
                msg = build_commit_sign_bytes(problem.round_id, data["hotkey"], data["commitment"], p_hash)
                sig_ok = (data["hotkey"] == miner.hotkey) and verify_signature(
                    miner.hotkey, msg, data["signature"]
                )
            return miner, data, latency_ms, sig_ok
        except Exception:
            latency_ms = (time.perf_counter() - t0) * 1000.0
            return miner, None, latency_ms, False

    async def _reveal_one(
        self,
        miner: MinerEndpoint,
        round_id: str,
        p_hash: str,
    ) -> tuple[MinerEndpoint, ExecutionPlan | None, str | None, float, bool]:
        t0 = time.perf_counter()
        headers = self._auth_headers("/v1/reveal", round_id, p_hash)
        try:
            async with httpx.AsyncClient(
                base_url=miner.base_url,
                transport=miner.transport,
                timeout=self.reveal_timeout_s,
            ) as client:
                resp = await client.post(
                    "/v1/reveal",
                    json={"round_id": round_id, "problem_hash": p_hash},
                    headers=headers,
                )
            latency_ms = (time.perf_counter() - t0) * 1000.0
            if resp.status_code != 200:
                return miner, None, None, latency_ms, False
            data = resp.json()
            plan = ExecutionPlan.model_validate(data["plan"])
            salt = str(data["salt"])
            sig_ok = data.get("problem_hash") == p_hash
            if sig_ok and self.verify_signatures:
                canon = canonicalize_plan(plan)
                msg = build_reveal_sign_bytes(round_id, data["hotkey"], salt, canon, p_hash)
                sig_ok = (data["hotkey"] == miner.hotkey) and verify_signature(
                    miner.hotkey, msg, data["signature"]
                )
            return miner, plan, salt, latency_ms, sig_ok
        except Exception:
            latency_ms = (time.perf_counter() - t0) * 1000.0
            return miner, None, None, latency_ms, False

    async def run_round(
        self,
        problem: BatchProblem,
        submit_weights: bool = False,
    ) -> RoundTelemetry:
        p_hash = problem_hash(problem)

        # Phase 1: Parallel commits across all miners
        commit_results = await asyncio.gather(
            *(self._commit_one(m, problem, p_hash) for m in self.miners)
        )

        # Phase 2: Commit barrier passed -> parallel reveals
        reveal_results = await asyncio.gather(
            *(self._reveal_one(m, problem.round_id, p_hash) for m in self.miners)
        )

        submissions: list[MinerSubmission] = []
        for (m, c_data, c_lat, c_sig_ok), (_, r_plan, r_salt, r_lat, r_sig_ok) in zip(
            commit_results, reveal_results
        ):
            commit_hash = c_data["commitment"] if c_data else None
            submissions.append(
                MinerSubmission(
                    uid=m.uid,
                    hotkey=m.hotkey,
                    coldkey=m.coldkey,
                    commit_hash=commit_hash,
                    commit_latency_ms=round(c_lat, 3),
                    reveal_plan=r_plan,
                    reveal_salt=r_salt,
                    reveal_latency_ms=round(r_lat, 3),
                    signature_valid=(c_sig_ok and r_sig_ok),
                )
            )

        scoring = self.mechanism.score_round(problem, submissions)

        chain_res: WeightSubmitResult | None = None
        if submit_weights and self.chain_client is not None:
            chain_res = self.chain_client.submit_weights(scoring.weights)

        telemetry = RoundTelemetry(
            timestamp_utc=datetime.now(timezone.utc).isoformat(),
            round_id=problem.round_id,
            seed=problem.seed,
            num_intents=len(problem.intents),
            baseline_surplus_usdc=scoring.baseline_surplus_usdc,
            scoring=scoring,
            chain_submit=chain_res,
        )

        if self.telemetry_path is not None:
            self.telemetry_path.parent.mkdir(parents=True, exist_ok=True)
            with self.telemetry_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(telemetry.model_dump(), separators=(",", ":")) + "\n")

        return telemetry

    async def run_tournament(
        self,
        num_rounds: int = 20,
        base_seed: int = 2026_1224,
        live_prices: dict[str, float] | None = None,
        submit_weights_last: bool = False,
    ) -> list[RoundTelemetry]:
        results: list[RoundTelemetry] = []
        for idx in range(num_rounds):
            seed = base_seed + idx * 7919
            problem = generate_batch(
                round_id=f"round_{idx + 1:03d}",
                seed=seed,
                live_prices=live_prices,
            )
            submit = submit_weights_last and (idx == num_rounds - 1)
            results.append(await self.run_round(problem, submit_weights=submit))
        return results
