#!/usr/bin/env bash
set -euo pipefail

API_URL="http://127.0.0.1:${API_PORT:-8100}"
WEB_URL="http://127.0.0.1:${WEB_PORT:-3100}"
ACCESS_CODE="${DEMO_ACCESS_CODE:-studyloop-demo}"

fail() {
  printf 'FAIL: %s\n' "$1" >&2
  exit 1
}

pass() {
  printf 'ok  %s\n' "$1"
}

json_get() {
  python3 -c 'import json, sys; data = json.load(sys.stdin)
for key in sys.argv[1].split("."):
    data = data[key]
print(data if not isinstance(data, bool) else str(data).lower())' "$1"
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
[[ "$meta" == *'"prompt_version":"m1-grounded-v1"'* && "$meta" == *'"provider":'* &&
  "$meta" == *'"auth":{"enabled":'* ]] ||
  fail "unexpected /api/meta body: $meta"
pass "API meta: prompt_version, provider metadata, and auth state present"

session="$(curl -fsS --max-time 5 "$API_URL/api/auth/session")" ||
  fail "GET $API_URL/api/auth/session"
auth_enabled="$(printf '%s' "$session" | json_get auth_enabled)" ||
  fail "unexpected /api/auth/session body: $session"

if [[ "$auth_enabled" == "true" ]]; then
  session_authed="$(printf '%s' "$session" | json_get authenticated)"
  [[ "$session_authed" == "false" ]] ||
    fail "anonymous session must not be authenticated: $session"
  pass "Auth enabled: anonymous session is unauthenticated"

  anon_status="$(curl -s -o /tmp/studyloop-smoke-anon.json -w '%{http_code}' --max-time 5 \
    "$API_URL/api/notebooks")"
  anon_body="$(cat /tmp/studyloop-smoke-anon.json)"
  [[ "$anon_status" == "401" && "$anon_body" == *'"detail":"Authentication required."'* ]] ||
    fail "expected 401 Authentication required for anonymous notebook list, got $anon_status: $anon_body"
  pass "Auth enforced: anonymous notebook list returns 401"

  wrong_status="$(curl -s -o /tmp/studyloop-smoke-wrong.json -w '%{http_code}' --max-time 5 \
    -X POST "$API_URL/api/auth/login" -H 'Content-Type: application/json' \
    -d '{"access_code":"not-the-code"}')"
  wrong_body="$(cat /tmp/studyloop-smoke-wrong.json)"
  if [[ "$wrong_status" == "401" && "$wrong_body" == *'"detail":"Invalid access code."'* ]]; then
    pass "Auth login rejects a wrong access code"
  elif [[ "$wrong_status" == "429" ]]; then
    pass "Auth login rate limit is already active (wrong-code probe got 429)"
  else
    fail "expected 401 Invalid access code for a wrong code, got $wrong_status: $wrong_body"
  fi

  login="$(curl -sS --max-time 5 -X POST "$API_URL/api/auth/login" \
    -H 'Content-Type: application/json' \
    -d "{\"access_code\":\"$ACCESS_CODE\"}")" ||
    fail "POST $API_URL/api/auth/login"
  token="$(printf '%s' "$login" | json_get token 2>/dev/null)" ||
    fail "login failed (is DEMO_ACCESS_CODE the same as the stack's?): $login"
  [[ -n "$token" ]] || fail "login did not return a token: $login"
  pass "Auth login issues a bearer token"

  notebooks="$(curl -fsS --max-time 5 -H "Authorization: Bearer $token" \
    "$API_URL/api/notebooks")" || fail "GET $API_URL/api/notebooks with bearer"
  [[ "$notebooks" == *'"notebooks":'* ]] ||
    fail "unexpected /api/notebooks body: $notebooks"
  pass "API notebook list responds with a valid bearer token"

  summary="$(curl -fsS --max-time 5 -H "Authorization: Bearer $token" \
    "$API_URL/api/observability/summary?hours=24")" || fail "GET observability summary"
  for needle in '"requests":' '"provider_usage":' '"today":' '"limits":'; do
    [[ "$summary" == *"$needle"* ]] || fail "observability summary missing: $needle"
  done
  pass "Observability summary responds with usage, limits, and requests"

  root_headers="$(curl -sI --max-time 5 "$WEB_URL/")" || fail "HEAD $WEB_URL/"
  root_status="$(printf '%s' "$root_headers" | head -1 | awk '{print $2}')"
  root_location="$(printf '%s' "$root_headers" | awk 'BEGIN{IGNORECASE=1} /^location:/{print $2}' | tr -d '\r')"
  [[ "$root_status" == "307" || "$root_status" == "302" || "$root_status" == "303" ]] ||
    fail "unauthenticated / should redirect to /login, got status $root_status"
  [[ "$root_location" == *"/login?next=%2F"* || "$root_location" == *"/login?next=/"* ]] ||
    fail "unexpected login redirect location: $root_location"
  pass "Web root redirects unauthenticated visitors to /login"

  obs_headers="$(curl -sI --max-time 5 "$WEB_URL/observability")" || fail "HEAD $WEB_URL/observability"
  obs_location="$(printf '%s' "$obs_headers" | awk 'BEGIN{IGNORECASE=1} /^location:/{print $2}' | tr -d '\r')"
  [[ "$obs_location" == *"/login?next="* ]] ||
    fail "unauthenticated /observability should redirect to /login, got: $obs_location"
  pass "Web observability page redirects unauthenticated visitors to /login"

  login_page="$(curl -fsS --max-time 5 "$WEB_URL/login")" || fail "GET $WEB_URL/login"
  for needle in "Sign in" "StudyLoop" 'name="access_code"' "Enter access code" "Open the library"; do
    [[ "$login_page" == *"$needle"* ]] || fail "login page missing expected text: $needle"
  done
  [[ "$login_page" != *"$ACCESS_CODE"* ]] || fail "login page must not echo the access code"
  pass "Web login page renders and does not echo the access code"
else
  pass "Auth disabled by configuration"

  notebooks="$(curl -fsS --max-time 5 "$API_URL/api/notebooks")" ||
    fail "GET $API_URL/api/notebooks"
  [[ "$notebooks" == *'"notebooks":'* ]] ||
    fail "unexpected /api/notebooks body: $notebooks"
  pass "API notebook list responds without auth"

  page="$(curl -fsS --max-time 5 "$WEB_URL/")" || fail "GET $WEB_URL/"
  for needle in "StudyLoop" "The Grounded Study Loop" "New Notebook" "Your Notebooks"; do
    [[ "$page" == *"$needle"* ]] || fail "web page missing expected text: $needle"
  done
  pass "Web page: StudyLoop library rendered"
fi
