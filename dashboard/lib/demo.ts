import type { Drift, RagReport, Snapshot } from "@/lib/contracts";

// Fixed, fictional observations for the read-only demo environment.
const policy = {
  min_eval_samples: 50,
  min_accuracy: 0.75,
  min_recall: 0.7,
  max_accuracy_drop: 0.01,
  canary_percent: 10,
  min_canary_samples: 20,
  min_canary_seconds: 30,
  evidence_window_seconds: 900,
  max_canary_error_rate: 0.02,
  max_canary_p95_ms: 250,
  lease_seconds: 600,
};

const monitoring = {
  min_samples: 30,
  min_labels: 20,
  ks_threshold: 0.25,
  min_accuracy: 0.8,
  max_missing_rate: 0.1,
};

const drift: Drift = {
  alert: true,
  reasons: ["data_drift:load"],
  metrics: {
    n: 399,
    reference_n: 600,
    invalid_rows: 0,
    ks: { signal: 0.108, load: 0.312, prediction: 0.184 },
    missing_rate: { signal: 0, load: 4 / 399 },
  },
  thresholds: monitoring,
};

const previous = "driftsense-v1";
const champion = "driftsense-v2";
const challenger = "driftsense-v3";
const pending = "demo-case-002";
const promoted = "demo-case-001";

export const demoSnapshot: Snapshot = {
  champion,
  previous,
  champion_case: promoted,
  canary: null,
  workload: "DriftSense reference",
  tracking: {
    run_id: "demo-champion-002",
    model_uri: "models:/driftsense-demo/2",
    registry_version: "2",
  },
  health: {
    ready: true,
    sample_count: 400,
    labeled_count: 250,
    accuracy: 238 / 250,
    error_rate: 1 / 400,
    p95_ms: 24.8,
    drift,
  },
  policy,
  monitoring,
  models: [
    { version: challenger, created_at: "2026-12-01T10:16:00Z" },
    { version: champion, created_at: "2026-11-29T15:12:00Z" },
    { version: previous, created_at: "2026-11-26T09:01:00Z" },
  ],
  cases: [
    {
      id: pending,
      key: "demo-load-shift",
      status: "awaiting_approval",
      created_at: "2026-12-01T10:12:00Z",
      updated_at: "2026-12-01T10:16:00Z",
      base_version: champion,
      candidate_version: challenger,
      approved_by: null,
      reason: "Offline quality gates passed",
      report: drift,
      policy,
      evaluation: {
        n_samples: 200,
        champion_accuracy: 0.955,
        challenger_accuracy: 0.96,
        challenger_recall: 0.95,
        slices: {
          incident: {
            n_samples: 80,
            champion_accuracy: 69 / 80,
            challenger_accuracy: 75 / 80,
            challenger_recall: 0.925,
          },
        },
      },
    },
    {
      id: promoted,
      key: "demo-score-shift",
      status: "promoted",
      created_at: "2026-11-29T15:08:00Z",
      updated_at: "2026-11-29T15:47:00Z",
      base_version: previous,
      candidate_version: champion,
      approved_by: "demo-operator",
      reason: "Canary met its latency and error targets across 64 requests.",
      report: {
        alert: true,
        reasons: ["prediction_drift"],
        metrics: { n: 320, ks: { prediction: 0.28 } },
      },
      policy,
      evaluation: {
        n_samples: 200,
        champion_accuracy: 0.95,
        challenger_accuracy: 0.955,
        challenger_recall: 0.94,
        slices: {
          incident: {
            n_samples: 60,
            champion_accuracy: 50 / 60,
            challenger_accuracy: 56 / 60,
            challenger_recall: 28 / 30,
          },
        },
      },
    },
  ],
  audit: [
    {
      id: 9,
      action: "awaiting_approval",
      actor: "evaluator",
      case_id: pending,
      reason: "Both holdouts passed.",
      created_at: "2026-12-01T10:16:00Z",
    },
    {
      id: 8,
      action: "training",
      actor: "worker",
      case_id: pending,
      reason: "Training claimed",
      created_at: "2026-12-01T10:13:00Z",
    },
    {
      id: 7,
      action: "queued",
      actor: "monitor",
      case_id: pending,
      reason: "Load drift exceeded the KS threshold.",
      created_at: "2026-12-01T10:12:00Z",
    },
    {
      id: 6,
      action: "promoted",
      actor: "demo-operator",
      case_id: promoted,
      reason: "Canary met its latency and error targets across 64 requests.",
      created_at: "2026-11-29T15:47:00Z",
    },
    {
      id: 5,
      action: "canary",
      actor: "demo-operator",
      case_id: promoted,
      reason: "Approved for 10% of traffic.",
      created_at: "2026-11-29T15:25:00Z",
    },
  ],
};

const extractive = {
  backend: "extractive",
  model: "sentence-selector-v1",
  recall_at_k: 0.9,
  mrr: 0.85,
  cases: 11,
  input_tokens: 0,
  output_tokens: 0,
  token_source: "no_model_tokens",
};

export const demoReport: RagReport = {
  dataset: "demo-ops-qa",
  results: [
    {
      ...extractive,
      prompt_version: "v1",
      groundedness: 1,
      task_success: 8 / 11,
      mean_latency_ms: 1.6,
    },
    {
      ...extractive,
      prompt_version: "v2",
      groundedness: 1,
      task_success: 10 / 11,
      mean_latency_ms: 1.9,
    },
  ],
};
