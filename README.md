# ClearNet — Decentralized Batch-Auction & Concentrated-Liquidity Clearing Solver Subnet

**2026 Bittensor Global Hackathon · Track 1: Build a Subnet**  
**Live Clearing Floor Dashboard:** https://clearnet-subnet.vercel.app  
**First-Draft Demo Video:** https://github.com/koredeve/clearnet-subnet/releases/tag/v0.1.0-checkpoint2  
Built natively on **Bittensor SDK v11 (`11.3.17`)**, **FastAPI**, **React/Vite**, and **exact deterministic integer/Decimal AMM math** (zero LLM judges, zero floating-point rounding exploits).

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

## Verified 20-Round Tournament Benchmark (Post-Audit Hardened)
Run locally via `.venv/bin/python scripts/run_benchmark.py` (live CoinGecko spot prices: `WETH=$1,564.75`, `WBTC=$48,434.00`, `wstETH=$1,959.07`; avg baseline net surplus: **`$20,326.42`**; **`42/42` `pytest` tests passing**):

| UID | Solver | Valid / Slashed | Avg Excess Surplus | Avg CoW Vol | Avg Latency | Final Weight |
|---:|---|:---:|---:|---:|---:|---:|
| 0 | `baseline_greedy` | 20/0 | $0.00 | $0 | 3.8 ms | **0.0000** |
| 1 | `multipool_split` | 20/0 | $6,624.74 | $0 | 485.1 ms | **0.0822** |
| 2 | `cow_ring_hybrid` | 20/0 | $6,729.58 | $84,384 | 1198.7 ms | **0.6711** |
| 3 | `attack_conservation` | 0/20 | $0.00 | $0 | 1207.2 ms | **0.0000** |
| 4 | `attack_double_spend` | 0/20 | $0.00 | $0 | 3.0 ms | **0.0000** |
| 5 | `attack_tamper_reveal` | 0/20 | $0.00 | $0 | 1191.0 ms | **0.0000** |
| 6 | `sybil_cow_copy_a` | 20/0 | $6,624.74 | $0 | 501.8 ms | **0.0822** |
| 7 | `sybil_cow_copy_b` | 20/0 | $6,624.74 | $0 | 502.5 ms | **0.0822** |
| 8 | `sybil_cow_copy_c` | 20/0 | $6,624.74 | $0 | 503.5 ms | **0.0822** |

- Subtensor `u16` weights: `uids=[1, 2, 6, 7, 8]`, `weights=[5389, 43980, 5389, 5389, 5389]` (sum = `1.000000`).
- UIDs `1, 6, 7, 8` emitted identical split plans and were automatically detected as a `k=4` Sybil cluster (`1 / 4^1.5 = 0.125x` each).
- All 3 adversarial attack miners were caught and slashed **20/20 rounds (`0.0000` weight)**.
- Hardened against DeepSeek-V4.1 adversarial audit findings: rate-scaled Curve LST math (`wstETH/WETH`), CoW-jitter-immune economic fingerprinting, intermediate `running_balance` funding check, truthful unrouted CoW volume derivation, empty-plan rejection + quadratic completeness multiplier, and idempotent full-budget `deploy_testnet.py`.

---

## Live Bittensor Testnet Status
- **Network:** `test` (Bittensor SDK `11.3.17`)
- **Queried Subnet Registration Cost:** `τ1.000000000` (`NetworkMinLockCost = 1,000,000,000 rao`)
- **Status:** Dedicated testnet-only wallets created locally in `~/.bittensor/wallets/`. Live `btcli -n test query balance` verified **`τ2.000000000`** on `clearnet_test_owner`. Chain-wide `NetworkRateLimit` is `720` blocks (`NetUID 771` at block `8,729,879`; `NetUID 772` at block `8,730,599`; next open slot at block **`8,731,319`** — ready for `.venv/bin/python scripts/deploy_testnet.py --execute` immediately when the window opens; `start_call_delay = 0`).

| Role | Coldkey SS58 | Hotkey SS58 |
|---|---|---|
| `owner` | `5E2GMiBzSNmWjgguriTMxdzYbxWoS1QNUNQYLYuq9ifWidBs` | *(coldkey owner)* |
| `validator` | `5CcJLpnsFMg92xaCRUJ7FHbgYyUCbgebnVqyveSVEp2EMiD9` | `5DtJvv5au6P7bGVypMtni881AxEkha9tHr9TeZAnuz9iTdAp` |
| `miner1` | `5FsPkKZpiXR2yKCT3FtTNAuGR8L7x8qy7YidpFVJtdmBGESy` | `5D59Ze1nRrz4K5uxoj9f5gf8DeZoeVFUZ5HULrPYEYdiTk1b` |
| `miner2` | `5GipEbegmq9Fgr6owWT5KdMGPWWjSiaBXfhGCyYCWjjY4orQ` | `5FKhKrNvGnJrLLgCDhz8c5tLPdcoW8beoVF3ntFjx715gTD4` |

*(No mnemonics or private keys are stored in or committed to this repository.)*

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
Open `http://localhost:5173` and click **Run Live Clearing Round** to execute a live 9-miner `sr25519` commit-reveal round and inspect the hexagonal CoW ring + AMM split legs.

### 3. Run Standalone Miners & Validator
```bash
# Start miner 1 (CowRingHybridSolver)
.venv/bin/python scripts/run_miner.py --solver cow_ring_hybrid --wallet clearnet_test_miner1 --port 8091

# Start miner 2 (MultiPoolSplitSolver)
.venv/bin/python scripts/run_miner.py --solver multipool_split --wallet clearnet_test_miner2 --port 8092

# Run validator (dry-run weights until NetUID is live)
.venv/bin/python scripts/run_validator.py \
  --miners 1:5D59Ze1nRrz4K5uxoj9f5gf8DeZoeVFUZ5HULrPYEYdiTk1b:cow:http://127.0.0.1:8091,2:5FKhKrNvGnJrLLgCDhz8c5tLPdcoW8beoVF3ntFjx715gTD4:split:http://127.0.0.1:8092 \
  --rounds 5 --interval 4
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
