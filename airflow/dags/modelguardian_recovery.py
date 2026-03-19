"""Schedule detection and leased training. Operators approve releases via the API."""

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen

from airflow import DAG
from airflow.datasets import Dataset
from airflow.operators.python import PythonOperator


def invoke(action: str):
    url = os.environ["GUARDIAN_API_URL"].rstrip("/") + f"/v1/automation/{action}"
    request = Request(url, method="POST", data=b"{}", headers={
        "Authorization": "Bearer " + os.environ["AUTOMATION_TOKEN"],
        "Content-Type": "application/json",
    })
    with urlopen(request, timeout=240) as response:
        result = json.load(response)
    # Emit only a small status field. Training data and credentials stay out of task logs.
    case = result.get("case") or {}
    logging.info("ModelGuardian %s case=%s status=%s", action, case.get("id"), case.get("status", "idle"))
    if case.get("status") == "failed":
        raise RuntimeError(f"ModelGuardian {action} reported a failed run; review the case audit")


window = Dataset("modelguardian://driftsense/monitor-complete")
dag_options = {
    "start_date": datetime(2025, 1, 1, tzinfo=timezone.utc),
    "catchup": False,
    "max_active_runs": 1,
    "default_args": {"owner": "modelguardian", "retries": 2, "retry_delay": timedelta(minutes=1)},
    "tags": ["modelguardian", "driftsense"],
}

with DAG("guardian_monitor", schedule="*/5 * * * *", **dag_options) as monitor_dag:
    PythonOperator(
        task_id="assess_champion_window", python_callable=invoke, op_args=["monitor"],
        outlets=[window], do_xcom_push=False, execution_timeout=timedelta(minutes=5),
    )

with DAG("guardian_train", schedule=[window], **dag_options) as training_dag:
    PythonOperator(
        task_id="train_evaluate_register_challenger", python_callable=invoke, op_args=["train"],
        do_xcom_push=False, execution_timeout=timedelta(minutes=5),
    )
