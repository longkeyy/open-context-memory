from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.routing import Route

from transport import make_mcp


@pytest.fixture
def rpc():
    calls = []

    def dispatch(identity, method, path, p):
        calls.append((identity, method, path, p))
        if path == "/traces/missing":
            raise HTTPException(404, "Missing trace")
        return {"turnId": "turn", "contentHash": "hash", "trace": {"traceId": "t"}}

    mcp = make_mcp(dispatch)

    @asynccontextmanager
    async def lifespan(app):
        async with mcp.run():
            yield

    app = FastAPI(lifespan=lifespan)

    @app.middleware("http")
    async def bind(request, call_next):
        request.scope["identity"] = (request.headers["user"], "demo", "admin")
        return await call_next(request)

    app.router.routes.append(Route("/mcp", mcp))
    with TestClient(app) as client:

        def send(method, params, user="alice"):
            res = client.post(
                "/mcp",
                headers={"accept": "application/json, text/event-stream", "user": user},
                json={"jsonrpc": "2.0", "method": method, "params": params, "id": 1},
            )
            assert res.status_code == 200, res.text
            return res.json()

        initialized = send(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "clientInfo": {"name": "test", "version": "1"},
                "capabilities": {},
            },
        )
        assert "tools" in initialized["result"]["capabilities"]
        yield send, calls


def test_streamable_http(rpc):
    send, calls = rpc
    tools = send("tools/list", {})["result"]["tools"]
    assert {t["name"] for t in tools} == {
        "remember",
        "recall",
        "reflect",
        "context",
        "forget",
        "inspect",
        "upload",
    }
    args = {"context_id": "demo", "text": "note", "scope": [["a", "b"]]}
    stored = send("tools/call", {"name": "remember", "arguments": args})["result"]
    assert stored["structuredContent"]["trace_id"] == "turn"
    assert calls[-1] == (
        ("alice", "demo", "admin"),
        "POST",
        "/facts",
        {"text": "note", "scopes": [["a", "b"]]},
    )
    upload = send(
        "tools/call", {"name": "upload", "arguments": {"bytes_base64": "YWJj"}}, "bob"
    )
    assert upload["result"]["structuredContent"]["content_hash"] == "hash"
    assert calls[-1][0][0] == "bob"
    assert calls[-1][-1]["file"] == b"abc"
    send("tools/call", {"name": "inspect", "arguments": {"ref": "entity:person/alice"}})
    assert calls[-1][1:3] == ("GET", "/entities/person/alice")


def test_errors(rpc):
    send, calls = rpc

    def tool(name, **params):
        return send("tools/call", {"name": name, "arguments": params})

    assert tool("bogus")["error"]["code"] == -32601
    assert tool("recall", query="a", k=51)["error"]["code"] == -32602
    assert tool("forget", query=" ")["error"]["code"] == -32602
    masked = tool("recall", context_id="other", query="q")["result"]
    assert masked["isError"] and masked["structuredContent"]["error"]["status"] == 401
    assert not calls
    assert (
        tool("inspect", ref="trace:missing")["result"]["structuredContent"]["error"][
            "status"
        ]
        == 404
    )
