import time

import pytest

PASSWORD = "correct horse battery"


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
    from app.users import bootstrap_admin

    cred = bootstrap_admin(tmp_path)
    assert cred.path.exists()
    assert oct(cred.path.stat().st_mode & 0o777) == "0o600"
    assert cred.username == "admin"


def test_bootstrap_admin_is_idempotent(tmp_path):
    from app.users import bootstrap_admin

    first = bootstrap_admin(tmp_path)
    second = bootstrap_admin(tmp_path)
    assert first.exists is False
    assert second.exists is True
    assert second.path == first.path


def test_admin_can_create_and_disable_user(admin_client):
    r = admin_client.post(
        "/api/admin/users",
        json={
            "username": "bob",
            "password": "bob-test-password",
            "daily_image_limit": 10,
        },
    )
    assert r.status_code == 200
    uid = r.json()["id"]
    r = admin_client.patch(f"/api/admin/users/{uid}", json={"status": "disabled"})
    assert r.status_code == 200
    assert r.json()["status"] == "disabled"


def test_normal_user_cannot_access_admin_api(user_client):
    assert user_client.get("/api/admin/users").status_code == 403


def test_admin_cannot_delete_self(admin_client, db_path):
    from app import db

    uid = db.query(db_path, "SELECT id FROM users WHERE username = 'root'")[0][0]
    assert admin_client.delete(f"/api/admin/users/{uid}").status_code == 400
    assert db.query(db_path, "SELECT 1 FROM users WHERE id = ?", (uid,))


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


def test_admin_stats_returns_summary(admin_client):
    r = admin_client.get("/api/admin/stats")
    assert r.status_code == 200
    body = r.json()
    assert body["users"] >= 1
    assert body["queued"] == 0
    assert body["running"] == 0
    assert "storage_bytes" in body
    assert "today_images" in body


def test_gallery_placeholders(admin_client):
    r = admin_client.get("/api/admin/gallery")
    assert r.status_code == 200
    assert r.json()["items"] == []
    assert admin_client.patch("/api/admin/gallery/whatever", json={}).status_code == 404
