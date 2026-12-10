from __future__ import annotations

import pytest


def _seed_inventory():
    from database import get_db_connection

    conn = get_db_connection()
    try:
        conn.execute("INSERT INTO tenants (id, name) VALUES (?, ?)", ("tenant-circuit", "Circuit Tenant"))
        conn.execute("INSERT INTO sites (id, site_code, site_name, tenant_id) VALUES (?, ?, ?, ?)", ("site-circuit", "CIR", "Circuit Site", "tenant-circuit"))
        conn.execute("INSERT INTO devices (id, hostname, site_id, site, tenant_id, role, device_category) VALUES (?, ?, ?, ?, ?, ?, ?)", ("device-circuit", "edge-circuit", "site-circuit", "site-circuit", "tenant-circuit", "edge", "router"))
        conn.execute("INSERT INTO devices (id, hostname, site_id, site, tenant_id, role, device_category) VALUES (?, ?, ?, ?, ?, ?, ?)", ("device-other", "edge-other", "site-circuit", "site-circuit", "tenant-other", "edge", "router"))
        conn.execute("INSERT INTO interfaces (id, device_id, interface_name, if_index, speed) VALUES (?, ?, ?, ?, ?)", ("interface-circuit", "device-circuit", "GigabitEthernet0/0", 7, 1_000_000_000))
        conn.commit()
    finally:
        conn.close()


def _payload():
    return {
        "link_name": "Circuit A-Z",
        "site_id": "site-circuit",
        "contracted_download_mbps": 200,
        "contracted_upload_mbps": 100,
        "provider": "Test ISP",
        "endpoints": [
            {"side": "A", "endpoint_type": "managed", "site_id": "site-circuit", "device_id": "device-circuit", "interface_id": "interface-circuit", "counter_orientation": "normal", "measurement_scope": "dedicated"},
            {"side": "Z", "endpoint_type": "unmanaged", "site_id": "site-circuit", "endpoint_name": "Provider handoff"},
        ],
    }


def test_save_and_read_circuit_are_tenant_scoped(isolated_db):
    _seed_inventory()
    from services.wan_circuit_service import get_wan_circuit, get_wan_circuit_sla, save_wan_circuit

    item = save_wan_circuit(_payload(), tenant_id="tenant-circuit", actor_id="operator-1")
    assert item["configuration_version"] == 1
    assert {endpoint["side"] for endpoint in item["endpoints"]} == {"A", "Z"}
    assert {endpoint["binding_version"] for endpoint in item["endpoints"]} == {1}
    assert get_wan_circuit(item["id"], tenant_id="tenant-other") is None
    sla = get_wan_circuit_sla(item["id"], tenant_id="tenant-circuit")
    assert sla["status"] == "insufficient_data"
    assert sla["reason_code"] == "path_evidence_unavailable"
    assert sla["availability_pct"] is None


def test_standalone_is_a_valid_default_circuit_role(isolated_db):
    from services.wan_circuit_service import list_wan_circuits, save_wan_circuit

    _seed_inventory()
    item = save_wan_circuit(_payload(), tenant_id="tenant-circuit", actor_id="operator-1")

    assert item["link_role"] == "standalone"
    assert list_wan_circuits(tenant_id="tenant-circuit", page=1, page_size=20, link_role="standalone")["total"] == 1


def test_archiving_hides_circuit_but_preserves_detail_and_disabled_circuits(isolated_db):
    from services.wan_circuit_service import archive_wan_circuit, get_wan_circuit, list_wan_circuits, save_wan_circuit

    _seed_inventory()
    tenant_id = "tenant-circuit"
    item = save_wan_circuit({**_payload(), "enabled": False}, tenant_id=tenant_id, actor_id="operator-1")
    options = {"tenant_id": tenant_id, "page": 1, "page_size": 10}
    assert list_wan_circuits(**options)["total"] == 1
    result = archive_wan_circuit(item["id"], tenant_id=tenant_id, actor_id="operator-1")
    assert result["archived_at"] and not result["enabled"]
    assert list_wan_circuits(**options)["total"] == 0
    assert get_wan_circuit(item["id"], tenant_id=tenant_id)["endpoints"]
    assert archive_wan_circuit(item["id"], tenant_id=tenant_id, actor_id="operator-1")["configuration_version"] == result["configuration_version"]
    with pytest.raises(ValueError, match="Archived circuits"):
        save_wan_circuit(_payload(), link_id=item["id"], tenant_id=tenant_id, actor_id="operator-1")


