"""Authentication: password hashing, sessions, CSRF and login rate limiting."""

import hashlib
import hmac
import secrets
import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app import db

SESSION_COOKIE = "ly_session"
CSRF_COOKIE = "ly_csrf"
SESSION_DAYS = 7
SESSION_TTL_SECONDS = SESSION_DAYS * 24 * 3600
SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
PASSWORD_CHANGE_EXEMPT_PATHS = frozenset(
    {"/api/auth/me", "/api/auth/logout", "/api/auth/change-password"}
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRateLimiter:
    """In-memory sliding-window limiter: 5 failed logins per 15 minutes per key.

    The key map is swept periodically and hard-capped so unauthenticated traffic
    with random usernames cannot grow it without bound.
    """

    WINDOW_SECONDS: int = 15 * 60
    MAX_FAILURES: int = 5
    MAX_KEYS: int = 10000
    SWEEP_EVERY_CALLS: int = 256

    def __init__(self) -> None:
        self._failures: dict[str, list[float]] = {}
        self._calls = 0

    def _sweep(self, now: float) -> None:
        cutoff = now - self.WINDOW_SECONDS
        stale = [
            key
            for key, attempts in self._failures.items()
            if not attempts or max(attempts) < cutoff
        ]
        for key in stale:
            self._failures.pop(key, None)

    def _enforce_cap(self) -> None:
        while len(self._failures) > self.MAX_KEYS:
            oldest = min(self._failures, key=lambda key: self._failures[key][-1])
            self._failures.pop(oldest, None)

    def _maintain(self, now: float) -> None:
        self._calls += 1
        if self._calls % self.SWEEP_EVERY_CALLS == 0 or len(self._failures) > self.MAX_KEYS:
            self._sweep(now)
        self._enforce_cap()

    def _prune(self, key: str, now: float) -> list[float]:
        cutoff = now - self.WINDOW_SECONDS
        attempts = [ts for ts in self._failures.get(key, []) if ts >= cutoff]
        if attempts:
            self._failures[key] = attempts
        else:
            self._failures.pop(key, None)
        return attempts

    def is_blocked(self, key: str, now: Optional[float] = None) -> bool:
        now = time.time() if now is None else now
        self._maintain(now)
        return len(self._prune(key, now)) >= self.MAX_FAILURES

    def record_failure(self, key: str, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        self._maintain(now)
        attempts = self._prune(key, now)
        attempts.append(now)
        self._failures[key] = attempts
        self._enforce_cap()

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)


def _audit(
    db_path, actor_id: Optional[str], action: str, target: str, detail: str
) -> None:
    db.execute(
        db_path,
        "INSERT INTO audit_log (id, actor_id, action, target, detail, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (secrets.token_hex(16), actor_id, action, target, detail, int(time.time())),
    )


def _request_detail(request: Request) -> str:
    ip = _client_ip(request)
    ua = (request.headers.get("user-agent") or "")[:200]
    return f"ip={ip} ua={ua}"


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    return (
        f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}"
        f"${salt.hex()}${derived.hex()}"
    )


# Upper bounds keep a tampered stored hash from making scrypt allocate GBs.
_MAX_SCRYPT_N = 65536
_MAX_SCRYPT_R = 32
_MAX_SCRYPT_P = 4
_MAX_HASH_BYTES = 64


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n_text, r_text, p_text, salt_hex, hash_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        n = int(n_text)
        r = int(r_text)
        p = int(p_text)
        if (
            n < 1024
            or n > _MAX_SCRYPT_N
            or n & (n - 1)
            or r < 1
            or r > _MAX_SCRYPT_R
            or p < 1
            or p > _MAX_SCRYPT_P
        ):
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
        if not 8 <= len(salt) <= 64 or not 1 <= len(expected) <= _MAX_HASH_BYTES:
            return False
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
        )
    except (ValueError, TypeError, OverflowError):
        return False
    return hmac.compare_digest(derived, expected)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(
    db_path, user_id: str, ip: Optional[str] = None, ua: Optional[str] = None
) -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    now = int(time.time())
    db.execute(
        db_path,
        "INSERT INTO sessions (token_hash, user_id, created_at, expires_at, ip, user_agent) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (_token_hash(token), user_id, now, now + SESSION_TTL_SECONDS, ip, ua),
    )
    return token, csrf_token


def _user_fields(row) -> dict:
    return {
        "id": row[0],
        "username": row[1],
        "role": row[2],
        "status": row[3],
        "must_change_password": bool(row[4]),
        "daily_image_limit": row[5],
    }


def get_current_user(request: Request) -> dict:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(status_code=401, detail="not authenticated")
    rows = db.query(
        request.app.state.db_path,
        "SELECT u.id, u.username, u.role, u.status, u.must_change_password, "
        "u.daily_image_limit, s.expires_at "
        "FROM sessions s JOIN users u ON u.id = s.user_id "
        "WHERE s.token_hash = ?",
        (_token_hash(token),),
    )
    if not rows:
        raise HTTPException(status_code=401, detail="not authenticated")
    row = rows[0]
    if int(row[6]) <= int(time.time()) or row[3] != "active":
        raise HTTPException(status_code=401, detail="not authenticated")
    return _user_fields(row)


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="admin required")
    return user


