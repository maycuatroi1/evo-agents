"""What the worker tells the hub of a run's autonomy, as ``autonomy.routes.worker`` says: the backup its agent made,
and the act its hook lets through."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from evo_agents.hub import approval_heads
from evo_agents.hub.autonomy.card import CLASS_CATEGORIES
from evo_agents.hub.autonomy.levels import ACTING, ASK, NOTIFY
from evo_agents.hub.server import audit
from evo_agents.hub.server.autonomy.models.worker import BACKUP_FRESH, SKEW, AutonomyActIn, AutonomyActOut, BackupIn
from evo_agents.hub.server.autonomy.repository import worker as store
from evo_agents.hub.server.autonomy.service import gates as autonomy_gates
from evo_agents.hub.server.autonomy.service import ledger as autonomy_ledger
from evo_agents.hub.server.autonomy.service import runs as run_autonomy
from evo_agents.hub.server.base.auditor import Auditor
from evo_agents.hub.server.base.errors import Unprocessable
from evo_agents.hub.server.base.unit_of_work import UnitOfWork
from evo_agents.hub.server.runs.service.run_events import claimed_run
from evo_agents.hub.server.runs.service.state import write_event
from evo_agents.hub.server.security import Principal


def made_at(backup: BackupIn) -> tuple[datetime, bool]:
    now = datetime.now(UTC)
    made = backup.made_at or now
    if made.tzinfo is None:
        raise Unprocessable("made_at needs its time zone")
    if made > now + SKEW:
        raise Unprocessable(f"made_at {made.isoformat()} is in the future")
    return made, now - made <= BACKUP_FRESH


async def record_backup(
    conn: AsyncConnection, user: Principal, run_id: int, backup: BackupIn, made_at: datetime
) -> int:
    body: dict = {"target": backup.target, "location": backup.location, "made_at": made_at.isoformat()}
    if backup.restore:
        body["restore"] = backup.restore
    text = f"Backup of {backup.target} at {backup.location}, made {made_at.isoformat()}"
    seq = await write_event(conn, run_id, {"text": text, "backup": body})
    target = f"run:{run_id} {backup.target[:200]} at={backup.location[:300]} made={made_at.isoformat()}"
    await Auditor(conn, await store.project_id(conn, run_id), user).record(audit.AUTONOMY_BACKUP, target)
    return seq


async def _answered(conn: AsyncConnection, run_id: int, act: AutonomyActIn) -> tuple[bool, str | None]:
    if act.decision_id is None:
        return False, None
    found = await store.decision(conn, act.decision_id, run_id, CLASS_CATEGORIES.get(act.klass, ()))
    if found is None or found.state != "answered":
        return False, None
    why = approval_heads.stale(found.approval, act.head, act.scope)
    return not why, why or None


async def act(conn: AsyncConnection, run_id: int, act: AutonomyActIn) -> AutonomyActOut:
    answered, stale = await _answered(conn, run_id, act)
    found = await run_autonomy.recheck(conn, run_id)
    if found is None:
        return AutonomyActOut(mode=None, told=False, answered=answered, stale=stale)
    mode = autonomy_gates.mode_of(found.classes[act.klass], act.klass, False)
    passes = mode in ACTING or (mode == ASK and answered)
    result = autonomy_ledger.ALLOWED if passes else autonomy_ledger.REFUSED
    await autonomy_ledger.record(conn, run_id, act.klass, mode, result, f"hook {act.what[:200]}")
    if mode == NOTIFY:
        title = f"{act.klass}: the agent of run {run_id} ran {act.what}"
        await autonomy_gates.tell_after(conn, run_id, act.klass, key=f"hook {act.what[:200]}", title=title)
    return AutonomyActOut(mode=mode, told=mode == NOTIFY, answered=answered, stale=stale)  # pyright: ignore[reportArgumentType]


async def write_backup(engine: AsyncEngine, user: Principal, run_id: int, backup: BackupIn, made_at: datetime) -> int:
    async with UnitOfWork(engine) as conn:
        await claimed_run(conn, user, run_id)
        return await record_backup(conn, user, run_id, backup, made_at)


async def claimed_act(engine: AsyncEngine, user: Principal, run_id: int, act_in: AutonomyActIn) -> AutonomyActOut:
    async with UnitOfWork(engine) as conn:
        await claimed_run(conn, user, run_id)
        return await act(conn, run_id, act_in)
