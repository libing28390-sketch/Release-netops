from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from services.metric_provider import InstantVectorSample, MetricQueryError
from services.report_metric_resolver import (
    MetricIdentity,
    MetricQuality,
    MetricQuerySpec,
    ReportMetricResolver,
)


EVALUATED_AT = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
SPEC = MetricQuerySpec("in_bps", "ifHCInOctets", "rate", "5m", "5m", 2, 8.0, minimum_value=0)


class FakeProvider:
    def __init__(self, samples=(), *, error: Exception | None = None):
        self.samples = list(samples)
        self.error = error
        self.calls: list[tuple[str, datetime]] = []

    def query_instant(self, query, *, evaluated_at):
        self.calls.append((query, evaluated_at))
        if self.error is not None:
            raise self.error
        if "nexora_asset_id=" in query:
            return []
        return self.samples


def _field_samples(
    *,
    labels: dict[str, str],
    value: float,
    sampled_at: datetime | None,
    sample_count: int = 5,
    key: str = SPEC.key,
) -> list[InstantVectorSample]:
    fields: dict[str, float] = {"value": value, "sample_count": float(sample_count)}
    if sampled_at is not None:
        fields["sampled_at"] = sampled_at.timestamp()
    output = []
    for field, field_value in fields.items():
        output.append(
            InstantVectorSample(
                labels={
                    **labels,
                    "report_metric_key": key,
                    "report_field_kind": field,
                },
                evaluated_at=EVALUATED_AT,
                value=field_value,
            )
        )
    return output


def _labels(tenant_id="tenant-a", asset_id="asset-a", **extra):
    return {
        "tenant_id": tenant_id,
        "asset_id": asset_id,
        "hostname": "SW-CORE-01",
        "ifIndex": "7",
        "ifName": "GigabitEthernet0/7",
        "job": "snmp",
        **extra,
    }


def _resolver(provider):
    return ReportMetricResolver(provider, evaluated_at=EVALUATED_AT)


def test_same_hostname_and_ifindex_across_tenants_stays_scoped_to_asset_and_tenant():
    sample_time = EVALUATED_AT - timedelta(seconds=20)
    provider = FakeProvider(
        _field_samples(labels=_labels("tenant-a", "asset-a"), value=100, sampled_at=sample_time)
        + _field_samples(labels=_labels("tenant-b", "asset-b"), value=900, sampled_at=sample_time)
    )

    result = _resolver(provider).resolve(
        [
            MetricIdentity("tenant-a", "asset-a", "7"),
            MetricIdentity("tenant-b", "asset-b", "7"),
        ],
        [SPEC],
    )

    a = result[MetricIdentity("tenant-a", "asset-a", "7")][SPEC.key]
    b = result[MetricIdentity("tenant-b", "asset-b", "7")][SPEC.key]
    assert (a.value, a.quality) == (100, MetricQuality.CURRENT)
    assert (b.value, b.quality) == (900, MetricQuality.CURRENT)
    assert a.sampled_at == b.sampled_at == sample_time
    assert len(provider.calls) == 4
    assert all(at == EVALUATED_AT for _, at in provider.calls)
    assert any('tenant_id="tenant-a"' in query for query, _ in provider.calls)
    assert any('tenant_id="tenant-b"' in query for query, _ in provider.calls)


def test_other_tenant_sample_cannot_fill_missing_authorized_asset():
    provider = FakeProvider(
        _field_samples(
            labels=_labels("tenant-b", "asset-b"),
            value=900,
            sampled_at=EVALUATED_AT - timedelta(seconds=10),
        )
    )
    identity = MetricIdentity("tenant-a", "asset-a", "7")

    result = _resolver(provider).resolve([identity], [SPEC])[identity][SPEC.key]

    assert result.value is None
    assert result.quality == MetricQuality.NO_DATA


def test_conflicting_foreign_tenant_labels_cannot_poison_authorized_identity():
    identity = MetricIdentity("tenant-a", "asset-a", "7")
    foreign_labels = _labels("tenant-b", "asset-a", nexora_asset_id="asset-b")
    provider = FakeProvider(
        _field_samples(
            labels=foreign_labels,
            value=900,
            sampled_at=EVALUATED_AT - timedelta(seconds=10),
        )
    )

    result = _resolver(provider).resolve([identity], [SPEC])[identity][SPEC.key]

    assert result.quality == MetricQuality.NO_DATA
    assert result.reason_code == "STABLE_ID_NOT_FOUND"


