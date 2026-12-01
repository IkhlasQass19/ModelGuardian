# Operating ModelGuardian

Start with one PostgreSQL instance, MLflow, the FastAPI service and the polling worker. The API serves a compact versioned JSON model from the control database. It can continue serving an installed version through an MLflow outage. PostgreSQL remains on the critical path for model lookup, routing and recording each inference. The SQLite adapter supports isolated development and tests.

## What the operator decides

1. Read `GET /v1/status`. Identify the champion, incident, source window, evaluation counts and latest audit entries. The health section shows the latest champion window. `GET /v1/cases/{id}/evidence` with the operator credential generates an Evidently report for the incident window.
2. Inspect the held-out baseline **and** incident slice for the same challenger. Training uses the exact observation membership, order and labels available when detection ran. Labels submitted later affect later monitoring windows. A rejected candidate retains its registry entry, comparison and rejection reason.
3. Approve an `awaiting_approval` case to send a bounded share of ordinary inference requests to its challenger. Record a reason or change-ticket ID. Reject it if the comparison, label provenance or impact is unacceptable.
4. Inspect the case's `health`. Sample count, error rate, nearest-rank p95 in milliseconds, observed gate breaches and time since canary start drive eligibility. A second operator action promotes a healthy canary. An unhealthy canary with enough measured traffic rolls back in the transaction that records the triggering request. A small or quiet canary stays open until sufficient traffic arrives or a human rolls it back.
5. Check the resulting champion, previous version and audit record. Initial installation performs its own offline gates and bootstrap. Recovery from an installed version always passes through the release state machine.

A server-generated request ID determines the canary assignment. A 10% canary is probabilistic and can receive very few samples at low QPS. The diagnostic version-specific predict endpoint uses no canary evidence. In-flight requests may finish on the old version after a routing decision. A new request reads the committed route.

Use the dashboard decision dialog or the API. In Bash, set `OPERATOR_TOKEN` privately in the current shell and select an actual case ID from the status view. Supply the requested reason in the body.

```bash
api=http://127.0.0.1:8000
curl -fsS "$api/v1/status" | python3 -m json.tool
curl -fsS -X POST "$api/v1/cases/$case_id/rollback" \
  -H "Authorization: Bearer $OPERATOR_TOKEN" -H 'Content-Type: application/json' \
  --data '{"reason":"INC-42 candidate exceeds service latency target"}'
curl -fsS "$api/readyz"
```

`approve`, `reject`, `promote`, `retry` and `rollback` use the same URL pattern. A 409 means the state or evidence changed. Refresh status and reassess before submitting another action. Rollback can stop the active canary, or restore the base model of the current promoted release. To revert the current champion while a different canary is active, stop the canary first. A rollback invalidates pending work tied to the retired champion generation.

## Thresholds and scheduling

Use JSON objects in `RECOVERY_POLICY_JSON` and `MONITOR_THRESHOLDS_JSON` to override the following defaults. Keep values identical across API replicas. Each recovery case stores a copy of the release policy at creation. Changing deployment configuration applies the new policy to future cases. Record the configuration revision alongside the image digest when changing thresholds.

| Release option | Default | Gate |
| --- | ---: | --- |
| `min_eval_samples` | 50 | Minimum separately on baseline holdout and incident holdout |
| `min_accuracy`, `min_recall` | 0.75, 0.70 | Challenger classification quality on each required evaluation set |
| `max_accuracy_drop` | 0.01 | Largest absolute accuracy decrease allowed against champion on the same rows |
| `canary_percent` | 10 | Percentage assignment bucket for ordinary predictions |
| `min_canary_samples`, `min_canary_seconds` | 20, 30 | Recent real candidate requests and elapsed soak time required to promote |
| `evidence_window_seconds` | 900 | Sliding horizon for online evaluation, capped at the newest 1,000 samples or the configured sample minimum if larger |
| `max_canary_error_rate`, `max_canary_p95_ms` | 0.02, 250 | Maximum observed candidate failure fraction and measured execution latency |
| `lease_seconds` | 600 | Training lease duration before another worker can reclaim it |

| Monitoring option | Default | Meaning |
| --- | ---: | --- |
| `min_samples`, `min_labels` | 30, 20 | Minimum drift/quality evidence and returned-label evidence |
| `ks_threshold` | 0.25 | Two-sample KS distance threshold for a numeric feature or the model score |
| `max_missing_rate`, `min_accuracy` | 0.10, 0.80 | Missingness ceiling and delayed-label accuracy floor |

