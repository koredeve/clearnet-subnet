"""ClearNet incentive mechanism: excess surplus, deterministic tie-break, Sybil penalty, EMA + slash."""

from __future__ import annotations

from collections import defaultdict
import hashlib
import json
from pathlib import Path
from typing import Callable

from pydantic import BaseModel, Field

from clearnet.engine.types import BatchProblem, ExecutionPlan
from clearnet.engine.verifier import USDC_MICRO, verify_plan
from .canonical import (
    amm_leg_jaccard,
    amm_pair_vector,
    economic_flow_vector,
    fill_surplus_vector,
    fingerprint_plan,
    intent_fill_overlap,
    outcome_l1_distance,
    verify_commitment,
)

U16_MAX = 65_535


def _plan_strength(detail: "MinerScoreDetail", total_intents: int, best_excess: float) -> float:
    """Deterministic base score: excess surplus x completeness^2 x convexity.

    Local validator-measured commit latency is deliberately excluded from scoring and
    tie-breaks so independent validators produce bit-identical weights for the same
    canonical problem and submissions. Latency remains an SLA/telemetry signal only.
    """
    completeness = min(1.0, detail.filled_intents / total_intents)
    quality_mult = (detail.excess_surplus_usdc / best_excess) ** 6 if best_excess > 0 else 1.0
    return detail.excess_surplus_usdc * (completeness**2) * quality_mult


class MinerSubmission(BaseModel):
    uid: int
    hotkey: str
    coldkey: str = ""
    commit_hash: str | None = None
    commit_latency_ms: float = 0.0
    reveal_plan: ExecutionPlan | None = None
    reveal_salt: str | None = None
    reveal_latency_ms: float = 0.0
    signature_valid: bool = True


class MinerScoreDetail(BaseModel):
    uid: int
    hotkey: str
    coldkey: str = ""
    valid: bool
    slashed: bool
    reason: str
    gross_surplus_usdc: float = 0.0
    gas_cost_usdc: float = 0.0
    net_surplus_usdc: float = 0.0
    excess_surplus_usdc: float = 0.0
    cow_volume_usdc: float = 0.0
    amm_volume_usdc: float = 0.0
    filled_intents: int = 0
    commit_latency_ms: float = 0.0
    latency_multiplier: float = 0.0
    quality_multiplier: float = 1.0
    cluster_fingerprint: str | None = None
    cluster_size: int = 1
    sybil_penalty: float = 1.0
    raw_score: float = 0.0
    round_norm_score: float = 0.0
    ema_score: float = 0.0


class RoundScoringResult(BaseModel):
    round_id: str
    baseline_surplus_usdc: float
    baseline_net_surplus_micro: int
    details: list[MinerScoreDetail] = Field(default_factory=list)
    weights: dict[int, float] = Field(default_factory=dict)


