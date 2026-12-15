"""The engine ``rules/1``: the Loop's rule table as three pure functions over a ``View``."""

from __future__ import annotations

from datetime import datetime, timedelta

from evo_agents.hub.hub_events import BASELINE, SRS_APPROVED
from evo_agents.hub.server.loop.model import (
    ACCEPTANCE_GAP,
    ACTIVE,
    ASK_AT,
    BA,
    BRAINSTORM,
    BUILD,
    CANCELLED,
    CANCELLED_EVENT,
    DELIVER,
    DONE,
    DONE_EVENT,
    DRAFT,
    ENDED_CLAIMS,
    FAILED,
    IN_REVIEW,
    MERGE_FINAL,
    MERGE_HELD,
    MERGED,
    PAUSED,
    PLAN_HELD,
    QUEUED,
    READY,
    REVERTED,
    RULES_1,
    RUNNING,
    STRATEGIST,
    TESTING,
    TODO,
    TRIAGE_AT,
    TRIAGE_WAIT_MINUTES,
    USE_CASE,
    VALIDATED,
    WAITING,
    WAITING_HUMAN,
    WATCHING,
    WITHDRAWN,
    Effect,
    Event,
    ItemView,
    MergeView,
    Note,
    RunView,
    Transition,
    VersionView,
    View,
    WorkSpec,
)
from evo_agents.hub.tables.areas.srs import code_key, frame_task_key

NOTED_RESULTS = (VALIDATED, *ENDED_CLAIMS)
ENDED_COMMENT = "Claim {claim} of canvas {canvas} is {status} since baseline {baseline}: the Loop stops its work items."


def use_case_work(event: Event, view: View, moved: dict) -> list[Effect]:
    payload = event.payload
    goal = view.goal_of_canvas(payload["canvas_id"])
    if goal is None:
        return []
    hours = float(view.policy.get("stable_hours") or 0)
    stable_at = event.created_at + timedelta(hours=hours)
    waits = view.now < stable_at
    detail = {"baseline": payload["baseline"], "from": moved.get("from")}
    if waits:
        detail["stable_at"] = stable_at.isoformat()
    return [
        WorkSpec(
            USE_CASE,
            f"use_case:{payload['canvas']}:{moved['claim']}:b{payload['baseline']}",
            goal.id,
            state=WATCHING if waits else QUEUED,
            reason="stable" if waits else None,
            claim_id=moved["claim_id"],
            owner=BA,
            detail=detail,
        )
    ]


def noted(event: Event, view: View, moved: dict) -> list[Effect]:
    payload, to = event.payload, moved["to"]
    chain = view.chain(moved["claim_id"])
    if not chain:
        return []
    detail = {"status": to, "canvas": payload["canvas"], "claim": moved["claim"], "baseline": payload["baseline"]}
    key = f"noted:{payload['canvas']}:{moved['claim']}:b{payload['baseline']}"
    if to not in ENDED_CLAIMS:
        return [Note(moved["claim_id"], key, detail)]
    tasks = sorted({item.task_id for item in chain if item.task_id is not None})
    open_tasks = tuple(task for task in tasks if task in view.tasks and view.tasks[task].open)
    goal = view.goals.get(chain[-1].goal_id) if chain[-1].goal_id is not None else None
    if not open_tasks or goal is None:
        return [Note(moved["claim_id"], key, detail)]
    comment = ENDED_COMMENT.format(
        claim=moved["claim"], canvas=payload["canvas"], status=to, baseline=detail["baseline"]
    )
    return [Note(moved["claim_id"], key, detail, comment=comment, comment_on=open_tasks, author_id=goal.owner_id)]


def _baseline(event: Event, view: View) -> list[Effect]:
    effects: list[Effect] = []
    for moved in event.payload.get("transitions") or []:
        if moved.get("to") == TESTING:
            effects.extend(use_case_work(event, view, moved))
        elif moved.get("to") in NOTED_RESULTS:
            effects.extend(noted(event, view, moved))
    return effects


def _codes(payload: dict, change: str) -> list[str]:
    return list(((payload.get("items") or {}).get(change) or {}).get(USE_CASE) or [])


