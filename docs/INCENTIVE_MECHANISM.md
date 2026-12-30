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

**Equivalence caveat:** This V3 replay is an intentional high-precision approximation, not bit-exact EVM equivalence at tick boundaries. A differential fuzz test against a real V3 pool (fork or Foundry) reporting max absolute/relative error and any sign flips on `actual_out >= expected_amount_out` is still needed before claiming exact EVM equivalence.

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

**Scope caveat:** In the recorded benchmark and epoch flow, epoch prices are seed-derived canonical prices and the baseline is the validator's built-in `BaselineGreedySolver`. "Excess surplus" is therefore validator-verified **modelled** surplus, not yet live executable surplus net of real gas, MEV, stale quotes, and execution-time pool state. Live state ingestion and a same-intent solve-vs-settle comparison remain roadmap items.

1. **Baseline Floor & Completeness Multiplier:** Validator runs its built-in single-hop sequential `BaselineGreedySolver` and clamps $S_{\text{base}} = \max(0, S_{\text{base,raw}})$. Excess surplus is $E_i = \max(0, S_{\text{net},i} - S_{\text{base}})$. Raw score is multiplied by quadratic fill completeness $(|\text{fills}_i| / |\text{intents}|)^2$ so dropping intents is strongly penalized.
2. **Latency Is Telemetry/SLA Only:** Commit and reveal timeouts are still enforced fail-closed (commit $>5000\text{ ms}$ or reveal $>3000\text{ ms}$ is slashed), and observed latencies are reported in telemetry/dashboard fields. Local commit latency is **excluded from the base score, per-coldkey pre-cap, cluster winner-take-all selection, and tie-breaks**, so independent validators seeing the same canonical problem and submissions produce bit-identical weights. (A dashboard `latency_multiplier` field is retained only as an informational tapering indicator, not as a weight input.)
3. **Per-Coldkey Pre-Cap, Broad Cluster-Cap Sybil Defense, Cluster-Level WTA & Convexity:**
   **Per-coldkey pre-cap (runs before clustering):** for each non-empty `coldkey`, only the single highest base-score UID (excess × completeness² × convexity, tie-broken by deterministic SHA-256 hash, then UID) enters the clusters. Every other UID sharing that `coldkey` receives `0.0` (`reason="coldkey_duplicate_capped"`, not slashed) and is removed before cluster membership is built. This prevents a same-coldkey hotkey portfolio from winning several clusters, zeroing honest rivals in each, and then leaving only its surviving UID paid by a post-cluster cap. Validator metagraph discovery and explicit `--miners` endpoints hydrate coldkeys from the live metagraph so this applies to chain-registered miners; a submission with an empty/missing coldkey fails closed (`missing_coldkey`, slashed) rather than bypassing the pre-cap. **Documented residual limitations:** (1) distinct coldkeys are not linkable on-chain, so a multi-coldkey coalition is treated like independent miners and is not solved by this pre-cap; (2) clustering uses tolerance bands, so perturbed variants just outside the near-equivalence thresholds across distinct coldkeys can also evade clustering and add EMA weight like independent miners; (3) a per-round cluster cap is not an operator-share cap across rounds: the SHA-256 tie-break includes `commit_hash`, which changes each round, so equal-score copies on distinct coldkeys can rotate WTA wins while non-winning members score 0 and decay through the normal EMA `(1-α)=0.75×` rather than the slash `(1-λ)=0.65×`; in the recorded benchmark, the three Sybil copies held `0.0114+0.2230+0.1612=0.3956` of the `0.4699` split-cluster EMA (~84%) while honest `multipool_split` UID 1 held ~16%; (4) connected-component clustering is transitive: A~B and B~C can be merged even when A and C are not near-equivalent, zeroing distinct honest plans; tightening this needs complete-linkage/diameter bounds or representative similarity and carries a clone-coverage tradeoff. Closing these cases fully requires identity, stronger semantic clone detection, and/or cluster-level EMA accounting and is intentionally documented rather than papered over.
   Every remaining valid plan with $E_i > 0$ is clustered via connected components over near-equivalent economic outcomes, using pool-agnostic signals: matching economic-flow fingerprints, near-equal total outcome (excess, CoW volume, AMM volume within tight bounds), relative L1 distance between pool-agnostic economic-flow vectors ($\le 2.5\%$), relative L1 distance between AMM pair vectors ($\le 0.2\%$), or hop-agnostic fill/leg overlap in the same CoW regime. This catches exact copies, CoW-surplus redistribution, token-pair detours, and chunking/pool-split hyperparameter variants.
   For any cluster of size $k \ge 2$:
   - **Cluster winner-take-all:** Exactly one member of the whole near-equivalence cluster — selected by highest deterministic base score (economics/quality), then deterministic SHA-256 tie-break, then lower UID — receives the full cluster cap (`sybil_penalty=1.0`, `reason="ok"`). Every other cluster member receives `0.0` (`sybil_penalty=0.0`, `sybil_cluster_inferior_clone`). The rule applies across the entire cluster regardless of whether members share an identical AMM route or submit distinct routing flows, chunk counts, or pool-split variants. Variant farming therefore cannot create multiple scoring representatives in a single round, dilute the winner, or amplify aggregate cluster weight beyond one member in that round; it also cannot zero a strictly better honest winner. The across-round operator-share residual from rotating winners is documented above.
   - **Exact duplicates & deterministic tie-break:** When exact duplicates have equal base score, the deterministic SHA-256 tie-break (`round_id|seed|hotkey|commit_hash|uid`, lower UID last) selects the single cluster winner; all other copies receive zero. Commit latency does not influence this outcome — a faster copy has no scoring advantage — and independent validators select the same winner without relying on local wall-clock observations. Because `commit_hash` changes each round, equal-score copies can still rotate the winner across rounds; see residual limitation (3) above.
   - Raw scores are also scaled by **winner-quality convexity** $(E_i / E_{\max})^6$ using the round's global best excess among the per-coldkey representatives that enter clustering, crushing deliberate detour degradation. This intentionally concentrates weight on clearly better plans: a solver at 95/90/80/70% of $E_{\max}$ keeps roughly 73.5/53.1/26.2/11.8% of this factor before other terms. A sensitivity table over multiple rounds is still future evidence. Duplicate UID/hotkey submissions within a round are rejected (`duplicate_uid_or_hotkey`, slashed) and never receive a second EMA update.
