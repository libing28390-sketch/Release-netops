"""Bounded JSON-to-Prometheus normalization for vendor Dial-out messages."""

from __future__ import annotations

import json
import math
import re
from datetime import datetime, timezone
from typing import Any, Iterable


_METRIC_NAME = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]{0,199}$")
_METRIC_KEY = re.compile(r"^[a-zA-Z][a-zA-Z0-9_.-]{0,159}$")
_LABEL_NAME = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,99}$")
_XPATH_PREDICATE = re.compile(r"\[[^\]]*\]")
_MAX_JSON_BYTES = 4 * 1024 * 1024
_MAX_DEPTH = 32
_MAX_POINTS_PER_MESSAGE = 10_000
_MAX_CLOCK_SKEW_MS = 5 * 60 * 1000
_MAX_LABELS = 20
_CORE_LABEL_KEYS = (
    "tenant_id",
    "asset_id",
    "device_id",
    "subscription_id",
    "hostname",
    "vendor",
    "platform",
    "source_type",
    "source_path",
    "data_origin",
    "unit",
    "value_type",
    "quality",
)


class TelemetryPayloadError(ValueError):
    def __init__(self, message: str, code: str = "PAYLOAD_INVALID") -> None:
        super().__init__(message)
        self.code = code


def _escape_label(value: Any) -> str:
    # Review #22: truncate BEFORE escaping so the cut can never split an
    # escape sequence and produce a line vmagent rejects.
    return str(value)[:512].replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _parse_numeric_value(value: Any) -> float | None:
    """Accept native numbers and RFC 7951 string-encoded numbers safely."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        numeric = float(value)
        return numeric if math.isfinite(numeric) else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            numeric = float(text)
        except ValueError:
            return None
        return numeric if math.isfinite(numeric) else None
    return None


def _normalize_sensor_path(path: str) -> str:
    cleaned = _XPATH_PREDICATE.sub("", str(path or "").strip())
    return cleaned.strip("/").casefold()


def _source_path_matches(mapping: dict[str, Any], source_path: str) -> bool:
    candidates: list[str] = []
    raw_primary = str(mapping.get("source_path") or "").strip()
    if raw_primary:
        candidates.extend(part.strip() for part in raw_primary.split("|") if part.strip())
    extra_paths = mapping.get("source_paths")
    if isinstance(extra_paths, (list, tuple)):
        candidates.extend(str(part).strip() for part in extra_paths if str(part).strip())
    if not candidates:
        return True
    actual = _normalize_sensor_path(source_path)
    return any(_normalize_sensor_path(candidate) == actual for candidate in candidates)


def path_candidates(value: Any) -> list[str]:
    """Split a configured path (``a|b``) or list of paths into normalized candidates."""
    raw_items: list[str] = []
    if isinstance(value, (list, tuple, set)):
        raw_items = [str(item) for item in value]
    elif value is not None:
        raw_items = [str(value)]
    normalized: list[str] = []
    for item in raw_items:
        for part in item.split("|"):
            cleaned = _normalize_sensor_path(part)
            if cleaned and cleaned not in normalized:
                normalized.append(cleaned)
    return normalized


def path_filters_match(path_filters: Any, source_path: str) -> bool:
    """Review #43: one rule for subscription path filters everywhere.

    Empty filters match everything. Otherwise the received path matches when
    it equals any filter after removing XPath predicates, outer slashes and
    case; ``a|b`` filters list alternatives.
    """
    filters = path_candidates(path_filters)
    if not filters:
        return True
    return _normalize_sensor_path(source_path) in filters


def mapping_allowed_by_path_filters(mapping: dict[str, Any], path_filters: Any) -> bool:
    """True when a metric mapping's source path(s) overlap the subscription filters."""
    filters = path_candidates(path_filters)
    if not filters:
        return True
    if not isinstance(mapping, dict):
        return False
    mapping_paths = path_candidates(mapping.get("source_path"))
    extra = mapping.get("source_paths")
    if isinstance(extra, (list, tuple)):
        mapping_paths.extend(item for item in path_candidates(extra) if item not in mapping_paths)
    return any(path in filters for path in mapping_paths)


