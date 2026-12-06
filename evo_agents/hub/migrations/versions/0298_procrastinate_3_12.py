"""procrastinate's schema from release 3.10.0 to 3.12.0."""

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
PROCRASTINATE_SQL = SQL / f"procrastinate-{PROCRASTINATE_VERSION}.sql"
PREVIOUS_SQL = SQL / "procrastinate-3.10.0.sql"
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
    return SQL / f"procrastinate-migration-{name}"


def _run(name: str) -> None:
    _load(migration_file(name))


def _load(path: Path) -> None:
    op.execute(path.read_text(encoding="utf-8"))


def _found(statement) -> bool:
    return op.get_bind().execute(statement).first() is not None


@contextmanager
def _outside_transaction():
    context = op.get_context()
    bind = op.get_bind()
    if context._transaction is None and bind.in_transaction():
        context._transaction = bind.get_transaction()
    with context.autocommit_block():
        yield


def upgrade() -> None:
    # skipped when a run stopped after the pre migrations
    if not _found(select(pg_type.c.typname).where(pg_type.c.typname == LOCK_MODE)):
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