def test_circuit_probe_metrics_distinguish_rtt_latency_and_jitter(isolated_db, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from api.grafana_metrics import _collect_wan_circuit_probe_quality
    from database import get_db_connection
    from services import wan_line_probe_service
    from services.wan_circuit_service import save_wan_circuit

    _seed_inventory()
    tenant_id = "tenant-circuit"
    circuit = save_wan_circuit(_payload(), tenant_id=tenant_id, actor_id="operator-1")
    link_id = circuit["id"]
    a_end = circuit["endpoints"][0]
    now = datetime.now(timezone.utc) - timedelta(seconds=10)
    monkeypatch.setattr(wan_line_probe_service, "_load_contexts", lambda conn: [
        {"tenant_id": tenant_id, "link_id": link_id, "context_id": context, "tenant_mismatch": False}
        for context in ("icmp", "tcp", "failed")
    ])
    conn = get_db_connection()
    try:
        for context, protocol, seconds, success, latency, jitter in (
            ("icmp", "ICMP_PING", 0, True, 6.5, 0),
            ("tcp", "TCP_CONNECT", 0, True, 12, None),
            ("failed", "ICMP_PING", 60, True, 72, 2),
            ("failed", "ICMP_PING", 0, False, None, None),
            ("obsolete", "ICMP_PING", 0, True, 99, 3),
        ):
            conn.execute(
                """INSERT INTO wan_line_probe_samples
                       (id, tenant_id, link_id, target_id, context_id, context_version, protocol, target_name,
                        scheduled_at, success, latency_ms, rtt_jitter_ms)
                   VALUES (?, ?, ?, 'target', ?, '1', ?, 'test-target', ?, ?, ?, ?)""",
                (f"sample-{context}-{seconds}", tenant_id, link_id, context, protocol,
                 now - timedelta(seconds=seconds), success, latency, jitter),
            )
        conn.execute(
            """INSERT INTO wan_nqa_bindings
                   (id, tenant_id, link_id, endpoint_id, endpoint_version, device_id, adapter, instance_id,
                    target_ip, poll_status, sample_generation)
               VALUES ('nqa-a', ?, ?, ?, ?, 'device-circuit', 'h3c_icmp', 'instance-a', '192.0.2.1', 'current', 2)""",
            (tenant_id, link_id, a_end["id"], a_end["measurement_binding_version"]),
        )
        for generation, rtt in ((1, 88), (2, 10)):
            conn.execute(
                """INSERT INTO wan_nqa_samples
                       (binding_id, generation, sequence, sampled_at, observed_at, sample_time_source, outcome, rtt_ms)
                   VALUES ('nqa-a', ?, '1', ?, ?, 'device', 'reply', ?)""",
                (generation, now, now, rtt),
            )
        lines = []
        _collect_wan_circuit_probe_quality(lines, conn)
        assert {line for line in lines if line.startswith("nexora_wan_circuit_probe_")} == {
            f'nexora_wan_circuit_probe_{field}{{circuit_id="{link_id}",series_id="{series}",side="A",'
            f'source="{source}",target="{target}"}} {value}'
            for field, series, source, target, value in (
                ("rtt_ms", "icmp", "ICMP_PING", "test-target", "6.5"),
                ("jitter_ms", "icmp", "ICMP_PING", "test-target", "0"),
                ("latency_ms", "tcp", "TCP_CONNECT", "test-target", "12"),
                ("rtt_ms", "nqa-a", "h3c_icmp", "instance-a", "10"),
            )
        }
    finally:
        conn.close()


def test_two_endpoint_samples_drive_detail_list_history_and_grafana(isolated_db):
    from datetime import datetime, timedelta, timezone
    from urllib.parse import parse_qs, urlsplit

    from api.grafana_metrics import _collect_wan_circuit_catalog, _collect_wan_endpoint_metrics
    from database import get_db_connection
    from services.rack_scope_service import RackScope
    from services.wan_circuit_service import get_wan_circuit, get_wan_circuit_evidence, list_wan_circuits, save_wan_circuit, wan_overview_issues, wan_overview_rows
    from services.wan_link_service import get_wan_link_history

    _seed_inventory()
    tenant_id = "tenant-circuit"
    conn = get_db_connection()
    try:
        conn.execute("UPDATE devices SET snmp_collection_enabled = TRUE WHERE id = ?", ("device-circuit",))
        conn.execute(
            "INSERT INTO interfaces (id, device_id, interface_name, if_index, speed) VALUES (?, ?, ?, ?, ?)",
            ("interface-z", "device-circuit", "GigabitEthernet0/1", 8, 1_000_000_000),
        )
        conn.commit()
        payload = _payload()
        payload["endpoints"][1] = {
            **payload["endpoints"][0], "side": "Z", "interface_id": "interface-z", "counter_orientation": "reversed",
        }
        item = save_wan_circuit(payload, tenant_id=tenant_id, actor_id="operator-1")
        link_id = item["id"]
        now = datetime.now(timezone.utc) - timedelta(seconds=10)
        for endpoint in item["endpoints"]:
            side = endpoint["side"]
            for count in (0, 1):
                conn.execute(
                    """INSERT INTO wan_endpoint_samples
                           (id, tenant_id, link_id, side, endpoint_id, binding_version, measurement_binding_version,
                            sampled_at, counter_orientation, download_bps, upload_bps, collection_status, in_errors)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'success', ?)""",
                    (f"{side}-{count}", tenant_id, link_id, side, endpoint["id"], endpoint["binding_version"],
                     endpoint["measurement_binding_version"], now - timedelta(minutes=1 - count),
                     endpoint["counter_orientation"], 20 if side == "A" else 300, 10, 60 * count),
                )
        conn.commit()
        detail = get_wan_circuit(link_id, tenant_id=tenant_id)
        assert detail["health_status"] == "healthy"
        assert detail["health_status_reason"] == "dedicated_traffic_observed"
        assert [row["current"]["download_bps"] for row in detail["endpoints"]] == [20, 300]
        evidence = get_wan_circuit_evidence(detail, kind="interface", side="Z", event_id=None)
        assert evidence["record"]["id"] == "interface-z"
        assert [sample["download_bps"] for sample in evidence["samples"]] == [300, 300]
        assert get_wan_circuit_evidence(detail, kind="device", side="A", event_id=None)["record"]["hostname"] == "edge-circuit"
        assert get_wan_circuit_evidence(detail, kind="event", side=None, event_id="missing") is None
        conn.execute(
            """INSERT INTO wan_alert_events (id, event_key, link_id, metric, severity, title, started_at, last_seen_at, created_at)
                    VALUES ('event-z', 'event-key-z', ?, 'interface', 'warning', 'Interface down', ?, ?, ?)""",
            (link_id, now, now, now),
        )
        conn.execute(
            """INSERT INTO wan_maintenance_windows (id, link_id, name, starts_at, ends_at, created_at, updated_at)
                    VALUES ('maintenance-z', ?, 'Maintenance test', ?, ?, ?, ?)""",
            (link_id, now - timedelta(minutes=1), now + timedelta(minutes=1), now, now),
        )
        conn.commit()
        event = get_wan_circuit_evidence(detail, kind="event", side=None, event_id="event-z")
        assert event["record"]["title"] == "Interface down"
        assert event["maintenance"][0]["name"] == "Maintenance test"
        assert get_wan_circuit_evidence({**detail, "id": "another-link"}, kind="event", side=None, event_id="event-z") is None
        device_scopes = (RackScope(tenant_id=tenant_id),)
        assert wan_overview_issues(conn, tenant_id=tenant_id, site_ids=("site-circuit",), device_scopes=device_scopes)[0]["event_id"] == "event-z"
        assert wan_overview_issues(conn, tenant_id=tenant_id, site_ids=("site-other",), device_scopes=device_scopes) == []
        overview = {(row["dimension"], row["label"]): row["count"] for row in wan_overview_rows(conn, tenant_id=tenant_id)}
        assert overview["provider", "Test ISP"] == overview["inventory", "enabled"] == 1
        assert overview["coverage", "full"] == overview["health", "healthy"] == 1
        assert not wan_overview_rows(conn, tenant_id="tenant-other")
        assert not wan_overview_rows(conn, tenant_id=tenant_id, site_ids=("site-other",))
        selectors = parse_qs(urlsplit(detail["grafana_url"]).query)
        assert urlsplit(detail["grafana_url"]).path == "/grafana/d/nexora-wan-circuits/nexora-wan-circuits"
        assert "viewPanel" not in selectors
        assert selectors == {"var-circuit": [link_id]}

        list_options = {"tenant_id": tenant_id, "page": 1, "page_size": 20}
        listed = list_wan_circuits(**list_options, health_status="healthy")
        assert listed["total"] == listed["summary"]["healthy"] == 1
        assert list_wan_circuits(**list_options, provider="Test ISP", monitoring_mode="dual_endpoint", endpoint_coverage="full")["total"] == 1
        assert list_wan_circuits(**list_options, monitoring_mode="single_endpoint")["total"] == 0
        assert list_wan_circuits(**list_options, site_ids=("site-circuit", "site-other"), site_id="site-other")["total"] == 0
        assert listed["items"][0]["health_status"] == detail["health_status"]
        series = get_wan_link_history(link_id, history_minutes=5, tenant_id=tenant_id)["endpoint_history"]
        assert [series[side][-1]["download_bps"] for side in ("A", "Z")] == [20, 300]
        assert [series[side][-1]["in_error_rate"] for side in ("A", "Z")] == [1, 1]

        metrics = []
        conn.execute("UPDATE wan_endpoint_samples SET download_util_pct = 12.5 WHERE id = ?", ("A-1",))
        conn.commit()
        _collect_wan_endpoint_metrics(metrics, conn)
        assert any('direction="in"' in row and 'ifIndex="7"' in row and row.endswith(" 20") for row in metrics)
        assert any('direction="out"' in row and 'ifIndex="8"' in row and row.endswith(" 300") for row in metrics)
        assert any(row.startswith('nexora_wan_endpoint_contract_utilization_percent{') and 'ifIndex="7"' in row and row.endswith(" 12.5") for row in metrics)
        assert any(row.startswith('nexora_wan_endpoint_packet_rate{') and 'kind="error"' in row and row.endswith(" 1") for row in metrics)
        assert any(row.startswith('nexora_wan_dedicated_a_port_traffic_bps{direction="a_to_z"}') and row.endswith(" 10") for row in metrics)
        assert all(link_id not in row for row in metrics)
        catalog = []
        _collect_wan_circuit_catalog(catalog, conn)
        assert any('circuit_label="— 选择线路 —"' in row for row in catalog)
        assert any(f'circuit_id="{link_id}"' in row and 'circuit_label="Circuit A-Z · Circuit Site"' in row for row in catalog)
        [catalog_row] = [row for row in catalog if f'circuit_id="{link_id}"' in row and "circuit_label=" in row]
        assert 'site_name="Circuit Site"' in catalog_row and 'provider="Test ISP"' in catalog_row
        assert 'health="正常"' in catalog_row and "service_type=" in catalog_row and "link_role=" in catalog_row
        assert 'a_device="edge-circuit"' in catalog_row and 'z_interface="GigabitEthernet0/1"' in catalog_row
        assert any(f'circuit_id="{link_id}"' in row and 'side="Z"' in row and 'device_name="edge-circuit"' in row
                   and 'interface_name="GigabitEthernet0/1"' in row for row in catalog)
        assert any(f'circuit_id="{link_id}"' in row and 'ifIndex="7"' in row and 'side="A"' in row for row in catalog)
        assert any(f'circuit_id="{link_id}"' in row and 'ifIndex="8"' in row and 'side="Z"' in row for row in catalog)

        conn.execute("UPDATE wan_endpoint_samples SET oper_status = 'down' WHERE id = ?", ("Z-1",))
        conn.commit()
        assert get_wan_circuit(link_id, tenant_id=tenant_id)["health_status"] == "unavailable"
        assert list_wan_circuits(**list_options, health_status="unavailable")["total"] == 1
        conn.execute("UPDATE wan_endpoint_samples SET sampled_at = sampled_at - INTERVAL '1 hour' WHERE side = 'Z'")
        conn.commit()
        assert list_wan_circuits(**list_options, endpoint_coverage="partial")["total"] == 1
        conn.execute("UPDATE wan_endpoint_samples SET sampled_at = sampled_at - INTERVAL '1 hour'")
        conn.commit()
        assert get_wan_circuit(link_id, tenant_id=tenant_id)["health_status_reason"] == "interface_status_stale"
        assert list_wan_circuits(**list_options, health_status="unknown")["total"] == 1
        assert list_wan_circuits(**list_options, endpoint_coverage="none")["total"] == 1
    finally:
        conn.close()


def test_endpoint_history_is_append_only_and_only_versions_changed_sides(isolated_db):
    from database import get_db_connection
    from services.wan_circuit_service import (
        list_wan_circuit_endpoint_history,
        save_wan_circuit,
    )

    _seed_inventory()
    payload = _payload()
    item = save_wan_circuit(payload, tenant_id="tenant-circuit", actor_id="operator-1")
    assert len(list_wan_circuit_endpoint_history(item["id"], tenant_id="tenant-circuit")) == 2

    payload["expected_version"] = item["configuration_version"]
    unchanged = save_wan_circuit(payload, tenant_id="tenant-circuit", actor_id="operator-1", link_id=item["id"])
    assert {endpoint["binding_version"] for endpoint in unchanged["endpoints"]} == {1}

    payload["expected_version"] = unchanged["configuration_version"]
    payload["endpoints"][1]["endpoint_name"] = "New provider handoff"
    changed = save_wan_circuit(payload, tenant_id="tenant-circuit", actor_id="operator-1", link_id=item["id"])
    assert {endpoint["side"]: endpoint["binding_version"] for endpoint in changed["endpoints"]} == {"A": 1, "Z": 2}

    history = list_wan_circuit_endpoint_history(item["id"], tenant_id="tenant-circuit")
    z_versions = [row for row in history if row["side"] == "Z"]
    assert [row["endpoint_version"] for row in z_versions] == [2, 1]
    assert z_versions[0]["valid_to"] is None
    assert z_versions[1]["valid_to"] is not None
    assert z_versions[0]["snapshot"]["endpoint_name"] == "New provider handoff"
    assert list_wan_circuit_endpoint_history(item["id"], tenant_id="tenant-other") is None

    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT side, COUNT(*) AS total FROM wan_link_endpoint_history WHERE link_id = ? GROUP BY side",
            (item["id"],),
        ).fetchall()
        assert {row["side"]: row["total"] for row in rows} == {"A": 1, "Z": 2}
    finally:
        conn.close()


