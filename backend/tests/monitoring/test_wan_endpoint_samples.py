from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone


def test_compare_endpoint_traffic_uses_physical_directions_and_window_overlap():
    from services.wan_link_service import _compare_endpoint_traffic

    a = {
        "side": "A", "collection_status": "success", "download_bps": 300, "upload_bps": 100,
        "quality_flags": {"measurement_scope": "dedicated", "counter_orientation": "reversed",
                          "rate_window_started_at": "2026-12-08T00:00:00+00:00",
                          "observed_at": "2026-12-08T00:01:00+00:00"},
    }
    z = {
        "side": "Z", "collection_status": "success", "download_bps": 320, "upload_bps": 110,
        "quality_flags": {"measurement_scope": "dedicated",
                          "rate_window_started_at": "2026-12-08T00:00:03+00:00",
                          "observed_at": "2026-12-08T00:01:03+00:00"},
    }
    comparison = _compare_endpoint_traffic([a, z])
    assert comparison["status"] == "comparable"
    assert comparison["directions"]["a_to_z"] == {"egress_bps": 300, "ingress_bps": 320, "difference_bps": 20}
    assert comparison["overlap_ratio"] == 0.95
    z["quality_flags"]["rate_window_started_at"] = "2026-12-08T00:00:15+00:00"
    assert _compare_endpoint_traffic([a, z])["reason"] == "rate_windows_misaligned"


