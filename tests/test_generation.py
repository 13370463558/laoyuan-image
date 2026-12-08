import asyncio
import io
import json
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.generation import GenerationRequest, validate_request
from app.mcp_client import MCPError

PASSWORD = "correct horse battery"
MODEL = "workbuddy-ai/hy-image-3.5"


def _csrf(client):
    return {"X-CSRF-Token": client.cookies.get("ly_csrf")}


def _insert_user(
    db_path,
    username="carol",
    user_id="u-carol",
    role="user",
    daily_limit=50,
    status="active",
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
            status,
            0,
            daily_limit,
            now,
            None,
        ),
    )


def test_prompt_allows_3000_characters_and_rejects_3001():
    validate_request(
        GenerationRequest(prompt="x" * 3000, model=MODEL, n=1),
        allowed_models=[MODEL],
        max_references=4,
    )
    with pytest.raises(ValueError, match="1-3000"):
        validate_request(
            GenerationRequest(prompt="x" * 3001, model=MODEL, n=1),
            allowed_models=[MODEL],
            max_references=4,
        )


def _usage(db_path, user_id):
    from app import db

    rows = db.query(
        db_path,
        "SELECT images FROM usage WHERE user_id = ? AND day = ?",
        (user_id, db.usage_day()),
    )
    return int(rows[0][0]) if rows else 0


def _generation(db_path, generation_id):
    from app import db

    rows = db.query(
        db_path,
        "SELECT status, error, result_files, n FROM generations WHERE id = ?",
        (generation_id,),
    )
    assert rows
    return rows[0]


