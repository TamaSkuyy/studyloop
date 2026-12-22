"""DB-backed checks for the baseline schema and migration runner.

Run against the Compose database with ``make test-integration``. Skipped in the
offline unit suite (which never requires a database).
"""

import os

import psycopg
import pytest

from app.migrate import migrate

DATABASE_URL = os.environ.get("STUDYLOOP_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DATABASE_URL, reason="STUDYLOOP_TEST_DATABASE_URL is not set"),
]


@pytest.fixture(scope="module", autouse=True)
def _apply_migrations() -> None:
    assert DATABASE_URL
    migrate(DATABASE_URL)


def test_migration_was_recorded() -> None:
    assert DATABASE_URL
    with psycopg.connect(DATABASE_URL) as conn:
        rows = conn.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
        versions = [row[0] for row in rows]
        assert "0001_init" in versions
        assert "0002_retrieval_chat" in versions
        assert "0003_optional_source_origin" in versions
        assert "0004_message_sequence" in versions


def test_vector_extension_and_tables_exist() -> None:
    assert DATABASE_URL
    with psycopg.connect(DATABASE_URL) as conn:
        extension = conn.execute(
            "SELECT extname FROM pg_extension WHERE extname = 'vector'"
        ).fetchone()
        assert extension is not None

        for table in (
            "notebooks",
            "sources",
            "chunks",
            "chunk_embeddings",
            "conversations",
            "messages",
            "retrieval_runs",
        ):
            found = conn.execute("SELECT to_regclass(%s)", (f"public.{table}",)).fetchone()
            assert found is not None and found[0] is not None, f"missing table {table}"


def test_chunk_round_trip_uses_generated_tsv_and_vector() -> None:
    assert DATABASE_URL
    with psycopg.connect(DATABASE_URL) as conn:
        try:
            notebook_id = conn.execute(
                "INSERT INTO notebooks (title) VALUES (%s) RETURNING id",
                ("integration notebook",),
            ).fetchone()[0]
            source_id = conn.execute(
                """
                INSERT INTO sources (notebook_id, kind, title, origin, status)
                VALUES (%s, 'txt', 'Integration source', 'test.txt', 'ready')
                RETURNING id
                """,
                (notebook_id,),
            ).fetchone()[0]
            chunk_id, tsv = conn.execute(
                """
                INSERT INTO chunks (source_id, notebook_id, ordinal, text, heading)
                VALUES (%s, %s, 0, %s, %s)
                RETURNING id, tsv::text
                """,
                (
                    source_id,
                    notebook_id,
                    "Spaced repetition beats cramming.",
                    "Review",
                ),
            ).fetchone()
            assert "repetition" in tsv

            conn.execute(
                """
                INSERT INTO chunk_embeddings (chunk_id, model, dimensions, embedding)
                VALUES (%s, 'test-embedding', 3, %s::vector)
                """,
                (chunk_id, "[1,2,3]"),
            )
            stored = conn.execute(
                "SELECT embedding::text FROM chunk_embeddings WHERE chunk_id = %s",
                (chunk_id,),
            ).fetchone()[0]
            assert stored == "[1,2,3]"

            # Delete the notebook: cascades must remove sources, chunks, embeddings.
            conn.execute("DELETE FROM notebooks WHERE id = %s", (notebook_id,))
            counts = conn.execute(
                """
                SELECT
                    (SELECT count(*) FROM sources WHERE notebook_id = %s),
                    (SELECT count(*) FROM chunks WHERE notebook_id = %s),
                    (SELECT count(*) FROM chunk_embeddings WHERE chunk_id = %s)
                """,
                (notebook_id, notebook_id, chunk_id),
            ).fetchone()
            assert counts == (0, 0, 0)
        finally:
            conn.rollback()
