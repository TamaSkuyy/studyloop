"""Shared FastAPI dependencies."""

from fastapi import Request

from app.db import Database


def get_database(request: Request) -> Database:
    """Return the database handle created by the app lifespan."""
    return request.app.state.db
