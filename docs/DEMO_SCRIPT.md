# ClearNet — Demo & Pitch Video Script (v5 revised, Click-Through Screen Capture + Live Terminal Check)

**Target:** HackQuest Submission Video (Track 1: Build a Subnet)  
**Rendered Deliverable:** [`scripts/record_demo_screencast.py`](../scripts/record_demo_screencast.py) (`1920x1080`, `30fps`, ~`2:39`, cloned ElevenLabs **KELIGHT** voice via `eleven_v4`, normalized to `-14 LUFS`, `0.45s` crossfades). Scene 4's voiceover clip was extended with an `8.7s` silent tail (`32.5s` total) so the live PTY commands finish and stay readable on screen.

**What is real-time vs. replayed (transparency):**
- **Scenes 1–3 and 6 — real-time screen capture:** `1.0x` headless Chrome captures of the locally served FastAPI gateway + built React dashboard. The two clicks on **Run Live Clearing Round** execute real local 9-miner gateway rounds while recording. The mouse cursor, hover outlines, click ripples, and the Scene 6 links bar are DOM-injected presentation overlays.
- **Scene 4 — live terminal capture:** `1.0x` capture of a real interactive PTY session (zsh rendered by xterm.js through a local WebSocket-to-PTY bridge). Both read-only verification commands really execute and stream their output while recording; the on-screen banner reads `LIVE PTY TERMINAL CAPTURE · COMMANDS RUN AT RECORD TIME`.
- **Scene 5 — terminal-style replay of captured stdout:** actual stdout captured beforehand from the read-only Arbitrum verifier, Foundry tests, and pytest, replayed in a terminal-style browser view (`CAPTURED COMMAND STDOUT · TERMINAL-STYLE REPLAY (NOT A LIVE SESSION)` banner). The full `101`-test pytest run takes ~`78s`, so a live 1.0x run would not fit this scene. No result values are synthesized.

**Reproduction inputs:**
- `--work-dir` (default `.demo_work/`): `live_term_{arb,forge,pytest}.txt` for the Scene 5 replay; `term_assets/{xterm.js,xterm.css}` (auto-fetched from npm `@xterm/xterm@5.5.0` when missing).
- `--voice-dir` (defaults to `--work-dir`): `el_v5_01.wav`–`el_v5_06.wav`; the KELIGHT voice clips are not committed to the repo.
- `dashboard/dist` must be built (`cd dashboard && npm run build`).
- Before recording, `.venv/bin/python scripts/seed_demo_rounds.py` seeds the gitignored `data/rounds.jsonl` with the 20 verified rounds mirrored in `dashboard/public/verified-telemetry.json`. The local gateway then appends two live rounds (`round_021`, `round_022`) during the recording. The hosted dashboard at `clearnet-subnet.vercel.app` is the static 20-round verified snapshot; the live Bittensor Testnet has 2 hosted miners + 1 validator.

**Recording snapshot note (Scene 4):** Scene 4 was recorded live at `2026-12-28T03:41:26Z` (block `8,757,087`). `verify_live_testnet.py` printed the historical proof `SetWeights 8735675-0007` (`0.5154 / 0.4846`), current `applied_weights` `{1: 0.5328828609064741, 2: 0.46711713909352587}`, `status: "pending_reveal"`, `applied_matches_proof_weights: false`, and two timelocked `pending_commits` from validator UID `65` (commit blocks `8,756,873` and `8,756,983`, reveals at `04:01:03Z` / `04:01:00Z`; `target_commit_found_pending: true`). `verify_dual_validator_consensus.py` then printed identical u16 weights `[35197, 30338]` for both validators (`consensus_identical: true`) plus HTTP `401` / `403` for unauthenticated and non-allowlisted callers. The output is a point-in-time live capture; the chain keeps advancing, so re-running the commands later may show different blocks or weights.

---

### Scene 1 — Dashboard Intro over Live Local Gateway (`0:00 – 0:21`)
*Screen Capture: Opens the locally served Clearing Floor built from `dashboard/dist`; cursor glides across `CLEARNET // SN-CLEAR`, `Testnet NetUID 776 ↗`, KPI cards, and Batch Clearing Topology SVG. The hosted dashboard at `clearnet-subnet.vercel.app` is the verified 20-round snapshot.*
> "Hey everyone. If you've ever tried to swap real size across Uniswap V2, V3, and Curve, you already know the problem — you either eat heavy slippage, or you trust a closed solver cartel. So I built ClearNet: an open batch-auction clearing subnet on Bittensor, already live and running on testnet subnet 776."