def test_shared_a_endpoint_is_versioned_and_circuit_list_suppresses_utilization(isolated_db):
    from database import get_db_connection
    from services.wan_circuit_service import list_wan_circuits, list_wan_circuit_endpoint_history, save_wan_circuit

    _seed_inventory()
    item = save_wan_circuit(_payload(), tenant_id="tenant-circuit", actor_id="operator-1")
    conn = get_db_connection()
    try:
        conn.execute(
            "INSERT INTO wan_link_current_status (link_id, sampled_at, download_bps, upload_bps, download_util_pct, upload_util_pct, health_status, oper_status, collection_status, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (item["id"], "2026-10-04T00:00:00Z", 100_000_000, 50_000_000, 50, 50, "healthy", "up", "success", "2026-10-04T00:00:00Z"),
        )
        conn.commit()
    finally:
        conn.close()

    payload = _payload()
    payload["endpoints"][0]["measurement_scope"] = "shared_interface"
    payload["expected_version"] = item["configuration_version"]
    updated = save_wan_circuit(payload, tenant_id="tenant-circuit", actor_id="operator-1", link_id=item["id"])
    assert updated["endpoints"][0]["measurement_scope"] == "shared_interface"
    assert updated["endpoints"][0]["binding_version"] == 2

    history = list_wan_circuit_endpoint_history(item["id"], tenant_id="tenant-circuit")
    a_versions = [row for row in history if row["side"] == "A"]
    assert [row["snapshot"]["measurement_scope"] for row in a_versions] == ["shared_interface", "dedicated"]

    result = list_wan_circuits(tenant_id="tenant-circuit", page=1, page_size=20)
    listed = result["items"][0]
    assert listed["endpoints"][0]["measurement_scope"] == "shared_interface"
    assert listed["download_util_pct"] is None
    assert listed["upload_util_pct"] is None
    assert listed["health_status"] == "unknown"

    conn = get_db_connection()
    try:
        status = dict(conn.execute("SELECT download_bps, upload_bps, download_util_pct, upload_util_pct FROM wan_link_current_status WHERE link_id = ?", (item["id"],)).fetchone())
    finally:
        conn.close()
    assert status == {"download_bps": None, "upload_bps": None, "download_util_pct": None, "upload_util_pct": None}


