"""Bounded HTTP requests to public storefronts and GTM."""
from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from dataclasses import dataclass, field
from urllib.parse import urljoin

import httpcore
import httpx

GET_HEADERS = {
    "User-Agent": "ShopifyWooContactAdLeakEnricher/0.1",
    "Accept": "text/html,application/json,application/javascript,*/*;q=0.5",
    "Accept-Encoding": "identity",
}

WAF_CHALLENGE = re.compile(
    r"<title>\s*(?:just a moment|attention required|access denied|request blocked)|"
    r"cf-browser-verification|incapsula incident|captcha-delivery\.com/captcha",
    re.I,
)
MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_REDIRECTS = 5
_ALLOWED_TYPES = (
    {"text/html", "application/xhtml+xml"},
    {"application/json"},
    {"application/javascript", "text/javascript", "application/x-javascript"},
)


class UnsafeDestination(ValueError):
    """The destination falls outside allowed public HTTP endpoints."""


def validate_url(url: str | httpx.URL) -> httpx.URL:
    parsed = httpx.URL(url)
    if parsed.scheme not in {"http", "https"} or not parsed.host or parsed.userinfo:
        raise UnsafeDestination("Expected a public HTTP(S) URL without credentials")
    if parsed.port is not None:
        raise UnsafeDestination("Only the default HTTP(S) port is supported")
    # Storefronts are named hosts. DNS results are validated at connection time.
    if not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]*", parsed.raw_host.decode()):
        raise UnsafeDestination("Expected a real storefront hostname")
    if parsed.host.endswith((".localhost", ".local", ".internal", ".test", ".invalid")):
        raise UnsafeDestination("Expected a public storefront hostname")
    return parsed


class PublicNetworkBackend(httpcore.AnyIOBackend):
    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: list | None = None,
    ) -> httpcore.AsyncNetworkStream:
        # Check DNS answers and connect to the checked numeric address directly.
        # HTTPcore retains the original hostname for the HTTP Host and TLS SNI.
        loop = asyncio.get_running_loop()
        try:
            answers = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise httpcore.ConnectError("DNS resolution failed") from exc
        addresses = list(dict.fromkeys(answer[4][0] for answer in answers))
        if not addresses or any(not public_ip(address) for address in addresses):
            raise UnsafeDestination("DNS returned a non-public address")
        last_error = None
        for address in addresses:
            try:
                return await super().connect_tcp(address, port, timeout, local_address, socket_options)
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                last_error = exc
        raise httpcore.ConnectError("Could not connect to the public host") from last_error


def public_ip(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address):
        ip = ip.ipv4_mapped or ip
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def make_client(concurrency: int) -> httpx.AsyncClient:
    limits = httpx.Limits(max_connections=concurrency * 4, max_keepalive_connections=concurrency * 2)
    transport = httpx.AsyncHTTPTransport(http2=True, limits=limits, trust_env=False)
    # HTTPX 0.28 exposes the HTTPcore backend only through its pool.
    transport._pool._network_backend = PublicNetworkBackend()
    return httpx.AsyncClient(transport=transport, trust_env=False, headers=GET_HEADERS)


@dataclass
class FetchResult:
    url: str
    status_code: int | None = None
    headers: dict[str, str] = field(default_factory=dict)
    text: str = ""
    error: str | None = None

    @property
    def blocked(self) -> bool:
        return is_waf_blocked(self.status_code, self.headers, self.text)

    @property
    def ok(self) -> bool:
        return (
            self.status_code is not None and 200 <= self.status_code < 300
            and not self.error and bool(self.text) and not self.blocked
        )


def is_waf_blocked(status: int | None, headers: dict[str, str], body: str) -> bool:
    return (
        status in {403, 429}
        or headers.get("cf-mitigated", "").lower() == "challenge"
        or (status in {200, 503} and bool(WAF_CHALLENGE.search(body[:25_000])))
    )


async def fetch(
    client: httpx.AsyncClient,
    url: str,
    timeout: float = 6.0,
    allowed_hosts: set[str] | None = None,
) -> FetchResult:
    status = None
    headers: dict[str, str] = {}
    try:
        async with asyncio.timeout(timeout):
            for _ in range(MAX_REDIRECTS + 1):
                status, headers = None, {}
                dest = validate_url(url)
                if allowed_hosts is not None and dest.raw_host.decode() not in allowed_hosts:
                    raise UnsafeDestination("Redirect left the permitted storefront or GTM host")
                async with client.stream("GET", dest, follow_redirects=False, timeout=timeout) as response:
                    status, headers = response.status_code, dict(response.headers)
                    if is_waf_blocked(status, headers, ""):
                        return FetchResult(url, status, headers)
                    if status in {301, 302, 303, 307, 308} and response.headers.get("location"):
                        # Do not downgrade an HTTPS request.
                        redirect = urljoin(str(dest), response.headers["location"])
                        if dest.scheme == "https" and httpx.URL(redirect).scheme != "https":
                            raise UnsafeDestination("Redirect attempted to downgrade HTTPS")
                        url = redirect
                        continue
                    media_type = headers.get("content-type", "").partition(";")[0].strip().lower()
                    if status != 503 and not 200 <= status < 300:
                        return FetchResult(url, status, headers, error=f"HTTP {status}")
                    if media_type and not any(media_type in types for types in _ALLOWED_TYPES):
                        return FetchResult(url, status, headers, error="Unsupported response type")
                    if headers.get("content-encoding", "identity").lower() != "identity":
                        return FetchResult(url, status, headers, error="Unexpected compression")
                    body = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=32768):
                        body.extend(chunk[: MAX_BODY_BYTES - len(body)])
                        if len(body) >= MAX_BODY_BYTES:
                            break
                    try:
                        text = body.decode(response.encoding or "utf-8", errors="replace")
                    except LookupError:
                        text = body.decode("utf-8", errors="replace")
                    return FetchResult(str(dest), status, headers, text)
            return FetchResult(url, status, headers, error="Too many redirects")
    except UnsafeDestination as exc:
        return FetchResult(url, status, headers, error=str(exc))
    except (TimeoutError, httpx.RequestError, httpx.InvalidURL, ValueError) as exc:
        return FetchResult(url, status, headers, error=type(exc).__name__)
