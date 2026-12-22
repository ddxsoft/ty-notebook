"""Safe public-web article fetching and extraction for the Reader Layer."""

from __future__ import annotations

import ipaddress
import logging
import socket
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
import trafilatura
from bs4 import BeautifulSoup
from markdownify import markdownify as html_to_markdown

from app.services.reader.markdown_parser import parse_markdown
from app.services.reader.models import ParsedBook

logger = logging.getLogger(__name__)

MAX_RESPONSE_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 3
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
_BLOCKED_IP_ATTRIBUTES = (
    "is_private",
    "is_loopback",
    "is_link_local",
    "is_multicast",
    "is_reserved",
    "is_unspecified",
)


def _validate_public_http_url(url: str) -> str:
    """Reject non-HTTP(S) and non-public destinations before any request."""

    if not isinstance(url, str) or not url.strip():
        raise ValueError("URL must be a non-empty string")
    candidate = url.strip()
    try:
        parts = urlsplit(candidate)
        port = parts.port
    except ValueError as exc:
        raise ValueError("Invalid URL") from exc
    if parts.scheme.lower() not in {"http", "https"}:
        raise ValueError("Only http and https URLs are allowed")
    hostname = parts.hostname
    if not hostname:
        raise ValueError("URL must include a hostname")
    if parts.username is not None or parts.password is not None:
        raise ValueError("URLs with embedded credentials are not allowed")
    try:
        ascii_hostname = hostname.rstrip(".").encode("idna").decode("ascii")
    except (UnicodeError, ValueError) as exc:
        raise ValueError("Invalid URL hostname") from exc
    if not ascii_hostname:
        raise ValueError("URL must include a hostname")

    def assert_public(address: str) -> None:
        try:
            ip = ipaddress.ip_address(address.split("%", 1)[0])
        except ValueError as exc:
            raise ValueError("URL resolved to an invalid address") from exc
        candidates = [ip]
        mapped = getattr(ip, "ipv4_mapped", None)
        if mapped is not None:
            candidates.append(mapped)
        for resolved in candidates:
            if any(
                getattr(resolved, attribute) for attribute in _BLOCKED_IP_ATTRIBUTES
            ):
                raise ValueError("URL points to a non-public network address")

    # Literal addresses must be checked directly: even if a resolver hook were
    # to return a public address for them, the HTTP client would still connect
    # to the literal private destination.
    literal_host = ascii_hostname.strip("[]")
    try:
        ipaddress.ip_address(literal_host)
    except ValueError:
        pass
    else:
        assert_public(literal_host)
    resolution_port = (
        port if port is not None else (443 if parts.scheme == "https" else 80)
    )
    try:
        addresses = socket.getaddrinfo(
            ascii_hostname, resolution_port, type=socket.SOCK_STREAM
        )
    except OSError as exc:
        raise ValueError("Unable to resolve URL hostname") from exc
    if not addresses:
        raise ValueError("Unable to resolve URL hostname")
    for address in addresses:
        sockaddr = address[4]
        assert_public(str(sockaddr[0]))
    return candidate


async def _download_html(url: str, client: httpx.AsyncClient) -> tuple[str, str]:
    current_url = url
    headers = {
        "User-Agent": "taiyi-reader/0.3 (+https://github.com/taiyi-soft/ty-notebook)",
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
    }
    for redirect_count in range(MAX_REDIRECTS + 1):
        safe_url = _validate_public_http_url(current_url)
        async with client.stream("GET", safe_url, headers=headers) as response:
            if response.status_code in _REDIRECT_STATUSES:
                if redirect_count >= MAX_REDIRECTS:
                    raise ValueError("Too many redirects while fetching URL")
                location = response.headers.get("location")
                if not location:
                    raise ValueError(
                        "Redirect response did not include a Location header"
                    )
                current_url = urljoin(current_url, location)
                continue
            if response.status_code < 200 or response.status_code >= 300:
                raise ValueError(f"URL returned HTTP status {response.status_code}")
            content_length = response.headers.get("content-length")
            if content_length:
                try:
                    declared_length = int(content_length)
                except ValueError:
                    declared_length = 0
                if declared_length > MAX_RESPONSE_BYTES:
                    raise ValueError("URL response exceeds the 10MB limit")
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > MAX_RESPONSE_BYTES:
                    raise ValueError("URL response exceeds the 10MB limit")
            encoding = response.encoding or "utf-8"
            try:
                html = bytes(body).decode(encoding, errors="replace")
            except LookupError:
                html = bytes(body).decode("utf-8", errors="replace")
            return html, current_url
    raise ValueError("Too many redirects while fetching URL")


def _metadata_value(metadata: Any, key: str) -> str | None:
    if metadata is None:
        return None
    value = getattr(metadata, key, None)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _extract_metadata(html: str, *, final_url: str) -> tuple[str | None, str | None]:
    title: str | None = None
    author: str | None = None
    try:
        metadata = trafilatura.extract_metadata(html, default_url=final_url)
    except Exception:  # pragma: no cover - defensive around optional extractors
        metadata = None
    title = _metadata_value(metadata, "title")
    author = _metadata_value(metadata, "author")
    if title is None:
        try:
            soup = BeautifulSoup(html, "html.parser")
            if soup.title and soup.title.string:
                title = soup.title.string.strip() or None
        except Exception:  # pragma: no cover
            title = None
    return title, author


async def _parse_with_client(url: str, client: httpx.AsyncClient) -> ParsedBook:
    original_html, final_url = await _download_html(url, client)
    extracted_html = trafilatura.extract(
        original_html,
        output_format="html",
        include_formatting=True,
        include_tables=True,
        url=final_url,
    )
    if not extracted_html or not str(extracted_html).strip():
        raise ValueError("No readable article content was found at this URL")
    markdown = html_to_markdown(
        str(extracted_html),
        heading_style="ATX",
        bullets="-",
    )
    title, author = _extract_metadata(original_html, final_url=final_url)
    if not title:
        title = urlsplit(final_url).hostname or "Web Article"
    metadata: dict[str, Any] = {
        "source_url": url,
        "final_url": final_url,
    }
    if author:
        metadata["author"] = author
    return parse_markdown(
        markdown,
        title=title,
        kind="article",
        format="html",
        author=author,
        metadata=metadata,
    )


async def parse_web_article(
    url: str, *, client: httpx.AsyncClient | None = None
) -> ParsedBook:
    """Fetch a public web article safely and parse its extracted HTML as Markdown."""

    if client is not None:
        return await _parse_with_client(url, client)
    async with httpx.AsyncClient(follow_redirects=False, timeout=15.0) as owned_client:
        return await _parse_with_client(url, owned_client)


parse_web_url = parse_web_article