def _chains(event: Event, view: View) -> list[tuple[ItemView, list[str]]]:
    payload = event.payload
    added, changed = _codes(payload, "added"), _codes(payload, "changed")
    drafted = view.versions.get(payload["version_id"])
    found: dict[int, tuple[ItemView, list[str]]] = {}
    for item in view.items:
        if item.kind != USE_CASE:
            continue
        follows = view.drafts.get(item.id)
        if (drafted is not None and drafted in item.runs) or (
            not item.finished and follows is not None and follows.document_id == payload.get("document_id")
        ):
            found[item.id] = (item, added)
    touched = {code_key(code) for code in (*added, *changed)}
    for claim in view.claims.values():
        links = {code_key(code) for code in claim.use_cases}
        cases = [item for item in view.chain(claim.id) if item.kind == USE_CASE]
        if not cases or not links & touched:
            continue
        item = next((case for case in reversed(cases) if not case.finished), cases[-1])
        if item.id not in found:
            found[item.id] = (item, [code for code in added if code_key(code) in links])
    return [found[key] for key in sorted(found)]


def approved(event: Event, view: View) -> list[Effect]:
    payload, effects = event.payload, []
    for item, codes in _chains(event, view):
        if not item.finished:
            detail = {"document": payload["document"], "version": payload["version"]}
            effects.append(Transition(item.id, DONE, DONE_EVENT, detail=detail))
        goal = view.goals.get(item.goal_id) if item.goal_id is not None else None
        if not view.tasks_on or goal is None or goal.status != ACTIVE:
            continue
        for code in codes:
            frame = frame_task_key(payload["document"], payload["version"], code)
            effects.append(
                WorkSpec(
                    BUILD,
                    f"build:{frame}",
                    goal.id,
                    state=WATCHING,
                    reason="auto_tasks",
                    claim_id=item.claim_id,
                    srs_document_id=payload["document_id"],
                    use_case=code,
                    srs_version=payload["version"],
                    parent_id=item.id,
                    detail={"frame": frame, "version_id": payload["version_id"]},
                )
            )
    return effects


def _brainstorm(view: View, goal) -> WorkSpec | None:
    revision = f"brainstorm:{goal.code}:r{goal.revision}"
    if revision not in view.keys:
        return WorkSpec(BRAINSTORM, revision, goal.id, owner=STRATEGIST, detail={"revision": goal.revision})
    if view.week is None or view.week_at is None or view.proposals.get(goal.id, 0):
        return None
    weekly, last = f"brainstorm:{goal.code}:{view.week}", view.brainstormed.get(goal.id)
    if weekly in view.keys or (last is not None and last >= view.week_at):
        return None
    return WorkSpec(BRAINSTORM, weekly, goal.id, owner=STRATEGIST, detail={"week": view.week})


def cancel(item: ItemView, reason: str, **detail) -> Transition:
    return Transition(item.id, CANCELLED, CANCELLED_EVENT, reason=reason, detail=detail)


def _stale(item: ItemView, view: View) -> Transition | None:
    goal = view.goals.get(item.goal_id) if item.goal_id is not None else None
    if goal is None or goal.status != ACTIVE:
        return cancel(item, "goal_paused" if goal is not None and goal.status == PAUSED else "goal_closed")
    claim = view.claims.get(item.claim_id) if item.claim_id is not None else None
    if claim is not None and claim.status in ENDED_CLAIMS:
        return cancel(item, f"claim_{claim.status}")
    if item.kind in (BUILD, DELIVER) and item.task_id is not None and item.state in (QUEUED, WATCHING):
        task = view.tasks.get(item.task_id)
        if task is None or not task.open:
            return cancel(item, "task_closed", group=None if task is None else task.group)
    return None


def run_of(item: ItemView, view: View) -> RunView | None:
    return view.runs.get(item.run_id) if item.run_id is not None else None


def run_end(item: ItemView, view: View) -> Transition | None:
    run = run_of(item, view)
    if run is None or not run.ended or run.state == "done":
        return None
    if run.state == "cancelled":
        return cancel(item, "person", run_id=run.id)
    return failure(item, run_id=run.id, run_state=run.state)


