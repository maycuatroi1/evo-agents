"""DLP kinds card_number, contract_number and customer_phone, and gateway_calls: one row per model call.

Revision ID: 0306 (revises 0305)."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0306"
down_revision = "0305"
branch_labels = None
depends_on = None

MODES = ("off", "redact", "block")
OLD_KINDS = ("cif", "national_id", "account_number", "financial_figure", "contract_keyword")
KINDS = (*OLD_KINDS, "card_number", "contract_number", "customer_phone")
SURFACES = ("gateway_proxy", "hub_runtime")
ACTIONS = ("redacted", "blocked")
CALL_ACTIONS = ("sent", *ACTIONS)
MAX_KEYWORDS = 50

col = sa.column


def _texts(name: str):
    return sa.column(name, postgresql.ARRAY(sa.Text()))


def _checks(kinds: tuple[str, ...]) -> None:
    op.drop_constraint("dlp_policies_check", "dlp_policies", type_="check")
    op.create_check_constraint(
        "dlp_policies_check",
        "dlp_policies",
        sa.and_(
            col("mode").in_(MODES),
            _texts("kinds").contained_by(postgresql.array(kinds, type_=sa.Text())),
            sa.func.cardinality(_texts("keywords")) <= MAX_KEYWORDS,
        ),
    )
    op.drop_constraint("dlp_counts_check", "dlp_counts", type_="check")
    op.create_check_constraint(
        "dlp_counts_check",
        "dlp_counts",
        sa.and_(
            col("kind").in_(kinds),
            col("surface").in_(SURFACES),
            col("action").in_(ACTIONS),
            col("count") >= 0,
        ),
    )


def upgrade() -> None:
    _checks(KINDS)
    op.create_table(
        "gateway_calls",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("project_id", sa.BigInteger(), nullable=False),
        sa.Column("run_id", sa.BigInteger(), nullable=True),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("surface", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("sink", sa.Text(), nullable=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("findings", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="gateway_calls_pkey"),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="gateway_calls_project_id_fkey"
        ),
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="SET NULL", name="gateway_calls_run_id_fkey"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL", name="gateway_calls_user_id_fkey"),
        sa.CheckConstraint(
            sa.and_(col("surface").in_(SURFACES), col("action").in_(CALL_ACTIONS)), name="gateway_calls_check"
        ),
    )
    op.create_index("gateway_calls_project_id_idx", "gateway_calls", ["project_id", "id"])


def downgrade() -> None:
    op.drop_index("gateway_calls_project_id_idx", table_name="gateway_calls")
    op.drop_table("gateway_calls")
    counts = sa.table("dlp_counts", col("kind"))
    op.execute(counts.delete().where(col("kind").not_in(OLD_KINDS)))
    policies = sa.table("dlp_policies", _texts("kinds"))
    kept = policies.c.kinds
    for kind in KINDS[len(OLD_KINDS) :]:
        kept = sa.func.array_remove(kept, sa.cast(kind, sa.Text()), type_=postgresql.ARRAY(sa.Text()))
    op.execute(policies.update().values(kinds=kept))
    _checks(OLD_KINDS)