def ensure_password_changed(user: dict, path: Optional[str] = None) -> dict:
    """Block a user flagged for a password change from every non-exempt endpoint.

    Task 9 wires this into the global middleware/dependency; callers pass the
    current request path so the auth endpoints needed to complete the change stay
    reachable.
    """
    if user.get("must_change_password") and path not in PASSWORD_CHANGE_EXEMPT_PATHS:
        raise HTTPException(status_code=403, detail="password_change_required")
    return user


def csrf_ok(request: Request) -> bool:
    header = request.headers.get("X-CSRF-Token")
    cookie = request.cookies.get(CSRF_COOKIE)
    if not header or not cookie:
        return False
    return secrets.compare_digest(header, cookie)


def _client_ip(request: Request) -> str:
    if request.client is None:
        return "unknown"
    return request.client.host or "unknown"


def _set_auth_cookies(
    request: Request, response: Response, session_token: str, csrf_token: str
) -> None:
    secure = request.url.scheme == "https"
    response.set_cookie(
        SESSION_COOKIE,
        session_token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token,
        max_age=SESSION_TTL_SECONDS,
        httponly=False,
        samesite="lax",
        secure=secure,
        path="/",
    )


def _clear_auth_cookies(request: Request, response: Response) -> None:
    secure = request.url.scheme == "https"
    response.delete_cookie(
        SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=secure
    )
    response.delete_cookie(
        CSRF_COOKIE, path="/", httponly=False, samesite="lax", secure=secure
    )


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class ChangePasswordBody(BaseModel):
    old_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


@router.post("/login")
def login(body: LoginBody, request: Request, response: Response):
    db_path = request.app.state.db_path
    rate_limiter: LoginRateLimiter = request.app.state.rate_limiter
    key = f"{_client_ip(request)}|{body.username}"
    if rate_limiter.is_blocked(key):
        _audit(
            db_path,
            None,
            "login_blocked",
            body.username,
            _request_detail(request),
        )
        raise HTTPException(status_code=429, detail="too many login attempts")

    rows = db.query(
        db_path,
        "SELECT id, password_hash, status, role FROM users WHERE username = ?",
        (body.username,),
    )
    if not rows or rows[0][2] != "active" or not verify_password(body.password, rows[0][1]):
        actor_id = rows[0][0] if rows else None
        rate_limiter.record_failure(key)
        _audit(
            db_path,
            actor_id,
            "login_failed",
            body.username,
            _request_detail(request),
        )
        raise HTTPException(status_code=401, detail="invalid credentials")

    user_id, _password_hash, _status, role = rows[0]
    rate_limiter.reset(key)
    session_token, csrf_token = create_session(
        db_path,
        user_id,
        _client_ip(request),
        request.headers.get("user-agent"),
    )
    db.execute(
        db_path,
        "UPDATE users SET last_login_at = ? WHERE id = ?",
        (int(time.time()), user_id),
    )
    _audit(
        db_path,
        user_id,
        "login_success",
        body.username,
        _request_detail(request),
    )
    _set_auth_cookies(request, response, session_token, csrf_token)
    return {"id": user_id, "username": body.username, "role": role}


@router.post("/logout")
def logout(request: Request, response: Response):
    if not csrf_ok(request):
        raise HTTPException(status_code=403, detail="csrf token missing or invalid")
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        db.execute(
            request.app.state.db_path,
            "DELETE FROM sessions WHERE token_hash = ?",
            (_token_hash(token),),
        )
    _clear_auth_cookies(request, response)
    return {"ok": True}


@router.get("/me")
def me(request: Request):
    return get_current_user(request)


@router.post("/change-password")
def change_password(body: ChangePasswordBody, request: Request):
    db_path = request.app.state.db_path
    user = get_current_user(request)
    if not csrf_ok(request):
        raise HTTPException(status_code=403, detail="csrf token missing or invalid")
    if len(body.new_password) < 8:
        raise HTTPException(status_code=400, detail="password too short")
    if body.new_password == body.old_password:
        raise HTTPException(status_code=400, detail="new password must differ")

    rows = db.query(
        db_path,
        "SELECT password_hash FROM users WHERE id = ?",
        (user["id"],),
    )
    if not rows or not verify_password(body.old_password, rows[0][0]):
        raise HTTPException(status_code=400, detail="old password incorrect")

    db.execute(
        db_path,
        "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
        (hash_password(body.new_password), user["id"]),
    )
    db.execute(
        db_path,
        "DELETE FROM sessions WHERE user_id = ?",
        (user["id"],),
    )
    _audit(
        db_path,
        user["id"],
        "change_password",
        user["username"],
        _request_detail(request),
    )
    return {"ok": True}