def failure(item: ItemView, **detail) -> Transition:
    count = item.failures + 1
    detail = {**detail, "failures": count}
    if count >= ASK_AT:
        return Transition(item.id, WAITING_HUMAN, FAILED, reason="loop_decision", detail=detail, failed=True)
    if count >= TRIAGE_AT:
        return Transition(item.id, WATCHING, FAILED, reason="triage", detail=detail, failed=True)
    return Transition(item.id, QUEUED, FAILED, detail=detail, failed=True)


def triaged(item: ItemView, view: View) -> Transition | None:
    triage = item.detail.get("triage")
    if not isinstance(triage, dict) or (triage.get("failures"), triage.get("attempts")) != (
        item.failures,
        item.attempts,
    ):
        return None
    chat = view.runs.get(triage["run_id"]) if isinstance(triage.get("run_id"), int) else None
    since = triage.get("at")
    waited = since is None or view.now >= datetime.fromisoformat(since) + timedelta(minutes=TRIAGE_WAIT_MINUTES)
    if chat is None or chat.ended or waited:
        return Transition(item.id, QUEUED, READY, detail={"after_triage": item.failures})
    return None


def asks(item: ItemView, run: RunView, reason: str) -> Transition | None:
    if item.state == RUNNING and run.asks:
        return Transition(item.id, WAITING_HUMAN, WAITING, reason=reason, detail={"asked_in": run.id})
    if item.state == WAITING_HUMAN and item.reason == reason and not run.asks and not run.ended:
        return Transition(item.id, RUNNING, READY, detail={"asked_in": None})
    return None


def _brainstormed(item: ItemView, view: View) -> Transition | None:
    run = run_of(item, view)
    if item.state == RUNNING and run is not None and run.state == "done":
        return Transition(item.id, DONE, DONE_EVENT, detail={"run_id": run.id, "proposals": run.proposals})
    return None


def _in_review(item: ItemView, version: VersionView) -> Transition | None:
    where = {"document": version.document, "version": version.number}
    if version.state == WITHDRAWN:
        return cancel(item, "person", **where)
    if version.state == DRAFT and version.changes:
        return Transition(item.id, QUEUED, READY, detail={"srs_changes": {**where, "version_id": version.id}})
    if version.state != IN_REVIEW:
        return None
    reason, srs = "srs_review", dict(where)
    if version.decide:
        reason, srs = "srs_finding", {**where, "findings": list(version.decide), "chat": version.chat}
    if item.state == WAITING_HUMAN and item.reason == reason and item.detail.get("srs") == srs:
        return None
    return Transition(item.id, WAITING_HUMAN, WAITING, reason=reason, detail={"srs": srs})


def _drafted(item: ItemView, view: View) -> Transition | None:
    if item.state == WATCHING and item.reason == "stable":
        stable_at = item.detail.get("stable_at")
        if stable_at is None or view.now >= datetime.fromisoformat(stable_at):
            return Transition(item.id, QUEUED, READY)
        return None
    run = run_of(item, view)
    if item.state not in (RUNNING, WAITING_HUMAN) or (run is not None and not run.ended):
        return None
    version = view.drafts.get(item.id)
    asked = item.detail.get("srs_changes")
    again = isinstance(asked, dict) and version is not None and asked.get("version_id") == version.id
    if item.state == RUNNING and (version is None or (again and version.changes)):
        if run is not None and run.state == "done":
            return failure(item, run_id=run.id, why="the task run sent no new version of an SRS document to review")
        return None
    return None if version is None else _in_review(item, version)


def _frame(item: ItemView, view: View) -> Transition | None:
    approval = view.approvals.get(item.detail.get("version_id"))
    if approval is None:
        return None
    task = view.tasks.get(item.task_id) if item.task_id is not None else view.frames.get(item.detail.get("frame"))
    if task is None:
        return cancel(item, "no_frame_task", frame=item.detail.get("frame"))
    sprint = not view.policy.get("require_sprint") or task.sprint_active
    if task.group == TODO and approval.split_ended and sprint:
        return Transition(item.id, QUEUED, READY, task_id=task.id, detail={"task": task.number})
    if item.task_id is None or item.reason != "split":
        return Transition(item.id, WATCHING, WAITING, reason="split", task_id=task.id, detail={"task": task.number})
    return None


