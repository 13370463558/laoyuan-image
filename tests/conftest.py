import io
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

PASSWORD = "correct horse battery"


class _StubMCP:
    """Inert MCP double so the shared app fixtures never touch the real upstream."""

    async def connect(self):
        return None

    async def generate_image(self, **_kwargs):
        raise RuntimeError("stub MCP must not generate images in shared fixtures")

    async def aclose(self):
        return None


def _stub_mcp_factory():
    return _StubMCP()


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
    assert response.status_code == 200
    return client


def _csrf(client):
    return {"X-CSRF-Token": client.cookies.get("ly_csrf")}


@pytest.fixture
def data_dir(tmp_path):
    return tmp_path


@pytest.fixture
def db_path(data_dir):
    return data_dir / "app.db"


@pytest.fixture
def app(db_path):
    from app.main import create_app

    return create_app(db_path=db_path, mcp_factory=_stub_mcp_factory)


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def sample_png_bytes():
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), (200, 160, 90)).save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.fixture
def user_client(client, db_path):
    _insert_user(db_path, "carol", "u-carol")
    return _login(client, "carol")


@pytest.fixture
def other_user_client(db_path):
    from app.main import create_app

    app = create_app(db_path=db_path, mcp_factory=_stub_mcp_factory)
    with TestClient(app) as second:
        _insert_user(db_path, "dave", "u-dave")
        _login(second, "dave")
        yield second


@pytest.fixture
def admin_client(db_path):
    from app.main import create_app

    app = create_app(db_path=db_path, mcp_factory=_stub_mcp_factory)
    with TestClient(app) as second:
        _insert_user(db_path, "root", "u-root", role="admin")
        _login(second, "root")
        yield second


@pytest.fixture
def succeeded_generation(db_path, data_dir, sample_png_bytes):
    from app import db, storage

    db.init_db(db_path)
    generation_id = "gen-saved"
    saved = storage.save_generation_image(
        data_dir, "u-carol", generation_id, 0, sample_png_bytes, max_upload_mb=10
    )
    relative = saved.file_path.relative_to(data_dir.resolve()).as_posix()
    now = int(time.time())
    db.execute(
        db_path,
        "INSERT INTO generations (id, user_id, prompt, model, size, resolution, "
        "quality, n, status, result_files, created_at, finished_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            generation_id,
            "u-carol",
            "a red fox",
            "workbuddy-ai/hy-image-3.5",
            "1024x1024",
            "1K",
            "high",
            1,
            "succeeded",
            f'["{relative}"]',
            now,
            now,
        ),
    )
    return generation_id


@pytest.fixture
def saved_creation(user_client, succeeded_generation):
    response = user_client.post(
        "/api/creations",
        json={"generation_id": succeeded_generation},
        headers=_csrf(user_client),
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def published_gallery(user_client, saved_creation):
    response = user_client.post(
        "/api/gallery",
        json={"creation_id": saved_creation["id"]},
        headers=_csrf(user_client),
    )
    assert response.status_code == 200, response.text
    return response.json()
