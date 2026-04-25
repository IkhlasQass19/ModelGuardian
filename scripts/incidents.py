"""Rehearse controlled releases against disposable local instances: python -m scripts.incidents."""

import argparse
import json
import os
import secrets
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from guardian import monitoring, workload
from guardian.api import create_app
from guardian.service import Service, Settings


SCENARIOS = ("covariate_shift", "reversed_labels", "candidate_errors", "candidate_latency")
SLOW_SECONDS = 0.30
WINDOW_SIZE = 240


def detector_benchmark():
    reference, _ = workload.prepare(42)
    model = workload.train(reference, 42)
    counts = {"true_positive": 0, "false_negative": 0, "false_positive": 0, "true_negative": 0}
    for seed in range(150, 162):
        for shifted in (False, True):
            rows = workload.generate_rows(WINDOW_SIZE, seed, shift=1.2 if shifted else 0)
            reasons = monitoring.assess(reference, rows, model)["reasons"]
            detected = any(r.startswith("data_drift:") or r == "prediction_drift" for r in reasons)
            if shifted:
                counts["true_positive" if detected else "false_negative"] += 1
            else:
                counts["false_positive" if detected else "true_negative"] += 1
    return counts | {
        "sensitivity": counts["true_positive"] / (counts["true_positive"] + counts["false_negative"]),
        "false_alert_rate": counts["false_positive"] / (counts["false_positive"] + counts["true_negative"]),
        "window_rows": WINDOW_SIZE,
        "seeds": list(range(150, 162)),
    }


def _data(response, expected=200):
    if response.status_code != expected:
        raise RuntimeError(
            f"{response.request.url.path}: expected {expected}, got {response.status_code}: {response.text}"
        )
    return response.json()


def _expect(condition, message):
    if not condition:
        raise RuntimeError(message)


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _inject_fixture(client, automation, scenario):
    reversed_labels = scenario == "reversed_labels"
    rows = workload.generate_rows(WINDOW_SIZE, 101, shift=0 if reversed_labels else 1.2)
    for row in rows:
        features = {key: row[key] for key in workload.FEATURES}
        scored = _data(client.post("/v1/predict", json={"features": features}))
        _data(
            client.put(
                f"/v1/predictions/{scored['request_id']}/label",
                headers=automation,
                json={"label": row["label"] ^ int(reversed_labels)},
            )
        )


def _decision(client, case_id, action, operator, expected=200):
    return _data(
        client.post(
            f"/v1/cases/{case_id}/{action}",
            headers=operator,
            json={"reason": f"Isolated rehearsal: {action} fixture candidate"},
        ),
        expected,
    )


def _exercise_canary(client, service, case, scenario, operator):
    case_id = case["id"]
    _decision(client, case_id, "approve", operator)
    _decision(client, case_id, "promote", operator, expected=409)
    target = service.store.model(case["candidate_version"])["model"]["train_sha256"]
    original = workload.predict
    fault_start = None

    def score(model, features):
        nonlocal fault_start
        if model["train_sha256"] == target and scenario.startswith("candidate_"):
            if fault_start is None:
                fault_start = time.perf_counter()
            if scenario == "candidate_errors":
                raise RuntimeError("Rehearsal inference failure")
            time.sleep(SLOW_SECONDS)
        return original(model, features)

    requests = 0
    with patch.object(workload, "predict", score):
        for row in workload.generate_rows(400, 202):
            requests += 1
            features = {key: row[key] for key in workload.FEATURES}
            response = client.post("/v1/predict", json={"features": features})
            if response.status_code != 200:
                _expect(scenario == "candidate_errors", "Unexpected inference failure")
                _data(response, 503)
            latest = service.store.case(case_id)
            if latest["status"] == "rolled_back" or latest["health"]["eligible"]:
                break
        else:
            raise RuntimeError("Canary did not receive sufficient evidence")
    if scenario == "covariate_shift":
        latest = _decision(client, case_id, "promote", operator)
        _expect(latest["status"] == "promoted", "Approved, healthy release was not promoted")
        expected = case["candidate_version"]
    else:
        _expect(latest["status"] == "rolled_back", "Degraded canary did not roll back")
        _decision(client, case_id, "promote", operator, expected=409)
        expected = case["base_version"]
    routed = _data(client.post("/v1/predict", json={"features": {"signal": 0, "load": 0}}))
    _expect(routed["version"] == expected and routed["canary_case"] is None, "Unexpected serving route")
    elapsed = None if fault_start is None else round(time.perf_counter() - fault_start, 4)
    result = {
        "terminal": latest["status"],
        "expected_route_verified": True,
        "base_version": case["base_version"],
        "candidate_version": case["candidate_version"],
        "verified_serving_version": routed["version"],
        "reason": latest["reason"],
        "http_requests_during_canary": requests,
        "canary_samples": latest["health"]["samples"],
        "canary_error_rate": latest["health"]["error_rate"],
        "canary_p95_ms": round(latest["health"]["p95_ms"], 3),
        "fault_to_restoration_s": elapsed,
    }
    return result


