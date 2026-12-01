"""Real library round trips using an isolated temporary SQLite registry."""

import json

import pytest

from guardian.monitoring import evidently_report
from guardian.tracking import EXPERIMENT_NAME, register
from guardian.workload import digest, evaluate, predict, prepare, train


def test_mlflow_registry_serving_roundtrip(tmp_path, monkeypatch):
    mlflow = pytest.importorskip("mlflow")
    import pandas as pd
    from mlflow.tracking import MlflowClient

    monkeypatch.chdir(tmp_path)
    previous_uri = mlflow.get_tracking_uri()
    uri = f"sqlite:///{tmp_path / 'tracking.db'}"
    try:
        client = MlflowClient(tracking_uri=uri)
        client.create_experiment(EXPERIMENT_NAME, artifact_location=(tmp_path / "artifacts").as_uri())
        rows, test = prepare()
        model = train(rows)
        entry = register(model, rows, test, evaluate(model, test), tracking_uri=uri)
        assert entry["model_sha256"] == digest(model)
        assert entry["registry_version"] == "1"
        assert client.get_logged_model(entry["logged_model_id"]).source_run_id == entry["run_id"]
        registered = client.get_model_version(entry["registry_name"], "1")
        assert registered.source == f"models:/{entry['logged_model_id']}"
        assert registered.run_id == entry["run_id"]
        run = client.get_run(entry["run_id"])
        assert run.data.params["train_sha256"] == digest(rows)
        assert run.data.params["holdout_sha256"] == digest(test)
        assert run.data.metrics["accuracy"] == evaluate(model, test)["accuracy"]
        assert len(run.inputs.dataset_inputs) == 2
        loaded = mlflow.pyfunc.load_model(entry["model_uri"])
        sample = {"signal": 1.75, "load": 0.2}
        assert loaded.predict(pd.DataFrame([sample])) == pytest.approx([predict(model, sample)])
        assert loaded.predict(pd.DataFrame([{"signal": float("nan")}])) == pytest.approx([predict(model, {})])
        challenger = train(rows, seed=101)
        replacement = register(challenger, rows, test, evaluate(challenger, test), tracking_uri=uri)
        assert replacement["registry_version"] == "2"
        assert replacement["logged_model_id"] != entry["logged_model_id"]
        sample_frame = pd.DataFrame([sample])
        assert mlflow.pyfunc.load_model(replacement["model_uri"]).predict(sample_frame) == pytest.approx(
            [predict(challenger, sample)]
        )
        assert mlflow.pyfunc.load_model(entry["model_uri"]).predict(sample_frame) == pytest.approx(
            [predict(model, sample)]
        )
    finally:
        mlflow.set_tracking_uri(previous_uri)


def test_evidently_json_report():
    pytest.importorskip("evidently")
    rows, test = prepare()
    model = train(rows)
    output = evidently_report(rows, test, model)
    assert output["status"] == "complete"
    assert output["report"]["metrics"]
    assert json.loads(json.dumps(output, allow_nan=False)) == output
    assert evidently_report(rows, [], model)["status"] == "insufficient_data"