`MONITOR_WINDOW=400` and `MONITOR_LOOKBACK_HOURS=24` bound the champion window by count and age. The window hash includes request IDs and labels. Repeated evaluation reuses an incident, and overlapping nonterminal cases for one champion generation coalesce. Sampling bias, class imbalance and selective feedback can hide regressions. Recalibrate with held-out healthy and shifted windows, reviewing false alerts, detection lag and outcome coverage. Metrics collected before persistence exclude response delivery and telemetry-write latency. Measure client and ingress latency separately.

The polling worker calls monitor and train at `WORKER_INTERVAL_SECONDS=60` by default. The Airflow profile has a five-minute monitor DAG and a dataset-triggered training DAG. Choose one scheduler so the dashboards reflect one cadence. A lost worker lease can be reclaimed after its deadline. A failed attempt remains visible. Restore the dependency, verify the source dataset hash and use the operator `retry` action to requeue that failed case. The token on a reclaimed lease fences late results. MLflow publication and the control transaction span separate stores, so retries can leave extra MLflow runs or versions. Reconcile them by run ID, registered version, model digest and committed case before archival.

## On-call checks

| Symptom | Operator action |
| --- | --- |
| API unavailable or p95 rising | Check `/healthz`, `/readyz`, DB availability, disk and transaction lock wait. Inspect HTTP 5xx as well as inference counters. A failure before model selection can appear only in the HTTP metric. Locate a trace using the response request ID and stored trace ID. |
| Drift alert, no challenger | Check window counts, returned labels, worker connectivity and scheduler logs. Look for a queued/training case, its base generation, registry health and holdout changes. A failed quality gate has a recorded reason. |
| Canary failing | Read the case and audit. After a breach above the evidence floor, confirm `canary` cleared and predictions return the champion. For severe harm, low traffic, missing telemetry or network-wide errors, use manual rollback immediately. With the DB down, restore DB access before performing a model transition. |
| MLflow unavailable | Existing champion payloads remain usable from PostgreSQL. Fresh tracking/registration attempts may fail. Check MLflow readiness, its tracking database and artifact space, then requeue the failed incident. |
| Monitoring backend unavailable | The decision evidence resides in PostgreSQL. Prometheus, Grafana, Jaeger and Langfuse outages reduce visibility. Verify the collector endpoint, available disk, credentials and timestamps. Resume graph-based diagnosis after telemetry returns. |
| Bad API image or failed pod rollout | Inspect deployment rollout status, events and logs. Stop the release, restore the last tested image digest or compatible rollout revision, and check readiness plus a prediction. Use the model rollback control for a bad model version. Record separate time and outcome for each recovery. |

Prometheus includes API scrape failure, elevated inference error rate, p95 and drift rules. A successful scrape does not prove inference readiness. The packaged rules display in Prometheus. Wiring an Alertmanager receiver, external readiness probes, DB/disk saturation alerts, and deadlines for stuck canaries or queued incidents is deployment work. Set measurable targets before claiming an SLO. Compare detection-to-approved-recovery time with operator wait time, and distinguish post-release rollback latency from restore time after database loss.

The control row serializes all writes, including inference telemetry. This preserves decision ordering at modest volume. Measure throughput, lock waits, storage growth and tail latency before expanding traffic. Larger installations need a connection pool, partitioned telemetry, bounded asynchronous ingestion with idempotent event IDs, and a separately reconciled release controller. Preserve the evidence and decision transaction guarantees when making that change. SQLite belongs to a single local persistent filesystem. Use PostgreSQL across pods.

## Backup and restore drill

The `guardian` database contains the route, immutable-by-API model payloads, reference windows, observations, frozen case membership and audit. The `mlflow` database and artifact volume together hold tracking lineage and registered pyfunc artifacts. Optional Airflow history lives in the `airflow` database. Preserve the source revision or exact image digests, Compose settings, external dataset snapshots, corpus/prompt assets, optional evaluation file, and Airflow Fernet key through separate private storage. Verify file and model hashes. Point-in-time or asynchronous snapshots of different stores can disagree.

For a small local installation, take a coordinated offline backup during a maintenance window. Stop incoming inference, label writers, human actions, MLflow clients and schedulers. Let active training and requests finish before stopping the API and MLflow. The following Bash example assumes the stack was started from this checkout. Save archives on a protected filesystem outside the repository.

