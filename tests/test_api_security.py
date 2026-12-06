import asyncio
import time

import pytest
from fastapi.testclient import TestClient

PASSWORD = "correct horse battery"
NEW_PASSWORD = "battery staple correct"
GATE_EXEMPT = {"/api/auth/me", "/api/auth/logout", "/api/auth/change-password"}


def _insert_user(
    db_path,
    username="erin",
    user_id="u-erin",
    role="user",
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
            hash_password(PASSWORD),
            role,
            "active",
            must_change_password,
            50,
            now,
            None,
        ),
    )


def _login(client, username, password=PASSWORD):
    response = client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert response.status_code == 200, response.text
    return client


def _csrf(client):
    return {"X-CSRF-Token": client.cookies.get("ly_csrf")}


def test_media_requires_owner(user_client, other_user_client, saved_creation):
    response = other_user_client.get(f"/media/creations/{saved_creation['id']}")
    assert response.status_code == 403


def test_path_traversal_upload_rejected(user_client, sample_png_bytes):
    response = user_client.post(
        "/api/generations",
        data={"prompt": "a cat", "n": "1"},
        files=[
            ("reference_images", ("../../evil.png", sample_png_bytes, "image/png"))
        ],
        headers=_csrf(user_client),
    )
    assert response.status_code == 400


def test_non_image_upload_rejected(user_client, sample_png_bytes):
    response = user_client.post(
        "/api/generations",
        data={"prompt": "a cat", "n": "1"},
        files=[("reference_images", ("ref.png", sample_png_bytes, "text/plain"))],
        headers=_csrf(user_client),
    )
    assert response.status_code == 400


def _assert_security_headers(response):
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert response.headers["Content-Security-Policy"] == (
        "default-src 'self'; script-src 'self'; "
        "img-src 'self' data: blob:; frame-ancestors 'none'"
    )


def test_security_headers(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    _assert_security_headers(response)

    unauthorized = client.get("/api/creations")
    assert unauthorized.status_code == 401
    _assert_security_headers(unauthorized)


def test_spa_static_routes(client):
    index = client.get("/")
    assert index.status_code == 200
    assert index.headers["content-type"].startswith("text/html")
    assert "Laoyuan Image" in index.text
    _assert_security_headers(index)

    script = client.get("/app.js")
    assert script.status_code == 200
    assert script.headers["content-type"].startswith("text/javascript")

    stylesheet = client.get("/style.css")
    assert stylesheet.status_code == 200
    assert stylesheet.headers["content-type"].startswith("text/css")

    # The top-level static routes must not shadow the API namespace.
    unauthorized = client.get("/api/auth/me")
    assert unauthorized.status_code == 401
    assert unauthorized.headers["content-type"].startswith("application/json")


def test_mutating_api_requires_csrf(user_client):
    response = user_client.post(
        "/api/creations", json={"generation_id": "x"}
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "csrf_failed"
    _assert_security_headers(response)


def test_admin_api_requires_admin(user_client):
    response = user_client.get("/api/admin/users")
    assert response.status_code == 403
    _assert_security_headers(response)


def test_unauthorized_returns_json(client):
    response = client.get("/api/creations")
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["detail"] == "not authenticated"


def test_password_change_gate_blocks_api_until_changed(client, db_path):
    _insert_user(db_path, must_change_password=1)
    _login(client, "erin")

    blocked = client.get("/api/creations")
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == "password_change_required"

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["must_change_password"] is True

    changed = client.post(
        "/api/auth/change-password",
        json={"old_password": PASSWORD, "new_password": NEW_PASSWORD},
        headers=_csrf(client),
    )
    assert changed.status_code == 200

    # Changing the password invalidates every existing session.
    assert client.get("/api/creations").status_code == 401

    _login(client, "erin", NEW_PASSWORD)
    assert client.get("/api/creations").status_code == 200


def test_password_change_gate_allows_logout(client, db_path):
    _insert_user(db_path, must_change_password=1)
    _login(client, "erin")

    response = client.post("/api/auth/logout", headers=_csrf(client))
    assert response.status_code == 200


def test_unknown_api_returns_json_404(user_client):
    response = user_client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    _assert_security_headers(response)


def test_login_trailing_slash_is_not_public(client):
    response = client.post(
        "/api/auth/login/", json={"username": "nobody", "password": "x"}
    )
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["detail"] == "not authenticated"
    assert "ly_session" not in response.cookies


def test_server_error_returns_json_with_headers(db_path):
    from app.main import create_app

    app = create_app(db_path=db_path)

    @app.get("/boom")
    def boom():
        raise RuntimeError("boom")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/boom")

    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["detail"] == "internal server error"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"


class _ConnectedMCP:
    def __init__(self):
        self.connect_calls = 0

    async def connect(self):
        self.connect_calls += 1

    async def aclose(self):
        pass


class _BrokenMCP:
    async def connect(self):
        raise RuntimeError("mcp down")

    async def aclose(self):
        pass


def test_healthz_reports_mcp_and_caches_probe(db_path):
    from app.main import create_app

    probe = _ConnectedMCP()
    app = create_app(db_path=db_path, mcp_factory=lambda: probe)
    with TestClient(app) as client:
        first = client.get("/healthz")
        assert first.status_code == 200
        assert first.json()["status"] == "ok"
        assert first.json()["mcp"] == "ok"

        second = client.get("/healthz")
        assert second.json()["mcp"] == "ok"

    assert probe.connect_calls == 1


def test_healthz_reports_disconnected_mcp(db_path):
    from app.main import create_app

    app = create_app(db_path=db_path, mcp_factory=_BrokenMCP)
    with TestClient(app) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["mcp"] == "disconnected"


class _SlowMCP:
    def __init__(self):
        self.connect_calls = 0

    async def connect(self):
        self.connect_calls += 1
        await asyncio.sleep(0.05)

    async def aclose(self):
        pass


@pytest.mark.asyncio
async def test_probe_mcp_single_flight(db_path):
    from app.main import _probe_mcp, create_app

    probe = _SlowMCP()
    app = create_app(db_path=db_path, mcp_factory=lambda: probe)
    results = await asyncio.gather(*(_probe_mcp(app) for _ in range(5)))
    assert results == ["ok"] * 5
    assert probe.connect_calls == 1
