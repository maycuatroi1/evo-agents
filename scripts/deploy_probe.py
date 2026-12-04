"""Measure what a deploy of the hub drops, from outside: one JSON object on stdout.

Every INTERVAL seconds it sends, each in a thread of its own so a held request never delays the next one, a GET of
/v1/health/live and a GET of an authenticated read route (/v1/auth/whoami by default), and it reads the state of the
runs named with --run. It runs DURATION seconds, or with --version until /v1/health reports that version (the new
api took traffic) and SETTLE seconds more. Start it before the deploy:

    EVO_HUB_TOKEN=... python scripts/deploy_probe.py --url https://hub.lumenops.example --version 0.42.0 \\
        --run lumen-app/1234 > probe.json

What it counts, over both routes:

- ``5xx``: answers 500 to 599, from the api or from the proxy (502 and 503 while no api serves);
- ``not_routed``: 404 from /v1/health/live, which a proxy answers while no container of the api is routed to;
- ``connection_errors``: refused, reset or unresolved connections, and requests past --timeout;
- ``lost_claims``: runs of --run that went to ``lost``, or back to ``queued`` from a state a worker holds, while it
  ran: a claim or a lease the deploy broke;
- ``switch_seconds``: from the first request that failed or took more than --slow seconds to the end of the last
  one; ``held_max_seconds`` is the longest request, which a proxy that holds requests during the swap stretches.

It exits 0 whatever it measured, 2 on a wrong argument. The token comes from the environment variable --token-env
(EVO_HUB_TOKEN by default); it is sent as a bearer and never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

LIVE = "/v1/health/live"
HEALTH = "/v1/health"
HELD_STATES = {"leased", "running", "interactive", "verifying", "waiting"}  # evo_agents.hub.runs.core.HELD_STATES


@dataclass
class Tally:
    requests: int = 0
    ok: int = 0
    server_errors: int = 0
    not_routed: int = 0
    other_status: int = 0
    connection_errors: int = 0
    slowest: float = 0.0
    disrupted: list[tuple[float, float]] = field(default_factory=list)  # (start, end) of failed or slow requests
    statuses: dict[str, int] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)


def fetch(url: str, token: str | None, timeout: float) -> tuple[int | None, bytes]:
    """(status, body) of a GET, or (None, error name) when no answer came."""
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        reason = getattr(exc, "reason", exc)
        return None, type(reason).__name__.encode()


def probe(tally: Tally, url: str, route: str, token: str | None, timeout: float, slow: float, origin: float) -> None:
    started = time.monotonic()
    status, _ = fetch(url + route, token, timeout)
    ended = time.monotonic()
    took = ended - started
    with tally.lock:
        tally.requests += 1
        tally.slowest = max(tally.slowest, took)
        key = str(status) if status is not None else "no answer"
        tally.statuses[f"{route} {key}"] = tally.statuses.get(f"{route} {key}", 0) + 1
        failed = True
        if status is None:
            tally.connection_errors += 1
        elif 500 <= status < 600:
            tally.server_errors += 1
        elif status == 404 and route == LIVE:
            tally.not_routed += 1
        elif 200 <= status < 300:
            tally.ok += 1
            failed = False
        else:
            tally.other_status += 1
        if failed or took > slow:
            tally.disrupted.append((started - origin, ended - origin))


def run_state(url: str, run: str, token: str | None, timeout: float) -> str | None:
    project, _, run_id = run.rpartition("/")
    status, body = fetch(f"{url}/v1/projects/{project}/runs/{run_id}", token, timeout)
    if status != 200:
        return None
    try:
        return json.loads(body).get("state")
    except ValueError:
        return None


def version_of(url: str, timeout: float) -> str | None:
    status, body = fetch(url + HEALTH, None, timeout)
    if status is None:
        return None
    try:
        return json.loads(body).get("version")
    except ValueError:
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Probe a hub through a deploy and print, as JSON, the 5xx, connection errors, lost claims and "
        "switch time it saw."
    )
    parser.add_argument("--url", default=os.environ.get("EVO_HUB_URL"), help="the hub's URL (default: $EVO_HUB_URL)")
    parser.add_argument("--route", default="/v1/auth/whoami", help="authenticated read route (default: %(default)s)")
    parser.add_argument(
        "--token-env", default="EVO_HUB_TOKEN", help="variable holding the token (default: %(default)s)"
    )
    parser.add_argument("--run", action="append", default=[], help="PROJECT/RUN_ID of a run a worker holds; repeatable")
    parser.add_argument("--interval", type=float, default=1.0, help="seconds between probes (default: %(default)s)")
    parser.add_argument("--duration", type=float, default=900.0, help="seconds to run at most (default: %(default)s)")
    parser.add_argument("--version", help="stop once /v1/health reports this version, plus --settle seconds")
    parser.add_argument("--settle", type=float, default=30.0, help="seconds after the version is seen (default: 30)")
    parser.add_argument("--timeout", type=float, default=130.0, help="seconds a request may take (default: 130)")
    parser.add_argument("--slow", type=float, default=2.0, help="seconds past which a request counts as held")
    args = parser.parse_args(argv)
    if not args.url:
        parser.error("--url or EVO_HUB_URL is required")
    url = args.url.rstrip("/")
    token = os.environ.get(args.token_env) or None
    if token is None:
        print(f"warning: ${args.token_env} is empty; {args.route} is probed without a token", file=sys.stderr)

    tally = Tally()
    threads: list[threading.Thread] = []
    states: dict[str, list[str]] = {run: [] for run in args.run}
    lost: set[str] = set()
    origin = time.monotonic()
    deadline = origin + args.duration
    switched_at: float | None = None
    while time.monotonic() < deadline:
        tick = time.monotonic()
        for route in (LIVE, args.route):
            thread = threading.Thread(
                target=probe, args=(tally, url, route, token, args.timeout, args.slow, origin), daemon=True
            )
            thread.start()
            threads.append(thread)
        for run in args.run:
            state = run_state(url, run, token, min(args.timeout, 10.0))
            if state is None:
                continue
            seen = states[run]
            back_in_queue = bool(seen) and seen[-1] in HELD_STATES and state == "queued"
            if back_in_queue or (state == "lost" and "lost" not in seen):
                lost.add(run)
            if not seen or seen[-1] != state:
                seen.append(state)
        if args.version and switched_at is None and version_of(url, min(args.timeout, 10.0)) == args.version:
            switched_at = time.monotonic() - origin
            deadline = min(deadline, time.monotonic() + args.settle)
        time.sleep(max(0.0, args.interval - (time.monotonic() - tick)))
    for thread in threads:
        thread.join(args.timeout + 1)

    first = min((start for start, _ in tally.disrupted), default=None)
    last = max((end for _, end in tally.disrupted), default=None)
    report = {
        "url": url,
        "seconds": round(time.monotonic() - origin, 1),
        "requests": tally.requests,
        "ok": tally.ok,
        "5xx": tally.server_errors,
        "not_routed": tally.not_routed,
        "other_status": tally.other_status,
        "connection_errors": tally.connection_errors,
        "lost_claims": len(lost),
        "switch_seconds": None if first is None else round(last - first, 1),
        "first_disruption_s": None if first is None else round(first, 1),
        "version_seen_s": None if switched_at is None else round(switched_at, 1),
        "held_max_seconds": round(tally.slowest, 2),
        "statuses": dict(sorted(tally.statuses.items())),
        "runs": states,
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
