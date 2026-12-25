# ClearNet — Decentralized Batch-Auction & Concentrated-Liquidity Clearing Solver Subnet

**2026 Bittensor Global Hackathon · Track 1: Build a Subnet**  
**Live Clearing Floor Dashboard:** https://clearnet-subnet.vercel.app  
**First-Draft Demo Video:** https://github.com/koredeve/clearnet-subnet/releases/tag/v0.1.0-checkpoint2  
Built natively on **Bittensor SDK v11 (`11.3.17`)**, **FastAPI**, **React/Vite**, and **deterministic integer / high-precision `Decimal` AMM math** (zero LLM judges, strict per-intent escrow conservation).

---

## Why ClearNet Exists
On-chain DEX routing is trapped between two bad options: permissioned solver cartels (slow, opaque fee extraction) or naive single-pool swaps (slippage, tick crossings, and zero peer-to-peer Coincidence-of-Wants netting).

**ClearNet** turns optimal batch-auction clearing into an open Bittensor market:
- **Miners (Solvers)** compete each round to find the highest net-surplus execution plan across **Uniswap V2**, **multi-tick Uniswap V3**, **Curve StableSwap**, and **peer-to-peer CoW rings** (direct opposing pairs + 3-way directed cycles).
- **Validators** enforce **sr25519 commit-reveal**, replay every swap leg sequentially against deep-copied pools (blocking double-spending), verify **exact per-token conservation** (`balance[t] >= 0`), defeat Sybil clones via **UID-symmetric cluster-cap (`1 / m^1.5` tie-split, `0` on inferior clones)**, and write **Bittensor v11 `SetWeights`** scores on-chain.
- **Consumers (Wallets / Aggregators)** hit `POST /v1/solve` on the gateway to receive verified, surplus-maximizing clearing plans.

---

## Architecture

```mermaid
flowchart LR
    U["Wallets & Aggregators"] -->|"POST /v1/solve"| G["ClearNet Consumer Gateway\n(FastAPI + CORS)"]
    G -->|"BatchProblem + live spot"| V["Validator Node\n(sr25519 + Deterministic Verifier)"]
    V -->|"1. /v1/commit (SHA-256)"| M1["Miner: CowRingHybrid"]
    V -->|"1. /v1/commit"| M2["Miner: MultiPoolSplit"]
    V -->|"1. /v1/commit"| M3["Adversarial / Sybil Miners"]
    M1 -->|"2. /v1/reveal"| V
    M2 -->|"2. /v1/reveal"| V
    M3 -->|"2. /v1/reveal"| V
    V -->|"3. Verify V2/V3/Curve + CoW\n+ Sybil Penalty + EMA Slash"| C["Bittensor Subtensor (v11)\nSetWeights"]
    G -->|"REST Telemetry"| D["Clearing Floor Dashboard\n(React + Vite + SVG Ring)"]
```

---

## Verified 20-Round Tournament Benchmark (Hardened — 62/62 Tests Passing)
Run locally via `.venv/bin/python scripts/run_benchmark.py` (live CoinGecko spot prices: `WETH=$1,565.83`, `WBTC=$49,311.00`, `wstETH=$1,960.49`; avg baseline net surplus: **`$20,362.81`**; **`62/62` `pytest` tests passing**):

| UID | Solver | Valid / Slashed | Avg Excess Surplus | Avg CoW Vol | Avg Latency | Final Weight |
|---:|---|:---:|---:|---:|---:|---:|
| 0 | `baseline_greedy` | 20/0 | $0.00 | $0 | 909.3 ms | **0.0000** |
| 1 | `multipool_split` | 20/0 | $6,599.60 | $0 | 980.6 ms | **0.0784** |
| 2 | `cow_ring_hybrid` | 20/0 | $6,698.02 | $83,071 | 1677.6 ms | **0.6862** |
| 3 | `attack_conservation` | 0/20 | $0.00 | $0 | 1689.6 ms | **0.0000** |
| 4 | `attack_double_spend` | 1/19 | $0.00 | $0 | 859.7 ms | **0.0000** |
| 5 | `attack_tamper_reveal` | 0/20 | $0.00 | $0 | 1573.7 ms | **0.0000** |
| 6 | `sybil_cow_copy_a` | 20/0 | $6,599.60 | $0 | 1105.9 ms | **0.0785** |
| 7 | `sybil_cow_copy_b` | 20/0 | $6,599.60 | $0 | 1113.6 ms | **0.0785** |
| 8 | `sybil_cow_copy_c` | 20/0 | $6,599.60 | $0 | 1045.3 ms | **0.0785** |