def _covered(item: ItemView, view: View, run_id: int | None = None) -> Transition | None:
    cover = view.covered.get(item.id)
    if cover is None:
        return None
    deliver = WorkSpec(
        DELIVER,
        f"deliver:{cover.plan_id}",
        item.goal_id,
        DONE if cover.completed else QUEUED,
        claim_id=item.claim_id,
        srs_document_id=item.srs_document_id,
        use_case=item.use_case,
        srs_version=item.srs_version,
        task_id=item.task_id,
        plan_id=cover.plan_id,
        parent_id=item.id,
        detail={"covered": {"build": item.id}},
    )
    detail = {"plan": cover.plan_id, "covered": True} | ({} if run_id is None else {"run_id": run_id})
    return Transition(item.id, DONE, DONE_EVENT, plan_id=cover.plan_id, detail=detail, spawn=(deliver,))


def _gap(item: ItemView, view: View) -> Transition | None:
    gap = view.gaps.get(item.id)
    if gap is None:
        return None
    figures = {"plan": gap.plan_id, "criteria": gap.criteria, "questions": len(gap.blocking)}
    if item.state == WAITING_HUMAN and item.reason == ACCEPTANCE_GAP and item.detail.get("acceptance") == figures:
        return None
    return Transition(item.id, WAITING_HUMAN, WAITING, reason=ACCEPTANCE_GAP, detail={"acceptance": figures})


def move_build(item: ItemView, view: View) -> Transition | None:
    if item.state == WATCHING:
        return _frame(item, view)
    if item.state == QUEUED:
        return None if item.detail.get("rewrite") else _covered(item, view)
    run = run_of(item, view) if item.state in (RUNNING, WAITING_HUMAN) else None
    if run is None:
        return None
    asking = asks(item, run, "author_question")
    if asking is not None or run.state != "done":
        return asking
    gap = _gap(item, view)
    if gap is not None or item.id in view.gaps:
        return gap
    if run.plan_id is None:
        return _covered(item, view, run.id) or failure(item, run_id=run.id, why="the author run ended without a plan")
    deliver = WorkSpec(
        DELIVER,
        f"deliver:{run.plan_id}",
        item.goal_id,
        claim_id=item.claim_id,
        srs_document_id=item.srs_document_id,
        use_case=item.use_case,
        srs_version=item.srs_version,
        task_id=item.task_id,
        plan_id=run.plan_id,
        parent_id=item.id,
    )
    return Transition(item.id, DONE, DONE_EVENT, plan_id=run.plan_id, detail={"plan": run.plan_id}, spawn=(deliver,))


def _merging(item: ItemView, view: View, repos: tuple[str, ...], run_id: int | None = None) -> Transition:
    detail = {"repos": list(repos)} | ({"run_id": run_id} if run_id is not None else {})
    if repos and all(repo in view.manual for repo in repos):
        if all(repo in view.released.get(item.plan_id or "", frozenset()) for repo in repos):
            return _released(item, view.merges.get(item.plan_id or "", ()))
        return Transition(item.id, WAITING_HUMAN, WAITING, reason="merge_manual", detail=detail)
    return Transition(item.id, WATCHING, WAITING, reason="merge_queue", detail=detail)


def _released(item: ItemView, merges: tuple) -> Transition:
    shas = [merge.after_sha for merge in merges if merge.after_sha]
    merged = [merge.merged_at for merge in merges if merge.merged_at is not None]
    released = max(merged).isoformat() if merged else None
    return Transition(item.id, DONE, DONE_EVENT, detail={"after_sha": shas, "released_at": released})


def _through(merge: MergeView) -> bool:
    return merge.state == MERGE_FINAL or (merge.state == MERGED and not merge.checked) or merge.outside


