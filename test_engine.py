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


def test_model_prose_preserves_nested_values(monkeypatch):
    import json

    monkeypatch.setenv("MEMORY_MODEL", "test")
    value = {"note": 'He said "}" then { and `code`', "tags": ["a", "b"]}
    triple = {
        "entity": {"name": "Alice", "type": "person"},
        "key": "note",
        "value": value,
    }
    payload = json.dumps({"triples": [triple]})
    for raw in (
        payload,
        f"结果如下：{payload}。以上是提取结果。",
        f'\ufeff[分析] {{"debug":true}}\n```JSON\n{payload}\n```\nDone',
    ):
        monkeypatch.setattr("engine.complete", lambda *_, response=raw, **kw: response)
        result = handle({}, "POST", "/facts", {"text": "Alice noted something"})
        assert result["extraction"]["attributes"][0]["value"] == value


@pytest.mark.parametrize(
    "raw",
    [
        '示例 {"triples":[]} 实际结果 {"triples":[]}',
        '{"triples":[],"triples":[]}',
        '结果 {"triples": [',
        '{"example":{"triples":[]}}',
        '[{"triples":[]}]',
        '[1,{"triples":[]}]',
        '{"triples":null}',
        '{"triples":[42]}',
        None,
        "无法提取",
    ],
)
def test_invalid_model_response_never_stores_literal(monkeypatch, raw):
    monkeypatch.setenv("MEMORY_MODEL", "test")
    monkeypatch.setattr("engine.complete", lambda *_, **kw: raw)
    state = {}
    with pytest.raises(HTTPException) as error:
        handle(state, "POST", "/facts", {"text": "should not be saved"})
    assert error.value.status_code == 502
    assert not state["rows"]
    assert all(not s["turns"] for s in state["sessions"].values())


def test_local_repair_preserves_string_and_avoids_second_call(monkeypatch):
    monkeypatch.setenv("MEMORY_MODEL", "test")
    calls = []

    def model(*args, **kwargs):
        calls.append(args)
        return '说明 {"triples":[{"entity":{"type":"person","name":"Alice",},"key":"note","value":"line\n,} text",},]}'

    monkeypatch.setattr("engine.complete", model)
    result = handle({}, "POST", "/facts", {"infer": "preview", "text": "example"})
    assert result["preview"]["attributes"][0]["value"] == "line\n,} text"
    assert len(calls) == 1


@pytest.mark.parametrize(
    "bad",
    ['{"triples":[', '{"triples":[{"entity":{"name":"Alice"},"key":"age","value":1}]}'],
)
def test_reextract_once_without_replaying_bad_content(monkeypatch, bad):
    monkeypatch.setenv("MEMORY_MODEL", "test")
    monkeypatch.setenv("MEMORY_EXTRACTION_RETRIES", "1")
    calls = []

    def model(system, text, **kwargs):
        calls.append((system, text))
        if len(calls) == 1:
            return bad
        return '{"triples":[{"entity":{"type":"person","name":"Alice"},"key":"role","value":"CEO"}]}'

    monkeypatch.setattr("engine.complete", model)
    state = {}
    handle(state, "POST", "/facts", {"text": "Alice is CEO"})
    assert len(calls) == 2 and calls[0][1] == calls[1][1]
    assert (
        "Previous validation failed" in calls[1][0]
        and bad not in calls[1][0].split("Previous validation failed")[1]
    )
    assert len(next(iter(state["sessions"].values()))["turns"]) == 1
    assert [r["value"] for r in state["rows"] if r["kind"] == "attribute"] == ["CEO"]


@pytest.mark.parametrize("limit,attempts", [("0", 1), ("10", 3)])
def test_bounded_retries(monkeypatch, limit, attempts, caplog):
    monkeypatch.setenv("MEMORY_MODEL", "test")
    monkeypatch.setenv("MEMORY_EXTRACTION_RETRIES", limit)
    calls = []

    def model(*args, **kwargs):
        calls.append(args)
        return '{"triples":[{"entity":{"type":"person","name":"private-note"},"key":"role"}]}'

    monkeypatch.setattr("engine.complete", model)
    with pytest.raises(HTTPException) as error:
        handle({}, "POST", "/facts", {"text": "private-note"})
    assert error.value.status_code == 502
    assert len(calls) == attempts and "private-note" not in caplog.text
