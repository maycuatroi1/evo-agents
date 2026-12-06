"""The author run: a run that writes an execution plan from a member's request."""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

KINDS_0019 = ("step", "plan", "review", "judge")
KINDS = ("step", "plan", "review", "judge", "author")
MAX_REQUEST_BYTES = 16 * 1024

col = sa.column


def upgrade() -> None:
    op.drop_constraint("runs_kind_check", "runs", type_="check")
    op.create_check_constraint("runs_kind_check", "runs", col("kind").in_(KINDS))
    op.drop_constraint("runs_kind_plan_check", "runs", type_="check")
    op.create_check_constraint(
        "runs_kind_plan_check",
        "runs",
        sa.or_(col("kind") == "author", (col("kind") == "review") == col("plan_id").is_(None)),
    )
    op.add_column("runs", sa.Column("request", sa.Text(), nullable=True))
    op.create_check_constraint(
        "runs_author_request_check", "runs", (col("kind") == "author") == col("request").is_not(None)
    )
    op.create_check_constraint(
        "runs_request_size_check", "runs", sa.func.octet_length(col("request")).between(1, MAX_REQUEST_BYTES)
    )


def downgrade() -> None:
    runs = sa.table("runs", col("kind"), col("attempt"), col("resume_of_run_id"))
    op.drop_constraint("runs_request_size_check", "runs", type_="check")
    op.drop_constraint("runs_author_request_check", "runs", type_="check")
    # a resumed run and a retry name the run before them: undo those links, then delete the retries first
    op.execute(runs.delete().where(runs.c.kind == "author", runs.c.resume_of_run_id.is_not(None)))
    for attempt in (3, 2, 1):
        op.execute(runs.delete().where(runs.c.kind == "author", runs.c.attempt == attempt))
    op.drop_column("runs", "request")
    op.drop_constraint("runs_kind_plan_check", "runs", type_="check")
    op.create_check_constraint("runs_kind_plan_check", "runs", (col("kind") == "review") == col("plan_id").is_(None))
    op.drop_constraint("runs_kind_check", "runs", type_="check")
    op.create_check_constraint("runs_kind_check", "runs", col("kind").in_(KINDS_0019))