```bash
set -euo pipefail
umask 077
backup=$(mktemp -d "${TMPDIR:-/tmp}/guardian-backup.XXXXXX")
docker compose --profile airflow stop worker airflow-scheduler airflow-web
docker compose stop api mlflow
for name in guardian mlflow airflow; do
  docker compose exec -T db pg_dump -U postgres --format=custom --dbname="$name" > "$backup/$name.dump"
done
docker compose run --rm -T --no-deps --entrypoint tar mlflow \
  -C /var/lib/mlflow/artifacts -cf - . > "$backup/mlflow-artifacts.tar"
(cd "$backup" && shasum -a 256 *.dump mlflow-artifacts.tar > SHA256SUMS)
```

Restart only the source services and profiles previously in use. Copy the verified archive to durable encrypted storage. Record the cutoff in UTC, source revision, DB major version, champion ID, case state and serving artifact digest. A host temporary directory is suitable only as staging space.

Restore to a clean **second Docker host or context** using the recorded revision, compatible images and fresh project volumes. A second host also avoids conflicting local UI ports. Provision a separate `.env` privately. Restore the original Fernet key if restoring encrypted Airflow metadata. Point the workload paths at matching inputs. Keep writers and client access disabled. On the restore host, set `backup` to the transferred archive path and `EXPECTED_CHAMPION` to the recorded version. Run the following in Bash.

```bash
set -euo pipefail
(cd "$backup" && shasum -a 256 -c SHA256SUMS)
restore_project="guardian-drill-$(date -u +%Y%m%d%H%M%S)"
restore() { docker compose -p "$restore_project" "$@"; }
restore up -d --wait db
for pair in guardian:guardian mlflow:tracking airflow:scheduling; do
  name=${pair%:*}
  owner=${pair#*:}
  restore exec -T db pg_restore -U "$owner" --no-owner --no-privileges \
    --exit-on-error --single-transaction --dbname="$name" < "$backup/$name.dump"
done
restore run --rm -T --no-deps --entrypoint tar mlflow \
  -C /var/lib/mlflow/artifacts -xf - < "$backup/mlflow-artifacts.tar"
restore exec -T db psql -U guardian -d guardian -c 'SELECT generation,champion,previous,canary FROM mg_route'
actual=$(restore exec -T db psql -U guardian -d guardian -Atc 'SELECT champion FROM mg_route WHERE id=1')
test "$actual" = "${EXPECTED_CHAMPION:?set the recorded champion version}"
restore up -d --wait mlflow api
curl -fsS http://127.0.0.1:8000/readyz
```

After startup, inspect status and the existing audit head, use the protected diagnostic endpoint for a known input, and download the registered model version from the restored MLflow server. Verify the JSON digest and prediction against the pre-backup sample. Inspect pending leases, rollback targets and restored active canaries before resuming traffic. Exercise an actual rollback on the isolated copy when there is a compatible promoted release or open canary. Record the restored checkpoint time, any missing decisions, recovery duration and which artifacts were verified. An RTO or RPO requires repeated timed drills. The full Compose drill is a procedure supplied for execution in a Docker environment.

For continuous availability, use database-native continuous archiving alongside versioned artifact storage, synchronized retention and periodic isolated restores. Schema upgrades need versioned migration scripts and compatibility tests ahead of mixed-version rollouts. The initial repository creates tables on first startup. Its table initialization does not migrate an incompatible populated schema. [PostgreSQL logical backups](https://www.postgresql.org/docs/16/backup-dump.html) · [Continuous archiving and point-in-time recovery](https://www.postgresql.org/docs/16/continuous-archiving.html)

## Retention and data access

Compose configures a seven-day, 1 GB Prometheus retention ceiling. PostgreSQL observations, frozen sample links, audit history, model payloads and MLflow artifacts otherwise accumulate. The web view limits results to the newest 100 cases and 100 audit entries. Those display limits leave history in the database. Capacity-plan each store and use restricted encrypted backups. Define retention for ML features, labels, reference windows, training artifacts, traces and diagnostic logs based on approved use.

A purge must preserve the complete reporting window, delayed-label horizon, active incident membership, rollback lineage and audit requirements. Archived closed incidents still reference their source observations. Review foreign keys and archive the dependent records as a consistent unit before removal. Protect namespace and DB backups separately from application credentials. Validate a representative retrieved record, trace linkage and earlier model restore after each retention-policy change.
