"""StudyLoop API application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app import __version__
from app.api.agent import router as agent_router
from app.api.conversations import router as conversations_router
from app.api.health import router as health_router
from app.api.meta import router as meta_router
from app.api.notebooks import router as notebooks_router
from app.api.study import router as study_router
from app.config import Settings, get_settings
from app.db import Database
from app.errors import ServiceError
from app.providers.factory import build_provider


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI app. Tests pass explicit settings; the module-level
    ``app`` reads the environment / repo-root ``.env``."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        provider = build_provider(settings)
        db = Database(settings.database_url)
        await db.open()
        app.state.db = db
        app.state.provider = provider
        try:
            yield
        finally:
            await db.close()
            await provider.aclose()

    app = FastAPI(title="StudyLoop API", version=__version__, lifespan=lifespan)
    app.state.settings = settings

    @app.exception_handler(ServiceError)
    async def service_error_handler(_request: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})

    app.include_router(health_router)
    app.include_router(meta_router)
    app.include_router(notebooks_router)
    app.include_router(conversations_router)
    app.include_router(study_router)
    app.include_router(agent_router)
    return app


app = create_app()
