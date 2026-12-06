from __future__ import annotations

import asyncio

import pytest

from services import snmp_service as snmp


def _minimal_interface_config(**overrides):
    config = dict(snmp.DEFAULT_INTERFACE_CONFIG)
    for key in config:
        if key.endswith("_oid") and key not in {
            "if_name_oid",
            "if_admin_status_oid",
            "if_oper_status_oid",
        }:
            config[key] = ""
    config.update(overrides)
    return snmp.normalize_interface_config(config)


def test_full_interface_collector_accepts_v3_profile_and_forwards_context(monkeypatch):
    profile = {
        "version": "3",
        "username": "monitor-user",
        "auth_password": "auth-secret",
        "auth_protocol": "SHA",
        "priv_password": "privacy-secret",
        "priv_protocol": "AES",
        "context_name": "tenant-a",
        "security_level": "authPriv",
    }
    config = _minimal_interface_config(
        if_hc_in_octets_oid=snmp.IF_HC_IN,
        if_hc_out_octets_oid=snmp.IF_HC_OUT,
        sys_uptime_oid=snmp.SYS_UPTIME,
    )
    calls = []

    async def fake_bulk(_ip, community, oid, _port, *, version):
        calls.append(("bulk", oid, community, version))
        if oid == config["if_name_oid"]:
            return [("7", "Ethernet7")]
        if oid == config["if_oper_status_oid"]:
            return [("7", "1")]
        if oid == config["if_admin_status_oid"]:
            return [("7", "3")]
        return []

    async def fake_typed(_ip, community, oid, _port, *, version):
        calls.append(("typed", oid, community, version))
        if oid in {config["if_hc_in_octets_oid"], config["if_hc_out_octets_oid"]}:
            return [("7", snmp.SnmpTypedValue(0, "counter", 64))]
        return []

    async def fake_get(ip, community, oid, port, version):
        calls.append(("get", oid, community, version))
        return "100"

    monkeypatch.setattr(snmp, "_snmp_bulk_walk", fake_bulk)
    monkeypatch.setattr(snmp, "_snmp_bulk_walk_typed", fake_typed)
    monkeypatch.setattr(snmp, "_snmp_get_versioned", fake_get)
    result = asyncio.run(
        snmp.collect_interface_data(
            "192.0.2.181",
            profile,
            1161,
            config,
            version="v3",
        )
    )

    assert result
    assert calls
    assert {call[0] for call in calls} == {"bulk", "typed", "get"}
    assert all(call[2] is profile and call[3] == "3" for call in calls)


def test_complete_interface_cache_is_separated_by_protocol_version(monkeypatch):
    config = _minimal_interface_config(if_descr_oid="")
    calls = []

    async def empty_walk(_ip, _community, oid, _port, *, version="2c"):
        calls.append((oid, version))
        return []

    monkeypatch.setattr(snmp, "_snmp_bulk_walk", empty_walk)
    ip = "192.0.2.182"
    for version in ("v1", "v2c"):
        asyncio.run(
            snmp.collect_interface_data(
                ip,
                "public",
                interface_config=config,
                version=version,
            )
        )

    assert calls
    assert {version for _, version in calls} == {"1", "2c"}


def test_detailed_interface_wrapper_forwards_v3_profile_and_version(monkeypatch):
    profile = {"version": "3", "username": "monitor-user", "context_name": "tenant-b"}
    config = _minimal_interface_config()
    received = []

    async def fake_collect(ip, community, port, interface_config, *, template_only, version):
        received.append((ip, community, port, interface_config, template_only, version))
        return snmp.SnmpInterfaceResult(
            [{
                "name": "Ethernet7",
                "status": "unknown",
                "oper_status_code": 4,
                "oper_status_quality": "observed",
                "counter_width": 64,
                "in_octets": 0,
                "out_octets": 0,
            }],
            collection_status="success",
        )

    monkeypatch.setattr(snmp, "collect_interface_data", fake_collect)
    result = asyncio.run(
        snmp.collect_interface_data_detailed(
            "192.0.2.183",
            profile,
            1161,
            config,
            version="3",
        )
    )

    assert result["status"] == "success"
    assert received == [("192.0.2.183", profile, 1161, config, False, "3")]


def test_unknown_snmp_version_is_rejected_instead_of_defaulting_to_v2c():
    with pytest.raises(ValueError, match="version"):
        snmp._build_versioned_snmp_client("192.0.2.184", "public", 161, "v7")


