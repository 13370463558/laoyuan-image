import json
import time

import pytest

PASSWORD = "correct horse battery"


def _csrf(client):
    return {"X-CSRF-Token": client.cookies.get("ly_csrf")}


def _insert_user(
    db_path,
    username,
    user_id,
    password=PASSWORD,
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


def _parse_credential_file(path):
    fields = {}
    for line in path.read_text().splitlines():
        key, _, value = line.partition(": ")
        fields[key] = value
    return fields


@pytest.fixture
def admin_client(client, db_path):
    _insert_user(db_path, "root", "u-root", role="admin")
    r = client.post(
        "/api/auth/login", json={"username": "root", "password": PASSWORD}
    )
    assert r.status_code == 200
    return client


@pytest.fixture
def user_client(client, db_path):
    _insert_user(db_path, "carol", "u-carol", role="user")
    r = client.post(
        "/api/auth/login", json={"username": "carol", "password": PASSWORD}
    )
    assert r.status_code == 200
    return client


def test_bootstrap_admin_writes_0600_credentials(tmp_path):
    from app import db
    from app.auth import verify_password
    from app.users import bootstrap_admin

    cred = bootstrap_admin(tmp_path)
    assert cred.path.exists()
    assert oct(cred.path.stat().st_mode & 0o777) == "0o600"
    assert cred.username == "admin"

    fields = _parse_credential_file(cred.path)
    assert fields["username"] == "admin"
    assert len(fields["password"]) >= 8
    assert "generated_at" in fields

    row = db.query(
        tmp_path / "app.db",
        "SELECT password_hash, must_change_password FROM users "
        "WHERE username = 'admin'",
    )[0]
    assert verify_password(fields["password"], row[0])
    assert row[1] == 1


def test_bootstrap_admin_is_idempotent(tmp_path):
    from app.users import bootstrap_admin

    first = bootstrap_admin(tmp_path)
    second = bootstrap_admin(tmp_path)
    assert first.exists is False
    assert second.exists is True
    assert second.path == first.path


def test_bootstrap_admin_recovers_disabled_admin(tmp_path):
    from app import db
    from app.auth import verify_password
    from app.users import bootstrap_admin

    bootstrap_admin(tmp_path)
    db_path = tmp_path / "app.db"
    db.execute(db_path, "UPDATE users SET status = 'disabled' WHERE role = 'admin'")

    recovered = bootstrap_admin(tmp_path)
    assert recovered.exists is False

    row = db.query(
        db_path,
        "SELECT password_hash, status, must_change_password FROM users "
        "WHERE username = 'admin'",
    )[0]
    assert row[1] == "active"
    assert row[2] == 1
    fields = _parse_credential_file(recovered.path)
    assert verify_password(fields["password"], row[0])
    assert oct(recovered.path.stat().st_mode & 0o777) == "0o600"


def test_admin_can_create_and_disable_user(admin_client):
    r = admin_client.post(
        "/api/admin/users",
        json={
            "username": "bob",
            "password": "bob-test-password",
            "daily_image_limit": 10,
        },
        headers=_csrf(admin_client),
    )
    assert r.status_code == 200
    uid = r.json()["id"]
    r = admin_client.patch(
        f"/api/admin/users/{uid}",
        json={"status": "disabled"},
        headers=_csrf(admin_client),
    )
    assert r.status_code == 200
    assert r.json()["status"] == "disabled"


def test_admin_write_requires_csrf(admin_client):
    r = admin_client.post(
        "/api/admin/users",
        json={"username": "nocsrf", "password": "bob-test-password"},
    )
    assert r.status_code == 403
    assert r.json()["detail"] == "csrf_failed"


def test_normal_user_cannot_access_admin_api(user_client):
    assert user_client.get("/api/admin/users").status_code == 403


def test_admin_cannot_delete_self(admin_client, db_path):
    from app import db

    uid = db.query(db_path, "SELECT id FROM users WHERE username = 'root'")[0][0]
    r = admin_client.delete(
        f"/api/admin/users/{uid}", headers=_csrf(admin_client)
    )
    assert r.status_code == 400
    assert db.query(db_path, "SELECT 1 FROM users WHERE id = ?", (uid,))


def test_admin_cannot_disable_or_demote_self(admin_client, db_path):
    from app import db

    uid = db.query(db_path, "SELECT id FROM users WHERE username = 'root'")[0][0]
    r = admin_client.patch(
        f"/api/admin/users/{uid}",
        json={"status": "disabled"},
        headers=_csrf(admin_client),
    )
    assert r.status_code == 400
    r = admin_client.patch(
        f"/api/admin/users/{uid}",
        json={"role": "user"},
        headers=_csrf(admin_client),
    )
    assert r.status_code == 400


def test_last_active_admin_cannot_be_disabled_or_demoted(db_path):
    from app import db
    from app.users import create_user, update_user

    db.init_db(db_path)
    admin = create_user(db_path, "solo", "bob-test-password", "admin", 5)
    with pytest.raises(ValueError):
        update_user(db_path, admin["id"], status="disabled")
    with pytest.raises(ValueError):
        update_user(db_path, admin["id"], role="user")
    with pytest.raises(KeyError):
        update_user(db_path, "missing-user", status="disabled")


def test_create_user_validates_username_and_password(db_path):
    from app import db
    from app.users import create_user

    db.init_db(db_path)
    with pytest.raises(ValueError):
        create_user(db_path, "ab", "longenoughpw", "user", 5)
    with pytest.raises(ValueError):
        create_user(db_path, "bad name", "longenoughpw", "user", 5)
    with pytest.raises(ValueError):
        create_user(db_path, "goodname", "short", "user", 5)

    created = create_user(db_path, "goodname", "longenoughpw", "user", 5)
    assert created["username"] == "goodname"
    with pytest.raises(ValueError):
        create_user(db_path, "goodname", "longenoughpw", "user", 5)


def test_reset_password_forces_change(db_path):
    from app import db
    from app.auth import verify_password
    from app.users import create_user, update_user

    db.init_db(db_path)
    user = create_user(db_path, "dave", "password-one", "user", 5)
    updated = update_user(db_path, user["id"], password="password-two")
    assert updated["must_change_password"] is True

    row = db.query(
        db_path,
        "SELECT password_hash, must_change_password FROM users WHERE id = ?",
        (user["id"],),
    )[0]
    assert verify_password("password-two", row[0])
    assert row[1] == 1


def test_delete_user_soft_deletes_and_purges_personal_data(
    admin_client, db_path, data_dir
):
    from app import db

    csrf = _csrf(admin_client)
    r = admin_client.post(
        "/api/admin/users",
        json={"username": "doomed", "password": "bob-test-password"},
        headers=csrf,
    )
    assert r.status_code == 200
    uid = r.json()["id"]

    creations_dir = data_dir / "creations"
    creations_dir.mkdir(parents=True, exist_ok=True)
    creation_file = creations_dir / "c1.png"
    creation_file.write_bytes(b"creation")
    creation_thumb = creations_dir / "c1.webp"
    creation_thumb.write_bytes(b"thumb")

    generation_dir = data_dir / "images" / uid / "g1"
    generation_dir.mkdir(parents=True, exist_ok=True)
    generation_file = generation_dir / "0.png"
    generation_file.write_bytes(b"generation")

    thumbs_dir = data_dir / "thumbs"
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    generation_thumb = thumbs_dir / "g1_0.webp"
    generation_thumb.write_bytes(b"gen-thumb")

    uploads_dir = data_dir / "uploads" / uid / "g1"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    reference_file = uploads_dir / "ref.png"
    reference_file.write_bytes(b"reference")

    gallery_file = data_dir / "gallery" / "post1.png"
    gallery_file.parent.mkdir(parents=True, exist_ok=True)
    gallery_file.write_bytes(b"gallery")

    now = int(time.time())
    db.execute(
        db_path,
        "INSERT INTO creations (id, user_id, file_path, thumb_path, prompt, "
        "saved_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            "c1",
            uid,
            "creations/c1.png",
            "creations/c1.webp",
            "p",
            now,
            now + 3600,
        ),
    )
    db.execute(
        db_path,
        "INSERT INTO generations (id, user_id, prompt, model, n, status, "
        "result_files, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "g1",
            uid,
            "p",
            "m",
            1,
            "done",
            json.dumps([f"images/{uid}/g1/0.png"]),
            now,
        ),
    )
    db.execute(
        db_path,
        "INSERT INTO gallery_posts (id, user_id, file_path, thumb_path, prompt, "
        "status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("post1", uid, str(gallery_file), None, "p", "visible", now, now),
    )
    db.execute(
        db_path,
        "INSERT INTO usage (user_id, day, images) VALUES (?, ?, ?)",
        (uid, time.strftime("%Y-%m-%d"), 3),
    )

    before = admin_client.get("/api/admin/stats").json()["users"]
    r = admin_client.delete(f"/api/admin/users/{uid}", headers=csrf)
    assert r.status_code == 200
    after = admin_client.get("/api/admin/stats").json()["users"]
    assert after == before - 1

    assert not creation_file.exists()
    assert not creation_thumb.exists()
    assert not generation_file.exists()
    assert not generation_thumb.exists()
    # Per-user upload/generation directories are purged as a whole.
    assert not (data_dir / "uploads" / uid).exists()
    assert not (data_dir / "images" / uid).exists()
    assert gallery_file.exists()

    assert db.query(
        db_path, "SELECT status FROM users WHERE id = ?", (uid,)
    )[0][0] == "deleted"
    assert not db.query(db_path, "SELECT 1 FROM creations WHERE user_id = ?", (uid,))
    assert not db.query(db_path, "SELECT 1 FROM generations WHERE user_id = ?", (uid,))
    assert not db.query(db_path, "SELECT 1 FROM usage WHERE user_id = ?", (uid,))
    assert db.query(db_path, "SELECT 1 FROM gallery_posts WHERE user_id = ?", (uid,))

    listed = admin_client.get("/api/admin/users").json()["users"]
    assert "doomed" not in {user["username"] for user in listed}


