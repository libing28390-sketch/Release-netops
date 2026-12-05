from __future__ import annotations

import pytest

from database import get_db_connection
from services.rack_scope_service import RackScope
from services.wan_link_service import list_wan_link_options


def test_interface_options_use_only_unique_mapped_local_vrf(monkeypatch):
    from services import ipam_service, wan_link_service

    interfaces = [
        {"device_id": "a", "interface_name": "GE1/0/1"},
        {"device_id": "a", "interface_name": "GE1/0/2"},
    ]
    mapped = {"device_id": "a", "context_type": "vrf", "mapped_vrf_id": "cmdb-prod", "local_context_key": "branch-prod"}

    def observations(conn, *, device_ids):
        assert device_ids == ["a"]
        return [
            {**mapped, "interface_name": "GigabitEthernet1/0/1"},
            {**mapped, "interface_name": "GE1/0/2"},
            {**mapped, "interface_name": "GE1/0/2", "mapped_vrf_id": None},
        ]

    monkeypatch.setattr(ipam_service, "_current_cmdb_interface_ip_observations", observations)
    wan_link_service._add_interface_vrf_options(None, interfaces)
    assert interfaces[0]["vrf_name"] == "branch-prod"
    assert interfaces[0]["vrf_id"] == "cmdb-prod"
    assert "vrf_name" not in interfaces[1]