def test_unknown_interface_version_fails_before_any_walk(monkeypatch):
    calls = []

    async def unexpected_walk(*args, **kwargs):
        calls.append((args, kwargs))
        return []

    monkeypatch.setattr(snmp, "_snmp_bulk_walk", unexpected_walk)
    with pytest.raises(ValueError, match="version"):
        asyncio.run(
            snmp.collect_interface_data(
                "192.0.2.188",
                "public",
                interface_config=_minimal_interface_config(),
                version="v7",
            )
        )
    assert calls == []


def test_device_transport_rejects_unknown_configured_or_requested_version():
    from fastapi import HTTPException
    from api.devices import _snmp_request_transport

    with pytest.raises(HTTPException, match="unsupported"):
        _snmp_request_transport({"version": "v7", "configured": True, "community": "public"})
    with pytest.raises(HTTPException, match="unsupported"):
        _snmp_request_transport({"version": "2c", "community": "public"}, requested_version="v7")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (1, "up"),
        (2, "down"),
        (3, "testing"),
        (4, "unknown"),
        (5, "dormant"),
        (6, "notPresent"),
        (7, "lowerLayerDown"),
        ("dormant", "dormant"),
        ("LOWERLAYERDOWN", "lowerLayerDown"),
        (99, "unknown"),
    ],
)
def test_if_oper_status_preserves_all_standard_states(raw, expected):
    assert snmp._interface_status_from_if_mib(raw) == expected


@pytest.mark.parametrize(("raw", "expected"), [(1, "up"), (2, "down"), (3, "testing"), (4, "unknown")])
def test_if_admin_status_is_mapped_independently(raw, expected):
    assert snmp._interface_admin_status_from_if_mib(raw) == expected


def test_interface_projection_preserves_oper_and_admin_as_independent_states(monkeypatch):
    from services import interface_collection_service as interface_service

    class Cursor:
        def fetchall(self):
            return []

    class Connection:
        def __init__(self):
            self.calls = []

        def execute(self, statement, params=()):
            self.calls.append((statement, params))
            return Cursor()

        def commit(self):
            pass

        def close(self):
            pass

    connection = Connection()
    monkeypatch.setattr(interface_service, "get_db_connection", lambda: connection)

    updated = interface_service._upsert_snmp_interfaces(
        {"id": "f07-device"},
        [
            {"name": "GigabitEthernet1/0/1", "status": "up"},
            {"name": "GigabitEthernet1/0/2", "admin_status": "testing", "status": "down"},
            {"name": "GigabitEthernet1/0/3", "admin_status": "up", "status": "unknown"},
        ],
    )

    inserts = [params for statement, params in connection.calls if "INSERT INTO interfaces" in statement]
    assert updated == 3
    assert [(params[6], params[7]) for params in inserts] == [
        ("unknown", "up"),
        ("testing", "down"),
        ("up", "unknown"),
    ]
    assert interface_service._normalize_status("dormant") == "dormant"
    assert interface_service._normalize_status("notPresent") == "notPresent"
    assert interface_service._normalize_status("lowerLayerDown") == "lowerLayerDown"


def test_status_snapshot_keeps_raw_codes_and_admin_oper_states_independent(monkeypatch):
    async def fake_complete(_ip, _community, oid, _port, *, timeout, version):
        del timeout
        assert version == "3"
        if oid == snmp.IF_NAME:
            return [("7", "Ethernet7")]
        if oid == snmp.IF_ADMIN_STATUS:
            return [("7", "3")]
        if oid == snmp.IF_OPER_STATUS:
            return [("7", "5")]
        return []

    monkeypatch.setattr(snmp, "_snmp_bulk_walk_complete", fake_complete)
    result = asyncio.run(
        snmp.collect_interface_status_data(
            "192.0.2.185",
            {"version": "3", "username": "monitor-user", "context_name": "tenant-c"},
            version="3",
        )
    )

    assert result[0]["admin_status"] == "testing"
    assert result[0]["status"] == "dormant"
    assert result[0]["admin_status_code"] == 3
    assert result[0]["oper_status_code"] == 5
    assert result[0]["admin_status_quality"] == "observed"
    assert result[0]["oper_status_quality"] == "observed"
    assert result[0]["speed_mbps"] is None
    assert result[0]["speed_quality"] == "not_collected"


