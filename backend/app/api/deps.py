"""Shared FastAPI dependencies."""

from fastapi import Request

from app.config import Settings
from app.db import Database
from app.providers.base import Provider


def get_database(request: Request) -> Database:
    """Return the database handle created by the app lifespan."""
    return request.app.state.db


def get_app_settings(request: Request) -> Settings:
    """Return the settings object created for this app."""
    return request.app.state.settings


def get_provider(request: Request) -> Provider:
    """Return the provider adapter created by the app lifespan."""
    return request.app.state.provider
