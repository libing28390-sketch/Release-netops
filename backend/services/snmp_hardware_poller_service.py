"""Nexora-native SNMP discovery and polling for normalized hardware inventory.

LibreNMS rule bundles are used only as local, versioned OID definitions. All
SNMP requests, discovery state, samples, and metrics remain inside Nexora.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from database import get_db_connection
from services.snmp_hardware_inventory_service import (
    build_sensor_key,
    collection_version_predicate,
    device_has_current_discovery,
    is_sensor_poll_and_export_allowed,
    list_hardware_sensors,
    list_presence_reprobe_sensors,
    upsert_discovery_run,
)

logger = logging.getLogger(__name__)

DISCOVERY_INTERVAL_SECONDS = 24 * 60 * 60
WIRELESS_DISCOVERY_INTERVAL_SECONDS = 3 * 60
PARTIAL_DISCOVERY_RETRY_SECONDS = 60 * 60
FAILED_DISCOVERY_RETRY_SECONDS = 15 * 60
WALK_TRUNCATED_REASON_CODE = "walk_truncated"
SAMPLE_INTERVAL_SECONDS = 60
PRESENCE_REPROBE_INTERVAL_SECONDS = 10 * 60
LIVE_RULE_PROBE_BUDGET_SECONDS = 8.0
DISCOVERY_VERSION = "nexora-librenms-rules-hardware-v8"
_POLL_EXCLUDED_MEASUREMENT_TYPES = frozenset({
    "voltage_volts",
    "current_amperes",
    "sensor_value",
})


def hardware_sample_interval_seconds() -> int:
    """Keep polling configurable without coupling it to discovery cadence."""
    try:
        interval = int(os.environ.get("SNMP_HARDWARE_SAMPLE_INTERVAL_SECONDS", SAMPLE_INTERVAL_SECONDS))
    except (TypeError, ValueError):
        interval = SAMPLE_INTERVAL_SECONDS
    return max(15, min(3600, interval))


def hardware_stale_after_seconds(sensor: Mapping[str, Any] | None = None) -> float:
    """Use one freshness threshold for diagnostics and time-series export."""
    metadata = (sensor or {}).get("metadata") or {}
    try:
        registered = float(metadata.get("poll_interval_seconds") or 0)
    except (TypeError, ValueError):
        registered = 0.0
    try:
        configured = float(os.environ.get("SNMP_HARDWARE_STALE_SECONDS", 180))
    except (TypeError, ValueError):
        configured = 180.0
    threshold = max(180.0, configured, 3.0 * max(hardware_sample_interval_seconds(), registered))
    poll_plan = metadata.get("poll_plan") if isinstance(metadata, Mapping) else None
    if isinstance(poll_plan, Mapping) and str(poll_plan.get("kind") or "").casefold() == "snapshot_only":
        # Snapshot-only sensors have no periodic sample to refresh last_success.
        # Keep their values until the next scheduled inventory discovery rather
        # than expiring them on the polling freshness window.
        threshold = max(threshold, DISCOVERY_INTERVAL_SECONDS + PARTIAL_DISCOVERY_RETRY_SECONDS)
    return threshold

_SERVER_PLATFORMS = {"linux", "ubuntu", "debian", "centos", "rhel", "redhat", "server"}


def _as_dict(row: Any) -> dict[str, Any]:
    if isinstance(row, Mapping):
        return dict(row)
    try:
        return dict(row)
    except (TypeError, ValueError):
        return {}


def _is_server_asset(device: Mapping[str, Any]) -> bool:
    asset_type = str(device.get("asset_type") or "").strip().casefold()
    platform = str(device.get("platform") or "").strip().casefold()
    category = str(device.get("device_category") or "").strip().casefold()
    return asset_type == "server" or platform in _SERVER_PLATFORMS or "server" in category


def _allows_wireless_discovery(device: Mapping[str, Any], *, os_key: str = "") -> bool:
    """VRP is shared by switches and wireless devices; use the asset classification."""
    platform = str(device.get("platform") or "").strip().casefold()
    is_vrp = os_key == "vrp" if os_key else platform in {"huawei_vrp", "huawei_vrpv8"}
    if not is_vrp:
        return True
    category = str(device.get("device_category") or "").strip().casefold()
    role = str(device.get("role") or "").strip().casefold()
    wireless_types = {"wireless_controller", "wireless_ap", "wireless_ac", "ac", "无线控制器", "无线接入点", "无线ap"}
    return category in wireless_types or role in wireless_types


def _version_key(value: Any) -> str:
    version = str(value or "2c").strip().casefold()
    if version in {"1", "v1"}:
        return "1"
    if version in {"2", "2c", "v2c"}:
        return "2c"
    if version in {"3", "v3", "snmpv3"}:
        return "3"
    return ""


def _collector_credentials_state(credentials: Mapping[str, Any], version: str) -> tuple[bool, str]:
    """Apply Vault's SNMPv3 validation even to legacy profiles without a flag."""
    community = str(credentials.get("community") or "").strip()
    configuration_error = str(credentials.get("configuration_error") or "").strip()
    configured = credentials.get("configured")
    if version == "3":
        from services.vault_service import snmpv3_profile_configuration_error

        validation_error = snmpv3_profile_configuration_error(credentials)
        if validation_error:
            configuration_error = configuration_error or validation_error
            configured = False
        elif configured is None:
            configured = True
    elif configured is None:
        configured = bool(community)
    return bool(configured) and not configuration_error, configuration_error


def _seconds_since(value: Any, now: datetime) -> float | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        raw = str(value).strip()
        if not raw:
            return None
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return max(0.0, (now - parsed.astimezone(timezone.utc)).total_seconds())


def _latest_discovery(device_id: str) -> dict[str, Any] | None:
    conn = get_db_connection()
    try:
        row = conn.execute(
            """
            SELECT last_status, last_attempt_at, discovery_version, reason_code
              FROM snmp_hardware_capabilities
             WHERE device_id = ? AND source_type <> 'librenms_native'
               AND component_class <> 'wireless_access_point'
             ORDER BY last_attempt_at DESC,
                      CASE last_status
                          WHEN 'failed' THEN 0
                          WHEN 'partial' THEN 1
                          WHEN 'unsupported' THEN 2
                          ELSE 3
                      END,
                      component_class
             LIMIT 1
            """,
            (device_id,),
        ).fetchone()
        if row is None:
            # A wireless-only device has no independent hardware capability
            # cadence. Fall back to its AP snapshot to avoid a full scan per tick.
            row = conn.execute(
                """
                SELECT last_status, last_attempt_at, discovery_version, reason_code
                  FROM snmp_hardware_capabilities
                 WHERE device_id = ? AND source_type <> 'librenms_native'
                 ORDER BY last_attempt_at DESC,
                          CASE last_status
                              WHEN 'failed' THEN 0
                              WHEN 'partial' THEN 1
                              WHEN 'unsupported' THEN 2
                              ELSE 3
                          END,
                          component_class
                 LIMIT 1
                """,
                (device_id,),
            ).fetchone()
        return _as_dict(row) if row else None
    finally:
        conn.close()