def test_periodic_interface_status_path_passes_v3_profile_and_context(monkeypatch):
    from services import interface_collection_service as interface_service

    credentials = {
        "snmp": {
            "configured": True,
            "version": "v3",
            "username": "poller",
            "auth_password": "auth-secret",
            "auth_protocol": "SHA",
            "priv_password": "privacy-secret",
            "priv_protocol": "AES",
            "context_name": "tenant-d",
            "security_level": "authPriv",
            "server": "192.0.2.191",
            "port": 1161,
        }
    }
    received = []

    monkeypatch.setattr("services.vault_service.resolve_collector_credentials", lambda _device: credentials)
    monkeypatch.setattr(interface_service, "_run_async", lambda coroutine: asyncio.run(coroutine))

    async def fake_status(ip, community, port, *, version, timeout):
        received.append((ip, community, port, version, timeout))
        return [{"name": "Ethernet7", "if_index": 7, "status": "up", "admin_status": "up"}]

    monkeypatch.setattr(snmp, "collect_interface_status_data", fake_status)
    result = interface_service._collect_snmp_interfaces({"id": "v3-poll", "ip_address": "192.0.2.190"})

    assert result and result[0]["name"] == "Ethernet7"
    assert received[0][0] == "192.0.2.191"
    assert received[0][1]["context_name"] == "tenant-d"
    assert received[0][2:4] == (1161, "v3")


def test_interface_domain_collection_passes_v3_profile_to_status_and_ip_mib(monkeypatch):
    from services import interface_collection_service as interface_service

    credentials = {
        "snmp": {
            "configured": True,
            "version": "3",
            "username": "collector",
            "auth_password": "auth-secret",
            "auth_protocol": "SHA",
            "priv_password": "privacy-secret",
            "priv_protocol": "AES",
            "context_name": "tenant-f",
            "security_level": "authPriv",
            "port": 1163,
        }
    }
    received = []
    monkeypatch.setattr("services.vault_service.resolve_collector_credentials", lambda _device: credentials)
    monkeypatch.setattr(interface_service, "_run_async", lambda coroutine: asyncio.run(coroutine))

    async def fake_status(ip, community, port, *, version, timeout):
        received.append(("status", ip, community, port, version))
        return [{"name": "Ethernet7", "if_index": 7, "status": "up", "admin_status": "up"}]

    async def fake_addresses(ip, community, indexes, port, *, version, timeout):
        received.append(("ip", ip, community, port, version))
        assert indexes == {7: "Ethernet7"}
        return [{"interface": "Ethernet7", "ip_address": "192.0.2.193"}]

    monkeypatch.setattr(snmp, "collect_interface_status_data", fake_status)
    monkeypatch.setattr(snmp, "collect_interface_ip_addresses", fake_addresses)
    result = interface_service._collect_snmp_interface_domains(
        {"id": "v3-domains", "ip_address": "192.0.2.193", "snmp_collection_enabled": True},
        collect_interfaces=True,
        collect_vlans=False,
    )

    assert result["complete"]["interface_status"] is True
    assert result["complete"]["interface_addresses"] is True
    assert [entry[0] for entry in received] == ["status", "ip"]
    assert all(entry[1] == "192.0.2.193" and entry[2]["context_name"] == "tenant-f" for entry in received)
    assert all(entry[3:] == (1163, "3") for entry in received)


def test_on_demand_interface_inventory_passes_v3_profile_and_context(monkeypatch):
    from services import interface_collection_service as interface_service

    device = {"id": "v3-inventory", "hostname": "edge-v3", "ip_address": "192.0.2.192"}
    credentials = {
        "snmp": {
            "configured": True,
            "version": "3",
            "username": "inventory",
            "auth_password": "auth-secret",
            "auth_protocol": "SHA",
            "priv_password": "privacy-secret",
            "priv_protocol": "AES",
            "context_name": "tenant-e",
            "security_level": "authPriv",
            "port": 1162,
        }
    }
    received = []
    monkeypatch.setattr(interface_service, "_load_device", lambda _device_id: device)
    monkeypatch.setattr("services.vault_service.resolve_collector_credentials", lambda _device: credentials)
    monkeypatch.setattr(interface_service, "_run_async", lambda coroutine: asyncio.run(coroutine))
    monkeypatch.setattr(interface_service, "_upsert_snmp_interfaces", lambda _device, rows: len(rows))

    async def fake_inventory(ip, community, port, *, version):
        received.append((ip, community, port, version))
        return snmp.SnmpInterfaceResult(
            [{"name": "GigabitEthernet0/0", "if_index": 42}],
            collection_status="success",
            expected_interface_count=1,
            observed_interface_count=1,
        )

    monkeypatch.setattr(snmp, "collect_interface_inventory", fake_inventory)
    result = interface_service.refresh_snmp_interface_inventory("v3-inventory")

    assert result["interface_count"] == 1
    assert result["coverage_status"] == "verified"
    assert received[0][0] == "192.0.2.192"
    assert received[0][1]["context_name"] == "tenant-e"
    assert received[0][2:] == (1162, "3")


