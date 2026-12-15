"""Table of the plugin pages a project's admins pin to its menu."""

from __future__ import annotations

from sqlalchemy import BigInteger, Column, MetaData, PrimaryKeyConstraint, SmallInteger, Table, Text

from evo_agents.hub.tables.columns import fkey, stamp


def plugin_pin_tables(metadata: MetaData) -> Table:
    return Table(
        "project_plugin_pins",
        metadata,
        Column("project_id", BigInteger, nullable=False),
        Column("plugin_id", BigInteger, nullable=False),
        Column("page", Text, nullable=False),
        Column("position", SmallInteger, nullable=False),
        Column("pinned_by", BigInteger),
        stamp("pinned_at"),
        fkey("project_plugin_pins", "project_id", "projects", ondelete="CASCADE"),
        fkey("project_plugin_pins", "plugin_id", "plugins", ondelete="CASCADE"),
        fkey("project_plugin_pins", "pinned_by", "users", ondelete="SET NULL"),
        PrimaryKeyConstraint("project_id", "plugin_id", "page", name="project_plugin_pins_pkey"),
    )
