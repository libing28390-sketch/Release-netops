from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from puresnmp.exc import TooBig

from services import snmp_service


class _DatagramTransport:
    def __init__(self) -> None:
        self.close_calls = 0
        self.sent_packets: list[bytes] = []

    def sendto(self, packet: bytes) -> None:
        self.sent_packets.append(packet)

    def close(self) -> None:
        self.close_calls += 1

    def abort(self) -> None:
        self.close()


class _Loop:
    def __init__(self) -> None:
        self.protocols = []
        self.transports = []

    async def create_datagram_endpoint(self, factory, remote_addr):
        protocol = factory()
        transport = _DatagramTransport()
        protocol.connection_made(transport)
        self.protocols.append(protocol)
        self.transports.append(transport)
        return transport, protocol


class _Permit:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False


class _Limiter:
    def async_snmp(self, **_kwargs):
        return _Permit()


class _VarBind:
    def __init__(self, oid: str, value=1):
        self.oid = oid
        self.value = value


class EndOfMibView:
    pass


class NoSuchObject:
    pass


@pytest.mark.parametrize(
    ("response_size", "raises_too_big"),
    [(60 * 1024, False), (60 * 1024 + 1, True)],
)
def test_safe_udp_response_byte_cap_precedes_decoder_and_closes_transport(
    monkeypatch, response_size: int, raises_too_big: bool,
) -> None:
    response = b"x" * response_size
    loop = _Loop()

    async def receive(_protocol, _timeout):
        return response

    monkeypatch.setattr(snmp_service._SafeSNMPClientProtocol, "get_data", receive)

    call = snmp_service._safe_send_udp(
        SimpleNamespace(ip="192.0.2.95", port=161),
        b"request",
        loop=loop,
        retries=0,
    )
    if raises_too_big:
        with pytest.raises(TooBig):
            asyncio.run(call)
    else:
        assert asyncio.run(call) == response
    assert loop.transports[0].close_calls == 1


@pytest.mark.parametrize(
    "oids",
    [
        (
            "1.3.6.1.2.1.2",
            "1.3.6.1.2.1.10",
        ),  # numeric arc order differs from string order
        (
            "1.3.6.1.2.1.2",
            "1.3.6.1.2.1.10",
            "1.3.6.1.3.1",
        ),  # ordered exit from the requested subtree
    ],
)
def test_bulk_walk_accepts_numeric_order_and_ordered_subtree_exit(monkeypatch, oids):
    base_oid = "1.3.6.1.2"
    response_oids = oids

    class _Wrapper:
        def __init__(self, _client):
            pass

        async def bulkwalk(self, _requested_oids, bulk_size=20):
            for oid in response_oids:
                yield _VarBind(oid)

    monkeypatch.setattr(snmp_service, "get_network_access_limiter", lambda: _Limiter())
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_args: object())
    monkeypatch.setattr("puresnmp.PyWrapper", _Wrapper)

    result = asyncio.run(
        snmp_service._snmp_walk(
            "192.0.2.96",
            "public",
            base_oid,
            prefer_bulk=True,
            max_rows=10,
        )
    )

    expected_count = 2
    assert len(result) == expected_count
    assert result.complete is True
    assert result.status == "success"


@pytest.mark.parametrize(
    "suffixes",
    [
        ("1.2", "1.2"),
        ("1.10", "1.2"),
        ("1.2", "1.bad"),
    ],
)
def test_bulk_walk_rejects_duplicate_backward_or_malformed_oid(monkeypatch, suffixes):
    base_oid = "1.3.6.1.2"

    class _Wrapper:
        def __init__(self, _client):
            pass

        async def bulkwalk(self, oids, bulk_size=20):
            for suffix in suffixes:
                yield _VarBind(f"{base_oid}.{suffix}")

    monkeypatch.setattr(snmp_service, "get_network_access_limiter", lambda: _Limiter())
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_args: object())
    monkeypatch.setattr("puresnmp.PyWrapper", _Wrapper)

    result = asyncio.run(
        snmp_service._snmp_walk(
            "192.0.2.97",
            "public",
            base_oid,
            prefer_bulk=True,
            max_rows=10,
        )
    )

    assert result.complete is False
    assert result.status in {"invalid_response", "partial"}
    assert result.reason_code == "invalid_response"


