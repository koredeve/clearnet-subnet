# ClearNet — Demo & Pitch Video Script (v5, Live Screen Recording · ElevenLabs KELIGHT Voice)

**Target:** HackQuest Submission Video (Track 1: Build a Subnet)  
**Rendered Deliverable:** [`scripts/record_demo_screencast.py`](../scripts/record_demo_screencast.py) (`1920x1080`, `30fps`, `1.0x` real-time headless Chrome CDP live click-through recording with smooth cursor glides, click ripples, smooth scrolling, live gateway rounds, live terminal verification, and cloned ElevenLabs **KELIGHT** voice via `eleven_v4` normalized to `-14 LUFS`, `0.45s` crossfades).

---

### Scene 1 — Live Dashboard Intro (`0:00 – 0:21`)
*Screen Recording: Opens live Clearing Floor (`localhost:4173` / `clearnet-subnet.vercel.app`); cursor glides across `CLEARNET // SN-CLEAR`, `Testnet NetUID 776 ↗`, KPI cards, and Batch Clearing Topology SVG.*
> "Hey everyone. If you've ever tried to swap real size across Uniswap V2, V3, and Curve, you already know the problem — you either eat heavy slippage, or you trust a closed solver cartel. So I built ClearNet: an open batch-auction clearing subnet on Bittensor, already live and running on testnet subnet 776."

### Scene 2 — Live Click-Through: Two Real Gateway Rounds (`0:21 – 0:54`)
*Screen Recording: Cursor moves to **Run Live Clearing Round** and clicks it twice in real time (`round_021` & `round_022`); hovers over gold Coincidence-of-Wants arcs, CoW transfer list, teal AMM splits, and live-updating Surplus chart.*
> "Let me show you how it actually works live. Right here on the Clearing Floor, I'll click Run Live Clearing Round. Nine cryptographically signed miners immediately race to clear the batch. First, they net opposing orders peer-to-peer inside these gold Coincidence-of-Wants rings — zero AMM fees. Whatever is left gets split across V2, V3, and Curve pools in teal. Let's run one more round right now... and you can watch the surplus, CoW volume, and chart update live, beating the greedy baseline every single time."

### Scene 3 — Scroll Down: Red-Team Slashing & Cluster-WTA Leaderboard (`0:54 – 1:24`)
*Screen Recording: Smooth eased scroll down to the Red-Team Defense Feed & 9-Miner Leaderboard; cursor highlights slashed cheaters (`0.0000`) and the `Sybil k=4` cluster-level WTA winner & zeroed duplicates.*
> "Now let's scroll down to see why nobody can game the weights. Every swap leg is replayed with exact deterministic math — no LLM judges, and local latency is kept completely out of scoring so validators agree identically. Here in the Red-Team feed, our conservation cheater, double-spend attacker, and tampered-reveal miner are all slashed straight to zero. And when four Sybil clones copy the same strategy, our cluster winner-take-all cap rewards just one winner and zeroes every duplicate."

### Scene 4 — Live Terminal: Bittensor Testnet `NetUID 776` & Dual-Validator Consensus (`1:24 – 1:49`)
*Screen Recording: Switches to terminal window, clicks focus, types `verify_live_testnet.py` (showing live `NetUID 776`, block `8,756,913`, applied weights `0.5329 / 0.4671`, and ongoing commit) and `verify_dual_validator_consensus.py` (identical `[35197, 30338]`, HTTP `401`/`403`).*
> "Now let's check the live chain in the terminal. Running verify live testnet against Bittensor subnet 776 confirms our hosted validator and both public miners are active, with fresh applied weights on-chain and zero pending commits. And our dual-validator consensus check shows two independent validators hitting bit-for-bit identical u16 weights while blocking unauthenticated callers."

### Scene 5 — Live Terminal: Arbitrum Sepolia Settlement + 101 Pytest + 21 Foundry (`1:49 – 2:14`)
*Screen Recording: Types `verify_arbitrum_settlement_proof.py --offline` (`0xc6b85C7e...`, `0xB0D05531...`, attested V3 `settleBatch`) followed by `forge test --summary` (`21/21` Foundry) and `pytest -q` (`101/101` passed).*
> "We also took settlement all the way on-chain. Here is our verified Arbitrum Sepolia deployment — ClearNet Settlement and our Uniswap V3 adapter executed a real EIP-712 attested batch swap on-chain, verified alongside our V2 and Curve adapters. Across the repo, all one hundred and one Python tests and twenty-one Foundry Solidity tests pass cleanly in CI."

### Scene 6 — Close & Open Links (`2:14 – 2:32`)
*Screen Recording: Returns smoothly to live top dashboard view (`22` rounds indexed) with a bottom links banner displaying `clearnet-subnet.vercel.app`, `github.com/koredeve/clearnet-subnet`, `NetUID 776`, and Arbitrum Sepolia `0xc6b85C7e...`.*
> "Commercially, it stays simple and aligned: wallets and DEX aggregators only share a small slice of the extra surplus we generate above baseline — never on losses. Open the live dashboard, inspect our on-chain proofs, or check out the repo on GitHub. Thanks for watching."
