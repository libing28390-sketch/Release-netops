"""Trusted, fresh hardware component status derived from local SNMP samples."""

from __future__ import annotations

import logging
import math
import re
from datetime import datetime, timezone
from typing import Any, Mapping

from database import get_db_connection

logger = logging.getLogger(__name__)

_OPTICAL_TEMP_GROUP_RE = re.compile(
    r"(?:transceiver|xcvr|optical|optics|pluggable|sfp|qsfp|xfp|ddm|(?:^|[^a-z0-9])dom(?:[^a-z0-9]|$))",
    re.I,
)
_OPTICAL_TEMP_TEXT_RE = re.compile(
    r"(?:transceiver|xcvr|optical|optics|pluggable|tx\s*laser|rx\s*laser|"
    r"(?:^|[^a-z0-9])(?:sfp|qsfp|xfp|ddm|dom|fiber)(?:[^a-z0-9]|$)|"
    r"jnxdom|pmxcvrdom|ddmstatus|ddmifinfo)",
    re.I,
)
_ALERT_METRIC_COMPONENT_CLASSES = frozenset({"processor", "memory_pool", "temperature"})


def _alert_on_removed_components() -> bool:
    """Review #15: ``HARDWARE_ALERT_ON_COMPONENT_REMOVED`` (default on)."""
    import os

    return os.environ.get("HARDWARE_ALERT_ON_COMPONENT_REMOVED", "1").strip().casefold() not in {
        "0", "false", "no", "off",
    }


def _is_removed_redundant_component(sensor: Mapping[str, Any]) -> bool:
    """A fan/PSU that was sampled as present before and is now not_present.

    Slots that were empty since the first discovery never had a good sample
    (``last_success`` is NULL) and stay silent, so this does not turn empty
    bays into alerts; only a component that disappeared does.
    """
    return (
        str(sensor.get("discovery_status") or "").casefold() == "not_present"
        and str(sensor.get("lifecycle_status") or "").casefold() == "active"
        and sensor.get("last_success") not in (None, "")
    )


def _is_optical_transceiver_temperature(sensor: Mapping[str, Any]) -> bool:
    """Exclude optical transceiver/SFP/DOM temperatures from chassis temp alerts."""
    metadata = sensor.get("metadata") if isinstance(sensor.get("metadata"), Mapping) else {}
    if str(metadata.get("ent_physical_index_measured") or "").strip().casefold() == "ports":
        return True
    group_text = " ".join(
        str(value or "")
        for value in (
            sensor.get("group_name"),
            sensor.get("sensor_group"),
            metadata.get("group"),
            metadata.get("group_name"),
        )
        if value
    )
    if group_text and _OPTICAL_TEMP_GROUP_RE.search(group_text):
        return True
    detail_text = " ".join(
        str(value or "")
        for value in (
            sensor.get("name"),
            sensor.get("sensor_name"),
            sensor.get("entity_name"),
            sensor.get("source_id"),
            metadata.get("librenms_sensor_source"),
            metadata.get("value_oid"),
            metadata.get("table_oid"),
        )
        if value
    )
    return bool(detail_text and _OPTICAL_TEMP_TEXT_RE.search(detail_text))


