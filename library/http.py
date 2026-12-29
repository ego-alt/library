"""Talking to other services: metadata, indexers and download clients."""

import httpx

from .config import USER_AGENT


def http_client(
    transport: httpx.BaseTransport | None = None, *, timeout: float = 20, headers: dict | None = None, **options
) -> httpx.Client:
    """A client that says who we are and gives up in time. `transport` is for tests."""
    return httpx.Client(
        timeout=timeout, headers={"User-Agent": USER_AGENT, **(headers or {})}, transport=transport, **options
    )


def newznab_url(address: str) -> str:
    """The API of a Newznab-style service: Prowlarr and Jackett give the full .../api
    address, a plain host doesn't."""
    base = address.rstrip("/")
    return base if base.endswith("/api") else f"{base}/api"
