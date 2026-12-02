"""How the clients report failures.

`UpstreamUnavailable` is a ConnectionError, so the graph's retry policy retries it:
the service may come back. `UpstreamRejected` means the request itself was wrong
(bad key, unknown device, bad parameters); another attempt would fail the same way.
"""

from __future__ import annotations

import httpx


class UpstreamUnavailable(ConnectionError):
    """The service could not be reached, timed out, or failed on its side (5xx)."""


class UpstreamRejected(Exception):
    """The service refused the request (4xx)."""

    def __init__(self, service: str, status: int, message: str) -> None:
        super().__init__(f"{service} rejected the request ({status}): {message}")
        self.service = service
        self.status = status


async def get_json(
    http: httpx.AsyncClient, service: str, method: str, url: str, **kwargs
) -> object:
    """Send a request and return its JSON body, mapping failures to the two errors above."""
    try:
        response = await http.request(method, url, **kwargs)
    except httpx.TransportError as e:  # connection refused, DNS, timeouts
        raise UpstreamUnavailable(f"{service} unreachable: {type(e).__name__}: {e}") from e
    if response.status_code >= 500:
        raise UpstreamUnavailable(f"{service} failed ({response.status_code})")
    if response.status_code >= 400:
        raise UpstreamRejected(service, response.status_code, _message(response))
    return response.json()


def _message(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:200]
    if isinstance(body, dict):
        for key in ("message", "reason", "detail"):
            if key in body:
                return str(body[key])
    return str(body)[:200]