- Subtensor `u16` weights: `uids=[1, 2, 6, 7, 8]`, `weights=[5135, 44969, 5143, 5143, 5143]` (sum = `65,533`, normalized = `1.000000`).
- UIDs `1, 6, 7, 8` were clustered (`k=4`). Anti-Sybil allocation uses **UID-symmetric cluster-cap (`1 / m^1.5` tie-split for identical top plans, `0.0000` for inferior clones)** with structural matching narrowed so distinct multi-chunk solvers (e.g. `MultiPoolSplitSolver` `n_chunks = 1, 2, 4, 8, 12, 16, 24`) stay independent (`cluster_size = 1`) and never falsely zero each other, while lower-UID copies can never hijack a higher-UID honest solver. Reinforced by `(excess/best)^6` quality convexity, per-coldkey duplicate UID capping, and hotkey-rotation EMA reset.
- Per-intent escrow attribution + DFS directed-graph acyclicity blocks both endpoint reversals (`12/12` seeds) and intermediate-token cycles (`WETH->USDC->WBTC->USDC->USDT`), while preserving cross-intent CoW rings.
- Canonical `problem_hash` binding + TTL-protected LRU caching + `asyncio.to_thread` execution + per-IP rate limiting defend `/v1/commit` and `/v1/solve` against cache poisoning, flood eviction, and event-loop blocking. Validator discovery blocks private/loopback/cloud-metadata SSRF IPs and persists EMA state cleanly.

---

