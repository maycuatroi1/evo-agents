"""The format of a version of a document of the feature docs: docs_versions.format."""

import sqlalchemy as sa
from alembic import op

revision = "0233"
down_revision = "0232"
branch_labels = None
depends_on = None

FORMATS = ("markdown", "html")


def upgrade() -> None:
    op.add_column("docs_versions", sa.Column("format", sa.Text(), server_default="markdown", nullable=False))
    op.create_check_constraint("docs_versions_format_check", "docs_versions", sa.column("format").in_(FORMATS))


def downgrade() -> None:
    op.drop_constraint("docs_versions_format_check", "docs_versions", type_="check")
    op.drop_column("docs_versions", "format")
