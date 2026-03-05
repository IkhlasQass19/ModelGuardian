"""Durable, single-workload release controller.

Each write transaction locks the single routing row before reading state. A
generation number fences approvals even if a rollback brings an old champion
back. SQLite uses BEGIN IMMEDIATE for the same invariant in local tests.
"""

import hashlib
import json
import math
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path


class ControlError(ValueError):
    pass


class Conflict(ControlError):
    pass


class Missing(ControlError):
    pass


@dataclass(frozen=True)
class Policy:
    min_eval_samples: int = 50
    min_accuracy: float = 0.75
    min_recall: float = 0.70
    max_accuracy_drop: float = 0.01
    canary_percent: int = 10
    min_canary_samples: int = 20
    min_canary_seconds: int = 30
    evidence_window_seconds: int = 900
    max_canary_error_rate: float = 0.02
    max_canary_p95_ms: float = 250
    lease_seconds: int = 600

    def __post_init__(self):
        for key in ("min_accuracy", "min_recall", "max_accuracy_drop", "max_canary_error_rate"):
            if not 0 <= getattr(self, key) <= 1:
                raise ControlError(f"{key} must be between zero and one")
        for key in ("min_eval_samples", "min_canary_samples", "lease_seconds", "evidence_window_seconds"):
            if type(getattr(self, key)) is not int or getattr(self, key) < 1:
                raise ControlError(f"{key} must be a positive integer")
        if type(self.canary_percent) is not int or not 1 <= self.canary_percent <= 99:
            raise ControlError("canary_percent must be between 1 and 99")
        if type(self.min_canary_seconds) is not int or self.min_canary_seconds < 0:
            raise ControlError("min_canary_seconds must be a nonnegative integer")
        if not math.isfinite(self.max_canary_p95_ms) or self.max_canary_p95_ms <= 0:
            raise ControlError("max_canary_p95_ms must be finite and positive")


