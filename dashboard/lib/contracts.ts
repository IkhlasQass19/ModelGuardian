export type Decision = "approve" | "reject" | "promote" | "rollback";

export interface Scores {
  champion_accuracy?: number; challenger_accuracy?: number; challenger_recall?: number;
  n_samples?: number; observed?: number; reason?: string;
}

export interface RecoveryCase {
  id: string;
  key: string;
  created_at: string;
  updated_at: string;
  status: string;
  base_version: string;
  candidate_version: string | null;
  approved_by: string | null;
  reason: string | null;
  report: { alert?: boolean; reasons?: string[]; metrics?: Record<string, unknown> };
  policy?: Record<string, number>;
  evaluation: (Scores & { slices?: { incident?: Scores } }) | null;
  health?: {
    samples: number; p95_ms: number | null; error_rate: number | null;
    elapsed_seconds: number; eligible: boolean;
  } | null;
}

export interface Drift {
  alert: boolean;
  reasons: string[];
  metrics: {
    n: number; reference_n: number; invalid_rows: number;
    ks: Record<string, number | null>;
    missing_rate: Record<string, number | null>;
  };
  thresholds: { min_samples: number; ks_threshold: number; max_missing_rate: number };
}

export interface Snapshot {
  champion: string | null;
  previous: string | null;
  workload?: string;
  tracking?: { run_id?: string; model_uri?: string; registry_version?: string };
  champion_case: string | null;
  canary: string | null;
  models: { version: string; created_at: string }[];
  cases: RecoveryCase[];
  audit: {
    id: number; action: string; actor: string; reason: string;
    case_id: string | null; created_at: string;
  }[];
  health: {
    drift?: Drift; ready: boolean; sample_count: number; labeled_count: number;
    error_rate: number | null; accuracy: number | null; p95_ms: number | null;
  };
  policy?: Record<string, number>;
  monitoring?: Record<string, unknown>;
}

export interface Evaluation {
  backend: string; model: string; prompt_version: string; recall_at_k: number; mrr: number;
  groundedness: number | null; task_success: number; cases: number; mean_latency_ms: number;
  input_tokens: number; output_tokens: number; token_source: string;
}
export interface RagReport { dataset: string; results: Evaluation[]; }

export function decisions(record: RecoveryCase, snapshot: Snapshot): Decision[] {
  if (record.status === "awaiting_approval" && record.base_version === snapshot.champion && !snapshot.canary) return ["approve", "reject"];
  if (record.status === "canary" && snapshot.canary === record.id) {
    return record.health?.eligible ? ["promote", "rollback"] : ["rollback"];
  }
  if (record.status === "promoted" && snapshot.champion_case === record.id && !snapshot.canary) return ["rollback"];
  return [];
}
