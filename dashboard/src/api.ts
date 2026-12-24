import type {
  DemoRoundResponse,
  LeaderboardResponse,
  RoundsResponse,
  TestnetStatusResponse,
  TopologyResponse,
} from "./types";

const API_BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? "http://127.0.0.1:8080";

export function getApiBase(): string {
  return API_BASE;
}

async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    throw new Error(`HTTP ${res.status} on ${path}`);
  }
  return (await res.json()) as T;
}

export function fetchLeaderboard(): Promise<LeaderboardResponse> {
  return fetchJson<LeaderboardResponse>("/v1/leaderboard");
}

export function fetchRounds(limit = 25): Promise<RoundsResponse> {
  return fetchJson<RoundsResponse>(`/v1/rounds?limit=${limit}`);
}

export function fetchLatestTopology(): Promise<TopologyResponse> {
  return fetchJson<TopologyResponse>("/v1/latest-topology");
}

export function fetchTestnetStatus(): Promise<TestnetStatusResponse> {
  return fetchJson<TestnetStatusResponse>("/v1/testnet-status");
}

export function runDemoRound(): Promise<DemoRoundResponse> {
  return fetchJson<DemoRoundResponse>("/v1/demo-round", { method: "POST" });
}
