"""PostgreSQL persistence and Prometheus rendering for discovered hardware."""

from __future__ import annotations

import hashlib
import json
from itertools import islice
import math
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Any, Final, Iterable, Mapping, Sequence
import logging

logger = logging.getLogger(__name__)


_DISCOVERY_STATUSES = {"success", "partial", "failed", "unsupported", "not_found"}
_QUALITY_VALUES = {"good", "missing", "invalid", "stale", "unsupported_mapping"}
_PRESENCE_VALUES = {"present", "not_present"}
_SENSOR_SAMPLE_BATCH_SIZE = 500
_METRIC_EXPORT_EXCLUDED_MEASUREMENT_TYPES = frozenset({
    "voltage_volts",
    "current_amperes",
    "sensor_value",
})
_WHITELISTED_SENSOR_VALUE_CLASSES = frozenset({
    "count",
    "charge",
    "runtime",
    "humidity",
})
_WHITELISTED_ELECTRICAL_GROUPS_RE = re.compile(
    r"(?:transceiver|xcvr|sfp|qsfp|xfp|ddm|optical|optics|power[\s_-]*supply|psu|pem|ports)",
    re.I,
)
_PRESENCE_REPROBE_CLASSES = (
    "fan_state",
    "power_supply_state",
    "fan",
    "power_supply",
    "optical_power",
)


def is_sensor_poll_and_export_allowed(sensor: Mapping[str, Any]) -> bool:
    """Return whether a sensor is eligible for 60s polling and Prometheus export.

    Core hardware measurements are always allowed. High-cardinality generic
    ``sensor_value``, ``voltage_volts``, and ``current_amperes`` remain
    excluded unless matched by an explicit business/electrical whitelist:
    - ``sensor_value``: firewall/LB ``count``, UPS ``charge``/``runtime``, ``humidity``
    - ``voltage_volts`` / ``current_amperes``: ``transceiver`` or ``power_supply``
    """
    measurement_type = str(sensor.get("measurement_type") or "").strip().casefold()
    if measurement_type not in _METRIC_EXPORT_EXCLUDED_MEASUREMENT_TYPES:
        return True
    component_class = str(sensor.get("component_class") or "").strip().casefold()
    metadata = _decode_json_field(sensor.get("metadata", sensor.get("metadata_json")), fallback={})
    if not isinstance(metadata, Mapping):
        metadata = {}
    if measurement_type == "sensor_value":
        sensor_class = str(metadata.get("librenms_sensor_class") or "").strip().casefold()
        return (
            component_class in _WHITELISTED_SENSOR_VALUE_CLASSES
            or sensor_class in _WHITELISTED_SENSOR_VALUE_CLASSES
        )
    if str(metadata.get("ent_physical_index_measured") or "").strip().casefold() == "ports":
        return True
    group_blob = " ".join(
        str(value or "")
        for value in (
            component_class,
            sensor.get("group_name"),
            metadata.get("group"),
            metadata.get("group_name"),
            sensor.get("sensor_name"),
            sensor.get("entity_name"),
            sensor.get("source_id"),
        )
        if value
    )
    return bool(group_blob and _WHITELISTED_ELECTRICAL_GROUPS_RE.search(group_blob))
@dataclass(frozen=True, slots=True)
class _HardwareMetricContract:
    """One exported measurement's semantics and Prometheus representation."""

    family: str
    unit: str | None
    component_scope: str
    value_family: str
    help: str
    unit_label: str | None = None


@dataclass(frozen=True, slots=True)
class _HardwareMetricExportContract:
    """Shared identity, value-quality, and freshness contract for exports."""

    required_identity_labels: tuple[str, ...]
    authoritative_quality: str
    last_success_family: str


# Keyed by normalized measurement_type. ``unit=None`` means the original
# sensor.unit label supplies the unit and the numeric value is passed through.
# Scope is intentionally per component: processor CPU stays separate from
# system CPU, and memory-pool measurements stay separate from device memory.
_HARDWARE_METRIC_CONTRACTS: Final[Mapping[str, _HardwareMetricContract]] = MappingProxyType({
    "cpu_usage_percent": _HardwareMetricContract(
        family="nexora_hw_cpu_usage_percent", unit="percent",
        component_scope="one processor sensor; not a system CPU rollup",
        value_family="CPU utilization", help="CPU utilization percentage for one processor sensor.",
    ),
    "memory_used_bytes": _HardwareMetricContract(
        family="nexora_hw_memory_used_bytes", unit="bytes",
        component_scope="one memory pool; not a device-wide memory total",
        value_family="memory used", help="Memory used in bytes for one memory pool.",
    ),
    "memory_total_bytes": _HardwareMetricContract(
        family="nexora_hw_memory_total_bytes", unit="bytes",
        component_scope="one memory pool; not a device-wide memory total",
        value_family="memory capacity", help="Memory total in bytes for one memory pool.",
    ),
    "memory_usage_percent": _HardwareMetricContract(
        family="nexora_hw_memory_usage_percent", unit="percent",
        component_scope="one memory pool; not a device-wide memory percentage",
        value_family="memory utilization", help="Memory utilization percentage for one memory pool.",
    ),
    "temperature_celsius": _HardwareMetricContract(
        family="nexora_hw_temperature_celsius", unit="celsius",
        component_scope="one temperature sensor", value_family="temperature",
        help="Temperature in degrees Celsius for one sensor.",
    ),
    "fan_speed_rpm": _HardwareMetricContract(
        family="nexora_hw_fan_speed_rpm", unit="rpm",
        component_scope="one fan sensor", value_family="rotational speed",
        help="Fan speed in revolutions per minute for one fan sensor.",
    ),
    "fan_speed_percent": _HardwareMetricContract(
        family="nexora_hw_fan_speed_percent", unit="percent",
        component_scope="one fan sensor", value_family="fan utilization",
        help="Fan speed as a percentage for one fan sensor.",
    ),
    "component_state": _HardwareMetricContract(
        family="nexora_hw_component_state", unit="state code",
        component_scope="one hardware component", value_family="component state",
        help="Normalized state code for one hardware component.",
    ),
    "power_watts": _HardwareMetricContract(
        family="nexora_hw_power_watts", unit="watts",
        component_scope="one hardware power measurement", value_family="power",
        help="Power measurement in watts for one component sensor.",
    ),
    "voltage_volts": _HardwareMetricContract(
        family="nexora_hw_voltage_volts", unit="volts",
        component_scope="one explicitly allowed electrical component measurement",
        value_family="voltage", help="Voltage measurement in volts for one component sensor.",
    ),
    "current_amperes": _HardwareMetricContract(
        family="nexora_hw_current_amperes", unit="amperes",
        component_scope="one explicitly allowed electrical component measurement",
        value_family="current", help="Current measurement in amperes for one component sensor.",
    ),
    "optical_power_dbm": _HardwareMetricContract(
        family="nexora_hw_optical_power_dbm", unit="dBm",
        component_scope="one transceiver direction/channel sensor", value_family="optical power",
        help="Optical receive or transmit power in dBm for one transceiver channel.",
        unit_label="unit",
    ),
    "sensor_value": _HardwareMetricContract(
        family="nexora_hw_sensor_value", unit=None,
        component_scope="one vendor-defined hardware sensor", value_family="source-defined numeric value",
        help="Source-provided numeric sensor value, preserved without conversion; unit is in the unit label.",
        unit_label="unit",
    ),
    "wireless_sensor_value": _HardwareMetricContract(
        family="nexora_wireless_sensor_value", unit=None,
        component_scope="one controller, AP, radio, or BSS entity", value_family="source-defined wireless value",
        help="LibreNMS-compatible value for one wireless entity; source unit is preserved in the unit label.",
        unit_label="unit",
    ),
})

_COMPONENT_PRESENT_CONTRACT: Final[_HardwareMetricContract] = _HardwareMetricContract(
    family="nexora_hw_component_present", unit="boolean",
    component_scope="one hardware component with a recognized state description",
    value_family="component presence", help="Explicit hardware component presence state.",
)
_HARDWARE_DEVICE_LABELS = (
    "tenant_id", "asset_id", "device_id", "hostname", "site_name", "vendor", "platform", "role",
)
_HARDWARE_REQUIRED_IDENTITY_LABELS = (
    "tenant_id", "asset_id", "device_id", "sensor_key", "source_type", "data_origin",
    "component_class", "measurement_type",
)
_HARDWARE_SENSOR_IDENTITY_LABELS = (
    "sensor_key", "data_origin", "source_type", "component_class", "measurement_type",
    "native_instance_id", "native_device_id", "native_entity_id",
)
_HARDWARE_EXPORT_CONTRACT: Final[_HardwareMetricExportContract] = _HardwareMetricExportContract(
    required_identity_labels=_HARDWARE_REQUIRED_IDENTITY_LABELS,
    authoritative_quality="good",
    last_success_family="nexora_hw_sensor_last_success_timestamp_seconds",
)
_WIRELESS_INDEX_LABELS = (
    # These are the bounded AP/Radio/SSID labels consumed by the wireless
    # dashboards. Other discovery indexes remain represented by sensor_key/index.
    "ap_id", "ap_name", "ap_model", "ap_ip", "ap_mac", "radio_id", "ssid", "wlan_id",
)
_WIRELESS_AP_INFO_LABELS = ("ap_id", "ap_name", "ap_model", "ap_ip", "ap_mac")
_AUXILIARY_FAMILY_HELP = {
    "nexora_hw_sensor_info": "Discovered hardware sensor metadata.",
    "nexora_hw_sensor_quality": "Current quality state for a hardware sensor.",
    _HARDWARE_EXPORT_CONTRACT.last_success_family: "Unix timestamp of the last valid hardware sample, exposed separately from current value quality.",
    "nexora_hw_sensor_stale_age_seconds": "Seconds since the last valid sample for a hardware sensor.",
    # Review #16: the raw/described state lives on an info series so a state
    # change does not start a new nexora_hw_component_state series.
    "nexora_hw_component_state_info": "Current raw and described state of a hardware component sensor (value 1).",
}
_FAMILY_HELP: Final[Mapping[str, str]] = MappingProxyType({
    **_AUXILIARY_FAMILY_HELP,
    **{contract.family: contract.help for contract in _HARDWARE_METRIC_CONTRACTS.values()},
    _COMPONENT_PRESENT_CONTRACT.family: _COMPONENT_PRESENT_CONTRACT.help,
})