def _seed_endpoint_link(conn, *, link_id: str = "wan-endpoint-test", z_managed: bool = True) -> dict:
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    conn.execute(
        "INSERT INTO devices (id, hostname, ip_address, site, snmp_community, snmp_port) VALUES (?, ?, ?, ?, ?, ?)",
        ("wan-endpoint-device", "edge", "192.0.2.10", "HQ", "public", 161),
    )
    for interface_id, if_index, name in (
        ("wan-endpoint-if-a", 7, "GigabitEthernet0/0"),
        ("wan-endpoint-if-z", 8, "GigabitEthernet0/1"),
    ):
        conn.execute(
            "INSERT INTO interfaces (id, device_id, interface_name, if_index, speed, oper_status) VALUES (?, ?, ?, ?, ?, ?)",
            (interface_id, "wan-endpoint-device", name, if_index, 1_000_000_000, "up"),
        )
    conn.execute(
        """INSERT INTO wan_links (
               id, link_name, site_id, site_name, tenant_id, device_id, interface_id,
               interface_name, if_index, contracted_download_bps, contracted_upload_bps,
               created_at, updated_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            link_id, "Endpoint sample circuit", "site-default", "HQ", "tenant-default",
            "wan-endpoint-device", "wan-endpoint-if-a", "GigabitEthernet0/0", 7,
            100_000_000, 100_000_000, now, now,
        ),
    )
    for side, managed, interface_id, if_index, name, orientation in (
        ("A", True, "wan-endpoint-if-a", 7, "GigabitEthernet0/0", "normal"),
        ("Z", z_managed, "wan-endpoint-if-z", 8, "GigabitEthernet0/1", "reversed"),
    ):
        conn.execute(
            """INSERT INTO wan_link_endpoints (
                   id, link_id, side, endpoint_type, tenant_id, site_id, device_id,
                   interface_id, if_index, endpoint_name, counter_orientation,
                   measurement_scope, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'dedicated', ?, ?)""",
            (
                f"{link_id}-endpoint-{side.lower()}", link_id, side,
                "managed" if managed else "unmanaged", "tenant-default", "site-default",
                "wan-endpoint-device" if managed else None,
                interface_id if managed else None,
                if_index if managed else None,
                name if managed else "Provider handoff", orientation, now, now,
            ),
        )
    conn.commit()
    return {
        "id": link_id,
        "tenant_id": "tenant-default",
        "device_id": "wan-endpoint-device",
        "interface_id": "wan-endpoint-if-a",
        "if_index": 7,
        "interface_name": "GigabitEthernet0/0",
        "contracted_download_bps": 100_000_000,
        "contracted_upload_bps": 100_000_000,
        "collection_interval_sec": 60,
        "direction_mode": "normal",
        "measurement_scope": "dedicated",
    }


def _interface_snapshot(a_in: int, a_out: int, z_in: int, z_out: int) -> dict:
    return {
        "status": "success",
        "items": [
            {
                "if_index": 7, "name": "GigabitEthernet0/0", "status": "up",
                "admin_status": "up", "speed_mbps": 1000,
                "in_octets": a_in, "out_octets": a_out,
                "in_octets_hc": a_in, "out_octets_hc": a_out,
                "in_errors": 0, "out_errors": 0, "in_discards": 0, "out_discards": 0,
                "counter_width": 64, "counter_source": "ifHCInOctets/ifHCOutOctets",
                "counter_quality": "hc64",
            },
            {
                "if_index": 8, "name": "GigabitEthernet0/1", "status": "up",
                "admin_status": "up", "speed_mbps": 1000,
                "in_octets": z_in, "out_octets": z_out,
                "in_octets_hc": z_in, "out_octets_hc": z_out,
                "in_errors": 0, "out_errors": 0, "in_discards": 0, "out_discards": 0,
                "counter_width": 64, "counter_source": "ifHCInOctets/ifHCOutOctets",
                "counter_quality": "hc64",
            },
        ],
    }


def test_endpoint_samples_are_separate_and_keep_a_side_compatibility_projection(isolated_db):
    from database import get_db_connection
    from services import wan_link_service
    from services.wan_circuit_service import get_wan_circuit

    conn = get_db_connection()
    try:
        link = _seed_endpoint_link(conn)
        link["endpoints"] = [
            {
                "id": f"{link['id']}-endpoint-a", "side": "A", "endpoint_type": "managed",
                "tenant_id": "tenant-default", "device_id": "wan-endpoint-device",
                "interface_id": "wan-endpoint-if-a", "if_index": 7,
                "measurement_binding_version": 1, "binding_version": 1,
                "measurement_scope": "dedicated", "counter_orientation": "normal", "binding_valid": True,
            },
            {
                "id": f"{link['id']}-endpoint-z", "side": "Z", "endpoint_type": "managed",
                "tenant_id": "tenant-default", "device_id": "wan-endpoint-device",
                "interface_id": "wan-endpoint-if-z", "if_index": 8,
                "measurement_binding_version": 1, "binding_version": 1,
                "measurement_scope": "dedicated", "counter_orientation": "reversed", "binding_valid": True,
            },
        ]
    finally:
        conn.close()

    first_at = datetime(2026, 12, 4, 1, 0, tzinfo=timezone.utc)
    second_at = first_at + timedelta(minutes=1)
    first_result = asyncio.run(wan_link_service._collect_link(
        link,
        sampled_dt=first_at,
        endpoint_snapshots={"wan-endpoint-device": _interface_snapshot(1_000, 2_000, 1_000, 2_000)},
    ))
    result = asyncio.run(wan_link_service._collect_link(
        link,
        sampled_dt=second_at,
        endpoint_snapshots={"wan-endpoint-device": _interface_snapshot(7_000, 8_000, 4_000, 5_000)},
    ))
    detail = get_wan_circuit(link["id"], tenant_id="tenant-default")

    conn = get_db_connection()
    try:
        rows = [dict(row) for row in conn.execute(
        "SELECT side, in_octets, out_octets, download_bps, upload_bps, collection_status, quality_flags FROM wan_endpoint_samples WHERE link_id = ? AND sampled_at = ? ORDER BY side",
            (link["id"], second_at.isoformat()),
        ).fetchall()]
        compat = dict(conn.execute(
            f"SELECT in_octets, out_octets FROM {wan_link_service._sample_table()} WHERE link_id = ? AND sampled_at = ?",
            (link["id"], second_at.isoformat()),
        ).fetchone())
        status = dict(conn.execute(
            "SELECT health_status, transport_status, application_status, z_oper_status FROM wan_link_current_status WHERE link_id = ?",
            (link["id"],),
        ).fetchone())
    finally:
        conn.close()

    assert result["health_status"] == "unknown"
    assert result["transport_status"] == "unknown"
    assert result["application_status"] == "unknown"
    assert [row["side"] for row in rows] == ["A", "Z"]
    assert rows[0]["in_octets"] == 7_000 and rows[0]["out_octets"] == 8_000
    assert rows[1]["in_octets"] == 4_000 and rows[1]["out_octets"] == 5_000
    assert rows[0]["download_bps"] == 800, (
        f"current={rows[0]['quality_flags']}; first={first_result['endpoint_samples'][0]['quality_flags']}"
    )
    assert rows[1]["download_bps"] == 400
    assert rows[1]["upload_bps"] == 400
    assert compat == {"in_octets": 7_000, "out_octets": 8_000}
    assert status == {
        "health_status": "unknown",
        "transport_status": "unknown",
        "application_status": "unknown",
        "z_oper_status": "up",
    }
    assert detail["current"]["transport_status"] == "unknown"
    assert detail["current"]["application_status"] == "unknown"
    assert detail["endpoints"][0]["current"]["oper_status"] == "up"
    assert detail["endpoints"][1]["current"]["oper_status"] == "up"


def test_scheduled_collection_reuses_one_snapshot_per_unique_device(isolated_db, monkeypatch):
    from database import get_db_connection
    from services import wan_link_service

    conn = get_db_connection()
    try:
        _seed_endpoint_link(conn)
    finally:
        conn.close()

    calls: list[str] = []

    async def collect(device, _semaphore):
        calls.append(str(device["id"]))
        return _interface_snapshot(10_000, 20_000, 30_000, 40_000)

    monkeypatch.setattr(wan_link_service, "_collect_wan_device_snapshot", collect)
    result = wan_link_service.run_wan_collection_once()

    assert result["success"] is True
    assert result["total"] == 1
    assert calls == ["wan-endpoint-device"]
    assert len(result["results"][0]["endpoint_samples"]) == 2


def test_ifindex_reuse_fails_closed_without_polling_old_binding(isolated_db, monkeypatch):
    from database import get_db_connection
    from services import wan_link_service

    conn = get_db_connection()
    try:
        link = _seed_endpoint_link(conn, z_managed=False)
        conn.execute("UPDATE interfaces SET if_index = 70 WHERE id = ?", ("wan-endpoint-if-a",))
        conn.commit()
    finally:
        conn.close()

    calls: list[str] = []

    async def unexpected_collect(device, _semaphore):
        calls.append(str(device["id"]))
        raise AssertionError("invalid binding must not trigger SNMP collection")

    monkeypatch.setattr(wan_link_service, "_collect_wan_device_snapshot", unexpected_collect)
    result = wan_link_service.run_wan_collection_once()

    conn = get_db_connection()
    try:
        sample = dict(conn.execute(
            "SELECT collection_status, admin_status, oper_status FROM wan_endpoint_samples WHERE link_id = ? AND side = 'A'",
            (link["id"],),
        ).fetchone())
        status = dict(conn.execute(
            "SELECT health_status, oper_status, transport_status, application_status FROM wan_link_current_status WHERE link_id = ?",
            (link["id"],),
        ).fetchone())
    finally:
        conn.close()

    assert calls == []
    assert result["results"][0]["collection_status"] == "binding_mismatch"
    assert sample == {"collection_status": "binding_mismatch", "admin_status": "unknown", "oper_status": "unknown"}
    assert status == {
        "health_status": "unknown", "oper_status": "unknown",
        "transport_status": "unknown", "application_status": "unknown",
    }


def test_metadata_edits_preserve_measurement_version_but_binding_edits_advance_it(isolated_db):
    from database import get_db_connection
    from services.wan_circuit_service import _persist_endpoint_versions

    conn = get_db_connection()
    try:
        link = _seed_endpoint_link(conn)
        endpoint = dict(conn.execute(
            "SELECT * FROM wan_link_endpoints WHERE link_id = ? AND side = 'A'",
            (link["id"],),
        ).fetchone())
        endpoint["endpoint_role"] = "pe"
        now = datetime(2026, 12, 4, 2, 0, tzinfo=timezone.utc).isoformat()
        _persist_endpoint_versions(
            conn,
            link_id=link["id"],
            tenant_id="tenant-default",
            endpoints=[endpoint],
            actor_id="test",
            now=now,
        )
        current = dict(conn.execute(
            "SELECT binding_version, measurement_binding_version FROM wan_link_endpoints WHERE link_id = ? AND side = 'A'",
            (link["id"],),
        ).fetchone())
        assert current == {"binding_version": 2, "measurement_binding_version": 1}

        endpoint["interface_id"] = "wan-endpoint-if-z"
        endpoint["if_index"] = 8
        endpoint["endpoint_name"] = "GigabitEthernet0/1"
        now = (datetime.fromisoformat(now) + timedelta(minutes=1)).isoformat()
        _persist_endpoint_versions(
            conn,
            link_id=link["id"],
            tenant_id="tenant-default",
            endpoints=[endpoint],
            actor_id="test",
            now=now,
        )
        current = dict(conn.execute(
            "SELECT binding_version, measurement_binding_version FROM wan_link_endpoints WHERE link_id = ? AND side = 'A'",
            (link["id"],),
        ).fetchone())
        history = [dict(row) for row in conn.execute(
            "SELECT endpoint_version, measurement_binding_version FROM wan_link_endpoint_history WHERE link_id = ? AND side = 'A' ORDER BY endpoint_version",
            (link["id"],),
        ).fetchall()]
        conn.commit()
    finally:
        conn.close()

    assert current == {"binding_version": 3, "measurement_binding_version": 2}
    assert history == [
        {"endpoint_version": 2, "measurement_binding_version": 1},
        {"endpoint_version": 3, "measurement_binding_version": 2},
    ]
