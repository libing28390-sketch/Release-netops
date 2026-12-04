from __future__ import annotations

import json
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import pytest

from services.metric_provider import (
    MetricQueryError,
    VictoriaMetricsMetricProvider,
    build_scoped_metric_selector,
    normalized_hardware_metric_query,
)


EVALUATED_AT = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


class _Response:
    def __init__(self, payload):
        self.body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.body


def _vector_payload(timestamp=None):
    timestamp = EVALUATED_AT.timestamp() if timestamp is None else timestamp
    return {
        "status": "success",
        "data": {
            "resultType": "vector",
            "result": [
                {
                    "metric": {"tenant_id": "tenant-a", "asset_id": "asset-a", "ifIndex": "7"},
                    "value": [str(timestamp), "12.5"],
                }
            ],
        },
    }


def test_report_selector_escapes_and_requires_authorized_tenant_and_assets():
    selector = build_scoped_metric_selector(
        "ifHCInOctets",
        tenant_id='tenant"a',
        asset_ids=["asset-2", "asset.1", "asset-2"],
    )
    assert selector.startswith('ifHCInOctets{tenant_id="tenant\\\"a",asset_id=~')
    regex_literal = selector.split("asset_id=~", 1)[1][:-1]
    assert json.loads(regex_literal) == r"^(?:asset\-2|asset\.1)$"

    hardware = normalized_hardware_metric_query(
        "cpu_usage_percent",
        tenant_id="tenant-a",
        asset_ids=["asset-a"],
        asset_label="nexora_asset_id",
    )
    assert hardware == (
        'nexora_hw_cpu_usage_percent{tenant_id="tenant-a",nexora_asset_id="asset-a",'
        'source_type=~"librenms_rule|librenms_os_rule|librenms_mib_rule"}'
    )
    with pytest.raises(ValueError, match="must not be empty"):
        build_scoped_metric_selector("ifHCInOctets", tenant_id="tenant-a", asset_ids=[])
    with pytest.raises(ValueError, match="tenant scope"):
        build_scoped_metric_selector("ifHCInOctets", tenant_id="", asset_ids=["asset-a"])


def test_public_instant_query_uses_fixed_evaluation_time_and_returns_typed_labels():
    requests = []

    def opener(request, timeout):
        requests.append((request, timeout))
        return _Response(_vector_payload())

    provider = VictoriaMetricsMetricProvider(base_url="http://localhost:8428", opener=opener)
    samples = provider.query_instant("ifHCInOctets{tenant_id=\"tenant-a\"}", evaluated_at=EVALUATED_AT)

    request, timeout = requests[0]
    params = parse_qs(urlparse(request.full_url).query)
    assert request.get_method() == "GET"
    assert params["query"] == ['ifHCInOctets{tenant_id="tenant-a"}']
    assert float(params["time"][0]) == pytest.approx(EVALUATED_AT.timestamp())
    assert timeout > 0
    assert samples[0].labels == {"tenant_id": "tenant-a", "asset_id": "asset-a", "ifIndex": "7"}
    assert samples[0].evaluated_at == EVALUATED_AT
    assert samples[0].value == 12.5


def test_public_instant_query_uses_post_for_long_scoped_queries():
    requests = []

    def opener(request, timeout):
        requests.append(request)
        assert timeout > 0
        return _Response(_vector_payload())

    provider = VictoriaMetricsMetricProvider(base_url="http://localhost:8428", opener=opener)
    query = "ifHCInOctets{" + "x=" + '"' + ("a" * 7000) + '"}'
    provider.query_instant(query, evaluated_at=EVALUATED_AT)

    request = requests[0]
    assert request.get_method() == "POST"
    assert request.get_header("Content-type") == "application/x-www-form-urlencoded"
    body = parse_qs(request.data.decode("utf-8"))
    assert body["query"] == [query]
    assert float(body["time"][0]) == pytest.approx(EVALUATED_AT.timestamp())


def test_public_instant_query_rejects_wrong_evaluation_timestamp_and_query_failures():
    wrong_time = EVALUATED_AT.timestamp() - 5
    provider = VictoriaMetricsMetricProvider(
        base_url="http://localhost:8428",
        opener=lambda *_args, **_kwargs: _Response(_vector_payload(wrong_time)),
    )
    with pytest.raises(MetricQueryError, match="INSTANT_QUERY_TIME_MISMATCH"):
        provider.query_instant("metric", evaluated_at=EVALUATED_AT)

    failed = VictoriaMetricsMetricProvider(
        base_url="http://localhost:8428",
        opener=lambda *_args, **_kwargs: _Response({"status": "error", "data": []}),
    )
    with pytest.raises(MetricQueryError, match="VICTORIAMETRICS_QUERY_FAILED"):
        failed.query_instant("metric", evaluated_at=EVALUATED_AT)


def test_public_instant_query_requires_timezone_aware_evaluation_time():
    provider = VictoriaMetricsMetricProvider(
        base_url="http://localhost:8428",
        opener=lambda *_args, **_kwargs: _Response(_vector_payload()),
    )
    with pytest.raises(MetricQueryError, match="TIMEZONE_AWARE"):
        provider.query_instant("metric", evaluated_at=datetime(2026, 12, 4, 12, 0))
