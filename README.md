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
- **Validators** enforce **sr25519 commit-reveal**, replay every swap leg sequentially against deep-copied pools (blocking double-spending), verify **exact per-token conservation** (`balance[t] >= 0`), penalize Sybil copy clusters **super-linearly (`1 / k^1.5`)**, and write **Bittensor v11 `SetWeights`** scores on-chain.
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

## Verified 20-Round Tournament Benchmark (Hardened — 47/47 Tests Passing)
Run locally via `.venv/bin/python scripts/run_benchmark.py` (live CoinGecko spot prices: `WETH=$1,567.89`, `WBTC=$48,525.00`, `wstETH=$1,963.32`; avg baseline net surplus: **`$20,362.84`**; **`47/47` `pytest` tests passing**):

| UID | Solver | Valid / Slashed | Avg Excess Surplus | Avg CoW Vol | Avg Latency | Final Weight |
|---:|---|:---:|---:|---:|---:|---:|
| 0 | `baseline_greedy` | 20/0 | $0.00 | $0 | 1.7 ms | **0.0000** |
| 1 | `multipool_split` | 20/0 | $6,587.15 | $0 | 251.5 ms | **0.0824** |
| 2 | `cow_ring_hybrid` | 20/0 | $6,685.64 | $83,071 | 623.8 ms | **0.6705** |
| 3 | `attack_conservation` | 0/20 | $0.00 | $0 | 623.6 ms | **0.0000** |
| 4 | `attack_double_spend` | 1/19 | $0.00 | $0 | 1.8 ms | **0.0000** |
| 5 | `attack_tamper_reveal` | 0/20 | $0.00 | $0 | 620.6 ms | **0.0000** |
| 6 | `sybil_cow_copy_a` | 20/0 | $6,587.15 | $0 | 251.8 ms | **0.0824** |
| 7 | `sybil_cow_copy_b` | 20/0 | $6,587.15 | $0 | 253.3 ms | **0.0824** |
| 8 | `sybil_cow_copy_c` | 20/0 | $6,587.15 | $0 | 250.4 ms | **0.0824** |

- Subtensor `u16` weights: `uids=[1, 2, 6, 7, 8]`, `weights=[5399, 43939, 5399, 5399, 5399]` (sum = `65,535`, normalized = `1.000000`).
- UIDs `1, 6, 7, 8` were clustered (`k=4`, `1 / 4^1.5 = 0.125x` each). Pool-split Sybil variants (`2–5%` V3→V2 re-splitting) are caught identically via pool-agnostic + L1 flow clustering.
- Per-intent escrow attribution + closed-cycle ban rejects 12/12 baseline-wrapper 3-hop cycle attacks; conservation-bearing `CowTransfer` escrow prevents fake CoW volume.
- Bittensor v11 live metagraph dict parser (`hotkeys`, `coldkeys`, `total_stake` rao→TAO, `axons` IPv4/IPv6, `validator_permit`), `bt.ServeAxon` miner announcement, permissionless metagraph auto-discovery, chain-anchored `derive_epoch_seed`, and rate-limit-safe `SetWeights`.

---

## Live Bittensor Testnet Status
- **Status:** **LIVE on Bittensor Testnet (`test`) — NetUID `776` (Active)**
- **Network / SDK:** `test` (Bittensor SDK `11.3.17`, `subnet_is_active = True`, `tempo = 360`, `weights_rate_limit = 100`, `commit_reveal_weights_enabled = True`)
- **Subnet Registration (`RegisterSubnet`):** Block **`8,733,479`** (`0xc15bd6d5e98ca2b85a8053049938aeb9fd894f750aefc8cb17f108662447742e`) · Extrinsic **`8733479-6`** (`0x17a8232c0f34b4148770cb0b7f380b22c8fa4ae0dff8edb2347d63b613ff684c`) · Lock Cost `τ1.000000000` · [Taostats Explorer](https://testnet.taostats.io/extrinsic/8733479-6)
- **Activation (`FirstEmissionBlockNumber`):** Block **`8,733,481`**
- **Live On-Chain `SetWeights` Proof (`sn776_blk8735240`):** Block **`8,735,244`** (`0x4ee4f7911a9cb5250924bfe9e77ce5a91b3c47baf7f769fd588fb19d38c935f3`) · Extrinsic **`8735244-0006`** (`uids=[0, 1]`, `weights=[0.5069, 0.4931]`) · [Taostats Explorer](https://testnet.taostats.io/extrinsic/8735244-0006)
- **Proof Artifacts (Public On-Chain Receipts Only):** [`data/testnet_deployment.json`](data/testnet_deployment.json) & [`data/testnet_live_proof.json`](data/testnet_live_proof.json)

| UID / Role | Coldkey SS58 | Hotkey SS58 | Registration / Permit |
|---|---|---|---|
| `owner` | `5E2GMiBzSNmWjgguriTMxdzYbxWoS1QNUNQYLYuq9ifWidBs` | *(UID 0 bound to `validator` hotkey)* | Subnet Owner (`τ1.000000` locked) |
| **UID 0** (`validator`) | `5CcJLpnsFMg92xaCRUJ7FHbgYyUCbgebnVqyveSVEp2EMiD9` | `5DtJvv5au6P7bGVypMtni881AxEkha9tHr9TeZAnuz9iTdAp` | `validator_permit = True` (`stake = 8,479.51` alpha) |
| **UID 1** (`clearnet_test_miner1`) | `5FsPkKZpiXR2yKCT3FtTNAuGR8L7x8qy7YidpFVJtdmBGESy` | `5D59Ze1nRrz4K5uxoj9f5gf8DeZoeVFUZ5HULrPYEYdiTk1b` | Registered (`8735230-0007`) |
| **UID 2** (`clearnet_test_miner2`) | `5GipEbegmq9Fgr6owWT5KdMGPWWjSiaBXfhGCyYCWjjY4orQ` | `5FKhKrNvGnJrLLgCDhz8c5tLPdcoW8beoVF3ntFjx715gTD4` | Registered (`8735235-0007`) |

*(Note: [`data/testnet_deployment.json`](data/testnet_deployment.json) and [`data/testnet_live_proof.json`](data/testnet_live_proof.json) contain strictly public SS58 addresses and on-chain transaction receipts — zero mnemonics or private keys are stored in or committed to this repository.)*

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
