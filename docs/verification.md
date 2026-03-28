# Verification record

Checks were run on Linux on December 1, 2026. The original DriftSense code, a Docker daemon, an OCI tenancy and GitHub deployment environments were unavailable. The local results below use this repository's seeded workload.

| Scope | Observed result |
| --- | --- |
| Python application | 50 pytest tests and four subtests passed on Python 3.12.14 with MLflow, Evidently, Langfuse and a live PostgreSQL 16.2 test database. Four MLflow dataset-schema warnings concerned integer columns and missing values. Tests exercised nullable inference inputs. Ruff passed. |
| Recovery state | Concurrent PostgreSQL clients exercised initialization, incident deduplication, lease claims, competing promotion and rollback. An isolated PostgreSQL dump/restore preserved model payloads, frozen evidence and audit history. |
| MLflow | MLflow 3.18.0 ran as an HTTP server with PostgreSQL metadata and proxied artifacts. A registered PyFunc loaded by version produced the same probability as the serving implementation to a tolerance of 1e-12. A separate registry test reloaded two versions independently. |
| Data and model monitoring | Evidently produced a serializable drift report. The independent seeded benchmark flagged 12/12 shifted windows and 0/12 healthy windows. All four application-level incident drills reached their expected terminal states. |
| Dashboard | A clean npm install, typecheck, production build and four frontend tests passed. A Chromium session against a running Next.js server and FastAPI verified wrong-token rejection, canary approval, a 30-second observation period with 25 candidate requests, manual promotion and rollback. A 390-pixel viewport was also checked. |
| RAG | The extractive benchmark scored 8/11 task successes on prompt v1 and 11/11 on v2. Both ranked the expected passage first on all ten answerable cases. Real Langfuse and OpenTelemetry SDKs emitted redacted, correlated spans to loopback receivers. An Ollama-compatible HTTP fixture exercised provider token accounting. |
| Orchestration and observability | Docker Compose v2.39.4 rendered the full profile configuration. Airflow 2.11.1 imported and serialized both DAGs. Native DAG test executions sent real HTTP requests on a 240-observation shift, trained a registered challenger and left it awaiting approval. Prometheus 3.4.2 validated all four alert rules. Native service processes emitted two worker-to-API traces through the collector to Jaeger with matching parent/child IDs. |
| Deployment configuration | Actionlint checked both GitHub Actions workflows. Thirteen resources rendered from the Kubernetes overlays passed strict Kubernetes 1.32 schema validation. Digest substitution and the first-install bootstrap Job were checked separately. Terraform formatting and signed provider initialization passed. |
| Dependency advisories | pip-audit reported zero known advisories for 152 resolved runtime Python packages on each of Linux x86-64 Python 3.11 and 3.12. npm audit reported zero production advisories for the dashboard lockfile. These are point-in-time package checks. The CI image scanner includes operating-system packages. |

## Repeat the checks

From the repository root, use Python 3.11 or 3.12. On Linux, install the same runtime constraints used by the backend image and CI.

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install -c constraints-linux.txt -r requirements.txt -r requirements-integrations.txt -r requirements-dev.txt
ruff check guardian tests scripts
python -m pytest -q
python -m scripts.incidents
```

To exercise the PostgreSQL concurrency test, set `TEST_DATABASE_URL` to a disposable PostgreSQL database on which its test user can create and drop schemas. The test skips when the variable is absent. The other tests use temporary files, isolated services or loopback receivers. Development installs without optional integrations skip their library round trips.

For the frontend, use Node 24 and run the commands from `dashboard/`.

```bash
npm ci
npm run typecheck
npm test
npm run build
npm audit --omit=dev
```

## Remaining environment checks

The assembled containers, actual container image scans, GitHub environment reviewer enforcement, kind readiness-failure drill, and a live Kubernetes or OKE rollout require their target environments. Terraform provider-level validation was attempted locally and blocked when the sandbox denied the provider's Unix socket. No infrastructure was provisioned. The test suite exercised Langfuse SDK exports and Ollama-compatible traffic. An actual Langfuse server and inference using downloaded LLM weights remain deployment checks.

The [incident report](incidents.md) defines recovery-time clocks and denominators. The [local stack runbook](local-stack.md) gives commands for service-level checks. The [deployment guide](deployment.md) describes the checks that CI runs against Docker and a Kubernetes API server.
