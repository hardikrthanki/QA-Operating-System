"""Checks for migrations. The baseline builds the current models on a new database, so every later
migration must look before it changes anything."""
from __future__ import annotations

from alembic import op
from sqlalchemy import inspect


def has_table(name: str) -> bool:
    return name in inspect(op.get_bind()).get_table_names()


def has_column(table: str, column: str) -> bool:
    return has_table(table) and column in {item["name"] for item in inspect(op.get_bind()).get_columns(table)}


def has_index(table: str, name: str) -> bool:
    return has_table(table) and name in {item["name"] for item in inspect(op.get_bind()).get_indexes(table)}


def add_column_if_missing(table: str, column) -> None:
    if has_table(table) and not has_column(table, column.name):
        op.add_column(table, column)
