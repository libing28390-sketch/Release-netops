from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import database
from services.wan_service_service import (
    WanServiceScopeError,
    WanServiceVersionConflictError,
    get_wan_service,
    get_wan_service_overview,
    get_wan_service_sla,
    list_wan_services,
    upsert_wan_service,
)


def _insert_site(conn, site_id: str, site_code: str, site_name: str) -> None:
    conn.execute(
        "INSERT INTO sites (id, site_code, site_name, tenant_id) VALUES (?, ?, ?, 'tenant-default')",
        (site_id, site_code, site_name),
    )


def _insert_device_interface(conn, device_id: str, interface_id: str, site_id: str, if_index: int) -> None:
    conn.execute(
        """INSERT INTO devices (id, hostname, site, site_id, tenant_id, role, device_category)
           VALUES (?, ?, ?, ?, 'tenant-default', 'edge', 'router')""",
        (device_id, device_id, site_id, site_id),
    )
    conn.execute(
        """INSERT INTO interfaces (id, device_id, interface_name, if_index, speed, oper_status)
           VALUES (?, ?, ?, ?, 1000000000, 'up')""",
        (interface_id, device_id, f"Gi0/{if_index}", if_index),
    )


def _insert_circuit(conn, circuit_id: str, device_id: str, interface_id: str, site_id: str, if_index: int) -> None:
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """INSERT INTO wan_links (
               id, link_name, site_id, site_name, device_id, interface_id, interface_name,
               if_index, contracted_download_bps, contracted_upload_bps, created_at, updated_at,
               tenant_id
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 100000000, 100000000, ?, ?, 'tenant-default')""",
        (
            circuit_id, circuit_id, site_id, site_id, device_id, interface_id,
            f"Gi0/{if_index}", if_index, now, now,
        ),
    )


def _payload(
    *, site_a: str, site_b: str, site_z: str, device_id: str,
    interface_id: str, if_index: int, circuit_id: str,
) -> dict:
    return {
        "name": "Branch VPN",
        "service_code": "BRANCH-VPN-01",
        "service_type": "l3vpn",
        "description": "Logical tenant service",
        "endpoints": [
            {
                "endpoint_key": "branch-ce", "endpoint_role": "ce", "endpoint_type": "managed",
                "site_id": site_a, "endpoint_name": "Branch CE", "device_id": device_id,
                "interface_id": interface_id, "if_index": if_index,
            },
            {
                "endpoint_key": "regional-hub", "endpoint_role": "ce", "endpoint_type": "unmanaged",
                "site_id": site_b, "endpoint_name": "Regional Hub",
            },
            {
                "endpoint_key": "data-center-ce", "endpoint_role": "ce", "endpoint_type": "unmanaged",
                "site_id": site_z, "endpoint_name": "Data Center CE",
            },
        ],
        "members": [{"circuit_id": circuit_id, "membership_role": "transport", "sort_order": 0}],
    }


