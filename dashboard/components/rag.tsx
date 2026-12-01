import type { Evaluation, RagReport } from "@/lib/contracts";
import { ms, pct } from "./format";

type RagProps = {
  report: RagReport | null;
  error: string;
  retry?: () => void;
  busy?: boolean;
};

const metrics: { label: string; value: (run: Evaluation) => string | number }[] = [
  { label: "Task success", value: (run) => pct(run.task_success) },
  { label: "Retrieval recall @ 2", value: (run) => pct(run.recall_at_k) },
  { label: "Mean reciprocal rank", value: (run) => run.mrr?.toFixed(2) ?? "—" },
  { label: "Lexical groundedness", value: (run) => pct(run.groundedness) },
  { label: "Mean latency", value: (run) => ms(run.mean_latency_ms) },
  { label: "Cases evaluated", value: (run) => run.cases },
];

export function Rag({ report, error, retry, busy = false }: RagProps) {
  const runs = (report?.results ?? []).map((run) => ({
    key: JSON.stringify([run.backend, run.model, run.prompt_version]),
    run,
  }));

  return (
    <section className="zone" id="llm" aria-labelledby="rag-title">
      <div className="heading">
        <h2 id="rag-title">LLM evaluations</h2>
        {report && <span className="counter mono">Dataset · {report.dataset}</span>}
      </div>
      {error && (
        <div className="notice">
          <p role="status">
            <strong>
              {report ? "Showing the last evaluation report." : "Evaluation report unavailable."}
            </strong>{" "}
            {error}
          </p>
          {retry && (
            <button className="outline" type="button" disabled={busy} onClick={retry}>
              {busy ? "Refreshing…" : "Retry evaluations"}
            </button>
          )}
        </div>
      )}
      {runs.length > 0 ? (
        <div className="table-wrap panel" role="region" aria-label="Prompt comparison" tabIndex={0}>
          <table className="rag-table">
            <caption className="sr-only">Prompt and model results for {report?.dataset}</caption>
            <thead>
              <tr>
                <th scope="col">Metric</th>
                {runs.map(({ key, run }) => (
                  <th key={key} scope="col">
                    <b>Prompt {run.prompt_version}</b>
                    <small>
                      {run.backend} · {run.model}
                    </small>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {metrics.map((metric) => (
                <tr key={metric.label}>
                  <th scope="row">{metric.label}</th>
                  {runs.map(({ key, run }) => (
                    <td key={key}>{metric.value(run)}</td>
                  ))}
                </tr>
              ))}
              <tr>
                <th scope="row">Model tokens</th>
                {runs.map(({ key, run }) => (
                  <td key={key}>
                    {run.input_tokens} in / {run.output_tokens} out
                    <small>
                      {run.token_source === "provider" ? "Provider reported" : "Extractive model"}
                    </small>
                  </td>
                ))}
              </tr>
            </tbody>
          </table>
        </div>
      ) : (
        (report || !error) && (
          <div className="panel empty" role="status">
            {report ? "No evaluation runs recorded." : "Loading evaluation runs…"}
          </div>
        )
      )}
    </section>
  );
}
