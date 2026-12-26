"""End-to-end red-team tournament across FastAPI miners with real Bittensor sr25519 signatures."""

import httpx
import pytest

from clearnet.chain.subtensor import create_ephemeral_keypair, sign_message
from clearnet.network.miner_server import create_miner_app
from clearnet.network.validator_node import MinerEndpoint, ValidatorEngine
from clearnet.scoring.mechanism import IncentiveMechanism
from clearnet.solvers.attacks import (
    ConservationCheaterSolver,
    DoubleSpendPoolSolver,
    SybilCopierSolver,
    TamperedRevealSolver,
)
from clearnet.solvers.baseline import BaselineGreedySolver
from clearnet.solvers.cow_hybrid_solver import CowRingHybridSolver
from clearnet.solvers.split_solver import MultiPoolSplitSolver


def _make_endpoint(uid: int, name: str, solver) -> MinerEndpoint:
    kp = create_ephemeral_keypair()
    app = create_miner_app(
        solver=solver,
        hotkey_signer=lambda msg, k=kp: sign_message(k, msg),
        hotkey_ss58=kp.ss58_address,
    )
    transport = httpx.ASGITransport(app=app)
    return MinerEndpoint(
        uid=uid,
        hotkey=kp.ss58_address,
        name=name,
        base_url=f"http://{name}.local",
        coldkey=f"ck_{uid}",
        transport=transport,
    )


@pytest.mark.asyncio
async def test_e2e_15_round_redteam_tournament():
    cow = CowRingHybridSolver()
    split = MultiPoolSplitSolver()
    base = BaselineGreedySolver()

    miners = [
        _make_endpoint(0, "baseline", base),
        _make_endpoint(1, "multipool_split", split),
        _make_endpoint(2, "cow_hybrid", cow),
        _make_endpoint(3, "cheat_conservation", ConservationCheaterSolver(cow)),
        _make_endpoint(4, "cheat_double_spend", DoubleSpendPoolSolver()),
        _make_endpoint(5, "cheat_tampered_reveal", TamperedRevealSolver(cow)),
        # 3 Sybil copies cloning MultiPoolSplitSolver
        _make_endpoint(6, "sybil_split_a", SybilCopierSolver(split)),
        _make_endpoint(7, "sybil_split_b", SybilCopierSolver(split)),
        _make_endpoint(8, "sybil_split_c", SybilCopierSolver(split)),
    ]

    mech = IncentiveMechanism(
        baseline_solver_fn=BaselineGreedySolver().solve,
        alpha=0.3,
        slash_penalty=0.35,
        sybil_exponent=1.5,
        target_latency_ms=10_000.0,
        commit_sla_ms=15_000.0,
    )
    validator = ValidatorEngine(
        miners=miners,
        mechanism=mech,
        commit_timeout_s=15.0,
        verify_signatures=True,
    )

    # First verify isolated 1 unique split solver beats 3 Sybil copies?
    # Note: here uid 1, 6, 7, 8 ALL share the exact same split plan (cluster size k=4).
    # Let's assert all cheaters == 0, baseline == 0, cow_hybrid dominates split!
    rounds = await validator.run_tournament(num_rounds=15, base_seed=42000)
    assert len(rounds) == 15

    w = rounds[-1].scoring.weights
    split_cluster_weight = sum(w[u] for u in (1, 6, 7, 8))
    assert w[2] > split_cluster_weight > 0.0, f"expected cow > split cluster > 0, got {w}"
    for r in rounds:
        positive_split = [d.uid for d in r.scoring.details if d.uid in (1, 6, 7, 8) and d.raw_score > 0.0]
        assert len(positive_split) == 1, f"expected 1 WTA rep in split cluster, got {positive_split}"
    assert w[0] == 0.0, f"baseline should earn 0 weight, got {w[0]}"
    assert w[3] == 0.0, f"conservation cheater should be 0, got {w[3]}"
    assert w[4] == 0.0, f"double-spend cheater should be 0, got {w[4]}"
    assert w[5] == 0.0, f"tampered-reveal cheater should be 0, got {w[5]}"
    assert abs(sum(w.values()) - 1.0) < 1e-6


@pytest.mark.asyncio
async def test_e2e_sybil_total_weight_capped_at_unique():
    """Compare unique MultiPoolSplitSolver vs 3 Sybil copies against Cow: copies never amplify share."""
    cow = CowRingHybridSolver()
    split = MultiPoolSplitSolver()

    # Scenario A: 1 honest split miner + 1 cow miner
    m_solo = [
        _make_endpoint(1, "cow", cow),
        _make_endpoint(2, "split_solo", split),
    ]
    v_solo = ValidatorEngine(
        miners=m_solo,
        mechanism=IncentiveMechanism(
            baseline_solver_fn=BaselineGreedySolver().solve,
            target_latency_ms=10_000.0,
            commit_sla_ms=15_000.0,
        ),
        commit_timeout_s=15.0,
        verify_signatures=True,
    )
    r_solo = await v_solo.run_tournament(num_rounds=8, base_seed=9900)
    solo_split_share = r_solo[-1].scoring.weights[2]

    # Scenario B: 3 Sybil copies of split miner + 1 cow miner
    m_sybil = [
        _make_endpoint(1, "cow", cow),
        _make_endpoint(2, "sybil_1", SybilCopierSolver(split)),
        _make_endpoint(3, "sybil_2", SybilCopierSolver(split)),
        _make_endpoint(4, "sybil_3", SybilCopierSolver(split)),
    ]
    v_sybil = ValidatorEngine(
        miners=m_sybil,
        mechanism=IncentiveMechanism(
            baseline_solver_fn=BaselineGreedySolver().solve,
            target_latency_ms=10_000.0,
            commit_sla_ms=15_000.0,
        ),
        commit_timeout_s=15.0,
        verify_signatures=True,
    )
    r_sybil = await v_sybil.run_tournament(num_rounds=8, base_seed=9900)
    sybil_total_share = sum(r_sybil[-1].scoring.weights[u] for u in (2, 3, 4))

    # Winner-take-all cluster cap: aggregate coalition score equals at most one solo
    # split solver (never amplified by running 3 copies). In each round at most one
    # cluster member can receive positive raw score.
    assert sybil_total_share == pytest.approx(solo_split_share, rel=1e-9)
    last = r_sybil[-1].scoring
    positive_sybil = [d.uid for d in last.details if d.uid in (2, 3, 4) and d.raw_score > 0.0]
    assert len(positive_sybil) <= 1
