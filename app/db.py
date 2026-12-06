import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL,
    status TEXT NOT NULL,
    must_change_password INTEGER NOT NULL DEFAULT 1,
    daily_image_limit INTEGER NOT NULL DEFAULT 50,
    created_at INTEGER NOT NULL,
    last_login_at INTEGER
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    ip TEXT,
    user_agent TEXT
);

CREATE TABLE IF NOT EXISTS generations (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    prompt TEXT NOT NULL,
    model TEXT NOT NULL,
    size TEXT,
    resolution TEXT,
    quality TEXT,
    n INTEGER NOT NULL,
    reference_files TEXT,
    status TEXT NOT NULL,
    error TEXT,
    result_files TEXT,
    magpie_job_id TEXT,
    created_at INTEGER NOT NULL,
    started_at INTEGER,
    finished_at INTEGER
);

CREATE TABLE IF NOT EXISTS creations (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    generation_id TEXT,
    file_path TEXT NOT NULL,
    thumb_path TEXT,
    prompt TEXT NOT NULL,
    model TEXT,
    params TEXT,
    saved_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS gallery_posts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    creation_id TEXT,
    file_path TEXT NOT NULL,
    thumb_path TEXT,
    prompt TEXT NOT NULL,
    model TEXT,
    params TEXT,
    status TEXT NOT NULL,
    share_token TEXT UNIQUE,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS usage (
    user_id TEXT NOT NULL,
    day TEXT NOT NULL,
    images INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id TEXT PRIMARY KEY,
    actor_id TEXT,
    action TEXT,
    target TEXT,
    detail TEXT,
    created_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires_at ON sessions(expires_at);
CREATE INDEX IF NOT EXISTS idx_generations_user_created ON generations(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_generations_status ON generations(status);
CREATE INDEX IF NOT EXISTS idx_creations_user_id ON creations(user_id);
CREATE INDEX IF NOT EXISTS idx_creations_expires_at ON creations(expires_at);
CREATE INDEX IF NOT EXISTS idx_gallery_posts_status_created ON gallery_posts(status, created_at);
CREATE INDEX IF NOT EXISTS idx_usage_day ON usage(day);
CREATE INDEX IF NOT EXISTS idx_audit_log_created_at ON audit_log(created_at);
"""


def connect(path):
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init_db(path):
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def query(path, sql, params=()):
    conn = connect(path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def execute(path, sql, params=()):
    conn = connect(path)
    try:
        cursor = conn.execute(sql, params)
        conn.commit()
        return cursor.rowcount
    finally:
        conn.close()


@contextmanager
def transaction(path):
    """Run multiple statements atomically: commit on exit, roll back on error.

    ``BEGIN IMMEDIATE`` takes the write lock up front so quota check-then-update
    sequences cannot interleave between connections.
    """
    conn = connect(path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def usage_day(now=None):
    """Return the UTC day (``YYYY-MM-DD``) used for quota accounting."""
    timestamp = time.time() if now is None else now
    return time.strftime("%Y-%m-%d", time.gmtime(int(timestamp)))