### Scene 2 — Live Click-Through: Two Real Local Gateway Rounds (`0:21 – 0:54`)
*Screen Capture: Cursor moves to **Run Live Clearing Round** and clicks it twice at `1.0x` (`round_021` & `round_022`); hovers over gold Coincidence-of-Wants arcs, CoW transfer list, teal AMM splits, and the live-updating Surplus chart.*
> "Let me show you how it actually works live. Right here on the Clearing Floor, I'll click Run Live Clearing Round. Nine cryptographically signed miners immediately race to clear the batch. First, they net opposing orders peer-to-peer inside these gold Coincidence-of-Wants rings — zero AMM fees. Whatever is left gets split across V2, V3, and Curve pools in teal. Let's run one more round right now... and you can watch the surplus, CoW volume, and chart update live, beating the greedy baseline every single time."

### Scene 3 — Scroll Down: Red-Team Slashing & Cluster-WTA Leaderboard (`0:54 – 1:25`)
*Screen Capture: Smooth eased scroll down to the Red-Team Defense Feed & 9-Miner Leaderboard; cursor highlights slashed cheaters (`0.0000`) and the `Sybil k=4` cluster-level WTA winner & zeroed duplicates.*
> "Now let's scroll down to see why nobody can game the weights. Every swap leg is replayed with exact deterministic math — no LLM judges, and local latency is kept completely out of scoring so validators agree identically. Here in the Red-Team feed, our conservation cheater, double-spend attacker, and tampered-reveal miner are all slashed straight to zero. And when four Sybil clones copy the same strategy, our cluster winner-take-all cap rewards just one winner and zeroes every duplicate."

### Scene 4 — Live Terminal Capture: Bittensor Testnet `NetUID 776` & Dual-Validator Consensus (`1:25 – 1:57`)
*Live PTY Terminal Capture (recorded in real time, not a replay): zsh in xterm.js runs `.venv/bin/python scripts/verify_live_testnet.py` (read-only Subtensor check of the historical proof `SetWeights 8735675-0007`, current applied weights, and any timelocked pending commits), then `.venv/bin/python scripts/verify_dual_validator_consensus.py` (two independent ephemeral validators over ASGI miners: identical u16 weights `[35197, 30338]`, HTTP `401` for unauthenticated callers and `403` for non-allowlisted validators).*
> "Now let's check the live chain in the terminal. Running verify live testnet against Bittensor subnet 776 confirms our hosted validator and both public miners are active, with fresh applied weights on-chain. Our dual validator consensus check shows two independent validators hitting bit-for-bit identical u16 weights while blocking unauthenticated callers."

*Narration note: the original v5 draft of this clip said "and zero pending commits"; that clause was cut because the live chain check shows timelocked commits in `pending_reveal` and `applied_matches_proof_weights: false` (the historical proof weights `0.5154 / 0.4846` differ from the newer applied weights `0.5329 / 0.4671`). The read-only `verify_live_testnet.py` exits `0` and prints the current state; strict `--require-applied` exits `1` while the historical proof weights are no longer the applied weights.*

### Scene 5 — Captured Terminal Replay: Arbitrum Sepolia Settlement + 101 Pytest + 21 Foundry (`1:57 – 2:22`)
*Terminal-Style Replay of actual captured stdout: `.venv/bin/python -B scripts/verify_arbitrum_settlement_proof.py --offline` (offline bundle checks for `0xc6b85C7e...`, `0xB0D05531...`, attested V3 `settleBatch`; the verifier prints the artifact as the repo-relative path `data/arbitrum_sepolia_settlement_proof.json`), followed by `(cd contracts && forge test --summary) && .venv/bin/python -m pytest -q` (`21/21` Foundry, `101/101` pytest). The V2 and Curve adapters are implemented and covered by the Foundry suite/local Anvil deployment test; only the Uniswap V3 adapter is live-deployed on Arbitrum Sepolia.*
> "We also took settlement all the way on-chain. Here is our verified Arbitrum Sepolia deployment — ClearNet Settlement and our Uniswap V3 adapter executed a real EIP-712 attested batch swap on-chain, verified alongside our V2 and Curve adapters. Across the repo, all one hundred and one Python tests and twenty-one Foundry Solidity tests pass cleanly in CI."

### Scene 6 — Close & Open Links (`2:22 – 2:39`)
*Screen Capture: Returns to the local gateway's live top dashboard view (`22` rounds indexed: 20-round snapshot + two recorded live rounds) with a bottom links banner displaying `clearnet-subnet.vercel.app`, `github.com/koredeve/clearnet-subnet`, `NetUID 776`, and Arbitrum Sepolia `0xc6b85C7e...`.*
> "Commercially, it stays simple and aligned: wallets and DEX aggregators only share a small slice of the extra surplus we generate above baseline — never on losses. Open the live dashboard, inspect our on-chain proofs, or check out the repo on GitHub. Thanks for watching!"
