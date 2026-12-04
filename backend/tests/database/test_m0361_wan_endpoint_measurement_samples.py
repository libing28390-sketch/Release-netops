from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

import database
from database.migrations import discover_migrations
from database.migrations.m0361_wan_endpoint_measurement_samples import NAME, VERSION, upgrade


def test_m0361_adds_endpoint_samples_and_backfills_measurement_versions(isolated_db):
    conn = database.get_db_connection()
    try:
        cursor = conn.cursor()
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        times = [now - timedelta(hours=4 - index) for index in range(4)]
        endpoint_id = "endpoint-m0361-a"
        link_id = "wan-link-m0361"

        cursor.execute(
            """INSERT INTO wan_link_endpoint_history (
                   id, link_id, tenant_id, side, endpoint_version, endpoint_type,
                   site_id, device_id, interface_id, if_index, site_name,
                   endpoint_name, counter_orientation, measurement_scope,
                   endpoint_role, valid_from, valid_to, changed_by, snapshot
               ) VALUES (?, ?, 'tenant-default', 'A', 1, 'managed', 'site-a',
                         'device-a', 'interface-a', 17, 'Site A', 'Ethernet0/0',
                         'normal', 'dedicated', 'unknown', ?, ?, 'test', ?::jsonb),
                        (?, ?, 'tenant-default', 'A', 2, 'managed', 'site-a',
                         'device-a', 'interface-a', 17, 'Site A', 'Ethernet0/0',
                         'normal', 'dedicated', 'ce', ?, ?, 'test', ?::jsonb),
                        (?, ?, 'tenant-default', 'A', 3, 'managed', 'site-a',
                         'device-a', 'interface-b', 18, 'Site A', 'Ethernet0/1',
                         'normal', 'dedicated', 'ce', ?, ?, 'test', ?::jsonb),
                        (?, ?, 'tenant-default', 'A', 4, 'managed', 'site-a',
                         'device-a', 'interface-b', 18, 'Site A', 'Ethernet0/1',
                         'reversed', 'dedicated', 'ce', ?, NULL, 'test', ?::jsonb)""",
            (
                "history-m0361-a-v1", link_id, times[0], times[1], json.dumps({}),
                "history-m0361-a-v2", link_id, times[1], times[2], json.dumps({}),
                "history-m0361-a-v3", link_id, times[2], times[3], json.dumps({}),
                "history-m0361-a-v4", link_id, times[3], json.dumps({}),
            ),
        )
        cursor.execute(
            """INSERT INTO wan_link_endpoints (
                   id, link_id, side, endpoint_type, tenant_id, site_id, device_id,
                   interface_id, if_index, site_name, endpoint_name,
                   counter_orientation, measurement_scope, endpoint_role,
                   management_domain, created_at, updated_at, binding_version
               ) VALUES (?, ?, 'A', 'managed', 'tenant-default', 'site-a',
                         'device-a', 'interface-b', 18, 'Site A', 'Ethernet0/1',
                         'reversed', 'dedicated', 'ce', 'unknown', ?, ?, 4)""",
            (endpoint_id, link_id, times[0], times[0]),
        )
        cursor.execute(
            """INSERT INTO wan_link_current_status (
                   link_id, admin_status, oper_status, health_status, updated_at
               ) VALUES (?, 'up', 'up', 'healthy', ?)""",
            (link_id, now),
        )

        legacy_samples = (
            ("sample-m0361-v2", times[1] + timedelta(minutes=30), 2),
            ("sample-m0361-v3", times[2] + timedelta(minutes=30), 3),
            ("sample-m0361-no-history", now, 1),
        )
        for sample_id, sampled_at, old_binding_version in legacy_samples:
            sample_link_id = "wan-link-m0361-no-history" if "no-history" in sample_id else link_id
            flags = json.dumps({"measurement_scope_version": old_binding_version})
            cursor.execute(
                """INSERT INTO wan_link_samples_1m (
                       id, link_id, sampled_at, in_octets, out_octets,
                       quality_flags, created_at
                   ) VALUES (?, ?, ?, 12345, 67890, ?::jsonb, ?)""",
                (sample_id, sample_link_id, sampled_at, flags, sampled_at),
            )
            cursor.execute(
                """INSERT INTO wan_link_samples_1m_partitioned (
                       id, link_id, sampled_at, in_octets, out_octets,
                       collection_status, quality_flags, created_at
                   ) VALUES (?, ?, ?, 12345, 67890, 'success', ?::jsonb, ?)""",
                (f"partitioned-{sample_id}", sample_link_id, sampled_at, flags, sampled_at),
            )

        upgrade(cursor, use_pg=True)
        upgrade(cursor, use_pg=True)
        conn.commit()

        versions = {
            int(row[0]): int(row[1])
            for row in cursor.execute(
                """SELECT endpoint_version, measurement_binding_version
                     FROM wan_link_endpoint_history
                    WHERE link_id = ? AND side = 'A'
                    ORDER BY endpoint_version""",
                (link_id,),
            ).fetchall()
        }
        assert versions == {1: 1, 2: 1, 3: 3, 4: 4}
        assert conn.execute(
            "SELECT measurement_binding_version FROM wan_link_endpoints WHERE id = ?",
            (endpoint_id,),
        ).fetchone()[0] == 4

        for table, id_prefix in (
            ("wan_link_samples_1m", ""),
            ("wan_link_samples_1m_partitioned", "partitioned-"),
        ):
            mapped = {
                str(row[0]): (int(row[1]), int(row[2]), int(row[3]))
                for row in cursor.execute(
                    f"""SELECT id, quality_flags->>'measurement_scope_version', in_octets, out_octets
                           FROM {table}
                          WHERE id IN (?, ?, ?)""",
                    tuple(f"{id_prefix}{sample_id}" for sample_id, _sampled_at, _version in legacy_samples),
                ).fetchall()
            }
            assert mapped["sample-m0361-v2" if not id_prefix else "partitioned-sample-m0361-v2"] == (1, 12345, 67890)
            assert mapped["sample-m0361-v3" if not id_prefix else "partitioned-sample-m0361-v3"] == (3, 12345, 67890)
            assert mapped["sample-m0361-no-history" if not id_prefix else "partitioned-sample-m0361-no-history"] == (0, 12345, 67890)

        current_status = dict(conn.execute(
            """SELECT admin_status, oper_status, health_status, z_admin_status,
                      z_oper_status, transport_status, application_status
                 FROM wan_link_current_status WHERE link_id = ?""",
            (link_id,),
        ).fetchone())
        assert tuple(current_status[field] for field in (
            "admin_status", "oper_status", "health_status", "z_admin_status",
            "z_oper_status", "transport_status", "application_status",
        )) == ("up", "up", "healthy", "unknown", "unknown", "unknown", "unknown")

        migration = next(item for item in discover_migrations() if int(item.VERSION) == VERSION)
        assert migration.NAME == NAME
        applied = conn.execute(
            "SELECT name FROM schema_migrations WHERE version = ?",
            (VERSION,),
        ).fetchone()
        assert applied and str(applied[0]) == NAME

        columns_by_table = {}
        for table in (
            "wan_endpoint_samples",
            "wan_link_endpoints",
            "wan_link_endpoint_history",
            "wan_link_current_status",
            "wan_link_samples_1m",
            "wan_link_samples_1m_partitioned",
        ):
            columns_by_table[table] = {
                str(row[0])
                for row in cursor.execute(
                    """SELECT column_name FROM information_schema.columns
                        WHERE table_schema = current_schema() AND table_name = ?""",
                    (table,),
                ).fetchall()
            }
        assert {"side", "endpoint_id", "measurement_binding_version", "sampled_at", "quality_flags"} <= columns_by_table["wan_endpoint_samples"]
        assert "measurement_binding_version" in columns_by_table["wan_link_endpoints"]
        assert "measurement_binding_version" in columns_by_table["wan_link_endpoint_history"]
        assert {"z_admin_status", "z_oper_status", "transport_status", "application_status"} <= columns_by_table["wan_link_current_status"]
        for compatibility_table in ("wan_link_samples_1m", "wan_link_samples_1m_partitioned"):
            assert not {"side", "endpoint_id", "measurement_binding_version"} & columns_by_table[compatibility_table]

        constraints = {
            str(row[0])
            for row in cursor.execute(
                """SELECT constraint_name FROM information_schema.table_constraints
                    WHERE table_schema = current_schema()
                      AND table_name = 'wan_endpoint_samples'"""
            ).fetchall()
        }
        assert "ck_wan_endpoint_samples_side_m0361" in constraints
        assert "uq_wan_endpoint_samples_measurement_time_m0361" in constraints
        legacy_sample_constraints = {
            str(row[0])
            for row in cursor.execute(
                """SELECT constraint_name FROM information_schema.table_constraints
                    WHERE table_schema = current_schema()
                      AND table_name = 'wan_link_samples_1m'"""
            ).fetchall()
        }
        assert "uq_wan_sample_link_time" in legacy_sample_constraints
        indexes = {
            str(row[0])
            for row in cursor.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()"
            ).fetchall()
        }
        assert "idx_wan_endpoint_samples_binding_time_m0361" in indexes
    finally:
        conn.close()


def test_m0361_rejects_non_postgres_migration_mode(isolated_db):
    conn = database.get_db_connection()
    try:
        with pytest.raises(RuntimeError, match="require PostgreSQL"):
            upgrade(conn.cursor(), use_pg=False)
    finally:
        conn.close()
