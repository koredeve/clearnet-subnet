# ClearNet — Demo & Pitch Video Script (v3, Live Action Walkthrough)

**Target:** HackQuest Final Submission Video (Track 1: Build a Subnet)  
**Rendered Deliverable:** [`scripts/build_demo_video.py`](../scripts/build_demo_video.py) (`1920x1080`, `30fps`, `en-US-AndrewNeural` neural voiceover normalized to `-14 LUFS`, `0.45s` fade transitions).

> **Post-v3 addendum:** After the v3 video render, the settlement contracts were also deployed to public **Arbitrum Sepolia** and a real attested `settleBatch` swap was executed (`0.001 WETH -> 2.478319 USDC`). See [`SETTLEMENT_PROOF.md`](SETTLEMENT_PROOF.md) for receipts, verification commands, and caveats. Test counts remain `21/21` Foundry + `79/79` Pytest.

---

### Scene 1 — The Problem & ClearNet
*Visual: Title card showing live Testnet `NetUID 776`, applied `SetWeights` (`8735675-0007`), `79` Pytest + `21` Foundry pass count, and attested `ClearNetSettlement.sol` + concrete V2/V3/Curve adapters.*
> "If you swap a large trade across Uniswap V2, V3, and Curve today, you either pay heavy slippage or trust a private solver cartel. ClearNet turns optimal clearing into an open Bittensor market: anyone can run a solver, every math step gets checked deterministically, and it is already live on Bittensor Testnet NetUID 776."

### Scene 2 — Live Clearing Floor in Action (Rounds 21 → 23)
*Visual: Animated live-gateway walkthrough across 3 consecutive rounds (`round_021` -> `round_022` -> `round_023`) captured directly from the FastAPI gateway + React/Vite Clearing Floor, showing live KPI shifts, CoW netted volume climbing `$73,274 -> $96,259 -> $114,601`, and updating SVG gold CoW rings / teal split chords.*
> "Let us open the Clearing Floor and run real clearing rounds right through our FastAPI gateway. Each click pits nine sr25519-signed miners against one another—matching opposing swaps peer-to-peer in gold CoW rings first, then splitting the rest across V2, V3, and Curve pools in teal. Watch rounds twenty-one through twenty-three update live: CoW volume climbs past ninety-six thousand and one hundred fourteen thousand dollars, beating the greedy baseline every round."

### Scene 3 — Catching Cheaters & Sybil Clones Live
*Visual: Live `round_023` Red-Team Defense Feed and 9-Miner Leaderboard showing `attack_conservation`, `attack_double_spend`, and `attack_tamper_reveal` slashed to `0.0000`, plus `cluster-level WTA cap` (`1 WTA winner of 4`) zeroing Sybil clones.*
> "Scrolling down to the leaderboard shows why nobody can game the weights. Our conservation cheater, double-spend pool attacker, and tampered-reveal miner all get slashed straight to zero. Even when four Sybil clones submit the same strategy, our cluster-level winner-take-all cap picks one best winner per equivalence cluster and zeroes every duplicate—so cloning never buys extra weight."

### Scene 4 — Live Bittensor Testnet `NetUID 776` Terminal Proof
*Visual: 20-round tournament table alongside actual observed output from `verify_live_testnet.py --require-applied` (`NetUID 776`, Reg `8733479-6`, `ServeAxon` UID 1/2, `SetWeights` `8735675-0007` confirmed `status: applied` at Block `8,743,036`, weights `0.5154 / 0.4846`, `pending_commits: []`) + `verify_dual_validator_consensus.py` (`[35197, 30338]`, HTTP `401`/`403`).*
> "Here is the live terminal verification against Bittensor Testnet NetUID 776. Miners UID 1 and UID 2 registered ServeAxon endpoints, ran a live HTTP commit-reveal round, and SetWeights extrinsic 8735675-0007 is confirmed applied on-chain at block 8.74 million with zero pending commits. Plus, two independent validators converge bit-for-bit on the same u16 weights while rejecting unauthenticated callers with HTTP 403."

### Scene 5 — Attested EVM Settlement & Concrete AMM Adapters
*Visual: Concrete `UniswapV2Adapter.sol`, `UniswapV3Adapter.sol`, `CurveAdapter.sol`, `TokenUtils.sol`, attested `ClearNetSettlement.sol`, local Anvil 7-tx smoke test, `21/21` Foundry + `79/79` Pytest + GitHub Actions CI run `#51896328783` green.*
> "When you are ready to settle on-chain, intents can be signed with EIP-712, attested by the subnet signer, and executed atomically through ClearNetSettlement dot sol and our concrete Uniswap V2, V3, and Curve adapters. All twenty-one Foundry Solidity tests, all seventy-nine pytest tests including a live local Anvil broadcast, and GitHub Actions CI pass cleanly."

### Scene 6 — Business Model & Open Links
*Visual: Surplus-share model (zero fee unless ClearNet beats baseline) + live links: `https://clearnet-subnet.vercel.app`, `https://github.com/koredeve/clearnet-subnet`, and `https://testnet.taostats.io/extrinsic/8735675-0007`.*
> "Our business model stays completely aligned: wallets and aggregators only share a small percentage of verified extra surplus above baseline, never on losses. Open the live Vercel dashboard, check NetUID 776 on Taostats, or run a clearing round yourself from our GitHub repository today."
