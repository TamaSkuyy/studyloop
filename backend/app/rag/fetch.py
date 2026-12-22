"""Safe URL fetching for URL sources.

Validation blocks non-public targets before any connection is made and is
repeated for every redirect hop. The HTTP client follows no redirects on its
own, refuses non-text content types, and caps the response at 1 MB.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

from app.rag.text import extract_html, first_heading, normalize_text

MAX_URL_CHARS = 2048
MAX_FETCH_BYTES = 1_000_000
MAX_REDIRECTS = 3
FETCH_TIMEOUT = 10.0
USER_AGENT = "StudyLoop/0.2 (+local study workspace)"
ACCEPT_HEADER = "text/markdown, text/plain;q=0.9, text/html;q=0.8"
ALLOWED_CONTENT_TYPES = frozenset(
    {"text/markdown", "text/plain", "text/html", "application/xhtml+xml"}
)
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})

Resolver = Callable[[str, int], Awaitable[list[tuple]]]


class UrlValidationError(ValueError):
    """The URL is malformed or targets a non-public address."""


class FetchError(RuntimeError):
    """The URL could not be fetched or did not yield usable text."""


async def _default_resolver(host: str, port: int) -> list[tuple]:
    loop = asyncio.get_running_loop()
    return await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)


def _is_disallowed_hostname(host: str) -> bool:
    lowered = host.lower().rstrip(".")
    return (
        lowered == "localhost"
        or lowered.endswith(".localhost")
        or lowered.endswith(".local")
        or lowered.endswith(".internal")
        or lowered.endswith(".home.arpa")
    )


def _validate_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    if not ip.is_global:
        raise UrlValidationError("URL resolves to a non-public address.")


async def validate_public_url(url: str, *, resolver: Resolver | None = None) -> str:
    """Validate an absolute http(s) URL and return it without its fragment."""
    cleaned = url.strip()
    if not cleaned:
        raise UrlValidationError("URL is empty.")
    if len(cleaned) > MAX_URL_CHARS:
        raise UrlValidationError("URL is too long.")
    parts = urlsplit(cleaned)
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        raise UrlValidationError("Only http and https URLs are supported.")
    if parts.username is not None or parts.password is not None:
        raise UrlValidationError("URLs with credentials are not supported.")
    host = parts.hostname
    if not host:
        raise UrlValidationError("URL must include a host.")
    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise UrlValidationError("URL has an invalid port.") from exc

    if _is_disallowed_hostname(host):
        raise UrlValidationError("URL host is not allowed.")
    literal: ipaddress.IPv4Address | ipaddress.IPv6Address | None
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        _validate_ip(literal)
    else:
        if "." not in host:
            raise UrlValidationError("URL host must be a public domain name.")
        resolve = resolver or _default_resolver
        try:
            infos = await resolve(host, port)
        except (OSError, UnicodeError) as exc:
            raise UrlValidationError("URL host could not be resolved.") from exc
        except Exception as exc:
            raise UrlValidationError("URL host could not be resolved.") from exc
        if not infos:
            raise UrlValidationError("URL host could not be resolved.")
        for info in infos:
            try:
                address = info[4][0] if isinstance(info, tuple) and len(info) >= 5 else str(info)
                resolved = ipaddress.ip_address(str(address).split("%")[0])
            except (IndexError, TypeError, ValueError) as exc:
                raise UrlValidationError("URL resolves to an invalid address.") from exc
            _validate_ip(resolved)

    return parts._replace(fragment="").geturl()


@dataclass(frozen=True, slots=True)
class FetchResult:
    text: str
    title: str | None
    final_url: str
    content_type: str
    format: str
    sha256: str


async def fetch_url(
    url: str,
    *,
    client: httpx.AsyncClient | None = None,
    resolver: Resolver | None = None,
    max_redirects: int = MAX_REDIRECTS,
    max_bytes: int = MAX_FETCH_BYTES,
) -> FetchResult:
    """Fetch a public URL and extract text/title safely."""
    current = await validate_public_url(url, resolver=resolver)
    owns_client = client is None
    http_client = client or httpx.AsyncClient(
        timeout=httpx.Timeout(FETCH_TIMEOUT),
        follow_redirects=False,
        headers={"User-Agent": USER_AGENT},
    )
    content_type = ""
    decoded = ""
    final_url = current
    try:
        for hop in range(max_redirects + 1):
            try:
                request = http_client.build_request(
                    "GET", current, headers={"Accept": ACCEPT_HEADER}
                )
                response = await http_client.send(request, stream=True, follow_redirects=False)
            except httpx.TimeoutException as exc:
                raise FetchError("URL fetch timed out.") from exc
            except httpx.HTTPError as exc:
                raise FetchError(f"URL fetch failed ({type(exc).__name__}).") from exc
            try:
                if response.status_code in REDIRECT_STATUSES:
                    location = response.headers.get("location")
                    if not location:
                        raise FetchError("URL redirected without a Location header.")
                    if hop >= max_redirects:
                        raise FetchError("URL redirected too many times.")
                    next_url = urljoin(current, location)
                    current = await validate_public_url(next_url, resolver=resolver)
                    continue
                if response.status_code >= 400:
                    raise FetchError(f"URL returned HTTP {response.status_code}.")
                content_type = (
                    (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
                )
                if content_type not in ALLOWED_CONTENT_TYPES:
                    raise FetchError("URL did not return a supported text content type.")
                raw = bytearray()
                async for part in response.aiter_bytes():
                    raw.extend(part)
                    if len(raw) > max_bytes:
                        raise FetchError("URL content exceeds the 1 MB limit.")
                charset = getattr(response, "charset_encoding", None) or "utf-8"
                try:
                    decoded = bytes(raw).decode(charset)
                except (LookupError, UnicodeDecodeError):
                    decoded = bytes(raw).decode("utf-8", errors="replace")
                final_url = current
                break
            finally:
                await response.aclose()
        else:
            raise FetchError("URL redirected too many times.")
    finally:
        if owns_client:
            await http_client.aclose()

    if content_type in {"text/html", "application/xhtml+xml"}:
        body, html_title = extract_html(decoded)
        title = html_title or first_heading(body)
        fmt = "markdown"
    else:
        body = normalize_text(decoded)
        title = first_heading(body)
        fmt = "markdown" if content_type == "text/markdown" else "text"
    if not body:
        raise FetchError("URL returned no readable text.")
    return FetchResult(
        text=body,
        title=title,
        final_url=final_url,
        content_type=content_type,
        format=fmt,
        sha256=hashlib.sha256(body.encode("utf-8")).hexdigest(),
    )