def test_save_rejects_cross_tenant_endpoint_and_stale_version(isolated_db):
    _seed_inventory()
    from database import get_db_connection
    from services.wan_circuit_service import save_wan_circuit

    payload = _payload()
    payload["endpoints"][0]["device_id"] = "device-other"
    payload["endpoints"][0]["interface_id"] = "interface-circuit"
    with pytest.raises(ValueError, match="another tenant|does not belong"):
        save_wan_circuit(payload, tenant_id="tenant-circuit", actor_id="operator-1")

    payload = _payload()
    item = save_wan_circuit(payload, tenant_id="tenant-circuit", actor_id="operator-1")
    payload["configuration_version"] = item["configuration_version"]
    updated = save_wan_circuit(payload, tenant_id="tenant-circuit", actor_id="operator-1", link_id=item["id"])
    assert updated["configuration_version"] == 2
    with pytest.raises(ValueError, match="configuration_version_conflict"):
        save_wan_circuit(payload, tenant_id="tenant-circuit", actor_id="operator-1", link_id=item["id"])

    conn = get_db_connection()
    try:
        assert conn.execute("SELECT COUNT(*) FROM wan_link_contract_history WHERE link_id = ?", (item["id"],)).fetchone()[0] == 1
    finally:
        conn.close()


def test_sla_policy_is_versioned_and_defaults_are_explicit(isolated_db):
    _seed_inventory()
    from services.wan_circuit_service import save_wan_circuit, upsert_wan_circuit_sla_policy

    item = save_wan_circuit(_payload(), tenant_id="", actor_id="operator-1")
    policy = upsert_wan_circuit_sla_policy(item["id"], {"availability_rule": "all_success"}, tenant_id="", actor_id="operator-1")
    assert policy["policy_version"] == 1
    assert policy["policy"]["availability_target_pct"] == 99.9
    with pytest.raises(ValueError, match="policy_version_required"):
        upsert_wan_circuit_sla_policy(item["id"], {"availability_rule": "any_success"}, tenant_id="tenant-circuit", actor_id="operator-1")
    policy2 = upsert_wan_circuit_sla_policy(item["id"], {"policy_version": 1, "availability_target_pct": 99.99}, tenant_id="tenant-circuit", actor_id="operator-1")
    assert policy2["policy_version"] == 2


