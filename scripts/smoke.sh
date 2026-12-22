#!/usr/bin/env bash
set -euo pipefail

API_URL="http://127.0.0.1:${API_PORT:-8100}"
WEB_URL="http://127.0.0.1:${WEB_PORT:-3100}"

fail() {
  printf 'FAIL: %s\n' "$1" >&2
  exit 1
}

pass() {
  printf 'ok  %s\n' "$1"
}

live="$(curl -fsS --max-time 5 "$API_URL/api/health/live")" ||
  fail "GET $API_URL/api/health/live"
[[ "$live" == *'"status":"ok"'* ]] || fail "unexpected /api/health/live body: $live"
pass "API live: $live"

health="$(curl -fsS --max-time 5 "$API_URL/api/health")" ||
  fail "GET $API_URL/api/health"
[[ "$health" == *'"status":"ok"'* && "$health" == *'"database":"ok"'* ]] ||
  fail "unexpected /api/health body: $health"
pass "API ready: $health"

meta="$(curl -fsS --max-time 5 "$API_URL/api/meta")" ||
  fail "GET $API_URL/api/meta"
[[ "$meta" == *'"prompt_version":"m1-grounded-v1"'* && "$meta" == *'"provider":'* ]] ||
  fail "unexpected /api/meta body: $meta"
pass "API meta: prompt_version=m1-grounded-v1 and provider metadata present"

notebooks="$(curl -fsS --max-time 5 "$API_URL/api/notebooks")" ||
  fail "GET $API_URL/api/notebooks"
[[ "$notebooks" == *'"notebooks":'* ]] ||
  fail "unexpected /api/notebooks body: $notebooks"
pass "API notebook list responds"

page="$(curl -fsS --max-time 5 "$WEB_URL/")" || fail "GET $WEB_URL/"
for needle in "StudyLoop" "Grounded Retrieval Workspace" "New Notebook" "Your Notebooks"; do
  [[ "$page" == *"$needle"* ]] || fail "web page missing expected text: $needle"
done
pass "Web page: StudyLoop library rendered"
