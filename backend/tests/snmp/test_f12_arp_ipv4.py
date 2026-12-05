from __future__ import annotations

import asyncio

import pytest

from services import snmp_service


IPV4_SUFFIX_7 = "7.1.4.192.0.2.17"
IPV4_SUFFIX_8 = "8.1.4.198.51.100.8"


def _walk_result(rows=(), *, status=None, complete=None, reason_code=""):
    return snmp_service.SnmpWalkResult(
        list(rows), status=status, complete=complete, reason_code=reason_code,
    )


def _install_rfc_walks(monkeypatch, rows_by_oid, *, if_names=(), if_descr=(), legacy_rows=None):
    walked = []
    completed = []

    async def fake_bulk_walk(_ip, _credentials, oid, *_args, **_kwargs):
        walked.append(oid)
        return rows_by_oid.get(oid, _walk_result())

    async def fake_complete_walk(_ip, _credentials, oid, *_args, **_kwargs):
        completed.append(oid)
        if oid == snmp_service.IF_NAME:
            return list(if_names)
        if oid == snmp_service.IF_DESCR:
            return list(if_descr)
        if legacy_rows is not None and oid in legacy_rows:
            return list(legacy_rows[oid])
        return []

    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk", fake_bulk_walk)
    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk_complete", fake_complete_walk)
    return walked, completed


def _rfc_rows(*, ipv4_rows=None, ipv6_rows=None):
    physical = []
    entry_types = []
    states = []
    for suffix, mac, entry_type, state in [*(ipv4_rows or []), *(ipv6_rows or [])]:
        physical.append((suffix, mac))
        entry_types.append((suffix, entry_type))
        states.append((suffix, state))
    return {
        snmp_service.IP_NET_TO_PHYSICAL_PHYS_ADDRESS: _walk_result(physical),
        snmp_service.IP_NET_TO_PHYSICAL_TYPE: _walk_result(entry_types),
        snmp_service.IP_NET_TO_PHYSICAL_STATE: _walk_result(states),
    }


def test_arp_prefers_rfc4293_ipv4_and_keeps_if_index_with_per_index_descr_fallback(monkeypatch):
    walks, completed = _install_rfc_walks(
        monkeypatch,
        _rfc_rows(ipv4_rows=[
            (IPV4_SUFFIX_7, bytes.fromhex("001122334455"), 3, 1),
            (IPV4_SUFFIX_8, bytes.fromhex("aabbccddeeff"), 4, 2),
        ]),
        if_names=[("7", b"GigabitEthernet0/7")],
        if_descr=[("8", b"Ethernet0/8")],
        legacy_rows={
            snmp_service.IP_NET_TO_MEDIA_PHYS_ADDRESS: [("1.192.0.2.17", b"legacy")],
            snmp_service.IP_NET_TO_MEDIA_TYPE: [("1.192.0.2.17", 3)],
        },
    )

    result = asyncio.run(snmp_service.collect_arp_table("192.0.2.10", "fixture"))

    assert set(walks) == {
        snmp_service.IP_NET_TO_PHYSICAL_PHYS_ADDRESS,
        snmp_service.IP_NET_TO_PHYSICAL_TYPE,
        snmp_service.IP_NET_TO_PHYSICAL_STATE,
    }
    assert completed == [snmp_service.IF_NAME, snmp_service.IF_DESCR]
    assert result == [
        {
            "ip_address": "198.51.100.8",
            "mac_address": "aa:bb:cc:dd:ee:ff",
            "interface": "Ethernet0/8",
            "if_index": 8,
            "type": "static",
        },
        {
            "ip_address": "192.0.2.17",
            "mac_address": "00:11:22:33:44:55",
            "interface": "GigabitEthernet0/7",
            "if_index": 7,
            "type": "dynamic",
        },
    ]


def test_arp_falls_back_to_legacy_only_when_all_rfc4293_columns_are_explicitly_unsupported(monkeypatch):
    unsupported = {
        oid: _walk_result(status="unsupported", complete=False, reason_code="unsupportedoid")
        for oid in (
            snmp_service.IP_NET_TO_PHYSICAL_PHYS_ADDRESS,
            snmp_service.IP_NET_TO_PHYSICAL_TYPE,
            snmp_service.IP_NET_TO_PHYSICAL_STATE,
        )
    }
    legacy = {
        snmp_service.IP_NET_TO_MEDIA_PHYS_ADDRESS: [
            ("1.192.0.2.17", bytes.fromhex("001122334455")),
        ],
        snmp_service.IP_NET_TO_MEDIA_TYPE: [("1.192.0.2.17", 3)],
    }
    walks, completed = _install_rfc_walks(
        monkeypatch, unsupported,
        if_names=[("1", b"GigabitEthernet0/1")],
        legacy_rows=legacy,
    )

    result = asyncio.run(snmp_service.collect_arp_table("192.0.2.10", "fixture"))

    assert set(walks) == set(unsupported)
    assert snmp_service.IP_NET_TO_MEDIA_PHYS_ADDRESS in completed
    assert snmp_service.IP_NET_TO_MEDIA_TYPE in completed
    assert result == [{
        "ip_address": "192.0.2.17",
        "mac_address": "00:11:22:33:44:55",
        "interface": "GigabitEthernet0/1",
        "if_index": 1,
        "type": "dynamic",
    }]


