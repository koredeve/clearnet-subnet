export interface LeaderboardRow {
  uid: number;
  solver_name: string;
  hotkey: string;
  weight: number;
  ema_score: number;
  last_valid: boolean;
  last_slashed: boolean;
  cluster_size: number;
  sybil_penalty: number;
  last_excess_surplus_usdc: number;
  last_cow_volume_usdc: number;
  last_latency_ms: number;
  last_reason: string;
}

export interface LeaderboardResponse {
  rounds_indexed: number;
  latest_round_id?: string;
  baseline_surplus_usdc?: number;
  leaderboard: LeaderboardRow[];
}

export interface RoundDetail {
  uid: number;
  solver_name?: string;
  hotkey: string;
  valid: boolean;
  slashed: boolean;
  reason: string;
  net_surplus_usdc: number;
  excess_surplus_usdc: number;
  cow_volume_usdc: number;
  cluster_size: number;
  sybil_penalty?: number;
  commit_latency_ms: number;
  ema_score: number;
}

export interface RoundRecord {
  timestamp_utc: string;
  round_id: string;
  seed: number;
  num_intents: number;
  baseline_surplus_usdc: number;
  scoring: {
    round_id: string;
    baseline_surplus_usdc: number;
    details: RoundDetail[];
    weights: Record<string, number>;
  };
}

export interface RoundsResponse {
  count: number;
  rounds: RoundRecord[];
}

export interface CowTransferView {
  from_intent_id: string;
  to_intent_id: string;
  from_token: string;
  to_token: string;
  token: string;
  amount: string;
  amount_usdc: number;
}

export interface AmmLegView {
  pool_id: string;
  pool_type: "v2" | "v3" | "curve";
  token_in: string;
  token_out: string;
  amount_in: string;
  expected_amount_out: string;
  amount_usdc: number;
}

export interface IntentView {
  intent_id: string;
  user_id: string;
  token_in: string;
  token_out: string;
  amount_in: string;
  amount_usdc: number;
}

export interface TopologyResponse {
  available?: boolean;
  round_id: string;
  seed: number;
  tokens: Record<string, { symbol: string; decimals: number; price_usdc: number }>;
  intents: IntentView[];
  cow_transfers: CowTransferView[];
  amm_legs: AmmLegView[];
  baseline_surplus_usdc: number;
  cow_surplus_usdc: number;
  excess_surplus_usdc: number;
  cow_volume_usdc: number;
  amm_volume_usdc: number;
  filled_intents: number;
  total_intents: number;
}

export interface TestnetStatusResponse {
  deployed: boolean;
  network: string;
  netuid: number | null;
  owner_coldkey: string;
  registration_cost_tao: number;
}

export interface DemoRoundResponse {
  telemetry: RoundRecord;
  topology: TopologyResponse;
}
