"""Skills: bundles of global skills held by the hub itself, skill names unique ignoring case, bounds on versions."""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

GLOBAL_KINDS = "('skill-bundle')"
RESERVED = "('synced', 'learned')"
MAX_DESCRIPTION = 4096
MAX_SOURCE_REPO = 200

UPGRADE = (
    "ALTER TABLE blobs DROP CONSTRAINT blobs_pkey",
    "ALTER TABLE blobs ALTER COLUMN project_id DROP NOT NULL",
    "ALTER TABLE blobs ADD CONSTRAINT blobs_holder_key UNIQUE NULLS NOT DISTINCT (project_id, sha256)",
    f"ALTER TABLE blobs ADD CONSTRAINT blobs_hub_kind CHECK (project_id IS NOT NULL OR kind IN {GLOBAL_KINDS})",
    "ALTER TABLE blob_uploads ALTER COLUMN project_id DROP NOT NULL",
    f"""
    ALTER TABLE blob_uploads ADD CONSTRAINT blob_uploads_hub_kind
        CHECK (project_id IS NOT NULL OR kind IN {GLOBAL_KINDS})
    """,
    "DROP INDEX skills_global_key",
    "DROP INDEX skills_project_key",
    "CREATE UNIQUE INDEX skills_global_key ON skills (lower(name)) WHERE scope = 'global'",
    "CREATE UNIQUE INDEX skills_project_key ON skills (project_id, lower(name)) WHERE scope = 'project'",
    f"ALTER TABLE skills ADD CONSTRAINT skills_name_reserved CHECK (lower(name) NOT IN {RESERVED})",
    f"""
    ALTER TABLE skill_versions
        ADD CONSTRAINT skill_versions_bounds CHECK (
            char_length(name) <= 100 AND char_length(description) <= {MAX_DESCRIPTION}
            AND char_length(source_repo) <= {MAX_SOURCE_REPO})
    """,
)

# going back drops the hub's own blobs and uploads, which the old schema cannot hold
DOWNGRADE = (
    "ALTER TABLE skill_versions DROP CONSTRAINT skill_versions_bounds",
    "ALTER TABLE skills DROP CONSTRAINT skills_name_reserved",
    "DROP INDEX skills_project_key",
    "DROP INDEX skills_global_key",
    "CREATE UNIQUE INDEX skills_global_key ON skills (name) WHERE scope = 'global'",
    "CREATE UNIQUE INDEX skills_project_key ON skills (project_id, name) WHERE scope = 'project'",
    "ALTER TABLE blob_uploads DROP CONSTRAINT blob_uploads_hub_kind",
    "DELETE FROM blob_uploads WHERE project_id IS NULL",
    "ALTER TABLE blob_uploads ALTER COLUMN project_id SET NOT NULL",
    "ALTER TABLE blobs DROP CONSTRAINT blobs_hub_kind",
    "DELETE FROM blobs WHERE project_id IS NULL",
    "ALTER TABLE blobs DROP CONSTRAINT blobs_holder_key",
    "ALTER TABLE blobs ALTER COLUMN project_id SET NOT NULL",
    "ALTER TABLE blobs ADD PRIMARY KEY (project_id, sha256)",
)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE:
        op.execute(statement)