def test_admin_stats_returns_summary(admin_client):
    r = admin_client.get("/api/admin/stats")
    assert r.status_code == 200
    body = r.json()
    assert body["users"] >= 1
    assert body["queued"] == 0
    assert body["running"] == 0
    assert "storage_bytes" in body
    assert "today_images" in body


def test_admin_stats_counts_all_storage_roots(admin_client, data_dir):
    expected = 0
    for root, name, size in (
        ("creations", "a.png", 10),
        ("gallery", "g.png", 20),
        ("thumbs", "t.webp", 30),
        ("images", "u/g/0.png", 40),
        ("uploads", "u/g/ref.png", 50),
    ):
        path = data_dir / root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        expected += size

    body = admin_client.get("/api/admin/stats").json()
    assert body["storage_bytes"] == expected


def test_list_users_includes_today_usage(admin_client, db_path):
    from app import db

    _insert_user(db_path, "useduser", "u-used")
    db.execute(
        db_path,
        "INSERT INTO usage (user_id, day, images) VALUES (?, ?, ?)",
        ("u-used", db.usage_day(), 12),
    )

    r = admin_client.get("/api/admin/users")
    assert r.status_code == 200
    by_name = {user["username"]: user for user in r.json()["users"]}
    assert by_name["useduser"]["used_today"] == 12
    assert by_name["root"]["used_today"] == 0


def test_stats_includes_failed_count(admin_client, db_path):
    from app import db

    now = int(time.time())
    db.execute(
        db_path,
        "INSERT INTO generations (id, user_id, prompt, model, n, status, "
        "result_files, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("g-fail", "u-root", "p", "m", 1, "failed", None, now),
    )

    r = admin_client.get("/api/admin/stats")
    assert r.status_code == 200
    assert r.json()["failed"] == 1


def test_gallery_placeholders(admin_client):
    r = admin_client.get("/api/admin/gallery")
    assert r.status_code == 200
    assert r.json()["items"] == []
    assert (
        admin_client.patch(
            "/api/admin/gallery/whatever", json={}, headers=_csrf(admin_client)
        ).status_code
        == 404
    )
