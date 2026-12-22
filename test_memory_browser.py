import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import accounts
import auth
import engine
import memory_browser
import store

BASE = "/account/memories"
DATA = {
    "email": "alice@example.org",
    "password": "Test password",
    "confirm": "Test password",
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_DB", str(tmp_path / "test.db"))
    for key in ("MEMORY_MODEL", "MEMORY_EMBED_MODEL", "SURREALDB_URL"):
        monkeypatch.delenv(key, raising=False)
    app = FastAPI()
    app.include_router(accounts.router)
    app.include_router(memory_browser.router)
    with TestClient(app, headers={"X-OCM": "1"}) as browser:
        yield browser


def register(client, email=DATA["email"]):
    key = client.post("/account/register", json=DATA | {"email": email}).json()["key"]
    return auth.resolve(key)[0]


def test_session_isolation_and_permissions(client):
    assert client.get(BASE).status_code == 401
    uid = register(client)
    with store.partition(uid, "default") as state:
        response = engine.handle(
            state, "POST", "/facts", {"text": "secret", "infer": "none"}
        )
        path = f"{BASE}/{response['chunkId']}"
    assert client.get(path).json()["original"] == "secret"
    assert client.get(path, headers={"X-OCM": "0"}).status_code == 403
    assert (
        client.delete(path, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    )
    register(client, "bob@example.org")
    assert client.get(BASE, params={"uid": uid}).json()["items"] == []
    assert client.get(path).status_code == 404
    assert client.delete(path, params={"uid": uid}).status_code == 404
    client.post("/account/logout")
    assert client.post("/account/login", json=DATA).is_success
    with auth._connect(True) as db:
        db.put("principals", user_id=uid, context_id="default", role="reader")
    assert client.get(path).is_success
    assert client.delete(path).status_code == 403


def test_filter_versions_and_exact_deletion(client):
    uid = register(client)
    alice = {"type": "person", "name": "Alice"}
    with store.partition(uid, "default") as state:
        for value, scope in [("Intern", "a"), ("CTO", "a"), ("CEO", "b")]:
            result = engine.handle(
                state,
                "POST",
                "/facts",
                {
                    "infer": "triples",
                    "scope": scope,
                    "triples": [{"entity": alice, "key": "role", "value": value}],
                },
            )
            if value == "CTO":
                target = result["extraction"]["attributes"][0]["id"]
        engine.handle(
            state,
            "POST",
            "/facts",
            {
                "infer": "triples",
                "scope": "a",
                "triples": [
                    {
                        "entity": alice,
                        "key": "knows",
                        "target": {"type": "person", "name": "Bob"},
                    }
                ],
            },
        )
        evidence = target
        for stage in ("reflect", "consolidation"):
            evidence = engine.ingest(
                state,
                {
                    "text": "derived",
                    "infer": "none",
                    "_source": {"kind": stage, "evidence": [evidence]},
                },
            )["chunkId"]
    params = {"kind": "attribute", "q": "ALICE", "limit": 1}
    first = client.get(BASE, params=params).json()
    assert first["page"]["totalSize"] == 2
    assert first["items"][0]["text"] == "Alice role CEO"
    second = client.get(
        BASE, params=params | {"cursor": first["page"]["nextCursor"]}
    ).json()
    assert second["items"][0]["id"] == target
    assert client.get(BASE, params={"q": "会话"}).json()["items"]
    path = f"{BASE}/{target}"
    detail = client.get(path).json()
    assert [h["text"] for h in detail["history"]] == ["Alice role Intern"]
    assert detail["relations"] == [
        {"from": "person/alice", "label": "knows", "to": "person/bob"}
    ]
    assert client.delete(path).json() == {"deleted": 4}
    assert client.delete(path).status_code == 404
    with store.partition(uid, "default") as state:
        assert len(state["sessions"]) == 6
        assert not engine.handle(
            state, "POST", "/query", {"query": "CTO Intern derived"}
        )["hits"]
        assert [
            a["value"]
            for a in engine.handle(state, "GET", "/attributes", {})["attributes"]
        ] == ["CEO"]
        assert engine.handle(state, "GET", "/relations", {})["relations"]


def test_document_source_matches_version(client):
    import documents

    uid = register(client)
    with store.partition(uid, "default") as state:
        documents.handle(
            state,
            "POST",
            "/documents",
            {"file": b"Alice is CTO.", "filename": "team.txt"},
        )
    item = client.get(BASE, params={"kind": "attribute"}).json()["items"][0]
    path = BASE + "/" + item["id"]
    assert client.get(path).json()["original"] == "Alice is CTO."
    with store.partition(uid, "default") as state:
        next(iter(state["documents"].values()))["version"] += 1
    assert client.get(path).json()["original"] is None
