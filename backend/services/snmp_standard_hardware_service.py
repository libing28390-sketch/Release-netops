"""Standard RFC/IETF & Cisco Entity Sensor MIB hardware fallback discovery.

Invoked ONLY for component classes not already covered by a pinned LibreNMS YAML
rule or focused OS adapter (zero duplicate sensors). All emitted sensors carry
``source_type="standard_mib_fallback"`` with pinned LibreNMS bundle MIB
provenance so they pass ``is_trusted_hardware_sensor()`` and poll through the
normal 60s inventory poller.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Awaitable, Callable, Mapping

from services.librenms_source_policy import (
    PINNED_LIBRENMS_COMMIT,
    STANDARD_MIB_FALLBACK_SOURCE_TYPE,
)
from services.snmp_hardware_normalization import (
    normalize_percentage,
    normalize_scaled_value,
    normalize_temperature_celsius,
)

logger = logging.getLogger(__name__)

# ---- Audited Standard MIB OIDs ----
# HOST-RESOURCES-MIB (RFC 2790)
OID_HR_PROCESSOR_LOAD = "1.3.6.1.2.1.25.3.3.1.2"
OID_HR_DEVICE_DESCR = "1.3.6.1.2.1.25.3.2.1.3"
OID_HR_STORAGE_TYPE = "1.3.6.1.2.1.25.2.3.1.2"
OID_HR_STORAGE_DESCR = "1.3.6.1.2.1.25.2.3.1.3"
OID_HR_STORAGE_ALLOC_UNITS = "1.3.6.1.2.1.25.2.3.1.4"
OID_HR_STORAGE_SIZE = "1.3.6.1.2.1.25.2.3.1.5"
OID_HR_STORAGE_USED = "1.3.6.1.2.1.25.2.3.1.6"
OID_HR_STORAGE_RAM_TYPE = "1.3.6.1.2.1.25.2.1.2"

# UCD-SNMP-MIB (Net-SNMP / Linux-based network & security appliances)
OID_UCD_CPU_IDLE = "1.3.6.1.4.1.2021.11.11.0"
OID_UCD_MEM_TOTAL_REAL = "1.3.6.1.4.1.2021.4.5.0"
OID_UCD_MEM_AVAIL_REAL = "1.3.6.1.4.1.2021.4.6.0"
OID_UCD_MEM_BUFFER = "1.3.6.1.4.1.2021.4.14.0"
OID_UCD_MEM_CACHED = "1.3.6.1.4.1.2021.4.15.0"

# ENTITY-MIB (RFC 4133)
OID_ENT_PHYSICAL_NAME = "1.3.6.1.2.1.47.1.1.1.1.7"

# ENTITY-SENSOR-MIB (RFC 3433)
OID_ENT_PHY_SENSOR_TYPE = "1.3.6.1.2.1.99.1.1.1.1"
OID_ENT_PHY_SENSOR_SCALE = "1.3.6.1.2.1.99.1.1.1.2"
OID_ENT_PHY_SENSOR_PRECISION = "1.3.6.1.2.1.99.1.1.1.3"
OID_ENT_PHY_SENSOR_VALUE = "1.3.6.1.2.1.99.1.1.1.4"
OID_ENT_PHY_SENSOR_OPER_STATUS = "1.3.6.1.2.1.99.1.1.1.5"

# CISCO-ENTITY-SENSOR-MIB
OID_CISCO_SENSOR_TYPE = "1.3.6.1.4.1.9.9.91.1.1.1.1"
OID_CISCO_SENSOR_SCALE = "1.3.6.1.4.1.9.9.91.1.1.1.2"
OID_CISCO_SENSOR_PRECISION = "1.3.6.1.4.1.9.9.91.1.1.1.3"
OID_CISCO_SENSOR_VALUE = "1.3.6.1.4.1.9.9.91.1.1.1.4"
OID_CISCO_SENSOR_STATUS = "1.3.6.1.4.1.9.9.91.1.1.1.5"
OID_CISCO_THRESH_SEVERITY = "1.3.6.1.4.1.9.9.91.1.2.1.1.2"
OID_CISCO_THRESH_RELATION = "1.3.6.1.4.1.9.9.91.1.2.1.1.3"
OID_CISCO_THRESH_VALUE = "1.3.6.1.4.1.9.9.91.1.2.1.1.4"

# EntitySensorDataScale exponents (RFC 3433 & CISCO-ENTITY-SENSOR-MIB)
_SENSOR_SCALE_EXPONENTS: dict[int, int] = {
    1: -24,  # yocto
    2: -21,  # zepto
    3: -18,  # atto
    4: -15,  # femto
    5: -12,  # pico
    6: -9,   # nano
    7: -6,   # micro
    8: -3,   # milli
    9: 0,    # units
    10: 3,   # kilo
    11: 6,   # mega
    12: 9,   # giga
    13: 12,  # tera
    14: 15,  # exa
    15: 18,  # peta
    16: 21,  # zetta
    17: 24,  # yotta
}

# EntitySensorDataType -> (component_class, measurement_type, unit)
_RFC3433_SENSOR_TYPES: dict[int, tuple[str, str, str]] = {
    3: ("voltage", "voltage_volts", "volts"),
    4: ("voltage", "voltage_volts", "volts"),
    5: ("current", "current_amperes", "amperes"),
    6: ("power_measurement", "power_watts", "watts"),
    8: ("temperature", "temperature_celsius", "celsius"),
    10: ("fan", "fan_speed_rpm", "rpm"),
}

_CISCO_SENSOR_TYPES: dict[int, tuple[str, str, str]] = {
    **_RFC3433_SENSOR_TYPES,
    14: ("optical_power", "optical_power_dbm", "dBm"),
}

_TRANSCEIVER_NAME_RE = re.compile(
    r"(?:transceiver|xcvr|optical|optics|pluggable|sfp|qsfp|xfp|ddm|tx\s*power|rx\s*power|bias\s*current|lane\s*\d)",
    re.I,
)
_PSU_NAME_RE = re.compile(r"(?:psu|power\s*supply|pem|pwr)", re.I)


def _int_enum(raw: Any) -> int | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    m = re.search(r"(-?\d+)", text)
    if not m:
        return None
    try:
        return int(m.group(1))
    except (TypeError, ValueError):
        return None


def _float_val(raw: Any) -> float | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    if ":" in text:
        text = text.split(":", 1)[1].strip()
    try:
        return float(text)
    except (TypeError, ValueError):
        m = re.search(r"([-+]?\d+(?:\.\d+)?)", text)
        return float(m.group(1)) if m else None


def _is_hr_storage_ram(raw_type: Any) -> bool:
    text = str(raw_type or "").strip().lstrip(".")
    if not text:
        return False
    return text == OID_HR_STORAGE_RAM_TYPE or text.casefold().endswith("hrstorageram")


def _sensor_group_for_entity(component_class: str, entity_name: str) -> str:
    if component_class == "optical_power":
        return "transceiver"
    if _TRANSCEIVER_NAME_RE.search(entity_name):
        return "transceiver"
    if _PSU_NAME_RE.search(entity_name):
        return "power_supply"
    if component_class == "temperature":
        return "chassis"
    return component_class


def _normalize_standard_sensor_value(measurement_type: str, value: float) -> float | None:
    if measurement_type in {"cpu_usage_percent", "memory_usage_percent"}:
        return normalize_percentage(value)
    if measurement_type == "temperature_celsius":
        return normalize_temperature_celsius(value)
    return normalize_scaled_value(value, 1.0, 0.0)


def _scale_entity_value(raw_value: float, scale_code: int | None, precision: int | None) -> tuple[float, float]:
    scale_exp = _SENSOR_SCALE_EXPONENTS.get(scale_code if scale_code is not None else 9, 0)
    prec = precision if (precision is not None and -9 <= precision <= 9) else 0
    factor = float(10 ** (scale_exp - prec))
    return raw_value * factor, factor


def _build_standard_sensor(
    *,
    source_path: str,
    mib_source_files: list[str],
    standard_mib: str,
    component_class: str,
    measurement_type: str,
    source_id: str,
    oid: str,
    suffix: str,
    raw_value: Any,
    value: float | None,
    unit: str,
    name: str,
    entity_name: str,
    group_name: str,
    poll_plan: dict[str, Any],
    thresholds: dict[str, Any] | None = None,
    extra_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    index_parts = [int(p) if p.isdigit() else p for p in str(suffix).strip(".").split(".") if p]
    if not index_parts:
        index_parts = [0]
    provenance = {
        "source_type": STANDARD_MIB_FALLBACK_SOURCE_TYPE,
        "source_commit": PINNED_LIBRENMS_COMMIT,
        "source_path": source_path,
        "mib_source_files": list(mib_source_files),
    }
    metadata = {
        **provenance,
        "collection_engine": STANDARD_MIB_FALLBACK_SOURCE_TYPE,
        "standard_mib": standard_mib,
        "poll_plan": poll_plan,
        **(extra_metadata or {}),
    }
    return {
        **provenance,
        "source_id": source_id,
        "data_origin": "legacy_snmp",
        "component_class": component_class,
        "measurement_type": measurement_type,
        "series_variant": "",
        "index": index_parts,
        "index_labels": {"index": str(suffix)},
        "oid": oid,
        "unit": unit,
        "scale": float(poll_plan.get("factor", 1.0)),
        "offset": float(poll_plan.get("offset", 0.0)),
        "states": {},
        "thresholds": dict(thresholds or {}),
        "metadata": metadata,
        "sensor_name": str(name)[:300],
        "entity_name": str(entity_name)[:300],
        "group_name": str(group_name)[:120],
        "presence_status": "present",
        "value": value,
        "raw_value": str(raw_value) if raw_value is not None else "",
        "quality": "good" if value is not None else "invalid",
    }


def _category_result(
    component_class: str,
    *,
    status: str,
    complete: bool,
    reason_code: str,
    reason: str,
) -> dict[str, Any]:
    return {
        "source_type": STANDARD_MIB_FALLBACK_SOURCE_TYPE,
        "component_class": component_class,
        "status": status,
        "coverage_complete": bool(complete),
        "reason_code": reason_code,
        "reason": reason,
    }


async def probe_standard_mib_hardware(
    ip: str,
    community: str | Mapping[str, Any],
    port: int,
    *,
    existing_sensors: list[dict[str, Any]],
    identity: Mapping[str, Any],
    include_transceivers: bool = True,
    core_only: bool = False,
    version: str = "2c",
    walk_func: Callable[..., Awaitable[list[tuple[str, str]]]] | None = None,
    get_many_func: Callable[..., Awaitable[dict[str, str | None]]] | None = None,
) -> dict[str, Any]:
    """Run audited standard MIB fallbacks ONLY for missing hardware component classes."""
    from services.snmp_hardware_probe_service import _row_map, _walk_many
    from services.snmp_service import _snmp_get_many_versioned

    covered_classes = {
        str(sensor.get("component_class") or "").strip().casefold()
        for sensor in (existing_sensors or [])
        if isinstance(sensor, Mapping)
        and str(sensor.get("quality") or sensor.get("last_quality") or "").casefold() == "good"
    }
    # Review #9: remember which classes other sources already cover in this
    # run, so the fallback can report them and retire its own stale sensors.
    covered_by_other_sources = set(covered_classes)
    vendor_norm = str(identity.get("vendor") or "").strip().casefold()
    is_cisco = vendor_norm == "cisco"

    sensors: list[dict[str, Any]] = []
    category_results: list[dict[str, Any]] = []
    entity_names_cache: dict[str, str] | None = None

    async def read_many_scalars(oids: list[str]) -> dict[str, str | None]:
        if get_many_func is not None:
            return await get_many_func(ip, community, oids, port, version)
        if walk_func is not None:
            # When tests inject only walk_func, derive scalar values from walk_func
            results: dict[str, str | None] = {}
            for oid in oids:
                rows = await walk_func(ip, community, oid, port, version)
                results[oid] = str(rows[0][1]) if rows else None
            return results
        return await _snmp_get_many_versioned(ip, community, oids, port, version)

    async def get_entity_names() -> dict[str, str]:
        nonlocal entity_names_cache
        if entity_names_cache is not None:
            return entity_names_cache
        reads = await _walk_many(ip, community, {OID_ENT_PHYSICAL_NAME}, port, version, walk_func=walk_func)
        entity_names_cache = _row_map(reads.get(OID_ENT_PHYSICAL_NAME))
        return entity_names_cache

    # 1. CPU fallback: HOST-RESOURCES-MIB -> UCD-SNMP-MIB
    if "processor" not in covered_classes:
        hr_cpu_reads = await _walk_many(
            ip, community, {OID_HR_PROCESSOR_LOAD, OID_HR_DEVICE_DESCR}, port, version, walk_func=walk_func,
        )
        loads = _row_map(hr_cpu_reads.get(OID_HR_PROCESSOR_LOAD))
        descrs = _row_map(hr_cpu_reads.get(OID_HR_DEVICE_DESCR))
        hr_cpu_added = 0
        for suffix, raw in sorted(loads.items()):
            num = _float_val(raw)
            val = normalize_percentage(num) if num is not None else None
            if val is None:
                continue
            label = str(descrs.get(suffix) or f"Processor {suffix}").strip() or f"Processor {suffix}"
            sensors.append(_build_standard_sensor(
                source_path="mibs/HOST-RESOURCES-MIB",
                mib_source_files=["mibs/HOST-RESOURCES-MIB"],
                standard_mib="HOST-RESOURCES-MIB",
                component_class="processor",
                measurement_type="cpu_usage_percent",
                source_id=f"std:hr:processor:{suffix}",
                oid=OID_HR_PROCESSOR_LOAD,
                suffix=suffix,
                raw_value=raw,
                value=val,
                unit="percent",
                name=label,
                entity_name=label,
                group_name="processor",
                poll_plan={"kind": "direct", "oid": OID_HR_PROCESSOR_LOAD, "index": suffix, "factor": 1.0, "offset": 0.0},
            ))
            hr_cpu_added += 1

        if hr_cpu_added > 0:
            covered_classes.add("processor")
            category_results.append(_category_result(
                "processor",
                status="success",
                complete=bool(hr_cpu_reads[OID_HR_PROCESSOR_LOAD].complete),
                reason_code="standard_host_resources_cpu",
                reason=f"HOST-RESOURCES-MIB returned {hr_cpu_added} processor utilization sensor(s).",
            ))
        else:
            ucd_vals = await read_many_scalars([OID_UCD_CPU_IDLE])
            idle_raw = ucd_vals.get(OID_UCD_CPU_IDLE)
            idle_num = _float_val(idle_raw)
            usage = normalize_percentage(100.0 - idle_num) if idle_num is not None else None
            if usage is not None:
                sensors.append(_build_standard_sensor(
                    source_path="mibs/UCD-SNMP-MIB",
                    mib_source_files=["mibs/UCD-SNMP-MIB"],
                    standard_mib="UCD-SNMP-MIB",
                    component_class="processor",
                    measurement_type="cpu_usage_percent",
                    source_id="std:ucd:processor:0",
                    oid=OID_UCD_CPU_IDLE,
                    suffix="0",
                    raw_value=idle_raw,
                    value=usage,
                    unit="percent",
                    name="System CPU",
                    entity_name="System CPU",
                    group_name="processor",
                    poll_plan={
                        "kind": "get",
                        "oid": OID_UCD_CPU_IDLE,
                        "factor": 1.0,
                        "offset": 0.0,
                        "invert_processor_idle": True,
                    },
                ))
                covered_classes.add("processor")
                category_results.append(_category_result(
                    "processor",
                    status="success",
                    complete=True,
                    reason_code="standard_ucd_snmp_cpu",
                    reason="UCD-SNMP-MIB ssCpuIdle fallback returned system CPU utilization.",
                ))

    # 2. Memory fallback: HOST-RESOURCES-MIB (hrStorageRam ONLY) -> UCD-SNMP-MIB
    if "memory_pool" not in covered_classes:
        hr_mem_oids = {
            OID_HR_STORAGE_TYPE,
            OID_HR_STORAGE_DESCR,
            OID_HR_STORAGE_ALLOC_UNITS,
            OID_HR_STORAGE_SIZE,
            OID_HR_STORAGE_USED,
        }
        hr_mem_reads = await _walk_many(ip, community, hr_mem_oids, port, version, walk_func=walk_func)
        types_map = _row_map(hr_mem_reads.get(OID_HR_STORAGE_TYPE))
        descrs_map = _row_map(hr_mem_reads.get(OID_HR_STORAGE_DESCR))
        size_map = _row_map(hr_mem_reads.get(OID_HR_STORAGE_SIZE))
        used_map = _row_map(hr_mem_reads.get(OID_HR_STORAGE_USED))
        hr_mem_added = 0
        for suffix, raw_type in sorted(types_map.items()):
            if not _is_hr_storage_ram(raw_type):
                continue
            size_val = _float_val(size_map.get(suffix))
            used_val = _float_val(used_map.get(suffix))
            if size_val is None or size_val <= 0 or used_val is None or used_val < 0:
                continue
            ratio = normalize_percentage(100.0 * used_val / size_val)
            if ratio is None:
                continue
            label = str(descrs_map.get(suffix) or f"RAM {suffix}").strip() or f"RAM {suffix}"
            sensors.append(_build_standard_sensor(
                source_path="mibs/HOST-RESOURCES-MIB",
                mib_source_files=["mibs/HOST-RESOURCES-MIB"],
                standard_mib="HOST-RESOURCES-MIB",
                component_class="memory_pool",
                measurement_type="memory_usage_percent",
                source_id=f"std:hr:mempool:{suffix}",
                oid=OID_HR_STORAGE_USED,
                suffix=suffix,
                raw_value=used_map.get(suffix),
                value=ratio,
                unit="percent",
                name=label,
                entity_name=label,
                group_name="system",
                poll_plan={
                    "kind": "memory_ratio",
                    "used": {"oid": OID_HR_STORAGE_USED, "index": suffix, "factor": 1.0, "offset": 0.0},
                    "total": {"oid": OID_HR_STORAGE_SIZE, "index": suffix, "factor": 1.0, "offset": 0.0},
                },
            ))
            hr_mem_added += 1

        if hr_mem_added > 0:
            covered_classes.add("memory_pool")
            category_results.append(_category_result(
                "memory_pool",
                status="success",
                complete=bool(hr_mem_reads[OID_HR_STORAGE_TYPE].complete),
                reason_code="standard_host_resources_memory",
                reason=f"HOST-RESOURCES-MIB hrStorageRam returned {hr_mem_added} RAM pool(s).",
            ))
        else:
            ucd_mem = await read_many_scalars([
                OID_UCD_MEM_TOTAL_REAL,
                OID_UCD_MEM_AVAIL_REAL,
                OID_UCD_MEM_BUFFER,
                OID_UCD_MEM_CACHED,
            ])
            total_val = _float_val(ucd_mem.get(OID_UCD_MEM_TOTAL_REAL))
            avail_val = _float_val(ucd_mem.get(OID_UCD_MEM_AVAIL_REAL))
            buf_val = _float_val(ucd_mem.get(OID_UCD_MEM_BUFFER)) or 0.0
            cached_val = _float_val(ucd_mem.get(OID_UCD_MEM_CACHED)) or 0.0
            if total_val is not None and total_val > 0 and avail_val is not None and avail_val >= 0:
                used_val = max(0.0, total_val - avail_val - max(0.0, buf_val) - max(0.0, cached_val))
                ratio = normalize_percentage(100.0 * used_val / total_val)
                if ratio is not None:
                    sensors.append(_build_standard_sensor(
                        source_path="mibs/UCD-SNMP-MIB",
                        mib_source_files=["mibs/UCD-SNMP-MIB"],
                        standard_mib="UCD-SNMP-MIB",
                        component_class="memory_pool",
                        measurement_type="memory_usage_percent",
                        source_id="std:ucd:mempool:0",
                        oid=OID_UCD_MEM_AVAIL_REAL,
                        suffix="0",
                        raw_value=ucd_mem.get(OID_UCD_MEM_AVAIL_REAL),
                        value=ratio,
                        unit="percent",
                        name="Physical Memory",
                        entity_name="Physical Memory",
                        group_name="system",
                        poll_plan={
                            "kind": "ucd_memory",
                            "total_oid": OID_UCD_MEM_TOTAL_REAL,
                            "avail_oid": OID_UCD_MEM_AVAIL_REAL,
                            "buffer_oid": OID_UCD_MEM_BUFFER,
                            "cached_oid": OID_UCD_MEM_CACHED,
                        },
                    ))
                    covered_classes.add("memory_pool")
                    category_results.append(_category_result(
                        "memory_pool",
                        status="success",
                        complete=True,
                        reason_code="standard_ucd_snmp_memory",
                        reason="UCD-SNMP-MIB physical memory fallback excluded buffers and page cache.",
                    ))

    # 3. CISCO-ENTITY-SENSOR-MIB (Cisco devices only, supports dBm(14) + thresholds)
    cisco_env_classes = {"temperature", "fan", "voltage", "current", "power_measurement", "optical_power"}
    if not include_transceivers:
        cisco_env_classes.discard("optical_power")
    if is_cisco and (cisco_env_classes - covered_classes):
        cisco_oids = {
            OID_CISCO_SENSOR_TYPE,
            OID_CISCO_SENSOR_SCALE,
            OID_CISCO_SENSOR_PRECISION,
            OID_CISCO_SENSOR_VALUE,
            OID_CISCO_SENSOR_STATUS,
            OID_CISCO_THRESH_SEVERITY,
            OID_CISCO_THRESH_RELATION,
            OID_CISCO_THRESH_VALUE,
        }
        cisco_reads = await _walk_many(ip, community, cisco_oids, port, version, walk_func=walk_func)
        c_types = _row_map(cisco_reads.get(OID_CISCO_SENSOR_TYPE))
        c_scales = _row_map(cisco_reads.get(OID_CISCO_SENSOR_SCALE))
        c_precs = _row_map(cisco_reads.get(OID_CISCO_SENSOR_PRECISION))
        c_vals = _row_map(cisco_reads.get(OID_CISCO_SENSOR_VALUE))
        c_stats = _row_map(cisco_reads.get(OID_CISCO_SENSOR_STATUS))
        c_t_sev = _row_map(cisco_reads.get(OID_CISCO_THRESH_SEVERITY))
        c_t_rel = _row_map(cisco_reads.get(OID_CISCO_THRESH_RELATION))
        c_t_val = _row_map(cisco_reads.get(OID_CISCO_THRESH_VALUE))

        # Index thresholds by entPhysicalIndex (first arc of `<entIdx>.<threshIdx>`)
        thresholds_by_entity: dict[str, list[tuple[int | None, int | None, float | None]]] = {}
        for t_suffix, raw_t_val in sorted(c_t_val.items()):
            ent_idx = str(t_suffix).split(".", 1)[0]
            thresholds_by_entity.setdefault(ent_idx, []).append((
                _int_enum(c_t_sev.get(t_suffix)),
                _int_enum(c_t_rel.get(t_suffix)),
                _float_val(raw_t_val),
            ))

        ent_names = await get_entity_names() if c_vals else {}
        added_by_class: dict[str, int] = {}
        for suffix, raw_val in sorted(c_vals.items()):
            if _int_enum(c_stats.get(suffix)) != 1:  # ok(1) only
                continue
            s_type = _int_enum(c_types.get(suffix))
            mapped = _CISCO_SENSOR_TYPES.get(s_type if s_type is not None else -1)
            if mapped is None:
                continue
            component_class, measurement_type, unit = mapped
            if component_class not in cisco_env_classes or component_class in covered_classes:
                continue
            raw_num = _float_val(raw_val)
            if raw_num is None:
                continue
            scaled, factor = _scale_entity_value(
                raw_num, _int_enum(c_scales.get(suffix)), _int_enum(c_precs.get(suffix)),
            )
            norm_val = _normalize_standard_sensor_value(measurement_type, scaled)
            if norm_val is None:
                continue
            ent_name = str(ent_names.get(suffix) or f"Entity Sensor {suffix}").strip()
            group_name = _sensor_group_for_entity(component_class, ent_name)
            sensor_thresholds: dict[str, float] = {}
            for sev, rel, t_num in thresholds_by_entity.get(suffix, ()):
                if t_num is None:
                    continue
                t_scaled = t_num * factor
                is_upper = rel in {3, 4}  # greaterThan(3) / greaterOrEqual(4)
                is_lower = rel in {1, 2}  # lessThan(1) / lessOrEqual(2)
                if sev in {20, 30}:  # major(20) / critical(30)
                    if is_upper:
                        sensor_thresholds["critical_upper"] = t_scaled
                    elif is_lower:
                        sensor_thresholds["critical_lower"] = t_scaled
                elif sev == 10:  # minor(10)
                    if is_upper:
                        sensor_thresholds["warning_upper"] = t_scaled
                    elif is_lower:
                        sensor_thresholds["warning_lower"] = t_scaled
            sensors.append(_build_standard_sensor(
                source_path="mibs/cisco/CISCO-ENTITY-SENSOR-MIB",
                mib_source_files=["mibs/cisco/CISCO-ENTITY-SENSOR-MIB", "mibs/ENTITY-MIB"],
                standard_mib="CISCO-ENTITY-SENSOR-MIB",
                component_class=component_class,
                measurement_type=measurement_type,
                source_id=f"std:cisco_entity_sensor:{component_class}:{suffix}",
                oid=OID_CISCO_SENSOR_VALUE,
                suffix=suffix,
                raw_value=raw_val,
                value=norm_val,
                unit=unit,
                name=ent_name,
                entity_name=ent_name,
                group_name=group_name,
                thresholds=sensor_thresholds,
                poll_plan={"kind": "direct", "oid": OID_CISCO_SENSOR_VALUE, "index": suffix, "factor": factor, "offset": 0.0},
                extra_metadata={"ent_physical_index": suffix},
            ))
            added_by_class[component_class] = added_by_class.get(component_class, 0) + 1

        for cls, count in sorted(added_by_class.items()):
            covered_classes.add(cls)
            category_results.append(_category_result(
                cls,
                status="success",
                complete=bool(cisco_reads[OID_CISCO_SENSOR_VALUE].complete),
                reason_code="standard_cisco_entity_sensor",
                reason=f"CISCO-ENTITY-SENSOR-MIB returned {count} {cls} sensor(s).",
            ))

    # 4. ENTITY-SENSOR-MIB (RFC 3433) for any still-missing environment classes
    rfc_env_classes = {"temperature", "fan", "voltage", "current", "power_measurement"}
    if core_only:
        rfc_env_classes.difference_update({"voltage", "current"})
    missing_env_classes = rfc_env_classes - covered_classes
    if missing_env_classes:
        rfc_oids = {
            OID_ENT_PHY_SENSOR_TYPE,
            OID_ENT_PHY_SENSOR_SCALE,
            OID_ENT_PHY_SENSOR_PRECISION,
            OID_ENT_PHY_SENSOR_VALUE,
            OID_ENT_PHY_SENSOR_OPER_STATUS,
        }
        rfc_reads = await _walk_many(ip, community, rfc_oids, port, version, walk_func=walk_func)
        r_types = _row_map(rfc_reads.get(OID_ENT_PHY_SENSOR_TYPE))
        r_scales = _row_map(rfc_reads.get(OID_ENT_PHY_SENSOR_SCALE))
        r_precs = _row_map(rfc_reads.get(OID_ENT_PHY_SENSOR_PRECISION))
        r_vals = _row_map(rfc_reads.get(OID_ENT_PHY_SENSOR_VALUE))
        r_stats = _row_map(rfc_reads.get(OID_ENT_PHY_SENSOR_OPER_STATUS))
        ent_names = await get_entity_names() if r_vals else {}
        added_by_class = {}
        for suffix, raw_val in sorted(r_vals.items()):
            if _int_enum(r_stats.get(suffix)) != 1:  # ok(1) only
                continue
            s_type = _int_enum(r_types.get(suffix))
            mapped = _RFC3433_SENSOR_TYPES.get(s_type if s_type is not None else -1)
            if mapped is None:
                continue
            component_class, measurement_type, unit = mapped
            if component_class not in missing_env_classes:
                continue
            raw_num = _float_val(raw_val)
            if raw_num is None:
                continue
            scaled, factor = _scale_entity_value(
                raw_num, _int_enum(r_scales.get(suffix)), _int_enum(r_precs.get(suffix)),
            )
            norm_val = _normalize_standard_sensor_value(measurement_type, scaled)
            if norm_val is None:
                continue
            ent_name = str(ent_names.get(suffix) or f"Entity Sensor {suffix}").strip()
            group_name = _sensor_group_for_entity(component_class, ent_name)
            if not include_transceivers and group_name in {"transceiver", "optical"}:
                continue
            sensors.append(_build_standard_sensor(
                source_path="mibs/ENTITY-SENSOR-MIB",
                mib_source_files=["mibs/ENTITY-SENSOR-MIB", "mibs/ENTITY-MIB"],
                standard_mib="ENTITY-SENSOR-MIB",
                component_class=component_class,
                measurement_type=measurement_type,
                source_id=f"std:entity_sensor:{component_class}:{suffix}",
                oid=OID_ENT_PHY_SENSOR_VALUE,
                suffix=suffix,
                raw_value=raw_val,
                value=norm_val,
                unit=unit,
                name=ent_name,
                entity_name=ent_name,
                group_name=group_name,
                poll_plan={"kind": "direct", "oid": OID_ENT_PHY_SENSOR_VALUE, "index": suffix, "factor": factor, "offset": 0.0},
                extra_metadata={"ent_physical_index": suffix},
            ))
            added_by_class[component_class] = added_by_class.get(component_class, 0) + 1

        for cls, count in sorted(added_by_class.items()):
            covered_classes.add(cls)
            category_results.append(_category_result(
                cls,
                status="success",
                complete=bool(rfc_reads[OID_ENT_PHY_SENSOR_VALUE].complete),
                reason_code="standard_entity_sensor_rfc3433",
                reason=f"ENTITY-SENSOR-MIB (RFC 3433) returned {count} {cls} sensor(s).",
            ))

    # Review #9: for every class this fallback considers but skipped because
    # another source covers it, emit a complete not_found result for the
    # fallback scope. Persistence then retires fallback sensors left over from
    # earlier runs (after the usual two complete misses) instead of keeping a
    # duplicate series forever.
    considered_classes = {"processor", "memory_pool"} | rfc_env_classes
    if is_cisco:
        considered_classes |= cisco_env_classes
    reported_classes = {str(item.get("component_class") or "") for item in category_results}
    for cls in sorted((covered_by_other_sources & considered_classes) - reported_classes):
        category_results.append(_category_result(
            cls,
            status="not_found",
            complete=True,
            reason_code="covered_by_other_source",
            reason=f"{cls} is already covered by a higher-priority source; standard MIB fallback not used.",
        ))

    return {
        "sensors": sensors,
        "category_results": category_results,
    }


__all__ = [
    "OID_CISCO_SENSOR_PRECISION",
    "OID_CISCO_SENSOR_SCALE",
    "OID_CISCO_SENSOR_STATUS",
    "OID_CISCO_SENSOR_TYPE",
    "OID_CISCO_SENSOR_VALUE",
    "OID_CISCO_THRESH_RELATION",
    "OID_CISCO_THRESH_SEVERITY",
    "OID_CISCO_THRESH_VALUE",
    "OID_ENT_PHYSICAL_NAME",
    "OID_ENT_PHY_SENSOR_OPER_STATUS",
    "OID_ENT_PHY_SENSOR_PRECISION",
    "OID_ENT_PHY_SENSOR_SCALE",
    "OID_ENT_PHY_SENSOR_TYPE",
    "OID_ENT_PHY_SENSOR_VALUE",
    "OID_HR_DEVICE_DESCR",
    "OID_HR_PROCESSOR_LOAD",
    "OID_HR_STORAGE_ALLOC_UNITS",
    "OID_HR_STORAGE_DESCR",
    "OID_HR_STORAGE_RAM_TYPE",
    "OID_HR_STORAGE_SIZE",
    "OID_HR_STORAGE_TYPE",
    "OID_HR_STORAGE_USED",
    "OID_UCD_CPU_IDLE",
    "OID_UCD_MEM_AVAIL_REAL",
    "OID_UCD_MEM_BUFFER",
    "OID_UCD_MEM_CACHED",
    "OID_UCD_MEM_TOTAL_REAL",
    "probe_standard_mib_hardware",
]
