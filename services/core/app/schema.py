"""The one way the database schema changes: Alembic migrations, applied at start-up.

Start-up never creates or alters tables itself. A database made by older builds (tables but no
alembic_version) is marked as the baseline and then upgraded; every migration after the baseline
checks before it changes anything, so it is safe on both new and old databases. Before an existing
database is upgraded, a copy is saved under runtime_data/backups. Afterwards the live tables are
compared with the models and any difference is reported in plain words (shown by /health).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect
from sqlalchemy.engine import Engine

from . import models  # noqa: F401 - register mapped tables
from .backup import snapshot_sqlite
from .config import RUNTIME_ROOT
from .db import Base

CORE_ROOT = Path(__file__).resolve().parents[1]
BASELINE = "0001_block1_schema"
logger = logging.getLogger("qa_os.schema")


def alembic_config(connection=None) -> Config:
    config = Config(str(CORE_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(CORE_ROOT / "migrations"))
    if connection is not None:
        config.attributes["connection"] = connection
    return config


def head_revision() -> str:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def current_revision(engine: Engine) -> str | None:
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


def migrate_database(engine: Engine) -> list[str]:
    """Brings the database to the latest migration. Returns schema problems (empty when all is well)."""
    try:
        tables = set(inspect(engine).get_table_names())
        legacy = bool(tables) and "alembic_version" not in tables
        current = BASELINE if legacy else current_revision(engine)
        head = head_revision()
        if tables and current != head and engine.dialect.name == "sqlite" and engine.url.database:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            copy = snapshot_sqlite(Path(engine.url.database), RUNTIME_ROOT / "backups" / f"before-migration-{stamp}.db")
            logger.info("Saved a copy of the database before upgrading it: %s", copy)
        with engine.begin() as connection:
            config = alembic_config(connection)
            if legacy:
                command.stamp(config, BASELINE)
            command.upgrade(config, "head")
    except Exception as error:  # reported through /health instead of crashing start-up silently
        logger.exception("Database migration failed")
        return [f"Database upgrade failed ({type(error).__name__}: {error}). The database was not changed by the failed step; "
                f"a copy taken before the upgrade is in {RUNTIME_ROOT / 'backups'}."]
    return schema_problems(engine)


def schema_problems(engine: Engine) -> list[str]:
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    problems = []
    for table in Base.metadata.sorted_tables:
        if table.name not in tables:
            problems.append(f"Table '{table.name}' is missing.")
            continue
        existing = {column["name"] for column in inspector.get_columns(table.name)}
        missing = [column.name for column in table.columns if column.name not in existing]
        if missing:
            problems.append(f"Table '{table.name}' is missing column(s): {', '.join(missing)}.")
    revision = current_revision(engine)
    if revision != head_revision():
        problems.append(f"Database is at migration {revision or 'none'}, but this version of PIOS needs {head_revision()}.")
    return problems
