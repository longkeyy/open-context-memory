import pytest
from fastapi.testclient import TestClient

import auth
from service import app

base = "/api/v1/shared"


@pytest.fixture
def users(monkeypatch, tmp_path):
    monkeypatch.setenv("MEMORY_DB", str(tmp_path / "test.db"))
    for key in (
        "SURREALDB_URL",
        "MEMORY_MODEL",
        "MEMORY_EMBED_MODEL",
        "MEMORY_JUDGE_PATTERN",
    ):
        monkeypatch.delenv(key, raising=False)
    return [
        {"Authorization": "Bearer " + auth.create(user, "shared", role, role)}
        for user, role in [("a", "admin"), ("b", "admin"), ("a", "reader")]
    ]


def test_isolation(users):
    a, b, reader = users
    with TestClient(app) as c:
        assert c.get("/api/v1/health").is_success
        assert c.get(base + "/me").status_code == 401
        assert c.get("/api/v1/other/me", headers=a).status_code == 401
        assert (
            c.get(
                base + "/me", headers={**a, "X-Spectron-On-Behalf-Of": "b"}
            ).status_code
            == 403
        )
        body = {"text": "bluebird secret", "infer": "none", "user_id": "b"}

        def write(key, data):
            return c.post(
                base + "/facts", headers={**key, "Idempotency-Key": "1"}, json=data
            )

        assert write(reader, body).status_code == 403
        saved = write(a, body)
        assert saved.is_success, saved.text
        assert saved.json() == write(a, body).json()
        assert write(a, {"text": "other"}).status_code == 409
        assert write(b, {"text": "different", "infer": "none"}).is_success
        assert (
            c.get(
                base + "/sessions/" + saved.json()["sessionId"] + "/turns", headers=b
            ).status_code
            == 404
        )
        assert (
            c.post(
                base + "/forget", headers=reader, json={"query": "bluebird"}
            ).status_code
            == 403
        )
        assert c.post(base + "/scopes", headers=a, json={"path": "org/a"}).is_success
        assert (
            c.post(
                base + "/facts", headers=b, json={**body, "scopes": ["org/a"]}
            ).status_code
            == 403
        )
        rotated = c.post(base + "/keys/admin/rotate", headers=a).json()["key"]
        assert c.get(base + "/me", headers=a).status_code == 401
    with TestClient(app) as c:
        for key, expected in [
            (reader, True),
            (b, False),
            ({"Authorization": "Bearer " + rotated}, True),
        ]:
            r = c.post(
                "/mcp",
                headers={**key, "accept": "application/json, text/event-stream"},
                json={
                    "id": 1,
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "params": {"name": "recall", "arguments": {"query": "bluebird"}},
                },
            )
            assert not r.json()["result"]["isError"], r.text
            assert ("bluebird secret" in r.text) == expected, r.text


def test_upload(users):
    a, b, _ = users
    with TestClient(app) as c:
        r = c.post(
            base + "/documents",
            files={"file": ("secret.txt", b"opacity is silver")},
            data={"metadata": '{"title":"chroma"}'},
            headers=a,
        )
        assert r.is_success, r.text
        assert "chroma" in c.get(base + "/documents", headers=a).text
        assert "chroma" not in c.get(base + "/documents", headers=b).text
        assert r.json()["status"] == "queued"
        import jobs

        jobs.process_one("a", "shared")
        response = c.post(base + "/query", json={"query": "silver"}, headers=a)
        assert "silver" in response.text, response.text
        trace = base + "/traces/" + response.json()["trace"]["traceId"]
        assert c.get(trace, headers=a).is_success
        assert c.get(trace, headers=b).status_code == 404
        assert (
            c.post(
                base + "/forget", headers=a, json={"query": "silver", "purge": "false"}
            ).status_code
            == 400
        )
        assert c.post(base + "/forget", headers=a, json={"query": "silver"}).is_success
        assert (
            c.get(base + "/documents/" + r.json()["id"] + "/raw", headers=a).status_code
            == 404
        )


def test_session_lens(users):
    a, _, reader = users
    with TestClient(app) as c:
        assert c.get(base + "//judgements", headers=reader).status_code == 404
        for team in ["a", "b"]:
            assert c.post(base + "/scopes", headers=a, json={"path": team}).is_success
            assert c.post(
                base + "/facts",
                headers=a,
                json={"text": "secret Team" + team, "infer": "none", "scopes": [team]},
            ).is_success
        r = c.post(
            base + "/chat", headers=a, json={"message": "secret", "scopes": ["a"]}
        )
        assert "Teama" in r.text and "Teamb" not in r.text, r.text


def test_mcp_roundtrip(users):
    import base64

    import jobs

    with TestClient(app) as c:

        def tool(name, **args):
            response = c.post(
                "/mcp",
                headers={**users[0], "accept": "application/json, text/event-stream"},
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": args},
                },
            )
            data = response.json()["result"]
            assert not data["isError"], data
            return data["structuredContent"]

        assert tool("remember", text="Alice is CTO.", context_id="shared")["turn_id"]
        trace = tool("recall", query="Alice")["trace_id"]
        assert tool("inspect", ref="trace:" + trace)["traceId"] == trace
        assert "CTO" in tool("context", query="Alice")["context"]
        assert tool("reflect", query="Alice")["evidence"]
        doc = tool(
            "upload",
            bytes_base64=base64.b64encode(b"Astronomy blue planet").decode(),
            filename="planet.txt",
        )
        jobs.process_one("a", "shared")
        assert tool("inspect", ref="document:" + doc["id"])["status"] == "ready"
        assert tool("forget", query="Alice", purge=True)["deleted"] > 0
        assert not tool("recall", query="Alice")["hits"]