def test_missing_optional_metrics_are_null_but_observed_zero_is_preserved(monkeypatch):
    config = _minimal_interface_config(
        if_speed_oid=snmp.IF_SPEED,
        if_in_errors_oid=snmp.IF_IN_ERRORS,
    )

    async def fake_bulk(_ip, _community, oid, _port, **_kwargs):
        if oid == config["if_name_oid"]:
            return [("7", "Ethernet7")]
        if oid == config["if_oper_status_oid"]:
            return [("7", "1")]
        if oid in {config["if_speed_oid"], config["if_in_errors_oid"]}:
            return [("7", "0")]
        return []

    monkeypatch.setattr(snmp, "_snmp_bulk_walk", fake_bulk)
    result = asyncio.run(
        snmp.collect_interface_data(
            "192.0.2.186",
            "public",
            interface_config=config,
        )
    )
    item = result[0]

    assert item["speed_mbps"] == 0
    assert item["in_errors"] == 0
    assert item["status"] == "up"
    assert item["admin_status"] == "unknown"
    assert item["admin_status_code"] is None
    assert item["admin_status_quality"] == "not_collected"
    assert item["out_errors"] is None
    assert item["frame_too_long_errors"] is None
    assert item["in_packets_total"] is None
    assert item["metric_quality"]["speed_mbps"] == "observed"
    assert item["metric_quality"]["in_errors"] == "observed"
    assert item["metric_quality"]["out_errors"] == "not_collected"


@pytest.mark.parametrize(
    ("packet_fields", "expected_total", "expected_quality"),
    [
        (
            {
                "if_hc_in_ucast_pkts_oid": snmp.IF_HC_IN_UCAST,
                "if_hc_in_multicast_pkts_oid": snmp.IF_HC_IN_MULTICAST,
                "if_hc_in_broadcast_pkts_oid": snmp.IF_HC_IN_BROADCAST,
                "if_hc_out_ucast_pkts_oid": snmp.IF_HC_OUT_UCAST,
                "if_hc_out_multicast_pkts_oid": snmp.IF_HC_OUT_MULTICAST,
                "if_hc_out_broadcast_pkts_oid": snmp.IF_HC_OUT_BROADCAST,
            },
            0,
            "complete",
        ),
        (
            {
                "if_hc_in_ucast_pkts_oid": snmp.IF_HC_IN_UCAST,
                "if_hc_out_ucast_pkts_oid": snmp.IF_HC_OUT_UCAST,
            },
            None,
            "partial_unicast_only",
        ),
    ],
)
def test_packet_totals_require_all_three_components(
    monkeypatch, packet_fields, expected_total, expected_quality,
):
    config = _minimal_interface_config(**packet_fields)
    configured_packet_oids = set(packet_fields.values())

    async def fake_bulk(_ip, _community, oid, _port, **_kwargs):
        if oid == config["if_name_oid"]:
            return [("7", "Ethernet7")]
        if oid == config["if_oper_status_oid"]:
            return [("7", "1")]
        if oid == config["if_admin_status_oid"]:
            return [("7", "1")]
        return []

    async def fake_typed(_ip, _community, oid, _port, **_kwargs):
        if oid in configured_packet_oids:
            return [("7", snmp.SnmpTypedValue(0, "counter", 64))]
        return []

    monkeypatch.setattr(snmp, "_snmp_bulk_walk", fake_bulk)
    monkeypatch.setattr(snmp, "_snmp_bulk_walk_typed", fake_typed)
    result = asyncio.run(
        snmp.collect_interface_data(
            "192.0.2.189" if expected_quality == "complete" else "192.0.2.190",
            "public",
            interface_config=config,
        )
    )
    item = result[0]

    assert item["in_packets_total"] == expected_total
    assert item["out_packets_total"] == expected_total
    assert item["in_packet_counter_quality"] == expected_quality
    assert item["out_packet_counter_quality"] == expected_quality


def test_disabled_interface_profile_does_not_start_walks(monkeypatch):
    calls = []

    async def unexpected_walk(*args, **kwargs):
        calls.append((args, kwargs))
        return []

    monkeypatch.setattr(snmp, "_snmp_bulk_walk", unexpected_walk)
    monkeypatch.setattr(snmp, "_snmp_bulk_walk_typed", unexpected_walk)
    monkeypatch.setattr(snmp, "_snmp_get", unexpected_walk)
    disabled = {"enabled": False}

    data = asyncio.run(
        snmp.collect_interface_data("192.0.2.187", "public", interface_config=disabled)
    )
    inventory = asyncio.run(
        snmp.collect_interface_inventory("192.0.2.187", "public", interface_config=disabled)
    )
    health = asyncio.run(
        snmp.collect_interface_health("192.0.2.187", "public", interface_config=disabled)
    )

    assert data.collection_status == "disabled"
    assert inventory.collection_status == "disabled"
    assert health.collection_status == "disabled"
    assert calls == []