def test_structured_service_and_endpoint_context_is_versioned_and_exposed(isolated_db):
    from database import get_db_connection
    from services.wan_circuit_service import (
        get_wan_circuit_sla,
        list_wan_circuit_endpoint_history,
        save_wan_circuit,
    )

    _seed_inventory()
    payload = _payload()
    payload.update({
        "service_type": "MPLS_L3VPN",
        "business_purpose": "branch_interconnect",
        "overlay_type": "ipsec",
        "access_medium": "fiber",
    })
    payload["endpoints"][0].update({
        "endpoint_role": "ce",
        "management_domain": "enterprise",
        "vrf_name": "Branch-VRF",
        "peer_ip": "2001:0db8::1",
        "vlan_id": 200,
    })
    payload["endpoints"][1].update({
        "endpoint_role": "pe",
        "management_domain": "provider",
        "peer_ip": "192.0.2.10",
    })

    item = save_wan_circuit(payload, tenant_id="tenant-circuit", actor_id="operator-1")
    assert item["service_type"] == "mpls_l3vpn"
    assert item["business_purpose"] == "branch_interconnect"
    assert item["overlay_type"] == "ipsec"
    assert item["access_medium"] == "fiber"
    endpoints = {endpoint["side"]: endpoint for endpoint in item["endpoints"]}
    assert endpoints["A"]["endpoint_role"] == "ce"
    assert endpoints["A"]["management_domain"] == "enterprise"
    assert endpoints["A"]["vrf_name"] == "Branch-VRF"
    assert endpoints["A"]["peer_ip"] == "2001:db8::1"
    assert endpoints["A"]["vlan_id"] == 200
    assert endpoints["Z"]["endpoint_role"] == "pe"
    assert endpoints["Z"]["management_domain"] == "provider"
    assert endpoints["Z"]["measurement_scope"] == "shared_interface"

    history = list_wan_circuit_endpoint_history(item["id"], tenant_id="tenant-circuit")
    a_history = next(row for row in history if row["side"] == "A")
    assert a_history["endpoint_role"] == "ce"
    assert a_history["snapshot"]["peer_ip"] == "2001:db8::1"
    sla = get_wan_circuit_sla(item["id"], tenant_id="tenant-circuit")
    assert sla["service_type"] == "mpls_l3vpn"
    assert {endpoint["side"]: endpoint for endpoint in sla["endpoints"]}["Z"]["endpoint_role"] == "pe"

    conn = get_db_connection()
    try:
        conn.execute(
            "INSERT INTO wan_link_current_status (link_id, sampled_at, download_bps, upload_bps, download_util_pct, upload_util_pct, health_status, oper_status, collection_status, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (item["id"], "2026-10-04T00:00:00Z", 100_000_000, 50_000_000, 50, 50, "healthy", "up", "success", "2026-10-04T00:00:00Z"),
        )
        initial_contracts = conn.execute(
            "SELECT COUNT(*) FROM wan_link_contract_history WHERE link_id = ?",
            (item["id"],),
        ).fetchone()[0]
        conn.commit()
    finally:
        conn.close()

    classification_patch = dict(payload)
    classification_patch["expected_version"] = item["configuration_version"]
    classification_patch["service_type"] = "ethernet_private"
    classified = save_wan_circuit(
        classification_patch,
        tenant_id="tenant-circuit",
        actor_id="operator-1",
        link_id=item["id"],
    )
    assert classified["configuration_version"] == item["configuration_version"] + 1
    assert classified["service_type"] == "ethernet_private"

    role_patch = dict(payload)
    role_patch["expected_version"] = classified["configuration_version"]
    role_patch["endpoints"] = [dict(endpoint) for endpoint in payload["endpoints"]]
    role_patch["endpoints"][0]["endpoint_role"] = "wan_edge"
    updated = save_wan_circuit(
        role_patch,
        tenant_id="tenant-circuit",
        actor_id="operator-1",
        link_id=item["id"],
    )
    assert updated["endpoints"][0]["binding_version"] == 2
    assert updated["endpoints"][0]["endpoint_role"] == "wan_edge"
    conn = get_db_connection()
    try:
        status = dict(conn.execute(
            "SELECT download_bps, upload_bps FROM wan_link_current_status WHERE link_id = ?",
            (item["id"],),
        ).fetchone())
        contracts_after = conn.execute(
            "SELECT COUNT(*) FROM wan_link_contract_history WHERE link_id = ?",
            (item["id"],),
        ).fetchone()[0]
    finally:
        conn.close()
    assert status == {"download_bps": 100_000_000, "upload_bps": 50_000_000}
    assert contracts_after == initial_contracts