class HardwareInventoryError(ValueError):
    """Invalid hardware inventory data or persistence request."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _timestamp(value: Any, *, default: datetime | None = None) -> datetime:
    if value is None:
        if default is not None:
            return default
        return _utc_now()
    if isinstance(value, datetime):
        resolved = value
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            raise HardwareInventoryError("timestamp must not be empty")
        try:
            resolved = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError as exc:
            raise HardwareInventoryError("timestamp must be ISO-8601") from exc
    else:
        raise HardwareInventoryError("timestamp must be a datetime or ISO-8601 string")
    if resolved.tzinfo is None:
        resolved = resolved.replace(tzinfo=timezone.utc)
    return resolved.astimezone(timezone.utc)


def _clean_text(value: Any, *, field: str, limit: int = 500, required: bool = False) -> str:
    text = ("" if value is None else str(value)).strip()
    if required and not text:
        raise HardwareInventoryError(f"{field} must not be empty")
    return "".join(char for char in text if char >= " " or char in "\t\n\r")[:limit]


def _json_value(value: Any, *, field: str, default: Any) -> Any:
    if value is None:
        return default
    try:
        # Round-trip here rejects driver-specific objects and non-finite floats,
        # while producing a plain value that can be persisted as JSONB.
        return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise HardwareInventoryError(f"{field} must be JSON serializable") from exc


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _finite_number(value: Any, *, field: str, default: float | None = None) -> float | None:
    if value is None and default is None:
        return None
    try:
        number = float(default if value is None else value)
    except (TypeError, ValueError) as exc:
        raise HardwareInventoryError(f"{field} must be numeric") from exc
    if not math.isfinite(number):
        raise HardwareInventoryError(f"{field} must be finite")
    return number


def _row_value(row: Any, key: str, position: int) -> Any:
    try:
        return row[key]
    except (KeyError, TypeError, IndexError):
        return row[position]


def _canonical_index(value: Any) -> tuple[Any, str]:
    normalized = _json_value(value, field="index", default=[])
    return normalized, _json_text(normalized)


def build_sensor_key(
    source_type: str,
    component_class: str,
    measurement_type: str,
    index: Any,
    series_variant: str = "",
) -> str:
    """Return a stable key for one source, measurement, full index, and variant."""
    source = _clean_text(source_type, field="source_type", required=True).lower()
    component = _clean_text(component_class, field="component_class", required=True).lower()
    measurement = _clean_text(measurement_type, field="measurement_type", required=True).lower()
    variant = _clean_text(series_variant, field="series_variant", limit=100).lower()
    _, canonical = _canonical_index(index)
    identity = _json_text([source, component, measurement, json.loads(canonical), variant])
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]
    slug = re.sub(r"[^a-z0-9]+", "_", measurement).strip("_")[:28] or "measurement"
    return f"hw_{slug}_{digest}"


def _normalize_category_result(result: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(result, Mapping):
        raise HardwareInventoryError("each category result must be a mapping")
    source_type = _clean_text(result.get("source_type"), field="source_type", required=True).lower()
    component_class = _clean_text(result.get("component_class"), field="component_class", required=True).lower()
    status = _clean_text(result.get("status"), field="status", required=True).lower()
    if status not in _DISCOVERY_STATUSES:
        raise HardwareInventoryError(f"unsupported discovery status: {status}")
    coverage_complete = bool(result.get("coverage_complete", False)) and status in {"success", "not_found"}
    return {
        "source_type": source_type,
        "component_class": component_class,
        "status": status,
        "coverage_complete": coverage_complete,
        "reason_code": _clean_text(result.get("reason_code"), field="reason_code", limit=100),
        "reason": _clean_text(result.get("reason"), field="reason", limit=1000),
    }


def _normalize_sensor(sensor: Mapping[str, Any], observed_at: datetime) -> dict[str, Any]:
    if not isinstance(sensor, Mapping):
        raise HardwareInventoryError("each sensor must be a mapping")
    source_type = _clean_text(sensor.get("source_type"), field="source_type", required=True).lower()
    component_class = _clean_text(sensor.get("component_class"), field="component_class", required=True).lower()
    measurement_type = _clean_text(sensor.get("measurement_type"), field="measurement_type", required=True).lower()
    index, index_text = _canonical_index(sensor.get("index", []))
    index_labels = _json_value(sensor.get("index_labels"), field="index_labels", default={})
    states = _json_value(sensor.get("states"), field="states", default={})
    thresholds = _json_value(sensor.get("thresholds"), field="thresholds", default={})
    metadata = _json_value(sensor.get("metadata"), field="metadata", default={})
    if not isinstance(index_labels, dict):
        raise HardwareInventoryError("index_labels must be a JSON object")
    if not isinstance(states, (dict, list)):
        raise HardwareInventoryError("states must be a JSON object or array")
    if not isinstance(thresholds, (dict, list)):
        raise HardwareInventoryError("thresholds must be a JSON object or array")
    if not isinstance(metadata, dict):
        raise HardwareInventoryError("metadata must be a JSON object")
    variant_source = sensor.get("series_variant") or metadata.get("series_variant")
    if not variant_source and measurement_type == "cpu_usage_percent":
        variant_source = metadata.get("window") or "unknown"
    series_variant = _clean_text(variant_source, field="series_variant", limit=100).lower()
    presence_status = _clean_text(sensor.get("presence_status", "present"), field="presence_status").lower()
    if presence_status not in _PRESENCE_VALUES:
        raise HardwareInventoryError(f"unsupported presence_status: {presence_status}")
    oid = _clean_text(sensor.get("oid"), field="oid", limit=500)
    data_origin = _clean_text(
        sensor.get("data_origin") or ("librenms_native" if source_type == "librenms_native" else "legacy_snmp"),
        field="data_origin",
        required=True,
        limit=40,
    ).lower()
    native_instance_id = _clean_text(sensor.get("native_instance_id"), field="native_instance_id", limit=128)
    native_device_id = _clean_text(sensor.get("native_device_id"), field="native_device_id", limit=128)
    native_entity_id = _clean_text(sensor.get("native_entity_id"), field="native_entity_id", limit=200)
    if not oid and data_origin != "librenms_native":
        raise HardwareInventoryError("sensor oid must not be empty")
    if data_origin == "librenms_native" and not all((native_instance_id, native_device_id, native_entity_id)):
        raise HardwareInventoryError("native sensors require instance, device, and entity identity")
    scale = _finite_number(sensor.get("scale", 1), field="scale", default=1.0)
    offset = _finite_number(sensor.get("offset", 0), field="offset", default=0.0)
    assert scale is not None and offset is not None
    sensor_key = build_sensor_key(source_type, component_class, measurement_type, index, series_variant)
    initial_quality = _clean_text(sensor.get("quality", "missing"), field="quality").lower()
    if initial_quality not in _QUALITY_VALUES:
        raise HardwareInventoryError(f"unsupported sample quality: {initial_quality}")
    initial_value = _finite_number(sensor.get("value"), field="value")
    raw_value = sensor.get("raw_value")
    if raw_value is not None:
        raw_value = _clean_text(raw_value, field="raw_value", limit=500)
    sample_value_at = None
    if initial_value is not None or raw_value is not None:
        provided_sample_at = sensor.get("sample_at")
        if provided_sample_at is not None and str(provided_sample_at).strip():
            sample_value_at = _timestamp(provided_sample_at)
        elif data_origin != "librenms_native":
            # Legacy probes historically used collector time when their
            # payload omitted it. Native rows must not borrow API request time.
            sample_value_at = observed_at
        else:
            initial_value = None
            raw_value = None
            initial_quality = "missing"

    return {
        "source_type": source_type,
        "data_origin": data_origin,
        "native_instance_id": native_instance_id,
        "native_device_id": native_device_id,
        "native_entity_id": native_entity_id,
        "source_id": _clean_text(sensor.get("source_id"), field="source_id", limit=200),
        "component_class": component_class,
        "measurement_type": measurement_type,
        "series_variant": series_variant,
        "index": index,
        "index_text": index_text,
        "index_labels": index_labels,
        "sensor_key": sensor_key,
        "oid": oid,
        "unit": _clean_text(sensor.get("unit"), field="unit", limit=100),
        "scale": scale,
        "offset": offset,
        "states": states,
        "thresholds": thresholds,
        "metadata": metadata,
        "sensor_name": _clean_text(sensor.get("sensor_name"), field="sensor_name", limit=300),
        "entity_name": _clean_text(sensor.get("entity_name"), field="entity_name", limit=300),
        "group_name": _clean_text(sensor.get("group_name"), field="group_name", limit=200),
        "presence_status": presence_status,
        "value": initial_value,
        "raw_value": raw_value,
        "quality": initial_quality,
        "sample_at": sample_value_at,
    }


def _get_sensor_key(row: Mapping[str, Any]) -> str:
    return str(row.get("sensor_key") or build_sensor_key(
        str(row.get("source_type") or ""),
        str(row.get("component_class") or ""),
        str(row.get("measurement_type") or ""),
        row.get("index", row.get("index_json", [])),
        str(row.get("series_variant") or ""),
    ))


# Review #31: bound lock waits so a stuck writer surfaces as an error instead
# of an indefinitely blocked collection loop.
_HARDWARE_LOCK_TIMEOUT = "10s"
_HARDWARE_STATEMENT_TIMEOUT = "120s"


def _set_hardware_transaction_timeouts(conn) -> None:
    conn.execute(f"SET LOCAL lock_timeout = '{_HARDWARE_LOCK_TIMEOUT}'")
    conn.execute(f"SET LOCAL statement_timeout = '{_HARDWARE_STATEMENT_TIMEOUT}'")


def collection_version_predicate(alias: str = "s") -> str:
    """SQL predicate accepting the current collection version, or any version
    for a device whose current-version discovery has not landed yet (review #7).

    A device counts as rediscovered once it has a current-version capability
    result (success/partial/not_found) or any non-retired current-version
    sensor. Needs three parameters: the current version, three times.
    """
    if not alias:
        raise ValueError("alias is required: an unqualified device_id would bind to the subquery")
    prefix = f"{alias}."
    return (
        f"({prefix}metadata_json->>'collection_version' = ? OR ("
        "NOT EXISTS (SELECT 1 FROM snmp_hardware_capabilities cv_cur "
        f"WHERE cv_cur.device_id = {prefix}device_id AND cv_cur.discovery_version = ? "
        "AND cv_cur.last_status IN ('success', 'partial', 'not_found')) "
        "AND NOT EXISTS (SELECT 1 FROM snmp_hardware_sensors cv_sensor "
        f"WHERE cv_sensor.device_id = {prefix}device_id "
        "AND cv_sensor.metadata_json->>'collection_version' = ? "
        "AND cv_sensor.lifecycle_status <> 'retired')))"
    )


def device_has_current_discovery(conn, device_id: str, discovery_version: str) -> bool:
    """True once this device was rediscovered with the current version (review #7)."""
    row = conn.execute(
        """
        SELECT 1 WHERE EXISTS (
            SELECT 1 FROM snmp_hardware_capabilities
             WHERE device_id = ? AND discovery_version = ?
               AND last_status IN ('success', 'partial', 'not_found')
        ) OR EXISTS (
            SELECT 1 FROM snmp_hardware_sensors
             WHERE device_id = ? AND metadata_json->>'collection_version' = ?
               AND lifecycle_status <> 'retired'
        )
        """,
        (device_id, discovery_version, device_id, discovery_version),
    ).fetchone()
    return row is not None


def _active_count(conn, device_id: str, source_type: str, component_class: str) -> int:
    row = conn.execute(
        """
        SELECT COUNT(*)
          FROM snmp_hardware_sensors
         WHERE device_id = ? AND source_type = ? AND component_class = ?
           AND lifecycle_status = 'active' AND discovery_status = 'present' AND enabled = TRUE
        """,
        (device_id, source_type, component_class),
    ).fetchone()
    return int(_row_value(row, "count", 0) or 0)


def _upsert_sensor(conn, *, device: Mapping[str, Any], sensor: Mapping[str, Any], rule_version: str, run_id: str, observed_at: datetime) -> None:
    initial_last_success = sensor["sample_at"] if sensor["value"] is not None and sensor["quality"] == "good" else None
    conn.execute(
        """
        INSERT INTO snmp_hardware_sensors (
            sensor_id, tenant_id, asset_id, device_id, sensor_key, source_type, source_id,
            data_origin, native_instance_id, native_device_id, native_entity_id,
            component_class, measurement_type, series_variant, index_json, index_labels_json, oid, unit,
            scale, value_offset, states_json, thresholds_json, metadata_json, sensor_name,
            entity_name, group_name, rule_version, discovery_status, lifecycle_status,
            missing_success_count, last_missing_run_id, enabled, last_value, last_raw_value,
            last_quality, first_seen, last_seen, last_success, last_sample_at,
            last_run_id, created_at, updated_at
        ) VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?::jsonb, ?::jsonb, ?, ?, ?, ?, ?::jsonb, ?::jsonb, ?::jsonb,
            ?, ?, ?, ?, ?, 'active', 0, '', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
        ON CONFLICT (device_id, sensor_key)
        DO UPDATE SET
            tenant_id = EXCLUDED.tenant_id,
            asset_id = EXCLUDED.asset_id,
            source_id = EXCLUDED.source_id,
            data_origin = EXCLUDED.data_origin,
            native_instance_id = EXCLUDED.native_instance_id,
            native_device_id = EXCLUDED.native_device_id,
            native_entity_id = EXCLUDED.native_entity_id,
            index_labels_json = CASE
                WHEN EXCLUDED.metadata_json->>'rule_key' = 'wireless_h3c_comware'
                 AND EXCLUDED.metadata_json->>'wireless_sensor_class' = 'ap-state'
                THEN EXCLUDED.index_labels_json
                    || CASE
                        WHEN EXCLUDED.metadata_json->>'ap_name_enriched' = 'true' THEN '{}'::jsonb
                        ELSE jsonb_strip_nulls(jsonb_build_object(
                            'ap_name', COALESCE(
                                NULLIF(snmp_hardware_sensors.index_labels_json->>'ap_name', ''),
                                EXCLUDED.index_labels_json->>'ap_name'
                            )
                        ))
                    END
                    || CASE
                        WHEN EXCLUDED.metadata_json->>'ap_model_enriched' = 'true' THEN '{}'::jsonb
                        ELSE jsonb_strip_nulls(jsonb_build_object(
                            'ap_model', COALESCE(
                                NULLIF(snmp_hardware_sensors.index_labels_json->>'ap_model', ''),
                                NULLIF(EXCLUDED.index_labels_json->>'ap_model', '')
                            )
                        ))
                    END
                ELSE EXCLUDED.index_labels_json
            END,
            oid = EXCLUDED.oid,
            unit = EXCLUDED.unit,
            scale = EXCLUDED.scale,
            value_offset = EXCLUDED.value_offset,
            states_json = EXCLUDED.states_json,
            thresholds_json = EXCLUDED.thresholds_json,
            metadata_json = EXCLUDED.metadata_json,
            sensor_name = CASE
                WHEN EXCLUDED.metadata_json->>'rule_key' = 'wireless_h3c_comware'
                 AND EXCLUDED.metadata_json->>'wireless_sensor_class' = 'ap-state'
                 AND EXCLUDED.metadata_json->>'ap_name_enriched' = 'false'
                THEN COALESCE(NULLIF(snmp_hardware_sensors.sensor_name, ''), EXCLUDED.sensor_name)
                ELSE EXCLUDED.sensor_name
            END,
            entity_name = CASE
                WHEN EXCLUDED.metadata_json->>'rule_key' = 'wireless_h3c_comware'
                 AND EXCLUDED.metadata_json->>'wireless_sensor_class' = 'ap-state'
                 AND EXCLUDED.metadata_json->>'ap_name_enriched' = 'false'
                THEN COALESCE(NULLIF(snmp_hardware_sensors.entity_name, ''), EXCLUDED.entity_name)
                ELSE EXCLUDED.entity_name
            END,
            group_name = EXCLUDED.group_name,
            rule_version = EXCLUDED.rule_version,
            -- Review #35: a discovery can run for minutes. When a sample newer
            -- than this discovery's own read already updated presence, keep
            -- that newer presence/enabled state instead of the older snapshot.
            discovery_status = CASE
                WHEN snmp_hardware_sensors.last_sample_at IS NOT NULL
                 AND snmp_hardware_sensors.last_sample_at > COALESCE(EXCLUDED.last_sample_at, EXCLUDED.first_seen)
                THEN snmp_hardware_sensors.discovery_status
                ELSE EXCLUDED.discovery_status
            END,
            lifecycle_status = 'active',
            missing_success_count = 0,
            last_missing_run_id = '',
            enabled = CASE
                WHEN snmp_hardware_sensors.last_sample_at IS NOT NULL
                 AND snmp_hardware_sensors.last_sample_at > COALESCE(EXCLUDED.last_sample_at, EXCLUDED.first_seen)
                THEN snmp_hardware_sensors.enabled
                ELSE EXCLUDED.enabled
            END,
            last_value = CASE
                WHEN EXCLUDED.last_sample_at IS NOT NULL
                     AND (snmp_hardware_sensors.last_sample_at IS NULL
                          OR EXCLUDED.last_sample_at >= snmp_hardware_sensors.last_sample_at)
                     AND EXCLUDED.last_value IS NOT NULL
                THEN EXCLUDED.last_value ELSE snmp_hardware_sensors.last_value END,
            last_raw_value = CASE
                WHEN EXCLUDED.last_sample_at IS NOT NULL
                     AND (snmp_hardware_sensors.last_sample_at IS NULL
                          OR EXCLUDED.last_sample_at >= snmp_hardware_sensors.last_sample_at)
                     AND EXCLUDED.last_raw_value IS NOT NULL
                THEN EXCLUDED.last_raw_value ELSE snmp_hardware_sensors.last_raw_value END,
            last_quality = CASE
                WHEN EXCLUDED.last_sample_at IS NOT NULL
                     AND (snmp_hardware_sensors.last_sample_at IS NULL
                          OR EXCLUDED.last_sample_at >= snmp_hardware_sensors.last_sample_at)
                     AND (EXCLUDED.last_value IS NOT NULL OR EXCLUDED.last_raw_value IS NOT NULL)
                THEN EXCLUDED.last_quality ELSE snmp_hardware_sensors.last_quality END,
            first_seen = LEAST(snmp_hardware_sensors.first_seen, EXCLUDED.first_seen),
            last_seen = GREATEST(snmp_hardware_sensors.last_seen, EXCLUDED.last_seen),
            last_success = CASE
                WHEN EXCLUDED.last_success IS NULL THEN snmp_hardware_sensors.last_success
                WHEN snmp_hardware_sensors.last_success IS NULL THEN EXCLUDED.last_success
                ELSE GREATEST(snmp_hardware_sensors.last_success, EXCLUDED.last_success)
            END,
            last_sample_at = CASE
                WHEN EXCLUDED.last_sample_at IS NULL THEN snmp_hardware_sensors.last_sample_at
                WHEN snmp_hardware_sensors.last_sample_at IS NULL THEN EXCLUDED.last_sample_at
                ELSE GREATEST(snmp_hardware_sensors.last_sample_at, EXCLUDED.last_sample_at)
            END,
            last_run_id = EXCLUDED.last_run_id,
            updated_at = EXCLUDED.updated_at
        """,
        (
            str(uuid.uuid4()), device.get("tenant_id"), device.get("asset_id"), device["id"],
            sensor["sensor_key"], sensor["source_type"], sensor["source_id"],
            sensor["data_origin"], sensor["native_instance_id"] or None,
            sensor["native_device_id"] or None, sensor["native_entity_id"] or None,
            sensor["component_class"], sensor["measurement_type"], sensor["series_variant"],
            _json_text(sensor["index"]),
            _json_text(sensor["index_labels"]), sensor["oid"], sensor["unit"], sensor["scale"],
            sensor["offset"], _json_text(sensor["states"]), _json_text(sensor["thresholds"]),
            _json_text(sensor["metadata"]), sensor["sensor_name"], sensor["entity_name"],
            sensor["group_name"], rule_version, sensor["presence_status"],
            sensor["presence_status"] == "present", sensor["value"], sensor["raw_value"],
            sensor["quality"], observed_at, observed_at, initial_last_success,
            sensor["sample_at"], run_id,
            observed_at, observed_at,
        ),
    )


def _record_sensor_sample(
    conn,
    *,
    device_id: str,
    sensor_key: str,
    value: float | None,
    raw_value: str | None,
    quality: str,
    observed_at: datetime,
    presence_status: str | None = None,
) -> bool:
    presence_value = _normalize_sample_presence(quality, presence_status)
    existing = conn.execute(
        """
        SELECT last_sample_at FROM snmp_hardware_sensors
         WHERE device_id = ? AND sensor_key = ?
         FOR UPDATE
        """,
        (device_id, sensor_key),
    ).fetchone()
    if existing is None:
        return False
    previous_seen = _row_value(existing, "last_sample_at", 0)
    if previous_seen is not None and previous_seen > observed_at:
        # The target exists, but this older sample must not replace current data.
        return True

    cursor = conn.execute(
        """
        UPDATE snmp_hardware_sensors
           SET last_value = ?,
               last_raw_value = ?,
               last_quality = ?,
               last_seen = CASE WHEN last_seen IS NULL THEN ? ELSE GREATEST(last_seen, ?) END,
               last_sample_at = CASE
                   WHEN last_sample_at IS NULL THEN ? ELSE GREATEST(last_sample_at, ?) END,
               lifecycle_status = CASE WHEN ? = 'good' THEN 'active' ELSE lifecycle_status END,
               discovery_status = CASE
                   WHEN ? = 'good' AND ? <> '' THEN ? ELSE discovery_status END,
               missing_success_count = CASE WHEN ? = 'good' THEN 0 ELSE missing_success_count END,
               last_missing_run_id = CASE WHEN ? = 'good' THEN '' ELSE last_missing_run_id END,
               enabled = CASE
                   WHEN ? = 'good'
                    AND NOT (enabled = FALSE AND LOWER(BTRIM(COALESCE(discovery_status, ''))) = 'not_present' AND ? = 'not_present')
                   THEN TRUE
                   ELSE enabled END,
               last_success = CASE
                   WHEN ? <> 'good' THEN last_success
                   WHEN last_success IS NULL THEN ?
                   ELSE GREATEST(last_success, ?)
               END,
               updated_at = GREATEST(updated_at, ?)
         WHERE device_id = ? AND sensor_key = ?
        """,
        (
            value, raw_value, quality, observed_at, observed_at, observed_at, observed_at,
            quality, quality, presence_value, presence_value,
            quality, quality, quality, presence_value, quality,
            observed_at, observed_at, observed_at, device_id, sensor_key,
        ),
    )
    return int(getattr(cursor, "rowcount", 0) or 0) > 0


def _normalize_sample_presence(quality: str, presence_status: Any) -> str:
    presence_value = str(presence_status or ("present" if quality == "good" else "")).strip().casefold()
    if presence_value and presence_value not in _PRESENCE_VALUES:
        raise HardwareInventoryError(f"unsupported presence_status: {presence_value}")
    return presence_value


def _normalize_sensor_sample(
    *,
    device_id: Any,
    sensor_key: Any,
    value: Any,
    raw_value: Any,
    quality: Any,
    observed_at: Any,
    presence_status: Any = None,
) -> dict[str, Any]:
    resolved_value = _finite_number(value, field="value")
    quality_value = _clean_text(quality, field="quality", required=True).lower()
    if quality_value not in _QUALITY_VALUES:
        raise HardwareInventoryError(f"unsupported sample quality: {quality_value}")
    raw_text = None if raw_value is None else _clean_text(raw_value, field="raw_value", limit=500)
    return {
        "device_id": _clean_text(device_id, field="device_id", required=True),
        "sensor_key": _clean_text(sensor_key, field="sensor_key", required=True),
        "value": resolved_value,
        "raw_value": raw_text,
        "quality": quality_value,
        "observed_at": _timestamp(observed_at),
        "presence_status": _normalize_sample_presence(quality_value, presence_status),
    }


def _update_sensor_sample_batch(conn, samples: Sequence[Mapping[str, Any]]) -> int:
    """Update one bounded set of normalized sensor samples in PostgreSQL."""
    if not samples:
        return 0
    # Review #31: lock the target rows in (device_id, sensor_key) order first;
    # UPDATE ... FROM VALUES locks in plan order, which can deadlock with a
    # concurrent discovery of the same device.
    samples = sorted(samples, key=lambda item: (item["device_id"], item["sensor_key"]))
    key_values_sql = ", ".join(["(?, ?)"] * len(samples))
    conn.execute(
        f"""
        SELECT 1 FROM snmp_hardware_sensors
         WHERE (device_id, sensor_key) IN (VALUES {key_values_sql})
         ORDER BY device_id, sensor_key
         FOR UPDATE
        """,
        tuple(value for sample in samples for value in (sample["device_id"], sample["sensor_key"])),
    ).fetchall()
    # Explicitly type the numeric column: a chunk containing only NULL values
    # otherwise leaves PostgreSQL unable to infer the VALUES column type.
    values_sql = ", ".join(["(?, ?, CAST(? AS DOUBLE PRECISION), ?, ?, ?, ?)"] * len(samples))
    cursor = conn.execute(
        f"""
        UPDATE snmp_hardware_sensors AS sensor
           SET last_value = sample.value,
               last_raw_value = sample.raw_value,
               last_quality = sample.quality,
               last_seen = GREATEST(sensor.last_seen, sample.observed_at),
               last_sample_at = CASE
                   WHEN sensor.last_sample_at IS NULL THEN sample.observed_at
                   ELSE GREATEST(sensor.last_sample_at, sample.observed_at) END,
               lifecycle_status = CASE
                   WHEN sample.quality = 'good' THEN 'active' ELSE sensor.lifecycle_status END,
               discovery_status = CASE
                   WHEN sample.quality = 'good' AND sample.presence_status <> ''
                   THEN sample.presence_status ELSE sensor.discovery_status END,
               missing_success_count = CASE
                   WHEN sample.quality = 'good' THEN 0 ELSE sensor.missing_success_count END,
               last_missing_run_id = CASE
                   WHEN sample.quality = 'good' THEN '' ELSE sensor.last_missing_run_id END,
               enabled = CASE
                   WHEN sample.quality = 'good'
                    AND NOT (sensor.enabled = FALSE AND LOWER(BTRIM(COALESCE(sensor.discovery_status, ''))) = 'not_present' AND sample.presence_status = 'not_present')
                   THEN TRUE
                   ELSE sensor.enabled END,
               last_success = CASE
                   WHEN sample.quality <> 'good' THEN sensor.last_success
                   WHEN sensor.last_success IS NULL THEN sample.observed_at
                   ELSE GREATEST(sensor.last_success, sample.observed_at)
               END,
               updated_at = GREATEST(sensor.updated_at, sample.observed_at)
          FROM (VALUES {values_sql}) AS sample(
              device_id, sensor_key, value, raw_value, quality, observed_at, presence_status
          )
         WHERE sensor.device_id = sample.device_id
           AND sensor.sensor_key = sample.sensor_key
           AND (sensor.last_sample_at IS NULL OR sensor.last_sample_at <= sample.observed_at)
        """,
        tuple(
            value
            for sample in samples
            for value in (
                sample["device_id"],
                sample["sensor_key"],
                sample["value"],
                sample["raw_value"],
                sample["quality"],
                sample["observed_at"],
                sample["presence_status"],
            )
        ),
    )
    return max(0, int(getattr(cursor, "rowcount", 0) or 0))


def _retire_unseen_sensors(
    conn,
    *,
    device_id: str,
    source_type: str,
    component_class: str,
    seen_sensor_keys: set[str],
    run_id: str,
    observed_at: datetime,
) -> None:
    rows = conn.execute(
        """
        SELECT sensor_key, missing_success_count, last_missing_run_id,
               component_class, measurement_type, states_json, last_sample_at
          FROM snmp_hardware_sensors
         WHERE device_id = ? AND source_type = ? AND component_class = ?
           AND lifecycle_status <> 'retired'
         ORDER BY sensor_key
         FOR UPDATE
        """,
        (device_id, source_type, component_class),
    ).fetchall()
    for row in rows:
        sensor_key = str(_row_value(row, "sensor_key", 0))
        if sensor_key in seen_sensor_keys or str(_row_value(row, "last_missing_run_id", 2) or "") == run_id:
            continue
        missing_count = int(_row_value(row, "missing_success_count", 1) or 0) + 1
        if (
            str(_row_value(row, "component_class", 3) or "").casefold() == "wireless_access_point"
            and str(_row_value(row, "measurement_type", 4) or "").casefold() == "component_state"
        ):
            previous_sample_at = _row_value(row, "last_sample_at", 6)
            if previous_sample_at is not None and previous_sample_at > observed_at:
                # Do not let an older complete discovery snapshot replace a
                # newer recorded state.
                continue
            # A complete AP inventory snapshot that omits an existing AP does
            # not prove that AP was removed or disconnected. Keep its state
            # identity exportable and distinguish it from a reported state.
            states = _decode_json_field(_row_value(row, "states_json", 5), fallback={})
            if isinstance(states, list):
                states = [item for item in states if not (
                    isinstance(item, Mapping) and str(item.get("value") or "") == "not_reported"
                )]
                states.append({
                    "value": "not_reported",
                    "generic": "unknown",
                    "descr": "not_reported",
                })
            else:
                states = dict(states) if isinstance(states, Mapping) else {}
                states["not_reported"] = {"generic": "unknown", "descr": "not_reported"}
            conn.execute(
                """
                UPDATE snmp_hardware_sensors
                   SET states_json = ?::jsonb,
                       metadata_json = jsonb_set(
                           COALESCE(metadata_json, '{}'::jsonb),
                           '{poll_plan}',
                           ?::jsonb,
                           TRUE
                       ),
                       last_value = 3,
                       last_raw_value = 'not_reported',
                       last_quality = 'good',
                       missing_success_count = ?, last_missing_run_id = ?,
                       lifecycle_status = 'active', discovery_status = 'not_present',
                       enabled = TRUE,
                       last_success = CASE
                           WHEN last_success IS NULL THEN ? ELSE GREATEST(last_success, ?) END,
                       last_seen = CASE WHEN last_seen IS NULL THEN ? ELSE GREATEST(last_seen, ?) END,
                       last_sample_at = CASE
                           WHEN last_sample_at IS NULL THEN ? ELSE GREATEST(last_sample_at, ?) END,
                       updated_at = GREATEST(updated_at, ?)
                 WHERE device_id = ? AND sensor_key = ?
                """,
                (
                    _json_text(states), _json_text({"kind": "snapshot_only"}),
                    missing_count, run_id,
                    observed_at, observed_at, observed_at, observed_at,
                    observed_at, observed_at, observed_at, device_id, sensor_key,
                ),
            )
            continue
        # Review #8: the first complete miss only marks pending_retirement and
        # keeps sampling the sensor, so a one-off table gap cannot stop
        # collection for a full discovery interval. A good sample returns it
        # to active; a second complete miss retires and disables it.
        retired = missing_count >= 2
        conn.execute(
            """
            UPDATE snmp_hardware_sensors
               SET missing_success_count = ?, last_missing_run_id = ?,
                   lifecycle_status = ?,
                   enabled = CASE WHEN ? THEN FALSE ELSE enabled END,
                   updated_at = ?
             WHERE device_id = ? AND sensor_key = ?
            """,
            (
                missing_count, run_id, "retired" if retired else "pending_retirement",
                retired, observed_at, device_id, sensor_key,
            ),
        )


def upsert_discovery_run(
    conn,
    device_id: str,
    run_id: str,
    rule_version: str,
    sensors: Sequence[Mapping[str, Any]],
    category_results: Sequence[Mapping[str, Any]],
    observed_at: Any,
    *,
    started_at: Any = None,
    discovery_version: str = "",
    artifact_version: str = "",
) -> dict[str, Any]:
    """Persist one device's per-source/category discovery attempt atomically.

    ``category_results`` is authoritative for coverage. Sensors are upserted for
    successful/partial scopes. Retirement requires a complete result with
    ``coverage_complete=True``; this includes an authoritative empty
    ``not_found`` result. Two distinct complete runs must miss a sensor.
    The caller owns the connection transaction and should commit or roll back.
    """
    resolved_device_id = _clean_text(device_id, field="device_id", required=True)
    resolved_run_id = _clean_text(run_id, field="run_id", limit=200, required=True)
    resolved_rule_version = _clean_text(rule_version, field="rule_version", limit=200)
    at = _timestamp(observed_at)
    started = _timestamp(started_at, default=at)
    if started > at:
        raise HardwareInventoryError("started_at must not be later than observed_at")
    # Review #30: validate per source/category scope. A bad entry is dropped
    # and reported instead of rolling back the whole device's discovery.
    rejected: list[dict[str, Any]] = []

    def _reject(kind: str, scope: tuple[str, str] | None, reason: str, sensor_key: str = "") -> None:
        rejected.append({
            "kind": kind,
            "source_type": scope[0] if scope else "",
            "component_class": scope[1] if scope else "",
            "sensor_key": sensor_key,
            "reason": reason[:300],
        })

    def _raw_scope(item: Any) -> tuple[str, str] | None:
        if not isinstance(item, Mapping):
            return None
        source = str(item.get("source_type") or "").strip().lower()
        category = str(item.get("component_class") or "").strip().lower()
        return (source, category) if source and category else None

    results: list[dict[str, Any]] = []
    result_by_scope: dict[tuple[str, str], dict[str, Any]] = {}
    for raw_result in category_results:
        try:
            result = _normalize_category_result(raw_result)
        except (HardwareInventoryError, TypeError, ValueError) as exc:
            _reject("category_result", _raw_scope(raw_result), str(exc))
            continue
        scope = (result["source_type"], result["component_class"])
        if scope in result_by_scope:
            _reject("category_result", scope, "duplicate source/category scope; first result kept")
            continue
        result_by_scope[scope] = result
        results.append(result)
    if not results:
        reasons = "; ".join(item["reason"] for item in rejected[:3])
        raise HardwareInventoryError(
            "category_results must contain at least one valid result" + (f" ({reasons})" if reasons else "")
        )

    degraded_scopes: set[tuple[str, str]] = set()
    sensor_by_scope: dict[tuple[str, str], list[dict[str, Any]]] = {}
    identities: set[tuple[str, str, str, str, str]] = set()
    for raw_sensor in sensors:
        try:
            sensor = _normalize_sensor(raw_sensor, at)
        except (HardwareInventoryError, TypeError, ValueError) as exc:
            scope = _raw_scope(raw_sensor)
            _reject("sensor", scope, str(exc))
            if scope is not None:
                # Its key is unknown, so a complete scope must not retire anything.
                degraded_scopes.add(scope)
            continue
        scope = (sensor["source_type"], sensor["component_class"])
        result = result_by_scope.get(scope)
        if result is None:
            _reject("sensor", scope, "no matching category_results entry", sensor["sensor_key"])
            continue
        if result["status"] not in {"success", "partial"}:
            _reject("sensor", scope, f"scope status {result['status']} cannot contain sensors", sensor["sensor_key"])
            continue
        identity = (
            sensor["source_type"], sensor["component_class"],
            sensor["measurement_type"], sensor["index_text"], sensor["series_variant"],
        )
        if identity in identities:
            _reject("sensor", scope, "duplicate sensor identity; first sensor kept", sensor["sensor_key"])
            continue
        identities.add(identity)
        sensor_by_scope.setdefault(scope, []).append(sensor)

    for scope in degraded_scopes:
        result = result_by_scope.get(scope)
        if result is None or result["status"] not in {"success", "partial", "not_found"}:
            continue
        result["coverage_complete"] = False
        if result["status"] in {"success", "not_found"}:
            result["status"] = "partial" if sensor_by_scope.get(scope) else result["status"]
        result["reason_code"] = result["reason_code"] or "sensor_validation_failed"
        note = "some discovered sensors failed validation; retirement skipped"
        result["reason"] = (f"{result['reason']}; {note}" if result["reason"] else note)[:1000]
    if rejected:
        logger.warning(
            "Hardware discovery for device %s dropped %d invalid item(s): %s",
            resolved_device_id,
            len(rejected),
            "; ".join(
                f"{item['kind']} {item['source_type']}/{item['component_class']}: {item['reason']}"
                for item in rejected[:5]
            ),
        )

    _set_hardware_transaction_timeouts(conn)
    # Review #31: do not hold an exclusive lock on the devices row (the
    # reachability loop updates it). Serialize discoveries of one device with
    # a transaction advisory lock, keep the row from being deleted with
    # FOR KEY SHARE, and lock its existing sensors in sensor_key order, the
    # same order the sample batch uses, so the two cannot deadlock.
    conn.execute(
        "SELECT pg_advisory_xact_lock(hashtext(?))",
        (f"snmp_hardware_discovery:{resolved_device_id}",),
    )
    device_row = conn.execute(
        "SELECT id, tenant_id, asset_id FROM devices WHERE id = ? FOR KEY SHARE",
        (resolved_device_id,),
    ).fetchone()
    if device_row is None:
        raise HardwareInventoryError(f"device does not exist: {resolved_device_id}")
    conn.execute(
        "SELECT sensor_key FROM snmp_hardware_sensors WHERE device_id = ? ORDER BY sensor_key FOR UPDATE",
        (resolved_device_id,),
    ).fetchall()
    device = {
        "id": str(_row_value(device_row, "id", 0)),
        "tenant_id": _row_value(device_row, "tenant_id", 1),
        "asset_id": _row_value(device_row, "asset_id", 2),
    }

    accepted_scopes: set[tuple[str, str]] = set()
    replayed_scopes: list[dict[str, str]] = []
    stale_scopes: list[dict[str, str]] = []
    for result in results:
        scope = (result["source_type"], result["component_class"])
        discovered = sensor_by_scope.get(scope, [])
        cursor = conn.execute(
            """
            INSERT INTO snmp_hardware_discovery_runs (
                attempt_id, run_id, device_id, tenant_id, asset_id, source_type,
                component_class, status, coverage_complete, discovered_count,
                rule_version, discovery_version, artifact_version, reason_code,
                reason, started_at, finished_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (run_id, device_id, source_type, component_class) DO NOTHING
            RETURNING attempt_id
            """,
            (
                str(uuid.uuid4()), resolved_run_id, resolved_device_id, device["tenant_id"],
                device["asset_id"], result["source_type"], result["component_class"],
                result["status"], result["coverage_complete"], len(discovered),
                resolved_rule_version, _clean_text(discovery_version, field="discovery_version", limit=200),
                _clean_text(artifact_version, field="artifact_version", limit=200),
                result["reason_code"], result["reason"], started, at,
            ),
        )
        if cursor.fetchone() is None:
            replayed_scopes.append({"source_type": scope[0], "component_class": scope[1]})
            continue
        current = conn.execute(
            """
            SELECT last_attempt_at FROM snmp_hardware_capabilities
             WHERE device_id = ? AND source_type = ? AND component_class = ?
             FOR UPDATE
            """,
            (resolved_device_id, scope[0], scope[1]),
        ).fetchone()
        if current is not None and _row_value(current, "last_attempt_at", 0) > at:
            # Keep out-of-order results for diagnostics, but never let an older
            # run undo a newer inventory or capability state.
            stale_scopes.append({"source_type": scope[0], "component_class": scope[1]})
            continue
        accepted_scopes.add(scope)
        if result["status"] in {"success", "partial"}:
            for sensor in sorted(discovered, key=lambda item: item["sensor_key"]):
                if (
                    scope[1] == "wireless_access_point"
                    and sensor["measurement_type"] == "component_state"
                    and not result["coverage_complete"]
                ):
                    # AP state only changes on a complete AP inventory. Partial
                    # snapshots may still refresh independent child metrics.
                    continue
                _upsert_sensor(
                    conn,
                    device=device,
                    sensor=sensor,
                    rule_version=resolved_rule_version,
                    run_id=resolved_run_id,
                    observed_at=at,
                )
        if result["status"] in {"success", "not_found"} and result["coverage_complete"]:
            _retire_unseen_sensors(
                conn,
                device_id=resolved_device_id,
                source_type=scope[0],
                component_class=scope[1],
                seen_sensor_keys={sensor["sensor_key"] for sensor in discovered},
                run_id=resolved_run_id,
                observed_at=at,
            )

        active_count = _active_count(conn, resolved_device_id, scope[0], scope[1])
        conn.execute(
            """
            INSERT INTO snmp_hardware_capabilities (
                device_id, tenant_id, asset_id, source_type, component_class, last_status,
                coverage_complete, active_sensor_count, last_discovered_count, rule_version,
                discovery_version, artifact_version, last_run_id, last_attempt_at,
                last_success_at, reason_code, reason, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (device_id, source_type, component_class) DO UPDATE SET
                tenant_id = EXCLUDED.tenant_id,
                asset_id = EXCLUDED.asset_id,
                last_status = EXCLUDED.last_status,
                coverage_complete = EXCLUDED.coverage_complete,
                active_sensor_count = EXCLUDED.active_sensor_count,
                last_discovered_count = CASE
                    WHEN EXCLUDED.last_status IN ('success', 'partial')
                      OR (EXCLUDED.last_status = 'not_found' AND EXCLUDED.coverage_complete)
                    THEN EXCLUDED.last_discovered_count
                    ELSE snmp_hardware_capabilities.last_discovered_count
                END,
                rule_version = EXCLUDED.rule_version,
                discovery_version = EXCLUDED.discovery_version,
                artifact_version = EXCLUDED.artifact_version,
                last_run_id = EXCLUDED.last_run_id,
                last_attempt_at = EXCLUDED.last_attempt_at,
                last_success_at = CASE
                    WHEN EXCLUDED.last_status IN ('success', 'not_found') AND EXCLUDED.coverage_complete
                    THEN CASE
                        WHEN snmp_hardware_capabilities.last_success_at IS NULL
                        THEN EXCLUDED.last_attempt_at
                        ELSE GREATEST(snmp_hardware_capabilities.last_success_at, EXCLUDED.last_attempt_at)
                    END
                    ELSE snmp_hardware_capabilities.last_success_at
                END,
                reason_code = EXCLUDED.reason_code,
                reason = EXCLUDED.reason,
                updated_at = EXCLUDED.updated_at
            """,
            (
                resolved_device_id, device["tenant_id"], device["asset_id"], scope[0], scope[1],
                result["status"], result["coverage_complete"], active_count,
                len(discovered) if result["status"] in {"success", "partial"} else 0,
                resolved_rule_version, _clean_text(discovery_version, field="discovery_version", limit=200),
                _clean_text(artifact_version, field="artifact_version", limit=200), resolved_run_id,
                at, at if result["status"] in {"success", "not_found"} and result["coverage_complete"] else None,
                result["reason_code"], result["reason"], at,
            ),
        )

    return {
        "run_id": resolved_run_id,
        "device_id": resolved_device_id,
        "accepted_scopes": [
            {"source_type": source, "component_class": category}
            for source, category in sorted(accepted_scopes)
        ],
        "replayed_scopes": replayed_scopes,
        "stale_scopes": stale_scopes,
        "rejected": rejected,
        "results": [
            {
                "source_type": result["source_type"],
                "component_class": result["component_class"],
                "status": result["status"],
                "coverage_complete": result["coverage_complete"],
                "discovered_count": len(sensor_by_scope.get((result["source_type"], result["component_class"]), [])),
                "active_sensor_count": _active_count(conn, resolved_device_id, result["source_type"], result["component_class"]),
                "reason_code": result["reason_code"],
                "reason": result["reason"],
            }
            for result in results
        ],
    }


def record_sensor_sample(
    conn,
    device_id: str,
    sensor_key: str,
    value: Any,
    raw_value: Any,
    quality: str,
    observed_at: Any,
    presence_status: str | None = None,
) -> bool:
    """Store the latest normalized value and the corresponding raw value."""
    return _record_sensor_sample(
        conn,
        **_normalize_sensor_sample(
            device_id=device_id,
            sensor_key=sensor_key,
            value=value,
            raw_value=raw_value,
            quality=quality,
            observed_at=observed_at,
            presence_status=presence_status,
        ),
    )


def record_sensor_samples_batch(conn, samples: Iterable[Mapping[str, Any]]) -> int:
    """Persist normalized samples with bounded PostgreSQL multi-row updates.

    Samples are validated with the same rules as :func:`record_sensor_sample`.
    Missing targets and stale samples are skipped. The caller owns transaction
    commit and rollback behavior.
    """
    updated_count = 0
    iterator = iter(samples)
    timeouts_set = False
    while raw_chunk := list(islice(iterator, _SENSOR_SAMPLE_BATCH_SIZE)):
        if not timeouts_set:
            _set_hardware_transaction_timeouts(conn)
            timeouts_set = True
        normalized_chunk: list[dict[str, Any]] = []
        for sample in raw_chunk:
            if not isinstance(sample, Mapping):
                raise HardwareInventoryError("each sensor sample must be a mapping")
            normalized_chunk.append(
                _normalize_sensor_sample(
                    device_id=sample.get("device_id"),
                    sensor_key=sample.get("sensor_key"),
                    value=sample.get("value"),
                    raw_value=sample.get("raw_value"),
                    quality=sample.get("quality"),
                    observed_at=sample.get("observed_at"),
                    presence_status=sample.get("presence_status"),
                )
            )

        # PostgreSQL UPDATE ... FROM must not match a target row more than once.
        # Keep the last sample at the newest timestamp for each target, which
        # matches sequential record_sensor_sample calls within this chunk.
        newest_by_sensor: dict[tuple[str, str], dict[str, Any]] = {}
        for sample in normalized_chunk:
            key = (sample["device_id"], sample["sensor_key"])
            previous = newest_by_sensor.get(key)
            if previous is None or sample["observed_at"] >= previous["observed_at"]:
                newest_by_sensor[key] = sample
        updated_count += _update_sensor_sample_batch(conn, tuple(newest_by_sensor.values()))
    return updated_count


def mark_sensor_poll_success(conn, device_id: str, sensor_key: str, observed_at: Any) -> bool:
    """Advance last_success after a valid poll that did not change the value."""
    at = _timestamp(observed_at)
    target = conn.execute(
        """
        SELECT last_sample_at FROM snmp_hardware_sensors
         WHERE device_id = ? AND sensor_key = ?
         FOR UPDATE
        """,
        (device_id, sensor_key),
    ).fetchone()
    if target is None:
        return False
    previous_seen = _row_value(target, "last_sample_at", 0)
    if previous_seen is not None and previous_seen > at:
        return True
    cursor = conn.execute(
        """
        UPDATE snmp_hardware_sensors
           SET last_seen = CASE WHEN last_seen IS NULL THEN ? ELSE GREATEST(last_seen, ?) END,
               last_sample_at = CASE
                   WHEN last_sample_at IS NULL THEN ? ELSE GREATEST(last_sample_at, ?) END,
               last_success = CASE WHEN last_success IS NULL THEN ? ELSE GREATEST(last_success, ?) END,
               last_quality = 'good', lifecycle_status = 'active',
               discovery_status = 'present', missing_success_count = 0,
               last_missing_run_id = '', enabled = TRUE,
               updated_at = GREATEST(updated_at, ?)
         WHERE device_id = ? AND sensor_key = ?
        """,
        (at, at, at, at, at, at, at, device_id, sensor_key),
    )
    return int(getattr(cursor, "rowcount", 0) or 0) > 0


def _decode_json_field(value: Any, *, fallback: Any) -> Any:
    if value is None:
        return fallback
    if isinstance(value, (dict, list, int, float, bool)):
        return value
    try:
        return json.loads(str(value))
    except (TypeError, ValueError):
        return fallback


def list_hardware_sensors(
    conn,
    device_id: str,
    *,
    component_class: str | None = None,
    include_retired: bool = True,
) -> list[dict[str, Any]]:
    """Read inventory rows in a JSON-decoded, stable integration shape."""
    clauses = ["device_id = ?"]
    params: list[Any] = [_clean_text(device_id, field="device_id", required=True)]
    if component_class:
        clauses.append("component_class = ?")
        params.append(_clean_text(component_class, field="component_class", required=True).lower())
    if not include_retired:
        clauses.append("lifecycle_status <> 'retired'")
    rows = conn.execute(
        f"""
        SELECT * FROM snmp_hardware_sensors
         WHERE {' AND '.join(clauses)}
         ORDER BY component_class, source_type, sensor_name, sensor_key
        """,
        tuple(params),
    ).fetchall()
    json_fields = {
        "index_json": "index",
        "index_labels_json": "index_labels",
        "states_json": "states",
        "thresholds_json": "thresholds",
        "metadata_json": "metadata",
    }
    result: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        for database_field, public_field in json_fields.items():
            item[public_field] = _decode_json_field(item.pop(database_field, None), fallback={} if public_field != "index" else [])
        result.append(item)
    return result


def list_presence_reprobe_sensors(
    conn,
    device_id: str,
    *,
    cutoff: datetime,
    collection_version: str | None = None,
) -> list[dict[str, Any]]:
    """Return disabled `not_present` redundant component sensors due for a 10m presence re-probe."""
    class_placeholders = ", ".join("?" for _ in _PRESENCE_REPROBE_CLASSES)
    params: list[Any] = [
        _clean_text(device_id, field="device_id", required=True),
        *_PRESENCE_REPROBE_CLASSES,
        _timestamp(cutoff),
    ]
    version_clause = ""
    if collection_version:
        version_clause = "AND " + collection_version_predicate("snmp_hardware_sensors")
        params.extend((collection_version, collection_version, collection_version))
    rows = conn.execute(
        f"""
        SELECT * FROM snmp_hardware_sensors
         WHERE device_id = ?
           AND lifecycle_status = 'active'
           AND enabled = FALSE
           AND LOWER(BTRIM(COALESCE(discovery_status, ''))) = 'not_present'
           AND LOWER(BTRIM(COALESCE(component_class, ''))) IN ({class_placeholders})
           AND (last_sample_at IS NULL OR last_sample_at <= ?)
           {version_clause}
         ORDER BY component_class, sensor_key
        """,
        tuple(params),
    ).fetchall()
    json_fields = {
        "index_json": "index",
        "index_labels_json": "index_labels",
        "states_json": "states",
        "thresholds_json": "thresholds",
        "metadata_json": "metadata",
    }
    result: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        for database_field, public_field in json_fields.items():
            item[public_field] = _decode_json_field(
                item.pop(database_field, None),
                fallback={} if public_field != "index" else [],
            )
        result.append(item)
    return result


def list_hardware_metric_rows(
    conn,
    *,
    timings: dict[str, float] | None = None,
    collection_version: str | None = None,
) -> list[dict[str, Any]]:
    """Load active sensors eligible for Prometheus export with safe device labels."""
    from services.collection_plan_service import parse_collection_policy
    from services.snmp_collection_policy_service import is_vrp_hardware_sensor_allowed

    query_started = time.perf_counter() if timings is not None else 0.0
    rows = conn.execute(
        f"""
        SELECT s.tenant_id, s.asset_id, s.device_id, s.sensor_key,
               s.data_origin, s.native_instance_id, s.native_device_id, s.native_entity_id,
               s.source_type, s.source_id, s.component_class, s.measurement_type,
               s.series_variant, s.index_json, s.index_labels_json, s.states_json,
               s.metadata_json, s.sensor_name, s.entity_name, s.group_name,
               s.rule_version, s.discovery_status, s.lifecycle_status, s.enabled,
               s.unit, s.last_value, s.last_raw_value, s.last_quality, s.last_success,
               d.hostname, d.platform, d.vendor, d.role, d.collection_policy_json,
               d.tenant_id AS device_tenant_id, d.asset_id AS device_asset_id,
               COALESCE(NULLIF(si.site_name, ''), NULLIF(si.site_code, ''), NULLIF(d.site, ''), '') AS site_name
          FROM snmp_hardware_sensors s
          JOIN devices d ON d.id = s.device_id
          LEFT JOIN physical_assets pa ON pa.id = d.asset_id
          LEFT JOIN sites si ON si.id = COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''))
          WHERE s.lifecycle_status <> 'retired'
            AND (s.enabled = TRUE OR s.lifecycle_status = 'pending_retirement')
           AND s.data_origin IN ('librenms_native', 'legacy_snmp')
           {"AND " + collection_version_predicate("s") if collection_version else ""}
         ORDER BY s.device_id, s.component_class, s.sensor_key
        """,
        ((collection_version, collection_version, collection_version) if collection_version else ()),
    ).fetchall()
    if timings is not None:
        timings["sensor_query_ms"] = (time.perf_counter() - query_started) * 1000

    json_fields = {
        "index_json": ("index", []),
        "index_labels_json": ("index_labels", {}),
        "states_json": ("states", {}),
        "metadata_json": ("metadata", {}),
    }
    decode_started = time.perf_counter() if timings is not None else 0.0
    result: list[dict[str, Any]] = []
    optical_policies: dict[str, bool | None] = {}
    for row in rows:
        item = dict(row)
        policy = item.pop("collection_policy_json", None)
        device_id = str(item.get("device_id") or "")
        if device_id not in optical_policies:
            optical_policies[device_id] = parse_collection_policy(policy).get("snmp_optical_power")
        for db_field, (public_field, fallback) in json_fields.items():
            item[public_field] = _decode_json_field(item.get(db_field), fallback=fallback)
            item.pop(db_field, None)
        if str(item.get("lifecycle_status") or "").casefold() == "pending_retirement":
            # Keep the last successful value visible as stale while a second
            # independent complete discovery confirms absence. The sensor is
            # disabled for sampling, but it is not yet retired.
            item["last_quality"] = "stale"
        if not is_sensor_poll_and_export_allowed(item) or not is_vrp_hardware_sensor_allowed(
            item, platform=item.get("platform"), optical_power=optical_policies[device_id],
        ):
            continue
        item["tenant_id"] = item.pop("tenant_id", None) or item.pop("device_tenant_id", None)
        item["asset_id"] = item.pop("asset_id", None) or item.pop("device_asset_id", None) or item.get("device_id")
        result.append(item)
    if timings is not None:
        timings["sensor_decode_ms"] = (time.perf_counter() - decode_started) * 1000
    return result


def list_hardware_discovery_runs(
    conn,
    device_id: str,
    *,
    component_class: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """List per-source/category discovery attempts, newest first."""
    cap = max(1, min(int(limit), 500))
    clauses = ["device_id = ?"]
    params: list[Any] = [_clean_text(device_id, field="device_id", required=True)]
    if component_class:
        clauses.append("component_class = ?")
        params.append(_clean_text(component_class, field="component_class", required=True).lower())
    params.append(cap)
    rows = conn.execute(
        f"""
        SELECT * FROM snmp_hardware_discovery_runs
         WHERE {' AND '.join(clauses)}
         ORDER BY started_at DESC, attempt_id DESC
         LIMIT ?
        """,
        tuple(params),
    ).fetchall()
    return [dict(row) for row in rows]


def list_hardware_capabilities(conn, device_id: str) -> list[dict[str, Any]]:
    """Return the latest discovery state for each source/category pair."""
    rows = conn.execute(
        """
        SELECT * FROM snmp_hardware_capabilities
         WHERE device_id = ?
         ORDER BY component_class, source_type
        """,
        (_clean_text(device_id, field="device_id", required=True),),
    ).fetchall()
    return [dict(row) for row in rows]


def _prom_escape(value: Any) -> str:
    return str(value or "").replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _epoch_seconds(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return _timestamp(value).timestamp()
    except (HardwareInventoryError, OverflowError, OSError):
        return None


def _metric_value(value: Any) -> str | None:
    number = _finite_number(value, field="metric value")
    if number is None:
        return None
    if number == 0:
        return "0"
    return format(number, ".15g")


def _state_description(raw_value: Any, states: Any) -> str:
    raw_token = str(raw_value).strip()
    if isinstance(states, list):
        for item in states:
            if not isinstance(item, Mapping) or item.get("value") is None:
                continue
            if str(item.get("value")).strip() == raw_token:
                return _clean_text(item.get("descr") or item.get("description"), field="state description", limit=120)
    elif isinstance(states, Mapping):
        item = states.get(raw_token)
        if isinstance(item, Mapping):
            return _clean_text(item.get("descr") or item.get("description"), field="state description", limit=120)
    return ""


def _presence_metric_value(description: str) -> str | None:
    token = re.sub(r"[\s_-]+", " ", str(description).casefold()).strip()
    if any(value in token for value in ("not install", "not present", "not installed", "absent", "uninstalled")):
        return "0"
    if token in {"active", "installed", "present", "online", "running", "normal", "ok"}:
        return "1"
    return None


def _labels_text(labels: Mapping[str, Any], *, include_empty: bool = False) -> str:
    entries = [
        f'{name}="{_prom_escape(value)}"'
        for name, value in sorted(labels.items())
        if value is not None and (include_empty or str(value) != "")
    ]
    return "{" + ",".join(entries) + "}"


def render_hardware_metrics(sensors: Sequence[Mapping[str, Any]], device_labels: Mapping[str, Any]) -> str:
    """Render inventory metadata and current canonical values as Prometheus text.

    Values must already be normalized to the unit specified by the metric
    contract. Raw values and failure reasons are never emitted as labels.
    """
    if not isinstance(device_labels, Mapping):
        raise HardwareInventoryError("device_labels must be a mapping")
    lines_by_family: dict[str, list[tuple[str, str]]] = {}

    def add(
        family: str,
        labels: Mapping[str, Any],
        value: str,
        *,
        include_empty: bool = False,
    ) -> None:
        lines_by_family.setdefault(family, []).append((
            _labels_text(labels, include_empty=include_empty), value,
        ))

    for sensor in sensors:
        if not isinstance(sensor, Mapping):
            raise HardwareInventoryError("each renderer sensor must be a mapping")
        measurement_type = str(sensor.get("measurement_type") or "").strip().casefold()
        if not is_sensor_poll_and_export_allowed(sensor):
            continue
        lifecycle = str(sensor.get("lifecycle_status") or "active")
        if lifecycle == "retired" or (
            sensor.get("enabled") is False and lifecycle != "pending_retirement"
        ):
            continue
        # The caller supplies the authoritative device identity. Sensor rows
        # may fill missing identifiers for direct renderer callers, but must
        # never replace a populated device label with stale sensor data.
        base = {name: device_labels.get(name) for name in _HARDWARE_DEVICE_LABELS}
        for name in ("tenant_id", "asset_id", "device_id"):
            if base.get(name) in (None, "") and sensor.get(name) not in (None, ""):
                base[name] = sensor[name]
        sensor_key = _get_sensor_key(sensor)
        base["sensor_key"] = sensor_key
        for identity_label in _HARDWARE_SENSOR_IDENTITY_LABELS:
            if identity_label != "sensor_key":
                base[identity_label] = sensor.get(identity_label, "")
        for identity_label in _HARDWARE_EXPORT_CONTRACT.required_identity_labels:
            base.setdefault(identity_label, "")
        metadata = _decode_json_field(sensor.get("metadata", sensor.get("metadata_json")), fallback={})
        index_labels = _decode_json_field(sensor.get("index_labels", sensor.get("index_labels_json")), fallback={})
        component_is_wireless = str(sensor.get("component_class") or "").casefold().startswith("wireless_")
        has_wireless_index = isinstance(index_labels, dict) and any(
            index_labels.get(label_name) not in (None, "")
            for label_name in _WIRELESS_INDEX_LABELS
        )
        # Older LibreNMS mappings can attach AP identity labels to a normalized
        # non-wireless component class (for example fan_state). Treat those
        # records as wireless for the label budget and preserve their AP tags.
        is_wireless = component_is_wireless or has_wireless_index
        if isinstance(index_labels, dict):
            if index_labels.get("ent_physical_index") not in (None, ""):
                if not is_wireless:
                    base["ent_physical_index"] = index_labels["ent_physical_index"]
            if is_wireless:
                for label_name in _WIRELESS_INDEX_LABELS:
                    label_value = index_labels.get(label_name)
                    if label_value not in (None, ""):
                        base[label_name] = _clean_text(label_value, field=label_name, limit=120)
        if isinstance(metadata, dict):
            measured_entity_type = metadata.get("ent_physical_index_measured")
            if measured_entity_type and not is_wireless:
                base["measured_entity_type"] = measured_entity_type
        rule_version = sensor.get("rule_version")
        if rule_version and not is_wireless:
            base["rule_version"] = sensor.get("rule_version")
        explicit_window = metadata.get("window") if isinstance(metadata, dict) else None
        base["window"] = _clean_text(explicit_window, field="window", limit=100) or "unknown"

        # Use a declared info-label contract: device and sensor identity plus
        # labels used by Grafana's joins/selectors. The 5 AP identity labels are
        # retained for wireless sensors; the remaining wireless index fields
        # stay on value series where the dashboards consume them. This schema
        # has at most 27 labels even when every input field is populated.
        info_labels = {name: base.get(name) for name in _HARDWARE_DEVICE_LABELS}
        for name in _HARDWARE_SENSOR_IDENTITY_LABELS:
            info_labels[name] = base.get(name)
        for label_name in ("ent_physical_index", "measured_entity_type"):
            if base.get(label_name) not in (None, ""):
                info_labels[label_name] = base[label_name]
        for label_name, field_name in (
            ("source_id", "source_id"),
            ("sensor_name", "sensor_name"),
            ("group", "group_name"),
        ):
            info_labels[label_name] = sensor.get(field_name, "")
        index_value = _decode_json_field(sensor.get("index", sensor.get("index_json")), fallback=[])
        info_labels["index"] = _json_text(index_value)
        if rule_version not in (None, ""):
            info_labels["rule_version"] = rule_version
        if is_wireless:
            for label_name in _WIRELESS_AP_INFO_LABELS:
                if base.get(label_name) not in (None, ""):
                    info_labels[label_name] = base[label_name]
        else:
            for label_name, field_name in (
                ("entity_name", "entity_name"),
                ("unit", "unit"),
                ("discovery_status", "discovery_status"),
                ("lifecycle_status", "lifecycle_status"),
            ):
                info_labels[label_name] = sensor.get(field_name, "")
        add("nexora_hw_sensor_info", info_labels, "1")

        quality = str(sensor.get("last_quality") or "missing").lower()
        if quality not in _QUALITY_VALUES:
            quality = "invalid"
        quality_labels = dict(base)
        quality_labels["quality"] = quality
        add("nexora_hw_sensor_quality", quality_labels, "1")

        success_timestamp = _epoch_seconds(sensor.get("last_success"))
        if success_timestamp is not None:
            add(
                _HARDWARE_EXPORT_CONTRACT.last_success_family,
                base,
                _metric_value(success_timestamp) or "0",
            )
        stale_age_seconds = _metric_value(sensor.get("stale_age_seconds"))
        if stale_age_seconds is not None:
            add("nexora_hw_sensor_stale_age_seconds", base, stale_age_seconds)

        metric_contract = _HARDWARE_METRIC_CONTRACTS.get(measurement_type)
        if metric_contract is not None and quality == _HARDWARE_EXPORT_CONTRACT.authoritative_quality:
            value = _metric_value(sensor.get("last_value"))
            if value is not None:
                sample_labels = dict(base)
                if metric_contract.unit_label:
                    sample_labels[metric_contract.unit_label] = sensor.get(metric_contract.unit_label, "")
                if measurement_type == "wireless_sensor_value":
                    sample_labels["sensor_class"] = _clean_text(
                        metadata.get("wireless_sensor_class"), field="wireless sensor class", limit=64,
                    )
                if measurement_type == "component_state":
                    raw_state = sensor.get("last_raw_value")
                    state_description = _state_description(raw_state, sensor.get("states"))
                    if state_description:
                        state_labels = dict(sample_labels)
                        state_labels["raw_state"] = _clean_text(raw_state, field="raw state", limit=64)
                        state_labels["state_description"] = state_description
                        add("nexora_hw_component_state_info", state_labels, "1")
                        presence_value = _presence_metric_value(state_description)
                        if presence_value is not None:
                            add(_COMPONENT_PRESENT_CONTRACT.family, sample_labels, presence_value)
                add(metric_contract.family, sample_labels, value)

    output: list[str] = []
    for family in sorted(lines_by_family):
        output.append(f"# HELP {family} {_FAMILY_HELP[family]}")
        output.append(f"# TYPE {family} gauge")
        for labels_text, value in sorted(lines_by_family[family]):
            output.append(f"{family}{labels_text} {value}")
    return "\n".join(output) + ("\n" if output else "")


__all__ = [
    "HardwareInventoryError",
    "build_sensor_key",
    "is_sensor_poll_and_export_allowed",
    "upsert_discovery_run",
    "collection_version_predicate",
    "device_has_current_discovery",
    "record_sensor_sample",
    "record_sensor_samples_batch",
    "mark_sensor_poll_success",
    "list_hardware_sensors",
    "list_presence_reprobe_sensors",
    "list_hardware_metric_rows",
    "list_hardware_discovery_runs",
    "list_hardware_capabilities",
    "render_hardware_metrics",
]
