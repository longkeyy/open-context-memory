"""Stateless MCP Streamable HTTP adapter over the authenticated REST dispatcher."""

import base64
import binascii
import inspect
import json
import re
from contextlib import asynccontextmanager

from fastapi import HTTPException
from jsonschema import Draft202012Validator
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.shared.exceptions import McpError
from starlette.concurrency import run_in_threadpool

TEXT = {"type": "string", "minLength": 1, "pattern": r"\S"}
STRINGS = {"type": "array", "items": TEXT, "minItems": 1}
REGION = {"anyOf": [TEXT, STRINGS, {"type": "array", "items": STRINGS, "minItems": 1}]}
WRITE = {"scope": REGION, "scopes": REGION}
READ = {"lens": REGION, "query": TEXT}
LABELS = {"labels": {"type": "array", "items": TEXT}}
K = {"type": "integer", "default": 10, "minimum": 1, "maximum": 50}
FLAG = {"type": "boolean", "default": False}


def tool(name, description, fields, *required, **rules):
    return types.Tool(
        name=name,
        description=description,
        inputSchema={
            "type": "object",
            "properties": {"context_id": TEXT, **fields},
            "required": list(required),
            "additionalProperties": False,
            **rules,
        },
    )


TOOLS = [
    tool(
        "remember",
        "Store text or structured triples. Use preview to extract without saving.",
        {
            **WRITE,
            **LABELS,
            "text": TEXT,
            "session_id": TEXT,
            "infer": {
                "type": "string",
                "enum": ["full", "triples", "preview", "none"],
                "default": "full",
            },
            "observed_at": {"type": "string", "format": "date-time"},
            "memory_category": {"enum": ["identity", "knowledge", "context"]},
            "triples": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "required": ["entity"],
                    "properties": {
                        "entity": {
                            "type": "object",
                            "required": ["type", "name"],
                            "properties": {"type": TEXT, "name": TEXT},
                        },
                        "key": TEXT,
                        "value": {},
                        "target": {"type": "object"},
                        "verb": TEXT,
                    },
                },
            },
        },
        oneOf=[
            {
                "required": ["text"],
                "properties": {"infer": {"enum": ["none", "preview", "full"]}},
            },
            {
                "required": ["infer", "triples"],
                "properties": {"infer": {"const": "triples"}},
            },
        ],
    ),
    tool(
        "recall",
        "Rank relevant facts and document passages.",
        {
            **READ,
            **LABELS,
            "k": K,
            "mode": {
                "enum": ["vector", "bm25", "graph", "hybrid"],
                "default": "hybrid",
            },
            "asOf": TEXT,
            "atInstant": TEXT,
        },
        "query",
    ),
    tool(
        "context",
        "Build a markdown prompt from matching memories.",
        {**READ, **LABELS, "k": K},
        "query",
    ),
    tool(
        "reflect",
        "Find patterns across memories. Persist saves the result.",
        {**READ, "persist": FLAG},
        "query",
    ),
    tool(
        "forget",
        "Forget matched memories. Purge irreversibly erases history.",
        {**READ, "purge": FLAG},
        "query",
    ),
    tool(
        "upload",
        "Ingest base64 document bytes. Inspect document:<id> to check status.",
        {
            **WRITE,
            **LABELS,
            "title": TEXT,
            "source": TEXT,
            "mime_type": TEXT,
            "filename": TEXT,
            "bytes_base64": TEXT,
        },
        "bytes_base64",
    ),
    tool(
        "inspect",
        "Look up entity:<type>/<name>, trace:<id> or document:<id>.",
        {"ref": TEXT},
        "ref",
    ),
]
VALIDATORS = {t.name: Draft202012Validator(t.inputSchema) for t in TOOLS}
POST = {
    "remember": "/facts",
    "recall": "/query",
    "context": "/context",
    "reflect": "/reflect",
    "forget": "/forget",
    "upload": "/documents",
}


def route(name, params):
    if name == "inspect":
        kind, _, ref = params.pop("ref").partition(":")
        roots = {"entity": "/entities/", "document": "/documents/", "trace": "/traces/"}
        parts = ref.split("/")
        if (
            kind not in roots
            or len(parts) != (2 if kind == "entity" else 1)
            or any(p in ("", ".", "..") or "\x00" in p for p in parts)
        ):
            raise HTTPException(400, "Invalid reference")
        return "GET", roots[kind] + ref
    if "scope" in params:
        if "scopes" in params:
            raise HTTPException(400, "Choose scope or scopes")
        params["scopes"] = params.pop("scope")
    if name == "upload":
        try:
            params["file"] = base64.b64decode(params.pop("bytes_base64"), validate=True)
        except (ValueError, binascii.Error):
            raise HTTPException(400, "Invalid base64 document") from None
    return "POST", POST[name]


def output(name, data):
    if name == "inspect":
        return data
    result = {re.sub(r"([A-Z])", r"_\1", k).lower(): v for k, v in data.items()}
    if name == "remember":
        result["trace_id"] = result.get("turn_id", "")
    elif name == "forget":
        result["trace_id"] = ""
    elif name != "upload":
        result.setdefault("trace_id", (data.get("trace") or {}).get("traceId", ""))
    return result


class MemoryMCP:
    def __init__(self, server):
        self.server = server

    @asynccontextmanager
    async def run(self):
        # Allow an 8 MiB document plus base64 expansion on SDKs with body limits.
        options = {}
        if (
            "max_request_body_size"
            in inspect.signature(StreamableHTTPSessionManager).parameters
        ):
            options["max_request_body_size"] = 12 * 1024 * 1024
        self.manager = StreamableHTTPSessionManager(
            self.server, stateless=True, json_response=True, **options
        )
        async with self.manager.run():
            yield

    async def __call__(self, scope, receive, send):
        await self.manager.handle_request(scope, receive, send)


def make_mcp(dispatch):
    server = Server("agent-memory")

    @server.list_tools()
    async def list_tools():
        return TOOLS

    # The default SDK decorator converts protocol faults into tool results.
    # Install the low-level handler to retain JSON-RPC method and param errors.
    async def call(request):
        name = request.params.name
        params = dict(request.params.arguments or {})
        if name not in VALIDATORS:
            raise McpError(types.ErrorData(code=-32601, message="Unknown tool"))
        if not VALIDATORS[name].is_valid(params):
            raise McpError(
                types.ErrorData(code=-32602, message=f"Invalid arguments for {name}")
            )
        failed = False
        try:
            identity = server.request_context.request.scope.get("identity")
            if not identity or params.pop("context_id", identity[1]) != identity[1]:
                raise HTTPException(401, "Unauthorized")
            method, path = route(name, params)
            data = await run_in_threadpool(dispatch, identity, method, path, params)
            payload = output(name, data)
        except HTTPException as exc:
            failed = True
            detail = str(exc.detail) if exc.status_code < 500 else "Server error"
            payload = {"error": {"status": exc.status_code, "message": detail}}
        except Exception:  # noqa: BLE001 - redact unexpected errors at the protocol boundary
            failed = True
            payload = {"error": {"status": 500, "message": "Server error"}}
        return types.ServerResult(
            types.CallToolResult(
                content=[
                    types.TextContent(
                        type="text", text=json.dumps(payload, ensure_ascii=False)
                    )
                ],
                structuredContent=payload,
                isError=failed,
            )
        )

    server.request_handlers[types.CallToolRequest] = call
    return MemoryMCP(server)
