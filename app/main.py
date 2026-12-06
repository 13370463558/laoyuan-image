from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app import auth, db
from app.config import DATA_DIR

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(db_path=None):
    database_path = Path(db_path) if db_path is not None else DATA_DIR / "app.db"

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        db.init_db(database_path)
        yield

    application = FastAPI(title="Laoyuan Image", lifespan=lifespan)
    application.state.db_path = database_path
    application.state.rate_limiter = auth.LoginRateLimiter()

    @application.get("/healthz")
    def healthz():
        return {"status": "ok", "mcp": "unknown"}

    application.include_router(auth.router)
    application.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return application


app = create_app()
