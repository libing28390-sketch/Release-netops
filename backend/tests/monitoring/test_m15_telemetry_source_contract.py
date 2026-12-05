from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from pathlib import Path

import pytest


_REPO_ROOT = Path(__file__).resolve().parents[3]
_BACKEND_ROOT = _REPO_ROOT / "backend"
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from collectors.telemetry import server as telemetry  # noqa: E402
from collectors.telemetry.normalizer import TelemetryPayloadError, normalize_message  # noqa: E402
from services import telemetry_config_service  # noqa: E402
from monitoring.grafana.generate_dashboards import build_dashboard_catalog  # noqa: E402


def _varint(value: int) -> bytes:
    encoded = bytearray()
    while value > 0x7F:
        encoded.append((value & 0x7F) | 0x80)
        value >>= 7
    encoded.append(value)
    return bytes(encoded)


def _uint_field(field_number: int, value: int) -> bytes:
    return _varint(field_number << 3) + _varint(value)


def _bytes_field(field_number: int, value: bytes) -> bytes:
    return _varint((field_number << 3) | 2) + _varint(len(value)) + value


class _Context:
    def peer(self) -> str:
        return "ipv4:192.0.2.50:54321"

    def auth_context(self) -> dict[str, tuple[bytes, ...]]:
        return {}

    async def abort(self, _code: object, detail: str) -> None:
        raise AssertionError(f"unexpected gRPC abort: {detail}")


async def _request_stream(frame: bytes):
    yield frame


def test_cisco_mdt_keeps_each_rows_source_timestamp(monkeypatch) -> None:
    now_ms = int(time.time() * 1000)
    first_ms = now_ms - 1000
    second_ms = now_ms - 2000
    payload = json.dumps({
        "encoding_path": "system/cpu",
        "rows": [
            {"timestamp": first_ms, "keys": {"cpu": "system"}, "content": {"usage": 18}},
            {"timestamp": second_ms, "keys": {"cpu": "0"}, "content": {"usage": 73}},
        ],
    }).encode("utf-8")
    frame = _uint_field(1, 77) + _bytes_field(2, payload)
    forwarded: list[str] = []
    state = telemetry.ReceiverState()
    state.config = {
        "accept_insecure": True,
        "sources": [{
            "enabled": True,
            "vendor": "Cisco",
            "protocol": "cisco_mdt_grpc_dialout",
            "allowed_source_ips": ["192.0.2.50"],
            "tenant_id": "tenant-1",
            "asset_id": "asset-1",
            "device_id": "device-1",
            "hostname": "router-1",
            "platform": "cisco-iosxe",
            "subscriptions": [{
                "id": "sub-cpu",
                "enabled": True,
                "metric_mappings": [{
                    "metric_key": "cpu_usage_percent",
                    "source_path": "system/cpu",
                    "source_field": "rows[*].content.usage",
                    "value_type": "gauge",
                    "unit": "percent",
                }],
            }],
        }],
    }
    monkeypatch.setattr(state, "reload_config", lambda: None)
    monkeypatch.setattr(telemetry, "STATE", state)

    async def capture(samples: list[str]) -> None:
        forwarded.extend(samples)

    monkeypatch.setattr(telemetry, "_forward", capture)

    async def run() -> list[bytes]:
        return [
            response
            async for response in telemetry._cisco_mdt_dialout(
                _request_stream(frame), _Context(),
            )
        ]

    asyncio.run(run())

    sample_time_by_index = {0: first_ms, 1: second_ms}
    assert len(forwarded) == 2
    for sample in forwarded:
        labels = sample.split("{", 1)[1].split("}", 1)[0]
        source_row_index = next(
            int(label.split("=", 1)[1].strip('"'))
            for label in labels.split(",")
            if label.startswith("telemetry_index=")
        )
        timestamp_ms = int(sample.rsplit(" ", 1)[1])
        assert timestamp_ms == sample_time_by_index[source_row_index]


