import type {
  DemoRoundResponse,
  LeaderboardResponse,
  RoundRecord,
  RoundsResponse,
  TestnetStatusResponse,
  TopologyResponse,
} from "./types";

const API_BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? "http://127.0.0.1:8080";

export interface VerifiedTelemetryBundle {
  generated_from: string;
  round_count: number;
  testnet_status: TestnetStatusResponse;
  rounds: RoundRecord[];
  topologies_by_round_id: Record<string, TopologyResponse>;
}

export function getApiBase(): string {
  return API_BASE;
}

export function isLocalhost(): boolean {
  if (typeof window === "undefined") return false;
  const host = window.location.hostname;
  return host === "localhost" || host === "127.0.0.1";
}

async function fetchJson<T>(url: string, init?: RequestInit, timeoutMs = 2500): Promise<T> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(url, {
      ...init,
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers ?? {}),
      },
    });
    if (!res.ok) {
      throw new Error(`HTTP ${res.status} on ${url}`);
    }
    return (await res.json()) as T;
  } finally {
    window.clearTimeout(timer);
  }
}

export function fetchLeaderboard(): Promise<LeaderboardResponse> {
  return fetchJson<LeaderboardResponse>(`${API_BASE}/v1/leaderboard`);
}

export function fetchRounds(limit = 25): Promise<RoundsResponse> {
  return fetchJson<RoundsResponse>(`${API_BASE}/v1/rounds?limit=${limit}`);
}

export function fetchLatestTopology(): Promise<TopologyResponse> {
  return fetchJson<TopologyResponse>(`${API_BASE}/v1/latest-topology`);
}

export function fetchTestnetStatus(): Promise<TestnetStatusResponse> {
  return fetchJson<TestnetStatusResponse>(`${API_BASE}/v1/testnet-status`);
}

export function runDemoRound(): Promise<DemoRoundResponse> {
  return fetchJson<DemoRoundResponse>(`${API_BASE}/v1/demo-round`, { method: "POST" }, 15000);
}

export function fetchVerifiedSnapshot(): Promise<VerifiedTelemetryBundle> {
  return fetchJson<VerifiedTelemetryBundle>("/verified-telemetry.json", undefined, 5000);
}

export function buildLeaderboardFromRound(
  rounds: RoundRecord[],
  roundIndex: number
): LeaderboardResponse {
  if (rounds.length === 0) {
    return { rounds_indexed: 0, leaderboard: [] };
  }
  const safeIdx = Math.max(0, Math.min(rounds.length - 1, roundIndex));
  const row = rounds[safeIdx];
  const weights = row.scoring.weights ?? {};
  const details = row.scoring.details ?? [];
  const board = [...details]
    .map((d) => ({
      uid: d.uid,
      solver_name: d.solver_name ?? `uid_${d.uid}`,
      hotkey: d.hotkey,
      weight: weights[String(d.uid)] ?? 0,
      ema_score: d.ema_score ?? 0,
      last_valid: d.valid,
      last_slashed: d.slashed,
      cluster_size: d.cluster_size ?? 1,
      sybil_penalty: d.cluster_size > 1 ? 1 / Math.pow(d.cluster_size, 1.5) : 1.0,
      last_excess_surplus_usdc: d.excess_surplus_usdc ?? 0,
      last_cow_volume_usdc: d.cow_volume_usdc ?? 0,
      last_latency_ms: d.commit_latency_ms ?? 0,
      last_reason: d.reason ?? "",
    }))
    .sort((a, b) => b.weight - a.weight);

  return {
    rounds_indexed: safeIdx + 1,
    latest_round_id: row.round_id,
    baseline_surplus_usdc: row.baseline_surplus_usdc,
    leaderboard: board,
  };
}
