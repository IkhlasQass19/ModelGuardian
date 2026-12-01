# ModelGuardian technical interview questions

These 50 questions explore ModelGuardian's architecture, implementation tradeoffs, and production readiness. For each answer, trace the relevant code, explain the current guarantees, and discuss how a proposed change would affect correctness, availability, latency, and operability. Scenarios that ask you to design an extension describe proposed work.

## Architecture and service boundaries

Start with [architecture](architecture.md), [Compose services](../compose.yaml), [application service](../guardian/service.py), and [tracking integration](../guardian/tracking.py).

1. Trace an ordinary prediction from the HTTP request through model selection, inference, observation persistence, and response delivery. Which dependencies are on the critical path, and which failure points can prevent a successful response?
2. Why does PostgreSQL hold the authoritative serving route and compact model payload while MLflow holds tracking and registry lineage? What consistency and availability tradeoffs would follow from serving directly from the registry?
3. What behavior should clients and operators expect during an MLflow outage compared with a PostgreSQL outage? Explain why serving availability and the ability to register a challenger have different dependency requirements.
4. Training currently executes inside the API process. How would you move computation to dedicated workers while preserving frozen inputs, lease ownership, quality gates, and explicit release approval?
5. Why does the API serve validated JSON model parameters rather than load an arbitrary serialized model for each request? How would you extend the design to large models while verifying artifact integrity and controlling deserialization risk?
6. How do a model canary and an application image rollout differ in their unit of change, evidence, approval, and rollback? Describe a failure that requires one type of rollback and would not be fixed by the other.
7. What changes would be required to support several independently managed workloads when routing writes currently serialize on a single control row? Consider schema design, lock scope, API contracts, and tenant isolation.
8. The polling worker and Airflow both invoke automation endpoints. What are the operational tradeoffs between them, and what happens if both schedulers run against the same deployment?
9. Why is the Next.js console implemented with server-side routes that forward to FastAPI? Compare this with direct browser access to the API in terms of network exposure, authentication, deployment configuration, and failure handling.
10. Which guarantees would you preserve first when evolving this laptop-oriented stack into a shared production platform? Propose a sequence of architectural changes and explain how you would measure whether each change improved the system.

## Transactions and concurrent recovery

Start with the [control store](../guardian/control.py), [service orchestration](../guardian/service.py), [control tests](../tests/test_control.py), and [PostgreSQL tests](../tests/test_control_postgres.py).

11. What invariant does locking `mg_route` with `SELECT ... FOR UPDATE` protect? Walk through two API replicas attempting conflicting release decisions and identify where their operations are ordered.
12. Why do PostgreSQL read transactions use repeatable-read isolation while SQLite writes use `BEGIN IMMEDIATE`? Which concurrency behaviors must be checked against PostgreSQL rather than inferred from SQLite tests?
13. Why does a recovery case retain a champion generation in addition to a base model version? Construct a rollback scenario in which checking only the model version would incorrectly accept stale work.
14. How do lease expiry and the randomly generated claim token prevent a slow training attempt from committing after another worker reclaims its case? What must happen if training routinely exceeds the lease duration?
15. What can happen if a process crashes after publishing a challenger to MLflow but before committing its result to the control database? Design a reconciliation procedure that distinguishes unused artifacts from committed release lineage.
16. How do the monitoring window hash and coalescing of nonterminal cases limit duplicate recovery work? Which changes to observations or labels should create a different window identity?
17. Why does detection freeze observation membership, order, and labels for a case? Explain how accepting newly arrived labels into an existing training run would affect reproducibility and approval evidence.
18. A prediction begins on a canary, but the operator rolls that canary back before the observation is recorded. How should the late observation be handled without reopening the release or losing the request history?
19. Promotion rechecks elapsed time, sample freshness, and service metrics while holding the routing lock. What race would remain if those checks ran only in the dashboard or before opening the write transaction?
20. The database commits a release decision, but the response is lost and the operator retries. What behavior does the current state machine provide, and how would you add idempotency keys that distinguish a replay from a conflicting decision?

## Monitoring and model evaluation

Start with [monitoring](../guardian/monitoring.py), [workload implementation](../guardian/workload.py), [training orchestration](../guardian/service.py), and [operating thresholds](operations.md).

