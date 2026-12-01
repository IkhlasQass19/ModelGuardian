import assert from "node:assert/strict";
import test from "node:test";
import { decisions } from "../lib/contracts.ts";

const candidate = { id: "case-1", base_version: "model-a", candidate_version: "model-b" };
const initial = { champion: "model-a", champion_case: null, canary: null };

test("only a reviewed candidate on the current baseline can start a canary", () => {
  const row = { ...candidate, status: "awaiting_approval" };
  assert.deepEqual(decisions(row, initial), ["approve", "reject"]);
  assert.deepEqual(decisions(row, { ...initial, champion: "model-c" }), []);
  assert.deepEqual(decisions(row, { ...initial, canary: "case-other" }), []);
});

test("production promotion requires eligible evidence from the active canary", () => {
  const row = { ...candidate, status: "canary", health: { eligible: false } };
  const active = { ...initial, canary: row.id };
  assert.deepEqual(decisions(row, active), ["rollback"]);
  assert.deepEqual(decisions({ ...row, health: { eligible: true } }, active), ["promote", "rollback"]);
  assert.deepEqual(decisions(row, { ...active, canary: "case-previous" }), []);
});

test("rollback after promotion requires the current champion and no active rollout", () => {
  const row = { ...candidate, status: "promoted" };
  const promoted = { champion: row.candidate_version, champion_case: row.id, canary: null };
  assert.deepEqual(decisions(row, promoted), ["rollback"]);
  assert.deepEqual(decisions(row, { ...promoted, champion_case: "case-other" }), []);
  assert.deepEqual(decisions(row, { ...promoted, canary: "case-next" }), []);
});

test("training, failed, and closed cases have no deployment controls", () => {
  for (const status of ["queued", "training", "rejected", "failed", "rolled_back"]) {
    assert.deepEqual(decisions({ ...candidate, status }, initial), []);
  }
});
