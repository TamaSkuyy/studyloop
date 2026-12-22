import asyncio

import httpx
import pytest

from app.rag.fetch import FetchError, UrlValidationError, fetch_url, validate_public_url


async def public_resolver(host: str, port: int) -> list[tuple]:
    return [(2, 1, 6, "", ("93.184.216.34", port))]


def _run_fetch(handler, **kwargs):
    async def run():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await fetch_url(
                "https://example.com/x",
                client=client,
                resolver=public_resolver,
                **kwargs,
            )

    return asyncio.run(run())


def test_validate_public_url_accepts_public_host_and_strips_fragment() -> None:
    url = asyncio.run(
        validate_public_url("https://example.com/a?b=1#frag", resolver=public_resolver)
    )
    assert url == "https://example.com/a?b=1"


@pytest.mark.parametrize(
    "url",
    [
        "",
        "ftp://example.com/file",
        "http://localhost/admin",
        "http://127.0.0.1/admin",
        "http://10.0.0.5/",
        "http://169.254.169.254/latest/meta-data/",
        "https://user:pass@example.com/",
        "http://intranet/",
        "http://printer.local/",
        "https://example.com:99999/",
    ],
)
def test_validate_public_url_rejects_unsafe_targets(url: str) -> None:
    with pytest.raises(UrlValidationError):
        asyncio.run(validate_public_url(url, resolver=public_resolver))


@pytest.mark.parametrize(
    "resolver_result",
    [[(2, 1, 6, "", ("10.1.2.3", 443))], [(2, 1, 6, "", ("::1", 443, 0, 0))], [], None],
)
def test_validate_public_url_rejects_private_or_failed_resolution(
    resolver_result: list[tuple] | None,
) -> None:
    async def resolver(host: str, port: int) -> list[tuple]:
        if resolver_result is None:
            raise OSError("dns failure")
        return resolver_result

    with pytest.raises(UrlValidationError):
        asyncio.run(validate_public_url("https://docs.example.com/", resolver=resolver))


def test_fetch_url_extracts_html_text_and_title() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "example.com"
        html = (
            "<html><head><title>Doc Title</title></head>"
            "<body><h1>Heading</h1><p>Body text.</p></body></html>"
        )
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=html)

    result = _run_fetch(handler)
    assert result.title == "Doc Title"
    assert result.format == "markdown"
    assert result.content_type == "text/html"
    assert "Body text." in result.text
    assert result.final_url == "https://example.com/x"
    assert len(result.sha256) == 64


def test_fetch_url_rejects_redirect_to_private_address() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://127.0.0.1/secret"})

    with pytest.raises(UrlValidationError):
        _run_fetch(handler)
    assert seen == ["https://example.com/x"]


def test_fetch_url_follows_public_redirect() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/x":
            return httpx.Response(301, headers={"location": "/final"})
        return httpx.Response(200, headers={"content-type": "text/plain"}, text="Final text.")

    result = _run_fetch(handler)
    assert result.final_url == "https://example.com/final"
    assert result.text == "Final text."
    assert result.format == "text"


def test_fetch_url_error_modes() -> None:
    def binary(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "application/octet-stream"}, content=b"bin"
        )

    with pytest.raises(FetchError, match="content type"):
        _run_fetch(binary)

    def missing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, headers={"content-type": "text/plain"}, text="missing")

    with pytest.raises(FetchError, match="HTTP 404"):
        _run_fetch(missing)

    def large(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/plain"}, text="0123456789")

    with pytest.raises(FetchError, match="exceeds"):
        _run_fetch(large, max_bytes=5)

    def blank(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/plain"}, text="   \n ")

    with pytest.raises(FetchError, match="no readable text"):
        _run_fetch(blank)

    def loop(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://example.com/x"})

    with pytest.raises(FetchError, match="too many"):
        _run_fetch(loop)
