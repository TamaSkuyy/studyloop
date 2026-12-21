"""StudyLoop API application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import __version__
from app.api.health import router as health_router
from app.config import Settings, get_settings
from app.db import Database


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI app. Tests pass explicit settings; the module-level
    ``app`` reads the environment / repo-root ``.env``."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = Database(settings.database_url)
        await db.open()
        app.state.db = db
        try:
            yield
        finally:
            await db.close()

    app = FastAPI(title="StudyLoop API", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.include_router(health_router)
    return app


app = create_app()
