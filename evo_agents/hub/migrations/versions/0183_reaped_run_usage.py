"""The usage of the runs the reaper ended before this revision, from their usage_update events."""

import re
from itertools import pairwise

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0183"
down_revision = "0182"
branch_labels = None
depends_on = None

ENDS = ("failed", "lost", "cancelled")
CODEX, OPENCODE, CLAUDE_CODE = "codex", "opencode", "claude-code"
CAMEL = re.compile(r"(?<!^)(?=[A-Z])")

col = sa.column


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _amount(cost) -> float | None:
    if not isinstance(cost, dict) or cost.get("currency") != "USD":
        return None
    amount = cost.get("amount")
    return float(amount) if _number(amount) and amount >= 0 else None


def _usage_of_events(runtime: str, bodies) -> dict | None:
    tokens: dict = {}
    amounts: list[float] = []
    for body in bodies:
        if not isinstance(body, dict):
            continue
        usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
        numbers = {key: value for key, value in usage.items() if _number(value)}
        if runtime == CODEX:
            tokens = {CAMEL.sub("_", key).lower(): value for key, value in numbers.items()} or tokens
        else:
            for key, value in numbers.items():
                tokens[key] = tokens.get(key, 0) + value
        amount = _amount(body.get("cost"))
        if amount is not None:
            amounts.append(amount)
    if not amounts:
        return tokens or None
    if runtime == OPENCODE:
        return {**tokens, "cost": sum(amounts)}
    total = sum(before for before, after in pairwise(amounts) if after < before) + amounts[-1]
    return {**tokens, "total_cost_usd" if runtime == CLAUDE_CODE else "cost": total}


def upgrade() -> None:
    bind = op.get_bind()
    runs = sa.table(
        "runs",
        col("id"),
        col("state"),
        col("runtime"),
        col("usage", postgresql.JSONB),
        col("parent_run_id"),
        col("session_id"),
    )
    events = sa.table("run_events", col("run_id"), col("seq"), col("kind"), col("body", postgresql.JSONB))
    later = runs.alias("later")
    told = sa.exists().where(events.c.run_id == runs.c.id, events.c.kind == "usage_update")
    went_on = sa.exists().where(later.c.parent_run_id == runs.c.id, later.c.session_id == runs.c.session_id)
    bare = sa.select(runs.c.id, runs.c.runtime).where(runs.c.state.in_(ENDS), runs.c.usage.is_(None), told, ~went_on)
    for run_id, runtime in bind.execute(bare.order_by(runs.c.id)).all():
        of_run = sa.select(events.c.body).where(events.c.run_id == run_id, events.c.kind == "usage_update")
        usage = _usage_of_events(runtime, bind.execute(of_run.order_by(events.c.seq)).scalars())
        if usage is not None:
            bind.execute(runs.update().values(usage=usage).where(runs.c.id == run_id, runs.c.usage.is_(None)))


def downgrade() -> None: ...
