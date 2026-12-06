"""我的创作: save a generation result for a retention window, list and clean up."""

import asyncio
import json
import logging
import math
import secrets
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app import auth, config, db, storage

logger = logging.getLogger(__name__)

api_router = APIRouter(prefix="/api/creations", tags=["creations"])
media_router = APIRouter(prefix="/media/creations", tags=["creations"])

_CREATION_COLUMNS = (
    "id, user_id, generation_id, file_path, thumb_path, prompt, model, params, "
    "saved_at, expires_at"
)


class CreationNotFound(Exception):
    """A creation (or its source generation) is not visible to this user."""


class GenerationNotReady(Exception):
    """The generation exists but has no succeeded image to save."""


def _days_left(expires_at, now) -> int:
    return max(0, math.ceil((int(expires_at) - float(now)) / 86400))


def _encode_cursor(saved_at, rowid) -> str:
    return f"{int(saved_at)}:{int(rowid)}"


def _decode_cursor(cursor) -> tuple[int, int]:
    try:
        saved_at_text, rowid_text = str(cursor).split(":", 1)
        return int(saved_at_text), int(rowid_text)
    except (TypeError, ValueError):
        raise ValueError("invalid cursor") from None


def _audit(db_path, actor_id, action, target, detail) -> None:
    db.execute(
        db_path,
        "INSERT INTO audit_log (id, actor_id, action, target, detail, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (secrets.token_hex(16), actor_id, action, target, detail, int(time.time())),
    )


def _row_to_dict(row, now=None) -> dict:
    now = time.time() if now is None else now
    (
        creation_id,
        user_id,
        generation_id,
        file_path,
        thumb_path,
        prompt,
        model,
        params_text,
        saved_at,
        expires_at,
    ) = row
    try:
        params = json.loads(params_text) if params_text else {}
    except (TypeError, ValueError):
        params = {}
    return {
        "id": creation_id,
        "user_id": user_id,
        "generation_id": generation_id,
        "prompt": prompt,
        "model": model,
        "params": params,
        "saved_at": saved_at,
        "expires_at": expires_at,
        "days_left": _days_left(expires_at, now),
        "url": f"/media/creations/{creation_id}",
        "thumb_url": f"/media/creations/{creation_id}/thumb",
    }


def get_creation(db_path, creation_id):
    rows = db.query(
        db_path,
        f"SELECT {_CREATION_COLUMNS} FROM creations WHERE id = ?",
        (creation_id,),
    )
    return rows[0] if rows else None


def _resolve_stored(data_dir, value):
    """Resolve a stored path (relative or absolute) without leaving ``data_dir``."""
    if not value:
        return None
    data_dir = Path(data_dir).resolve()
    raw = Path(str(value))
    if raw.is_absolute():
        target = raw.resolve()
        if target != data_dir and data_dir not in target.parents:
            return None
        return target
    try:
        return storage.safe_join(data_dir, str(value))
    except ValueError:
        return None


def _remove_paths(data_dir, values) -> None:
    for value in values:
        path = _resolve_stored(data_dir, value)
        if path is None:
            continue
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            logger.warning("could not remove %s", path)


def _parse_result_files(result_text) -> list:
    try:
        files = json.loads(result_text or "[]")
    except (TypeError, ValueError):
        return []
    return files if isinstance(files, list) else []


def _source_path(data_dir, user_id, generation_id, index, files) -> Path:
    if index < 0 or index >= len(files):
        raise CreationNotFound("generation image not found")
    item = files[index]
    if isinstance(item, str):
        return storage.safe_join(data_dir, item)
    if isinstance(item, dict):
        url = item.get("url")
        expected = f"/media/generations/{generation_id}/"
        if isinstance(url, str) and url.startswith(expected):
            suffix = url[len(expected):]
            if suffix == str(index):
                return storage.safe_join(
                    data_dir, "images", str(user_id), str(generation_id), f"{index}.png"
                )
        for key in ("file_path", "path", "file"):
            value = item.get(key)
            if isinstance(value, str):
                return storage.safe_join(data_dir, value)
    raise CreationNotFound("generation image not found")