@pytest.mark.parametrize("status", ["timeout", "access_denied", "invalid_response"])
def test_arp_does_not_fall_back_to_legacy_on_ambiguous_rfc4293_failure(monkeypatch, status):
    failed = {
        oid: _walk_result(status=status, complete=False, reason_code=status)
        for oid in (
            snmp_service.IP_NET_TO_PHYSICAL_PHYS_ADDRESS,
            snmp_service.IP_NET_TO_PHYSICAL_TYPE,
            snmp_service.IP_NET_TO_PHYSICAL_STATE,
        )
    }
    walks, completed = _install_rfc_walks(monkeypatch, failed)

    with pytest.raises(RuntimeError, match="ipNetToPhysical"):
        asyncio.run(snmp_service.collect_arp_table("192.0.2.10", "fixture"))

    assert set(walks) == set(failed)
    assert not any(oid in completed for oid in (
        snmp_service.IP_NET_TO_MEDIA_PHYS_ADDRESS,
        snmp_service.IP_NET_TO_MEDIA_TYPE,
    ))


def test_arp_fails_closed_when_both_complete_rfc4293_and_legacy_tables_are_empty(monkeypatch):
    empty = {
        oid: _walk_result(status="complete_empty", complete=True)
        for oid in (
            snmp_service.IP_NET_TO_PHYSICAL_PHYS_ADDRESS,
            snmp_service.IP_NET_TO_PHYSICAL_TYPE,
            snmp_service.IP_NET_TO_PHYSICAL_STATE,
        )
    }
    walks, completed = _install_rfc_walks(monkeypatch, empty)

    with pytest.raises(RuntimeError, match="empty walk; table capability is unverified"):
        asyncio.run(snmp_service.collect_arp_table("192.0.2.10", "fixture"))

    assert set(walks) == set(empty)
    assert snmp_service.IP_NET_TO_MEDIA_PHYS_ADDRESS in completed
    assert snmp_service.IP_NET_TO_MEDIA_TYPE in completed


def test_arp_uses_complete_legacy_table_when_rfc4293_is_complete_empty(monkeypatch):
    empty = {
        oid: _walk_result(status="complete_empty", complete=True)
        for oid in (
            snmp_service.IP_NET_TO_PHYSICAL_PHYS_ADDRESS,
            snmp_service.IP_NET_TO_PHYSICAL_TYPE,
            snmp_service.IP_NET_TO_PHYSICAL_STATE,
        )
    }
    legacy = {
        snmp_service.IP_NET_TO_MEDIA_PHYS_ADDRESS: [
            ("1.172.16.10.100", bytes.fromhex("1ac2e7971006")),
        ],
        snmp_service.IP_NET_TO_MEDIA_TYPE: [("1.172.16.10.100", 3)],
    }
    walks, completed = _install_rfc_walks(
        monkeypatch, empty,
        if_names=[("1", b"GigabitEthernet1/0/2")],
        legacy_rows=legacy,
    )

    result = asyncio.run(snmp_service.collect_arp_table("192.0.2.10", "fixture"))

    assert set(walks) == set(empty)
    assert snmp_service.IP_NET_TO_MEDIA_PHYS_ADDRESS in completed
    assert snmp_service.IP_NET_TO_MEDIA_TYPE in completed
    assert result == [{
        "ip_address": "172.16.10.100",
        "mac_address": "1a:c2:e7:97:10:06",
        "interface": "GigabitEthernet1/0/2",
        "if_index": 1,
        "type": "dynamic",
    }]


def test_arp_filters_ipv6_rows_without_using_legacy_arp(monkeypatch):
    walks, completed = _install_rfc_walks(
        monkeypatch,
        _rfc_rows(ipv6_rows=[
            ("7.2.16." + ".".join(str(part) for part in bytes.fromhex("20010db8000000000000000000000001")),
             bytes.fromhex("001122334455"), 3, 1),
        ]),
        if_names=[("7", b"GigabitEthernet0/7")],
    )

    result = asyncio.run(snmp_service.collect_arp_table("192.0.2.10", "fixture"))

    assert result == []
    assert set(walks) == {
        snmp_service.IP_NET_TO_PHYSICAL_PHYS_ADDRESS,
        snmp_service.IP_NET_TO_PHYSICAL_TYPE,
        snmp_service.IP_NET_TO_PHYSICAL_STATE,
    }
    assert snmp_service.IP_NET_TO_MEDIA_PHYS_ADDRESS not in completed
