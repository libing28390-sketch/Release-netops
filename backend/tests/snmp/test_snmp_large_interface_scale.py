"""Real large-interface-count regression coverage (doc ch.10.1 / P0-06).

These tests drive ``collect_interface_inventory`` end to end through the
actual GETBULK/row-limit machinery in ``_snmp_walk`` -- they monkeypatch only
at the transport boundary (``puresnmp.PyWrapper``), never the walk functions
themselves, so a bug in the real truncation/row-counting logic would fail
these tests. No assertions here are based on reading source code strings.
"""

from __future__ import annotations

import asyncio

import pytest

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


def _fake_wrapper_for(total_rows: int):
    """A puresnmp.PyWrapper stand-in that yields exactly ``total_rows`` ifName rows."""

    class _Wrapper:
        def __init__(self, _client):
            pass

        async def bulkwalk(self, oids, bulk_size=20):
            base_oid = str(oids[0])
            for index in range(total_rows):
                yield _VarBind(f"{base_oid}.{index + 1}", f"GigabitEthernet0/{index + 1}")

        async def walk(self, base_oid):
            for index in range(total_rows):
                yield _VarBind(f"{base_oid}.{index + 1}", f"GigabitEthernet0/{index + 1}")

    return _Wrapper


async def _unsupported_if_number(*_args, **_kwargs):
    # Isolate these scale tests from P0-02's real network GET: ifNumber is
    # independently covered by test_snmp_coverage_status.py.
    return {"status": "unsupported", "value": None, "raw": None, "error": "no_such_object"}


def _run_inventory_at_scale(monkeypatch, device_interface_count: int):
    monkeypatch.setattr(snmp_service, "get_network_access_limiter", lambda: _Limiter())
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_args: object())
    monkeypatch.setattr("puresnmp.PyWrapper", _fake_wrapper_for(device_interface_count))
    monkeypatch.setattr(snmp_service, "_read_if_number", _unsupported_if_number)
    return asyncio.run(
        snmp_service.collect_interface_inventory("192.0.2.200", "public", 161)
    )


@pytest.mark.parametrize("device_interface_count", [100, 1000, 3000])
def test_full_scale_devices_are_collected_completely(monkeypatch, device_interface_count):
    """A device with 100/1000/3000 real interfaces, all below the row cap,
    must be captured in full -- this is the doc's P0-06 core assertion that
    the collector does not silently stop at some smaller historical limit."""
    result = _run_inventory_at_scale(monkeypatch, device_interface_count)

    assert len(result) == device_interface_count
    assert result.observed_interface_count == device_interface_count
    assert result.collection_status == "success"
    assert result.truncated_oids == []
    assert result.required_incomplete_oids == []


def test_exactly_at_the_row_cap_boundary_is_explicit(monkeypatch):
    """At exactly SNMP_WALK_DEFAULT_MAX_ROWS (5000) rows, the walk's own
    EndOfMibView/generator exhaustion coincides with the cap. The result must
    be deterministic and must not silently under/over-report the device's
    true interface count."""
    cap = snmp_service.SNMP_WALK_DEFAULT_MAX_ROWS
    result = _run_inventory_at_scale(monkeypatch, cap)

    assert len(result) == cap
    assert result.observed_interface_count == cap


def test_over_the_row_cap_5001_is_truncated_never_silent_success(monkeypatch):
    """A device with one more interface than the single-OID-walk row cap
    must come back truncated/incomplete -- never silently reported as a
    clean 'success' with the first 5000 rows and no indication anything was
    cut off (doc ch.2.2 / 5.1, forbidden outcome #1 in ch.12.3)."""
    cap = snmp_service.SNMP_WALK_DEFAULT_MAX_ROWS
    result = _run_inventory_at_scale(monkeypatch, cap + 1)

    assert len(result) == cap
    assert result.truncated_oids, (
        "a walk that hit the row cap before the subtree ended must be "
        "recorded in truncated_oids, not reported as a complete walk"
    )
    assert result.collection_status != "success", (
        "a truncated required-OID walk must not be reported as a "
        "successful/complete interface snapshot"
    )
