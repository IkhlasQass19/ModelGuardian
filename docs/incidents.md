# Incident rehearsal and measurements

Run from the repository root with core and development requirements installed:

```bash
python -m scripts.incidents
python -m pytest -q tests/test_incidents.py
```

To archive a new measurement, pass `--output path/to/results.json`. The harness creates a separate temporary SQLite database per scenario, generates two distinct credentials, and runs the actual FastAPI application in a TestClient. The isolated environment excludes configured databases, tracking URIs, operator credentials and trace exporters. All predictions and label updates use HTTP handlers. Patching is limited to the candidate scorer during the two fault scenarios. The harness has no remote target option.

## Scenario design

| Scenario | Input and fault | Expected decision and verification |
| --- | --- | --- |
| Covariate shift | Add 1.2 to the normally distributed signal. Preserve the labeling function. | Measure feature and prediction drift, retain the champion through training, require operator approval, send live canary requests, promote after healthy evidence, then verify an operator rollback on another routed request. |
| Reversed labels | Flip every binary outcome after producing otherwise stable features. | Detect performance degradation using delayed labels, reject the candidate on holdout metrics, check HTTP 409 for an attempted approval and confirm the serving version. |
| Failing deployment | Train and approve the covariate-shift challenger, then raise a scoring exception for every live request routed to that challenger. | Observe HTTP 503s and an error-rate breach. Verify controller rollback, a blocked promotion and a successful request on the original champion. |
| Elevated latency | Sleep 300 ms for each request routed to the candidate. | Measure the scorer delay using the service latency timer. Verify a p95 breach above 250 ms, controller rollback and restored routing. |

All scenarios use a 240-row incident window with seed 101. An independent frozen base holdout and an incident-specific held-out slice are scored against the same candidate and champion. A scripted rehearsal operator calls the authenticated decision endpoint to represent a human approval. The automation identity is denied that permission. The harness also attempts an early promotion against inadequate canary evidence and requires HTTP 409. Production promotion is never performed by a rehearsal script against a running environment.

The rehearsal changes three canary policy settings so repeated local runs finish quickly. It routes 35% of requests to the canary, needs six candidate observations and uses a zero-second minimum soak. The default production-oriented policy in `guardian/control.py` requires a longer soak and additional observations. Request IDs remain randomly generated server-side, so the count of champion requests between candidate requests varies.

## Recorded results

[Raw measured output](incidents-results.json) contains the audit actors, terminal decisions, model scores, route checks, timings and measured service p95 for each scenario. Times are process-local measurements on the machine that ran the harness.

| Indicator | Evidence from the archived run |
| --- | --- |
| Shift sensitivity | 12/12 shifted windows detected |
| False alerts | 0/12 healthy windows triggered feature or prediction drift |
| Deployment success | 1/3 approved canaries reached promotion. One of those three was healthy; the other two had injected faults. |
| Rollback behavior | 2/2 faulted canaries automatically restored champion traffic. A separate operator action restored the previous version after a successful promotion. |
| Quality gate | The reversed-label case was rejected before the canary stage. |

For detector measurements, each seed from 150 through 161 generates a pair of windows using the same random draws. One window is unchanged and one adds 1.2 to the feature. Data or prediction drift is counted as detection. The sample sizes, simple shifts, balanced binary base workload and fixed threshold limit the conclusions one can draw from the 24 windows.

`ingestion_to_detection_s` measures from submitting the first prediction through receiving the alert, including all label writes. `detection_to_terminal_s` measures from receiving that alert through retraining, any fixture decisions, terminal state and the first verified route. `fault_to_restoration_s` measures from the first candidate scoring failure or injected delay through confirmation of restored routing. Retrieval of a fresh response demonstrates the active version. These timings exclude real human review, a deployed scheduler interval, network hops, pod startup and changes to cloud capacity. Repeat the exercise on representative traffic before choosing operational targets.

For a deployment-controller exercise, run `bash scripts/drill-k8s-rollout.sh` with Docker, kind, kubectl and jq available. The drill creates a disposable cluster, introduces a failing readiness probe, verifies that a healthy replica continues serving and undoes the deployment. Its result is emitted as JSON when the rollout is actually exercised. The archived measurements above cover application-level canaries.