def _seed_options_inventory() -> None:
    conn = get_db_connection()
    try:
        conn.execute("INSERT INTO tenants (id, name) VALUES (?, ?)", ("wan-opt-a", "WAN Options A"))
        conn.execute("INSERT INTO tenants (id, name) VALUES (?, ?)", ("wan-opt-b", "WAN Options B"))
        conn.execute(
            "INSERT INTO sites (id, site_code, site_name, tenant_id) VALUES (?, ?, ?, ?)",
            ("wan-opt-site-a", "WOPT-A", "Shared Site", "wan-opt-a"),
        )
        conn.execute(
            "INSERT INTO sites (id, site_code, site_name, tenant_id) VALUES (?, ?, ?, ?)",
            ("wan-opt-site-b", "WOPT-B", "Shared Site", "wan-opt-b"),
        )
        devices = [
            ("wan-opt-edge", "edge-a", "192.0.2.10", "wan-opt-site-a", "wan-opt-site-a", "wan-opt-a", "group-a", "internet_edge", "router"),
            ("wan-opt-server", "server%edge", "192.0.2.11", "wan-opt-site-a", "wan-opt-site-a", "wan-opt-a", "group-a", "server", "server"),
            ("wan-opt-legacy-site", "legacy-site-device", "192.0.2.12", "Shared Site", "", "wan-opt-a", "group-b", "unknown", "server"),
            ("wan-opt-foreign", "foreign-edge", "192.0.2.13", "wan-opt-site-b", "wan-opt-site-b", "wan-opt-b", "group-a", "pe", "router"),
        ]
        conn.executemany(
            """INSERT INTO devices (
                   id, hostname, ip_address, site, site_id, tenant_id, device_group_id, role, device_category
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            devices,
        )
        interfaces = [
            ("wan-opt-if-1", "wan-opt-edge", "GigabitEthernet0/1", 7, 1_000_000_000, "up"),
            ("wan-opt-if-2", "wan-opt-edge", "Et0/2", 8, 1_000_000_000, "up"),
            ("wan-opt-if-invalid", "wan-opt-edge", "Loopback0", 0, 0, "up"),
        ]
        conn.executemany(
            """INSERT INTO interfaces (id, device_id, interface_name, if_index, speed, oper_status)
               VALUES (?, ?, ?, ?, ?, ?)""",
            interfaces,
        )
        conn.commit()
    finally:
        conn.close()


def test_segmented_site_and_device_modes_are_scoped_paginated_and_lazy(isolated_db):
    _seed_options_inventory()
    scope = RackScope(tenant_id="wan-opt-a", site_ids=("wan-opt-site-a",))

    sites = list_wan_link_options(
        tenant_id="wan-opt-a", mode="sites", device_scopes=(scope,),
    )
    first_page = list_wan_link_options(
        tenant_id="wan-opt-a", mode="devices", device_scopes=(scope,),
        service_type="dia", page=1, page_size=1,
    )
    second_page = list_wan_link_options(
        tenant_id="wan-opt-a", mode="devices", device_scopes=(scope,),
        service_type="dia", page=2, page_size=1,
    )

    assert [site["id"] for site in sites["sites"]] == ["wan-opt-site-a"]
    assert sites["devices"] == [] and sites["interfaces"] == []
    assert first_page["mode"] == second_page["mode"] == "devices"
    assert first_page["devices"][0]["id"] == "wan-opt-edge"
    assert first_page["devices"][0]["recommendation_reason"] == "service_role"
    assert first_page["devices"][0]["has_monitorable_interfaces"] is True
    assert first_page["interfaces"] == second_page["interfaces"] == []
    assert first_page["total"] == 2
    assert first_page["has_more"] is True
    assert second_page["has_more"] is False
    assert second_page["devices"][0]["id"] == "wan-opt-server"
    assert second_page["devices"][0]["has_monitorable_interfaces"] is False
    assert second_page["devices"][0]["recommendation_reason"] == "authorized_manual_selection"


def test_interfaces_mode_requires_visible_device_and_only_returns_its_valid_paged_ports(isolated_db):
    _seed_options_inventory()
    scope = RackScope(tenant_id="wan-opt-a", site_ids=("wan-opt-site-a",))

    page_one = list_wan_link_options(
        tenant_id="wan-opt-a", device_id="wan-opt-edge", mode="interfaces",
        device_scopes=(scope,), page=1, page_size=1,
    )
    page_two = list_wan_link_options(
        tenant_id="wan-opt-a", device_id="wan-opt-edge", mode="interfaces",
        device_scopes=(scope,), page=2, page_size=1,
    )

    assert page_one["device"]["id"] == "wan-opt-edge"
    assert page_one["total"] == 2
    assert page_one["has_more"] is True
    assert page_one["interfaces"][0]["id"] == "wan-opt-if-2"
    assert page_two["interfaces"][0]["id"] == "wan-opt-if-1"
    assert all(item["device_id"] == "wan-opt-edge" for item in page_one["interfaces"] + page_two["interfaces"])
    assert "wan-opt-if-invalid" not in {item["id"] for item in page_one["interfaces"] + page_two["interfaces"]}

    for keyword, expected_ids in [("gigabitethernet0/1", ["wan-opt-if-1"]), ("no-such-port", [])]:
        filtered = list_wan_link_options(
            tenant_id="wan-opt-a", device_id="wan-opt-edge", mode="interfaces",
            device_scopes=(scope,), keyword=keyword,
        )
        assert filtered["device"]["id"] == "wan-opt-edge"
        assert filtered["total"] == len(expected_ids)
        assert [port["id"] for port in filtered["interfaces"]] == expected_ids

    with pytest.raises(ValueError, match="device_id is required"):
        list_wan_link_options(tenant_id="wan-opt-a", mode="interfaces", device_scopes=(scope,))
    with pytest.raises(ValueError, match="outside the authorized scope"):
        list_wan_link_options(
            tenant_id="wan-opt-a", device_id="wan-opt-foreign", mode="interfaces",
            device_scopes=(scope,),
        )


def test_multiple_device_scopes_intersect_and_each_scope_keeps_its_site_or_group_semantics(isolated_db):
    _seed_options_inventory()
    scope_a = RackScope(tenant_id="wan-opt-a", site_ids=("wan-opt-site-a",))
    scope_b = RackScope(tenant_id="wan-opt-a", device_group_ids=("group-b",))

    both = list_wan_link_options(
        tenant_id="wan-opt-a", mode="devices", device_scopes=(scope_a, scope_b),
    )
    site_or_group = list_wan_link_options(
        tenant_id="wan-opt-a", mode="devices",
        device_scopes=(RackScope(
            tenant_id="wan-opt-a",
            site_ids=("wan-opt-site-a",),
            device_group_ids=("group-b",),
        ),),
        page_size=100,
    )

    assert both["devices"] == []
    assert {device["id"] for device in site_or_group["devices"]} == {
        "wan-opt-edge", "wan-opt-server", "wan-opt-legacy-site",
    }
    assert "wan-opt-foreign" not in {device["id"] for device in site_or_group["devices"]}


def test_keyword_wildcards_are_literal_and_foreign_same_name_sites_do_not_duplicate_options(isolated_db):
    _seed_options_inventory()
    scope = RackScope(tenant_id="wan-opt-a")

    wildcard = list_wan_link_options(
        tenant_id="wan-opt-a", mode="devices", device_scopes=(scope,), keyword="%",
    )
    sites = list_wan_link_options(
        tenant_id="wan-opt-a", mode="sites", device_scopes=(scope,),
    )

    assert [device["id"] for device in wildcard["devices"]] == ["wan-opt-server"]
    assert [site["id"] for site in sites["sites"]] == ["wan-opt-site-a"]


def test_legacy_mode_keeps_bulk_shape_and_does_not_hide_non_wan_roles(isolated_db):
    _seed_options_inventory()

    legacy = list_wan_link_options(tenant_id="wan-opt-a", site_ids=("wan-opt-site-a",))

    assert set(legacy) == {"devices", "interfaces", "sites"}
    assert {device["id"] for device in legacy["devices"]} == {
        "wan-opt-edge", "wan-opt-server",
    }
    assert {interface["id"] for interface in legacy["interfaces"]} == {
        "wan-opt-if-1", "wan-opt-if-2",
    }