def _parse_sample_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif value not in (None, ""):
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    else:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def summarize_hardware_component_statuses(
    sensors: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    include_metrics: bool = False,
    accept_previous_versions: bool = False,
) -> dict[str, str | float | None]:
    """Return the worst fresh trusted component states and peak alert metrics.

    ``accept_previous_versions`` keeps sensors from an older collection
    version usable while the device has not finished a current-version
    discovery (review #7).

    LibreNMS component-state mappings use 0=ok, 1=warning, 2=failed,
    3=unknown. Unknown or absent samples stay None so callers do not infer
    either a healthy recovery or a failure from missing data.

    Numeric alert peaks (`cpu_usage_max`, `memory_usage_max`, `temperature_max`)
    only consider fresh, active, trusted, `quality='good'` sensors and exclude
    optical transceiver temperatures so hot SFPs do not false-alarm chassis
    temperature rules.
    """
    from services.librenms_source_policy import is_trusted_hardware_sensor
    from services.snmp_hardware_poller_service import DISCOVERY_VERSION, hardware_stale_after_seconds

    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)
    current_time = current_time.astimezone(timezone.utc)
    status_codes = {0: "ok", 1: "warning", 2: "failed", 3: "unknown"}
    priorities = {"ok": 0, "unknown": 1, "warning": 2, "failed": 3}
    by_component: dict[str, list[str]] = {"fan_state": [], "power_supply_state": []}
    cpu_values: list[float] = []
    memory_values: list[float] = []
    temperature_values: list[float] = []
    saw_metric_class = False

    for sensor in sensors:
        if not isinstance(sensor, Mapping):
            continue
        component_class = str(sensor.get("component_class") or "").casefold()
        if component_class in _ALERT_METRIC_COMPONENT_CLASSES:
            saw_metric_class = True
        if component_class not in by_component and component_class not in _ALERT_METRIC_COMPONENT_CLASSES:
            continue
        metadata = sensor.get("metadata") if isinstance(sensor.get("metadata"), Mapping) else {}
        if (
            component_class in by_component
            and _is_removed_redundant_component(sensor)
            and (accept_previous_versions or str(metadata.get("collection_version") or "") == DISCOVERY_VERSION)
            and _alert_on_removed_components()
            and is_trusted_hardware_sensor(sensor)
        ):
            # Review #15: a removed redundant PSU/fan degrades the component
            # status to warning instead of being silently ignored.
            by_component[component_class].append("warning")
            continue
        if (
            not bool(sensor.get("enabled"))
            or str(sensor.get("lifecycle_status") or "").casefold() != "active"
            or (
                sensor.get("discovery_status") not in (None, "")
                and str(sensor.get("discovery_status")).casefold() != "present"
            )
            or str(sensor.get("last_quality") or "").casefold() != "good"
            or (
                not accept_previous_versions
                and str(metadata.get("collection_version") or "") != DISCOVERY_VERSION
            )
            or not is_trusted_hardware_sensor(sensor)
        ):
            continue
        sample_at = _parse_sample_time(sensor.get("last_success"))
        if sample_at is None or (current_time - sample_at).total_seconds() > hardware_stale_after_seconds(sensor):
            continue
        measurement_type = str(sensor.get("measurement_type") or "").casefold()
        try:
            numeric_value = float(sensor.get("last_value"))
        except (TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(numeric_value):
            continue

        if component_class in by_component:
            if measurement_type != "component_state" or not numeric_value.is_integer():
                continue
            status = status_codes.get(int(numeric_value))
            if status is not None:
                by_component[component_class].append(status)
        elif component_class == "processor" and measurement_type == "cpu_usage_percent":
            if 0.0 <= numeric_value <= 100.0:
                cpu_values.append(numeric_value)
        elif component_class == "memory_pool" and measurement_type == "memory_usage_percent":
            if 0.0 <= numeric_value <= 100.0:
                memory_values.append(numeric_value)
        elif component_class == "temperature" and measurement_type == "temperature_celsius":
            if not _is_optical_transceiver_temperature(sensor) and -50.0 <= numeric_value <= 200.0:
                temperature_values.append(numeric_value)

    def combine(values: list[str]) -> str | None:
        return max(values, key=lambda value: priorities[value]) if values else None

    result: dict[str, str | float | None] = {
        "fan_status": combine(by_component["fan_state"]),
        "psu_status": combine(by_component["power_supply_state"]),
    }
    if include_metrics or saw_metric_class:
        result["cpu_usage_max"] = max(cpu_values) if cpu_values else None
        result["memory_usage_max"] = max(memory_values) if memory_values else None
        result["temperature_max"] = max(temperature_values) if temperature_values else None
    return result


def current_hardware_component_statuses(
    conn: Any,
    device_id: str,
    *,
    include_metrics: bool = False,
) -> dict[str, str | float | None]:
    """Read one device's current hardware state using the caller's connection."""
    classes = (
        ("fan_state", "power_supply_state", "processor", "memory_pool", "temperature")
        if include_metrics
        else ("fan_state", "power_supply_state")
    )
    try:
        from services.snmp_hardware_inventory_service import device_has_current_discovery, list_hardware_sensors
        from services.snmp_hardware_poller_service import DISCOVERY_VERSION

        try:
            accept_previous_versions = not device_has_current_discovery(conn, str(device_id), DISCOVERY_VERSION)
        except Exception:
            accept_previous_versions = False
        sensors = [
            sensor
            for component_class in classes
            for sensor in list_hardware_sensors(
                conn,
                str(device_id),
                component_class=component_class,
                include_retired=False,
            )
        ]
        return summarize_hardware_component_statuses(
            sensors,
            include_metrics=include_metrics,
            accept_previous_versions=accept_previous_versions,
        )
    except Exception as exc:
        logger.debug(
            "Unable to read fresh trusted hardware component status for %s (%s)",
            device_id,
            type(exc).__name__,
        )
        empty: dict[str, str | float | None] = {"fan_status": None, "psu_status": None}
        if include_metrics:
            empty["cpu_usage_max"] = None
            empty["memory_usage_max"] = None
            empty["temperature_max"] = None
        return empty


def load_current_hardware_component_statuses(device_id: str) -> dict[str, str | float | None]:
    """Open and close a connection while reading one device's current status and alert metrics."""
    conn = get_db_connection()
    try:
        return current_hardware_component_statuses(conn, device_id, include_metrics=True)
    finally:
        conn.close()