def _lookup_dict_key(mapping: dict[str, Any], token: str) -> tuple[bool, Any]:
    if token in mapping:
        return True, mapping[token]
    token_cf = token.casefold()
    for key, val in mapping.items():
        if not isinstance(key, str):
            continue
        if key.casefold() == token_cf:
            return True, val
        if ":" in key and key.split(":", 1)[1].casefold() == token_cf:
            return True, val
    return False, None


def _lookup_single_path(document: Any, expression: str) -> list[tuple[Any, dict[str, Any]]]:
    """Resolve a bounded JSON path expression such as ``a.b[*].c``."""
    normalized_expr = str(expression or "").replace("[*]", ".*").strip(".")
    tokens = [token for token in normalized_expr.split(".") if token]
    if not tokens:
        return []
    current: list[tuple[Any, dict[str, Any]]] = [(document, {"__parents": ()})]
    for idx, token in enumerate(tokens):
        has_more = idx < len(tokens) - 1
        next_values: list[tuple[Any, dict[str, Any]]] = []
        if token == "*":
            for value, labels in current:
                parents = tuple(labels.get("__parents") or ())
                if isinstance(value, list):
                    for index, item in enumerate(value):
                        next_values.append(
                            (item, {**labels, "index": index, "__object": item, "__parents": parents + (item,)})
                        )
                elif isinstance(value, dict):
                    if has_more:
                        nested_found = False
                        for key, item in value.items():
                            if isinstance(item, list):
                                nested_found = True
                                for index, elem in enumerate(item):
                                    next_values.append(
                                        (
                                            elem,
                                            {
                                                **labels,
                                                "key": key,
                                                "index": index,
                                                "__object": elem,
                                                "__parents": parents + (value, elem),
                                            },
                                        )
                                    )
                            elif isinstance(item, dict):
                                nested_found = True
                                next_values.append(
                                    (
                                        item,
                                        {
                                            **labels,
                                            "key": key,
                                            "__object": item,
                                            "__parents": parents + (value, item),
                                        },
                                    )
                                )
                        if not nested_found:
                            # Single-row XML-to-JSON object without a list wrapper.
                            next_values.append(
                                (value, {**labels, "__object": value, "__parents": parents + (value,)})
                            )
                    else:
                        for key, item in value.items():
                            next_values.append(
                                (item, {**labels, "key": key, "__object": item, "__parents": parents + (value,)})
                            )
        else:
            for value, labels in current:
                if isinstance(value, dict):
                    found, matched = _lookup_dict_key(value, token)
                    if found:
                        next_values.append((matched, labels))
        current = next_values
        if not current:
            break
    return current


def _lookup_path(document: Any, expression: str | Iterable[str]) -> Iterable[tuple[Any, dict[str, Any]]]:
    """Resolve one or more candidate JSON paths separated by ``|``."""
    if isinstance(expression, str):
        candidates = [part.strip() for part in expression.split("|") if part.strip()]
    else:
        candidates = [str(part).strip() for part in expression if str(part).strip()]
    for candidate in candidates:
        matches = _lookup_single_path(document, candidate)
        if matches:
            return matches
    return []


def _timestamp_ms(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        numeric = None
    if numeric is not None and math.isfinite(numeric) and numeric > 0:
        if numeric > 1e17:
            return int(numeric / 1e6)
        if numeric > 1e14:
            return int(numeric / 1e3)
        if numeric > 1e11:
            return int(numeric)
        if numeric > 1e8:
            return int(numeric * 1000)
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * 1000)


def _resolve_object_path(
    value: Any,
    path: str,
    *,
    parents: tuple[Any, ...] = (),
    document: Any = None,
) -> Any:
    if not path:
        return None
    candidates = [part.strip() for part in str(path).split("|") if part.strip()]
    search_targets: list[Any] = [value]
    for parent in reversed(parents):
        if parent is not value:
            search_targets.append(parent)
    if document is not None and document is not value:
        search_targets.append(document)
    for candidate in candidates:
        for target in search_targets:
            resolved = list(_lookup_single_path(target, candidate))
            if resolved and resolved[0][0] is not None:
                return resolved[0][0]
    return None