def rehearse(scenario):
    if scenario not in SCENARIOS:
        raise ValueError("unknown scenario")
    with TemporaryDirectory(prefix="guardian-rehearsal-") as tmp:
        # Explicit isolated process configuration. No live endpoints, datasets, tokens or exporters.
        local_env = {
            "DATABASE_URL": str(Path(tmp) / "drill.sqlite"),
            "BOOTSTRAP_MODEL": "1",
            "OPERATOR_TOKEN": secrets.token_hex(20),
            "AUTOMATION_TOKEN": secrets.token_hex(20),
            "OPERATOR_ID": "rehearsal-operator",
            "RECOVERY_POLICY_JSON": json.dumps(
                {"canary_percent": 35, "min_canary_samples": 6, "min_canary_seconds": 0}
            ),
        }
        with patch.dict(os.environ, local_env, clear=True):
            svc = Service(Settings())
            automation = _headers(local_env["AUTOMATION_TOKEN"])
            operator = _headers(local_env["OPERATOR_TOKEN"])
            with TestClient(create_app(svc)) as client:
                started = time.perf_counter()
                _inject_fixture(client, automation, scenario)
                monitored = _data(client.post("/v1/automation/monitor", headers=automation))
                detected = time.perf_counter()
                _expect(
                    monitored["case"] and monitored["case"]["status"] == "queued",
                    "Alert should only queue work",
                )
                base = monitored["case"]["base_version"]
                case = _data(client.post("/v1/automation/train", headers=automation))["case"]
                _expect(svc.store.routing_state()["champion"] == base, "Training changed production traffic")
                result = {
                    "scenario": scenario,
                    "window_rows": WINDOW_SIZE,
                    "alerts": monitored["report"]["reasons"],
                    "observed_accuracy": monitored["report"]["metrics"]["accuracy"],
                    "offline_decision": case["status"],
                    "incident_holdout_n": case["evaluation"]["slices"]["incident"]["n_samples"],
                    "ingestion_to_detection_s": round(detected - started, 4),
                }
                if scenario == "reversed_labels":
                    _expect(case["status"] == "rejected", "Low-quality challenger passed offline gates")
                    _decision(client, case["id"], "approve", operator, expected=409)
                    routed = _data(client.post("/v1/predict", json={"features": {"signal": 0, "load": 0}}))
                    _expect(routed["version"] == base, "Rejected model received traffic")
                    result.update(terminal="rejected", reason=case["reason"], expected_route_verified=True)
                else:
                    _expect(
                        case["status"] == "awaiting_approval",
                        f"Eligible fixture unexpectedly {case['status']}",
                    )
                    _decision(client, case["id"], "approve", automation, expected=401)
                    result.update(_exercise_canary(client, svc, case, scenario, operator))
                result["detection_to_terminal_s"] = round(time.perf_counter() - detected, 4)
                if scenario == "covariate_shift":
                    _decision(client, case["id"], "rollback", operator)
                    restored = _data(client.post("/v1/predict", json={"features": {}}))
                    _expect(
                        restored["version"] == base, "Manual rollback failed to restore the original version"
                    )
                    result["post_promotion_operator_rollback_verified"] = True
                result["audit"] = [
                    {"action": row["action"], "actor": row["actor"]}
                    for row in reversed(svc.store.snapshot()["audit"])
                ]
                return result


def run():
    cases = [rehearse(s) for s in SCENARIOS]
    attempts = sum(row["offline_decision"] == "awaiting_approval" for row in cases)
    promotions = sum(row["terminal"] == "promoted" for row in cases)
    return {
        "environment": "local FastAPI TestClient and isolated on-disk SQLite",
        "python": ".".join(str(n) for n in sys.version_info[:3]),
        "detector": detector_benchmark(),
        "scenarios": cases,
        "canary_attempts": attempts,
        "promotions": promotions,
        "deployment_success_fraction": promotions / attempts,
        "unhealthy_canaries_rolled_back": sum(row["terminal"] == "rolled_back" for row in cases),
        "post_promotion_operator_rollbacks": sum(
            row.get("post_promotion_operator_rollback_verified", False) for row in cases
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="also write the measured JSON to this file")
    args = parser.parse_args()
    report = json.dumps(run(), indent=2, allow_nan=False)
    if args.output:
        args.output.write_text(report + "\n", encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
