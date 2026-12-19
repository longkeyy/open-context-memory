"""Public OAuth clients using authorization code with S256 and rotating refresh tokens."""

import base64
import hashlib
import json
import os
import re
import secrets
import time
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlencode, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

import accounts
import auth
from identity import connect

router = APIRouter()
web = APIRouter(prefix="/account", dependencies=[Depends(accounts.guard)])
SCOPES = tuple(v for v in auth.ROLES["admin"] if v in auth.MEMORY_SCOPES)
NO_CACHE = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "Referrer-Policy": "no-referrer",
}
ACCESS = 3600
LIFETIME = 30 * 86400


def safe_url(uri):
    if (
        not isinstance(uri, str)
        or len(uri) > 2048
        or not re.fullmatch(r"[!-~]+", uri)
        or any(c in uri for c in "#\\")
    ):
        return False
    try:
        url = urlsplit(uri)
        if (
            not url.hostname
            or url.username is not None
            or "%" in url.netloc
            or url.port == 0
        ):
            return False
        if any(
            k in {"code", "state", "error", "iss"}
            for k, _ in parse_qsl(url.query, keep_blank_values=True)
        ):
            return False
        return url.scheme == "https" or (
            url.scheme == "http" and url.hostname in ("127.0.0.1", "localhost", "::1")
        )
    except ValueError:
        return False


def issuer():
    url = os.environ.get("OCM_PUBLIC_URL", "http://127.0.0.1:18120").rstrip("/")
    if not safe_url(url) or urlsplit(url).path or "?" in url:
        raise HTTPException(503, "Invalid OCM_PUBLIC_URL")
    return url


def resource(request):
    path = request["path"] if isinstance(request, dict) else request.scope["path"]
    return issuer() + ("/api/v1" if path.startswith("/api/v1/") else "/mcp")


def challenge(request, scope=None):
    base = issuer()
    path = resource(request)[len(base) :]
    value = (
        f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource{path}"'
    )
    if scope:
        value += f', error="insufficient_scope", scope="{scope}"'
    return value


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
@router.get("/.well-known/oauth-protected-resource/api/v1")
def protected(request: Request):
    base = issuer()
    return {
        "resource": base
        + ("/api/v1" if request.url.path.endswith("/api/v1") else "/mcp"),
        "authorization_servers": [base],
        "scopes_supported": SCOPES,
        "bearer_methods_supported": ["header"],
    }


@router.get("/.well-known/oauth-authorization-server")
def metadata():
    base = issuer()
    return {
        "issuer": base,
        "authorization_endpoint": base + "/oauth/authorize",
        "token_endpoint": base + "/oauth/token",
        "registration_endpoint": base + "/oauth/register",
        "revocation_endpoint": base + "/oauth/revoke",
        "scopes_supported": SCOPES,
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "authorization_response_iss_parameter_supported": True,
    }


def error(code):
    return JSONResponse({"error": code}, 400, headers=NO_CACHE)


def opaque(prefix=""):
    return prefix + secrets.token_urlsafe(32)


def prune(db):
    now = time.time()
    clients = set()
    active = set()
    for table in ("oauth_pending", "oauth_grants"):
        for row in db.find(table):
            if row["expires"] <= now:
                db.delete(table, id=row["id"])
            else:
                clients.add(row["client"])
                if table == "oauth_grants":
                    active.add(row["id"])
    for row in db.find("oauth_tokens"):
        if row["expires"] <= now or row["gid"] not in active:
            db.delete("oauth_tokens", digest=row["digest"])
    for row in db.find("oauth_clients"):
        if row["created"] < now - 90 * 86400 and row["id"] not in clients:
            db.delete("oauth_clients", id=row["id"])


def full(db, table, limit):
    count = len(db.find(table))
    if count >= limit or secrets.randbelow(100) == 0:
        prune(db)
        count = len(db.find(table))
    return count >= limit


