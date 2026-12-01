"""Small reproducible binary classifier and CSV contract for the DriftSense adapter."""

import csv
import hashlib
import json
import math
import random
from pathlib import Path
from statistics import fmean, median, pstdev


FEATURES = ("signal", "load")
FORMAT = "driftsense-linear-v1"


def digest(value):
    """Hash canonical JSON; row order is part of the training dataset identity."""
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def feature_value(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("feature must be a finite number or null")
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("feature must be a finite number or null") from exc
    if not math.isfinite(value) or abs(value) > 1e100:
        raise ValueError("feature outside finite numeric range")
    return value


def label_value(value):
    if isinstance(value, bool) or value not in (0, 1, "0", "1"):
        raise ValueError("label must be 0 or 1")
    return int(value)


def clean_rows(rows):
    result = []
    for index, row in enumerate(rows, start=1):
        try:
            result.append(
                {
                    **{key: feature_value(row[key]) for key in FEATURES},
                    "label": label_value(row["label"]),
                }
            )
        except (TypeError, KeyError, ValueError) as exc:
            raise ValueError(f"invalid labeled row {index}: {exc}") from exc
    if not result:
        raise ValueError("empty labeled dataset")
    return result


def generate_rows(n, seed, shift=0.0, concept=0.0):
    """shift translates signal; concept adjusts its label boundary independently."""
    rng = random.Random(seed)
    rows = []
    for _ in range(n):
        signal = rng.gauss(0, 1) + shift
        load = rng.gauss(0, 1)
        label = int(signal + 0.65 * load + rng.gauss(0, 0.15) > concept)
        rows.append({"signal": signal, "load": load, "label": label})
    return rows


def load_csv(path):
    with Path(path).open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        fields = reader.fieldnames or []
        required = {*FEATURES, "label"}
        if len(fields) != len(set(fields)) or not required.issubset(fields):
            raise ValueError("CSV needs distinct signal, load and label headers")
        rows = []
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"wrong field count on CSV line {reader.line_num}")
            rows.append(row)
        return clean_rows(rows)


def check_holdout(train_rows, test_rows):
    # A renamed training export can otherwise yield a very optimistic evaluation.
    train_features = {tuple(row[k] for k in FEATURES) for row in train_rows}
    if any(tuple(row[k] for k in FEATURES) in train_features for row in test_rows):
        raise ValueError("holdout contains feature tuples also present in training")
    for name, split in (("training", train_rows), ("holdout", test_rows)):
        if {r["label"] for r in split} != {0, 1}:
            raise ValueError(f"{name} needs both target classes")


def prepare(seed=42, train_path=None, test_path=None):
    if bool(train_path) != bool(test_path):
        raise ValueError("supply both training and holdout CSVs")
    if train_path:
        train_rows, test_rows = load_csv(train_path), load_csv(test_path)
    else:
        train_rows = generate_rows(400, seed)
        test_rows = generate_rows(200, seed + 1)
    check_holdout(train_rows, test_rows)
    return train_rows, test_rows


def _sigmoid(score):
    if score >= 0:
        return 1 / (1 + math.exp(-score))
    exp_score = math.exp(score)
    return exp_score / (1 + exp_score)


def _vector(model, row):
    vector = []
    for idx, key in enumerate(FEATURES):
        # A missing feature is tracked by monitoring and imputed from training.
        value = feature_value(row.get(key))
        if value is None:
            value = model["medians"][idx]
        vector.append((value - model["means"][idx]) / model["scales"][idx])
    return vector


def train(rows, seed=42):
    rows = clean_rows(rows)
    if len(rows) < 12 or {row["label"] for row in rows} != {0, 1}:
        raise ValueError("training needs at least 12 labeled rows and both classes")
    centers, means, scales = [], [], []
    for key in FEATURES:
        observed = [row[key] for row in rows if row[key] is not None]
        if not observed:
            raise ValueError(f"training feature {key} has no observed values")
        center = median(observed)
        filled = [center if row[key] is None else row[key] for row in rows]
        centers.append(center)
        means.append(fmean(filled))
        scales.append(max(pstdev(filled), 1e-8))
    epochs, learning_rate, regularization = 35, 0.06, 0.001
    model = {
        "format": FORMAT,
        "features": list(FEATURES),
        "medians": centers,
        "means": means,
        "scales": scales,
        "weights": [0.0] * len(FEATURES),
        "bias": 0.0,
        "seed": seed,
        "train_sha256": digest(rows),
        "config": {"epochs": epochs, "learning_rate": learning_rate, "l2": regularization},
    }
    design = [(_vector(model, row), row["label"]) for row in rows]
    rng = random.Random(seed)
    weights = model["weights"]
    for _ in range(epochs):
        rng.shuffle(design)
        for xs, label in design:
            score = model["bias"] + sum(w * x for w, x in zip(weights, xs))
            error = _sigmoid(score) - label
            model["bias"] -= learning_rate * error
            for idx, x in enumerate(xs):
                weights[idx] -= learning_rate * (error * x + regularization * weights[idx])
    return model


def predict(model, features):
    if model["format"] != FORMAT or tuple(model["features"]) != FEATURES:
        raise ValueError("unsupported model artifact schema")
    xs = _vector(model, features)
    return _sigmoid(model["bias"] + sum(w * x for w, x in zip(model["weights"], xs)))


def evaluate(model, rows):
    rows = clean_rows(rows)
    if {row["label"] for row in rows} != {0, 1}:
        raise ValueError("evaluation requires both target classes")
    tp = fp = tn = fn = 0
    for row in rows:
        positive = predict(model, row) >= 0.5
        if row["label"]:
            tp += int(positive)
            fn += int(not positive)
        else:
            tn += int(not positive)
            fp += int(positive)
    recall = tp / (tp + fn)
    specificity = tn / (tn + fp)
    return {
        "n": len(rows),
        "accuracy": (tp + tn) / len(rows),
        "recall": recall,
        "specificity": specificity,
        "balanced_accuracy": (recall + specificity) / 2,
        "precision": tp / max(tp + fp, 1),
        "f1": 2 * tp / max(2 * tp + fp + fn, 1),
        "positive_count": tp + fn,
        "negative_count": tn + fp,
    }


def compare(champion, challenger, test_rows):
    test_rows = clean_rows(test_rows)
    incumbent, candidate = evaluate(champion, test_rows), evaluate(challenger, test_rows)
    return {
        "champion": incumbent,
        "challenger": candidate,
        "holdout_sha256": digest(test_rows),
        "accuracy_delta": candidate["accuracy"] - incumbent["accuracy"],
    }
