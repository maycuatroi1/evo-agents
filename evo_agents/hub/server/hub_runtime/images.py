"""The images among a task run's assets: fetched by the hub from the public internet and attached to the prompt of a
hub agent as image content, since an agent on the hub has no tool to open a link."""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx

from evo_agents.hub.server.accounts.service.probe import pinned_url
from evo_agents.hub.server.public_endpoint import EndpointRefused, Resolver, host_refusal, public_addresses

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif")
MAX_IMAGES = 4
MAX_IMAGE_BYTES = 5 * 1024 * 1024
FETCH_SECONDS = 20.0
SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)
HEADING = "# Images\nThe images among the assets, which you see as the image content of this message:"


@dataclass
class Attached:
    parts: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def prompt(self) -> str:
        return "\n".join(["", HEADING, *self.notes, ""]) if self.notes else ""


def is_image(uri: str) -> bool:
    parts = urlsplit(uri)
    return parts.scheme == "https" and parts.path.lower().endswith(IMAGE_SUFFIXES)


def media_type(head: bytes) -> str | None:
    for signature, kind in SIGNATURES:
        if head.startswith(signature):
            return kind
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


async def fetch(
    uri: str, *, transport: httpx.AsyncBaseTransport | None = None, resolver: Resolver | None = None
) -> bytes:
    parts = urlsplit(uri)
    host = (parts.hostname or "").lower().rstrip(".")
    refusal = host_refusal(host)
    if refusal is not None:
        raise EndpointRefused(refusal)
    address = (await public_addresses(uri, resolver))[0]
    headers = {"Host": parts.netloc.rsplit("@", 1)[-1], "Accept": "image/*"}
    async with httpx.AsyncClient(timeout=FETCH_SECONDS, transport=transport, follow_redirects=False) as client:
        request = client.build_request(
            "GET", pinned_url(uri, address), headers=headers, extensions={"sni_hostname": host}
        )
        response = await client.send(request, stream=True)
        try:
            if response.status_code != 200:
                raise EndpointRefused(f"{host} answered HTTP {response.status_code}")
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > MAX_IMAGE_BYTES:
                    raise EndpointRefused(f"it is over {MAX_IMAGE_BYTES // (1024 * 1024)} MB")
        finally:
            await response.aclose()
    return bytes(body)


async def attach(
    assets: list[str], *, transport: httpx.AsyncBaseTransport | None = None, resolver: Resolver | None = None
) -> Attached:
    found = Attached()
    for uri in [asset for asset in assets if is_image(asset)][:MAX_IMAGES]:
        shown = uri.split("?", 1)[0]
        try:
            body = await fetch(uri, transport=transport, resolver=resolver)
        except EndpointRefused as exc:
            found.notes.append(f"- {shown}: not attached, the hub could not read it: {exc}")
            continue
        except httpx.HTTPError as exc:
            found.notes.append(f"- {shown}: not attached, the hub could not read it ({type(exc).__name__})")
            continue
        kind = media_type(body[:12])
        if kind is None:
            found.notes.append(f"- {shown}: not attached, it is not a PNG, JPEG, WebP or GIF image")
            continue
        url = f"data:{kind};base64,{base64.b64encode(body).decode()}"
        found.parts.append({"type": "image_url", "image_url": {"url": url}})
        found.notes.append(f"- {shown}: attached as image {len(found.parts)}")
    return found


def with_images(messages: list[dict], found: Attached | None) -> list[dict]:
    if found is None or not found.parts:
        return messages
    out = list(messages)
    for index, message in enumerate(out):
        if message.get("role") == "user" and isinstance(message.get("content"), str):
            out[index] = {**message, "content": [{"type": "text", "text": message["content"]}, *found.parts]}
            break
    return out
