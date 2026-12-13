"""Normalize legacy enum labels to lowercase.

Revision ID: 006
Revises: 005
Create Date: 2026-09-27
"""

from collections.abc import Sequence

from alembic import op

revision: str = "006"
down_revision: str | None = "005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


ENUM_LABELS = (
    (
        "playliststatus",
        ("PENDING", "PROCESSING", "COMPLETED", "FAILED", "CANCELLED"),
        ("pending", "processing", "completed", "failed", "cancelled"),
    ),
    (
        "trackmatchstatus",
        ("PENDING", "FOUND", "NOT_FOUND", "ERROR"),
        ("pending", "found", "not_found", "error"),
    ),
    (
        "subscriptioneventtype",
        ("CHECKED", "SUBSCRIBED", "UNSUBSCRIBED"),
        ("checked", "subscribed", "unsubscribed"),
    ),
)


def _enum_label_migration(
    enum_name: str,
    source_labels: tuple[str, ...],
    target_labels: tuple[str, ...],
) -> str:
    source_array = ", ".join(f"'{label}'" for label in source_labels)
    target_array = ", ".join(f"'{label}'" for label in target_labels)
    renames = "\n".join(
        f"        ALTER TYPE {enum_name} RENAME VALUE '{source}' TO '{target}';"
        for source, target in zip(source_labels, target_labels, strict=True)
    )
    return f"""DO $$
DECLARE
    current_labels text[];
BEGIN
    SELECT array_agg(enumlabel::text ORDER BY enumsortorder)
    INTO current_labels
    FROM pg_enum
    JOIN pg_type ON pg_type.oid = pg_enum.enumtypid
    JOIN pg_namespace ON pg_namespace.oid = pg_type.typnamespace
    WHERE pg_namespace.nspname = current_schema()
      AND pg_type.typname = '{enum_name}';

    IF current_labels = ARRAY[{source_array}]::text[] THEN
{renames}
    ELSIF current_labels IS DISTINCT FROM ARRAY[{target_array}]::text[] THEN
        RAISE EXCEPTION 'Unexpected labels for enum {enum_name}: %', current_labels;
    END IF;
END
$$"""


def _is_postgresql() -> bool:
    # Enum types only exist in PostgreSQL; SQLite stores the labels as text.
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgresql():
        return
    for enum_name, legacy_labels, normalized_labels in ENUM_LABELS:
        op.execute(_enum_label_migration(enum_name, legacy_labels, normalized_labels))


def downgrade() -> None:
    if not _is_postgresql():
        return
    for enum_name, legacy_labels, normalized_labels in ENUM_LABELS:
        op.execute(_enum_label_migration(enum_name, normalized_labels, legacy_labels))
