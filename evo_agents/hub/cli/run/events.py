"""The events of a run for ``evo-agents hub run logs``: a page of them, or its stream followed to the end."""

from __future__ import annotations

import http.client
import json
import shlex
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from evo_agents import __version__
from evo_agents.hub.cli.run.resources import Runs
from evo_agents.hub.client import OPENER, HubError, Unreachable, json_body, origin
from evo_agents.hub.sse import sse_messages

EVENTS_PAGE = 1000
STREAM_TIMEOUT_SECONDS = 60.0
RECONNECTS = 5
BACKOFF_SECONDS = (1, 2, 4, 8, 15)
RETRIED_STATUSES = frozenset({502, 503, 504})  # a proxy in front of a hub that restarts: worth another try
RAW_CHARS = 300
HUB_CUT_NOTE = "[cut by the hub:"  # the start of the note the hub writes into a body it cut
HUB_CUT_MARK = "[cut by the hub]"

KIND_LABELS = {
    "agent_message_chunk": "agent",
    "agent_thought_chunk": "thought",
    "tool_call": "tool",
    "tool_call_update": "tool",
    "plan": "plan",
    "usage_update": "usage",
    "system": "system",
    "output": "output",
    "user_message": "message",
    "state": "state",
}
LABEL_WIDTH = max(len(label) for label in KIND_LABELS.values())


def clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def clock(value) -> str:
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return "--:--:--"
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC)
    return moment.strftime("%H:%M:%S")


def event_text(event: dict) -> str:
    body = event.get("body")
    body = body if isinstance(body, dict) else {}
    kind = event.get("kind")
    if kind == "state":
        text = f"{body.get('from')} -> {body.get('to')} by {body.get('actor')}"
        return text + (f": {body['reason']}" if body.get("reason") else "")
    if isinstance(body.get("text"), str):
        return f"{body.get('from', '?')}: {body['text']}" if kind == "user_message" else body["text"]
    content = body.get("content")
    if isinstance(content, dict) and isinstance(content.get("text"), str):
        return content["text"]
    if kind in ("tool_call", "tool_call_update"):
        name = next((body[key] for key in ("title", "name", "kind") if isinstance(body.get(key), str)), None)
        if name:
            status = body.get("status")
            return name + (f" ({status})" if isinstance(status, str) else "")
    return clip(json.dumps(body, ensure_ascii=False, separators=(",", ":")), RAW_CHARS)


def format_event(event: dict) -> str:
    kind = str(event.get("kind"))
    prefix = f"{event.get('seq', '?'):>5} {clock(event.get('at'))} {KIND_LABELS.get(kind, kind):<{LABEL_WIDTH}} "
    lines = event_text(event).splitlines() or [""]
    if event.get("truncated") is True and not any(HUB_CUT_NOTE in line for line in lines):
        lines[-1] += f" {HUB_CUT_MARK}" if lines[-1] else HUB_CUT_MARK
    indent = " " * len(prefix)
    return (prefix + lines[0]).rstrip() + "".join(f"\n{indent}{line}".rstrip() for line in lines[1:])


def print_event(event: dict) -> None:
    print(format_event(event), flush=True)


def read_events(hub, project: str, run_id: int, after: int = 0, kinds: Iterable[str] = ()) -> dict:
    runs = Runs(hub, project)
    events: list[dict] = []
    while True:
        page = runs.events(run_id, [("after", after), ("limit", EVENTS_PAGE), *(("kind", kind) for kind in kinds)])
        events.extend(page["events"])
        if not page["more"] or not page["events"]:
            return {**page, "events": events, "more": False}
        after = page["events"][-1]["seq"]


def _refusal(hub, status: int, payload) -> HubError:
    if 300 <= status < 400:
        return HubError(f"the hub at {hub.url} answered {status} with a redirect, which is not followed", status)
    message = payload.get("message") if isinstance(payload, dict) else None
    code = payload.get("error") if isinstance(payload, dict) else None
    return HubError(str(message or f"the hub at {hub.url} answered HTTP {status}"), status, code, payload)


