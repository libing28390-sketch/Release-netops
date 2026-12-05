from __future__ import annotations

import asyncio

import pytest
from puresnmp import ObjectIdentifier
from puresnmp.exc import GenErr

from services import snmp_service

DEFAULT_ROW_BUDGET = 5_000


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


def test_bulk_walk_stops_and_marks_truncated_at_default_row_budget(monkeypatch) -> None:
    consumed = []

    class _Wrapper:
        def __init__(self, _client):
            pass

        async def bulkwalk(self, oids, bulk_size=20):
            base_oid = str(oids[0])
            for index in range(100_000):
                consumed.append(index)
                yield _VarBind(f"{base_oid}.{index + 1}", f"row-{index + 1}")

    monkeypatch.setattr(snmp_service, "get_network_access_limiter", lambda: _Limiter())
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_args: object())
    monkeypatch.setattr("puresnmp.PyWrapper", _Wrapper)

    result = asyncio.run(
        snmp_service._snmp_bulk_walk(
            "192.0.2.90", "public", "1.3.6.1.2.1.2.2.1.8", timeout=5
        )
    )

    assert len(result) == DEFAULT_ROW_BUDGET
    assert len(consumed) == DEFAULT_ROW_BUDGET
    assert result.truncated is True
    assert result.complete is False
    assert result.status == "truncated"
    assert result.reason_code == "row_limit_reached"


def test_bulk_walk_allows_explicit_higher_row_budget(monkeypatch) -> None:
    class _Wrapper:
        def __init__(self, _client):
            pass

        async def bulkwalk(self, oids, bulk_size=20):
            base_oid = str(oids[0])
            for index in range(5_001):
                yield _VarBind(f"{base_oid}.{index + 1}", f"row-{index + 1}")

    monkeypatch.setattr(snmp_service, "get_network_access_limiter", lambda: _Limiter())
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_args: object())
    monkeypatch.setattr("puresnmp.PyWrapper", _Wrapper)

    result = asyncio.run(
        snmp_service._snmp_bulk_walk(
            "192.0.2.91",
            "public",
            "1.3.6.1.2.1.2.2.1.8",
            timeout=5,
            max_rows=6_000,
        )
    )

    assert len(result) == 5_001
    assert result.status == "success"
    assert result.complete is True


def test_bulk_walk_rejects_unbounded_none_row_budget() -> None:
    with pytest.raises(ValueError, match="max_rows must be a positive integer"):
        asyncio.run(
            snmp_service._snmp_bulk_walk(
                "192.0.2.95",
                "public",
                "1.3.6.1.2.1.2.2.1.8",
                max_rows=None,
            )
        )


def test_bulk_walk_shares_row_budget_across_compatibility_fallback(monkeypatch) -> None:
    consumed = []

    class _Wrapper:
        def __init__(self, _client):
            pass

        async def bulkwalk(self, oids, bulk_size=20):
            base_oid = str(oids[0])
            for index in range(3_000):
                consumed.append(("bulk", index))
                yield _VarBind(f"{base_oid}.{index + 1}", f"bulk-{index + 1}")
            raise GenErr(ObjectIdentifier(base_oid), "unsupported bulk operation")

        async def walk(self, base_oid):
            for index in range(100_000):
                consumed.append(("getnext", index))
                yield _VarBind(f"{base_oid}.{index + 3_001}", f"getnext-{index + 1}")

    monkeypatch.setattr(snmp_service, "get_network_access_limiter", lambda: _Limiter())
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_args: object())
    monkeypatch.setattr("puresnmp.PyWrapper", _Wrapper)

    result = asyncio.run(
        snmp_service._snmp_bulk_walk(
            "192.0.2.94", "public", "1.3.6.1.2.1.2.2.1.8", timeout=5
        )
    )

    assert len(consumed) == DEFAULT_ROW_BUDGET
    assert len(result) == DEFAULT_ROW_BUDGET - 3_000
    assert result[0][1] == "getnext-1"
    assert result.truncated is True
    assert result.complete is False
    assert result.status == "truncated"
    assert result.reason_code == "row_limit_reached"


def test_complete_bulk_walk_fails_closed_at_default_row_budget(monkeypatch) -> None:
    consumed = []

    class _Client:
        async def bulkwalk(self, oids, bulk_size=20):
            base_oid = str(oids[0])
            for index in range(100_000):
                consumed.append(index)
                yield _VarBind(f"{base_oid}.{index + 1}", f"row-{index + 1}")

        async def walk(self, _oid):
            raise AssertionError("SNMPv2c complete walk should use GETBULK")
            yield  # pragma: no cover - make this an async generator

    monkeypatch.setattr(snmp_service, "get_network_access_limiter", lambda: _Limiter())
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_args: _Client())

    with pytest.raises(RuntimeError, match="row_budget_exceeded"):
        asyncio.run(
            snmp_service._snmp_bulk_walk_complete(
                "192.0.2.92", "public", "1.3.6.1.2.1.2.2.1.8", timeout=5
            )
        )

    assert len(consumed) == DEFAULT_ROW_BUDGET


def test_complete_bulk_walk_allows_explicit_higher_row_budget(monkeypatch) -> None:
    class _Client:
        async def bulkwalk(self, oids, bulk_size=20):
            base_oid = str(oids[0])
            for index in range(5_001):
                yield _VarBind(f"{base_oid}.{index + 1}", f"row-{index + 1}")

        async def walk(self, _oid):
            raise AssertionError("SNMPv2c complete walk should use GETBULK")
            yield  # pragma: no cover - make this an async generator

    monkeypatch.setattr(snmp_service, "get_network_access_limiter", lambda: _Limiter())
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_args: _Client())

    result = asyncio.run(
        snmp_service._snmp_bulk_walk_complete(
            "192.0.2.93",
            "public",
            "1.3.6.1.2.1.2.2.1.8",
            timeout=5,
            max_rows=6_000,
        )
    )

    assert len(result) == 5_001
    assert result.complete is True
