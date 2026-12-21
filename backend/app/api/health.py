"""Health endpoints: liveness and readiness."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response, status

from app import __version__
from app.api.deps import get_database
from app.db import Database

router = APIRouter(prefix="/api/health", tags=["health"])

DatabaseDep = Annotated[Database, Depends(get_database)]


@router.get("/live")
async def live() -> dict[str, str]:
    """Liveness: the process is up. Does not touch the database."""
    return {"status": "ok"}


@router.get("")
async def health(response: Response, db: DatabaseDep) -> dict[str, Any]:
    """Readiness: report the API version and whether the database answers."""
    db_ok = await db.ping()
    if not db_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": "ok" if db_ok else "degraded",
        "version": __version__,
        "checks": {"database": "ok" if db_ok else "error"},
    }
