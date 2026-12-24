# ClearNet Incentive Mechanism & Verification Specification

ClearNet scores Bittensor miners strictly on **deterministic, zero-LLM execution-plan verification**. Every swap leg is replayed sequentially against exact AMM state transitions, and every token must conserve globally in integer base units.

---

## 1. Exact AMM State-Transition Rules

All pools are deep-copied once per candidate `ExecutionPlan` and mutated **sequentially** across `amm_legs`. Replaying an earlier leg's reserve or tick state is mathematically impossible.

### Uniswap V2 (Exact Integer Math)
For fee $f = \text{fee\_bps} \in [0, 10000)$:
$$\Delta_{\text{in,eff}} = \Delta_{\text{in}} \cdot (10000 - f)$$
$$\Delta_{\text{out}} = \left\lfloor \frac{\Delta_{\text{in,eff}} \cdot R_{\text{out}}}{R_{\text{in}} \cdot 10000 + \Delta_{\text{in,eff}}} \right\rfloor$$
Pool reserves update immediately: $R_{\text{in}} \leftarrow R_{\text{in}} + \Delta_{\text{in}}$, $R_{\text{out}} \leftarrow R_{\text{out}} - \Delta_{\text{out}}$.

### Uniswap V3 Multi-Tick (High-Precision Decimal, Floor-Rounded)
Using `Decimal(prec=60)` inside `localcontext()`:
- Input fee deducted upfront: $\Delta_{\text{in,eff}} = \Delta_{\text{in}} \cdot (10000 - f) / 10000$.
- Within each active tick range $[\sqrt{P_a}, \sqrt{P_b}]$ with liquidity $L$:
  - `zero_for_one` ($\sqrt{P}$ decreases): $\Delta x = L \cdot \left(\frac{1}{\sqrt{P_a}} - \frac{1}{\sqrt{P}}\right)$, $\Delta y = L \cdot (\sqrt{P} - \sqrt{P_a})$.
  - `one_for_zero` ($\sqrt{P}$ increases): $\Delta y = L \cdot (\sqrt{P_b} - \sqrt{P})$, $\Delta x = L \cdot \left(\frac{1}{\sqrt{P}} - \frac{1}{\sqrt{P_b}}\right)$.
- Output is floor-rounded to raw integer base units (`ROUND_FLOOR`). Exhausting all tick liquidity raises `AmmError`.

### Curve StableSwap (Exact Integer Newton-Raphson)
Balances are normalized to 18-decimal precision using $m_k = 10^{18 - d_k}$ before solving:
$$A n^n \sum_{k=1}^n x_k + D = A D n^n + \frac{D^{n+1}}{n^n \prod_{k=1}^n x_k}$$
Both `get_D` and `get_y` iterate integer Newton-Raphson until $|y - y_{\text{prev}}| \le 1$ (max 255 iterations). A 1-wei rounding cushion is subtracted before converting back via floor division and applying `fee_bps`.

---

## 2. Clearing-House Conservation Invariant

For every token $t$ in the batch:
$$B_t = \sum_{u \in \text{fills}} \text{user\_in}_{u,t} + \sum_{\ell \in \text{amm\_legs}} \text{actual\_out}_{\ell,t} - \sum_{u \in \text{fills}} \text{user\_out}_{u,t} - \sum_{\ell \in \text{amm\_legs}} \text{amm\_in}_{\ell,t}$$

**Hard Validity Rule:**
1. $\forall t,\; B_t \ge 0$ (zero phantom token creation; rounding dust left behind lowers the miner's own surplus).
2. $\forall \ell,\; \text{actual\_out}_\ell \ge \text{expected\_amount\_out}_\ell$ (blocks fake quotes).
3. Full fills require `amount_in_filled == intent.amount_in` and `amount_out_received >= intent.min_amount_out`.
4. Partial fills (`allow_partial=True`) require exact integer cross-multiplication:
   $$\text{amount\_out\_received} \cdot \text{intent.amount\_in} \ge \text{intent.min\_amount\_out} \cdot \text{amount\_in\_filled}$$
5. CoW transfers are capped to actual matched peer-to-peer token volume $\min(\sum \text{user\_in}_t, \sum \text{user\_out}_t)$ and cannot invent tokens or credits.

---

## 3. Commit-Reveal & Cryptographic Binding

Each miner signs both phases with its Bittensor `sr25519` hotkey:
- **Commit:** `C = SHA256(round_id || "|" || hotkey || "|" || salt || "|" || canonical_json(plan))`
- **Reveal:** Validator verifies `sr25519` signature on the commit message, `sr25519` signature on the reveal message, and exact equality between `SHA256(...)` and `C`. A single-wei post-commit mutation fails immediately (`commit_mismatch`).

---

## 4. Surplus Objective, Baseline Floor, Sybil Penalty & EMA Slash

For each verified plan, net surplus (in integer USDC micro-units) is:
$$S_{\text{net}} = \sum_{u} \text{val}_{\text{USDC}}(\text{out}_u - \text{min\_out}_u) - \sum_{\ell} \text{gas}(\text{type}_\ell)$$

1. **Baseline Floor:** Validator runs its built-in single-hop sequential `BaselineGreedySolver` to obtain $S_{\text{base}}$. Excess surplus is $E_i = \max(0, S_{\text{net},i} - S_{\text{base}})$. Zero excess = zero reward.
2. **Latency Taper:** $L_i = 1.0$ for commit latency $\le 1500\text{ ms}$, tapering linearly to $0.5$ at $5000\text{ ms}$.
3. **Super-Linear Sybil Copy Penalty:** Every valid plan with $E_i > 0$ is mapped to a quantized structural fingerprint (aggregating AMM flow by `(pool_id, token_in, token_out)` and quantizing amounts into ~1% buckets so minor reordering/jitter cannot evade detection). If $k$ miners share a fingerprint, each receives penalty:
   $$P(k) = \frac{1}{k^{p}}, \quad p = 1.5$$
   **Anti-Sybil Theorem:** Total combined raw score of cloning one plan across $k$ UIDs is:
   $$k \cdot \frac{E \cdot L}{k^{1.5}} = \frac{E \cdot L}{\sqrt{k}} < E \cdot L \quad \forall k \ge 2$$
   For example, cloning a solver across 4 UIDs halves total emission (`0.50x`). Splitting across Sybils is strictly unprofitable.
4. **Rolling EMA with Multiplicative Slash:**
   - Honest round: $\text{EMA}_i^{(t)} = (1 - \alpha)\,\text{EMA}_i^{(t-1)} + \alpha \cdot \hat{r}_i^{(t)}$ ($\alpha = 0.25$)
   - Slashed round (`invalid_sig`, `commit_mismatch`, `invalid_plan`, timeout): $\text{EMA}_i^{(t)} = (1 - \lambda)\,\text{EMA}_i^{(t-1)}$ ($\lambda = 0.35$)
5. **On-Chain Normalization:** Final Bittensor weights are L1-normalized ($\sum w_i = 1.0$) and quantized to `u16` via `bt.SetWeights`.
