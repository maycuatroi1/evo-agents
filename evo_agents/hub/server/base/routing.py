"""The route classes and answers that routers of several domains share: a stream of server-sent events that no proxy
may transform (``StreamRoute``), and the JSON error of such a stream (``JSON_ERROR``)."""

from __future__ import annotations

from fastapi import Request
from fastapi.routing import APIRoute

STREAM_CACHE_CONTROL = "no-cache, no-transform"  # FastAPI's own is no-cache


class StreamRoute(APIRoute):
    """Answers a stream of server-sent events with STREAM_CACHE_CONTROL in place of FastAPI's Cache-Control."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def streamed(request: Request):
            response = await handler(request)
            if response.headers.get("content-type", "").startswith("text/event-stream"):
                response.headers["Cache-Control"] = STREAM_CACHE_CONTROL
            return response

        return streamed


# The stream answers text/event-stream, and FastAPI would document its errors with that type too: they are JSON.
JSON_ERROR = {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/ErrorBody"}}}}
