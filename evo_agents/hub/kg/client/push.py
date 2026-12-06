"""``evo-agents hub kg push`` and ``kg sync --push``: send the runs of a project's corpus that the hub lacks
(docs/hub.md, Knowledge graphs)."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

from evo_agents.hub.api import paths, route
from evo_agents.hub.client import Hub, HubError, Unreachable, put_presigned
from evo_agents.hub.kg.protocol import knowledge_config, log_header, run_id_of, without_names
from evo_agents.infra.retry import RetryPolicy, Steps
from evo_agents.kg.project import Project, ProjectError

MiB = 1024 * 1024
COMMIT_BATCH = 100
COMMIT_BYTES = 256 * MiB
PARALLEL_PUTS = 8
BASE_TIMEOUT = 30.0
SECONDS_PER_UPLOAD = 0.5
READ_BYTES_PER_SECOND = 8 * MiB
LOG_READ_BYTES_PER_SECOND = 1 * MiB
SETTLE_INTERVAL_SECONDS = 5.0
RUN_ATTEMPTS = 3
RETRY_DELAYS = (10.0, 30.0)
TRANSIENT = frozenset({408, 429, 502, 503, 504})
CHUNK = 1024 * 1024
STOPS_PROJECT = (403, 404)


@dataclass
class PushReport:
    project: str
    local_runs: int = 0
    present: int = 0
    pushed: list[str] = field(default_factory=list)
    blobs: int = 0
    errors: list[str] = field(default_factory=list)
    kept: dict[str, int] = field(default_factory=dict)
    skipped: str | None = None
    build: dict | None = None

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_json(self) -> dict:
        return {
            "project": self.project,
            "ok": self.ok,
            "local_runs": self.local_runs,
            "present": self.present,
            "pushed": self.pushed,
            "blobs": self.blobs,
            "errors": self.errors,
            "kept": self.kept,
            "skipped": self.skipped,
            "build": self.build,
        }

    def summary_line(self) -> str:
        if self.skipped:
            return f"project {self.project}: skipped, {self.skipped}"
        line = (
            f"project {self.project}: pushed {len(self.pushed)} run(s) and {self.blobs} blob(s); "
            f"{self.present} of {self.local_runs} run(s) were on the hub already"
        )
        if self.kept:
            sources = ", ".join(sorted(self.kept))
            line += f"; {sum(self.kept.values())} run(s) of {sources} stay here, above what the hub sink clears"
        if self.build:
            line += f"; build {self.build.get('id')} {self.build.get('status')}"
        return line


def commit_timeout(uploads: int, size: int) -> float:
    return BASE_TIMEOUT + uploads * SECONDS_PER_UPLOAD + size / READ_BYTES_PER_SECOND


def log_timeout(size: int) -> float:
    return BASE_TIMEOUT + size / LOG_READ_BYTES_PER_SECOND


def transient(exc: HubError) -> bool:
    return isinstance(exc, Unreachable) or exc.status in TRANSIENT


PUT_RETRY = RetryPolicy(Steps((1.0, 5.0)), 3, lambda exc: isinstance(exc, HubError) and transient(exc))


def unanswered(exc: HubError) -> bool:
    return (isinstance(exc, Unreachable) and not exc.refused) or exc.status in (502, 504)


def batches(sizes: dict[str, int]) -> Iterator[list[str]]:
    batch: list[str] = []
    total = 0
    for digest, size in sizes.items():
        if batch and (len(batch) >= COMMIT_BATCH or total + size > COMMIT_BYTES):
            yield batch
            batch, total = [], 0
        batch.append(digest)
        total += size
    if batch:
        yield batch


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def member_routes(project: str) -> tuple[str, str]:
    return route("kg", project), paths.BLOBS


def worker_routes(project: str) -> tuple[str, str]:
    base = route("worker/kg", project)
    return base, f"{base}/blobs"


class Pusher:
    def __init__(
        self,
        hub: Hub,
        project: Project,
        *,
        progress: Callable[[str], None] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        routes: tuple[str, str] | None = None,
        send_config: bool = True,
    ):
        self.hub = hub
        self.project = project
        self.name = project.name
        self.base, self.blobs = routes or member_routes(project.name)
        self.send_config = send_config
        self.progress = progress
        self.sleep = sleep
        self.clock = clock

    def _say(self, line: str) -> None:
        if self.progress is not None:
            self.progress(line)

    def _retrying(self, what: str, attempt: Callable[[bool], object]):
        for number in range(1, RUN_ATTEMPTS + 1):
            try:
                return attempt(number > 1)
            except HubError as exc:
                if number == RUN_ATTEMPTS or not transient(exc):
                    raise
                delay = RETRY_DELAYS[min(number, len(RETRY_DELAYS)) - 1]
                self._say(f"{what}: {exc}; trying again in {delay:g}s (attempt {number + 1} of {RUN_ATTEMPTS})")
                self.sleep(delay)
        raise AssertionError("unreachable")

    def _put(self, url: str, path: Path) -> None:
        PUT_RETRY.call(lambda: put_presigned(url, path), sleep=self.sleep)

    def _held_within(self, hashes: list[str], wait: float) -> bool:
        deadline = self.clock() + wait
        while True:
            try:
                missing = self.hub.call("POST", f"{self.base}/blobs/check", {"sha256": hashes})["missing"]
            except HubError:
                return False
            if not missing:
                return True
            if self.clock() + SETTLE_INTERVAL_SECONDS > deadline:
                return False
            self.sleep(SETTLE_INTERVAL_SECONDS)

    def _commit(self, tickets: list[dict], sizes: dict[str, int]) -> None:
        hashes = [ticket["sha256"] for ticket in tickets]
        timeout = commit_timeout(len(tickets), sum(sizes[digest] for digest in hashes))
        body = {"project": self.name, "upload_ids": [ticket["upload_id"] for ticket in tickets]}
        try:
            self.hub.call("POST", f"{self.blobs}/commit", body, timeout=timeout)
        except HubError as exc:
            if not unanswered(exc) or not self._held_within(hashes, timeout):
                raise

    def _upload_blobs(self, corpus, hashes: list[str], report: PushReport, label: str) -> None:
        paths = {}
        for digest in dict.fromkeys(hashes):
            path = corpus.blob_path(f"sha256:{digest}")
            if not path.is_file():
                raise HubError(f"blob {digest} is missing from the corpus at {corpus.root}")
            paths[digest] = path
        sizes = {digest: path.stat().st_size for digest, path in paths.items()}
        done = 0
        for batch in batches(sizes):
            items = [{"sha256": digest, "size": sizes[digest], "kind": "kg-blob"} for digest in batch]
            asked = self.hub.call("POST", f"{self.blobs}/uploads", {"project": self.name, "items": items})
            tickets = asked["uploads"]
            if tickets:
                with ThreadPoolExecutor(max_workers=PARALLEL_PUTS, thread_name_prefix="kg-push") as pool:
                    list(pool.map(lambda ticket: self._put(ticket["url"], paths[ticket["sha256"]]), tickets))
                self._commit(tickets, sizes)
            report.blobs += len(tickets)
            done += len(batch)
            self._say(f"{label}: {done}/{len(sizes)} blob(s) on the hub")

    def push_run(
        self, corpus, path: Path, run_id: str, report: PushReport, label: str = "", again: bool = False
    ) -> None:
        label = label or f"run {run_id}"
        digest, size = _sha256(path), path.stat().st_size
        asked = self.hub.call(
            "POST",
            f"{self.blobs}/uploads",
            {"project": self.name, "items": [{"sha256": digest, "size": size, "kind": "kg-log"}]},
        )
        if asked["uploads"]:
            (ticket,) = asked["uploads"]
            self._put(ticket["url"], path)
            body = {"run_id": run_id, "log_upload_id": ticket["upload_id"]}
        else:
            body = {"run_id": run_id, "log_sha256": digest}
        state = self.hub.call("POST", f"{self.base}/runs", body, timeout=log_timeout(size))
        if state["status"] == "ingested":
            if again:
                report.pushed.append(run_id)
            else:
                report.present += 1
            corpus.record_on_hub([run_id], self.hub.url)
            self._say(f"{label}: on the hub already")
            return
        if state["missing"]:
            self._say(f"{label}: {len(set(state['missing']))} blob(s) to send")
            self._upload_blobs(corpus, state["missing"], report, label)
        committed = self.hub.call("POST", f"{self.base}/runs/{run_id}/commit")
        report.pushed.append(run_id)
        corpus.record_on_hub([run_id], self.hub.url)
        if committed.get("build"):
            report.build = committed["build"]
        self._say(f"{label}: ingested")

    def push_log(self, corpus, path: Path, run_id: str, report: PushReport) -> None:
        label = f"run {run_id}"
        self._retrying(label, partial(self.push_run, corpus, path, run_id, report, label))

    def put_config(self) -> None:
        self._send_config(f"project {self.name}", knowledge_config(self.project))

    def _uncleared_source(self, path: Path) -> str | None:
        header = log_header(path)
        source = header.get("source") if header else None
        if not isinstance(source, str):
            return None
        return source if self.project.policy.hub_clears(source) is False else None

    def _send_config(self, where: str, config: dict) -> None:
        def put(body: dict):
            return self._retrying(where, lambda again: self.hub.call("PUT", f"{self.base}/config", body))

        try:
            put(config)
        except HubError as exc:
            if exc.status != 422 or "must stay on the machine" not in str(exc):
                raise
            put(without_names(config))  # a hub older than the repo and ref of a source

    def push(self) -> PushReport:
        report = PushReport(self.name)
        try:
            config = knowledge_config(self.project)
        except ProjectError as exc:
            report.errors.append(str(exc))
            return report
        corpus = self.project.corpus()
        try:
            logs = sorted((run_id, path) for path in corpus.log_dir.iterdir() if (run_id := run_id_of(path)))
            report.local_runs = len(logs)
            where = f"project {self.name}"
            if self.send_config:
                self._send_config(where, config)
            held = set(self._retrying(where, lambda again: self.hub.call("GET", f"{self.base}/runs"))["ingested"])
            corpus.record_on_hub(sorted(held.intersection(run_id for run_id, _ in logs)), self.hub.url)
            todo = []
            for run_id, path in logs:
                if run_id in held:
                    report.present += 1
                    continue
                source = self._uncleared_source(path)
                if source is not None:
                    report.kept[source] = report.kept.get(source, 0) + 1
                    continue
                todo.append((run_id, path))
            self._say(f"{where}: {len(todo)} run(s) to push, {report.present} of {len(logs)} on the hub already")
            for number, (run_id, path) in enumerate(todo, 1):
                label = f"[{number}/{len(todo)}] run {run_id}"
                try:
                    self._retrying(label, partial(self.push_run, corpus, path, run_id, report, label))
                except HubError as exc:
                    if exc.status == 401:
                        raise
                    report.errors.append(f"run {run_id}: {exc}")
                    if exc.status is None or exc.status in STOPS_PROJECT or exc.status >= 500:
                        break
        except HubError as exc:
            report.errors.append(str(exc))
            if exc.status == 401:
                raise
        finally:
            corpus.close()
        return report


def push_project(hub: Hub, project: Project, progress: Callable[[str], None] | None = None) -> PushReport:
    return Pusher(hub, project, progress=progress).push()


def pushable(project: dict) -> str | None:
    if project.get("role") not in ("writer", "admin"):
        return "pushing needs the writer role on it"
    if not any(sink.get("kind") == "hub" for sink in project.get("sinks") or []):
        return "its knowledge.yaml declares no sink of kind hub"
    return None


def push_all(
    hub: Hub, projects: list[tuple[str, Project | Exception]], progress: Callable[[str], None] | None = None
) -> list[PushReport]:
    listed = {p["name"]: p for p in hub.call("GET", paths.PROJECTS)}
    reports = []
    for name, project in projects:
        if name not in listed:
            reports.append(PushReport(name, skipped="not on the hub, or not visible to you"))
        elif (reason := pushable(listed[name])) is not None:
            reports.append(PushReport(name, skipped=reason))
        elif isinstance(project, Exception):
            reports.append(PushReport(name, errors=[f"the project does not load here: {project}"]))
        else:
            reports.append(push_project(hub, project, progress))
    return reports
