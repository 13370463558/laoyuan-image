import asyncio
import time

import pytest


def _csrf(client):
    return {"X-CSRF-Token": client.cookies.get("ly_csrf")}


def _save(client, generation_id, index=None):
    payload = {"generation_id": generation_id}
    if index is not None:
        payload["index"] = index
    return client.post("/api/creations", json=payload, headers=_csrf(client))


def test_save_creation_copies_file_and_sets_7_day_expiry(
    user_client, succeeded_generation, data_dir, db_path, sample_png_bytes
):
    from app import db

    response = _save(user_client, succeeded_generation)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["days_left"] == 7
    assert data["generation_id"] == succeeded_generation
    assert data["url"] == f"/media/creations/{data['id']}"
    assert data["thumb_url"] == f"/media/creations/{data['id']}/thumb"

    copied = data_dir / "creations" / f"{data['id']}.png"
    thumb = data_dir / "thumbs" / f"creation_{data['id']}.webp"
    assert copied.read_bytes() == sample_png_bytes
    assert thumb.is_file()

    rows = db.query(
        db_path,
        "SELECT generation_id, saved_at, expires_at FROM creations WHERE id = ?",
        (data["id"],),
    )
    assert len(rows) == 1
    generation_id, saved_at, expires_at = rows[0]
    assert generation_id == succeeded_generation
    assert expires_at == saved_at + 7 * 86400
    assert expires_at == data["expires_at"]


def test_list_only_own_creations(
    user_client, other_user_client, succeeded_generation
):
    assert _save(user_client, succeeded_generation).status_code == 200

    assert other_user_client.get("/api/creations").json()["items"] == []
    items = user_client.get("/api/creations").json()["items"]
    assert len(items) == 1
    assert items[0]["generation_id"] == succeeded_generation
    assert items[0]["days_left"] == 7


def test_delete_creation_removes_file(
    user_client, succeeded_generation, data_dir, db_path
):
    from app import db

    creation_id = _save(user_client, succeeded_generation).json()["id"]
    copied = data_dir / "creations" / f"{creation_id}.png"
    thumb = data_dir / "thumbs" / f"creation_{creation_id}.webp"
    assert copied.is_file()

    response = user_client.delete(
        f"/api/creations/{creation_id}", headers=_csrf(user_client)
    )
    assert response.status_code == 200
    assert not copied.exists()
    assert not thumb.exists()
    assert db.query(db_path, "SELECT 1 FROM creations WHERE id = ?", (creation_id,)) == []


def test_other_user_cannot_read_or_delete_creation(
    user_client, other_user_client, succeeded_generation
):
    creation = _save(user_client, succeeded_generation).json()

    assert (
        other_user_client.get(f"/media/creations/{creation['id']}").status_code == 403
    )
    assert (
        other_user_client.delete(
            f"/api/creations/{creation['id']}", headers=_csrf(other_user_client)
        ).status_code
        == 404
    )


def test_save_requires_csrf(user_client, succeeded_generation):
    response = user_client.post(
        "/api/creations", json={"generation_id": succeeded_generation}
    )
    assert response.status_code == 403


def test_cannot_save_other_users_or_unsucceeded_generation(user_client, db_path):
    from app import db

    now = int(time.time())
    db.execute(
        db_path,
        "INSERT INTO generations (id, user_id, prompt, model, n, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("gen-other", "u-dave", "p", "workbuddy-ai/hy-image-3.5", 1, "succeeded", now),
    )
    db.execute(
        db_path,
        "INSERT INTO generations (id, user_id, prompt, model, n, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("gen-queued", "u-carol", "p", "workbuddy-ai/hy-image-3.5", 1, "queued", now),
    )

    assert _save(user_client, "gen-other").status_code == 404
    assert _save(user_client, "gen-queued").status_code == 409


def test_creation_media_serves_png_and_thumb(user_client, succeeded_generation):
    creation = _save(user_client, succeeded_generation).json()

    full = user_client.get(creation["url"])
    assert full.status_code == 200
    assert full.headers["content-type"] == "image/png"
    thumb = user_client.get(creation["thumb_url"])
    assert thumb.status_code == 200
    assert thumb.headers["content-type"] == "image/webp"


def test_expired_creation_media_is_not_served(
    user_client, succeeded_generation, db_path
):
    from app import db

    creation = _save(user_client, succeeded_generation).json()
    db.execute(
        db_path,
        "UPDATE creations SET expires_at = ? WHERE id = ?",
        (int(time.time()) - 1, creation["id"]),
    )

    assert user_client.get(creation["url"]).status_code == 404
    assert user_client.get(creation["thumb_url"]).status_code == 404


