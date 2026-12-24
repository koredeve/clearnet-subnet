import type { LeaderboardRow } from "../types";

function shortenKey(key: string): string {
  if (key.length <= 14) return key;
  return `${key.slice(0, 6)}…${key.slice(-5)}`;
}

function money(val: number): string {
  return `$${val.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function LeaderboardTable({
  rows,
  latestRoundId,
}: {
  rows: LeaderboardRow[];
  latestRoundId?: string;
}) {
  return (
    <div
      tabIndex={0}
      role="region"
      aria-labelledby="leaderboard-caption"
      className="table-wrapper"
    >
      <table>
        <caption id="leaderboard-caption" className="visually-hidden">
          ClearNet Bittensor miner leaderboard and weights for {latestRoundId ?? "latest round"}
        </caption>
        <thead>
          <tr>
            <th scope="col">UID</th>
            <th scope="col">Solver / Hotkey</th>
            <th scope="col">Status</th>
            <th scope="col" className="num">Excess Surplus</th>
            <th scope="col" className="num">CoW Volume</th>
            <th scope="col" className="num">Latency</th>
            <th scope="col" className="num">Weight</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            let statusClass = "ok";
            let statusText = "Verified";
            if (r.last_slashed) {
              statusClass = "slashed";
              statusText = "Slashed";
            } else if (r.cluster_size > 1) {
              statusClass = "sybil";
              statusText = `Sybil k=${r.cluster_size}`;
            } else if (r.last_excess_surplus_usdc <= 0) {
              statusClass = "sybil";
              statusText = "Floor";
            }

            const pct = Math.max(0, Math.min(100, r.weight * 100));
            return (
              <tr key={r.uid}>
                <th scope="row">{r.uid}</th>
                <td>
                  <div className="mono">{r.solver_name}</div>
                  <div className="panel-meta">{shortenKey(r.hotkey)}</div>
                </td>
                <td>
                  <span className={`badge ${statusClass}`}>{statusText}</span>
                </td>
                <td className="num">{money(r.last_excess_surplus_usdc)}</td>
                <td className="num">${Math.round(r.last_cow_volume_usdc).toLocaleString("en-US")}</td>
                <td className="num">{r.last_latency_ms.toFixed(1)} ms</td>
                <td className="num">
                  <div className="weight-bar-wrap">
                    <div className="weight-track" aria-hidden="true">
                      <div className="weight-fill" style={{ width: `${pct}%` }} />
                    </div>
                    <span>{r.weight.toFixed(4)}</span>
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
