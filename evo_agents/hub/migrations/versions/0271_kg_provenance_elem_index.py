"""An index of kg_provenance by element, for the rows a build's change note names."""

from alembic import op

revision = "0271"
down_revision = "0270"
branch_labels = None
depends_on = None

INDEX = "kg_provenance_elem_idx"


def upgrade() -> None:
    op.create_index(INDEX, "kg_provenance", ["project_id", "branch_id", "elem_id"])


def downgrade() -> None:
    op.drop_index(INDEX, table_name="kg_provenance")
