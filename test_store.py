import os
from uuid import uuid4

import pytest
from fastapi import HTTPException

from store import partition


@pytest.fixture(params=["sqlite", "surreal"])
def user(request, tmp_path, monkeypatch):
    if request.param == "surreal":
        if not os.getenv("TEST_SURREALDB_URL"):
            pytest.skip(
                "Set TEST_SURREALDB_URL for an isolated, provisioned test database"
            )
        monkeypatch.setenv("SURREALDB_URL", os.environ["TEST_SURREALDB_URL"])
    else:
        monkeypatch.delenv("SURREALDB_URL", raising=False)
        monkeypatch.setenv("MEMORY_DB", str(tmp_path / "test.db"))
    return uuid4().hex


def test_isolation_rollback_and_read_only(user):
    context = "研发'\n\\"
    with partition(user, context) as reader:
        with partition(user, context) as writer:
            writer["data"] = [context]
        assert not reader
    with pytest.raises(RuntimeError), partition(user, context) as writer:
        writer["data"].append(5)
        raise RuntimeError
    with partition(user, context) as restored:
        assert restored == {"data": [context]}
    with partition(user + "2", context) as other:
        assert not other
    with partition(user, context + "2") as other:
        assert not other


def test_concurrent_insert_and_update(user):
    for value in (1, 2):
        with pytest.raises(HTTPException) as error, partition(user, "ctx") as stale:
            with partition(user, "ctx") as winner:
                winner["value"] = value
            stale["value"] = "overwrite"
        assert error.value.status_code == 409
        with partition(user, "ctx") as data:
            assert data["value"] == value


@pytest.mark.skipif(
    not os.getenv("TEST_SURREALDB_URL"), reason="needs isolated SurrealDB"
)
def test_graph_projection(monkeypatch):
    import hashlib
    import json

    import httpx

    url = os.environ["TEST_SURREALDB_URL"]
    monkeypatch.setenv("SURREALDB_URL", url)
    actor = uuid4().hex
    tenant = hashlib.sha256(
        json.dumps([actor, "ctx"], separators=(",", ":")).encode()
    ).hexdigest()

    def read():
        result = httpx.post(
            url.rstrip("/") + "/sql",
            headers={
                "Accept": "application/json",
                "Content-Type": "text/plain",
                "surreal-ns": os.getenv("SURREALDB_NS", "memory"),
                "surreal-db": os.getenv("SURREALDB_DB", "memory"),
            },
            auth=(os.environ["SURREALDB_USER"], os.environ["SURREALDB_PASS"]),
            content=f"""SELECT ->memory_relation->memory_entity.name AS targets FROM memory_entity
                WHERE tenant='{tenant}' AND name='Alice';
                SELECT entity.name AS person, value FROM memory_attribute WHERE tenant='{tenant}';""",
            trust_env=False,
        ).json()
        assert all(r["status"] == "OK" for r in result)
        return [r["result"] for r in result]

    rows = [
        {"kind": "entity", "id": "a", "entity": "person/alice", "name": "Alice"},
        {"kind": "entity", "id": "b", "entity": "person/bob", "name": "Bob"},
        {
            "kind": "relation",
            "id": "c",
            "entity": "person/alice",
            "label": "knows",
            "target": "person/bob",
        },
        {
            "kind": "attribute",
            "id": "d",
            "entity": "person/alice",
            "key": "role",
            "value": "CEO",
        },
    ]
    with partition(actor, "ctx") as state:
        state["rows"] = rows
    assert read() == [[{"targets": ["Bob"]}], [{"person": "Alice", "value": "CEO"}]]
    with pytest.raises(HTTPException) as conflict, partition(actor, "ctx") as stale:
        stale["rows"].clear()
        with partition(actor, "ctx") as current:
            current["rows"][2]["forgottenAt"] = "2020-01-01T00:00:00Z"
    assert conflict.value.status_code == 409
    assert read() == [[{"targets": []}], [{"person": "Alice", "value": "CEO"}]]
    with partition(actor, "ctx") as state:
        state["rows"].clear()
    assert read() == [[], []]
