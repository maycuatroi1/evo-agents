"""Committing what a run's agent left, and telling the run's owner about a push."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from evo_agents.worker import gitops
from evo_agents.worker.hubapi import HubProblem, Unreachable, hub_retry
from evo_agents.worker.runner import authorship
from evo_agents.worker.runner.common import HARD_STOP_TRIES, log, wait_or

if TYPE_CHECKING:
    from evo_agents.worker.runner.context import Run

CHAT_SUBJECT = "commit what the agent left in a chat run"
MAX_LEFT_OUT_NAMED = 20
MAX_LEFT_OUT_LISTED = 200


async def commit(run: Run, path: Path, repo: str | None = None) -> bool:
    subject = CHAT_SUBJECT if run.spec.get("kind") == "chat" else run.title
    message = f"run #{run.id}: {subject}"
    author = authorship.agent_author(run.spec, authorship.hub_url(run))
    full = authorship.commit_message(run.spec, message)
    committed = await gitops.commit_run(path, full, author=author.flag if author else None)
    extra = {"repo": repo} if repo else {}
    where = f" in {repo}" if repo else ""
    if committed.left_out:
        left = committed.left_out
        shown = ", ".join(left[:MAX_LEFT_OUT_NAMED])
        more = f" and {len(left) - MAX_LEFT_OUT_NAMED} more" if len(left) > MAX_LEFT_OUT_NAMED else ""
        run.note(
            f"Left out of the commit{where}, as what a hook or a plan export wrote rather than the agent's work: "
            f"{shown}{more}.",
            left_out=list(left[:MAX_LEFT_OUT_LISTED]),
            **extra,
        )
    if committed.made:
        run.note(f"Committed what the agent left{where or ' uncommitted'} as {message}.", **extra)
    return committed.made


async def send_notice(run: Run, body: dict, what: str) -> None:
    try:
        await hub_retry(HARD_STOP_TRIES + 1).acall(
            lambda: run.daemon.hub.notice(run.id, body),  # pyright: ignore[reportOptionalMemberAccess]
            sleep=lambda seconds: wait_or(run.daemon.hard_stop, seconds),
        )
    except Unreachable:
        pass
    except HubProblem as exc:
        log.warning("notice not sent", extra={"run_id": run.id, "error": str(exc)})
    else:
        run.note(f"Notified the owner of {what}.")
        return
    run.note(f"The notice of {what} was not sent.")
