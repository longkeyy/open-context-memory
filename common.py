import base64
import hashlib
import json

from fastapi import HTTPException


def clauses(x):
    if not x:
        return []
    if isinstance(x, str):
        x = [x]
    if not isinstance(x, list):
        raise HTTPException(400, "Invalid scopes")
    out = []
    for group in x:
        if isinstance(group, str):
            group = [group]
        if (
            not isinstance(group, list)
            or not group
            or any(not isinstance(v, str) or not v.strip() for v in group)
        ):
            raise HTTPException(400, "Invalid scope")
        out.append([v.strip("/") or "/" for v in group])
    return out


def visible(scopes, lens):
    filters = clauses(lens)
    return not filters or any(
        all(any(f == "/" or f == s or s.startswith(f + "/") for s in group) for f in q)
        for q in filters
        for group in (clauses(scopes) or [["/"]])
    )


def page(rows, p):
    try:
        limit = min(500, int(p.get("limit", 100)))
        if limit < 1:
            raise ValueError
        fp = hashlib.sha256(
            json.dumps(
                {k: v for k, v in p.items() if k not in ("count", "cursor", "limit")},
                sort_keys=True,
                default=str,
            ).encode()
        ).hexdigest()
        start = 0
        if p.get("cursor"):
            prev, last = json.loads(base64.urlsafe_b64decode(p["cursor"]))
            if fp != prev:
                raise ValueError
            start = next(i for i, row in enumerate(rows, 1) if marker(row) == last)
    except (ValueError, TypeError, StopIteration, KeyError):
        raise HTTPException(400, "Invalid limit or cursor")
    chunk = rows[start : start + limit]
    meta = {"hasMore": start + limit < len(rows)}
    if meta["hasMore"]:
        meta["nextCursor"] = base64.urlsafe_b64encode(
            json.dumps([fp, marker(chunk[-1])]).encode()
        ).decode()
    if str(p.get("count")).lower() == "true":
        meta["totalSize"] = len(rows)
    return chunk, meta


def marker(row):
    if isinstance(row, dict) and "id" in row:
        return row["id"]
    return hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()
