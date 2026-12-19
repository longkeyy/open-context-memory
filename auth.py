"""Bearer keys for isolated (user_id, context_id) memory stores."""

import argparse
import hashlib
import re
import secrets

from fastapi import HTTPException
from identity import Conflict
from identity import connect as _connect

from common import page

READ = ("memory:read",)
WRITE = (*READ, "memory:write")
ROLES = {
    "reader": READ,
    "writer": WRITE,
    "admin": (*WRITE, "memory:forget", "grant:manage"),
}


MEMORY_SCOPES = frozenset((*WRITE, "memory:forget"))


def permissions(role):
    """Effective grants for either a legacy role or an already scoped credential."""
    if isinstance(role, frozenset):
        return role
    return frozenset(ROLES[role])


def scoped(value):
    if (
        not isinstance(value, list)
        or "memory:read" not in value
        or any(not isinstance(item, str) or item not in MEMORY_SCOPES for item in value)
    ):
        raise HTTPException(400, "请保留读取权限并选择有效的记忆权限")
    return frozenset(value)


def _from_db(role):
    # The existing TEXT column accepts either a named role or a tagged scope set.
    if role.startswith("scopes:"):
        return scoped(role.removeprefix("scopes:").split())
    return role


def _describe(role):
    if isinstance(role, frozenset):
        return {"role": "custom", "scopes": sorted(role)}
    return {"role": role}


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _new_key(db, uid, ctx, name, role):
    if not all(
        isinstance(v, str) and re.fullmatch(r"[\w@:+-][\w@:.+-]{0,127}", v)
        for v in (uid, ctx, name)
    ):
        raise HTTPException(400, "Invalid user, context or key name")
    if isinstance(role, frozenset):
        role = "scopes:" + " ".join(sorted(scoped(list(role))))
    elif not isinstance(role, str) or role not in ROLES:
        raise HTTPException(400, "Invalid role")
    token = "sp-" + secrets.token_urlsafe(32)
    partition = {"user_id": uid, "context_id": ctx}
    try:
        if not db.get("principals", **partition):
            db.insert("principals", **partition, role="admin")
        db.insert("keys", **partition, name=name, digest=_digest(token), role=role)
    except Conflict as exc:
        raise HTTPException(409, "Key unavailable") from exc
    return token


def create(user_id, context_id, name, role="admin"):
    with _connect(True) as db:
        return _new_key(db, user_id, context_id, name, role)


def resolve(token):
    if not isinstance(token, str) or not token.startswith("sp-"):
        raise HTTPException(401, "Unauthorized")
    with _connect() as db:
        key = db.get("keys", digest=_digest(token))
        if not key:
            raise HTTPException(401, "Unauthorized")
        principal = db.get(
            "principals", user_id=key["user_id"], context_id=key["context_id"]
        )
        if not principal:
            raise HTTPException(401, "Unauthorized")
    cap = principal["role"]
    role = _from_db(key["role"])
    if isinstance(role, frozenset):
        role = role & permissions(cap)
        if not role:
            raise HTTPException(403, "No effective permissions")
    else:
        role = min((role, cap), key=lambda r: len(ROLES[r]))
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
    partition = {"user_id": uid, "context_id": ctx}
    with _connect(method != "GET") as db:
        principal = db.get("principals", **partition)
        current = db.get("keys", **partition, name=name)
        if (
            not principal
            or not current
            or any(
                not permissions(role).issubset(permissions(_from_db(item["role"])))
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
                **_describe(role),
                "principal": info,
                "principalGrants": info["grants"],
                "keyGrants": sorted(permissions(_from_db(current["role"]))),
                "effectiveGrants": sorted(permissions(role)),
            }
        if path == "/keys" and method == "GET":
            rows = db.find("keys", **partition) if role == "admin" else [current]
            return _list(
                "keys",
                [
                    {"name": r["name"], **_describe(_from_db(r["role"]))}
                    for r in sorted(rows, key=lambda row: row["name"])
                ],
                p,
            )
        if path == "/keys" and method == "POST":
            options = set(p) - {"name"}
            if len(options) > 1 or not options <= {"role", "grants", "scopes"}:
                raise HTTPException(
                    400, "Expected name and optional role, grants or scopes"
                )
            target = role
            if "scopes" in p:
                target = scoped(p["scopes"])
            elif "grants" in p:
                target = _role(_verbs(p["grants"]))
            elif "role" in p:
                target = p["role"]
                if not isinstance(target, str) or target not in ROLES:
                    raise HTTPException(400, "Invalid role")
            if not permissions(target) <= permissions(role):
                raise HTTPException(400, "Key cannot widen access")
            token = _new_key(db, uid, ctx, p.get("name"), target)
            return {"key": token, "name": p["name"], **_describe(target)}
        key = re.fullmatch(r"/keys/([^/]+)(/rotate)?", path)
        if key and method == ("POST" if key[2] else "DELETE"):
            if role != "admin" and key[1] != name:
                raise HTTPException(404, "Key not found")
            fields = {**partition, "name": key[1]}
            if key[2]:
                record = db.get("keys", **fields)
                if not record:
                    raise HTTPException(404, "Key not found")
                token = "sp-" + secrets.token_urlsafe(32)
                db.put("keys", **{**record, "digest": _digest(token)})
                if uid.startswith("web_") and (ctx, key[1]) == ("default", "browser"):
                    from accounts import _save_key

                    _save_key(db, uid, token)
                return {"key": token, "name": key[1]}
            if not db.delete("keys", **fields):
                raise HTTPException(404, "Key not found")
            return {"deleted": True}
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
                db.put("principals", **partition, role=updated)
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
            partition = {"user_id": args.user_id, "context_id": args.context_id}
            if not db.get("principals", **partition):
                parser.error("Principal not found")
            db.put("principals", **partition, role="admin")


if __name__ == "__main__":
    main()
