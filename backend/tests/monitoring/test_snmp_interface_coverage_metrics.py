"""P1-07: low-cardinality interface-coverage observability (doc ch.9.1/9.2).

Verifies the new nexora_snmp_interface_coverage_total metric is recorded by
coverage_status only (never per-device/per-ifIndex labels), and that
collect_interface_inventory() actually records it on every call.
"""

from __future__ import annotations

import asyncio

from services.snmp_observability import SNMP_OBSERVABILITY, render_snmp_observability_metrics
from services import snmp_service


def test_record_interface_coverage_counts_by_status_only():
    SNMP_OBSERVABILITY.reset()
    SNMP_OBSERVABILITY.record_interface_coverage("verified")
    SNMP_OBSERVABILITY.record_interface_coverage("mismatch")
    SNMP_OBSERVABILITY.record_interface_coverage("mismatch")
    SNMP_OBSERVABILITY.record_interface_coverage("not-a-real-status")  # falls back to unknown

    snapshot = SNMP_OBSERVABILITY.snapshot()
    assert snapshot["interface_coverage"]["verified"] == 1
    assert snapshot["interface_coverage"]["mismatch"] == 2
    assert snapshot["interface_coverage"].get("unknown", 0) == 1


def test_rendered_metric_has_bounded_cardinality_and_no_device_labels():
    SNMP_OBSERVABILITY.reset()
    SNMP_OBSERVABILITY.record_interface_coverage("unverified")

    lines = render_snmp_observability_metrics()
    coverage_lines = [line for line in lines if line.startswith("nexora_snmp_interface_coverage_total{")]

    # Exactly one line per known coverage_status value -- never one per
    # device, ifIndex, or OID (doc ch.9.2's explicit cardinality ban).
    assert len(coverage_lines) == 5
    assert any('coverage_status="unverified"} 1' in line for line in coverage_lines)
    for line in coverage_lines:
        assert "device_id" not in line
        assert "if_index" not in line


def test_collect_interface_inventory_records_coverage_metric(monkeypatch):
    SNMP_OBSERVABILITY.reset()

    async def fake_bulk_walk(_ip, _community, oid, _port=161, *, version='2c', **_kwargs):
        if oid == snmp_service.IF_NAME:
            return [("1", "Gi0/0"), ("2", "Gi0/1")]
        return []

    async def fake_get_versioned(*_args, **_kwargs):
        return "2"  # ifNumber matches observed count -> verified

    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk", fake_bulk_walk)
    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get_versioned)

    asyncio.run(snmp_service.collect_interface_inventory("192.0.2.220", "public"))

    snapshot = SNMP_OBSERVABILITY.snapshot()
    assert snapshot["interface_coverage"]["verified"] == 1
