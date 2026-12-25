"""m0391: Seed split IF-MIB core/meta variants and switch default plan."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import Any

from services.monitoring_oid_catalog import BUILTIN_OID_CATALOG

VERSION = 391
NAME = "seed_split_ifmib_variants"

_CANONICAL_PLAN_ID = "plan-generic-ifmib"
_STD_VARIANT_KEY = "generic_ifmib_interface_std"
_CORE_MODULE_KEY = "generic_ifmib_interface_core"
_META_MODULE_KEY = "generic_ifmib_interface_meta"
_SPLIT_DEFAULTS = (
    (_CORE_MODULE_KEY, "60s"),
    (_META_MODULE_KEY, "240s"),
)
_REPLACED_REASON = (
    "replaced by split generic_ifmib_interface_core (60s) + "
    "generic_ifmib_interface_meta (240s); keep for SNMPv1/32-bit fallback"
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


def _split_catalog_entries() -> list[dict[str, Any]]:
    by_key = {m["module_key"]: m for m in BUILTIN_OID_CATALOG}
    return [by_key[_CORE_MODULE_KEY], by_key[_META_MODULE_KEY]]


def _parse_plan_config(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        config = dict(raw)
    else:
        try:
            parsed = json.loads(str(raw or ""))
        except (TypeError, ValueError) as exc:
            raise RuntimeError("plan-generic-ifmib config_json is invalid JSON") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError("plan-generic-ifmib config_json must be a JSON object")
        config = parsed
    modules = config.get("modules")
    if not isinstance(modules, list):
        raise RuntimeError("plan-generic-ifmib config_json.modules must be a list")
    return config


def _row_val(row: Any, index: int, key: str) -> Any:
    try:
        return row[key]
    except (TypeError, KeyError, IndexError):
        return row[index]


def upgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        raise RuntimeError("seed_split_ifmib_variants requires PostgreSQL")

    now = _now_iso()
    for mod in _split_catalog_entries():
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
                1 if mod.get("built_in", True) else 0,
                now,
                now,
            ),
        )
        cursor.execute("SELECT id FROM snmp_modules WHERE module_key = ?", (mod["module_key"],))
        mod_row = cursor.fetchone()
        if mod_row is None:
            raise RuntimeError(f"Failed to resolve snmp_modules.id for {mod['module_key']}")
        module_id = str(_row_val(mod_row, 0, "id"))

        var = mod["variant"]
        oid_config = var["oid_config"]
        gen_hash, mib_hash = _oid_config_hashes(oid_config)
        cursor.execute(
            """
            INSERT INTO snmp_module_variants (
                id, module_id, variant_key, display_name,
                max_repetitions, retries, request_timeout_ms, scrape_timeout_ms,
                supported_platforms, supported_models, supported_version_scope,
                verified_models, verified_versions, mib_bundle_id, mib_hash,
                generator_version, generator_config_hash, status, enabled,
                oid_config_json, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (variant_key) DO NOTHING
            """,
            (
                var["id"],
                module_id,
                var["variant_key"],
                var["display_name"],
                int(var["max_repetitions"]),
                int(var["retries"]),
                int(var["request_timeout_ms"]),
                int(var["scrape_timeout_ms"]),
                json.dumps(var.get("supported_platforms") or [], ensure_ascii=False),
                json.dumps(var.get("supported_models") or [], ensure_ascii=False),
                json.dumps(var.get("supported_version_scope") or [], ensure_ascii=False),
                json.dumps(var.get("verified_models") or [], ensure_ascii=False),
                json.dumps(var.get("verified_versions") or [], ensure_ascii=False),
                var["mib_bundle_id"],
                mib_hash,
                var["generator_version"],
                gen_hash,
                var.get("status", "PUBLISHED"),
                1 if var.get("enabled", True) else 0,
                json.dumps(oid_config, ensure_ascii=False, sort_keys=True),
                now,
                now,
            ),
        )

    cursor.execute(
        "SELECT config_json FROM monitoring_collection_plans WHERE id = ? FOR UPDATE",
        (_CANONICAL_PLAN_ID,),
    )
    plan_row = cursor.fetchone()
    if plan_row is None:
        return

    config = _parse_plan_config(_row_val(plan_row, 0, "config_json"))
    modules = list(config["modules"])
    changed = False
    std_timeout = "45s"
    std_index: int | None = None
    existing_keys: set[str] = set()

    for idx, entry in enumerate(modules):
        if not isinstance(entry, dict):
            continue
        mod_key = str(entry.get("module") or "")
        var_key = str(entry.get("variant") or "")
        existing_keys.add(var_key or mod_key)
        if var_key == _STD_VARIANT_KEY:
            std_index = idx
            raw_timeout = str(entry.get("scrape_timeout") or "").strip()
            if raw_timeout:
                std_timeout = raw_timeout
            if entry.get("enabled", True):
                entry["enabled"] = False
                entry["disabled_reason"] = _REPLACED_REASON
                changed = True

    insert_at = std_index if std_index is not None else 0
    to_insert: list[dict[str, Any]] = []
    for mod_key, interval in _SPLIT_DEFAULTS:
        if mod_key not in existing_keys:
            to_insert.append(
                {
                    "enabled": True,
                    "interval": interval,
                    "module": mod_key,
                    "scrape_timeout": std_timeout,
                    "variant": mod_key,
                }
            )
    if to_insert:
        modules[insert_at:insert_at] = to_insert
        changed = True

    if changed:
        config["modules"] = modules
        cursor.execute(
            "UPDATE monitoring_collection_plans SET config_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(config, ensure_ascii=False, sort_keys=True), now, _CANONICAL_PLAN_ID),
        )


def downgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        raise RuntimeError("seed_split_ifmib_variants requires PostgreSQL")

    now = _now_iso()
    cursor.execute(
        "SELECT config_json FROM monitoring_collection_plans WHERE id = ? FOR UPDATE",
        (_CANONICAL_PLAN_ID,),
    )
    plan_row = cursor.fetchone()
    if plan_row is not None:
        config = _parse_plan_config(_row_val(plan_row, 0, "config_json"))
        split_keys = {k for k, _ in _SPLIT_DEFAULTS}
        new_modules: list[Any] = []
        changed = False
        for entry in config["modules"]:
            if isinstance(entry, dict) and str(entry.get("variant") or entry.get("module") or "") in split_keys:
                changed = True
                continue
            if (
                isinstance(entry, dict)
                and str(entry.get("variant") or "") == _STD_VARIANT_KEY
                and entry.get("disabled_reason") == _REPLACED_REASON
            ):
                entry["enabled"] = True
                entry.pop("disabled_reason", None)
                changed = True
            new_modules.append(entry)
        if changed:
            config["modules"] = new_modules
            cursor.execute(
                "UPDATE monitoring_collection_plans SET config_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(config, ensure_ascii=False, sort_keys=True), now, _CANONICAL_PLAN_ID),
            )

    for mod in _split_catalog_entries():
        var_id = mod["variant"]["id"]
        cursor.execute(
            """
            DELETE FROM snmp_module_variants
            WHERE id = ?
              AND NOT EXISTS (
                  SELECT 1 FROM monitoring_collection_assignments WHERE module_variant_id = ?
              )
            """,
            (var_id, var_id),
        )
        cursor.execute(
            """
            DELETE FROM snmp_modules
            WHERE id = ?
              AND NOT EXISTS (
                  SELECT 1 FROM snmp_module_variants WHERE module_id = ?
              )
            """,
            (mod["id"], mod["id"]),
        )
