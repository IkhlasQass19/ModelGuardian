"""Application orchestration; only the HTTP operator boundary exposes promotion."""

import json
import logging
import math
import os
import time
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from guardian import monitoring, telemetry, tracking, workload
from guardian.control import Conflict, Policy, Store

LOG = logging.getLogger(__name__)


class Settings:
    def __init__(self):
        self.dsn = os.getenv("DATABASE_URL", "sqlite:///.guardian/control.sqlite")
        self.tracking_uri = os.getenv("MLFLOW_TRACKING_URI") or None
        self.train_path = os.getenv("DRIFTSENSE_TRAIN_CSV") or None
        self.test_path = os.getenv("DRIFTSENSE_TEST_CSV") or None
        self.bootstrap = os.getenv("BOOTSTRAP_MODEL", "0") == "1"
        self.policy = Policy(**json.loads(os.getenv("RECOVERY_POLICY_JSON") or "{}"))
        self.thresholds = monitoring.DEFAULTS | json.loads(os.getenv("MONITOR_THRESHOLDS_JSON") or "{}")
        monitoring.assess([], [], {}, self.thresholds)
        self.window = int(os.getenv("MONITOR_WINDOW", "400"))
        self.lookback_hours = int(os.getenv("MONITOR_LOOKBACK_HOURS", "24"))
        if not 1 <= self.window <= 5000 or not 1 <= self.lookback_hours <= 720:
            raise ValueError("invalid monitoring window or lookback")
        self.operator = os.getenv("OPERATOR_TOKEN", "")
        self.automation = os.getenv("AUTOMATION_TOKEN", "")
        if self.operator and self.operator == self.automation:
            raise ValueError("operator and automation credentials must differ")
        self.actor = os.getenv("OPERATOR_ID", "local-operator")
        self.seed = int(os.getenv("TRAINING_SEED", "42"))


def _gates(comparison):
    return {
        "n_samples": comparison["challenger"]["n"],
        "champion_accuracy": comparison["champion"]["accuracy"],
        "challenger_accuracy": comparison["challenger"]["accuracy"],
        "challenger_recall": comparison["challenger"]["recall"],
        "comparison": comparison,
    }


def _monitor_rows(observations):
    return [
        {**obs["features"], "prediction": obs["probability"], "label": obs["label"]}
        for obs in observations
        if not obs["error"]
    ]


def _split_observations(observations, source_rows):
    """Partition distinct feature tuples, keeping replays on the same side across incidents."""
    keys = workload.FEATURES
    seen = {tuple(row[k] for k in keys) for row in source_rows}
    training, evaluation = [], []
    for obs in observations:
        if obs["error"] or obs["label"] is None:
            continue
        identity = tuple(obs["features"].get(k) for k in keys)
        if identity in seen:
            continue
        seen.add(identity)
        bucket = int(workload.digest(identity)[:8], 16) % 100
        target = evaluation if bucket < 35 else training
        target.append(dict(zip(keys, identity)) | {"label": obs["label"]})
    return training, evaluation


@contextmanager
def _training_step(name, timings):
    started = time.perf_counter()
    with telemetry.TRACER.start_as_current_span("training." + name):
        try:
            yield
        finally:
            timings[name] = time.perf_counter() - started


