"""m0398: Seed HOST-RESOURCES-MIB and Synology SNMP modules for agentless hardware/NAS/ESXi/NVR."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import Any

from services.monitoring_oid_catalog import BUILTIN_OID_CATALOG

VERSION = 398
NAME = "seed_host_and_synology_snmp_modules"

_CANONICAL_PLAN_ID = "plan-generic-ifmib"
_NEW_MODULES = (
    {
        "module_key": "host_resources_common",
        "variant_key": "host_resources_common_std",
        "interval": "60s",
        "scrape_timeout": "45s",
        "platform": [
            "esxi", "vmware", "synology", "dsm", "nas", "storage",
            "nvr", "dvr", "ups", "snmp_hardware",
            "linux", "ubuntu", "centos", "debian", "redhat", "windows", "windows_server",
        ],
        "vendor": [
            "vmware", "synology", "qnap", "hikvision", "dahua", "uniview",
            "dell", "hpe", "hp", "lenovo", "inspur", "supermicro", "netapp", "emc",
            "群晖", "海康", "大华", "宇视",
        ],
    },
    {
        "module_key": "synology_common",
        "variant_key": "synology_common_std",
        "interval": "60s",
        "scrape_timeout": "45s",
        "platform": ["synology", "dsm"],
        "vendor": ["synology", "群晖"],
    },
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _oid_config_hashes(config: dict[str, Any]) -> tuple[str, str]:
    canonical = json.dumps(config, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    mib_sources = json.dumps(config.get("mib_sources") or [], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return (
        hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        hashlib.sha256(mib_sources.encode("utf-8")).hexdigest(),
    )


def _row_val(row: Any, index: int, key: str) -> Any:
    try:
        return row[key]
    except (TypeError, KeyError, IndexError):
        return row[index]


def upgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        raise RuntimeError("seed_host_and_synology_snmp_modules requires PostgreSQL")

    now = _now_iso()
    by_key = {m["module_key"]: m for m in BUILTIN_OID_CATALOG}
    for spec in _NEW_MODULES:
        mod = by_key.get(spec["module_key"])
        if not mod:
            continue
        cursor.execute(
            """
            INSERT INTO snmp_modules (
                id, module_key, display_name, vendor, cli_platform, feature_domain,
                description, metric_group, walk_fingerprint, enabled, built_in,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (module_key) DO NOTHING
            """,
            (
                mod["id"],
                mod["module_key"],
                mod["display_name"],
                mod["vendor"],
                mod["cli_platform"],
                mod["feature_domain"],
                mod["description"],
                mod["metric_group"],
                mod["walk_fingerprint"],
                1 if mod.get("enabled", True) else 0,
                1,
                now,
                now,
            ),
        )
        cursor.execute(
            "SELECT id FROM snmp_modules WHERE module_key = ?",
            (mod["module_key"],),
        )
        mod_row = cursor.fetchone()
        module_id = str(_row_val(mod_row, 0, "id")) if mod_row else str(mod["id"])
        variants = [mod["variant"]] if isinstance(mod.get("variant"), dict) else list(mod.get("variants") or [])
        for var in variants:
            oid_cfg = var.get("oid_config") or {}
            cfg_hash, mib_hash = _oid_config_hashes(oid_cfg)
            cursor.execute(
                """
                INSERT INTO snmp_module_variants (
                    id, module_id, variant_key, display_name,
                    generator_config_version, generated_config_version,
                    max_repetitions, retries, request_timeout_ms, scrape_timeout_ms,
                    supported_models, supported_version_scope, verified_models, verified_versions,
                    mib_bundle_id, mib_hash, generator_version, generator_config_hash,
                    generated_output_hash, status, enabled, created_at, updated_at,
                    oid_config_json, supported_platforms
                )
                VALUES (?, ?, ?, ?, '', '', ?, ?, ?, ?, ?, ?, '[]', '[]', ?, ?, ?, ?, '', ?, ?, ?, ?, ?, ?)
                ON CONFLICT (variant_key) DO NOTHING
                """,
                (
                    var["id"],
                    module_id,
                    var["variant_key"],
                    var["display_name"],
                    int(var.get("max_repetitions", 10)),
                    int(var.get("retries", 2)),
                    int(var.get("request_timeout_ms", 45000)),
                    int(var.get("scrape_timeout_ms", 45000)),
                    json.dumps(var.get("supported_models") or [], ensure_ascii=False),
                    json.dumps(var.get("supported_version_scope") or [], ensure_ascii=False),
                    str(var.get("mib_bundle_id") or ""),
                    mib_hash,
                    "snmp_exporter-config-v1/2026.12.31",
                    cfg_hash,
                    str(var.get("status") or "PUBLISHED"),
                    1 if var.get("enabled", True) else 0,
                    now,
                    now,
                    json.dumps(oid_cfg, ensure_ascii=False),
                    json.dumps(var.get("supported_platforms") or [], ensure_ascii=False),
                ),
            )

    cursor.execute(
        "SELECT config_json FROM monitoring_collection_plans WHERE id = ?",
        (_CANONICAL_PLAN_ID,),
    )
    plan_row = cursor.fetchone()
    if not plan_row:
        return
    raw_cfg = _row_val(plan_row, 0, "config_json")
    try:
        plan_cfg = raw_cfg if isinstance(raw_cfg, dict) else json.loads(str(raw_cfg or "{}"))
    except (TypeError, ValueError):
        return
    if not isinstance(plan_cfg, dict) or not isinstance(plan_cfg.get("modules"), list):
        return
    existing_keys = {str(item.get("module") or "") for item in plan_cfg["modules"] if isinstance(item, dict)}
    changed = False
    for spec in _NEW_MODULES:
        if spec["module_key"] in existing_keys:
            continue
        plan_cfg["modules"].append(
            {
                "enabled": True,
                "interval": spec["interval"],
                "module": spec["module_key"],
                "platform": list(spec["platform"]),
                "scrape_timeout": spec["scrape_timeout"],
                "variant": spec["variant_key"],
                "vendor": list(spec["vendor"]),
            }
        )
        changed = True
    if changed:
        cursor.execute(
            "UPDATE monitoring_collection_plans SET config_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(plan_cfg, ensure_ascii=False), now, _CANONICAL_PLAN_ID),
        )
