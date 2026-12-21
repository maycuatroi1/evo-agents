"""An answer to a decision: who may give it (``asked_of``), what it does to the decision, its notification, the run's
inbox and a parked run (``answer_decision``), an option that waits (``_hold``), a decision of the hub's own
(``_answer_hub``), and a credential request the hub answers itself (``answer_by_hub``, ``answer_access_by_hub``)."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub.credentials import requests as credential_requests
from evo_agents.hub.credentials.core import HUB_TOKEN_ENV, HUB_URL_ENV
from evo_agents.hub.runs import core as runs
from evo_agents.hub.server import audit, principals
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.errors import Conflict, Forbidden, Unprocessable
from evo_agents.hub.server.base.scope import Scope
from evo_agents.hub.server.credentials.models.sealing import Sealer
from evo_agents.hub.server.credentials.service import answers as credential_answers
from evo_agents.hub.server.credentials.service import resolver as credential_resolver
from evo_agents.hub.server.decisions import repository
from evo_agents.hub.server.decisions.models import AnswerIn, Decision
from evo_agents.hub.server.decisions.service import reminders, resume
from evo_agents.hub.server.decisions.service.reads import decision_view, readable_decision, visible
from evo_agents.hub.server.notifications.service.deliveries import decision_settled
from evo_agents.hub.server.notifications.service.member_channels import effective_label
from evo_agents.hub.server.notifications.service.notifier import NOTIFIER
from evo_agents.hub.server.project_registry.models.projects import ProjectAccess
from evo_agents.hub.server.runs.service import admin_acts
from evo_agents.hub.server.runs.service.controls import web_only_steering
from evo_agents.hub.server.runs.service.dispatch import check_dispatcher
from evo_agents.hub.server.runs.service.run_events import write_user_message
from evo_agents.hub.server.runs.service.state import write_event
from evo_agents.hub.server.security import Principal

log = logging.getLogger("evo_agents.hub.server.decisions")

QUESTION_IN_MESSAGE = 500
ENDS_RUN_LINE = (
    "This option ends the run: take up no more work and ask nothing more. Write in .evo-run/result.json what is done, "
    "what is left and why, then end your turn: the run ends done, the steps of its plan left as they are."
)


def answer_message(decision_id: int, category: str, question: str, option: dict | None, text: str | None) -> str:
    lines = [f"Answer to decision #{decision_id} ({category}): {NOTIFIER.one_line(question, QUESTION_IN_MESSAGE)}"]
    if option is not None:
        lines.append(f"Chosen option: {option['key']}, {option['label']}.")
    if resume.ends_run(option):
        lines.append(ENDS_RUN_LINE)
    if text is not None:
        lines.append(text.strip() if option is not None else f"The owner's answer:\n{text.strip()}")
    return runs.clip("\n".join(lines), runs.MAX_MESSAGE_BYTES)


def answer_target(
    project: str, plan_id: str | None, key: str | None, decision_id: int, run_id: int, option, kind: str = "author"
) -> str:
    step = "" if key is None else f"#{key}"
    where = f"{project}/{plan_id}{step}" if plan_id is not None else f"{project}/{kind}"
    return f"{where} decision:{decision_id} run:{run_id} option={option or '-'}"


async def card_moved(conn: AsyncConnection, decision_id: int) -> None:
    from evo_agents.hub.server.work_cards import decision_moved

    await decision_moved(conn, decision_id)


async def answer_by_hub(conn: AsyncConnection, run_id: int, row, view: Decision, body, found, option, *, bound: bool):
    words = credential_resolver.answer_sentence(found, bound=bound)
    stored = body.stored_options()
    await repository.answered(conn, view.id, option=option["key"], words=words, by=None, options=stored)
    text = answer_message(view.id, view.category, view.question, option, words)
    message_id = await repository.insert_inbox(conn, run_id, row.dispatched_by, text, view.id)
    event = {"text": text, "from": "hub", "message_id": message_id, "decision_id": view.id}
    await write_user_message(conn, run_id, event)
    name = found.leased[0]
    await NOTIFIER.notify(
        conn,
        user_id=row.dispatched_by,
        kind="notice",
        notice_kind=runs.AUTONOMY_DECISION_CATEGORY,
        project_id=row.project_id,
        run_id=run_id,
        details={"decision_id": view.id},
        title=f"Run #{run_id} got {found.env_var} from your secret {name}",
        body=f"{NOTIFIER.one_line(view.question)}\n\n{words}\n\nThe hub answered credential request #{view.id} itself: "
        "nothing waits on you. Delete or rebind the secret with `evo-agents hub secret` to change what runs get.",
        link=NOTIFIER.decision_link(view.id),
    )
    target = answer_target(row.name, row.plan_id, view.step_key, view.id, run_id, option["key"], row.kind) + " by=hub"
    await Auditor(conn, row.project_id).record(audit.DECISION_ANSWER, target)
    log.info("credential request answered by the hub", extra={"run_id": run_id, "decision_id": view.id, "bound": bound})


HUB_LETS = {
    "held": "it runs as you on the hub already",
    "chain": "you let run #{run} of its chain run as you, and that holds for every run of the chain",
    "k12": "your autonomy lets your runs change access on their own (K12 auto)",
}


async def answer_access_by_hub(conn: AsyncConnection, run_id: int, row, view: Decision, body, option, how: str):
    key, _, run = how.partition("=")
    why = HUB_LETS[key].format(run=run)
    words = (
        f"The hub lets the run use {row.login}'s hub account, as {why}: {HUB_TOKEN_ENV} and "
        f"{HUB_URL_ENV} come with its leases. The worker takes the run's leases again: read them "
        f"with `{credential_requests.ENV_COMMAND}` before the command that needs them."
    )
    await repository.answered(conn, view.id, option=option["key"], words=words, by=None, options=body.stored_options())
    text = answer_message(view.id, view.category, view.question, option, words)
    message_id = await repository.insert_inbox(conn, run_id, row.dispatched_by, text, view.id)
    await write_user_message(
        conn, run_id, {"text": text, "from": "hub", "message_id": message_id, "decision_id": view.id}
    )
    await NOTIFIER.notify(
        conn,
        user_id=row.dispatched_by,
        kind="notice",
        notice_kind=runs.AUTONOMY_DECISION_CATEGORY,
        project_id=row.project_id,
        run_id=run_id,
        details={"decision_id": view.id},
        title=f"Run #{run_id} runs as you on the hub",
        body=f"{NOTIFIER.one_line(view.question)}\n\n{words}\n\nThe hub answered access request #{view.id} itself, as "
        f"{why}: nothing waits on you. Stop it with `evo-agents hub run access {run_id} --revoke`.",
        link=NOTIFIER.decision_link(view.id),
    )
    target = answer_target(row.name, row.plan_id, view.step_key, view.id, run_id, option["key"], row.kind) + " by=hub"
    await Auditor(conn, row.project_id).record(audit.DECISION_ANSWER, target)
    log.info("access request answered by the hub", extra={"run_id": run_id, "decision_id": view.id, "how": key})


async def _resume(conn: AsyncConnection, user: Principal, parked_id: int, decision_id: int, text: str) -> int:
    why = f"as {user.login} answered decision #{decision_id}"
    return await resume.resume_parked(conn, user, parked_id, why, woken_by=text)


@dataclass(frozen=True)
class Answered:
    decision: Decision
    run_id: int
    inbox_run: int


async def asked_of(conn: AsyncConnection, user: Principal, access: ProjectAccess, decision_id: int):
    if user.acts_for_run is not None:  # a run's token acts as the owner, but answers no decision (run_access)
        raise Forbidden(
            f"decision {decision_id} is a question to a member, and a run's token (evr_...) answers no decision of any "
            "run: the owner answers with their own sign-in",
        )
    found = await repository.asker(conn, access.project_id, decision_id)
    if found.id == user.user_id or user.user_id in await principals.escalated_to(conn, decision_id):
        return found.plan_id, found.step_key, None
    if await reminders.backup_may_answer(conn, user, access.project_id, decision_id):
        return found.plan_id, found.step_key, None
    held = admin_acts.standing(user, access)
    if held is None:
        who = "who dispatched its run" if found.id == found.dispatched_by else "whom it is asked of"
        raise Forbidden(
            f"only {found.login}, {who}, or an admin of project {access.name}, may answer decision {decision_id}"
        )
    return found.plan_id, found.step_key, admin_acts.OnBehalf(found.dispatched_by, found.owner, held, access.name)


def chosen_option(decision_id: int, options: list[dict], key: str | None) -> dict | None:
    if key is None:
        return None
    chosen = next((option for option in options if option["key"] == key), None)
    if chosen is None:
        keys = ", ".join(option["key"] for option in options)
        raise Unprocessable(f"decision {decision_id} has no option {key!r}; its options are {keys}")
    return chosen


def _takes_answer(decision_id: int, run_id: int, run_state: str, kind: str) -> None:
    if kind == "local":
        if run_state == "ended":
            raise Conflict(
                f"run {run_id} of decision {decision_id} is a local run that ended: no session can take an answer"
            )
    elif run_state != "parked" and run_state not in runs.MESSAGE_STATES:
        raise Conflict(f"run {run_id} of decision {decision_id} is {run_state}: no agent can take an answer")


async def _record_answer(
    conn: AsyncConnection,
    user: Principal,
    decision_id: int,
    option: str | None,
    words: str | None,
    via: str | None = None,
) -> None:
    await repository.answered(conn, decision_id, option=option, words=words, by=user.user_id, via=via)
    await repository.read_notification(conn, decision_id, user.user_id)
    await decision_settled(conn)
    await card_moved(conn, decision_id)


async def _go_on_local(conn: AsyncConnection, run_id: int) -> None:
    if await repository.open_count(conn, run_id) == 0:
        await repository.go_on(conn, run_id)


async def to_inbox(conn: AsyncConnection, user: Principal, run_id: int, decision_id: int, text: str) -> None:
    message_id = await repository.insert_inbox(conn, run_id, user.user_id, text, decision_id)
    event = {"text": text, "from": user.login, "message_id": message_id, "decision_id": decision_id}
    await write_user_message(conn, run_id, event)


async def answer_decision(
    conn: AsyncConnection,
    user: Principal,
    project: str,
    decision_id: int,
    body: AnswerIn,
    *,
    via: str | None = None,
    sealer: Sealer | None = None,
) -> Answered:
    access = await readable_decision(conn, user, project, decision_id, None)
    return await _answer(conn, user, access, decision_id, body, via, sealer)


async def answer(scope: Scope, decision_id: int, body: AnswerIn) -> Answered:
    await visible(scope.conn, scope.user, scope.access, decision_id, None)
    sealer = scope.request.app.state.sealer
    answered = await _answer(scope.conn, scope.user, scope.access, decision_id, body, None, sealer)
    log.info(
        "decision answered",
        extra={
            "decision_id": decision_id,
            "run_id": answered.run_id,
            "inbox_run": answered.inbox_run,
            "login": scope.user.login,
        },
    )
    return answered


async def _answer(
    conn: AsyncConnection,
    user: Principal,
    access: ProjectAccess,
    decision_id: int,
    body: AnswerIn,
    via: str | None,
    sealer: Sealer | None,
) -> Answered:
    project = access.name
    plan_id, key, behalf = await asked_of(conn, user, access, decision_id)
    if via is not None and behalf is not None:
        raise Forbidden(
            f"through a channel only the person decision {decision_id} is asked of answers it: an admin answers it on "
            "the hub",
        )
    check_dispatcher(access)
    # lock order: the run's row before the decision's, as every move of a run takes them
    run_id, run_state, kind = await resume.lock_run_of(conn, access.project_id, plan_id, decision_id)
    state, category, question, options, request, merged_into = await repository.locked(conn, decision_id)
    if state != "open":
        raise Conflict(f"decision {decision_id} is {state}, not open: it takes no answer any more")
    if merged_into is not None:
        raise Conflict(
            f"decision {decision_id} asks what decision {merged_into} asks, and takes its answer: answer decision "
            f"{merged_into}"
        )
    asked = credential_answers.checked(decision_id, request, body)
    chosen = chosen_option(decision_id, options, asked.option)
    if behalf is not None:
        did = f"answered decision #{decision_id} of it" + ("" if asked.option is None else f" with {asked.option}")
        await admin_acts.record_act(conn, user, access, run_id, behalf, "answer", did, decision_id=decision_id)
    if body.as_rule:
        rules_refusal(decision_id, category, request, kind, chosen)
    if category in runs.HUB_DECISION_CATEGORIES:
        return await _answer_hub(conn, user, access, decision_id, run_id, category, chosen, body, via)
    _takes_answer(decision_id, run_id, run_state, kind)
    await web_only_steering(conn, user, run_id, "answer its decisions", "answer on the web", "answered")
    if chosen is not None and chosen.get("waits") is True:
        target = answer_target(project, plan_id, key, decision_id, run_id, body.option, kind) + " held"
        return await _hold(conn, user, access, decision_id, run_id, chosen, body, target, via)
    words = body.text
    if credential_answers.acts(request, asked):
        given = await credential_answers.give(
            conn, user, sealer, access, project, decision_id, run_id, request, asked, behalf=behalf
        )
        words = credential_answers.with_sentence(body.text, given)
    await _record_answer(conn, user, decision_id, asked.option, words, via)
    rule_id = await _keep_rule(conn, user, access, decision_id, run_id, category, question, chosen, body)
    if kind == "local" and run_state == "waiting":
        await _go_on_local(conn, run_id)
    inbox_run, ended = await _delivered(
        conn, user, decision_id, run_id, run_state, kind, category, question, chosen, words
    )
    target = answer_target(project, plan_id, key, decision_id, run_id, asked.option, kind)
    if ended is not None:
        target += f" ends_run={ended}"
    if behalf is not None:
        target += f" for={behalf.owner} as={behalf.standing}"
    if inbox_run != run_id:
        target += f" resumed as run:{inbox_run}"
    target += await _label_said(conn, decision_id, via)
    if via is not None:
        target += f" via={via}"
    if rule_id is not None:
        target += f" as_rule=rule:{rule_id}"
    await Auditor.of(conn, user, access).record(audit.DECISION_ANSWER, target)
    await _twins_answered(conn, decision_id)
    return Answered(await decision_view(conn, decision_id), run_id, inbox_run)


async def _delivered(
    conn: AsyncConnection,
    user: Principal,
    decision_id: int,
    run_id: int,
    run_state: str,
    kind: str,
    category: str,
    question: str,
    chosen: dict | None,
    words: str | None,
) -> tuple[int, str | None]:
    text = answer_message(decision_id, category, question, chosen, words)
    ended = None
    if chosen is not None and resume.ends_run(chosen):
        ended = await resume.end_by_answer(conn, user, run_id, run_state, decision_id, chosen, user.login)
        inbox_run = run_id
    elif await resume.resumes(conn, run_id, run_state, kind):
        inbox_run = await _resume(conn, user, run_id, decision_id, text)
    else:
        inbox_run = run_id
    await to_inbox(conn, user, inbox_run, decision_id, text)
    return inbox_run, ended


async def answer_signed_in(
    conn: AsyncConnection, user: Principal, access: ProjectAccess, decision_id: int, option: str, words: str
) -> Answered:
    plan_id, key, behalf = await asked_of(conn, user, access, decision_id)
    run_id, run_state, kind = await resume.lock_run_of(conn, access.project_id, plan_id, decision_id)
    state, category, question, options, _, merged_into = await repository.locked(conn, decision_id)
    if state != "open" or merged_into is not None:
        raise Conflict(f"decision {decision_id} is {state}, not open: it takes no answer any more")
    chosen = chosen_option(decision_id, options, option)
    _takes_answer(decision_id, run_id, run_state, kind)
    if behalf is not None:
        did = f"answered decision #{decision_id} of it with {option}"
        await admin_acts.record_act(conn, user, access, run_id, behalf, "answer", did, decision_id=decision_id)
    await _record_answer(conn, user, decision_id, option, words)
    inbox_run, _ = await _delivered(conn, user, decision_id, run_id, run_state, kind, category, question, chosen, words)
    target = answer_target(access.name, plan_id, key, decision_id, run_id, option, kind)
    if behalf is not None:
        target += f" for={behalf.owner} as={behalf.standing}"
    if inbox_run != run_id:
        target += f" resumed as run:{inbox_run}"
    await Auditor.of(conn, user, access).record(audit.DECISION_ANSWER, target)
    await _twins_answered(conn, decision_id)
    return Answered(await decision_view(conn, decision_id), run_id, inbox_run)


def rules_refusal(decision_id: int, category: str, request, kind: str, chosen: dict | None) -> None:
    from evo_agents.hub.server.decisions.service import rules

    rules.refusal(decision_id, category, request, kind, chosen)


async def _keep_rule(
    conn: AsyncConnection,
    user: Principal,
    access: ProjectAccess,
    decision_id: int,
    run_id: int,
    category: str,
    question: str,
    chosen: dict | None,
    body: AnswerIn,
) -> int | None:
    if not body.as_rule:
        return None
    from evo_agents.hub.server.decisions.service import rules

    rule_id = await rules.keep(conn, user, access, decision_id, run_id, category, question, chosen, body.text)
    await repository.set_rule(conn, decision_id, rule_id)
    return rule_id


async def _twins_answered(conn: AsyncConnection, decision_id: int) -> None:
    from evo_agents.hub.server.decisions.service import twins

    await twins.answer_twins(conn, decision_id)


async def _label_said(conn: AsyncConnection, decision_id: int, via: str | None) -> str:
    if via is None:
        return ""
    row = await repository.label_of(conn, decision_id)
    label = effective_label(row.label, row.default_label, row.levels)
    return "" if label is None else f" label={label}"


async def _hold(
    conn: AsyncConnection,
    user: Principal,
    access: ProjectAccess,
    decision_id: int,
    run_id: int,
    chosen: dict,
    body: AnswerIn,
    target: str,
    via: str | None,
) -> Answered:
    if body.text is not None:
        raise Unprocessable(
            f"option {chosen['key']} of decision {decision_id} leaves it open for a later answer, and the agent hears "
            "nothing of it: send your words with another option, or alone",
        )
    await repository.held(conn, decision_id)
    await repository.read_notification(conn, decision_id, user.user_id)
    shown = (
        f"{user.login} chose {NOTIFIER.one_line(chosen['label'], 80)} on decision #{decision_id}: it stays open, and the run "
        "waits for a later answer"
    )
    await write_event(conn, run_id, {"text": shown, "decision": {"id": decision_id, "held": chosen["key"]}})
    if via is not None:
        target += f" via={via}"
    await Auditor.of(conn, user, access).record(audit.DECISION_ANSWER, target)
    return Answered(await decision_view(conn, decision_id), run_id, run_id)


async def _hub_does(
    conn: AsyncConnection, user: Principal, decision_id: int, category: str, option: str, text: str | None = None
) -> None:
    if category == runs.AUTONOMY_DECISION_CATEGORY:
        return
    if category == runs.LOOP_DECISION_CATEGORY:
        from evo_agents.hub.server.loop.stall import (
            answer_loop,
        )

        await answer_loop(conn, user, decision_id, option, text)
        return
    from evo_agents.hub.server.releases.service.answer import (
        answer_stop,
    )

    await answer_stop(conn, user, decision_id, option)


async def _answer_hub(
    conn: AsyncConnection,
    user: Principal,
    access: ProjectAccess,
    decision_id: int,
    run_id: int,
    category: str,
    chosen: dict | None,
    body: AnswerIn,
    via: str | None,
) -> Answered:
    if chosen is None:
        options = await repository.options_of(conn, decision_id)
        keys = ", ".join(option["key"] for option in options)
        raise Unprocessable(f"decision {decision_id} of the hub takes one of its options: {keys}")
    await _hub_does(conn, user, decision_id, category, chosen["key"], body.text)
    await repository.answered(conn, decision_id, option=body.option, words=body.text, by=user.user_id, via=via)
    await repository.read_notification(conn, decision_id, user.user_id)
    await decision_settled(conn)
    target = answer_target(access.name, None, None, decision_id, run_id, body.option, category)
    target += await _label_said(conn, decision_id, via)
    await Auditor.of(conn, user, access).record(
        audit.DECISION_ANSWER, target + (f" via={via}" if via is not None else "")
    )
    return Answered(await decision_view(conn, decision_id), run_id, run_id)
