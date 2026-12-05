"""Unit tests for the large-interface Walk capacity config knobs (P1-01).

Covers: safe defaults when no override exists, range validation on bad
input, and that a device-level override actually reaches the real walk
call (not just stored and ignored).
"""

from __future__ import annotations

import asyncio

import pytest

from services import snmp_service


def test_resolve_walk_capacity_defaults_to_existing_hardcoded_safe_values():
    """No override on file: behavior must be identical to today's hardcoded constants."""
    capacity = snmp_service.resolve_walk_capacity(None)

    assert capacity["max_rows"] == snmp_service.SNMP_WALK_DEFAULT_MAX_ROWS
    assert capacity["max_repetitions"] == 20
    assert capacity["walk_timeout_seconds"] == snmp_service.SNMP_COLLECTION_TIMEOUT_SECONDS


def test_resolve_walk_capacity_honors_a_normalized_override():
    config = snmp_service.normalize_interface_config({"max_rows": 1500, "max_repetitions": 30})
    capacity = snmp_service.resolve_walk_capacity(config)

    assert capacity["max_rows"] == 1500
    assert capacity["max_repetitions"] == 30
    # Untouched knob keeps the hardcoded safe default.
    assert capacity["walk_timeout_seconds"] == snmp_service.SNMP_COLLECTION_TIMEOUT_SECONDS


@pytest.mark.parametrize(
    "bad_override",
    [
        {"max_rows": 0},
        {"max_rows": -1},
        {"max_rows": 1_000_000},  # doc ch.5.1: never allow an unbounded/unproven cap
        {"max_repetitions": 0},
        {"max_repetitions": 10_000},
        {"walk_timeout_seconds": -5},
        {"max_rows": "not-a-number"},
    ],
)
def test_normalize_interface_config_rejects_out_of_range_walk_capacity(bad_override):
    with pytest.raises(ValueError):
        snmp_service.normalize_interface_config(bad_override)


def test_collect_interface_inventory_honors_device_level_max_rows_override(monkeypatch):
    """A device/model profile override must actually reach the real walk call,
    not just be stored and silently ignored."""
    captured = {}

    async def fake_bulk_walk(ip, community, oid, port, *, timeout=None, max_repetitions=None, max_rows=None, version='2c'):
        captured['max_rows'] = max_rows
        captured['max_repetitions'] = max_repetitions
        captured['timeout'] = timeout
        return [("1", "GigabitEthernet0/1")]

    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk", fake_bulk_walk)

    async def fake_if_number(*_args, **_kwargs):
        return {"status": "unsupported", "value": None, "raw": None, "error": "no_such_object"}

    monkeypatch.setattr(snmp_service, "_read_if_number", fake_if_number)

    config = snmp_service.normalize_interface_config({"max_rows": 1200, "max_repetitions": 40})
    asyncio.run(
        snmp_service.collect_interface_inventory(
            "192.0.2.210", "public", 161, interface_config=config,
        )
    )

    assert captured["max_rows"] == 1200
    assert captured["max_repetitions"] == 40
