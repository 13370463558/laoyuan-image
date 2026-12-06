"""在线画廊: publish independent copies, list published posts, moderation."""

import json
import logging
import secrets
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app import auth, db, storage

logger = logging.getLogger(__name__)

api_router = APIRouter(prefix="/api/gallery", tags=["gallery"])
media_router = APIRouter(prefix="/media/gallery", tags=["gallery"])

_POST_COLUMNS = (
    "g.id, g.user_id, u.username, g.creation_id, g.file_path, g.thumb_path, "
    "g.prompt, g.model, g.params, g.status, g.created_at, g.updated_at"
)

_STATUSES = ("published", "hidden")


class GalleryNotFound(Exception):
    """A gallery post (or its source) is not visible to this user."""


class GallerySourceNotReady(Exception):
    """The source generation exists but has no succeeded image to publish."""


def _audit(db_path, actor_id, action, target, detail="") -> None:
    db.execute(
        db_path,
        "INSERT INTO audit_log (id, actor_id, action, target, detail, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (secrets.token_hex(16), actor_id, action, target, detail, int(time.time())),
    )


def _resolve(data_dir, value):
    """Resolve a stored (relative) path without leaving ``data_dir``."""
    if not value:
        return None
    try:
        return storage.safe_join(data_dir, str(value))
    except ValueError:
        return None


def _remove_paths(data_dir, values) -> None:
    for value in values:
        path = _resolve(data_dir, value)
        if path is None:
            continue
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            logger.warning("could not remove %s", path)


def _parse_params(text) -> dict:
    try:
        params = json.loads(text) if text else {}
    except (TypeError, ValueError):
        return {}
    return params if isinstance(params, dict) else {}


def _row_to_dict(row) -> dict:
    (
        post_id,
        user_id,
        username,
        creation_id,
        _file_path,
        _thumb_path,
        prompt,
        model,
        params_text,
        status,
        created_at,
        updated_at,
    ) = row
    return {
        "id": post_id,
        "user_id": user_id,
        "username": username,
        "creation_id": creation_id,
        "prompt": prompt,
        "model": model,
        "params": _parse_params(params_text),
        "status": status,
        "created_at": created_at,
        "updated_at": updated_at,
        "url": f"/media/gallery/{post_id}",
        "thumb_url": f"/media/gallery/{post_id}/thumb",
    }


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------

def _creation_source(db_path, data_dir, user_id, creation_id):
    rows = db.query(
        db_path,
        "SELECT user_id, file_path, prompt, model, params, generation_id "
        "FROM creations WHERE id = ?",
        (creation_id,),
    )
    if not rows or rows[0][0] != user_id:
        raise GalleryNotFound("creation not found")
    _owner, file_path, prompt, model, params_text, generation_id = rows[0]
    source = _resolve(data_dir, file_path)
    if source is None or not source.is_file():
        raise GalleryNotFound("creation image not found")
    params = _parse_params(params_text)
    if generation_id:
        gens = db.query(
            db_path, "SELECT n FROM generations WHERE id = ?", (generation_id,)
        )
        if gens and gens[0][0] is not None:
            params["n"] = int(gens[0][0])
    return source, prompt, model, params


def _parse_result_files(result_text) -> list:
    try:
        files = json.loads(result_text or "[]")
    except (TypeError, ValueError):
        return []
    return files if isinstance(files, list) else []


def _generation_file(data_dir, user_id, generation_id, item, index=0):
    if isinstance(item, str):
        return _resolve(data_dir, item)
    if isinstance(item, dict):
        url = item.get("url")
        expected = f"/media/generations/{generation_id}/"
        if isinstance(url, str) and url.startswith(expected):
            if url[len(expected):] == str(index):
                return storage.safe_join(
                    data_dir,
                    "images",
                    str(user_id),
                    str(generation_id),
                    f"{index}.png",
                )
        for key in ("file_path", "path", "file"):
            value = item.get(key)
            if isinstance(value, str):
                return _resolve(data_dir, value)
    return None


def _generation_source(db_path, data_dir, user_id, generation_id, index=0):
    rows = db.query(
        db_path,
        "SELECT user_id, prompt, model, n, size, resolution, quality, status, "
        "result_files FROM generations WHERE id = ?",
        (generation_id,),
    )
    if not rows or rows[0][0] != user_id:
        raise GalleryNotFound("generation not found")
    (
        _owner,
        prompt,
        model,
        n,
        size,
        resolution,
        quality,
        status,
        result_text,
    ) = rows[0]
    if status != "succeeded":
        raise GallerySourceNotReady("generation is not ready")
    files = _parse_result_files(result_text)
    if not files:
        raise GallerySourceNotReady("generation has no images")
    if index < 0 or index >= len(files):
        raise GallerySourceNotReady("generation image index out of range")
    source = _generation_file(data_dir, user_id, generation_id, files[index], index)
    if source is None or not source.is_file():
        raise GallerySourceNotReady("generation image is missing")
    params = {
        key: value
        for key, value in (
            ("n", n),
            ("size", size),
            ("resolution", resolution),
            ("quality", quality),
        )
        if value is not None
    }
    return source, prompt, model, params


