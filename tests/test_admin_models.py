"""Admin model management: MCP discovery, enablement and user-facing catalog."""

import asyncio
import stat
import time

import pytest
from fastapi.testclient import TestClient

PASSWORD = "correct horse battery"
DEFAULT_MODELS = [
    "workbuddy-ai/hy-image-3.5",
    "workbuddy/hunyuan-image-alpha",
    "hhj/agnes-image-2.5-flash",
    "qwen/qwen-image-3.0",
]
NEW_MODEL = "acme/aurora-image-1"


def _csrf(client):
    return {"X-CSRF-Token": client.cookies.get("ly_csrf")}


def _insert_user(db_path, username, user_id, role="user"):
    from app import db
    from app.auth import hash_password

    now = int(time.time())
    db.execute(
        db_path,
        "INSERT INTO users (id, username, password_hash, role, status, "
        "must_change_password, daily_image_limit, created_at, last_login_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (user_id, username, hash_password(PASSWORD), role, "active", 0, 50, now, None),
    )


def _login(client, username):
    response = client.post(
        "/api/auth/login", json={"username": username, "password": PASSWORD}
    )
    assert response.status_code == 200, response.text


class ModelsStubMCP:
    """Stub MCP exposing tools/list plus a working generate_image."""

    def __init__(self, images=None, list_error=None):
        self.images = list(images or [])
        self.list_error = list_error
        self.generated = []

    async def connect(self):
        return None

    async def list_tools(self):
        if self.list_error is not None:
            raise self.list_error
        return [
            {
                "name": "generate_image",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "prompt": {"type": "string"},
                        "model": {
                            "type": "string",
                            "enum": DEFAULT_MODELS + [NEW_MODEL],
                        },
                    },
                },
            }
        ]

    async def generate_image(self, **kwargs):
        self.generated.append(kwargs)
        return list(self.images)

    async def aclose(self):
        return None


@pytest.fixture
def models_client(db_path, sample_png_bytes):
    from app.main import create_app

    stub = ModelsStubMCP([sample_png_bytes])
    app = create_app(db_path=db_path, mcp_factory=lambda: stub)
    with TestClient(app) as client:
        _insert_user(db_path, "root", "u-root", role="admin")
        _login(client, "root")
        yield client, db_path, stub


@pytest.fixture
def offline_models_client(db_path):
    from app.main import create_app

    stub = ModelsStubMCP(list_error=RuntimeError("upstream down"))
    app = create_app(db_path=db_path, mcp_factory=lambda: stub)
    with TestClient(app) as client:
        _insert_user(db_path, "root", "u-root", role="admin")
        _login(client, "root")
        yield client, db_path, stub


def test_admin_get_models_reports_available_enabled_and_default(models_client):
    client, _db_path, _stub = models_client

    response = client.get("/api/admin/models")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["error"] is None
    assert [item["id"] for item in data["available"]] == DEFAULT_MODELS + [NEW_MODEL]
    assert all(item["label"] for item in data["available"])
    assert data["enabled"] == DEFAULT_MODELS
    assert data["default_model"] == DEFAULT_MODELS[0]


