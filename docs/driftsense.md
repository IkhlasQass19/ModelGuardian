# DriftSense workload adapter

ModelGuardian ships a seeded binary classification workload so an operator can exercise the complete recovery path on a laptop. It has two continuous features and a delayed binary outcome. The measurements below describe this two-feature reference classifier. Connecting a turbofan model with a cycle history and a remaining-useful-life target would require a different input schema, serving adapter and evaluation gate.

## Reproduce an experiment

From the project root with the Python dependencies installed, run:

```bash
python - <<'PY'
from guardian.workload import digest, evaluate, prepare, train
training, holdout = prepare(seed=42)
model = train(training, seed=42)
print(digest(model), evaluate(model, holdout))
PY
```

The generator uses independent seeds for 400 training rows and 200 evaluation rows. Training imputes each feature's median, standardizes using training-set statistics and fits a logistic classifier by seeded stochastic gradient descent. Serving reads those same transformations and weights from a JSON artifact. A positive class has probability at least 0.5. The artifact records the dataset SHA-256, preprocessing parameters, seed, model format and optimization settings.

## Bring a DriftSense dataset

For a two-feature binary classifier, export separate training and evaluation CSVs. Supply a numeric `signal` and `load`, and an integer `label` of 0 or 1. Empty numeric cells are allowed. The reader discards extra columns. Preserve both target classes in each file. Split by entity and time before export where appropriate. The adapter rejects identical feature tuples across the splits as a conservative leakage check. A workload with naturally repeated tuples will need an entity- or time-aware split validator.

```csv
signal,load,label
-0.82,0.31,0
1.08,0.91,1
```

```python
from guardian.workload import prepare, train, evaluate

training, holdout = prepare(train_path="data/train.csv", test_path="data/holdout.csv")
model = train(training, seed=42)
metrics = evaluate(model, holdout)
```

Use a shared, immutable snapshot for the approved holdout when comparing versions. Supply at least 12 training rows and at least one observed value in every training feature. The reference code accepts finite numeric values with magnitude up to 1e100. A blank or absent serving feature uses its training median. Invalid numeric inputs raise an error.

If DriftSense has a different contract, map its upstream feature names and units explicitly, or implement its preprocessing and scoring in `guardian/workload.py`. Preserve the JSON schema version and add serialization/backward-compatibility coverage before changing deployed feature types. For a multiclass or regression workload, replace the binary thresholds and comparison metrics and update the request schema, reference windows and dataset fixtures together.

## Experiment and artifact lineage

Each tracked run records training configuration, seed, source digest, train/holdout hashes, dataset roles, metrics, a JSON serving artifact and an MLflow pyfunc that applies the same preprocessing. The MLflow 3 logged model has a model ID and a source run ID. Each registry version points to a concrete logged model. The API preserves that model ID and a version-qualified URI such as `models:/DriftSense/1` in its immutable release payload. The controlled serving release has its own deployment state. Set `GIT_COMMIT` at build or training time to include a checkout identifier. The pinned libraries and model library source are packaged with the pyfunc as dependency metadata and code.

Set `MG_MLFLOW_LOG_DATASETS=true` to include the canonical training and evaluation rows as artifacts in MLflow. By default only input metadata and digests are recorded alongside the model. Retain a versioned copy of external CSVs under appropriate access controls if snapshots are disabled. Snapshots include the workload feature values and labels.

## Monitoring and interpretation

| Measurement | Default evidence and threshold | Meaning |
| --- | --- | --- |
| Feature drift | At least 30 observed values per distribution, KS distance > 0.25 | Difference between empirical feature CDFs |
| Prediction drift | Same evidence and threshold | Difference between score distributions, using the recorded score when supplied |
| Missing data | At least 30 observations, missing fraction > 0.10 for a feature | Rate before model imputation |
| Invalid observation | At least 30 observations and any invalid row | Invalid number, probability or label |
| Performance | At least 20 labeled observations, accuracy < 0.80 | Classification accuracy among observations with returned labels |

The evidence counts are per window. Empty or undersized comparisons return null statistics. A delayed label is scored against the recorded prediction. A drift alert can occur while accuracy remains stable. Select thresholds using historical healthy windows and business impact. The KS cutoff measures effect size. Thresholds are independent of any default significance test that Evidently applies in its diagnostic report. Restrict windows to one serving model version and join ground truth by request ID. Monitor the labeled count because selective or delayed outcomes can bias the reported accuracy.

Run the tests for both the portable implementation and installed integrations:

```bash
python -m pytest tests/test_workload.py tests/test_ml_integrations.py
```

The integration suite writes a temporary SQLite registry, loads the registered artifact into MLflow and checks its predictions against the FastAPI workload's scorer. It generates an Evidently report from the same two windows and checks JSON serialization.

[MLflow PyFunc model format](https://mlflow.org/docs/latest/api_reference/python_api/mlflow.pyfunc.html) · [Evidently 0.6 report API](https://docs-old.evidentlyai.com/user-guide/tests-and-reports/get-reports)

## Upgrading an existing MLflow store

New installations create the current schema. For an existing 2.x store, rehearse the upgrade on a restored copy first. Quiesce tracking writers, stop the old MLflow server and take a consistent metadata database backup and artifact snapshot. Run `mlflow db upgrade "$MLFLOW_BACKEND_STORE_URI"` from the 3.18.0 environment against the intended database. Start the upgraded server and test historical-version lookup, prediction parity and a fresh registration before resuming training. Keep the pre-upgrade database and artifacts together for recovery. Verify object retention for old runs and the new logged-model artifact locations.

[MLflow database upgrade procedure](https://mlflow.org/docs/latest/self-hosting/migration/) · [MLflow 3 model-storage migration guide](https://mlflow.org/docs/latest/ml/mlflow-3/)
