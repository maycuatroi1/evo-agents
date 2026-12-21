"""docs_documents.folder: the folder a document sits in, null at the top; agent-qa round reports move to QA rounds.

Revision ID: 0315 (revises 0314)."""

import sqlalchemy as sa
from alembic import op

revision = "0315"
down_revision = "0314"
branch_labels = None
depends_on = None

DOCUMENTS = "docs_documents"
INDEX = "docs_documents_folder_idx"
QA_REPORT_PREFIX = "agent-qa-round-"
QA_FOLDER = "QA rounds"


def upgrade() -> None:
    op.add_column(DOCUMENTS, sa.Column("folder", sa.Text(), nullable=True))
    op.create_index(INDEX, DOCUMENTS, ["project_id", "folder", "updated_at", "id"])
    documents = sa.table(DOCUMENTS, sa.column("slug"), sa.column("folder"))
    op.execute(documents.update().where(documents.c.slug.startswith(QA_REPORT_PREFIX)).values(folder=QA_FOLDER))


def downgrade() -> None:
    op.drop_index(INDEX, table_name=DOCUMENTS)
    op.drop_column(DOCUMENTS, "folder")