def _discovery_due(device_id: str, now: datetime) -> bool:
    latest = _latest_discovery(device_id)
    if not latest:
        return True
    if latest.get("discovery_version") != DISCOVERY_VERSION:
        return True
    status = str(latest.get("last_status") or "").casefold()
    if status in {"failed", "unsupported"}:
        interval = FAILED_DISCOVERY_RETRY_SECONDS
    elif status == "partial" and str(latest.get("reason_code") or "") == WALK_TRUNCATED_REASON_CODE:
        # Review #36: a table cut off by the row cap stays cut off on retry;
        # wait for the normal cycle (or a raised SNMP_HARDWARE_WALK_MAX_ROWS).
        interval = DISCOVERY_INTERVAL_SECONDS
    elif status == "partial":
        interval = PARTIAL_DISCOVERY_RETRY_SECONDS
    else:
        interval = DISCOVERY_INTERVAL_SECONDS
    age = _seconds_since(latest.get("last_attempt_at"), now)
    return age is None or age >= interval


def _tag_truncated_partials(category_results: list[dict[str, Any]], truncated_oids: list[str]) -> int:
    """Mark partial categories of a discovery that hit the walk row cap (review #36)."""
    if not truncated_oids:
        return 0
    tagged = 0
    unique = sorted(set(truncated_oids))
    note = (
        f"{len(unique)} table(s) hit the walk row cap ({', '.join(unique[:3])}); "
        "raise SNMP_HARDWARE_WALK_MAX_ROWS to collect all rows"
    )
    for result in category_results:
        if str(result.get("status") or "").casefold() != "partial":
            continue
        result["reason_code"] = WALK_TRUNCATED_REASON_CODE
        previous = str(result.get("reason") or "")
        result["reason"] = (f"{previous}; {note}" if previous else note)[:1000]
        tagged += 1
    return tagged


def _latest_wireless_discovery(device_id: str) -> dict[str, Any] | None:
    conn = get_db_connection()
    try:
        row = conn.execute(
            """
            SELECT last_status, last_attempt_at, discovery_version
              FROM snmp_hardware_capabilities
             WHERE device_id = ? AND component_class = 'wireless_access_point'
               AND source_type <> 'librenms_native'
             ORDER BY last_attempt_at DESC,
                      CASE last_status
                          WHEN 'failed' THEN 0
                          WHEN 'partial' THEN 1
                          WHEN 'unsupported' THEN 2
                          ELSE 3
                      END
             LIMIT 1
            """,
            (device_id,),
        ).fetchone()
        return _as_dict(row) if row else None
    finally:
        conn.close()


def _wireless_discovery_due(device_id: str, now: datetime) -> bool:
    """Refresh known AP inventories often without repeating full hardware walks."""
    latest = _latest_wireless_discovery(device_id)
    if not latest:
        return False
    if latest.get("discovery_version") != DISCOVERY_VERSION:
        return True
    status = str(latest.get("last_status") or "").casefold()
    if status in {"failed", "unsupported", "not_found"}:
        interval = FAILED_DISCOVERY_RETRY_SECONDS
    elif status == "partial":
        interval = min(PARTIAL_DISCOVERY_RETRY_SECONDS, WIRELESS_DISCOVERY_INTERVAL_SECONDS)
    else:
        interval = WIRELESS_DISCOVERY_INTERVAL_SECONDS
    age = _seconds_since(latest.get("last_attempt_at"), now)
    return age is None or age >= interval


def _load_active_sensors(device_id: str) -> list[dict[str, Any]]:
    from services.librenms_source_policy import (
        hardware_sensor_trust_cache_key,
        is_trusted_hardware_sensor,
    )

    conn = get_db_connection()
    try:
        rows = list_hardware_sensors(conn, device_id, include_retired=False)
        trust_by_provenance: dict[tuple[Any, ...], bool] = {}
        active_sensors: list[dict[str, Any]] = []
        current_discovery_ready: bool | None = None
        for row in rows:
            if row.get("enabled") is False:
                continue
            if not is_sensor_poll_and_export_allowed(row):
                continue
            if (row.get("metadata") or {}).get("collection_version") != DISCOVERY_VERSION:
                # Review #7: keep sampling the previous plan until this
                # device's current-version discovery has completed.
                if current_discovery_ready is None:
                    try:
                        current_discovery_ready = device_has_current_discovery(conn, device_id, DISCOVERY_VERSION)
                    except Exception as exc:
                        # Unknown upgrade state: keep the strict current-version filter.
                        logger.debug("Hardware discovery version lookup failed for %s (%s)", device_id, type(exc).__name__)
                        current_discovery_ready = True
                if current_discovery_ready:
                    continue

            trust_key = hardware_sensor_trust_cache_key(row)
            trusted = trust_by_provenance.get(trust_key)
            if trusted is None:
                trusted = is_trusted_hardware_sensor(row)
                trust_by_provenance[trust_key] = trusted
            if trusted:
                active_sensors.append(row)
        return active_sensors
    finally:
        conn.close()


def _load_due_presence_reprobe_sensors(device_id: str, now: datetime) -> list[dict[str, Any]]:
    """Load not_present redundant component sensors due for a 10-minute hot-plug re-probe."""
    from services.librenms_source_policy import (
        hardware_sensor_trust_cache_key,
        is_trusted_hardware_sensor,
    )

    cutoff = now - timedelta(seconds=PRESENCE_REPROBE_INTERVAL_SECONDS)
    conn = get_db_connection()
    try:
        rows = list_presence_reprobe_sensors(
            conn,
            device_id,
            cutoff=cutoff,
            collection_version=DISCOVERY_VERSION,
        )
        trust_by_provenance: dict[tuple[Any, ...], bool] = {}
        due_sensors: list[dict[str, Any]] = []
        for row in rows:
            if not is_sensor_poll_and_export_allowed(row) or _is_snapshot_only_sensor(row):
                continue
            trust_key = hardware_sensor_trust_cache_key(row)
            trusted = trust_by_provenance.get(trust_key)
            if trusted is None:
                trusted = is_trusted_hardware_sensor(row)
                trust_by_provenance[trust_key] = trusted
            if trusted:
                reprobe_row = dict(row)
                reprobe_row["_presence_reprobe"] = True
                due_sensors.append(reprobe_row)
        return due_sensors
    finally:
        conn.close()


def _is_snapshot_only_sensor(sensor: Mapping[str, Any]) -> bool:
    metadata = sensor.get("metadata")
    plan = metadata.get("poll_plan") if isinstance(metadata, Mapping) else None
    return (
        isinstance(plan, Mapping)
        and str(plan.get("kind") or "").strip().casefold() == "snapshot_only"
    )