@contextmanager
def open_stream(hub, path: str, last_event_id: int | None = None) -> Iterator[Iterable[bytes]]:
    headers = {"Accept": "text/event-stream", "Cache-Control": "no-cache", "User-Agent": f"evo-agents/{__version__}"}
    if hub.token:
        headers["Authorization"] = f"Bearer {hub.token}"
    if last_event_id is not None:
        headers["Last-Event-ID"] = str(last_event_id)
    request = urllib.request.Request(hub.url + path, headers=headers)
    try:
        response = OPENER.open(request, timeout=STREAM_TIMEOUT_SECONDS)
    except urllib.error.HTTPError as exc:
        with exc:
            payload = json_body(exc.read())
        raise _refusal(hub, exc.code, payload) from None
    except urllib.error.URLError as exc:
        refused = isinstance(exc.reason, ConnectionRefusedError)
        raise Unreachable(f"cannot reach {origin(hub.url)}: {exc.reason}", refused) from None
    except (TimeoutError, OSError, http.client.HTTPException) as exc:
        reason = (
            f"no answer within {STREAM_TIMEOUT_SECONDS:g}s"
            if isinstance(exc, TimeoutError)
            else str(exc) or type(exc).__name__
        )
        raise Unreachable(f"cannot reach {origin(hub.url)}: {reason}") from None
    with response:
        kind = response.headers.get("Content-Type", "")
        if not kind.startswith("text/event-stream"):
            raise HubError(f"the hub at {hub.url} answered {kind or 'no content type'}, not an event stream")
        yield response


def is_ping(line: bytes | str) -> bool:
    text = line.decode("utf-8", "replace") if isinstance(line, bytes) else line
    return text in (": ping\n", ": ping\r\n")


def follow(
    hub,
    project: str,
    run_id: int,
    after: int = 0,
    *,
    on_event: Callable[[dict], None] = print_event,
    kinds: frozenset[str] = frozenset(),
    opener=open_stream,
    sleep: Callable[[float], None] = time.sleep,
    warn: Callable[[str], None] | None = None,
) -> dict:
    warn = warn or (lambda line: print(line, file=sys.stderr, flush=True))
    runs = Runs(hub, project)
    path, first_path = runs.stream_path(run_id), runs.stream_path(run_id, after)
    last, opened, tries = after, False, 0
    while True:
        progressed = False

        def counted(lines: Iterable[bytes]) -> Iterator[bytes]:
            nonlocal progressed
            for line in lines:
                if is_ping(line):
                    progressed = True
                yield line

        try:
            with opener(hub, path if opened else first_path, last if opened else None) as lines:
                opened = True
                for name, data, _ in sse_messages(counted(lines)):
                    try:
                        message = json.loads(data)
                    except ValueError:
                        raise HubError(f"the hub sent a {name} event of run {run_id} that is not JSON") from None
                    if name == "end":
                        return message
                    if name != "message" or not isinstance(message, dict):
                        continue
                    if isinstance(message.get("seq"), int):
                        last = message["seq"]
                        progressed = True
                    if not kinds or message.get("kind") in kinds:
                        on_event(message)
            reason = "the hub closed the stream before the run ended"
        except HubError as exc:
            if not isinstance(exc, Unreachable) and exc.status not in RETRIED_STATUSES:
                raise
            reason = str(exc)
        except (OSError, http.client.HTTPException) as exc:
            reason = f"the stream from {origin(hub.url)} broke off ({exc or type(exc).__name__})"
        if progressed:
            tries = 0
        if tries >= RECONNECTS:
            resume = " ".join(
                [
                    "evo-agents hub run logs",
                    str(run_id),
                    "--project",
                    shlex.quote(project),
                    "--after",
                    str(last),
                    *(f"--kind {kind}" for kind in sorted(kinds)),
                ]
            )
            raise HubError(
                f"the stream of run {run_id} stopped {tries + 1} times in a row without bringing anything ({reason}); "
                f"`{resume}` reads what came since"
            )
        delay = BACKOFF_SECONDS[min(tries, len(BACKOFF_SECONDS) - 1)]
        tries += 1
        warn(f"note: {reason}; reading on after event {last} in {delay}s")
        sleep(delay)
