"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { Decision, RagReport, RecoveryCase, Snapshot } from "@/lib/contracts";
import { DecisionDialog } from "./decision-dialog";
import { count, human, ms, pct, time } from "./format";
import { DriftWindow } from "./drift-window";
import { Rag } from "./rag";
import { Badge, Recovery } from "./recovery";

import { Contours, Glyph, type GlyphName } from "./visuals";
import { demoSnapshot, demoReport } from "@/lib/demo";

function useResource<T>(url: string, intervalMs: number, validate: (data: T) => boolean) {
  const [snapshot, setSnapshot] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);
  const [lastUpdate, setLastUpdate] = useState("");
  const seq = useRef(0);
  const refresh = useCallback(async () => {
    const key = ++seq.current;
    setBusy(true);
    try {
      const response = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(25000) });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = (await response.json()) as T;
      if (!validate(data)) throw new Error("unexpected API response");
      if (seq.current === key) {
        setSnapshot(data);
        setError("");
        setLastUpdate(new Date().toISOString());
      }
    } catch (err) {
      if (seq.current === key)
        setError(`Refresh failed (${err instanceof Error ? err.message : "connection lost"}).`);
    } finally {
      if (seq.current === key) setBusy(false);
    }
  }, [url, validate]);
  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => {
      if (!document.hidden) void refresh();
    }, intervalMs);
    return () => {
      ++seq.current;
      window.clearInterval(timer);
    };
  }, [refresh, intervalMs]);
  return { snapshot, error, busy, lastUpdate, refresh };
}

const validSnapshot = (s: Snapshot) =>
  Boolean(s?.health && Array.isArray(s.cases) && Array.isArray(s.models) && Array.isArray(s.audit));
const validRag = (r: RagReport) =>
  Boolean(r && typeof r.dataset === "string" && Array.isArray(r.results));
const menu = [
  ["overview", "Overview"],
  ["recovery", "Recovery"],
  ["registry", "Model registry"],
  ["llm", "LLM evaluations"],
  ["audit", "Audit log"],
] as const;
type View = (typeof menu)[number][0];

