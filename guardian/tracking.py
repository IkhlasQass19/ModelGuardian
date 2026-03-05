"""MLflow run lineage, packaged inference artifact and registry publication."""

import hashlib
import json
import os
import platform
from pathlib import Path
from tempfile import TemporaryDirectory

from guardian.workload import FEATURES, check_holdout, clean_rows, digest


REGISTRY_NAME = "DriftSense"
EXPERIMENT_NAME = "ModelGuardian-DriftSense"


def register(model, train_rows, test_rows, metrics, *, tracking_uri=None, recovery=None):
    """Publish a version and return immutable identifiers; deployment uses separate approval."""
    import mlflow
    import pandas as pd
    from mlflow.models import ModelSignature
    from mlflow.types import ColSpec, Schema

    train_rows, test_rows = clean_rows(train_rows), clean_rows(test_rows)
    check_holdout(train_rows, test_rows)
    if digest(train_rows) != model["train_sha256"]:
        raise ValueError("training data digest does not match the artifact")
    if tracking_uri:
        mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(EXPERIMENT_NAME)
    model_hash = digest(model)
    source = Path(__file__).resolve().parent
    with mlflow.start_run(run_name=f"driftsense-{model_hash[:12]}") as run:
        mlflow.log_params(
            {
                **model["config"],
                "seed": model["seed"],
                "format": model["format"],
                "decision_threshold": 0.5,
                "features": ",".join(FEATURES),
                "preprocessing": "training medians, mean centering and population standard deviation",
                "train_sha256": model["train_sha256"],
                "holdout_sha256": digest(test_rows),
                "model_sha256": model_hash,
                "python": platform.python_version(),
                "workload_source_sha256": hashlib.sha256((source / "workload.py").read_bytes()).hexdigest(),
            }
        )
        revision = os.environ.get("GIT_COMMIT")
        if revision:
            mlflow.set_tag("mlflow.source.git.commit", revision)
        if recovery is not None:
            mlflow.set_tags(
                {"guardian.case_id": recovery["case_id"], "guardian.base_version": recovery["base_version"]}
            )
            mlflow.log_dict(recovery, "evaluation/recovery.json")
        mlflow.log_metrics(metrics)
        mlflow.log_dict(model, "serving/model.json")
        for role, rows in (("training", train_rows), ("evaluation", test_rows)):
            frame = pd.DataFrame(rows, columns=[*FEATURES, "label"])
            dataset = mlflow.data.from_pandas(frame, targets="label", name=f"driftsense-{role}")
            mlflow.log_input(dataset, context=role)
            if os.getenv("MG_MLFLOW_LOG_DATASETS", "false").lower() == "true":
                mlflow.log_dict({"rows": rows}, f"datasets/{role}.json")
        example_row = dict.fromkeys(FEATURES, 0.0)
        example = pd.DataFrame([example_row], columns=FEATURES)
        signature = ModelSignature(
            inputs=Schema([ColSpec("double", name=key, required=False) for key in FEATURES]),
            outputs=Schema([ColSpec("double")]),
        )
        # Only ship code required by the model, independent of the control plane.
        with TemporaryDirectory() as temp:
            root = Path(temp)
            package = root / "guardian"
            package.mkdir()
            (package / "__init__.py").write_text("", encoding="utf-8")
            for name in ("workload.py", "mlflow_loader.py"):
                (package / name).write_bytes((source / name).read_bytes())
            artifact = root / "model.json"
            artifact.write_text(json.dumps(model, allow_nan=False), encoding="utf-8")
            info = mlflow.pyfunc.log_model(
                name="model",
                loader_module="guardian.mlflow_loader",
                data_path=str(artifact),
                code_paths=[str(package)],
                input_example=example,
                signature=signature,
                pip_requirements=[f"mlflow=={mlflow.__version__}", f"pandas=={pd.__version__}"],
            )
        registered = mlflow.register_model(info.model_uri, REGISTRY_NAME)
        return {
            "run_id": run.info.run_id,
            "logged_model_id": info.model_id,
            "registry_version": str(registered.version),
            "model_uri": f"models:/{REGISTRY_NAME}/{registered.version}",
            "model_sha256": model_hash,
            "registry_name": REGISTRY_NAME,
        }
