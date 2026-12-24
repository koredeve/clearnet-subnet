import type { RoundRecord } from "../types";

export function SurplusChart({ rounds }: { rounds: RoundRecord[] }) {
  if (rounds.length === 0) {
    return <p className="panel-meta">No round history recorded yet.</p>;
  }

  const points = rounds.slice(-16).map((r) => {
    const base = r.baseline_surplus_usdc ?? 0;
    const cowDetail = r.scoring.details.find(
      (d) => d.solver_name === "cow_ring_hybrid" || d.uid === 2
    );
    const bestValid = Math.max(
      base,
      cowDetail && cowDetail.valid ? cowDetail.net_surplus_usdc : base
    );
    return {
      label: r.round_id.replace("round_", "R"),
      base,
      best: bestValid,
    };
  });

  const maxVal = Math.max(100, ...points.map((p) => p.best)) * 1.1;
  const w = 440;
  const h = 190;
  const padL = 42;
  const padB = 26;
  const padT = 14;
  const chartW = w - padL - 12;
  const chartH = h - padB - padT;
  const groupW = chartW / Math.max(1, points.length);
  const barW = Math.max(4, Math.min(12, groupW * 0.34));

  const latest = points[points.length - 1];
  const avgGain =
    points.reduce((acc, p) => acc + Math.max(0, p.best - p.base), 0) / points.length;

  return (
    <figure className="chart-figure">
      <svg
        className="chart-svg"
        viewBox={`0 0 ${w} ${h}`}
        role="img"
        aria-label={`Surplus comparison bar chart across ${points.length} rounds. Average ClearNet excess surplus is $${Math.round(avgGain).toLocaleString("en-US")}.`}
      >
        {[0, 0.5, 1].map((frac) => {
          const y = padT + chartH * (1 - frac);
          const v = Math.round((maxVal * frac) / 1000);
          return (
            <g key={frac}>
              <line
                x1={padL}
                x2={w - 10}
                y1={y}
                y2={y}
                stroke="var(--border-subtle)"
                strokeWidth="1"
              />
              <text
                x={padL - 6}
                y={y + 3}
                textAnchor="end"
                fill="var(--ink-muted)"
                fontSize="9"
                fontFamily="var(--font-mono)"
              >
                ${v}k
              </text>
            </g>
          );
        })}

        {points.map((pt, i) => {
          const xBase = padL + i * groupW + groupW * 0.14;
          const hBase = (pt.base / maxVal) * chartH;
          const hBest = (pt.best / maxVal) * chartH;
          const showLabel = points.length <= 10 || i % 2 === 0 || i === points.length - 1;
          return (
            <g key={pt.label}>
              <rect
                x={xBase}
                y={padT + chartH - hBase}
                width={barW}
                height={Math.max(1, hBase)}
                fill="var(--border-strong)"
                rx="1.5"
              />
              <rect
                x={xBase + barW + 2}
                y={padT + chartH - hBest}
                width={barW}
                height={Math.max(1, hBest)}
                fill="var(--accent-gold)"
                rx="1.5"
              />
              {showLabel && (
                <text
                  x={xBase + barW}
                  y={h - 8}
                  textAnchor="middle"
                  fill="var(--ink-muted)"
                  fontSize="8.5"
                  fontFamily="var(--font-mono)"
                >
                  {pt.label}
                </text>
              )}
            </g>
          );
        })}
      </svg>

      <figcaption className="chart-caption">
        Latest {latest.label}: Baseline{" "}
        <span className="mono">${Math.round(latest.base).toLocaleString("en-US")}</span> vs.
        ClearNet <span className="mono">${Math.round(latest.best).toLocaleString("en-US")}</span>{" "}
        (avg excess <span className="mono">+${Math.round(avgGain).toLocaleString("en-US")}/round</span>)
      </figcaption>
    </figure>
  );
}
