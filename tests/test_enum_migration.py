import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "006_normalize_legacy_enum_labels.py"
)
DELIVERY_MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "005_track_delivery_outcomes.py"
)


@pytest.mark.parametrize(
    ("migration_method", "source_labels", "target_labels"),
    [
        (
            "upgrade",
            (
                ("PENDING", "PROCESSING", "COMPLETED", "FAILED", "CANCELLED"),
                ("PENDING", "FOUND", "NOT_FOUND", "ERROR"),
                ("CHECKED", "SUBSCRIBED", "UNSUBSCRIBED"),
            ),
            (
                ("pending", "processing", "completed", "failed", "cancelled"),
                ("pending", "found", "not_found", "error"),
                ("checked", "subscribed", "unsubscribed"),
            ),
        ),
        (
            "downgrade",
            (
                ("pending", "processing", "completed", "failed", "cancelled"),
                ("pending", "found", "not_found", "error"),
                ("checked", "subscribed", "unsubscribed"),
            ),
            (
                ("PENDING", "PROCESSING", "COMPLETED", "FAILED", "CANCELLED"),
                ("PENDING", "FOUND", "NOT_FOUND", "ERROR"),
                ("CHECKED", "SUBSCRIBED", "UNSUBSCRIBED"),
            ),
        ),
    ],
)
def test_enum_migration_guards_legacy_and_already_normalized_labels(
    monkeypatch, migration_method, source_labels, target_labels
):
    migration = run_path(str(MIGRATION_PATH))
    statements = []
    monkeypatch.setattr(migration["op"], "execute", statements.append)
    monkeypatch.setattr(
        migration["op"],
        "get_bind",
        lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
    )

    migration[migration_method]()

    expected_enum_names = (
        "playliststatus",
        "trackmatchstatus",
        "subscriptioneventtype",
    )
    assert len(statements) == len(expected_enum_names)

    for statement, enum_name, source, target in zip(
        statements, expected_enum_names, source_labels, target_labels, strict=True
    ):
        source_array = ", ".join(f"'{label}'" for label in source)
        target_array = ", ".join(f"'{label}'" for label in target)
        assert f"IF current_labels = ARRAY[{source_array}]::text[]" in statement
        assert f"ELSIF current_labels IS DISTINCT FROM ARRAY[{target_array}]::text[]" in statement
        assert f"RAISE EXCEPTION 'Unexpected labels for enum {enum_name}" in statement
        for old_label, new_label in zip(source, target, strict=True):
            assert (
                f"ALTER TYPE {enum_name} RENAME VALUE '{old_label}' TO '{new_label}';"
                in statement
            )


def test_delivery_backfill_accepts_legacy_and_normalized_enum_labels(monkeypatch):
    migration = run_path(str(DELIVERY_MIGRATION_PATH))
    statements = []
    monkeypatch.setattr(migration["op"], "add_column", lambda *args, **kwargs: None)
    monkeypatch.setattr(migration["op"], "execute", statements.append)

    migration["upgrade"]()

    assert len(statements) == 1
    assert "CAST(match_status AS TEXT) IN ('found', 'FOUND')" in statements[0]
    assert (
        "CAST(status AS TEXT) IN ('pending', 'processing', 'PENDING', 'PROCESSING')"
        in statements[0]
    )
    # PostgreSQL-only cast syntax breaks SQLite databases.
    assert "::" not in statements[0]


@pytest.mark.parametrize("migration_method", ["upgrade", "downgrade"])
def test_enum_migration_is_noop_outside_postgresql(monkeypatch, migration_method):
    migration = run_path(str(MIGRATION_PATH))
    statements = []
    monkeypatch.setattr(migration["op"], "execute", statements.append)
    monkeypatch.setattr(
        migration["op"],
        "get_bind",
        lambda: SimpleNamespace(dialect=SimpleNamespace(name="sqlite")),
    )

    migration[migration_method]()

    assert statements == []


def test_alembic_upgrade_head_runs_on_sqlite(tmp_path):
    db_path = tmp_path / "migrated.db"
    env = {
        **os.environ,
        "BOT_TOKEN": os.environ.get("BOT_TOKEN", "test-token"),
        "DATABASE_URL": f"sqlite+aiosqlite:///{db_path}",
    }
    # A separate process keeps alembic's logging setup away from other tests.
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from alembic.config import main; main(argv=['upgrade', 'head'])",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-2000:]

    with sqlite3.connect(db_path) as conn:
        version = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        columns = {row[1] for row in conn.execute("PRAGMA table_info(tracks)")}
    assert version == ("006",)
    assert {"delivery_status", "delivery_error_message"} <= columns
