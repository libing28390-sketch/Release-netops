"""P0-01 / P0-02 coverage-status and ifNumber reference unit tests.

Covers:
- determine_coverage_status() pure decision function (doc ch.3.1/4.3).
- SnmpInterfaceResult default coverage_status wiring (never fabricates
  "verified" from an incomplete/absent evidence set).
- _read_if_number() status handling (ok/unsupported/invalid/negative/
  timeout/transport_error), never coercing a failed read to 0.
- collect_interface_inventory() end-to-end coverage wiring: verified,
  mismatch and unverified scenarios.
"""

from __future__ import annotations

import asyncio

import pytest

from services import snmp_service
from services.snmp_result_types import SnmpInterfaceResult, determine_coverage_status


# ---------------------------------------------------------------------------
# determine_coverage_status() -- pure function, no device/network needed.
# ---------------------------------------------------------------------------

def test_coverage_verified_requires_matching_independent_count() -> None:
    assert determine_coverage_status(
        walk_status="success",
        expected_count=1000,
        observed_count=1000,
    ) == "verified"


def test_coverage_unverified_when_expected_count_unreadable() -> None:
    assert determine_coverage_status(
        walk_status="success",
        expected_count=None,
        observed_count=800,
    ) == "unverified"


def test_coverage_mismatch_when_counts_disagree() -> None:
    assert determine_coverage_status(
        walk_status="success",
        expected_count=1000,
        observed_count=800,
    ) == "mismatch"


def test_coverage_partial_when_walk_not_complete() -> None:
    assert determine_coverage_status(
        walk_status="timeout",
        expected_count=1000,
        observed_count=800,
    ) == "partial"
    assert determine_coverage_status(
        walk_status="success",
        required_oids_complete=False,
        expected_count=1000,
        observed_count=1000,
    ) == "partial"


def test_coverage_mismatch_when_required_tables_index_sets_disagree() -> None:
    assert determine_coverage_status(
        walk_status="success",
        index_sets_consistent=False,
        expected_count=1000,
        observed_count=1000,
    ) == "mismatch"


def test_coverage_unknown_when_observed_count_missing() -> None:
    assert determine_coverage_status(
        walk_status="success",
        expected_count=1000,
        observed_count=None,
    ) == "unknown"


def test_walk_complete_never_silently_becomes_verified_by_default() -> None:
    """The headline guarantee of this remediation: a caller that passes no
    coverage evidence at all must never get an implicit "verified"."""
    result = SnmpInterfaceResult(
        [{"name": "Gi0/0", "if_index": 1}],
        collection_status="success",
    )
    assert result.collection_status == "success"
    assert result.complete is True
    assert result.coverage_status != "verified"
    assert result.coverage_status == "unverified"


def test_explicit_coverage_status_is_never_overridden() -> None:
    result = SnmpInterfaceResult([], collection_status="success", coverage_status="mismatch")
    assert result.coverage_status == "mismatch"


# ---------------------------------------------------------------------------
# _read_if_number() -- status handling, never coerces failure to 0.
# ---------------------------------------------------------------------------

def test_read_if_number_ok(monkeypatch) -> None:
    async def fake_get_versioned(*_args, **_kwargs):
        return "1000"

    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get_versioned)
    reading = asyncio.run(snmp_service._read_if_number("192.0.2.1", "public", 161, "2c"))
    assert reading == {"status": "ok", "value": 1000, "raw": "1000", "error": ""}


def test_read_if_number_unsupported_is_not_coerced_to_zero(monkeypatch) -> None:
    async def fake_get_versioned(*_args, **_kwargs):
        return None

    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get_versioned)
    reading = asyncio.run(snmp_service._read_if_number("192.0.2.1", "public", 161, "2c"))
    assert reading["status"] == "unsupported"
    assert reading["value"] is None


@pytest.mark.parametrize("raw", ["not-a-number", ""])
def test_read_if_number_invalid_value_is_not_coerced_to_zero(monkeypatch, raw) -> None:
    async def fake_get_versioned(*_args, **_kwargs):
        return raw

    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get_versioned)
    reading = asyncio.run(snmp_service._read_if_number("192.0.2.1", "public", 161, "2c"))
    assert reading["status"] == "invalid"
    assert reading["value"] is None


