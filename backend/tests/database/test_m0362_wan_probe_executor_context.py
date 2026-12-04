from __future__ import annotations

from datetime import datetime, timezone

from backend.tests import pg_catalog_assertions as pg_catalog


def test_m0362_probe_context_and_packet_loss_quality_are_idempotent(isolated_db):
    from database import get_db_connection
    from database.migrations.m0362_wan_probe_executor_context import upgrade

    conn = get_db_connection()
    try:
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "ALTER TABLE wan_line_probe_samples DROP CONSTRAINT IF EXISTS ck_wan_line_probe_sample_packet_counts_m0362"
        )
        conn.execute(
            """INSERT INTO devices
                   (id, hostname, ip_address, site, tenant_id, role, device_category)
               VALUES ('m0362-device', 'm0362-edge', '192.0.2.36', '', 'tenant-m0362', 'edge', 'router')"""
        )
        conn.execute(
            """INSERT INTO interfaces (id, device_id, interface_name, if_index, speed, oper_status)
               VALUES ('m0362-interface', 'm0362-device', 'Gi0/36', 36, 1000000000, 'up')"""
        )
        conn.execute(
            """INSERT INTO wan_links (
                   id, link_name, site_id, site_name, device_id, interface_id, interface_name,
                   if_index, contracted_download_bps, contracted_upload_bps, created_at, updated_at,
                   tenant_id, configuration_version, enabled
               ) VALUES ('m0362-link', 'Migration link', '', '', 'm0362-device', 'm0362-interface',
                         'Gi0/36', 36, 100000000, 100000000, ?, ?, 'tenant-m0362', 1, TRUE)""",
            (now, now),
        )
        conn.execute(
            """INSERT INTO wan_link_endpoints (
                   id, link_id, side, endpoint_type, tenant_id, site_id, device_id, interface_id,
                   if_index, endpoint_name, counter_orientation, measurement_scope, created_at, updated_at
               ) VALUES ('m0362-endpoint', 'm0362-link', 'A', 'managed', 'tenant-m0362', '',
                         'm0362-device', 'm0362-interface', 36, 'Gi0/36', 'normal', 'dedicated', ?, ?)""",
            (now, now),
        )
        conn.execute(
            """INSERT INTO outbound_probe_targets
                   (id, target_name, host, port, probe_type, is_active, enabled, group_name,
                    tenant_id, created_at, updated_at)
               VALUES ('m0362-target', 'Migration target', '198.51.100.36', 0, 'ICMP_PING', TRUE, TRUE,
                       'migration', 'tenant-m0362', ?, ?)""",
            (now, now),
        )
        conn.execute(
            """INSERT INTO wan_probe_bindings
                   (id, link_id, target_id, route_mode, source_ip, priority, enabled, created_by,
                    created_at, updated_at, endpoint_id, endpoint_version, measurement_binding_version,
                    executor_id, executor_type, endpoint_side)
               VALUES ('m0362-binding', 'm0362-link', 'm0362-target', 'default', '', 100, TRUE,
                       'test', ?, ?, '', 1, 1, '', 'platform', 'A')""",
            (now, now),
        )
        conn.execute(
            """INSERT INTO outbound_probe_results (
                   id, run_id, target_id, target_name, group_name, probe_type, sampled_at,
                   packet_loss_percent, packets_sent, packets_received,
                   packet_loss_source, packet_loss_quality
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unknown', 'unknown')""",
            ("m0362-counted", "run-1", "target-1", "ICMP", "business", "ICMP_PING", now, 99, 8, 6),
        )
        conn.execute(
            """INSERT INTO wan_line_probe_samples (
                   id, tenant_id, link_id, target_id, context_id, context_version,
                   protocol, scheduled_at, sent_count, received_count, packet_loss_percent
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("m0362-invalid-counts", "tenant-m0362", "link-m0362", "target-m0362", "ctx-invalid", "ctxv-1", "ICMP_PING", now, 0, 0, 55),
        )
        conn.execute(
            """INSERT INTO wan_line_probe_samples (
                   id, tenant_id, link_id, target_id, context_id, context_version,
                   protocol, scheduled_at, packet_loss_percent
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("m0362-non-icmp", "tenant-m0362", "link-m0362", "target-m0362", "ctx-http", "ctxv-1", "HTTP_GET", now, 30),
        )
        upgrade(conn.cursor(), use_pg=True)
        conn.commit()

        binding_columns = pg_catalog.table_columns(conn, "wan_probe_bindings")
        sample_columns = pg_catalog.table_columns(conn, "wan_line_probe_samples")
        outbound_columns = pg_catalog.table_columns(conn, "outbound_probe_results")
        row = dict(conn.execute(
            "SELECT packet_loss_percent, packet_loss_source, packet_loss_quality FROM outbound_probe_results WHERE id = ?",
            ("m0362-counted",),
        ).fetchone())
        line_rows = {
            str(item["id"]): dict(item)
            for item in conn.execute(
                "SELECT id, sent_count, received_count, packet_loss_percent, packet_loss_source, packet_loss_quality FROM wan_line_probe_samples WHERE id IN (?, ?) ORDER BY id",
                ("m0362-invalid-counts", "m0362-non-icmp"),
            ).fetchall()
        }
        executor = dict(conn.execute(
            "SELECT id, capabilities_json, registry_version FROM outbound_probe_nodes WHERE node_name = 'platform-server'"
        ).fetchone())
        binding = dict(conn.execute(
            "SELECT endpoint_id, endpoint_version, measurement_binding_version, executor_id FROM wan_probe_bindings WHERE id = 'm0362-binding'"
        ).fetchone())
        conn.execute("UPDATE wan_link_endpoints SET binding_version = 2 WHERE id = 'm0362-endpoint'")
        upgrade(conn.cursor(), use_pg=True)
        binding_after_rerun = dict(conn.execute(
            "SELECT endpoint_id, endpoint_version, measurement_binding_version, executor_id FROM wan_probe_bindings WHERE id = 'm0362-binding'"
        ).fetchone())
    finally:
        conn.close()

    assert {
        "probe_scope", "endpoint_side", "executor_type", "executor_id",
        "source_interface_id", "vrf_name", "binding_configuration_version", "evidence_updated_at",
    }.issubset(binding_columns)
    assert {
        "endpoint_id", "endpoint_version", "measurement_binding_version", "probe_scope",
        "endpoint_side", "executor_type", "executor_registry_version", "target_address_family",
        "packet_loss_source", "packet_loss_quality",
    }.issubset(sample_columns)
    assert {"packet_loss_source", "packet_loss_quality"}.issubset(outbound_columns)
    assert row == {"packet_loss_percent": 25, "packet_loss_source": "packet_counts", "packet_loss_quality": "measured"}
    assert line_rows["m0362-invalid-counts"] == {
        "id": "m0362-invalid-counts",
        "sent_count": None,
        "received_count": None,
        "packet_loss_percent": None,
        "packet_loss_source": "invalid_counts",
        "packet_loss_quality": "invalid",
    }
    assert line_rows["m0362-non-icmp"]["packet_loss_percent"] is None
    assert line_rows["m0362-non-icmp"]["packet_loss_quality"] == "unknown"
    assert executor["registry_version"] == "1"
    assert executor["capabilities_json"]["path_verification"] is False
    assert binding == {
        "endpoint_id": "m0362-endpoint",
        "endpoint_version": 1,
        "measurement_binding_version": 1,
        "executor_id": executor["id"],
    }
    assert binding_after_rerun == binding
