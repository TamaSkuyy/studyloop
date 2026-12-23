"""StudyLoop API application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import __version__
from app.api.agent import router as agent_router
from app.api.auth import router as auth_router
from app.api.conversations import router as conversations_router
from app.api.health import router as health_router
from app.api.meta import router as meta_router
from app.api.notebooks import router as notebooks_router
from app.api.observability import router as observability_router
from app.api.study import router as study_router
from app.config import Settings, get_settings
from app.db import Database
from app.observability.logging import configure_logging
from app.observability.metering import MeteredProvider
from app.providers.factory import build_provider
from app.security.middleware import M3Middleware, route_templates_from_app
from app.security.tokens import validate_auth_configuration


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI app. Tests pass explicit settings; the module-level
    ``app`` reads the environment / repo-root ``.env``."""
    settings = settings or get_settings()
    # Fail closed: auth enabled without an access code must never boot.
    if settings.auth_enabled:
        validate_auth_configuration(settings)
    configure_logging(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        provider = MeteredProvider(build_provider(settings), settings)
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

    app.include_router(health_router)
    app.include_router(meta_router)
    app.include_router(auth_router)
    app.include_router(observability_router)
    app.include_router(notebooks_router)
    app.include_router(conversations_router)
    app.include_router(study_router)
    app.include_router(agent_router)

    # One outer middleware owns request context, auth, rate/spend limits,
    # JSON error rendering (ServiceError and unhandled 500s), request_events
    # recording, and the structured http_request/app_error log lines.
    app.add_middleware(
        M3Middleware,
        settings=settings,
        route_templates=route_templates_from_app(app),
    )
    return app


app = create_app()
