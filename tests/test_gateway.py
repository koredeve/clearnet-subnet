"""Integration tests for the ClearNet FastAPI Consumer Gateway."""

from pathlib import Path

import httpx
import pytest

from clearnet.engine.generator import generate_batch
from clearnet.network.gateway import create_gateway_app


@pytest.mark.asyncio
async def test_gateway_end_to_end(tmp_path: Path):
    telemetry_file = tmp_path / "rounds.jsonl"
    deployment_file = tmp_path / "testnet_deployment.json"
    app = create_gateway_app(telemetry_path=telemetry_file, deployment_path=deployment_file)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # 1. Health
        r_health = await client.get("/health")
        assert r_health.status_code == 200
        assert r_health.json()["status"] == "ok"

        # 2. Testnet status (undeployed default)
        r_net = await client.get("/v1/testnet-status")
        assert r_net.status_code == 200
        net = r_net.json()
        assert net["deployed"] is False
        assert net["network"] == "test"
        assert net["owner_coldkey"].startswith("5")

        # 3. Direct /v1/solve
        problem = generate_batch("gw_solve_1", seed=31415)
        r_solve = await client.post("/v1/solve", json=problem.model_dump())
        assert r_solve.status_code == 200
        s_data = r_solve.json()
        assert s_data["verification"]["valid"] is True
        assert s_data["excess_surplus_usdc"] >= 0.0

        # 4. Live interactive /v1/demo-round
        r_demo = await client.post("/v1/demo-round")
        assert r_demo.status_code == 200
        demo = r_demo.json()
        assert demo["telemetry"]["round_id"] == "round_001"
        assert len(demo["telemetry"]["scoring"]["details"]) == 9
        assert all(
            str(d["coldkey"]).startswith("demo_coldkey_")
            for d in demo["telemetry"]["scoring"]["details"]
        )
        topo = demo["topology"]
        assert topo["round_id"] == "round_001"
        assert len(topo["tokens"]) == 6
        assert len(topo["amm_legs"]) > 0

        # 5. /v1/latest-topology matches
        r_topo = await client.get("/v1/latest-topology")
        assert r_topo.status_code == 200
        assert r_topo.json()["round_id"] == "round_001"

        # 6. /v1/leaderboard & /v1/rounds populated with solver names
        r_lb = await client.get("/v1/leaderboard")
        assert r_lb.status_code == 200
        lb = r_lb.json()
        assert lb["rounds_indexed"] == 1
        assert len(lb["leaderboard"]) == 9
        assert any(row["solver_name"] == "cow_ring_hybrid" for row in lb["leaderboard"])
        assert any(row["last_slashed"] is True for row in lb["leaderboard"])

        r_rounds = await client.get("/v1/rounds?limit=10")
        assert r_rounds.status_code == 200
        assert r_rounds.json()["count"] == 1