def save_creation(
    db_path, data_dir, user_id, generation_id, retention_days, index=0
) -> dict:
    """Copy one succeeded generation image into the creations store."""
    data_dir = Path(data_dir)
    rows = db.query(
        db_path,
        "SELECT user_id, prompt, model, size, resolution, quality, status, "
        "result_files FROM generations WHERE id = ?",
        (generation_id,),
    )
    if not rows or rows[0][0] != user_id:
        raise CreationNotFound("generation not found")
    (
        _owner,
        prompt,
        model,
        size,
        resolution,
        quality,
        status,
        result_text,
    ) = rows[0]
    if status != "succeeded":
        raise GenerationNotReady("generation is not ready")

    files = _parse_result_files(result_text)
    if not files:
        raise GenerationNotReady("generation has no images")
    try:
        index = int(index)
    except (TypeError, ValueError):
        raise CreationNotFound("generation image not found") from None
    source = _source_path(data_dir, user_id, generation_id, index, files)
    if not source.is_file():
        raise GenerationNotReady("generation image is missing")

    creation_id = secrets.token_hex(16)
    saved = storage.copy_to_creations(data_dir, creation_id, source)
    file_path = saved.file_path.relative_to(data_dir.resolve()).as_posix()
    thumb_path = saved.thumb_path.relative_to(data_dir.resolve()).as_posix()
    params = {
        key: value
        for key, value in (
            ("size", size),
            ("resolution", resolution),
            ("quality", quality),
        )
        if value is not None
    }
    now = int(time.time())
    expires_at = now + max(1, int(retention_days)) * 86400
    try:
        db.execute(
            db_path,
            "INSERT INTO creations (id, user_id, generation_id, file_path, "
            "thumb_path, prompt, model, params, saved_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                creation_id,
                user_id,
                generation_id,
                file_path,
                thumb_path,
                prompt,
                model,
                json.dumps(params),
                now,
                expires_at,
            ),
        )
    except BaseException:
        _remove_paths(data_dir, [file_path, thumb_path])
        raise
    try:
        _audit(
            db_path,
            user_id,
            "creation_save",
            creation_id,
            f"generation_id={generation_id} index={index}",
        )
    except Exception:  # noqa: BLE001 - audit must not fail an already-saved creation
        logger.exception("could not record creation save %s", creation_id)
    return _row_to_dict(get_creation(db_path, creation_id))


def list_creations(db_path, user_id, limit=50, before=None, cursor=None, now=None):
    """Return ``(items, next_cursor)`` using keyset pagination on safe boundary.

    ``next_cursor`` is an opaque ``saved_at:rowid`` token so creations saved in
    the same second are never skipped when the client pages.
    """
    limit = max(1, min(int(limit), 100))
    sql = f"SELECT rowid, {_CREATION_COLUMNS} FROM creations WHERE user_id = ?"
    params = [user_id]
    if cursor:
        saved_at, rowid = _decode_cursor(cursor)
        sql += " AND (saved_at < ? OR (saved_at = ? AND rowid < ?))"
        params.extend([saved_at, saved_at, rowid])
    elif before is not None:
        sql += " AND saved_at < ?"
        params.append(int(before))
    sql += " ORDER BY saved_at DESC, rowid DESC LIMIT ?"
    params.append(limit)
    now = time.time() if now is None else now
    rows = db.query(db_path, sql, params)
    items = []
    next_cursor = None
    for row in rows:
        rowid = row[0]
        item = _row_to_dict(row[1:], now)
        items.append(item)
        next_cursor = _encode_cursor(item["saved_at"], rowid)
    if len(rows) < limit:
        next_cursor = None
    return items, next_cursor


def delete_creation(db_path, data_dir, user_id, creation_id) -> None:
    rows = db.query(
        db_path,
        "SELECT file_path, thumb_path FROM creations WHERE id = ? AND user_id = ?",
        (creation_id, user_id),
    )
    if not rows:
        raise CreationNotFound("creation not found")
    file_path, thumb_path = rows[0]
    db.execute(
        db_path,
        "DELETE FROM creations WHERE id = ? AND user_id = ?",
        (creation_id, user_id),
    )
    _remove_paths(data_dir, [file_path, thumb_path])
    try:
        _audit(db_path, user_id, "creation_delete", creation_id, "")
    except Exception:  # noqa: BLE001 - audit must not fail an already-deleted creation
        logger.exception("could not record creation delete %s", creation_id)


