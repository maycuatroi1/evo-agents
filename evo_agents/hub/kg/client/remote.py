"""This machine's side of the hub's knowledge graphs: the kg_* tools answered by the hub's /mcp, kg status, and the
projects a push sends."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import TYPE_CHECKING

from evo_agents.hub.api import route
from evo_agents.hub.client import Hub, HubError
from evo_agents.hub.kg.client.push import PushReport, push_all, push_project

if TYPE_CHECKING:
    from evo_agents.kg.project import Project

BACKENDS = ("auto", "hub")
PROBE_TIMEOUT = 5.0


def local_projects(project: str | None, everything: bool) -> list[tuple[str, Project | Exception]]:
    from evo_agents.kg.project import ProjectError, load_project_at, resolve_project
    from evo_agents.kg.sync import indexed_projects

    if everything:
        found: list[tuple[str, Project | Exception]] = []
        for name, root in indexed_projects():
            try:
                found.append((name, load_project_at(root)))
            except Exception as exc:
                found.append((name, exc if isinstance(exc, ProjectError) else ProjectError(f"{type(exc).__name__}")))
        return found
    loaded = resolve_project(project)
    return [(loaded.name, loaded)]


def push(
    hub: Hub, project: str | None, everything: bool, progress: Callable[[str], None] | None = None
) -> list[PushReport]:
    projects = local_projects(project, everything)
    if everything:
        return push_all(hub, projects, progress)
    return [push_project(hub, loaded, progress) for _, loaded in projects if not isinstance(loaded, Exception)]


def push_json(reports: list[PushReport]) -> dict:
    return {"ok": all(r.ok for r in reports), "projects": [r.to_json() for r in reports]}


class RemoteSession:
    def __init__(
        self,
        hub: Hub,
        project: str | None,
        sink: str,
        run: int | None = None,
        timeout: float | None = None,
        unbound_reason: str | None = None,
    ):
        self.hub = hub
        self.project = project
        self.sink = sink
        self.run = run
        self.timeout = timeout
        self.unbound_reason = unbound_reason

    @property
    def projectless(self) -> bool:
        return self.project is None and self.run is None

    def call(self, name: str, args: dict) -> dict:
        from evo_agents.hub.mcp.proxy import McpClient
        from evo_agents.kg.serve.core import DATA_META, TOOLS, error_result

        if name not in {tool["name"] for tool in TOOLS}:
            return error_result(f"unknown tool {name!r}")
        if self.projectless and name != "kg_more":
            chosen = (args or {}).get("project")
            if not isinstance(chosen, str) or not chosen.strip():
                why = f" ({self.unbound_reason})" if self.unbound_reason else ""
                return error_result(
                    f"this session has no bound project{why}: pass project on this call "
                    "(from harness.yaml hub.project, knowledge.yaml project, or hub_projects), "
                    "or start with --project / EVO_KG_PROJECT"
                )
        try:
            client = McpClient(self.hub.url, self.hub.token or "", self.project, self.sink, run=self.run)
            if self.timeout is not None:
                client.timeout = self.timeout
            return client.call_tool(name, args or {}, {DATA_META: True})
        except HubError as exc:
            return error_result(f"{exc} (hub {self.hub.url})")


def run_project_mismatch(project: str | None) -> str | None:
    from evo_agents.kg.project import ProjectError

    run_project = os.environ.get("EVO_RUN_PROJECT", "").strip()
    if not project or not run_project:
        return None
    try:
        asked = hub_name(project)
    except ProjectError as exc:
        return f"project {project!r}: {exc}"
    if asked == run_project:
        return None
    return (
        f"this run belongs to project {run_project!r} and the hub answers it for that project only: "
        f"--project {asked!r} differs. Drop --project, or ask from a session outside the run"
    )


def open_session(
    backend: str,
    project: str | None,
    sink: str,
    timeout: float | None = None,
    *,
    allow_projectless: bool = False,
):
    from evo_agents.hub.mcp.proxy import run_credentials, session_credentials
    from evo_agents.kg.project import ProjectError, resolve_project
    from evo_agents.kg.serve.core import Session

    run = run_credentials()
    if run is not None:
        refusal = run_project_mismatch(project)
        if refusal is not None:
            return Session(None, sink, error=refusal)
        return RemoteSession(Hub(run.url, run.token), project, sink, run=run.run, timeout=timeout)
    unbound: str | None = None
    try:
        name: str | None = resolve_project(project).name
    except ProjectError as exc:
        explicit = project or os.environ.get("EVO_KG_PROJECT")
        name = project if project and "/" not in project and project not in (".", "..") else None
        if name is None:
            if explicit or not allow_projectless:
                return Session(None, sink, error=f"{exc}. Start the server with --project or set EVO_KG_PROJECT.")
            unbound = str(exc)
    try:
        credentials = session_credentials()  # never a run's token of the hub, which /mcp does not take
    except HubError as exc:
        if unbound is not None:
            return Session(None, sink, error=f"{unbound}. Start the server with --project or set EVO_KG_PROJECT.")
        return Session(None, sink, error=f"the hub: {exc}")
    return RemoteSession(Hub(credentials.url, credentials.token), name, sink, timeout=timeout, unbound_reason=unbound)


def hub_name(project: str | None) -> str:
    from evo_agents.kg.project import ProjectError, resolve_project

    try:
        return resolve_project(project).name
    except ProjectError:
        if project and "/" not in project and project not in (".", ".."):
            return project
        raise


def hub_status(project: str | None, sink: str | None = None, timeout: float | None = None) -> tuple[str, dict]:
    from evo_agents.hub import client  # looked up when asked, so a test's hub is the one used

    name = hub_name(project)
    credentials = client.load_credentials()
    hub = client.Hub(credentials.url, credentials.token)
    body = {"arguments": {}, **({"sink": sink} if sink else {})}
    found = hub.call("POST", route("kg", name, "tools", "kg_status"), body, timeout=timeout) or {}
    if found.get("isError"):
        text = " ".join(block.get("text", "") for block in found.get("content", []))
        raise HubError(text.removeprefix("error: ") or "the hub refused kg_status")
    text = "\n".join(block.get("text", "") for block in found.get("content", []) if block.get("type") == "text")
    return text, found.get("structuredContent") or {"project": name}