def _poll_due(sensors: list[Mapping[str, Any]], now: datetime) -> bool:
    if not sensors:
        return False
    for sensor in sensors:
        if not is_sensor_poll_and_export_allowed(sensor) or _is_snapshot_only_sensor(sensor):
            continue
        age = _seconds_since(sensor.get("last_sample_at"), now)
        if age is None or age >= hardware_sample_interval_seconds():
            return True
    return False


def _device_sensor_poll_state(device_id: str, now: datetime) -> tuple[bool, bool]:
    """Check whether current inventory has any sensor and whether one is due.

    The frequent sampling loop uses this narrow aggregate query to avoid
    decoding every sensor's JSON metadata and resolving credentials on ticks
    where no sample is due.
    """
    cutoff = now - timedelta(seconds=hardware_sample_interval_seconds())
    conn = get_db_connection()
    try:
        row = conn.execute(
            """
            SELECT COUNT(*) > 0 AS has_active,
                   COALESCE(BOOL_OR(last_sample_at IS NULL OR last_sample_at <= ?), FALSE) AS has_due
              FROM snmp_hardware_sensors
             WHERE device_id = ?
               AND enabled IS TRUE
               AND LOWER(TRIM(COALESCE(metadata_json->'poll_plan'->>'kind', ''))) <> 'snapshot_only'
               AND (
                   LOWER(TRIM(COALESCE(measurement_type, ''))) NOT IN (
                       'voltage_volts', 'current_amperes', 'sensor_value'
                   )
                   OR (
                       LOWER(TRIM(COALESCE(measurement_type, ''))) IN ('voltage_volts', 'current_amperes')
                       AND (
                           LOWER(TRIM(COALESCE(component_class, ''))) IN ('transceiver', 'power_supply')
                           OR LOWER(TRIM(COALESCE(group_name, ''))) IN ('transceiver', 'power_supply')
                           OR LOWER(TRIM(COALESCE(metadata_json->>'ent_physical_index_measured', ''))) = 'ports'
                       )
                   )
                   OR (
                       LOWER(TRIM(COALESCE(measurement_type, ''))) = 'sensor_value'
                       AND (
                           LOWER(TRIM(COALESCE(component_class, ''))) IN ('count', 'charge', 'runtime', 'humidity')
                           OR LOWER(TRIM(COALESCE(group_name, ''))) IN ('count', 'charge', 'runtime', 'humidity')
                           OR LOWER(TRIM(COALESCE(metadata_json->>'librenms_sensor_class', ''))) IN ('count', 'charge', 'runtime', 'humidity')
                       )
                   )
               )
               AND {version_predicate}
            """.format(version_predicate=collection_version_predicate("snmp_hardware_sensors")),
            (cutoff, device_id, DISCOVERY_VERSION, DISCOVERY_VERSION, DISCOVERY_VERSION),
        ).fetchone()
        values = _as_dict(row)
        return bool(values.get("has_active")), bool(values.get("has_due"))
    finally:
        conn.close()