def test_read_if_number_negative_value_is_rejected(monkeypatch) -> None:
    async def fake_get_versioned(*_args, **_kwargs):
        return "-1"

    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get_versioned)
    reading = asyncio.run(snmp_service._read_if_number("192.0.2.1", "public", 161, "2c"))
    assert reading["status"] == "invalid"
    assert reading["value"] is None


def test_read_if_number_timeout_does_not_raise(monkeypatch) -> None:
    async def fake_get_versioned(*_args, **_kwargs):
        raise asyncio.TimeoutError()

    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get_versioned)
    reading = asyncio.run(snmp_service._read_if_number("192.0.2.1", "public", 161, "2c"))
    assert reading["status"] == "timeout"
    assert reading["value"] is None


def test_read_if_number_transport_error_does_not_raise(monkeypatch) -> None:
    async def fake_get_versioned(*_args, **_kwargs):
        raise ConnectionRefusedError("synthetic")

    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get_versioned)
    reading = asyncio.run(snmp_service._read_if_number("192.0.2.1", "public", 161, "2c"))
    assert reading["value"] is None
    assert reading["status"] != "ok"


# ---------------------------------------------------------------------------
# collect_interface_inventory() end-to-end coverage wiring.
# ---------------------------------------------------------------------------

def test_inventory_coverage_verified_when_if_number_matches(monkeypatch) -> None:
    async def fake_bulk_walk(_ip, _community, oid, _port=161, *, version='2c', **_kwargs):
        if oid == snmp_service.IF_NAME:
            return [("1", "Gi0/0"), ("2", "Gi0/1")]
        return []

    async def fake_get_versioned(*_args, **_kwargs):
        return "2"

    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk", fake_bulk_walk)
    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get_versioned)

    result = asyncio.run(snmp_service.collect_interface_inventory("192.0.2.9", "public"))

    assert result.expected_interface_count == 2
    assert result.observed_interface_count == 2
    assert result.coverage_status == "verified"


def test_inventory_coverage_mismatch_when_if_number_disagrees(monkeypatch) -> None:
    async def fake_bulk_walk(_ip, _community, oid, _port=161, *, version='2c', **_kwargs):
        if oid == snmp_service.IF_NAME:
            return [("1", "Gi0/0"), ("2", "Gi0/1")]
        return []

    async def fake_get_versioned(*_args, **_kwargs):
        return "1000"

    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk", fake_bulk_walk)
    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get_versioned)

    result = asyncio.run(snmp_service.collect_interface_inventory("192.0.2.9", "public"))

    assert result.expected_interface_count == 1000
    assert result.observed_interface_count == 2
    assert result.coverage_status == "mismatch"


def test_inventory_coverage_unverified_when_if_number_unsupported(monkeypatch) -> None:
    async def fake_bulk_walk(_ip, _community, oid, _port=161, *, version='2c', **_kwargs):
        if oid == snmp_service.IF_NAME:
            return [("1", "Gi0/0")]
        return []

    async def fake_get_versioned(*_args, **_kwargs):
        return None

    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk", fake_bulk_walk)
    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get_versioned)

    result = asyncio.run(snmp_service.collect_interface_inventory("192.0.2.9", "public"))

    assert result.expected_interface_count is None
    assert result.coverage_status == "unverified"


def test_inventory_coverage_partial_when_required_walk_incomplete(monkeypatch) -> None:
    async def timed_out_walk(_ip, _community, oid, _port=161, *, version='2c', **_kwargs):
        return snmp_service.SnmpWalkResult(
            [], status="timeout", complete=False, reason_code="timeout", oid=oid,
        )

    async def fake_get_versioned(*_args, **_kwargs):
        return "1000"

    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk", timed_out_walk)
    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get_versioned)

    result = asyncio.run(snmp_service.collect_interface_inventory("192.0.2.9", "public"))

    assert result.collection_status == "timeout"
    # Even though ifNumber itself was readable, a required-table walk that
    # did not finish cleanly can only ever yield partial coverage evidence.
    assert result.coverage_status == "partial"
