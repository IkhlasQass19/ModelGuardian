# ModelGuardian

[2027 roadmap](ROADMAP.md)

ModelGuardian follows a model release from the first drift alert to the decision to keep or roll back a challenger. The release controller evaluates the candidate on both the original holdout and a held-out sample of the incident. An operator approves the canary, reviews fresh traffic measurements and makes the promotion decision. The controller can restore the previous model automatically if the canary breaches its error or latency threshold.

In a seeded local rehearsal, the detector flagged **12 of 12 shifted windows** and **0 of 12 healthy windows**. An inverted-label candidate failed its offline gate. Both canaries with injected faults rolled back, and a subsequent request verified that the original model was serving again. [Incident results](docs/incidents.md) · [Release controller](guardian/control.py) · [Recovery tests](tests/test_incidents.py)

The project includes a FastAPI service, MLflow registry, Next.js reliability console and a small operations question-answering workload. Docker Compose runs the local stack. Kubernetes manifests and Terraform configuration are available for an optional Oracle Kubernetes Engine (OKE) deployment.

The reliability console uses a dark sidebar, a violet overview banner and dedicated views for serving health, recovery evidence, model versions, prompt evaluations and release history.

## Demo preview

![ModelGuardian overview demo showing serving metrics, drift signals, the recovery queue and recent activity](docs/dashboard.png)

*Reliability overview with the built-in example dataset. Demo mode is read-only.* [Recovery and mobile gallery](docs/screenshots.md).

## Start locally

Install Docker with Compose v2 and Python 3.11 or 3.12. From the repository root, run

```bash
python3 scripts/init-env.py
docker compose up -d --build
docker compose ps
curl -fsS http://127.0.0.1:8000/readyz
docker compose --profile ui up -d --build
```

The first build downloads the tracking and monitoring dependencies. The API seeds a single eligible champion on first installation. Database state, MLflow artifacts and decisions persist in named volumes. Credentials are generated in a local `.env` file. Keep that file private.