def _encode(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat() if value is not None else None


def _identity(value, name, limit=256):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ControlError(f"{name} must be a nonempty string of at most {limit} characters")
    return value


def _score(evaluation, name):
    value = evaluation.get(name)
    if type(value) not in (float, int) or not 0 <= value <= 1:
        raise ControlError(f"{name} must be a finite score between zero and one")
    return value


class Store:
    def __init__(self, dsn, policy=None, clock=time.time):
        self.policy = policy or Policy()
        self._clock = clock
        self._dsn = str(dsn)
        self._pg = self._dsn.startswith(("postgresql://", "postgres://"))
        self._memory = False
        self._keeper = None
        if not self._pg:
            self._dsn = self._dsn.removeprefix("sqlite:///")
            self._memory = self._dsn == ":memory:"
            if self._memory:
                self._dsn = f"file:guardian-{uuid.uuid4().hex}?mode=memory&cache=shared"
                self._keeper = self._connect()
            else:
                Path(self._dsn).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self):
        if self._pg:
            import psycopg
            from psycopg.rows import dict_row

            return psycopg.connect(self._dsn, row_factory=dict_row, connect_timeout=5)
        conn = sqlite3.connect(self._dsn, timeout=10, uri=self._memory, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @contextmanager
    def _tx(self, write=False, init=False):
        conn = self._connect()

        def sql(query, args=()):
            return conn.execute(query.replace("?", "%s") if self._pg else query, args)

        try:
            if self._pg:
                if init:
                    sql("SELECT pg_advisory_xact_lock(704146360)")
                elif write:
                    sql("SELECT id FROM mg_route WHERE id=1 FOR UPDATE")
                else:
                    sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            else:
                sql("BEGIN IMMEDIATE" if write or init else "BEGIN")
            yield sql
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _initialize(self):
        sequence = "BIGSERIAL PRIMARY KEY" if self._pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
        queries = (
            """CREATE TABLE IF NOT EXISTS mg_model (
                version TEXT PRIMARY KEY, payload TEXT NOT NULL, created DOUBLE PRECISION NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS mg_route (
                id INTEGER PRIMARY KEY, generation INTEGER NOT NULL DEFAULT 0,
                champion TEXT REFERENCES mg_model(version), previous TEXT REFERENCES mg_model(version),
                champion_case TEXT, canary TEXT)""",
            """CREATE TABLE IF NOT EXISTS mg_case (
                id TEXT PRIMARY KEY, incident_key TEXT UNIQUE NOT NULL, status TEXT NOT NULL,
                base_version TEXT NOT NULL REFERENCES mg_model(version), base_generation INTEGER NOT NULL,
                base_case TEXT, candidate_version TEXT UNIQUE REFERENCES mg_model(version),
                report TEXT NOT NULL, policy TEXT NOT NULL, evaluation TEXT, reason TEXT, approved_by TEXT,
                token TEXT, lease_until DOUBLE PRECISION, started DOUBLE PRECISION,
                final_health TEXT, created DOUBLE PRECISION NOT NULL, updated DOUBLE PRECISION NOT NULL)""",
            f"""CREATE TABLE IF NOT EXISTS mg_event (
                id {sequence}, case_id TEXT REFERENCES mg_case(id), action TEXT NOT NULL,
                actor TEXT NOT NULL, reason TEXT NOT NULL, details TEXT NOT NULL,
                created DOUBLE PRECISION NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS mg_observation (
                request_id TEXT PRIMARY KEY, version TEXT NOT NULL REFERENCES mg_model(version),
                case_id TEXT REFERENCES mg_case(id), features TEXT NOT NULL, prediction INTEGER,
                label INTEGER, probability DOUBLE PRECISION, trace_id TEXT,
                latency_ms DOUBLE PRECISION NOT NULL, error INTEGER NOT NULL,
                created DOUBLE PRECISION NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS mg_case_sample (
                case_id TEXT NOT NULL REFERENCES mg_case(id), position INTEGER NOT NULL,
                request_id TEXT NOT NULL REFERENCES mg_observation(request_id), frozen_label INTEGER,
                PRIMARY KEY (case_id,position), UNIQUE (case_id,request_id))""",
            "CREATE INDEX IF NOT EXISTS mg_observation_canary ON mg_observation(case_id, created)",
            "CREATE INDEX IF NOT EXISTS mg_observation_window ON mg_observation(version, created)",
            "CREATE INDEX IF NOT EXISTS mg_case_updated ON mg_case(updated)",
            "INSERT INTO mg_route(id) VALUES(1) ON CONFLICT(id) DO NOTHING",
        )
        with self._tx(init=True) as sql:
            for query in queries:
                sql(query)

    def _event(self, sql, case_id, action, actor, reason, details=None):
        _identity(actor, "actor")
        _identity(reason, "reason", 1024)
        sql(
            "INSERT INTO mg_event(case_id,action,actor,reason,details,created) VALUES(?,?,?,?,?,?)",
            (case_id, action, actor, reason, _encode(details or {}), self._clock()),
        )

    @staticmethod
    def _case(sql, case_id):
        row = sql("SELECT * FROM mg_case WHERE id=?", (case_id,)).fetchone()
        if row is None:
            raise Missing("unknown recovery case")
        return row

    @staticmethod
    def _route(sql):
        return sql("SELECT * FROM mg_route WHERE id=1").fetchone()

    def bootstrap(self, version, model, actor="bootstrap"):
        _identity(version, "version")
        with self._tx(write=True) as sql:
            route = self._route(sql)
            if route["champion"] is not None:
                existing = sql("SELECT payload FROM mg_model WHERE version=?", (version,)).fetchone()
                if (
                    route["generation"] == 1
                    and route["champion"] == version
                    and existing["payload"] == _encode(model)
                ):
                    return
                raise Conflict("bootstrap is only available on first installation")
            sql("INSERT INTO mg_model VALUES(?,?,?)", (version, _encode(model), self._clock()))
            sql("UPDATE mg_route SET generation=1, champion=? WHERE id=1", (version,))
            self._event(sql, None, "bootstrap", actor, "Installed initial champion", {"version": version})

    def model(self, version):
        with self._tx() as sql:
            row = sql("SELECT payload FROM mg_model WHERE version=?", (version,)).fetchone()
            if row is None:
                raise Missing("unknown model version")
            return json.loads(row["payload"])

    def routing_state(self):
        with self._tx() as sql:
            row = dict(self._route(sql))
            del row["id"]
            return row

    def open_case(self, key, report, *, expected_generation=None, observation_labels=None):
        _identity(key, "incident key")
        with self._tx(write=True) as sql:
            route = self._route(sql)
            if expected_generation is not None and expected_generation != route["generation"]:
                raise Conflict("monitor window refers to an earlier champion generation")
            existing = sql("SELECT * FROM mg_case WHERE incident_key=?", (key,)).fetchone()
            if existing:
                return self._public(sql, existing)
            active = sql(
                """SELECT * FROM mg_case WHERE base_generation=?
                   AND status IN ('queued','training','awaiting_approval','canary') LIMIT 1""",
                (route["generation"],),
            ).fetchone()
            if active:
                return self._public(sql, active)
            if route["champion"] is None:
                raise Conflict("bootstrap a champion first")
            case_id = uuid.uuid4().hex
            now = self._clock()
            sql(
                """INSERT INTO mg_case(id,incident_key,status,base_version,base_generation,base_case,
                   report,policy,created,updated) VALUES(?,?,'queued',?,?,?,?,?,?,?)""",
                (
                    case_id,
                    key,
                    route["champion"],
                    route["generation"],
                    route["champion_case"],
                    _encode(report),
                    _encode(asdict(self.policy)),
                    now,
                    now,
                ),
            )
            self._freeze_window(sql, case_id, route["champion"], observation_labels or {})
            self._event(
                sql, case_id, "queued", "monitor", "Recovery requested", {"champion": route["champion"]}
            )
            return self._public(sql, self._case(sql, case_id))

    @staticmethod
    def _freeze_window(sql, case_id, champion, labels):
        # The caller's insertion order is the order used for drift detection.
        # A late label must not change either the training input or replayed evidence.
        items = list(labels.items())
        for offset in range(0, len(items), 200):
            batch = items[offset : offset + 200]
            ids = [request_id for request_id, _ in batch]
            placeholders = ",".join("?" for _ in ids)
            matched = sql(
                f"SELECT count(*) AS n FROM mg_observation WHERE version=? AND request_id IN ({placeholders})",
                [champion, *ids],
            ).fetchone()["n"]
            if matched != len(batch):
                raise Conflict("incident contains unknown observations or a different model version")
            args = []
            for position, (request_id, label) in enumerate(batch, offset):
                if label is not None and (type(label) is not int or label not in (0, 1)):
                    raise ControlError("frozen label must be null, zero or one")
                args.extend((case_id, position, request_id, label))
            values = ",".join("(?,?,?,?)" for _ in batch)
            sql("INSERT INTO mg_case_sample(case_id,position,request_id,frozen_label) VALUES " + values, args)

    def incident_observations(self, case_id):
        with self._tx() as sql:
            self._case(sql, case_id)
            rows = sql(
                """SELECT o.*,s.frozen_label FROM mg_case_sample s
                   JOIN mg_observation o ON o.request_id=s.request_id WHERE s.case_id=? ORDER BY s.position""",
                (case_id,),
            )
            return [self._observation(row, frozen=True) for row in rows]

    def claim(self, case_id):
        with self._tx(write=True) as sql:
            case = self._case(sql, case_id)
            now = self._clock()
            expired = case["status"] == "training" and case["lease_until"] <= now
            if case["status"] != "queued" and not expired:
                return None
            if case["base_generation"] != self._route(sql)["generation"]:
                self._reject(sql, case_id, "controller", "Champion generation changed")
                return None
            token = uuid.uuid4().hex
            sql(
                "UPDATE mg_case SET status='training',token=?,lease_until=?,updated=? WHERE id=?",
                (token, now + json.loads(case["policy"])["lease_seconds"], now, case_id),
            )
            self._event(
                sql,
                case_id,
                "training",
                "worker",
                "Reclaimed expired lease" if expired else "Training claimed",
            )
            return token

    def _check_lease(self, case, token):
        if case["status"] != "training" or case["token"] != token or case["lease_until"] <= self._clock():
            raise Conflict("training lease is stale")

    def fail(self, case_id, token, reason):
        with self._tx(write=True) as sql:
            self._check_lease(self._case(sql, case_id), token)
            sql(
                "UPDATE mg_case SET status='failed',reason=?,token=NULL,updated=? WHERE id=?",
                (reason, self._clock(), case_id),
            )
            self._event(sql, case_id, "failed", "worker", reason)
            return self._public(sql, self._case(sql, case_id))

    def retry(self, case_id, actor, reason):
        """Requeue a failed attempt against the same champion and incident."""
        with self._tx(write=True) as sql:
            case = self._case(sql, case_id)
            generation = self._route(sql)["generation"]
            if case["status"] != "failed" or case["base_generation"] != generation:
                raise Conflict("retry requires a failed incident in the current generation")
            if sql(
                """SELECT id FROM mg_case WHERE base_generation=?
                   AND status IN ('queued','training','awaiting_approval','canary')""",
                (generation,),
            ).fetchone():
                raise Conflict("another recovery is already active")
            sql(
                "UPDATE mg_case SET status='queued',reason=?,token=NULL,lease_until=NULL,updated=? WHERE id=?",
                (reason, self._clock(), case_id),
            )
            self._event(sql, case_id, "retry", actor, reason)
            return self._public(sql, self._case(sql, case_id))

    @staticmethod
    def _score_failures(evaluation, policy):
        if not isinstance(evaluation, dict):
            raise ControlError("evaluation scores must be a mapping")
        n = evaluation.get("n_samples")
        if type(n) is not int or n < 0:
            raise ControlError("n_samples must be a nonnegative integer")
        if n == 0:
            return ["insufficient evaluation samples"]
        champion = _score(evaluation, "champion_accuracy")
        challenger = _score(evaluation, "challenger_accuracy")
        recall = _score(evaluation, "challenger_recall")
        checks = {
            "insufficient evaluation samples": n < policy.min_eval_samples,
            "accuracy below minimum": challenger < policy.min_accuracy,
            "recall below minimum": recall < policy.min_recall,
            "accuracy regression": challenger + policy.max_accuracy_drop < champion,
        }
        return [reason for reason, failed in checks.items() if failed]

    def complete(self, case_id, token, version, model, evaluation):
        _identity(version, "version")
        with self._tx(write=True) as sql:
            case = self._case(sql, case_id)
            policy = Policy(**json.loads(case["policy"]))
            failures = self._score_failures(evaluation, policy)
            slices = evaluation.get("slices", {})
            if not isinstance(slices, dict):
                raise ControlError("slices must map names to evaluation scores")
            for name, scores in slices.items():
                failures.extend(f"{name}: {reason}" for reason in self._score_failures(scores, policy))
            self._check_lease(case, token)
            if sql("SELECT version FROM mg_model WHERE version=?", (version,)).fetchone():
                raise Conflict("model versions are immutable")
            if case["base_generation"] != self._route(sql)["generation"]:
                failures.append("champion generation changed")
            status = "rejected" if failures else "awaiting_approval"
            reason = ", ".join(failures) or "Offline quality gates passed"
            now = self._clock()
            sql("INSERT INTO mg_model VALUES(?,?,?)", (version, _encode(model), now))
            sql(
                """UPDATE mg_case SET status=?,reason=?,candidate_version=?,evaluation=?,
                   token=NULL,lease_until=NULL,updated=? WHERE id=?""",
                (status, reason, version, _encode(evaluation), now, case_id),
            )
            self._event(
                sql, case_id, status, "evaluator", reason, {"version": version, "evaluation": evaluation}
            )
            return self._public(sql, self._case(sql, case_id))

    def _reject(self, sql, case_id, actor, reason):
        sql(
            "UPDATE mg_case SET status='rejected',reason=?,token=NULL,lease_until=NULL,updated=? WHERE id=?",
            (reason, self._clock(), case_id),
        )
        self._event(sql, case_id, "rejected", actor, reason)

    def reject(self, case_id, actor, reason):
        with self._tx(write=True) as sql:
            if self._case(sql, case_id)["status"] != "awaiting_approval":
                raise Conflict("only a candidate waiting for approval may be rejected")
            self._reject(sql, case_id, actor, reason)
            return self._public(sql, self._case(sql, case_id))

    def approve(self, case_id, actor, reason):
        with self._tx(write=True) as sql:
            case = self._case(sql, case_id)
            route = self._route(sql)
            if case["status"] != "awaiting_approval" or case["base_generation"] != route["generation"]:
                raise Conflict("case requires a fresh evaluation against the current champion")
            if route["canary"] is not None:
                raise Conflict("a canary is already active")
            now = self._clock()
            sql("UPDATE mg_route SET canary=? WHERE id=1", (case_id,))
            sql(
                "UPDATE mg_case SET status='canary',approved_by=?,reason=?,started=?,updated=? WHERE id=?",
                (actor, reason, now, now, case_id),
            )
            self._event(
                sql,
                case_id,
                "canary",
                actor,
                reason,
                {"percent": json.loads(case["policy"])["canary_percent"]},
            )
            return self._public(sql, self._case(sql, case_id))

    def route(self, request_id):
        _identity(request_id, "request ID")
        with self._tx() as sql:
            route = self._route(sql)
            if not route["champion"]:
                raise Conflict("no champion is deployed")
            canary = route["canary"]
            if canary:
                bucket = (
                    int.from_bytes(hashlib.sha256(f"{canary}:{request_id}".encode()).digest()[:8], "big")
                    % 100
                )
                case = self._case(sql, canary)
                if bucket < json.loads(case["policy"])["canary_percent"]:
                    return case["candidate_version"], canary
            return route["champion"], None

    def record(
        self,
        request_id,
        version,
        case_id,
        features,
        prediction,
        latency_ms,
        error=False,
        *,
        probability=None,
        trace_id=None,
    ):
        _identity(request_id, "request ID")
        if probability is not None and (type(probability) not in (int, float) or not 0 <= probability <= 1):
            raise ControlError("probability must be finite and between zero and one")
        if trace_id is not None:
            _identity(trace_id, "trace ID")
        if not math.isfinite(latency_ms) or latency_ms < 0:
            raise ControlError("latency_ms must be finite and nonnegative")
        if prediction not in (0, 1, None) or (prediction is None and not error):
            raise ControlError("successful classification requires a binary prediction")
        encoded_features = _encode(features)
        with self._tx(write=True) as sql:
            old = sql("SELECT * FROM mg_observation WHERE request_id=?", (request_id,)).fetchone()
            if old:
                if (
                    old["version"],
                    old["case_id"],
                    old["features"],
                    old["prediction"],
                    old["error"],
                    old["probability"],
                ) == (version, case_id, encoded_features, prediction, int(error), probability):
                    return
                raise Conflict("request ID already used")
            if case_id and self._case(sql, case_id)["candidate_version"] != version:
                raise Conflict("the observation version does not match the canary")
            sql(
                """INSERT INTO mg_observation(request_id,version,case_id,features,prediction,latency_ms,error,
                   created,probability,trace_id) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    request_id,
                    version,
                    case_id,
                    encoded_features,
                    prediction,
                    latency_ms,
                    int(error),
                    datetime.fromtimestamp(self._clock(), timezone.utc).timestamp(),
                    probability,
                    trace_id,
                ),
            )
            if case_id and self._route(sql)["canary"] == case_id:
                case = self._case(sql, case_id)
                health = self._health(sql, case)
                if (
                    health["samples"] >= json.loads(case["policy"])["min_canary_samples"]
                    and health["breaches"]
                ):
                    reason = ", ".join(health["breaches"])
                    self._stop_canary(sql, case, "controller", reason, health)

    def label(self, request_id, value):
        if type(value) is not int or value not in (0, 1):
            raise ControlError("label must be zero or one")
        with self._tx(write=True) as sql:
            row = sql("SELECT label FROM mg_observation WHERE request_id=?", (request_id,)).fetchone()
            if row is None:
                raise Missing("unknown prediction")
            if row["label"] is not None and row["label"] != value:
                raise Conflict("an existing ground-truth label differs")
            sql("UPDATE mg_observation SET label=? WHERE request_id=?", (value, request_id))

    def observations(self, limit=500, version=None, *, through=None, since=None):
        if type(limit) is not int or not 1 <= limit <= 100000:
            raise ControlError("observation limit must be between 1 and 100000")
        conditions = []
        args = []
        if version is not None:
            conditions.append("version=?")
            args.append(version)
        for cutoff, operator in ((through, "<="), (since, ">=")):
            if cutoff is not None:
                try:
                    instant = datetime.fromisoformat(cutoff)
                    if instant.tzinfo is None:
                        raise ValueError
                except (ValueError, TypeError) as exc:
                    raise ControlError(
                        "observation cutoff must be an ISO-8601 time with a UTC offset"
                    ) from exc
                conditions.append("created" + operator + "?")
                args.append(instant.timestamp())
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        args.append(limit)
        with self._tx() as sql:
            rows = sql(
                "SELECT * FROM mg_observation" + where + " ORDER BY created DESC,request_id DESC LIMIT ?",
                args,
            )
            return [self._observation(row) for row in rows][::-1]

    @staticmethod
    def _observation(row, frozen=False):
        obs = dict(row)
        obs["features"] = json.loads(obs["features"])
        obs["created_at"] = _iso(obs.pop("created"))
        obs["error"] = bool(obs["error"])
        if frozen:
            obs["label"] = obs.pop("frozen_label")
        return obs

    def _health(self, sql, case):
        policy = Policy(**json.loads(case["policy"]))
        now = self._clock()
        since = max(case["started"], now - policy.evidence_window_seconds)
        # Bound work per candidate observation. A minimum larger than 1000
        # explicitly opts into the larger window needed to satisfy that gate.
        rows = sql(
            """SELECT latency_ms,error FROM
                   (SELECT latency_ms,error FROM mg_observation WHERE case_id=? AND created>=?
                    ORDER BY created DESC,request_id DESC LIMIT ?) recent
               ORDER BY latency_ms""",
            (case["id"], since, max(1000, policy.min_canary_samples)),
        ).fetchall()
        n = len(rows)
        error_rate = sum(row["error"] for row in rows) / n if n else None
        p95 = rows[math.ceil(0.95 * n) - 1]["latency_ms"] if n else None
        breaches = []
        if n and error_rate > policy.max_canary_error_rate:
            breaches.append("error rate above threshold")
        if n and p95 > policy.max_canary_p95_ms:
            breaches.append("p95 latency above threshold")
        elapsed = max(0, now - case["started"])
        return {
            "samples": n,
            "error_rate": error_rate,
            "p95_ms": p95,
            "elapsed_seconds": elapsed,
            "breaches": breaches,
            "eligible": not breaches
            and n >= policy.min_canary_samples
            and elapsed >= policy.min_canary_seconds,
        }

    def _stop_canary(self, sql, case, actor, reason, health):
        sql("UPDATE mg_route SET canary=NULL WHERE id=1")
        sql(
            "UPDATE mg_case SET status='rolled_back',reason=?,final_health=?,updated=? WHERE id=?",
            (reason, _encode(health), self._clock(), case["id"]),
        )
        self._event(
            sql,
            case["id"],
            "rolled_back",
            actor,
            reason,
            {"restored": case["base_version"], "health": health},
        )

    def promote(self, case_id, actor, reason):
        with self._tx(write=True) as sql:
            case = self._case(sql, case_id)
            route = self._route(sql)
            if (
                route["canary"] != case_id
                or case["status"] != "canary"
                or case["base_generation"] != route["generation"]
            ):
                raise Conflict("only the current approved canary may be promoted")
            health = self._health(sql, case)
            if not health["eligible"]:
                raise Conflict("canary lacks sufficient healthy evidence")
            sql(
                """UPDATE mg_route SET previous=champion,champion=?,champion_case=?,
                   generation=generation+1,canary=NULL WHERE id=1""",
                (case["candidate_version"], case_id),
            )
            sql(
                "UPDATE mg_case SET status='promoted',reason=?,final_health=?,updated=? WHERE id=?",
                (reason, _encode(health), self._clock(), case_id),
            )
            self._event(
                sql,
                case_id,
                "promoted",
                actor,
                reason,
                {"version": case["candidate_version"], "health": health},
            )
            return self._public(sql, self._case(sql, case_id))

    def rollback(self, case_id, actor, reason):
        with self._tx(write=True) as sql:
            case = self._case(sql, case_id)
            route = self._route(sql)
            if case["status"] == "canary" and route["canary"] == case_id:
                self._stop_canary(sql, case, actor, reason, self._health(sql, case))
            elif case["status"] == "promoted" and route["champion_case"] == case_id and not route["canary"]:
                previous = self._case(sql, case["base_case"])["base_version"] if case["base_case"] else None
                sql(
                    """UPDATE mg_route SET champion=?,champion_case=?,previous=?,
                       generation=generation+1 WHERE id=1""",
                    (case["base_version"], case["base_case"], previous),
                )
                sql(
                    "UPDATE mg_case SET status='rolled_back',reason=?,updated=? WHERE id=?",
                    (reason, self._clock(), case_id),
                )
                for stale in sql(
                    """SELECT id FROM mg_case WHERE base_generation=?
                       AND status IN ('queued','training','awaiting_approval')""",
                    (route["generation"],),
                ).fetchall():
                    self._reject(
                        sql, stale["id"], "controller", "Champion generation changed during rollback"
                    )
                self._event(sql, case_id, "rolled_back", actor, reason, {"restored": case["base_version"]})
            else:
                raise Conflict(
                    "rollback requires the active canary or the current release with no active canary"
                )
            return self._public(sql, self._case(sql, case_id))

    def _public(self, sql, row):
        return {
            "id": row["id"],
            "key": row["incident_key"],
            "status": row["status"],
            "base_version": row["base_version"],
            "candidate_version": row["candidate_version"],
            "reason": row["reason"],
            "approved_by": row["approved_by"],
            "report": json.loads(row["report"]),
            "policy": json.loads(row["policy"]),
            "evaluation": json.loads(row["evaluation"]) if row["evaluation"] else None,
            "health": self._health(sql, row)
            if row["status"] == "canary"
            else (json.loads(row["final_health"]) if row["final_health"] else None),
            "created_at": _iso(row["created"]),
            "updated_at": _iso(row["updated"]),
        }

    def case(self, case_id):
        with self._tx() as sql:
            return self._public(sql, self._case(sql, case_id))

    def pending(self, limit=10):
        """List queued and expired training leases, oldest first for worker fairness."""
        with self._tx() as sql:
            return [
                row["id"]
                for row in sql(
                    """SELECT id FROM mg_case WHERE status='queued' OR (status='training' AND lease_until<=?)
                   ORDER BY created,id LIMIT ?""",
                    (self._clock(), limit),
                )
            ]

    def snapshot(self):
        with self._tx() as sql:
            route = self._route(sql)
            models = [
                {"version": row["version"], "created_at": _iso(row["created"])}
                for row in sql("SELECT version,created FROM mg_model ORDER BY created DESC,version")
            ]
            cases = [
                self._public(sql, row)
                for row in sql("SELECT * FROM mg_case ORDER BY updated DESC,id LIMIT 100")
            ]
            audit = []
            for row in sql("SELECT * FROM mg_event ORDER BY id DESC LIMIT 100"):
                event = dict(row)
                event["created_at"] = _iso(event.pop("created"))
                event["details"] = json.loads(event["details"])
                audit.append(event)
            return {
                "champion": route["champion"],
                "previous": route["previous"],
                "champion_case": route["champion_case"],
                "canary": route["canary"],
                "generation": route["generation"],
                "models": models,
                "cases": cases,
                "audit": audit,
            }
