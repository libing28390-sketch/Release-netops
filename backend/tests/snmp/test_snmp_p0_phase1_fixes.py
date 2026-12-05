"""Phase 1 SNMP P0-1..4 regression tests."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

from services import background_monitor_service as monitor
from services import librenms_mib_service as mib_service
from services import librenms_rule_service as rules
from services import snmp_discovery_service as discovery
from services import snmp_hardware_poller_service as poller
from services import snmp_hardware_probe_service as probe
from services import snmp_hardware_status_service as hw_status
from services import snmp_import_identification_service as import_ident
from services import snmp_service
from services.mib_repository_service import iter_mib_files
from services.snmp_mib_service import MibParser
from services.snmp_vendor_registry import ASSET_NETWORK_VENDORS, ASSET_SECURITY_VENDORS


# ---------------------------------------------------------------------------
# Lightweight in-memory rule/MIB connection backed by the real bundled YAML
# ---------------------------------------------------------------------------

class _FakeCursor:
    def __init__(self, rows: list[dict[str, Any]]):
        self._rows = rows

    def fetchall(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def fetchone(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


class _BundledRulesConn:
    """In-memory connection exposing all bundled LibreNMS OS rules + optional MIB symbols."""

    def __init__(self, rule_rows: list[dict[str, Any]], mib_symbols: dict[tuple[str, str], str] | None = None):
        self._rule_rows = rule_rows
        self._mib_symbols = {
            (mod.casefold(), sym.casefold()): oid
            for (mod, sym), oid in (mib_symbols or {}).items()
        }

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _FakeCursor:
        sql_lower = sql.casefold()
        if "from snmp_librenms_rules" in sql_lower:
            return _FakeCursor(self._rule_rows)
        if "from snmp_mib_nodes" in sql_lower:
            module = str(params[0] if params else "").casefold()
            symbol = str(params[1] if len(params) > 1 else "").casefold()
            matches: list[tuple[str, str]] = []
            for (mod, sym), oid in self._mib_symbols.items():
                if sym == symbol and (not module or mod == module):
                    matches.append((oid, f"{mod}/stub"))
            return _FakeCursor(matches)
        return _FakeCursor([])

    def close(self) -> None:
        pass


def _build_bundled_rule_rows() -> list[dict[str, Any]]:
    parsed = rules.parse_rules()
    rows: list[dict[str, Any]] = []
    for item in parsed:
        detection_payload = {
            **dict(item.get("detection") or {}),
            "identity_match": item.get("identity_match") or {},
            "hardware_definitions": item.get("hardware_definitions") or {},
            "compatibility": item.get("compatibility") or {},
            "rule_contract_version": rules.RULE_CONTRACT_VERSION,
            "discovery_source_path": item.get("discovery_source_path") or "",
        }
        rows.append({
            "id": item["id"],
            "os_key": item["os_key"],
            "vendor": item["vendor"],
            "platform": item["platform"],
            "display_name": item.get("display_name") or item["os_key"],
            "source_path": item.get("source_path") or "",
            "source_commit": item.get("source_commit") or "",
            "rule_status": "active",
            "detection_json": json.dumps(detection_payload),
            "oid_candidates_json": json.dumps(item.get("oid_candidates") or []),
        })
    return rows


_CACHED_BUNDLED_ROWS: list[dict[str, Any]] | None = None


def _bundled_conn(mib_symbols: dict[tuple[str, str], str] | None = None) -> _BundledRulesConn:
    global _CACHED_BUNDLED_ROWS
    if _CACHED_BUNDLED_ROWS is None:
        _CACHED_BUNDLED_ROWS = _build_bundled_rule_rows()
    return _BundledRulesConn(_CACHED_BUNDLED_ROWS, mib_symbols=mib_symbols)


# ===========================================================================
# SNMP-P0-1: Security MIB indexing, num_oid fallback, Nortel/Ciena OID chain
# ===========================================================================

def test_p0_1_ensure_rules_available_indexes_security_vendors(monkeypatch) -> None:
    captured: dict[str, Any] = {}
    monkeypatch.setattr(rules, "_AUTO_SYNC_DONE", False)
    monkeypatch.setattr(rules, "_AUTO_SYNC_KEY", None)
    monkeypatch.setattr(rules, "sync_rules_from_repository", lambda _root: {"imported": 156, "source_commit": "abc"})

    def fake_import_mibs(**kwargs):
        captured.update(kwargs)
        return {"success": True, "imported": 200}

    monkeypatch.setattr(mib_service, "import_mibs_from_directory", fake_import_mibs)

    outcome = rules.ensure_rules_available()
    assert outcome["status"] == "synced_local"
    target_vendors = captured["target_vendors"]
    for vendor in ASSET_NETWORK_VENDORS:
        assert vendor in target_vendors
    for vendor in ASSET_SECURITY_VENDORS:
        assert vendor in target_vendors
    assert "Standard" in target_vendors

    # Verify all bundled security vendor MIB folders are accepted in scope
    target_set = {v.lower() for v in target_vendors}
    target_tokens = {mib_service._vendor_scope_token(v) for v in target_set}
    for sec_dir in ("fortinet", "palo-alto", "hillstone", "f5", "a10-networks", "check-point", "sonicwall", "sophos"):
        assert mib_service._vendor_in_scope(sec_dir, target_set, target_tokens), f"{sec_dir} must be in scope"
        assert sec_dir in mib_service.VENDOR_DIR_MAP


def test_p0_1_num_oid_safe_fallback_and_never_table_oid(monkeypatch) -> None:
    monkeypatch.setattr(probe, "_resolve_mib_symbol", lambda *_args, **_kwargs: "")

    # Strips .{{ $index }} and returns canonical dotted-numeric OID
    assert probe._resolve_definition_oid(
        None,
        {
            "value_oid": "FORTINET-FORTIGATE-MIB::fgSysMemUsage",
            "num_oid": ".1.3.6.1.4.1.12356.101.4.1.4.{{ $index }}",
            "table_oid": "1.3.6.1.4.1.12356.101.4.1",
        },
        vendor="Fortinet",
    ) == "1.3.6.1.4.1.12356.101.4.1.4"

    # Never falls back to table_oid when value_oid lookup fails and num_oid is missing or symbolic
    assert probe._resolve_definition_oid(
        None,
        {
            "value_oid": "FORTINET-FORTIGATE-MIB::fgSysMemUsage",
            "num_oid": "FORTINET-FORTIGATE-MIB::fgSysMemUsage.{{ $index }}",
            "table_oid": "1.3.6.1.4.1.12356.101.4.1",
        },
        vendor="Fortinet",
    ) == ""

    assert probe._resolve_definition_oid(
        None,
        {
            "value_oid": "FORTINET-FORTIGATE-MIB::fgSysMemUsage",
            "table_oid": "1.3.6.1.4.1.12356.101.4.1",
        },
        vendor="Fortinet",
    ) == ""


def test_p0_1_nortel_and_ciena_optical_pm_mib_resolve_zero_failures() -> None:
    files = iter_mib_files(mib_service.MIBS_DIR)
    global_symbols, symbols_by_vendor = mib_service.build_symbol_index(files, mib_service.MIBS_DIR)

    assert global_symbols["nortel"] == "1.3.6.1.4.1.562"
    ciena_symbols = symbols_by_vendor["ciena"]
    assert ciena_symbols["opterametro"] == "1.3.6.1.4.1.562.68"
    assert ciena_symbols["nnOpticalGenericMIBs"] == "1.3.6.1.4.1.562.68.10"

    pm_mib = mib_service.MIBS_DIR / "ciena" / "_upstream" / "nortel" / "NORTEL-OPTICAL-PM-MIB"
    external = {**global_symbols, **ciena_symbols}
    nodes = MibParser(mib_service.read_mib_text(pm_mib), external_symbols=external).parse()
    assert len(nodes) > 0
    unresolved = [n["node_name"] for n in nodes if not n["oid"]]
    assert unresolved == []
    by_name = {n["node_name"]: n["oid"] for n in nodes}
    assert by_name["nnOpticalPmCurr15MinValue"].startswith("1.3.6.1.4.1.562.68.10.1.")


def test_p0_1_cross_dir_imports_ordering(tmp_path: Path) -> None:
    # Vendor A defines a base symbol; Vendor B imports it across directories.
    dir_a = tmp_path / "vendor-a"
    dir_b = tmp_path / "vendor-b"
    dir_a.mkdir()
    dir_b.mkdir()
    mib_a = dir_a / "VENDOR-A-ROOT-MIB"
    mib_b = dir_b / "VENDOR-B-CHILD-MIB"
    mib_a.write_text(
        "VENDOR-A-ROOT-MIB DEFINITIONS ::= BEGIN\n"
        "IMPORTS enterprises FROM SNMPv2-SMI;\n"
        "vendorARoot OBJECT IDENTIFIER ::= { enterprises 99991 }\n"
        "END\n",
        encoding="utf-8",
    )
    mib_b.write_text(
        "VENDOR-B-CHILD-MIB DEFINITIONS ::= BEGIN\n"
        "IMPORTS vendorARoot FROM VENDOR-A-ROOT-MIB;\n"
        "vendorBBranch OBJECT IDENTIFIER ::= { vendorARoot 42 }\n"
        "vendorBLeaf OBJECT-TYPE SYNTAX Integer32 ::= { vendorBBranch 7 }\n"
        "END\n",
        encoding="utf-8",
    )
    # Intentionally pass vendor-b BEFORE vendor-a to verify multi-pass IMPORTS ordering
    global_syms, by_vendor = mib_service.build_symbol_index([mib_b, mib_a], tmp_path)
    assert by_vendor["vendor-a"]["vendorARoot"] == "1.3.6.1.4.1.99991"
    assert by_vendor["vendor-b"]["vendorBBranch"] == "1.3.6.1.4.1.99991.42"
    assert by_vendor["vendor-b"]["vendorBLeaf"] == "1.3.6.1.4.1.99991.42.7"
    assert "vendorBLeaf" not in global_syms


# ===========================================================================
# SNMP-P0-2: >= 40 real device fingerprint regression tests
# ===========================================================================

REAL_DEVICE_FINGERPRINTS: list[tuple[str, str, str, str]] = [
    # --- Huawei VRP S-series (must match vrp, NEVER yunshan!) ---
    ("huawei_s5735_vrp", ".1.3.6.1.4.1.2011.2.23.516", "S5735-L24T4S-A1 Huawei Versatile Routing Platform Software VRP (R) software, Version 5.170 (S5735 V200R020C10SPC500)", "vrp"),
    ("huawei_s5731_vrp", ".1.3.6.1.4.1.2011.2.23.385", "Huawei Versatile Routing Platform Software VRP (R) software, Version 5.170 (S5731 V200R019C10SPC500)", "vrp"),
    ("huawei_s6730_vrp", ".1.3.6.1.4.1.2011.2.23.431", "S6730-H48X6C Huawei Versatile Routing Platform Software VRP (R) software, Version 5.170 (S6730 V200R021C00SPC100)", "vrp"),
    ("huawei_s5720_vrp", ".1.3.6.1.4.1.2011.2.23.285", "Huawei Versatile Routing Platform Software VRP (R) Software, Version 5.170 (S5720 V200R011C10SPC600)", "vrp"),
    ("huawei_s5700_vrp", ".1.3.6.1.4.1.2011.2.23.144", "Huawei Versatile Routing Platform Software VRP (R) software, Version 5.110 (S5700 V200R001C00SPC300)", "vrp"),
    ("huawei_s2700_vrp", ".1.3.6.1.4.1.2011.2.23.92", "S2700-26TP-EI Huawei Versatile Routing Platform Software VRP (R) software, Version 5.70", "vrp"),
    ("huawei_s12700e_vrp", ".1.3.6.1.4.1.2011.2.23.13", "Huawei Versatile Routing Platform Software, Version 5.170 (S12700E-8 V200R019C10SPC500)", "vrp"),
    ("huawei_ce6850_vrp8", ".1.3.6.1.4.1.2011.2.239.10", "Huawei Versatile Routing Platform Software VRP (R) software, Version 8.180 (CE6850 V200R005C10SPC800)", "vrp"),
    ("huawei_ne40e_vrp8", ".1.3.6.1.4.1.2011.2.62.2.5", "Huawei Versatile Routing Platform Software VRP (R) software, Version 8.191 (NE40E V800R011C10SPC100)", "vrp"),
    ("huawei_usg6500e_vrp", ".1.3.6.1.4.1.2011.2.82.10", "Huawei Versatile Routing Platform Software VRP (R) software, Version 5.170 (USG6525E V600R007C20SPC300)", "vrp"),
    ("huawei_usg6500e_lan_oid", ".1.3.6.1.4.1.2011.2.23.999", "Software Version VRP (R) USG6555E V600R007C20SPC300", "vrp"),
    ("huawei_ac6805_vrp", ".1.3.6.1.4.1.2011.2.23.600", "Huawei Versatile Routing Platform Software VRP (R) software, Version 5.170 (AC6805 V200R019C00SPC500)", "vrp"),
    # --- Huawei YunShan V600 (no VRP string -> yunshan) ---
    ("huawei_s5731_yunshan_v600", ".1.3.6.1.4.1.2011.2.23.688", "S5731-H48T4XC Huawei Software Version V600R023C00SPC500", "yunshan"),
    ("huawei_s6730_yunshan_v600", ".1.3.6.1.4.1.2011.2.23.712", "CloudEngine S6730-H24X6C-V2 Huawei Technologies Co., Ltd. Version V600R022C10", "yunshan"),
    # --- Huawei SmartAX / iBMC / OceanStor ---
    ("huawei_smartax_ma5800", ".1.3.6.1.4.1.2011.2.133.10", "Huawei Integrated Access Software", "smartax"),
    ("huawei_smartax_with_vrp_text", ".1.3.6.1.4.1.2011.2.133.10", "Huawei Integrated Access Software VRP (R) Software", "smartax"),
    ("huawei_smartax_mdu", ".1.3.6.1.4.1.2011.2.185.1", "MA5616 Access Device", "smartax-mdu"),
    ("huawei_ibmc", ".1.3.6.1.4.1.2011.2.235.1.1", "Huawei iBMC 2288H V5", "ibmc"),
    ("huawei_oceanstor", ".1.3.6.1.4.1.2011.2.91.10", "Huawei OceanStor Dorado 5000", "oceanstor"),
    # --- Cisco ASA vs FTD (Firepower hardware running ASA must match asa, NOT ftd!) ---
    ("cisco_fpr2130_running_asa", ".1.3.6.1.4.1.9.1.2404", "Cisco Adaptive Security Appliance Version 9.16(4)", "asa"),
    ("cisco_fpr4110_running_asa", ".1.3.6.1.4.1.9.1.2313", "Cisco Adaptive Security Appliance Version 9.18(2)", "asa"),
    ("cisco_isa3000_asa", ".1.3.6.1.4.1.9.1.2409", "Cisco Industrial Security Appliance Version 9.14(3)", "asa"),
    ("cisco_fpr2130_running_ftd", ".1.3.6.1.4.1.9.1.2404", "Cisco Firepower Threat Defense, Version 7.2.5", "ftd"),
    ("cisco_fpr1120_running_ftd", ".1.3.6.1.4.1.9.1.3041", "Cisco Firepower 1120 Threat Defense, Version 7.0.4", "ftd"),
    # --- Cisco IOS / IOS-XE / IOS-XR / NX-OS / WLC / FXOS ---
    ("cisco_c2960x_ios", ".1.3.6.1.4.1.9.1.1642", "Cisco IOS Software, C2960X Software (C2960X-UNIVERSALK9-M), Version 15.2(7)E", "ios"),
    ("cisco_c9300_iosxe", ".1.3.6.1.4.1.9.1.2494", "Cisco IOS Software [Amsterdam], Catalyst L3 Switch Software (CAT9K_IOSXE), Version 17.3.4", "iosxe"),
    ("cisco_isr4331_iosxe", ".1.3.6.1.4.1.9.1.1955", "Cisco IOS Software, ISR Software (X86_64_LINUX_IOSD-UNIVERSALK9-M), Version 16.9.5", "iosxe"),
    ("cisco_asr9k_iosxr", ".1.3.6.1.4.1.9.1.1017", "Cisco IOS XR Software (Cisco ASR9K Series), Version 7.3.2", "iosxr"),
    ("cisco_n9k_nxos", ".1.3.6.1.4.1.9.12.3.1.3.1812", "Cisco NX-OS(tm) nxos.9.3.8.bin, Software (nxos), Version 9.3(8)", "nxos"),
    ("cisco_wlc_5520", ".1.3.6.1.4.1.9.1.2170", "Cisco Controller 8.10.162.0", "ciscowlc"),
    ("cisco_fxos", ".1.3.6.1.4.1.9.12.3.1.3.1686", "Cisco FX-OS(tm) fxos, Software, Version 2.12(1)", "fxos"),
    # --- FiberHome (AN5516 must match fiberhome, NOT fiberhome-switch!) ---
    ("fiberhome_an5516_01", ".1.3.6.1.4.1.3807.1.8012", "AN5516-01", "fiberhome"),
    ("fiberhome_an5516_06", ".1.3.6.1.4.1.3807.1.8016", "AN5516-06", "fiberhome"),
    ("fiberhome_s5800_switch", ".1.3.6.1.4.1.3807.1.5800", "FiberHome S5800-48T6X-P Switch", "fiberhome-switch"),
    # --- Brocade (IronWare/ServerIron must beat broad NOS OID prefix!) ---
    ("brocade_ironware_under_nos_oid", ".1.3.6.1.4.1.1588.2.2.1.1", "Brocade NetIron XMR, IronWare Version V5.8.0", "ironware"),
    ("brocade_serveriron_under_nos_oid", ".1.3.6.1.4.1.1588.2.2.1.2", "Foundry Networks ServerIron ADX 1000", "serveriron"),
    ("brocade_vdx_nos", ".1.3.6.1.4.1.1588.2.2.1.1", "Brocade VDX 6740 Network Operating System", "nos"),
    ("brocade_san_fabos", ".1.3.6.1.4.1.1588.2.1.1.1", "Fibre Channel Switch Fabric OS v8.2.1", "fabos"),
    # --- ZTE (ZXR10 must beat broad ZXA10/ZXDSL OID prefixes!) ---
    ("zte_zxr10_5950_under_1082", ".1.3.6.1.4.1.3902.1082.10", "ZXR10 5950-56TM-H ZTE Ethernet Switch Version V3.02.20", "zxr10"),
    ("zte_zxr10_5250", ".1.3.6.1.4.1.3902.3.100.1", "ZTE Ethernet Switch ZXR10 5250-52TM-H", "zxr10"),
    ("zte_zxa10_c320", ".1.3.6.1.4.1.3902.1082.500.10.2.1", "ZXA10 C320 Optical Line Terminal", "zxa10"),
    # --- Multi-vendor Network & Security ---
    ("h3c_s6850_comware", ".1.3.6.1.4.1.25506.11.1.201", "H3C Comware Platform Software, Software Version 7.1.070", "comware"),
    ("arista_7050x_eos", ".1.3.6.1.4.1.30065.1.3011.7050.3282", "Arista Networks EOS version 4.28.3M running on an Arista DCS-7050SX3", "arista_eos"),
    ("juniper_qfx5120_junos", ".1.3.6.1.4.1.2636.1.1.1.2.135", "Juniper Networks, Inc. qfx5120-48y-8c Ethernet Switch, kernel JUNOS 21.4R3", "junos"),
    ("fortinet_fortigate_600e", ".1.3.6.1.4.1.12356.101.1.6005", "FortiGate-600E v7.0.12", "fortigate"),
    ("paloalto_pa3220_panos", ".1.3.6.1.4.1.25461.2.3.37", "Palo Alto Networks PA-3200 series firewall", "panos"),
    ("hillstone_sg6000", ".1.3.6.1.4.1.28557.1.2.1", "Hillstone Networks StoneOS 5.5R9", "stoneos"),
    ("f5_bigip_ltm", ".1.3.6.1.4.1.3375.2.1.3.4.106", "BIG-IP Virtual Edition : Linux 3.10.0", "f5"),
    ("checkpoint_gaia_oid", ".1.3.6.1.4.1.2620.1.6.123.1.49", "Linux fw-01 3.10.0-1160.el7.x86_64", "gaia"),
    ("aruba_instant_ap", ".1.3.6.1.4.1.14823.1.2.111", "ArubaOS (MODEL: 515), Version 8.10.0.5", "aruba-instant"),
    ("arubaos_cx_8325", ".1.3.6.1.4.1.47196.4.1.1.1.100", "Aruba JL624A 8325-48Y8C GL.10.10.1020", "arubaos-cx"),
    ("tplink_jetstream", ".1.3.6.1.4.1.11863.5.3.1.1", "JetStream 24-Port Gigabit L2+ Managed Switch", "jetstream"),
    ("dlink_dgs1250", ".1.3.6.1.4.1.171.10.165.1.1", "DGS-1250-28X Gigabit Ethernet Switch", "dlink-dgs1250"),
    ("ciena_saos_3930", ".1.3.6.1.4.1.1271.1.2.10", "3930 Service Delivery Switch Version saos-06-19-00", "ciena-saos"),
    ("nokia_srlinux", ".1.3.6.1.4.1.6527.1.20.1", "Nokia SR Linux 7220 IXR-D2", "srlinux"),
    ("allied_awplus", ".1.3.6.1.4.1.207.1.14.99", "AlliedWare Plus (TM) 5.5.2 Software (AlliedWare Plus)", "awplus"),
]


def test_p0_2_fingerprint_suite_has_at_least_40_cases() -> None:
    assert len(REAL_DEVICE_FINGERPRINTS) >= 40


@pytest.mark.parametrize(
    "case_id,sys_object_id,sys_descr,expected_os",
    REAL_DEVICE_FINGERPRINTS,
    ids=[case[0] for case in REAL_DEVICE_FINGERPRINTS],
)
def test_p0_2_real_device_fingerprint_resolution(
    case_id: str,
    sys_object_id: str,
    sys_descr: str,
    expected_os: str,
) -> None:
    conn = _bundled_conn()
    resolved = rules.resolve_rule(
        conn,
        {
            "sys_object_id": sys_object_id,
            "sys_descr": sys_descr,
            "sys_name": case_id,
        },
    )
    assert resolved is not None, f"{case_id}: expected {expected_os}, got None"
    assert resolved["os_key"] == expected_os, f"{case_id}: expected {expected_os}, got {resolved['os_key']}"
    assert resolved["identity_match"]["conflicts"] == []


def test_p0_2_cross_vendor_tie_remains_conflict_while_same_vendor_uses_alphabetical_order() -> None:
    def make_row(os_key: str, vendor: str, needle: str) -> dict[str, Any]:
        ident = rules._compile_identity({"discovery": [{"sysDescr": [needle]}]})
        return {
            "id": f"rule-{os_key}",
            "os_key": os_key,
            "vendor": vendor,
            "platform": os_key,
            "rule_status": "active",
            "detection_json": json.dumps({"identity_match": ident}),
            "oid_candidates_json": "[]",
        }

    same_vendor_conn = _BundledRulesConn([
        make_row("beta-os", "Huawei", "SharedText"),
        make_row("alpha-os", "Huawei", "SharedText"),
    ])
    same_vendor_rule = rules.resolve_rule(same_vendor_conn, {"sys_descr": "SharedText"})
    assert same_vendor_rule is not None
    assert same_vendor_rule["os_key"] == "alpha-os"
    assert same_vendor_rule["identity_match"]["conflicts"] == []

    cross_vendor_conn = _BundledRulesConn([
        make_row("beta-os", "Cisco", "SharedText"),
        make_row("alpha-os", "Huawei", "SharedText"),
    ])
    cross_vendor_rule = rules.resolve_rule(cross_vendor_conn, {"sys_descr": "SharedText"})
    assert cross_vendor_rule is not None
    assert len(cross_vendor_rule["identity_match"]["conflicts"]) == 1
    assert cross_vendor_rule["identity_match"]["conflicts"][0]["os_key"] == "beta-os"


# ===========================================================================
# SNMP-P0-3: Live _resolve_live_librenms_rule + full 5 sys* multiget + 8s cap
# ===========================================================================

PROBE_DEPENDENT_OS_CASES: list[tuple[str, dict[str, str], dict[tuple[str, str], str], dict[str, Any], str]] = [
    (
        "raisecom",
        {"sys_object_id": ".1.3.6.1.4.1.8886.6.1", "sys_descr": "ISCOM2128EA-MA"},
        {("ROSMGMT-VERSION-MIB", "rosMgmtRosVersion"): "1.3.6.1.4.1.8886.60.1.1"},
        {},  # scalar absent -> = False matches raisecom
        "raisecom",
    ),
    (
        "raisecom-ros",
        {"sys_object_id": ".1.3.6.1.4.1.8886.6.1", "sys_descr": "RAISECOM ROS Switch"},
        {("ROSMGMT-VERSION-MIB", "rosMgmtRosVersion"): "1.3.6.1.4.1.8886.60.1.1"},
        {"1.3.6.1.4.1.8886.60.1.1.0": "ROS_4.14.2"},
        "raisecom-ros",
    ),
    (
        "ruckuswireless",
        {"sys_object_id": ".1.3.6.1.4.1.25053.3.1.5.15", "sys_descr": "Ruckus Wireless ZoneDirector"},
        {},
        {"1.3.6.1.4.1.25053.1.2.1.1.1.1.9.0": "ZD1200"},
        "ruckuswireless",
    ),
    (
        "secureplatform",
        {"sys_object_id": ".1.3.6.1.4.1.8072.3.2.10", "sys_descr": "Linux cp-splat 2.6.18"},
        {("CHECKPOINT-MIB", "osName"): "1.3.6.1.4.1.2620.1.6.5.1"},
        {"1.3.6.1.4.1.2620.1.6.5.1.0": "SecurePlatform R75.40"},
        "secureplatform",
    ),
    (
        "huaweiups",
        {"sys_object_id": ".1.3.6.1.4.1.8072.3.2.10", "sys_descr": "UPS2000-G"},
        {("UPS-MIB", "upsIdentManufacturer"): "1.3.6.1.2.1.33.1.1.1"},
        {"1.3.6.1.2.1.33.1.1.1.0": "HUAWEI"},
        "huaweiups",
    ),
    (
        "airos",
        {"sys_object_id": ".1.3.6.1.4.1.41112.1.4", "sys_descr": "Linux UBNT 2.6.32"},
        {("UI-AF60-MIB", "af60Role"): "1.3.6.1.4.1.41112.1.11.1.1.1"},
        {},  # af60Role.1 absent -> = False matches airos
        "airos",
    ),
    (
        "airos-af",
        {"sys_object_id": ".1.3.6.1.4.1.10002.1", "sys_descr": "Linux AF24 3.10"},
        {
            ("UBNT-AirFIBER-MIB", "fwVersion"): "1.3.6.1.4.1.41112.1.3.1.1.2",
            ("UI-AF60-MIB", "af60Role"): "1.3.6.1.4.1.41112.1.11.1.1.1",
            ("UI-AF60-MIB", "af60FirmwareVersion"): "1.3.6.1.4.1.41112.1.11.1.1.2",
        },
        {
            "1.3.6.1.4.1.41112.1.3.1.1.2.1": "AF02.v4.1.0",
            "1.3.6.1.4.1.41112.1.11.1.1.1.1": "master",  # prevents airos (=False) from also matching
        },
        "airos-af",
    ),
    (
        "airos-af60",
        {"sys_object_id": ".1.3.6.1.4.1.41112.1.11", "sys_descr": "Linux AF60 4.14"},
        {("UI-AF60-MIB", "af60FirmwareVersion"): "1.3.6.1.4.1.41112.1.11.1.1.2"},
        {"1.3.6.1.4.1.41112.1.11.1.1.2.1": "GF60.v2.6.1"},
        "airos-af60",
    ),
    (
        "airos-af-ltu",
        {"sys_object_id": ".1.3.6.1.4.1.8072.3.2.10", "sys_descr": "Linux LTU 4.14"},
        {("UBNT-AFLTU-MIB", "afLTUFirmwareVersion"): "1.3.6.1.4.1.41112.1.10.1.1.2"},
        {"1.3.6.1.4.1.41112.1.10.1.1.2.0": "LTU.v2.3.0"},
        "airos-af-ltu",
    ),
    (
        "edgeos",
        {"sys_object_id": ".1.3.6.1.4.1.41112.1.5", "sys_descr": "EdgeOS v2.0.9-hotfix.7"},
        {},
        {"1.3.6.1.4.1.41112.1.5.1.1.0": "EdgeRouter-4"},
        "edgeos",
    ),
    (
        "edgeos-ep",
        {"sys_object_id": ".1.3.6.1.4.1.10002.1", "sys_descr": "EdgePoint R8"},
        {},
        {"1.3.6.1.4.1.41112.1.5.1.1.0": "EP-R8"},
        "edgeos-ep",
    ),
]


@pytest.mark.parametrize(
    "case_id,identity,mib_symbols,get_responses,expected_os",
    PROBE_DEPENDENT_OS_CASES,
    ids=[case[0] for case in PROBE_DEPENDENT_OS_CASES],
)
def test_p0_3_all_11_probe_dependent_os_rules_resolve_live(
    monkeypatch,
    case_id: str,
    identity: dict[str, str],
    mib_symbols: dict[tuple[str, str], str],
    get_responses: dict[str, Any],
    expected_os: str,
) -> None:
    monkeypatch.setattr(discovery, "get_db_connection", lambda: _bundled_conn(mib_symbols=mib_symbols))

    async def fake_get(_ip, _community, oid, _port, _version):
        return get_responses.get(str(oid).lstrip("."))

    async def fake_walk(_ip, _community, _oid, _port, _version):
        return []

    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fake_get)
    monkeypatch.setattr(snmp_service, "_snmp_walk_versioned", fake_walk)

    resolved = asyncio.run(
        discovery._resolve_live_librenms_rule(
            ip="192.0.2.55",
            community="test-community",
            port=161,
            snmp_version="2c",
            identity=identity,
        )
    )
    assert resolved is not None, f"{case_id}: expected {expected_os}, got None"
    assert resolved["os_key"] == expected_os


def test_p0_3_single_multiget_reads_all_five_sys_fields_and_caps_probe_budget(monkeypatch) -> None:
    requested_batches: list[list[str]] = []

    async def fake_get_many(_ip, _auth, oids, _port, _version):
        requested_batches.append(list(oids))
        return {
            "1.3.6.1.2.1.1.2.0": ".1.3.6.1.4.1.8886.6.1",
            "1.3.6.1.2.1.1.1.0": "RAISECOM Switch",
            "1.3.6.1.2.1.1.5.0": "rc-sw-01",
            "1.3.6.1.2.1.1.4.0": "noc@example.com",
            "1.3.6.1.2.1.1.6.0": "DC-Rack-A1",
        }

    monkeypatch.setattr(snmp_service, "_snmp_get_many_versioned", fake_get_many)

    import_obs = asyncio.run(import_ident._read_identity("192.0.2.60", {"version": "2c", "community": "pub", "port": 161}))
    poller_obs = asyncio.run(poller._read_system_identity("192.0.2.60", "pub", 161, "2c"))

    assert len(requested_batches) == 2
    for batch in requested_batches:
        assert set(batch) == {
            "1.3.6.1.2.1.1.2.0",
            "1.3.6.1.2.1.1.1.0",
            "1.3.6.1.2.1.1.5.0",
            "1.3.6.1.2.1.1.4.0",
            "1.3.6.1.2.1.1.6.0",
        }
    assert import_obs["sys_contact"] == "noc@example.com"
    assert import_obs["sys_location"] == "DC-Rack-A1"
    assert poller_obs["sys_contact"] == "noc@example.com"
    assert poller_obs["sys_location"] == "DC-Rack-A1"

    # Verify 8s budget timeout cap falls back cleanly without hanging
    conn = _bundled_conn(mib_symbols={("ROSMGMT-VERSION-MIB", "rosMgmtRosVersion"): "1.3.6.1.4.1.8886.60.1.1"})
    monkeypatch.setattr(poller, "get_db_connection", lambda: conn)
    monkeypatch.setattr(poller, "LIVE_RULE_PROBE_BUDGET_SECONDS", 0.05)

    async def slow_live_probe(*_args, **_kwargs):
        await asyncio.sleep(5)
        return None

    monkeypatch.setattr(discovery, "_resolve_live_librenms_rule", slow_live_probe)
    monkeypatch.setattr(
        discovery,
        "resolve_snmp_vendor_identity",
        lambda *_args, **_kwargs: {"status": "identified", "vendor": "Raisecom", "platform": "raisecom_ros"},
    )
    identity, rule = asyncio.run(
        poller._resolve_identity_and_rule_live(
            device={"id": "dev-rc-timeout", "vendor": "Raisecom", "platform": "raisecom_ros"},
            ip="192.0.2.61",
            community="pub",
            port=161,
            version="2c",
            sys_object_id=".1.3.6.1.4.1.8886.6.1",
            sys_descr="RAISECOM Switch",
            sys_name="rc-sw-01",
            sys_contact="noc@example.com",
            sys_location="DC-Rack-A1",
        )
    )
    assert identity["vendor"] == "Raisecom"
    assert rule is None  # timed out cleanly without crashing


# ===========================================================================
# SNMP-P0-4: CPU/Mem/Temp alert revival + optical temp exclusion + SNMPv3 info
# ===========================================================================

def test_p0_4_hardware_status_aggregates_cpu_mem_temp_excluding_optical_transceivers() -> None:
    now = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
    source = {
        "source_type": "librenms_rule",
        "source_commit": "6c26b4fe4a40f7b392c19c36a44257212736e38c",
        "source_path": "resources/definitions/os_discovery/vrp.yaml",
    }

    def mk(
        component_class: str,
        measurement_type: str,
        value: Any,
        *,
        quality: str = "good",
        age: timedelta = timedelta(seconds=30),
        group_name: str = "chassis",
        name: str = "Board 1",
        extra_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            **source,
            "component_class": component_class,
            "measurement_type": measurement_type,
            "last_value": value,
            "last_quality": quality,
            "last_success": now - age,
            "lifecycle_status": "active",
            "enabled": True,
            "group_name": group_name,
            "name": name,
            "metadata": {
                **source,
                "collection_version": poller.DISCOVERY_VERSION,
                "poll_interval_seconds": 60,
                **(extra_meta or {}),
            },
        }

    sensors = [
        mk("fan_state", "component_state", 0),
        mk("power_supply_state", "component_state", 0),
        mk("processor", "cpu_usage_percent", 42.5, name="CPU 0"),
        mk("processor", "cpu_usage_percent", 88.2, name="CPU 1"),
        mk("processor", "cpu_usage_percent", 99.0, quality="invalid", name="CPU Bad"),
        mk("processor", "cpu_usage_percent", 97.0, age=timedelta(minutes=10), name="CPU Stale"),
        mk("memory_pool", "memory_usage_percent", 61.0, name="Main Mem"),
        mk("memory_pool", "memory_usage_percent", 76.4, name="Linecard Mem"),
        mk("temperature", "temperature_celsius", 48.0, group_name="Chassis", name="Slot 1 Inlet"),
        mk("temperature", "temperature_celsius", 54.5, group_name="System", name="Random Board Temp"),
        # Hot optical transceivers must be excluded from chassis temperature_max
        mk("temperature", "temperature_celsius", 79.0, group_name="transceiver", name="GigabitEthernet1/0/1 Module"),
        mk("temperature", "temperature_celsius", 82.0, group_name="SFPs", name="SFP 1/0/2 Temp"),
        mk("temperature", "temperature_celsius", 85.0, group_name="", name="Port 1/0/3 Temp", extra_meta={"ent_physical_index_measured": "ports"}),
        mk("temperature", "temperature_celsius", 81.0, group_name="DDM", name="QSFP28 Temp"),
    ]

    summary = hw_status.summarize_hardware_component_statuses(sensors, now=now)
    assert summary == {
        "fan_status": "ok",
        "psu_status": "ok",
        "cpu_usage_max": 88.2,
        "memory_usage_max": 76.4,
        "temperature_max": 54.5,
    }


def test_p0_4_background_monitor_triggers_and_recovers_cpu_mem_temp_alerts_and_runs_snmpv3_info(monkeypatch) -> None:
    device = {
        "id": "dev-p0-4",
        "hostname": "core-v3-sw",
        "ip_address": "192.0.2.199",
        "status": "online",
        "cpu_history": "[]",
        "memory_history": "[]",
        "platform": "huawei_vrp",
        "role": "core",
        "model": "S6730",
        "version": "",
    }
    snmp_v3_creds = {
        "configured": True,
        "version": "3",
        "server": "192.0.2.199",
        "community": "",  # empty for SNMPv3!
        "port": 161,
        "username": "netops-v3",
        "security_level": "authPriv",
        "auth_protocol": "SHA256",
        "auth_password": "auth-secret",
        "priv_protocol": "AES",
        "priv_password": "priv-secret",
        "context_name": "",
    }

    alert_events: list[tuple[str, bool, str]] = []
    info_calls: list[tuple[Any, ...]] = []
    persisted_info: list[tuple[str, dict[str, Any]]] = []
    hw_reading = {
        "fan_status": "ok",
        "psu_status": "ok",
        "cpu_usage_max": 92.5,
        "memory_usage_max": 89.0,
        "temperature_max": 73.0,
    }

    monkeypatch.setattr(monitor, "_get_semaphore", lambda: asyncio.Semaphore(2))
    monkeypatch.setattr(monitor, "_should_collect", lambda _tick, interval: interval == monitor._device_poll_profile(device)["info"])
    monkeypatch.setattr(
        monitor,
        "_probe_device_reachability_snmp_first",
        AsyncMock(return_value=(True, "snmp", {"snmp": snmp_v3_creds}, True)),
    )
    monkeypatch.setattr(monitor, "record_collection_result", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(monitor, "_db_quick", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(monitor, "_sync_device_status_tag", lambda *_args: None)
    monkeypatch.setattr(monitor, "_schedule_monitoring_target_sync", lambda *_args: None)
    monkeypatch.setattr(monitor, "_persist_snmp_device_info", lambda dev_id, updates: persisted_info.append((dev_id, updates)))
    monkeypatch.setattr(monitor, "snmp_failure_streak", {})
    monkeypatch.setattr(monitor, "open_alerts", {})
    monkeypatch.setattr(
        "services.snmp_hardware_status_service.load_current_hardware_component_statuses",
        lambda _dev_id: dict(hw_reading),
    )

    rules_by_metric = {
        "cpu": {"id": "r-cpu", "metric_type": "cpu", "threshold": 85, "severity": "major"},
        "memory": {"id": "r-mem", "metric_type": "memory", "threshold": 85, "severity": "major"},
        "temperature_high": {"id": "r-temp", "metric_type": "temperature_high", "threshold": 70, "severity": "critical"},
        "fan_failure": {"id": "r-fan", "metric_type": "fan_failure", "severity": "critical"},
        "power_supply_failure": {"id": "r-psu", "metric_type": "power_supply_failure", "severity": "critical"},
        "snmp_unreachable": {"id": "r-snmp", "metric_type": "snmp_unreachable", "severity": "major"},
    }
    monkeypatch.setattr(monitor, "resolve_alert_rule", lambda metric, **_kwargs: rules_by_metric.get(metric))
    monkeypatch.setattr(
        monitor,
        "set_alert_state",
        lambda key, is_active, *_args, **kwargs: alert_events.append((key, bool(is_active), str(kwargs.get("status") or ""))),
    )

    async def fake_collect_device_info(ip, auth, port, version="2c"):
        info_calls.append((ip, auth, port, version))
        return {
            "sys_name": "core-v3-sw",
            "sys_descr": "Huawei VRP Version 5.170",
            "uptime": "10d 4h 12m",
            "sys_location": "DC1-Row2",
            "sys_contact": "noc@example.com",
        }

    monkeypatch.setattr(monitor, "collect_device_info", fake_collect_device_info)

    # Pass 1: high CPU/mem/temp -> all 3 fire active alerts; SNMPv3 collect_device_info runs!
    asyncio.run(monitor._process_device_raw(dict(device), cycle_tick=0))
    assert ("cpu_high:dev-p0-4", True, "active") in alert_events
    assert ("mem_high:dev-p0-4", True, "active") in alert_events
    assert ("temp_high:dev-p0-4", True, "active") in alert_events
    assert len(info_calls) == 1
    assert info_calls[0][0] == "192.0.2.199"
    assert isinstance(info_calls[0][1], dict) and info_calls[0][1]["username"] == "netops-v3"
    assert info_calls[0][2] == 161
    assert info_calls[0][3] == "3"
    assert persisted_info and persisted_info[0][1]["version"] == "5.170"

    # Pass 2: readings drop below threshold -> all 3 auto-recover to resolved!
    alert_events.clear()
    hw_reading.update({"cpu_usage_max": 30.0, "memory_usage_max": 45.0, "temperature_max": 42.0})
    asyncio.run(monitor._process_device_raw(dict(device), cycle_tick=1))
    assert ("cpu_high:dev-p0-4", False, "resolved") in alert_events
    assert ("mem_high:dev-p0-4", False, "resolved") in alert_events
    assert ("temp_high:dev-p0-4", False, "resolved") in alert_events