def test_patch_subset_limits_user_catalog_and_generation(models_client):
    client, db_path, stub = models_client

    enabled = [DEFAULT_MODELS[0], NEW_MODEL]
    response = client.patch(
        "/api/admin/models",
        json={"enabled_models": enabled},
        headers=_csrf(client),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["enabled"] == enabled
    assert data["default_model"] == enabled[0]
    assert len(data["available"]) == 5

    # Persisted for a restart.
    from app import config

    saved = config.load_config(db_path.parent / "config.json")
    assert saved["allowed_models"] == enabled
    assert saved["default_model"] == enabled[0]

    _insert_user(db_path, "carol", "u-carol")
    _login(client, "carol")

    catalog = client.get("/api/models")
    assert catalog.status_code == 200, catalog.text
    assert [item["id"] for item in catalog.json()["models"]] == enabled
    assert catalog.json()["default_model"] == enabled[0]

    disabled = client.post(
        "/api/generations",
        data={"prompt": "a cat", "model": DEFAULT_MODELS[1], "n": "1"},
        headers=_csrf(client),
    )
    assert disabled.status_code == 400, disabled.text
    assert disabled.json()["detail"] == "model not allowed"

    accepted = client.post(
        "/api/generations",
        data={"prompt": "a cat", "model": NEW_MODEL, "n": "1"},
        headers=_csrf(client),
    )
    assert accepted.status_code == 200, accepted.text

    # Omitting the model falls back to the configured default.
    defaulted = client.post(
        "/api/generations",
        data={"prompt": "a dog", "n": "1"},
        headers=_csrf(client),
    )
    assert defaulted.status_code == 200, defaulted.text
    assert stub.generated[-1]["model"] == enabled[0]


def test_patch_rejects_empty_and_whitespace_lists(models_client):
    client, _db_path, _stub = models_client

    empty = client.patch(
        "/api/admin/models", json={"enabled_models": []}, headers=_csrf(client)
    )
    assert empty.status_code in (400, 422)

    blank = client.patch(
        "/api/admin/models",
        json={"enabled_models": [" ", ""]},
        headers=_csrf(client),
    )
    assert blank.status_code == 400
    assert blank.json()["detail"] == "at least one model required"


def test_patch_rejects_model_not_offered_by_mcp(models_client):
    client, _db_path, _stub = models_client

    response = client.patch(
        "/api/admin/models",
        json={"enabled_models": ["ghost/model"]},
        headers=_csrf(client),
    )
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "model not supported by MCP"


def test_patch_rejects_default_model_outside_enabled(models_client):
    client, _db_path, _stub = models_client

    response = client.patch(
        "/api/admin/models",
        json={"enabled_models": [DEFAULT_MODELS[0]], "default_model": DEFAULT_MODELS[1]},
        headers=_csrf(client),
    )
    assert response.status_code == 400, response.text


def test_non_admin_cannot_read_or_update_models(models_client):
    client, db_path, _stub = models_client

    _insert_user(db_path, "carol", "u-carol")
    _login(client, "carol")

    assert client.get("/api/admin/models").status_code == 403
    assert (
        client.patch(
            "/api/admin/models",
            json={"enabled_models": [DEFAULT_MODELS[0]]},
            headers=_csrf(client),
        ).status_code
        == 403
    )


def test_models_requires_login(client):
    assert client.get("/api/models").status_code == 401
    assert client.get("/api/admin/models").status_code == 401


def test_mcp_unavailable_falls_back_to_current_configuration(offline_models_client):
    client, _db_path, _stub = offline_models_client

    response = client.get("/api/admin/models")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["available"] == []
    assert data["error"]
    assert data["enabled"] == DEFAULT_MODELS
    assert data["default_model"] == DEFAULT_MODELS[0]

    rejected = client.patch(
        "/api/admin/models",
        json={"enabled_models": ["ghost/model"]},
        headers=_csrf(client),
    )
    assert rejected.status_code == 400, rejected.text

    accepted = client.patch(
        "/api/admin/models",
        json={"enabled_models": [DEFAULT_MODELS[0], DEFAULT_MODELS[1]]},
        headers=_csrf(client),
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["enabled"] == [DEFAULT_MODELS[0], DEFAULT_MODELS[1]]
    assert accepted.json()["error"]


def test_save_config_roundtrip_and_permissions(tmp_path):
    from app import config

    path = tmp_path / "config.json"
    saved = config.save_config(
        path, {"allowed_models": [NEW_MODEL], "default_model": NEW_MODEL}
    )
    assert saved["allowed_models"] == [NEW_MODEL]
    assert saved["default_model"] == NEW_MODEL
    assert path.exists()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not [p for p in tmp_path.iterdir() if p.name != "config.json"]

    reloaded = config.load_config(path)
    assert reloaded["allowed_models"] == [NEW_MODEL]
    assert reloaded["default_model"] == NEW_MODEL
    # Unrelated keys keep their defaults instead of being dropped.
    assert reloaded["port"] == config.DEFAULTS["port"]


def test_service_default_model_falls_back_to_first_allowed(db_path):
    from app.generation import GenerationService

    cfg = dict(
        {
            "allowed_models": ["a/one", "b/two"],
            "default_model": "missing/three",
            "generation_concurrency": 1,
        }
    )
    service = GenerationService(db_path, db_path.parent, cfg, mcp_factory=lambda: None)
    assert service.default_model == "a/one"

    with pytest.raises(ValueError):
        service.update_models(["  ", ""])
    service.update_models(["b/two", "b/two", "c/three"], default_model="nope")
    assert service.allowed_models == ("b/two", "c/three")
    assert service.default_model == "b/two"
    assert service.config["allowed_models"] == ["b/two", "c/three"]
    assert service.config["default_model"] == "b/two"


def test_mcp_timeout_is_bounded_and_falls_back(db_path, monkeypatch):
    from app import admin as admin_module
    from app.main import create_app

    monkeypatch.setattr(admin_module, "MCP_MODELS_TIMEOUT", 0.05)

    class HangingMCP:
        def __init__(self):
            self.closed = False

        async def connect(self):
            return None

        async def list_tools(self):
            await asyncio.sleep(30)

        async def aclose(self):
            self.closed = True

    stub = HangingMCP()
    app = create_app(db_path=db_path, mcp_factory=lambda: stub)
    with TestClient(app) as client:
        _insert_user(db_path, "root", "u-root", role="admin")
        _login(client, "root")

        started = time.monotonic()
        response = client.get("/api/admin/models")
        elapsed = time.monotonic() - started

        assert response.status_code == 200, response.text
        data = response.json()
        assert data["error"] == "mcp timeout"
        assert data["available"] == []
        assert data["enabled"] == DEFAULT_MODELS
        assert elapsed < 2.0, f"request blocked for {elapsed:.2f}s"
        assert stub.closed

        # Offline fallback still lets the admin keep the current models.
        kept = client.patch(
            "/api/admin/models",
            json={"enabled_models": [DEFAULT_MODELS[0]]},
            headers=_csrf(client),
        )
        assert kept.status_code == 200, kept.text
        assert kept.json()["enabled"] == [DEFAULT_MODELS[0]]


@pytest.mark.asyncio
async def test_models_lock_serialises_updates(db_path):
    from app.generation import GenerationService

    cfg = {
        "allowed_models": ["a/one", "b/two"],
        "default_model": "a/one",
        "generation_concurrency": 1,
    }
    service = GenerationService(db_path, db_path.parent, cfg, mcp_factory=lambda: None)
    assert isinstance(service.models_lock, asyncio.Lock)

    order = []

    async def apply(models, delay):
        async with service.models_lock:
            order.append(("start", models[0]))
            await asyncio.sleep(delay)
            service.update_models(models)
            order.append(("end", models[0]))

    await asyncio.gather(apply(["a/one"], 0.02), apply(["b/two"], 0))

    # The slow holder finishes before the second task enters the section.
    assert order == [
        ("start", "a/one"),
        ("end", "a/one"),
        ("start", "b/two"),
        ("end", "b/two"),
    ]
    assert service.allowed_models == ("b/two",)


def test_patch_holds_lock_across_update_and_save(models_client, monkeypatch):
    from app import admin as admin_module

    client, db_path, _stub = models_client
    real_save = admin_module.config.save_config
    seen = {}

    def spy(path, updates):
        service = client.app.state.generation_service
        seen["locked"] = service.models_lock.locked()
        seen["enabled_in_memory"] = list(service.allowed_models)
        return real_save(path, updates)

    monkeypatch.setattr(admin_module.config, "save_config", spy)
    enabled = [DEFAULT_MODELS[0], NEW_MODEL]
    response = client.patch(
        "/api/admin/models",
        json={"enabled_models": enabled},
        headers=_csrf(client),
    )
    assert response.status_code == 200, response.text
    assert seen["locked"] is True
    assert seen["enabled_in_memory"] == enabled
    assert response.json()["enabled"] == enabled
