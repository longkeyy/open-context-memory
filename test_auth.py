import pytest
from fastapi import HTTPException

import auth


@pytest.fixture(autouse=True)
def db(monkeypatch, tmp_path):
    monkeypatch.setenv("MEMORY_DB", str(tmp_path / "keys.db"))


def test_key_isolation_rotation(tmp_path):
    a = auth.create("a", "team", "main")
    b = auth.create("b", "team", "main")
    other = auth.create("a", "other", "main")
    ident = auth.resolve(a)
    assert ident == ("a", "team", "admin", "main")
    assert a.encode() not in (tmp_path / "keys.db").read_bytes()
    new = auth.handle(ident, "POST", "/keys/main/rotate", {})["key"]
    with pytest.raises(HTTPException) as error:
        auth.resolve(a)
    assert error.value.status_code == 401
    assert auth.resolve(new) == ident
    assert auth.resolve(b)[0] == "b"
    assert auth.resolve(other)[1] == "other"


def test_attenuation():
    admin = auth.resolve(auth.create("a", "team", "main"))
    key = auth.handle(admin, "POST", "/keys", {"name": "bot", "role": "reader"})["key"]
    bot = auth.resolve(key)
    assert auth.handle(bot, "GET", "/keys", {})["keys"] == [
        {"name": "bot", "role": "reader"}
    ]
    for path, params, status in [
        ("/keys", {"name": "over", "role": "admin"}, 400),
        (
            "/keys",
            {"name": "over", "grants": {"scope": "team", "verbs": ["memory:read"]}},
            400,
        ),
        ("/keys/main/rotate", {}, 404),
        ("/principals/a/grants", {"verbs": ["memory:write"]}, 403),
    ]:
        with pytest.raises(HTTPException) as error:
            auth.handle(bot, "POST", path, params)
        assert error.value.status_code == status
    auth.handle(bot, "DELETE", "/keys/bot", {})
    with pytest.raises(HTTPException):
        auth.resolve(key)


def test_principal_ceiling():
    raw = auth.create("a", "team", "main")
    identity = auth.resolve(raw)
    auth.handle(
        identity,
        "DELETE",
        "/principals/a/grants",
        {"scope": "/", "verbs": ["grant:manage", "memory:forget"]},
    )
    assert auth.resolve(raw)[2] == "writer"
    with pytest.raises(HTTPException):
        auth.handle(identity, "POST", "/keys", {"name": "over"})


def test_scoped_key_and_principal_cap():
    owner = auth.resolve(auth.create("a", "team", "main"))
    scopes = ["memory:read", "memory:forget"]
    created = auth.handle(owner, "POST", "/keys", {"name": "bot", "scopes": scopes})
    bot = auth.resolve(created["key"])
    assert bot[2] == frozenset(scopes)
    assert set(auth.handle(bot, "GET", "/me", {})["effectiveGrants"]) == set(scopes)
    for selection in (
        {"scopes": ["memory:read", "memory:write"]},
        {"scopes": ["memory:forget"]},
        {"role": "writer"},
        {"role": "reader", "scopes": scopes},
    ):
        with pytest.raises(HTTPException):
            auth.handle(bot, "POST", "/keys", {"name": "over", **selection})
    reader = auth.handle(
        bot, "POST", "/keys", {"name": "child", "scopes": ["memory:read"]}
    )
    assert auth.permissions(auth.resolve(reader["key"])[2]) == {"memory:read"}
    auth.handle(
        owner,
        "DELETE",
        "/principals/a/grants",
        {"scope": "/", "verbs": ["grant:manage", "memory:forget"]},
    )
    assert auth.resolve(created["key"])[2] == {"memory:read"}
    with pytest.raises(HTTPException):
        auth.handle(bot, "GET", "/me", {})
