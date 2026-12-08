"""Image generation queue, validation, quota accounting and generation API."""

import asyncio
import base64
import io
import json
import logging
import os
import re
import secrets
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
)
from fastapi.responses import FileResponse
from PIL import Image

from app import auth, config, db, storage
from app.mcp_client import MCPClient, MCPError

logger = logging.getLogger(__name__)

ALLOWED_MODELS = tuple(config.DEFAULTS["allowed_models"])
RESOLUTIONS = frozenset({"1K", "2K", "4K", "auto"})
QUALITIES = frozenset({"low", "medium", "high", "xhigh", "max", "auto"})
ASPECT_RATIOS = frozenset({"1:1", "3:2", "2:3", "16:9", "9:16", "4:3", "3:4"})
SIZE_RE = re.compile(r"^\d{2,5}x\d{2,5}$")
PROMPT_MAX = 3000
N_MIN, N_MAX = 1, 4
REFERENCE_MAX_SIDE = 2048
REFERENCE_MAX_BYTES = 4 * 1024 * 1024

api_router = APIRouter(prefix="/api/generations", tags=["generations"])
media_router = APIRouter(prefix="/media/generations", tags=["generations"])
models_router = APIRouter(prefix="/api", tags=["models"])


class QuotaExceeded(Exception):
    """Raised when a request would exceed the user's daily image quota."""


class UserUnavailable(Exception):
    """Raised when the submitting user is missing or not active."""


@dataclass
class GenerationRequest:
    prompt: str
    model: str
    size: str | None = None
    resolution: str | None = None
    quality: str | None = None
    n: int = 1
    reference_files: list[str] = field(default_factory=list)


def _clean(value):
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def validate_request(req, allowed_models=None, max_references=4):
    """Validate a generation request; raises ``ValueError`` on bad input."""
    allowed = tuple(allowed_models or ALLOWED_MODELS)
    prompt = str(req.prompt or "").strip()
    if not 1 <= len(prompt) <= PROMPT_MAX:
        raise ValueError("prompt must be 1-3000 characters")

    model = str(req.model or "").strip()
    if model not in allowed:
        raise ValueError("model not allowed")

    try:
        count = int(req.n)
    except (TypeError, ValueError):
        raise ValueError("n must be an integer between 1 and 4") from None
    if not N_MIN <= count <= N_MAX:
        raise ValueError("n must be between 1 and 4")

    size = _clean(req.size)
    if size is not None and not (SIZE_RE.fullmatch(size) or size in ASPECT_RATIOS):
        raise ValueError("invalid size")

    resolution = _clean(req.resolution)
    if resolution is not None and resolution not in RESOLUTIONS:
        raise ValueError("invalid resolution")

    quality = _clean(req.quality)
    if quality is not None and quality not in QUALITIES:
        raise ValueError("invalid quality")

    if len(req.reference_files or []) > int(max_references):
        raise ValueError("too many reference images")


def _fake_png(width=512, height=512):
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (200, 160, 90)).save(buffer, format="PNG")
    return buffer.getvalue()


class FakeMCP:
    """Development-only MCP stand-in; enable with ``FAKE_MCP=1``."""

    async def generate_image(self, **_kwargs):
        return [_fake_png()]

    async def aclose(self):
        pass


def default_mcp_client(cfg):
    if os.environ.get("FAKE_MCP") == "1":
        return FakeMCP()
    return MCPClient(cfg.get("mcp_url", config.DEFAULTS["mcp_url"]))


def _upload_filename_ok(filename):
    text = str(filename or "").replace("\\", "/")
    return bool(text) and not text.startswith("/") and ".." not in text.split("/")


def _audit(conn, actor_id, action, target, detail):
    conn.execute(
        "INSERT INTO audit_log (id, actor_id, action, target, detail, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (secrets.token_hex(16), actor_id, action, target, detail, int(time.time())),
    )