async def _wait_terminal(db_path, generation_id, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = _generation(db_path, generation_id)
        if row[0] in ("succeeded", "failed"):
            return row
        await asyncio.sleep(0.01)
    raise AssertionError(f"generation {generation_id} did not finish")


class FakeMCP:
    def __init__(self, images, error=None):
        self.images = list(images)
        self.error = error
        self.calls = []

    async def generate_image(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return list(self.images)

    async def aclose(self):
        pass


@pytest.fixture
def fake_mcp(sample_png_bytes):
    # The brief's fake returns 1 image; sample_png_bytes is a 64x64 PNG.
    return FakeMCP([sample_png_bytes])


@pytest.fixture
def fake_mcp_failing():
    return FakeMCP([], error=MCPError("upstream exploded"))


def _service(db_path, fake, data_dir=None):
    from app import config
    from app.generation import GenerationService

    cfg = dict(config.DEFAULTS)
    cfg["generation_concurrency"] = 1
    return GenerationService(
        db_path,
        data_dir or db_path.parent,
        cfg,
        mcp_factory=lambda: fake,
    )


def _prepare_db(db_path, daily_limit=50):
    from app import db

    db.init_db(db_path)
    _insert_user(db_path, daily_limit=daily_limit)


@pytest.mark.asyncio
async def test_submit_deducts_quota_and_worker_completes(fake_mcp, db_path):
    from app.generation import GenerationRequest

    _prepare_db(db_path)
    service = _service(db_path, fake_mcp)
    await service.start()
    try:
        generation_id = await service.submit(
            "u-carol",
            GenerationRequest(prompt="a quiet lake", model=MODEL, n=1),
            [],
        )
        # Quota is pre-deducted inside submit, before any worker can run.
        assert _usage(db_path, "u-carol") == 1
        assert _generation(db_path, generation_id)[0] == "queued"

        status, error, result_files, _n = await _wait_terminal(db_path, generation_id)
        assert status == "succeeded", error
        assert _usage(db_path, "u-carol") == 1

        files = json.loads(result_files)
        assert len(files) == 1
        saved = db_path.parent / files[0]
        assert saved.exists() and saved.suffix == ".png"
        thumb = db_path.parent / "thumbs" / f"{generation_id}_0.webp"
        assert thumb.exists() and thumb.suffix == ".webp"
        assert fake_mcp.calls and fake_mcp.calls[0]["n"] == 1
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_failure_refunds_quota(fake_mcp_failing, db_path):
    from app.generation import GenerationRequest

    _prepare_db(db_path)
    service = _service(db_path, fake_mcp_failing)
    await service.start()
    try:
        generation_id = await service.submit(
            "u-carol",
            GenerationRequest(prompt="a broken lake", model=MODEL, n=2),
            [],
        )
        assert _usage(db_path, "u-carol") == 2

        status, error, _result_files, _n = await _wait_terminal(db_path, generation_id)
        assert status == "failed"
        assert "upstream exploded" in (error or "")
        assert _usage(db_path, "u-carol") == 0
        # A second refund must not deduct again.
        assert service.refund_quota(generation_id, "again") is False
        assert _usage(db_path, "u-carol") == 0
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_restart_marks_running_failed_and_refunds(db_path):
    from app import db

    _prepare_db(db_path)
    now = int(time.time())
    db.execute(
        db_path,
        "INSERT INTO generations (id, user_id, prompt, model, n, status, "
        "created_at, started_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("g-interrupted", "u-carol", "old", MODEL, 2, "running", now, now),
    )
    db.execute(
        db_path,
        "INSERT INTO usage (user_id, day, images) VALUES (?, ?, ?)",
        ("u-carol", db.usage_day(), 2),
    )

    service = _service(db_path, FakeMCP([]))
    await service.start()
    try:
        status, error, _result_files, _n = _generation(db_path, "g-interrupted")
        assert status == "failed"
        assert "restart" in (error or "")
        assert _usage(db_path, "u-carol") == 0
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_invalid_reference_upload_leaves_no_files(db_path, sample_png_bytes):
    from app.generation import GenerationRequest

    _prepare_db(db_path)
    service = _service(db_path, FakeMCP([]))
    with pytest.raises(ValueError):
        await service.submit(
            "u-carol",
            GenerationRequest(prompt="refs", model=MODEL, n=1),
            [("ok.png", sample_png_bytes), ("bad.png", b"not an image")],
        )
    uploads = db_path.parent / "uploads"
    assert not [path for path in uploads.rglob("*") if path.is_file()]
    assert _usage(db_path, "u-carol") == 0


@pytest.mark.asyncio
async def test_missing_user_is_unavailable(db_path):
    from app.generation import GenerationRequest, UserUnavailable

    _prepare_db(db_path)
    service = _service(db_path, FakeMCP([]))
    with pytest.raises(UserUnavailable):
        await service.submit(
            "u-missing",
            GenerationRequest(prompt="who", model=MODEL, n=1),
            [],
        )


@pytest.mark.asyncio
async def test_partial_save_failure_cleans_files_and_refunds(db_path, sample_png_bytes):
    from app.generation import GenerationRequest

    _prepare_db(db_path)
    fake = FakeMCP([sample_png_bytes, b"not an image"])
    service = _service(db_path, fake)
    await service.start()
    try:
        generation_id = await service.submit(
            "u-carol",
            GenerationRequest(prompt="two images", model=MODEL, n=2),
            [],
        )
        status, error, result_files, _n = await _wait_terminal(db_path, generation_id)
        assert status == "failed"
        assert "not an image" in (error or "")
        assert result_files is None
        assert _usage(db_path, "u-carol") == 0

        image_dir = db_path.parent / "images" / "u-carol" / generation_id
        assert not [path for path in image_dir.rglob("*") if path.is_file()]
        assert not list((db_path.parent / "thumbs").glob(f"{generation_id}_*"))
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_partial_success_records_audit_without_refund(db_path, sample_png_bytes):
    from app import db
    from app.generation import GenerationRequest

    _prepare_db(db_path)
    service = _service(db_path, FakeMCP([sample_png_bytes]))
    await service.start()
    try:
        generation_id = await service.submit(
            "u-carol",
            GenerationRequest(prompt="one of two", model=MODEL, n=2),
            [],
        )
        status, error, _result_files, _n = await _wait_terminal(db_path, generation_id)
        assert status == "succeeded", error
        assert _usage(db_path, "u-carol") == 2
        rows = db.query(
            db_path,
            "SELECT detail FROM audit_log WHERE action = 'generation_partial' "
            "AND target = ?",
            (generation_id,),
        )
        assert rows and "expected=2 actual=1" in rows[0][0]
    finally:
        await service.stop()


@pytest.fixture
def user_client(client, db_path):
    _insert_user(db_path)
    response = client.post(
        "/api/auth/login", json={"username": "carol", "password": PASSWORD}
    )
    assert response.status_code == 200
    return client


def test_quota_exceeded_returns_429(user_client, db_path):
    from app import db

    db.execute(
        db_path, "UPDATE users SET daily_image_limit = 0 WHERE id = 'u-carol'"
    )
    response = user_client.post(
        "/api/generations",
        data={"prompt": "a cat", "model": MODEL, "n": "1"},
        headers=_csrf(user_client),
    )
    assert response.status_code == 429


def test_parameter_validation_rejects_bad_size(user_client):
    response = user_client.post(
        "/api/generations",
        data={"prompt": "a cat", "model": MODEL, "n": "1", "size": "not-a-size"},
        headers=_csrf(user_client),
    )
    assert response.status_code == 400


def test_quota_summary_returns_limit_used_and_remaining(user_client):
    r = user_client.get("/api/generations/quota")
    assert r.status_code == 200
    data = r.json()
    assert data["daily_limit"] == 50
    assert data["used_today"] == 0
    assert data["remaining_today"] == 50


def test_quota_summary_counts_usage_today(user_client, db_path):
    from app import db

    db.execute(
        db_path,
        "INSERT INTO usage (user_id, day, images) VALUES (?, ?, ?)",
        ("u-carol", db.usage_day(), 12),
    )
    r = user_client.get("/api/generations/quota")
    assert r.status_code == 200
    data = r.json()
    assert data["daily_limit"] == 50
    assert data["used_today"] == 12
    assert data["remaining_today"] == 38


@pytest.fixture
def fake_client(db_path, sample_png_bytes):
    from app.main import create_app

    fake = FakeMCP([sample_png_bytes])
    app = create_app(db_path=db_path, mcp_factory=lambda: fake)
    with TestClient(app) as client:
        _insert_user(db_path)
        response = client.post(
            "/api/auth/login", json={"username": "carol", "password": PASSWORD}
        )
        assert response.status_code == 200
        yield client, db_path, fake


def _wait_detail(client, generation_id, timeout=5.0):
    deadline = time.monotonic() + timeout
    detail = None
    while time.monotonic() < deadline:
        detail = client.get(f"/api/generations/{generation_id}").json()
        if detail["status"] in ("succeeded", "failed"):
            return detail
        time.sleep(0.02)
    raise AssertionError(f"generation {generation_id} did not finish: {detail}")


def _submit(client, prompt="a red fox", n=1):
    response = client.post(
        "/api/generations",
        data={"prompt": prompt, "model": MODEL, "n": str(n)},
        headers=_csrf(client),
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "queued"
    return payload["id"]


def test_api_submit_fetch_media_and_delete(fake_client):
    client, db_path, _fake = fake_client
    assert (
        client.post(
            "/api/generations",
            data={"prompt": "no csrf", "model": MODEL, "n": "1"},
        ).status_code
        == 403
    )

    generation_id = _submit(client)

    detail = _wait_detail(client, generation_id)
    assert detail["status"] == "succeeded", detail
    assert len(detail["results"]) == 1
    url = detail["results"][0]["url"]
    thumb_url = detail["results"][0]["thumb_url"]

    image_response = client.get(url)
    assert image_response.status_code == 200
    assert image_response.headers["content-type"] == "image/png"
    thumb_response = client.get(thumb_url)
    assert thumb_response.status_code == 200

    from app import db

    paths = json.loads(
        db.query(
            db_path,
            "SELECT result_files FROM generations WHERE id = ?",
            (generation_id,),
        )[0][0]
    )
    original = db_path.parent / paths[0]
    thumb = db_path.parent / "thumbs" / f"{generation_id}_0.webp"
    assert original.exists() and thumb.exists()

    assert client.delete(f"/api/generations/{generation_id}").status_code == 403
    deleted = client.delete(
        f"/api/generations/{generation_id}", headers=_csrf(client)
    )
    assert deleted.status_code == 200
    assert client.get(f"/api/generations/{generation_id}").status_code == 404
    assert not original.exists() and not thumb.exists()


def test_list_generations_scoped_to_user(fake_client):
    client, db_path, _fake = fake_client
    generation_id = _submit(client)
    _wait_detail(client, generation_id)

    items = client.get("/api/generations").json()["items"]
    assert [item["id"] for item in items] == [generation_id]

    _insert_user(db_path, username="dave", user_id="u-dave")
    login = client.post(
        "/api/auth/login", json={"username": "dave", "password": PASSWORD}
    )
    assert login.status_code == 200
    assert client.get("/api/generations").json()["items"] == []


def test_list_generations_cursor_keeps_same_second_rows(fake_client):
    client, db_path, _fake = fake_client
    from app import db

    stamp = int(time.time())
    for index in range(3):
        db.execute(
            db_path,
            "INSERT INTO generations (id, user_id, prompt, model, n, status, "
            "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (f"g-{index}", "u-carol", "p", MODEL, 1, "succeeded", stamp),
        )

    first = client.get("/api/generations", params={"limit": 2}).json()
    assert [item["id"] for item in first["items"]] == ["g-2", "g-1"]
    assert first["next_cursor"]

    second = client.get(
        "/api/generations",
        params={"limit": 2, "cursor": first["next_cursor"]},
    ).json()
    assert [item["id"] for item in second["items"]] == ["g-0"]
    assert second["next_cursor"] is None

    bad = client.get("/api/generations", params={"cursor": "bogus"})
    assert bad.status_code == 400


def test_admin_can_view_other_users_generation(fake_client):
    client, db_path, _fake = fake_client
    generation_id = _submit(client)
    _wait_detail(client, generation_id)

    _insert_user(db_path, username="root", user_id="u-root", role="admin")
    login = client.post(
        "/api/auth/login", json={"username": "root", "password": PASSWORD}
    )
    assert login.status_code == 200

    detail = client.get(f"/api/generations/{generation_id}")
    assert detail.status_code == 200
    assert detail.json()["user_id"] == "u-carol"


# ---------------------------------------------------------------------------
# Cancelling queued / running generations
# ---------------------------------------------------------------------------


class BlockingMCP:
    """MCP double that blocks its first call until released or cancelled."""

    def __init__(self, images):
        self.images = list(images)
        self.gate = asyncio.Event()
        self.started = asyncio.Event()
        self.calls = 0
        self.cancelled = 0

    async def generate_image(self, **_kwargs):
        self.calls += 1
        self.started.set()
        if self.calls == 1:
            try:
                await self.gate.wait()
            except asyncio.CancelledError:
                self.cancelled += 1
                raise
        return list(self.images)

    async def aclose(self):
        pass


def _wait_status(db_path, generation_id, wanted, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = _generation(db_path, generation_id)
        if row[0] == wanted:
            return row
        time.sleep(0.01)
    raise AssertionError(f"{generation_id} never reached {wanted}: {row}")


def _insert_generation(db_path, generation_id, status="running", n=1, user_id="u-carol"):
    from app import db

    now = int(time.time())
    db.execute(
        db_path,
        "INSERT INTO generations (id, user_id, prompt, model, n, status, "
        "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (generation_id, user_id, "p", MODEL, n, status, now),
    )


@pytest.mark.asyncio
async def test_cancel_running_generation_refunds_and_worker_survives(
    db_path, sample_png_bytes
):
    from app.generation import GenerationRequest

    _prepare_db(db_path)
    fake = BlockingMCP([sample_png_bytes])
    service = _service(db_path, fake)
    await service.start()
    try:
        generation_id = await service.submit(
            "u-carol", GenerationRequest(prompt="cancel me", model=MODEL, n=2), []
        )
        await asyncio.wait_for(fake.started.wait(), 5)
        assert _usage(db_path, "u-carol") == 2
        assert _generation(db_path, generation_id)[0] == "running"

        assert await service.cancel_generation(generation_id) is True
        status, error, result_files, _n = await _wait_terminal(db_path, generation_id)
        assert status == "failed"
        assert "cancelled by user" in (error or "")
        assert result_files is None
        assert _usage(db_path, "u-carol") == 0
        deadline = time.monotonic() + 5
        while fake.cancelled != 1 and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        assert fake.cancelled == 1
        assert not list((db_path.parent / "images").rglob("*"))

        # A second cancel must not refund again.
        assert await service.cancel_generation(generation_id) is False
        assert _usage(db_path, "u-carol") == 0

        # The worker is still alive and serves the next generation.
        next_id = await service.submit(
            "u-carol", GenerationRequest(prompt="after cancel", model=MODEL, n=1), []
        )
        status, error, result_files, _n = await _wait_terminal(db_path, next_id)
        assert status == "succeeded", error
        assert len(json.loads(result_files)) == 1
        assert _usage(db_path, "u-carol") == 1
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_cancel_queued_generation_then_first_completes(
    db_path, sample_png_bytes
):
    from app.generation import GenerationRequest

    _prepare_db(db_path)
    fake = BlockingMCP([sample_png_bytes])
    service = _service(db_path, fake)  # concurrency = 1
    await service.start()
    try:
        first = await service.submit(
            "u-carol", GenerationRequest(prompt="first", model=MODEL, n=1), []
        )
        await asyncio.wait_for(fake.started.wait(), 5)
        second = await service.submit(
            "u-carol", GenerationRequest(prompt="second", model=MODEL, n=1), []
        )
        assert _generation(db_path, second)[0] == "queued"
        assert _usage(db_path, "u-carol") == 2

        assert await service.cancel_generation(second) is True
        status, error, _files, _n = _generation(db_path, second)
        assert status == "failed"
        assert "cancelled by user" in (error or "")
        assert _usage(db_path, "u-carol") == 1

        fake.gate.set()
        status, error, _files, _n = await _wait_terminal(db_path, first)
        assert status == "succeeded", error
        assert _usage(db_path, "u-carol") == 1

        # The cancelled queue entry was dropped without breaking the worker.
        third = await service.submit(
            "u-carol", GenerationRequest(prompt="third", model=MODEL, n=1), []
        )
        status, error, _files, _n = await _wait_terminal(db_path, third)
        assert status == "succeeded", error
        assert fake.calls == 2
    finally:
        await service.stop()


def test_api_cancel_running_generation(db_path, sample_png_bytes):
    from app.main import create_app

    fake = BlockingMCP([sample_png_bytes])
    app = create_app(db_path=db_path, mcp_factory=lambda: fake)
    with TestClient(app) as client:
        _insert_user(db_path)
        assert (
            client.post(
                "/api/auth/login", json={"username": "carol", "password": PASSWORD}
            ).status_code
            == 200
        )
        generation_id = _submit(client)
        _wait_status(db_path, generation_id, "running")
        assert _usage(db_path, "u-carol") == 1

        response = client.post(
            f"/api/generations/{generation_id}/cancel", headers=_csrf(client)
        )
        assert response.status_code == 200, response.text
        assert response.json() == {"ok": True, "status": "failed"}

        detail = client.get(f"/api/generations/{generation_id}").json()
        assert detail["status"] == "failed"
        assert "cancelled by user" in (detail["error"] or "")
        assert detail["results"] == []
        assert _usage(db_path, "u-carol") == 0

        again = client.post(
            f"/api/generations/{generation_id}/cancel", headers=_csrf(client)
        )
        assert again.status_code == 409
        assert _usage(db_path, "u-carol") == 0

        # Worker still serves the queue after the cancel.
        follow_up = _submit(client, prompt="after cancel")
        detail = _wait_detail(client, follow_up)
        assert detail["status"] == "succeeded", detail
        assert _usage(db_path, "u-carol") == 1


def test_api_cancel_requires_csrf(user_client, db_path):
    _insert_generation(db_path, "g-running")
    response = user_client.post("/api/generations/g-running/cancel")
    assert response.status_code == 403


def test_api_cancel_rejects_non_owner(user_client, db_path):
    _insert_user(db_path, username="dave", user_id="u-dave")
    _insert_generation(db_path, "g-other", user_id="u-dave")
    response = user_client.post(
        "/api/generations/g-other/cancel", headers=_csrf(user_client)
    )
    assert response.status_code == 403


def test_api_cancel_missing_returns_404(user_client):
    response = user_client.post(
        "/api/generations/does-not-exist/cancel", headers=_csrf(user_client)
    )
    assert response.status_code == 404


def test_api_cancel_finished_generation_returns_409(user_client, db_path):
    from app import db

    _insert_generation(db_path, "g-done", status="succeeded")
    db.execute(
        db_path,
        "INSERT INTO usage (user_id, day, images) VALUES (?, ?, ?)",
        ("u-carol", db.usage_day(), 3),
    )
    response = user_client.post(
        "/api/generations/g-done/cancel", headers=_csrf(user_client)
    )
    assert response.status_code == 409
    assert _usage(db_path, "u-carol") == 3


class StrayCancelledErrorMCP:
    """First call raises CancelledError without the task itself being cancelled."""

    def __init__(self, images):
        self.images = list(images)
        self.calls = 0

    async def generate_image(self, **_kwargs):
        self.calls += 1
        if self.calls == 1:
            raise asyncio.CancelledError()
        return list(self.images)

    async def aclose(self):
        pass


@pytest.mark.asyncio
async def test_stray_cancelled_error_does_not_kill_worker(db_path, sample_png_bytes):
    from app.generation import GenerationRequest

    _prepare_db(db_path)
    fake = StrayCancelledErrorMCP([sample_png_bytes])
    service = _service(db_path, fake)
    await service.start()
    try:
        first = await service.submit(
            "u-carol", GenerationRequest(prompt="boom", model=MODEL, n=2), []
        )
        status, error, result_files, _n = await _wait_terminal(db_path, first)
        assert status == "failed"
        assert "cancelled" in (error or "")
        assert result_files is None
        assert _usage(db_path, "u-carol") == 0

        # The worker survived the stray CancelledError and keeps consuming.
        second = await service.submit(
            "u-carol", GenerationRequest(prompt="still alive", model=MODEL, n=1), []
        )
        status, error, result_files, _n = await _wait_terminal(db_path, second)
        assert status == "succeeded", error
        assert len(json.loads(result_files)) == 1
        assert _usage(db_path, "u-carol") == 1
        assert len(service._tasks) == 1 and not service._tasks[0].done()
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_cancelled_queued_generation_removes_reference_uploads(
    db_path, sample_png_bytes
):
    from app.generation import GenerationRequest

    _prepare_db(db_path)
    fake = BlockingMCP([sample_png_bytes])
    service = _service(db_path, fake)
    await service.start()
    try:
        first = await service.submit(
            "u-carol", GenerationRequest(prompt="first", model=MODEL, n=1), []
        )
        await asyncio.wait_for(fake.started.wait(), 5)
        second = await service.submit(
            "u-carol",
            GenerationRequest(prompt="queued refs", model=MODEL, n=1),
            [("ref.png", sample_png_bytes)],
        )
        upload_dir = db_path.parent / "uploads" / "u-carol" / second
        assert upload_dir.is_dir()

        assert await service.cancel_generation(second) is True
        assert _generation(db_path, second)[0] == "failed"

        fake.gate.set()
        status, error, _files, _n = await _wait_terminal(db_path, first)
        assert status == "succeeded", error

        deadline = time.monotonic() + 5
        while upload_dir.exists() and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        assert not upload_dir.exists()
    finally:
        await service.stop()
