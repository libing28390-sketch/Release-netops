"""Phase 2A SNMP Core Parity & P1/P2 regression tests.

Covers:
1. Standard-MIB Fallback Layer (HOST-RESOURCES, UCD-SNMP, ENTITY-SENSOR, CISCO-ENTITY-SENSOR)
   + zero-duplicate guarantee + provenance verification + poller wiring.
2. Focused OS Hardware Adapters (Cisco full family, F5 BIG-IP, ExtremeXOS, Huawei YunShan).
3. Whitelisted sensor_value (count/charge/runtime/humidity) & transceiver/PSU voltage/current
   polling + Prometheus export, plus dynamic threshold OID walking & scaling.
4. SNMPv3 Extended Privacy (AES-192 / AES-256 Blumenthal & Cisco Reeder AES-192C / AES-256C)
   real encrypt/decrypt round-trip via puresnmp USM + credential builders.
5. All 7 P1/P2 fixes (P1-1 regex, P1-2 complete_oids isolation, P1-3 10m presence re-probe,
   P1-5 discovery normalization parity, P1-6 bulk-walk empty-table guard, P1-7 enterprise OIDs,
   P2-1/P2-2 dead variable & Comware CPU metadata).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from services import (
    librenms_source_policy as policy,
    snmp_hardware_inventory_service as inv,
    snmp_hardware_poller_service as poller,
    snmp_hardware_probe_service as probe,
    snmp_import_identification_service as import_id,
    snmp_service,
    snmp_standard_hardware_service as std_hw,
    snmp_v3_aes_ext as aes_ext,
    snmp_vendor_registry as vendor_reg,
)


def _walk_from(tables: dict[str, list[tuple[str, str]]]):
    async def _walk(_ip, _community, oid, _port, _version):
        return list(tables.get(oid, []))

    return _walk


# ---------------------------------------------------------------------------
# 1. Standard-MIB Fallback Layer (HOST-RESOURCES, UCD-SNMP, ENTITY-SENSOR, CISCO-ENTITY-SENSOR)
# ---------------------------------------------------------------------------


def test_standard_mib_host_resources_cpu_and_ram_only_filter() -> None:
    tables = {
        std_hw.OID_HR_PROCESSOR_LOAD: [("1", "24"), ("2", "38")],
        std_hw.OID_HR_STORAGE_TYPE: [
            ("1", std_hw.OID_HR_STORAGE_RAM_TYPE),
            ("2", "1.3.6.1.2.1.25.2.1.4"),  # hrStorageFixedDisk -> MUST ignore
            ("3", std_hw.OID_HR_STORAGE_RAM_TYPE),  # size=0 -> MUST ignore
        ],
        std_hw.OID_HR_STORAGE_DESCR: [("1", "Physical RAM"), ("2", "/var/log"), ("3", "Empty RAM")],
        std_hw.OID_HR_STORAGE_ALLOC_UNITS: [("1", "4096"), ("2", "4096"), ("3", "4096")],
        std_hw.OID_HR_STORAGE_SIZE: [("1", "1000"), ("2", "50000"), ("3", "0")],
        std_hw.OID_HR_STORAGE_USED: [("1", "620"), ("2", "45000"), ("3", "0")],
    }
    res = asyncio.run(
        std_hw.probe_standard_mib_hardware(
            "192.0.2.1",
            "public",
            161,
            existing_sensors=[],
            identity={"vendor": "Sangfor"},
            walk_func=_walk_from(tables),
        )
    )
    sensors = res["sensors"]
    cpus = [s for s in sensors if s["component_class"] == "processor"]
    mems = [s for s in sensors if s["component_class"] == "memory_pool"]
    assert len(cpus) == 2
    assert [c["value"] for c in cpus] == [24.0, 38.0]
    assert len(mems) == 1
    assert mems[0]["sensor_name"] == "Physical RAM"
    assert mems[0]["value"] == pytest.approx(62.0, abs=0.01)
    assert all(s["source_type"] == policy.STANDARD_MIB_FALLBACK_SOURCE_TYPE for s in sensors)
    assert all(policy.verify_standard_mib_fallback(s) for s in sensors)
    assert all(policy.is_trusted_hardware_sensor(s) for s in sensors)


def test_standard_mib_ucd_snmp_cpu_and_linux_memory_excludes_buffer_cache(monkeypatch) -> None:
    scalars = {
        std_hw.OID_UCD_CPU_IDLE: "73",  # 100 - 73 = 27% busy
        std_hw.OID_UCD_MEM_TOTAL_REAL: "1000000",
        std_hw.OID_UCD_MEM_AVAIL_REAL: "200000",
        std_hw.OID_UCD_MEM_BUFFER: "100000",
        std_hw.OID_UCD_MEM_CACHED: "300000",  # used = 1000k - 200k - 100k - 300k = 400k -> 40%
    }

    async def fake_get_many(_ip, _community, oids, _port, _version):
        return {oid: scalars.get(oid) for oid in oids}

    monkeypatch.setattr(snmp_service, "_snmp_get_many_versioned", fake_get_many)

    res = asyncio.run(
        std_hw.probe_standard_mib_hardware(
            "192.0.2.2",
            "public",
            161,
            existing_sensors=[],
            identity={"vendor": "Topsec"},
            walk_func=_walk_from({}),  # HOST-RESOURCES empty -> falls back to UCD-SNMP
            get_many_func=fake_get_many,
        )
    )
    sensors = res["sensors"]
    cpu = next(s for s in sensors if s["component_class"] == "processor")
    mem = next(s for s in sensors if s["component_class"] == "memory_pool")
    assert cpu["value"] == pytest.approx(27.0, abs=0.01)
    assert mem["value"] == pytest.approx(40.0, abs=0.01)
    assert mem["metadata"]["poll_plan"]["kind"] == "ucd_memory"
    assert all(policy.is_trusted_hardware_sensor(s) for s in sensors)

    # Verify poll_hardware_inventory executes ucd_memory poll_plan accurately
    persisted: list[dict[str, Any]] = []
    monkeypatch.setattr(probe, "_persist_hardware_sensor_samples", lambda rows: persisted.extend(rows))
    mem_row = {
        **mem,
        "device_id": "dev-ucd",
        "sensor_key": "ucd-mem-0",
        "enabled": True,
        "lifecycle_status": "active",
    }
    cpu_row = {
        **cpu,
        "device_id": "dev-ucd",
        "sensor_key": "ucd-cpu-0",
        "enabled": True,
        "lifecycle_status": "active",
    }
    stats = asyncio.run(
        probe.poll_hardware_inventory("192.0.2.2", "public", 161, "2c", [cpu_row, mem_row])
    )
    assert stats == {"good": 2, "missing": 0, "invalid": 0, "unsupported_mapping": 0, "failed": 0}
    by_key = {row["sensor_key"]: row for row in persisted}
    assert by_key["ucd-cpu-0"]["value"] == pytest.approx(27.0, abs=0.01)
    assert by_key["ucd-mem-0"]["value"] == pytest.approx(40.0, abs=0.01)


def test_standard_mib_entity_sensor_rfc3433_scaling_and_oper_status() -> None:
    tables = {
        std_hw.OID_ENT_PHY_SENSOR_TYPE: [
            ("10", "8"),  # celsius
            ("11", "10"),  # rpm
            ("12", "8"),  # celsius but unavailable -> MUST skip
        ],
        std_hw.OID_ENT_PHY_SENSOR_SCALE: [
            ("10", "9"),  # units (10^0)
            ("11", "9"),  # units (10^0)
            ("12", "9"),
        ],
        std_hw.OID_ENT_PHY_SENSOR_PRECISION: [
            ("10", "1"),  # 455 * 10^(0-1) = 45.5 C
            ("11", "0"),  # 4200 RPM
            ("12", "1"),
        ],
        std_hw.OID_ENT_PHY_SENSOR_VALUE: [
            ("10", "455"),
            ("11", "4200"),
            ("12", "999"),
        ],
        std_hw.OID_ENT_PHY_SENSOR_OPER_STATUS: [
            ("10", "1"),  # ok
            ("11", "1"),  # ok
            ("12", "2"),  # unavailable -> skip
        ],
        std_hw.OID_ENT_PHYSICAL_NAME: [
            ("10", "Chassis Inlet Temp"),
            ("11", "Fan Tray 1"),
            ("12", "Unplugged Temp"),
        ],
    }
    res = asyncio.run(
        std_hw.probe_standard_mib_hardware(
            "192.0.2.3",
            "public",
            161,
            existing_sensors=[
                {"component_class": "processor", "quality": "good"},
                {"component_class": "memory_pool", "quality": "good"},
            ],
            identity={"vendor": "Arista"},
            walk_func=_walk_from(tables),
        )
    )
    sensors = res["sensors"]
    assert len(sensors) == 2
    temp = next(s for s in sensors if s["component_class"] == "temperature")
    fan = next(s for s in sensors if s["component_class"] == "fan")
    assert temp["value"] == pytest.approx(45.5, abs=0.01)
    assert temp["sensor_name"] == "Chassis Inlet Temp"
    assert fan["value"] == pytest.approx(4200.0, abs=0.01)
    assert fan["sensor_name"] == "Fan Tray 1"
    assert all(policy.is_trusted_hardware_sensor(s) for s in sensors)


def test_standard_mib_cisco_entity_sensor_dbm_thresholds_and_vendor_guard() -> None:
    tables = {
        std_hw.OID_CISCO_SENSOR_TYPE: [("100", "14"), ("101", "8")],  # 14=dBm, 8=celsius
        std_hw.OID_CISCO_SENSOR_SCALE: [("100", "9"), ("101", "9")],  # units
        std_hw.OID_CISCO_SENSOR_PRECISION: [("100", "1"), ("101", "0")],  # -52 * 0.1 = -5.2 dBm; 42 C
        std_hw.OID_CISCO_SENSOR_VALUE: [("100", "-52"), ("101", "42")],
        std_hw.OID_CISCO_SENSOR_STATUS: [("100", "1"), ("101", "1")],
        std_hw.OID_CISCO_THRESH_SEVERITY: [("100.1", "20"), ("100.2", "30")],  # 20=major(crit), 30=critical
        std_hw.OID_CISCO_THRESH_RELATION: [("100.1", "4"), ("100.2", "1")],  # 4=greaterOrEqual(upper), 1=lessThan(lower)
        std_hw.OID_CISCO_THRESH_VALUE: [("100.1", "20"), ("100.2", "-180")],  # +2.0 dBm, -18.0 dBm
        std_hw.OID_ENT_PHYSICAL_NAME: [("100", "Te1/0/1 Rx Power"), ("101", "Switch 1 HotSpot")],
    }
    # Non-Cisco vendor must NOT probe CISCO-ENTITY-SENSOR-MIB
    non_cisco = asyncio.run(
        std_hw.probe_standard_mib_hardware(
            "192.0.2.4",
            "public",
            161,
            existing_sensors=[
                {"component_class": "processor", "quality": "good"},
                {"component_class": "memory_pool", "quality": "good"},
            ],
            identity={"vendor": "Juniper"},
            walk_func=_walk_from(tables),
        )
    )
    assert non_cisco["sensors"] == []

    # Cisco vendor probes CISCO-ENTITY-SENSOR-MIB with dBm + scaled thresholds
    cisco = asyncio.run(
        std_hw.probe_standard_mib_hardware(
            "192.0.2.4",
            "public",
            161,
            existing_sensors=[
                {"component_class": "processor", "quality": "good"},
                {"component_class": "memory_pool", "quality": "good"},
            ],
            identity={"vendor": "Cisco"},
            walk_func=_walk_from(tables),
        )
    )
    by_class = {s["component_class"]: s for s in cisco["sensors"]}
    assert set(by_class) == {"optical_power", "temperature"}
    opt = by_class["optical_power"]
    assert opt["group_name"] == "transceiver"
    assert opt["measurement_type"] == "optical_power_dbm"
    assert opt["value"] == pytest.approx(-5.2, abs=0.01)
    assert opt["thresholds"]["critical_upper"] == pytest.approx(2.0, abs=0.01)
    assert opt["thresholds"]["critical_lower"] == pytest.approx(-18.0, abs=0.01)
    assert by_class["temperature"]["value"] == pytest.approx(42.0, abs=0.01)
    assert all(policy.is_trusted_hardware_sensor(s) for s in cisco["sensors"])


def test_standard_mib_zero_duplicate_guarantee() -> None:
    tables = {
        std_hw.OID_HR_PROCESSOR_LOAD: [("1", "50")],
        std_hw.OID_HR_STORAGE_TYPE: [("1", std_hw.OID_HR_STORAGE_RAM_TYPE)],
        std_hw.OID_HR_STORAGE_DESCR: [("1", "RAM")],
        std_hw.OID_HR_STORAGE_SIZE: [("1", "100")],
        std_hw.OID_HR_STORAGE_USED: [("1", "55")],
    }
    # Existing good processor -> standard fallback skips processor, only fills memory_pool
    res = asyncio.run(
        std_hw.probe_standard_mib_hardware(
            "192.0.2.5",
            "public",
            161,
            existing_sensors=[{"component_class": "processor", "quality": "good"}],
            identity={"vendor": "Huawei"},
            walk_func=_walk_from(tables),
        )
    )
    classes = [s["component_class"] for s in res["sensors"]]
    assert "processor" not in classes
    assert classes == ["memory_pool"]

    # Tampered provenance fails closed
    tampered = dict(res["sensors"][0])
    tampered["metadata"] = {**tampered["metadata"], "source_commit": "0000dead"}
    assert policy.verify_standard_mib_fallback(tampered) is False
    assert policy.is_trusted_hardware_sensor(tampered) is False


def test_poller_discover_device_runs_standard_mib_fallback_when_no_yaml_rule(monkeypatch) -> None:
    from services import librenms_rule_service

    monkeypatch.setattr(librenms_rule_service, "ensure_rules_available", lambda: None)

    async def fake_read_identity(*_args, **_kwargs):
        return {
            "sys_object_id": "1.3.6.1.4.1.14331.1.1",
            "sys_descr": "Topsec Next-Gen Firewall",
            "sys_name": "fw-topsec-01",
            "sys_contact": "",
            "sys_location": "",
        }

    async def fake_resolve_live(**_kwargs):
        return {"status": "identified", "vendor": "Topsec", "model": "NGFW"}, None

    async def fake_std_probe(*_args, **_kwargs):
        return {
            "sensors": [
                {
                    "source_type": policy.STANDARD_MIB_FALLBACK_SOURCE_TYPE,
                    "source_id": "standard:host-resources:cpu:1",
                    "component_class": "processor",
                    "measurement_type": "cpu_usage_percent",
                    "index": [1],
                    "index_labels": {"index": "1"},
                    "oid": std_hw.OID_HR_PROCESSOR_LOAD,
                    "unit": "percent",
                    "scale": 1.0,
                    "offset": 0.0,
                    "states": {},
                    "thresholds": {},
                    "metadata": {
                        "source_type": policy.STANDARD_MIB_FALLBACK_SOURCE_TYPE,
                        "source_commit": policy.PINNED_LIBRENMS_COMMIT,
                        "source_path": "mibs/HOST-RESOURCES-MIB",
                        "mib_source_files": ["mibs/HOST-RESOURCES-MIB"],
                    },
                    "sensor_name": "Processor 1",
                    "entity_name": "Processor 1",
                    "group_name": "processor",
                    "presence_status": "present",
                    "value": 31.0,
                    "raw_value": "31",
                    "quality": "good",
                }
            ],
            "category_results": [
                {
                    "source_type": policy.STANDARD_MIB_FALLBACK_SOURCE_TYPE,
                    "component_class": "processor",
                    "status": "success",
                    "coverage_complete": True,
                }
            ],
        }

    monkeypatch.setattr(poller, "_read_system_identity", fake_read_identity)
    monkeypatch.setattr(poller, "_resolve_identity_and_rule_live", fake_resolve_live)
    monkeypatch.setattr(std_hw, "probe_standard_mib_hardware", fake_std_probe)

    result = asyncio.run(
        poller._discover_device(
            device={"id": "dev-topsec-1", "vendor": "Topsec"},
            ip="192.0.2.10",
            community="public",
            port=161,
            version="2c",
            persist=False,
        )
    )
    assert result["status"] == "success"
    assert result["sensor_count"] == 1
    assert result["sensors"][0]["source_type"] == policy.STANDARD_MIB_FALLBACK_SOURCE_TYPE


# ---------------------------------------------------------------------------
# 2. Focused OS Hardware Adapters (Cisco full family, F5, EXOS, YunShan)
# ---------------------------------------------------------------------------


def test_focused_os_adapters_manifest_verification_all_12_keys() -> None:
    expected = {
        "ios", "iosxe", "iosxr", "nxos", "asa", "ftd", "ciscowlc",
        "comware", "vrp", "yunshan", "f5", "exos",
    }
    assert expected.issubset(probe.FOCUSED_OS_ADAPTER_KEYS)
    for os_key in expected:
        lineage = probe._librenms_os_rule_lineage(os_key)
        assert lineage is not None, f"Missing lineage for {os_key}"
        assert policy.verify_librenms_os_rule({"source_type": "librenms_os_rule", **lineage}) is True


@pytest.mark.parametrize("os_key", ["iosxe", "nxos", "asa", "ftd"])
def test_cisco_family_os_adapter_collects_cpu_and_memory(monkeypatch, os_key: str) -> None:
    symbol_oids = {
        "cpmCPUTotal5minRev": "1.3.6.1.4.1.9.9.109.1.1.1.1.8",
        "cpmCPUTotal5min": "1.3.6.1.4.1.9.9.109.1.1.1.1.5",
        "cpmCPUTotalPhysicalIndex": "1.3.6.1.4.1.9.9.109.1.1.1.1.2",
        "cpmCore5min": "1.3.6.1.4.1.9.9.109.1.1.2.1.5",
        "cpmCPUMemoryUsed": "1.3.6.1.4.1.9.9.109.1.1.1.1.12",
        "cpmCPUMemoryFree": "1.3.6.1.4.1.9.9.109.1.1.1.1.13",
        "cpmCPUMemoryHCUsed": "1.3.6.1.4.1.9.9.109.1.1.1.1.17",
        "cpmCPUMemoryHCFree": "1.3.6.1.4.1.9.9.109.1.1.1.1.19",
        "avgBusy5": "1.3.6.1.4.1.9.2.1.58",
        "ceqfpUtilProcessingLoad": "1.3.6.1.4.1.9.9.715.1.1.6.1.14",
        "cempMemPoolUsed": "1.3.6.1.4.1.9.9.221.1.1.1.1.7",
        "cempMemPoolFree": "1.3.6.1.4.1.9.9.221.1.1.1.1.8",
        "cempMemPoolHCUsed": "1.3.6.1.4.1.9.9.221.1.1.1.1.18",
        "cempMemPoolHCFree": "1.3.6.1.4.1.9.9.221.1.1.1.1.20",
        "cempMemPoolValid": "1.3.6.1.4.1.9.9.221.1.1.1.1.6",
        "cempMemPoolName": "1.3.6.1.4.1.9.9.221.1.1.1.1.3",
        "ciscoMemoryPoolUsed": "1.3.6.1.4.1.9.9.48.1.1.1.5",
        "ciscoMemoryPoolFree": "1.3.6.1.4.1.9.9.48.1.1.1.6",
        "ciscoMemoryPoolName": "1.3.6.1.4.1.9.9.48.1.1.1.2",
        "entPhysicalName": "1.3.6.1.2.1.47.1.1.1.1.7",
    }
    monkeypatch.setattr(probe, "verify_bundled_rule", lambda _r: True)
    monkeypatch.setattr(probe, "get_db_connection", lambda: None)
    monkeypatch.setattr(
        probe,
        "_resolve_pinned_librenms_mib_symbol",
        lambda _conn, _mib, sym, cache=None: symbol_oids.get(sym, ""),
    )
    tables = {
        symbol_oids["cpmCPUTotal5minRev"]: [("1", "33")],
        symbol_oids["cpmCPUTotalPhysicalIndex"]: [("1", "10")],
        symbol_oids["entPhysicalName"]: [("10", "Supervisor 1")],
        symbol_oids["cempMemPoolUsed"]: [("10.1", "600")],
        symbol_oids["cempMemPoolFree"]: [("10.1", "400")],
        symbol_oids["cempMemPoolValid"]: [("10.1", "1")],
        symbol_oids["cempMemPoolName"]: [("10.1", "Processor")],
    }
    res = asyncio.run(
        probe.probe_librenms_os_hardware(
            "192.0.2.20",
            "public",
            161,
            rule={"os_key": os_key, "vendor": "Cisco"},
            identity={"vendor": "Cisco"},
            walk_func=_walk_from(tables),
        )
    )
    sensors = res["sensors"]
    cpu = next(s for s in sensors if s["component_class"] == "processor")
    mem = next(s for s in sensors if s["component_class"] == "memory_pool")
    assert cpu["source_id"] == f"{os_key}:processor:1"
    assert cpu["value"] == 33.0
    assert mem["source_id"] == f"{os_key}:mempool:cemp:10.1"
    assert mem["value"] == pytest.approx(60.0, abs=0.01)
    assert all(policy.is_trusted_hardware_sensor(s) for s in sensors)


def test_f5_exos_and_yunshan_os_adapters(monkeypatch) -> None:
    symbol_oids = {
        "sysMultiHostCpuUsageRatio5m": "1.3.6.1.4.1.3375.2.1.7.5.2.1.35",
        "sysMultiHostCpuUsageRatio1m": "1.3.6.1.4.1.3375.2.1.7.5.2.1.27",
        "sysMultiHostCpuUsageRatio": "1.3.6.1.4.1.3375.2.1.7.5.2.1.11",
        "sysMultiHostCpuHostId": "1.3.6.1.4.1.3375.2.1.7.5.2.1.1",
        "sysMultiHostCpuIndex": "1.3.6.1.4.1.3375.2.1.7.5.2.1.2",
        "extremeCpuMonitorSystemUtilization5mins": "1.3.6.1.4.1.1916.1.32.1.4.1.8",
        "extremeCpuMonitorSystemUtilization1min": "1.3.6.1.4.1.1916.1.32.1.4.1.7",
        "extremeCpuMonitorSystemUtilization5secs": "1.3.6.1.4.1.1916.1.32.1.4.1.5",
        "extremeCpuMonitorTotalUtilization": "1.3.6.1.4.1.1916.1.32.1.2",
        "extremeMemoryMonitorSystemTotal": "1.3.6.1.4.1.1916.1.32.2.2.1.2",
        "extremeMemoryMonitorSystemFree": "1.3.6.1.4.1.1916.1.32.2.2.1.3",
        "extremeMemoryMonitorSystemUsage": "1.3.6.1.4.1.1916.1.32.2.2.1.4",
        "hwEntityMemUsage": "1.3.6.1.4.1.2011.5.25.31.1.1.1.1.9",
        "hwEntityMemSize": "1.3.6.1.4.1.2011.5.25.31.1.1.1.1.15",
        "hwEntityMemSizeMega": "1.3.6.1.4.1.2011.5.25.31.1.1.1.1.37",
        "hwEntityBomEnDesc": "1.3.6.1.4.1.2011.5.25.31.1.1.1.1.21",
        "entPhysicalName": "1.3.6.1.2.1.47.1.1.1.1.7",
    }
    monkeypatch.setattr(probe, "verify_bundled_rule", lambda _r: True)
    monkeypatch.setattr(probe, "get_db_connection", lambda: None)
    monkeypatch.setattr(
        probe,
        "_resolve_pinned_librenms_mib_symbol",
        lambda _conn, _mib, sym, cache=None: symbol_oids.get(sym, ""),
    )

    # F5 BIG-IP
    f5_res = asyncio.run(
        probe.probe_librenms_os_hardware(
            "192.0.2.21",
            "public",
            161,
            rule={"os_key": "f5", "vendor": "F5"},
            identity={"vendor": "F5"},
            walk_func=_walk_from(
                {
                    symbol_oids["sysMultiHostCpuUsageRatio5m"]: [("1.0", "19"), ("1.1", "27")],
                    symbol_oids["sysMultiHostCpuHostId"]: [("1.0", "0"), ("1.1", "0")],
                    symbol_oids["sysMultiHostCpuIndex"]: [("1.0", "1"), ("1.1", "2")],
                }
            ),
        )
    )
    assert len(f5_res["sensors"]) == 2
    assert f5_res["sensors"][0]["sensor_name"] == "Host 0 CPU 1"
    assert f5_res["sensors"][0]["value"] == 19.0
    assert all(policy.is_trusted_hardware_sensor(s) for s in f5_res["sensors"])

    # ExtremeXOS
    exos_res = asyncio.run(
        probe.probe_librenms_os_hardware(
            "192.0.2.22",
            "public",
            161,
            rule={"os_key": "exos", "vendor": "Extreme"},
            identity={"vendor": "Extreme"},
            walk_func=_walk_from(
                {
                    symbol_oids["extremeCpuMonitorSystemUtilization5mins"]: [("1", "41")],
                    symbol_oids["extremeMemoryMonitorSystemTotal"]: [("1", "1048576")],
                    symbol_oids["extremeMemoryMonitorSystemUsage"]: [("1", "524288")],
                }
            ),
        )
    )
    exos_cpu = next(s for s in exos_res["sensors"] if s["component_class"] == "processor")
    exos_mem = next(s for s in exos_res["sensors"] if s["component_class"] == "memory_pool")
    assert exos_cpu["value"] == 41.0
    assert exos_mem["value"] == pytest.approx(50.0, abs=0.01)
    assert all(policy.is_trusted_hardware_sensor(s) for s in exos_res["sensors"])

    # Huawei YunShan
    ys_res = asyncio.run(
        probe.probe_librenms_os_hardware(
            "192.0.2.23",
            "public",
            161,
            rule={"os_key": "yunshan", "vendor": "Huawei"},
            identity={"vendor": "Huawei"},
            walk_func=_walk_from(
                {
                    symbol_oids["hwEntityMemUsage"]: [("16777216", "48")],
                    symbol_oids["hwEntityMemSizeMega"]: [("16777216", "4096")],
                    symbol_oids["entPhysicalName"]: [("16777216", "MPU Slot 1")],
                }
            ),
        )
    )
    assert len(ys_res["sensors"]) == 1
    assert ys_res["sensors"][0]["source_id"] == "yunshan:mempool:16777216"
    assert ys_res["sensors"][0]["value"] == 48.0
    assert all(policy.is_trusted_hardware_sensor(s) for s in ys_res["sensors"])


# ---------------------------------------------------------------------------
# 3. Whitelisted sensor_value & Transceiver/PSU Voltage/Current + Dynamic Threshold OIDs
# ---------------------------------------------------------------------------


def test_whitelisted_sensor_value_and_transceiver_psu_polling_and_export(monkeypatch) -> None:
    allowed_sensors = [
        {"component_class": "count", "measurement_type": "sensor_value", "group_name": "count"},
        {"component_class": "charge", "measurement_type": "sensor_value", "group_name": "ups"},
        {"component_class": "runtime", "measurement_type": "sensor_value", "group_name": "ups"},
        {"component_class": "humidity", "measurement_type": "sensor_value", "group_name": "env"},
        {"component_class": "transceiver", "measurement_type": "voltage_volts", "group_name": "transceiver"},
        {"component_class": "transceiver", "measurement_type": "current_amperes", "group_name": "transceiver"},
        {"component_class": "power_supply", "measurement_type": "voltage_volts", "group_name": "power_supply"},
        {"component_class": "power_supply", "measurement_type": "current_amperes", "group_name": "power_supply"},
    ]
    excluded_sensors = [
        {"component_class": "generic", "measurement_type": "sensor_value", "group_name": "misc"},
        {"component_class": "voltage", "measurement_type": "voltage_volts", "group_name": "board"},
        {"component_class": "current", "measurement_type": "current_amperes", "group_name": "board"},
    ]
    for s in allowed_sensors:
        assert inv.is_sensor_poll_and_export_allowed(s) is True, f"Should allow {s}"
    for s in excluded_sensors:
        assert inv.is_sensor_poll_and_export_allowed(s) is False, f"Should exclude {s}"

    # Verify poll_hardware_inventory polls whitelisted sensors & skips generic unwhitelisted ones
    persisted: list[dict[str, Any]] = []
    monkeypatch.setattr(probe, "_persist_hardware_sensor_samples", lambda rows: persisted.extend(rows))
    oid = "1.3.6.1.4.1.55555.88.1"
    test_rows = [
        {
            "device_id": "d1",
            "sensor_key": "ups-charge",
            "component_class": "charge",
            "group_name": "ups",
            "measurement_type": "sensor_value",
            "enabled": True,
            "lifecycle_status": "active",
            "metadata": {"poll_plan": {"kind": "direct", "oid": oid, "index": "1"}},
        },
        {
            "device_id": "d1",
            "sensor_key": "xcvr-vcc",
            "component_class": "transceiver",
            "group_name": "transceiver",
            "measurement_type": "voltage_volts",
            "enabled": True,
            "lifecycle_status": "active",
            "metadata": {"poll_plan": {"kind": "direct", "oid": oid, "index": "2", "factor": 0.001}},
        },
        {
            "device_id": "d1",
            "sensor_key": "generic-skip",
            "component_class": "generic",
            "group_name": "misc",
            "measurement_type": "sensor_value",
            "enabled": True,
            "lifecycle_status": "active",
            "metadata": {"poll_plan": {"kind": "direct", "oid": oid, "index": "3"}},
        },
    ]
    stats = asyncio.run(
        probe.poll_hardware_inventory(
            "192.0.2.30",
            "public",
            161,
            "2c",
            test_rows,
            walk_func=_walk_from({oid: [("1", "95"), ("2", "3300"), ("3", "77")]}),
        )
    )
    assert stats == {"good": 2, "missing": 0, "invalid": 0, "unsupported_mapping": 0, "failed": 0}
    values = {r["sensor_key"]: r["value"] for r in persisted}
    assert set(values) == {"ups-charge", "xcvr-vcc"}
    assert values["ups-charge"] == pytest.approx(95.0)
    assert values["xcvr-vcc"] == pytest.approx(3.3)

    # Verify Prometheus render_hardware_metrics exports whitelisted & omits unwhitelisted
    rendered = inv.render_hardware_metrics(
        [
            {
                "device_id": "d1",
                "sensor_key": "ups-charge",
                "component_class": "charge",
                "group_name": "ups",
                "measurement_type": "sensor_value",
                "sensor_name": "Battery Charge",
                "entity_name": "Battery",
                "unit": "percent",
                "last_value": 95.0,
                "last_quality": "good",
                "last_success_at": datetime.now(timezone.utc),
                "metadata": {},
            },
            {
                "device_id": "d1",
                "sensor_key": "generic-skip",
                "component_class": "generic",
                "group_name": "misc",
                "measurement_type": "sensor_value",
                "sensor_name": "Generic",
                "entity_name": "Generic",
                "unit": "count",
                "last_value": 77.0,
                "last_quality": "good",
                "last_success_at": datetime.now(timezone.utc),
                "metadata": {},
            },
        ],
        {
            "d1": {
                "device_id": "d1",
                "device_name": "sw-1",
                "ip_address": "192.0.2.30",
                "vendor": "Huawei",
                "platform": "vrp",
            }
        },
    )
    assert 'sensor_key="ups-charge"' in rendered
    assert 'sensor_key="generic-skip"' not in rendered


def test_dynamic_threshold_oid_walking_and_scaling(monkeypatch) -> None:
    value_oid = "1.3.6.1.4.1.2011.5.25.31.1.1.1.1.11"
    warn_oid = "1.3.6.1.4.1.2011.5.25.31.1.1.1.1.12"
    high_oid = "1.3.6.1.4.1.2011.5.25.31.1.1.1.1.13"

    compiled, needed = probe._resolve_definition_limits(
        None,
        {
            "warn_limit": f".{warn_oid}.{{{{ $index }}}}",
            "high_limit": high_oid,
            "low_limit": -5,
        },
        vendor="huawei",
        cache={},
    )
    assert needed == {warn_oid, high_oid}
    thresholds = probe._evaluate_definition_thresholds(
        compiled,
        suffix="10",
        rows_by_oid={warn_oid: {"10": "650"}, high_oid: {"10": "750"}},
        poll_factor=0.1,
        poll_offset=0.0,
    )
    assert thresholds == {
        "warning_upper": 65.0,
        "critical_upper": 75.0,
        "critical_lower": -5.0,
    }

    # Verify user_func (uw_to_dbm) also scales dynamic optical thresholds
    opt_compiled, _ = probe._resolve_definition_limits(
        None,
        {"high_limit": high_oid, "low_limit": warn_oid},
        vendor="huawei",
        cache={},
    )
    opt_thresholds = probe._evaluate_definition_thresholds(
        opt_compiled,
        suffix="1",
        rows_by_oid={high_oid: {"1": "1000"}, warn_oid: {"1": "100"}},  # 1000 uW = 0 dBm, 100 uW = -10 dBm
        poll_factor=1.0,
        poll_offset=0.0,
        user_func="uw_to_dbm",
        native_transform_supported=True,
    )
    assert opt_thresholds["critical_upper"] == pytest.approx(0.0, abs=0.01)
    assert opt_thresholds["critical_lower"] == pytest.approx(-10.0, abs=0.01)

    # Full probe_librenms_hardware end-to-end check verifying limit OIDs are walked & persisted as numeric thresholds
    rule = {
        "id": "dyn-thresh-test",
        "os_key": "vrp",
        "vendor": "Huawei",
        "source_commit": policy.PINNED_LIBRENMS_COMMIT,
        "discovery_source_path": "resources/definitions/os_discovery/vrp.yaml",
        "hardware_definitions": {
            "sensors": [
                {
                    "source_module": "sensors",
                    "source_class": "temperature",
                    "component_class": "temperature",
                    "value_oid": value_oid,
                    "divisor": 10,
                    "descr": "Board Temp {{ $index }}",
                    "limits": {
                        "warn_limit": f".{warn_oid}.{{{{ $index }}}}",
                        "high_limit": f".{high_oid}.{{{{ $index }}}}",
                    },
                }
            ]
        },
    }
    monkeypatch.setattr(probe, "verify_bundled_rule", lambda _r: True)
    monkeypatch.setattr(probe, "_pinned_hardware_definition_matches", lambda _r: True)
    monkeypatch.setattr(probe, "get_db_connection", lambda: None)
    walked_oids: list[str] = []

    async def recording_walk(_ip, _comm, oid, _port, _ver):
        walked_oids.append(oid)
        data = {
            value_oid: [("10", "435")],
            warn_oid: [("10", "650")],
            high_oid: [("10", "750")],
        }
        return data.get(oid, [])

    out = asyncio.run(
        probe.probe_librenms_hardware(
            "192.0.2.31",
            "public",
            161,
            rule=rule,
            identity={"vendor": "Huawei"},
            walk_func=recording_walk,
        )
    )
    assert warn_oid in walked_oids and high_oid in walked_oids
    assert len(out["sensors"]) == 1
    assert out["sensors"][0]["value"] == 43.5
    assert out["sensors"][0]["thresholds"] == {"warning_upper": 65.0, "critical_upper": 75.0}


# ---------------------------------------------------------------------------
# 4. SNMPv3 Extended Privacy (AES-192 / AES-256 / AES-192C / AES-256C)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("priv_proto", ["aes192", "aes256", "aes192c", "aes256c"])
@pytest.mark.parametrize("auth_proto", ["sha1", "sha256"])
def test_snmpv3_aes192_aes256_roundtrip_encrypt_decrypt(priv_proto: str, auth_proto: str) -> None:
    from puresnmp.credentials import Auth, Priv, V3
    import puresnmp.plugins.priv as priv_plugins
    from puresnmp_plugins.security import usm as puresnmp_usm

    aes_ext.register_snmpv3_aes_extensions()
    plugin = priv_plugins.create(priv_proto)
    engine_id = bytes.fromhex("80001f8880e9630000d61ff449")
    v3_creds = V3(
        "netops-v3",
        Auth(b"SuperSecretAuthPass123!", auth_proto),
        Priv(b"SuperSecretPrivPass123!", priv_proto),
    )
    plaintext = b"\x30\x29\x04\x0d" + engine_id + b"\x04\x00\xa0\x16\x02\x01\x01\x02\x01\x00\x02\x01\x00\x30\x0b\x30\x09\x06\x05\x2b\x06\x01\x02\x01\x05\x00"

    # Verify USM localise_key hook is active & returns expected AES key length
    localised = puresnmp_usm.localise_key(v3_creds, engine_id)
    expected_len = 24 if "192" in priv_proto else 32
    assert len(localised) == expected_len

    encrypted_bytes, salt = plugin.encrypt_data(
        localised,
        engine_id,
        engine_boots=42,
        engine_time=123456,
        data=plaintext,
    )
    assert encrypted_bytes != plaintext
    assert len(salt) == 8

    decrypted = plugin.decrypt_data(
        localised,
        engine_id,
        engine_boots=42,
        engine_time=123456,
        salt=salt,
        data=encrypted_bytes,
    )
    assert decrypted[: len(plaintext)] == plaintext


def test_snmpv3_blumenthal_vs_cisco_reeder_key_extension_distinct() -> None:
    from puresnmp.credentials import Auth, Priv, V3

    aes_ext.register_snmpv3_aes_extensions()
    engine_id = bytes.fromhex("800000090300001a2b3c4d5e")

    k_192 = aes_ext.localise_key_extended(V3("u", Auth(b"Auth!", "sha1"), Priv(b"CiscoKeyTest!", "aes192")), engine_id)
    k_192c = aes_ext.localise_key_extended(V3("u", Auth(b"Auth!", "sha1"), Priv(b"CiscoKeyTest!", "aes192c")), engine_id)
    k_256 = aes_ext.localise_key_extended(V3("u", Auth(b"Auth!", "sha1"), Priv(b"CiscoKeyTest!", "aes256")), engine_id)
    k_256c = aes_ext.localise_key_extended(V3("u", Auth(b"Auth!", "sha1"), Priv(b"CiscoKeyTest!", "aes256c")), engine_id)

    assert len(k_192) == 24 and len(k_192c) == 24
    assert len(k_256) == 32 and len(k_256c) == 32
    assert k_192 != k_192c
    assert k_256 != k_256c


@pytest.mark.parametrize(
    "raw_priv,expected",
    [
        ("AES-192", "aes192"),
        ("AES256", "aes256"),
        ("AES-192C", "aes192c"),
        ("AES-256-C", "aes256c"),
    ],
)
def test_snmp_service_and_import_identification_accept_extended_aes(raw_priv: str, expected: str) -> None:
    creds, _ctx = snmp_service._snmpv3_credentials(
        {
            "username": "netops-v3",
            "security_level": "authPriv",
            "auth_protocol": "SHA256",
            "auth_password": "auth-password-123",
            "priv_protocol": raw_priv,
            "priv_password": "priv-password-123",
        }
    )
    assert creds.priv is not None
    assert creds.priv.method == expected
    assert raw_priv.lower() in import_id._SNMPV3_PRIV_METHODS


# ---------------------------------------------------------------------------
# 5. All 7 P1/P2 Fixes
# ---------------------------------------------------------------------------


def test_p1_1_snmp_numeric_parses_units_and_negative_values() -> None:
    assert probe._snmp_numeric("42.5 C") == 42.5
    assert probe._snmp_numeric("-12.34 dBm") == -12.34
    assert probe._snmp_numeric("INTEGER: 85") == 85.0
    assert probe._snmp_numeric("+99.1%") == 99.1
    assert probe._snmp_numeric("No Such Instance") is None


def test_p1_2_complete_oids_isolates_single_nosuchinstance_without_poisoning_siblings(monkeypatch) -> None:
    val_oid = "1.3.6.1.4.1.55555.90.1"
    status_oid = "1.3.6.1.4.1.55555.90.2"
    persisted: list[dict[str, Any]] = []
    monkeypatch.setattr(probe, "_persist_hardware_sensor_samples", lambda rows: persisted.extend(rows))

    # Sensor 1 succeeds; Sensor 2 status returns None (NoSuchInstance).
    # Sensor 1 MUST stay quality="good" (not poisoned by sensor 2's missing status!).
    async def partial_nosuchinstance(_ip, _comm, oids, _port, _ver):
        responses = {
            f"{val_oid}.1": "40",
            f"{status_oid}.1": "1",
            f"{val_oid}.2": "50",
            f"{status_oid}.2": None,
        }
        return {oid: responses.get(oid) for oid in oids}

    monkeypatch.setattr(snmp_service, "_snmp_get_many_versioned", partial_nosuchinstance)
    skip_cond = [{"oid": status_oid, "_oid": status_oid, "op": "!=", "value": "1"}]
    sensors = [
        {
            "device_id": "d-p12",
            "sensor_key": "s1",
            "component_class": "temperature",
            "measurement_type": "temperature_celsius",
            "enabled": True,
            "lifecycle_status": "active",
            "metadata": {
                "poll_plan": {
                    "kind": "direct",
                    "oid": val_oid,
                    "index": "1",
                    "skip_values": skip_cond,
                }
            },
        },
        {
            "device_id": "d-p12",
            "sensor_key": "s2",
            "component_class": "temperature",
            "measurement_type": "temperature_celsius",
            "enabled": True,
            "lifecycle_status": "active",
            "metadata": {
                "poll_plan": {
                    "kind": "direct",
                    "oid": val_oid,
                    "index": "2",
                    "skip_values": skip_cond,
                }
            },
        },
    ]
    stats = asyncio.run(probe.poll_hardware_inventory("192.0.2.40", "public", 161, "2c", sensors))
    by_key = {r["sensor_key"]: r for r in persisted}
    assert by_key["s1"]["quality"] == "good"
    assert by_key["s1"]["value"] == 40.0
    assert stats["good"] >= 1

    # Total timeout (all None) MUST still fail closed as missing
    persisted.clear()

    async def all_timeout(_ip, _comm, oids, _port, _ver):
        return {oid: None for oid in oids}

    monkeypatch.setattr(snmp_service, "_snmp_get_many_versioned", all_timeout)
    stats_timeout = asyncio.run(probe.poll_hardware_inventory("192.0.2.40", "public", 161, "2c", sensors))
    assert stats_timeout["good"] == 0
    assert stats_timeout["missing"] == 2


def test_p1_3_presence_reprobe_polls_disabled_not_present_sensor_and_merges_in_poller(monkeypatch) -> None:
    from services import vault_service

    assert poller.PRESENCE_REPROBE_INTERVAL_SECONDS == 600
    oid = "1.3.6.1.4.1.55555.91.1"
    reprobe_sensor = {
        "device_id": "d-hotplug",
        "sensor_key": "psu-2-state",
        "component_class": "power_supply",
        "measurement_type": "component_state",
        "enabled": False,
        "presence_status": "not_present",
        "lifecycle_status": "active",
        "states": [{"value": 1, "generic": 0, "descr": "normal"}],
        "metadata": {"poll_plan": {"kind": "direct", "oid": oid, "index": "2"}},
        "_presence_reprobe": True,
    }
    persisted: list[dict[str, Any]] = []
    monkeypatch.setattr(probe, "_persist_hardware_sensor_samples", lambda rows: persisted.extend(rows))
    stats = asyncio.run(
        probe.poll_hardware_inventory(
            "192.0.2.41",
            "public",
            161,
            "2c",
            [reprobe_sensor],
            walk_func=_walk_from({oid: [("2", "1")]}),
        )
    )
    assert stats["good"] == 1
    assert persisted[0]["sensor_key"] == "psu-2-state"
    assert persisted[0]["quality"] == "good"
    assert persisted[0]["presence_status"] == "present"

    # Verify collect_device_hardware merges due presence re-probe sensors
    active_sensor = {
        "sensor_key": "cpu-0",
        "component_class": "processor",
        "measurement_type": "cpu_usage_percent",
        "enabled": True,
        "last_sample_at": datetime.now(timezone.utc) - timedelta(minutes=5),
    }
    captured_targets: list[list[dict[str, Any]]] = []
    monkeypatch.setattr(
        vault_service,
        "resolve_collector_credentials",
        lambda _d: {"snmp": {"server": "192.0.2.41", "community": "pub", "port": 161, "version": "2c"}},
    )
    monkeypatch.setattr(poller, "_discovery_due", lambda *_a: False)
    monkeypatch.setattr(poller, "_wireless_discovery_due", lambda *_a: False)
    monkeypatch.setattr(poller, "_load_active_sensors", lambda _id: [active_sensor])
    monkeypatch.setattr(poller, "_load_due_presence_reprobe_sensors", lambda _id, _now: [reprobe_sensor])

    async def fake_poll(_ip, _comm, _port, _ver, targets):
        captured_targets.append(list(targets))
        return {"good": len(targets), "missing": 0, "invalid": 0, "unsupported_mapping": 0}

    monkeypatch.setattr(probe, "poll_hardware_inventory", fake_poll)
    res = asyncio.run(poller.collect_device_hardware({"id": "d-hotplug", "ip_address": "192.0.2.41"}))
    assert res["status"] == "success"
    assert [s["sensor_key"] for s in captured_targets[0]] == ["cpu-0", "psu-2-state"]


def test_p1_5_discovery_normalizes_out_of_bounds_cpu_and_temperature(monkeypatch) -> None:
    cpu_oid = "1.3.6.1.4.1.55555.92.1"
    temp_oid = "1.3.6.1.4.1.55555.92.2"
    rule = {
        "id": "norm-test",
        "os_key": "vrp",
        "vendor": "Huawei",
        "source_commit": policy.PINNED_LIBRENMS_COMMIT,
        "discovery_source_path": "resources/definitions/os_discovery/vrp.yaml",
        "hardware_definitions": {
            "processors": [
                {
                    "source_module": "processors",
                    "source_class": "processor",
                    "component_class": "processor",
                    "value_oid": cpu_oid,
                    "descr": "CPU {{ $index }}",
                }
            ],
            "sensors": [
                {
                    "source_module": "sensors",
                    "source_class": "temperature",
                    "component_class": "temperature",
                    "value_oid": temp_oid,
                    "descr": "Temp {{ $index }}",
                }
            ],
        },
    }
    monkeypatch.setattr(probe, "verify_bundled_rule", lambda _r: True)
    monkeypatch.setattr(probe, "_pinned_hardware_definition_matches", lambda _r: True)
    monkeypatch.setattr(probe, "get_db_connection", lambda: None)

    out = asyncio.run(
        probe.probe_librenms_hardware(
            "192.0.2.42",
            "public",
            161,
            rule=rule,
            identity={"vendor": "Huawei"},
            walk_func=_walk_from(
                {
                    cpu_oid: [("1", "45"), ("2", "999")],  # 999% invalid
                    temp_oid: [("1", "42"), ("2", "65535")],  # 65535 C invalid
                }
            ),
        )
    )
    by_name = {s["sensor_name"]: s for s in out["sensors"]}
    assert by_name["CPU 1"]["quality"] == "good" and by_name["CPU 1"]["value"] == 45.0
    assert by_name["CPU 2"]["quality"] == "invalid" and by_name["CPU 2"]["value"] is None
    assert by_name["Temp 1"]["quality"] == "good" and by_name["Temp 1"]["value"] == 42.0
    assert by_name["Temp 2"]["quality"] == "invalid" and by_name["Temp 2"]["value"] is None


def test_p1_6_bulk_walk_does_not_fallback_to_getnext_on_empty_table(monkeypatch) -> None:
    walk_fallback_calls: list[str] = []

    class _FakeClient:
        def __init__(self, *, raise_exc: bool = False) -> None:
            self._raise_exc = raise_exc

        async def bulkwalk(self, _oids, bulk_size=20):
            if self._raise_exc:
                raise RuntimeError("GENERR")
            if False:
                yield None

    async def fake_walk_typed(*args, **kwargs):
        walk_fallback_calls.append(args[2])
        return [("1", "ok")]

    monkeypatch.setattr(snmp_service, "_snmp_walk_typed", fake_walk_typed)

    # Empty table -> NO GETNEXT fallback!
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_a, **_kw: _FakeClient(raise_exc=False))
    rows = asyncio.run(snmp_service._snmp_bulk_walk_typed("192.0.2.43", "public", "1.3.6.1.2.1.2.2.1.2"))
    assert rows == []
    assert walk_fallback_calls == []

    # An ambiguous transport error must not spend a second full timeout on GETNEXT.
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_a, **_kw: _FakeClient(raise_exc=True))
    rows_err = asyncio.run(snmp_service._snmp_bulk_walk_typed("192.0.2.43", "public", "1.3.6.1.2.1.2.2.1.2"))
    assert rows_err == []
    assert rows_err.status == "transport_error"
    assert walk_fallback_calls == []


def test_typed_bulk_walk_reduces_repetitions_after_too_big(monkeypatch) -> None:
    from puresnmp import ObjectIdentifier
    from puresnmp.exc import TooBig

    calls: list[int] = []
    oid = "1.3.6.1.2.1.2.2.1.10"

    class _FakeClient:
        async def bulkwalk(self, _oids, bulk_size=20):
            calls.append(bulk_size)
            if bulk_size > 10:
                raise TooBig(ObjectIdentifier(oid), "response too large")
            if False:
                yield None

        async def walk(self, _oid):
            raise AssertionError("GETNEXT is not needed after reduced GETBULK succeeds")
            yield None

    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_a, **_kw: _FakeClient())
    result = asyncio.run(snmp_service._snmp_bulk_walk_typed(
        "192.0.2.44", "public", oid, timeout=1, max_repetitions=20,
    ))

    assert calls == [20, 10]
    assert result.status == "complete_empty"
    assert result.complete is True


def test_p1_7_enterprise_oid_registry_covers_15_plus_missing_vendors() -> None:
    required_prefixes = {
        "1.3.6.1.4.1.25461.": "Palo Alto",
        "1.3.6.1.4.1.259.": "Edgecore",
        "1.3.6.1.4.1.47196.": "Aruba",
        "1.3.6.1.4.1.11.": "Aruba",
        "1.3.6.1.4.1.3224.": "Juniper",
        "1.3.6.1.4.1.4874.": "Juniper",
        "1.3.6.1.4.1.52642.": "Ruijie",
        "1.3.6.1.4.1.15227.": "Venustech",
        "1.3.6.1.4.1.24968.": "NSFOCUS",
        "1.3.6.1.4.1.14331.": "Topsec",
        "1.3.6.1.4.1.54572.": "Qi An Xin",
        "1.3.6.1.4.1.1991.": "Brocade",
        "1.3.6.1.4.1.1271.": "Ciena",
        "1.3.6.1.4.1.6141.": "Ciena",
        "1.3.6.1.4.1.6027.": "Dell",
        "1.3.6.1.4.1.2272.": "Extreme Networks",
        "1.3.6.1.4.1.5624.": "Extreme Networks",
        "1.3.6.1.4.1.10002.": "Ubiquiti",
    }
    for prefix, expected_vendor in required_prefixes.items():
        actual = vendor_reg.ASSET_VENDOR_ENTERPRISE_PREFIXES.get(prefix)
        assert actual == expected_vendor, f"Expected {prefix} -> {expected_vendor}, got {actual!r}"


def test_p2_1_and_p2_2_no_h3c_comware_dead_var_and_comware_cpu_metadata(monkeypatch) -> None:
    probe_src = Path(probe.__file__).read_text(encoding="utf-8")
    assert "if resolved or not h3c_comware" not in probe_src

    grafana_src = (Path(probe.__file__).resolve().parents[1] / "api" / "grafana_metrics.py").read_text(encoding="utf-8")
    assert "'standard_mib_fallback'" in grafana_src

    # Comware CPU metadata must use librenms_processor_type (not librenms_mempool_type)
    symbol_oids = {
        "hh3cEntityExtCpuUsage": "1.3.6.1.4.1.25506.2.6.1.1.1.1.6",
        "hh3cEntityExtMemUsage": "1.3.6.1.4.1.25506.2.6.1.1.1.1.8",
        "hh3cEntityExtMemSize": "1.3.6.1.4.1.25506.2.6.1.1.1.1.10",
        "hh3cEntityExtTemperature": "1.3.6.1.4.1.25506.2.6.1.1.1.1.12",
        "hh3cEntityExtTemperatureThreshold": "1.3.6.1.4.1.25506.2.6.1.1.1.1.13",
        "entPhysicalName": "1.3.6.1.2.1.47.1.1.1.1.7",
        "entPhysicalClass": "1.3.6.1.2.1.47.1.1.1.1.5",
        "ifAdminStatus": "1.3.6.1.2.1.2.2.1.7",
        "ifName": "1.3.6.1.2.1.31.1.1.1.1",
        "ifDescr": "1.3.6.1.2.1.2.2.1.2",
        "hh3cTransceiverDiagnostic": "1.3.6.1.4.1.25506.2.70.1.1.1.14",
        "hh3cTransceiverCurRXPower": "1.3.6.1.4.1.25506.2.70.1.1.1.12",
        "hh3cTransceiverCurTXPower": "1.3.6.1.4.1.25506.2.70.1.1.1.9",
        "hh3cTransceiverRXPowerHiAlarm": "1.3.6.1.4.1.25506.2.70.1.1.1.25",
        "hh3cTransceiverRXPowerLoAlarm": "1.3.6.1.4.1.25506.2.70.1.1.1.26",
        "hh3cTransceiverRXPowerHiWarn": "1.3.6.1.4.1.25506.2.70.1.1.1.27",
        "hh3cTransceiverRXPowerLoWarn": "1.3.6.1.4.1.25506.2.70.1.1.1.28",
        "hh3cTransceiverTXPowerHiAlarm": "1.3.6.1.4.1.25506.2.70.1.1.1.21",
        "hh3cTransceiverTXPowerLoAlarm": "1.3.6.1.4.1.25506.2.70.1.1.1.22",
        "hh3cTransceiverTXPowerHiWarn": "1.3.6.1.4.1.25506.2.70.1.1.1.23",
        "hh3cTransceiverTXPowerLoWarn": "1.3.6.1.4.1.25506.2.70.1.1.1.24",
        "hh3cTransceiverTemperature": "1.3.6.1.4.1.25506.2.70.1.1.1.15",
        "hh3cTransceiverTempHiAlarm": "1.3.6.1.4.1.25506.2.70.1.1.1.16",
        "hh3cTransceiverTempLoAlarm": "1.3.6.1.4.1.25506.2.70.1.1.1.17",
        "hh3cTransceiverTempHiWarn": "1.3.6.1.4.1.25506.2.70.1.1.1.18",
        "hh3cTransceiverTempLoWarn": "1.3.6.1.4.1.25506.2.70.1.1.1.19",
        "hh3cTransceiverVoltage": "1.3.6.1.4.1.25506.2.70.1.1.1.160",
        "hh3cTransceiverVccHiAlarm": "1.3.6.1.4.1.25506.2.70.1.1.1.161",
        "hh3cTransceiverVccLoAlarm": "1.3.6.1.4.1.25506.2.70.1.1.1.162",
        "hh3cTransceiverVccHiWarn": "1.3.6.1.4.1.25506.2.70.1.1.1.163",
        "hh3cTransceiverVccLoWarn": "1.3.6.1.4.1.25506.2.70.1.1.1.164",
        "hh3cTransceiverBiasCurrent": "1.3.6.1.4.1.25506.2.70.1.1.1.170",
        "hh3cTransceiverBiasHiAlarm": "1.3.6.1.4.1.25506.2.70.1.1.1.171",
        "hh3cTransceiverBiasLoAlarm": "1.3.6.1.4.1.25506.2.70.1.1.1.172",
        "hh3cTransceiverBiasHiWarn": "1.3.6.1.4.1.25506.2.70.1.1.1.173",
        "hh3cTransceiverBiasLoWarn": "1.3.6.1.4.1.25506.2.70.1.1.1.174",
    }
    monkeypatch.setattr(probe, "verify_bundled_rule", lambda _r: True)
    monkeypatch.setattr(probe, "get_db_connection", lambda: None)
    monkeypatch.setattr(
        probe,
        "_resolve_pinned_librenms_mib_symbol",
        lambda _conn, _mib, sym, cache=None: symbol_oids.get(sym, ""),
    )
    res = asyncio.run(
        probe.probe_librenms_os_hardware(
            "192.0.2.44",
            "public",
            161,
            rule={"os_key": "comware", "vendor": "H3C"},
            identity={"vendor": "H3C"},
            walk_func=_walk_from(
                {
                    symbol_oids["hh3cEntityExtCpuUsage"]: [("100", "22")],
                    symbol_oids["hh3cEntityExtMemSize"]: [("100", "1048576")],
                    symbol_oids["entPhysicalName"]: [("100", "Slot 1")],
                    symbol_oids["entPhysicalClass"]: [("100", "9")],
                }
            ),
        )
    )
    cpu = next(s for s in res["sensors"] if s["component_class"] == "processor")
    assert cpu["metadata"].get("librenms_processor_type") == "comware"
    assert "librenms_mempool_type" not in cpu["metadata"]


def test_dynamic_threshold_template_wrapper_unwrapping() -> None:
    assert (
        probe._strip_index_placeholder(
            "{{ ARUBAWIRED-PM-MIB::arubaWiredPmXcvrDomRxPwrHiAlarmThreshold:0 }}"
        )
        == "ARUBAWIRED-PM-MIB::arubaWiredPmXcvrDomRxPwrHiAlarmThreshold"
    )


@pytest.mark.parametrize("priv_proto", ["aes192", "aes256", "aes192c", "aes256c"])
def test_snmpv3_usm_apply_encryption_and_decrypt_message_roundtrip(priv_proto: str) -> None:
    from puresnmp.adt import EncryptedMessage, HeaderData, PlainMessage, ScopedPDU, V3Flags
    from puresnmp.credentials import Auth, Priv, V3
    from puresnmp.pdu import GetRequest, PDUContent, VarBind
    from puresnmp_plugins.security import usm
    from x690.types import Integer, ObjectIdentifier, OctetString

    aes_ext.register_snmpv3_aes_extensions()
    engine_id = bytes.fromhex("80001f8880e9630000d61ff449")
    creds = V3(
        "netops-v3",
        Auth(b"SuperSecretAuthPass123!", "sha256"),
        Priv(b"SuperSecretPrivPass123!", priv_proto),
    )
    scoped_pdu = ScopedPDU(
        OctetString(engine_id),
        OctetString(b""),
        GetRequest(PDUContent(42, [VarBind(ObjectIdentifier("1.3.6.1.2.1.1.1.0"), OctetString(b""))])),
    )
    plain = PlainMessage(
        Integer(3),
        HeaderData(42, 65507, V3Flags(auth=True, priv=True, reportable=True), 3),
        b"",
        scoped_pdu,
    )
    encrypted = usm.apply_encryption(
        plain,
        creds,
        security_name=b"netops-v3",
        security_engine_id=engine_id,
        engine_boots=7,
        engine_time=9001,
    )
    wire_encrypted = EncryptedMessage(
        encrypted.version,
        encrypted.header,
        encrypted.security_parameters,
        encrypted.scoped_pdu,
    )
    decrypted = usm.decrypt_message(wire_encrypted, creds)
    assert bytes(decrypted.scoped_pdu) == bytes(scoped_pdu)


def test_p1_3_presence_reprobe_db_keeps_still_not_present_disabled_and_reenables_when_present(
    isolated_db,
) -> None:
    db_mod = isolated_db["module"]
    conn = db_mod.get_db_connection()
    now = datetime.now(timezone.utc)
    older = now - timedelta(minutes=15)
    try:
        conn.execute(
            """
            INSERT INTO devices (id, hostname, ip_address, vendor, platform, status)
            VALUES (?, ?, ?, ?, ?, 'online')
            """,
            ("dev-reprobe-db", "sw-reprobe", "192.0.2.99", "Huawei", "huawei_vrp"),
        )
        inv.upsert_discovery_run(
            conn,
            device_id="dev-reprobe-db",
            run_id="run-reprobe-1",
            rule_version=policy.PINNED_LIBRENMS_COMMIT,
            sensors=[
                {
                    "source_type": "librenms_rule",
                    "source_id": "psu:2",
                    "component_class": "power_supply_state",
                    "measurement_type": "component_state",
                    "index": [2],
                    "oid": "1.3.6.1.4.1.2011.5.25.31.1.1.1.1.2",
                    "unit": "state",
                    "states": [
                        {"value": 1, "generic": 0, "descr": "present"},
                        {"value": 2, "generic": 3, "descr": "notPresent"},
                    ],
                    "metadata": {
                        "collection_version": poller.DISCOVERY_VERSION,
                        "source_type": "librenms_rule",
                        "source_commit": policy.PINNED_LIBRENMS_COMMIT,
                        "source_path": "resources/definitions/os_discovery/vrp.yaml",
                    },
                    "sensor_name": "PSU 2",
                    "entity_name": "PSU 2",
                    "group_name": "power_supply",
                    "presence_status": "not_present",
                    "value": 3.0,
                    "raw_value": "2",
                    "quality": "good",
                    "sample_at": older,
                }
            ],
            category_results=[
                {
                    "source_type": "librenms_rule",
                    "component_class": "power_supply_state",
                    "status": "success",
                    "coverage_complete": True,
                }
            ],
            observed_at=older,
            discovery_version=poller.DISCOVERY_VERSION,
        )
        due = inv.list_presence_reprobe_sensors(
            conn,
            "dev-reprobe-db",
            cutoff=now - timedelta(seconds=poller.PRESENCE_REPROBE_INTERVAL_SECONDS),
            collection_version=poller.DISCOVERY_VERSION,
        )
        assert len(due) == 1
        sensor_key = due[0]["sensor_key"]
        assert due[0]["enabled"] is False

        # Re-probe still reports not_present -> must remain enabled=FALSE
        inv.record_sensor_samples_batch(
            conn,
            [
                {
                    "device_id": "dev-reprobe-db",
                    "sensor_key": sensor_key,
                    "value": 3.0,
                    "raw_value": "2",
                    "quality": "good",
                    "observed_at": now - timedelta(minutes=2),
                    "presence_status": "not_present",
                }
            ],
        )
        row_absent = conn.execute(
            "SELECT enabled, discovery_status FROM snmp_hardware_sensors WHERE device_id = ? AND sensor_key = ?",
            ("dev-reprobe-db", sensor_key),
        ).fetchone()
        assert row_absent["enabled"] is False
        assert row_absent["discovery_status"] == "not_present"

        # Hot-plug returns present -> flips enabled=TRUE and discovery_status='present'
        inv.record_sensor_samples_batch(
            conn,
            [
                {
                    "device_id": "dev-reprobe-db",
                    "sensor_key": sensor_key,
                    "value": 0.0,
                    "raw_value": "1",
                    "quality": "good",
                    "observed_at": now,
                    "presence_status": "present",
                }
            ],
        )
        row_present = conn.execute(
            "SELECT enabled, discovery_status FROM snmp_hardware_sensors WHERE device_id = ? AND sensor_key = ?",
            ("dev-reprobe-db", sensor_key),
        ).fetchone()
        assert row_present["enabled"] is True
        assert row_present["discovery_status"] == "present"
        conn.commit()
    finally:
        conn.close()
