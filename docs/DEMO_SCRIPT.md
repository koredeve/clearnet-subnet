# ClearNet — Demo & Pitch Video Script (v2, ~2:15)

**Target:** HackQuest Final Submission Video (Track 1: Build a Subnet)  
**Rendered Deliverable:** [`scripts/build_demo_video.py`](../scripts/build_demo_video.py) (`1920x1080`, `30fps`, `en-US-AndrewNeural` neural voiceover normalized to `-14 LUFS`, `0.45s` fade transitions).

---

### Scene 1 — Intro & Thesis
*Visual: Title card showing live Testnet `NetUID 776` badge, applied `SetWeights` (`8735675-0007`), `79` Pytest + `21` Foundry pass count, and `ClearNetSettlement.sol` EIP-712 escrow card.*
> "Every on-chain swap across fragmented Uniswap V2, concentrated V3 ticks, and Curve pools loses value to slippage and closed solver cartels. ClearNet turns optimal batch-auction clearing into an open, deterministically verified Bittensor subnet—already live on Testnet NetUID 776 with applied on-chain weights and an atomic EVM settlement layer."

### Scene 2 — Live Clearing Floor
*Visual: ClearNet Clearing Floor Dashboard (`https://clearnet-subnet.vercel.app`) hero, KPI strip, hexagonal Batch Clearing Topology SVG (gold CoW rings + teal AMM splits), and Surplus vs Baseline Floor chart.*
> "Here is the live ClearNet Clearing Floor dashboard hosted on Vercel. Gold arcs highlight zero-fee Coincidence-of-Wants netting across opposing trades and three-way directed rings. Teal chords split remaining whale volume across Uniswap V2, multi-tick V3 bands, and Curve StableSwap pools."

### Scene 3 — Anti-Gaming & Sybil Cluster Cap
*Visual: Red-Team Defense Feed and 9-Miner Leaderboard showing `sr25519` slashing (`0.0000` on conservation, double-spend, and reveal-tamper attackers) plus WTA cluster badges (`Sybil k=4`).*
> "Every miner signs commit and reveal payloads with a Bittensor sr25519 hotkey. Conservation cheaters, double-spend pool attackers, and single-wei reveal tampers are slashed to zero weight. Sybil clones are caught by broad equivalence clustering and bounded by a cluster-level winner-take-all cap: exactly one best member of each cluster scores, exact copies and distinct near-equivalent routing variants all receive zero, and aggregate cluster weight never beats one best solver."

### Scene 4 — Verified Benchmark, Applied NetUID 776 Proof & Dual-Validator Consensus
*Visual: 20-round live-price tournament table alongside Bittensor Testnet `NetUID 776` receipts (`8733479-6`, `8735407-0006`, `8735410-0006`, applied `8735675-0007` @ Block `8,735,958`) and Dual-Validator Consensus panel (`problem_hash` + `[35197, 30338]` + `--require-validator-auth` `403`).*
> "Across twenty live-price benchmark rounds, CoW hybrid captured over eighty-three thousand dollars in average CoW volume and earned 0.5225 weight, while all attackers scored zero and the four-UID split cluster used one winner-take-all slot per round and ended at 0.4775 aggregate EMA. On Bittensor Testnet NetUID 776, miners UID 1 and UID 2 registered ServeAxon endpoints, completed a real HTTP commit-reveal round, and submitted SetWeights extrinsic 8735675-0007—confirmed applied on-chain at block 8,735,958 with weights 0.5154 and 0.4846. Independent validators converge bit-for-bit on the same problem hash and u16 weights while rejecting unauthenticated commits."

### Scene 5 — EIP-712 Signed Intents & Atomic EVM Settlement
*Visual: Architecture card covering `clearnet/settlement/eip712.py`, persisted `NonceReplayGuard`, attester-gated `POST /v1/settlement/encode`, and `contracts/src/ClearNetSettlement.sol`, locally verified by `21/21` Foundry tests + `79/79` Pytest + Vite build (CI workflow runs the same checks on push/PR).*
> "ClearNet also ships consumer and settlement rails. Intents can be signed with EIP-712, checked directly inside verify plan, guarded against persisted replay protection, and encoded into ClearNetSettlement dot sol calldata only when the validator attester signs the exact round, intents, fills, and AMM swaps. Settlement is self-funded, supports standard and no-return ERC-20 tokens, and passes all twenty-one Foundry Solidity tests—including cross-language digest and attestation parity plus concrete Uniswap V2/V3 and Curve adapter settlement—and all seventy-nine pytest tests, with GitHub Actions configured to run the same checks on every push."

### Scene 6 — Go-To-Market & Call to Action
*Visual: Surplus-share revenue pillars (`10–20%` positive excess surplus take rate) + verified links for GitHub, `https://clearnet-subnet.vercel.app`, and `https://testnet.taostats.io/extrinsic/8735675-0007`.*
> "Commercially, wallets and DEX aggregators hit our solve and settlement endpoints and share ten to twenty percent of positive excess surplus above baseline—aligning emissions with real orderflow revenue. Inspect the code, live dashboard, and NetUID 776 on-chain receipts today."