def _device_has_policy_due_sensor(device: Mapping[str, Any], now: datetime) -> bool:
    """Review #10: re-check due sensors against the VRP/optical policy.

    The aggregate SQL above is only a cheap pre-filter. The authoritative
    policy lives in ``is_vrp_hardware_sensor_allowed`` (one Python definition);
    a device whose only stale sensors are excluded by policy is not due.
    """
    from services.collection_plan_service import parse_collection_policy
    from services.snmp_collection_policy_service import is_vrp_hardware_sensor_allowed

    device_id = str(device.get("id") or "")
    cutoff = now - timedelta(seconds=hardware_sample_interval_seconds())
    optical_power = parse_collection_policy(device.get("collection_policy_json")).get("snmp_optical_power")
    conn = get_db_connection()
    try:
        rows = conn.execute(
            """
            SELECT component_class, measurement_type, group_name,
                   metadata_json->>'os_key' AS os_key
              FROM snmp_hardware_sensors
             WHERE device_id = ?
               AND enabled IS TRUE
               AND (last_sample_at IS NULL OR last_sample_at <= ?)
               AND {version_predicate}
            """.format(version_predicate=collection_version_predicate("snmp_hardware_sensors")),
            (device_id, cutoff, DISCOVERY_VERSION, DISCOVERY_VERSION, DISCOVERY_VERSION),
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        # The aggregate pre-check said "due" but no due row is visible now
        # (race or a different view): stay conservative and treat as due.
        return True
    for row in rows:
        values = _as_dict(row)
        sensor = {
            "component_class": values.get("component_class"),
            "measurement_type": values.get("measurement_type"),
            "group_name": values.get("group_name"),
            "metadata": {"os_key": values.get("os_key") or ""},
        }
        if is_vrp_hardware_sensor_allowed(sensor, platform=device.get("platform"), optical_power=optical_power):
            return True
    return False


async def _read_system_identity(
    ip: str,
    community: str | Mapping[str, Any],
    port: int,
    version: str,
) -> dict[str, str]:
    """Read all 5 standard MIB-2 system identity scalars in one multiget."""
    from services import snmp_service
    from services.snmp_service import (
        SYS_CONTACT,
        SYS_DESCR,
        SYS_LOCATION,
        SYS_NAME,
        SYS_OBJECT_ID,
    )

    fields = (
        ("sys_object_id", SYS_OBJECT_ID),
        ("sys_descr", SYS_DESCR),
        ("sys_name", SYS_NAME),
        ("sys_contact", SYS_CONTACT),
        ("sys_location", SYS_LOCATION),
    )
    # Review #17: production code no longer inspects whether helpers are
    # patched; tests mock the SNMP transport they exercise.
    oids = [oid for _field, oid in fields]
    try:
        batch = await snmp_service._snmp_get_many_versioned(ip, community, oids, port, version)
        if isinstance(batch, Mapping):
            return {
                field: str(batch.get(oid) or "").strip()
                for field, oid in fields
            }
    except Exception as exc:
        logger.debug("SNMP system identity multiget failed for %s (%s)", ip, type(exc).__name__)
        return {field: "" for field, _oid in fields}

    values = await asyncio.gather(
        *(snmp_service._snmp_get_versioned(ip, community, oid, port, version) for _field, oid in fields),
        return_exceptions=True,
    )
    return {
        field: ("" if isinstance(value, BaseException) or value is None else str(value).strip())
        for (field, _oid), value in zip(fields, values)
    }


def _resolve_identity_and_rule(
    *,
    device: Mapping[str, Any],
    sys_object_id: str,
    sys_descr: str,
    sys_name: str,
    sys_contact: str = "",
    sys_location: str = "",
    live_rule: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    from services.librenms_rule_service import resolve_rule
    from services.librenms_source_policy import verify_bundled_rule
    from services.snmp_discovery_service import resolve_snmp_vendor_identity

    conn = get_db_connection()
    try:
        identity = resolve_snmp_vendor_identity(
            conn,
            sys_object_id=sys_object_id,
            sys_descr=sys_descr,
            sys_name=sys_name,
            asset_vendor=device.get("vendor"),
            asset_platform=device.get("platform"),
            asset_model=device.get("model"),
        )
        if live_rule is not None:
            rule: dict[str, Any] | None = dict(live_rule)
        else:
            rule = resolve_rule(
                conn,
                {
                    "sys_object_id": sys_object_id,
                    "sys_descr": sys_descr,
                    "sys_name": sys_name,
                    "sys_contact": sys_contact,
                    "sys_location": sys_location,
                },
            )
        if str(identity.get("status") or "").casefold() == "conflict":
            rule = None
        elif ((rule or {}).get("identity_match") or {}).get("conflicts"):
            # Never select an arbitrary OS rule when multiple pinned LibreNMS
            # definitions match at the same score. Import identification
            # already fails closed on this condition; scheduled discovery must
            # use the same rule-selection contract.
            identity["status"] = "ambiguous"
            identity["reason_code"] = "ambiguous_librenms_rule"
            rule = None
        if rule and not verify_bundled_rule(rule):
            rule = None
        if rule:
            if str(identity.get("status") or "").casefold() != "identified":
                identity["status"] = "identified"
            identity["vendor"] = rule.get("vendor") or identity.get("vendor") or ""
            identity["platform"] = rule.get("platform") or identity.get("platform") or ""
            identity["os_key"] = rule.get("os_key") or ""
            identity["rule_id"] = rule.get("id") or ""
        identity["role"] = device.get("role") or ""
        identity["asset_platform"] = device.get("platform") or ""
        identity["model"] = identity.get("model") or device.get("model") or ""
        return identity, rule
    finally:
        conn.close()


async def _resolve_identity_and_rule_live(
    *,
    device: Mapping[str, Any],
    ip: str,
    community: str | Mapping[str, Any],
    port: int,
    version: str,
    sys_object_id: str,
    sys_descr: str,
    sys_name: str,
    sys_contact: str = "",
    sys_location: str = "",
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Resolve system identity and run bounded live SNMP identity probes when needed."""
    from services.snmp_discovery_service import _resolve_live_librenms_rule

    identity_probe = {
        "vendor": "",
        "platform": "",
        "sys_object_id": sys_object_id,
        "sys_descr": sys_descr,
        "sys_name": sys_name,
        "sys_contact": sys_contact,
        "sys_location": sys_location,
    }
    live_rule: dict[str, Any] | None = None
    try:
        live_rule = await asyncio.wait_for(
            _resolve_live_librenms_rule(
                ip=ip,
                community=community,
                port=port,
                snmp_version=version,
                identity=identity_probe,
            ),
            timeout=LIVE_RULE_PROBE_BUDGET_SECONDS,
        )
    except asyncio.TimeoutError:
        logger.debug(
            "Live LibreNMS identity probe timed out after %.1fs for %s",
            LIVE_RULE_PROBE_BUDGET_SECONDS,
            ip,
        )
    except Exception as exc:
        logger.debug("Live LibreNMS identity probe failed for %s (%s)", ip, type(exc).__name__)

    return await asyncio.to_thread(
        _resolve_identity_and_rule,
        device=device,
        sys_object_id=sys_object_id,
        sys_descr=sys_descr,
        sys_name=sys_name,
        sys_contact=sys_contact,
        sys_location=sys_location,
        live_rule=live_rule,
    )


def _deduplicate_sensor_aliases(
    sensors: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Merge repeated labels for the same sensor only when the sample agrees."""
    deduplicated: list[dict[str, Any]] = []
    positions: dict[str, int] = {}
    merged_count = 0

    def identity_key(sensor: Mapping[str, Any]) -> str:
        metadata = sensor.get("metadata") if isinstance(sensor.get("metadata"), Mapping) else {}
        measurement_type = str(sensor.get("measurement_type") or "").strip().casefold()
        variant = sensor.get("series_variant") or metadata.get("series_variant")
        if not variant and measurement_type == "cpu_usage_percent":
            variant = metadata.get("window") or "unknown"
        return build_sensor_key(
            str(sensor.get("source_type") or ""),
            str(sensor.get("component_class") or ""),
            measurement_type,
            sensor.get("index", []),
            str(variant or ""),
        )

    def sample_signature(sensor: Mapping[str, Any]) -> tuple[Any, ...]:
        return (
            str(sensor.get("oid") or "").strip(),
            sensor.get("value"),
            sensor.get("raw_value"),
            str(sensor.get("quality") or "missing").strip().casefold(),
            str(sensor.get("presence_status") or "present").strip().casefold(),
            sensor.get("sample_at"),
            sensor.get("scale", 1),
            sensor.get("offset", 0),
            sensor.get("states") or {},
            sensor.get("thresholds") or {},
        )

    def display_rank(sensor: Mapping[str, Any]) -> tuple[int, int, int]:
        name = str(sensor.get("sensor_name") or "").strip()
        normalized = name.casefold()
        generic = normalized.startswith(("power measurement ", "component state "))
        entity_name = str(sensor.get("entity_name") or "").strip()
        return (int(bool(name) and not generic), int(bool(name) and name != entity_name), len(name))

    for raw_sensor in sensors:
        sensor = dict(raw_sensor)
        key = identity_key(sensor)
        position = positions.get(key)
        if position is None:
            positions[key] = len(deduplicated)
            deduplicated.append(sensor)
            continue

        existing = deduplicated[position]
        if sample_signature(existing) != sample_signature(sensor):
            raise ValueError("Duplicate hardware sensor identity has conflicting sample data")
        if display_rank(sensor) > display_rank(existing):
            deduplicated[position] = sensor
        merged_count += 1

    return deduplicated, merged_count


def _persist_discovery(
    *,
    device_id: str,
    rule: Mapping[str, Any] | None,
    sensors: list[dict[str, Any]],
    category_results: list[dict[str, Any]],
    observed_at: datetime,
) -> dict[str, Any]:
    conn = get_db_connection()
    try:
        from services.librenms_source_policy import is_trusted_hardware_sensor

        trusted_sensors = []
        for sensor in sensors:
            if not is_trusted_hardware_sensor(sensor):
                continue
            trusted = dict(sensor)
            trusted["metadata"] = {
                **(sensor.get("metadata") or {}),
                "collection_version": DISCOVERY_VERSION,
                "poll_interval_seconds": hardware_sample_interval_seconds(),
            }
            trusted_sensors.append(trusted)
        trusted_sensors, merged_alias_count = _deduplicate_sensor_aliases(trusted_sensors)
        if merged_alias_count:
            logger.warning(
                "Merged %d duplicate hardware sensor alias row(s) for device %s before persistence",
                merged_alias_count,
                device_id,
            )
        rule_version = str((rule or {}).get("source_commit") or "bundled-snmp-rules")
        outcome = upsert_discovery_run(
            conn,
            device_id,
            uuid.uuid4().hex,
            rule_version,
            trusted_sensors,
            category_results,
            observed_at,
            discovery_version=DISCOVERY_VERSION,
            artifact_version=str((rule or {}).get("source_path") or "librenms-rule-unavailable"),
            started_at=observed_at,
        )
        # Keep history recoverable, but never keep polling a superseded plan.
        # Retirement follows accepted discovery, so a failed attempt cannot
        # remove the last valid inventory for this collection version.
        if trusted_sensors:
            conn.execute(
                """
                UPDATE snmp_hardware_sensors
                   SET enabled = FALSE, lifecycle_status = 'retired', updated_at = ?
                 WHERE device_id = ?
                   AND data_origin <> 'librenms_native'
                   AND metadata_json->>'collection_version' IS DISTINCT FROM ?
                """,
                (observed_at, device_id, DISCOVERY_VERSION),
            )
        conn.commit()
        return outcome
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _vrp_optical_power_enabled(device: Mapping[str, Any]) -> bool:
    from services.collection_plan_service import parse_collection_policy

    return parse_collection_policy(device.get("collection_policy_json")).get("snmp_optical_power") is True


async def _discover_device(
    *,
    device: Mapping[str, Any],
    ip: str,
    community: str | Mapping[str, Any],
    port: int,
    version: str,
    persist: bool = True,
    wireless_only: bool = False,
) -> dict[str, Any]:
    if wireless_only:
        return await _discover_wireless_device(
            device=device,
            ip=ip,
            community=community,
            port=port,
            version=version,
            persist=persist,
        )

    from services.librenms_rule_service import ensure_rules_available
    from services.snmp_hardware_probe_service import (
        FOCUSED_OS_ADAPTER_KEYS,
        probe_librenms_hardware,
        probe_librenms_os_hardware,
        start_walk_truncation_tracking,
    )

    truncated_oids = start_walk_truncation_tracking()
    await asyncio.to_thread(ensure_rules_available)
    sys_identity = await _read_system_identity(ip, community, port, version)
    sys_name = sys_identity.get("sys_name", "")
    sys_descr = sys_identity.get("sys_descr", "")
    sys_object_id = sys_identity.get("sys_object_id", "")
    sys_contact = sys_identity.get("sys_contact", "")
    sys_location = sys_identity.get("sys_location", "")
    observed_at = datetime.now(timezone.utc)
    identity, rule = await _resolve_identity_and_rule_live(
        device=device,
        ip=ip,
        community=community,
        port=port,
        version=version,
        sys_object_id=sys_object_id,
        sys_descr=sys_descr,
        sys_name=sys_name,
        sys_contact=sys_contact,
        sys_location=sys_location,
    )

    sensors: list[dict[str, Any]] = []
    category_results: list[dict[str, Any]] = []
    probe_errors: list[str] = []
    from services.collection_plan_service import parse_collection_policy

    optical_disabled = parse_collection_policy(device.get("collection_policy_json")).get("snmp_optical_power") is False
    split_vrp = (
        rule and str(rule.get("os_key") or "").strip().casefold() == "vrp"
        and str(identity.get("status") or "").casefold() != "conflict"
    )
    if rule and str(identity.get("status") or "").casefold() != "conflict":
        try:
            native = await probe_librenms_hardware(
                ip,
                community,
                port,
                rule=rule,
                identity=identity,
                version=version,
                **({"vrp_scope": "core"} if split_vrp else {}),
                **({"include_optical_power": False} if optical_disabled and not split_vrp else {}),
            )
            sensors.extend(native.get("sensors") or [])
            category_results.extend(native.get("category_results") or [])
        except Exception as exc:
            logger.warning("Rule-based hardware discovery failed for device %s (%s)", device.get("id"), type(exc).__name__)
            probe_errors.append(type(exc).__name__)
            category_results.append({
                "source_type": "nexora_snmp",
                "component_class": "rule_hardware",
                "status": "failed",
                "coverage_complete": False,
                "reason_code": "rule_hardware_probe_error",
                "reason": f"Rule-based hardware discovery failed: {type(exc).__name__}",
            })
        os_key = str(rule.get("os_key") or "").strip().casefold()
        if os_key in FOCUSED_OS_ADAPTER_KEYS:
            try:
                existing_vrp_cpu_suffixes = {
                    suffix
                    for sensor in sensors
                    if sensor.get("component_class") == "processor" and sensor.get("quality") == "good"
                    for suffix in (
                        str((sensor.get("metadata") or {}).get("index_suffix") or "").strip()
                        or ".".join(str(part) for part in (sensor.get("index") or ())),
                    )
                    if suffix
                } if os_key == "vrp" else None
                os_hardware = await probe_librenms_os_hardware(
                    ip,
                    community,
                    port,
                    rule=rule,
                    identity=identity,
                    version=version,
                    vrp_cpu_fallback=os_key == "vrp",
                    **({"existing_processor_suffixes": existing_vrp_cpu_suffixes} if os_key == "vrp" else {}),
                )
                sensors.extend(os_hardware.get("sensors") or [])
                category_results.extend(os_hardware.get("category_results") or [])
            except Exception as exc:
                logger.warning("LibreNMS OS hardware discovery failed for device %s (%s)", device.get("id"), type(exc).__name__)
                probe_errors.append(type(exc).__name__)
                category_results.append({
                    "source_type": "nexora_snmp",
                    "component_class": "librenms_os_rule",
                    "status": "failed",
                    "coverage_complete": False,
                    "reason_code": "librenms_os_hardware_probe_error",
                    "reason": f"LibreNMS OS hardware discovery failed: {type(exc).__name__}",
                })

        from services.librenms_wireless_rule_service import WIRELESS_RULE_OS_KEYS

        if os_key in WIRELESS_RULE_OS_KEYS and _allows_wireless_discovery(device, os_key=os_key):
            try:
                from services.librenms_wireless_rule_service import probe_librenms_wireless_hardware

                wireless = await probe_librenms_wireless_hardware(
                    ip,
                    community,
                    port,
                    rule=rule,
                    identity=identity,
                    version=version,
                )
                sensors.extend(wireless.get("sensors") or [])
                category_results.extend(wireless.get("category_results") or [])
            except Exception as exc:
                logger.warning("LibreNMS wireless discovery failed for device %s (%s)", device.get("id"), type(exc).__name__)
                probe_errors.append(type(exc).__name__)
                category_results.append({
                    "source_type": "nexora_snmp",
                    "component_class": "wireless_access_point",
                    "status": "failed",
                    "coverage_complete": False,
                    "reason_code": "librenms_mib_wireless_probe_error",
                    "reason": f"LibreNMS MIB wireless discovery failed: {type(exc).__name__}",
                })

    from services import snmp_standard_hardware_service

    standard_probe = snmp_standard_hardware_service.probe_standard_mib_hardware
    has_identity = bool(sys_object_id or sys_descr or sys_name)
    if (
        has_identity
        and str(identity.get("status") or "").casefold() != "conflict"
        and str(identity.get("reason_code") or "").casefold() != "ambiguous_librenms_rule"
        # Review #4: an exception in another source must not disable the
        # standard MIB fallback; it fills only categories still missing.
    ):
        try:
            standard_fallback = await standard_probe(
                ip,
                community,
                port,
                existing_sensors=sensors,
                identity=identity,
                version=version,
                **({"include_transceivers": False} if split_vrp or optical_disabled else {}),
                **({"core_only": True} if split_vrp else {}),
            )
            sensors.extend(standard_fallback.get("sensors") or [])
            category_results.extend(standard_fallback.get("category_results") or [])
        except Exception as exc:
            logger.warning("Standard MIB hardware fallback failed for device %s (%s)", device.get("id"), type(exc).__name__)
            category_results.append({
                "source_type": "standard_mib_fallback",
                "component_class": "hardware_inventory",
                "status": "failed",
                "coverage_complete": False,
                "reason_code": "standard_mib_fallback_error",
                "reason": f"Standard MIB hardware fallback failed: {type(exc).__name__}",
            })

    from services.librenms_source_policy import is_trusted_hardware_sensor, verify_bundled_rule
    sensors = [sensor for sensor in sensors if is_trusted_hardware_sensor(sensor)]

    if not category_results:
        has_identity = bool(sys_object_id or sys_descr or sys_name)
        ambiguous_rule = str(identity.get("reason_code") or "").casefold() == "ambiguous_librenms_rule"
        category_results.append({
            "source_type": "nexora_snmp",
            "component_class": "hardware_inventory",
            "status": "not_found" if rule else "unsupported" if has_identity else "failed",
            "coverage_complete": False,
            "reason_code": (
                "ambiguous_librenms_rule" if ambiguous_rule
                else "no_hardware_definition" if rule is None
                else "no_hardware_sensors"
            ),
            "reason": (
                "Multiple pinned LibreNMS OS definitions matched; discovery was skipped to avoid selecting the wrong rule"
                if ambiguous_rule
                else "No bundled hardware definition matched the observed SNMP identity"
                if rule is None and has_identity
                else "SNMP system identity could not be read"
                if not has_identity
                else "The matched definition returned no hardware sensor rows"
            ),
        })

    _tag_truncated_partials(category_results, truncated_oids)
    if persist:
        outcome = await asyncio.to_thread(
            _persist_discovery,
            device_id=str(device.get("id") or ""),
            rule=rule,
            sensors=sensors,
            category_results=category_results,
            observed_at=observed_at,
        )
        persisted_results = outcome.get("results") or []
    else:
        persisted_results = category_results

    if split_vrp:
        try:
            if _vrp_optical_power_enabled(device):
                optical = await probe_librenms_hardware(
                    ip, community, port, rule=rule, identity=identity,
                    version=version, vrp_scope="optical_power",
                )
                optical_results = optical.get("category_results") or []
                if optical_results:
                    optical_sensors = [
                        sensor for sensor in optical.get("sensors") or []
                        if is_trusted_hardware_sensor(sensor)
                    ]
                    if persist:
                        optical_outcome = await asyncio.to_thread(
                            _persist_discovery,
                            device_id=str(device.get("id") or ""),
                            rule=rule,
                            sensors=optical_sensors,
                            category_results=optical_results,
                            observed_at=observed_at,
                        )
                        optical_results = optical_outcome.get("results") or []
                    sensors.extend(optical_sensors)
                    persisted_results = [*persisted_results, *optical_results]
        except Exception as exc:
            probe_errors.append(type(exc).__name__)
            logger.warning("VRP optical power discovery failed for device %s (%s)", device.get("id"), type(exc).__name__)
    status = (
        "failed" if probe_errors and not sensors
        else "partial" if probe_errors
        else "success" if sensors
        else "no_sensors"
    )
    return {
        "status": status,
        "sensor_count": len(sensors),
        "category_results": persisted_results,
        "identity": {
            **identity,
            "sys_name": str(sys_name or ""),
            "sys_descr": str(sys_descr or ""),
            "sys_object_id": str(sys_object_id or ""),
        },
        "rule": ({
            "id": str(rule.get("id") or ""),
            "os_key": str(rule.get("os_key") or ""),
            "vendor": str(rule.get("vendor") or ""),
            "platform": str(rule.get("platform") or ""),
            "source_path": str(rule.get("discovery_source_path") or rule.get("source_path") or ""),
            "source_commit": str(rule.get("source_commit") or ""),
        } if rule else None),
        "rule_verified": bool(rule and verify_bundled_rule(rule)),
        "sensors": sensors if not persist else [],
    }


async def _discover_wireless_device(
    *,
    device: Mapping[str, Any],
    ip: str,
    community: str | Mapping[str, Any],
    port: int,
    version: str,
    persist: bool = True,
) -> dict[str, Any]:
    """Refresh only a known controller's complete AP snapshot."""
    from services.librenms_rule_service import ensure_rules_available
    from services.librenms_wireless_rule_service import (
        WIRELESS_RULE_OS_KEYS,
        probe_librenms_wireless_hardware,
    )

    await asyncio.to_thread(ensure_rules_available)
    sys_identity = await _read_system_identity(ip, community, port, version)
    sys_name = sys_identity.get("sys_name", "")
    sys_descr = sys_identity.get("sys_descr", "")
    sys_object_id = sys_identity.get("sys_object_id", "")
    sys_contact = sys_identity.get("sys_contact", "")
    sys_location = sys_identity.get("sys_location", "")
    observed_at = datetime.now(timezone.utc)
    identity, rule = await _resolve_identity_and_rule_live(
        device=device,
        ip=ip,
        community=community,
        port=port,
        version=version,
        sys_object_id=sys_object_id,
        sys_descr=sys_descr,
        sys_name=sys_name,
        sys_contact=sys_contact,
        sys_location=sys_location,
    )

    sensors: list[dict[str, Any]] = []
    category_results: list[dict[str, Any]] = []
    probe_errors: list[str] = []
    os_key = str((rule or {}).get("os_key") or "").strip().casefold()
    if not _allows_wireless_discovery(device, os_key=os_key):
        return {"status": "skipped", "sensor_count": 0, "category_results": [], "sensors": []}
    if rule and str(identity.get("status") or "").casefold() != "conflict" and os_key in WIRELESS_RULE_OS_KEYS:
        try:
            wireless = await probe_librenms_wireless_hardware(
                ip,
                community,
                port,
                rule=rule,
                identity=identity,
                version=version,
            )
            sensors = [
                sensor for sensor in wireless.get("sensors") or []
                if sensor.get("component_class") == "wireless_access_point"
            ]
            category_results = [
                result for result in wireless.get("category_results") or []
                if result.get("component_class") == "wireless_access_point"
            ]
        except Exception as exc:
            logger.warning("LibreNMS wireless AP refresh failed for device %s (%s)", device.get("id"), type(exc).__name__)
            probe_errors.append(type(exc).__name__)
            category_results.append({
                "source_type": "librenms_mib_rule",
                "component_class": "wireless_access_point",
                "status": "failed",
                "coverage_complete": False,
                "reason_code": "librenms_mib_wireless_probe_error",
                "reason": f"LibreNMS wireless AP refresh failed: {type(exc).__name__}",
            })
    else:
        category_results.append({
            "source_type": "librenms_mib_rule",
            "component_class": "wireless_access_point",
            "status": "unsupported",
            "coverage_complete": False,
            "reason_code": "wireless_rule_unavailable",
            "reason": "The current pinned rule does not expose a wireless AP inventory.",
        })

    from services.librenms_source_policy import is_trusted_hardware_sensor
    sensors = [sensor for sensor in sensors if is_trusted_hardware_sensor(sensor)]
    if not category_results:
        category_results.append({
            "source_type": "librenms_mib_rule",
            "component_class": "wireless_access_point",
            "status": "unsupported",
            "coverage_complete": False,
            "reason_code": "wireless_ap_scope_missing",
            "reason": "The wireless probe returned no AP inventory coverage result.",
        })

    if persist:
        outcome = await asyncio.to_thread(
            _persist_discovery,
            device_id=str(device.get("id") or ""),
            rule=rule,
            sensors=sensors,
            category_results=category_results,
            observed_at=observed_at,
        )
        persisted_results = outcome.get("results") or []
    else:
        persisted_results = category_results

    ap_result = next((item for item in persisted_results if item.get("component_class") == "wireless_access_point"), {})
    status = str(ap_result.get("status") or "failed")
    if probe_errors and sensors:
        status = "partial"
    elif probe_errors:
        status = "failed"
    return {
        "status": status,
        "sensor_count": len(sensors),
        "category_results": persisted_results,
        "identity": {
            **identity,
            "sys_name": str(sys_name or ""),
            "sys_descr": str(sys_descr or ""),
            "sys_object_id": str(sys_object_id or ""),
        },
        "rule": ({
            "id": str(rule.get("id") or ""),
            "os_key": str(rule.get("os_key") or ""),
            "vendor": str(rule.get("vendor") or ""),
            "platform": str(rule.get("platform") or ""),
            "source_path": str(rule.get("discovery_source_path") or rule.get("source_path") or ""),
            "source_commit": str(rule.get("source_commit") or ""),
        } if rule else None),
        "sensors": sensors if not persist else [],
    }


async def inspect_librenms_hardware_rules(device_row: Any) -> dict[str, Any]:
    """Run the same pinned LibreNMS discovery path once without persisting it."""
    device = _as_dict(device_row)
    device_id = str(device.get("id") or "").strip()
    if not device_id or _is_server_asset(device):
        return {"status": "unsupported_device", "sensor_count": 0, "category_results": [], "sensors": []}

    try:
        from services.vault_service import resolve_collector_credentials

        # Review #12: credential resolution may query the DB/Vault; keep it off the event loop.
        credentials = (await asyncio.to_thread(resolve_collector_credentials, device)).get("snmp") or {}
    except Exception as exc:
        logger.warning("SNMP credential lookup failed for rule diagnostic %s (%s)", device_id, type(exc).__name__)
        return {"status": "credential_error", "reason_code": "snmp_credential_lookup_failed", "sensor_count": 0, "category_results": [], "sensors": []}

    ip = str(credentials.get("server") or device.get("ip_address") or "").strip()
    version = _version_key(credentials.get("version") or device.get("snmp_version"))
    try:
        port = int(credentials.get("port") or device.get("snmp_port") or 161)
    except (TypeError, ValueError):
        return {"status": "invalid_port", "sensor_count": 0, "category_results": [], "sensors": []}
    if not ip:
        return {"status": "not_configured", "sensor_count": 0, "category_results": [], "sensors": []}
    if not version:
        return {"status": "unsupported_version", "sensor_count": 0, "category_results": [], "sensors": []}
    if not 1 <= port <= 65535:
        return {"status": "invalid_port", "sensor_count": 0, "category_results": [], "sensors": []}
    configured, configuration_error = _collector_credentials_state(credentials, version)
    if not configured or configuration_error:
        return {
            "status": "invalid_credentials" if configuration_error else "not_configured",
            "reason_code": configuration_error or "snmp_credentials_missing",
            "sensor_count": 0,
            "category_results": [],
            "sensors": [],
        }
    if version == "3":
        community: str | Mapping[str, Any] = credentials
    else:
        community_value = str(credentials.get("community") or "")
        if not community_value:
            return {"status": "not_configured", "sensor_count": 0, "category_results": [], "sensors": []}
        community = community_value

    return await _discover_device(
        device=device,
        ip=ip,
        community=community,
        port=port,
        version=version,
        persist=False,
    )


async def collect_device_hardware(
    device_row: Any, *, discovery_only: bool = False, poll_only: bool = False,
) -> dict[str, Any]:
    """Run discovery or sampling independently; both remain available to callers."""
    if discovery_only and poll_only:
        raise ValueError("discovery_only and poll_only are mutually exclusive")
    device = _as_dict(device_row)
    device_id = str(device.get("id") or "").strip()
    if not device_id or _is_server_asset(device):
        return {"status": "skipped"}
    from services.snmp_collection_policy_service import is_snmp_collection_enabled

    if not is_snmp_collection_enabled(device):
        return {"status": "skipped", "reason": "snmp_collection_disabled"}

    if poll_only:
        try:
            has_active_sensors, has_due_sensors = await asyncio.to_thread(
                _device_sensor_poll_state,
                device_id,
                datetime.now(timezone.utc),
            )
        except Exception as exc:
            logger.warning("SNMP hardware poll schedule lookup failed for device %s (%s)", device_id, type(exc).__name__)
            return {"status": "failed", "reason_code": "poll_schedule_lookup_failed", "discovery": None}
        if has_active_sensors and has_due_sensors:
            try:
                has_due_sensors = await asyncio.to_thread(
                    _device_has_policy_due_sensor, device, datetime.now(timezone.utc),
                )
            except Exception as exc:
                # Unknown: keep the previous behavior (treat as due).
                logger.debug("Hardware policy due re-check failed for %s (%s)", device_id, type(exc).__name__)
        if not has_active_sensors or not has_due_sensors:
            return {
                "status": "idle",
                "discovery": None,
                "sample": {"good": 0, "missing": 0, "invalid": 0, "unsupported_mapping": 0, "failed": 0},
            }

    try:
        from services.vault_service import resolve_collector_credentials

        # Review #12: credential resolution may query the DB/Vault; keep it off the event loop.
        credentials = (await asyncio.to_thread(resolve_collector_credentials, device)).get("snmp") or {}
    except Exception as exc:
        logger.warning("SNMP credential lookup failed for device %s (%s)", device_id, type(exc).__name__)
        return {"status": "failed", "reason_code": "credential_lookup_failed"}

    community = str(credentials.get("community") or "")
    ip = str(credentials.get("server") or device.get("ip_address") or "").strip()
    version = _version_key(credentials.get("version") or device.get("snmp_version"))
    try:
        port = int(credentials.get("port") or device.get("snmp_port") or 161)
    except (TypeError, ValueError):
        port = 161
    if not ip:
        return {"status": "failed", "reason_code": "snmp_server_missing"}
    if not version:
        return {"status": "failed", "reason_code": "snmp_version_unsupported"}
    configured, configuration_error = _collector_credentials_state(credentials, version)
    if not configured or configuration_error:
        return {
            "status": "failed",
            "reason_code": configuration_error or "snmp_credentials_missing",
        }
    if version == "3":
        community_or_profile: str | Mapping[str, Any] = credentials
    else:
        if not community:
            return {"status": "failed", "reason_code": "snmp_credentials_missing"}
        community_or_profile = community
    if not 1 <= port <= 65535:
        return {"status": "failed", "reason_code": "snmp_port_invalid"}

    now = datetime.now(timezone.utc)
    discovery: dict[str, Any] | None = None
    wireless_only = False
    try:
        full_discovery_due = not poll_only and await asyncio.to_thread(_discovery_due, device_id, now)
        wireless_only = (
            not poll_only
            and not full_discovery_due
            and _allows_wireless_discovery(device)
            and await asyncio.to_thread(_wireless_discovery_due, device_id, now)
        )
        if full_discovery_due or wireless_only:
            discovery = await _discover_device(
                device=device,
                ip=ip,
                community=community_or_profile,
                port=port,
                version=version,
                wireless_only=wireless_only,
            )
    except Exception as exc:
        # Review #30: log the concrete reason, not only the exception type.
        logger.warning(
            "SNMP hardware discovery failed for device %s (%s: %s)",
            device_id, type(exc).__name__, str(exc)[:300],
        )
        discovery = {
            "status": "failed",
            "sensor_count": 0,
            "category_results": [{
                "source_type": "librenms_mib_rule" if wireless_only else "nexora_snmp",
                "component_class": "wireless_access_point" if wireless_only else "hardware_inventory",
                "status": "failed",
                "coverage_complete": False,
                "reason_code": "wireless_ap_refresh_error" if wireless_only else "snmp_discovery_error",
                "reason": f"SNMP {'wireless AP refresh' if wireless_only else 'discovery'} failed: {type(exc).__name__}",
            }],
        }
        try:
            await asyncio.to_thread(
                _persist_discovery,
                device_id=device_id,
                rule=None,
                sensors=[],
                category_results=discovery["category_results"],
                observed_at=datetime.now(timezone.utc),
            )
            discovery["failure_persisted"] = True
        except Exception as persist_exc:
            logger.warning(
                "SNMP hardware discovery failure state could not be persisted for device %s (%s)",
                device_id,
                type(persist_exc).__name__,
            )
            discovery["failure_persisted"] = False

    if discovery_only:
        discovery_status = (discovery or {}).get("status")
        return {
            "status": (
                "discovery_failed" if discovery_status == "failed"
                else "idle" if not discovery or discovery_status == "skipped"
                else "discovered"
            ),
            "discovery": discovery,
        }

    try:
        from services.collection_plan_service import parse_collection_policy
        from services.snmp_collection_policy_service import is_vrp_hardware_sensor_allowed

        optical_power = parse_collection_policy(device.get("collection_policy_json")).get("snmp_optical_power")

        def _policy_allowed(sensor: Mapping[str, Any]) -> bool:
            return is_vrp_hardware_sensor_allowed(
                sensor, platform=device.get("platform"), optical_power=optical_power,
            )

        poll_now = datetime.now(timezone.utc)
        # Review #10: apply the VRP/optical-power policy BEFORE the due check.
        # A sensor excluded by policy is never sampled, so its stale
        # last_sample_at must not make the device due on every 10s tick.
        sensors = [
            sensor for sensor in await asyncio.to_thread(_load_active_sensors, device_id)
            if _policy_allowed(sensor)
        ]
        active_due = _poll_due(sensors, poll_now)
        # Review #17: no production branch depends on whether a function was
        # replaced by a test; the re-probe lookup always runs and its failure
        # is non-fatal.
        reprobe_sensors: list[dict[str, Any]] = []
        if True:
            try:
                reprobe_sensors = await asyncio.to_thread(
                    _load_due_presence_reprobe_sensors,
                    device_id,
                    poll_now,
                )
            except Exception as reprobe_exc:
                logger.debug(
                    "Presence re-probe lookup skipped for device %s (%s)",
                    device_id,
                    type(reprobe_exc).__name__,
                )
        poll_targets: list[dict[str, Any]] = [
            dict(sensor) for sensor in sensors
            if active_due and not _is_snapshot_only_sensor(sensor)
        ]
        if reprobe_sensors:
            seen_keys = {str(item.get("sensor_key") or "") for item in poll_targets}
            for item in reprobe_sensors:
                key = str(item.get("sensor_key") or "")
                if key and key not in seen_keys and not _is_snapshot_only_sensor(item):
                    poll_targets.append(item)
                    seen_keys.add(key)
        poll_targets = [sensor for sensor in poll_targets if _policy_allowed(sensor)]
        if poll_targets:
            from services.snmp_hardware_probe_service import poll_hardware_inventory

            sample_result = await poll_hardware_inventory(
                ip,
                community_or_profile,
                port,
                version,
                poll_targets,
            )
        else:
            sample_result = {"good": 0, "missing": 0, "invalid": 0, "unsupported_mapping": 0, "failed": 0}
    except Exception as exc:
        logger.warning("SNMP hardware polling failed for device %s (%s)", device_id, type(exc).__name__)
        return {"status": "failed", "reason_code": "hardware_poll_failed", "discovery": discovery}

    sample_result = dict(sample_result)
    for key in ("good", "missing", "invalid", "unsupported_mapping", "failed"):
        sample_result[key] = max(0, int(sample_result.get(key) or 0))
    sample_count = sum(
        sample_result[key]
        for key in ("good", "missing", "invalid", "unsupported_mapping", "failed")
    )
    good_count = sample_result["good"]
    has_sample_errors = any(
        sample_result[key]
        for key in ("missing", "invalid", "unsupported_mapping", "failed")
    )
    discovery_status = str((discovery or {}).get("status") or "").strip().casefold()
    discovery_failed = discovery_status == "failed"
    discovery_partial = discovery_status == "partial"
    if sample_count == 0:
        collection_status = "failed" if discovery_failed else "partial" if discovery_partial else "idle"
    elif good_count > 0:
        collection_status = "partial" if has_sample_errors or discovery_failed or discovery_partial else "success"
    elif discovery_failed or sample_result["failed"] or sample_result["invalid"] or sample_result["unsupported_mapping"]:
        collection_status = "failed"
    elif sample_result["missing"]:
        collection_status = "no_data"
    else:
        collection_status = "idle"
    return {
        "status": collection_status,
        "discovery": discovery,
        "sample": sample_result,
    }


__all__ = ["collect_device_hardware"]