def cleanup_expired(db_path, data_dir, now=None) -> int:
    """Delete creations past ``expires_at`` plus their files; return rows removed."""
    now = time.time() if now is None else now
    rows = db.query(
        db_path,
        "SELECT id, file_path, thumb_path FROM creations WHERE expires_at < ?",
        (now,),
    )
    removed = 0
    for creation_id, file_path, thumb_path in rows:
        deleted = db.execute(
            db_path,
            "DELETE FROM creations WHERE id = ? AND expires_at < ?",
            (creation_id, now),
        )
        if deleted:
            removed += deleted
            _remove_paths(data_dir, [file_path, thumb_path])
    return removed


def _run_cleanup(db_path, data_dir) -> None:
    cleanup_expired(db_path, data_dir)
    storage.cleanup_files(db_path, data_dir)


async def cleanup_loop(db_path, data_dir, interval=3600) -> None:
    """Hourly: drop expired creations, then sweep orphaned files off the event loop."""
    while True:
        try:
            await asyncio.to_thread(_run_cleanup, db_path, data_dir)
        except Exception:  # noqa: BLE001 - a cleanup failure must not kill the loop
            logger.exception("periodic cleanup failed")
        await asyncio.sleep(interval)


# ---------------------------------------------------------------------------
# API routes
# ---------------------------------------------------------------------------

class SaveCreationBody(BaseModel):
    generation_id: str = Field(min_length=1, max_length=64)
    index: int = Field(default=0, ge=0, le=99)


def _data_dir(request: Request) -> Path:
    return Path(request.app.state.db_path).parent


def _retention_days(request: Request) -> int:
    settings = getattr(request.app.state, "config", None) or config.DEFAULTS
    return int(settings.get("retention_days", config.DEFAULTS["retention_days"]))


@api_router.post("")
def save_creation_route(
    body: SaveCreationBody,
    request: Request,
    user: dict = Depends(auth.get_current_user),
):
    if not auth.csrf_ok(request):
        raise HTTPException(status_code=403, detail="csrf_failed")
    try:
        return save_creation(
            request.app.state.db_path,
            _data_dir(request),
            user["id"],
            body.generation_id,
            _retention_days(request),
            index=body.index,
        )
    except CreationNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except GenerationNotReady as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@api_router.get("")
def list_creations_route(
    request: Request,
    limit: int = 50,
    before: int | None = None,
    cursor: str | None = None,
    user: dict = Depends(auth.get_current_user),
):
    try:
        items, next_cursor = list_creations(
            request.app.state.db_path,
            user["id"],
            limit=limit,
            before=before,
            cursor=cursor,
        )
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid cursor")
    return {"items": items, "next_cursor": next_cursor}


@api_router.delete("/{creation_id}")
def delete_creation_route(
    creation_id: str,
    request: Request,
    user: dict = Depends(auth.get_current_user),
):
    if not auth.csrf_ok(request):
        raise HTTPException(status_code=403, detail="csrf_failed")
    try:
        delete_creation(
            request.app.state.db_path,
            _data_dir(request),
            user["id"],
            creation_id,
        )
    except CreationNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"ok": True}


@media_router.get("/{creation_id}")
def creation_media(
    creation_id: str,
    request: Request,
    user: dict = Depends(auth.get_current_user),
):
    return _media(request, creation_id, user, thumb=False)


@media_router.get("/{creation_id}/thumb")
def creation_thumb(
    creation_id: str,
    request: Request,
    user: dict = Depends(auth.get_current_user),
):
    return _media(request, creation_id, user, thumb=True)


def _media(request, creation_id, user, thumb):
    rows = db.query(
        request.app.state.db_path,
        "SELECT user_id, file_path, thumb_path, expires_at FROM creations "
        "WHERE id = ?",
        (creation_id,),
    )
    if not rows:
        raise HTTPException(status_code=404, detail="creation not found")
    owner_id, file_path, thumb_path, expires_at = rows[0]
    if int(expires_at) < int(time.time()):
        raise HTTPException(status_code=404, detail="creation expired")
    if owner_id != user["id"] and user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="forbidden")
    stored = thumb_path if thumb else file_path
    path = _resolve_stored(_data_dir(request), stored)
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="image not found")
    return FileResponse(path, media_type="image/webp" if thumb else "image/png")
