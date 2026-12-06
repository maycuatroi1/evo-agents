"""Quota pacing: the strategy quota-pacing, its thresholds, a policy of each account pool, and weekly budgets."""

import sqlalchemy as sa
from alembic import op

revision = "0258"
down_revision = "0257"
branch_labels = None
depends_on = None

OLD_STRATEGIES = ("round-robin", "weighted-round-robin", "fill-first")
STRATEGIES = (*OLD_STRATEGIES, "quota-pacing")
STRATEGY_CHECK = "account_policies_strategy_check"
MAX_BUDGET_USD = 1_000_000

col = sa.column


def _thresholds(table: str) -> None:
    op.add_column(table, sa.Column("hard_reserve_pct", sa.SmallInteger(), server_default="10", nullable=False))
    op.add_column(table, sa.Column("five_hour_ceiling_pct", sa.SmallInteger(), server_default="90", nullable=False))
    op.create_check_constraint(f"{table}_hard_reserve_pct_check", table, col("hard_reserve_pct").between(0, 100))
    op.create_check_constraint(
        f"{table}_five_hour_ceiling_pct_check", table, col("five_hour_ceiling_pct").between(1, 100)
    )


def upgrade() -> None:
    op.drop_constraint(STRATEGY_CHECK, "account_policies", type_="check")
    op.create_check_constraint(STRATEGY_CHECK, "account_policies", col("strategy").in_(STRATEGIES))
    _thresholds("account_policies")
    op.add_column("account_pools", sa.Column("strategy", sa.Text(), server_default="round-robin", nullable=False))
    op.create_check_constraint("account_pools_strategy_check", "account_pools", col("strategy").in_(STRATEGIES))
    _thresholds("account_pools")
    op.add_column("accounts", sa.Column("weekly_budget_usd", sa.Numeric(12, 2), nullable=True))
    op.add_column("accounts", sa.Column("weekly_reset_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "accounts_weekly_budget_usd_check",
        "accounts",
        sa.or_(col("weekly_budget_usd").is_(None), col("weekly_budget_usd").between(0.01, MAX_BUDGET_USD)),
    )


def downgrade() -> None:
    op.drop_column("accounts", "weekly_reset_at")
    op.drop_column("accounts", "weekly_budget_usd")
    for name in ("five_hour_ceiling_pct", "hard_reserve_pct", "strategy"):
        op.drop_column("account_pools", name)
    for name in ("five_hour_ceiling_pct", "hard_reserve_pct"):
        op.drop_column("account_policies", name)
    op.drop_constraint(STRATEGY_CHECK, "account_policies", type_="check")
    policies = sa.table("account_policies", col("strategy"))
    op.execute(policies.update().where(col("strategy") == "quota-pacing").values(strategy="round-robin"))
    op.create_check_constraint(STRATEGY_CHECK, "account_policies", col("strategy").in_(OLD_STRATEGIES))
