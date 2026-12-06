import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app import admin, auth, config, creations, db, gallery, generation, users
from app.config import DATA_DIR

STATIC_DIR = Path(__file__).resolve().parent / "static"

logger = logging.getLogger(__name__)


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

    @application.get("/healthz")
    def healthz():
        return {"status": "ok", "mcp": "unknown"}

    application.include_router(auth.router)
    application.include_router(admin.router)
    application.include_router(generation.api_router)
    application.include_router(generation.media_router)
    application.include_router(creations.api_router)
    application.include_router(creations.media_router)
    application.include_router(gallery.api_router)
    application.include_router(gallery.media_router)
    application.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return application


app = create_app()
