"""Run with uv run --with 'surrealdb[memory]' python sdk_smoke.py."""

import os
import socket
import tempfile
import threading
import time

import uvicorn
from surrealdb.memory import Memory

import auth


def connect():
    return Memory(
        os.environ["SURREAL_MEMORY_CONTEXT_ID"],
        endpoint=os.environ["SURREAL_MEMORY_URL"],
        api_key=os.environ["SURREAL_MEMORY_API_KEY"],
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder, socket.socket() as sock:
        for name in (
            "SURREALDB_URL",
            "MEMORY_MODEL",
            "MEMORY_EMBED_MODEL",
            "MEMORY_JUDGE_PATTERN",
        ):
            os.environ.pop(name, None)
        os.environ["MEMORY_DB"] = folder + "/test.db"
        sock.bind(("127.0.0.1", 0))
        os.environ.update(
            SURREAL_MEMORY_URL=f"http://127.0.0.1:{sock.getsockname()[1]}",
            SURREAL_MEMORY_CONTEXT_ID="custom",
            SURREAL_MEMORY_API_KEY=auth.create("alice", "custom", "demo"),
        )
        server = uvicorn.Server(uvicorn.Config("service:app", log_level="warning"))
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            for i in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            with connect() as m:
                print(m.whoami())
                print(m.remember("Alice is the CTO.", infer="full"))
                result = m.recall("Alice")
                assert result.hits and "CTO" in str(result.hits), result
                print(m.query_context("Alice"))
                print(m.reflect("Alice"))
                print(m.forget("Alice", purge=True))
                assert not m.recall("Alice").hits
        finally:
            server.should_exit = True
            thread.join(5)
