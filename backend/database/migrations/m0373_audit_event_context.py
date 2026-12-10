"""Audit events: tenant scope, client address provenance and a timezone-aware time.

Expand-only.  ``created_at`` (TEXT, UTC ISO) stays the compatibility column;
new rows also write ``occurred_at``.  Historical rows are not back-filled with
a guessed tenant: they keep ``tenant_id`` NULL, which the audit API treats as
system/unknown scope visible only to global administrators.  ``source_ip`` is
left untouched.
"""
from __future__ import annotations

VERSION = 373
NAME = "audit_event_context"

_COLUMNS = (
    ("tenant_id", "TEXT"),
    ("ip_source", "TEXT"),
    ("user_agent", "TEXT"),
    ("actor_original_id", "TEXT"),
    ("occurred_at", "TIMESTAMPTZ"),
)


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("audit_event_context requires PostgreSQL")
    for name, kind in _COLUMNS:
        cursor.execute(f"ALTER TABLE audit_events ADD COLUMN IF NOT EXISTS {name} {kind}")
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS ix_audit_events_tenant_time "
        "ON audit_events (tenant_id, created_at DESC, id DESC)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS ix_audit_events_source_ip "
        "ON audit_events (source_ip, created_at DESC)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS ix_audit_events_time_id "
        "ON audit_events (created_at DESC, id DESC)"
    )
