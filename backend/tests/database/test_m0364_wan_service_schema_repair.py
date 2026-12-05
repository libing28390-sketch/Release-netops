from __future__ import annotations

from datetime import datetime, timezone

import database
from backend.tests import pg_catalog_assertions as pg_catalog
from database.migrations import discover_migrations
from database.migrations.m0364_wan_service_schema_repair import NAME, VERSION, upgrade


def test_m0364_repairs_previous_logical_service_schema(isolated_db):
    conn = database.get_db_connection()
    try:
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO sites (id, site_code, site_name, tenant_id) VALUES (?, ?, ?, ?)",
            ("m0364-site", "M0364", "M0364 Site", "tenant-default"),
        )
        conn.execute(
            """INSERT INTO wan_services (id, tenant_id, service_code, name, status)
               VALUES ('m0364-service', 'tenant-default', 'M0364-SVC', 'M0364 Service', 'inactive')"""
        )
        conn.execute(
            """INSERT INTO wan_service_endpoints (
                   id, tenant_id, service_id, endpoint_key, site_id, endpoint_name
               ) VALUES ('m0364-endpoint', 'tenant-default', 'm0364-service', 'A', 'm0364-site', 'Endpoint A')"""
        )
        conn.execute(
            """INSERT INTO wan_service_path_evidence (
                   id, tenant_id, service_id, configuration_version, path_scope,
                   status, sample_quality, source, observed_at, freshness_window_sec
               ) VALUES ('m0364-evidence', 'tenant-default', 'm0364-service', 1, 'ce_pe',
                        'unknown', 'unknown', 'migration-test', ?, 900)""",
            (now,),
        )
        conn.commit()

        conn.execute(
            "ALTER TABLE wan_service_endpoints DROP CONSTRAINT ck_wan_service_endpoint_key_m0363"
        )
        conn.execute(
            "ALTER TABLE wan_service_endpoints DROP CONSTRAINT uq_wan_service_endpoint_key_m0363"
        )
        conn.execute("ALTER TABLE wan_service_endpoints DROP COLUMN endpoint_key")
        conn.execute("ALTER TABLE wan_service_endpoints ADD COLUMN side TEXT")
        conn.execute("UPDATE wan_service_endpoints SET side = 'A' WHERE id = 'm0364-endpoint'")
        conn.execute(
            "ALTER TABLE wan_service_path_evidence DROP CONSTRAINT ck_wan_service_evidence_freshness_m0363"
        )
        conn.execute("ALTER TABLE wan_service_path_evidence DROP COLUMN freshness_window_sec")
        conn.commit()

        cursor = conn.cursor()
        upgrade(cursor, use_pg=True)
        upgrade(cursor, use_pg=True)
        conn.commit()

        endpoint_columns = pg_catalog.table_columns(conn, "wan_service_endpoints")
        evidence_columns = pg_catalog.table_columns(conn, "wan_service_path_evidence")
        assert "endpoint_key" in endpoint_columns
        assert "side" not in endpoint_columns
        assert "freshness_window_sec" in evidence_columns
        assert conn.execute(
            "SELECT endpoint_key FROM wan_service_endpoints WHERE id = ?", ("m0364-endpoint",)
        ).fetchone()[0] == "A"
        assert conn.execute(
            "SELECT freshness_window_sec FROM wan_service_path_evidence WHERE id = ?",
            ("m0364-evidence",),
        ).fetchone()[0] == 300

        migration = next(item for item in discover_migrations() if int(item.VERSION) == VERSION)
        assert migration.NAME == NAME
        assert NAME == "wan_service_schema_repair"
    finally:
        conn.close()
