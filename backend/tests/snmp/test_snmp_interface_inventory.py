from __future__ import annotations

import asyncio

from services import snmp_service


def test_interface_inventory_reads_only_if_name_table(monkeypatch) -> None:
    calls = []

    async def fake_bulk_walk(ip, community, oid, port=161, *, version='2c', **_kwargs):
        assert version == '2c'
        calls.append((ip, community, oid, port))
        return [("17", "GigabitEthernet0/0"), ("18", "GigabitEthernet0/1")]

    async def fake_get_versioned(*_args, **_kwargs):
        return None  # ifNumber.0 unsupported in this fixture; must not block the walk above

    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk", fake_bulk_walk)
    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get_versioned)

    result = asyncio.run(snmp_service.collect_interface_inventory("192.0.2.5", "read-only-test", 1161))

    assert result == [
        {"name": "GigabitEthernet0/0", "if_index": 17, "status": "unknown", "admin_status": "unknown", "description": ""},
        {"name": "GigabitEthernet0/1", "if_index": 18, "status": "unknown", "admin_status": "unknown", "description": ""},
    ]
    assert calls == [("192.0.2.5", "read-only-test", snmp_service.IF_NAME, 1161)]
    assert result.expected_interface_count is None


def test_interface_inventory_falls_back_to_if_descr_and_drops_invalid_indexes(monkeypatch) -> None:
    calls = []

    async def fake_bulk_walk(ip, community, oid, port=161, *, version='2c', **_kwargs):
        assert version == '2c'
        calls.append(oid)
        if oid == snmp_service.IF_NAME:
            return []
        return [("0", "GigabitEthernet0/0"), ("21", "TenGigabitEthernet0/1")]

    async def fake_get_versioned(*_args, **_kwargs):
        return None

    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk", fake_bulk_walk)
    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get_versioned)

    result = asyncio.run(snmp_service.collect_interface_inventory("192.0.2.5", "read-only-test"))

    assert result == [{"name": "TenGigabitEthernet0/1", "if_index": 21, "status": "unknown", "admin_status": "unknown", "description": ""}]
    assert calls == [snmp_service.IF_NAME, snmp_service.IF_DESCR]


def test_interface_inventory_does_not_try_if_descr_after_if_name_timeout(monkeypatch) -> None:
    calls = []

    async def timed_out_walk(ip, community, oid, port=161, *, version='2c', **_kwargs):
        calls.append(oid)
        return snmp_service.SnmpWalkResult(
            [], status="timeout", complete=False, reason_code="timeout", oid=oid,
        )

    async def fake_get_versioned(*_args, **_kwargs):
        return None

    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk", timed_out_walk)
    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get_versioned)

    result = asyncio.run(snmp_service.collect_interface_inventory("192.0.2.6", "read-only-test"))

    assert result.collection_status == "timeout"
    assert result.required_incomplete_oids == [snmp_service.IF_NAME]
    assert calls == [snmp_service.IF_NAME]


def test_interface_last_change_zero_does_not_infer_uptime_as_stable_duration(monkeypatch) -> None:
    async def fake_bulk_walk(_ip, _community, oid, _port=161, **_kwargs):
        if oid == snmp_service.IF_NAME:
            return [("17", "GigabitEthernet0/0")]
        if oid == snmp_service.IF_OPER_STATUS:
            return [("17", "1")]
        if oid == snmp_service.IF_ADMIN_STATUS:
            return [("17", "1")]
        if oid == snmp_service.IF_LAST_CHANGE:
            return [("17", "0")]
        return []

    async def fake_typed_walk(_ip, _community, _oid, _port=161, **_kwargs):
        return []

    async def fake_get(_ip, _community, oid, _port=161, _version="2c"):
        assert oid == snmp_service.SYS_UPTIME
        return "10000"

    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk", fake_bulk_walk)
    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk_typed", fake_typed_walk)
    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get)

    result = asyncio.run(
        snmp_service.collect_interface_data("192.0.2.241", "read-only-test")
    )

    assert len(result) == 1
    assert result[0].get("last_change_secs") is None
