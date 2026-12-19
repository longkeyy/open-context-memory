"""Offline SQLite to SurrealDB import. Stop all writers and back up both stores.

Without --apply, inspect only the source. Applying requires an empty, provisioned
database and the original browser key at MEMORY_DB.fernet. Each memory partition
commits separately. On failure discard the partial target and retry in a new one.
No source records or key files are modified.
"""

import argparse
import json
import os
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

import identity
import store


class MigrationError(Exception):
    pass


def _check_memory_empty(url):
    query = "".join(
        f"SELECT id FROM {table} LIMIT 1;"
        for table in (
            "memory_partition",
            "memory_entity",
            "memory_attribute",
            "memory_relation",
        )
    )
    results = store.surreal_query(url, query)
    if len(results) != 4 or any(
        entry["status"] != "OK" or entry["result"] != [] for entry in results
    ):
        raise MigrationError("Expected empty, provisioned memory tables")


def _verify_cipher(accounts):
    if not accounts:
        return
    try:
        cipher = Fernet(
            Path(os.getenv("MEMORY_DB", "memory.db") + ".fernet").read_bytes()
        )
        for record in accounts:
            cipher.decrypt(record["encrypted_key"])
    except (OSError, InvalidToken, ValueError, TypeError):
        raise MigrationError(
            "Original account key required at MEMORY_DB.fernet"
        ) from None


def _partitions(db):
    for key, payload in db.execute(
        "SELECT partition_key,payload FROM memory_partitions"
    ):
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key):
            raise MigrationError("Invalid partition key")
        data = json.loads(payload)
        if not isinstance(data, dict) or not isinstance(data.get("rows", []), list):
            raise MigrationError("Invalid partition payload")
        yield key, payload, data.get("rows", [])


def _compare(records):
    return Counter(tuple(sorted(row.items())) for row in records)


def migrate(source, apply=False):
    with closing(
        sqlite3.connect(Path(source).resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        tables = {
            r[0]
            for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if not tables.intersection({*identity.TABLES, "memory_partitions"}):
            raise MigrationError("No recognized memory tables")
        records = {
            name: [dict(row) for row in db.execute(f'SELECT * FROM "{name}"')]
            if name in tables
            else []
            for name in identity.TABLES
        }
        counts = {name: len(rows) for name, rows in records.items()}
        has_memory = "memory_partitions" in tables
        counts["memory_partitions"] = (
            sum(1 for _ in _partitions(db)) if has_memory else 0
        )
        if not apply:
            return counts
        url = os.getenv("SURREALDB_URL")
        if not url:
            raise MigrationError("SURREALDB_URL required for --apply")
        _verify_cipher(records.get("web_accounts"))
        _check_memory_empty(url)
        with identity.connect(write=True) as dest:
            if any(dest.find(name) for name in identity.TABLES):
                raise MigrationError("Expected empty identity tables")
            for name, rows in records.items():
                for record in rows:
                    dest.insert(name, **record)
        with identity.connect() as dest:
            for name, rows in records.items():
                if _compare(rows) != _compare(dest.find(name)):
                    raise MigrationError(f"Verification failed for {name}")
        if has_memory:
            for key, payload, rows in _partitions(db):
                store._surreal(key, url, (0, payload, rows))
                if store._surreal(key, url) != (1, payload):
                    raise MigrationError("Memory verification failed")
        return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--apply", action="store_true", help="Write and verify records")
    args = parser.parse_args()
    try:
        counts = migrate(args.source, args.apply)
    except MigrationError as exc:
        parser.error(str(exc))
    except (
        sqlite3.Error,
        identity.Conflict,
        HTTPException,
        ValueError,
        KeyError,
        TypeError,
        OSError,
    ) as exc:
        parser.error(
            f"Migration failed ({type(exc).__name__}). Check source, credentials and target."
        )
    print(
        json.dumps({"mode": "verified" if args.apply else "dry-run", "counts": counts})
    )


if __name__ == "__main__":
    main()
