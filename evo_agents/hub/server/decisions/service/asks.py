"""An agent's question: the gate it passes before the hub keeps anything of it (``admit_ask``), the decision stored with
its notification and its event (``store_decision``), and a credential request the hub may answer itself
(``_ask_credential``, ``_ask_access`` for one that asks for the owner's hub account alone). ``ask`` is the worker's route.

A question of reach and a credential request the hub did not answer itself (``decision_asks.for_orchestrator``), of a
project whose default system's ops are on and not paused (``ops_queue.holds_decisions``), wait in the ops queue before
the person asked is told: their ``decision.opened`` becomes an item of a batch, whose Orchestrator does the step with
the owner's rights and answers (``ops.service.actions.answer_decision``). The person is told (``pass_on``) when the
Orchestrator asks the owner the batch's one decision, or when the batch's thread ended with the decision still open.
A decision of an ops thread's own run is never held: no batch would take it."""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import decision_asks
from evo_agents.hub.autonomy import card as autonomy_card
from evo_agents.hub.autonomy import levels as autonomy_levels
from evo_agents.hub.autonomy.card import DECISION_CATEGORIES
from evo_agents.hub.autonomy.levels import AUTO
from evo_agents.hub.credentials import requests as credential_requests
from evo_agents.hub.plans.core import PlanProblem, step_index, step_key
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import principals
from evo_agents.hub.server.base.errors import Conflict, Unprocessable
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.credentials.service import resolver as credential_resolver
from evo_agents.hub.server.decisions import repository
from evo_agents.hub.server.decisions.models import Decision, DecisionAsk, OptionIn
from evo_agents.hub.server.decisions.service import precedents, rules, twins
from evo_agents.hub.server.decisions.service.answers import answer_access_by_hub, answer_by_hub, card_moved
from evo_agents.hub.server.decisions.service.reads import decision_view
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.ops.repository import batches as ops_queue
from evo_agents.hub.server.ops.repository import events as ops_events
from evo_agents.hub.server.outputs.service.store import link_decision
from evo_agents.hub.server.runs.service import access as run_access
from evo_agents.hub.server.runs.service.plan_runs import held_plan_run
from evo_agents.hub.server.runs.service.state import write_event
from evo_agents.hub.server.security import Principal

log = logging.getLogger("evo_agents.hub.server.decisions")  # the name its log lines have always had

MAX_OPEN_DECISIONS = 20  # a run's agent asks at most this many before one is answered

# The kinds of run whose agent the hub holds to asking for a credential with a credential request, and to doing on its
# own what its autonomy card leaves to it: the agents that follow a plan or write one. A chat run asks triage alone, and a local run asks on a route of its own (runs.routes.local).
CREDENTIAL_GATED_KINDS = ("plan", "author")
# The kinds of run whose agent asks its owner only what the owner alone can answer, and says why (``owner_only``, one of
# ``decision_asks.OWNER_ONLY_REASONS``): a credential request carries none, and a wait does not come through here.
OWNER_ONLY_GATED_KINDS = ("plan", "author", "chat")
DECIDE_YOURSELF = (
    'Decide it yourself, and write the choice, why and how to undo it on a line that starts with "Decision:" in the '
    "evidence of the step (in a chat run, in your reply)."
)


def _asked_step(run_id: int, plan, key: str | None) -> str | None:
    """The key the plan gives the step ``key`` names (an id or an order); 422 when the plan has no such step."""
    if key is None:
        return None
    try:
        index = step_index(plan, key)
    except (PlanProblem, TypeError) as exc:
        raise Unprocessable(f"run {run_id}: {exc}; a decision is about a step of the run's plan") from None
    return step_key(plan["steps"][index], index)


async def _step_of_run(conn: AsyncConnection, run_id: int, row, key: str | None) -> str | None:
    """The step of its plan a decision of run ``run_id`` (``row``, as ``held_plan_run`` reads it) is about; 422 for a
    step its plan does not have, and for any step of an author run that has put no plan yet."""
    if row.plan_id is None:
        if key is not None:
            raise Unprocessable(
                f"{row.kind} run {run_id} has put no plan on the hub yet, so it has no step {key!r}: leave out "
                "step_key, or put the plan first",
            )
        return None
    current = await repository.plan_of(conn, row.project_id, row.plan_id)
    return _asked_step(run_id, current.body if current else {}, key)