@pytest.mark.parametrize(
    ("source_time", "expected_error"),
    [
        (None, "SOURCE_TIMESTAMP_MISSING"),
        (0, "SOURCE_TIMESTAMP_INVALID"),
        ("not-a-timestamp", "SOURCE_TIMESTAMP_INVALID"),
    ],
)
def test_telemetry_message_without_valid_source_timestamp_is_not_forwarded(
    monkeypatch, source_time: object, expected_error: str,
) -> None:
    forwarded: list[str] = []
    state = telemetry.ReceiverState()
    state.config = {
        "accept_insecure": True,
        "sources": [{
            "enabled": True,
            "vendor": "Cisco",
            "protocol": "cisco_mdt_grpc_dialout",
            "allowed_source_ips": ["192.0.2.50"],
            "tenant_id": "tenant-1",
            "asset_id": "asset-1",
            "device_id": "device-1",
            "hostname": "router-1",
            "platform": "cisco-iosxe",
            "subscriptions": [{
                "id": "sub-cpu",
                "enabled": True,
                "metric_mappings": [{
                    "metric_key": "cpu_usage_percent",
                    "source_path": "system/cpu",
                    "source_field": "usage",
                    "value_type": "gauge",
                    "unit": "percent",
                }],
            }],
        }],
    }
    monkeypatch.setattr(state, "reload_config", lambda: None)
    monkeypatch.setattr(telemetry, "STATE", state)

    async def capture(samples: list[str]) -> None:
        forwarded.extend(samples)

    monkeypatch.setattr(telemetry, "_forward", capture)

    asyncio.run(telemetry._accept_message(
        _Context(),
        vendor="Cisco",
        protocol="cisco_mdt_grpc_dialout",
        source_path="system/cpu",
        payload=b'{"usage": 31}',
        source_time=source_time,
    ))

    assert forwarded == []
    assert state.rejected_messages == 1
    assert state.last_error_code == expected_error
    assert state.subscription_stats["sub-cpu"]["error_code"] == expected_error


def test_cisco_different_row_times_fail_closed_without_row_identity() -> None:
    samples, error = telemetry._align_samples_to_source_row_timestamps(
        ['nexora_telemetry_cpu_usage_percent{source_type="telemetry"} 31 1000'],
        {0: 1000, 1: 2000},
    )

    assert samples == []
    assert error == "SOURCE_TIMESTAMP_UNRESOLVED"


def _normalize_metric_mapping(mapping: dict[str, object], *, protocol: str, timestamp_ms: int) -> str:
    return normalize_message(
        payload=b'{"value": 18}',
        source_path="system/cpu",
        source_timestamp=timestamp_ms,
        device={
            "tenant_id": "tenant-1",
            "asset_id": "asset-1",
            "device_id": "device-1",
            "hostname": "router-1",
            "vendor": "Cisco",
            "platform": "iosxe",
            "protocol": protocol,
        },
        subscription={"id": "sub-cpu", "metric_mappings": [mapping]},
    )[0]


def test_telemetry_sample_identity_includes_source_unit_type_and_quality() -> None:
    mapping = {
        "metric_key": "cpu_usage_percent",
        "source_path": "system/cpu",
        "source_field": "value",
        "unit": "percent",
        "value_type": "gauge",
        "source_timestamp_semantics": "sample",
        "support_status": "DOCUMENTED",
    }
    timestamp_ms = int(time.time() * 1000)
    huawei_sample = _normalize_metric_mapping(
        mapping, protocol="huawei_grpc_dialout_json", timestamp_ms=timestamp_ms,
    )
    cisco_sample = _normalize_metric_mapping(
        mapping, protocol="cisco_mdt_grpc_dialout", timestamp_ms=timestamp_ms,
    )

    huawei_identity, _value, sample_timestamp = huawei_sample.rsplit(" ", 2)
    cisco_identity, _value, cisco_timestamp = cisco_sample.rsplit(" ", 2)
    assert huawei_identity != cisco_identity
    assert 'source_type="telemetry"' in huawei_identity
    assert 'data_origin="huawei_grpc_dialout_json"' in huawei_identity
    assert 'unit="percent"' in huawei_identity
    assert 'value_type="gauge"' in huawei_identity
    assert 'quality="good"' in huawei_identity
    assert 'data_origin="cisco_mdt_grpc_dialout"' in cisco_identity
    assert sample_timestamp == cisco_timestamp == str(timestamp_ms)
    assert str(timestamp_ms) not in huawei_identity


def test_legacy_mapping_without_unit_or_type_gets_unknown_contract_labels() -> None:
    legacy_mapping = {
        "metric_key": "vendor_metric",
        "source_path": "system/cpu",
        "source_field": "value",
    }
    normalized_mapping = telemetry_config_service._validate_template_mappings([legacy_mapping])[0]
    sample = _normalize_metric_mapping(
        legacy_mapping,
        protocol="custom_telemetry_protocol",
        timestamp_ms=int(time.time() * 1000),
    )
    identity = sample.rsplit(" ", 2)[0]

    assert normalized_mapping["unit"] == "unknown"
    assert normalized_mapping["value_type"] == "unknown"
    assert normalized_mapping["source_timestamp_semantics"] == "unknown"
    assert 'unit="unknown"' in identity
    assert 'value_type="unknown"' in identity
    assert 'quality="unknown_mapping"' in identity


