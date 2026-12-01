import json

import pytest

from guardian.monitoring import assess, ks_distance
from guardian.workload import (
    check_holdout,
    compare,
    digest,
    evaluate,
    generate_rows,
    load_csv,
    predict,
    prepare,
    train,
)


@pytest.fixture(scope="module")
def trained():
    rows, holdout = prepare()
    return rows, holdout, train(rows)


def test_artifact_reproducible_and_held_out(trained):
    rows, holdout, model = trained
    assert model == train(rows)
    assert model["train_sha256"] == digest(rows)
    assert predict(json.loads(json.dumps(model)), holdout[0]) == predict(model, holdout[0])
    assert evaluate(model, holdout)["accuracy"] > 0.9
    result = compare(model, train(rows, seed=73), holdout)
    assert result["holdout_sha256"] == digest(holdout)
    assert result["challenger"]["n"] == result["champion"]["n"]


def test_missing_features_and_nonfinite_inputs(trained):
    _, _, model = trained
    assert predict(model, {}) == predict(model, dict(zip(model["features"], model["medians"])))
    for value in [True, "abc", float("nan"), float("inf"), 1e110]:
        with pytest.raises(ValueError):
            predict(model, {"load": value})


def test_csv_validation_and_overlap(tmp_path):
    data = tmp_path / "train.csv"
    data.write_text("signal,load,label,ignored\n1,2,0,x\n,2,1,x\n")
    rows = load_csv(data)
    assert rows[1]["signal"] is None
    with pytest.raises(ValueError, match="holdout"):
        check_holdout(rows, rows)
    with pytest.raises(ValueError, match="both"):
        prepare(test_path=data)
    for text in [
        "signal,label\n1,0\n",
        "signal,load,label\n1,inf,0\n",
        "signal,load,label\n1,2,3\n",
        "signal,load,label\n1,2,1,4\n",
        "signal,load,label\n1,2\n",
    ]:
        data.write_text(text)
        with pytest.raises(ValueError):
            load_csv(data)


def test_train_requires_diversity(trained):
    rows, _, _ = trained
    with pytest.raises(ValueError):
        train([r | {"label": 1} for r in rows])
    with pytest.raises(ValueError):
        train([r | {"load": None} for r in rows])


def test_effect_sizes_and_delayed_labels(trained):
    rows, _, model = trained
    healthy = generate_rows(200, 101)
    assert not assess(rows, healthy, model)["alert"]
    shifted = assess(rows, generate_rows(200, 101, shift=1.4), model)
    assert {"data_drift:signal", "prediction_drift"} <= set(shifted["reasons"])
    unlabeled = [{k: v for k, v in row.items() if k != "label"} for row in healthy]
    assert assess(rows, unlabeled, model)["metrics"]["accuracy"] is None
    assert "performance_degradation" in assess(rows, generate_rows(200, 101, concept=1.1), model)["reasons"]
    # The score recorded when serving must win over a prediction recomputed later.
    flipped = [r | {"prediction": float(1 - r["label"])} for r in healthy]
    assert assess(rows, flipped, model)["metrics"]["accuracy"] == 0


def test_quality_counts_empty_windows_and_ties(trained):
    rows, _, model = trained
    current = [row | {"load": None} for row in rows[:50]]
    current[0]["signal"] = float("nan")
    report = assess(rows, current, model)
    assert report["metrics"]["invalid_rows"] == 1
    assert report["metrics"]["missing_rate"]["load"] == 1
    assert {"missing:load", "invalid_observation"} <= set(report["reasons"])
    assert assess(rows, [], model)["metrics"]["drift_score"] is None
    assert not assess(rows, current[:1], model)["alert"]
    assert ks_distance([1, 1, 2], [1, 2, 2]) == pytest.approx(1 / 3)
    assert ks_distance([1, 1, 2], [1, 1, 2]) == 0
    with pytest.raises(ValueError):
        assess(rows, current, model, {"ks_threshold": float("nan")})


def test_monitor_threshold_overrides(trained):
    rows, _, model = trained
    current = generate_rows(200, 111, shift=2)
    assert assess(rows, current, model)["alert"]
    assert not assess(rows, current, model, {"ks_threshold": 1, "min_accuracy": 0})["alert"]
