from __future__ import annotations

import pytest

import database
from database.migrations import discover_migrations
from database.migrations.m0360_wan_endpoint_role_context import NAME, VERSION, upgrade


def test_m0360_adds_service_and_endpoint_context_idempotently(isolated_db):
    conn = database.get_db_connection()
    try:
        cursor = conn.cursor()
        for link_id, link_type in (
            ("m0360-internet", "Internet"),
            ("m0360-mpls", "MPLS"),
            ("m0360-sdwan", "SD-WAN"),
        ):
            cursor.execute(
                """INSERT INTO wan_links (
                       id, link_name, site_id, site_name, device_id, interface_id,
                       interface_name, if_index, link_type, contracted_download_bps,
                       contracted_upload_bps, created_at, updated_at
                   ) VALUES (?, ?, '', '', ?, ?, ?, 1, ?, 1000000, 1000000,
                             '2026-12-04T00:00:00Z', '2026-12-04T00:00:00Z')""",
                (link_id, link_id, f"device-{link_id}", f"interface-{link_id}", "test0", link_type),
            )
        upgrade(cursor, use_pg=True)
        upgrade(cursor, use_pg=True)
        conn.commit()

        migrated = {
            str(row[0]): dict(row)
            for row in cursor.execute(
                "SELECT id, link_type, service_type, business_purpose, overlay_type FROM wan_links WHERE id LIKE 'm0360-%'"
            ).fetchall()
        }
        assert migrated["m0360-internet"]["link_type"] == "Internet"
        assert migrated["m0360-internet"]["service_type"] == "unknown"
        assert migrated["m0360-internet"]["business_purpose"] == "internet_access"
        assert migrated["m0360-mpls"]["service_type"] == "unknown"
        assert migrated["m0360-mpls"]["business_purpose"] == "unknown"
        assert migrated["m0360-sdwan"]["link_type"] == "SD-WAN"
        assert migrated["m0360-sdwan"]["overlay_type"] == "sdwan"

        expected = {
            "wan_links": {"service_type", "business_purpose", "overlay_type", "access_medium"},
            "wan_link_endpoints": {"endpoint_role", "management_domain", "vrf_name", "peer_ip", "vlan_id"},
            "wan_link_endpoint_history": {"endpoint_role", "management_domain", "vrf_name", "peer_ip", "vlan_id"},
        }
        for table, expected_columns in expected.items():
            columns = {
                str(row[0]): {"nullable": str(row[1]), "default": row[2]}
                for row in cursor.execute(
                    """SELECT column_name, is_nullable, column_default
                         FROM information_schema.columns
                        WHERE table_schema = current_schema() AND table_name = ?""",
                    (table,),
                ).fetchall()
            }
            assert expected_columns <= set(columns)
            for field in expected_columns & {"service_type", "business_purpose", "overlay_type", "access_medium", "endpoint_role", "management_domain"}:
                assert columns[field]["nullable"] == "NO"
                assert "unknown" in str(columns[field]["default"])

        migration = next(item for item in discover_migrations() if int(item.VERSION) == VERSION)
        assert migration.NAME == NAME
        applied = conn.execute(
            "SELECT name FROM schema_migrations WHERE version = ?",
            (VERSION,),
        ).fetchone()
        assert applied and str(applied[0]) == NAME

        constraints = {
            str(row[0])
            for row in cursor.execute(
                """SELECT constraint_name
                     FROM information_schema.table_constraints
                    WHERE table_schema = current_schema()
                      AND table_name IN ('wan_links', 'wan_link_endpoints', 'wan_link_endpoint_history')"""
            ).fetchall()
        }
        assert "ck_wan_links_service_type_m0360" in constraints
        assert "ck_wan_link_endpoints_vlan_id_m0360" in constraints
        assert "ck_wan_link_endpoint_history_endpoint_role_m0360" in constraints
        assert cursor.execute(
            "SELECT 1 FROM pg_indexes WHERE schemaname = current_schema() AND indexname = ?",
            ("idx_wan_links_tenant_service_type_m0360",),
        ).fetchone()
    finally:
        conn.close()


def test_m0360_rejects_non_postgres_migration_mode(isolated_db):
    conn = database.get_db_connection()
    try:
        with pytest.raises(RuntimeError, match="requires PostgreSQL"):
            upgrade(conn.cursor(), use_pg=False)
    finally:
        conn.close()