21. What different failure modes do feature drift, score drift, missingness, and delayed-label accuracy detect? Give a scenario in which each signal could change while actual model usefulness remains stable.
22. How would you calibrate the KS distance threshold and minimum sample requirements for a real workload? Explain the effects of repeated monitoring, correlated features, seasonality, and low traffic on false alerts and detection delay.
23. Why must a challenger pass both the original holdout and a separate incident holdout, with absolute quality floors and a limit on regression against the champion? What can each gate catch that the others miss?
24. Incident examples are partitioned by a deterministic hash of distinct feature tuples, and tuples already present in the baseline data are excluded. What leakage does this prevent, and what leakage could remain when rows belong to the same user or time series?
25. Why can a case be rejected for too few incident evaluation examples or a missing class even when training succeeds? How would you collect more evidence without weakening the evaluation contract?
26. How can selective or delayed labels bias monitoring, incident training, and evaluation? Propose a label collection strategy and explain how you would assess whether the observed labels represent serving traffic.
27. Canary assignment hashes a server-generated request ID together with the case ID. What properties does this provide, and how would the design change if a product required stable assignment by user or account?
28. Why are operator-only predictions pinned to a model version excluded from canary evidence? What other traffic sources could bias online gates if they were counted as ordinary serving requests?
29. What statistical limitations arise from estimating error rate and nearest-rank p95 latency from a small canary sample? How would you balance exposure risk, minimum sample size, soak time, and an urgent manual rollback?
30. What do the frozen source hashes, training seed, model digest, code metadata, and MLflow identifiers each contribute to reproducibility? Which additional controls would be needed for nondeterministic GPU training or externally supplied datasets?

## API security and RAG implementation

Start with [API handlers](../guardian/api.py), [dashboard upstream handling](../dashboard/lib/upstream.ts), [security boundaries](security.md), [RAG implementation](../guardian/rag.py), and [RAG metrics](rag.md).

31. How are operator and automation privileges separated, and why is permission to submit labels a powerful capability even without release approval rights? Describe how compromised labels could influence a later human decision.
32. What guarantees does a shared operator bearer token provide, and which identity guarantees does it lack? Design individual reviewer authentication and server-side enforcement of independent canary and promotion approvals.
33. Which anonymous routes reveal operational metadata or consume durable storage and compute? How would you introduce authentication, request quotas, and authorization without breaking monitoring probes or trusted inference clients?
34. The dashboard restricts forwarded actions, validates case IDs and reasons, requires a bearer token, rejects cross-site submissions, and disables response caching. What threat does each control address, and which checks must still be enforced by FastAPI?
35. The dashboard upstream timeout is 20 seconds, while the Ollama client permits a 45-second generation call. How would you establish timeout and cancellation budgets across clients, proxies, API handlers, and generation backends?
36. Why does the default RAG workload use BM25 and an extractive answer generator? Under what evidence would you introduce embeddings, reranking, or generative answering, and how would you compare quality, cost, and latency?
37. Why can lexical groundedness and required-phrase task checks reward an incorrect answer or penalize a correct paraphrase? Design an evaluation set that tests factual accuracy, unsupported questions, citations, and retrieval failures.
38. A prompt version and hash identify the template, but an Ollama model tag can move. What inputs and artifact identities would you record to reproduce an evaluation across corpus, retrieval, model, and runtime changes?
39. How do abstention before generation, bounded output, configured backend destinations, and the absence of tool access constrain RAG risk? What additional defenses would you introduce if the corpus became untrusted or contained tenant-specific data?
40. The Ollama concurrency limit applies per API process. How would multiple replicas change total generation load, and how would you implement global capacity limits, fair access, backpressure, and useful overload responses?

## Production deployment and operations

Start with [deployment](deployment.md), [operations](operations.md), [Kubernetes API configuration](../deploy/k8s/base/api.yaml), [telemetry](../guardian/telemetry.py), and [verification scope](verification.md).

41. How do liveness and readiness differ for this API, and why does readiness depend on an installed champion? Explain how probe choice and rolling-update settings affect availability during slow initialization and dependency failures.
42. The store initializes tables on startup but does not migrate incompatible populated schemas. How would you introduce versioned migrations and compatible schema evolution while old and new API replicas overlap during deployment?
43. What evidence should a production release pipeline require beyond unit tests? Explain the distinct value of PostgreSQL concurrency tests, Compose startup checks, image scanning, server-side manifest validation, and an actual failed-rollout drill.
44. How do immutable image digests, independent deployment approval, and promotion of the same artifacts from staging improve release integrity? Which configuration, secret, and database changes could still make production behave differently?
45. Synchronous observation writes share the routing lock with release decisions. How would you load-test the resulting bottleneck, and how could asynchronous ingestion preserve event identity, evidence completeness, and safe promotion decisions?
46. The prediction latency measurement ends before observation persistence and response delivery. How would you define and instrument separate model, API, ingress, and client latency objectives, including failures before model selection?
47. How would you trace a failed recovery from the scheduler through the API, database state, MLflow run, and model artifact? Which identifiers belong in logs and traces, and which would create excessive Prometheus label cardinality?
48. Design a coordinated backup and isolated restore drill for the control database, MLflow metadata, artifacts, configuration, and dataset snapshots. How would you detect a restored route whose required artifact or audit evidence is missing, and measure recovery time and data loss?
49. Observations, frozen incident membership, audit entries, and rollback lineage have different retention needs. How would you archive or purge data while preserving delayed-label processing, active cases, reproducible evaluation, and valid rollback targets?
50. A production canary has very little traffic, the observability stack is down, and users report severe failures. Walk through your response, including how you would inspect authoritative state, choose a rollback action, handle database unavailability, and verify recovery from the client perspective.