def test_typed_bulk_walk_rejects_non_monotonic_oids_without_getnext_fallback(monkeypatch):
    base_oid = "1.3.6.1.2"
    requested = []

    class _Client:
        async def bulkwalk(self, oids, bulk_size=20):
            requested.append(("bulk", bulk_size))
            yield _VarBind(f"{base_oid}.1.10")
            yield _VarBind(f"{base_oid}.1.2")

        async def walk(self, oid):
            requested.append(("getnext", 0))
            yield _VarBind(f"{base_oid}.1.2")

    monkeypatch.setattr(snmp_service, "get_network_access_limiter", lambda: _Limiter())
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_args: _Client())

    result = asyncio.run(
        snmp_service._snmp_bulk_walk_typed(
            "192.0.2.98", "public", base_oid, max_rows=10,
        )
    )

    assert result.complete is False
    assert result.status in {"invalid_response", "partial"}
    assert result.reason_code == "invalid_response"
    assert requested == [("bulk", 20)]


def test_end_of_mib_view_terminates_walk_without_marking_partial(monkeypatch):
    base_oid = "1.3.6.1.2"

    class _Wrapper:
        def __init__(self, _client):
            pass

        async def bulkwalk(self, _requested_oids, bulk_size=20):
            yield _VarBind(f"{base_oid}.1.2")
            yield _VarBind(f"{base_oid}.1.10", EndOfMibView())

    monkeypatch.setattr(snmp_service, "get_network_access_limiter", lambda: _Limiter())
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_args: object())
    monkeypatch.setattr("puresnmp.PyWrapper", _Wrapper)

    result = asyncio.run(
        snmp_service._snmp_walk(
            "192.0.2.99", "public", base_oid, prefer_bulk=True,
        )
    )

    assert len(result) == 1
    assert result.status == "success"
    assert result.complete is True


def test_no_such_object_is_incomplete_not_an_empty_success(monkeypatch):
    base_oid = "1.3.6.1.2"

    class _Wrapper:
        def __init__(self, _client):
            pass

        async def bulkwalk(self, _requested_oids, bulk_size=20):
            yield _VarBind(f"{base_oid}.1.2")
            yield _VarBind(f"{base_oid}.1.10", NoSuchObject())

    monkeypatch.setattr(snmp_service, "get_network_access_limiter", lambda: _Limiter())
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_args: object())
    monkeypatch.setattr("puresnmp.PyWrapper", _Wrapper)

    result = asyncio.run(
        snmp_service._snmp_walk(
            "192.0.2.100", "public", base_oid, prefer_bulk=True,
        )
    )

    assert result.complete is False
    assert result.status == "partial"
    assert result.reason_code == "invalid_response"


def test_snmpv1_prefer_bulk_keeps_getnext_but_enforces_strict_oid_order(monkeypatch):
    base_oid = "1.3.6.1.2"
    requested = []

    class _Wrapper:
        def __init__(self, _client):
            pass

        async def walk(self, oid):
            requested.append("getnext")
            yield _VarBind(f"{base_oid}.1.10")
            yield _VarBind(f"{base_oid}.1.2")

        async def bulkwalk(self, *_args, **_kwargs):
            raise AssertionError("SNMPv1 must use GETNEXT")

    monkeypatch.setattr(snmp_service, "get_network_access_limiter", lambda: _Limiter())
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_args: object())
    monkeypatch.setattr("puresnmp.PyWrapper", _Wrapper)

    result = asyncio.run(
        snmp_service._snmp_walk(
            "192.0.2.101",
            "public",
            base_oid,
            version="1",
            prefer_bulk=True,
        )
    )

    assert requested == ["getnext"]
    assert result.complete is False
    assert result.status == "partial"
    assert result.reason_code == "invalid_response"
