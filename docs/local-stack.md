# Running the local stack

The default stack starts PostgreSQL, MLflow, one FastAPI process and a periodic recovery worker. A clean database triggers one bootstrap training run. Startup waits for the tracking server and the initial serving model. All published ports bind to the host loopback. The first build downloads Python packages and container images. Subsequent inference uses local compute.

## Bring up the core

From the repository root, with Docker Compose v2 and Python 3 installed, run

```sh
python3 scripts/init-env.py
docker compose config -q
docker compose up -d --build --wait --wait-timeout 420
curl -fsS http://127.0.0.1:8000/readyz
curl -fsS -X POST http://127.0.0.1:8000/v1/predict \
  -H 'Content-Type: application/json' -d '{"features":{"signal":0.45,"load":-0.20}}'
```

Open MLflow on [localhost:5001](http://127.0.0.1:5001) to inspect the experiment, dataset inputs, parameters, artifacts and registered versions. The snapshot used by inference resides in the release database. A registry entry alone does not take traffic. The worker calls the API with the automation credential, which has no release approval authority.

To reproduce a shift from the host, use the seeded traffic generator. It sends predictions, attaches later labels and runs the same monitoring and training operations as the scheduler. This command changes the local incident history. For a disposable exercise use the isolated incident runner described in the README.

```sh
python3 -m scripts.replay shift --count 240 --seed 101
```

Inspect the resulting case and held-out scores before opening a canary. To view the dashboard run `docker compose --profile ui up -d --build` and open [localhost:3000](http://127.0.0.1:3000). Use the generated `OPERATOR_TOKEN` for operator actions. Set `OPERATOR_ID` in the local environment to identify the owner of that token in the audit.

## Optional services

| Profile | Command from repository root | Service |
| --- | --- | --- |
| Airflow | `docker compose --profile airflow up -d --scale worker=0` | [Airflow](http://127.0.0.1:8080), user `admin`, password `AIRFLOW_PASSWORD` |
| Operational telemetry | `OTEL_EXPORTER_OTLP_ENDPOINT=http://otel:4318 docker compose --profile observability up -d` | [Grafana](http://127.0.0.1:3001), [Prometheus](http://127.0.0.1:9090), [Jaeger](http://127.0.0.1:16686) |
| Local generation | `OLLAMA_BASE_URL=http://ollama:11434 OLLAMA_MODEL=qwen2.5:0.5b docker compose --profile ollama up -d` | Local model server on the Compose network. Then run `docker compose exec ollama ollama pull qwen2.5:0.5b`. |

Put profile-specific configuration in the generated `.env` to retain it across Compose invocations. The Next.js dashboard and Grafana serve different purposes. The first handles audited operator decisions. The second shows scrape health, traffic, latency, errors, drift, worker outcomes and RAG telemetry. Grafana uses `admin` and `GRAFANA_PASSWORD`. Idle workloads leave rate panels empty until traffic produces samples. In Jaeger, select the API or worker service and inspect an individual trace. Raw predictor inputs and model tokens do not appear as Prometheus labels.

The Airflow scheduler uses the LocalExecutor and a separate database on the same PostgreSQL instance. Every five minutes UTC, `guardian_monitor` assesses the active model. A successfully processed window schedules `guardian_train` via an Airflow dataset event. The training task claims available work and runs validation, preprocessing, training, holdout evaluation and registration in the application. With no queued work, it returns immediately. A single API call keeps training logic identical for both schedulers, while the database holds case ownership and the evaluation evidence. The case evaluation records time spent validating, fitting, evaluating and packaging. MLflow records the dataset and model lineage and champion–challenger comparison. Keep `--scale worker=0` on subsequent Airflow-mode commands. To return to the default scheduler, stop `airflow-scheduler` and run `docker compose up -d --scale worker=1 worker`.

The Grafana and Prometheus profile includes four alert rules with local defaults. Edit `observability/prometheus/alerts.yml` to adjust alerting for scrape availability, model error fraction, latency or drift. Restart Prometheus after changing the file. An alert is visible on the Prometheus Alerts page. Delivery to an on-call system requires an Alertmanager configured for the deployment. Model-release gates are defined separately by the recovery policy. For example, edit these entries in `.env` and recreate the API to change monitoring or canary thresholds. Current cases retain their captured release policy.

```dotenv
MONITOR_THRESHOLDS_JSON='{"ks_threshold":0.30,"min_samples":60}'
RECOVERY_POLICY_JSON='{"canary_percent":10,"min_canary_samples":50,"max_canary_p95_ms":200}'
```

Place approved DriftSense train and holdout files in `workload-data/`. Set `DRIFTSENSE_TRAIN_CSV=/workload-data/train.csv` and `DRIFTSENSE_TEST_CSV=/workload-data/test.csv` **before the initial bootstrap**. The directory is read-only inside the API and excluded from Git. The workload documentation describes the schema, provenance checks and replacement adapter. For a separate experiment with fresh state, use a distinct Compose project name after stopping this stack to free its loopback ports.

## State and diagnostics

- `docker compose ps` reports process and health-check state. Use `docker compose logs --tail=100 api worker mlflow` to investigate startup or registration failures.
- `docker compose stop` stops compute. `docker compose down` removes containers. Both preserve the named volumes. Adding `-v` deletes named volumes and destroys the local experiment and audit history.
- PostgreSQL contains application state, MLflow metadata and Airflow scheduling metadata in three databases with distinct owners. The MLflow artifact volume contains proxied run files. Back up both the databases and the artifact volume at a consistent point in time. Operator, scheduler and database secrets live in the generated mode-0600 `.env`. Rerunning the generator retains existing credentials. Rotating a database password requires updating the PostgreSQL role and its consumers together.
- Prometheus retains up to seven days or 1 GB. Jaeger traces live in memory and disappear on restart. Langfuse requires an explicitly configured server and credentials. Baseline RAG evaluation runs locally.
- Bound resource use when exploring on a laptop. Start with the four core services, enable Airflow for orchestration demonstrations, and pull an Ollama model only for generative tests. The MLflow and API services reuse one dependency image. This increases image size while keeping model loaders consistent with training.
- This Compose network assumes a trusted local operator. For a shared environment, supply authenticated TLS entry points, per-human operator identity, managed secrets and a backup and restore target. See the deployment and operations documentation before exposing services.

## Verify the local deployment

Run the following checks on the same machine as Docker. The final command exercises the default scheduler's HTTP permissions and writes operational metrics.

```sh
docker compose --profile '*' config -q
docker compose ps
curl -fsS http://127.0.0.1:8000/readyz
curl -fsS http://127.0.0.1:5001/health
docker compose exec worker python -m guardian.worker once
```

To validate the monitoring and scheduling definitions against the pinned service versions, run

```sh
docker run --rm --entrypoint promtool \
  -v "$PWD/observability/prometheus:/etc/prometheus:ro" prom/prometheus:v3.4.2 \
  check config /etc/prometheus/prometheus.yml
docker compose --profile observability run --rm --no-deps otel \
  validate --config=/etc/otelcol/guardian.yaml
docker compose --profile airflow run --rm --no-deps --entrypoint python airflow-scheduler \
  -c "from airflow.models.dagbag import DagBag; b=DagBag('/opt/airflow/dags',include_examples=False); assert not b.import_errors and len(b.dags)==2, b.import_errors"
```

For Airflow's task-level execution test, start the Airflow profile and run `docker compose exec airflow-scheduler airflow dags test guardian_monitor` followed by `docker compose exec airflow-scheduler airflow dags test guardian_train`. These commands access the live local release database and can create a case or register a challenger if evidence warrants one. Only the scheduler's automation identity is available to the tasks.

The tracking server accepts the internal service host and the declared loopback UI hosts. Changing the public port or hostname requires updating the MLflow host and origin allowlists in Compose. Prometheus rule times are operational defaults for the local dashboard. For version-specific configuration behavior, see [MLflow tracking server](https://mlflow.org/docs/latest/tracking/server/), [Airflow Docker deployment](https://airflow.apache.org/docs/apache-airflow/2.11.1/howto/docker-compose/), [OpenTelemetry Collector configuration](https://opentelemetry.io/docs/collector/configuration/) and [Jaeger all-in-one configuration](https://www.jaegertracing.io/docs/2.5/getting-started/).

To compare the deployed model with the registry artifact using the same input, run this read-only diagnostic inside the API container. It also exercises the MLflow artifact proxy and the internal `mlflow:5000` host.

```sh
docker compose exec -T api python - <<'PY'
import json
import math
import os
from urllib.request import Request, urlopen

import mlflow
import pandas as pd

api = "http://127.0.0.1:8000"
with urlopen(api + "/readyz") as response:
    version = json.load(response)["version"]
with urlopen(f"{api}/v1/models/{version}") as response:
    uri = json.load(response)["tracking"]["model_uri"]
features = {"signal": 0.45, "load": -0.20}
call = Request(
    f"{api}/v1/models/{version}/predict",
    data=json.dumps({"features": features}).encode(),
    headers={"Content-Type": "application/json", "Authorization": "Bearer " + os.environ["OPERATOR_TOKEN"]},
)
with urlopen(call) as response:
    served = json.load(response)["probability"]
loaded = mlflow.pyfunc.load_model(uri)
registered = float(loaded.predict(pd.DataFrame([features]))[0])
assert math.isclose(registered, served, rel_tol=0, abs_tol=1e-12)
print(version, uri, registered)
PY
```

## Verification evidence

A native Linux process rehearsal on 1 December 2026 ran the pinned application dependencies under CPython 3.11.18. It used disposable PostgreSQL 16.2 databases, a real MLflow 3.18.0 HTTP server, Uvicorn and two Airflow 2.11.1 DAG test runs. Compose uses the PostgreSQL 16.10 container image.

| Check | Observed result |
| --- | --- |
| Database bootstrap and registry | The SQL initialization created three databases with separate non-superuser owners. MLflow accepted all five configured Host headers and rejected an unrelated host. A reloaded registry model predicted the same probability as the original within `1e-12`. |
| Recovery through the API | 240 shifted predictions received labels. The Airflow monitor queued a case, and the training DAG registered a challenger that reached `awaiting_approval`. The operator retrieved the Evidently report. The automation token's approval request returned 401. |
| Controlled release | With rehearsal overrides of 50% canary traffic, five minimum samples and zero minimum seconds, premature promotion returned 409. A subsequent operator promotion succeeded after 12 canary observations. An operator rollback restored the bootstrap version on `/readyz`. |
| Distributed tracing | OpenTelemetry Collector 0.127.0 forwarded two worker/API traces to Jaeger 2.5.0. For both monitor and train, the retrieved server span referenced the worker's client span as its parent. Sampling was enabled for every trace in this check. |
| Configuration | Docker Compose v2.39.4 rendered all profiles. Prometheus 3.4.2 `promtool` validated the scrape configuration, all four alert rules and the ten dashboard PromQL expressions. The collector validated its config. Airflow imported and serialized both DAGs. |

The native run used loopback endpoints and an alternate collector port to avoid collisions between processes. Its Airflow runs used `airflow dags test` against the actual application API. Docker image startup, sustained scheduling under the Airflow scheduler, Grafana's browser rendering and container-network behavior require a Docker-capable host. CI includes separate checks for the Compose deployment.
