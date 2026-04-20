# 2027 roadmap

## ModelGuardian · March–April 2027

The controller already uses two offline holdouts, operator approval and automatic rollback. Its named DriftSense reference workload uses a seeded two-feature binary fixture. A real replay integration and failure-recovery evidence would extend the existing drills. [Workload adapter](https://github.com/IkhlasQass19/ModelGuardian/blob/main/docs/driftsense.md) · [Incident results](https://github.com/IkhlasQass19/ModelGuardian/blob/main/docs/incidents.md)

- **March.** Adapt the DriftSense replay export into labeled scoring windows, preserving engine-level split boundaries and delayed-label timing. Record data and model hashes with each offline gate. Add a Postgres integration test for duplicate events and worker restart during an in-flight release.
- **April.** Show the replay source, evaluation windows and decision timeline in the console. Script a healthy canary and separate latency and error rollback drills. Capture p95, time to restore service and serving version before and after each drill.
- **Release gate.** A documented local command exercises candidate rejection, an operator-approved canary and rollback. A post-rollback request confirms the original model version, and rerunning the same incident preserves consistent state.

[Full 2027 portfolio calendar](https://github.com/IkhlasQass19/IkhlasQass19/blob/main/ROADMAP.md)

After the release, review issues, CI failures, and dependency updates monthly. Re-run the demo or benchmark smoke test each quarter.