def _reference_data_url(path, max_bytes=REFERENCE_MAX_BYTES):
    image = Image.open(path)
    image.load()
    image = image.convert("RGB")
    image.thumbnail((REFERENCE_MAX_SIDE, REFERENCE_MAX_SIDE), Image.Resampling.LANCZOS)
    payload = b""
    for quality in (85, 70, 55, 40, 25):
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=quality, optimize=True)
        payload = buffer.getvalue()
        if len(payload) <= max_bytes:
            break
    else:
        while len(payload) > max_bytes and max(image.size) > 256:
            image = image.resize(
                (max(1, image.width * 3 // 4), max(1, image.height * 3 // 4)),
                Image.Resampling.LANCZOS,
            )
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=60, optimize=True)
            payload = buffer.getvalue()
    if len(payload) > max_bytes:
        raise ValueError("reference image too large")
    encoded = base64.b64encode(payload).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


class GenerationService:
    def __init__(self, db_path, data_dir, config, mcp_factory=None):
        self.db_path = Path(db_path)
        self.data_dir = Path(data_dir)
        self.config = dict(config)
        self.max_reference_images = int(self.config.get("max_reference_images", 4))
        self.max_upload_mb = int(self.config.get("max_upload_mb", 10))
        self.allowed_models = tuple(
            self.config.get("allowed_models") or ALLOWED_MODELS
        )
        configured_default = self.config.get("default_model")
        self.default_model = (
            configured_default
            if configured_default in self.allowed_models
            else self.allowed_models[0]
        )
        self._mcp_factory = mcp_factory or (lambda: default_mcp_client(self.config))
        self._concurrency = max(1, int(self.config.get("generation_concurrency", 2)))
        self._queue = asyncio.Queue()
        self._tasks = []
        self._started = False
        self._active: dict[str, asyncio.Task] = {}
        self._cancel_requested: set[str] = set()
        self._stopping = False
        self._models_lock = asyncio.Lock()

    @property
    def models_lock(self) -> asyncio.Lock:
        """Serialise model updates so memory and config.json never diverge."""
        return self._models_lock

    # -- model selection ---------------------------------------------------
    def update_models(self, enabled_models, default_model=None):
        """Replace the enabled model list, keeping at least one model.

        Raises ``ValueError`` when every entry is blank.
        """
        enabled = []
        for model in enabled_models or []:
            text = str(model or "").strip()
            if text and text not in enabled:
                enabled.append(text)
        if not enabled:
            raise ValueError("at least one model required")

        self.allowed_models = tuple(enabled)
        chosen = str(default_model or "").strip()
        if chosen not in self.allowed_models:
            chosen = self.allowed_models[0]
        self.default_model = chosen
        self.config["allowed_models"] = list(self.allowed_models)
        self.config["default_model"] = chosen

    # -- lifecycle ---------------------------------------------------------
    async def start(self):
        if self._started:
            return
        self._started = True
        self._stopping = False
        self._recover_interrupted()
        for _ in range(self._concurrency):
            self._tasks.append(asyncio.create_task(self._worker()))

    async def stop(self):
        self._stopping = True
        tasks, self._tasks = self._tasks, []
        self._started = False
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        # Cancel any child task a worker may have lost hold of mid-shutdown.
        active, self._active = list(self._active.values()), {}
        for task in active:
            task.cancel()
        if active:
            await asyncio.gather(*active, return_exceptions=True)

    def _recover_interrupted(self):
        """Fail generations left queued/running by a previous process and refund."""
        now = int(time.time())
        with db.transaction(self.db_path) as conn:
            rows = conn.execute(
                "SELECT id FROM generations WHERE status IN ('queued', 'running')"
            ).fetchall()
            for (generation_id,) in rows:
                self._refund_locked(
                    conn, generation_id, "interrupted by restart", now
                )

    # -- submission --------------------------------------------------------
    async def submit(self, user_id, req, reference_uploads=None):
        reference_uploads = list(reference_uploads or [])
        validate_request(
            req,
            allowed_models=self.allowed_models,
            max_references=self.max_reference_images,
        )
        if len(reference_uploads) > self.max_reference_images:
            raise ValueError("too many reference images")

        generation_id = secrets.token_hex(16)
        day = db.usage_day()
        now = int(time.time())
        try:
            reference_paths = self._save_reference_uploads(
                user_id, generation_id, reference_uploads
            )
            with db.transaction(self.db_path) as conn:
                user = conn.execute(
                    "SELECT daily_image_limit, status FROM users WHERE id = ?",
                    (user_id,),
                ).fetchone()
                if user is None or user[1] != "active":
                    raise UserUnavailable()
                used_row = conn.execute(
                    "SELECT images FROM usage WHERE user_id = ? AND day = ?",
                    (user_id, day),
                ).fetchone()
                used = int(used_row[0]) if used_row else 0
                if used + int(req.n) > int(user[0]):
                    raise QuotaExceeded()
                conn.execute(
                    "INSERT INTO generations (id, user_id, prompt, model, size, "
                    "resolution, quality, n, reference_files, status, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?)",
                    (
                        generation_id,
                        user_id,
                        str(req.prompt).strip(),
                        req.model,
                        _clean(req.size),
                        _clean(req.resolution),
                        _clean(req.quality),
                        int(req.n),
                        json.dumps(reference_paths),
                        now,
                    ),
                )
                conn.execute(
                    "INSERT INTO usage (user_id, day, images) VALUES (?, ?, ?) "
                    "ON CONFLICT(user_id, day) DO UPDATE SET images = images + ?",
                    (user_id, day, int(req.n), int(req.n)),
                )
        except BaseException:
            shutil.rmtree(self._upload_dir(user_id, generation_id), ignore_errors=True)
            raise

        self._queue.put_nowait(generation_id)
        return generation_id

    def _upload_dir(self, user_id, generation_id):
        return storage.safe_join(
            self.data_dir, "uploads", str(user_id), str(generation_id)
        )

    def _save_reference_uploads(self, user_id, generation_id, uploads):
        paths = []
        if not uploads:
            return paths
        limit = self.max_upload_mb * 1024 * 1024
        directory = self._upload_dir(user_id, generation_id)
        for index, (_filename, data) in enumerate(uploads):
            if not data:
                raise ValueError("empty reference image")
            if len(data) > limit:
                raise ValueError("reference image too large")
            try:
                image = Image.open(io.BytesIO(data))
                image.load()
                image = image.convert("RGB")
            except Exception:
                raise ValueError("invalid reference image") from None
            target = directory / f"{index}.png"
            target.parent.mkdir(parents=True, exist_ok=True)
            image.save(target, format="PNG")
            paths.append(target.relative_to(self.data_dir.resolve()).as_posix())
        return paths

    # -- worker ------------------------------------------------------------
    async def _worker(self):
        while True:
            generation_id = await self._queue.get()
            task = None
            try:
                # Run each generation in its own task so a user cancel can
                # interrupt the in-flight MCP call without killing the worker.
                task = asyncio.create_task(self._process(generation_id))
                self._active[generation_id] = task
                await task
            except asyncio.CancelledError:
                if task is not None and not task.done():
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
                if not self._stopping:
                    # Either a user cancel (``cancel_generation`` already
                    # refunded) or a stray CancelledError from the child. Refund
                    # is idempotent, and the worker must keep serving the queue.
                    logger.warning("generation %s cancelled", generation_id)
                    try:
                        self.refund_quota(generation_id, "cancelled")
                    except Exception:  # noqa: BLE001
                        logger.exception("refund failed for %s", generation_id)
                    continue
                raise
            except Exception as exc:  # noqa: BLE001 - every failure refunds quota
                logger.warning("generation %s failed: %s", generation_id, exc)
                try:
                    self.refund_quota(generation_id, str(exc))
                except Exception:  # noqa: BLE001
                    logger.exception("refund failed for %s", generation_id)
            finally:
                self._active.pop(generation_id, None)
                self._cancel_requested.discard(generation_id)
                self._queue.task_done()

    def _status(self, generation_id):
        rows = db.query(
            self.db_path,
            "SELECT status FROM generations WHERE id = ?",
            (generation_id,),
        )
        return rows[0][0] if rows else None

    async def _process(self, generation_id):
        rows = db.query(
            self.db_path,
            "SELECT user_id, prompt, model, size, resolution, quality, n, "
            "reference_files, status FROM generations WHERE id = ?",
            (generation_id,),
        )
        if not rows:
            return
        (
            user_id,
            prompt,
            model,
            size,
            resolution,
            quality,
            n,
            reference_files,
            status,
        ) = rows[0]
        if generation_id in self._cancel_requested or status != "queued":
            # Cancelled while queued (or refunded elsewhere): drop any files the
            # submission already wrote (reference uploads).
            self._purge_generation_files(user_id, generation_id)
            return
        updated = db.execute(
            self.db_path,
            "UPDATE generations SET status = 'running', started_at = ? "
            "WHERE id = ? AND status = 'queued'",
            (int(time.time()), generation_id),
        )
        if updated != 1:
            return

        reference_images = [
            _reference_data_url(self.data_dir / path)
            for path in json.loads(reference_files or "[]")
        ]
        mcp = self._mcp_factory()
        try:
            images = await mcp.generate_image(
                prompt=prompt,
                model=model,
                size=size,
                resolution=resolution,
                quality=quality,
                n=n,
                reference_images=reference_images or None,
            )
        finally:
            aclose = getattr(mcp, "aclose", None)
            if aclose is not None:
                await aclose()

        if not images:
            raise MCPError("MCP generate_image returned no images")

        if generation_id in self._cancel_requested or (
            self._status(generation_id) != "running"
        ):
            # Cancelled (or refunded elsewhere) while the MCP call was in flight.
            self._purge_generation_files(user_id, generation_id)
            return

        result_paths = []
        try:
            for index, data in enumerate(images):
                saved = storage.save_generation_image(
                    self.data_dir,
                    user_id,
                    generation_id,
                    index,
                    data,
                    self.max_upload_mb,
                )
                result_paths.append(
                    saved.file_path.relative_to(self.data_dir.resolve()).as_posix()
                )
            updated = db.execute(
                self.db_path,
                "UPDATE generations SET status = 'succeeded', error = NULL, "
                "result_files = ?, finished_at = ? WHERE id = ? AND status = 'running'",
                (json.dumps(result_paths), int(time.time()), generation_id),
            )
        except BaseException:
            self._purge_generation_files(user_id, generation_id)
            raise
        if updated != 1:
            self._purge_generation_files(user_id, generation_id)
            return
        if len(result_paths) < int(n):
            self._audit_partial(generation_id, user_id, int(n), len(result_paths))

    # -- refunds -----------------------------------------------------------
    async def cancel_generation(self, generation_id) -> bool:
        """Cancel a queued/running generation and refund its quota.

        Returns ``False`` when the generation is already finished or missing, so
        the caller can answer 409 without refunding twice. Must be awaited on the
        event loop thread because it cancels the generation's asyncio task.
        """
        with db.transaction(self.db_path) as conn:
            refunded = self._refund_locked(
                conn, generation_id, "cancelled by user", int(time.time())
            )
        if not refunded:
            return False
        self._cancel_requested.add(generation_id)
        task = self._active.get(generation_id)
        if task is not None and not task.done():
            task.cancel()
        return True

    def refund_quota(self, generation_id, error=None):
        """Mark an unfinished generation failed and return its pre-deducted n."""
        with db.transaction(self.db_path) as conn:
            return self._refund_locked(conn, generation_id, error, int(time.time()))

    def _refund_locked(self, conn, generation_id, error, now):
        row = conn.execute(
            "SELECT user_id, n, created_at, status FROM generations "
            "WHERE id = ? AND status IN ('queued', 'running')",
            (generation_id,),
        ).fetchone()
        if row is None:
            return False
        user_id, n, created_at, _status = row
        reason = (error or "generation failed")[:500]
        cursor = conn.execute(
            "UPDATE generations SET status = 'failed', error = ?, finished_at = ? "
            "WHERE id = ? AND status IN ('queued', 'running')",
            (reason, now, generation_id),
        )
        if cursor.rowcount != 1:
            return False
        day = db.usage_day(created_at)
        conn.execute(
            "UPDATE usage SET images = CASE WHEN images >= ? THEN images - ? ELSE 0 END "
            "WHERE user_id = ? AND day = ?",
            (int(n), int(n), user_id, day),
        )
        _audit(
            conn,
            user_id,
            "generation_refund",
            generation_id,
            f"n={int(n)} day={day} reason={reason}",
        )
        return True

    # -- queries -----------------------------------------------------------
    @staticmethod
    def _row_to_dict(row):
        (
            generation_id,
            user_id,
            prompt,
            model,
            size,
            resolution,
            quality,
            n,
            status,
            error,
            result_files,
            created_at,
            started_at,
            finished_at,
        ) = row
        try:
            files = json.loads(result_files or "[]")
        except (TypeError, ValueError):
            files = []
        results = [
            {
                "url": f"/media/generations/{generation_id}/{index}",
                "thumb_url": f"/media/generations/{generation_id}/{index}/thumb",
            }
            for index in range(len(files))
        ]
        return {
            "id": generation_id,
            "user_id": user_id,
            "prompt": prompt,
            "model": model,
            "size": size,
            "resolution": resolution,
            "quality": quality,
            "n": n,
            "status": status,
            "error": error,
            "results": results,
            "created_at": created_at,
            "started_at": started_at,
            "finished_at": finished_at,
        }

    _COLUMNS = (
        "id, user_id, prompt, model, size, resolution, quality, n, status, "
        "error, result_files, created_at, started_at, finished_at"
    )

    @staticmethod
    def _encode_cursor(created_at, rowid) -> str:
        return f"{int(created_at)}:{int(rowid)}"

    @staticmethod
    def _decode_cursor(cursor) -> tuple[int, int]:
        try:
            created_text, rowid_text = str(cursor).split(":", 1)
            return int(created_text), int(rowid_text)
        except (TypeError, ValueError):
            raise ValueError("invalid cursor") from None

    def get_generation(self, generation_id):
        rows = db.query(
            self.db_path,
            f"SELECT {self._COLUMNS} FROM generations WHERE id = ?",
            (generation_id,),
        )
        return self._row_to_dict(rows[0]) if rows else None

    def list_generations(self, user_id, limit=20, before=None, cursor=None):
        """Return ``(items, next_cursor)`` using keyset pagination.

        ``next_cursor`` is an opaque ``created_at:rowid`` token so generations
        created in the same second are never skipped when the client pages.
        """
        limit = max(1, min(int(limit), 100))
        sql = f"SELECT rowid, {self._COLUMNS} FROM generations WHERE user_id = ?"
        params = [user_id]
        if cursor:
            created_at, rowid = self._decode_cursor(cursor)
            sql += " AND (created_at < ? OR (created_at = ? AND rowid < ?))"
            params.extend([created_at, created_at, rowid])
        elif before is not None:
            sql += " AND created_at < ?"
            params.append(int(before))
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        params.append(limit)
        rows = db.query(self.db_path, sql, params)
        items = []
        next_cursor = None
        for row in rows:
            rowid = row[0]
            item = self._row_to_dict(row[1:])
            items.append(item)
            next_cursor = self._encode_cursor(item["created_at"], rowid)
        if len(rows) < limit:
            next_cursor = None
        return items, next_cursor

    def _result_files(self, generation_id):
        rows = db.query(
            self.db_path,
            "SELECT result_files FROM generations WHERE id = ?",
            (generation_id,),
        )
        if not rows:
            return []
        try:
            files = json.loads(rows[0][0] or "[]")
        except (TypeError, ValueError):
            return []
        return files if isinstance(files, list) else []

    def generation_file(self, generation_id, index, thumb=False):
        files = self._result_files(generation_id)
        if not 0 <= index < len(files):
            return None
        if thumb:
            try:
                return storage.safe_join(
                    self.data_dir, "thumbs", f"{generation_id}_{index}.webp"
                )
            except ValueError:
                return None
        try:
            return storage.safe_join(self.data_dir, files[index])
        except ValueError:
            return None

    def _purge_generation_files(self, user_id, generation_id):
        """Remove every file a failed or cancelled generation may have left."""
        try:
            image_dir = storage.safe_join(
                self.data_dir, "images", str(user_id), str(generation_id)
            )
            thumbs_dir = storage.safe_join(self.data_dir, "thumbs")
        except ValueError:
            return
        shutil.rmtree(image_dir, ignore_errors=True)
        shutil.rmtree(
            self._upload_dir(user_id, generation_id), ignore_errors=True
        )
        for path in thumbs_dir.glob(f"{generation_id}_*"):
            try:
                path.unlink()
            except OSError:
                logger.warning("could not remove %s", path)

    def _remove_result_files(self, generation_id, files):
        for index, relative in enumerate(files):
            try:
                paths = (
                    storage.safe_join(self.data_dir, relative),
                    storage.safe_join(
                        self.data_dir, "thumbs", f"{generation_id}_{index}.webp"
                    ),
                )
            except ValueError:
                continue
            for path in paths:
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
                except OSError:
                    logger.warning("could not remove %s", path)

    def _audit_partial(self, generation_id, user_id, expected, actual):
        detail = f"expected={expected} actual={actual} shortfall={expected - actual}"
        try:
            db.execute(
                self.db_path,
                "INSERT INTO audit_log (id, actor_id, action, target, detail, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    secrets.token_hex(16),
                    user_id,
                    "generation_partial",
                    generation_id,
                    detail,
                    int(time.time()),
                ),
            )
        except Exception:  # noqa: BLE001 - audit must not fail the generation
            logger.exception("could not record partial generation %s", generation_id)

    # -- deletion ----------------------------------------------------------
    def delete_generation(self, generation):
        generation_id = generation["id"]
        self._remove_result_files(generation_id, self._result_files(generation_id))
        shutil.rmtree(
            self._upload_dir(generation["user_id"], generation_id),
            ignore_errors=True,
        )
        db.execute(
            self.db_path, "DELETE FROM generations WHERE id = ?", (generation_id,)
        )


