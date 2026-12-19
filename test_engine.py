import pytest
from fastapi import HTTPException

from engine import handle, stamp


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for key in ("MEMORY_MODEL", "MEMORY_EMBED_MODEL", "MEMORY_JUDGE_PATTERN"):
        monkeypatch.delenv(key, raising=False)


def test_history():
    state = {}
    for value, date in [("CTO", "2020"), ("CEO", "2021")]:
        handle(
            state,
            "POST",
            "/facts",
            {
                "infer": "triples",
                "triples": [
                    {
                        "entity": {"type": "person", "name": "Alice"},
                        "key": "role",
                        "value": value,
                    }
                ],
                "observed_at": date + "-01-01T00:00:00Z",
            },
        )
    assert (
        handle(state, "GET", "/entities/person/alice", {})["attributes"][0]["value"]
        == "CEO"
    )
    assert (
        handle(
            state, "GET", "/entities/person/alice", {"asOf": "2020-03-01T00:00:00Z"}
        )["attributes"][0]["value"]
        == "CTO"
    )
    system = stamp()
    handle(state, "POST", "/forget", {"query": "alice"})
    assert not handle(state, "GET", "/attributes", {})["attributes"]
    assert handle(state, "GET", "/attributes", {"atInstant": system})["attributes"]
    handle(state, "POST", "/forget", {"query": "alice", "purge": True})
    assert not handle(state, "GET", "/attributes", {"atInstant": system})["attributes"]


def test_lens_and_batch():
    state = {}
    handle(
        state,
        "POST",
        "/facts/batch",
        {
            "messages": [
                {"content": "Alice works at Acme"},
                {"content": "Alice is CTO"},
            ],
            "scope": "org/a",
            "session_id": "s",
        },
    )
    assert len(handle(state, "GET", "/sessions/s/turns", {})["turns"]) == 2
    assert handle(
        state, "POST", "/query", {"query": "Alice", "lens": "org", "mode": "graph"}
    )["hits"]
    assert not handle(state, "POST", "/query", {"query": "Alice", "lens": "org/b"})[
        "hits"
    ]
    with pytest.raises(HTTPException):
        handle(
            state,
            "POST",
            "/facts",
            {"text": "secret", "session_id": "s", "scope": "org/b"},
        )