@router.post("/oauth/register")
async def register(request: Request):
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > 32768:
            return error("invalid_client_metadata")
    try:
        body = json.loads(data)
    except (ValueError, RecursionError):
        return error("invalid_client_metadata")
    if not isinstance(body, dict):
        return error("invalid_client_metadata")
    return await run_in_threadpool(register_client, body)


def register_client(body: dict):
    redirects = body.get("redirect_uris")
    name = body.get("client_name", "OAuth Client")
    if (
        not isinstance(redirects, list)
        or not 1 <= len(redirects) <= 10
        or not all(map(safe_url, redirects))
    ):
        return error("invalid_redirect_uri")
    grants = body.get("grant_types", ["authorization_code", "refresh_token"])
    if (
        not isinstance(name, str)
        or not name.isprintable()
        or not name.strip()
        or len(name) > 100
        or body.get("token_endpoint_auth_method", "none") != "none"
        or body.get("response_types", ["code"]) != ["code"]
        or not isinstance(grants, list)
        or "authorization_code" not in grants
        or any(g not in ("authorization_code", "refresh_token") for g in grants)
        or "jwks_uri" in body
        or "sector_identifier_uri" in body
    ):
        return error("invalid_client_metadata")
    cid = opaque("client-")
    with connect(write=True) as db:
        if full(db, "oauth_clients", 10000):
            return JSONResponse({"error": "temporarily_unavailable"}, 429)
        db.insert(
            "oauth_clients",
            id=cid,
            name=name,
            redirects=json.dumps(redirects),
            created=int(time.time()),
        )
    return JSONResponse(
        {
            "client_id": cid,
            "client_name": name,
            "redirect_uris": redirects,
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
        201,
        headers=NO_CACHE,
    )


def scope_ok(values, allowed=SCOPES):
    return (
        isinstance(values, list)
        and "memory:read" in values
        and all(v in allowed for v in values)
    )


def finish(p, **fields):
    if "state" in p:
        fields["state"] = p["state"]
    fields["iss"] = issuer()
    uri = p["redirect_uri"]
    return uri + ("&" if "?" in uri else "?") + urlencode(fields)


@router.get("/oauth/authorize")
def authorize(request: Request):
    params = request.query_params
    if len(params.multi_items()) != len(params) or len(str(params)) > 8192:
        return error("invalid_request")
    p = dict(params)
    with connect(write=True) as db:
        client = db.get("oauth_clients", id=p.get("client_id", ""))
        if not client or p.get("redirect_uri") not in json.loads(client["redirects"]):
            return error("invalid_request")

        def fail(reason):
            return RedirectResponse(finish(p, error=reason), 302, headers=NO_CACHE)

        if p.get("response_type") != "code":
            return fail("unsupported_response_type")
        if p.get("code_challenge_method") != "S256" or not re.fullmatch(
            "[A-Za-z0-9_-]{43}", p.get("code_challenge", "")
        ):
            return fail("invalid_request")
        if p.get("resource") not in (issuer() + "/mcp", issuer() + "/api/v1"):
            return fail("invalid_target")
        p["scopes"] = p.get("scope", "memory:read").split()
        if not scope_ok(p["scopes"]):
            return fail("invalid_scope")
        if full(db, "oauth_pending", 2000):
            return fail("temporarily_unavailable")
        handle = opaque()
        db.insert(
            "oauth_pending",
            id=handle,
            client=client["id"],
            body=json.dumps(p),
            expires=int(time.time()) + 600,
        )
    result = RedirectResponse("/?consent=" + handle, 302, headers=NO_CACHE)
    result.set_cookie(
        "ocm_consent",
        handle,
        max_age=600,
        path="/account/consent/" + handle,
        secure=issuer().startswith("https:"),
        httponly=True,
        samesite="lax",
    )
    return result


def cap(db, uid):
    row = db.get("principals", user_id=uid, context_id=accounts.CONTEXT)
    return auth.ROLES[row["role"]] if row else ()


def pending(db, request, handle):
    uid = accounts._uid(db, request)
    row = db.get("oauth_pending", id=handle)
    client = row and db.get("oauth_clients", id=row["client"])
    if (
        not client
        or row["expires"] <= time.time()
        or request.cookies.get("ocm_consent") != handle
    ):
        raise HTTPException(400, "授权请求无效或已过期，请重新连接")
    p = json.loads(row["body"])
    allowed = cap(db, uid)
    p["scopes"] = [s for s in SCOPES if s in p["scopes"] and s in allowed]
    return uid, p, client["name"]


@web.get("/consent/{handle}")
def consent(request: Request, handle: str):
    with connect() as db:
        _, p, name = pending(db, request, handle)
        return {
            "clientId": p["client_id"],
            "name": name,
            "redirectUri": p["redirect_uri"],
            "scopes": p["scopes"],
            "resource": p["resource"],
        }


def grant_string(body, allowed):
    values = body.get("scopes")
    if not scope_ok(values, allowed):
        raise HTTPException(400, "请选择有效权限，必须包含读取权限")
    return " ".join(s for s in SCOPES if s in values)


def save_token(db, gid, prefix, expiry, challenge=None):
    token = opaque(prefix)
    db.insert(
        "oauth_tokens",
        digest=auth._digest(token),
        gid=gid,
        kind=prefix,
        expires=expiry,
        challenge=challenge or "",
        used=0,
    )
    return token


@web.post("/consent/{handle}")
def approve(request: Request, handle: str, body: dict):
    with connect(write=True) as db:
        uid, p, _ = pending(db, request, handle)
        db.delete("oauth_pending", id=handle)
        if body.get("allow") is not True:
            return {"redirect": finish(p, error="access_denied")}
        scopes = grant_string(body, p["scopes"])
        gid = opaque()
        now = int(time.time())
        db.delete(
            "oauth_grants", uid=uid, client=p["client_id"], resource=p["resource"]
        )
        db.insert(
            "oauth_grants",
            id=gid,
            uid=uid,
            client=p["client_id"],
            resource=p["resource"],
            redirect=p["redirect_uri"],
            scopes=scopes,
            created=now,
            expires=now + LIFETIME,
        )
        code = save_token(db, gid, "code-", now + 90, p["code_challenge"])
        return {"redirect": finish(p, code=code)}


@web.get("/apps")
def apps(request: Request):
    with connect() as db:
        uid = accounts._uid(db, request)
        allowed = cap(db, uid)
        rows = []
        for grant in db.find("oauth_grants", uid=uid):
            if grant["expires"] > time.time():
                client = db.get("oauth_clients", id=grant["client"])
                if client:
                    rows.append({**grant, "name": client["name"]})
        rows.sort(key=lambda row: row["created"], reverse=True)
        return {
            "apps": [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "clientId": r["client"],
                    "redirectUri": r["redirect"],
                    "resource": r["resource"],
                    "scopes": [s for s in r["scopes"].split() if s in allowed],
                    "createdAt": datetime.fromtimestamp(r["created"], UTC).isoformat(),
                }
                for r in rows
            ]
        }