def about_run(run_id: int, kind: str, title: str | None) -> str:
    """What a decision of run ``run_id`` is about when it has no plan: the author run and its title."""
    shown = f"{kind} run #{run_id}"
    return shown + (f", {NOTIFIER.one_line(title)}" if title else "")


async def _notify_asked(
    conn: AsyncConnection, row, run_id: int, decision_id: int, key: str | None, body, asked: int
) -> None:
    """Tell ``asked``, the person the decision just asked goes to, of it: what it is about, its plan and step, or for
    an author run without a plan, the run and its title, and who it is asked of."""
    title = await repository.run_title(conn, run_id)
    login = await repository.login_of(conn, asked)
    if row.plan_id is not None:
        about = f"plan {row.plan_id}" + (f", step {key}" if key else "")
    else:
        about = about_run(run_id, row.kind, title)
    who = "Run" if row.kind == "plan" else f"{row.kind.capitalize()} run"
    await NOTIFIER.notify(
        conn,
        user_id=asked,
        kind="decision",
        project_id=row.project_id,
        run_id=run_id,
        decision_id=decision_id,
        title=f"{who} #{run_id} asks: {NOTIFIER.one_line(body.question)}",
        body=f"{body.question.strip()}\n\n{body.category} decision for {about} in project {row.name}, asked of {login}.",
        link=NOTIFIER.decision_link(decision_id),
    )


async def _held_for_ops(conn: AsyncConnection, project_id: int, run_id: int, body: DecisionAsk) -> bool:
    """Whether the decision ``body`` asks for run ``run_id`` waits in the ops queue of the project before the person
    asked is told, as the module's docstring says."""
    if not decision_asks.for_orchestrator(body.owner_only, body.credential_request):
        return False
    return await ops_queue.holds_decisions(conn, project_id) and not await ops_queue.ops_run(conn, run_id)


async def pass_on(conn: AsyncConnection, decision_id: int) -> bool:
    """Tell the person asked of decision ``decision_id``, held for the Orchestrator, once it is still open and they
    were not told of it yet; whether they were told now."""
    row = await repository.asked_row(conn, decision_id)
    if row is None or row.state != "open" or await repository.told_of(conn, decision_id, [row.asked]):
        return False
    await _notify_asked(conn, row, row.run_id, decision_id, row.step_key, row, row.asked)
    log.info("decision passed on by ops", extra={"decision_id": decision_id, "run_id": row.run_id})
    return True


