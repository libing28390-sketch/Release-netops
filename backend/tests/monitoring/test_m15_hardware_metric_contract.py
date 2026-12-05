from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest


# This contract suite exercises the pure renderer without repository conftest
# setup or a database connection.
_BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from services import snmp_hardware_inventory_service as hardware  # noqa: E402


_DEVICE_LABELS = {
    "tenant_id": "tenant-1",
    "asset_id": "asset-1",
    "device_id": "device-1",
    "hostname": "edge-1",
    "site_name": "dc-a",
    "vendor": "Example",
    "platform": "router",
    "role": "edge",
}


def _cpu_sensor(sensor_key: str, **overrides: object) -> dict[str, object]:
    sensor: dict[str, object] = {
        "tenant_id": "tenant-1",
        "asset_id": "asset-1",
        "device_id": "device-1",
        "sensor_key": sensor_key,
        "source_type": "librenms_rule",
        "data_origin": "legacy_snmp",
        "component_class": "processor",
        "measurement_type": "cpu_usage_percent",
        "unit": "percent",
        "last_value": 37.5,
        "last_quality": "good",
        "last_success": datetime(2026, 12, 5, tzinfo=timezone.utc),
        "metadata": {"window": "unknown"},
        "index": [1],
    }
    sensor.update(overrides)
    return sensor


def test_equivalent_cpu_rows_keep_source_and_origin_as_separate_series() -> None:
    rows = [
        _cpu_sensor("same-cpu-key", source_type="librenms_rule", data_origin="legacy_snmp"),
        _cpu_sensor("same-cpu-key", source_type="librenms_native", data_origin="librenms_native"),
    ]

    rendered = hardware.render_hardware_metrics(rows, _DEVICE_LABELS)
    cpu_samples = [
        line for line in rendered.splitlines()
        if line.startswith("nexora_hw_cpu_usage_percent{")
    ]

    assert len(cpu_samples) == 2
    assert cpu_samples[0] != cpu_samples[1]
    assert any(
        'source_type="librenms_rule"' in line and 'data_origin="legacy_snmp"' in line
        for line in cpu_samples
    )
    assert any(
        'source_type="librenms_native"' in line and 'data_origin="librenms_native"' in line
        for line in cpu_samples
    )


def test_non_good_quality_rows_keep_last_success_but_emit_no_value_samples() -> None:
    rows = [
        _cpu_sensor("stale-row", last_quality="stale"),
        _cpu_sensor("partial-row", last_quality="partial"),
        _cpu_sensor("ambiguous-row", last_quality="ambiguous"),
    ]

    rendered = hardware.render_hardware_metrics(rows, _DEVICE_LABELS)
    cpu_samples = [
        line for line in rendered.splitlines()
        if line.startswith("nexora_hw_cpu_usage_percent{")
    ]
    last_success_samples = [
        line for line in rendered.splitlines()
        if line.startswith("nexora_hw_sensor_last_success_timestamp_seconds{")
    ]

    assert cpu_samples == []
    assert len(last_success_samples) == 3
    assert any('sensor_key="stale-row"' in line for line in last_success_samples)


def test_raw_sensor_value_preserves_source_unit_and_numeric_value() -> None:
    row = _cpu_sensor(
        "raw-count",
        component_class="count",
        measurement_type="sensor_value",
        unit="vendor-ticks",
        last_value=12.5,
        metadata={"librenms_sensor_class": "count"},
    )

    rendered = hardware.render_hardware_metrics([row], _DEVICE_LABELS)
    sample = next(
        line for line in rendered.splitlines()
        if line.startswith("nexora_hw_sensor_value{")
    )

    assert 'unit="vendor-ticks"' in sample
    assert sample.endswith(" 12.5")


def test_metric_contract_is_immutable_and_keeps_cpu_and_memory_scopes_explicit() -> None:
    cpu = hardware._HARDWARE_METRIC_CONTRACTS["cpu_usage_percent"]
    memory = hardware._HARDWARE_METRIC_CONTRACTS["memory_usage_percent"]

    assert cpu.unit == "percent"
    assert "processor" in cpu.component_scope
    assert "system CPU" in cpu.component_scope
    assert memory.unit == "percent"
    assert "memory pool" in memory.component_scope
    assert "device-wide" in memory.component_scope
    assert hardware._HARDWARE_EXPORT_CONTRACT.authoritative_quality == "good"
    assert "source_type" in hardware._HARDWARE_EXPORT_CONTRACT.required_identity_labels
    assert "data_origin" in hardware._HARDWARE_EXPORT_CONTRACT.required_identity_labels
    with pytest.raises(TypeError):
        hardware._HARDWARE_METRIC_CONTRACTS["unexpected"] = cpu  # type: ignore[index]
