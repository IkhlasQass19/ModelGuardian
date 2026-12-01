"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import type { Decision, RecoveryCase } from "@/lib/contracts";
import { pct } from "./format";

export const actionNames: Record<Decision, string> = {
  approve: "Approve canary",
  reject: "Reject candidate",
  promote: "Promote challenger",
  rollback: "Roll back",
};

export function DecisionDialog({
  action,
  record,
  close,
  done,
}: {
  action: Decision;
  record: RecoveryCase;
  close: () => void;
  done: (message: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [reason, setReason] = useState("");
  const [token, setToken] = useState("");

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => {
      element?.close();
    };
  }, []);

  const candidate = record.candidate_version ?? "the challenger";
  const share = record.policy?.canary_percent;
  const exposure = share == null ? "a share of traffic" : `${pct(share / 100)} of traffic`;
  const effect = {
    approve: `Route ${exposure} to ${candidate} alongside ${record.base_version}.`,
    reject: `Close this case and reject ${candidate}. The champion continues serving traffic.`,
    promote: `Set ${candidate} as champion and route production traffic to it.`,
    rollback: `Restore production traffic to ${record.base_version} and mark the case as rolled back.`,
  }[action];

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending || reason.trim().length < 3 || !token.trim()) return;
    setPending(true);
    setError("");
    try {
      const response = await fetch(`/api/cases/${encodeURIComponent(record.id)}/${action}`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token.trim()}`, "Content-Type": "application/json" },
        body: JSON.stringify({ reason: reason.trim() }),
      });
      if (!response.ok) {
        const result = await response.json().catch(() => ({}));
        if (response.status === 409) {
          setError(
            "The case or its release criteria have changed. Close this dialog and refresh the case.",
          );
        } else {
          setError(
            typeof result?.detail === "string"
              ? result.detail
              : `The server returned HTTP ${response.status}. Check the case before retrying.`,
          );
        }
        return;
      }
      const confirmation = {
        approve: `Canary approved for ${candidate}.`,
        reject: `Candidate rejected for case ${record.id}.`,
        promote: `${candidate} was promoted to champion.`,
        rollback: `Rolled back to ${record.base_version}.`,
      };
      done(confirmation[action]);
    } catch {
      setError(
        "The outcome could not be confirmed. Close this dialog and check the deployment history before retrying.",
      );
    } finally {
      setToken("");
      setPending(false);
    }
  }

  return (
    <dialog
      ref={dialog}
      onCancel={(event) => {
        event.preventDefault();
        if (!pending) close();
      }}
      aria-labelledby="decision-title"
      aria-describedby="decision-effect"
    >
      <form onSubmit={submit}>
        <h2 id="decision-title">{actionNames[action]}</h2>
        <p id="decision-effect">{effect}</p>
        <dl className="facts">
          <div>
            <dt>Case ID</dt>
            <dd className="mono">{record.id}</dd>
          </div>
        </dl>
        <label htmlFor="reason">Reason for the audit log</label>
        <textarea
          id="reason"
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          rows={3}
          minLength={3}
          maxLength={500}
          aria-describedby="reason-hint"
          placeholder="Explain the decision or reference a change ticket"
          required
          autoFocus
          disabled={pending}
        />
        <small className="form-hint" id="reason-hint">
          3 to 500 characters
        </small>
        <label htmlFor="operator-token">Operator token</label>
        <input
          id="operator-token"
          type="password"
          autoComplete="off"
          spellCheck={false}
          autoCapitalize="none"
          maxLength={4096}
          value={token}
          required
          onChange={(event) => setToken(event.target.value)}
          disabled={pending}
        />
        {error && (
          <p className="notice danger" role="alert">
            {error}
          </p>
        )}
        <div className="buttons">
          <button type="button" className="outline" disabled={pending} onClick={close}>
            Cancel
          </button>
          <button
            type="submit"
            className={action === "rollback" || action === "reject" ? "red-button" : "primary"}
            disabled={pending || reason.trim().length < 3 || !token.trim()}
          >
            {pending ? "Submitting…" : actionNames[action]}
          </button>
        </div>
      </form>
    </dialog>
  );
}
