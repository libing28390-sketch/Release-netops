"""Tenant-scoped, time-aware metric resolution for monitoring reports."""

from __future__ import annotations

import json
import math
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Iterable, Mapping, Sequence

from services.metric_provider import (
    InstantVectorSample,
    MetricQueryError,
    VictoriaMetricsMetricProvider,
    build_scoped_metric_selector,
    normalized_hardware_metric_query,
)


REPORT_ASSET_BATCH_SIZE = 100
DEFAULT_COLLECTION_INTERVAL_SECONDS = 60
DEFAULT_STALE_AFTER_SECONDS = max(3 * DEFAULT_COLLECTION_INTERVAL_SECONDS, 120)
MAX_FUTURE_SAMPLE_SKEW_SECONDS = 5
SAMPLE_LOOKBACK = "1h"
REPORT_QUERY_BUDGET_SECONDS = 30.0

REPORT_METRIC_LABEL = "report_metric_key"
REPORT_FIELD_LABEL = "report_field_kind"
REPORT_LABELS = frozenset({REPORT_METRIC_LABEL, REPORT_FIELD_LABEL})


class MetricQuality(str, Enum):
    CURRENT = "current"
    PARTIAL = "partial"
    STALE = "stale"
    NO_DATA = "no_data"
    AMBIGUOUS = "ambiguous"
    ERROR = "error"


@dataclass(frozen=True)
class MetricIdentity:
    tenant_id: str
    asset_id: str
    if_index: str | None = None


@dataclass(frozen=True)
class MetricResult:
    value: float | None
    quality: MetricQuality
    sampled_at: datetime | None
    queried_at: datetime
    reason_code: str
    source: str = "victoriametrics"
    interval_seconds: int = DEFAULT_COLLECTION_INTERVAL_SECONDS
    interval_source: str = "default"


@dataclass(frozen=True)
class MetricQuerySpec:
    key: str
    metric_name: str
    kind: str
    value_window: str
    sample_window: str
    minimum_samples: int
    multiplier: float = 1.0
    normalized_hardware: bool = False
    minimum_value: float | None = None
    maximum_value: float | None = None
    # A device often exposes several sensors for one metric (per board, per core,
    # per memory pool). "max" folds them into one value per device instead of
    # reporting the sensors as conflicting series.
    device_aggregate: str | None = None


