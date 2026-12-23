"""Tables of sealed secrets, their bindings, credential leases, scrubs and cross-hub transfers."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    column,
    false,
    func,
    or_,
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import id_column, stamp, when


def credential_tables(metadata: MetaData) -> tuple[Table, Table, Table]:
    secrets = Table(
        "secrets",
        metadata,
        id_column(),
        Column("owner_id", BigInteger),
        Column("owner_only", Boolean, nullable=False, server_default=false()),
        Column("name", Text, nullable=False),
        Column("kind", Text, nullable=False),
        Column("env_var", Text),
        Column("url_prefix", Text),
        Column("username", Text),
        Column("sealed", LargeBinary),
        Column("nonce", LargeBinary),
        Column("key_id", Text),
        stamp("created_at"),
        stamp("updated_at"),
        when("expires_at"),
        when("deleted_at"),
        Column("profile_id", BigInteger),
        ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="RESTRICT", name="secrets_owner_id_fkey"),
        ForeignKeyConstraint(
            ["profile_id"], ["agent_profiles.id"], ondelete="RESTRICT", name="secrets_profile_id_fkey"
        ),
        PrimaryKeyConstraint("id", name="secrets_pkey"),
    )
    Index(
        "secrets_name_key",
        secrets.c.owner_id,
        secrets.c.name,
        unique=True,
        postgresql_where=secrets.c.deleted_at.is_(None),
    )
    Index(
        "secrets_profile_name_key",
        secrets.c.profile_id,
        secrets.c.name,
        unique=True,
        postgresql_where=secrets.c.deleted_at.is_(None),
    )

    secret_bindings = Table(
        "secret_bindings",
        metadata,
        Column("secret_id", BigInteger, nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("worker_id", BigInteger),
        Column("pool_id", BigInteger),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="secret_bindings_project_id_fkey"
        ),
        ForeignKeyConstraint(["secret_id"], ["secrets.id"], ondelete="CASCADE", name="secret_bindings_secret_id_fkey"),
        ForeignKeyConstraint(["worker_id"], ["workers.id"], ondelete="CASCADE", name="secret_bindings_worker_id_fkey"),
        ForeignKeyConstraint(["pool_id"], ["worker_pools.id"], ondelete="CASCADE", name="secret_bindings_pool_id_fkey"),
        CheckConstraint(
            or_(column("worker_id").is_(None), column("pool_id").is_(None)), name="secret_bindings_worker_or_pool_check"
        ),
        Index("secret_bindings_project_idx", "project_id"),
    )
    Index(
        "secret_bindings_key",
        secret_bindings.c.secret_id,
        secret_bindings.c.project_id,
        func.coalesce(secret_bindings.c.worker_id, 0),
        func.coalesce(secret_bindings.c.pool_id, 0),
        unique=True,
    )
    Index(
        "secret_bindings_pool_idx",
        secret_bindings.c.pool_id,
        postgresql_where=secret_bindings.c.pool_id.is_not(None),
    )
    Index(
        "secret_bindings_worker_idx",
        secret_bindings.c.worker_id,
        postgresql_where=secret_bindings.c.worker_id.is_not(None),
    )

    credential_leases = Table(
        "credential_leases",
        metadata,
        id_column(),
        Column("run_id", BigInteger, nullable=False),
        Column("worker_id", BigInteger, nullable=False),
        Column("secret_id", BigInteger),
        Column("provider", Text, nullable=False),
        Column("target", Text, nullable=False),
        Column("external_id", Text),
        stamp("issued_at"),
        when("expires_at"),
        when("revoked_at"),
        Column("sealed_value", LargeBinary),
        Column("nonce", LargeBinary),
        Column("key_id", Text),
        Column("token_id", BigInteger),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name="credential_leases_run_id_fkey"),
        ForeignKeyConstraint(
            ["secret_id"], ["secrets.id"], ondelete="RESTRICT", name="credential_leases_secret_id_fkey"
        ),
        ForeignKeyConstraint(
            ["worker_id"], ["workers.id"], ondelete="RESTRICT", name="credential_leases_worker_id_fkey"
        ),
        ForeignKeyConstraint(["token_id"], ["tokens.id"], ondelete="RESTRICT", name="credential_leases_token_id_fkey"),
        PrimaryKeyConstraint("id", name="credential_leases_pkey"),
        Index("credential_leases_run_idx", "run_id", "id"),
    )
    Index(
        "credential_leases_token_id_idx",
        credential_leases.c.token_id,
        unique=True,
        postgresql_where=credential_leases.c.token_id.is_not(None),
    )
    Index(
        "credential_leases_worker_idx",
        credential_leases.c.worker_id,
        postgresql_where=credential_leases.c.revoked_at.is_(None),
    )
    Index(
        "credential_leases_secret_idx",
        credential_leases.c.secret_id,
        postgresql_where=credential_leases.c.revoked_at.is_(None),
    )
    Index(
        "credential_leases_sealed_idx",
        credential_leases.c.expires_at,
        postgresql_where=credential_leases.c.sealed_value.is_not(None),
    )
    return secrets, secret_bindings, credential_leases


SCRUB_STATES = ("scanning", "done", "failed")


def scrub_table(metadata: MetaData) -> Table:
    scrubs = Table(
        "secret_scrubs",
        metadata,
        id_column(),
        Column("project_id", BigInteger, nullable=False),
        Column("requested_by", BigInteger, nullable=False),
        Column("value_sha256", Text, nullable=False),
        Column("counts", JSONB, nullable=False, server_default="{}"),
        Column("kg_build_id", BigInteger),
        Column("state", Text, nullable=False, server_default="scanning"),
        Column("sealed", LargeBinary),
        Column("nonce", LargeBinary),
        Column("key_id", Text),
        Column("sessions", JSONB),
        Column("error", Text),
        stamp("created_at"),
        when("scanned_at"),
        ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE", name="secret_scrubs_project_id_fkey"),
        ForeignKeyConstraint(
            ["requested_by"], ["users.id"], ondelete="RESTRICT", name="secret_scrubs_requested_by_fkey"
        ),
        PrimaryKeyConstraint("id", name="secret_scrubs_pkey"),
        CheckConstraint(column("state").in_(SCRUB_STATES), name="secret_scrubs_state_check"),
        CheckConstraint(func.length(column("value_sha256")) == 8, name="secret_scrubs_value_sha256_check"),
        Index("secret_scrubs_project_idx", "project_id", "id"),
    )
    return scrubs


def secret_transfer_table(metadata: MetaData) -> Table:
    return Table(
        "secret_transfers",
        metadata,
        id_column(),
        Column("token", Text, nullable=False),
        Column("owner_id", BigInteger, nullable=False),
        Column("name", Text, nullable=False),
        Column("project_id", BigInteger),
        Column("source_url", Text, nullable=False),
        Column("public_key", LargeBinary, nullable=False),
        Column("sealed_key", LargeBinary),
        Column("nonce", LargeBinary),
        Column("key_id", Text),
        stamp("created_at"),
        Column("expires_at", DateTime(timezone=True), nullable=False),
        when("used_at"),
        Column("secret_id", BigInteger),
        ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE", name="secret_transfers_owner_id_fkey"),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="secret_transfers_project_id_fkey"
        ),
        ForeignKeyConstraint(
            ["secret_id"], ["secrets.id"], ondelete="SET NULL", name="secret_transfers_secret_id_fkey"
        ),
        PrimaryKeyConstraint("id", name="secret_transfers_pkey"),
        Index("secret_transfers_token_key", "token", unique=True),
        Index("secret_transfers_owner_idx", "owner_id"),
    )