class Service:
    def __init__(self, settings=None, store=None):
        self.settings = settings or Settings()
        self.store = store or Store(self.settings.dsn, self.settings.policy)

    def _source(self):
        cfg = self.settings
        return workload.prepare(cfg.seed, cfg.train_path, cfg.test_path)

    def _artifact(self, model, train_rows, test, reference, source_hash, metrics, *, recovery=None):
        lineage = {}
        if self.settings.tracking_uri:
            lineage = tracking.register(
                model, train_rows, test, metrics, tracking_uri=self.settings.tracking_uri, recovery=recovery
            )
        return {
            "model": model,
            "reference": reference[-self.settings.window :],
            "source_sha256": source_hash,
            "metrics": metrics,
            "tracking": lineage,
            "workload": "DriftSense CSV adapter"
            if self.settings.train_path
            else "DriftSense reference (synthetic)",
        }

    def bootstrap(self):
        route = self.store.routing_state()
        if route["champion"]:
            return route
        rows, test = self._source()
        model = workload.train(rows, self.settings.seed)
        scores = workload.evaluate(model, test)
        policy = self.store.policy
        if (
            scores["n"] < policy.min_eval_samples
            or scores["accuracy"] < policy.min_accuracy
            or scores["recall"] < policy.min_recall
        ):
            raise ValueError("initial model failed installation quality gates")
        payload = self._artifact(model, rows, test, rows, workload.digest([rows, test]), scores)
        version = "ds-" + workload.digest(model)[:12]
        try:
            self.store.bootstrap(version, payload)
        except Conflict:
            if self.store.routing_state()["champion"] != version:
                raise
        return self.store.routing_state()

    def window(self, version):
        since = datetime.now(timezone.utc) - timedelta(hours=self.settings.lookback_hours)
        return self.store.observations(self.settings.window, version=version, since=since.isoformat())

    @telemetry.TRACER.start_as_current_span("recovery.monitor")
    def monitor(self):
        route = self.store.routing_state()
        version = route["champion"]
        if not version:
            raise Conflict("install an initial model first")
        payload = self.store.model(version)
        obs = self.window(version)
        report = monitoring.assess(
            payload["reference"], _monitor_rows(obs), payload["model"], self.settings.thresholds
        )
        if not report["alert"]:
            return {"report": report, "case": None}
        evidence = [[r["request_id"], r["label"]] for r in obs]
        report.update(
            {
                "window_start": obs[0]["created_at"],
                "window_end": obs[-1]["created_at"],
                "window_size": len(obs),
                "window_sha256": workload.digest(evidence),
            }
        )
        key = f"{route['generation']}-{report['window_sha256'][:20]}"
        case = self.store.open_case(
            key,
            report,
            expected_generation=route["generation"],
            observation_labels={r["request_id"]: r["label"] for r in obs},
        )
        return {"report": report, "case": case}

    def _incident_window(self, case):
        return self.store.incident_observations(case["id"])

    def evidence(self, case_id):
        case = self.store.case(case_id)
        payload = self.store.model(case["base_version"])
        return monitoring.evidently_report(
            payload["reference"], _monitor_rows(self._incident_window(case)), payload["model"]
        )

    @telemetry.TRACER.start_as_current_span("recovery.train")
    def train_one(self):
        for case_id in self.store.pending():
            token = self.store.claim(case_id)
            if token:
                break
        else:
            return {"case": None}
        try:
            case = self.store.case(case_id)
            base = self.store.model(case["base_version"])
            timings = {}
            with _training_step("validate_and_partition", timings):
                source, holdout = self._source()
                source_hash = workload.digest([source, holdout])
                if source_hash != base["source_sha256"]:
                    raise ValueError("configured base dataset changed since the champion was trained")
                incoming = self._incident_window(case)
                extra, incident_test = _split_observations(incoming, source + holdout)
                train_rows = source + extra
                workload.check_holdout(train_rows, holdout)
            with _training_step("preprocess_and_fit", timings):
                model = workload.train(train_rows, self.settings.seed)
            with _training_step("evaluate", timings):
                baseline = workload.compare(base["model"], model, holdout)
                both_classes = {r["label"] for r in incident_test} == {0, 1}
                if both_classes:
                    workload.check_holdout(train_rows, incident_test)
                    incident = _gates(workload.compare(base["model"], model, incident_test))
                else:
                    incident = {
                        "n_samples": 0,
                        "observed": len(incident_test),
                        "reason": "requires both classes",
                    }
            evaluation = _gates(baseline)
            evaluation.update(
                {
                    "slices": {"incident": incident},
                    "incident_training_rows": len(extra),
                    "incident_holdout_sha256": workload.digest(incident_test),
                    "source_sha256": source_hash,
                }
            )
            reference = extra if len(extra) >= self.settings.thresholds["min_samples"] else source
            context = {
                "case_id": case_id,
                "base_version": case["base_version"],
                "policy": case["policy"],
                "evaluation": evaluation,
            }
            with _training_step("package_and_register", timings):
                payload = self._artifact(
                    model,
                    train_rows,
                    holdout,
                    reference,
                    source_hash,
                    baseline["challenger"],
                    recovery=context,
                )
            evaluation["stage_seconds"] = timings
            evaluation["tracking"] = payload["tracking"]
            version = "ds-" + workload.digest(model)[:12] + "-" + case_id[:8]
            case = self.store.complete(case_id, token, version, payload, evaluation)
        except Exception as exc:
            LOG.exception("training failed for case %s", case_id)
            # Driver messages can contain service URLs. Keep the public audit free of credentials.
            case = self.store.fail(case_id, token, f"Training failed ({type(exc).__name__}). See API logs.")
        return {"case": case}

    def status(self):
        state = self.store.snapshot()
        version = state["champion"]
        obs = self.window(version) if version else []
        latencies = sorted(r["latency_ms"] for r in obs)
        labeled = [r for r in obs if r["label"] is not None and not r["error"]]
        n = len(obs)
        health = {
            "ready": bool(version),
            "sample_count": n,
            "labeled_count": len(labeled),
            "error_rate": sum(r["error"] for r in obs) / n if n else None,
            "p95_ms": latencies[math.ceil(0.95 * n) - 1] if n else None,
            "accuracy": sum(r["label"] == r["prediction"] for r in labeled) / len(labeled)
            if labeled
            else None,
        }
        if version:
            active = self.store.model(version)
            state["workload"] = active["workload"]
            state["tracking"] = active["tracking"]
            health["drift"] = monitoring.assess(
                active["reference"], _monitor_rows(obs), active["model"], self.settings.thresholds
            )
        return state | {
            "health": health,
            "policy": asdict(self.store.policy),
            "monitoring": self.settings.thresholds,
            "rag": {"evaluations_url": "/v1/rag/evaluations"},
        }
