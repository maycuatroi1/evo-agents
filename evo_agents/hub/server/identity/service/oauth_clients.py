"""OAuth clients known by a Client ID Metadata Document: an https URL on a trusted host, fetched with bounds and kept a
while, whose redirect URIs the authorize request must name."""

from __future__ import annotations

import json
import logging
import re
import time
from collections import OrderedDict
from urllib.parse import urlsplit

import httpx

from evo_agents.hub.config.core import HubConfig
from evo_agents.hub.server.identity.models.oauth import MAX_URL, ClientDocument, OAuthError

log = logging.getLogger("evo_agents.hub.server.identity.routes.oauth")

TRANSPORT: httpx.AsyncBaseTransport | None = None
FETCH_TIMEOUT_SECONDS = 5.0
MAX_DOCUMENT_BYTES = 5 * 1024
KEEP_SECONDS = 3600.0
KEEP_AT_MOST = 256
MAX_REDIRECT_URIS = 20
MAX_NAME = 100
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")
_PATH = re.compile(r"(/[A-Za-z0-9._~!$&'()*+,;=:@-]+)+")
_kept: OrderedDict[str, tuple[float, ClientDocument]] = OrderedDict()


def trusted_host(config: HubConfig, client_id: str) -> str:
    refused = OAuthError(
        "invalid_client",
        "client_id must be the https URL of a Client ID Metadata Document on a host this hub trusts "
        "(EVO_HUB_OAUTH_CLIENTS)",
    )
    if len(client_id) > MAX_URL:
        raise refused
    parts = urlsplit(client_id)
    try:
        port = parts.port
    except ValueError:
        raise refused from None
    host = (parts.hostname or "").lower()
    if (
        parts.scheme != "https"
        or parts.username is not None
        or parts.password is not None
        or port is not None
        or parts.query
        or parts.fragment
        or parts.netloc.lower() != host
        or not _PATH.fullmatch(parts.path)
        or any(segment in (".", "..") for segment in parts.path.split("/"))
        or config.oauth_sink(host) is None
    ):
        raise refused
    return host


async def document(config: HubConfig, client_id: str) -> ClientDocument:
    host = trusted_host(config, client_id)
    kept = _kept.get(client_id)
    if kept is not None and kept[0] > time.monotonic():
        _kept.move_to_end(client_id)
        return kept[1]
    found = _parse(client_id, host, await _fetch(client_id))
    _kept[client_id] = (time.monotonic() + KEEP_SECONDS, found)
    _kept.move_to_end(client_id)
    while len(_kept) > KEEP_AT_MOST:
        _kept.popitem(last=False)
    return found


def forget() -> None:
    _kept.clear()


async def _fetch(client_id: str) -> bytes:
    unreachable = OAuthError("invalid_client", "the client's metadata document could not be fetched")
    body = bytearray()
    try:
        async with httpx.AsyncClient(
            transport=TRANSPORT, timeout=FETCH_TIMEOUT_SECONDS, follow_redirects=False
        ) as client:
            async with client.stream("GET", client_id, headers={"Accept": "application/json"}) as response:
                if response.status_code != 200:
                    log.warning(
                        "client metadata refused", extra={"client_id": client_id, "status": response.status_code}
                    )
                    raise unreachable
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_DOCUMENT_BYTES:
                        raise OAuthError(
                            "invalid_client", f"the client's metadata document is over {MAX_DOCUMENT_BYTES} bytes"
                        )
    except httpx.HTTPError as exc:
        log.warning("client metadata unreachable", extra={"client_id": client_id, "error": type(exc).__name__})
        raise unreachable from None
    return bytes(body)


def _parse(client_id: str, host: str, body: bytes) -> ClientDocument:
    invalid = OAuthError("invalid_client", "the client's metadata document is not a valid Client ID Metadata Document")
    try:
        found = json.loads(body)
    except (ValueError, UnicodeError):
        raise invalid from None
    if not isinstance(found, dict) or found.get("client_id") != client_id:
        raise invalid
    if found.get("token_endpoint_auth_method", "none") != "none":
        raise OAuthError(
            "invalid_client", "this hub takes public clients only: token_endpoint_auth_method must be none"
        )
    uris = found.get("redirect_uris")
    if (
        not isinstance(uris, list)
        or not 0 < len(uris) <= MAX_REDIRECT_URIS
        or not all(isinstance(uri, str) and 0 < len(uri) <= MAX_URL for uri in uris)
    ):
        raise invalid
    name = found.get("client_name")
    name = name.strip()[:MAX_NAME] if isinstance(name, str) and name.strip() else host
    return ClientDocument(client_id=client_id, host=host, name=name, redirect_uris=tuple(uris))


def loopback(uri: str) -> bool:
    parts = urlsplit(uri)
    return parts.scheme == "http" and parts.hostname in LOOPBACK_HOSTS


def redirect_allowed(given: str, registered: tuple[str, ...]) -> bool:
    if len(given) > MAX_URL or "#" in given:
        return False
    if given in registered:
        return True
    # RFC 8252 section 7.3: a native client's loopback redirect may come on any port
    parts = urlsplit(given)
    try:
        port = parts.port
    except ValueError:
        return False
    if not loopback(given) or parts.username is not None or parts.password is not None or port == 0:
        return False
    for each in registered:
        known = urlsplit(each)
        if loopback(each) and (known.hostname, known.path, known.query) == (parts.hostname, parts.path, parts.query):
            return True
    return False