def test_same_tenant_same_hostname_sample_for_an_unlisted_asset_is_ignored():
    identity = MetricIdentity("tenant-a", "authorized-asset", "7")
    unlisted_sample = _field_samples(
        labels=_labels("tenant-a", "unlisted-asset"),
        value=900,
        sampled_at=EVALUATED_AT - timedelta(seconds=10),
    )

    result = _resolver(FakeProvider(unlisted_sample)).resolve([identity], [SPEC])[identity][SPEC.key]

    assert result.value is None
    assert result.quality == MetricQuality.NO_DATA


def test_host_and_interface_name_alone_do_not_resolve_an_identity():
    labels = _labels()
    labels.pop("asset_id")
    provider = FakeProvider(
        _field_samples(labels=labels, value=100, sampled_at=EVALUATED_AT - timedelta(seconds=10))
    )
    identity = MetricIdentity("tenant-a", "asset-a", "7")

    result = _resolver(provider).resolve([identity], [SPEC])[identity][SPEC.key]

    assert result.value is None
    assert result.quality == MetricQuality.NO_DATA


def test_latest_raw_sample_wins_when_instant_query_evaluation_times_match():
    older = _field_samples(
        labels=_labels(ifName="GigabitEthernet0/7", hostname="SW-OLD"),
        value=100,
        sampled_at=EVALUATED_AT - timedelta(seconds=120),
    )
    newer = _field_samples(
        labels=_labels(ifName="TenGigabitEthernet0/7", hostname="SW-CORE-01"),
        value=200,
        sampled_at=EVALUATED_AT - timedelta(seconds=10),
    )
    expected_time = EVALUATED_AT - timedelta(seconds=10)

    results = []
    for samples in (older + newer, newer + older):
        identity = MetricIdentity("tenant-a", "asset-a", "7")
        result = _resolver(FakeProvider(samples)).resolve([identity], [SPEC])[identity][SPEC.key]
        results.append(result)

    assert [(item.value, item.sampled_at, item.quality) for item in results] == [
        (200, expected_time, MetricQuality.CURRENT),
        (200, expected_time, MetricQuality.CURRENT),
    ]


def test_same_identity_and_sample_time_with_different_values_is_ambiguous():
    sampled_at = EVALUATED_AT - timedelta(seconds=20)
    samples = _field_samples(labels=_labels(hostname="SW-OLD"), value=100, sampled_at=sampled_at)
    samples += _field_samples(labels=_labels(hostname="SW-NEW"), value=200, sampled_at=sampled_at)
    identity = MetricIdentity("tenant-a", "asset-a", "7")

    result = _resolver(FakeProvider(samples)).resolve([identity], [SPEC])[identity][SPEC.key]

    assert result.value is None
    assert result.quality == MetricQuality.AMBIGUOUS
    assert result.reason_code == "SERIES_CONFLICT"


def test_missing_tenant_label_is_unverified_and_never_current():
    labels = _labels()
    labels.pop("tenant_id")
    identity = MetricIdentity("tenant-a", "asset-a", "7")
    provider = FakeProvider(
        _field_samples(labels=labels, value=100, sampled_at=EVALUATED_AT - timedelta(seconds=10))
    )

    result = _resolver(provider).resolve([identity], [SPEC])[identity][SPEC.key]

    assert result.value is None
    assert result.quality == MetricQuality.AMBIGUOUS
    assert result.reason_code == "TENANT_LABEL_MISSING"


def test_missing_ifindex_does_not_resolve_an_interface_identity():
    labels = _labels()
    labels.pop("ifIndex")
    identity = MetricIdentity("tenant-a", "asset-a", "7")
    provider = FakeProvider(
        _field_samples(labels=labels, value=100, sampled_at=EVALUATED_AT - timedelta(seconds=10))
    )

    result = _resolver(provider).resolve([identity], [SPEC])[identity][SPEC.key]

    assert result.value is None
    assert result.quality == MetricQuality.AMBIGUOUS
    assert result.reason_code == "IFINDEX_MISSING"


