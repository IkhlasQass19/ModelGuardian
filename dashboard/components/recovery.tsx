import { useState } from "react";
import {
  decisions,
  type Decision,
  type RecoveryCase,
  type Snapshot,
  type Scores,
} from "@/lib/contracts";
import { actionNames } from "./decision-dialog";
import { count, human, ms, pct, time, tone } from "./format";

export function Badge({ value }: { value: string }) {
  return <span className={`badge ${tone(value)}`}>{human(value)}</span>;
}

function Comparison({ record }: { record: RecoveryCase }) {
  const evaluation = record.evaluation;
  if (!evaluation || evaluation.challenger_accuracy == null) {
    return <p className="muted">No holdout scores have been recorded for this case.</p>;
  }
  const windows: [string, Scores][] = [["Baseline", evaluation]];
  if (evaluation.slices?.incident) windows.push(["Incident", evaluation.slices.incident]);
  return (
    <div className="gate-card">
      <div className="table-wrap">
        <table>
          <caption className="sr-only">Champion and challenger scores on each holdout</caption>
          <thead>
            <tr>
              <th scope="col">Holdout</th>
              <th scope="col">Samples</th>
              <th scope="col">Champion accuracy</th>
              <th scope="col">Challenger accuracy</th>
              <th scope="col">Challenger recall</th>
            </tr>
          </thead>
          <tbody>
            {windows.map(([name, score]) => {
              const delta =
                score.challenger_accuracy != null && score.champion_accuracy != null
                  ? Math.round((score.challenger_accuracy - score.champion_accuracy) * 1000) / 10
                  : null;
              return (
                <tr key={name}>
                  <td>
                    <b>{name}</b>
                    {score.reason && (
                      <small>
                        {score.reason}
                        {score.observed != null && ` (${score.observed} observed)`}
                      </small>
                    )}
                  </td>
                  <td>{score.n_samples ?? "—"}</td>
                  <td>{pct(score.champion_accuracy)}</td>
                  <td>
                    <b>{pct(score.challenger_accuracy)}</b>
                    {delta !== null && (
                      <small>
                        {delta === 0 ? "No change" : `${delta > 0 ? "+" : ""}${delta} pp`}
                      </small>
                    )}
                  </td>
                  <td>{pct(score.challenger_recall)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {record.policy && (
        <small className="gate-limits">
          Each holdout requires {record.policy.min_eval_samples} samples,{" "}
          {pct(record.policy.min_accuracy)} accuracy and {pct(record.policy.min_recall)} recall.
          Accuracy may drop by up to {Number((record.policy.max_accuracy_drop * 100).toFixed(2))}{" "}
          percentage points.
        </small>
      )}
    </div>
  );
}

function CanaryEvidence({ record }: { record: RecoveryCase }) {
  const health = record.health;
  if (!health) return null;
  const policy = record.policy;
  return (
    <>
      <h4>{record.status === "canary" ? "Canary evidence" : "Final canary evidence"}</h4>
      <dl className="facts">
        <div>
          <dt>Samples</dt>
          <dd>
            {health.samples}
            {policy && <small>Minimum {policy.min_canary_samples}</small>}
          </dd>
        </div>
        <div>
          <dt>Elapsed</dt>
          <dd>
            {Math.floor(health.elapsed_seconds)} s
            {policy && <small>Minimum {policy.min_canary_seconds} s</small>}
          </dd>
        </div>
        <div>
          <dt>p95 latency</dt>
          <dd>
            {ms(health.p95_ms)}
            {policy && <small>Limit {ms(policy.max_canary_p95_ms)}</small>}
          </dd>
        </div>
        <div>
          <dt>Error rate</dt>
          <dd>
            {pct(health.error_rate)}
            {policy && <small>Limit {pct(policy.max_canary_error_rate)}</small>}
          </dd>
        </div>
      </dl>
      {record.status === "canary" && (
        <p className="muted">
          {health.eligible
            ? "Canary meets the criteria for promotion."
            : "Promotion is waiting on the canary criteria above."}
        </p>
      )}
    </>
  );
}

export function Recovery({
  snapshot,
  stale,
  action,
}: {
  snapshot: Snapshot;
  stale: boolean;
  action: (action: Decision, record: RecoveryCase) => void;
}) {
  const [selectedId, select] = useState("");
  const record = snapshot.cases.find((item) => item.id === selectedId) ?? snapshot.cases[0];
  const choices = record ? decisions(record, snapshot) : [];
  return (
    <section id="recovery" className="zone" aria-labelledby="recovery-heading">
      <div className="heading">
        <h2 id="recovery-heading">Recovery queue</h2>
        <span className="counter">{count(snapshot.cases.length, "case")}</span>
      </div>
      {!record ? (
        <div className="empty panel">
          <span className="empty-mark" aria-hidden="true">
            <svg
              width="24"
              height="24"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="m3 14 3-8h12l3 8v4a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z" />
              <path d="M3 14h5l1.5 2h5l1.5-2h5" />
            </svg>
          </span>
          <div>
            <h3>No recovery cases</h3>
            <p>Cases appear here when monitoring detects a threshold breach.</p>
          </div>
        </div>
      ) : (
        <div className="recovery panel">
          <div className="case-list" role="group" aria-label="Recovery cases">
            {snapshot.cases.map((item) => (
              <button
                key={item.id}
                type="button"
                aria-pressed={record.id === item.id}
                aria-controls="case-evidence"
                onClick={() => select(item.id)}
              >
                <b>{item.candidate_version ?? item.base_version}</b>
                <span className="case-id">{item.id}</span>
                <span className="case-foot">
                  <Badge value={item.status} />
                  <time dateTime={item.updated_at} title="Updated · UTC">
                    {time(item.updated_at)}
                  </time>
                </span>
              </button>
            ))}
          </div>
          <article
            key={record.id}
            id="case-evidence"
            className="case-detail"
            aria-labelledby="selected-case"
          >
            <div className="case-title">
              <div>
                <h3 id="selected-case">{record.candidate_version ?? "Retraining case"}</h3>
                <span className="case-id">{record.id}</span>
              </div>
              <Badge value={record.status} />
            </div>
            <dl className="facts">
              <div>
                <dt>Baseline model</dt>
                <dd>{record.base_version}</dd>
              </div>
              <div>
                <dt>Last transition · UTC</dt>
                <dd>
                  <time dateTime={record.updated_at}>{time(record.updated_at)}</time>
                </dd>
              </div>
              {record.approved_by && (
                <div>
                  <dt>Approved by</dt>
                  <dd>{record.approved_by}</dd>
                </div>
              )}
            </dl>
            {record.reason && (
              <p className="record-reason">
                <b>Latest decision</b> {record.reason}
              </p>
            )}
            <h4>Monitoring signals</h4>
            {record.report?.reasons?.length ? (
              <ul className="reasons">
                {record.report.reasons.map((reason) => (
                  <li key={reason}>{human(reason)}</li>
                ))}
              </ul>
            ) : (
              <p className="muted">No alert reasons recorded.</p>
            )}
            {record.report?.metrics && Object.keys(record.report.metrics).length > 0 && (
              <details>
                <summary>View drift and quality measurements</summary>
                <pre>{JSON.stringify(record.report.metrics, null, 2)}</pre>
              </details>
            )}
            <h4>Holdout evaluation</h4>
            <Comparison record={record} />
            <CanaryEvidence record={record} />
            {choices.length > 0 && (
              <div className="decision-row">
                {choices.map((choice) => (
                  <button
                    key={choice}
                    type="button"
                    className={
                      choice === "rollback"
                        ? "warning-button"
                        : choice === "reject"
                          ? "outline"
                          : "primary"
                    }
                    disabled={stale}
                    onClick={() => action(choice, record)}
                  >
                    {actionNames[choice]}
                  </button>
                ))}
              </div>
            )}
          </article>
        </div>
      )}
    </section>
  );
}
