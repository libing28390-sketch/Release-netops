"""Forward-repair logical WAN columns after earlier m0363 drafts."""

from __future__ import annotations


VERSION = 364
NAME = "wan_service_schema_repair"


def _columns(cursor, table_name: str) -> set[str]:
    cursor.execute(
        """SELECT column_name FROM information_schema.columns
             WHERE table_schema = current_schema() AND table_name = ?""",
        (table_name,),
    )
    return {str(row[0]) for row in cursor.fetchall()}


def _constraint_exists(cursor, table_name: str, constraint_name: str) -> bool:
    cursor.execute(
        """SELECT 1 FROM information_schema.table_constraints
             WHERE table_schema = current_schema() AND table_name = ? AND constraint_name = ?""",
        (table_name, constraint_name),
    )
    return cursor.fetchone() is not None


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("WAN logical service schema repair requires PostgreSQL")

    endpoint_columns = _columns(cursor, "wan_service_endpoints")
    if not endpoint_columns:
        raise RuntimeError("wan_service_endpoints is missing; apply m0363 before m0364")
    if "endpoint_key" not in endpoint_columns:
        cursor.execute("ALTER TABLE wan_service_endpoints ADD COLUMN endpoint_key TEXT")
        endpoint_columns.add("endpoint_key")

    if "side" in endpoint_columns:
        cursor.execute(
            """UPDATE wan_service_endpoints
                  SET endpoint_key = COALESCE(NULLIF(BTRIM(endpoint_key), ''),
                                              NULLIF(BTRIM(side), ''),
                                              'legacy-' || md5(id))
                WHERE endpoint_key IS NULL OR BTRIM(endpoint_key) = ''"""
        )
        cursor.execute(
            "ALTER TABLE wan_service_endpoints DROP CONSTRAINT IF EXISTS uq_wan_service_endpoint_side_m0363"
        )
        cursor.execute(
            "ALTER TABLE wan_service_endpoints DROP CONSTRAINT IF EXISTS ck_wan_service_endpoint_side_m0363"
        )
        cursor.execute("ALTER TABLE wan_service_endpoints DROP COLUMN side")
    else:
        cursor.execute(
            """UPDATE wan_service_endpoints
                  SET endpoint_key = 'legacy-' || md5(id)
                WHERE endpoint_key IS NULL OR BTRIM(endpoint_key) = ''"""
        )

    cursor.execute("ALTER TABLE wan_service_endpoints ALTER COLUMN endpoint_key SET NOT NULL")
    if not _constraint_exists(cursor, "wan_service_endpoints", "uq_wan_service_endpoint_key_m0363"):
        cursor.execute(
            "ALTER TABLE wan_service_endpoints ADD CONSTRAINT uq_wan_service_endpoint_key_m0363 "
            "UNIQUE (tenant_id, service_id, endpoint_key)"
        )
    if not _constraint_exists(cursor, "wan_service_endpoints", "ck_wan_service_endpoint_key_m0363"):
        cursor.execute(
            "ALTER TABLE wan_service_endpoints ADD CONSTRAINT ck_wan_service_endpoint_key_m0363 "
            "CHECK (char_length(BTRIM(endpoint_key)) BETWEEN 1 AND 128) NOT VALID"
        )
        cursor.execute(
            "ALTER TABLE wan_service_endpoints VALIDATE CONSTRAINT ck_wan_service_endpoint_key_m0363"
        )

    evidence_columns = _columns(cursor, "wan_service_path_evidence")
    if not evidence_columns:
        raise RuntimeError("wan_service_path_evidence is missing; apply m0363 before m0364")
    if "freshness_window_sec" not in evidence_columns:
        cursor.execute(
            "ALTER TABLE wan_service_path_evidence "
            "ADD COLUMN freshness_window_sec INTEGER NOT NULL DEFAULT 300"
        )
    else:
        cursor.execute(
            "UPDATE wan_service_path_evidence SET freshness_window_sec = 300 "
            "WHERE freshness_window_sec IS NULL"
        )
        cursor.execute(
            "ALTER TABLE wan_service_path_evidence ALTER COLUMN freshness_window_sec SET DEFAULT 300"
        )
        cursor.execute(
            "ALTER TABLE wan_service_path_evidence ALTER COLUMN freshness_window_sec SET NOT NULL"
        )

    if not _constraint_exists(cursor, "wan_service_path_evidence", "ck_wan_service_evidence_freshness_m0363"):
        cursor.execute(
            "ALTER TABLE wan_service_path_evidence ADD CONSTRAINT ck_wan_service_evidence_freshness_m0363 "
            "CHECK (freshness_window_sec BETWEEN 1 AND 86400) NOT VALID"
        )
        cursor.execute(
            "ALTER TABLE wan_service_path_evidence VALIDATE CONSTRAINT ck_wan_service_evidence_freshness_m0363"
        )

    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_wan_service_endpoints_tenant_site_m0363 "
        "ON wan_service_endpoints (tenant_id, site_id, service_id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_wan_service_evidence_latest_m0363 "
        "ON wan_service_path_evidence (tenant_id, service_id, observed_at DESC)"
    )


def downgrade(cursor, use_pg: bool) -> None:  # noqa: ARG001
    # The repair only adds/backfills data needed by the current service model.
    return None


__all__ = ["VERSION", "NAME", "upgrade", "downgrade"]
