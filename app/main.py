import asyncio
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import admin, auth, config, creations, db, gallery, generation, users
from app.config import DATA_DIR

STATIC_DIR = Path(__file__).resolve().parent / "static"

logger = logging.getLogger(__name__)

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; "
        "img-src 'self' data: blob:; frame-ancestors 'none'"
    ),
}

# The login endpoint must stay reachable without a session or CSRF token.
API_PUBLIC_PATHS = frozenset({"/api/auth/login"})
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
MCP_HEALTH_TTL_SECONDS = 30.0
MCP_HEALTH_TIMEOUT_SECONDS = 3.0


def _json_error(status_code: int, detail: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"detail": detail},
        headers=SECURITY_HEADERS,
    )


def _mcp_cache_fresh(cache: dict) -> bool:
    checked_at = cache.get("checked_at", 0.0)
    return bool(checked_at) and (
        time.monotonic() - checked_at < MCP_HEALTH_TTL_SECONDS
    )


async def _probe_mcp(application: FastAPI) -> str:
    """Return ``ok`` when the configured MCP endpoint answers ``initialize``.

    Results are cached on the app state for ``MCP_HEALTH_TTL_SECONDS`` so the
    unauthenticated health endpoint cannot be used to hammer the upstream. A
    lock keeps a cache-expiry stampede down to one probe: concurrent callers
    re-check the cache after acquiring it and reuse the fresh result.
    """
    cache = application.state.mcp_health
    if _mcp_cache_fresh(cache):
        return cache.get("status", "unknown")

    async with application.state.mcp_health_lock:
        if _mcp_cache_fresh(cache):
            return cache.get("status", "unknown")

        factory = getattr(application.state, "mcp_factory", None)
        settings = getattr(application.state, "config", None) or config.DEFAULTS
        client = None
        status = "disconnected"
        try:
            client = (
                factory() if factory is not None else generation.default_mcp_client(settings)
            )
            connect = getattr(client, "connect", None)
            if connect is None:
                # Injected test doubles without a handshake are considered reachable.
                status = "ok"
            else:
                await asyncio.wait_for(
                    connect(), timeout=MCP_HEALTH_TIMEOUT_SECONDS
                )
                status = "ok"
        except Exception:
            status = "disconnected"
        finally:
            if client is not None:
                close = getattr(client, "aclose", None)
                if close is not None:
                    try:
                        await close()
                    except Exception:
                        pass
        cache["status"] = status
        cache["checked_at"] = time.monotonic()
        return status


def create_app(db_path=None, mcp_factory=None):
    database_path = Path(db_path) if db_path is not None else DATA_DIR / "app.db"

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        db.init_db(database_path)
        credential = users.bootstrap_admin(
            database_path.parent, database_path
        )
        if not credential.exists:
            logger.warning(
                "admin bootstrap complete; credentials written to %s",
                credential.path,
            )
        settings = config.load_config(database_path.parent / "config.json")
        application.state.config = settings
        service = generation.GenerationService(
            database_path,
            database_path.parent,
            settings,
            mcp_factory=application.state.mcp_factory,
        )
        application.state.generation_service = service
        await service.start()
        cleanup_task = asyncio.create_task(
            creations.cleanup_loop(database_path, database_path.parent)
        )
        try:
            yield
        finally:
            cleanup_task.cancel()
            await asyncio.gather(cleanup_task, return_exceptions=True)
            await service.stop()

    application = FastAPI(title="Laoyuan Image", lifespan=lifespan)
    application.state.db_path = database_path
    application.state.rate_limiter = auth.LoginRateLimiter()
    application.state.mcp_factory = mcp_factory
    application.state.mcp_health = {"checked_at": 0.0, "status": "unknown"}
    application.state.mcp_health_lock = asyncio.Lock()

    @application.middleware("http")
    async def security_middleware(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/") and path not in API_PUBLIC_PATHS:
            try:
                user = auth.get_current_user(request)
                auth.ensure_password_changed(user, path)
            except HTTPException as exc:
                return _json_error(exc.status_code, exc.detail)
            if request.method in MUTATING_METHODS and not auth.csrf_ok(request):
                return _json_error(403, "csrf_failed")
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        return response

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        logger.error(
            "unhandled error on %s %s (%s)",
            request.method,
            request.url.path,
            type(exc).__name__,
        )
        return _json_error(500, "internal server error")

    @application.get("/healthz")
    async def healthz():
        mcp_status = await _probe_mcp(application)
        return {"status": "ok", "mcp": mcp_status}

    # The SPA shell lives at the root and references /app.js and /style.css
    # directly, so serve those at the top level. The /static mount below stays
    # under its own prefix and never shadows /api routes.
    @application.get("/", include_in_schema=False)
    async def index_page():
        return FileResponse(
            STATIC_DIR / "index.html",
            media_type="text/html",
            headers={"Cache-Control": "no-cache"},
        )

    @application.get("/app.js", include_in_schema=False)
    async def app_script():
        return FileResponse(
            STATIC_DIR / "app.js",
            media_type="text/javascript",
            headers={"Cache-Control": "no-cache"},
        )

    @application.get("/style.css", include_in_schema=False)
    async def app_style():
        return FileResponse(
            STATIC_DIR / "style.css",
            media_type="text/css",
            headers={"Cache-Control": "no-cache"},
        )

    application.include_router(auth.router)
    application.include_router(admin.router)
    application.include_router(generation.api_router)
    application.include_router(generation.models_router)
    application.include_router(generation.media_router)
    application.include_router(creations.api_router)
    application.include_router(creations.media_router)
    application.include_router(gallery.api_router)
    application.include_router(gallery.media_router)
    application.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return application


app = create_app()
