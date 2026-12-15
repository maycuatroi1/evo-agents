"""Column and key shapes the table modules repeat; each helper returns a new object, as SQLAlchemy needs one per
table.
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Column, DateTime, ForeignKeyConstraint, Identity, func


def stamp(name: str) -> Column:
    return Column(name, DateTime(timezone=True), nullable=False, server_default=func.now())


def when(name: str) -> Column:
    return Column(name, DateTime(timezone=True))


def id_column() -> Column:
    return Column("id", BigInteger, Identity(always=True), nullable=False)


def fkey(
    table: str, column: str, target: str, ondelete: str, *, field: str = "id", use_alter: bool = False
) -> ForeignKeyConstraint:
    ref = target if "." in target else f"{target}.{field}"
    return ForeignKeyConstraint([column], [ref], ondelete=ondelete, name=f"{table}_{column}_fkey", use_alter=use_alter)


def sandbox_columns(table: str) -> list:
    return [
        when("sandboxed_at"),
        Column("sandboxed_by", BigInteger),
        fkey(table, "sandboxed_by", "users", ondelete="SET NULL"),
    ]
