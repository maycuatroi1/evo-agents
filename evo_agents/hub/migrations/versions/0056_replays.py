"""The Curator's replays: each project's suite of replay tasks made from its own history, and runs of kind replay."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None

KINDS_0055 = ("step", "plan", "review", "judge", "author", "chat", "local", "task")
KINDS = (*KINDS_0055, "replay")
ACTIVE = ("queued", "leased", "running", "interactive", "verifying", "waiting", "review", "parked")
SPLITS = ("select", "holdout")
SOURCES = ("evidence", "run")
STATES = ("queued", "running", "done", "failed")
MAX_COMMITS = 20
MAX_WHAT_BYTES = 16 * 1024
MAX_TITLE_CHARS = 300
MAX_VERIFY_CHARS = 2000
MAX_REASON_CHARS = 2000
MAX_ATTEMPTS = 10
MAX_NAME_CHARS = 255
SHA = r"^[0-9a-f]{40}([0-9a-f]{24})?$"

col = sa.column


def _stamp(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _line(name: str, most: int):
    return sa.and_(sa.func.char_length(col(name)).between(1, most), ~col(name).op("~")(r"[\x01-\x1f\x7f]"))


def _result(name: str):
    return sa.or_(col(name).is_(None), sa.func.jsonb_typeof(col(name)) == "object")


def _kinds(kinds) -> None:
    op.drop_constraint("runs_kind_check", "runs", type_="check")
    op.create_check_constraint("runs_kind_check", "runs", col("kind").in_(kinds))


def _create_tasks() -> None:
    op.create_table(
        "replay_tasks",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("plan_id", sa.Text(), nullable=False),
        sa.Column("step_key", sa.Text(), nullable=False),
        sa.Column("repo", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("what", sa.Text(), nullable=False),
        sa.Column("verify", sa.Text(), nullable=False),
        sa.Column("commits", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("split", sa.Text(), nullable=False),
        sa.Column("label", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("base_sha", sa.Text(), nullable=True),
        sa.Column("unusable", sa.Text(), nullable=True),
        _stamp("created_at"),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="replay_tasks_project_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="replay_tasks_pkey"),
        sa.UniqueConstraint("project_id", "plan_id", "step_key", name="replay_tasks_step_key"),
        sa.CheckConstraint(
            sa.and_(
                _line("plan_id", MAX_NAME_CHARS),
                _line("step_key", MAX_NAME_CHARS),
                _line("repo", MAX_NAME_CHARS),
                sa.or_(col("title").is_(None), sa.func.char_length(col("title")).between(1, MAX_TITLE_CHARS)),
                sa.func.octet_length(col("what")).between(1, MAX_WHAT_BYTES),
                _line("verify", MAX_VERIFY_CHARS),
                sa.func.cardinality(col("commits")).between(1, MAX_COMMITS),
                col("source").in_(SOURCES),
                col("split").in_(SPLITS),
                sa.func.jsonb_typeof(col("label")) == "object",
                sa.or_(col("base_sha").is_(None), col("base_sha").regexp_match(SHA)),
                sa.or_(col("unusable").is_(None), sa.func.char_length(col("unusable")).between(1, MAX_REASON_CHARS)),
            ),
            name="replay_tasks_check",
        ),
    )
    op.create_index("replay_tasks_split_idx", "replay_tasks", ["project_id", "split", "id"])


def _create_replays() -> None:
    op.create_table(
        "curator_replays",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("change_id", sa.BigInteger(), nullable=False),
        sa.Column("task_id", sa.BigInteger(), nullable=False),
        sa.Column("run_id", sa.BigInteger(), nullable=True),
        sa.Column("state", sa.Text(), server_default="queued", nullable=False),
        sa.Column("attempts", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("replay_key", sa.Text(), nullable=True),
        sa.Column("base_sha", sa.Text(), nullable=True),
        sa.Column("result_a", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("result_b", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        _stamp("created_at"),
        _stamp("updated_at"),
        sa.ForeignKeyConstraint(
            ["change_id"], ["curator_changes.id"], ondelete="CASCADE", name="curator_replays_change_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="curator_replays_project_id_fkey"
        ),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="RESTRICT", name="curator_replays_run_id_fkey"),
        sa.ForeignKeyConstraint(
            ["task_id"], ["replay_tasks.id"], ondelete="CASCADE", name="curator_replays_task_id_fkey"
        ),
        sa.PrimaryKeyConstraint("id", name="curator_replays_pkey"),
        sa.UniqueConstraint("change_id", "task_id", name="curator_replays_change_id_task_id_key"),
        sa.CheckConstraint(
            sa.and_(
                col("state").in_(STATES),
                col("attempts").between(0, MAX_ATTEMPTS),
                sa.or_(col("replay_key").is_(None), col("replay_key").regexp_match("^[0-9a-f]{64}$")),
                sa.or_(col("base_sha").is_(None), col("base_sha").regexp_match(SHA)),
                _result("result_a"),
                _result("result_b"),
                sa.or_(col("reason").is_(None), sa.func.char_length(col("reason")).between(1, MAX_REASON_CHARS)),
                (col("state") == "done") == sa.and_(col("result_a").is_not(None), col("result_b").is_not(None)),
                sa.or_(col("state") != "running", col("run_id").is_not(None)),
            ),
            name="curator_replays_check",
        ),
    )
    op.create_index("curator_replays_state_idx", "curator_replays", ["project_id", "state", "id"])


def upgrade() -> None:
    _kinds(KINDS)
    op.create_check_constraint(
        "runs_replay_schedule_check", "runs", sa.or_(col("kind") != "replay", col("schedule_id").is_not(None))
    )
    op.create_index(
        "runs_active_replay_key",
        "runs",
        ["project_id"],
        unique=True,
        postgresql_where=sa.and_(col("kind") == "replay", col("state").in_(ACTIVE)),
    )
    _create_tasks()
    _create_replays()


def downgrade() -> None:
    op.drop_table("curator_replays")
    op.drop_table("replay_tasks")
    runs = sa.table("runs", col("kind"), col("attempt"))
    for attempt in (3, 2, 1):  # a retry names the attempt before it: delete the retries first
        op.execute(runs.delete().where(runs.c.kind == "replay", runs.c.attempt == attempt))
    op.drop_index("runs_active_replay_key", table_name="runs")
    op.drop_constraint("runs_replay_schedule_check", "runs", type_="check")
    _kinds(KINDS_0055)