function Registry({ snapshot, fallback }: { snapshot: Snapshot | null; fallback: string }) {
  const candidate = snapshot?.cases.find((c) => c.id === snapshot.canary)?.candidate_version;
  return (
    <section className="zone">
      <div className="heading">
        <h2>Registered versions</h2>
        {snapshot && <span className="counter">{count(snapshot.models.length, "version")}</span>}
      </div>
      {snapshot?.models.length ? (
        <div className="table-wrap panel" role="region" aria-label="Model versions" tabIndex={0}>
          <table>
            <thead>
              <tr>
                <th>Version</th>
                <th>Deployment role</th>
                <th>Registered · UTC</th>
              </tr>
            </thead>
            <tbody>
              {snapshot.models.map((m) => {
                const role =
                  m.version === snapshot.champion
                    ? "Champion"
                    : m.version === candidate
                      ? "Canary"
                      : m.version === snapshot.previous
                        ? "Previous"
                        : "Registered";
                return (
                  <tr key={m.version}>
                    <td className="mono">{m.version}</td>
                    <td>
                      <span
                        className={`badge ${role === "Champion" ? "green" : role === "Canary" ? "blue" : "neutral"}`}
                      >
                        {role}
                      </span>
                    </td>
                    <td>{time(m.created_at)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="panel empty">{snapshot ? "No models have been registered." : fallback}</div>
      )}
      {snapshot?.tracking?.run_id && (
        <dl className="facts panel lineage">
          <div>
            <dt>Champion MLflow artifact</dt>
            <dd>{snapshot.tracking.model_uri}</dd>
          </div>
          <div>
            <dt>Experiment run</dt>
            <dd>{snapshot.tracking.run_id}</dd>
          </div>
        </dl>
      )}
    </section>
  );
}

function Audit({ snapshot, fallback }: { snapshot: Snapshot | null; fallback: string }) {
  return (
    <section className="zone">
      <div className="heading">
        <h2>Deployment history</h2>
        {snapshot && <span className="counter">{count(snapshot.audit.length, "event")}</span>}
      </div>
      {snapshot?.audit.length ? (
        <div
          className="panel table-wrap"
          role="region"
          aria-label="Deployment history"
          tabIndex={0}
        >
          <table>
            <thead>
              <tr>
                <th>Time · UTC</th>
                <th>Event</th>
                <th>Actor</th>
                <th>Decision reason</th>
              </tr>
            </thead>
            <tbody>
              {snapshot.audit.map((e) => (
                <tr key={e.id}>
                  <td>{time(e.created_at)}</td>
                  <td>
                    <b className="event">{human(e.action)}</b>
                    {e.case_id && <small className="mono">{e.case_id}</small>}
                  </td>
                  <td>{e.actor}</td>
                  <td>{e.reason || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="panel empty">
          {snapshot ? "Release decisions and recovery events will appear here." : fallback}
        </div>
      )}
    </section>
  );
}

function Overview({ snapshot, fallback }: { snapshot: Snapshot | null; fallback: string }) {
  const health = snapshot?.health;
  const metrics: { label: string; value: string; hint: string; icon: GlyphName }[] = [
    {
      label: "Serving champion",
      value: snapshot?.champion ?? "—",
      hint: "Active model version",
      icon: "registry",
    },
    {
      label: "Inference latency",
      value: ms(health?.p95_ms),
      hint: "95th percentile",
      icon: "latency",
    },
    {
      label: "Serving errors",
      value: pct(health?.error_rate),
      hint: health ? count(health.sample_count, "recent request") : "Recent requests",
      icon: "errors",
    },
    {
      label: "Observed accuracy",
      value: pct(health?.accuracy),
      hint: health ? count(health.labeled_count, "labeled request") : "Labeled requests",
      icon: "accuracy",
    },
  ];
  return (
    <>
      <div className="metrics">
        {metrics.map((m) => (
          <div className="panel metric" key={m.label}>
            <div className="metric-label">
              <span className={`metric-icon ${m.icon}`}>
                <Glyph name={m.icon} size={17} />
              </span>
              {m.label}
            </div>
            <strong>{m.value}</strong>
            <small>{m.hint}</small>
          </div>
        ))}
      </div>
      <div className="overview-grid">
        <DriftWindow
          report={health?.drift}
          unavailable={
            snapshot ? "Measurements appear after the monitor evaluates serving traffic." : fallback
          }
        />
        <section className="panel summary-card">
          <div className="card-heading">
            <h2>Recovery queue</h2>
            <a className="text-link" href="#recovery">
              View queue <Glyph name="arrow" size={14} />
            </a>
          </div>
          {snapshot?.cases.length ? (
            <ul className="case-preview">
              {snapshot.cases.slice(0, 3).map((c) => (
                <li key={c.id}>
                  <span className="case-glyph">
                    <Glyph name="recovery" />
                  </span>
                  <div>
                    <b>{c.candidate_version ?? c.base_version}</b>
                    <small>{time(c.updated_at)} UTC</small>
                  </div>
                  <Badge value={c.status} />
                </li>
              ))}
            </ul>
          ) : (
            <div className="quiet-state">
              <span className="quiet-icon">
                <Glyph name="recovery" size={26} />
              </span>
              <b>{snapshot ? "No recovery cases" : "Awaiting recovery cases"}</b>
              <p>
                {snapshot ? "Cases appear when monitoring detects a threshold breach." : fallback}
              </p>
            </div>
          )}
        </section>
      </div>
      {snapshot && (
        <section className="panel summary-card recent">
          <div className="card-heading">
            <h2>Recent activity</h2>
            <a className="text-link" href="#audit">
              View audit log <Glyph name="arrow" size={14} />
            </a>
          </div>
          {snapshot.audit.length ? (
            <ul>
              {snapshot.audit.slice(0, 3).map((e) => (
                <li key={e.id}>
                  <span className="event">{human(e.action)}</span>
                  <span>{e.reason}</span>
                  <time dateTime={e.created_at}>{time(e.created_at)} UTC</time>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted">No deployment events recorded yet.</p>
          )}
        </section>
      )}
    </>
  );
}

const shortNav: Record<View, string> = {
  overview: "Overview",
  recovery: "Recovery",
  registry: "Registry",
  llm: "LLM evals",
  audit: "Audit log",
};

const pageDetails: Record<View, [string, string]> = {
  overview: ["Reliability overview", "Model health, drift signals and recovery decisions."],
  recovery: ["Model recovery", "Review the evidence behind each release decision."],
  registry: ["Model registry", "Inspect serving versions and their experiment lineage."],
  llm: ["Prompt performance", "Compare retrieval, groundedness and generation across prompts."],
  audit: ["Audit log", "Trace release decisions to their owners and evidence."],
};

export function Console() {
  const state = useResource<Snapshot>("/api/status", 30000, validSnapshot);
  const rag = useResource<RagReport>("/api/evaluations", 300000, validRag);
  const [decision, setDecision] = useState<{ action: Decision; record: RecoveryCase } | null>(null);
  const [toast, setToast] = useState("");
  const [active, setActive] = useState<View>("overview");
  const [demo, setDemo] = useState(false);
  const snapshot = demo ? demoSnapshot : state.snapshot;
  const stale = !demo && Boolean(state.error);
  const ready = demo
    ? "Read-only demo"
    : stale
      ? "API offline"
      : !snapshot
        ? "Connecting"
        : snapshot.health.ready
          ? "API ready"
          : "API unready";
  const fallback = stale
    ? "Connect the reliability API to load this data."
    : "Waiting for the reliability API.";
  const selected = snapshot?.cases.find((c) => c.id === decision?.record.id);
  const main = useRef<HTMLElement>(null);

  useEffect(() => {
    function sync() {
      const hash = window.location.hash.slice(1);
      setActive(menu.find(([id]) => id === hash)?.[0] ?? "overview");
      setDecision(null);
    }
    function navigate() {
      sync();
      main.current?.focus({ preventScroll: true });
      window.scrollTo(0, 0);
    }
    sync();
    window.addEventListener("hashchange", navigate);
    return () => window.removeEventListener("hashchange", navigate);
  }, []);
  useEffect(() => {
    if (stale) setDecision(null);
  }, [stale]);
  const refresh = () => {
    void state.refresh();
    void rag.refresh();
  };
  const changeMode = () => {
    setDemo(!demo);
    setDecision(null);
    setToast("");
    if (demo) refresh();
  };
  const label = menu.find(([id]) => id === active)![1];

  return (
    <div className="workspace">
      <a
        className="skip"
        href="#workspace-content"
        onClick={(e) => {
          e.preventDefault();
          main.current?.focus();
        }}
      >
        Skip to content
      </a>
      <aside className="sidebar">
        <a href="#overview" className="brand">
          <span className="brand-mark">
            <Glyph name="shield" size={26} />
          </span>
          ModelGuardian
        </a>
        <div className="nav-caption">Workspace</div>
        <nav aria-label="Workspace">
          {menu.map(([id, name]) => (
            <a
              href={`#${id}`}
              key={id}
              aria-label={name}
              aria-current={active === id ? "page" : undefined}
            >
              <Glyph name={id} />
              <span className="full-label">{name}</span>
              <span className="short-label">{shortNav[id]}</span>
            </a>
          ))}
        </nav>
        <div className="source">
          <span className="source-icon">
            <Glyph name="registry" />
          </span>
          <div>
            <small>Data source</small>
            <b>{demo ? "Example dataset" : "Reliability API"}</b>
          </div>
        </div>
      </aside>
      <div className="workspace-body">
        <header className="topbar">
          <div className="crumb">
            <span>Workspace</span>
            <i>/</i>
            <b>{label}</b>
          </div>
          <div className="toolbar">
            <span
              role="status"
              className={`connection ${demo ? "demo" : stale ? "offline" : snapshot?.health.ready ? "connected" : ""}`}
            >
              <i />
              {ready}
            </span>
            {demo ? (
              <button type="button" className="refresh" onClick={changeMode}>
                Exit demo
              </button>
            ) : (
              <button
                type="button"
                className="refresh"
                onClick={refresh}
                disabled={state.busy && rag.busy}
                aria-label="Refresh dashboard"
              >
                <Glyph name="refresh" size={14} />
                <span>{state.busy ? "Refreshing…" : "Refresh"}</span>
              </button>
            )}
          </div>
        </header>
        <main ref={main} tabIndex={-1} id="workspace-content" className="content">
          <div className={`intro ${active === "overview" ? "banner" : "page-intro"}`}>
            {active === "overview" && <Contours />}
            <div className="intro-copy">
              {active === "overview" && (
                <div className="workload">
                  <Glyph name="signal" size={16} />
                  {snapshot?.workload ?? "Model monitoring"}
                </div>
              )}
              <h1>{pageDetails[active][0]}</h1>
              <p>{pageDetails[active][1]}</p>
            </div>
          </div>
          {demo && (
            <div className="notice demo-note">
              <b>Example data</b> Deployment actions are disabled in this demo.
            </div>
          )}
          {stale && (
            <div className="offline-note">
              <span className="offline-symbol">
                <Glyph name="link" />
              </span>
              <div>
                <strong>Reliability API offline</strong>
                <p>
                  {state.snapshot
                    ? `Showing the last snapshot from ${time(state.lastUpdate)} UTC. Deployment actions are paused.`
                    : "Live data will appear when the API reconnects."}
                </p>
              </div>
              <button type="button" onClick={changeMode}>
                Explore demo <Glyph name="arrow" size={15} />
              </button>
            </div>
          )}
          {toast && (
            <div className="notice success" role="status">
              {toast}
              <button type="button" className="text-button" onClick={() => setToast("")}>
                Dismiss
              </button>
            </div>
          )}
          {active === "overview" && (
            <>
              <div className="heading metric-heading">
                <h2>Serving metrics</h2>
                <small>
                  {demo
                    ? "Example snapshot"
                    : state.lastUpdate
                      ? `Updated ${time(state.lastUpdate)} UTC`
                      : "Champion window"}
                </small>
              </div>
              <Overview snapshot={snapshot} fallback={fallback} />
            </>
          )}
          {active === "recovery" && (
            <>
              {snapshot ? (
                <Recovery
                  snapshot={snapshot}
                  stale={stale || demo}
                  action={(action, record) => {
                    if (stale || demo) return;
                    setToast("");
                    setDecision({ action, record });
                  }}
                />
              ) : (
                <div className="empty panel">{fallback}</div>
              )}
              {snapshot?.policy && (
                <details className="policy panel">
                  <summary>Configured recovery thresholds</summary>
                  <pre>
                    {JSON.stringify(
                      { recovery: snapshot.policy, monitoring: snapshot.monitoring },
                      null,
                      2,
                    )}
                  </pre>
                </details>
              )}
            </>
          )}
          {active === "registry" && <Registry snapshot={snapshot} fallback={fallback} />}
          {active === "llm" && (
            <Rag
              report={demo ? demoReport : rag.snapshot}
              error={demo ? "" : rag.error}
              retry={rag.refresh}
              busy={rag.busy}
            />
          )}
          {active === "audit" && <Audit snapshot={snapshot} fallback={fallback} />}
        </main>
      </div>
      {decision && !demo && !stale && selected?.status === decision.record.status && (
        <DecisionDialog
          action={decision.action}
          record={selected}
          close={() => setDecision(null)}
          done={(message) => {
            setDecision(null);
            setToast(message);
            void state.refresh();
          }}
        />
      )}
    </div>
  );
}
