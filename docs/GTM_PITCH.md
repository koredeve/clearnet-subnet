# ClearNet — Go-To-Market & Economic Sustainability Pitch

## The Problem: Permissioned Solvers Tax Every On-Chain Swap
DeFi volume has fragmented across Uniswap V2, concentrated-liquidity V3 tick bands, Curve StableSwap pools, and L2 rollups. Intent protocols (CoW Swap, UniswapX, 1inch Fusion) solve this with off-chain batch auctions—but running a competitive solver requires whitelisting, bond capital, and bespoke infrastructure, concentrating orderflow in a handful of privileged operators.

## The Solution: Solver-as-a-Subnet on Bittensor
**ClearNet** opens solver competition to anyone worldwide with a Python process and a Bittensor hotkey:
- Wallets, DEX aggregators, and intent protocols send clearing batches to ClearNet's gateway (`POST /v1/solve`; EIP-712 user intent verification, attester-authorized `ClearNetSettlement` escrow, persisted nonce replay protection, and concrete Uniswap V2/V3/Curve AMM adapters with a Foundry deployment script are implemented). A live **Arbitrum Sepolia** testnet deployment executed a real attested `settleBatch` swap ([settlement proof](SETTLEMENT_PROOF.md)); mainnet deployment, independent owner/attester separation, and live V2/Curve pool registrations remain rollout items.
- Bittensor miners compete inside a cryptographically sealed commit-reveal window (1–5s) to maximize **validator-verified modelled net surplus** using CoW peer-to-peer netting + V2/V3/Curve split routing; live mainnet pool-state ingestion remains roadmap work.
- Objective per-intent conservation verification eliminates LLM subjectivity and blocks fake quotes, closed-cycle wrapper attacks, and in-round near-equivalent Sybil clones against honest competitors; across-round cluster operator-share and connected-component residuals are documented in the incentive spec.

## Commercial Revenue Model (Sustainability Beyond Emissions)
1. **Surplus-Share Fee Capture (Primary):** Charge partner wallets/aggregators **10–20% of positive excess surplus** delivered above their single-hop baseline quote (aligned incentives: zero fee if ClearNet doesn't beat the baseline).
   - *Illustrative math:* At \$10M daily cleared batch flow with just 15 bps average excess surplus over naive routing (\$15,000/day surplus), a 15% take rate generates **\$2,250/day (~$820K ARR)**—flowing to subnet alpha buybacks and miner rewards.
2. **Enterprise Clearing API Tier:** Low-latency SLA gateway (`POST /v1/solve`) for institutional desks, treasury rebalance bots, and cross-chain bridges executing \$50K+ tickets where tick-crossing slippage hurts most.
3. **dTAO Alignment:** As external surplus-share revenue grows, revenue-funded alpha buybacks anchor subnet value independently of pure emission speculation.

## Why Bittensor (Not a Standalone Chain or Smart Contract)
- **Off-chain optimization, sub-second competition:** Multi-pool water-filling and 3-way CoW ring search are NP-hard combinatorial problems far too expensive to run inside EVM gas limits.
- **Permissionless talent liquidity:** Tapping Bittensor's existing community of quant/ML miner operators immediately scales solver diversity without manual whitelisting.
- **On-chain economic security:** Subtensor staking, commit-reveal weights, and emissions align validators and solvers under one unified incentive layer.

## 90-Day Post-Hackathon Roadmap to Mainnet
- **Days 1–30 (Testnet Hardening & Real State Indexing):** Live Bittensor Testnet `NetUID` running 24/7 anchored to real Ethereum/Arbitrum block snapshots via multicall pool state indexing; expand pool types (Uniswap V4 hooks, Balancer weighted pools, Aerodrome).
- **Days 31–60 (Shadow Auction Benchmarks):** Run ClearNet in shadow mode alongside live public CoW Swap & UniswapX batch auctions to publish verifiable head-to-head surplus bps reports.
- **Days 61–90 (Mainnet Launch & First Design Partners):** Launch on Bittensor Mainnet (with Bitstarter incubation support), integrate 2–3 wallet/aggregator design partners using the surplus-share API, and publish open solver SDK templates (Rust + Python).
