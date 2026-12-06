import time

import pytest

PASSWORD = "correct horse battery"
NEW_PASSWORD = "battery staple correct"


def _insert_user(
    db_path,
    username="alice",
    password=PASSWORD,
    user_id="u-alice",
    role="user",
    status="active",
    must_change_password=0,
):
    from app import db
    from app.auth import hash_password

    now = int(time.time())
    db.execute(
        db_path,
        "INSERT INTO users (id, username, password_hash, role, status, "
        "must_change_password, daily_image_limit, created_at, last_login_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            user_id,
            username,
            hash_password(password),
            role,
            status,
            must_change_password,
            50,
            now,
            None,
        ),
    )


@pytest.fixture
def client_with_user(client, db_path):
    _insert_user(db_path)
    return client


def test_hash_and_verify_password():
    from app.auth import hash_password, verify_password

    h = hash_password("correct horse battery")
    assert h.startswith("scrypt$")
    assert verify_password("correct horse battery", h)
    assert not verify_password("wrong", h)


def test_verify_password_rejects_tampered_parameters():
    from app.auth import verify_password

    tampered = "scrypt$1073741824$8$1$" + "00" * 16 + "$" + "00" * 32
    assert verify_password("correct horse battery", tampered) is False


def test_login_sets_cookie_and_me(client_with_user):
    r = client_with_user.post(
        "/api/auth/login", json={"username": "alice", "password": PASSWORD}
    )
    assert r.status_code == 200
    assert "ly_session" in r.cookies
    me = client_with_user.get("/api/auth/me")
    assert me.json()["username"] == "alice"
    assert me.json()["must_change_password"] is False


def test_login_rate_limit(client_with_user):
    for _ in range(5):
        client_with_user.post(
            "/api/auth/login", json={"username": "alice", "password": "bad"}
        )
    r = client_with_user.post(
        "/api/auth/login", json={"username": "alice", "password": PASSWORD}
    )
    assert r.status_code == 429


def test_login_rejects_overlong_username(client_with_user):
    r = client_with_user.post(
        "/api/auth/login", json={"username": "a" * 100, "password": PASSWORD}
    )
    assert r.status_code == 422


def test_change_password_requires_csrf(client_with_user):
    r = client_with_user.post(
        "/api/auth/login", json={"username": "alice", "password": PASSWORD}
    )
    assert r.status_code == 200
    csrf = client_with_user.cookies.get("ly_csrf")
    assert csrf

    payload = {"old_password": PASSWORD, "new_password": NEW_PASSWORD}
    r = client_with_user.post("/api/auth/change-password", json=payload)
    assert r.status_code == 403

    r = client_with_user.post(
        "/api/auth/change-password", json=payload, headers={"X-CSRF-Token": csrf}
    )
    assert r.status_code == 200
    assert client_with_user.get("/api/auth/me").status_code == 401


def test_change_password_rejects_same_password(client_with_user):
    r = client_with_user.post(
        "/api/auth/login", json={"username": "alice", "password": PASSWORD}
    )
    assert r.status_code == 200
    csrf = client_with_user.cookies.get("ly_csrf")

    r = client_with_user.post(
        "/api/auth/change-password",
        json={"old_password": PASSWORD, "new_password": PASSWORD},
        headers={"X-CSRF-Token": csrf},
    )
    assert r.status_code == 400
    assert client_with_user.get("/api/auth/me").status_code == 200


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


def test_me_exposes_must_change_password(client, db_path):
    _insert_user(db_path, username="bob", user_id="u-bob", must_change_password=1)
    r = client.post("/api/auth/login", json={"username": "bob", "password": PASSWORD})
    assert r.status_code == 200
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["must_change_password"] is True


def test_ensure_password_changed_gate():
    from fastapi import HTTPException

    from app.auth import ensure_password_changed

    flagged = {"must_change_password": True}
    with pytest.raises(HTTPException) as exc:
        ensure_password_changed(flagged, "/api/generations")
    assert exc.value.status_code == 403
    assert exc.value.detail == "password_change_required"

    assert ensure_password_changed(flagged, "/api/auth/me") is flagged
    assert ensure_password_changed(flagged, "/api/auth/logout") is flagged
    assert ensure_password_changed(flagged, "/api/auth/change-password") is flagged

    cleared = {"must_change_password": False}
    assert ensure_password_changed(cleared, "/api/generations") is cleared


def test_rate_limiter_caps_keys_and_sweeps():
    from app.auth import LoginRateLimiter

    limiter = LoginRateLimiter()
    limiter.MAX_KEYS = 3
    for index in range(10):
        limiter.record_failure(f"key-{index}", now=1000.0 + index)
    assert len(limiter._failures) <= 3
    assert "key-9" in limiter._failures
    assert "key-0" not in limiter._failures

    swept = LoginRateLimiter()
    swept.SWEEP_EVERY_CALLS = 1
    swept.record_failure("stale", now=1000.0)
    later = 1000.0 + LoginRateLimiter.WINDOW_SECONDS + 1
    assert swept.is_blocked("stale", now=later) is False
    assert "stale" not in swept._failures


def test_auth_writes_audit_log(client_with_user, db_path):
    from app import db

    r = client_with_user.post(
        "/api/auth/login", json={"username": "alice", "password": PASSWORD}
    )
    assert r.status_code == 200
    client_with_user.post(
        "/api/auth/login", json={"username": "alice", "password": "bad"}
    )
    csrf = client_with_user.cookies.get("ly_csrf")
    r = client_with_user.post(
        "/api/auth/change-password",
        json={"old_password": PASSWORD, "new_password": NEW_PASSWORD},
        headers={"X-CSRF-Token": csrf},
    )
    assert r.status_code == 200

    rows = db.query(
        db_path, "SELECT action, target, detail FROM audit_log ORDER BY created_at"
    )
    actions = {row[0] for row in rows}
    assert {"login_success", "login_failed", "change_password"} <= actions

    for _action, target, detail in rows:
        assert target != PASSWORD
        assert PASSWORD not in (detail or "")
        assert NEW_PASSWORD not in (detail or "")