4. **Rolling EMA with Hotkey-Rotation Reset & Multiplicative Slash:**
   - If a UID rotates to a new `hotkey`, its prior `ema_scores[uid]` resets to `0.0` before scoring so rotated keys never inherit accrued trust.
   - Honest round: $\text{EMA}_i^{(t)} = (1 - \alpha)\,\text{EMA}_i^{(t-1)} + \alpha \cdot \hat{r}_i^{(t)}$ ($\alpha = 0.25$)
   - Slashed round (`invalid_sig`, `commit_mismatch`, `invalid_plan`, timeout): $\text{EMA}_i^{(t)} = (1 - \lambda)\,\text{EMA}_i^{(t-1)}$ ($\lambda = 0.35$)
   - Absent from submissions (`uid` missing from the round's `submissions`, e.g. dropped from metagraph/axon discovery): treated as a slashed round with the same multiplicative decay $(1 - \lambda)$, clamped to `0.0` below `1e-9`. Valid submissions that do not beat the baseline (`below_or_equal_baseline`) decay at that same slash rate, so camping on a zero-scoring baseline plan cannot preserve EMA faster than going absent. Stale EMA entries therefore decay out instead of keeping weight indefinitely; `last_hotkey_by_uid` is retained so a later hotkey rotation still resets trust. EMA state is written atomically, and a corrupt/unreadable EMA state file fails closed (`invalid EMA state file ...`) instead of silently resetting to empty.
5. **On-Chain Normalization:** Final Bittensor weights are L1-normalized ($\sum w_i = 1.0$) and quantized to `u16` (`sum <= 65535`) via deterministic largest-remainder allocation (ties by lower UID) before `bt.SetWeights`, so the vector stays within the 65,535 budget for any number of positive-EMA UIDs. Zero-EMA UIDs are omitted.