async def store_decision(
    conn: AsyncConnection, run_id: int, row, body: DecisionAsk, *, wake: dict | None = None, quiet: bool = False
) -> Decision:
    """Store the decision ``body`` asks for run ``run_id``, whose row the caller holds locked, in the caller's
    transaction, with the outputs of the run it names, notify the run's owner and log it: ``row`` is what
    ``held_plan_run`` reads, or for a local run (``runs.routes.local``) the same columns. 409 past MAX_OPEN_DECISIONS open,
    422 for a step the plan does not have or an output of another run. A wait (``run_waits``) gives ``wake``, its
    columns wake_at and wake_on, and notifies nobody: it asks nobody anything. So does a credential request the hub
    answers itself (``quiet``, ``_ask_credential``). A decision that asks someone writes ``decision.opened`` too
    (``ops_events``), unless an answer rule of the project answers it at once (``rules``), an open decision asks the
    same thing already (``twins``): it is merged into that one, whose person alone is told, or a person answered the
    same thing lately, whose answer the hub gives it at once (``precedents``). A decision held for the Orchestrator
    (``_held_for_ops``) writes ``decision.opened`` and tells nobody yet."""
    if await repository.open_count(conn, run_id) >= MAX_OPEN_DECISIONS:
        raise Conflict(
            f"run {run_id} has {MAX_OPEN_DECISIONS} decisions open already: wait for an answer before asking more",
        )
    key = await _step_of_run(conn, run_id, row, body.step_key)
    await checked_label(conn, run_id, body.label)
    # A credential request asks the run's owner for what is theirs alone to give: a value, their account.
    asked = row.dispatched_by if body.credential_request is not None else await principals.asked_of(conn, run_id)
    rule = primary = precedent = None
    if wake is None and not quiet:
        rule = await rules.matching(conn, row.project_id, row.kind, body)
        if rule is None and twins.merges(row.kind, body):
            primary = await twins.primary_for(conn, row.project_id, run_id, asked, body)
        if rule is None and primary is None:
            precedent = await precedents.matching(conn, row.project_id, run_id, row.kind, asked, body)
    values = {
        "run_id": run_id,
        "project_id": row.project_id,
        "plan_id": row.plan_id,
        "step_key": key,
        "category": body.category,
        "question": body.question,
        "context": body.stored_context(),
        "options": body.stored_options(),
        **body.stored_extras(),
        "asked_of": asked,
        "merged_into": primary,
        **(wake or {}),
    }
    decision_id = await repository.insert_decision(conn, values)
    await link_decision(conn, run_id, decision_id, body.output_ids)
    if wake is None and not quiet and rule is None and primary is None and precedent is None:
        if not await _held_for_ops(conn, row.project_id, run_id, body):
            await _notify_asked(conn, row, run_id, decision_id, key, body, asked)
        await ops_events.decision_opened(
            conn,
            project_id=row.project_id,
            decision_id=decision_id,
            category=body.category,
            run_id=run_id,
            asked_of=asked,
        )
    shown = f"decision #{decision_id} asked ({body.category}): {NOTIFIER.one_line(body.question)}"
    said = {"id": decision_id, "category": body.category, "step": key}
    if primary is not None:
        shown += f"; decision #{primary} asks the same already, and its answer answers this one"
        said["merged_into"] = primary
    await write_event(conn, run_id, {"text": shown, "decision": said})
    await card_moved(conn, decision_id)
    if rule is not None:
        await rules.answer_by_rule(conn, decision_id, run_id, row.kind, body, rule)
    elif precedent is not None:
        await precedents.answer_by_precedent(conn, decision_id, run_id, row.kind, body, precedent)
    return await decision_view(conn, decision_id)


async def checked_label(conn: AsyncConnection, run_id: int, label: str | None) -> None:
    """422 unless ``label``, the label a decision of run ``run_id`` asks with, is a level of the run's project's ladder
    at most the level the grant of the run's owner on the project reaches (the run's maximum); no label passes."""
    if label is None:
        return
    row = await repository.label_reach(conn, run_id)
    levels = list(row.levels or [])
    if label not in levels:
        raise Unprocessable(
            f"run {run_id}: {label!r} is not a level of project {row.name}, whose levels are "
            f"{', '.join(levels) or 'none'}: label the decision with one of them, or leave the label out",
        )
    reach = levels.index(row.max_level) if row.max_level in levels else -1
    if levels.index(label) > reach:
        raise Unprocessable(
            f"run {run_id}: the label {label} is above what the run reaches in project {row.name}, which is up to "
            f"{row.max_level or 'no level'}: label the decision at most that, or leave the label out",
        )


def _in_its_category(run_id: int, kind: str, category: str) -> None:
    """422 unless ``category`` is one the agent of a run of ``kind`` asks in: a chat run asks only
    ``runs.CHAT_DECISION_CATEGORY``, the other kinds those of ``DECISION_CATEGORIES``."""
    if (kind == "chat") != (category == runs.CHAT_DECISION_CATEGORY):
        if kind == "chat":
            allowed = f"only {runs.CHAT_DECISION_CATEGORY!r}"
        else:
            allowed = ", ".join(DECISION_CATEGORIES)
        raise Unprocessable(f"run {run_id} is a {kind} run: its agent asks decisions of {allowed}, not {category!r}")


