"""Admin API: user management, statistics and gallery moderation."""

import asyncio
import secrets
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app import auth, config, db, gallery, generation, storage, users

router = APIRouter(prefix="/api/admin", tags=["admin"])


class CreateUserBody(BaseModel):
    username: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=1, max_length=256)
    role: str = "user"
    daily_image_limit: int = users.DEFAULT_DAILY_LIMIT


class UpdateUserBody(BaseModel):
    status: str | None = None
    daily_image_limit: int | None = None
    role: str | None = None
    password: str | None = None


class UpdateModelsBody(BaseModel):
    enabled_models: list[str] = Field(min_length=1, max_length=50)
    default_model: str | None = None


def _db_path(request: Request):
    return request.app.state.db_path


def _audit(db_path, actor_id, action: str, target: str, detail: str = "") -> None:
    db.execute(
        db_path,
        "INSERT INTO audit_log (id, actor_id, action, target, detail, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            secrets.token_hex(16),
            actor_id,
            action,
            target,
            detail,
            int(time.time()),
        ),
    )


@router.get("/users")
def list_users(request: Request, admin: dict = Depends(auth.require_admin)):
    return {"users": users.list_users(_db_path(request))}


@router.post("/users")
def create_user(
    body: CreateUserBody,
    request: Request,
    admin: dict = Depends(auth.require_admin),
):
    if not auth.csrf_ok(request):
        raise HTTPException(status_code=403, detail="csrf_failed")
    db_path = _db_path(request)
    try:
        created = users.create_user(
            db_path,
            body.username,
            body.password,
            body.role,
            body.daily_image_limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    _audit(db_path, admin["id"], "create_user", created["username"])
    return created


@router.patch("/users/{user_id}")
def update_user(
    user_id: str,
    body: UpdateUserBody,
    request: Request,
    admin: dict = Depends(auth.require_admin),
):
    if not auth.csrf_ok(request):
        raise HTTPException(status_code=403, detail="csrf_failed")
    db_path = _db_path(request)
    if user_id == admin["id"]:
        if body.status is not None and body.status != "active":
            raise HTTPException(status_code=400, detail="cannot disable self")
        if body.role is not None and body.role != "admin":
            raise HTTPException(status_code=400, detail="cannot demote self")
    try:
        updated = users.update_user(
            db_path,
            user_id,
            status=body.status,
            daily_image_limit=body.daily_image_limit,
            role=body.role,
            password=body.password,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="user not found")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    _audit(db_path, admin["id"], "update_user", updated["username"])
    return updated


@router.delete("/users/{user_id}")
def delete_user(
    user_id: str,
    request: Request,
    admin: dict = Depends(auth.require_admin),
):
    if not auth.csrf_ok(request):
        raise HTTPException(status_code=403, detail="csrf_failed")
    if user_id == admin["id"]:
        raise HTTPException(status_code=400, detail="cannot delete self")
    db_path = _db_path(request)
    try:
        users.delete_user(db_path, user_id, data_dir=Path(db_path).parent)
    except KeyError:
        raise HTTPException(status_code=404, detail="user not found")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    _audit(db_path, admin["id"], "delete_user", user_id)
    return {"ok": True}


@router.get("/stats")
def stats(request: Request, admin: dict = Depends(auth.require_admin)):
    db_path = _db_path(request)
    user_count = int(
        db.query(
            db_path, "SELECT COUNT(*) FROM users WHERE status <> 'deleted'"
        )[0][0]
    )
    today = db.usage_day()
    today_images = int(
        db.query(
            db_path,
            "SELECT COALESCE(SUM(images), 0) FROM usage WHERE day = ?",
            (today,),
        )[0][0]
    )

    storage_bytes = 0
    data_dir = Path(db_path).parent
    for root_name in storage._STORAGE_ROOTS:
        root = data_dir / root_name
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            try:
                if path.is_file():
                    storage_bytes += path.stat().st_size
            except OSError:
                continue

    counts = {"queued": 0, "running": 0}
    for status, count in db.query(
        db_path,
        "SELECT status, COUNT(*) FROM generations "
        "WHERE status IN ('queued', 'running') GROUP BY status",
    ):
        if status in counts:
            counts[status] = int(count)

    failed = int(
        db.query(
            db_path,
            "SELECT COUNT(*) FROM generations WHERE status = 'failed'",
        )[0][0]
    )

    return {
        "users": user_count,
        "today_images": today_images,
        "storage_bytes": storage_bytes,
        "queued": counts["queued"],
        "running": counts["running"],
        "failed": failed,
    }


@router.get("/gallery")
def list_gallery(
    request: Request,
    limit: int = 100,
    admin: dict = Depends(auth.require_admin),
):
    return {"items": gallery.list_admin_posts(_db_path(request), limit=limit)}


@router.patch("/gallery/{post_id}")
def update_gallery(
    post_id: str,
    request: Request,
    body: dict | None = None,
    admin: dict = Depends(auth.require_admin),
):
    if not auth.csrf_ok(request):
        raise HTTPException(status_code=403, detail="csrf_failed")
    db_path = _db_path(request)
    if gallery.get_post(db_path, post_id) is None:
        raise HTTPException(status_code=404, detail="gallery post not found")
    status = (body or {}).get("status")
    try:
        return gallery.set_status(db_path, admin, post_id, status)
    except gallery.GalleryNotFound:
        raise HTTPException(status_code=404, detail="gallery post not found")
    except PermissionError:
        raise HTTPException(status_code=403, detail="admin required")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ---------------------------------------------------------------------------
# Model management
# ---------------------------------------------------------------------------

MCP_MODELS_TIMEOUT = 5.0


def _service(request: Request) -> "generation.GenerationService":
    service = getattr(request.app.state, "generation_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="generation service unavailable")
    return service


def _clean_models(models) -> list[str]:
    cleaned: list[str] = []
    for model in models or []:
        text = str(model or "").strip()
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned


def _models_payload(service, available, error):
    return {
        "available": [
            {"id": model, "label": config.model_label(model)}
            for model in (available or [])
        ],
        "enabled": list(service.allowed_models),
        "default_model": service.default_model,
        "error": error,
    }


async def _list_mcp_models(request: Request) -> tuple[list[str] | None, str | None]:
    """Ask the MCP endpoint which models ``generate_image`` accepts.

    Returns ``(models, None)`` on success and ``(None, reason)`` when the
    catalog cannot be read, so callers can fall back to the stored allow-list
    instead of failing the whole request.
    """
    factory = getattr(request.app.state, "mcp_factory", None)
    settings = getattr(request.app.state, "config", None) or config.DEFAULTS
    client = None
    try:
        client = (
            factory()
            if factory is not None
            else generation.default_mcp_client(settings)
        )
        # list_tools() includes the initialize handshake; bound both so a hung
        # upstream cannot block an admin request for the client's 600s timeout.
        tools = await asyncio.wait_for(
            client.list_tools(), timeout=MCP_MODELS_TIMEOUT
        )
    except asyncio.TimeoutError:
        return None, "mcp timeout"
    except Exception:
        return None, "mcp unavailable"
    finally:
        if client is not None:
            aclose = getattr(client, "aclose", None)
            if aclose is not None:
                try:
                    await aclose()
                except Exception:
                    pass

    for tool in tools or []:
        if not isinstance(tool, dict) or tool.get("name") != "generate_image":
            continue
        schema = tool.get("inputSchema") or {}
        properties = schema.get("properties") or {}
        model_spec = properties.get("model") or {}
        enum = model_spec.get("enum")
        models = _clean_models(enum if isinstance(enum, list) else [])
        if models:
            return models, None
        return None, "generate_image exposes no model list"
    return None, "generate_image tool not found"


@router.get("/models")
async def get_models(request: Request, admin: dict = Depends(auth.require_admin)):
    service = _service(request)
    available, error = await _list_mcp_models(request)
    return _models_payload(service, available, error)


@router.patch("/models")
async def update_models(
    body: UpdateModelsBody,
    request: Request,
    admin: dict = Depends(auth.require_admin),
):
    if not auth.csrf_ok(request):
        raise HTTPException(status_code=403, detail="csrf_failed")
    db_path = _db_path(request)
    service = _service(request)
    enabled = _clean_models(body.enabled_models)
    if not enabled:
        raise HTTPException(status_code=400, detail="at least one model required")

    available, error = await _list_mcp_models(request)
    default = str(body.default_model or "").strip() or None

    # Validate against the live service state and persist while holding the
    # lock, so two concurrent PATCHes cannot leave memory and config.json
    # disagreeing about which models are enabled.
    async with service.models_lock:
        # Without a live catalog only the models already enabled may be kept;
        # otherwise an offline MCP would let an admin store arbitrary values.
        supported = (
            available if available is not None else list(service.allowed_models)
        )
        if any(model not in supported for model in enabled):
            raise HTTPException(status_code=400, detail="model not supported by MCP")
        if default is not None and default not in enabled:
            raise HTTPException(
                status_code=400, detail="default model must be enabled"
            )
        default = default or enabled[0]
        service.update_models(enabled, default)
        app_config = request.app.state.config
        app_config["allowed_models"] = list(enabled)
        app_config["default_model"] = default
        config.save_config(
            Path(db_path).parent / "config.json",
            {"allowed_models": list(enabled), "default_model": default},
        )
    _audit(
        db_path,
        admin["id"],
        "models_updated",
        "models",
        f"enabled={','.join(enabled)} default={default}",
    )
    return _models_payload(service, available, error)
