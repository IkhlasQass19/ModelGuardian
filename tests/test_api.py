import math

import pytest
from fastapi.testclient import TestClient

from guardian.api import create_app
from guardian.service import Service, Settings, _split_observations
from guardian.workload import generate_rows


@pytest.fixture
def client(tmp_path, monkeypatch):
    # Never read integration endpoints or credentials from the host running this test.
    for key in (
        "MLFLOW_TRACKING_URI",
        "DRIFTSENSE_TRAIN_CSV",
        "DRIFTSENSE_TEST_CSV",
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "RECOVERY_POLICY_JSON",
        "MONITOR_THRESHOLDS_JSON",
    ):
        monkeypatch.delenv(key, raising=False)
    for k, v in {
        "OPERATOR_TOKEN": "test-operator",
        "AUTOMATION_TOKEN": "test-worker",
        "DATABASE_URL": str(tmp_path / "api.sqlite"),
        "BOOTSTRAP_MODEL": "1",
    }.items():
        monkeypatch.setenv(k, v)
    with TestClient(create_app(Service())) as api:
        yield api


def auth(role):
    return {"Authorization": "Bearer test-" + role}


def test_serve_label_metrics_and_provenance(client):
    version = client.get("/readyz").json()["version"]
    assert client.get("/healthz").status_code == 200
    response = client.post("/v1/predict", json={"features": {"signal": None, "load": 2}})
    assert response.status_code == 200
    result = response.json()
    assert result["version"] == version
    assert result["request_id"] == response.headers["x-request-id"]
    route = "/v1/predictions/" + result["request_id"] + "/label"
    assert client.put(route, json={"label": 1}).status_code == 401
    assert client.put(route, json={"label": 1}, headers=auth("operator")).status_code == 401
    assert client.put(route, json={"label": result["prediction"]}, headers=auth("worker")).status_code == 200
    assert (
        client.put(route, json={"label": 1 - result["prediction"]}, headers=auth("worker")).status_code == 409
    )
    assert client.get("/v1/status").json()["health"]["accuracy"] == 1
    assert "guardian_inference_requests_total" in client.get("/metrics").text
    metadata = client.get("/v1/models/" + version).json()
    assert "reference" not in metadata and metadata["train_sha256"]


def test_automation_cannot_promote_and_pinned_predictions_excluded(client):
    version = client.get("/readyz").json()["version"]
    body = {"features": {"signal": 0}}
    route = "/v1/models/" + version + "/predict"
    assert client.post(route, json=body, headers=auth("worker")).status_code == 401
    assert client.post(route, json=body, headers=auth("operator")).json()["diagnostic"] is True
    assert client.get("/v1/status").json()["health"]["sample_count"] == 0
    for action in ("approve", "promote", "rollback", "reject"):
        assert (
            client.post(
                f"/v1/cases/any/{action}", json={"reason": "test decision"}, headers=auth("worker")
            ).status_code
            == 401
        )
    assert client.post("/v1/automation/monitor", headers=auth("operator")).status_code == 401
    assert client.post("/v1/automation/monitor", headers=auth("worker")).json()["case"] is None


def test_public_input_validation(client):
    for value in ("bad", True, 1e120):
        assert client.post("/v1/predict", json={"features": {"signal": value}}).status_code == 422
    assert client.post("/v1/predict", json={"features": {"bogus": 2}}).status_code == 422


def test_unlabelled_shift_cannot_become_eligible(client):
    for row in generate_rows(42, 97, shift=2):
        client.post(
            "/v1/predict", json={"features": {"signal": row["signal"], "load": row["load"]}}
        ).raise_for_status()
    case = client.post("/v1/automation/monitor", headers=auth("worker")).json()["case"]
    assert case["status"] == "queued"
    case = client.post("/v1/automation/train", headers=auth("worker")).json()["case"]
    assert case["status"] == "rejected"
    assert "insufficient" in case["reason"]
    assert (
        client.post(
            f"/v1/cases/{case['id']}/approve", headers=auth("operator"), json={"reason": "review"}
        ).status_code
        == 409
    )
    assert client.get("/readyz").json()["version"] == case["base_version"]


def test_immutable_split_ignores_replays():
    rows = generate_rows(100, 12)
    obs = [
        {"error": False, "features": {k: r[k] for k in ("signal", "load")}, "label": r["label"]} for r in rows
    ]
    learn, test = _split_observations(obs + obs, rows[:4])
    assert len(learn) + len(test) == 96
    assert learn and test and not any(x in learn for x in test)
    assert set(map(str, test)) == set(map(str, _split_observations(list(reversed(obs)), rows[:4])[1]))


def test_role_separation_validated(monkeypatch):
    monkeypatch.setenv("OPERATOR_TOKEN", "same")
    monkeypatch.setenv("AUTOMATION_TOKEN", "same")
    with pytest.raises(ValueError, match="differ"):
        Settings()


def test_http_health_measurement(client):
    for _ in range(2):
        client.post("/v1/predict", json={"features": {"signal": 0, "load": 1}}).raise_for_status()
    stats = client.get("/v1/status").json()["health"]
    assert stats["sample_count"] == 2 and stats["error_rate"] == 0
    assert math.isfinite(stats["p95_ms"]) and stats["p95_ms"] >= 0