# ---------------------------------------------------------------------------
# API routes
# ---------------------------------------------------------------------------

def _service(request: Request) -> GenerationService:
    service = getattr(request.app.state, "generation_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="generation service unavailable")
    return service


def _access(generation, user):
    if user.get("role") != "admin" and generation["user_id"] != user["id"]:
        raise HTTPException(status_code=403, detail="forbidden")


def _detail(request: Request, generation_id):
    service = _service(request)
    generation = service.get_generation(generation_id)
    if generation is None:
        raise HTTPException(status_code=404, detail="generation not found")
    return service, generation


@models_router.get("/models")
def list_models(request: Request, user: dict = Depends(auth.get_current_user)):
    """Return the models the current user may pick, with display labels."""
    service = _service(request)
    return {
        "models": [
            {"id": model, "label": config.model_label(model)}
            for model in service.allowed_models
        ],
        "default_model": service.default_model,
    }


@api_router.post("")
async def submit_generation(
    request: Request,
    prompt: str = Form(...),
    model: str | None = Form(None),
    size: str | None = Form(None),
    resolution: str | None = Form(None),
    quality: str | None = Form(None),
    n: int = Form(1),
    reference_images: list[UploadFile] = File(default=[]),
    user: dict = Depends(auth.get_current_user),
):
    if not auth.csrf_ok(request):
        raise HTTPException(status_code=403, detail="csrf_failed")
    uploads = []
    for upload in reference_images or []:
        if not upload.filename:
            continue
        if not _upload_filename_ok(upload.filename):
            raise HTTPException(status_code=400, detail="invalid filename")
        content_type = (upload.content_type or "").lower()
        if content_type and not content_type.startswith("image/"):
            raise HTTPException(status_code=400, detail="invalid image type")
        uploads.append((upload.filename, await upload.read()))
    service = _service(request)
    req = GenerationRequest(
        prompt=prompt,
        model=model or service.default_model,
        size=size,
        resolution=resolution,
        quality=quality,
        n=n,
        reference_files=[name for name, _data in uploads],
    )
    try:
        generation_id = await service.submit(user["id"], req, uploads)
    except QuotaExceeded:
        raise HTTPException(status_code=429, detail="daily quota exceeded")
    except UserUnavailable:
        raise HTTPException(status_code=403, detail="user not available")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"id": generation_id, "status": "queued"}