def test_save_and_delete_write_audit_log(
    user_client, succeeded_generation, db_path
):
    from app import db

    creation = _save(user_client, succeeded_generation).json()
    user_client.delete(f"/api/creations/{creation['id']}", headers=_csrf(user_client))

    rows = db.query(
        db_path,
        "SELECT action FROM audit_log WHERE target = ?",
        (creation["id"],),
    )
    actions = {row[0] for row in rows}
    assert {"creation_save", "creation_delete"} <= actions


def test_saved_generation_original_survives_storage_cleanup(
    user_client, succeeded_generation, data_dir, db_path
):
    from app import db, storage

    _save(user_client, succeeded_generation)
    original = data_dir / "images" / "u-carol" / succeeded_generation / "0.png"
    assert original.is_file()

    now = int(time.time())
    db.execute(
        db_path,
        "UPDATE generations SET created_at = ? WHERE id = ?",
        (now - 2 * 86400, succeeded_generation),
    )
    stats = storage.cleanup_files(db_path, data_dir, now=now)

    assert original.is_file()
    assert stats["generations"] == 0


def test_list_days_left_rounds_up_remaining_time(
    user_client, succeeded_generation, db_path
):
    from app import db

    creation_id = _save(user_client, succeeded_generation).json()["id"]
    now = int(time.time())
    db.execute(
        db_path,
        "UPDATE creations SET expires_at = ? WHERE id = ?",
        (now + 86400 // 2, creation_id),
    )

    items = user_client.get("/api/creations").json()["items"]
    assert items[0]["days_left"] == 1


def test_cursor_pages_same_second_saves(
    user_client, succeeded_generation, db_path
):
    from app import db

    creation_ids = []
    for _ in range(3):
        response = _save(user_client, succeeded_generation)
        assert response.status_code == 200
        creation_ids.append(response.json()["id"])
    db.execute(
        db_path,
        "UPDATE creations SET saved_at = ?",
        (int(time.time()),),
    )

    first = user_client.get("/api/creations", params={"limit": 2}).json()
    assert len(first["items"]) == 2
    assert first["next_cursor"]

    second = user_client.get(
        "/api/creations", params={"limit": 2, "cursor": first["next_cursor"]}
    ).json()
    assert len(second["items"]) == 1
    assert second["next_cursor"] is None

    seen = [item["id"] for item in first["items"] + second["items"]]
    assert sorted(seen) == sorted(creation_ids)
    assert len(set(seen)) == 3


def test_invalid_cursor_is_rejected(user_client):
    assert (
        user_client.get("/api/creations", params={"cursor": "not-a-cursor"}).status_code
        == 400
    )


@pytest.mark.asyncio
async def test_cleanup_loop_runs_creation_and_storage_cleanup(monkeypatch):
    from app import creations

    calls = []
    monkeypatch.setattr(
        creations, "cleanup_expired", lambda db_path, data_dir: calls.append("creations")
    )
    monkeypatch.setattr(
        creations.storage,
        "cleanup_files",
        lambda db_path, data_dir: calls.append("storage"),
    )

    task = asyncio.create_task(creations.cleanup_loop("db", "data", interval=0.01))
    try:
        for _ in range(100):
            if {"creations", "storage"} <= set(calls):
                break
            await asyncio.sleep(0.01)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert {"creations", "storage"} <= set(calls)


def test_cleanup_expired_creation(
    user_client, succeeded_generation, data_dir, db_path
):
    from app import creations, db

    creation_id = _save(user_client, succeeded_generation).json()["id"]
    copied = data_dir / "creations" / f"{creation_id}.png"
    thumb = data_dir / "thumbs" / f"creation_{creation_id}.webp"
    now = int(time.time())
    db.execute(
        db_path,
        "UPDATE creations SET expires_at = ? WHERE id = ?",
        (now - 1, creation_id),
    )

    removed = creations.cleanup_expired(db_path, data_dir, now=now)

    assert removed == 1
    assert not copied.exists()
    assert not thumb.exists()
    assert db.query(db_path, "SELECT 1 FROM creations WHERE id = ?", (creation_id,)) == []


def test_cleanup_expired_keeps_fresh_creation(
    user_client, succeeded_generation, data_dir, db_path
):
    from app import creations, db

    creation_id = _save(user_client, succeeded_generation).json()["id"]
    copied = data_dir / "creations" / f"{creation_id}.png"

    removed = creations.cleanup_expired(db_path, data_dir)

    assert removed == 0
    assert copied.is_file()
    assert db.query(db_path, "SELECT 1 FROM creations WHERE id = ?", (creation_id,))
