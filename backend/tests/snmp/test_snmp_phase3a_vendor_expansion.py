"""Phase 3A Upstream LibreNMS Pure-YAML Vendor Expansion regression tests.

Verifies:
1. All 10 newly pinned upstream OS profiles (bdcom, cumulus, mellanox, netscaler,
   alteonos, apc, eatonups, liebert, raritan-pdu, hpe-ilo) and 25 newly pinned
   MIB files match their exact SHA-256 hashes and transitive IMPORTS closure.
2. All 9 newly registered vendors (BDCOM, NVIDIA, HPE, APC, Eaton, Vertiv,
   Raritan, Citrix, Radware) resolve via snmp_vendor_registry, VENDOR_DIR_MAP,
   and LibreNMS OS detection rules.
3. 0% OID resolution failure across all 301 Phase 3A hardware definitions
   (processors, mempools, sensors) in PostgreSQL, including vendor-scoped
   disambiguation between BDCOM (3320) and FiberStore/Ruijie (52642) NMS-CHASSIS.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

from services import (
    librenms_mib_service as mib_svc,
    librenms_rule_service as rule_svc,
    librenms_source_policy as policy,
    snmp_hardware_probe_service as probe,
    snmp_vendor_registry as vendor_reg,
)

BUNDLE_ROOT = Path(__file__).resolve().parents[2] / "vendor" / "librenms"
MANIFEST_PATH = BUNDLE_ROOT / "source-manifest.json"

PHASE3A_PROFILES = {
    "bdcom": ("BDCOM", True),
    "cumulus": ("NVIDIA", False),
    "mellanox": ("NVIDIA", True),
    "netscaler": ("Citrix", True),
    "alteonos": ("Radware", True),
    "apc": ("APC", True),
    "eatonups": ("Eaton", True),
    "liebert": ("Vertiv", True),
    "raritan-pdu": ("Raritan", True),
    "hpe-ilo": ("HPE", True),
}

PHASE3A_MIBS = {
    "mibs/bdcom/NMS-CHASSIS",
    "mibs/bdcom/NMS-EPON-OLT-PON",
    "mibs/bdcom/NMS-FAN-TRAP",
    "mibs/bdcom/NMS-GPON-MIB",
    "mibs/bdcom/NMS-IF-MIB",
    "mibs/bdcom/NMS-OPTICAL-PORT-MIB",
    "mibs/bdcom/NMS-POWER-MIB",
    "mibs/bdcom/NMS-SMI",
    "mibs/citrix/NS-ROOT-MIB",
    "mibs/alteonos/ALTEON-CHEETAH-SWITCH-MIB",
    "mibs/alteonos/ALTEON-ROOT-MIB",
    "mibs/apc/PowerNet-MIB",
    "mibs/eaton/XUPS-MIB",
    "mibs/eaton/EATON-EMP-MIB",
    "mibs/eaton/EATON-OIDS",
    "mibs/liebert/LIEBERT-GP-AGENT-MIB",
    "mibs/liebert/LIEBERT-GP-CONDITIONS-MIB",
    "mibs/liebert/LIEBERT-GP-ENVIRONMENTAL-MIB",
    "mibs/liebert/LIEBERT-GP-FLEXIBLE-MIB",
    "mibs/liebert/LIEBERT-GP-PDU-MIB",
    "mibs/liebert/LIEBERT-GP-POWER-MIB",
    "mibs/liebert/LIEBERT-GP-REGISTRATION-MIB",
    "mibs/raritan/PDU2-MIB",
    "mibs/RFC1213-MIB",
    "mibs/SNMP-FRAMEWORK-MIB",
}


def test_phase3a_manifest_hashes_and_mib_closure() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert manifest["upstream_commit"] == policy.PINNED_LIBRENMS_COMMIT

    profiles_by_key = {p["os_key"]: p["vendor"] for p in manifest["profiles"]}
    rules_by_path = {r["upstream_path"]: r for r in manifest["rule_files"]}
    mibs_by_upath = {m["upstream_path"]: m for m in manifest["mibs"]}
    bundle_modules = {m["module"] for m in manifest["mibs"]}

    # Verify all 10 profiles & 19 YAML files have exact SHA-256 matches on disk
    for os_key, (expected_vendor, has_discovery) in PHASE3A_PROFILES.items():
        assert profiles_by_key.get(os_key) == expected_vendor
        det_rel = f"resources/definitions/os_detection/{os_key}.yaml"
        assert det_rel in rules_by_path
        det_bytes = (BUNDLE_ROOT / det_rel).read_bytes()
        assert hashlib.sha256(det_bytes).hexdigest() == rules_by_path[det_rel]["sha256"]
        if has_discovery:
            dis_rel = f"resources/definitions/os_discovery/{os_key}.yaml"
            assert dis_rel in rules_by_path
            dis_bytes = (BUNDLE_ROOT / dis_rel).read_bytes()
            assert hashlib.sha256(dis_bytes).hexdigest() == rules_by_path[dis_rel]["sha256"]

    # Verify all 25 added MIB files exist, match exact SHA-256, and have closed IMPORTS
    for upath in PHASE3A_MIBS:
        entry = mibs_by_upath.get(upath)
        assert entry is not None, f"Missing manifest entry for {upath}"
        payload = (BUNDLE_ROOT / entry["bundle_path"]).read_bytes()
        assert entry["size_bytes"] == len(payload)
        assert entry["sha256"] == hashlib.sha256(payload).hexdigest()
        clean = re.sub(r"(?m)^\s*--[^\n]*", "", payload.decode("latin-1"))
        imp = re.search(r"\bIMPORTS\b(.*?);", clean, flags=re.DOTALL | re.IGNORECASE)
        if imp is not None:
            deps = set(re.findall(r"\bFROM\s+([A-Za-z0-9_-]+)", imp.group(1), flags=re.IGNORECASE))
            assert deps <= bundle_modules, f"Unresolved IMPORTS in {upath}: {deps - bundle_modules}"


def test_phase3a_vendor_registry_and_bundled_rule_verification() -> None:
    expected_new_network = {"BDCOM", "NVIDIA", "HPE", "APC", "Eaton", "Vertiv", "Raritan"}
    expected_new_security = {"Citrix", "Radware"}
    assert expected_new_network.issubset(set(vendor_reg.ASSET_NETWORK_VENDORS))
    assert expected_new_security.issubset(set(vendor_reg.ASSET_SECURITY_VENDORS))

    for dir_key, expected_vendor in (
        ("bdcom", "BDCOM"),
        ("nvidia", "NVIDIA"),
        ("citrix", "Citrix"),
        ("radware", "Radware"),
        ("alteonos", "Radware"),
        ("apc", "APC"),
        ("eaton", "Eaton"),
        ("vertiv", "Vertiv"),
        ("liebert", "Vertiv"),
        ("raritan", "Raritan"),
        ("hpe", "HPE"),
    ):
        assert mib_svc.normalize_vendor_from_dir(dir_key) == expected_vendor

    parsed = {r["os_key"]: r for r in rule_svc.parse_rules(BUNDLE_ROOT)}
    for os_key, (expected_vendor, _has_discovery) in PHASE3A_PROFILES.items():
        rule = parsed.get(os_key)
        assert rule is not None, f"Rule not parsed: {os_key}"
        assert rule["vendor"] == expected_vendor
        assert policy.verify_bundled_rule(rule) is True


def test_transient_mib_symbol_query_error_is_not_cached(monkeypatch) -> None:
    class _Result:
        def fetchall(self):
            return [("1.3.6.1.4.1.3320.1", "bdcom/NMS-CHASSIS", "a" * 64)]

    class _Connection:
        calls = 0

        def execute(self, *_args):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary database outage")
            return _Result()

    monkeypatch.setattr(
        probe,
        "verified_librenms_mib_source_entries",
        lambda **_kwargs: [{"platform_vendor_scope": "BDCOM"}],
    )
    conn = _Connection()
    cache: dict[tuple[str, str], str] = {}

    assert probe._resolve_mib_symbol(
        conn, "NMS-CHASSIS::nmscardMEMUtilization", vendor="BDCOM", cache=cache
    ) == ""
    assert cache == {}
    assert probe._resolve_mib_symbol(
        conn, "NMS-CHASSIS::nmscardMEMUtilization", vendor="BDCOM", cache=cache
    ) == "1.3.6.1.4.1.3320.1"
    assert conn.calls == 2


def test_transient_pinned_mib_query_error_is_not_cached(monkeypatch) -> None:
    class _Result:
        def fetchone(self):
            return ("1.3.6.1.4.1.3320.1",)

    class _Connection:
        calls = 0

        def execute(self, *_args):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary database outage")
            return _Result()

    monkeypatch.setattr(
        probe,
        "verified_librenms_mib_source_entries",
        lambda **_kwargs: [{"bundle_path": "mibs/bdcom/NMS-CHASSIS", "sha256": "a" * 64}],
    )
    conn = _Connection()
    cache: dict[tuple[str, str], str] = {}

    assert probe._resolve_pinned_librenms_mib_symbol(
        conn, "mibs/bdcom/NMS-CHASSIS", "nmscardMEMUtilization", cache=cache
    ) == ""
    assert cache == {}
    assert probe._resolve_pinned_librenms_mib_symbol(
        conn, "mibs/bdcom/NMS-CHASSIS", "nmscardMEMUtilization", cache=cache
    ) == "1.3.6.1.4.1.3320.1"
    assert conn.calls == 2


def test_phase3a_rule_sync_cache_is_scoped_to_active_database(monkeypatch) -> None:
    import database.core as database_core

    source_commit = rule_svc.source_commit(rule_svc.source_root())
    monkeypatch.setattr(rule_svc, "_AUTO_SYNC_DONE", False)
    monkeypatch.setattr(rule_svc, "_AUTO_SYNC_KEY", None)
    monkeypatch.setattr(database_core, "_DATABASE_URL", "postgresql://test/first")
    sync_calls: list[Path] = []
    mib_calls: list[dict[str, object]] = []
    monkeypatch.setattr(
        rule_svc,
        "sync_rules_from_repository",
        lambda root: sync_calls.append(root) or {"imported": 1, "source_commit": source_commit},
    )
    monkeypatch.setattr(
        mib_svc,
        "import_mibs_from_directory",
        lambda **kwargs: mib_calls.append(kwargs) or {"success": True},
    )

    result = rule_svc.ensure_rules_available()
    cached = rule_svc.ensure_rules_available()
    monkeypatch.setattr(database_core, "_DATABASE_URL", "postgresql://test/second")
    switched = rule_svc.ensure_rules_available()

    assert result["status"] == "synced_local"
    assert cached["status"] == "cached"
    assert switched["status"] == "synced_local"
    assert sync_calls == [rule_svc.source_root(), rule_svc.source_root()]
    assert len(mib_calls) == 2


@pytest.mark.parametrize(
    "sys_object_id,sys_descr,expected_os,expected_vendor",
    [
        ("1.3.6.1.4.1.3320.1.1", "BDCOM S3956", "bdcom", "BDCOM"),
        ("1.3.6.1.4.1.40310", "Cumulus Linux 5.6", "cumulus", "NVIDIA"),
        ("1.3.6.1.4.1.33049.1.1.1.1", "Mellanox Onyx SN2700", "mellanox", "NVIDIA"),
        ("1.3.6.1.4.1.5951.1", "NetScaler NS13.1", "netscaler", "Citrix"),
        ("1.3.6.1.4.1.1872.2.5.40", "Alteon 5208XL", "alteonos", "Radware"),
        ("1.3.6.1.4.1.318.1.3.2.7", "APC Web/SNMP Management Card", "apc", "APC"),
        ("1.3.6.1.4.1.534.2.1", "Eaton 9PX UPS", "eatonups", "Eaton"),
        ("1.3.6.1.4.1.476.1.42", "Liebert NXC UPS", "liebert", "Vertiv"),
        ("1.3.6.1.4.1.13742.6", "Raritan PX3-5493V", "raritan-pdu", "Raritan"),
        ("1.3.6.1.4.1.232.9.4.11", "Integrated Lights-Out 5", "hpe-ilo", "HPE"),
    ],
)
def test_phase3a_live_fingerprint_resolution(
    sys_object_id: str,
    sys_descr: str,
    expected_os: str,
    expected_vendor: str,
) -> None:
    import database

    rule_svc.ensure_rules_available()
    conn = database.get_db_connection()
    try:
        rule = rule_svc.resolve_rule(
            conn,
            {"sys_object_id": sys_object_id, "sys_descr": sys_descr, "sys_name": "test-node"},
        )
        assert rule is not None, f"Failed to resolve {expected_os}"
        assert rule["os_key"] == expected_os
        assert rule["vendor"] == expected_vendor
    finally:
        conn.close()


def test_phase3a_zero_oid_resolution_failure_and_bdcom_vs_fs_disambiguation() -> None:
    import database

    rule_svc.ensure_rules_available()
    conn = database.get_db_connection()
    try:
        parsed = {r["os_key"]: r for r in rule_svc.parse_rules(BUNDLE_ROOT)}
        cache: dict[tuple[str, str], str] = {}
        total_defs = 0
        failures: list[tuple[str, str, object]] = []

        for os_key in PHASE3A_PROFILES:
            rule = parsed[os_key]
            vendor = rule["vendor"]
            hw = rule.get("hardware_definitions") or {}
            for section in ("processors", "sensors"):
                for definition in hw.get(section) or []:
                    total_defs += 1
                    oid = probe._resolve_definition_oid(conn, definition, vendor=vendor, cache=cache)
                    if not oid:
                        failures.append((os_key, section, definition.get("value_oid")))
            for definition in hw.get("mempools") or []:
                total_defs += 1
                mem = definition.get("memory") or {}
                mem_oids = [
                    mem.get(field)
                    for field in ("used_oid", "free_oid", "total_oid", "percent_used_oid")
                    if mem.get(field)
                ]
                assert mem_oids, f"Mempool definition missing OID fields in {os_key}"
                for raw_oid in mem_oids:
                    resolved = probe._numeric_oid(raw_oid) or probe._resolve_mib_symbol(
                        conn, str(raw_oid), vendor=vendor, cache=cache
                    )
                    if not resolved:
                        failures.append((os_key, "mempools", raw_oid))

        assert total_defs >= 300
        assert failures == [], f"Unresolved Phase 3A OIDs: {failures[:10]}"

        # Verify BDCOM (3320) vs FiberStore/Ruijie (52642) NMS-CHASSIS disambiguation!
        bdcom_mem_oid = probe._resolve_mib_symbol(
            conn, "NMS-CHASSIS::nmscardMEMUtilization", vendor="BDCOM", cache={}
        )
        fs_mem_oid = probe._resolve_mib_symbol(
            conn, "NMS-CHASSIS::nmscardMEMUtilization", vendor="Ruijie", cache={}
        )
        assert bdcom_mem_oid.startswith("1.3.6.1.4.1.3320."), f"Expected BDCOM 3320, got {bdcom_mem_oid}"
        assert fs_mem_oid.startswith("1.3.6.1.4.1.52642."), f"Expected FS/Ruijie 52642, got {fs_mem_oid}"
        # Ambiguous lookup without vendor hint must still fail closed
        assert probe._resolve_mib_symbol(conn, "NMS-CHASSIS::nmscardMEMUtilization", vendor="", cache={}) == ""
    finally:
        conn.close()
