"""The ops threads of a project's default system: the rule ``ops`` of orchestrator_threads, the thread of a batch, and
the breaker of a system's ops."""

import sqlalchemy as sa
from alembic import op

revision = "0241"
down_revision = "0240"
branch_labels = None
depends_on = None

THREADS = "orchestrator_threads"
RULES_BEFORE = ("failed", "stale", "escalate", "loop", "idle", "rounds", "budget")
RULES = (*RULES_BEFORE, "ops")
OUTCOMES = ("answer", "reassign", "ask_owner")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} in ({', '.join(repr(value) for value in values)})"


def _rules(values: tuple[str, ...]) -> None:
    op.drop_constraint(f"{THREADS}_rule_check", THREADS, type_="check")
    op.create_check_constraint(f"{THREADS}_rule_check", THREADS, _in("rule", values))


def upgrade() -> None:
    _rules(RULES)
    op.add_column("ops_batches", sa.Column("thread_id", sa.BigInteger(), nullable=True))
    op.add_column("ops_batches", sa.Column("recurring", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.create_foreign_key(
        "ops_batches_thread_id_fkey", "ops_batches", THREADS, ["thread_id"], ["id"], ondelete="SET NULL"
    )
    op.add_column("agent_systems", sa.Column("ops_failures", sa.Integer(), server_default="0", nullable=False))


def downgrade() -> None:
    op.drop_column("agent_systems", "ops_failures")
    op.drop_constraint("ops_batches_thread_id_fkey", "ops_batches", type_="foreignkey")
    op.drop_column("ops_batches", "recurring")
    op.drop_column("ops_batches", "thread_id")
    op.execute(f"DELETE FROM {THREADS} WHERE rule = 'ops'")
    _rules(RULES_BEFORE)
