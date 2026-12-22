"""Browser accounts for personal Contexts, separate from Bearer authentication."""

import hashlib
import os
import re
import secrets
import threading
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request, Response

import auth
from identity import Conflict

COOKIE = "ocm_session"
TTL = 12 * 3600
CONTEXT = "default"
NAME = "browser"
# Bound concurrent scrypt memory even when the server is under load.
password_slots = threading.BoundedSemaphore(2)


def guard(request: Request, response: Response):
    if (
        request.headers.get("x-ocm") != "1"
        or request.headers.get("sec-fetch-site") == "cross-site"
    ):
        raise HTTPException(403, "请求来源无效")
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/account", dependencies=[Depends(guard)])


def _cipher():
    path = Path(os.getenv("MEMORY_DB", "memory.db") + ".fernet")
    try:
        if not path.exists():
            with open(
                path, "xb", opener=lambda file, flags: os.open(file, flags, 0o600)
            ) as stream:
                stream.write(Fernet.generate_key())
        return Fernet(path.read_bytes())
    except (OSError, ValueError):
        raise HTTPException(503, "无法读取密钥文件") from None


def _password(password, salt):
    with password_slots:
        return hashlib.scrypt(
            password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2
        )


def _cookie(request):
    return auth._digest(request.cookies.get(COOKIE, ""))


def _credentials(body):
    email = body.get("email")
    password = body.get("password")
    if (
        not isinstance(email, str)
        or len(email) > 254
        or not re.fullmatch(r"[^@\s]+@[^@\s.]+(?:\.[^@\s.]+)+", email.strip())
    ):
        raise HTTPException(400, "请输入有效的邮箱地址")
    if not isinstance(password, str) or not 8 <= len(password) <= 256:
        raise HTTPException(400, "密码需为 8 至 256 个字符")
    return email.strip().casefold(), password


def _save_key(db, uid, key):
    account = db.get("web_accounts", uid=uid)
    if not account:
        raise HTTPException(401, "账号不存在")
    db.put(
        "web_accounts", **{**account, "encrypted_key": _cipher().encrypt(key.encode())}
    )


def _browser_key(db, uid):
    partition = {"user_id": uid, "context_id": CONTEXT}
    principal = db.get("principals", **partition)
    if not principal:
        raise HTTPException(401, "账号不存在")
    key = db.get("keys", **partition, name=NAME)
    return key, auth.MEMORY_SCOPES & auth.permissions(principal["role"])


def _details(db, uid):
    row = db.get("web_accounts", uid=uid)
    if not row:
        raise HTTPException(401, "账号不存在")
    key, allowed = _browser_key(db, uid)
    try:
        token = _cipher().decrypt(row["encrypted_key"]).decode()
    except InvalidToken:
        raise HTTPException(503, "无法解密 API Key，请恢复原密钥文件") from None
    if not key or key["digest"] != auth._digest(token):
        token = None
    scopes = auth.permissions(auth._from_db(key["role"])) & allowed if token else set()
    return {
        "email": row["email"],
        "key": token,
        "context": CONTEXT,
        "scopes": sorted(scopes),
        "allowedScopes": sorted(allowed),
    }


def _sign_in(db, uid, request, response):
    sid = secrets.token_urlsafe(32)
    now = int(time.time())
    db.delete("web_sessions", digest=_cookie(request))
    for old in db.find("web_sessions", uid=uid):
        if old["expires"] <= now:
            db.delete("web_sessions", digest=old["digest"])
    db.insert("web_sessions", digest=auth._digest(sid), uid=uid, expires=now + TTL)
    result = _details(db, uid)
    response.set_cookie(
        COOKIE,
        sid,
        max_age=TTL,
        path="/account",
        httponly=True,
        secure=request.url.scheme == "https"
        or os.getenv("MEMORY_SECURE_COOKIE") == "1",
        samesite="strict",
    )
    return result


@router.post("/register")
def register(body: dict, request: Request, response: Response):
    email, password = _credentials(body)
    if password != body.get("confirm"):
        raise HTTPException(400, "两次输入的密码不一致")
    salt = secrets.token_bytes(16)
    verifier = _password(password, salt)
    uid = "web_" + secrets.token_hex(16)
    with auth._connect(True) as db:
        key = auth._new_key(db, uid, CONTEXT, NAME, "writer")
        try:
            db.insert(
                "web_accounts",
                email=email,
                uid=uid,
                salt=salt,
                verifier=verifier,
                encrypted_key=_cipher().encrypt(key.encode()),
            )
        except Conflict:
            raise HTTPException(409, "该邮箱已注册，请登录") from None
        return _sign_in(db, uid, request, response)


@router.post("/login")
def login(body: dict, request: Request, response: Response):
    email, password = _credentials(body)
    with auth._connect() as db:
        row = db.get("web_accounts", email=email)
    verifier = _password(password, row["salt"] if row else secrets.token_bytes(16))
    if not row or not secrets.compare_digest(verifier, row["verifier"]):
        raise HTTPException(401, "邮箱或密码错误")
    with auth._connect(True) as db:
        return _sign_in(db, row["uid"], request, response)


def _uid(db, request):
    session = db.get("web_sessions", digest=_cookie(request))
    if not session or session["expires"] <= time.time():
        raise HTTPException(401, "请先登录")
    return session["uid"]


@router.get("/me")
def me(request: Request):
    with auth._connect() as db:
        return _details(db, _uid(db, request))


@router.post("/rotate")
def rotate(request: Request, body: dict | None = None):
    with auth._connect(True) as db:
        uid = _uid(db, request)
        current, allowed = _browser_key(db, uid)
        if body and set(body) != {"scopes"}:
            raise HTTPException(400, "请使用 scopes 设置权限")
        if body:
            role = auth.scoped(body["scopes"])
        else:
            role = auth._from_db(current["role"] if current else "writer")
            if not auth.permissions(role) <= allowed:
                role = auth.permissions(role) & allowed
        if not role or not auth.permissions(role) <= allowed:
            raise HTTPException(403, "所选权限超出账号权限范围")
        db.delete("keys", user_id=uid, context_id=CONTEXT, name=NAME)
        key = auth._new_key(db, uid, CONTEXT, NAME, role)
        _save_key(db, uid, key)
        return _details(db, uid)


@router.post("/logout")
def logout(request: Request, response: Response):
    with auth._connect(True) as db:
        db.delete("web_sessions", digest=_cookie(request))
    response.delete_cookie(COOKIE, path="/account")
    return {"ok": True}
