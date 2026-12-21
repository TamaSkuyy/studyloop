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

page="$(curl -fsS --max-time 5 "$WEB_URL/")" || fail "GET $WEB_URL/"
for needle in "StudyLoop" "M0 · Foundation" "All systems nominal" "Connected"; do
  [[ "$page" == *"$needle"* ]] || fail "web page missing expected text: $needle"
done
pass "Web page: StudyLoop rendered with healthy stack status"
