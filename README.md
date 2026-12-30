![ClearNet Banner](assets/clearnet-banner.png)

# ClearNet — Decentralized Batch-Auction & Concentrated-Liquidity Clearing Solver Subnet

**2026 Bittensor Global Hackathon · Track 1: Build a Subnet**<br>
**Hosted Clearing Floor Dashboard (verified 20-round snapshot):** https://clearnet-subnet.vercel.app<br>
**Demo & Pitch Video (v5 — Click-Through Screen Capture + Live Terminal Check + Labeled Replay):** https://github.com/koredeve/clearnet-subnet/releases/tag/v0.5.0-demo-v5<br>
Built natively on **Bittensor SDK v11 (`11.3.17`)**, **FastAPI**, **React/Vite**, and **Solidity `0.8.24` / Foundry** (`101/101` pytest + `21/21` Foundry passing, live on Bittensor Testnet **`NetUID 776`**).

### Try ClearNet in 30 Seconds
- **What it does & who it's for:** Every large on-chain swap across fragmented Uniswap V2, concentrated V3 ticks, and Curve pools loses money to slippage and closed solver cartels. ClearNet turns batch-auction clearing into an open Bittensor market where wallets, DEX aggregators, and liquidity routers get deterministically verified execution plans scored on validator-modelled net surplus, plus EVM settlement calldata. Swap settlement is atomic; in the recorded testnet proof, full surplus delivery used a separate owner-only rescue step.
- **Open the hosted dashboard (zero setup):** [ClearNet Clearing Floor Dashboard](https://clearnet-subnet.vercel.app) — a verified 20-round snapshot (no live backend required). Click **Next Verified Round** to step through the recorded commit-reveal rounds, Coincidence-of-Wants rings, Red-Team slashes, and leaderboard changes; use the local quickstart below to run new rounds.
- **Run a live 9-miner round yourself (2 terminals):**
  ```bash
  # Terminal 1 — FastAPI gateway executing real sr25519 commit-reveal rounds
  .venv/bin/uvicorn clearnet.network.gateway:create_gateway_app --factory --port 8080
  # Terminal 2 — React/Vite dashboard at http://localhost:5173; click "Run Live Clearing Round"
  cd dashboard && npm install && npm run dev
  ```
- **Verify on-chain Testnet proof (`NetUID 776`):** [Subnet Registration `8733479-6`](https://testnet.taostats.io/extrinsic/8733479-6) · [Historical proof `SetWeights` `8735675-0007`](https://testnet.taostats.io/extrinsic/8735675-0007) · verify locally with `.venv/bin/python scripts/verify_live_testnet.py` (checks the proof bundle and prints current `applied_weights`, `status`, and any timelocked `pending_commits`). **Verifier semantics:** the read-only run exits `0` when the proof bundle and chain read succeed, and prints `applied_matches_proof_weights: false` once newer validator weights are applied (for example, the `2026-12-28` update `0.5329 / 0.4671` vs historical `0.5154 / 0.4846`). `status: "pending_reveal"` can be driven by any newer timelocked commits in the network queue, not necessarily this historical proof commit. `--require-applied` is the strict mode: it exits non-zero unless the historical proof weights are still the currently applied weights.
- **Verify live EVM settlement proof (Arbitrum Sepolia):** [Attested `settleBatch` tx `0x23098e1f…`](https://sepolia.arbiscan.io/tx/0x23098e1f6df32d9e1e045d656cc3dbe7149953a382ab0dbd9b02dc76935b3ea5) · [Settlement contract `0xc6b85C7e…`](https://sepolia.arbiscan.io/address/0xc6b85C7e163409D5148740896c32BBEa6D31B176) · [`data/arbitrum_sepolia_settlement_proof.json`](data/arbitrum_sepolia_settlement_proof.json) · verify locally with `.venv/bin/python scripts/verify_arbitrum_settlement_proof.py --offline` (drop `--offline` to re-check RPC receipts and historical balances; as of `2026-12-30`, the recorded default RPC no longer serves the required historical state, so online verification needs an archive-capable RPC while offline bundle verification passes)
- **Watch the v5 click-through walkthrough:** [Demo & Pitch Video v5 (`v0.5.0-demo-v5`)](https://github.com/koredeve/clearnet-subnet/releases/tag/v0.5.0-demo-v5) — `1.0x` captures of the local FastAPI gateway/dashboard (two real rounds clicked live), a live PTY terminal check of Bittensor Testnet `NetUID 776` + dual-validator consensus, and a clearly labeled terminal-style replay of captured Arbitrum/test-suite stdout (`docs/DEMO_SCRIPT.md` documents the exact inputs).

### Hackathon Submission Checklist (Track 1 — Build a Subnet)

| Required deliverable | ClearNet submission evidence |
|---|---|
| **Project overview & track** | ClearNet — an open batch-auction clearing market for on-chain swaps across Uniswap V2, Uniswap V3, Curve, and peer-to-peer CoW rings; **Track 1: Build a Subnet**. |
| **GitHub repo & working prototype** | This public [MIT-licensed](LICENSE) repository, the [hosted verified-snapshot dashboard](https://clearnet-subnet.vercel.app), FastAPI gateway, miners/validators, deterministic verifier, and Foundry settlement contracts. Quickstart below; tests `101/101` pytest + `21/21` Foundry. |
| **Demo video** | [v5 click-through screencast](https://github.com/koredeve/clearnet-subnet/releases/tag/v0.5.0-demo-v5) — live local gateway/dashboard clicks + live PTY chain check + clearly labeled replay of captured verification output ([recorder script](scripts/record_demo_screencast.py), [round seeder](scripts/seed_demo_rounds.py) & [`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md)). |
| **Testnet deployment** | Bittensor Testnet (`test`) **NetUID `776`** — active subnet with 1 hosted validator + 2 public hosted miner neurons and on-chain `ServeAxon` announcements; historical applied `SetWeights` [`8735675-0007`](https://testnet.taostats.io/extrinsic/8735675-0007) plus subsequent live validator weights `{1: 0.532883, 2: 0.467117}`. `scripts/verify_live_testnet.py` performs the read-only chain check (prints current applied weights and any timelocked pending commits; `--require-applied` is strict about the historical proof weights). Receipts: [`data/testnet_deployment.json`](data/testnet_deployment.json), [`data/testnet_live_proof.json`](data/testnet_live_proof.json), [`data/testnet_live_http_proof.json`](data/testnet_live_http_proof.json). |
| **Short pitch** | [`docs/GTM_PITCH.md`](docs/GTM_PITCH.md) — problem, target customers, surplus-share revenue model, Bittensor rationale, and 90-day mainnet roadmap. |
| **Additional live proof** | Arbitrum Sepolia settlement deployment + real attested `settleBatch` swap: [`docs/SETTLEMENT_PROOF.md`](docs/SETTLEMENT_PROOF.md) and [`data/arbitrum_sepolia_settlement_proof.json`](data/arbitrum_sepolia_settlement_proof.json). |

**Originality / pre-existing project note:** ClearNet is a new project built during the hackathon window (first commit `a2ddb72` on `2026-12-24`); no previously awarded project code is included. License: MIT (`LICENSE`).

---

## Live Clearing Floor Preview

| Batch Clearing Topology (Gold CoW Rings + Teal Multi-Pool Splits) | Red-Team Slashing & Cluster-Level WTA Leaderboard |
|---|---|
| ![ClearNet Batch Clearing Topology](assets/clearing-floor-topology.png) | ![ClearNet Red-Team Defense & Leaderboard](assets/redteam-leaderboard.png) |

---

## Why ClearNet Exists
On-chain DEX routing is trapped between two bad options: permissioned solver cartels (slow, opaque fee extraction) or naive single-pool swaps (slippage, tick crossings, and zero peer-to-peer Coincidence-of-Wants netting).

**ClearNet** turns optimal batch-auction clearing into an open Bittensor market:
- **Miners (Solvers)** compete each round to find the highest validator-modelled net-surplus execution plan across **Uniswap V2**, **multi-tick Uniswap V3**, **Curve StableSwap**, and **peer-to-peer CoW rings** (direct opposing pairs + 3-way directed cycles). Recorded rounds use seed-derived canonical prices and a validator baseline; live mainnet state ingestion remains roadmap work.
- **Validators** enforce **sr25519 commit-reveal**, replay every swap leg sequentially against deep-copied pools (blocking double-spending), verify **exact per-token conservation** (`balance[t] >= 0`), bound Sybil clones via **broad equivalence clustering + cluster-level winner-take-all cap** (exactly one best member of the whole near-equivalence cluster scores; every other member receives `0`), and write **Bittensor v11 `SetWeights`** scores on-chain.
- **Consumers (Wallets / Aggregators)** submit intents (optionally **EIP-712 signed** with `signer`, `nonce`, `deadline`, and `signature`) to `POST /v1/solve` (with stateful `NonceReplayGuard` + optional `X-API-Key` auth) to receive verified clearing plans scored on validator-modelled net surplus and ABI-encoded calldata for [`ClearNetSettlement.sol`](contracts/src/ClearNetSettlement.sol) (`POST /v1/settlement/encode`).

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

## Verified 20-Round Tournament Benchmark (Hardened — 101 Pytest + 21 Foundry Tests Passing)
Recorded with `.venv/bin/python scripts/run_benchmark.py` (live CoinGecko spot prices: `WETH=$1,589.15`, `WBTC=$49,532.00`, `wstETH=$1,989.61`; avg baseline net surplus: **`$20,362.90`**; **`101/101` `pytest` tests + `21/21` `forge test` EVM settlement & AMM adapter tests passing**). Ephemeral benchmark hotkeys/salts change the deterministic cluster tie-break across runs, so exact per-UID split weights are one recorded run:

| UID | Solver | Valid / Slashed | Avg Excess Surplus | Avg CoW Vol | Avg Latency | Final Weight |
|---:|---|:---:|---:|---:|---:|---:|
| 0 | `baseline_greedy` | 20/0 | $0.00 | $0 | 635.6 ms | **0.0000** |
| 1 | `multipool_split` | 20/0 | $6,593.14 | $0 | 850.6 ms | **0.0743** |
| 2 | `cow_ring_hybrid` | 20/0 | $6,691.59 | $83,071 | 1812.6 ms | **0.5301** |
| 3 | `attack_conservation` | 0/20 | $0.00 | $0 | 1815.9 ms | **0.0000** |
| 4 | `attack_double_spend` | 1/19 | $0.00 | $0 | 576.8 ms | **0.0000** |
| 5 | `attack_tamper_reveal` | 0/20 | $0.00 | $0 | 1714.6 ms | **0.0000** |
| 6 | `sybil_split_copy_a` | 20/0 | $6,593.14 | $0 | 1128.5 ms | **0.0114** |
| 7 | `sybil_split_copy_b` | 20/0 | $6,593.14 | $0 | 1118.9 ms | **0.2230** |
| 8 | `sybil_split_copy_c` | 20/0 | $6,593.14 | $0 | 1103.4 ms | **0.1612** |

- Subtensor `u16` weights: `uids=[1, 2, 6, 7, 8]`, `weights=[4869, 34742, 748, 14613, 10563]` (sum = `65,535`, normalized = `1.000000`).
- UIDs `1, 6, 7, 8` were clustered (`k=4`). Broad connected-component clustering catches exact copies, CoW-surplus redistribution, token-pair detours, and chunking/pool-split hyperparameter variants. Every near-equivalent cluster is governed by **cluster-level winner-take-all**: per round exactly one member — the highest deterministic base score (excess surplus × completeness² × quality convexity), then deterministic SHA-256 tie-break, then UID — scores the full cap (`sybil_penalty=1.0`), and all other members receive `0.0` (`sybil_cluster_inferior_clone`). Local commit latency is deliberately excluded from scoring and tie-breaks (validator-observed SLA/telemetry only), so independent validators converge identically; a faster identical-plan copy gains no scoring advantage. Before clustering, each non-empty **coldkey** is pre-capped to its single highest base-score UID so a same-coldkey hotkey portfolio cannot zero rivals in other clusters before being capped. In this recorded run the split cluster's per-round WTA slots were won by UID `1` (4 rounds), UID `6` (5), UID `7` (4), and UID `8` (7), producing the final EMA distribution `0.0743 + 0.0114 + 0.2230 + 0.1612 = 0.4699`; per-round non-winners are always zero. **Documented residual Sybil limitations:** distinct coldkeys are not linkable on-chain; perturbed plans just outside the near-equivalence thresholds can avoid clustering; the per-round cluster cap is not an across-round operator-share cap — because the tie-break includes per-round `commit_hash` and non-winners decay only through normal EMA (`0.75×`), rotating copies can retain most of the cluster's EMA over time (in this recorded run, copies UID 6/7/8 held `0.3956 / 0.4699 ≈ 84%`); and connected-component transitivity can chain A–B–C into one WTA cluster even when A and C are materially distinct, zeroing honest plans. These are not solved by the per-coldkey pre-cap; closing them needs identity, stronger semantic clone detection, cluster-level EMA accounting, and/or complete-linkage/diameter-bounded clustering. See [SameRows' reciprocal audit notes](https://github.com/koredeve/clearnet-subnet/issues/2) for the external peer review.
- Per-intent escrow attribution + DFS directed-graph acyclicity blocks both endpoint reversals (`12/12` seeds) and intermediate-token cycles (`WETH->USDC->WBTC->USDC->USDT`), while preserving cross-intent CoW rings.
- Canonical `problem_hash` binding + TTL-protected LRU caching + `asyncio.to_thread` execution + per-IP rate limiting + request body-size limits defend `/v1/commit` and `/v1/solve` against cache poisoning, flood eviction, oversized payloads, and event-loop blocking. Validator commit/reveal parsing bounds response size and tolerates malformed miner replies without aborting the round. Miners also support `sr25519` **validator request authentication** (`--require-validator-auth` + metagraph permit allowlist) with an isolated `auth_round_cache` partition so distributed unauthenticated floods cannot evict or `429` real validators. Validator discovery blocks private/loopback/cloud-metadata SSRF IPs and persists EMA state cleanly.
- **EIP-712 Signed Intents & Attested EVM Settlement (`contracts/src/ClearNetSettlement.sol`):** Supports typed-data ECDSA intent signatures (`clearnet/settlement/eip712.py`), deadline/nonce validation inside `verify_plan`, an `owner`-appointed `attester` that EIP-712 signs the exact `(roundIdHash, intents, fills, ammSwaps)` batch before `settleBatch` accepts it, a self-funded balance guard so pre-existing/stranded balances cannot be drained, and standard plus no-return (USDT-style) ERC-20 handling. Concrete single-hop [`UniswapV2Adapter`](contracts/src/amm/UniswapV2Adapter.sol), [`UniswapV3Adapter`](contracts/src/amm/UniswapV3Adapter.sol), and [`CurveAdapter`](contracts/src/amm/CurveAdapter.sol) contracts validate owner-registered pool hashes against canonical factory/pool configs and support owner-only `rescueToken`. The gateway persists `NonceReplayGuard` state next to telemetry with file-locked, atomic, lease-based in-flight reservations shared safely across workers; it rejects concurrent/duplicate signed replays, ignores unsigned intents for nonce reservation, requires `X-API-Key` when configured, and returns `503` from `/v1/settlement/encode` (and signed `/v1/solve`) unless `CLEARNET_SETTLEMENT_ATTESTER_KEY` is configured. `21` Foundry tests verify authorization, batch binding, escrow solvency, no-return tokens, replay/expiry/forgery/slippage/insolvency reverts, cross-language Python↔Solidity digest/attestation parity, each concrete adapter’s pool registration/guards, and atomic settlement through all three adapters. `scripts/deploy_settlement.py` deploys the settlement contract + adapters and registers pool hashes (dry-run by default; local Anvil broadcast covered by tests). A live **Arbitrum Sepolia** deployment ([`ClearNetSettlement` `0xc6b85C7e…`](https://sepolia.arbiscan.io/address/0xc6b85C7e163409D5148740896c32BBEa6D31B176), [`UniswapV3Adapter` `0xB0D05531…`](https://sepolia.arbiscan.io/address/0xB0D055315B29f62607a91a0620408aa0E30e83F9)) executed a real attested `settleBatch` transaction ([`0x23098e1f…`](https://sepolia.arbiscan.io/tx/0x23098e1f6df32d9e1e045d656cc3dbe7149953a382ab0dbd9b02dc76935b3ea5), block `341117691`): `0.001 WETH → 2.478319 USDC` through the Uniswap V3 WETH/USDC 0.05% pool, with `2.428752 USDC` delivered at settlement and `0.049567 USDC` surplus swept to the user via owner-only `rescueToken`. [`scripts/verify_arbitrum_settlement_proof.py`](scripts/verify_arbitrum_settlement_proof.py) re-verifies the calldata, EIP-712 signatures, receipts/logs, pool registration and historical balances; artifacts are [`data/arbitrum_sepolia_settlement_deployment.json`](data/arbitrum_sepolia_settlement_deployment.json) and [`data/arbitrum_sepolia_settlement_proof.json`](data/arbitrum_sepolia_settlement_proof.json). **Caveats:** deployer and attester in this testnet run are the same EOA; mainnet deployment, independent attester/owner separation, and live V2/Curve pool registrations remain rollout items. The attester signature proves attester approval of the exact batch, not that the batch is the deterministic Bittensor round winner; production should separate owner/attester roles and use threshold or validator-set attestation. **Surplus-delivery caveat:** the swap/fill was atomic inside `settleBatch`, but the `0.049567 USDC` surplus was delivered by a separate owner-only `rescueToken` transaction, so full delivery was not atomic in this proof. The recorded default RPC no longer serves the required historical state, so full online verification currently needs an archive-capable RPC; offline bundle verification still passes. When no adapters are configured, encoding derives deterministic placeholder adapter addresses for calldata previews only; configure real adapters via `CLEARNET_SETTLEMENT_ADAPTERS_JSON` (per-request `adapter_addresses` overrides are rejected with `422` so callers cannot redirect settlement targets). `deploy_settlement.py` passes the signing key to Foundry only through a short-lived encrypted keystore + password file and never as `--private-key` argv.
- **Dual-Validator Consensus Verification:** `.venv/bin/python scripts/verify_dual_validator_consensus.py` verifies two separately keyed validators (ephemeral, in the same verification harness) with distinct `sr25519` hotkeys converge bit-for-bit on `problem_hash`, excess surplus, and `u16` weights while non-allowlisted callers receive `403`. Current testnet hosting is a single-host public cloud deployment (below); independent multi-host validators, an independent third-party miner/validator earning or reproducing weights in production, live mainnet DEX state/orderflow, and rotating Testnet VM keys remain future work. The SameRows review is an external code audit, not independent operator participation.

### External Peer Review
- [SameRows reciprocal audit notes (issue #2)](https://github.com/koredeve/clearnet-subnet/issues/2) — independent, keyless review of commit `52f6e2e` by `@alexowoade` (SameRows). It confirmed the deterministic verifier design, commit-reveal binding, latency exclusion, documented limitations, and settlement proof, and identified residuals now documented above: rotating-copy cluster EMA share, connected-component chaining, convexity concentration, modelled vs live executable surplus, the V3 approximation error bound, attester/owner concentration, non-atomic surplus rescue, lack of independent miner/validator participation, and verifier status semantics. Reciprocal ClearNet notes on SameRows: [alexowoade/samerows#1](https://github.com/alexowoade/samerows/issues/1).

---

## Live Bittensor Testnet Status
- **Status:** **LIVE on Bittensor Testnet (`test`) — NetUID `776` (Active, 3 Neurons + 2 On-Chain `ServeAxon` Announcements)**
- **Current Hosted Testnet Deployment (2026-12-28):** Validator + both miners run persistently on a single-host GCP `e2-micro` (`clearnet-sniper`) under boot-enabled `systemd` units (`clearnet-validator.service`, `clearnet-miner1.service`, `clearnet-miner2.service`, `Restart=always`) with swap enabled, updated to main commit [`91dd213`](https://github.com/koredeve/clearnet-subnet/commit/91dd213c5cf855c493be2f7558149bd157556e5d) (audit-hardened gateway/validator/settlement/scoring code). Public miner endpoints: `http://34.133.225.204:8091` (`cow_ring_hybrid`) and `http://34.133.225.204:8092` (`multipool_split`), both requiring `sr25519` validator request auth. Metagraph `ServeAxon` announcements were refreshed on-chain (`8745443-0006` & `8745447-0007`). The restarted validator auto-discovered both miners, submitted fresh live weights at block `8,756,763`, and the timelocked commit was revealed/applied on-chain (`weights[776] = {1: 0.532883, 2: 0.467117}`, checked at block `8,756,829`; subsequent timelocked commits may be pending or revealing at any later block — run `scripts/verify_live_testnet.py` for the current state). This is still a single-host testnet deployment — not independent multi-host or mainnet infrastructure.
- **Network / SDK:** `test` (Bittensor SDK `11.3.17`, `subnet_is_active = True`, `tempo = 360`, `weights_rate_limit = 100`, `commit_reveal_weights_enabled = True`)
- **Subnet Registration (`RegisterSubnet`):** Block **`8,733,479`** (`0xc15bd6d5e98ca2b85a8053049938aeb9fd894f750aefc8cb17f108662447742e`) · Extrinsic **`8733479-6`** (`0x17a8232c0f34b4148770cb0b7f380b22c8fa4ae0dff8edb2347d63b613ff684c`) · Lock Cost `τ1.000000000` · [Taostats Explorer](https://testnet.taostats.io/extrinsic/8733479-6)
- **Activation (`FirstEmissionBlockNumber`):** Block **`8,733,481`**
- **End-to-End Live HTTP Commit-Reveal -> `SetWeights` (`sn776_blk8735670`):** Auto-discovered **UID 1** (`cow_ring_hybrid`) & **UID 2** (`multipool_split`) from the live NetUID `776` metagraph (historical local-NAT `ServeAxon` announcements `8735407-0006` & `8735410-0006`; see linked proof artifacts), executed real HTTP `/v1/commit` + `/v1/reveal` with live `sr25519` verification (`baseline=$20,706.70`, `clusters=[(1, 1), (2, 1)]`, `weights={1: 0.5154, 2: 0.4846}`), and submitted live on-chain `SetWeights` at Block **`8,735,674`** (`0xc0e6b3bfe177b12c4d41a3ea1d9648eb59aa28a93ddca0d7649eb27e5e2f87d0`), Extrinsic **`8735675-0007`** ([Taostats Explorer](https://testnet.taostats.io/extrinsic/8735675-0007)). **Revealed & confirmed APPLIED ON-CHAIN:** checked at Block **`8,735,958`** (`2026-12-25T05:15:34 UTC`), `pending_commits = []` and live Subtensor `weights[776]` equals `{1: 0.515374, 2: 0.484626}` (`applied_matches_proof_weights = true`, verified exit `0` via `.venv/bin/python scripts/verify_live_testnet.py --require-applied`). Those historical verification rounds ran on local NAT; the current hosted deployment is listed above.
- **Proof Artifacts (Public On-Chain Receipts Only):** [`data/testnet_deployment.json`](data/testnet_deployment.json), [`data/testnet_live_proof.json`](data/testnet_live_proof.json), & [`data/testnet_live_http_proof.json`](data/testnet_live_http_proof.json). `scripts/verify_live_testnet.py` reconstructs the recorded epoch from its public seed/canonical prices and checks the proof/chain status; it never fabricates synthetic submissions or overwrites proofs.

| UID / Role | On-Chain Coldkey SS58 | Hotkey SS58 | Axon / On-Chain Receipts |
|---|---|---|---|
| **UID 0** (`owner` / validator hotkey) | `5E2GMiBzSNmWjgguriTMxdzYbxWoS1QNUNQYLYuq9ifWidBs` | `5DtJvv5au6P7bGVypMtni881AxEkha9tHr9TeZAnuz9iTdAp` | Subnet Owner + `validator_permit = True` (`stake = 8,733.66` alpha); `SetWeights` commits `8735244-0006` & `8735675-0007`. Separate validator wallet coldkey: `5CcJLpnsFMg92xaCRUJ7FHbgYyUCbgebnVqyveSVEp2EMiD9`. |
| **UID 1** (`clearnet_test_miner1`) | `5FsPkKZpiXR2yKCT3FtTNAuGR8L7x8qy7YidpFVJtdmBGESy` | `5D59Ze1nRrz4K5uxoj9f5gf8DeZoeVFUZ5HULrPYEYdiTk1b` | `34.133.225.204:8091` (hosted `ServeAxon` `8745443-0006`) · Reg `8735230-0007` · historical `ServeAxon` `8735407-0006` · Weight `0.5154` (`8735675-0007`) |
| **UID 2** (`clearnet_test_miner2`) | `5GipEbegmq9Fgr6owWT5KdMGPWWjSiaBXfhGCyYCWjjY4orQ` | `5FKhKrNvGnJrLLgCDhz8c5tLPdcoW8beoVF3ntFjx715gTD4` | `34.133.225.204:8092` (hosted `ServeAxon` `8745447-0007`) · Reg `8735235-0007` · historical `ServeAxon` `8735410-0006` · Weight `0.4846` (`8735675-0007`) |

*(Note: [`data/testnet_deployment.json`](data/testnet_deployment.json), [`data/testnet_live_proof.json`](data/testnet_live_proof.json), and [`data/testnet_live_http_proof.json`](data/testnet_live_http_proof.json) contain only public SS58 addresses, on-chain transaction receipts, and the historical public miner endpoint used for those testnet proofs — zero mnemonics or private keys are stored in or committed to this repository.)*

---

## Quickstart

### 1. Set Up & Run Tests + Benchmark
```bash
git clone https://github.com/koredeve/clearnet-subnet.git
cd clearnet-subnet
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

.venv/bin/pytest -v
.venv/bin/python scripts/run_benchmark.py
```
Requires Python 3.11+. Dashboard steps require Node 20+; Foundry (`forge`) is only needed to run `contracts` tests.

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

### 5. Deploy EVM Settlement & Concrete AMM Adapters (Foundry)
```bash
# 1. Copy and edit pool registrations (router/factory + pool-id -> pair/pool mappings)
cp config/settlement_adapters.example.json config/settlement_adapters.json

# 2. Dry-run: emits the deployment plan without broadcasting
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B scripts/deploy_settlement.py \
  --attester <ATTESTER_ADDRESS> --config config/settlement_adapters.json

# 3. Broadcast: deploys ClearNetSettlement + UniswapV2/V3/Curve adapters and registers pools
EVM_RPC_URL=<RPC_URL> EVM_DEPLOYER_PRIVATE_KEY=<DEPLOYER_KEY> \
  PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B scripts/deploy_settlement.py \
  --execute --attester <ATTESTER_ADDRESS> --config config/settlement_adapters.json \
  --output data/settlement_deployment.json

# 4. Point the gateway at the deployed adapters (pool_type -> adapter address)
export CLEARNET_SETTLEMENT_ADAPTERS_JSON='{"v2":"0x...","v3":"0x...","curve":"0x..."}'
```

`deploy_settlement.py` refuses to overwrite an existing output record without `--force` and never prints private keys. Contract addresses in `config/settlement_adapters.example.json` are examples only — verify router, factory, and pool addresses for the target chain before broadcasting. Reproducing a new live deployment and real attested `settleBatch` transaction requires chain, RPC, deployer key, and attester inputs; keys are intentionally not stored in this repository.

**Recorded testnet deployment (Arbitrum Sepolia, chain ID `421614`):**
- Adapter config: [`config/arbitrum_sepolia_adapters.json`](config/arbitrum_sepolia_adapters.json) (Uniswap V3 SwapRouter02 + WETH/USDC 0.05% pool)
- Deployment record: [`data/arbitrum_sepolia_settlement_deployment.json`](data/arbitrum_sepolia_settlement_deployment.json)
- Settlement proof: [`data/arbitrum_sepolia_settlement_proof.json`](data/arbitrum_sepolia_settlement_proof.json)
- Read-only verification (checks signatures offline, then receipts/logs/state against RPC):
```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B scripts/verify_arbitrum_settlement_proof.py --offline
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B scripts/verify_arbitrum_settlement_proof.py
```
The recorded run used the same EOA as deployer and attester; separate the attester key (`CLEARNET_SETTLEMENT_ATTESTER_KEY` / owner-appointed attester) for production. See [`docs/SETTLEMENT_PROOF.md`](docs/SETTLEMENT_PROOF.md) for exact transactions and caveats.

---

## Documentation
- [Incentive Mechanism & Math Spec](docs/INCENTIVE_MECHANISM.md)
- [Go-To-Market & Commercial Sustainability](docs/GTM_PITCH.md)
- [Arbitrum Sepolia Settlement Proof](docs/SETTLEMENT_PROOF.md)
- [Demo Video Script (2:45)](docs/DEMO_SCRIPT.md)
