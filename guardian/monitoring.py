"""Window drift, input quality and delayed-label performance measurements."""

import json
import math
from bisect import bisect_right

from guardian.workload import FEATURES, feature_value, label_value, predict


DEFAULTS = {
    "min_samples": 30,
    "min_labels": 20,
    "ks_threshold": 0.25,
    "min_accuracy": 0.8,
    "max_missing_rate": 0.1,
}


def ks_distance(reference, current):
    """Two-sample empirical CDF distance, including ties on both sides."""
    if not reference or not current:
        raise ValueError("KS distance needs two nonempty samples")
    a, b = sorted(reference), sorted(current)
    return max(abs(bisect_right(a, x) / len(a) - bisect_right(b, x) / len(b)) for x in set(a).union(b))


def _limits(settings):
    settings = settings or {}
    if set(settings) - set(DEFAULTS):
        raise ValueError("unrecognized monitoring threshold")
    limits = DEFAULTS | settings
    for key in ("min_samples", "min_labels"):
        if type(limits[key]) is not int or limits[key] < 1:
            raise ValueError(f"{key} must be a positive integer")
    for key in ("ks_threshold", "min_accuracy", "max_missing_rate"):
        if type(limits[key]) not in (float, int) or not 0 <= limits[key] <= 1:
            raise ValueError(f"{key} must be a fraction")
    return limits


def _window(rows, model):
    values = {key: [] for key in (*FEATURES, "prediction")}
    missing = dict.fromkeys(FEATURES, 0)
    invalid = correct = labeled = count = 0
    for row in rows:
        count += 1
        clean = {}
        valid_features = True
        for key in FEATURES:
            try:
                clean[key] = feature_value(row.get(key))
            except ValueError:
                valid_features = False
                continue
            if clean[key] is None:
                missing[key] += 1
            else:
                values[key].append(clean[key])
        try:
            if not valid_features:
                raise ValueError("invalid feature")
            # Use the prediction logged at serving time when it is available.
            supplied = row.get("prediction")
            score = predict(model, clean) if supplied is None else feature_value(supplied)
            if score is None or not 0 <= score <= 1:
                raise ValueError("prediction must be a probability")
            values["prediction"].append(score)
            if row.get("label") is not None:
                observed = label_value(row["label"])
                correct += int((score >= 0.5) == observed)
                labeled += 1
        except ValueError:
            invalid += 1
    return values, missing, invalid, correct, labeled, count


def assess(reference, current, model, thresholds=None):
    limits = _limits(thresholds)
    baseline, _, _, _, _, reference_n = _window(reference, model)
    values, missing, invalid, correct, labeled, n = _window(current, model)
    reasons = []
    scores = {}
    for key in (*FEATURES, "prediction"):
        ready = min(len(baseline[key]), len(values[key])) >= limits["min_samples"]
        score = ks_distance(baseline[key], values[key]) if ready else None
        scores[key] = score
        if score is not None and score > limits["ks_threshold"]:
            reasons.append("prediction_drift" if key == "prediction" else f"data_drift:{key}")
    missing_rates = {key: cnt / n if n else None for key, cnt in missing.items()}
    if n >= limits["min_samples"]:
        reasons.extend(
            f"missing:{key}" for key, rate in missing_rates.items() if rate > limits["max_missing_rate"]
        )
        if invalid:
            reasons.append("invalid_observation")
    accuracy = correct / labeled if labeled else None
    if labeled >= limits["min_labels"] and accuracy < limits["min_accuracy"]:
        reasons.append("performance_degradation")
    return {
        "alert": bool(reasons),
        "reasons": reasons,
        "thresholds": limits,
        "metrics": {
            "reference_n": reference_n,
            "n": n,
            "labeled": labeled,
            "accuracy": accuracy,
            "ks": scores,
            "missing_rate": missing_rates,
            "invalid_rows": invalid,
            "drift_score": max((v for v in scores.values() if v is not None), default=None),
        },
    }


def evidently_report(reference, current, model):
    """Generate the full JSON Evidently report for observed numerical distributions.

    Invalid observations are screened by assess(). An all-missing column in either
    window is excluded from this statistical report and listed in excluded_columns.
    """
    import pandas as pd
    from evidently import ColumnMapping
    from evidently.metric_preset import DataDriftPreset
    from evidently.report import Report

    def frame(rows):
        result = []
        for row in rows:
            try:
                clean = {key: feature_value(row.get(key)) for key in FEATURES}
                supplied = row.get("prediction")
                score = predict(model, clean) if supplied is None else feature_value(supplied)
                if score is not None and 0 <= score <= 1:
                    result.append(dict(**clean, prediction_score=score))
            except ValueError:
                continue
        return pd.DataFrame(result, columns=[*FEATURES, "prediction_score"], dtype=float)

    ref, cur = frame(reference), frame(current)
    columns = [key for key in ref if min(ref[key].count(), cur[key].count()) >= 2]
    excluded = [key for key in ref if key not in columns]
    if not columns:
        return {"status": "insufficient_data", "excluded_columns": excluded, "report": None}
    mapping = ColumnMapping(target=None, prediction=None, numerical_features=columns)
    report = Report(metrics=[DataDriftPreset()])
    report.run(reference_data=ref[columns], current_data=cur[columns], column_mapping=mapping)
    # JSON generated by upstream may contain NaN/Infinity, which JSONB rejects.
    raw = json.loads(report.json(), parse_constant=lambda _: None)
    return {"status": "complete", "excluded_columns": excluded, "report": _finite_json(raw)}


def _finite_json(value):
    if isinstance(value, dict):
        return {k: _finite_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_finite_json(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value
