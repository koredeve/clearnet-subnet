# ClearNet — Demo Video Script (2:45)

**Target:** HackQuest Submission Video (Track 1: Build a Subnet)  
**Setup before recording:**
- Terminal 1: `.venv/bin/uvicorn clearnet.network.gateway:create_gateway_app --factory --port 8080`
- Terminal 2: `cd dashboard && npm run dev`
- Browser open to `http://localhost:5173` (Clearing Floor Dashboard)
- Terminal 3 ready to show `pytest -v` summary and `deploy_testnet.py --dry-run` output.

---

### [0:00 – 0:25] Hook & The Problem
*Visual: ClearNet Clearing Floor Dashboard hero bar + Batch Clearing Topology.*  
> "Every time a whale or wallet swaps on-chain across fragmented Uniswap V2, concentrated V3 ticks, and Curve pools, naive single-pool routing burns thousands of dollars in slippage. Intent protocols fix this with off-chain batch auctions—but today, solver markets are permissioned cartels. **ClearNet** turns optimal batch-auction clearing into a permissionless, mathematically verifiable Bittensor subnet."

### [0:25 – 0:55] How ClearNet Works (Architecture)
*Visual: Hover across the hexagonal Batch Clearing Topology SVG.*  
> "Every round, validators emit a cryptographically seeded batch of swap intents across 6 tokens and 11 heterogeneous pools: Uniswap V2, 5-band multi-tick Uniswap V3, and Curve StableSwap. Miners compete in a Bittensor `sr25519` commit-reveal window to maximize verified net surplus—combining zero-fee **gold CoW peer-to-peer netting** (including 3-way rings) with **teal multi-pool split routing**."

### [0:55 – 1:35] Live Interactive Clearing Round
*Visual: Click **Run Live Clearing Round** button in the top bar; watch KPI strip, SVG clearing ring, surplus chart, and leaderboard update live.*  
> "Let's fire a live clearing round across 9 `sr25519`-signed FastAPI miners: 3 honest tiers, 3 red-team attackers, and 3 Sybil clones. In under two seconds, all 9 commit sealed SHA-256 hashes, reveal their plans, and are replayed sequentially against deep-copied AMM pools. Our `cow_ring_hybrid` solver nets opposing pairs and 3-way rings at mid-price, splits the residual whale trades across V2, V3, and Curve, and beats the greedy baseline by thousands of dollars in net surplus."

### [1:35 – 2:10] Anti-Gaming & Red-Team Proof
*Visual: Point to Red-Team Defense Feed & Leaderboard table badges.*  
> "Here's why this passes the 30% incentive-mechanism bar with zero LLM judges. Every token must satisfy exact integer conservation—no phantom minting, no double-spent ticks. Our conservation cheater (+15% fake output), double-spend pool attacker, and single-wei tampered reveal miner are all **slashed to `0.0000` weight**. Meanwhile, the 3 Sybil clones copying our split solver are caught by broad economic-equivalence clustering and bounded by our winner-take-all routing-group cluster cap—exact copies and inferior variants receive zero, distinct top routings share at most a capped `1/g^1.5` allocation, and aggregate cluster weight never exceeds one best solver."

### [2:10 – 2:45] Bittensor v11 Integration & GTM Close
*Visual: Show Terminal 3 (`pytest -v` 100% green + `deploy_testnet.py --dry-run` showing Bittensor v11 pre-flight table and live `τ1.0` registration cost).*  
> "ClearNet is built natively on **Bittensor SDK v11.3.17** using real `sr25519` keys, `subtensor.read('balance')`, `subtensor.read('metagraph')`, `bt.ServeAxon`, and `bt.SetWeights`—zero deprecated v9/v10 APIs. Commercially, wallets and aggregators hit our `/v1/solve` consumer gateway and share 10–20% of positive surplus above baseline—a clean path to sustainable revenue beyond emissions. That's ClearNet: permissionless, exact, adversarial-hardened clearing on Bittensor."
