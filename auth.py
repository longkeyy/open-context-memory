"""Bearer keys for isolated (user_id, context_id) memory stores."""

import argparse
import hashlib
import os
import re
import secrets
import sqlite3
from contextlib import contextmanager

from fastapi import HTTPException

from common import page

READ = ("memory:read",)
WRITE = (*READ, "memory:write")
ROLES = {
    "reader": READ,
    "writer": WRITE,
    "admin": (*WRITE, "memory:forget", "grant:manage"),
}


@contextmanager
def _connect(write=False):
    db = sqlite3.connect(os.getenv("MEMORY_DB", "memory.db"), timeout=30)
    try:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS keys (
            user_id TEXT NOT NULL, context_id TEXT NOT NULL, name TEXT NOT NULL,
            digest TEXT NOT NULL UNIQUE, role TEXT NOT NULL,
            PRIMARY KEY(user_id, context_id, name))""")
        db.execute("""CREATE TABLE IF NOT EXISTS principals (
            user_id TEXT NOT NULL, context_id TEXT NOT NULL, role TEXT NOT NULL,
            PRIMARY KEY(user_id, context_id))""")
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
    finally:
        db.close()


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _new_key(db, uid, ctx, name, role):
    if not all(
        isinstance(v, str) and re.fullmatch(r"[\w@:+-][\w@:.+-]{0,127}", v)
        for v in (uid, ctx, name)
    ):
        raise HTTPException(400, "Invalid user, context or key name")
    if not isinstance(role, str) or role not in ROLES:
        raise HTTPException(400, "Invalid role")
    token = "sp-" + secrets.token_urlsafe(32)
    db.execute("INSERT OR IGNORE INTO principals VALUES (?,?,'admin')", (uid, ctx))
    try:
        db.execute(
            "INSERT INTO keys VALUES (?,?,?,?,?)",
            (uid, ctx, name, _digest(token), role),
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "Key unavailable") from exc
    return token


def create(user_id, context_id, name, role="admin"):
    with _connect(True) as db:
        return _new_key(db, user_id, context_id, name, role)


def resolve(token):
    if not isinstance(token, str) or not token.startswith("sp-"):
        raise HTTPException(401, "Unauthorized")
    with _connect() as db:
        key = db.execute(
            """SELECT k.user_id,k.context_id,k.name,k.role,p.role AS cap
                           FROM keys k JOIN principals p USING(user_id,context_id)
                           WHERE k.digest=?""",
            (_digest(token),),
        ).fetchone()
    if not key:
        raise HTTPException(401, "Unauthorized")
    role = min((key["role"], key["cap"]), key=lambda r: len(ROLES[r]))
    return key["user_id"], key["context_id"], role, key["name"]


def _role(verbs):
    for role, allowed in ROLES.items():
        if set(verbs) == set(allowed):
            return role
    raise HTTPException(400, "Unsupported grants. Use root reader, writer or admin")


def _verbs(value):
    if isinstance(value, dict):
        if set(value) - {"scope", "pattern", "verbs"} or any(
            value.get(k, "/") != "/" for k in ("scope", "pattern")
        ):
            raise HTTPException(400, "Only root grants supported")
        value = value.get("verbs")
    if (
        not isinstance(value, list)
        or not value
        or any(not isinstance(v, str) or v not in ROLES["admin"] for v in value)
    ):
        raise HTTPException(400, "Invalid grants")
    return set(value)


def _list(key, rows, p):
    values, meta = page(rows, p)
    return {key: values, "page": meta}


def handle(identity, method, path, p):
    uid, ctx, role, name = identity
    partition = (uid, ctx)
    where = " WHERE user_id=? AND context_id=?"
    with _connect(method != "GET") as db:
        principal = db.execute(
            "SELECT role FROM principals" + where, partition
        ).fetchone()
        current = db.execute(
            "SELECT role FROM keys" + where + " AND name=?", (*partition, name)
        ).fetchone()
        if (
            not principal
            or not current
            or any(
                not set(ROLES[role]).issubset(ROLES[item["role"]])
                for item in (principal, current)
            )
        ):
            raise HTTPException(401, "Unauthorized")
        cap = principal["role"]
        info = {
            "id": uid,
            "role": cap,
            "grants": list(ROLES[cap]),
            "delegationAllowed": False,
        }
        if path == "/me" and method == "GET":
            return {
                "userId": uid,
                "principalId": uid,
                "contextId": ctx,
                "keyName": name,
                "role": role,
                "principal": info,
                "principalGrants": info["grants"],
                "keyGrants": list(ROLES[current["role"]]),
                "effectiveGrants": list(ROLES[role]),
            }
        if path == "/keys" and method == "GET":
            sql = "SELECT name,role FROM keys" + where
            args = partition
            if role != "admin":
                sql += " AND name=?"
                args = (*partition, name)
            return _list(
                "keys", [dict(r) for r in db.execute(sql + " ORDER BY name", args)], p
            )
        if path == "/keys" and method == "POST":
            if set(p) - {"name", "role", "grants"} or ("role" in p and "grants" in p):
                raise HTTPException(400, "Expected name and optional role or grants")
            target = (
                _role(_verbs(p["grants"])) if "grants" in p else p.get("role", role)
            )
            if (
                not isinstance(target, str)
                or target not in ROLES
                or not set(ROLES[target]).issubset(ROLES[role])
            ):
                raise HTTPException(400, "Key cannot widen access")
            token = _new_key(db, uid, ctx, p.get("name"), target)
            return {"key": token, "name": p["name"], "role": target}
        key = re.fullmatch(r"/keys/([^/]+)(/rotate)?", path)
        if key and method == ("POST" if key[2] else "DELETE"):
            if role != "admin" and key[1] != name:
                raise HTTPException(404, "Key not found")
            args = (*partition, key[1])
            if key[2]:
                token = "sp-" + secrets.token_urlsafe(32)
                changed = db.execute(
                    "UPDATE keys SET digest=?" + where + " AND name=?",
                    (_digest(token), *args),
                )
                if (
                    changed.rowcount
                    and uid.startswith("web_")
                    and (ctx, key[1]) == ("default", "browser")
                ):
                    from accounts import _cipher, _schema

                    _schema(db)
                    db.execute(
                        "UPDATE web_accounts SET encrypted_key=? WHERE uid=?",
                        (_cipher().encrypt(token.encode()), uid),
                    )
                result = {"key": token, "name": key[1]}
            else:
                changed = db.execute("DELETE FROM keys" + where + " AND name=?", args)
                result = {"deleted": True}
            if not changed.rowcount:
                raise HTTPException(404, "Key not found")
            return result
        if path.startswith("/principals"):
            if role != "admin":
                raise HTTPException(403, "Admin required")
            root = f"/principals/{uid}"
            if path == "/principals" and method == "GET":
                return _list("principals", [info], p)
            if path in (root, root + "/effective") and method == "GET":
                return {**info, "effectiveGrants": info["grants"]}
            if path == root + "/grants" and method in ("POST", "DELETE"):
                verbs = _verbs(p)
                existing = set(ROLES[cap])
                updated = _role(
                    existing | verbs if method == "POST" else existing - verbs
                )
                db.execute(
                    "UPDATE principals SET role=?" + where, (updated, *partition)
                )
                return {"id": uid, "role": updated, "grants": list(ROLES[updated])}
    raise HTTPException(404, "Not found")


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    mint = commands.add_parser("create")
    restore = commands.add_parser(
        "restore", help="Restore principal ceiling to admin without changing key roles"
    )
    for cmd in (mint, restore):
        cmd.add_argument("user_id")
        cmd.add_argument("context_id")
    mint.add_argument("name")
    mint.add_argument("--role", choices=ROLES, default="admin")
    args = parser.parse_args()
    if args.command == "create":
        try:
            print(create(args.user_id, args.context_id, args.name, args.role))
        except HTTPException as e:
            parser.error(e.detail)
    else:
        with _connect(True) as db:
            if not db.execute(
                "UPDATE principals SET role='admin' WHERE user_id=? AND context_id=?",
                (args.user_id, args.context_id),
            ).rowcount:
                parser.error("Principal not found")


if __name__ == "__main__":
    main()
