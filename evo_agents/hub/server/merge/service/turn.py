"""The turn of the hub's merge queue on GitLab (plan gitlab-merge-queue, criterion a5): the merge requests whose gates
passed (``ready``, ``evo_agents.hub.server.merge.service.gate``) are merged into their target branch one at a time, each with
the exact head its pipeline passed on. ``take_turns`` moves the turn of one target branch on, in a pass of the job
hub.merge_queue over its repo.

Each target branch of a repo has one queue, and one merge request of it has the turn at a time (``merge_gate.
TURN_STATES``): the one ready first (``queued_at``; a merge request its turn sends back keeps its place, so it stays
at the head of the queue), unless it waits for something on GitLab (a draft), and once each merge request merged
before it reached the policy's ``merge.hold_until`` (``merge_gate.holds_turn``: ``merged``, the default, holds
nothing; ``uat_check`` and ``prod_check`` wait for that check of the merge, a line of the ledger what follows a merge
writes). Its turn:

- ``rebasing``: the hub reads the head of the target branch (``before_sha``), asks GitLab to rebase the merge request
  onto it, and reads it until GitLab is done. GitLab failing to rebase it blocks it, and so does a rebase still running
  after ``merge.pipeline_minutes``. A head the gates read that already holds the target branch's head
  (``gitlab.merge_base``; a revert opened on that head does) is not rebased: GitLab would start another pipeline on
  that same head, and merge it only once that pipeline ends, while the head pipeline it shows is still the green one
  before it.
- ``testing``: the target branch moving, or GitLab saying the merge request needs a rebase, sends it back to
  ``ready`` at the head of the queue, its next turn rebasing it again; after MAX_REBASES rebases again in a row it is
  blocked. A push of someone else sends it back to its gates (``gating``). Then the pipeline of the new head: one that
  fails runs again once (the ledger's ``retried``) and failing again blocks it, as does one not green after
  ``merge.pipeline_minutes``. Green, the cheap gates are read again at that head (0 the repo, 1 the pipeline, 3 score
  hacking, whose signs an admin's pass lets through while the patch is the one the gates passed: ``service.passes``) with
  its patch: the patch judged goes on to its merge with the Judges' verdicts; a new patch sends it to its gates and
  Judges again, keeping its place.
- ``merging``: GitLab merges it only while its head is still the sha its pipeline passed on (``gitlab.merge``), by
  fast-forward, so ``after_sha`` is that head. A push in between (409) sends it back to its gates; GitLab refusing the
  merge because the target branch moved sends it back to ``ready``, because a pipeline of its head still runs
  (``still_running``: one GitLab started after the head pipeline the hub read) back to ``testing`` to wait for it, for
  any other reason blocks it with GitLab's words. A merge GitLab made while the hub did not hear its answer is read
  from GitLab at the next move.

``merged`` is where what follows a merge takes it on (``evo_agents.hub.server.merge.service.post_merge``): a revert merged reverts
its culprit, and the merge may be drawn for an audit sample. A revert the hub opened goes first in line, and no merge
before it holds its turn back. The Curator's change of a merge request merged is ``merged`` too, with its line in the
proposal's ledger. Each move is a line of the queue's ledger
(merge_events: ``rebased``, ``pipeline``, ``retried``, ``gate``, ``head``, ``queued``, ``merged``), each merge a line of
audit (``merge.merge``), and the hub comments once on a merge request its turn blocked (``gate_pass.RepoPass``).

One merge request of a target branch has the turn, whatever runs the queue: the job holds the procrastinate lock of
its name, so one pass runs at a time on all the hub's job workers, and the unique index merge_queue_turn_key (schema
0082) refuses a second merge request of the branch in a turn state. Each move is written to Postgres before the GitLab
call it leads to, and what GitLab did is read back at the next move, so a hub that restarts mid-turn goes on where it
was. The forge secret's token stays in the GitLab client; no row, ledger line, audit line or log line holds it.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import TYPE_CHECKING

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from evo_agents.hub import post_merge
from evo_agents.hub.merge import gate as merge_gate
from evo_agents.hub.server import audit
from evo_agents.hub.server.autonomy.service import gates as autonomy_gates
from evo_agents.hub.server.curator.service import ledger
from evo_agents.hub.server.forge.models.gitlab import GitLabRefused, MergeRequest, NotMergeable, ShaMismatch
from evo_agents.hub.server.merge.models.turn import CI_RUNNING, MAX_MOVES, NEEDS_REBASE, RETRYABLE
from evo_agents.hub.server.merge.repository import gate as queue
from evo_agents.hub.server.merge.repository import turn as turns
from evo_agents.hub.server.merge.service import passes
from evo_agents.hub.server.merge.service import post_merge as after_merge
from evo_agents.hub.server.merge.service.gate import close, hold, merge_act

if TYPE_CHECKING:
    from evo_agents.hub.server.merge.service.gate_pass import RepoPass

log = logging.getLogger(__name__)


async def take_turns(found: RepoPass) -> None:
    turn = Turn(found)
    for _ in range(MAX_MOVES):
        row_id = await turn.holder()
        if row_id is None:
            row_id = await turn.start()
        if row_id is None:
            return
        try:
            moved = await turn.move(row_id)
        except GitLabRefused as exc:
            await found.refused(row_id, exc)
            return
        if not moved:
            return


def still_running(mr: MergeRequest) -> bool:
    pipeline = mr.head_pipeline
    return mr.detailed_merge_status == CI_RUNNING or (pipeline is not None and pipeline.status in merge_gate.RUNNING)


async def curator_merged(conn: AsyncConnection, row, after: str) -> None:
    old = await turns.change_state(conn, row.change_id)
    if old is None or old == "merged":
        return
    await turns.change_merged(conn, row.change_id, after)
    extra = {"actor": "curator", "before_sha": row.before_sha, "merge_request": row.iid, "into": row.target_branch}
    await ledger.change_moved(conn, row.change_id, old, "merged", extra)


class Turn:
    def __init__(self, found: RepoPass):
        self.found = found
        self.engine, self.gl, self.path, self.target = found.engine, found.gl, found.path, found.target
        self.minutes: int = found.project.policy["merge"]["pipeline_minutes"]

    def _branch(self) -> tuple[int, str, str]:
        return self.found.project.id, self.found.repo, self.target

    async def holder(self) -> int | None:
        async with self.engine.begin() as conn:
            return await turns.holder(conn, *self._branch())

    async def start(self) -> int | None:
        async with self.engine.begin() as conn:
            # the repo's breaker tripped: a revert alone takes the turn
            row = await turns.next_ready(conn, *self._branch(), revert_only=self.found.tripped)
            if row is None:
                return None
            held = None if row.source == post_merge.REVERT else await self.held(conn)
            if held is not None:
                if held != row.reason:
                    await queue.set_row(conn, row.id, reason=held)
                return None
            try:
                async with conn.begin_nested():
                    await turns.take_turn(conn, row.id)
            except IntegrityError:  # another merge request of the branch has the turn (merge_queue_turn_key)
                return None
        return row.id

    async def held(self, conn: AsyncConnection) -> str | None:
        hold = self.found.project.policy["merge"]["hold_until"]
        if not merge_gate.holds_turn(hold, ()):
            return None
        for row in await turns.holding(conn, *self._branch()):
            if merge_gate.holds_turn(hold, await turns.passed_kinds(conn, row.id, hold)):
                return merge_gate.reason_line(
                    f"its turn waits for !{row.iid}, merged before it, to pass its {hold} (merge.hold_until)"
                )
        return None

    async def move(self, row_id: int) -> bool:
        async with self.engine.begin() as conn:
            row = await queue.row_of(conn, row_id)
        if row is None or row.state not in merge_gate.TURN_STATES:
            return True
        mr = await self.gl.merge_request(self.path, row.iid)
        if row.state == "merging" and mr.state == "merged" and mr.sha == row.head_sha:
            return await self.merged(row_id, mr)  # GitLab merged it while the hub did not hear its answer
        if not await self.still_queued(row_id, mr):
            return True
        if row.state == "rebasing":
            return await self.rebasing(row, mr)
        if row.state == "testing":
            return await self.testing(row, mr)
        return await self.merging(row, mr)

    async def still_queued(self, row_id: int, mr: MergeRequest) -> bool:
        async with self.engine.begin() as conn:
            row = await queue.row_of(conn, row_id, lock=True)
            if row is None or row.state not in merge_gate.TURN_STATES:
                return False
            verdict, why = self.found.scope_of(row, mr)
            if verdict == "out":
                await close(conn, row, f"it left the queue: {why}", mr)
                self.found.outcomes["closed"] += 1
                return False
            if verdict == "wait":
                await self.back(conn, row, merge_gate.reason_line(merge_gate.WAITS + why))  # pyright: ignore[reportOperatorIssue]
                return False
            if row.state != "rebasing" and mr.sha != row.head_sha:
                await self.found.new_head(conn, row, mr)
                return False
        return True

    async def rebasing(self, row, mr: MergeRequest) -> bool:
        if row.before_sha is None:
            base = await self.gl.branch_head(self.path, self.target)
            if base is None:
                return await self.waits(row, "rebase", f"branch {self.target} is not on GitLab")
            if mr.sha and mr.sha == row.head_sha and await self.gl.merge_base(self.path, mr.sha, base) == base:
                return await self.rebased(row.id, mr, base)
            async with self.engine.begin() as conn:
                await queue.set_row(conn, row.id, before_sha=base)
            await self.gl.rebase(self.path, row.iid)
            return True
        if mr.rebase_in_progress:
            return await self.waits(row, "rebase", "GitLab is rebasing it")
        if mr.merge_error and mr.sha == row.head_sha:
            why = f"GitLab could not rebase it onto {self.target}: {mr.merge_error}"
            return await self.blocked(row.id, why, stage="rebase", kind="rebased")
        return await self.rebased(row.id, mr)

    async def rebased(self, row_id: int, mr: MergeRequest, base: str | None = None) -> bool:
        async with self.engine.begin() as conn:
            locked = await queue.row_of(conn, row_id, lock=True)
            if locked is None or locked.state != "rebasing" or not mr.sha:
                return False
            before = base or locked.before_sha
            new = mr.sha != locked.head_sha
            stamp = ("head_at",) if new else ()  # its pipeline's wait counts from its new head
            await queue.set_row(
                conn, row_id, stamp=stamp, state="testing", reason=None, head_sha=mr.sha, before_sha=before
            )
            onto = f"{self.target} at {before[:12]}"
            why = f"rebased onto {onto}: its head is {mr.sha[:12]}" if new else f"already on top of {onto}"
            detail = {"from": locked.head_sha, "to": mr.sha, "onto": before, "rebases": locked.rebases}
            if base is not None:
                why += ": not rebased, which would only start its pipeline again"
                detail["asked"] = False
            await queue.record(conn, locked, "rebased", passed=True, reason=why, sha=mr.sha, detail=detail)
        return True

    async def testing(self, row, mr: MergeRequest) -> bool:
        moved = await self.target_moved(row, mr)
        if moved is not None:
            return await self.again(row.id, moved)
        missing = await self.found.repo_check()
        if missing:  # it waits at gate 0 for the settings, and gives the turn back meanwhile
            async with self.engine.begin() as conn:
                locked = await queue.row_of(conn, row.id, lock=True)
                await hold(conn, locked, 0, "the GitLab project " + "; ".join(missing))
            return True
        pipeline = mr.head_pipeline
        state, why = merge_gate.pipeline_state(
            mr.sha,
            pipeline.sha if pipeline else None,
            pipeline.status if pipeline else None,
            await self.found.head_message(mr),
        )
        if state == "pending":
            return await self.waits(row, "pipeline", why)  # pyright: ignore[reportArgumentType]
        if state == "red":
            return await self.red(row, mr, why)  # pyright: ignore[reportArgumentType]
        return await self.green(row, mr)

    async def target_moved(self, row, mr: MergeRequest) -> str | None:
        head = await self.gl.branch_head(self.path, self.target)
        if head != row.before_sha:
            return f"{self.target} moved to {head[:12] if head else 'nothing'} during its turn"
        if mr.detailed_merge_status == NEEDS_REBASE:
            return f"GitLab says it needs a rebase onto {self.target}"
        return None

    async def red(self, row, mr: MergeRequest, why: str) -> bool:
        pipeline = mr.head_pipeline
        async with self.engine.begin() as conn:
            retried = await turns.retried(conn, row.id, mr.sha)
        if pipeline is not None and pipeline.status in RETRYABLE and not retried:
            await self.gl.retry_pipeline(self.path, pipeline.id)
            async with self.engine.begin() as conn:
                locked = await queue.row_of(conn, row.id, lock=True)
                reason = merge_gate.turn_reason("pipeline", f"{why}: the hub runs it again once")
                await queue.set_row(conn, row.id, stamp=("head_at",), reason=reason)
                detail = {"pipeline": pipeline.id}
                await queue.record(conn, locked, "retried", reason=reason, sha=mr.sha, detail=detail)
            return False
        after = " after a retry" if retried else ""
        async with self.engine.begin() as conn:
            locked = await queue.row_of(conn, row.id, lock=True)
            if locked is None or locked.state != "testing":
                return False
            detail = {"pipeline": pipeline.id if pipeline else None}
            await queue.record(conn, locked, "pipeline", passed=False, reason=why + after, sha=mr.sha, detail=detail)
            await hold(conn, locked, 1, f"at its rebased head, {why}{after}", blocked=True)
        return True

    async def green(self, row, mr: MergeRequest) -> bool:
        async with self.engine.begin() as conn:
            _, body = await self.found.expected_branch(conn, row)
        files = merge_gate.files_of(await self.gl.merge_request_diffs(self.path, mr.iid))
        hacked = self.found.hacked(files, body) if row.source != post_merge.REVERT else None
        same = merge_gate.patch_fingerprint(files) == row.fingerprint
        passed_by = None
        if hacked is not None:  # an admin's pass of the hold lets the patch the gates passed through again
            passed_by = await passes.passes(self.engine, row.id, f"at its rebased head, {hacked}", same_patch=same)
            if passed_by is None:
                return await self.blocked(row.id, f"at its rebased head, {hacked}", gate=3)
        async with self.engine.begin() as conn:
            locked = await queue.row_of(conn, row.id, lock=True)
            if locked is None or locked.state != "testing" or locked.head_sha != mr.sha:
                return False
            detail = {"pipeline": mr.head_pipeline.id}  # pyright: ignore[reportOptionalMemberAccess]
            why = "green at its rebased head"
            await queue.record(conn, locked, "pipeline", passed=True, reason=why, sha=mr.sha, detail=detail)
            for gate in (0, 1, 3):
                why, detail = "read again at its rebased head", None
                if gate == 3 and passed_by is not None:
                    why, detail = passed_by
                await queue.record(conn, locked, "gate", gate=gate, passed=True, reason=why, sha=mr.sha, detail=detail)
            if same:
                await queue.set_row(conn, row.id, state="merging", reason=None)
                return True
            await queue.set_row(conn, row.id, state="gating", reason=None)
            why = f"its rebase onto {self.target} changed its patch: its gates and Judges start again, at its place"
            await queue.record(conn, locked, "head", reason=why, sha=mr.sha)
        await self.found.gate(row.id, mr)
        return True

    async def merging(self, row, mr: MergeRequest) -> bool:
        try:
            merged = await self.gl.merge(self.path, row.iid, row.head_sha)
        except ShaMismatch as exc:
            now = await self.gl.merge_request(self.path, row.iid)
            if now.sha == row.head_sha:
                return await self.blocked(row.id, f"GitLab refused the merge: {exc}", stage="merge", kind="merged")
            async with self.engine.begin() as conn:  # pushed since the hub read it: its gates read the new head
                locked = await queue.row_of(conn, row.id, lock=True)
                if locked is not None and locked.state == "merging":
                    await self.found.new_head(conn, locked, now)
            return True
        except NotMergeable as exc:
            moved = await self.target_moved(row, mr)
            if moved is not None:
                return await self.again(row.id, moved)
            if still_running(await self.gl.merge_request(self.path, row.iid)):
                why = f"GitLab would not merge it yet ({exc.status}): a pipeline of its head still runs"
                return await self.retest(row.id, why)
            return await self.blocked(row.id, f"GitLab would not merge it: {exc}", stage="merge", kind="merged")
        return await self.merged(row.id, merged)

    async def merged(self, row_id: int, mr: MergeRequest) -> bool:
        f = self.found
        async with self.engine.begin() as conn:
            row = await queue.row_of(conn, row_id, lock=True)
            if row is None or row.state != "merging":
                return False
            after = mr.merge_commit_sha or mr.sha or row.head_sha
            await queue.set_row(conn, row.id, stamp=("merged_at",), state="merged", reason=None, after_sha=after)
            before = (row.before_sha or "an unknown commit")[:12]
            why = f"merged into {self.target}, which moved from {before} to {after[:12]}"
            detail = {"before_sha": row.before_sha, "after_sha": after, "rebases": row.rebases}
            await queue.record(conn, row, "merged", passed=True, reason=why, sha=after, detail=detail)
            await audit.record(
                conn,
                actor_id=None,
                token_id=None,
                action=audit.MERGE_MERGE,
                target=f"{f.project.name}/{f.repo} !{row.iid} into={self.target} sha={after} before={row.before_sha}",
                project_id=f.project.id,
            )
            if row.change_id is not None:
                await curator_merged(conn, row, after)
            await after_merge.merged(conn, f, row, after)
            act = merge_act(row)
            title = f"The hub merged !{row.iid} of {f.repo} into {self.target} for your run {row.run_id}"
            await autonomy_gates.tell_after(
                conn, row.run_id, "K5", key=act["key"], title=title, repo=f.repo, risk=act["risk"]
            )
        f.outcomes["merged"] += 1
        log.info("merge queue merged", extra={"project": f.project.name, "queue_id": row_id, "sha": after})
        return True

    async def back(self, conn: AsyncConnection, row, reason: str) -> None:
        await queue.set_row(conn, row.id, state="ready", reason=reason)
        await queue.record(conn, row, "queued", reason=reason, sha=row.head_sha, detail={"turn": "back"})

    async def again(self, row_id: int, why: str) -> bool:
        async with self.engine.begin() as conn:
            row = await queue.row_of(conn, row_id, lock=True)
            if row is None or row.state not in merge_gate.TURN_STATES:
                return False
            if row.rebases > merge_gate.MAX_REBASES:
                reason = merge_gate.turn_reason("rebase", f"{why}, after {row.rebases} rebases in a row")
                await queue.set_row(conn, row.id, state="blocked", reason=reason)
                await queue.record(conn, row, "rebased", passed=False, reason=reason, sha=row.head_sha)
            else:
                await self.back(conn, row, merge_gate.turn_reason("rebase", f"{why}: it keeps its place, first"))
        return True

    async def retest(self, row_id: int, why: str) -> bool:
        async with self.engine.begin() as conn:
            row = await queue.row_of(conn, row_id, lock=True)
            if row is None or row.state != "merging":
                return False
            reason = merge_gate.turn_reason("pipeline", why)
            await queue.set_row(conn, row.id, state="testing", reason=reason)
            await queue.record(conn, row, "pipeline", reason=reason, sha=row.head_sha, detail={"turn": "testing"})
        return False

    async def waits(self, row, stage: str, why: str) -> bool:
        async with self.engine.begin() as conn:
            late = row.head_at is not None and await queue.older(conn, row.head_at, timedelta(minutes=self.minutes))
            if not late:
                reason = merge_gate.turn_reason(stage, why)
                if reason != row.reason:
                    await queue.set_row(conn, row.id, reason=reason)
                return False
        why = f"{why} after {self.minutes} minutes"
        if stage == "pipeline":
            return await self.blocked(row.id, f"at its rebased head, {why}", gate=1)
        return await self.blocked(row.id, why, stage=stage, kind="rebased")

    async def blocked(
        self, row_id: int, why: str, *, gate: int | None = None, stage: str = "merge", kind: str = "rebased"
    ) -> bool:
        async with self.engine.begin() as conn:
            row = await queue.row_of(conn, row_id, lock=True)
            if row is None or row.state not in merge_gate.TURN_STATES:
                return False
            if gate is not None:
                await hold(conn, row, gate, why, blocked=True)
                return True
            reason = merge_gate.turn_reason(stage, why)
            await queue.set_row(conn, row.id, state="blocked", reason=reason)
            await queue.record(conn, row, kind, passed=False, reason=reason, sha=row.head_sha)
        return True
