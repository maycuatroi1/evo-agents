"""Tables of accounts, account policies, provider accounts, members' emails and credential shares."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Double,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    PrimaryKeyConstraint,
    SmallInteger,
    Table,
    Text,
    func,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import stamp, when


def email_table(metadata: MetaData) -> Table:
    user_emails = Table(
        "user_emails",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("user_id", BigInteger, nullable=False),
        Column("email", Text, nullable=False),
        stamp("created_at"),
        ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE", name="user_emails_user_id_fkey"),
        PrimaryKeyConstraint("id", name="user_emails_pkey"),
        Index("user_emails_user_idx", "user_id"),
    )
    Index("user_emails_email_key", func.lower(user_emails.c.email), unique=True)
    return user_emails


def account_tables(metadata: MetaData) -> tuple[Table, Table, Table, Table, Table]:
    accounts = Table(
        "accounts",
        metadata,
        Column("secret_id", BigInteger, nullable=False),
        Column("weight", Integer, nullable=False, server_default="1"),
        Column("priority", Integer, nullable=False, server_default="0"),
        when("paused_at"),
        when("cooldown_until"),
        Column("cooldown_reason", Text),
        when("last_leased_at"),
        Column("rotation", Double, nullable=False, server_default="0"),
        stamp("updated_at"),
        Column("last_usage", JSONB),
        when("last_usage_at"),
        Column("oauth_sealed", LargeBinary),
        Column("oauth_nonce", LargeBinary),
        Column("oauth_key_id", Text),
        Column("weekly_budget_usd", Numeric(12, 2)),
        when("weekly_reset_at"),
        ForeignKeyConstraint(["secret_id"], ["secrets.id"], ondelete="CASCADE", name="accounts_secret_id_fkey"),
        PrimaryKeyConstraint("secret_id", name="accounts_pkey"),
    )
    account_policies = Table(
        "account_policies",
        metadata,
        Column("owner_id", BigInteger, nullable=False),
        Column("project_id", BigInteger, nullable=False),
        Column("strategy", Text, nullable=False, server_default="round-robin"),
        Column("cooldown_seconds", Integer, nullable=False, server_default="3600"),
        Column("failover", Boolean, nullable=False, server_default=true()),
        Column("max_failovers", SmallInteger, nullable=False, server_default="3"),
        stamp("updated_at"),
        Column("hard_reserve_pct", SmallInteger, nullable=False, server_default="10"),
        Column("five_hour_ceiling_pct", SmallInteger, nullable=False, server_default="90"),
        ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="RESTRICT", name="account_policies_owner_id_fkey"),
        ForeignKeyConstraint(
            ["project_id"], ["projects.id"], ondelete="CASCADE", name="account_policies_project_id_fkey"
        ),
        PrimaryKeyConstraint("owner_id", "project_id", name="account_policies_pkey"),
    )
    run_accounts = Table(
        "run_accounts",
        metadata,
        Column("run_id", BigInteger, nullable=False),
        Column("env_var", Text, nullable=False),
        Column("secret_id", BigInteger, nullable=False),
        Column("how", Text, nullable=False),
        stamp("chosen_at"),
        Column("failovers", SmallInteger, nullable=False, server_default="0"),
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE", name="run_accounts_run_id_fkey"),
        ForeignKeyConstraint(["secret_id"], ["secrets.id"], ondelete="RESTRICT", name="run_accounts_secret_id_fkey"),
        PrimaryKeyConstraint("run_id", "env_var", name="run_accounts_pkey"),
        Index("run_accounts_secret_idx", "secret_id"),
    )
    provider_accounts = Table(
        "provider_accounts",
        metadata,
        Column("secret_id", BigInteger, nullable=False),
        Column("provider", Text, nullable=False),
        Column("base_url", Text, nullable=False),
        Column("api_format", Text, nullable=False),
        Column("models", JSONB, nullable=False, server_default="[]"),
        stamp("updated_at"),
        ForeignKeyConstraint(
            ["secret_id"], ["secrets.id"], ondelete="CASCADE", name="provider_accounts_secret_id_fkey"
        ),
        PrimaryKeyConstraint("secret_id", name="provider_accounts_pkey"),
    )
    return accounts, account_policies, run_accounts, email_table(metadata), provider_accounts


def share_tables(metadata: MetaData, credential_leases: Table) -> tuple[Table, Table]:

    def key(table: str, column: str, target: str, ondelete: str) -> ForeignKeyConstraint:
        return ForeignKeyConstraint([column], [f"{target}.id"], ondelete=ondelete, name=f"{table}_{column}_fkey")

    shares = Table(
        "credential_shares",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("secret_id", BigInteger, nullable=False),
        Column("grantee_kind", Text, nullable=False),
        Column("grantee_user_id", BigInteger),
        Column("grantee_unit_id", BigInteger),
        Column("level", Text),
        Column("budget_usd", Numeric(12, 2)),
        Column("usage_ceiling_pct", SmallInteger),
        Column("max_running", Integer),
        when("expires_at"),
        when("terms_ack_at"),
        Column("created_by", BigInteger, nullable=False),
        stamp("created_at"),
        when("revoked_at"),
        Column("revoked_by", BigInteger),
        Column("run_id", BigInteger),
        key("credential_shares", "secret_id", "secrets", "CASCADE"),
        key("credential_shares", "grantee_user_id", "users", "CASCADE"),
        key("credential_shares", "grantee_unit_id", "org_units", "RESTRICT"),
        key("credential_shares", "created_by", "users", "RESTRICT"),
        key("credential_shares", "revoked_by", "users", "RESTRICT"),
        key("credential_shares", "run_id", "runs", ondelete="SET NULL"),
        PrimaryKeyConstraint("id", name="credential_shares_pkey"),
        Index("credential_shares_user_idx", "grantee_user_id"),
        Index("credential_shares_unit_idx", "grantee_unit_id"),
    )
    Index("credential_shares_secret_idx", shares.c.secret_id, postgresql_where=shares.c.revoked_at.is_(None))
    Index("credential_shares_run_idx", shares.c.run_id, postgresql_where=shares.c.run_id.is_not(None))
    projects = Table(
        "credential_share_projects",
        metadata,
        Column("share_id", BigInteger, nullable=False),
        Column("project_id", BigInteger, nullable=False),
        key("credential_share_projects", "share_id", "credential_shares", "CASCADE"),
        key("credential_share_projects", "project_id", "projects", "CASCADE"),
        PrimaryKeyConstraint("share_id", "project_id", name="credential_share_projects_pkey"),
        Index("credential_share_projects_project_idx", "project_id"),
    )
    credential_leases.append_column(Column("principal_id", BigInteger))
    credential_leases.append_column(Column("share_id", BigInteger))
    credential_leases.append_constraint(key("credential_leases", "principal_id", "users", ondelete="SET NULL"))
    credential_leases.append_constraint(key("credential_leases", "share_id", "credential_shares", ondelete="SET NULL"))
    leases = credential_leases.c
    Index("credential_leases_share_idx", leases.share_id, postgresql_where=leases.share_id.is_not(None))
    credential_leases.append_column(Column("token_hash", LargeBinary))
    where = credential_leases.c.token_hash.is_not(None)
    Index("credential_leases_token_idx", credential_leases.c.token_hash, unique=True, postgresql_where=where)
    metadata.tables["runs"].append_column(Column("gateway_provider", Text))
    return shares, projects
