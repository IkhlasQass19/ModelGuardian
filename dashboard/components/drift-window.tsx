import type { Drift } from "@/lib/contracts";
import { human, pct } from "./format";
import { Glyph } from "./visuals";

export function DriftWindow({ report, unavailable }: { report?: Drift; unavailable: string }) {
  const signals = Object.entries(report?.metrics.ks ?? {});
  const complete = signals.length > 0 && signals.every(([, v]) => v != null);
  return (
    <section className="panel summary-card" aria-labelledby="drift-heading">
      <div className="card-heading">
        <h2 id="drift-heading">Drift monitor</h2>
        <Glyph name="signal" />
      </div>
      {report ? (
        <>
          <div className="drift-meta">
            <span className={`badge ${report.alert ? "amber" : complete ? "green" : "neutral"}`}>
              {report.alert
                ? "Threshold breach"
                : complete
                  ? "Within thresholds"
                  : "Awaiting evidence"}
            </span>
            <span>{report.metrics.n} observations</span>
          </div>
          <div className="signal-labels">
            <span>Signal / KS distance</span>
            <span>Missing rate</span>
          </div>
          <div className="signals">
            {signals.map(([key, value]) => (
              <div className="signal-row" key={key}>
                <div className="signal-name">{key}</div>
                <div className="signal-track" aria-hidden="true">
                  <i
                    style={{ width: `${100 * (value ?? 0)}%` }}
                    className={
                      value != null && value > report.thresholds.ks_threshold ? "breach" : ""
                    }
                  />
                  <b style={{ left: `${100 * report.thresholds.ks_threshold}%` }} />
                </div>
                <strong>{value?.toFixed(3) ?? "—"}</strong>
                <small>{pct(report.metrics.missing_rate[key])}</small>
              </div>
            ))}
          </div>
          <div className="drift-legend">
            KS threshold {report.thresholds.ks_threshold} · {report.metrics.reference_n} reference
            rows · {report.metrics.invalid_rows} invalid rows
          </div>
          {report.reasons.length > 0 && (
            <ul className="reasons">
              {report.reasons.map((item) => (
                <li key={item}>{human(item)}</li>
              ))}
            </ul>
          )}
        </>
      ) : (
        <div className="quiet-state">
          <span className="quiet-icon">
            <Glyph name="signal" size={26} />
          </span>
          <b>Awaiting drift measurements</b>
          <p>{unavailable}</p>
        </div>
      )}
    </section>
  );
}