def test_legacy_patch_preserves_structured_values_and_requires_version_for_structured_change(isolated_db):
    _seed_inventory()
    from services.wan_circuit_service import save_wan_circuit

    payload = _payload()
    payload.update({"service_type": "dia", "business_purpose": "internet_access", "overlay_type": "none"})
    payload["endpoints"][1].update({
        "endpoint_role": "isp_gateway",
        "management_domain": "provider",
        "vrf_name": "Provider-VRF",
        "peer_ip": "192.0.2.2",
        "vlan_id": 301,
    })
    item = save_wan_circuit(payload, tenant_id="tenant-circuit", actor_id="operator-1")

    legacy_patch = {
        "link_name": "Renamed circuit",
        "link_type": "",
        "contracted_download_bps": item["contracted_download_bps"],
        "contracted_upload_bps": item["contracted_upload_bps"],
    }
    updated = save_wan_circuit(
        legacy_patch,
        tenant_id="tenant-circuit",
        actor_id="operator-1",
        link_id=item["id"],
    )
    assert updated["link_name"] == "Renamed circuit"
    assert updated["link_type"] == item["link_type"]
    assert updated["service_type"] == "dia"
    assert updated["business_purpose"] == "internet_access"
    z_endpoint = next(endpoint for endpoint in updated["endpoints"] if endpoint["side"] == "Z")
    assert z_endpoint["endpoint_role"] == "isp_gateway"
    assert z_endpoint["vrf_name"] == "Provider-VRF"
    assert z_endpoint["vlan_id"] == 301

    structured_patch = {
        "service_type": "broadband",
        "contracted_download_bps": updated["contracted_download_bps"],
        "contracted_upload_bps": updated["contracted_upload_bps"],
    }
    with pytest.raises(ValueError, match="configuration_version_required"):
        save_wan_circuit(
            structured_patch,
            tenant_id="tenant-circuit",
            actor_id="operator-1",
            link_id=item["id"],
        )
    structured_patch["expected_version"] = updated["configuration_version"]
    classified = save_wan_circuit(
        structured_patch,
        tenant_id="tenant-circuit",
        actor_id="operator-1",
        link_id=item["id"],
    )
    assert classified["service_type"] == "broadband"


