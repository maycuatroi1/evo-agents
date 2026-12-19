"""Measure what a deploy of the hub drops, from outside: one JSON object on stdout (``docs/hub-deployment.md``)."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

LIVE = "/v1/health/live"
HEALTH = "/v1/health"
HELD_STATES = {"leased", "running", "interactive", "verifying", "waiting"}


@dataclass
class Tally:
    requests: int = 0
    ok: int = 0
    server_errors: int = 0
    not_routed: int = 0
    other_status: int = 0
    connection_errors: int = 0
    slowest: float = 0.0
    disrupted: list[tuple[float, float]] = field(default_factory=list)
    statuses: dict[str, int] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)


def fetch(url: str, token: str | None, timeout: float) -> tuple[int | None, bytes]:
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


def health_of(url: str, timeout: float) -> tuple[int | None, dict]:
    status, body = fetch(url + HEALTH, None, timeout)
    if status is None:
        return None, {}
    try:
        parsed = json.loads(body)
    except ValueError:
        return status, {}
    return status, parsed if isinstance(parsed, dict) else {}


def version_of(url: str, timeout: float) -> str | None:
    return health_of(url, timeout)[1].get("version")


def commit_state(status: int | None, health: dict, wanted: str) -> str:
    commit = health.get("commit")
    if status != 200 or health.get("status") != "ok":
        return "unknown"
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", commit):
        return "unknown"
    return "wanted" if commit.lower().startswith(wanted) else "other"


@dataclass
class CommitWatch:
    wanted: str
    first_seen: float | None = None
    answers: int = 0
    other_before: int = 0
    other_after: int = 0
    unknown: int = 0
    last_other_commit: str | None = None

    def record(self, state: str, at: float, commit: str | None = None) -> bool:
        self.answers += 1
        if state == "unknown":
            self.unknown += 1
        elif state == "other":
            if isinstance(commit, str) and not commit.lower().startswith(self.wanted):
                self.last_other_commit = commit.lower()
            if self.first_seen is None:
                self.other_before += 1
            else:
                self.other_after += 1
        elif self.first_seen is None:
            self.first_seen = at
            return True
        return False

    def report(self) -> dict:
        return {
            "wanted": self.wanted,
            "first_seen_s": None if self.first_seen is None else round(self.first_seen, 1),
            "answers": self.answers,
            "other_before_seen": self.other_before,
            "other_after_seen": self.other_after,
            "unknown": self.unknown,
            "last_other_commit": self.last_other_commit,
        }


def short_sha(value: str) -> str:
    value = value.strip().lower()
    if not 7 <= len(value) <= 64 or any(c not in "0123456789abcdef" for c in value):
        raise argparse.ArgumentTypeError("expected 7 to 64 hex characters of a commit SHA")
    return value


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
    parser.add_argument(
        "--commit",
        type=short_sha,
        help="count the new build as seen once a healthy /v1/health returns this commit (full SHA, or a prefix of "
        "at least 7 characters); with --version both must match",
    )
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
    watch = CommitWatch(args.commit) if args.commit else None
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
        if watch is not None:
            status, health = health_of(url, min(args.timeout, 10.0))
            build = commit_state(status, health, watch.wanted)
            if args.version and health.get("version") != args.version and build == "wanted":
                build = "other"
            if watch.record(build, time.monotonic() - origin, health.get("commit")) and switched_at is None:
                switched_at = watch.first_seen
                deadline = min(deadline, time.monotonic() + args.settle)
        elif args.version and switched_at is None and version_of(url, min(args.timeout, 10.0)) == args.version:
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
    if watch is not None:
        report["commit"] = watch.report()
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
