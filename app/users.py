"""User management: bootstrap admin, CRUD and validation."""

import json
import os
import re
import secrets
import shutil
import sqlite3
import string
import time
from dataclasses import dataclass
from pathlib import Path

from app import db, storage
from app.auth import hash_password

USERNAME_RE = re.compile(r"^[A-Za-z0-9_\u4e00-\u9fff]{3,32}$")
ROLES = frozenset({"admin", "user"})
STATUSES = frozenset({"active", "disabled"})
MIN_PASSWORD_LENGTH = 8
ADMIN_USERNAME = "admin"
ADMIN_CREDENTIALS_FILE = "admin-credentials.txt"
DEFAULT_DAILY_LIMIT = 50


@dataclass
class AdminCredential:
    path: Path
    username: str
    exists: bool


def _generate_password(length: int = 16) -> str:
    if length < 3:
        raise ValueError("password length too small")
    alphabet = string.ascii_letters + string.digits
    required = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
    ]
    rest = [secrets.choice(alphabet) for _ in range(length - len(required))]
    chars = required + rest
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def _write_credentials(path: Path, username: str, password: str) -> None:
    content = (
        f"username: {username}\n"
        f"password: {password}\n"
        f"generated_at: {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
    )
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, content.encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(path, 0o600)


def _validate_username(username: str) -> None:
    if not isinstance(username, str) or not USERNAME_RE.fullmatch(username):
        raise ValueError("invalid username")


def _validate_password(password: str) -> None:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError("password too short")


def _validate_daily_limit(value) -> int:
    try:
        limit = int(value)
    except (TypeError, ValueError):
        raise ValueError("invalid daily_image_limit")
    if limit < 0:
        raise ValueError("invalid daily_image_limit")
    return limit


def _user_fields(row) -> dict:
    return {
        "id": row[0],
        "username": row[1],
        "role": row[2],
        "status": row[3],
        "must_change_password": bool(row[4]),
        "daily_image_limit": row[5],
        "created_at": row[6],
        "last_login_at": row[7],
    }


_USER_COLUMNS = (
    "id, username, role, status, must_change_password, "
    "daily_image_limit, created_at, last_login_at"
)


def _active_admin_count(db_path, exclude_id: str | None = None) -> int:
    sql = "SELECT COUNT(*) FROM users WHERE role = 'admin' AND status = 'active'"
    params = ()
    if exclude_id is not None:
        sql += " AND id <> ?"
        params = (exclude_id,)
    return int(db.query(db_path, sql, params)[0][0])


def get_user(db_path, user_id: str) -> dict | None:
    rows = db.query(
        db_path, f"SELECT {_USER_COLUMNS} FROM users WHERE id = ?", (user_id,)
    )
    return _user_fields(rows[0]) if rows else None


def list_users(db_path, today: str | None = None) -> list[dict]:
    day = db.usage_day() if today is None else today
    rows = db.query(
        db_path,
        f"SELECT {_USER_COLUMNS} FROM users "
        "WHERE status <> 'deleted' ORDER BY created_at, username",
    )
    used = {
        user_id: int(images)
        for user_id, images in db.query(
            db_path,
            "SELECT user_id, images FROM usage WHERE day = ?",
            (day,),
        )
    }
    result = []
    for row in rows:
        fields = _user_fields(row)
        fields["used_today"] = used.get(fields["id"], 0)
        result.append(fields)
    return result


def create_user(
    db_path,
    username: str,
    password: str,
    role: str = "user",
    daily_limit: int = DEFAULT_DAILY_LIMIT,
    must_change_password: bool = True,
) -> dict:
    _validate_username(username)
    _validate_password(password)
    if role not in ROLES:
        raise ValueError("invalid role")
    limit = _validate_daily_limit(daily_limit)
    if db.query(db_path, "SELECT 1 FROM users WHERE username = ?", (username,)):
        raise ValueError("username already exists")

    user_id = "u-" + secrets.token_hex(8)
    now = int(time.time())
    try:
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
                "active",
                1 if must_change_password else 0,
                limit,
                now,
                None,
            ),
        )
    except sqlite3.IntegrityError:
        raise ValueError("username already exists")

    created = get_user(db_path, user_id)
    assert created is not None
    return created


def update_user(
    db_path,
    user_id: str,
    *,
    status: str | None = None,
    daily_image_limit: int | None = None,
    role: str | None = None,
    password: str | None = None,
) -> dict:
    current = get_user(db_path, user_id)
    if current is None:
        raise KeyError(user_id)

    target_status = status if status is not None else current["status"]
    target_role = role if role is not None else current["role"]
    if status is not None and status not in STATUSES:
        raise ValueError("invalid status")
    if role is not None and role not in ROLES:
        raise ValueError("invalid role")
    limit = (
        _validate_daily_limit(daily_image_limit)
        if daily_image_limit is not None
        else None
    )
    if password is not None:
        _validate_password(password)

    loses_admin = (
        current["role"] == "admin"
        and current["status"] == "active"
        and not (target_role == "admin" and target_status == "active")
    )
    if loses_admin and _active_admin_count(db_path, exclude_id=user_id) == 0:
        raise ValueError("at least one active admin required")

    assignments: list[str] = []
    params: list = []
    if status is not None:
        assignments.append("status = ?")
        params.append(status)
    if role is not None:
        assignments.append("role = ?")
        params.append(role)
    if limit is not None:
        assignments.append("daily_image_limit = ?")
        params.append(limit)
    if password is not None:
        assignments.append("password_hash = ?")
        params.append(hash_password(password))
        assignments.append("must_change_password = ?")
        params.append(1)

    if assignments:
        params.append(user_id)
        db.execute(
            db_path,
            f"UPDATE users SET {', '.join(assignments)} WHERE id = ?",
            tuple(params),
        )

    revoke_sessions = (
        (status is not None and status != "active")
        or password is not None
    )
    if revoke_sessions:
        db.execute(db_path, "DELETE FROM sessions WHERE user_id = ?", (user_id,))

    updated = get_user(db_path, user_id)
    assert updated is not None
    return updated


