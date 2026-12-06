"""How a buying hub talks to the seller API of a plugin seller hub (``/v1/seller-api``). Blocking: the hub runs it in a
thread, and it never logs a secret or a token."""

from __future__ import annotations

import base64
import binascii
import hashlib

import httpx

from evo_agents import __version__
from evo_agents.hub.api import paths

API = paths.SELLER_API
ORDER_SECRET_HEADER = "X-Evo-Order-Secret"
HUB_ID_HEADER = "X-Evo-Hub-Id"
LICENSE_SCHEME = "License"
TIMEOUT_SECONDS = 20.0
MAX_ANSWER = 48 * 1024 * 1024


class SellerUnavailable(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class SellerClient:
    def __init__(self, url: str, transport: httpx.BaseTransport | None = None):
        self.url = url.rstrip("/")
        headers = {"User-Agent": f"evo-agents-hub/{__version__}", "Accept": "application/json"}
        self._http = httpx.Client(timeout=httpx.Timeout(TIMEOUT_SECONDS), headers=headers, transport=transport)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> SellerClient:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _call(self, method: str, path: str, doing: str, **kwargs) -> dict:
        try:
            with self._http.stream(method, f"{self.url}{API}{path}", **kwargs) as response:
                body = bytearray()
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > MAX_ANSWER:
                        raise SellerUnavailable(f"the seller at {self.url} answered too much while {doing}")
                status = response.status_code
        except httpx.TimeoutException:
            raise SellerUnavailable(f"the seller at {self.url} did not answer in time while {doing}") from None
        except httpx.HTTPError as exc:
            raise SellerUnavailable(
                f"the seller at {self.url} could not be reached while {doing}: {type(exc).__name__}"
            ) from None
        try:
            data = httpx.Response(status, content=bytes(body)).json()
        except ValueError:
            data = None
        if status >= 400:
            detail = data.get("detail") if isinstance(data, dict) else None
            said = f": {str(detail)[:300]}" if isinstance(detail, str) else ""
            raise SellerUnavailable(f"the seller at {self.url} answered {status} while {doing}{said}", status)
        if not isinstance(data, dict):
            raise SellerUnavailable(f"the seller at {self.url} answered no JSON object while {doing}", status)
        return data

    def info(self) -> dict:
        return self._call("GET", "/info", "reading the seller")

    def place_order(self, plugin: str, hub: str, hub_url: str | None, months: int, contact: dict) -> dict:
        body = {"plugin": plugin, "hub": hub, "hub_url": hub_url, "months": months, "contact": contact}
        return self._call("POST", "/orders", f"ordering {plugin}", json=body)

    def order(self, number: str, secret: str) -> dict:
        return self._call("GET", f"/orders/{number}", f"reading order {number}", headers={ORDER_SECRET_HEADER: secret})

    def bundle(self, plugin: str, token: str, hub: str, version: str | None = None) -> tuple[dict, bytes]:
        path = f"/bundles/{plugin}" + (f"/{version}" if version else "")
        headers = {"Authorization": f"{LICENSE_SCHEME} {token}", HUB_ID_HEADER: hub}
        found = self._call("GET", path, f"downloading {plugin}", headers=headers)
        try:
            data = base64.b64decode(found["bundle"], validate=True)
        except (KeyError, TypeError, ValueError, binascii.Error):
            raise SellerUnavailable(f"the seller at {self.url} sent no bundle of {plugin} in base64") from None
        if hashlib.sha256(data).hexdigest() != found.get("sha256") or len(data) != found.get("size"):
            raise SellerUnavailable(f"the bundle of {plugin} the seller at {self.url} sent is not the one it names")
        return found, data
