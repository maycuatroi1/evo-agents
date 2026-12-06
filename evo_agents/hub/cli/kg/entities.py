"""``evo-agents hub kg entities``: answer, inside a run, the entity requests a hub build left to Claude Code."""

from __future__ import annotations

import os
import sys

from evo_agents.clikit import Arg, Result, Text, returns_object
from evo_agents.hub.cli import positive
from evo_agents.hub.cli.base import HubCommand, HubContext
from evo_agents.hub.cli.kg.resources import KG_PROJECT, KgResource
from evo_agents.kg import claude_code

BATCH = 20
STOPPED_EXIT = 3
NO_CLAUDE = "claude is not installed here: run this inside a run of the project's agent pool"


class KgEntities(KgResource):
    collection = "entities"

    def requests(self) -> list[dict]:
        return (self.call("GET", "requests") or {}).get("requests") or []

    def answers(self, answers: dict[str, dict]) -> int:
        return int((self.call("POST", "answers", body={"answers": answers}) or {}).get("kept") or 0)


def done_json(project: str, requests: int = 0) -> dict:
    return {"project": project, "requests": requests, "answered": 0, "kept": 0, "failed": 0, "stopped": None}


def answer_all(hub, project: str, limit: int | None = None, answer=claude_code.answer) -> dict:
    entities = KgEntities(hub, project)
    requests = entities.requests()
    done = done_json(project, len(requests))
    batch: dict[str, dict] = {}

    def post() -> None:
        if batch:
            done["kept"] += entities.answers(dict(batch))
            batch.clear()

    for request in requests:
        if limit is not None and done["answered"] + done["failed"] >= limit:
            break
        try:
            got = answer(request)
        except claude_code.ClaudeStop as stop:
            done["stopped"] = stop.kind
            break
        except claude_code.ClaudeError:
            done["failed"] += 1
            continue
        batch[request["key"]] = got
        done["answered"] += 1
        if len(batch) >= BATCH:
            post()
    post()
    return done


class NoClaude(Exception):
    pass


class KgEntitiesCommand(HubCommand):
    name = "entities"
    help = "answer with Claude Code, in a run of the project's agent pool, the entity requests of its latest build"
    arguments = (
        KG_PROJECT,
        Arg("--limit", type=positive, help="calls of Claude Code at most (default: every request)"),
    )
    output = returns_object("project", "requests", "answered", "kept", "failed", "stopped")

    def run(self, ctx: HubContext) -> Result:
        hub = ctx.hub
        if not claude_code.available():
            raise NoClaude(NO_CLAUDE)
        env = claude_code.with_run_login(os.environ)
        done = answer_all(hub, ctx.project, ctx.args.limit, answer=lambda request: claude_code.answer(request, env=env))
        line = (
            f"{done['answered']} of {done['requests']} entity request(s) of {ctx.project} answered, "
            f"{done['kept']} kept by the hub, {done['failed']} failed"
            + (f"; stopped: {done['stopped']}, the rest waits for the next run" if done["stopped"] else "")
        )
        return Result(done, Text(line), STOPPED_EXIT if done["stopped"] else 0)

    def failed(self, exc: Exception) -> int | None:
        if not isinstance(exc, NoClaude):
            return super().failed(exc)
        print(f"error: {exc}", file=sys.stderr)
        return 1


ENTITIES = KgEntitiesCommand()
NODES = (ENTITIES,)
