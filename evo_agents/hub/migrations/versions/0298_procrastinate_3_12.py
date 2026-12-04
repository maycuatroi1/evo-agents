"""procrastinate's schema from release 3.10.0 to 3.12.0.

Revision ID: 0298
Revises: 0297
Create Date: 2026-12-04

Plan hub-image-locked-and-patched, step 3. The hub-server extra pins procrastinate 3.12.0, which keeps a running job's
heartbeat while its worker shuts down and lets a job aborted by that shutdown be retried. Its schema differs from the
3.10.0 one migration 0004 installs: jobs gain lock_mode, deferring goes through procrastinate_defer_jobs_v2, fetching
skips the lock check of a job without a lock, retrying a running job whose queueing lock is taken fails it instead of
raising, and the lock check reads a new index on lock in place of the (id, lock) one.

This revision runs the six files of procrastinate/sql/migrations between the two releases, vendored next to 0004's
schema in ../sql/ (``procrastinate-migration-<file>``), in procrastinate's order, the pre ones and the post ones
together. The post ones drop procrastinate_defer_jobs_v1 and procrastinate_defer_periodic_job_v2, which 3.10.0 calls
to defer a job, so the revision is not expand only (AGENTS.md, section Migrations): it carries EXPAND_ONLY_EXCEPTION,
and the deploy that brings it stops the old api before the new one migrates (deploy/hub/rollout.sh, the recreate
path) instead of running the two side by side. Two
of them are a single CREATE INDEX or DROP INDEX CONCURRENTLY, which Postgres refuses inside a transaction: they run in
Alembic's autocommit block, which first commits what the migration did so far (the revisions before this one too,
since ``evo_agents.hub.migrate`` runs the chain in one transaction) and begins a new transaction after. A build of the
new index that failed leaves it invalid and makes the next CREATE fail, so an invalid one is dropped first; a
migration stopped between the two blocks is run again from the start, every file before the index being written to
run twice (CREATE OR REPLACE, or guarded below).

A fresh database goes through 0004 (3.10.0) and then this revision, and ends with the schema of 3.12.0's schema.sql,
vendored as ../sql/procrastinate-3.12.0.sql for tests/hub/test_worker.py to compare with.

There is no going back with jobs in the queue: procrastinate ships no downgrade, and jobs deferred after this revision
may hold a lock_mode 3.10.0 cannot read, so the downgrade refuses and the operator restores the backup taken before
the upgrade. An empty queue loses nothing: the downgrade drops procrastinate's schema (../sql/procrastinate-drop.sql)
and loads the one of 3.10.0 again, which the tests going down from the head through this revision rely on.
"""

from contextlib import contextmanager
from pathlib import Path

from alembic import op
from sqlalchemy import Boolean, column, select, table

revision = "0298"
down_revision = "0297"
branch_labels = None
depends_on = None
EXPAND_ONLY_EXCEPTION = (
    "drops procrastinate_defer_jobs_v1 and procrastinate_defer_periodic_job_v2, which procrastinate 3.10.0 in the old"
    " api calls to defer a job"
)

PROCRASTINATE_VERSION = "3.12.0"
SQL = Path(__file__).parents[1] / "sql"
PROCRASTINATE_SQL = SQL / f"procrastinate-{PROCRASTINATE_VERSION}.sql"  # what a fresh database ends with, for the tests
PREVIOUS_SQL = SQL / "procrastinate-3.10.0.sql"  # 0004's
DROP_SQL = SQL / "procrastinate-drop.sql"
PRE = (
    "03.11.00_01_pre_fetch_job_skip_null_lock.sql",
    "03.12.00_01_pre_add_lock_mode.sql",
    "03.12.00_02_pre_retry_job_fail_on_queueing_lock_conflict.sql",
)
NEW_INDEX = "03.12.00_03_pre_add_todo_doing_lock_index.sql"  # CONCURRENTLY
POST = "03.12.00_50_post_add_lock_mode.sql"
OLD_INDEX = "03.12.00_51_post_drop_id_lock_index.sql"  # CONCURRENTLY
JOBS = "procrastinate_jobs"
LOCK_INDEX = "procrastinate_jobs_todo_doing_lock_idx_v1"
LOCK_MODE = "procrastinate_lock_mode"

pg_class = table("pg_class", column("oid"), column("relname"))
pg_index = table("pg_index", column("indexrelid"), column("indisvalid", Boolean))
pg_type = table("pg_type", column("typname"))
procrastinate_jobs = table(JOBS, column("id"))


def migration_file(name: str) -> Path:
    """The vendored copy of procrastinate's migration ``name``."""
    return SQL / f"procrastinate-migration-{name}"


def _run(name: str) -> None:
    _load(migration_file(name))


def _load(path: Path) -> None:
    op.execute(path.read_text(encoding="utf-8"))


def _found(statement) -> bool:
    return op.get_bind().execute(statement).first() is not None


@contextmanager
def _outside_transaction():
    """Alembic's autocommit block, around statements Postgres runs outside a transaction only. ``migrate`` began the
    chain's transaction itself, which Alembic does not commit on its own: the block is handed it to commit."""
    context = op.get_context()
    bind = op.get_bind()
    if context._transaction is None and bind.in_transaction():
        context._transaction = bind.get_transaction()
    with context.autocommit_block():
        yield


def upgrade() -> None:
    if not _found(select(pg_type.c.typname).where(pg_type.c.typname == LOCK_MODE)):  # a run stopped after it
        for name in PRE:
            _run(name)
    invalid = (
        select(pg_class.c.relname)
        .select_from(pg_index.join(pg_class, pg_class.c.oid == pg_index.c.indexrelid))
        .where(pg_class.c.relname == LOCK_INDEX, ~pg_index.c.indisvalid)
    )
    with _outside_transaction():
        if _found(invalid):
            op.drop_index(LOCK_INDEX, table_name=JOBS, postgresql_concurrently=True)
        if not _found(select(pg_class.c.relname).where(pg_class.c.relname == LOCK_INDEX)):
            _run(NEW_INDEX)
    _run(POST)
    with _outside_transaction():
        _run(OLD_INDEX)


def downgrade() -> None:
    if _found(select(procrastinate_jobs.c.id).limit(1)):
        raise RuntimeError(
            "revision 0298 cannot be undone with jobs in the queue: procrastinate has no downgrade from 3.12.0 to "
            "3.10.0. Restore the backup of the database taken before the upgrade, with the evo-agents release it ran."
        )
    _load(DROP_SQL)
    _load(PREVIOUS_SQL)
