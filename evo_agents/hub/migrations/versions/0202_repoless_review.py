"""A review run with no repo: the KG init of a project fed by uploads alone."""

import sqlalchemy as sa
from alembic import op

revision = "0202"
down_revision = "0201"
branch_labels = None
depends_on = None

ANY_REPOS_0131 = ("chat", "local", "task", "history", "question", "browser")
ANY_REPOS = (*ANY_REPOS_0131, "review")
col = sa.column


def _check(any_repos) -> None:
    kind = col("kind")
    op.drop_constraint("runs_kind_repos_check", "runs", type_="check")
    op.create_check_constraint(
        "runs_kind_repos_check", "runs", sa.or_(kind.in_(any_repos), (kind == "step") == col("repos").is_(None))
    )


def upgrade() -> None:
    _check(ANY_REPOS)


def downgrade() -> None:
    runs = sa.table("runs", col("kind"), col("repos"))
    op.execute(sa.delete(runs).where(runs.c.kind == "review", runs.c.repos.is_(None)))
    _check(ANY_REPOS_0131)
