"""An index of kg_provenance by element, for the rows a build's change note names.

Revision ID: 0271
Revises: 0270
Create Date: 2026-11-30

The api applies what a build changed to the snapshot it holds by reading only the rows the build's notice names
(``evo_agents.hub.kg_graph_delta.read``), the provenance rows among them by ``elem_id``, a thousand at a time. The
table's only index was its key (project_id, branch_id, row_key), so each thousand read every provenance row of the
project's branch: seconds on the hub's largest graph, for a build of a few rows (plan kg-hub-serve-latency, a3).
kg_provenance_elem_idx (project_id, branch_id, elem_id) gives those rows. Nothing else changes, and the code before it
runs on the schema after it.

The index is built in the migration's transaction, not CONCURRENTLY: ``evo_agents.hub.migrate`` runs the chain in one
transaction that changes nothing when a revision fails, and CONCURRENTLY cannot run inside one. The build holds a
SHARE lock on kg_provenance, which lets every read through and makes only a build's writes of provenance wait for it.

Going back drops the index.
"""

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
