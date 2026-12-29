"""m0397: Add change order and timeline query performance indexes."""
from __future__ import annotations

VERSION = 397
NAME = "change_order_perf_indexes"

# (table_name, required_columns, index_name, ddl)
_INDEX_SPECS: tuple[tuple[str, tuple[str, ...], str, str], ...] = (
    (
        "change_orders",
        ("tenant_id", "created_at", "id"),
        "ix_change_orders_tenant_created_id",
        "CREATE INDEX IF NOT EXISTS ix_change_orders_tenant_created_id "
        "ON change_orders (tenant_id, created_at DESC, id DESC)",
    ),
    (
        "change_orders",
        ("requester_id",),
        "ix_change_orders_requester_id",
        "CREATE INDEX IF NOT EXISTS ix_change_orders_requester_id "
        "ON change_orders (requester_id)",
    ),
    (
        "change_orders",
        ("status", "assigned_initial_reviewer_username", "assigned_final_approver_username"),
        "ix_change_orders_assigned_reviewers",
        "CREATE INDEX IF NOT EXISTS ix_change_orders_assigned_reviewers "
        "ON change_orders (status, assigned_initial_reviewer_username, assigned_final_approver_username)",
    ),
    (
        "audit_events",
        ("category", "target_id", "created_at", "id"),
        "ix_audit_events_category_target_time",
        "CREATE INDEX IF NOT EXISTS ix_audit_events_category_target_time "
        "ON audit_events (category, target_id, created_at ASC, id ASC)",
    ),
)


def _table_exists(cursor, table_name: str) -> bool:
    row = cursor.execute(
        "SELECT to_regclass(format('%I.%I', current_schema(), %s))",
        (table_name,),
    ).fetchone()
    return bool(row and row[0])


def _columns_exist(cursor, table_name: str, columns: tuple[str, ...]) -> bool:
    rows = cursor.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = %s",
        (table_name,),
    ).fetchall()
    existing = {str(row[0]) for row in rows}
    return all(col in existing for col in columns)


def upgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        return
    for table_name, required_columns, _index_name, ddl in _INDEX_SPECS:
        if _table_exists(cursor, table_name) and _columns_exist(cursor, table_name, required_columns):
            cursor.execute(ddl)


def downgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        return
    for _table_name, _required_columns, index_name, _ddl in reversed(_INDEX_SPECS):
        cursor.execute(f"DROP INDEX IF EXISTS {index_name}")
