"""No budget by default: a stored system spec whose trace_usd or daily_usd is the old default of 200 USD sets none."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0251"
down_revision = "0250"
branch_labels = None
depends_on = None

OLD_DEFAULT_USD = 200
LIMITS = ("trace_usd", "daily_usd")


def upgrade() -> None:
    for name in ("agent_systems", "agent_system_revisions"):
        specs = sa.table(name, sa.column("spec", JSONB))
        for limit in LIMITS:
            value = specs.c.spec["limits"][limit]
            op.execute(
                sa.update(specs)
                .values(
                    spec=sa.func.jsonb_set(
                        specs.c.spec, sa.literal(["limits", limit], sa.ARRAY(sa.Text)), sa.func.to_jsonb(0)
                    )
                )
                .where(sa.func.jsonb_typeof(value) == "number", value.astext.cast(sa.Numeric) == OLD_DEFAULT_USD)
            )


def downgrade() -> None:
    pass
