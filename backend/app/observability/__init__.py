"""Observability primitives for the M3 demo: request context, structured logs,
best-effort event persistence, provider metering, daily spend caps, and the
``/api/observability/summary`` aggregate.

Nothing here holds secrets: logs and stored error messages are redacted and
bounded before they leave the process.
"""
