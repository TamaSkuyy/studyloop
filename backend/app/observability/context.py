"""Request-scoped context variables set by the M3 middleware.

The middleware fills these in before the app handles a request so provider
metering can attach the request id, route template, and notebook id to each
``provider_calls`` row without threading them through every service call.
"""

from __future__ import annotations

from contextvars import ContextVar

request_id_var: ContextVar[str | None] = ContextVar("studyloop_request_id", default=None)
endpoint_var: ContextVar[str | None] = ContextVar("studyloop_endpoint", default=None)
notebook_id_var: ContextVar[str | None] = ContextVar("studyloop_notebook_id", default=None)


def current_request_id() -> str | None:
    """Return the current request id, or None outside an HTTP request."""
    return request_id_var.get()


def current_endpoint() -> str | None:
    """Return the current route template, or None outside an HTTP request."""
    return endpoint_var.get()


def current_notebook_id() -> str | None:
    """Return the notebook id parsed from the request path, if any."""
    return notebook_id_var.get()