def _iso_time(value: float) -> datetime | None:
    try:
        return datetime.fromtimestamp(value, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _series_signature(labels: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    return tuple(sorted(
        (key, value)
        for key, value in labels.items()
        if key != "__name__" and key not in REPORT_LABELS
    ))


def _asset_id(labels: Mapping[str, str]) -> tuple[str | None, bool]:
    values = {
        str(labels[key]).strip()
        for key in ("asset_id", "nexora_asset_id")
        if str(labels.get(key) or "").strip()
    }
    if len(values) != 1:
        return None, len(values) > 1
    return next(iter(values)), False


def _interface_index(labels: Mapping[str, str]) -> tuple[str | None, bool]:
    values = {
        str(labels[key]).strip()
        for key in ("ifIndex", "ifindex")
        if str(labels.get(key) or "").strip()
    }
    if len(values) != 1:
        return None, len(values) > 1
    return next(iter(values)), False


def _chunks(values: Sequence[str], size: int) -> Iterable[Sequence[str]]:
    for start in range(0, len(values), size):
        yield values[start:start + size]


class ReportMetricResolver:
    """Resolve authorized report identities against scoped VM series."""

    def __init__(
        self,
        provider: VictoriaMetricsMetricProvider | None = None,
        *,
        evaluated_at: datetime | None = None,
        query_budget_seconds: float = REPORT_QUERY_BUDGET_SECONDS,
    ) -> None:
        self.provider = provider or VictoriaMetricsMetricProvider(timeout_seconds=5.0)
        self.evaluated_at = evaluated_at or datetime.now(timezone.utc)
        if self.evaluated_at.tzinfo is None:
            raise ValueError("evaluated_at must be timezone-aware")
        self.evaluated_at = self.evaluated_at.astimezone(timezone.utc)
        self.query_budget_seconds = max(0.0, float(query_budget_seconds))

    def resolve(
        self,
        identities: Sequence[MetricIdentity],
        specs: Sequence[MetricQuerySpec],
    ) -> dict[MetricIdentity, dict[str, MetricResult]]:
        """Return results for the supplied authorization-filtered identities."""
        unique_specs = {spec.key: spec for spec in specs}
        if len(unique_specs) != len(specs):
            raise ValueError("Metric keys must be unique")

        counts = Counter(identities)
        results = {
            identity: {
                spec.key: self._result(MetricQuality.NO_DATA, "STABLE_ID_NOT_FOUND")
                for spec in specs
            }
            for identity in counts
        }
        duplicate_identities = {identity for identity, count in counts.items() if count > 1}
        for identity in duplicate_identities:
            results[identity] = {
                spec.key: self._result(MetricQuality.AMBIGUOUS, "DUPLICATE_STABLE_ID")
                for spec in specs
            }

        eligible = [identity for identity in counts if identity not in duplicate_identities]
        if not eligible or not specs:
            return results

        identities_by_tenant: dict[str, list[MetricIdentity]] = defaultdict(list)
        incomplete_identities: set[MetricIdentity] = set()
        for identity in eligible:
            if identity.tenant_id and identity.asset_id:
                identities_by_tenant[identity.tenant_id].append(identity)
            else:
                incomplete_identities.add(identity)
                results[identity] = {
                    spec.key: self._result(MetricQuality.AMBIGUOUS, "IDENTITY_UNVERIFIED")
                    for spec in specs
                }

        candidates: dict[tuple[MetricIdentity, str], dict[tuple[tuple[str, str], ...], dict[str, list[float]]]] = defaultdict(
            lambda: defaultdict(lambda: defaultdict(list))
        )
        query_errors: dict[tuple[MetricIdentity, str], str] = {}
        identity_failures: dict[tuple[MetricIdentity, str], str] = {}
        query_deadline = time.monotonic() + self.query_budget_seconds
        query_budget_exhausted = False

        for tenant_id, tenant_identities in identities_by_tenant.items():
            authorized = set(tenant_identities)
            asset_ids = sorted({identity.asset_id for identity in tenant_identities})
            identities_by_asset: dict[str, set[MetricIdentity]] = defaultdict(set)
            for identity in tenant_identities:
                identities_by_asset[identity.asset_id].add(identity)

            for asset_batch in _chunks(asset_ids, REPORT_ASSET_BATCH_SIZE):
                batch_identities = {
                    identity for identity in tenant_identities if identity.asset_id in asset_batch
                }
                for asset_label in ("asset_id", "nexora_asset_id"):
                    if time.monotonic() >= query_deadline:
                        query_budget_exhausted = True
                        for identity in eligible:
                            for spec in specs:
                                query_errors.setdefault(
                                    (identity, spec.key),
                                    "REPORT_QUERY_BUDGET_EXCEEDED",
                                )
                        break
                    query = self._build_query(
                        tenant_id=tenant_id,
                        asset_ids=asset_batch,
                        asset_label=asset_label,
                        specs=specs,
                    )
                    try:
                        samples = self.provider.query_instant(query, evaluated_at=self.evaluated_at)
                    except MetricQueryError as exc:
                        for identity in batch_identities:
                            for spec in specs:
                                query_errors.setdefault((identity, spec.key), exc.reason_code)
                        continue
                    except Exception:
                        for identity in batch_identities:
                            for spec in specs:
                                query_errors.setdefault((identity, spec.key), "VM_QUERY_FAILED")
                        continue

                    self._collect_samples(
                        samples,
                        asset_label=asset_label,
                        queried_tenant=tenant_id,
                        authorized=authorized,
                        identities_by_asset=identities_by_asset,
                        candidates=candidates,
                        identity_failures=identity_failures,
                    )
                if query_budget_exhausted:
                    break
            if query_budget_exhausted:
                break

        for identity in eligible:
            if identity in incomplete_identities:
                continue
            for spec in specs:
                key = (identity, spec.key)
                if key in query_errors:
                    results[identity][spec.key] = self._result(MetricQuality.ERROR, query_errors[key])
                    continue
                if key in identity_failures:
                    results[identity][spec.key] = self._result(
                        MetricQuality.AMBIGUOUS,
                        identity_failures[key],
                    )
                    continue
                results[identity][spec.key] = self._resolve_candidates(
                    spec,
                    candidates.get(key, {}),
                )
        return results

    def _build_query(
        self,
        *,
        tenant_id: str,
        asset_ids: Sequence[str],
        asset_label: str,
        specs: Sequence[MetricQuerySpec],
    ) -> str:
        branches: list[str] = []
        for spec in specs:
            if spec.normalized_hardware:
                selector = normalized_hardware_metric_query(
                    spec.metric_name,
                    tenant_id=tenant_id,
                    asset_ids=asset_ids,
                    asset_label=asset_label,
                )
            else:
                selector = build_scoped_metric_selector(
                    spec.metric_name,
                    tenant_id=tenant_id,
                    asset_ids=asset_ids,
                    asset_label=asset_label,
                )
            if spec.kind == "rate":
                value_query = f"rate({selector}[{spec.value_window}]) * {spec.multiplier:g}"
            elif spec.kind == "increase":
                value_query = f"increase({selector}[{spec.value_window}])"
            elif spec.kind == "last":
                value_query = f"last_over_time({selector}[{spec.value_window}])"
            else:
                raise ValueError(f"Unsupported report metric query kind: {spec.kind}")

            field_queries = (
                ("value", value_query),
                ("sampled_at", f"tlast_over_time({selector}[{SAMPLE_LOOKBACK}])"),
                ("sample_count", f"count_over_time({selector}[{spec.sample_window}])"),
            )
            if spec.device_aggregate:
                if spec.device_aggregate not in {"max", "min", "avg"}:
                    raise ValueError(f"Unsupported device aggregate: {spec.device_aggregate}")
                field_queries = tuple(
                    (field, f"{'max' if field != 'value' else spec.device_aggregate} by (tenant_id, {asset_label}) ({expression})")
                    for field, expression in field_queries
                )
            for field, expression in field_queries:
                safe_expression = (
                    f'label_del({expression}, "{REPORT_METRIC_LABEL}", "{REPORT_FIELD_LABEL}")'
                )
                branches.append(
                    f"label_set({safe_expression}, {json.dumps(REPORT_METRIC_LABEL)}, "
                    f"{json.dumps(spec.key)}, {json.dumps(REPORT_FIELD_LABEL)}, {json.dumps(field)})"
                )
        return f"union({','.join(branches)})"

    def _collect_samples(
        self,
        samples: Sequence[InstantVectorSample],
        *,
        asset_label: str,
        queried_tenant: str,
        authorized: set[MetricIdentity],
        identities_by_asset: Mapping[str, set[MetricIdentity]],
        candidates: dict[tuple[MetricIdentity, str], dict[tuple[tuple[str, str], ...], dict[str, list[float]]]],
        identity_failures: dict[tuple[MetricIdentity, str], str],
    ) -> None:
        for sample in samples:
            labels = sample.labels
            metric_key = labels.get(REPORT_METRIC_LABEL)
            field = labels.get(REPORT_FIELD_LABEL)
            if not metric_key or field not in {"value", "sampled_at", "sample_count"}:
                continue
            tenant_id = str(labels.get("tenant_id") or "").strip()
            scoped_asset_id = str(labels.get(asset_label) or "").strip()
            aliases = {
                str(labels[key]).strip()
                for key in ("asset_id", "nexora_asset_id")
                if str(labels.get(key) or "").strip()
            }
            if not tenant_id:
                for asset_id in aliases | ({scoped_asset_id} if scoped_asset_id else set()):
                    for identity in identities_by_asset.get(asset_id, set()):
                        if identity in authorized and identity.tenant_id == queried_tenant:
                            identity_failures.setdefault((identity, metric_key), "TENANT_LABEL_MISSING")
                continue
            if tenant_id != queried_tenant:
                continue
            if len(aliases) > 1:
                for asset_id in aliases:
                    for identity in identities_by_asset.get(asset_id, set()):
                        if identity in authorized and identity.tenant_id == queried_tenant:
                            identity_failures.setdefault((identity, metric_key), "ASSET_LABEL_CONFLICT")
                continue
            if not scoped_asset_id:
                for asset_id in aliases:
                    for identity in identities_by_asset.get(asset_id, set()):
                        if identity in authorized and identity.tenant_id == tenant_id == queried_tenant:
                            identity_failures.setdefault((identity, metric_key), "ASSET_LABEL_MISSING")
                continue

            if_index_values = {
                str(labels[key]).strip()
                for key in ("ifIndex", "ifindex")
                if str(labels.get(key) or "").strip()
            }
            if len(if_index_values) > 1:
                for identity in identities_by_asset.get(scoped_asset_id, set()):
                    if identity in authorized and identity.tenant_id == tenant_id:
                        identity_failures.setdefault((identity, metric_key), "IFINDEX_LABEL_CONFLICT")
                continue
            if_index = next(iter(if_index_values), None)

            if if_index is None:
                matches = {
                    identity for identity in identities_by_asset.get(scoped_asset_id, set())
                    if identity in authorized and identity.tenant_id == tenant_id and identity.if_index is None
                }
                if not matches:
                    for identity in identities_by_asset.get(scoped_asset_id, set()):
                        if (
                            identity in authorized
                            and identity.tenant_id == tenant_id
                            and identity.if_index is not None
                        ):
                            identity_failures.setdefault((identity, metric_key), "IFINDEX_MISSING")
                    continue
            else:
                identity = MetricIdentity(tenant_id, scoped_asset_id, if_index)
                matches = {identity} if identity in authorized else set()
            if not matches:
                continue

            signature = _series_signature(labels)
            for identity in matches:
                candidates[(identity, metric_key)][signature][field].append(sample.value)

    def _resolve_candidates(
        self,
        spec: MetricQuerySpec,
        series: Mapping[tuple[tuple[str, str], ...], Mapping[str, Sequence[float]]],
    ) -> MetricResult:
        parsed: list[tuple[datetime, float, int]] = []
        missing_time = False
        invalid_candidate = False
        invalid_value = False
        invalid_count = False
        for fields in series.values():
            values = set(fields.get("value", ()))
            sampled_times = set(fields.get("sampled_at", ()))
            sample_counts = set(fields.get("sample_count", ()))
            if len(values) > 1 or len(sampled_times) > 1 or len(sample_counts) > 1:
                invalid_candidate = True
                continue
            if not sampled_times:
                missing_time = True
                continue
            if not sample_counts:
                invalid_candidate = True
                continue
            try:
                sampled_at = _iso_time(next(iter(sampled_times)))
                sample_count_value = float(next(iter(sample_counts)))
                if not math.isfinite(sample_count_value) or not sample_count_value.is_integer():
                    invalid_count = True
                    continue
                sample_count = int(sample_count_value)
            except (TypeError, ValueError, OverflowError):
                invalid_candidate = True
                continue
            if sampled_at is None or sample_count < 0:
                invalid_candidate = True
                continue
            if not values:
                parsed.append((sampled_at, math.nan, sample_count))
                continue
            value = next(iter(values))
            if not math.isfinite(value):
                invalid_value = True
                continue
            if spec.minimum_value is not None and value < spec.minimum_value:
                invalid_value = True
                continue
            if spec.maximum_value is not None and value > spec.maximum_value:
                invalid_value = True
                continue
            parsed.append((sampled_at, value, sample_count))

        if missing_time:
            quality = MetricQuality.AMBIGUOUS if len(series) > 1 else MetricQuality.NO_DATA
            return self._result(quality, "SAMPLE_TIME_UNVERIFIED")
        if invalid_count:
            return self._result(MetricQuality.ERROR, "INVALID_SAMPLE_COUNT")
        if invalid_value:
            return self._result(MetricQuality.ERROR, "INVALID_METRIC_VALUE")
        if invalid_candidate:
            return self._result(MetricQuality.AMBIGUOUS, "SERIES_CONFLICT")
        if not parsed:
            return self._result(MetricQuality.NO_DATA, "STABLE_ID_NOT_FOUND")

        latest_time = max(candidate[0] for candidate in parsed)
        newest = [candidate for candidate in parsed if candidate[0] == latest_time]
        newest_values = {candidate[1] for candidate in newest}
        newest_counts = {candidate[2] for candidate in newest}
        if len(newest_values) > 1 or len(newest_counts) > 1:
            return self._result(MetricQuality.AMBIGUOUS, "SERIES_CONFLICT", sampled_at=latest_time)

        value = next(iter(newest_values))
        sample_count = next(iter(newest_counts))
        age_seconds = (self.evaluated_at - latest_time).total_seconds()
        if age_seconds < -MAX_FUTURE_SAMPLE_SKEW_SECONDS:
            return self._result(MetricQuality.ERROR, "SAMPLE_FROM_FUTURE", sampled_at=latest_time)
        if max(0.0, age_seconds) > DEFAULT_STALE_AFTER_SECONDS:
            return self._result(MetricQuality.STALE, "SAMPLE_EXPIRED", sampled_at=latest_time)
        if not math.isfinite(value):
            return self._result(MetricQuality.PARTIAL, "VALUE_SAMPLE_MISSING", sampled_at=latest_time)
        if sample_count < spec.minimum_samples:
            return self._result(MetricQuality.PARTIAL, "SAMPLE_COUNT_TOO_LOW", sampled_at=latest_time)
        return self._result(
            MetricQuality.CURRENT,
            "",
            value=value,
            sampled_at=latest_time,
        )

    def _result(
        self,
        quality: MetricQuality,
        reason_code: str,
        *,
        value: float | None = None,
        sampled_at: datetime | None = None,
    ) -> MetricResult:
        return MetricResult(
            value=value,
            quality=quality,
            sampled_at=sampled_at,
            queried_at=self.evaluated_at,
            reason_code=reason_code,
        )
