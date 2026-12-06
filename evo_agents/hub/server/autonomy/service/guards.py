"""The K8 and K12 guards on routes that keep credentials or rules, for writes made with a run's credential."""

from __future__ import annotations

from fastapi import Depends, Request

from evo_agents.hub.autonomy.levels import ACTING, ASK, refusal
from evo_agents.hub.server import audit
from evo_agents.hub.server.autonomy.service import ledger as autonomy_ledger
from evo_agents.hub.server.autonomy.service import runs as run_autonomy
from evo_agents.hub.server.autonomy.service.ledger import ALLOWED, REFUSED
from evo_agents.hub.server.base.errors import Forbidden
from evo_agents.hub.server.security import CurrentUser, Principal

READS = ("GET", "HEAD", "OPTIONS")
ASK_HINT = (
    "ask your principal with ask_member, with recommended and recommended_reason, and reversible (with undo when it "
    "can be undone): they make the change themself, or change your autonomy"
)


async def held(request: Request, user: Principal, klass: str) -> None:
    run_id = user.acts_for_run
    if run_id is None or request.method in READS:
        return
    route = getattr(request.scope.get("route"), "path", request.url.path)
    engine = request.app.state.engine
    async with engine.begin() as conn:  # the audit row stays: the refusal is raised once it is written
        found = await run_autonomy.recheck(conn, run_id)
        choice = None if found is None else found.classes[klass]
        if choice is None:
            return
        act = f"{request.method} {route}"
        result = ALLOWED if choice.mode in ACTING else REFUSED
        await autonomy_ledger.record(conn, run_id, klass, choice.mode, result, act, token_id=user.token_id)
        if choice.mode in ACTING:
            return
        await audit.record(
            conn,
            actor_id=user.user_id,
            token_id=user.token_id,
            action=audit.AUTONOMY_REFUSED,
            target=f"run:{run_id} {klass} {request.method} {route} mode={choice.mode} source={choice.source}",
        )
    why = f"{request.method} {route}: {refusal(klass, choice.mode, choice)}"
    raise Forbidden(f"{why}; {ASK_HINT}" if choice.mode == ASK else why)


async def _k8(request: Request, user: CurrentUser) -> None:
    await held(request, user, "K8")


async def _k12(request: Request, user: CurrentUser) -> None:
    await held(request, user, "K12")


K8 = Depends(_k8)
K12 = Depends(_k12)