def _select_bounded_labels(
    core_labels: dict[str, Any],
    configured_label_keys: Iterable[str],
    all_labels: dict[str, Any],
    *,
    required_label_keys: Iterable[str] = (),
) -> dict[str, Any]:
    """Keep core and primary-key labels first before applying the 20-label cap."""
    selected: dict[str, Any] = {}
    required = tuple(dict.fromkeys(str(name) for name in required_label_keys))

    def _add(name: str) -> bool:
        if name in selected or len(selected) >= _MAX_LABELS:
            return name in selected
        val = all_labels.get(name)
        if val not in (None, ""):
            selected[name] = val
            return True
        return False

    for key in _CORE_LABEL_KEYS:
        if key in core_labels or key in all_labels:
            _add(key)
    for key in required:
        if not _add(key):
            raise TelemetryPayloadError(
                "telemetry sample is missing a required component identity label",
                "IDENTITY_LABEL_MISSING",
            )
    for key in configured_label_keys:
        _add(str(key))
    for key in sorted(all_labels):
        if len(selected) >= _MAX_LABELS:
            break
        _add(key)
    return selected


def normalize_message(
    *,
    payload: bytes,
    source_path: str,
    source_timestamp: Any,
    device: dict[str, Any],
    subscription: dict[str, Any],
) -> list[str]:
    if not isinstance(payload, bytes) or len(payload) > _MAX_JSON_BYTES:
        raise TelemetryPayloadError("telemetry JSON payload exceeds the configured byte limit")
    try:
        document = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TelemetryPayloadError("telemetry payload is not valid UTF-8 JSON") from exc
    if not isinstance(document, (dict, list)):
        raise TelemetryPayloadError("telemetry JSON root must be an object or array")

    mappings = subscription.get("metric_mappings") or []
    if not isinstance(mappings, list):
        raise TelemetryPayloadError("subscription metric_mappings must be an array")
    sample_time = _timestamp_ms(source_timestamp)
    if sample_time is None:
        timestamp_error = "SOURCE_TIMESTAMP_MISSING" if source_timestamp in (None, "") else "SOURCE_TIMESTAMP_INVALID"
        raise TelemetryPayloadError("telemetry source timestamp is missing or invalid", timestamp_error)
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    if abs(sample_time - now_ms) > _MAX_CLOCK_SKEW_MS:
        raise TelemetryPayloadError(
            "device timestamp is more than five minutes from collector time",
            "CLOCK_SKEW",
        )
    output: list[str] = []
    for mapping in mappings:
        if not isinstance(mapping, dict):
            continue
        if not _source_path_matches(mapping, source_path):
            continue
        metric_key = str(mapping.get("metric_key") or "").strip()
        source_field_candidates: list[str] = []
        raw_field = str(mapping.get("source_field") or "").strip()
        if raw_field:
            source_field_candidates.extend(part.strip() for part in raw_field.split("|") if part.strip())
        extra_fields = mapping.get("source_fields")
        if isinstance(extra_fields, (list, tuple)):
            source_field_candidates.extend(str(part).strip() for part in extra_fields if str(part).strip())
        if not _METRIC_KEY.fullmatch(metric_key) or not source_field_candidates:
            continue
        normalized_key = re.sub(r"[^a-zA-Z0-9_]", "_", metric_key).lower()
        metric_name = normalized_key if normalized_key.startswith("nexora_telemetry_") else f"nexora_telemetry_{normalized_key}"
        if not _METRIC_NAME.fullmatch(metric_name):
            continue
        declared_value_type = str(mapping.get("value_type") or "").strip().casefold()
        value_type = declared_value_type if declared_value_type in {"gauge", "counter"} else "unknown"
        declared_unit = str(mapping.get("unit") or "").strip()
        unit = declared_unit[:64] if declared_unit else "unknown"
        timestamp_semantics = str(mapping.get("source_timestamp_semantics") or "").strip().casefold()
        data_origin = str(device.get("protocol") or "").strip()[:64] or "unknown"
        support_status = str(mapping.get("support_status") or "UNKNOWN").strip().upper()
        counter_width_known = value_type != "counter"
        if value_type == "counter":
            try:
                counter_width_known = 1 <= int(mapping.get("counter_bits")) <= 64
            except (TypeError, ValueError):
                counter_width_known = False
        mapping_semantics_complete = (
            value_type != "unknown" and unit != "unknown"
            and timestamp_semantics == "sample" and data_origin != "unknown"
            and support_status in {"DOCUMENTED", "SAMPLE_VERIFIED", "DEVICE_VERIFIED"}
            and counter_width_known
        )
        primary_key_mapping = mapping.get("primary_key_mapping")
        values = list(_lookup_path(document, source_field_candidates))
        for value, wildcard_labels in values:
            if len(output) >= _MAX_POINTS_PER_MESSAGE:
                raise TelemetryPayloadError("telemetry message exceeds the sample count limit")
            numeric_value = _parse_numeric_value(value)
            if numeric_value is None:
                continue
            has_stable_identity = bool(primary_key_mapping) if isinstance(primary_key_mapping, dict) else False
            has_wildcard_identity = any(name in wildcard_labels for name in ("index", "key"))
            sample_quality = (
                "good"
                if mapping_semantics_complete and (has_stable_identity or not has_wildcard_identity)
                else "unknown_mapping"
            )
            transform = str(mapping.get("transform") or "identity").strip().casefold()
            transform_value = 1.0
            if transform.startswith("scale:"):
                try:
                    transform_value = float(transform.split(":", 1)[1])
                except ValueError:
                    raise TelemetryPayloadError("metric mapping contains an invalid scale transform") from None
            elif transform not in {"", "identity"}:
                raise TelemetryPayloadError("metric mapping transform is not supported by this decoder")
            normalized_value = numeric_value * transform_value
            core_labels: dict[str, Any] = {
                "tenant_id": device.get("tenant_id"),
                "asset_id": device.get("asset_id"),
                "device_id": device.get("device_id"),
                "subscription_id": subscription.get("id"),
                "hostname": device.get("hostname"),
                "vendor": device.get("vendor"),
                "platform": device.get("platform"),
                "source_type": "telemetry",
                "source_path": str(source_path or "")[:160],
                "data_origin": data_origin,
                "unit": unit,
                "value_type": value_type,
                "quality": sample_quality,
            }
            labels: dict[str, Any] = dict(core_labels)
            configured_labels: dict[str, Any] = {}
            if isinstance(mapping.get("labels"), dict):
                configured_labels.update(mapping["labels"])
            if isinstance(primary_key_mapping, dict):
                reserved_identity = set(primary_key_mapping).intersection(core_labels)
                if reserved_identity:
                    raise TelemetryPayloadError(
                        "primary key mapping uses a reserved telemetry identity label",
                        "IDENTITY_LABEL_CONFLICT",
                    )
                configured_labels.update(primary_key_mapping)
            current_object = wildcard_labels.get("__object", document)
            parents = tuple(wildcard_labels.get("__parents") or ())
            for label_name, json_path in configured_labels.items():
                if not _LABEL_NAME.fullmatch(str(label_name)):
                    continue
                if str(label_name) in core_labels:
                    continue
                label_value = _resolve_object_path(
                    current_object,
                    str(json_path),
                    parents=parents,
                    document=document,
                )
                if label_value is not None and isinstance(label_value, (str, int, float)) and not isinstance(label_value, bool):
                    labels[str(label_name)] = label_value
            for label_name, label_value in wildcard_labels.items():
                if str(label_name).startswith("__"):
                    continue
                safe_name = "telemetry_" + str(label_name)
                if _LABEL_NAME.fullmatch(safe_name):
                    labels.setdefault(safe_name, label_value)
            required_identity_labels = list(primary_key_mapping) if isinstance(primary_key_mapping, dict) else []
            if not required_identity_labels:
                if "index" in wildcard_labels:
                    required_identity_labels.append("telemetry_index")
                if "key" in wildcard_labels:
                    required_identity_labels.append("telemetry_key")
            bounded_labels = _select_bounded_labels(
                core_labels,
                configured_labels.keys(),
                labels,
                required_label_keys=required_identity_labels,
            )
            rendered_labels = ",".join(
                f'{name}="{_escape_label(val)}"'
                for name, val in sorted(bounded_labels.items())
                if val not in (None, "")
            )
            output.append(f"{metric_name}{{{rendered_labels}}} {normalized_value:.15g} {sample_time}")
    return output
