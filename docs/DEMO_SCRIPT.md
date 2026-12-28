# ClearNet — Demo & Pitch Video Script (v4, ElevenLabs KELIGHT Voice)

**Target:** HackQuest Submission Video (Track 1: Build a Subnet)  
**Rendered Deliverable:** [`scripts/build_demo_video.py`](../scripts/build_demo_video.py) (`1920x1080`, `30fps`, cloned ElevenLabs **KELIGHT** voice via `eleven_v4`, normalized to `-14 LUFS`, `0.45s` fade transitions). The released v4 MP4 was rendered from local dashboard screenshots and KELIGHT voice clips (`el_voice_01.mp3`–`el_voice_06.mp3`) that are not committed to the repo; the script takes `--work-dir` and `--voice-dir` for those inputs. Without prebuilt clips it falls back to local TTS and prints a warning (pass `--require-prebuilt-voice` to fail instead), so a fallback render does **not** reproduce the released voice. The v4 release was also rendered before the final audit-hardening test/benchmark refresh; re-render for updated test-count and benchmark cards before publishing a new video version.

---

### Scene 1 — The Problem & ClearNet
*Visual: Title card showing live Testnet `NetUID 776`, applied `SetWeights` (`8735675-0007`), deterministic verifier, live Arbitrum Sepolia `ClearNetSettlement` (`0xc6b85C7e...`), and `101` Pytest + `21` Foundry pass count.*
> "Hey everyone — if you've ever tried to swap real size across Uniswap V2, V3, and Curve, you know the deal. You either eat heavy slippage, or you rely on a closed solver cartel. So I built ClearNet: an open batch-auction clearing subnet on Bittensor, already live on testnet subnet 776."

### Scene 2 — Live Clearing Floor in Action (Rounds 21 → 23)
*Visual: Animated live-gateway walkthrough across 3 consecutive rounds (`round_021` -> `round_022` -> `round_023`) captured directly from the FastAPI gateway + React/Vite Clearing Floor, showing live KPI shifts, CoW netted volume climbing `$73,274 -> $96,259 -> $114,601`, and updating SVG gold CoW rings / teal split chords.*
> "Let's jump straight into the live Clearing Floor. Every time a batch comes in, nine miners race to find the best route. First, they match opposing trades peer-to-peer in those gold Coincidence-of-Wants rings—zero AMM fees. Whatever's left gets split across V2, V3, and Curve pools in teal. You can watch rounds twenty-one through twenty-three clearing live right here, pushing CoW volume past a hundred and fourteen thousand dollars and beating the greedy baseline every single round."

### Scene 3 — Catching Cheaters & Sybil Clones Live
*Visual: Live `round_023` Red-Team Defense Feed and 9-Miner Leaderboard showing `attack_conservation`, `attack_double_spend`, and `attack_tamper_reveal` slashed to `0.0000`, plus `cluster-level WTA cap` (`1 WTA winner of 4`) zeroing Sybil clones.*
> "Now, what stops miners from cheating? Everything is verified with deterministic math—no LLM judges at all. Scroll down to the leaderboard and you'll see our conservation cheater, double-spend attacker, and tampered-reveal miner all slashed straight to zero. And when four Sybil clones submit the same strategy, our cluster winner-take-all cap rewards just one winner and zeroes out every duplicate."

### Scene 4 — Live Bittensor Testnet `NetUID 776` Terminal Proof
*Visual: 20-round tournament table alongside observed output from `verify_live_testnet.py --require-applied` (`NetUID 776`, Reg `8733479-6`, `ServeAxon` UID 1/2, `SetWeights` `8735675-0007` confirmed `status: applied`, weights `0.5154 / 0.4846`, `pending_commits: []`) + `verify_dual_validator_consensus.py` (`[35197, 30338]`, HTTP `401`/`403`, absent UIDs slashed).*
> "This isn't just a local demo either. Here's the live terminal check against Bittensor testnet subnet 776. Both miners registered their axons, ran a real HTTP commit-reveal round, and our SetWeights transaction is confirmed applied on-chain with zero pending commits. Plus, two independent validators converge on the exact same weights while blocking unauthenticated callers."

### Scene 5 — Live Arbitrum Sepolia Settlement & Concrete AMM Adapters
*Visual: Live Arbitrum Sepolia `ClearNetSettlement` (`0xc6b85C7e...`), `UniswapV3Adapter` (`0xB0D05531...`), attested `settleBatch` swap tx (`0x23098e1f...`, block `341117691`), `UniswapV2Adapter` / `CurveAdapter`, `21/21` Foundry + `101/101` Pytest + green CI.*
> "And we didn't stop at off-chain scoring. We deployed our attested ClearNet Settlement contract and concrete Uniswap V3 adapter live on Arbitrum Sepolia, and executed a real signed batch swap on-chain—verified end to end with EIP-712 signatures, replay protection, and over a hundred passing Python and Foundry tests in CI."

### Scene 6 — Business Model & Open Links
*Visual: Surplus-share model (zero fee unless ClearNet beats baseline) + live links: `https://clearnet-subnet.vercel.app`, `https://github.com/koredeve/clearnet-subnet`, `NetUID 776` (`8735675-0007`), and Arbitrum Sepolia (`0xc6b85C7e...` / `0x23098e1f...`).*
> "The business model stays simple and aligned: wallets and aggregators only share a small slice of the extra surplus we generate above baseline—never on losses. Try the live dashboard, inspect our on-chain proofs, or check out the repo on GitHub. Thanks for watching!"