@api_router.get("")
def list_generations(
    request: Request,
    limit: int = 20,
    before: int | None = None,
    cursor: str | None = None,
    user: dict = Depends(auth.get_current_user),
):
    try:
        items, next_cursor = _service(request).list_generations(
            user["id"], limit, before, cursor
        )
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid cursor")
    return {"items": items, "next_cursor": next_cursor}


@api_router.get("/quota")
def get_quota(
    request: Request,
    user: dict = Depends(auth.get_current_user),
):
    service = _service(request)
    rows = db.query(
        service.db_path,
        "SELECT daily_image_limit FROM users WHERE id = ?",
        (user["id"],),
    )
    if not rows:
        raise HTTPException(status_code=404, detail="user not found")
    daily_limit = int(rows[0][0])
    used_rows = db.query(
        service.db_path,
        "SELECT images FROM usage WHERE user_id = ? AND day = ?",
        (user["id"], db.usage_day()),
    )
    used_today = int(used_rows[0][0]) if used_rows else 0
    return {
        "daily_limit": daily_limit,
        "used_today": used_today,
        "remaining_today": max(0, daily_limit - used_today),
    }


@api_router.get("/{generation_id}")
def get_generation(
    generation_id: str,
    request: Request,
    user: dict = Depends(auth.get_current_user),
):
    _service_obj, generation = _detail(request, generation_id)
    _access(generation, user)
    return generation