def _result_paths(value) -> list[str]:
    if not value:
        return []
    try:
        data = json.loads(value)
    except (TypeError, ValueError):
        return [value] if isinstance(value, str) else []
    if isinstance(data, list):
        return [item for item in data if isinstance(item, str)]
    if isinstance(data, dict):
        files = data.get("files") or data.get("paths") or []
        return [item for item in files if isinstance(item, str)]
    return []


def _collect_user_files(db_path, user_id: str) -> list[str]:
    paths: list[str] = []
    for file_path, thumb_path in db.query(
        db_path,
        "SELECT file_path, thumb_path FROM creations WHERE user_id = ?",
        (user_id,),
    ):
        paths.extend([file_path, thumb_path])
    for generation_id, result_files in db.query(
        db_path,
        "SELECT id, result_files FROM generations WHERE user_id = ?",
        (user_id,),
    ):
        files = _result_paths(result_files)
        paths.extend(files)
        for index in range(len(files)):
            paths.append(f"thumbs/{generation_id}_{index}.webp")
    return paths


def _delete_files(paths: list[str], data_dir) -> None:
    """Delete stored files, resolving relative paths against ``data_dir``."""
    from app.creations import _resolve_stored

    base = Path(data_dir).resolve()
    for raw in paths:
        if not raw:
            continue
        target = _resolve_stored(base, raw)
        if target is None or target == base:
            continue
        try:
            if target.is_file():
                target.unlink()
        except OSError:
            continue


def _delete_user_dirs(data_dir, user_id: str) -> None:
    """Remove per-user upload and generation directories."""
    base = Path(data_dir).resolve()
    for root in ("uploads", "images"):
        try:
            target = storage.safe_join(base, root, str(user_id))
        except ValueError:
            continue
        shutil.rmtree(target, ignore_errors=True)


def delete_user(db_path, user_id: str, data_dir=None) -> None:
    """Soft-delete a user, revoke sessions and purge personal data.

    The user row is kept with ``status='deleted'`` so gallery posts keep a
    resolvable author. Personal creations/generations rows and their files plus
    usage rows are removed; gallery posts and their copied files are retained.
    """
    current = get_user(db_path, user_id)
    if current is None:
        raise KeyError(user_id)
    if (
        current["role"] == "admin"
        and current["status"] == "active"
        and _active_admin_count(db_path, exclude_id=user_id) == 0
    ):
        raise ValueError("at least one active admin required")

    if data_dir is not None:
        _delete_files(_collect_user_files(db_path, user_id), data_dir)
        _delete_user_dirs(data_dir, user_id)

    db.execute(db_path, "DELETE FROM sessions WHERE user_id = ?", (user_id,))
    db.execute(db_path, "DELETE FROM creations WHERE user_id = ?", (user_id,))
    db.execute(db_path, "DELETE FROM generations WHERE user_id = ?", (user_id,))
    db.execute(db_path, "DELETE FROM usage WHERE user_id = ?", (user_id,))
    db.execute(
        db_path, "UPDATE users SET status = 'deleted' WHERE id = ?", (user_id,)
    )


def bootstrap_admin(
    data_dir: Path, db_path: Path | None = None
) -> AdminCredential:
    data_dir = Path(data_dir)
    db_path = Path(db_path) if db_path is not None else data_dir / "app.db"
    db.init_db(db_path)

    credentials_path = data_dir / ADMIN_CREDENTIALS_FILE
    active = db.query(
        db_path,
        "SELECT username FROM users WHERE role = 'admin' AND status = 'active' "
        "ORDER BY created_at, username LIMIT 1",
    )
    if active:
        return AdminCredential(
            path=credentials_path, username=active[0][0], exists=True
        )

    password = _generate_password(16)
    existing_admin = db.query(
        db_path,
        "SELECT id, username FROM users WHERE role = 'admin' "
        "ORDER BY created_at, username LIMIT 1",
    )
    if existing_admin:
        user_id, username = existing_admin[0]
        update_user(
            db_path,
            user_id,
            status="active",
            role="admin",
            password=password,
        )
        _write_credentials(credentials_path, username, password)
        return AdminCredential(
            path=credentials_path, username=username, exists=False
        )

    create_user(
        db_path,
        ADMIN_USERNAME,
        password,
        role="admin",
        daily_limit=DEFAULT_DAILY_LIMIT,
        must_change_password=True,
    )
    _write_credentials(credentials_path, ADMIN_USERNAME, password)
    return AdminCredential(
        path=credentials_path, username=ADMIN_USERNAME, exists=False
    )
