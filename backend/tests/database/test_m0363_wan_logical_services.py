from __future__ import annotations

import pytest

import database
from backend.tests import pg_catalog_assertions as pg_catalog
from database.migrations import discover_migrations
from database.migrations.m0363_wan_logical_services import NAME, VERSION, upgrade


def _sqlstate(exc: Exception) -> str:
    return str(getattr(exc, "sqlstate", "") or getattr(exc, "pgcode", ""))


def test_m0363_adds_tenant_scoped_service_model_and_is_idempotent(isolated_db):
    conn = database.get_db_connection()
    try:
        cursor = conn.cursor()
        upgrade(cursor, use_pg=True)
        upgrade(cursor, use_pg=True)
        conn.commit()

        expected_columns = {
            "wan_services": {
                "tenant_id", "service_code", "name", "service_type", "status",
                "configuration_version", "created_at", "updated_at", "created_by", "updated_by",
            },
            "wan_service_endpoints": {
                "tenant_id", "service_id", "endpoint_key", "site_id", "device_id", "interface_id", "if_index",
            },
            "wan_service_circuit_members": {
                "tenant_id", "service_id", "circuit_id", "membership_role", "added_at", "added_by",
            },
            "wan_service_configuration_history": {
                "tenant_id", "service_id", "configuration_version", "changed_by", "snapshot",
            },
            "wan_service_path_evidence": {
                "tenant_id", "service_id", "configuration_version", "path_scope", "status",
                "sample_quality", "freshness_window_sec", "observed_at",
            },
        }
        for table, required in expected_columns.items():
            assert required <= pg_catalog.table_columns(conn, table)

        constraints = {
            str(row[0])
            for row in conn.execute(
                """SELECT constraint_name FROM information_schema.table_constraints
                    WHERE table_schema = current_schema()
                      AND table_name IN (
                        'wan_services', 'wan_service_endpoints', 'wan_service_circuit_members',
                        'wan_service_configuration_history', 'wan_service_path_evidence'
                      )"""
            ).fetchall()
        }
        assert {
            "uq_wan_services_tenant_id_m0363",
            "fk_wan_service_endpoint_service_m0363",
            "fk_wan_service_endpoint_site_m0363",
            "fk_wan_service_endpoint_device_m0363",
            "fk_wan_service_endpoint_interface_m0363",
            "uq_wan_service_endpoint_key_m0363",
            "fk_wan_service_member_circuit_m0363",
            "fk_wan_service_evidence_service_m0363",
        } <= constraints

        migration = next(item for item in discover_migrations() if int(item.VERSION) == VERSION)
        assert migration.NAME == NAME
        applied = conn.execute(
            "SELECT name FROM schema_migrations WHERE version = ?", (VERSION,)
        ).fetchone()
        assert applied and str(applied[0]) == NAME
    finally:
        conn.close()


def test_m0363_composite_foreign_keys_reject_cross_tenant_site_and_circuit(isolated_db):
    conn = database.get_db_connection()
    try:
        now = "2026-12-04T00:00:00Z"
        conn.execute(
            "INSERT INTO sites (id, site_code, site_name, tenant_id) VALUES (?, ?, ?, ?)",
            ("m0363-site", "m0363-site-code", "M0363 Site", "tenant-default"),
        )
        conn.execute(
            """INSERT INTO wan_links (
                   id, link_name, site_id, site_name, device_id, interface_id, interface_name,
                   if_index, contracted_download_bps, contracted_upload_bps, created_at, updated_at,
                   tenant_id
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "m0363-circuit", "M0363 Circuit", "m0363-site", "M0363 Site", "unused-device",
                "unused-interface", "Gi0/63", 63, 1000000, 1000000, now, now, "tenant-default",
            ),
        )
        for service_id, tenant in (("m0363-service", "tenant-default"), ("m0363-other-service", "tenant-other")):
            conn.execute(
                """INSERT INTO wan_services (id, tenant_id, service_code, name)
                   VALUES (?, ?, ?, ?)""",
                (service_id, tenant, service_id, service_id),
            )
        conn.execute(
            """INSERT INTO wan_service_endpoints (
                   id, tenant_id, service_id, endpoint_key, site_id
               ) VALUES ('m0363-endpoint-1', 'tenant-default', 'm0363-service', 'branch-ce', 'm0363-site')"""
        )
        conn.execute(
            """INSERT INTO wan_service_circuit_members (tenant_id, service_id, circuit_id)
               VALUES ('tenant-default', 'm0363-service', 'm0363-circuit')"""
        )
        conn.commit()

        with pytest.raises(Exception) as duplicate_endpoint_key:
            conn.execute(
                """INSERT INTO wan_service_endpoints (
                       id, tenant_id, service_id, endpoint_key, site_id
                   ) VALUES ('m0363-endpoint-duplicate', 'tenant-default', 'm0363-service', 'branch-ce', 'm0363-site')"""
            )
        assert _sqlstate(duplicate_endpoint_key.value) == "23505"
        conn.rollback()

        with pytest.raises(Exception) as cross_tenant_member:
            conn.execute(
                """INSERT INTO wan_service_circuit_members (tenant_id, service_id, circuit_id)
                   VALUES ('tenant-other', 'm0363-other-service', 'm0363-circuit')"""
            )
        assert _sqlstate(cross_tenant_member.value) == "23503"
        conn.rollback()

        with pytest.raises(Exception) as cross_tenant_site:
            conn.execute(
                """INSERT INTO wan_service_endpoints (
                       id, tenant_id, service_id, endpoint_key, site_id
                   ) VALUES ('m0363-other-endpoint', 'tenant-other', 'm0363-other-service', 'remote', 'm0363-site')"""
            )
        assert _sqlstate(cross_tenant_site.value) == "23503"
        conn.rollback()
    finally:
        conn.close()


def test_m0363_rejects_non_postgres_migration_mode(isolated_db):
    conn = database.get_db_connection()
    try:
        with pytest.raises(RuntimeError, match="requires PostgreSQL"):
            upgrade(conn.cursor(), use_pg=False)
    finally:
        conn.close()
