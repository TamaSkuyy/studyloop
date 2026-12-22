"""Notebook and source queries shared by API routes and evals."""

from __future__ import annotations

from uuid import UUID

from psycopg import AsyncConnection

from app.errors import NotFoundError
from app.serializers import notebook_summary, source_dict

_NOTEBOOK_SUMMARY_SQL = """
SELECT n.id,
       n.title,
       n.created_at,
       n.updated_at,
       COUNT(s.id) AS source_count,
       COUNT(s.id) FILTER (WHERE s.status = 'ready') AS ready_source_count
FROM notebooks n
LEFT JOIN sources s ON s.notebook_id = n.id
%s
GROUP BY n.id
ORDER BY n.updated_at DESC, n.id ASC
"""

_SOURCES_SQL = """
SELECT s.id,
       s.notebook_id,
       s.kind,
       s.title,
       s.origin,
       s.status,
       s.error,
       COALESCE((s.metadata->>'chunk_count')::int, 0) AS chunk_count,
       s.created_at,
       s.updated_at
FROM sources s
WHERE s.notebook_id = %s
ORDER BY s.created_at ASC, s.id ASC
"""


def as_uuid(value: str | UUID) -> UUID:
    if isinstance(value, UUID):
        return value
    return UUID(str(value))


async def list_notebooks(conn: AsyncConnection) -> list[dict[str, object]]:
    cursor = await conn.execute(_NOTEBOOK_SUMMARY_SQL % "")
    return [notebook_summary(row) for row in await cursor.fetchall()]


async def fetch_notebook_summary(
    conn: AsyncConnection, notebook_id: str | UUID
) -> dict[str, object] | None:
    cursor = await conn.execute(
        _NOTEBOOK_SUMMARY_SQL % "WHERE n.id = %s",
        (as_uuid(notebook_id),),
    )
    row = await cursor.fetchone()
    return notebook_summary(row) if row else None


async def create_notebook(conn: AsyncConnection, title: str) -> dict[str, object]:
    async with conn.transaction():
        cursor = await conn.execute(
            "INSERT INTO notebooks (title) VALUES (%s) RETURNING id",
            (title,),
        )
        row = await cursor.fetchone()
        summary = await fetch_notebook_summary(conn, row["id"])
    assert summary is not None
    return summary


async def ensure_notebook(conn: AsyncConnection, notebook_id: str | UUID) -> UUID:
    notebook_uuid = as_uuid(notebook_id)
    cursor = await conn.execute("SELECT id FROM notebooks WHERE id = %s", (notebook_uuid,))
    row = await cursor.fetchone()
    if row is None:
        raise NotFoundError("Notebook not found.")
    return notebook_uuid


async def get_notebook(conn: AsyncConnection, notebook_id: str | UUID) -> dict[str, object]:
    summary = await fetch_notebook_summary(conn, notebook_id)
    if summary is None:
        raise NotFoundError("Notebook not found.")
    cursor = await conn.execute(_SOURCES_SQL, (as_uuid(notebook_id),))
    sources = [source_dict(row) for row in await cursor.fetchall()]
    return {**summary, "sources": sources}
