# ClearNet Incentive Mechanism & Verification Specification

ClearNet scores Bittensor miners strictly on **deterministic, zero-LLM execution-plan verification**. Every swap leg is attributed to a specific filled intent, replayed sequentially against deep-copied AMM state transitions, and settled inside per-intent escrow accounts.

---

## 1. Exact AMM State-Transition Rules

All pools are deep-copied once per candidate `ExecutionPlan` and mutated **sequentially** across `amm_legs`. Replaying an earlier leg's reserve or tick state is mathematically impossible.

### Uniswap V2 (Exact Integer Math)
For fee $f = \text{fee\_bps} \in [0, 10000)$:
$$\Delta_{\text{in,eff}} = \Delta_{\text{in}} \cdot (10000 - f)$$
$$\Delta_{\text{out}} = \left\lfloor \frac{\Delta_{\text{in,eff}} \cdot R_{\text{out}}}{R_{\text{in}} \cdot 10000 + \Delta_{\text{in,eff}}} \right\rfloor$$
Pool reserves update immediately: $R_{\text{in}} \leftarrow R_{\text{in}} + \Delta_{\text{in}}$, $R_{\text{out}} \leftarrow R_{\text{out}} - \Delta_{\text{out}}$.

### Uniswap V3 Multi-Tick (High-Precision Decimal, Floor-Rounded)
Using `Decimal(prec=60)` inside `localcontext()` (note: high-precision approximation of per-step Q64.96 math, floor-rounded once per leg to raw integer base units):
- Input fee deducted upfront: $\Delta_{\text{in,eff}} = \Delta_{\text{in}} \cdot (10000 - f) / 10000$.
- Within each active tick range $[\sqrt{P_a}, \sqrt{P_b}]$ with liquidity $L$:
  - `zero_for_one` ($\sqrt{P}$ decreases): $\Delta x = L \cdot \left(\frac{1}{\sqrt{P_a}} - \frac{1}{\sqrt{P}}\right)$, $\Delta y = L \cdot (\sqrt{P} - \sqrt{P_a})$.
  - `one_for_zero` ($\sqrt{P}$ increases): $\Delta y = L \cdot (\sqrt{P_b} - \sqrt{P})$, $\Delta x = L \cdot \left(\frac{1}{\sqrt{P}} - \frac{1}{\sqrt{P_b}}\right)$.
- `current_tick` is recomputed directly from updated `cur_sqrt` after every swap. Exhausting all tick liquidity raises `AmmError`.

### Curve StableSwap (Exact Integer Newton-Raphson + Rate Scaling)
Balances are normalized to 18-decimal precision using $m_k = 10^{18 - d_k}$ **and** optional `1e18`-scaled exchange rates $r_k$ (required for LST pools such as `wstETH/WETH`):
$$x_k = \left\lfloor \frac{b_k \cdot m_k \cdot r_k}{10^{18}} \right\rfloor$$
$$A n^n \sum_{k=1}^n x_k + D = A D n^n + \frac{D^{n+1}}{n^n \prod_{k=1}^n x_k}$$
Both `get_D` and `get_y` iterate integer Newton-Raphson until $|y - y_{\text{prev}}| \le 1$ (max 255 iterations). Fee `fee_bps` is deducted on the normalized `dy` **before** converting back to raw units via floor division (matching real Curve behavior).

---

## 2. Per-Intent Escrow Conservation & Closed-Cycle Prevention

Each filled intent $u$ starts with its own escrow ledger $E_u[t]$ initialized to $E_u[\text{in}_u] = \text{amount\_in\_filled}_u$:

1. **Conservation-bearing CoW Transfers:** Each `CowTransfer(u -> v, token, amt)` debits $E_u[\text{token}] \mathrel{-}= \text{amt}$ and credits $E_v[\text{token}] \mathrel{+}= \text{amt}$ (rejected if $E_u[\text{token}] < \text{amt}$).
2. **Per-Intent AMM Attribution & Cycle Ban:** Every `AmmSwapLeg` must specify a valid `intent_id` $u$:
   - Must have sufficient escrow funding $E_u[\text{token\_in}] \ge \Delta_{\text{in}}$.
   - Rejects endpoint-reversal cycles (`leg.token_out == intent.token_in` or `leg.token_in == intent.token_out`), AND enforces acyclicity of each intent's directed token graph (DFS cycle detection), blocking arbitrary intermediate-token cycles such as `WETH->USDC->WBTC->USDC->USDT` while preserving cross-intent CoW rings.
   - Replays sequentially against shared mutable pools (`actual_out >= expected_amount_out`), updating $E_u$ in-place.
3. **Per-Intent Settlement:** After all legs, $E_u[\text{out}_u] \ge \text{amount\_out\_received}_u$ and $\forall t,\; E_u[t] \ge 0$.
4. **Full vs. Partial Fills:** Full fills require `amount_in_filled == intent.amount_in` and `amount_out_received >= intent.min_amount_out`. Partial fills require exact integer cross-multiplication:
   $$\text{amount\_out\_received} \cdot \text{intent.amount\_in} \ge \text{intent.min\_amount\_out} \cdot \text{amount\_in\_filled}$$
5. **Non-empty fills & Trust-Boundary Checks:** Empty plans, non-positive oracle prices, and negative gas prices are rejected.
6. **Truthful CoW volume:** Credited CoW volume per token is strictly capped at unrouted peer-to-peer flow: `min(max(0, user_in[t] - amm_in[t]), max(0, user_out[t] - amm_out[t]))`, so attaching fake `cow_transfers` to an AMM-routed plan fails conservation or credits `$0.00`.

---

## 3. Commit-Reveal & Cryptographic Binding

Each miner signs both phases with its Bittensor `sr25519` hotkey:
- **Commit:** `C = SHA256(round_id || "|" || hotkey || "|" || salt || "|" || canonical_json(plan))`
- **Reveal:** Validator verifies `sr25519` signature on the commit message, `sr25519` signature on the reveal message, and exact equality between `SHA256(...)` and `C`. A single-wei post-commit mutation fails immediately (`commit_mismatch`).
- **Canonical Problem Binding:** Commit/reveal signatures include the canonical `problem_hash`. Miner caches are keyed by `(round_id, problem_hash)` with bounded LRU eviction, so posting a different `BatchProblem` with the same `round_id` cannot overwrite the honest plan. Ambiguous reveals without `problem_hash` are rejected (`409`), and repeated reveals for multiple validators in the same epoch are non-destructive.
- **Validator Epoch Consensus:** Epoch `round_id`, seed, and span prices are derived deterministically from chain block hash (`derive_epoch_seed` + `canonical_epoch_prices(seed)`), with fail-closed `get_block_hash(..., strict=True)` so all validators construct byte-identical `BatchProblem` state.

---

## 4. Surplus Objective, Baseline Floor, Sybil Penalty & EMA Slash

For each verified plan, net surplus (in integer USDC micro-units) is:
$$S_{\text{net}} = \sum_{u} \text{val}_{\text{USDC}}(\text{out}_u - \text{min\_out}_u) - \sum_{\ell} \text{gas}(\text{type}_\ell)$$