class IncentiveMechanism:
    """Anti-gaming incentive mechanism for ClearNet batch clearing auctions.

    Properties:
    - Baseline surplus floor: miners must strictly beat the validator's built-in
      BaselineGreedySolver (single-hop sequential greedy) to earn positive score.
    - Commit-reveal enforcement: missing commit, tampered reveal, invalid signature,
      or timeout triggers immediate slash (0 round score + multiplicative EMA decay).
    - Absent-UID reconciliation: any prior EMA entry whose UID does not appear in the
      round's submissions is slashed exactly like a missing submission, so a miner
      that drops out of discovery cannot retain stale weight indefinitely.
    - Broad Sybil clustering + winner-take-all cluster cap: near-equivalent plans
      (including chunking / pool-split variants) are merged into one cluster. Only the
      single highest base-score member of each cluster can score; all other members
      receive 0 (`sybil_cluster_inferior_clone`). A cluster therefore has exactly one
      representative and its total weight cannot exceed that one plan.
    - Per-coldkey pre-cap BEFORE clustering: for each non-empty coldkey, only its single
      highest base-score UID enters the clusters; its other UIDs receive 0
      (`coldkey_duplicate_capped`) before they can win a cluster or zero rivals. A
      same-coldkey hotkey portfolio therefore cannot knock honest miners out of other
      clusters and then leave only the portfolio's survivor standing. Distinct coldkeys
      are not linkable on-chain, so a multi-coldkey Sybil coalition remains a documented
      limitation and is not solved by this cap.
    - Commit/reveal SLA timeouts are enforced, but local latency never affects weights;
      consensus across independent validators requires deterministic scoring only.
    - Rolling EMA with multiplicative slash: rewards sustained surplus and rapidly zeroes cheaters.
    """

    def __init__(
        self,
        baseline_solver_fn: Callable[[BatchProblem], ExecutionPlan],
        alpha: float = 0.25,
        slash_penalty: float = 0.35,
        sybil_exponent: float = 1.5,
        target_latency_ms: float = 3_000.0,
        commit_sla_ms: float = 5_000.0,
        reveal_sla_ms: float = 3_000.0,
        state_path: Path | str | None = None,
    ) -> None:
        self.baseline_solver_fn = baseline_solver_fn
        self.alpha = alpha
        self.slash_penalty = slash_penalty
        self.sybil_exponent = sybil_exponent
        self.target_latency_ms = target_latency_ms
        self.commit_sla_ms = commit_sla_ms
        self.reveal_sla_ms = reveal_sla_ms
        self.state_path = Path(state_path) if state_path else None
        self.ema_scores: dict[int, float] = {}
        self.last_hotkey_by_uid: dict[int, str] = {}
        self.load_state()

    def load_state(self) -> None:
        if self.state_path is None or not self.state_path.exists():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("state root must be a JSON object")
            ema_raw = raw.get("ema_scores")
            hk_raw = raw.get("last_hotkey_by_uid")
            if ema_raw is None:
                ema_raw = {}
            if hk_raw is None:
                hk_raw = {}
            if not isinstance(ema_raw, dict) or not isinstance(hk_raw, dict):
                raise ValueError("ema_scores and last_hotkey_by_uid must be JSON objects")
            self.ema_scores = {int(k): float(v) for k, v in ema_raw.items()}
            self.last_hotkey_by_uid = {int(k): str(v) for k, v in hk_raw.items()}
        except Exception as exc:
            # Fail closed: silently resetting EMA state on corruption would erase slashes
            # and hotkey-rotation resets, or crash weight submission mid-round.
            raise ValueError(f"invalid EMA state file {self.state_path}: {exc}") from exc

    def save_state(self) -> None:
        if self.state_path is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "ema_scores": {str(k): v for k, v in sorted(self.ema_scores.items())},
            "last_hotkey_by_uid": {str(k): v for k, v in sorted(self.last_hotkey_by_uid.items())},
        }
        tmp_path = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        tmp_path.replace(self.state_path)

    def _latency_multiplier(self, latency_ms: float) -> float:
        if latency_ms <= self.target_latency_ms:
            return 1.0
        if latency_ms >= self.commit_sla_ms:
            return 0.5
        span = max(1.0, self.commit_sla_ms - self.target_latency_ms)
        frac = (latency_ms - self.target_latency_ms) / span
        return 1.0 - 0.5 * frac

    def _slashed_ema(self, prev_ema: float) -> float:
        new_ema = prev_ema * (1.0 - self.slash_penalty)
        if new_ema < 1e-9:
            return 0.0
        return new_ema

    def score_round(
        self,
        problem: BatchProblem,
        submissions: list[MinerSubmission],
    ) -> RoundScoringResult:
        # Compute validator baseline floor (clamped >= 0 so empty/dropping plans cannot profit)
        baseline_plan = self.baseline_solver_fn(problem)
        baseline_ver = verify_plan(problem, baseline_plan)
        baseline_net_micro = max(0, baseline_ver.net_surplus_usdc) if baseline_ver.valid else 0

        details: list[MinerScoreDetail] = []
        valid_indices: list[int] = []
        amm_pair_vecs: dict[int, dict[str, int]] = {}
        fill_vecs: dict[int, dict[str, int]] = {}
        economic_flow_vecs: dict[int, dict[str, int]] = {}
        plans_by_idx: dict[int, ExecutionPlan] = {}
        coldkeys_by_idx: dict[int, str] = {}
        tie_break_by_idx: dict[int, str] = {}
        seen_uids: set[int] = set()
        seen_hotkeys: set[str] = set()

        # Pass 1: hotkey-rotation EMA reset, SLA, commit-reveal, and deterministic plan verification
        for sub in submissions:
            if sub.uid in seen_uids or sub.hotkey in seen_hotkeys:
                details.append(
                    MinerScoreDetail(
                        uid=sub.uid,
                        hotkey=sub.hotkey,
                        coldkey=sub.coldkey,
                        valid=False,
                        slashed=True,
                        reason="duplicate_uid_or_hotkey",
                        commit_latency_ms=sub.commit_latency_ms,
                    )
                )
                continue
            seen_uids.add(sub.uid)
            seen_hotkeys.add(sub.hotkey)
            prev_hk = self.last_hotkey_by_uid.get(sub.uid)
            if prev_hk and prev_hk != sub.hotkey:
                self.ema_scores[sub.uid] = 0.0
            self.last_hotkey_by_uid[sub.uid] = sub.hotkey

            if not sub.signature_valid:
                details.append(
                    MinerScoreDetail(
                        uid=sub.uid,
                        hotkey=sub.hotkey,
                        coldkey=sub.coldkey,
                        valid=False,
                        slashed=True,
                        reason="invalid_signature",
                        commit_latency_ms=sub.commit_latency_ms,
                    )
                )
                continue

            if not sub.commit_hash:
                details.append(
                    MinerScoreDetail(
                        uid=sub.uid,
                        hotkey=sub.hotkey,
                        coldkey=sub.coldkey,
                        valid=False,
                        slashed=True,
                        reason="missing_commit",
                        commit_latency_ms=sub.commit_latency_ms,
                    )
                )
                continue

            if sub.commit_latency_ms > self.commit_sla_ms:
                details.append(
                    MinerScoreDetail(
                        uid=sub.uid,
                        hotkey=sub.hotkey,
                        coldkey=sub.coldkey,
                        valid=False,
                        slashed=True,
                        reason="commit_timeout",
                        commit_latency_ms=sub.commit_latency_ms,
                    )
                )
                continue

            if not sub.coldkey:
                # Fail closed: without a live coldkey the per-coldkey Sybil pre-cap cannot
                # run, so an un-hydrated submission must never be paid.
                details.append(
                    MinerScoreDetail(
                        uid=sub.uid,
                        hotkey=sub.hotkey,
                        coldkey=sub.coldkey,
                        valid=False,
                        slashed=True,
                        reason="missing_coldkey",
                        commit_latency_ms=sub.commit_latency_ms,
                    )
                )
                continue

            if sub.reveal_plan is None or not sub.reveal_salt:
                details.append(
                    MinerScoreDetail(
                        uid=sub.uid,
                        hotkey=sub.hotkey,
                        coldkey=sub.coldkey,
                        valid=False,
                        slashed=True,
                        reason="missing_reveal",
                        commit_latency_ms=sub.commit_latency_ms,
                    )
                )
                continue

            if sub.reveal_latency_ms > self.reveal_sla_ms:
                details.append(
                    MinerScoreDetail(
                        uid=sub.uid,
                        hotkey=sub.hotkey,
                        coldkey=sub.coldkey,
                        valid=False,
                        slashed=True,
                        reason="reveal_timeout",
                        commit_latency_ms=sub.commit_latency_ms,
                    )
                )
                continue

            if not verify_commitment(
                sub.reveal_plan,
                sub.reveal_salt,
                sub.hotkey,
                problem.round_id,
                sub.commit_hash,
            ):
                details.append(
                    MinerScoreDetail(
                        uid=sub.uid,
                        hotkey=sub.hotkey,
                        coldkey=sub.coldkey,
                        valid=False,
                        slashed=True,
                        reason="commit_mismatch",
                        commit_latency_ms=sub.commit_latency_ms,
                    )
                )
                continue

            ver = verify_plan(problem, sub.reveal_plan)
            if not ver.valid:
                details.append(
                    MinerScoreDetail(
                        uid=sub.uid,
                        hotkey=sub.hotkey,
                        coldkey=sub.coldkey,
                        valid=False,
                        slashed=True,
                        reason=f"invalid_plan:{ver.reason}",
                        commit_latency_ms=sub.commit_latency_ms,
                    )
                )
                continue

            fp = fingerprint_plan(sub.reveal_plan)
            excess_micro = max(0, ver.net_surplus_usdc - baseline_net_micro)
            lat_mult = self._latency_multiplier(sub.commit_latency_ms)

            if excess_micro > 0:
                idx_pos = len(details)
                valid_indices.append(idx_pos)
                amm_pair_vecs[idx_pos] = amm_pair_vector(problem, sub.reveal_plan)
                fill_vecs[idx_pos] = fill_surplus_vector(problem, sub.reveal_plan)
                economic_flow_vecs[idx_pos] = economic_flow_vector(problem, sub.reveal_plan)
                plans_by_idx[idx_pos] = sub.reveal_plan
                coldkeys_by_idx[idx_pos] = sub.coldkey
                tie_break_by_idx[idx_pos] = hashlib.sha256(
                    f"{problem.round_id}|{problem.seed}|{sub.hotkey}|{sub.commit_hash}|{sub.uid}".encode("utf-8")
                ).hexdigest()

            details.append(
                MinerScoreDetail(
                    uid=sub.uid,
                    hotkey=sub.hotkey,
                    coldkey=sub.coldkey,
                    valid=True,
                    slashed=False,
                    reason="ok" if excess_micro > 0 else "below_or_equal_baseline",
                    gross_surplus_usdc=ver.gross_surplus_usdc / USDC_MICRO,
                    gas_cost_usdc=ver.gas_cost_usdc / USDC_MICRO,
                    net_surplus_usdc=ver.net_surplus_usdc / USDC_MICRO,
                    excess_surplus_usdc=excess_micro / USDC_MICRO,
                    cow_volume_usdc=ver.cow_volume_usdc / USDC_MICRO,
                    amm_volume_usdc=ver.amm_volume_usdc / USDC_MICRO,
                    filled_intents=ver.filled_intents,
                    commit_latency_ms=sub.commit_latency_ms,
                    latency_multiplier=lat_mult,
                    cluster_fingerprint=fp,
                )
            )

        # Pass 2: Per-coldkey pre-cap BEFORE clustering. Only the strongest plan of each
        # non-empty coldkey enters the clusters. A hotkey that the per-coldkey cap would
        # zero must not first win another cluster and zero honest rivals there, and then
        # leave the same coldkey's surviving hotkey as the only beneficiary.
        total_it = max(1, len(problem.intents))
        pre_best_excess = max((details[idx].excess_surplus_usdc for idx in valid_indices), default=0.0)
        by_coldkey: dict[str, list[int]] = defaultdict(list)
        for idx in valid_indices:
            ck = coldkeys_by_idx.get(idx, "")
            if ck:
                by_coldkey[ck].append(idx)
        capped: set[int] = set()
        for ck_members in by_coldkey.values():
            if len(ck_members) <= 1:
                continue
            winner_idx = max(
                ck_members,
                key=lambda i: (
                    _plan_strength(details[i], total_it, pre_best_excess),
                    tie_break_by_idx.get(i, ""),
                    -details[i].uid,
                ),
            )
            for idx in ck_members:
                if idx != winner_idx:
                    details[idx].reason = "coldkey_duplicate_capped"
                    capped.add(idx)
        valid_indices = [idx for idx in valid_indices if idx not in capped]

        # Pass 3: Connected-component Sybil clustering over near-equivalent economic
        # outcomes, followed by a winner-take-all cluster cap:
        #   * Every near-equivalent plan (exact copies, CoW-surplus redistribution,
        #     token-pair detours, chunking or pool-split variants) lands in one cluster.
        #   * Exactly one member -- the highest deterministic base score
        #     (economics/quality), then hash tie-break -- receives the full cluster cap. Every
        #     other member receives 0. So an attacker cannot create multiple scoring
        #     representatives by submitting distinct routing-group variants, cannot
        #     dilute the winner, and cannot zero an honest winner unless the attacker's
        #     single plan itself has a strictly higher base score (normal competition).
        parent = {idx: idx for idx in valid_indices}

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: int, b: int) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        for pos_i in range(len(valid_indices)):
            idx_a = valid_indices[pos_i]
            d_a = details[idx_a]
            fp_a = d_a.cluster_fingerprint
            cow_a = d_a.cow_volume_usdc
            for pos_j in range(pos_i + 1, len(valid_indices)):
                idx_b = valid_indices[pos_j]
                d_b = details[idx_b]
                fp_b = d_b.cluster_fingerprint
                cow_b = d_b.cow_volume_usdc
                hi_cow = max(cow_a, cow_b)
                same_cow_regime = (hi_cow == 0.0) or (abs(cow_a - cow_b) / hi_cow <= 0.10)
                same_total_outcome = (
                    abs(d_a.excess_surplus_usdc - d_b.excess_surplus_usdc)
                    <= 0.005 * max(d_a.excess_surplus_usdc, d_b.excess_surplus_usdc, 1e-9)
                    and (hi_cow == 0.0 or abs(cow_a - cow_b) <= 0.01 * hi_cow)
                    and abs(d_a.amm_volume_usdc - d_b.amm_volume_usdc)
                    <= 0.01 * max(d_a.amm_volume_usdc, d_b.amm_volume_usdc, 1e-9)
                )
                fill_surplus_l1 = outcome_l1_distance(fill_vecs[idx_a], fill_vecs[idx_b])
                hop_agnostic_match = same_cow_regime and (
                    fill_surplus_l1 <= 0.05
                    or intent_fill_overlap(plans_by_idx[idx_a], plans_by_idx[idx_b], tol=0.001) >= 0.75
                    or intent_fill_overlap(plans_by_idx[idx_a], plans_by_idx[idx_b], tol=0.0) >= 0.60
                    or amm_leg_jaccard(plans_by_idx[idx_a], plans_by_idx[idx_b]) >= 0.60
                )
                economic_flow_l1 = outcome_l1_distance(
                    economic_flow_vecs[idx_a], economic_flow_vecs[idx_b]
                )
                amm_pair_l1 = outcome_l1_distance(
                    amm_pair_vecs[idx_a], amm_pair_vecs[idx_b]
                )
                if (
                    fp_a == fp_b
                    or same_total_outcome
                    or economic_flow_l1 <= 0.025
                    or amm_pair_l1 <= 0.002
                    or hop_agnostic_match
                ):
                    union(idx_a, idx_b)

        clusters: dict[int, list[int]] = defaultdict(list)
        for idx in valid_indices:
            clusters[find(idx)].append(idx)

        best_excess = max((details[idx].excess_surplus_usdc for idx in valid_indices), default=0.0)
        base_scores: dict[int, float] = {}
        for idx in valid_indices:
            d = details[idx]
            completeness = min(1.0, d.filled_intents / total_it)
            d.quality_multiplier = (d.excess_surplus_usdc / best_excess) ** 6 if best_excess > 0 else 1.0
            base_scores[idx] = _plan_strength(d, total_it, best_excess)

        for members in clusters.values():
            k = len(members)
            if k == 1:
                idx = members[0]
                details[idx].cluster_size = 1
                details[idx].sybil_penalty = 1.0
                details[idx].raw_score = base_scores[idx]
                continue

            # Winner-take-all across the whole cluster: one representative only,
            # selected deterministically (base economics/quality, hash tie-break, UID).
            winner = max(
                members,
                key=lambda i: (
                    base_scores[i],
                    tie_break_by_idx.get(i, ""),
                    -details[i].uid,
                ),
            )
            for idx in members:
                details[idx].cluster_size = k
                details[idx].sybil_penalty = 0.0
                details[idx].raw_score = 0.0
                details[idx].reason = "sybil_cluster_inferior_clone"

            details[winner].sybil_penalty = 1.0
            details[winner].raw_score = base_scores[winner]
            details[winner].reason = "ok"

        total_raw = sum(details[idx].raw_score for idx in valid_indices)

        # Pass 4: Round normalization & EMA + multiplicative slash update
        submitted_uids = {sub.uid for sub in submissions}
        ema_processed: set[int] = set()
        for d in details:
            if d.uid in ema_processed:
                # Duplicate UID row: never apply two EMA updates in one round.
                d.round_norm_score = 0.0
                d.ema_score = self.ema_scores.get(d.uid, 0.0)
                continue
            ema_processed.add(d.uid)
            prev_ema = self.ema_scores.get(d.uid, 0.0)
            if d.slashed or d.reason == "below_or_equal_baseline":
                # Absent, slashed, and valid below-baseline submissions all decay at the
                # same multiplicative rate; camping on a zero-scoring baseline plan must
                # not preserve EMA faster than being absent.
                new_ema = self._slashed_ema(prev_ema)
                d.round_norm_score = 0.0
            else:
                norm = (d.raw_score / total_raw) if total_raw > 0 else 0.0
                d.round_norm_score = norm
                new_ema = (1.0 - self.alpha) * prev_ema + self.alpha * norm
                if new_ema < 1e-9:
                    new_ema = 0.0
            self.ema_scores[d.uid] = new_ema
            d.ema_score = new_ema

        # UIDs absent from this round's submissions (e.g. dropped from metagraph
        # discovery after clearing axon metadata) never reach the slash paths above.
        # Apply the same multiplicative EMA slash so stale weight cannot persist.
        for uid in sorted(self.ema_scores):
            if uid not in submitted_uids:
                self.ema_scores[uid] = self._slashed_ema(self.ema_scores[uid])

        self.save_state()

        return RoundScoringResult(
            round_id=problem.round_id,
            baseline_surplus_usdc=baseline_net_micro / USDC_MICRO,
            baseline_net_surplus_micro=baseline_net_micro,
            details=details,
            weights=self.normalized_weights(),
        )

    def normalized_weights(self) -> dict[int, float]:
        """Return L1-normalized EMA weights summing to 1.0 (or all zeros if no positive EMA)."""
        total = sum(v for v in self.ema_scores.values() if v > 0.0)
        if total <= 0.0:
            return {uid: 0.0 for uid in self.ema_scores}
        return {uid: (v / total if v > 0.0 else 0.0) for uid, v in sorted(self.ema_scores.items())}

    def u16_weights(self) -> tuple[list[int], list[int]]:
        """Convert normalized weights to Bittensor u16 integer weight vectors.

        Uses deterministic largest-remainder allocation so the vector sums to at
        most 65535 for any number of positive-EMA UIDs (the old round-and-clamp
        path could overflow when hundreds of UIDs each rounded up).
        """
        norm = self.normalized_weights()
        positives = [(uid, float(w)) for uid, w in sorted(norm.items()) if w > 0.0]
        if not positives:
            return [], []
        scaled = [(uid, w * U16_MAX) for uid, w in positives]
        floors: dict[int, int] = {uid: int(x) for uid, x in scaled}
        total_floors = sum(floors.values())
        if total_floors > U16_MAX:
            # Defensive: guard against tiny float normalization overshoots.
            excess = total_floors - U16_MAX
            for uid, _ in sorted(scaled, key=lambda item: (-item[1], item[0])):
                if excess <= 0:
                    break
                take = min(floors[uid], excess)
                floors[uid] -= take
                excess -= take
        remaining = U16_MAX - sum(floors.values())
        order = sorted(
            scaled,
            key=lambda item: (-(item[1] - int(item[1])), item[0]),
        )
        for uid, _ in order:
            if remaining <= 0:
                break
            if floors[uid] < U16_MAX:
                floors[uid] += 1
                remaining -= 1
        uids: list[int] = []
        weights: list[int] = []
        for uid in sorted(floors):
            if floors[uid] > 0:
                uids.append(uid)
                weights.append(floors[uid])
        return uids, weights
