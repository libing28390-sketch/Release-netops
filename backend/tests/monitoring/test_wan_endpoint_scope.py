from __future__ import annotations

import pytest

from services.rack_scope_service import RackScope


def _seed_two_site_inventory():
    from database import get_db_connection

    conn = get_db_connection()
    try:
        conn.execute("INSERT INTO tenants (id, name) VALUES (?, ?)", ("tenant-endpoint-scope", "Endpoint Scope"))
        conn.executemany(
            "INSERT INTO sites (id, site_code, site_name, tenant_id) VALUES (?, ?, ?, ?)",
            [
                ("site-endpoint-a", "EA", "Endpoint A", "tenant-endpoint-scope"),
                ("site-endpoint-z", "EZ", "Endpoint Z", "tenant-endpoint-scope"),
            ],
        )
        conn.executemany(
            "INSERT INTO devices (id, hostname, site_id, site, tenant_id, role, device_category, device_group_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("device-endpoint-a", "edge-a", "site-endpoint-a", "site-endpoint-a", "tenant-endpoint-scope", "edge", "network", "wan-group"),
                ("device-endpoint-z", "edge-z", "site-endpoint-z", "site-endpoint-z", "tenant-endpoint-scope", "pe", "network", "wan-group"),
                ("device-unrelated", "edge-x", "site-endpoint-z", "site-endpoint-z", "tenant-endpoint-scope", "edge", "network", "other-group"),
            ],
        )
        conn.executemany(
            "INSERT INTO interfaces (id, device_id, interface_name, if_index, speed) VALUES (?, ?, ?, ?, ?)",
            [
                ("interface-endpoint-a", "device-endpoint-a", "Ethernet0/0", 1, 1_000_000_000),
                ("interface-endpoint-z", "device-endpoint-z", "Ethernet0/1", 2, 1_000_000_000),
                ("interface-unrelated", "device-unrelated", "Ethernet0/2", 3, 1_000_000_000),
            ],
        )
        conn.commit()
    finally:
        conn.close()


def _payload():
    return {
        "link_name": "Scoped A-Z circuit",
        "site_id": "site-endpoint-a",
        "contracted_download_mbps": 200,
        "contracted_upload_mbps": 100,
        "provider": "Test ISP",
        "endpoints": [
            {
                "side": "A", "endpoint_type": "managed", "site_id": "site-endpoint-a",
                "device_id": "device-endpoint-a", "interface_id": "interface-endpoint-a",
                "counter_orientation": "normal", "measurement_scope": "dedicated",
            },
            {
                "side": "Z", "endpoint_type": "managed", "site_id": "site-endpoint-z",
                "device_id": "device-endpoint-z", "interface_id": "interface-endpoint-z",
                "counter_orientation": "normal", "measurement_scope": "shared_interface",
            },
        ],
    }


def test_write_scope_checks_both_managed_endpoints_on_create_and_replace(isolated_db):
    _seed_two_site_inventory()
    from services.wan_circuit_service import replace_wan_circuit_endpoints, save_wan_circuit

    site_a_only = (
        RackScope(tenant_id="tenant-endpoint-scope", site_ids=("site-endpoint-a",), device_group_ids=()),
    )
    payload = _payload()
    with pytest.raises(ValueError, match="Z endpoint device is outside the allowed resource scope"):
        save_wan_circuit(
            payload,
            tenant_id="tenant-endpoint-scope",
            actor_id="operator",
            allowed_device_scopes=site_a_only,
        )

    allowed_by_group = (
        RackScope(tenant_id="tenant-endpoint-scope", site_ids=(), device_group_ids=("wan-group",)),
    )
    created = save_wan_circuit(
        payload,
        tenant_id="tenant-endpoint-scope",
        actor_id="operator",
        allowed_device_scopes=allowed_by_group,
    )
    assert {endpoint["device_id"] for endpoint in created["endpoints"]} == {
        "device-endpoint-a", "device-endpoint-z",
    }

    with pytest.raises(ValueError, match="Z endpoint device is outside the allowed resource scope"):
        replace_wan_circuit_endpoints(
            created["id"],
            _payload()["endpoints"],
            expected_version=created["configuration_version"],
            tenant_id="tenant-endpoint-scope",
            actor_id="operator",
            allowed_device_scopes=site_a_only,
        )


def test_top_level_site_must_match_the_actual_a_endpoint_site(isolated_db):
    _seed_two_site_inventory()
    from services.wan_circuit_service import save_wan_circuit

    payload = _payload()
    payload["site_id"] = "site-endpoint-z"
    with pytest.raises(ValueError, match="must match the actual A endpoint site"):
        save_wan_circuit(payload, tenant_id="tenant-endpoint-scope", actor_id="operator")


def test_unmanaged_endpoint_site_requires_direct_site_visibility(isolated_db):
    _seed_two_site_inventory()
    from services.wan_circuit_service import save_wan_circuit

    payload = _payload()
    payload["endpoints"][1] = {
        "side": "Z", "endpoint_type": "unmanaged", "site_id": "site-endpoint-z",
        "endpoint_name": "Provider PE", "measurement_scope": "shared_interface",
    }
    site_a_only = (
        RackScope(tenant_id="tenant-endpoint-scope", site_ids=("site-endpoint-a",), device_group_ids=()),
    )
    with pytest.raises(ValueError, match="Z endpoint site is outside the allowed resource scope"):
        save_wan_circuit(
            payload,
            tenant_id="tenant-endpoint-scope",
            actor_id="operator",
            allowed_device_scopes=site_a_only,
        )