def test_wan_service_crud_scope_version_and_independent_path_evidence(isolated_db):
    conn = database.get_db_connection()
    try:
        _insert_site(conn, "wan-service-site-a", "WAN-SVC-A", "WAN Service Site A")
        _insert_site(conn, "wan-service-site-b", "WAN-SVC-B", "WAN Service Site B")
        _insert_site(conn, "wan-service-site-z", "WAN-SVC-Z", "WAN Service Site Z")
        _insert_device_interface(
            conn, "wan-service-device-a", "wan-service-interface-a", "wan-service-site-a", 101
        )
        _insert_circuit(
            conn, "wan-service-circuit-a", "wan-service-device-a", "wan-service-interface-a",
            "wan-service-site-a", 101,
        )
        conn.execute(
            """INSERT INTO wan_link_current_status (link_id, health_status, updated_at)
               VALUES ('wan-service-circuit-a', 'unhealthy', CURRENT_TIMESTAMP)"""
        )
        conn.commit()
    finally:
        conn.close()

    payload = _payload(
        site_a="wan-service-site-a",
        site_b="wan-service-site-b",
        site_z="wan-service-site-z",
        device_id="wan-service-device-a",
        interface_id="wan-service-interface-a",
        if_index=101,
        circuit_id="wan-service-circuit-a",
    )
    created = upsert_wan_service(
        payload,
        tenant_id="tenant-default",
        site_ids=("wan-service-site-a", "wan-service-site-b", "wan-service-site-z"),
        actor_id="operator-1",
        expected_version=0,
    )
    service_id = created["id"]
    assert created["configuration_version"] == 1
    assert created["created_by"] == "operator-1"
    assert created["updated_by"] == "operator-1"
    assert [item["endpoint_key"] for item in created["endpoints"]] == [
        "branch-ce", "data-center-ce", "regional-hub",
    ]
    assert len({item["site_id"] for item in created["endpoints"]}) == 3
    assert next(item for item in created["endpoints"] if item["endpoint_key"] == "branch-ce")["if_index"] == 101
    assert next(item for item in created["endpoints"] if item["endpoint_key"] == "branch-ce")["site_name"] == "WAN Service Site A"
    assert created["members"][0]["circuit_id"] == "wan-service-circuit-a"
    assert created["service_path_status"] == "unknown"
    assert created["service_path_reason"] == "insufficient_data"

    duplicate_endpoints = [dict(endpoint) for endpoint in payload["endpoints"]]
    duplicate_endpoints[1]["endpoint_key"] = duplicate_endpoints[0]["endpoint_key"]
    with pytest.raises(ValueError, match="endpoint_key values must be unique"):
        upsert_wan_service(
            {"endpoints": duplicate_endpoints},
            service_id,
            tenant_id="tenant-default",
            expected_version=1,
        )

    # A physically unhealthy member circuit is not service-path evidence.
    detail = get_wan_service(service_id, tenant_id="tenant-default")
    assert detail and detail["service_path_status"] == "unknown"
    empty_sla = get_wan_service_sla(service_id, tenant_id="tenant-default")
    assert empty_sla["sla_status"] == "insufficient_data"
    assert empty_sla["sla_reason"] == "policy_and_coverage_unavailable"
    assert empty_sla["latest_path_status"] == "unknown"
    assert empty_sla["latest_path_reason"] == "insufficient_data"

    conn = database.get_db_connection()
    try:
        conn.execute(
            """INSERT INTO wan_service_path_evidence (
                   id, tenant_id, service_id, configuration_version, path_scope,
                   status, reason, sample_quality, source, observed_at, freshness_window_sec
               ) VALUES (?, 'tenant-default', ?, 1, 'ce_ce', 'healthy', '', 'valid', 'service-path-test', ?, 300)""",
            (
                "wan-service-evidence-v1",
                service_id,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        conn.commit()
    finally:
        conn.close()

    healthy = get_wan_service(service_id, tenant_id="tenant-default")
    assert healthy and healthy["service_path_status"] == "healthy"
    sla = get_wan_service_sla(service_id, tenant_id="tenant-default", path_scope="ce_ce")
    assert sla and sla["sla_status"] == "insufficient_data"
    assert sla["sla_reason"] == "policy_and_coverage_unavailable"
    assert sla["latest_path_status"] == "healthy" and sla["evidence_count"] == 1
    assert sla["samples"][0]["path_status"] == "healthy"
    assert "status" not in sla["samples"][0]

    conn = database.get_db_connection()
    try:
        conn.execute(
            "UPDATE wan_service_path_evidence SET observed_at = ? WHERE id = ?",
            ((datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(), "wan-service-evidence-v1"),
        )
        conn.commit()
    finally:
        conn.close()
    stale = get_wan_service(service_id, tenant_id="tenant-default")
    assert stale and stale["service_path_status"] == "unknown"
    assert stale["service_path_reason"] == "stale_evidence"

    conn = database.get_db_connection()
    try:
        conn.execute(
            "UPDATE wan_service_path_evidence SET observed_at = ? WHERE id = ?",
            ((datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(), "wan-service-evidence-v1"),
        )
        conn.commit()
    finally:
        conn.close()
    future = get_wan_service(service_id, tenant_id="tenant-default")
    assert future and future["service_path_status"] == "unknown"
    assert future["service_path_reason"] == "future_evidence"

    conn = database.get_db_connection()
    try:
        conn.execute(
            "UPDATE wan_service_path_evidence SET observed_at = ? WHERE id = ?",
            (datetime.now(timezone.utc).isoformat(), "wan-service-evidence-v1"),
        )
        conn.commit()
    finally:
        conn.close()
    listed = list_wan_services(tenant_id="tenant-default", keyword="Branch VPN")
    assert listed["total"] == 1
    assert listed["items"][0]["service_path_status"] == "healthy"
    assert listed["summary"]["path_healthy_services"] == 1
    assert get_wan_service_overview(tenant_id="tenant-default")["path_healthy_services"] == 1

    updated = upsert_wan_service(
        {"description": "Configuration changed"},
        service_id,
        tenant_id="tenant-default",
        site_ids=("wan-service-site-a", "wan-service-site-b", "wan-service-site-z"),
        actor_id="operator-2",
        expected_version=1,
    )
    assert updated["configuration_version"] == 2
    assert updated["description"] == "Configuration changed"
    assert updated["service_path_status"] == "unknown"
    assert updated["service_path_reason"] == "insufficient_data"
    assert updated["members"][0]["circuit_id"] == "wan-service-circuit-a"

    with pytest.raises(WanServiceVersionConflictError) as conflict:
        upsert_wan_service(
            {"name": "Stale save"},
            service_id,
            tenant_id="tenant-default",
            expected_version=1,
        )
    assert conflict.value.actual_version == 2

    # A multi-site service is hidden as a complete unit from a one-site scope.
    assert get_wan_service(service_id, tenant_id="tenant-default", site_ids=("wan-service-site-a",)) is None
    scoped_list = list_wan_services(tenant_id="tenant-default", site_ids=("wan-service-site-a",))
    assert scoped_list["total"] == 0
    assert scoped_list["summary"]["path_unknown_services"] == 0
    assert get_wan_service(
        service_id,
        tenant_id="tenant-default",
        site_ids=("wan-service-site-a", "wan-service-site-b"),
    ) is None
    with pytest.raises(WanServiceScopeError):
        upsert_wan_service(
            {"description": "out of scope"},
            service_id,
            tenant_id="tenant-default",
            site_ids=("wan-service-site-a",),
        )


def test_wan_service_rejects_invalid_ifindex_and_cross_tenant_circuit(isolated_db):
    conn = database.get_db_connection()
    try:
        _insert_site(conn, "wan-service-validation-site-a", "WAN-SVC-V-A", "WAN Validation Site A")
        _insert_site(conn, "wan-service-validation-site-b", "WAN-SVC-V-B", "WAN Validation Site B")
        _insert_site(conn, "wan-service-validation-site-z", "WAN-SVC-V-Z", "WAN Validation Site Z")
        _insert_device_interface(
            conn, "wan-service-validation-device", "wan-service-validation-interface",
            "wan-service-validation-site-a", 202,
        )
        _insert_circuit(
            conn, "wan-service-validation-circuit", "wan-service-validation-device",
            "wan-service-validation-interface", "wan-service-validation-site-a", 202,
        )
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """INSERT INTO wan_links (
                   id, link_name, site_id, site_name, device_id, interface_id, interface_name,
                   if_index, contracted_download_bps, contracted_upload_bps, created_at, updated_at,
                   tenant_id
               ) VALUES ('wan-service-other-tenant-circuit', 'Other Tenant', ?, ?, 'other-device',
                         'other-interface', 'Gi0/203', 203, 1000000, 1000000, ?, ?, 'tenant-other')""",
            ("wan-service-validation-site-a", "WAN Validation Site A", now, now),
        )
        conn.commit()
    finally:
        conn.close()

    payload = _payload(
        site_a="wan-service-validation-site-a",
        site_b="wan-service-validation-site-b",
        site_z="wan-service-validation-site-z",
        device_id="wan-service-validation-device",
        interface_id="wan-service-validation-interface",
        if_index=202,
        circuit_id="wan-service-validation-circuit",
    )
    created = upsert_wan_service(payload, tenant_id="tenant-default")
    bad_index = _payload(
        site_a="wan-service-validation-site-a",
        site_b="wan-service-validation-site-b",
        site_z="wan-service-validation-site-z",
        device_id="wan-service-validation-device",
        interface_id="wan-service-validation-interface",
        if_index=999,
        circuit_id="wan-service-validation-circuit",
    )
    with pytest.raises(ValueError, match="if_index does not match"):
        upsert_wan_service(
            bad_index,
            created["id"],
            tenant_id="tenant-default",
            expected_version=1,
        )

    with pytest.raises(ValueError, match="belongs to another tenant"):
        upsert_wan_service(
            {"members": [{"circuit_id": "wan-service-other-tenant-circuit"}]},
            created["id"],
            tenant_id="tenant-default",
            expected_version=1,
        )