def test_legacy_asset_label_is_queried_separately_and_post_filtered():
    labels = _labels()
    labels.pop("asset_id")
    labels["nexora_asset_id"] = "asset-a"
    sample_time = EVALUATED_AT - timedelta(seconds=10)
    samples = _field_samples(labels=labels, value=100, sampled_at=sample_time)

    class LegacyAliasProvider(FakeProvider):
        def query_instant(self, query, *, evaluated_at):
            self.calls.append((query, evaluated_at))
            return self.samples if "nexora_asset_id=" in query else []

    provider = LegacyAliasProvider(samples)
    identity = MetricIdentity("tenant-a", "asset-a", "7")
    result = _resolver(provider).resolve([identity], [SPEC])[identity][SPEC.key]

    assert result.value == 100
    assert result.quality == MetricQuality.CURRENT
    assert result.sampled_at == sample_time


def test_conflicting_ifindex_labels_are_ambiguous():
    identity = MetricIdentity("tenant-a", "asset-a", "7")
    labels = _labels(ifindex="8")
    provider = FakeProvider(
        _field_samples(labels=labels, value=100, sampled_at=EVALUATED_AT - timedelta(seconds=10))
    )

    result = _resolver(provider).resolve([identity], [SPEC])[identity][SPEC.key]

    assert result.value is None
    assert result.quality == MetricQuality.AMBIGUOUS
    assert result.reason_code == "IFINDEX_LABEL_CONFLICT"


def test_asset_alias_conflict_fails_closed():
    labels = _labels(nexora_asset_id="asset-other")
    identity = MetricIdentity("tenant-a", "asset-a", "7")
    provider = FakeProvider(
        _field_samples(labels=labels, value=100, sampled_at=EVALUATED_AT - timedelta(seconds=10))
    )

    result = _resolver(provider).resolve([identity], [SPEC])[identity][SPEC.key]

    assert result.value is None
    assert result.quality == MetricQuality.AMBIGUOUS
    assert result.reason_code == "ASSET_LABEL_CONFLICT"


def test_query_error_is_distinct_from_successful_empty_result():
    identity = MetricIdentity("tenant-a", "asset-a", "7")
    error_result = _resolver(FakeProvider(error=MetricQueryError("VM_TIMEOUT"))).resolve([identity], [SPEC])
    no_data_result = _resolver(FakeProvider()).resolve([identity], [SPEC])

    assert error_result[identity][SPEC.key].quality == MetricQuality.ERROR
    assert error_result[identity][SPEC.key].reason_code == "VM_TIMEOUT"
    assert no_data_result[identity][SPEC.key].quality == MetricQuality.NO_DATA


def test_missing_or_unmatched_sample_time_never_joins_a_value():
    identity = MetricIdentity("tenant-a", "asset-a", "7")
    missing_time = _field_samples(
        labels=_labels(), value=100, sampled_at=None
    )
    mismatched_time = _field_samples(
        labels=_labels(hostname="value-series"),
        value=100,
        sampled_at=None,
    ) + _field_samples(
        labels=_labels(hostname="time-series"),
        value=0,
        sampled_at=EVALUATED_AT - timedelta(seconds=10),
    )

    missing = _resolver(FakeProvider(missing_time)).resolve([identity], [SPEC])[identity][SPEC.key]
    mismatched = _resolver(FakeProvider(mismatched_time)).resolve([identity], [SPEC])[identity][SPEC.key]

    assert missing.quality == MetricQuality.NO_DATA
    assert missing.reason_code == "SAMPLE_TIME_UNVERIFIED"
    assert mismatched.quality == MetricQuality.AMBIGUOUS
    assert mismatched.reason_code == "SAMPLE_TIME_UNVERIFIED"


@pytest.mark.parametrize("invalid_value", [float("nan"), float("inf"), -1.0])
def test_non_finite_or_negative_rate_is_rejected(invalid_value):
    identity = MetricIdentity("tenant-a", "asset-a", "7")
    samples = _field_samples(
        labels=_labels(),
        value=invalid_value,
        sampled_at=EVALUATED_AT - timedelta(seconds=10),
    )

    result = _resolver(FakeProvider(samples)).resolve([identity], [SPEC])[identity][SPEC.key]

    assert result.value is None
    assert result.quality == MetricQuality.ERROR
    assert result.reason_code == "INVALID_METRIC_VALUE"


def test_empty_authorized_scope_does_not_query_provider():
    provider = FakeProvider()

    assert _resolver(provider).resolve([], [SPEC]) == {}
    assert provider.calls == []