@web.put("/apps/{gid}")
def narrow(request: Request, gid: str, body: dict):
    with connect(write=True) as db:
        uid = accounts._uid(db, request)
        row = db.get("oauth_grants", id=gid)
        if not row or row["uid"] != uid or row["expires"] <= time.time():
            raise HTTPException(404, "授权不存在")
        allowed = cap(db, uid)
        row["scopes"] = grant_string(
            body, [s for s in row["scopes"].split() if s in allowed]
        )
        db.put("oauth_grants", **row)
    return {"ok": True}


@web.delete("/apps/{gid}")
def revoke_app(request: Request, gid: str):
    with connect(write=True) as db:
        uid = accounts._uid(db, request)
        if not db.delete("oauth_grants", id=gid, uid=uid):
            raise HTTPException(404, "授权不存在")
    return {"ok": True}


router.include_router(web)


def lookup(db, token):
    now = time.time()
    credential = db.get("oauth_tokens", digest=auth._digest(token))
    if not credential or credential["expires"] <= now:
        return None
    grant = db.get("oauth_grants", id=credential["gid"])
    if not grant or grant["expires"] <= now:
        return None
    return grant, credential


def resolve(token, request):
    with connect() as db:
        pair = lookup(db, token)
        if pair:
            row, credential = pair
            if (
                credential["kind"] == "at-"
                and not credential["used"]
                and row["resource"] == resource(request)
            ):
                scopes = frozenset(row["scopes"].split()).intersection(
                    cap(db, row["uid"])
                )
                if scopes:
                    return row["uid"], accounts.CONTEXT, scopes, row["client"]
    raise HTTPException(401, "Unauthorized")