## Live Bittensor Testnet Status
- **Status:** **LIVE on Bittensor Testnet (`test`) — NetUID `776` (Active, 3 Neurons + 2 On-Chain `ServeAxon` Announcements)**
- **Network / SDK:** `test` (Bittensor SDK `11.3.17`, `subnet_is_active = True`, `tempo = 360`, `weights_rate_limit = 100`, `commit_reveal_weights_enabled = True`)
- **Subnet Registration (`RegisterSubnet`):** Block **`8,733,479`** (`0xc15bd6d5e98ca2b85a8053049938aeb9fd894f750aefc8cb17f108662447742e`) · Extrinsic **`8733479-6`** (`0x17a8232c0f34b4148770cb0b7f380b22c8fa4ae0dff8edb2347d63b613ff684c`) · Lock Cost `τ1.000000000` · [Taostats Explorer](https://testnet.taostats.io/extrinsic/8733479-6)
- **Activation (`FirstEmissionBlockNumber`):** Block **`8,733,481`**
- **End-to-End Live HTTP Commit-Reveal -> `SetWeights` (`sn776_blk8735670`):** Auto-discovered **UID 1** (`cow_ring_hybrid`) & **UID 2** (`multipool_split`) from the live NetUID `776` metagraph (`ServeAxon` announcements `8735407-0006` & `8735410-0006` at `105.127.13.128:8091/:8092`), executed real HTTP `/v1/commit` + `/v1/reveal` with live `sr25519` verification (`baseline=$20,706.70`, `clusters=[(1, 1), (2, 1)]`, `weights={1: 0.5154, 2: 0.4846}`), and submitted live on-chain `SetWeights` at Block **`8,735,674`** (`0xc0e6b3bfe177b12c4d41a3ea1d9648eb59aa28a93ddca0d7649eb27e5e2f87d0`), Extrinsic **`8735675-0007`** ([Taostats Explorer](https://testnet.taostats.io/extrinsic/8735675-0007)). *(Previous pre-HTTP weights commit `8735244-0006` was already verified revealed & applied on-chain at block `8,735,590`: `{0: 0.506852, 1: 0.493148}`. Miner endpoints at `105.127.13.128` ran on local NAT for the live verification rounds rather than an always-on cloud host.)*
- **Proof Artifacts (Public On-Chain Receipts Only):** [`data/testnet_deployment.json`](data/testnet_deployment.json), [`data/testnet_live_proof.json`](data/testnet_live_proof.json), & [`data/testnet_live_http_proof.json`](data/testnet_live_http_proof.json)

| UID / Role | On-Chain Coldkey SS58 | Hotkey SS58 | Axon / On-Chain Receipts |
|---|---|---|---|
| **UID 0** (`owner` / validator hotkey) | `5E2GMiBzSNmWjgguriTMxdzYbxWoS1QNUNQYLYuq9ifWidBs` | `5DtJvv5au6P7bGVypMtni881AxEkha9tHr9TeZAnuz9iTdAp` | Subnet Owner + `validator_permit = True` (`stake = 8,733.66` alpha); `SetWeights` commits `8735244-0006` & `8735675-0007`. Separate validator wallet coldkey: `5CcJLpnsFMg92xaCRUJ7FHbgYyUCbgebnVqyveSVEp2EMiD9`. |
| **UID 1** (`clearnet_test_miner1`) | `5FsPkKZpiXR2yKCT3FtTNAuGR8L7x8qy7YidpFVJtdmBGESy` | `5D59Ze1nRrz4K5uxoj9f5gf8DeZoeVFUZ5HULrPYEYdiTk1b` | `105.127.13.128:8091` · Reg `8735230-0007` · ServeAxon `8735407-0006` · Weight `0.5154` (`8735675-0007`) |
| **UID 2** (`clearnet_test_miner2`) | `5GipEbegmq9Fgr6owWT5KdMGPWWjSiaBXfhGCyYCWjjY4orQ` | `5FKhKrNvGnJrLLgCDhz8c5tLPdcoW8beoVF3ntFjx715gTD4` | `105.127.13.128:8092` · Reg `8735235-0007` · ServeAxon `8735410-0006` · Weight `0.4846` (`8735675-0007`) |

*(Note: [`data/testnet_deployment.json`](data/testnet_deployment.json), [`data/testnet_live_proof.json`](data/testnet_live_proof.json), and [`data/testnet_live_http_proof.json`](data/testnet_live_http_proof.json) contain strictly public SS58 addresses and on-chain transaction receipts — zero mnemonics or private keys are stored in or committed to this repository.)*

---

## Quickstart

### 1. Run Tests & Benchmark
```bash
.venv/bin/pytest -v
.venv/bin/python scripts/run_benchmark.py
```

### 2. Start Gateway + Interactive Clearing Floor Dashboard
```bash
# Terminal 1 — FastAPI gateway (port 8080)
.venv/bin/uvicorn clearnet.network.gateway:create_gateway_app --factory --port 8080

# Terminal 2 — React/Vite dashboard (port 5173)
cd dashboard && npm install && npm run dev
```
Open `http://localhost:5173` and click **Run Live Clearing Round** to run an in-process 9-miner `sr25519` commit-reveal simulation across 3 honest tiers, 3 attackers, and 3 Sybil clones.

### 3. Run Permissionless Miners & Validator on Bittensor
```bash
# Start miner 1 (CowRingHybridSolver) and announce endpoint on Subtensor via bt.ServeAxon
.venv/bin/python scripts/run_miner.py --solver cow_ring_hybrid --wallet clearnet_test_miner1 --netuid <NETUID> --serve-axon --external-ip <PUBLIC_IP> --port 8091

# Start miner 2 (MultiPoolSplitSolver)
.venv/bin/python scripts/run_miner.py --solver multipool_split --wallet clearnet_test_miner2 --netuid <NETUID> --serve-axon --external-ip <PUBLIC_IP> --port 8092

# Run validator (permissionlessly discovers axon-serving miners from live metagraph + anchors epochs to chain block)
.venv/bin/python scripts/run_validator.py --netuid <NETUID> --live-weights
```

### 4. Deploy to Bittensor Testnet
```bash
# Pre-flight check (safe dry-run)
.venv/bin/python scripts/deploy_testnet.py --dry-run

# Live deployment once owner holds >= 1.5 test TAO
.venv/bin/python scripts/deploy_testnet.py --execute
```

---

## Documentation
- [Incentive Mechanism & Math Spec](docs/INCENTIVE_MECHANISM.md)
- [Go-To-Market & Commercial Sustainability](docs/GTM_PITCH.md)
- [Demo Video Script (2:45)](docs/DEMO_SCRIPT.md)