def test_normalizer_rejects_missing_source_timestamp_instead_of_using_receive_time() -> None:
    with pytest.raises(TelemetryPayloadError) as caught:
        normalize_message(
            payload=b'{"value": 18}',
            source_path="system/cpu",
            source_timestamp=None,
            device={"protocol": "cisco_mdt_grpc_dialout"},
            subscription={
                "id": "sub-cpu",
                "metric_mappings": [{
                    "metric_key": "cpu_usage_percent",
                    "source_path": "system/cpu",
                    "source_field": "value",
                }],
            },
        )

    assert caught.value.code == "SOURCE_TIMESTAMP_MISSING"


def test_official_telemetry_mappings_declare_unit_type_and_timestamp_semantics() -> None:
    catalogs = (
        telemetry_config_service._official_huawei_mappings("huawei-standard"),
        telemetry_config_service._official_huawei_mappings("huawei-v600"),
        telemetry_config_service._official_h3c_mappings("h3c-standard"),
        telemetry_config_service._official_h3c_mappings("h3c-comware"),
        telemetry_config_service._official_cisco_mappings("cisco-iosxe"),
        telemetry_config_service._official_cisco_mappings("cisco-nxos"),
        telemetry_config_service._official_cisco_mappings("cisco-iosxr"),
    )

    assert sum(map(len, catalogs)) == 67
    assert all(
        str(mapping.get("unit") or "").strip()
        and mapping.get("value_type") in {"gauge", "counter"}
        and str(mapping.get("source_timestamp_semantics") or "").strip()
        for catalog in catalogs
        for mapping in catalog
    )


def test_telemetry_dashboard_value_queries_only_select_good_samples() -> None:
    dashboard_path = _REPO_ROOT / "monitoring/grafana/dashboard_sources/nexora-telemetry-realtime.json"
    dashboard = json.loads(dashboard_path.read_text(encoding="utf-8"))
    selector_pattern = re.compile(r'(?P<metric>nexora_telemetry_[a-zA-Z0-9_]+)?\{(?P<labels>[^{}]*)\}')
    sample_query_count = 0

    def walk(panel: dict[str, object]):
        yield panel
        children = panel.get("panels", [])
        if isinstance(children, list):
            for child in children:
                if isinstance(child, dict):
                    yield from walk(child)

    health_panel = None
    for top_panel in dashboard.get("panels", []):
        for panel in walk(top_panel):
            for target in panel.get("targets", []):
                expression = str(target.get("expr") or "")
                if panel.get("id") == 1:
                    health_panel = expression
                for selector in selector_pattern.finditer(expression):
                    metric = selector.group("metric") or ""
                    labels = selector.group("labels")
                    is_health = metric.startswith("nexora_telemetry_subscription_")
                    is_sample = (
                        metric.startswith("nexora_telemetry_") and not is_health
                    ) or '__name__=~"nexora_telemetry_.*"' in labels
                    if is_sample:
                        sample_query_count += 1
                        assert re.search(r'(?:^|,)\s*quality="good"(?:,|$)', labels), (
                            f"panel {panel.get('id')} sample selector lacks quality=good: {selector.group(0)}"
                        )
                    if is_health:
                        assert 'quality="good"' not in labels

    assert sample_query_count > 0
    assert health_panel is not None
    assert "nexora_telemetry_subscription_data_state" in health_panel
    assert "nexora_telemetry_subscription_connection_state" in health_panel


def test_generated_telemetry_dashboard_preserves_good_only_sample_selectors() -> None:
    generated = next(
        dashboard
        for _filename, dashboard in build_dashboard_catalog()
        if dashboard.get("uid") == "nexora-telemetry-realtime"
    )
    selector_pattern = re.compile(r'(?P<metric>nexora_telemetry_[a-zA-Z0-9_]+)?\{(?P<labels>[^{}]*)\}')
    normalizer_sample_queries = 0
    health_panel = next(panel for panel in generated["panels"] if panel.get("id") == 1)

    def walk(panel: dict[str, object]):
        yield panel
        children = panel.get("panels", [])
        if isinstance(children, list):
            for child in children:
                if isinstance(child, dict):
                    yield from walk(child)

    for top_panel in generated.get("panels", []):
        for panel in walk(top_panel):
            for target in panel.get("targets", []):
                expression = str(target.get("expr") or "")
                for selector in selector_pattern.finditer(expression):
                    metric = selector.group("metric") or ""
                    labels = selector.group("labels")
                    if metric.startswith("nexora_telemetry_subscription_"):
                        continue
                    if metric.startswith("nexora_telemetry_") or '__name__=~"nexora_telemetry_.*"' in labels:
                        normalizer_sample_queries += 1
                        assert re.search(r'(?:^|,)\s*quality="good"(?:,|$)', labels)

    assert normalizer_sample_queries > 0
    health_expr = str(health_panel["targets"][0]["expr"])
    assert "nexora_telemetry_subscription_data_state" in health_expr
    assert 'quality="good"' not in health_expr
