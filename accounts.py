"""Browser accounts for personal Contexts, separate from Bearer authentication."""

import hashlib
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request, Response

import auth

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
    # Called inside a SQLite write transaction, so the initial creation is serialized.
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


def _schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS web_accounts (
        email TEXT PRIMARY KEY, uid TEXT UNIQUE NOT NULL,
        salt BLOB NOT NULL, verifier BLOB NOT NULL, encrypted_key BLOB NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS web_sessions (
        digest TEXT PRIMARY KEY, uid TEXT NOT NULL, expires INTEGER NOT NULL)""")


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


def _details(db, uid):
    row = db.execute(
        """SELECT a.email,a.encrypted_key,k.digest FROM web_accounts a
           LEFT JOIN keys k ON k.user_id=a.uid AND k.context_id=? AND k.name=?
           WHERE a.uid=?""",
        (CONTEXT, NAME, uid),
    ).fetchone()
    try:
        token = _cipher().decrypt(row["encrypted_key"]).decode()
    except InvalidToken:
        raise HTTPException(503, "无法解密 API Key，请恢复原密钥文件") from None
    if row["digest"] != auth._digest(token):
        token = None
    return {"email": row["email"], "key": token, "context": CONTEXT}


def _sign_in(db, uid, request, response):
    sid = secrets.token_urlsafe(32)
    db.execute(
        "DELETE FROM web_sessions WHERE digest=? OR expires<=?",
        (_cookie(request), time.time()),
    )
    db.execute(
        "INSERT INTO web_sessions VALUES (?,?,?)",
        (auth._digest(sid), uid, int(time.time()) + TTL),
    )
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
        _schema(db)
        key = auth._new_key(db, uid, CONTEXT, NAME, "writer")
        try:
            db.execute(
                "INSERT INTO web_accounts VALUES (?,?,?,?,?)",
                (email, uid, salt, verifier, _cipher().encrypt(key.encode())),
            )
        except sqlite3.IntegrityError:
            raise HTTPException(409, "该邮箱已注册，请登录") from None
        return _sign_in(db, uid, request, response)


@router.post("/login")
def login(body: dict, request: Request, response: Response):
    email, password = _credentials(body)
    with auth._connect(True) as db:
        _schema(db)
        row = db.execute(
            "SELECT * FROM web_accounts WHERE email=?", (email,)
        ).fetchone()
    verifier = _password(password, row["salt"] if row else secrets.token_bytes(16))
    if not row or not secrets.compare_digest(verifier, row["verifier"]):
        raise HTTPException(401, "邮箱或密码错误")
    with auth._connect(True) as db:
        return _sign_in(db, row["uid"], request, response)


def _uid(db, request):
    _schema(db)
    session = db.execute(
        "SELECT uid FROM web_sessions WHERE digest=? AND expires>?",
        (_cookie(request), time.time()),
    ).fetchone()
    if not session:
        raise HTTPException(401, "请先登录")
    return session["uid"]


@router.get("/me")
def me(request: Request):
    with auth._connect(True) as db:
        return _details(db, _uid(db, request))


@router.post("/rotate")
def rotate(request: Request):
    with auth._connect(True) as db:
        uid = _uid(db, request)
        db.execute(
            "DELETE FROM keys WHERE user_id=? AND context_id=? AND name=?",
            (uid, CONTEXT, NAME),
        )
        key = auth._new_key(db, uid, CONTEXT, NAME, "writer")
        db.execute(
            "UPDATE web_accounts SET encrypted_key=? WHERE uid=?",
            (_cipher().encrypt(key.encode()), uid),
        )
        return _details(db, uid)


@router.post("/logout")
def logout(request: Request, response: Response):
    with auth._connect(True) as db:
        _schema(db)
        db.execute("DELETE FROM web_sessions WHERE digest=?", (_cookie(request),))
    response.delete_cookie(COOKIE, path="/account")
    return {"ok": True}
