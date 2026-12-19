"""One revisioned JSON snapshot per (user, Context), committed by compare-and-swap.

MEMORY_DB defaults to memory.db. Set SURREALDB_URL (origin), SURREALDB_USER,
SURREALDB_PASS, SURREALDB_NS and SURREALDB_DB (both default to memory) to
use a pre-created SCHEMALESS memory_partition table for snapshots.
"""

import base64
import hashlib
import json
import os
import sqlite3
from contextlib import closing, contextmanager

import httpx
from fastapi import HTTPException


def _encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _conflict():
    raise HTTPException(409, "Concurrent memory write, retry request")


def _unavailable():
    raise HTTPException(503, "Memory store unavailable")


def _sqlite(key, filename, write=None):
    try:
        with closing(sqlite3.connect(filename, timeout=10)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS memory_partitions (
                partition_key TEXT PRIMARY KEY, revision INTEGER NOT NULL, payload TEXT NOT NULL
            )""")
            if write is None:
                return db.execute(
                    "SELECT revision, payload FROM memory_partitions WHERE partition_key=?",
                    (key,),
                ).fetchone()
            revision, payload = write[:2]
            if revision:
                result = db.execute(
                    """UPDATE memory_partitions SET revision=revision+1, payload=?
                    WHERE partition_key=? AND revision=?""",
                    (payload, key, revision),
                )
            else:
                result = db.execute(
                    """INSERT INTO memory_partitions VALUES (?, 1, ?)
                    ON CONFLICT(partition_key) DO NOTHING""",
                    (key, payload),
                )
            if result.rowcount != 1:
                _conflict()
    except sqlite3.Error:
        _unavailable()


def _projection(key, rows):
    nodes = {}
    graph = {"attributes": [], "relations": []}
    for row in rows:
        kind = row.get("kind")
        if kind not in ("entity", "attribute", "relation") or row.get("forgottenAt"):
            continue
        scopes = row.get("scopes", [])
        data = {k: v for k, v in row.items() if k != "id"}
        data.update(tenant=key, rowId=row["id"])
        for field in ["entity", "target"] if kind == "relation" else ["entity"]:
            ref = row[field]
            node = hashlib.sha256(_encode([key, scopes, ref]).encode()).hexdigest()
            data[field] = node
            nodes.setdefault(
                node,
                {
                    "tenant": key,
                    "entity": node,
                    "ref": ref,
                    "scopes": scopes,
                    "name": ref.split("/")[-1],
                },
            )
            if kind == "entity":
                nodes[node].update(data, ref=ref)
        if kind != "entity":
            graph[kind + "s"].append(data)
    graph["nodes"] = list(nodes.values())
    encoded = base64.b64encode(_encode(graph).encode()).decode()
    return f"""
        LET $graph = encoding::json::decode(<string>encoding::base64::decode('{encoded}'));
        DELETE memory_relation WHERE tenant='{key}';
        DELETE memory_attribute WHERE tenant='{key}';
        DELETE memory_entity WHERE tenant='{key}';
        FOR $node IN $graph.nodes {{
            CREATE type::record('memory_entity', $node.entity) CONTENT $node;
        }};
        FOR $attr IN $graph.attributes {{
            CREATE memory_attribute CONTENT object::extend($attr, {{entity: type::record('memory_entity', $attr.entity)}});
        }};
        FOR $edge IN $graph.relations {{
            LET $src = type::record('memory_entity', $edge.entity);
            LET $dst = type::record('memory_entity', $edge.target);
            RELATE $src->memory_relation->$dst CONTENT $edge;
        }};
    """


def _surreal(key, url, write=None):
    # Only hex, integers and base64 enter the statement. User-supplied identifiers
    # and JSON must never be interpolated directly into SurrealQL.
    record = "memory_partition:p_" + key
    if write is None:
        sql = f"SELECT rev, payload FROM {record};"
    else:
        revision, payload = write[:2]
        data = base64.b64encode(payload.encode()).decode()
        verb = "UPDATE" if revision else "CREATE"
        predicate = f" WHERE rev={revision}" if revision else ""
        projection = _projection(key, write[2]) if write[2] is not None else ""
        sql = f"""
            BEGIN TRANSACTION;
            LET $saved = ({verb} {record} SET rev={revision + 1}, payload='{data}'{predicate} RETURN rev);
            IF array::len($saved)=0 {{ THROW "stale_partition" }};
            {projection}
            COMMIT TRANSACTION;
        """
    results = surreal_query(url, sql, write=bool(write))
    try:
        if write:
            return
        result = results[0]
        rows = result["result"]
        if not isinstance(rows, list):
            _unavailable()
        if not rows:
            return None
        return int(rows[0]["rev"]), base64.b64decode(
            rows[0]["payload"], validate=True
        ).decode()
    except (httpx.HTTPError, KeyError, ValueError, IndexError, TypeError):
        _unavailable()


@contextmanager
def partition(user_id, context_id):
    key = hashlib.sha256(_encode([user_id, context_id]).encode()).hexdigest()
    url = os.getenv("SURREALDB_URL")
    backend, address = (
        (_surreal, url) if url else (_sqlite, os.getenv("MEMORY_DB", "memory.db"))
    )
    revision, before = backend(key, address) or (0, "{}")
    state = json.loads(before)
    graph_before = _encode(state.get("rows", [])) if url else None
    yield state
    after = _encode(state)
    if before != after:
        rows = state.get("rows", [])
        changed = url and _encode(rows) != graph_before
        backend(key, address, (revision, after, rows if changed else None))


def surreal_query(url, sql, write=False):
    try:
        response = httpx.post(
            url.rstrip("/") + "/sql",
            headers={
                "Accept": "application/json",
                "Content-Type": "text/plain",
                "surreal-ns": os.getenv("SURREALDB_NS", "memory"),
                "surreal-db": os.getenv("SURREALDB_DB", "memory"),
            },
            auth=(os.environ["SURREALDB_USER"], os.environ["SURREALDB_PASS"]),
            content=sql,
            timeout=30,
            trust_env=False,
        )
        response.raise_for_status()
        results = response.json()
        if not results:
            _unavailable()
        failures = [r for r in results if r["status"] != "OK"]
        if failures:
            if write and any(
                r.get("kind") in {"AlreadyExists", "Conflict"}
                or (r.get("kind") == "Thrown" and "stale_partition" in r["result"])
                for r in failures
            ):
                _conflict()
            _unavailable()
        return results
    except (httpx.HTTPError, KeyError, ValueError, IndexError, TypeError):
        _unavailable()
