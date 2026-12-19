import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import accounts
import auth

DATA = {
    "email": "user@example.org",
    "password": "Correct Horse!",
    "confirm": "Correct Horse!",
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_DB", str(tmp_path / "memory.db"))
    app = FastAPI()
    app.include_router(accounts.router)
    with TestClient(app, headers={"X-OCM": "1"}) as client:
        yield client


def test_account_lifecycle(client, tmp_path):
    assert client.get("/account/me").status_code == 401
    registered = client.post("/account/register", json=DATA)
    assert registered.status_code == 200
    assert "HttpOnly" in registered.headers["set-cookie"]
    assert registered.headers["cache-control"] == "no-store"
    original = registered.json()["key"]
    uid, ctx, role, _ = auth.resolve(original)
    assert ctx == "default" and role == "writer" and uid != DATA["email"]
    assert client.get("/account/me").json()["key"] == original
    renewed = client.post("/account/rotate").json()["key"]
    assert auth.resolve(renewed)[0] == uid
    with pytest.raises(HTTPException):
        auth.resolve(original)
    for secret in (
        original,
        renewed,
        DATA["password"],
        client.cookies[accounts.COOKIE],
    ):
        assert secret.encode() not in (tmp_path / "memory.db").read_bytes()
    assert (tmp_path / "memory.db.fernet").stat().st_mode & 0o777 == 0o600
    cookie = client.cookies[accounts.COOKIE]
    assert client.post("/account/logout").status_code == 200
    client.cookies.set(accounts.COOKIE, cookie)
    assert client.get("/account/me").status_code == 401
    client.cookies.clear()
    assert (
        client.post(
            "/account/login", json={**DATA, "password": "incorrect"}
        ).status_code
        == 401
    )
    assert client.post("/account/login", json=DATA).json()["key"] == renewed
    with auth._connect(True) as db:
        for session in db.find("web_sessions"):
            db.put("web_sessions", **{**session, "expires": 0})
    assert client.post("/account/rotate").status_code == 401


def test_validation_and_origin(client):
    for overrides in (
        {"email": "bad"},
        {"confirm": "other"},
        {"password": "1", "confirm": "1"},
    ):
        assert (
            client.post("/account/register", json=DATA | overrides).status_code == 400
        )
    assert (
        client.post("/account/register", json=DATA, headers={"X-OCM": "0"}).status_code
        == 403
    )
    assert client.post("/account/register", json=DATA).is_success
    assert (
        client.post(
            "/account/register", json=DATA | {"email": DATA["email"].upper()}
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/account/rotate", headers={"sec-fetch-site": "cross-site"}
        ).status_code
        == 403
    )


def test_external_rotation_and_revocation(client):
    original = client.post("/account/register", json=DATA).json()["key"]
    identity = auth.resolve(original)
    renewed = auth.handle(identity, "POST", "/keys/browser/rotate", {})["key"]
    assert client.get("/account/me").json()["key"] == renewed
    auth.handle(identity, "DELETE", "/keys/browser", {})
    client.post("/account/logout")
    assert client.post("/account/login", json=DATA).json()["key"] is None
    assert auth.resolve(client.post("/account/rotate").json()["key"]) == identity


def test_rotate_scopes(client):
    account = client.post("/account/register", json=DATA).json()
    assert set(account["scopes"]) == set(auth.WRITE)
    assert set(account["allowedScopes"]) == auth.MEMORY_SCOPES
    for invalid in ([], ["memory:read", "grant:manage"], ["memory:write"], None):
        assert (
            client.post("/account/rotate", json={"scopes": invalid}).status_code == 400
        )
    assert client.get("/account/me").json()["key"] == account["key"]
    wanted = ["memory:read", "memory:forget"]
    new = client.post("/account/rotate", json={"scopes": wanted}).json()
    assert auth.resolve(new["key"])[2] == set(wanted)
    with pytest.raises(HTTPException):
        auth.resolve(account["key"])
    assert set(client.post("/account/rotate", json={}).json()["scopes"]) == set(wanted)
    with auth._connect(True) as db:
        for principal in db.find("principals"):
            db.put("principals", **{**principal, "role": "reader"})
    assert client.post("/account/rotate", json={"scopes": wanted}).status_code == 403
    assert client.get("/account/me").json()["scopes"] == ["memory:read"]