def exchange(p, revoke=False):
    if "client_secret" in p:
        return error("invalid_client")
    kind = p.get("grant_type")
    if not revoke and kind not in ("authorization_code", "refresh_token"):
        return error("unsupported_grant_type")
    is_code = kind == "authorization_code"
    raw = p.get("token" if revoke else "code" if is_code else "refresh_token", "")
    with connect(write=True) as db:
        row, credential = lookup(db, raw) or (None, None)
        ok = row and row["client"] == p.get("client_id")
        if revoke:
            if ok and credential["kind"] in ("at-", "rt-"):
                db.delete("oauth_grants", id=row["id"])
            return JSONResponse({}, headers=NO_CACHE)
        if not ok or credential["kind"] != ("code-" if is_code else "rt-"):
            return error("invalid_grant")
        if row["resource"] != p.get("resource"):
            return error("invalid_target")
        gid = row["id"]
        if is_code:
            verifier = p.get("code_verifier", "")
            if (
                not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", verifier)
                or p.get("redirect_uri") != row["redirect"]
            ):
                return error("invalid_grant")
            expected = (
                base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
                .decode()
                .rstrip("=")
            )
            if not secrets.compare_digest(expected, credential["challenge"]):
                return error("invalid_grant")
        if credential["used"]:
            db.delete("oauth_grants", id=gid)
            return error("invalid_grant")
        allowed = cap(db, row["uid"])
        scopes = [s for s in row["scopes"].split() if s in allowed]
        if "scope" in p:
            if not scope_ok(p["scope"].split(), scopes):
                return error("invalid_scope")
            scopes = [s for s in scopes if s in p["scope"].split()]
        if not scopes:
            return error("invalid_grant")
        scope = " ".join(scopes)
        row["scopes"] = scope
        db.put("oauth_grants", **row)
        credential["used"] = 1
        db.put("oauth_tokens", **credential)
        db.delete("oauth_tokens", gid=gid, kind="at-")
        now = int(time.time())
        ttl = min(ACCESS, row["expires"] - now)
        access = save_token(db, gid, "at-", now + ttl)
        refresh = save_token(db, gid, "rt-", row["expires"])
        return JSONResponse(
            {
                "access_token": access,
                "token_type": "Bearer",
                "expires_in": ttl,
                "refresh_token": refresh,
                "scope": scope,
            },
            headers=NO_CACHE,
        )


@router.post("/oauth/token")
@router.post("/oauth/revoke")
async def token_endpoint(request: Request):
    if (
        request.headers.get("content-type", "").split(";")[0]
        != "application/x-www-form-urlencoded"
        or "authorization" in request.headers
    ):
        return error("invalid_request")
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 8192:
            return error("invalid_request")
    try:
        entries = parse_qsl(raw.decode(), keep_blank_values=True, max_num_fields=32)
    except ValueError:
        return error("invalid_request")
    p = dict(entries)
    if len(entries) != len(p):
        return error("invalid_request")
    return await run_in_threadpool(exchange, p, request.url.path.endswith("/revoke"))
