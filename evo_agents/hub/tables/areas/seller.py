"""Tables of paid plugins: the hub's identity, listings, bundles, orders, payouts and purchases."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    MetaData,
    Numeric,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB

from evo_agents.hub.tables.columns import stamp, when

HUB_ID = r"hub_[0-9a-f]{32}"
ORDER_NUMBER = r"ORD-[0-9]{4}-[0-9]{4,}"
LISTING_STATES = ("draft", "listed", "withdrawn")
ORDER_STATES = ("open", "paid", "cancelled")
MAX_MONTHS = 36
MAX_CONTACT_CHARS = 200
MAX_URL_CHARS = 500
MAX_INVOICE_CHARS = 100
MAX_NOTE_CHARS = 500
MAX_ERROR_CHARS = 2000


def _usd(name: str, digits: int = 12) -> Column:
    return Column(name, Numeric(digits, 2), nullable=False)


def _user(table: str, column: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint([column], ["users.id"], ondelete="RESTRICT", name=f"{table}_{column}_fkey")


def _licence() -> list[Column]:
    return [
        Column("license_id", Text),
        Column("valid_from", Date),
        Column("valid_until", Date),
        Column("key_id", Text),
        Column("token", Text),
    ]


def seller_tables(metadata: MetaData) -> tuple[Table, ...]:
    identity = Table(
        "hub_identity",
        metadata,
        Column("singleton", Boolean, nullable=False, server_default=true()),
        Column("hub_id", Text, nullable=False),
        stamp("created_at"),
        PrimaryKeyConstraint("singleton", name="hub_identity_pkey"),
    )
    listings = Table(
        "market_listings",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("plugin", Text, nullable=False),
        Column("publisher", Text, nullable=False),
        Column("signer", Text, nullable=False),
        Column("owner_id", BigInteger, nullable=False),
        _usd("usd_per_hub_month", 10),
        Column("state", Text, nullable=False, server_default="draft"),
        stamp("created_at"),
        stamp("updated_at"),
        _user("market_listings", "owner_id"),
        PrimaryKeyConstraint("id", name="market_listings_pkey"),
        UniqueConstraint("plugin", name="market_listings_plugin_key"),
    )
    bundles = Table(
        "market_bundles",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("listing_id", BigInteger, nullable=False),
        Column("version", Text, nullable=False),
        Column("sha256", Text, nullable=False),
        Column("size", BigInteger, nullable=False),
        Column("signature", JSONB, nullable=False),
        Column("signed_by", Text, nullable=False),
        Column("uploaded_by", BigInteger, nullable=False),
        stamp("uploaded_at"),
        ForeignKeyConstraint(
            ["listing_id"], ["market_listings.id"], ondelete="CASCADE", name="market_bundles_listing_id_fkey"
        ),
        _user("market_bundles", "uploaded_by"),
        PrimaryKeyConstraint("id", name="market_bundles_pkey"),
        UniqueConstraint("listing_id", "version", name="market_bundles_version_key"),
    )
    orders = Table(
        "market_orders",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("number", Text, nullable=False),
        Column("listing_id", BigInteger, nullable=False),
        Column("buyer_hub", Text, nullable=False),
        Column("buyer_url", Text),
        Column("buyer_address", Text),
        Column("buyer_name", Text, nullable=False),
        Column("buyer_email", Text, nullable=False),
        Column("months", Integer, nullable=False),
        _usd("usd_per_month", 10),
        _usd("usd_total"),
        Column("secret_hash", Text, nullable=False),
        Column("state", Text, nullable=False, server_default="open"),
        Column("payment", JSONB, nullable=False, server_default="{}"),
        stamp("created_at"),
        Column("invoice", Text),
        Column("closed_by", BigInteger),
        when("closed_at"),
        *_licence(),
        when("issued_at"),
        ForeignKeyConstraint(
            ["listing_id"], ["market_listings.id"], ondelete="RESTRICT", name="market_orders_listing_id_fkey"
        ),
        _user("market_orders", "closed_by"),
        PrimaryKeyConstraint("id", name="market_orders_pkey"),
        UniqueConstraint("number", name="market_orders_number_key"),
        UniqueConstraint("license_id", name="market_orders_license_id_key"),
        Index("market_orders_hub_idx", "buyer_hub", "listing_id"),
        Index("market_orders_address_idx", "buyer_address", "state"),
    )
    payouts = Table(
        "market_payouts",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("month", Date, nullable=False),
        Column("publisher", Text, nullable=False),
        _usd("gross_usd"),
        _usd("publisher_usd"),
        _usd("platform_usd"),
        Column("paid_by", BigInteger, nullable=False),
        stamp("paid_at"),
        Column("note", Text),
        _user("market_payouts", "paid_by"),
        PrimaryKeyConstraint("id", name="market_payouts_pkey"),
        UniqueConstraint("month", "publisher", name="market_payouts_month_key"),
    )
    purchases = Table(
        "market_purchases",
        metadata,
        Column("id", BigInteger, Identity(always=True), nullable=False),
        Column("source_id", BigInteger),
        Column("seller", Text, nullable=False),
        Column("seller_url", Text, nullable=False),
        Column("plugin", Text, nullable=False),
        Column("publisher", Text, nullable=False),
        Column("signer", Text, nullable=False),
        Column("number", Text, nullable=False),
        Column("months", Integer, nullable=False),
        _usd("usd_total"),
        Column("secret", JSONB, nullable=False),
        Column("state", Text, nullable=False, server_default="open"),
        Column("placed_by", BigInteger, nullable=False),
        stamp("placed_at"),
        when("checked_at"),
        Column("last_error", Text),
        *_licence(),
        when("received_at"),
        when("reminded_at"),
        ForeignKeyConstraint(
            ["source_id"], ["market_sources.id"], ondelete="SET NULL", name="market_purchases_source_id_fkey"
        ),
        _user("market_purchases", "placed_by"),
        PrimaryKeyConstraint("id", name="market_purchases_pkey"),
        UniqueConstraint("seller_url", "number", name="market_purchases_number_key"),
        Index("market_purchases_plugin_idx", "plugin", "valid_until"),
    )
    return identity, listings, bundles, orders, payouts, purchases
