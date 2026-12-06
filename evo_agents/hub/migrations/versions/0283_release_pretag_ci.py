"""The CI a release schedule runs on a release branch before the hub tags it."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0283"
down_revision = "0282"
branch_labels = None
depends_on = None

SCHEDULES = "release_schedules"
RUNS = "release_runs"
SCHEDULE_CHECK = f"{SCHEDULES}_pretag_workflow_check"
RUN_CHECK = f"{RUNS}_ci_check"
FIXES = f"{RUNS}_fixes_run_fkey"
WORKFLOW = r"^[A-Za-z0-9._-]{1,100}\.ya?ml$"
CI_STATES = ("pending", "running", "passed", "failed", "timeout")
MAX_URL_CHARS = 500

col = sa.column


def _when(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def upgrade() -> None:
    op.add_column(SCHEDULES, sa.Column("pretag_workflow", sa.Text(), nullable=True))
    workflow = col("pretag_workflow")
    op.create_check_constraint(SCHEDULE_CHECK, SCHEDULES, sa.or_(workflow.is_(None), workflow.regexp_match(WORKFLOW)))
    op.add_column(RUNS, sa.Column("fixes_run", sa.BigInteger(), nullable=True))
    op.create_foreign_key(FIXES, RUNS, "runs", ["fixes_run"], ["id"], ondelete="SET NULL")
    op.add_column(RUNS, sa.Column("ci_state", sa.Text(), nullable=True))
    op.add_column(RUNS, _when("ci_since"))
    op.add_column(RUNS, sa.Column("ci_run_id", sa.BigInteger(), nullable=True))
    op.add_column(RUNS, sa.Column("ci_url", sa.Text(), nullable=True))
    op.add_column(RUNS, sa.Column("ci_attempt", sa.Integer(), nullable=True))
    op.add_column(RUNS, sa.Column("ci_reruns", sa.Integer(), server_default="0", nullable=False))
    op.add_column(RUNS, sa.Column("ci_rerun_of_attempt", sa.Integer(), nullable=True))
    op.add_column(RUNS, _when("ci_started_at"))
    op.add_column(RUNS, sa.Column("ci_failures", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column(RUNS, sa.Column("ci_problem", sa.Text(), nullable=True))
    rule = sa.and_(
        sa.or_(col("ci_state").is_(None), col("ci_state").in_(CI_STATES)),
        sa.or_(col("ci_run_id").is_(None), col("ci_run_id") > 0),
        sa.or_(col("ci_url").is_(None), sa.func.char_length(col("ci_url")).between(1, MAX_URL_CHARS)),
        col("ci_reruns") >= 0,
    )
    op.create_check_constraint(RUN_CHECK, RUNS, rule)


def downgrade() -> None:
    op.drop_constraint(RUN_CHECK, RUNS, type_="check")
    for name in (
        "ci_problem",
        "ci_failures",
        "ci_started_at",
        "ci_rerun_of_attempt",
        "ci_reruns",
        "ci_attempt",
        "ci_url",
        "ci_run_id",
        "ci_since",
        "ci_state",
    ):
        op.drop_column(RUNS, name)
    op.drop_constraint(FIXES, RUNS, type_="foreignkey")
    op.drop_column(RUNS, "fixes_run")
    op.drop_constraint(SCHEDULE_CHECK, SCHEDULES, type_="check")
    op.drop_column(SCHEDULES, "pretag_workflow")
