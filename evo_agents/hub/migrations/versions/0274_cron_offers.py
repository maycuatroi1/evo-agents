"""Cron jobs a chat run made or offered, and the quiet fire.

Revision ID: 0274
Revises: 0273
Create Date: 2026-11-30

Plan hub-ideas-from-orca, step 12. An agent in a chat thread may set a cron job up (``evo-agents worker cron create``,
the hub tool ``cron_create``). cron_offers keeps each such request and the card the thread shows for it: the thread
(``chat_id``, ``root_id``), the hub's card message, the run and agent that asked, the job's name, schedule, time zone
and prompt, as the agent wrote them and as the card shows them, never changed after, and its state: ``open`` (an
offer waiting for a writer to press Create), ``created`` (the job exists, ``job_id``; made at once when the run's
dispatcher holds the reach ``runs``, or from the offer), ``dismissed`` or ``expired`` (an open offer past
``expires_at``, seven days after it was made). A thread holds one open offer at most (``cron_offers_open_key``).

cron_fires gain the outcome ``quiet``: the run a fire started ended with NO_REPLY, and the hub posted nothing.

Going back drops the table and turns quiet fires back into started ones.
"""

import sqlalchemy as sa
from alembic import op

revision = "0274"
down_revision = "0273"
branch_labels = None
depends_on = None

STATES = ("open", "created", "dismissed", "expired")
OUTCOMES = ("started", "busy", "missed", "refused")
QUIET = (*OUTCOMES, "quiet")
TABLE = "cron_offers"

col = sa.column


def _key(column: str, target: str, *, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], ondelete=ondelete, name=f"{TABLE}_{column}_fkey")


def _outcomes(allowed: tuple[str, ...]) -> None:
    op.drop_constraint("cron_fires_outcome_check", "cron_fires", type_="check")
    op.create_check_constraint(
        "cron_fires_outcome_check", "cron_fires", sa.or_(col("outcome").is_(None), col("outcome").in_(allowed))
    )


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("root_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("run_id", sa.BigInteger(), nullable=True),
        sa.Column("profile_id", sa.BigInteger(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("cron", sa.Text(), nullable=False),
        sa.Column("timezone", sa.Text(), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), server_default="open", nullable=False),
        sa.Column("job_id", sa.BigInteger(), nullable=True),
        sa.Column("decided_by", sa.BigInteger(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        _key("project_id", "projects", ondelete="CASCADE"),
        _key("chat_id", "chats", ondelete="CASCADE"),
        _key("root_id", "chat_messages", ondelete="CASCADE"),
        _key("message_id", "chat_messages", ondelete="SET NULL"),
        _key("run_id", "runs", ondelete="SET NULL"),
        _key("profile_id", "agent_profiles", ondelete="SET NULL"),
        _key("job_id", "cron_jobs", ondelete="SET NULL"),
        _key("decided_by", "users", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=f"{TABLE}_pkey"),
        sa.CheckConstraint(col("state").in_(STATES), name=f"{TABLE}_state_check"),
    )
    op.create_index(
        f"{TABLE}_open_key", TABLE, ["chat_id", "root_id"], unique=True, postgresql_where=col("state") == "open"
    )
    op.create_index(f"{TABLE}_message_idx", TABLE, ["message_id"])
    _outcomes(QUIET)


def downgrade() -> None:
    fires = sa.table("cron_fires", col("outcome"))
    op.execute(fires.update().where(fires.c.outcome == "quiet").values(outcome="started"))
    _outcomes(OUTCOMES)
    op.drop_table(TABLE)