1. **Baseline Floor & Completeness Multiplier:** Validator runs its built-in single-hop sequential `BaselineGreedySolver` and clamps $S_{\text{base}} = \max(0, S_{\text{base,raw}})$. Excess surplus is $E_i = \max(0, S_{\text{net},i} - S_{\text{base}})$. Raw score is multiplied by quadratic fill completeness $(|\text{fills}_i| / |\text{intents}|)^2$ so dropping intents is strongly penalized.
2. **Latency Taper:** $L_i = 1.0$ for commit latency $\le 3000\text{ ms}$, tapering linearly to $0.5$ at $5000\text{ ms}$. (Commit latency only; reveal must satisfy the SLA timeout.)
3. **Per-Coldkey Pre-Cap, Broad Cluster-Cap Sybil Defense, Cluster-Level WTA & Convexity:**
   **Per-coldkey pre-cap (runs before clustering):** for each non-empty `coldkey`, only the single highest base-score UID (excess × completeness² × convexity × latency, tie-broken by earliest commit, deterministic hash, then UID) enters the clusters. Every other UID sharing that `coldkey` receives `0.0` (`reason="coldkey_duplicate_capped"`, not slashed) and is removed before cluster membership is built. This prevents a same-coldkey hotkey portfolio from winning several clusters, zeroing honest rivals in each, and then leaving only its surviving UID paid by a post-cluster cap. Validator metagraph discovery and explicit `--miners` endpoints hydrate coldkeys from the live metagraph so this applies to chain-registered miners. **Documented limitation:** distinct coldkeys are not linkable on-chain, so a multi-coldkey Sybil coalition is still treated like independent miners and is not solved by this pre-cap.
   Every remaining valid plan with $E_i > 0$ is clustered via connected components over near-equivalent economic outcomes, using pool-agnostic signals: matching economic-flow fingerprints, near-equal total outcome (excess, CoW volume, AMM volume within tight bounds), relative L1 distance between pool-agnostic economic-flow vectors ($\le 2.5\%$), relative L1 distance between AMM pair vectors ($\le 0.2\%$), or hop-agnostic fill/leg overlap in the same CoW regime. This catches exact copies, CoW-surplus redistribution, token-pair detours, and chunking/pool-split hyperparameter variants.
   For any cluster of size $k \ge 2$:
   - **Cluster winner-take-all:** Exactly one member of the whole near-equivalence cluster — selected by highest base score (quality/economics × latency multiplier), then earliest commit latency, then deterministic cryptographic tie-break — receives the full cluster cap (`sybil_penalty=1.0`, `reason="ok"`). Every other cluster member receives `0.0` (`sybil_penalty=0.0`, `sybil_cluster_inferior_clone`). The rule applies across the entire cluster regardless of whether members share an identical AMM route or submit distinct routing flows, chunk counts, or pool-split variants. Variant farming therefore cannot create multiple scoring representatives, dilute the winner, or amplify aggregate cluster weight beyond one member; it also cannot zero a strictly better honest winner.
   - **Fastest identical submission:** When exact duplicates compete inside a cluster, the highest base score (earliest/fastest commit within the latency taper) is the single cluster winner; later copies receive zero. A faster identical-plan submitter is indistinguishable from an independent solver under pseudonymous UIDs, so it cannot be excluded by plan similarity alone.
   - Raw scores are also scaled by **winner-quality convexity** $(E_i / E_{\max})^6$ using the round's global best excess among the per-coldkey representatives that enter clustering, crushing deliberate detour degradation.
4. **Rolling EMA with Hotkey-Rotation Reset & Multiplicative Slash:**
   - If a UID rotates to a new `hotkey`, its prior `ema_scores[uid]` resets to `0.0` before scoring so rotated keys never inherit accrued trust.
   - Honest round: $\text{EMA}_i^{(t)} = (1 - \alpha)\,\text{EMA}_i^{(t-1)} + \alpha \cdot \hat{r}_i^{(t)}$ ($\alpha = 0.25$)
   - Slashed round (`invalid_sig`, `commit_mismatch`, `invalid_plan`, timeout): $\text{EMA}_i^{(t)} = (1 - \lambda)\,\text{EMA}_i^{(t-1)}$ ($\lambda = 0.35$)
   - Absent from submissions (`uid` missing from the round's `submissions`, e.g. dropped from metagraph/axon discovery): treated as a slashed round with the same multiplicative decay $(1 - \lambda)$, clamped to `0.0` below `1e-9`. Stale EMA entries therefore decay out instead of keeping weight indefinitely; `last_hotkey_by_uid` is retained so a later hotkey rotation still resets trust.
5. **On-Chain Normalization:** Final Bittensor weights are L1-normalized ($\sum w_i = 1.0$) and quantized to `u16` (`sum <= 65535`) via `bt.SetWeights`.
