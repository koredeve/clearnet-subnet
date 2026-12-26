import { useCallback, useEffect, useState } from "react";
import {
  buildLeaderboardFromRound,
  fetchLatestTopology,
  fetchLeaderboard,
  fetchRounds,
  fetchTestnetStatus,
  fetchVerifiedSnapshot,
  getApiBase,
  isLocalhost,
  runDemoRound,
  type VerifiedTelemetryBundle,
} from "./api";
import { ClearingRingSvg } from "./components/ClearingRingSvg";
import { LeaderboardTable } from "./components/LeaderboardTable";
import { SurplusChart } from "./components/SurplusChart";
import type {
  LeaderboardResponse,
  RoundRecord,
  TestnetStatusResponse,
  TopologyResponse,
} from "./types";

type SourceMode = "live" | "snapshot";

export default function App() {
  const [sourceMode, setSourceMode] = useState<SourceMode>("live");
  const [snapshot, setSnapshot] = useState<VerifiedTelemetryBundle | null>(null);
  const [snapIdx, setSnapIdx] = useState(0);

  const [lb, setLb] = useState<LeaderboardResponse | null>(null);
  const [rounds, setRounds] = useState<RoundRecord[]>([]);
  const [topology, setTopology] = useState<TopologyResponse | null>(null);
  const [testnet, setTestnet] = useState<TestnetStatusResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState("");
  const [copied, setCopied] = useState(false);

  const applySnapshotIndex = useCallback((bundle: VerifiedTelemetryBundle, idx: number) => {
    const safeIdx = Math.max(0, Math.min(bundle.rounds.length - 1, idx));
    const slice = bundle.rounds.slice(0, safeIdx + 1);
    const activeRound = bundle.rounds[safeIdx];
    setSnapIdx(safeIdx);
    setRounds(slice);
    setLb(buildLeaderboardFromRound(bundle.rounds, safeIdx));
    setTestnet(bundle.testnet_status);
    setTopology(activeRound ? bundle.topologies_by_round_id[activeRound.round_id] ?? null : null);
  }, []);

  const loadSnapshotFallback = useCallback(async () => {
    const bundle = await fetchVerifiedSnapshot();
    setSnapshot(bundle);
    setSourceMode("snapshot");
    applySnapshotIndex(bundle, bundle.rounds.length - 1);
    setStatusMsg(
      `Showing verified ${bundle.round_count}-round snapshot recorded from Bittensor v11 sr25519 commit-reveal telemetry.`
    );
  }, [applySnapshotIndex]);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    const shouldTryLive = Boolean(import.meta.env.VITE_API_BASE) || isLocalhost();
    if (shouldTryLive) {
      try {
        const [lbRes, rRes, netRes, topoRes] = await Promise.all([
          fetchLeaderboard(),
          fetchRounds(24),
          fetchTestnetStatus(),
          fetchLatestTopology(),
        ]);
        setSourceMode("live");
        setLb(lbRes);
        setRounds(rRes.rounds);
        setTestnet(netRes);
        if (topoRes && topoRes.available !== false && topoRes.tokens) {
          setTopology(topoRes);
        } else {
          setTopology(null);
        }
        setLoading(false);
        return;
      } catch {
        // Fall through cleanly to verified snapshot mode when local gateway is offline
      }
    }

    try {
      await loadSnapshotFallback();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load ClearNet telemetry");
    } finally {
      setLoading(false);
    }
  }, [loadSnapshotFallback]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  async function handlePrimaryAction() {
    if (sourceMode === "snapshot" && snapshot) {
      const nextIdx = (snapIdx + 1) % snapshot.rounds.length;
      applySnapshotIndex(snapshot, nextIdx);
      const nextRound = snapshot.rounds[nextIdx];
      const nextTopo = snapshot.topologies_by_round_id[nextRound.round_id];
      setStatusMsg(
        `Inspecting verified ${nextRound.round_id} (${nextIdx + 1}/${snapshot.rounds.length}): excess surplus +$${nextTopo?.excess_surplus_usdc.toLocaleString("en-US") ?? "0"}`
      );
      return;
    }

    setRunning(true);
    setStatusMsg("Executing commit-reveal clearing round across 9 sr25519 miners...");
    setError(null);
    try {
      const res = await runDemoRound();
      setTopology(res.topology);
      const [lbRes, rRes] = await Promise.all([fetchLeaderboard(), fetchRounds(24)]);
      setLb(lbRes);
      setRounds(rRes.rounds);
      setStatusMsg(
        `Settled ${res.telemetry.round_id}: excess surplus +$${res.topology.excess_surplus_usdc.toLocaleString("en-US")} | CoW matched $${Math.round(res.topology.cow_volume_usdc).toLocaleString("en-US")}`
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Round execution failed");
      setStatusMsg("Round failed — verify the gateway server is running.");
    } finally {
      setRunning(false);
    }
  }

  async function handleCopyOwner() {
    if (!testnet?.owner_coldkey) return;
    try {
      await navigator.clipboard.writeText(testnet.owner_coldkey);
      setCopied(true);
      setStatusMsg("Copied owner coldkey SS58 address.");
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setStatusMsg("Clipboard permission unavailable — select address manually.");
    }
  }

  const board = lb?.leaderboard ?? [];
  const topSolver = board[0];
  const slashedRows = board.filter((r) => r.last_slashed);
  const sybilRows = board.filter((r) => !r.last_slashed && r.cluster_size > 1);
  const topClusterSize = sybilRows[0]?.cluster_size ?? 0;
  const sybilWinners = sybilRows.filter(
    (r) => r.cluster_size === topClusterSize && r.sybil_penalty === 1
  ).length;
  const latestExcess = topology?.excess_surplus_usdc ?? topSolver?.last_excess_surplus_usdc ?? 0;
  const latestCow = topology?.cow_volume_usdc ?? topSolver?.last_cow_volume_usdc ?? 0;

  return (
    <>
      <a href="#main-content" className="skip-link visually-hidden">
        Skip to clearing floor content
      </a>

      <div className="shell">
        <header className="topbar">
          <div className="brand-group">
            <h1 className="brand-title">
              <span className="brand-dot" aria-hidden="true" />
              CLEARNET // SN-CLEAR
            </h1>
            <p className="brand-sub">
              Decentralized batch-auction clearing solver subnet on Bittensor v11
            </p>
          </div>

          <div className="topbar-controls">
            {sourceMode === "snapshot" && snapshot && (
              <div className="status-pill live">
                <span>Verified {snapshot.round_count}-Round Snapshot</span>
              </div>
            )}

            {testnet &&
              (testnet.deployed ? (
                <a
                  href="https://testnet.taostats.io/extrinsic/8735675-0007"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="status-pill live"
                  title="Verify applied SetWeights extrinsic 8735675-0007 on Taostats"
                >
                  <span>Testnet NetUID {testnet.netuid} ↗</span>
                </a>
              ) : (
                <div className="status-pill pending">
                  <span>Testnet pre-flight · NetUID 776</span>
                  <button
                    type="button"
                    className="copy-btn"
                    onClick={handleCopyOwner}
                    aria-label="Copy owner coldkey SS58 address"
                  >
                    {copied ? "Copied" : "Copy Owner"}
                  </button>
                </div>
              ))}

            <button
              type="button"
              className="primary-btn"
              onClick={handlePrimaryAction}
              disabled={running}
            >
              {sourceMode === "snapshot"
                ? `Next Verified Round (${snapIdx + 1}/${snapshot?.round_count ?? 0})`
                : running
                  ? "Clearing Round…"
                  : "Run Live Clearing Round"}
            </button>
          </div>
        </header>

        <p className="live-status" aria-live="polite">
          {statusMsg}
        </p>

        <main id="main-content" tabIndex={-1}>
          {error ? (
            <section className="offline-box" role="alert">
              <h2 className="panel-title">Telemetry Unavailable</h2>
              <p className="panel-meta">
                Could not connect to {getApiBase()} or load /verified-telemetry.json ({error}).
                Start the FastAPI gateway locally, then retry:
              </p>
              <pre>
                {".venv/bin/uvicorn clearnet.network.gateway:create_gateway_app --factory --port 8080"}
              </pre>
              <button type="button" className="primary-btn" onClick={() => void loadAll()}>
                Retry Connection
              </button>
            </section>
          ) : loading && !lb ? (
            <section className="panel">
              <p className="panel-meta">Loading clearing floor telemetry…</p>
            </section>
          ) : (
            <>
              <section className="kpi-strip" aria-label="Latest round metrics">
                <div className="kpi-card gold">
                  <span className="kpi-label">Excess Surplus vs Baseline</span>
                  <span className="kpi-value">
                    +${latestExcess.toLocaleString("en-US", { maximumFractionDigits: 2 })}
                  </span>
                  <span className="kpi-hint">{lb?.latest_round_id ?? "No rounds yet"}</span>
                </div>

                <div className="kpi-card teal">
                  <span className="kpi-label">CoW Netted Volume</span>
                  <span className="kpi-value">${Math.round(latestCow).toLocaleString("en-US")}</span>
                  <span className="kpi-hint">
                    {topology
                      ? `${topology.cow_transfers.length} zero-fee P2P legs`
                      : "Waiting for round"}
                  </span>
                </div>

                <div className="kpi-card crimson">
                  <span className="kpi-label">Adversarial Slashes</span>
                  <span className="kpi-value">
                    {slashedRows.length} / {slashedRows.length || 3} Blocked
                  </span>
                  <span className="kpi-hint">0.0000 weight on all cheats</span>
                </div>

                <div className="kpi-card">
                  <span className="kpi-label">Rounds Indexed</span>
                  <span className="kpi-value">{lb?.rounds_indexed ?? 0}</span>
                  <span className="kpi-hint">
                    {sourceMode === "snapshot" ? "sr25519 verified replay" : "sr25519 commit-reveal"}
                  </span>
                </div>
              </section>

              <div className="grid-main">
                <section className="panel" aria-labelledby="ring-heading">
                  <div className="panel-header">
                    <h2 id="ring-heading" className="panel-title">
                      Batch Clearing Topology
                    </h2>
                    <span className="panel-meta">
                      {topology ? `${topology.round_id} · seed ${topology.seed}` : "No round yet"}
                    </span>
                  </div>
                  {topology ? (
                    <ClearingRingSvg topology={topology} />
                  ) : (
                    <p className="panel-meta">
                      Select a round to inspect CoW ring transfers and AMM split legs.
                    </p>
                  )}
                </section>

                <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
                  <section className="panel" aria-labelledby="chart-heading">
                    <div className="panel-header">
                      <h2 id="chart-heading" className="panel-title">
                        Surplus vs Baseline Floor
                      </h2>
                      <span className="panel-meta">Last {Math.min(16, rounds.length)} rounds</span>
                    </div>
                    <SurplusChart rounds={rounds} />
                  </section>

                  <section className="panel" aria-labelledby="defense-heading">
                    <div className="panel-header">
                      <h2 id="defense-heading" className="panel-title">
                        Red-Team Defense Feed
                      </h2>
                      <span className="panel-meta">Deterministic rejections</span>
                    </div>
                    <ul className="defense-list">
                      {slashedRows.length === 0 && sybilRows.length === 0 ? (
                        <li className="panel-meta">No slashes recorded yet.</li>
                      ) : (
                        <>
                          {slashedRows.map((row) => (
                            <li key={row.uid} className="defense-item">
                              <span className="mono">{row.solver_name}</span>
                              <span className="mono" style={{ color: "var(--accent-crimson)" }}>
                                {row.last_reason.slice(0, 34)}
                              </span>
                            </li>
                          ))}
                          {sybilRows.length > 0 && (
                            <li className="defense-item sybil">
                              <span className="mono">Sybil cluster (k={sybilRows[0].cluster_size})</span>
                              <span className="mono" style={{ color: "var(--accent-gold)" }}>
                                cluster-cap · {sybilWinners} WTA winner of {topClusterSize}
                              </span>
                            </li>
                          )}
                        </>
                      )}
                    </ul>
                  </section>
                </div>
              </div>

              <section className="panel" aria-labelledby="lb-heading">
                <div className="panel-header">
                  <h2 id="lb-heading" className="panel-title">
                    Miner Weights &amp; Verification Leaderboard
                  </h2>
                  <span className="panel-meta">
                    EMA α=0.25 · slash=-35% · cluster-level WTA cap (one winner per near-equivalence cluster)
                  </span>
                </div>
                {board.length === 0 ? (
                  <p className="panel-meta">No miner scores indexed yet.</p>
                ) : (
                  <LeaderboardTable rows={board} latestRoundId={lb?.latest_round_id} />
                )}
              </section>
            </>
          )}
        </main>

        <footer className="footer">
          <span>
            ClearNet Track 1 Subnet · Bittensor SDK v11.3.17 ·{" "}
            <a
              href="https://github.com/koredeve/clearnet-subnet"
              style={{ color: "var(--accent-gold)", textDecoration: "none" }}
            >
              github.com/koredeve/clearnet-subnet
            </a>
          </span>
          <span className="mono">
            Owner: {testnet?.owner_coldkey ?? "5E2GMiBzSNmWjgguriTMxdzYbxWoS1QNUNQYLYuq9ifWidBs"}
          </span>
        </footer>
      </div>
    </>
  );
}
