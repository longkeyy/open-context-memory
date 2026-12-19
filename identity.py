"""Identity records in the configured memory backend, with optimistic SurrealDB writes."""

import base64
import hashlib
import os
import sqlite3
from contextlib import closing, contextmanager

from fastapi import HTTPException

import store

# Columns and natural primary keys are fixed here; callers never supply SQL identifiers.
TABLES = {
    "principals": ("user_id context_id role", 2),
    "keys": ("user_id context_id name digest role", 3),
    "web_accounts": ("email uid salt verifier encrypted_key", 1),
    "web_sessions": ("digest uid expires", 1),
    "oauth_clients": ("id name redirects created", 1),
    "oauth_pending": ("id client body expires", 1),
    "oauth_grants": ("id uid client resource redirect scopes created expires", 1),
    "oauth_tokens": ("digest gid kind expires challenge used", 1),
}
UNIQUE = {
    "keys": "digest",
    "web_accounts": "uid",
    "oauth_grants": "uid,client,resource",
}
BINARY = {"salt", "verifier", "encrypted_key"}


class Conflict(Exception):
    pass


def fields(table):
    return TABLES[table][0].split()


def primary(table, row):
    return {k: row[k] for k in fields(table)[: TABLES[table][1]]}


class Repository:
    def get(self, table, **filters):
        return next(iter(self.find(table, **filters)), None)

    def insert(self, table, **row):
        if self.get(table, **primary(table, row)):
            raise Conflict
        self.put(table, **row)


class Local(Repository):
    def __init__(self, db):
        self.db = db
        for table, (_, size) in TABLES.items():
            cols = fields(table)
            definitions = [
                f"{col} "
                + (
                    "BLOB"
                    if col in BINARY
                    else "INTEGER"
                    if col in ("created", "expires", "used")
                    else "TEXT"
                )
                for col in cols
            ]
            definitions.append("PRIMARY KEY(" + ",".join(cols[:size]) + ")")
            if table in UNIQUE:
                definitions.append("UNIQUE(" + UNIQUE[table] + ")")
            db.execute(
                f"CREATE TABLE IF NOT EXISTS {table} (" + ",".join(definitions) + ")"
            )

    def match(self, op, table, filters):
        if not filters.keys() <= set(fields(table)):
            raise ValueError
        condition = " AND ".join(f"{k}=?" for k in filters) or "1"
        return self.db.execute(
            f"{op} FROM {table} WHERE {condition}", tuple(filters.values())
        )

    def find(self, table, **filters):
        return [dict(r) for r in self.match("SELECT *", table, filters)]

    def delete(self, table, **filters):
        return self.match("DELETE", table, filters).rowcount

    def put(self, table, **row):
        if set(row) != set(fields(table)):
            raise ValueError
        keys = primary(table, row)
        changes = ",".join(f"{col}=excluded.{col}" for col in row if col not in keys)
        try:
            self.db.execute(
                f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' for _ in row)}) ON CONFLICT ({','.join(keys)}) DO UPDATE SET {changes}",
                tuple(row.values()),
            )
        except sqlite3.IntegrityError as exc:
            raise Conflict from exc


def literal(obj):
    data = base64.b64encode(store._encode(obj).encode()).decode()
    return f"encoding::json::decode(<string>encoding::base64::decode('{data}'))"


def record(table, row):
    return (
        "iam_"
        + table
        + ":r_"
        + hashlib.sha256(store._encode(primary(table, row)).encode()).hexdigest()
    )


class Surreal(Repository):
    def __init__(self, url, write):
        self.url = url
        self.pending = {}
        if write:
            revisions = self.query("SELECT VALUE rev FROM iam_meta:version;")
            if not revisions:
                raise HTTPException(503, "Initialize identity tables with schema.surql")
            self.revision = revisions[0]

    def query(self, sql):
        return store.surreal_query(self.url, sql)[-1]["result"]

    def find(self, table, **filters):
        if not filters.keys() <= set(fields(table)):
            raise ValueError
        source = "iam_" + table
        if set(fields(table)[: TABLES[table][1]]) <= filters.keys():
            source = record(table, filters)
        where = (
            " AND ".join(f"entry.{k} = {literal(v)}" for k, v in filters.items())
            or "true"
        )
        rows = {}
        for row in self.query(f"SELECT VALUE entry FROM {source} WHERE {where};"):
            for k in BINARY.intersection(row):
                row[k] = base64.b64decode(row[k], validate=True)
            rows[record(table, row)] = row
        for rid, (name, row) in self.pending.items():
            if name == table:
                rows.pop(rid, None)
                if row and all(row[k] == v for k, v in filters.items()):
                    rows[rid] = row.copy()
        return list(rows.values())

    def put(self, table, **row):
        if set(row) != set(fields(table)):
            raise ValueError
        self.pending[record(table, row)] = (table, row.copy())

    def delete(self, table, **filters):
        rows = self.find(table, **filters)
        for row in rows:
            self.pending[record(table, row)] = (table, None)
        return len(rows)

    def commit(self):
        if not self.pending:
            return
        # A concurrent rotation/revocation must invalidate decisions based on stale rows.
        revision = int(self.revision)
        parts = [
            "BEGIN TRANSACTION;",
            f"LET $updated = (UPDATE iam_meta:version SET rev+=1 WHERE rev={revision} RETURN rev);",
            'IF array::len($updated)=0 { THROW "stale_partition" };',
        ]
        for rid, (_, row) in self.pending.items():
            if row is None:
                parts.append(f"DELETE {rid};")
        for rid, (_, row) in self.pending.items():
            if row:
                data = {
                    k: base64.b64encode(v).decode() if k in BINARY else v
                    for k, v in row.items()
                }
                parts.append(f"UPSERT {rid} SET entry={literal(data)};")
        parts.append("COMMIT TRANSACTION;")
        store.surreal_query(self.url, "\n".join(parts), write=True)


@contextmanager
def connect(write=False):
    url = os.getenv("SURREALDB_URL")
    if url:
        repo = Surreal(url, write)
        yield repo
        if write:
            repo.commit()
        return
    with (
        closing(sqlite3.connect(os.getenv("MEMORY_DB", "memory.db"), timeout=30)) as db,
        db,
    ):
        db.row_factory = sqlite3.Row
        repo = Local(db)
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield repo
