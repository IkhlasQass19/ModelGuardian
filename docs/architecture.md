# Architecture

ModelGuardian manages two workloads. For tabular inference it stores a release decision, routes requests and measures the outcome of that decision. For RAG it runs a retrieval and answering service with versioned prompts, generation telemetry and a repeatable evaluation set. Prompt selection is explicit per request. The model release controller applies to the tabular workload.

## Runtime and trust boundaries

```mermaid
flowchart TD
  User["Inference client"] --> API["FastAPI service"]
  Reviewer["Reviewer"] --> UI["Next.js operator console"]
  UI --> API
  Jobs["Periodic worker or Airflow"] --> API
  API --> DB[("PostgreSQL control database")]
  API --> Track["MLflow tracking and registry"]
  Track --> Artifacts[("Model artifacts")]
  API --> RAG["RAG retrieval and answering"]
  RAG --> LLM["Optional Ollama"]
  RAG --> Lf["Optional Langfuse"]
  API --> Metrics["Prometheus"]
  Metrics --> Grafana["Grafana"]
  Jobs --> Collector["OTel collector"]
  API --> Collector
  Collector --> Jaeger["Jaeger"]
```

Prometheus scrapes the API. Arrows to metrics and tracing destinations describe telemetry flow. The default Compose network runs the API, worker, MLflow and PostgreSQL. Airflow, the operator interface and observability run under separate profiles. The collector, Prometheus and Grafana have provisioned configurations.

The model in the MLflow registry is a packaged PyFunc with a serving signature. Registering a model produces a run ID, model URI and registry version. The API serves the same validated JSON parameters from the control database. Each committed release points to an immutable payload with its MLflow identifiers and digest. Inference can continue through a tracking-server outage. A configured registry write must succeed for a new challenger to complete training. A process crash between registry publication and the control transaction can leave an unused registry version. Its existence cannot change routing.

## Controlled recovery

```mermaid
stateDiagram-v2
  [*] --> Queued: monitor threshold crossed
  Queued --> Training: lease claimed
  Training --> Failed: operational failure
  Failed --> Queued: operator retry
  Training --> Rejected: quality gate failed
  Training --> AwaitingApproval: both holdouts pass
  AwaitingApproval --> Rejected: reviewer rejects
  AwaitingApproval --> Canary: reviewer approves
  Canary --> RolledBack: SLO breach or operator action
  Canary --> Promoted: healthy evidence and operator decision
  Promoted --> RolledBack: operator restores predecessor
```

1. The monitor selects the current champion's recent, routed observations and compares them to its stored reference. A quality or distribution alert opens a case. The store freezes the generation, policy, observation membership and labels used for the decision.
2. The worker claims a time-limited training lease. It validates the baseline train and test sets against their recorded digest. A deterministic partition assigns each distinct incident feature tuple to either training or evaluation. Baseline training or holdout tuples are excluded from the incident additions.
3. The challenger and incumbent score the same original holdout and an independent incident slice. Each must meet the configured sample floor for evaluating a candidate. The candidate must satisfy absolute accuracy and recall and stay within the allowed accuracy regression on both cohorts. The frozen incident slice must have both classes. A deficient slice produces a rejected candidate with the reason recorded.
4. The operator reviews both comparisons and starts a bounded canary. A server-generated request ID and case-specific hash select traffic. Default exposure is 10%. Pinned-version diagnostic calls are operator-only and excluded from canary evidence.
5. Each canary attempt contributes error and model execution latency, including unsuccessful inference. With sufficient samples, a breach can restore the original route within the observation transaction. Promotion checks elapsed time, fresh sample count and observed SLOs again under the routing lock. A separate operator action switches the champion.
6. A post-promotion rollback requires the identified release to remain current. Rollback restores its versioned predecessor. Audit entries record actor, reason, case, time and supporting metrics.

## Consistency and availability

PostgreSQL serializes routing mutations and observation writes on one row per workload in this implementation. SQLite uses a write transaction for the same local invariant. Concurrent schedulers share a lease, and generation checks fence stale releases. An in-flight prediction can finish on a version that was valid when the request started. Recording it cannot reopen a closed canary.

The implementation targets a modest request rate and small models whose parameters fit in a database row. Fetching model payloads and synchronously committing observations adds latency and makes the database part of serving availability. Larger models would warrant immutable object storage, verified local artifact caching and an idempotent telemetry stream. Preserving evidence completeness would become part of the release protocol.

Model canaries and application image releases have different units. The first routes requests between registered model versions in a running API. The second deploys one scanned API/dashboard image pair to staging, checks rollout health, and uses the same digests for the protected production workflow. Review requirements and environment-specific secrets are configured on the GitHub repository.

[Deployment architecture](deployment.md) · [Control-plane operations](operations.md) · [Security boundaries](security.md)