def test_invalid_structured_wan_fields_and_classification_filters_fail_closed(isolated_db):
    from database import get_db_connection

    _seed_inventory()
    from services.wan_circuit_service import list_wan_circuits, save_wan_circuit
    conn = get_db_connection()
    try:
        conn.execute(
            "INSERT INTO interfaces (id, device_id, interface_name, if_index, speed) VALUES (?, ?, ?, ?, ?)",
            ("interface-circuit-mpls", "device-circuit", "GigabitEthernet0/1", 8, 1_000_000_000),
        )
        conn.commit()
    finally:
        conn.close()

    for field, value, error in (
        ("service_type", "mpls_guess", "service_type"),
        ("business_purpose", "internet_maybe", "business_purpose"),
    ):
        payload = _payload()
        payload[field] = value
        with pytest.raises(ValueError, match=error):
            save_wan_circuit(payload, tenant_id="tenant-circuit", actor_id="operator-1")

    for field, value, error in (
        ("peer_ip", "192.0.2.0/24", "single IPv4 or IPv6 address"),
        ("vlan_id", 4095, "vlan_id"),
    ):
        payload = _payload()
        payload["endpoints"][0][field] = value
        with pytest.raises(ValueError, match=error):
            save_wan_circuit(payload, tenant_id="tenant-circuit", actor_id="operator-1")

    dia = _payload()
    dia.update({"service_type": "dia", "business_purpose": "internet_access"})
    save_wan_circuit(dia, tenant_id="tenant-circuit", actor_id="operator-1")
    mpls = _payload()
    mpls.update({"service_type": "mpls_l3vpn", "business_purpose": "branch_interconnect"})
    mpls["endpoints"][0]["interface_id"] = "interface-circuit-mpls"
    mpls["endpoints"][0]["if_index"] = 8
    save_wan_circuit(mpls, tenant_id="tenant-circuit", actor_id="operator-1")
    dia_list = list_wan_circuits(
        tenant_id="tenant-circuit", page=1, page_size=20, service_type="dia",
    )
    branch_list = list_wan_circuits(
        tenant_id="tenant-circuit", page=1, page_size=20, business_purpose="branch_interconnect",
    )
    assert dia_list["total"] == dia_list["summary"]["total"] == 1
    assert branch_list["total"] == branch_list["summary"]["total"] == 1