def admit_owner_only(run_id: int, kind: str, body: DecisionAsk, card: autonomy_card.Card | None = None) -> None:
    """The gate of a question the agent of a run of ``kind`` asks its owner (OWNER_ONLY_GATED_KINDS), but a credential
    request: 409 without a reason only the owner answers (``owner_only``), and for the reason card when the card of
    the run leaves the class of the category at no ask (``autonomy_card.class_at_ask``), each reason telling the agent
    to decide it itself; 422 for a question of ``decision_asks.RECOMMENDED_CATEGORIES`` without a recommendation and
    its reason (but for ``decision_asks.NO_RECOMMENDATION_REASONS``), or without saying whether it can be undone."""
    if kind not in OWNER_ONLY_GATED_KINDS or body.credential_request is not None:
        return
    reason = body.owner_only
    if reason is None:
        log.info("decision refused: no owner-only reason", extra={"run_id": run_id, "category": body.category})
        raise Conflict(
            f"run {run_id}: the owner is asked only what the owner alone can answer, and the question gives no reason "
            f"for it: ask with --owner-only REASON, one of {', '.join(decision_asks.OWNER_ONLY_REASONS)}, when one "
            f"holds. Else the choice is yours. {DECIDE_YOURSELF}"
        )
    if reason == decision_asks.CARD_REASON and autonomy_card.class_at_ask(card, body.category) is None:
        log.info("decision refused: card reason off ask", extra={"run_id": run_id, "category": body.category})
        raise Conflict(
            f"run {run_id}: the reason card holds for a class your autonomy card leaves at ask, and it leaves the "
            f"class of {body.category!r} at no ask (or {body.category!r} is of no class). Give another reason when "
            f"one holds; else the choice is yours. {DECIDE_YOURSELF}"
        )
    if body.category not in decision_asks.RECOMMENDED_CATEGORIES:
        return
    missing = []
    if reason not in decision_asks.NO_RECOMMENDATION_REASONS and (
        body.recommended is None or body.recommended_reason is None
    ):
        missing.append("--recommended KEY with --recommended-reason TEXT")
    if body.reversible is None or (body.reversible and body.undo is None):
        missing.append("--reversible yes with --undo TEXT, or --reversible no")
    if missing:
        raise Unprocessable(
            f"run {run_id}: a question of {body.category} carries {' and '.join(missing)}, so the project's autopilot "
            "can answer it when it can be undone"
        )


def admit_ask(run_id: int, kind: str, body: DecisionAsk, card: autonomy_card.Card | None = None) -> None:
    """The gate of a decision the agent of a run of ``kind`` asks, before the hub stores anything of it: 422 for a
    category the run does not ask in (``_in_its_category``), and for a question of a plan run or an author run that
    asks in words for a credential's value (``credential_requests.prose_credential``), whose reason names the command
    that asks it as a credential request; 409 for a question of such a run about a class its autonomy ``card`` leaves to
    the agent (``autonomy_card.left_to_agent``), whose reason quotes the card's rule; then the gate of the reason only
    the owner answers (``admit_owner_only``), for a chat run too. A refused question is kept nowhere: the reason
    repeats a variable's name or the card's line at most, and the log line says the run, the category and the class
    alone."""
    _in_its_category(run_id, kind, body.category)
    if kind not in CREDENTIAL_GATED_KINDS or body.credential_request is not None:
        admit_owner_only(run_id, kind, body, card)
        return
    refusal = credential_requests.prose_credential(body.category, body.question, body.context)
    if refusal is not None:
        log.info("decision refused: credential in prose", extra={"run_id": run_id, "category": body.category})
        raise Unprocessable(f"run {run_id}: {refusal}")
    left = autonomy_card.left_to_agent(card, body.category, body.question) or autonomy_card.category_left_to_agent(
        card, body.category
    )
    if left is not None:
        klass, rule = left
        log.info(
            "decision refused: autonomy leaves it to the agent",
            extra={"run_id": run_id, "category": body.category, "class": klass},
        )
        raise Conflict(
            f"run {run_id}: your autonomy card leaves {klass} ({autonomy_levels.CLASS_NAMES[klass]}) to you, so the "
            f"hub takes no question of it; the card's rule: {rule!r}. Do it yourself without asking, and write the "
            'choice, why and how to undo it on a line that starts with "Decision:" in the evidence of the step.',
        )
    admit_owner_only(run_id, kind, body, card)