@api_router.post("/{generation_id}/cancel")
async def cancel_generation(
    generation_id: str,
    request: Request,
    user: dict = Depends(auth.get_current_user),
):
    """Cancel a queued/running generation and refund the pre-deducted quota."""
    if not auth.csrf_ok(request):
        raise HTTPException(status_code=403, detail="csrf_failed")
    service, generation = _detail(request, generation_id)
    _access(generation, user)
    if generation["status"] not in ("queued", "running"):
        raise HTTPException(status_code=409, detail="generation not active")
    if not await service.cancel_generation(generation_id):
        raise HTTPException(status_code=409, detail="generation not active")
    return {"ok": True, "status": "failed"}


@api_router.delete("/{generation_id}")
def delete_generation(
    generation_id: str,
    request: Request,
    user: dict = Depends(auth.get_current_user),
):
    if not auth.csrf_ok(request):
        raise HTTPException(status_code=403, detail="csrf_failed")
    service, generation = _detail(request, generation_id)
    _access(generation, user)
    if generation["status"] in ("queued", "running"):
        raise HTTPException(status_code=409, detail="generation still running")
    saved = db.query(
        service.db_path,
        "SELECT 1 FROM creations WHERE generation_id = ? LIMIT 1",
        (generation_id,),
    )
    if saved:
        raise HTTPException(status_code=409, detail="generation already saved")
    service.delete_generation(generation)
    return {"ok": True}


@media_router.get("/{generation_id}/{index}")
def generation_media(
    generation_id: str,
    index: int,
    request: Request,
    user: dict = Depends(auth.get_current_user),
):
    return _media(request, generation_id, index, user, thumb=False)


@media_router.get("/{generation_id}/{index}/thumb")
def generation_thumb(
    generation_id: str,
    index: int,
    request: Request,
    user: dict = Depends(auth.get_current_user),
):
    return _media(request, generation_id, index, user, thumb=True)


def _media(request, generation_id, index, user, thumb):
    service, generation = _detail(request, generation_id)
    _access(generation, user)
    path = service.generation_file(generation_id, index, thumb=thumb)
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="image not found")
    media_type = "image/webp" if thumb else "image/png"
    return FileResponse(path, media_type=media_type)
