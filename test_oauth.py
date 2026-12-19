import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import accounts
import oauth_service as oauth

web = {"X-OCM": "1"}
aud = "http://127.0.0.1:18120/mcp"
redirect = "http://127.0.0.1:43123/callback"
verifier = "a" * 50
proof = (
    base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    .decode()
    .rstrip("=")
)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_DB", str(tmp_path / "accounts.db"))
    monkeypatch.setenv("OCM_PUBLIC_URL", aud[:-4])
    monkeypatch.delenv("MEMORY_SECURE_COOKIE", raising=False)
    app = FastAPI()
    app.include_router(accounts.router)
    app.include_router(oauth.router)
    client = TestClient(app)
    response = client.post(
        "/oauth/register", json={"redirect_uris": [redirect], "client_name": "Test"}
    )
    assert response.status_code == 201
    cid = response.json()["client_id"]
    payload = {
        "email": "test@example.net",
        "password": "test12345",
        "confirm": "test12345",
    }
    assert client.post("/account/register", json=payload, headers=web).is_success
    return client, {
        "client_id": cid,
        "redirect_uri": redirect,
        "resource": aud,
        "state": "example",
        "response_type": "code",
        "code_challenge": proof,
        "code_challenge_method": "S256",
        "scope": "memory:read memory:write",
    }


def approve(c, p):
    auth = c.get("/oauth/authorize", params=p, follow_redirects=False)
    handle = parse_qs(urlsplit(auth.headers["location"]).query)["consent"][0]
    url = "/account/consent/" + handle
    info = c.get(url, headers=web).json()
    assert info["redirectUri"] == redirect
    body = {"allow": True, "scopes": info["scopes"]}
    response = c.post(url, json=body, headers=web)
    fields = parse_qs(urlsplit(response.json()["redirect"]).query)
    assert fields["state"] == ["example"]
    assert c.post(url, json=body, headers=web).status_code == 400
    return {
        "client_id": p["client_id"],
        "grant_type": "authorization_code",
        "resource": p["resource"],
        "code": fields["code"][0],
        "code_verifier": verifier,
        "redirect_uri": redirect,
    }


def test_grants(setup):
    c, p = setup
    data = approve(c, p)
    assert (
        c.post("/oauth/token", data=data | {"code_verifier": "b" * 50}).status_code
        == 400
    )
    assert (
        c.post(
            "/oauth/token", data=data | {"resource": aud[:-4] + "/api/v1"}
        ).status_code
        == 400
    )
    pair = c.post("/oauth/token", data=data).json()
    token = pair["access_token"]
    mcp = {"path": "/mcp"}
    assert "memory:write" in oauth.resolve(token, mcp)[2]
    with pytest.raises(HTTPException):
        oauth.resolve(token, {"path": "/api/v1/default/query"})
    apps = c.get("/account/apps", headers=web).json()["apps"]
    url = "/account/apps/" + apps[0]["id"]
    other = TestClient(c.app)
    assert other.post(
        "/account/register",
        json={"email": "b@example.com", "password": "example1", "confirm": "example1"},
        headers=web,
    ).is_success
    assert other.delete(url, headers=web).status_code == 404
    assert c.put(url, headers=web, json={"scopes": ["memory:read"]}).is_success
    assert oauth.resolve(token, mcp)[2] == {"memory:read"}
    assert (
        c.put(
            url, headers=web, json={"scopes": ["memory:read", "memory:write"]}
        ).status_code
        == 400
    )
    assert c.delete(url, headers=web).is_success
    with pytest.raises(HTTPException):
        oauth.resolve(token, mcp)
    assert c.post("/oauth/token", data=data).status_code == 400


def test_replay(setup):
    c, p = setup
    data = approve(c, p)
    pair = c.post("/oauth/token", data=data).json()
    req = {
        "grant_type": "refresh_token",
        "client_id": p["client_id"],
        "resource": aud,
        "refresh_token": pair["refresh_token"],
    }
    rotated = c.post("/oauth/token", data=req).json()
    assert rotated["refresh_token"] != pair["refresh_token"]
    assert c.post("/oauth/token", data=req).status_code == 400
    with pytest.raises(HTTPException):
        oauth.resolve(rotated["access_token"], {"path": "/mcp"})
    data = approve(c, p)
    assert c.post("/oauth/token", data=data).is_success
    assert c.post("/oauth/token", data=data).status_code == 400


def test_invalid(setup):
    c, p = setup
    for uri in (
        "javascript:alert(1)",
        "http://example.org",
        "https://foo@host",
        "https://host/#x",
    ):
        assert (
            c.post("/oauth/register", json={"redirect_uris": [uri]}).status_code == 400
        )
    assert (
        c.get(
            "/oauth/authorize", params=p | {"redirect_uri": redirect + "suffix"}
        ).status_code
        == 400
    )
    for params in [
        {"scope": "grant:manage"},
        {"code_challenge_method": "plain"},
        {"resource": "https://evil.example/mcp"},
    ]:
        assert (
            "error="
            in c.get(
                "/oauth/authorize", params=p | params, follow_redirects=False
            ).headers["location"]
        )


def test_rest_and_mcp_scope_boundary(setup, monkeypatch):
    from service import app

    monkeypatch.delenv("SURREALDB_URL", raising=False)
    browser, params = setup
    params["resource"] = aud[:-4] + "/api/v1"
    params["scope"] = "memory:read memory:forget"
    grant = approve(browser, params)
    result = browser.post("/oauth/token", data=grant).json()
    headers = {"Authorization": "Bearer " + result["access_token"]}
    with TestClient(app) as client:
        assert "resource_metadata" in client.get("/mcp").headers["www-authenticate"]
        assert client.get("/mcp", headers=headers).status_code == 401
        path = "/api/v1/default"
        assert client.get(path + "/me", headers=headers).json()["effectiveGrants"] == [
            "memory:forget",
            "memory:read",
        ]
        assert (
            client.post(
                path + "/keys", headers=headers, json={"name": "other"}
            ).status_code
            == 403
        )
        denied = client.post(path + "/facts", headers=headers, json={"text": "hello"})
        assert (
            denied.status_code == 403
            and "memory:write" in denied.headers["www-authenticate"]
        )
        assert client.post(
            path + "/forget", headers=headers, json={"query": "hello", "dryRun": True}
        ).is_success
        assert (
            client.post(
                path + "/reflect",
                headers=headers,
                json={"query": "hello", "persist": True},
            ).status_code
            == 403
        )
