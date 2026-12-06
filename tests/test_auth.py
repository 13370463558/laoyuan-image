import time

import pytest

PASSWORD = "TestPass123!"


@pytest.fixture
def client_with_user(client, db_path):
    from app import db
    from app.auth import hash_password

    now = int(time.time())
    db.execute(
        db_path,
        "INSERT INTO users (id, username, password_hash, role, status, "
        "must_change_password, daily_image_limit, created_at, last_login_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("u-alice", "alice", hash_password(PASSWORD), "user", "active", 0, 50, now, None),
    )
    return client


def test_hash_and_verify_password():
    from app.auth import hash_password, verify_password

    h = hash_password("correct horse battery")
    assert h.startswith("scrypt$")
    assert verify_password("correct horse battery", h)
    assert not verify_password("wrong", h)


def test_login_sets_cookie_and_me(client_with_user):
    r = client_with_user.post(
        "/api/auth/login", json={"username": "alice", "password": PASSWORD}
    )
    assert r.status_code == 200
    assert "ly_session" in r.cookies
    me = client_with_user.get("/api/auth/me")
    assert me.json()["username"] == "alice"


def test_login_rate_limit(client_with_user):
    for _ in range(5):
        client_with_user.post(
            "/api/auth/login", json={"username": "alice", "password": "bad"}
        )
    r = client_with_user.post(
        "/api/auth/login", json={"username": "alice", "password": PASSWORD}
    )
    assert r.status_code == 429


def test_change_password_requires_csrf(client_with_user):
    r = client_with_user.post(
        "/api/auth/login", json={"username": "alice", "password": PASSWORD}
    )
    assert r.status_code == 200
    csrf = client_with_user.cookies.get("ly_csrf")
    assert csrf

    payload = {"old_password": PASSWORD, "new_password": "newpassword123"}
    r = client_with_user.post("/api/auth/change-password", json=payload)
    assert r.status_code == 403

    r = client_with_user.post(
        "/api/auth/change-password", json=payload, headers={"X-CSRF-Token": csrf}
    )
    assert r.status_code == 200
    assert client_with_user.get("/api/auth/me").status_code == 401


def test_logout_clears_session(client_with_user):
    r = client_with_user.post(
        "/api/auth/login", json={"username": "alice", "password": PASSWORD}
    )
    assert r.status_code == 200
    csrf = client_with_user.cookies.get("ly_csrf")

    r = client_with_user.post(
        "/api/auth/logout", headers={"X-CSRF-Token": csrf}
    )
    assert r.status_code == 200
    assert client_with_user.get("/api/auth/me").status_code == 401
    assert not client_with_user.cookies.get("ly_session")
