#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../backend"

export STUDYLOOP_TEST_DATABASE_URL="${STUDYLOOP_TEST_DATABASE_URL:-postgresql://${POSTGRES_USER:-studyloop}:${POSTGRES_PASSWORD:-studyloop-dev}@127.0.0.1:${POSTGRES_PORT:-5433}/${POSTGRES_DB:-studyloop}}"

exec uv run pytest -m integration -q
