"""Opt-in PostgreSQL release test. The database user needs schema creation rights."""

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import pytest

from guardian.control import Conflict, Policy, Store


@pytest.fixture
def control_dsn():
    dsn = os.getenv("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Set TEST_DATABASE_URL to run live PostgreSQL checks")
    import psycopg
    from psycopg import sql

    name = "release_test_" + uuid.uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
        url = urlsplit(dsn)
        query = dict(parse_qsl(url.query))
        query["options"] = f"-csearch_path={name}"
        try:
            yield urlunsplit(url._replace(query=urlencode(query)))
        finally:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))


def test_live_postgres_serializes_competing_controllers(control_dsn):
    policy = Policy(min_canary_samples=3, min_canary_seconds=0)
    with ThreadPoolExecutor(max_workers=4) as pool:
        # Concurrent startup is common during a Kubernetes rollout.
        clients = list(pool.map(lambda _: Store(control_dsn, policy), range(4)))
        list(pool.map(lambda client: client.bootstrap("v1", {"weights": [1]}), clients))
        cases = list(pool.map(lambda client: client.open_case("window", {"drift": True}), clients))
        case_id = cases[0]["id"]
        assert {row["id"] for row in cases} == {case_id}
        leases = list(pool.map(lambda client: client.claim(case_id), clients))
        valid = [token for token in leases if token]
        assert len(valid) == 1

        store = clients[0]
        store.complete(
            case_id,
            valid[0],
            "v2",
            {"weights": [2]},
            {
                "n_samples": 100,
                "champion_accuracy": 0.85,
                "challenger_accuracy": 0.9,
                "challenger_recall": 0.9,
            },
        )
        store.approve(case_id, "reviewer", "reviewed incident scores")
        for i in range(3):
            store.record(str(i), "v2", case_id, {"x": i}, 1, 1, probability=0.88)

        def promote(client):
            try:
                client.promote(case_id, "operator", "SLOs passed")
            except Conflict:
                return False
            return True

        assert list(pool.map(promote, clients)).count(True) == 1
    store.rollback(case_id, "operator", "deployment drill")
    result = clients[1].snapshot()
    assert result["champion"] == "v1"
    assert result["canary"] is None
    assert result["generation"] == 3
    assert store.observations()[0]["probability"] == 0.88
    assert [item["action"] for item in result["audit"]].count("promoted") == 1