def test_total_query_budget_stops_additional_provider_requests():
    identity = MetricIdentity("tenant-a", "asset-a", "7")
    provider = FakeProvider()
    resolver = ReportMetricResolver(
        provider,
        evaluated_at=EVALUATED_AT,
        query_budget_seconds=0,
    )

    result = resolver.resolve([identity], [SPEC])[identity][SPEC.key]

    assert result.quality == MetricQuality.ERROR
    assert result.reason_code == "REPORT_QUERY_BUDGET_EXCEEDED"
    assert provider.calls == []


def test_sample_quality_uses_staleness_range_and_minimum_count():
    identity = MetricIdentity("tenant-a", "asset-a", "7")
    stale_samples = _field_samples(
        labels=_labels(), value=100, sampled_at=EVALUATED_AT - timedelta(seconds=181)
    )
    low_count_samples = _field_samples(
        labels=_labels(), value=100, sampled_at=EVALUATED_AT - timedelta(seconds=10), sample_count=1
    )

    stale = _resolver(FakeProvider(stale_samples)).resolve([identity], [SPEC])[identity][SPEC.key]
    partial = _resolver(FakeProvider(low_count_samples)).resolve([identity], [SPEC])[identity][SPEC.key]

    assert stale.quality == MetricQuality.STALE
    assert stale.reason_code == "SAMPLE_EXPIRED"
    assert partial.quality == MetricQuality.PARTIAL
    assert partial.reason_code == "SAMPLE_COUNT_TOO_LOW"


def test_scoped_metric_query_preserves_tenant_and_asset_labels_in_each_selector():
    query = _resolver(FakeProvider())._build_query(
        tenant_id="tenant-a",
        asset_ids=["asset-a", "asset-b"],
        asset_label="asset_id",
        specs=[SPEC],
    )

    selectors = query.split("union(", 1)[1].split("label_set(")
    assert len(selectors) > 1
    assert query.count('tenant_id="tenant-a"') == 3
    assert query.count("asset_id=~") == 3
    assert "hostname" not in query


def test_increase_query_keeps_authorized_selector_and_five_minute_window():
    increase_spec = MetricQuerySpec("errors_5m", "ifInErrors", "increase", "5m", "5m", 2)
    query = _resolver(FakeProvider())._build_query(
        tenant_id="tenant-a",
        asset_ids=["asset-a"],
        asset_label="asset_id",
        specs=[increase_spec],
    )

    assert 'increase(ifInErrors{tenant_id="tenant-a",asset_id="asset-a"}[5m])' in query


@pytest.mark.parametrize("bad_identity", [MetricIdentity("", "asset-a"), MetricIdentity("tenant-a", "")])
def test_incomplete_identity_is_unverified_without_query(bad_identity):
    provider = FakeProvider()

    result = _resolver(provider).resolve([bad_identity], [SPEC])[bad_identity][SPEC.key]

    assert result.quality == MetricQuality.AMBIGUOUS
    assert result.reason_code == "IDENTITY_UNVERIFIED"
    assert provider.calls == []


def test_device_aggregate_folds_several_sensors_into_one_value():
    spec = MetricQuerySpec(
        "cpu_usage", "nexora_hw_cpu_usage_percent", "last", "1h", "1h", 1,
        minimum_value=0, maximum_value=100, device_aggregate="max",
    )
    sampled_at = EVALUATED_AT - timedelta(seconds=30)
    # The aggregated query returns one series per device, without sensor labels.
    samples = _field_samples(
        labels={"tenant_id": "tenant-a", "asset_id": "asset-a"},
        value=62.0, sampled_at=sampled_at, key=spec.key,
    )
    provider = FakeProvider(samples)
    identity = MetricIdentity("tenant-a", "asset-a", None)

    result = _resolver(provider).resolve([identity], [spec])[identity][spec.key]

    assert result.quality == MetricQuality.CURRENT
    assert result.value == 62.0
    query = provider.calls[0][0]
    assert "max by (tenant_id, asset_id) (last_over_time(" in query
    assert "max by (tenant_id, asset_id) (count_over_time(" in query


def test_device_aggregate_rejects_unknown_function():
    spec = MetricQuerySpec("cpu_usage", "nexora_hw_cpu_usage_percent", "last", "1h", "1h", 1, device_aggregate="sum")
    identity = MetricIdentity("tenant-a", "asset-a", None)
    with pytest.raises(ValueError):
        _resolver(FakeProvider([])).resolve([identity], [spec])
