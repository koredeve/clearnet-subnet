import type { TopologyResponse } from "../types";

const TOKEN_ORDER = ["WETH", "USDC", "WBTC", "USDT", "DAI", "wstETH"];

function formatUsd(val: number): string {
  return `$${Math.round(val).toLocaleString("en-US")}`;
}

export function ClearingRingSvg({ topology }: { topology: TopologyResponse }) {
  const cx = 210;
  const cy = 175;
  const radius = 122;

  const nodePositions: Record<string, { x: number; y: number }> = {};
  const tokens = TOKEN_ORDER.filter((t) => t in topology.tokens);
  const allTokens = tokens.length > 0 ? tokens : Object.keys(topology.tokens);

  allTokens.forEach((sym, idx) => {
    const angle = -Math.PI / 2 + (idx * 2 * Math.PI) / allTokens.length;
    nodePositions[sym] = {
      x: cx + radius * Math.cos(angle),
      y: cy + radius * Math.sin(angle),
    };
  });

  // Group AMM legs by pair
  const ammPairTotals = new Map<string, { from: string; to: string; usd: number; count: number }>();
  for (const leg of topology.amm_legs) {
    const key = `${leg.token_in}->${leg.token_out}`;
    const prev = ammPairTotals.get(key) ?? { from: leg.token_in, to: leg.token_out, usd: 0, count: 0 };
    prev.usd += leg.amount_usdc;
    prev.count += 1;
    ammPairTotals.set(key, prev);
  }

  // CoW flows (from_token -> token)
  const cowEdges = topology.cow_transfers.map((tr) => ({
    from: tr.from_token,
    to: tr.to_token || tr.token,
    token: tr.token,
    usd: tr.amount_usdc,
  }));

  function curvedPath(x1: number, y1: number, x2: number, y2: number, bend: number): string {
    const mx = (x1 + x2) / 2;
    const my = (y1 + y2) / 2;
    const dx = x2 - x1;
    const dy = y2 - y1;
    const len = Math.hypot(dx, dy) || 1;
    const nx = -dy / len;
    const ny = dx / len;
    const cpx = mx + nx * bend;
    const cpy = my + ny * bend;
    return `M ${x1.toFixed(1)} ${y1.toFixed(1)} Q ${cpx.toFixed(1)} ${cpy.toFixed(1)} ${x2.toFixed(1)} ${y2.toFixed(1)}`;
  }

  return (
    <figure className="ring-figure">
      <div className="ring-layout">
        <svg
          className="ring-svg"
          viewBox="0 0 420 350"
          role="img"
          aria-label={`Hexagonal clearing ring for ${topology.round_id} showing ${topology.cow_transfers.length} peer-to-peer CoW transfers and ${topology.amm_legs.length} AMM split legs`}
        >
          <circle
            cx={cx}
            cy={cy}
            r={radius}
            fill="none"
            stroke="var(--border-subtle)"
            strokeWidth="1"
            strokeDasharray="3 5"
          />

          {/* Teal AMM split chords */}
          {Array.from(ammPairTotals.entries()).map(([key, edge], idx) => {
            const p1 = nodePositions[edge.from];
            const p2 = nodePositions[edge.to];
            if (!p1 || !p2) return null;
            const sw = Math.min(4.5, Math.max(1.2, Math.log10(edge.usd + 10) - 2.4));
            return (
              <path
                key={key}
                d={curvedPath(p1.x, p1.y, p2.x, p2.y, idx % 2 === 0 ? -18 : 18)}
                fill="none"
                stroke="var(--accent-teal)"
                strokeOpacity="0.62"
                strokeWidth={sw}
              />
            );
          })}

          {/* Gold CoW peer-to-peer netting arcs */}
          {cowEdges.map((edge, idx) => {
            const p1 = nodePositions[edge.from];
            const p2 = nodePositions[edge.to];
            if (!p1 || !p2 || edge.from === edge.to) return null;
            const sw = Math.min(5, Math.max(1.8, Math.log10(edge.usd + 10) - 2.2));
            return (
              <path
                key={`${edge.from}-${edge.to}-${idx}`}
                className="flow-pulse"
                d={curvedPath(p1.x, p1.y, p2.x, p2.y, idx % 2 === 0 ? 34 : -34)}
                fill="none"
                stroke="var(--accent-gold)"
                strokeWidth={sw}
                strokeOpacity="0.92"
              />
            );
          })}

          {/* Center summary stamp with opaque ledger backing */}
          <rect
            x={cx - 64}
            y={cy - 24}
            width="128"
            height="48"
            rx="8"
            fill="var(--bg-canvas)"
            fillOpacity="0.96"
            stroke="var(--accent-gold)"
            strokeOpacity="0.55"
            strokeWidth="1"
          />
          <text
            x={cx}
            y={cy - 6}
            textAnchor="middle"
            fill="var(--ink-muted)"
            fontSize="9.5"
            fontFamily="var(--font-mono)"
          >
            COW MATCHED
          </text>
          <text
            x={cx}
            y={cy + 14}
            textAnchor="middle"
            fill="var(--accent-gold)"
            fontSize="16"
            fontWeight="700"
            fontFamily="var(--font-display)"
          >
            {formatUsd(topology.cow_volume_usdc)}
          </text>

          {/* Token nodes */}
          {allTokens.map((sym) => {
            const pos = nodePositions[sym];
            const price = topology.tokens[sym]?.price_usdc ?? 0;
            return (
              <g key={sym} transform={`translate(${pos.x}, ${pos.y})`}>
                <circle r="29" fill="var(--bg-elevated)" stroke="var(--border-strong)" strokeWidth="1.5" />
                <text
                  y="-2"
                  textAnchor="middle"
                  fill="var(--ink-primary)"
                  fontSize="11.5"
                  fontWeight="600"
                  fontFamily="var(--font-mono)"
                >
                  {sym}
                </text>
                <text
                  y="11"
                  textAnchor="middle"
                  fill="var(--ink-muted)"
                  fontSize="8.5"
                  fontFamily="var(--font-mono)"
                >
                  {price >= 100 ? `$${Math.round(price)}` : `$${price.toFixed(2)}`}
                </text>
              </g>
            );
          })}
        </svg>

        <div className="breakdown-lists">
          <div>
            <h3 className="sublist-heading">
              CoW Peer-to-Peer Transfers ({topology.cow_transfers.length})
            </h3>
            {topology.cow_transfers.length === 0 ? (
              <p className="panel-meta">No direct or 3-way CoW ring overlaps in this round.</p>
            ) : (
              <ul className="compact-list">
                {topology.cow_transfers.map((tr, i) => (
                  <li key={`${tr.from_intent_id}-${tr.to_intent_id}-${i}`} className="compact-row cow">
                    <span>
                      {tr.from_intent_id.replace("intent_", "#")} &rarr; {tr.to_intent_id.replace("intent_", "#")} ({tr.token})
                    </span>
                    <span>{formatUsd(tr.amount_usdc)}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div>
            <h3 className="sublist-heading">
              AMM Split Legs ({topology.amm_legs.length})
            </h3>
            <ul className="compact-list">
              {topology.amm_legs.map((leg, i) => (
                <li key={`${leg.pool_id}-${i}`} className="compact-row amm">
                  <span>
                    {leg.pool_type.toUpperCase()} {leg.token_in}&rarr;{leg.token_out}
                  </span>
                  <span>{formatUsd(leg.amount_usdc)}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </div>

      <figcaption className="ring-caption">
        <span className="legend-item">
          <span className="legend-swatch gold" aria-hidden="true" />
          CoW netting ({topology.cow_transfers.length} legs, zero AMM fee)
        </span>
        <span className="legend-item">
          <span className="legend-swatch teal" aria-hidden="true" />
          V2 / V3 / Curve split routing ({topology.amm_legs.length} legs)
        </span>
        <span className="mono">
          Filled: {topology.filled_intents}/{topology.total_intents} intents
        </span>
      </figcaption>
    </figure>
  );
}
