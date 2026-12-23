"""Single-user demo security: stateless HMAC bearer tokens and in-memory rate
limits for the public demo deployment.

The single subject is always ``demo``. Tokens are signed with
``SESSION_SECRET`` when set, otherwise a key derived from ``DEMO_ACCESS_CODE``
so rotating the access code revokes every existing session. No cookie is read
by the API: the web app forwards the token as ``Authorization: Bearer``.
"""
