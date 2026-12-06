from __future__ import annotations

import asyncio

from services import snmp_service


class _Permit:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False


class _Limiter:
    def async_snmp(self, **_kwargs):
        return _Permit()


class _VarBind:
    def __init__(self, oid, value):
        self.oid = oid
        self.value = value


def test_bulk_walk_keeps_partial_rows_but_marks_timeout_incomplete(monkeypatch) -> None:
    class _Wrapper:
        def __init__(self, _client):
            pass

        async def bulkwalk(self, oids, bulk_size=20):
            base_oid = str(oids[0])
            for index in range(299):
                yield _VarBind(f"{base_oid}.{index + 1}", f"row-{index + 1}")
            raise asyncio.TimeoutError

    monkeypatch.setattr(snmp_service, "get_network_access_limiter", lambda: _Limiter())
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_args: object())
    monkeypatch.setattr("puresnmp.PyWrapper", _Wrapper)

    result = asyncio.run(
        snmp_service._snmp_bulk_walk(
            "192.0.2.90", "public", "1.3.6.1.2.1.2.2.1.8", timeout=1
        )
    )

    assert len(result) == 299
    assert result[0] == ("1", "row-1")
    assert result[-1] == ("299", "row-299")
    assert result.complete is False
    assert result.status == "partial"
    assert result.reason_code == "timeout"


def test_walk_row_limit_2000_and_2001_fails_closed_at_the_cap(monkeypatch) -> None:
    total_rows = 2000

    class _Wrapper:
        def __init__(self, _client):
            pass

        async def walk(self, base_oid):
            for index in range(total_rows):
                yield _VarBind(f"{base_oid}.{index + 1}", index)

    monkeypatch.setattr(snmp_service, "get_network_access_limiter", lambda: _Limiter())
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_args: object())
    monkeypatch.setattr("puresnmp.PyWrapper", _Wrapper)

    for total_rows in (2000, 2001):
        result = asyncio.run(
            snmp_service._snmp_walk(
                "192.0.2.92", "public", "1.3.6.1.2.1.2.2.1.8",
                timeout=2, max_rows=2000,
            )
        )
        assert len(result) == 2000
        assert result.truncated is True
        assert result.complete is False
        assert result.status == "truncated"
        assert result.reason_code == "row_limit_reached"


def test_interface_result_carries_required_walk_completeness(monkeypatch) -> None:
    config = snmp_service.normalize_interface_config({"counter_mode": "64"})

    async def fake_bulk(_ip, _community, oid, _port, *_args, **_kwargs):
        if oid == config["if_name_oid"]:
            result = snmp_service.SnmpWalkResult([("7", "GigabitEthernet0/7")])
            result.status = "partial"
            result.complete = False
            result.reason_code = "timeout"
            return result
        values = {
            config["if_oper_status_oid"]: [("7", "1")],
            config["if_admin_status_oid"]: [("7", "1")],
            config["if_high_speed_oid"]: [("7", "1000")],
            config["if_speed_oid"]: [("7", "1000000000")],
        }
        return values.get(oid, [])

    async def fake_typed(_ip, _community, oid, _port, *_args, **_kwargs):
        if oid == config["if_hc_in_octets_oid"]:
            return [("7", snmp_service.SnmpTypedValue(100, "counter", 64))]
        if oid == config["if_hc_out_octets_oid"]:
            return [("7", snmp_service.SnmpTypedValue(200, "counter", 64))]
        return []

    async def fake_get(*_args, **_kwargs):
        return "1000"

    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk", fake_bulk)
    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk_typed", fake_typed)
    monkeypatch.setattr(snmp_service, "_snmp_get", fake_get)

    rows = asyncio.run(
        snmp_service.collect_interface_data(
            "198.51.100.90", "public", interface_config=config
        )
    )

    assert rows[0]["in_octets"] == 100
    assert rows.complete is False
    assert rows.collection_status == "partial"
    assert config["if_name_oid"] in rows.required_incomplete_oids

    detail = asyncio.run(
        snmp_service.collect_interface_data_detailed(
            "198.51.100.90", "public", interface_config=config
        )
    )
    assert detail["status"] == "partial"
    assert detail["error_code"] == "partial_walk"
    assert config["if_name_oid"] in detail["required_incomplete_oids"]


def test_empty_interface_walk_is_not_reported_as_a_transport_timeout(monkeypatch) -> None:
    class _EmptyUnverified(list):
        complete = False
        collection_status = "empty_unverified"
        incomplete_oids = []
        required_incomplete_oids = []

    async def fake_collect(*_args, **_kwargs):
        return _EmptyUnverified()

    monkeypatch.setattr(snmp_service, "collect_interface_data", fake_collect)

    detail = asyncio.run(
        snmp_service.collect_interface_data_detailed("192.0.2.91", "public")
    )

    assert detail["status"] == "empty_unverified"
    assert detail["error_code"] == "empty_walk_unverified"


def test_walk_result_classifies_only_explicit_auth_and_access_failures() -> None:
    cases = {
        "Timeout": (True, "timeout"),
        "AuthorizationError": (False, "access_denied"),
        "NoAccess": (False, "access_denied"),
        "AuthenticationError": (False, "auth_failed"),
        "UnsupportedOID": (False, "unsupported"),
        # NoSuchObject can mean either an unsupported OID or an excluded view.
        "NoSuchObject": (False, "transport_error"),
        "OSError": (False, "transport_error"),
    }
    for reason_code, (timed_out, expected_status) in cases.items():
        result = snmp_service.SnmpWalkResult()
        result.mark_failed(reason_code, timed_out=timed_out)
        assert result.status == expected_status


def test_shared_route_and_neighbor_column_validation(monkeypatch):
    import pytest

    cases = [
        ([("1", 7), (".2", 8)], [("2", 10), ("1", 11)], None, None),
        ([("1", 7), (".1", 8)], [("1", 10)], "duplicate route index", "duplicate row index"),
        ([("1", 7)], [("2", 10)], "same complete route set", "same complete row set"),
        ([], [], "column returned no rows", "table returned no rows"),
        ([("1", 7)], [], "column returned no rows", "same complete row set"),
        ([(".", 7)], [("1", 10)], "invalid or duplicate route index", "invalid or duplicate row index"),
    ]
    for first, second, route_error, neighbor_error in cases:
        async def walk(_ip, _credentials, oid, _port, **kwargs):
            assert kwargs == {"timeout": 2, "version": "3"}
            return first if oid == "oid-a" else second

        monkeypatch.setattr(snmp_service, "_snmp_bulk_walk_complete", walk)
        for route_table, error in ((True, route_error), (False, neighbor_error)):
            def collect():
                return asyncio.run(snmp_service._snmp_walk_columns_complete(
                    "192.0.2.1", {"version": "3"}, {"a": "oid-a", "b": "oid-b"},
                    1161, version="3", timeout=2, route_table=route_table,
                ))
            if error:
                with pytest.raises(RuntimeError, match=error):
                    collect()
            else:
                assert collect() == {"a": {"1": 7, "2": 8}, "b": {"2": 10, "1": 11}}