async def _ask_credential(conn: AsyncConnection, user: Principal, run_id: int, row, body: DecisionAsk) -> Decision:
    """Store credential request ``body`` of run ``run_id`` after the hub looked for what its owner holds already
    (``credential_resolver``): answered by the hub when the run is leased the owner's secret for the variable, or once
    the hub bound it as K12 of the run's principal lets it; else asked of the owner, its context naming what the hub
    found and the command that binds it."""
    assert body.credential_request is not None
    request = body.credential_request.model_dump()
    if request.get("hub_account") and request.get("env_var") is None:
        return await _ask_access(conn, run_id, row, body)
    found = await credential_resolver.look(conn, user, run_id, request)
    if found is None or not found.any:
        return await store_decision(conn, run_id, row, body)
    choice = await credential_resolver.k12(conn, run_id)
    answers = credential_resolver.answerable(request) and (
        found.leased or (found.bindable and choice is not None and choice.mode == AUTO)
    )
    if not answers:
        if found.bindable:
            body.options = [OptionIn(**credential_resolver.found_option(found, leased=False)), *body.options]
        view = await store_decision(conn, run_id, row, body)
        context = credential_resolver.with_context(
            body.context, credential_resolver.inbox_context(found, view.id, None if choice is None else choice.mode)
        )
        await repository.set_context(conn, view.id, context)
        return await decision_view(conn, view.id)
    bound = not found.leased
    view = await store_decision(conn, run_id, row, body, quiet=True)
    if bound:
        name = await credential_resolver.bind_by_hub(conn, row, run_id, view.id, found, choice)  # pyright: ignore[reportArgumentType]
        found.leased = [name]
    option = credential_resolver.found_option(found, leased=True)
    body.options = [OptionIn(**option), *body.options]
    await answer_by_hub(conn, run_id, row, view, body, found, option, bound=bound)
    return await decision_view(conn, view.id)


async def _ask_access(conn: AsyncConnection, run_id: int, row, body: DecisionAsk) -> Decision:
    """Store credential request ``body`` of run ``run_id``, which asks for its owner's hub account alone: answered by
    the hub at once when the owner covered it already (``runs.service.access.hub_lets``: the run runs as them, a run
    of its chain they dispatched does, or K12 of its principal is AUTO), the run let run as them when it did not;
    else asked of the owner."""
    choice = await credential_resolver.k12(conn, run_id)
    how = await run_access.hub_lets(conn, run_id, auto=choice is not None and choice.mode == AUTO)
    if how is None:
        return await store_decision(conn, run_id, row, body)
    view = await store_decision(conn, run_id, row, body, quiet=True)
    await run_access.let_by_hub(conn, row.name, run_id, f"by=hub decision:{view.id} {how}")
    option = next(option for option in body.stored_options() if credential_requests.grants_account(option["key"]))
    await answer_access_by_hub(conn, run_id, row, view, body, option, how)
    return await decision_view(conn, view.id)


async def ask(engine: AsyncEngine, user: Principal, run_id: int, body: DecisionAsk) -> Decision:
    """Ask the owner of a plan, author, chat or task run the worker ``user`` holds a decision, in a transaction of its
    own, and notify them: 404 for any other run (``held_plan_run``)."""
    async with UnitOfWork(engine) as conn:
        _, row = await held_plan_run(conn, user, run_id, lock=True, kinds=runs.RESUME_KINDS)
        card = await principals.card(conn, run_id) if row.kind in CREDENTIAL_GATED_KINDS else None
        admit_ask(run_id, row.kind, body, card)
        if body.credential_request is not None:
            view = await _ask_credential(conn, user, run_id, row, body)
        else:
            view = await store_decision(conn, run_id, row, body)
    log.info("decision asked", extra={"run_id": run_id, "decision_id": view.id, "category": body.category})
    return view