def _merged(item: ItemView, view: View) -> Transition | None:
    merges = view.merges.get(item.plan_id or "", ())
    reverted = [merge.id for merge in merges if merge.state == REVERTED]
    if reverted:
        return failure(item, reverted=reverted)
    repos = [repo for repo in item.detail.get("repos") or [] if isinstance(repo, str)]
    by_hand = [repo for repo in repos if repo in view.manual]
    queued = [repo for repo in repos if repo not in view.manual]
    through = bool(merges) and all(_through(merge) for merge in merges)
    hand_done = all(repo in view.released.get(item.plan_id or "", frozenset()) for repo in by_hand)
    if hand_done and (through or (repos and not queued)):
        return _released(item, merges)
    held = sorted(merge.id for merge in merges if merge.state in MERGE_HELD)
    if held:
        reason, detail = "merge_blocked", {"merges": held}
    elif through or (repos and not queued):
        reason, detail = "merge_manual", {"by_hand": by_hand}
    else:
        reason, detail = "merge_queue", {}
    if item.reason == reason:
        return None
    state = WATCHING if reason == "merge_queue" else WAITING_HUMAN
    return Transition(item.id, state, WAITING, reason=reason, detail=detail)


def _deliver(item: ItemView, view: View) -> Transition | None:
    run = run_of(item, view)
    if run is not None and (item.state == RUNNING or item.reason == "run_decision"):
        asking = asks(item, run, "run_decision")
        if asking is not None or run.state != "done":
            return asking
        if run.steps_done is False:
            return failure(item, run_id=run.id, why="the plan run ended with steps not done")
        return _merging(item, view, run.repos, run.id)
    if item.reason in ("merge_queue", "merge_blocked", "merge_manual"):
        return _merged(item, view)
    return _plan_held(item, view)


def _plan_held(item: ItemView, view: View) -> Transition | None:
    plan = view.plans.get(item.plan_id or "") if item.state == QUEUED or item.reason == PLAN_HELD else None
    if plan is None:
        return None
    if plan.done:
        return _merging(item, view, plan.repos)
    if plan.pending:
        return Transition(item.id, QUEUED, READY) if item.reason == PLAN_HELD else None
    steps = list(plan.held)
    if item.reason == PLAN_HELD and item.detail.get("steps") == steps:
        return None
    return Transition(item.id, WAITING_HUMAN, WAITING, reason=PLAN_HELD, detail={"steps": steps})


class Rules:
    name = RULES_1

    def rules(self, event: Event, view: View) -> list[Effect]:
        if event.kind == BASELINE:
            return _baseline(event, view)
        if event.kind == SRS_APPROVED:
            return approved(event, view)
        return []

    def scheduled(self, view: View) -> list[Effect]:
        busy = {item.goal_id for item in view.items if item.kind == BRAINSTORM and not item.finished}
        effects: list[Effect] = []
        for goal in sorted(view.goals.values(), key=lambda goal: (goal.rank, goal.id)):
            if goal.status != ACTIVE or not goal.has_metric or goal.reached or goal.id in busy:
                continue
            if goal.srs_document_id is not None:
                continue
            spec = _brainstorm(view, goal)
            if spec is not None:
                effects.append(spec)
        return effects

    def reconcile(self, item: ItemView, view: View) -> Transition | None:
        if item.finished:
            return None
        stale = _stale(item, view) or run_end(item, view)
        if stale is not None:
            return stale
        if item.state == WATCHING and item.reason == "triage":
            return triaged(item, view)
        if item.state == WAITING_HUMAN and item.reason == "loop_decision":
            return None
        return self.move(item, view)

    def move(self, item: ItemView, view: View) -> Transition | None:
        move = MOVES.get(item.kind)
        return None if move is None else move(item, view)


MOVES = {BRAINSTORM: _brainstormed, USE_CASE: _drafted, BUILD: move_build, DELIVER: _deliver}
RULES = Rules()

__all__ = ["NOTED_RESULTS", "RULES", "Rules", "approved", "move_build", "noted", "run_of", "use_case_work"]
