"""Release invariants exercised against the real SQLite adapter."""

import math
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from guardian.control import Conflict, ControlError, Missing, Policy, Store


class Clock:
    def __init__(self):
        self.now = 10_000

    def __call__(self):
        return self.now


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dsn = str(Path(tmp.name) / "control.db")
        self.clock = Clock()
        self.policy = Policy(min_canary_samples=4, min_canary_seconds=10, evidence_window_seconds=60)
        self.store = Store(self.dsn, self.policy, clock=self.clock)
        self.store.bootstrap("v1", {"w": 1})
        self.evaluation = {
            "n_samples": 100,
            "champion_accuracy": 0.9,
            "challenger_accuracy": 0.91,
            "challenger_recall": 0.88,
        }

    def candidate(self, version="v2", **metrics):
        case = self.store.open_case(f"shift-{version}", {"drift": True})
        token = self.store.claim(case["id"])
        return self.store.complete(case["id"], token, version, {"w": version}, self.evaluation | metrics)

    def start_canary(self, version="v2"):
        return self.store.approve(self.candidate(version)["id"], "operator", "Reviewed holdout and risk")

    def send(self, case, i, latency=20, error=False):
        self.store.record(
            f"{case['id']}-{i}",
            case["candidate_version"],
            case["id"],
            {"f": i},
            None if error else 1,
            latency,
            error,
        )

    def test_end_to_end_with_post_promotion_rollback(self):
        canary = self.start_canary()
        case_id = canary["id"]
        self.assertEqual(self.store.snapshot()["champion"], "v1")
        with self.assertRaises(Conflict):
            self.store.promote(case_id, "op", "too soon")
        for i in range(4):
            self.send(canary, i)
        with self.assertRaises(Conflict):
            self.store.promote(case_id, "op", "soak duration is too short")
        self.clock.now += 11
        # Reopen independent client: routing, evidence and approvals survive a restart.
        self.store = Store(self.dsn, self.policy, clock=self.clock)
        self.assertEqual(self.store.case(case_id)["health"]["samples"], 4)
        approved = self.store.promote(case_id, "op", "Observed four healthy requests")
        self.assertEqual(approved["health"]["p95_ms"], 20)
        self.assertEqual(self.store.route("prediction-1"), ("v2", None))
        self.assertEqual(self.store.snapshot()["previous"], "v1")
        self.store.rollback(case_id, "op", "New incident")
        snap = self.store.snapshot()
        self.assertEqual((snap["champion"], snap["previous"], snap["canary"]), ("v1", None, None))
        self.assertEqual(snap["audit"][0]["actor"], "op")
        self.assertEqual(snap["audit"][0]["details"]["restored"], "v1")

    def test_expired_observations_cannot_promote(self):
        c = self.start_canary()
        for i in range(4):
            self.send(c, i)
        self.clock.now += 61
        self.assertEqual(self.store.case(c["id"])["health"]["samples"], 0)
        with self.assertRaises(Conflict):
            self.store.promote(c["id"], "op", "old telemetry")

    def test_rollback_from_latency_and_error(self):
        for version, latency, error in (("slow", 600, False), ("broken", 20, True)):
            c = self.start_canary(version)
            for i in range(4):
                self.send(c, i, latency=latency, error=error)
            self.assertEqual(self.store.case(c["id"])["status"], "rolled_back")
            self.assertEqual(self.store.snapshot()["canary"], None)
            self.assertEqual(self.store.snapshot()["champion"], "v1")
            # Late in-flight observations cannot undo or reverse the decision.
            self.send(c, 5)
            with self.assertRaises(Conflict):
                self.store.promote(c["id"], "operator", "late promotion")

    def test_fail_closed_for_invalid_evaluation_and_quality_gates(self):
        for i, metrics in enumerate(
            (
                {"n_samples": 49},
                {"challenger_accuracy": 0.74},
                {"challenger_recall": 0.69},
                {"challenger_accuracy": 0.87},
            )
        ):
            c = self.candidate(f"v-{i}", **metrics)
            self.assertEqual(c["status"], "rejected")
            with self.assertRaises(Conflict):
                self.store.approve(c["id"], "human", "cannot bypass")
        with self.assertRaises(ControlError):
            self.candidate("bad-score", challenger_accuracy=math.nan)
        self.assertEqual(self.store.snapshot()["champion"], "v1")

    def test_expired_worker_lease_is_fenced_and_reclaimed(self):
        case_id = self.store.open_case("window", {})["id"]
        token = self.store.claim(case_id)
        self.assertEqual(self.store.pending(), [])
        self.assertIsNone(self.store.claim(case_id))
        self.clock.now += self.policy.lease_seconds
        self.assertEqual(self.store.pending(), [case_id])
        new_token = self.store.claim(case_id)
        with self.assertRaises(Conflict):
            self.store.complete(case_id, token, "stale", {}, self.evaluation)
        with self.assertRaises(Conflict):
            self.store.fail(case_id, token, "stale")
        self.store.complete(case_id, new_token, "v2", {}, self.evaluation)
        with self.assertRaises(Missing):
            self.store.model("stale")

    def test_stale_approval_after_promotion_and_rollback(self):
        c = self.start_canary()
        for i in range(4):
            self.send(c, i)
        self.clock.now += 20
        self.store.promote(c["id"], "op", "healthy")
        old = self.candidate("old-candidate")
        generation = self.store.routing_state()["generation"]
        self.store.rollback(c["id"], "op", "return to previous version")
        with self.assertRaises(Conflict):
            self.store.approve(old["id"], "op", "approval tied to retired generation")
        with self.assertRaises(Conflict):
            self.store.open_case("retired-champion-window", {}, expected_generation=generation)

    def test_concurrent_incident_retries_and_approvals(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            ids = list(pool.map(lambda _: self.store.open_case("same-window", {})["id"], range(12)))
        self.assertEqual(len(set(ids)), 1)
        case_id = ids[0]
        self.assertEqual(self.store.open_case("newer-window", {})["id"], case_id)
        token = self.store.claim(case_id)
        candidate = self.store.complete(case_id, token, "v2", {}, self.evaluation)
        entries = [candidate, candidate]

        def approve(c):
            try:
                self.store.approve(c["id"], "op", "approve")
            except Conflict:
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(approve, entries)), [False, True])

    def test_manual_pinning_and_duplicate_observations_cannot_manufacture_evidence(self):
        c = self.start_canary()
        for i in range(10):
            self.store.record(str(i), "v2", None, {"x": i}, 1, 10)
        self.send(c, 99)
        for _ in range(6):
            self.send(c, 99)
        self.assertEqual(self.store.case(c["id"])["health"]["samples"], 1)
        with self.assertRaises(Conflict):
            self.store.record("0", "v2", c["id"], {"x": 0}, 1, 10)
        with self.assertRaises(Conflict):
            self.store.record("other", "v1", c["id"], {}, 1, 10)

    def test_atomic_approval_reject_and_audit(self):
        c = self.candidate()
        with self.assertRaises(ControlError):
            self.store.approve(c["id"], "", "reason")
        snap = self.store.snapshot()
        self.assertIsNone(snap["canary"])
        self.assertEqual(snap["cases"][0]["status"], "awaiting_approval")
        self.assertEqual(
            self.store.reject(c["id"], "alice", "invalid label provenance")["status"], "rejected"
        )

    def test_retry_failed_case_requires_no_other_active_incident(self):
        c = self.store.open_case("first", {})
        token = self.store.claim(c["id"])
        self.store.fail(c["id"], token, "registry unavailable")
        self.store.retry(c["id"], "operator", "registry restored")
        second_token = self.store.claim(c["id"])
        self.assertNotEqual(token, second_token)
        self.store.fail(c["id"], second_token, "timed out")
        self.store.open_case("second", {})
        with self.assertRaises(Conflict):
            self.store.retry(c["id"], "operator", "newer recovery in progress")

    def test_policy_is_pinned_to_the_incident_across_restarts(self):
        c = self.start_canary()
        self.store = Store(self.dsn, Policy(min_canary_samples=1, min_canary_seconds=0), clock=self.clock)
        self.send(c, 1)
        self.assertEqual(self.store.case(c["id"])["policy"]["min_canary_samples"], 4)
        with self.assertRaises(Conflict):
            self.store.promote(c["id"], "operator", "old policy still requires four samples")

    def test_incident_slices_must_pass_independently(self):
        for i, scores in enumerate(
            (
                {"n_samples": 0},
                self.evaluation | {"challenger_recall": 0.1},
                self.evaluation | {"challenger_accuracy": 0.8},
            )
        ):
            row = self.candidate(f"slice-{i}", slices={"incident": scores})
            self.assertEqual(row["status"], "rejected")
            self.assertIn("incident:", row["reason"])

    def test_observation_cutoffs_and_trace_correlation(self):
        self.store.record("first", "v1", None, {}, 1, 1, probability=0.85, trace_id="abc")
        self.clock.now += 2
        self.store.record("second", "v1", None, {}, 1, 1, probability=0.94)
        first, second = self.store.observations()
        self.assertEqual((first["probability"], first["trace_id"]), (0.85, "abc"))
        self.assertEqual(self.store.observations(through=first["created_at"]), [first])
        self.assertEqual(self.store.observations(since=second["created_at"]), [second])
        with self.assertRaises(ControlError):
            self.store.observations(through="2024-01-01")

    def test_case_freezes_exact_membership_order_and_label_availability(self):
        self.clock.now = 1770000000.1234567
        self.store.record("b", "v1", None, {"f": 0}, 1, 2)
        self.store.record("a", "v1", None, {"f": 1}, 0, 1)
        self.store.label("b", 1)
        window = self.store.observations()
        cutoff = window[0]["created_at"]
        self.assertEqual(self.store.observations(through=cutoff, since=cutoff), window)
        frozen = {row["request_id"]: row["label"] for row in window}
        self.store.label("a", 0)
        case = self.store.open_case("window", {}, observation_labels=frozen)
        self.store.record("c", "v1", None, {}, 1, 1)
        self.assertEqual(self.store.incident_observations(case["id"]), window)
        self.assertNotIn("observation_labels", case)

    def test_ground_truth_and_immutable_registry(self):
        self.store.record("req", "v1", None, {"feature": None}, 1, 12)
        self.store.label("req", 1)
        self.store.label("req", 1)
        with self.assertRaises(Conflict):
            self.store.label("req", 0)
        self.assertEqual(self.store.observations(version="v1")[0]["label"], 1)
        with self.assertRaises(Missing):
            self.store.label("unknown", 0)
        self.store.bootstrap("v1", {"w": 1})
        with self.assertRaises(Conflict):
            self.store.bootstrap("v1", {"w": 2})
        with self.assertRaises(Conflict):
            self.candidate("v1")
        self.assertEqual(self.store.model("v1"), {"w": 1})

    def test_routing_is_stable_and_uses_both_versions(self):
        c = self.start_canary()
        assignments = [self.store.route(f"unique-{n}") for n in range(300)]
        self.assertEqual(set(assignments), {("v2", c["id"]), ("v1", None)})
        self.assertEqual(self.store.route("unique-1"), assignments[1])

    def test_invalid_policy_is_refused(self):
        for params in (
            {"canary_percent": 100},
            {"min_canary_samples": 0},
            {"min_accuracy": math.nan},
            {"max_canary_p95_ms": math.inf},
        ):
            with self.assertRaises(ControlError):
                Policy(**params)


if __name__ == "__main__":
    unittest.main()