# ---------------------------------------------------------------------------
# Store operations
# ---------------------------------------------------------------------------

def publish(
    db_path, data_dir, user_id, generation_id=None, creation_id=None, index=0
) -> dict:
    """Copy the source image into the gallery and create a published post."""
    data_dir = Path(data_dir)
    if bool(generation_id) == bool(creation_id):
        raise ValueError("provide exactly one of generation_id or creation_id")

    if creation_id:
        source, prompt, model, params = _creation_source(
            db_path, data_dir, user_id, creation_id
        )
    else:
        source, prompt, model, params = _generation_source(
            db_path, data_dir, user_id, generation_id, index
        )

    post_id = secrets.token_hex(16)
    saved = storage.copy_to_gallery(data_dir, post_id, source)
    file_path = saved.file_path.relative_to(data_dir.resolve()).as_posix()
    thumb_path = saved.thumb_path.relative_to(data_dir.resolve()).as_posix()
    now = int(time.time())
    try:
        db.execute(
            db_path,
            "INSERT INTO gallery_posts (id, user_id, creation_id, file_path, "
            "thumb_path, prompt, model, params, status, share_token, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                post_id,
                user_id,
                creation_id,
                file_path,
                thumb_path,
                prompt,
                model,
                json.dumps(params),
                "published",
                None,
                now,
                now,
            ),
        )
    except BaseException:
        _remove_paths(data_dir, [file_path, thumb_path])
        raise
    try:
        _audit(
            db_path,
            user_id,
            "gallery_publish",
            post_id,
            f"creation_id={creation_id or ''} generation_id={generation_id or ''}",
        )
    except Exception:  # noqa: BLE001 - audit must not fail an already-published post
        logger.exception("could not record gallery publish %s", post_id)
    return get_post(db_path, post_id)


def get_post(db_path, post_id):
    rows = db.query(
        db_path,
        f"SELECT {_POST_COLUMNS} FROM gallery_posts g "
        "LEFT JOIN users u ON u.id = g.user_id WHERE g.id = ?",
        (post_id,),
    )
    return _row_to_dict(rows[0]) if rows else None


def _encode_cursor(created_at, rowid) -> str:
    return f"{int(created_at)}:{int(rowid)}"


def _decode_cursor(cursor) -> tuple[int, int]:
    try:
        created_text, rowid_text = str(cursor).split(":", 1)
        return int(created_text), int(rowid_text)
    except (TypeError, ValueError):
        raise ValueError("invalid cursor") from None


def list_posts(db_path, limit=50, before=None, cursor=None):
    """Return ``(items, next_cursor)`` of published posts, newest first.

    ``cursor`` takes precedence over ``before`` when both are supplied.
    """
    limit = max(1, min(int(limit), 100))
    sql = (
        f"SELECT g.rowid, {_POST_COLUMNS} FROM gallery_posts g "
        "LEFT JOIN users u ON u.id = g.user_id WHERE g.status = 'published'"
    )
    params = []
    if cursor:
        created_at, rowid = _decode_cursor(cursor)
        sql += " AND (g.created_at < ? OR (g.created_at = ? AND g.rowid < ?))"
        params.extend([created_at, created_at, rowid])
    elif before is not None:
        sql += " AND g.created_at < ?"
        params.append(int(before))
    sql += " ORDER BY g.created_at DESC, g.rowid DESC LIMIT ?"
    params.append(limit)

    rows = db.query(db_path, sql, params)
    items = []
    next_cursor = None
    for row in rows:
        rowid = row[0]
        item = _row_to_dict(row[1:])
        items.append(item)
        next_cursor = _encode_cursor(item["created_at"], rowid)
    if len(rows) < limit:
        next_cursor = None
    return items, next_cursor


def list_admin_posts(db_path, limit=100):
    """Return every non-deleted post (published and hidden) for moderation."""
    limit = max(1, min(int(limit), 200))
    rows = db.query(
        db_path,
        f"SELECT {_POST_COLUMNS} FROM gallery_posts g "
        "LEFT JOIN users u ON u.id = g.user_id "
        "WHERE g.status IN ('published', 'hidden') "
        "ORDER BY g.created_at DESC, g.id DESC LIMIT ?",
        (limit,),
    )
    return [_row_to_dict(row) for row in rows]


