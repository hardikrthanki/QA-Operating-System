from __future__ import annotations

import sqlite3

from alembic import command
from sqlalchemy import create_engine, inspect

from app.config import RUNTIME_ROOT
from app.db import Base
from app.schema import alembic_config, current_revision, head_revision, migrate_database, schema_problems

NEEDS_ONLY_LOG = "Screen 1: Total (/t) — NEEDS EXPECTATION\nChecks that need a defined expectation (not counted as passed): 1\nResult: BLOCKED"
FAILED_LOG = "Screen 1: Total (/t) — FAIL\nChecks that need a defined expectation (not counted as passed): 1\nResult: FAIL"


def _engine(path):
    return create_engine(f"sqlite:///{path.as_posix()}")


def test_new_database_is_built_by_migrations_only(tmp_path):
    engine = _engine(tmp_path / "new.db")
    assert migrate_database(engine) == []
    assert current_revision(engine) == head_revision()
    assert {table.name for table in Base.metadata.sorted_tables} <= set(inspect(engine).get_table_names())
    assert migrate_database(engine) == []


def test_database_from_an_older_build_is_backed_up_stamped_and_upgraded(tmp_path):
    path = tmp_path / "legacy.db"
    engine = _engine(path)
    Base.metadata.create_all(engine)
    with sqlite3.connect(path) as db:
        db.execute("DROP TABLE agent_findings")
        db.execute("ALTER TABLE test_cases DROP COLUMN details_json")
        for run_id, logs in (("e1", NEEDS_ONLY_LOG), ("e2", FAILED_LOG)):
            db.execute("INSERT INTO executions (id, project_id, test_case_id, environment_id, status, logs, db_check_result, executed_at) "
                       "VALUES (?, 'p1', 'c1', 'env1', ?, ?, 'live_run', '2026-01-01')",
                       (run_id, "BLOCKED" if run_id == "e1" else "FAIL", logs))
    backups_before = set((RUNTIME_ROOT / "backups").glob("before-migration-*.db")) if (RUNTIME_ROOT / "backups").is_dir() else set()

    assert migrate_database(engine) == []
    assert current_revision(engine) == head_revision()
    assert "agent_findings" in inspect(engine).get_table_names()
    assert "details_json" in {column["name"] for column in inspect(engine).get_columns("test_cases")}
    with sqlite3.connect(path) as db:
        statuses = dict(db.execute("SELECT id, status FROM executions"))
    assert statuses == {"e1": "NOT_VERIFIED", "e2": "FAIL"}
    new_backups = set((RUNTIME_ROOT / "backups").glob("before-migration-*.db")) - backups_before
    assert new_backups, "an existing database must be copied before it is upgraded"
    with sqlite3.connect(next(iter(new_backups))) as copy:
        assert copy.execute("SELECT count(*) FROM executions").fetchone()[0] == 2


def test_database_at_an_older_revision_is_upgraded(tmp_path):
    path = tmp_path / "rev2.db"
    engine = _engine(path)
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        command.stamp(alembic_config(connection), "0002_block1b_agents")
    assert current_revision(engine) == "0002_block1b_agents"
    assert migrate_database(engine) == []
    assert current_revision(engine) == head_revision()


def test_schema_differences_are_reported_in_plain_words(tmp_path, client):
    import app.main as main_module

    path = tmp_path / "broken.db"
    engine = _engine(path)
    assert migrate_database(engine) == []
    with sqlite3.connect(path) as db:
        db.execute("ALTER TABLE executions DROP COLUMN db_check_result")
    problems = schema_problems(engine)
    assert problems == ["Table 'executions' is missing column(s): db_check_result."]

    main_module.SCHEMA_PROBLEMS[:] = problems
    try:
        health = client.get("/health")
        assert health.status_code == 503
        assert "Database needs attention: Table 'executions' is missing column(s): db_check_result." in health.json()["detail"]
    finally:
        main_module.SCHEMA_PROBLEMS.clear()
    assert client.get("/health").status_code == 200
