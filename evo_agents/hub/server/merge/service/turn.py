"""The turn of a target branch: rebase, pipeline and merge, one merge request at a time (docs/merge-queue.md, The
queue)."""

from __future__ import annotations

import logging
from collections.abc import Sequence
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
            stamp = ("head_at",) if new else ()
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
            return await self.again(row, moved)
        missing = await self.found.repo_check()
        if missing:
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
        if hacked is not None:
            why, kinds = f"at its rebased head, {hacked[0]}", hacked[1]
            passed_by = await passes.passes(self.engine, row.id, why, same_patch=same)
            if passed_by is None:
                return await self.blocked(row.id, why, gate=3, signs=kinds)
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
            async with self.engine.begin() as conn:
                locked = await queue.row_of(conn, row.id, lock=True)
                if locked is not None and locked.state == "merging":
                    await self.found.new_head(conn, locked, now)
            return True
        except NotMergeable as exc:
            moved = await self.target_moved(row, mr)
            if moved is not None:
                return await self.again(row, moved)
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

    async def again(self, read, why: str) -> bool:
        async with self.engine.begin() as conn:
            row = await queue.row_of(conn, read.id, lock=True)
            if row is None or row.state != read.state:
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
        self,
        row_id: int,
        why: str,
        *,
        gate: int | None = None,
        stage: str = "merge",
        kind: str = "rebased",
        signs: Sequence[str] = (),
    ) -> bool:
        async with self.engine.begin() as conn:
            row = await queue.row_of(conn, row_id, lock=True)
            if row is None or row.state not in merge_gate.TURN_STATES:
                return False
            if gate is not None:
                await hold(conn, row, gate, why, blocked=True, signs=signs)
                return True
            reason = merge_gate.turn_reason(stage, why)
            await queue.set_row(conn, row.id, state="blocked", reason=reason)
            await queue.record(conn, row, kind, passed=False, reason=reason, sha=row.head_sha)
        return True