def delete_post(db_path, data_dir, actor, post_id) -> None:
    rows = db.query(
        db_path,
        "SELECT user_id, file_path, thumb_path FROM gallery_posts "
        "WHERE id = ? AND status <> 'deleted'",
        (post_id,),
    )
    if not rows:
        raise GalleryNotFound("gallery post not found")
    owner_id, file_path, thumb_path = rows[0]
    if actor["id"] != owner_id and actor.get("role") != "admin":
        raise PermissionError("forbidden")

    db.execute(
        db_path,
        "UPDATE gallery_posts SET status = 'deleted', updated_at = ? WHERE id = ?",
        (int(time.time()), post_id),
    )
    _remove_paths(data_dir, [file_path, thumb_path])
    try:
        _audit(db_path, actor["id"], "gallery_delete", post_id, "")
    except Exception:  # noqa: BLE001 - audit must not fail an already-deleted post
        logger.exception("could not record gallery delete %s", post_id)


def set_status(db_path, actor, post_id, status) -> dict:
    if actor.get("role") != "admin":
        raise PermissionError("admin required")
    if status not in _STATUSES:
        raise ValueError("invalid status")
    rows = db.query(
        db_path,
        "SELECT 1 FROM gallery_posts WHERE id = ? AND status <> 'deleted'",
        (post_id,),
    )
    if not rows:
        raise GalleryNotFound("gallery post not found")
    db.execute(
        db_path,
        "UPDATE gallery_posts SET status = ?, updated_at = ? WHERE id = ?",
        (status, int(time.time()), post_id),
    )
    try:
        _audit(db_path, actor["id"], f"gallery_{status}", post_id, "")
    except Exception:  # noqa: BLE001 - audit must not fail moderation
        logger.exception("could not record gallery status %s", post_id)
    return get_post(db_path, post_id)


def hide_post(db_path, actor, post_id) -> dict:
    """Convenience alias for the admin moderation path (``set_status`` hidden)."""
    return set_status(db_path, actor, post_id, "hidden")


# ---------------------------------------------------------------------------
# API routes
# ---------------------------------------------------------------------------

class PublishBody(BaseModel):
    generation_id: str | None = None
    creation_id: str | None = None
    index: int = Field(default=0, ge=0, le=99)


def _data_dir(request: Request) -> Path:
    return Path(request.app.state.db_path).parent


@api_router.post("")
def publish_route(
    body: PublishBody,
    request: Request,
    user: dict = Depends(auth.get_current_user),
):
    if not auth.csrf_ok(request):
        raise HTTPException(status_code=403, detail="csrf_failed")
    try:
        return publish(
            request.app.state.db_path,
            _data_dir(request),
            user["id"],
            generation_id=body.generation_id,
            creation_id=body.creation_id,
            index=body.index,
        )
    except GalleryNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except GallerySourceNotReady as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@api_router.get("")
def list_posts_route(
    request: Request,
    limit: int = 50,
    before: int | None = None,
    cursor: str | None = None,
    user: dict = Depends(auth.get_current_user),
):
    try:
        items, next_cursor = list_posts(
            request.app.state.db_path,
            limit=limit,
            before=before,
            cursor=cursor,
        )
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid cursor")
    return {"items": items, "next_cursor": next_cursor}


@api_router.get("/{post_id}")
def get_post_route(
    post_id: str,
    request: Request,
    user: dict = Depends(auth.get_current_user),
):
    post = get_post(request.app.state.db_path, post_id)
    if post is None:
        raise HTTPException(status_code=404, detail="gallery post not found")
    if (
        post["status"] != "published"
        and post["user_id"] != user["id"]
        and user.get("role") != "admin"
    ):
        raise HTTPException(status_code=404, detail="gallery post not found")
    return post


@api_router.delete("/{post_id}")
def delete_post_route(
    post_id: str,
    request: Request,
    user: dict = Depends(auth.get_current_user),
):
    if not auth.csrf_ok(request):
        raise HTTPException(status_code=403, detail="csrf_failed")
    try:
        delete_post(
            request.app.state.db_path,
            _data_dir(request),
            user,
            post_id,
        )
    except GalleryNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    return {"ok": True}


@media_router.get("/{post_id}")
def gallery_media(
    post_id: str,
    request: Request,
    user: dict = Depends(auth.get_current_user),
):
    return _media(request, post_id, user, thumb=False)


@media_router.get("/{post_id}/thumb")
def gallery_thumb(
    post_id: str,
    request: Request,
    user: dict = Depends(auth.get_current_user),
):
    return _media(request, post_id, user, thumb=True)


def _media(request, post_id, user, thumb):
    rows = db.query(
        request.app.state.db_path,
        "SELECT user_id, file_path, thumb_path, status FROM gallery_posts "
        "WHERE id = ?",
        (post_id,),
    )
    if not rows:
        raise HTTPException(status_code=404, detail="gallery post not found")
    owner_id, file_path, thumb_path, status = rows[0]
    if status != "published" and owner_id != user["id"] and user.get("role") != "admin":
        raise HTTPException(status_code=404, detail="gallery post not found")
    path = _resolve(_data_dir(request), thumb_path if thumb else file_path)
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="image not found")
    return FileResponse(path, media_type="image/webp" if thumb else "image/png")
