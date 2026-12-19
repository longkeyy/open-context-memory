import sqlite3
from contextlib import closing, contextmanager

import pytest
from cryptography.fernet import Fernet

import migration


@pytest.fixture
def source(tmp_path, monkeypatch):
    path = tmp_path / "a ? b.db"
    key = Fernet.generate_key()
    (tmp_path / "target.db.fernet").write_bytes(key)
    monkeypatch.setenv("MEMORY_DB", str(tmp_path / "target.db"))
    monkeypatch.setenv("SURREALDB_URL", "https://invalid.example")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE web_accounts (email,uid,salt,verifier,encrypted_key)")
        db.execute(
            "INSERT INTO web_accounts VALUES (?,?,?,?,?)",
            ("a@example.org", "u", b"\x00\xff", b"v", Fernet(key).encrypt(b"sp-test")),
        )
        db.execute("CREATE TABLE memory_partitions (partition_key, revision, payload)")
        db.execute(
            "INSERT INTO memory_partitions VALUES (?,?,?)", ("a" * 64, 4, '{"rows":[]}')
        )
    return path


@pytest.fixture
def destination(monkeypatch):
    class Target:
        def __init__(self):
            self.records = {name: [] for name in migration.identity.TABLES}
            self.memory = {}

        def find(self, table):
            return self.records[table]

        def insert(self, table, **row):
            self.records[table].append(row)

        def surreal(self, key, url, write=None):
            if write:
                assert write[0] == 0 and write[2] == []
                self.memory[key] = (1, write[1])
            else:
                return self.memory.get(key)

    target = Target()

    @contextmanager
    def connect(write=False):
        yield target

    monkeypatch.setattr(migration.identity, "connect", connect)
    monkeypatch.setattr(migration.store, "_surreal", target.surreal)
    monkeypatch.setattr(migration, "_check_memory_empty", lambda url: None)
    return target


def test_preview_then_verify(source, destination):
    before = source.read_bytes()
    counts = migration.migrate(source)
    assert counts["memory_partitions"] == counts["web_accounts"] == 1
    assert not destination.memory and not any(destination.records.values())
    assert migration.migrate(source, apply=True) == counts
    assert destination.records["web_accounts"][0]["salt"] == b"\x00\xff"
    assert destination.memory["a" * 64] == (1, '{"rows":[]}')
    assert source.read_bytes() == before
    with pytest.raises(migration.MigrationError, match="empty identity"):
        migration.migrate(source, apply=True)


def test_fail_closed(source, destination, monkeypatch):
    monkeypatch.delenv("SURREALDB_URL")
    with pytest.raises(migration.MigrationError, match="SURREALDB_URL"):
        migration.migrate(source, True)
    monkeypatch.setenv("SURREALDB_URL", "https://invalid.example")
    source.with_name("target.db.fernet").write_bytes(Fernet.generate_key())
    with pytest.raises(migration.MigrationError, match="account key"):
        migration.migrate(source, True)
    assert not destination.memory and not any(destination.records.values())


def test_invalid_partition(source, destination):
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("UPDATE memory_partitions SET partition_key='not-a-hash'")
    with pytest.raises(migration.MigrationError, match="partition key"):
        migration.migrate(source, True)
    assert not destination.memory and not any(destination.records.values())


def test_verification_detects_mismatch(source, destination, monkeypatch):
    monkeypatch.setattr(migration.store, "_surreal", lambda *args: None)
    with pytest.raises(migration.MigrationError, match="verification failed"):
        migration.migrate(source, True)


def test_nonempty_graph_stops_migration(monkeypatch):
    rows = [{"status": "OK", "result": []} for _ in range(4)]
    rows[2]["result"] = [{"id": "memory_attribute:old"}]
    monkeypatch.setattr(migration.store, "surreal_query", lambda url, query: rows)
    with pytest.raises(migration.MigrationError, match="empty"):
        migration._check_memory_empty("https://invalid.example")
