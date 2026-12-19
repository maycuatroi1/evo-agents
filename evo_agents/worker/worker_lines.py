"""One line for a worker as GET /v1/workers lists it (``evo-agents worker list``)."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

FULL_SHA = re.compile(r"([0-9a-f]{40}|[0-9a-f]{64})")
MIN_SHORT = 7


def _span(seconds: int) -> str:
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def _ago(value: str | None, now: datetime) -> str:
    if not value:
        return "never"
    return f"{_span(max(0, int((now - datetime.fromisoformat(value)).total_seconds())))} ago"


def _elapsed(value: object, now: datetime) -> timedelta | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.utcoffset() is None:
        return None
    elapsed = now - moment
    return elapsed if elapsed >= timedelta(0) else None


def _waited(since: object, now: datetime) -> str:
    elapsed = _elapsed(since, now)
    return "" if elapsed is None else f" for {_span(elapsed // timedelta(seconds=1))}"


def _checked(report: dict, now: datetime) -> str:
    elapsed = _elapsed(report.get("checked_at"), now)
    return "" if elapsed is None else f" checked {_span(elapsed // timedelta(seconds=1))} ago"


def _active(worker: dict, report: dict, states: tuple[str, ...]) -> bool:
    return report["state"] in states and worker.get("status") in ("online", "draining")


def _differing(worker: dict, report: dict) -> tuple[str, str] | None:
    if not _active(worker, report, ("current", "waiting")):
        return None
    daemon, hub = report.get("nightly_commit"), (worker.get("nightly") or {}).get("commit")
    if not all(isinstance(sha, str) and FULL_SHA.fullmatch(sha) for sha in (daemon, hub)) or daemon == hub:
        return None
    shared = next(
        (index for index, (a, b) in enumerate(zip(daemon, hub, strict=False)) if a != b), min(len(daemon), len(hub))
    )
    width = max(MIN_SHORT, shared + 1)
    return daemon[:width], hub[:width]


def _waiting(worker: dict, report: dict, now: datetime) -> str:
    if not _active(worker, report, ("waiting",)):
        return ""
    waited = _waited(report.get("since"), now)
    target = report.get("nightly_commit")
    if not isinstance(target, str) or not target or _differing(worker, report):
        return waited
    checked = _checked(report, now)
    return f"{waited}, daemon target {target[:7]}{checked}" if checked else f"{waited} to {target[:7]}"


def _differing_targets(worker: dict, report: dict, now: datetime) -> str:
    shorts = _differing(worker, report)
    if shorts is None:
        return ""
    checked = _checked(report, now) if report["state"] == "waiting" else ""
    return f", daemon target {shorts[0]}{checked}, hub nightly {shorts[1]}"


def _updating(worker: dict, now: datetime) -> str:
    if worker.get("version_locked"):
        return "version locked"
    report = worker.get("self_update") or {}
    if not report.get("state"):
        return "self-update not reported"
    reason = f" ({report['reason']})" if report.get("reason") else ""
    return (
        f"self-update {report['state']}{reason}{_waiting(worker, report, now)}{_differing_targets(worker, report, now)}"
    )


def _health(worker: dict) -> str:
    health = worker.get("health") or {}
    parts = []
    disk = health.get("disk") or {}
    if isinstance(disk.get("free_gb"), int | float):
        pct = f" ({disk['free_pct']:g}%)" if isinstance(disk.get("free_pct"), int | float) else ""
        parts.append(f"disk {disk['free_gb']:g} GB free{pct}")
    logins = health.get("logins") or {}
    if logins:
        parts.append("login " + " ".join(f"{name}={state}" for name, state in sorted(logins.items())))
    return "".join(f", {part}" for part in parts)


def _red_networks(worker: dict, now: datetime) -> str:
    red = [
        f"{network['project']}/{network['name']} {network.get('error') or '?'} {_ago(network.get('probed_at'), now)}"
        for network in worker.get("red_networks") or ()
    ]
    return f", network red: {'; '.join(red)}" if red else ""


def describe(worker: dict, now: datetime) -> str:
    version = worker.get("agent_version") or "?"
    if worker.get("agent_commit"):
        version += f" at {worker['agent_commit'][:7]}"
    shared = ", shared" if worker.get("shared") else ""
    if worker.get("ready") is False:
        shared += f", not ready: {worker.get('ready_reason') or '?'}"
    if worker.get("quarantined_until"):
        shared += f", quarantined until {worker['quarantined_until']} ({worker.get('lost_runs', 0)} runs lost)"
    return (
        f"#{worker['id']} {worker['owner']}/{worker['name']} on {worker.get('hostname') or '?'}: {worker['status']}"
        f"{shared}, evo-agents {version}, {_updating(worker, now)}, {worker.get('held_runs', 0)} of "
        f"{worker.get('slots', 0)} slot(s) held{_health(worker)}{_red_networks(worker, now)}, last heartbeat "
        f"{_ago(worker.get('last_heartbeat_at'), now)}"
    )