| Local service | Address | Access |
| --- | --- | --- |
| Reliability console | [localhost:3000](http://localhost:3000) | Compose profile `ui` |
| Inference and API explorer | [localhost:8000/docs](http://localhost:8000/docs) | Default stack |
| MLflow experiment and registry | [localhost:5001](http://localhost:5001) | Default stack |
| Grafana | [localhost:3001](http://localhost:3001) | Profile `observability` |
| Airflow | [localhost:8080](http://localhost:8080) | Profile `airflow` |

## Explore the reliability console

Open [localhost:3000](http://localhost:3000) and use the workspace sidebar to move between five views. Navigation links can also open a view directly.

| View | What it shows |
| --- | --- |
| [Overview](http://localhost:3000/#overview) | Serving champion, p95 inference latency, error rate and labeled accuracy; drift signal bars with KS thresholds and missing rates; the recovery queue and recent activity |
| [Recovery](http://localhost:3000/#recovery) | Selectable cases, monitoring signals, baseline and incident holdout comparisons, canary measurements, configured thresholds and operator decisions |
| [Model registry](http://localhost:3000/#registry) | Registered versions with champion, canary and previous deployment roles, plus the champion's MLflow artifact and experiment run |
| [LLM evaluations](http://localhost:3000/#llm) | Prompt comparisons for task success, retrieval recall, mean reciprocal rank, lexical groundedness, latency and model token counts |
| [Audit log](http://localhost:3000/#audit) | Deployment events with UTC timestamps, case IDs, actors and decision reasons |

The top bar shows API connectivity and provides a **Refresh** control. Serving data refreshes every 30 seconds and prompt evaluations every five minutes while the tab is visible. If the API disconnects, the console retains the last successful snapshot, identifies it as stale and pauses deployment actions.

When the API is offline, choose **Explore demo** to browse the interface with a built-in example dataset. Demo mode is labeled **Read-only demo** and disables deployment actions. Choose **Exit demo** to reconnect to live data.

In **Recovery**, eligible cases expose **Approve canary**, **Reject candidate**, **Promote challenger** or **Roll back** controls. Each decision opens a dialog describing its effect and requires an operator token and an audit reason. The API enforces release criteria when the decision is submitted.

![Recovery demo showing case selection, monitoring signals, baseline and incident holdout scores, and disabled deployment controls](docs/recovery.png)

*Recovery evidence for an example challenger awaiting approval. Deployment controls are disabled in demo mode.*

## Follow a release

1. Score a request. The response identifies the exact serving version, probability and request ID. Use that ID to attach a delayed label.

   ```bash
   curl -fsS http://localhost:8000/v1/predict \
     -H 'Content-Type: application/json' \
     -d '{"features":{"signal":0.4,"load":-0.2}}'
   ```

2. From the same directory, drive a labeled synthetic shift through the running service. The script uses only Python's standard library, reads the local automation credential, sends ordinary inference and label requests, and requests a monitor/train cycle. It prints the recovery case ID.

   ```bash
   python3 -m scripts.replay shift --count 300 --seed 73
   ```

3. Open **Recovery** in the console sidebar and select a case. Review the monitoring signals, incident sample count and **Baseline** and **Incident** holdout rows. For a candidate awaiting approval, choose **Approve canary**, enter your `OPERATOR_TOKEN` from `.env`, and record the reason. Cases detected early in the replay can be rejected for insufficient labels. A later labeled window can open a fresh case.
4. Send more traffic with a different seed. The default gate requires at least 20 canary observations, 30 seconds since approval and healthy error rate and p95 latency. Review **Canary evidence** in Recovery, exercise the operator promotion or rollback controls and inspect deployment history in **Audit log**.

   ```bash
   python3 -m scripts.replay shift --count 350 --seed 74
   ```

5. Try the RAG workload and compare the two versioned prompt configurations in **LLM evaluations**.

   ```bash
   curl -fsS http://localhost:8000/v1/rag/query \
     -H 'Content-Type: application/json' \
     -d '{"question":"Where is the rollback decision recorded?","prompt_version":"v2"}'
   curl -fsS http://localhost:8000/v1/rag/evaluations
   ```

The default answer generator is an offline sentence selector. The Ollama profile runs a local generative model and reports provider token counts. Optional Langfuse export records prompt hashes, timing and generation metadata. The RAG evaluation report distinguishes retrieval recall, lexical grounding and task completion. [RAG setup and metric definitions](docs/rag.md)

## Workload integration

The **DriftSense reference workload** is a seeded binary classifier over two inputs, `signal` and `load`. To run a release drill with your own data, supply disjoint training and evaluation CSVs with those inputs and a binary label via `DRIFTSENSE_TRAIN_CSV` and `DRIFTSENSE_TEST_CSV`. Using a different feature contract or model architecture requires adapting the workload, validation and serving schema. [Workload adapter and CSV format](docs/driftsense.md)

## What runs where

| Component | Responsibility |
| --- | --- |
| FastAPI and PostgreSQL | Route inference, accept trusted labels, freeze evidence, lease training, enforce release gates and record an audit trail |
| MLflow | Track data fingerprints, configurations, model code, evaluation metrics, run IDs and registered immutable versions |
| Drift detector and Evidently | Measure feature/score distribution shifts, missing values and delayed-label accuracy. Generate a full Evidently report for a frozen incident |
| Worker or Airflow | Schedule detection and leased training with the automation credential |
| Next.js and TypeScript | Show registry, health, pipeline states, held-out comparisons, decisions and RAG evaluations. Submit explicit operator actions |
| Prometheus, Grafana, OpenTelemetry and Jaeger | Measure service and model behavior and correlate cross-process traces with requests and models |
| GitHub Actions and Kubernetes | Build/test/scan images, validate manifests, roll out immutable digests to staging and gate production deployment |
| Terraform | Provision an optional private OKE cluster and worker pool in an existing OCI network |

The [architecture diagrams](docs/architecture.md) show runtime dependencies, release transitions and the consistency model.

## Evaluate on a laptop

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt -r requirements-integrations.txt
python -m pytest -q
python -m scripts.incidents
```

The drill uses disposable SQLite databases, seeded inputs and test-only fault injection. It measures false alerts, shift detection, failed-model rejection, canary errors, elevated latency, rollback and time to restore the expected serving version. The fixture supplies both test identities and shortens canary gates to make the workflow repeatable. Live services use separate credentials and their configured thresholds.

[Measured incident results](docs/incidents.md) · [Raw measurements](docs/incidents-results.json) · [Verification scope](docs/verification.md)


## Operate and deploy

- [Local stack](docs/local-stack.md) — profiles, observability, Airflow scheduling and persistence.
- [Security](docs/security.md) — token scope, data exposure, network assumptions and production boundaries.
- [Operations](docs/operations.md) — interpret alerts, inspect failed cases, restore state and roll back a release.
- [Kubernetes and OKE](docs/deployment.md) — environment configuration, private runners, protected releases, image rollback and infrastructure prerequisites.

The MVP keeps training computation inside the API process, writes serving observations synchronously, and uses a single shared operator identity per environment. These choices make an end-to-end drill practical on one machine. Isolated training capacity, named reviewer identities, off-host backups and workload-specific calibration are deployment concerns. The audit table shares the database administrator's trust boundary.
