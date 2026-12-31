"""Pure Monitoring V1 assignment and collector configuration compiler."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
from typing import Any, Iterable, Mapping
import uuid
import yaml

from services.snmp_collection_policy_service import SNMP_COLLECTION_TIMEOUT_MS, SNMP_COLLECTION_TIMEOUT_SECONDS, is_snmp_collection_enabled
from .monitoring_oid_catalog import CORE_INTERFACE_CONFIG, META_INTERFACE_CONFIG, OID_CATALOG_VERSION, SNMP_EXPORTER_LOW_PRESSURE_TIMEOUT_MS, SNMP_EXPORTER_REQUEST_TIMEOUT_MS, STANDARD_INTERFACE_CONFIG, STANDARD_SYSTEM_CONFIG, exporter_config_from_variant

class CompileError(ValueError):
    """A configuration cannot safely be applied to a collector."""

class CollectionAssignmentConflict(CompileError):
    """The same asset/module would be scraped with incompatible settings."""

_DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([smh]?)\s*$", re.I)
_NUMERIC_OID_RE = re.compile(r"^\.?\d+(?:\.\d+)+$")
_MIB_OID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*::[A-Za-z][A-Za-z0-9_-]*(?:\.\d+)*$")
_METRIC_NAME_RE = re.compile(r"^[a-zA-Z_:][a-zA-Z0-9_:]*$")
_COMPILER_VERSION = "monitoring-compiler-1.1.1"
_LEGACY_LOOKUP_METADATA = {"ifName": ("1.3.6.1.2.1.31.1.1.1.1", "DisplayString"), "ifDescr": ("1.3.6.1.2.1.2.2.1.2", "DisplayString")}
_METRIC_TYPE_ALIASES = {"Counter64": "counter", "Counter32": "counter", "Gauge32": "gauge", "Integer32": "gauge"}
_VALID_METRIC_TYPES = {"gauge", "counter", "DisplayString", "OctetString", "EnumAsInfo", "EnumAsStateSet"}
_VALID_INDEX_TYPES = {"gauge", "counter", "Integer32", "Integer", "DisplayString", "OctetString", "PhysAddress48", "EnumAsInfo"}
_VALID_LOOKUP_TYPES = {"gauge", "counter", "DisplayString", "OctetString", "PhysAddress48", "EnumAsInfo", "EnumAsStateSet"}
_METRIC_ALLOWED_KEYS = {"name", "oid", "type", "help", "unit", "indexes", "lookups", "enum_values", "scale", "offset", "display_hint", "datetime_pattern", "regex_extracts"}
_SUPPORTED_FAMILIES = {"comware", "vrp", "ios", "iosxe", "nxos", "asa", "rgos", "junos", "fortios", "zte", "zxros", "maipu", "mypower", "dptech", "conplat", "hillstone", "stoneos", "sangfor", "sangforos", "dcn", "dcos", "wlan", "aruba", "arubaos", "ruckus", "smartzone", "aireos"}
_VERSION_FAMILY_TOKENS = ("comware", "vrp", "iosxe", "ios", "nxos", "asa", "rgos", "junos", "fortios", "zxros", "mypower", "conplat", "stoneos", "sangforos", "dcos", "smartzone", "arubaos")
_SNMPV3_AUTH_PROTOCOL_MAP = {"md5": "MD5", "sha": "SHA", "sha1": "SHA", "sha224": "SHA224", "sha256": "SHA256", "sha384": "SHA384", "sha512": "SHA512"}
_SNMPV3_PRIV_PROTOCOL_MAP = {"des": "DES", "aes": "AES", "aes128": "AES", "aes192": "AES192", "aes192c": "AES192C", "aes192blumenthal": "AES192C", "aes256": "AES256", "aes256c": "AES256C", "aes256blumenthal": "AES256C"}
_BASELINE_EXPORTER_VARIANTS: dict[str, dict[str, Any]] = {
    "generic_ifmib_interface_std": {"id": "variant-generic-if-mib-std", "variant_key": "generic_ifmib_interface_std", "oid_config": STANDARD_INTERFACE_CONFIG, "mib_bundle_id": "if-mib-rfc2863", "generator_version": f"snmp_exporter-config-v1/{OID_CATALOG_VERSION}", "max_repetitions": 20, "retries": 1, "request_timeout_ms": SNMP_EXPORTER_REQUEST_TIMEOUT_MS},
    "generic_ifmib_interface_core": {"id": "variant-generic-if-mib-core", "variant_key": "generic_ifmib_interface_core", "oid_config": CORE_INTERFACE_CONFIG, "mib_bundle_id": "if-mib-rfc2863-core", "generator_version": f"snmp_exporter-config-v1/{OID_CATALOG_VERSION}", "max_repetitions": 10, "retries": 1, "request_timeout_ms": SNMP_EXPORTER_LOW_PRESSURE_TIMEOUT_MS},
    "generic_ifmib_interface_meta": {"id": "variant-generic-if-mib-meta", "variant_key": "generic_ifmib_interface_meta", "oid_config": META_INTERFACE_CONFIG, "mib_bundle_id": "if-mib-rfc2863-meta", "generator_version": f"snmp_exporter-config-v1/{OID_CATALOG_VERSION}", "max_repetitions": 10, "retries": 1, "request_timeout_ms": SNMP_EXPORTER_LOW_PRESSURE_TIMEOUT_MS},
    "generic_system_std": {"id": "variant-generic-system-std", "variant_key": "generic_system_std", "oid_config": STANDARD_SYSTEM_CONFIG, "mib_bundle_id": "snmpv2-mib-rfc3418", "generator_version": f"snmp_exporter-config-v1/{OID_CATALOG_VERSION}", "max_repetitions": 10, "retries": 1, "request_timeout_ms": SNMP_EXPORTER_REQUEST_TIMEOUT_MS},
}

def _normalize_snmp_port(raw_port: Any) -> int:
    if raw_port is None or str(raw_port).strip() in {"", "0"}:
        return 161
    if isinstance(raw_port, bool) or (isinstance(raw_port, float) and not raw_port.is_integer()):
        raise CompileError("SNMP_PORT_INVALID")
    try:
        port = int(raw_port)
    except (TypeError, ValueError) as exc:
        raise CompileError("SNMP_PORT_INVALID") from exc
    if not 1 <= port <= 65535:
        raise CompileError("SNMP_PORT_INVALID")
    return port

def _snmp_exporter_target(host: str, port: int) -> str:
    target = str(host or "").strip()
    if not target or port == 161:
        return target
    try:
        host_target = f"[{target}]" if ipaddress.ip_address(target).version == 6 else target
    except ValueError:
        host_target = target
    return f"{host_target}:{port}"

def _valid_oid_token(value: str) -> bool:
    token = str(value or "").strip()
    if _NUMERIC_OID_RE.fullmatch(token):
        parts = [int(p) for p in token.lstrip(".").split(".")]
        return len(parts) >= 2 and parts[0] in {0, 1, 2} and (parts[0] == 2 or parts[1] < 40) and all(0 <= p <= 4_294_967_295 for p in parts)
    return bool(_MIB_OID_RE.fullmatch(token))

def _normalize_enum_values(value: Any) -> dict[int, str] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise CompileError("OID_CONFIG_ENUM_VALUES_INVALID")
    norm: dict[int, str] = {}
    for rk, ev in value.items():
        kt = str(rk).strip()
        if isinstance(rk, bool) or not re.fullmatch(r"[+-]?\d+", kt):
            raise CompileError("OID_CONFIG_ENUM_VALUE_KEY_INVALID")
        nk = int(kt)
        if nk in norm:
            raise CompileError("OID_CONFIG_ENUM_VALUE_KEY_CONFLICT")
        if not isinstance(ev, str):
            raise CompileError("OID_CONFIG_ENUM_VALUE_INVALID")
        norm[nk] = ev
    return norm

def _normalize_exporter_enum_value_keys(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {k: (_normalize_enum_values(v) if k == "enum_values" else _normalize_exporter_enum_value_keys(v)) for k, v in value.items()}
    return [_normalize_exporter_enum_value_keys(i) for i in value] if isinstance(value, list) else value

def _parse_variant_oid_config(value: Any, *, include_unit: bool = True) -> dict[str, Any]:
    if isinstance(value, Mapping):
        config = dict(value)
    elif isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError) as exc:
            raise CompileError("OID_CONFIG_INVALID_JSON") from exc
        if not isinstance(parsed, Mapping):
            raise CompileError("OID_CONFIG_MUST_BE_OBJECT")
        config = dict(parsed)
    elif not value:
        return {}
    else:
        raise CompileError("OID_CONFIG_MUST_BE_OBJECT")
    for key in ("walk", "get"):
        raw = config.get(key) or []
        if not isinstance(raw, list) or len(raw) > 256:
            raise CompileError(f"OID_CONFIG_{key.upper()}_INVALID")
        norm = []
        for oid in raw:
            txt = str(oid or "").strip()
            if not _valid_oid_token(txt):
                raise CompileError(f"OID_CONFIG_{key.upper()}_INVALID:{txt}")
            norm.append(txt.lstrip("."))
        config[key] = norm
    oids = [*config.get("walk", []), *config.get("get", [])]
    if len(oids) != len(set(oids)):
        raise CompileError("OID_CONFIG_DUPLICATE_OID")
    metrics = config.get("metrics") or []
    if not isinstance(metrics, list) or len(metrics) > 1024:
        raise CompileError("OID_CONFIG_METRICS_INVALID")
    lookup_meta = {
        str(c.get("name") or "").strip(): (str(c.get("oid") or "").strip().lstrip("."), _METRIC_TYPE_ALIASES.get(str(c.get("type") or "gauge").strip(), str(c.get("type") or "gauge").strip()))
        for c in metrics if isinstance(c, Mapping) and str(c.get("name") or "").strip() and _valid_oid_token(str(c.get("oid") or "").strip().lstrip("."))
    }
    norm_metrics, seen_oids = [], set()
    for metric in metrics:
        if not isinstance(metric, Mapping):
            raise CompileError("OID_CONFIG_METRIC_INVALID")
        name, oid = str(metric.get("name") or "").strip(), str(metric.get("oid") or "").strip()
        mtype = _METRIC_TYPE_ALIASES.get(str(metric.get("type") or "gauge").strip(), str(metric.get("type") or "gauge").strip())
        if not _METRIC_NAME_RE.fullmatch(name):
            raise CompileError(f"OID_CONFIG_METRIC_NAME_INVALID:{name}")
        if not _valid_oid_token(oid):
            raise CompileError(f"OID_CONFIG_METRIC_OID_INVALID:{name}")
        noid = oid.lstrip(".")
        if noid in seen_oids:
            raise CompileError(f"OID_CONFIG_DUPLICATE_METRIC_OID:{noid}")
        seen_oids.add(noid)
        if mtype not in _VALID_METRIC_TYPES:
            raise CompileError(f"OID_CONFIG_METRIC_TYPE_INVALID:{name}")
        item = {str(k): v for k, v in metric.items() if str(k) in _METRIC_ALLOWED_KEYS}
        item.update(name=name, oid=noid, type=mtype, help=str(item.get("help") or name))
        if include_unit:
            item["unit"] = str(item.get("unit") or "")[:64]
        if (indexes := item.get("indexes")) is not None:
            if not isinstance(indexes, list) or len(indexes) > 16:
                raise CompileError(f"OID_CONFIG_INDEXES_INVALID:{name}")
            for idx in indexes:
                if not isinstance(idx, Mapping) or not _METRIC_NAME_RE.fullmatch(str(idx.get("labelname") or "")):
                    raise CompileError(f"OID_CONFIG_INDEX_INVALID:{name}")
                if str(idx.get("type") or "gauge") not in _VALID_INDEX_TYPES:
                    raise CompileError(f"OID_CONFIG_INDEX_TYPE_INVALID:{name}")
        if (lookups := item.get("lookups")) is not None:
            if not isinstance(lookups, list) or len(lookups) > 16:
                raise CompileError(f"OID_CONFIG_LOOKUPS_INVALID:{name}")
            norm_lookups = []
            for lk in lookups:
                if not isinstance(lk, Mapping):
                    raise CompileError(f"OID_CONFIG_LOOKUP_INVALID:{name}")
                if "source_indexes" in lk or "lookup" in lk:
                    ltgt, labels = str(lk.get("lookup") or "").strip(), lk.get("source_indexes")
                    tmeta = lookup_meta.get(ltgt) or _LEGACY_LOOKUP_METADATA.get(ltgt)
                    if tmeta is None:
                        raise CompileError(f"OID_CONFIG_LOOKUP_TARGET_NOT_FOUND:{ltgt}")
                    loid, ltype = str(lk.get("oid") or tmeta[0]).strip(), str(lk.get("type") or tmeta[1]).strip()
                else:
                    ltgt, labels, loid, ltype = str(lk.get("labelname") or "").strip(), lk.get("labels"), str(lk.get("oid") or "").strip(), str(lk.get("type") or "").strip()
                if not _METRIC_NAME_RE.fullmatch(ltgt):
                    raise CompileError(f"OID_CONFIG_LOOKUP_INVALID:{name}")
                if not isinstance(labels, list) or len(labels) > 16 or any(not _METRIC_NAME_RE.fullmatch(str(l or "").strip()) for l in labels):
                    raise CompileError(f"OID_CONFIG_LOOKUP_LABELS_INVALID:{name}")
                if loid and not _valid_oid_token(loid):
                    raise CompileError(f"OID_CONFIG_LOOKUP_OID_INVALID:{name}")
                nlk: dict[str, Any] = {"labels": [str(l).strip() for l in labels], "labelname": ltgt}
                if loid:
                    nlk["oid"] = loid.lstrip(".")
                if ltype:
                    if ltype not in _VALID_LOOKUP_TYPES:
                        raise CompileError(f"OID_CONFIG_LOOKUP_TYPE_INVALID:{name}")
                    nlk["type"] = ltype
                for ok in ("display_hint", "enum_values"):
                    if ok in lk:
                        nlk[ok] = lk[ok]
                norm_lookups.append(nlk)
            item["lookups"] = norm_lookups
        norm_metrics.append(item)
    config["metrics"] = norm_metrics
    if not config.get("walk") and not config.get("get"):
        raise CompileError("OID_CONFIG_HAS_NO_OIDS")
    if not norm_metrics:
        raise CompileError("OID_CONFIG_HAS_NO_METRICS")
    return config if include_unit else _normalize_exporter_enum_value_keys(config)

def validate_oid_config(value: Any, *, allow_empty: bool = False) -> dict[str, Any]:
    return {} if allow_empty and not value else _parse_variant_oid_config(value)

def validate_exporter_retries(value: Any) -> int:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,2}", value.strip()):
        value = int(value)
    if type(value) is not int or not 0 <= value <= 10:
        raise CompileError("retries must be an integer between 0 and 10")
    return value

def validate_exporter_request_timeout(value: Any) -> int:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{3,6}", value.strip()):
        value = int(value)
    if type(value) is not int or not 100 <= value <= 120000:
        raise CompileError("request_timeout_ms must be an integer between 100 and 120000")
    return value

def exporter_request_policy(variant_key: str, configured: Mapping[str, Any]) -> tuple[int, int]:
    base = _BASELINE_EXPORTER_VARIANTS[variant_key]
    cfg = configured if configured.get("variant_key") == variant_key else {}
    raw_timeout = cfg.get("request_timeout_ms")
    # Treat legacy uncustomized defaults (45s / 4s / 1.5s) as uncustomized so existing
    # deployments automatically switch to the polite 3s / 1-retry per-PDU policy.
    is_legacy_timeout = raw_timeout is None or raw_timeout in (SNMP_COLLECTION_TIMEOUT_MS, 4000, 1500)
    effective_timeout = base["request_timeout_ms"] if is_legacy_timeout else raw_timeout
    raw_retries = cfg.get("retries")
    effective_retries = base["retries"] if (raw_retries is None or (is_legacy_timeout and raw_retries in (2, 3))) else raw_retries
    return (
        validate_exporter_request_timeout(effective_timeout),
        validate_exporter_retries(effective_retries),
    )

def render_exporter_modules(assignments: Iterable[Mapping[str, Any]], *, modules: Iterable[Mapping[str, Any]] = (), variants: Iterable[Mapping[str, Any]] = ()) -> dict[str, dict[str, Any]]:
    del modules
    v_rows = {str(k): r for item in variants for r in (_row(item),) for k in (r.get("variant_key"), r.get("id")) if k}
    sel_keys = {str(r.get("variant_key") or "") for item in assignments if (r := _row(item)).get("enabled", True) is not False}
    output: dict[str, dict[str, Any]] = {}
    for vk in sorted(sel_keys):
        base = _BASELINE_EXPORTER_VARIANTS.get(vk)
        var = base or v_rows.get(vk) or {}
        raw = base.get("oid_config") if base else (var.get("oid_config") or var.get("oid_config_json"))
        if not raw or not (cfg := _parse_variant_oid_config(raw)):
            raise CompileError(f"OID_CONFIG_MISSING:{vk}")
        if not base:
            continue
        exp_cfg = _parse_variant_oid_config(exporter_config_from_variant({}, {"oid_config": cfg}), include_unit=False)
        exp_cfg["max_repetitions"] = int(var.get("max_repetitions") or 25)
        t_ms, exp_cfg["retries"] = exporter_request_policy(vk, v_rows.get(vk, {}))
        exp_cfg["timeout"] = f"{t_ms / 1000:g}s"
        output[vk] = exp_cfg
    return output

def duration_seconds(value: Any, *, field: str) -> int:
    if isinstance(value, bool):
        raise CompileError(f"{field} must be a positive duration")
    if isinstance(value, (int, float)):
        secs = float(value)
    else:
        m = _DURATION_RE.match(str(value or ""))
        if not m:
            raise CompileError(f"{field} has invalid duration: {value!r}")
        secs = float(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600}[m.group(2).lower()]
    if secs <= 0 or secs != int(secs):
        raise CompileError(f"{field} must be a positive whole number of seconds")
    return int(secs)

def opaque_auth_alias(credential_id: str, *, salt: str = "nexora-monitoring-v1") -> str:
    return f"auth_{hashlib.sha256(f'{salt}:{credential_id}'.encode('utf-8')).hexdigest()[:12]}"

def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

def _hash(value: Any) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()

def _row(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {k: value[k] for k in value.keys()} if hasattr(value, "keys") else dict(value)

def _config_json(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError) as exc:
        raise CompileError("collection plan config_json is not valid JSON") from exc
    if not isinstance(parsed, Mapping):
        raise CompileError("collection plan config_json must be an object")
    return dict(parsed)

@dataclass(frozen=True)
class Assignment:
    id: str
    asset_id: str
    target: str
    snmp_port: int
    collector_id: str
    module_variant_id: str
    module_key: str
    variant_key: str
    credential_id: str
    auth_alias: str
    interval_seconds: int
    scrape_timeout_seconds: int
    enabled: bool
    source_type: str
    source_plan_id: str
    tenant_id: str
    site_id: str
    vendor: str
    platform: str
    role: str
    selection_reason: str
    assignment_hash: str
    hostname: str = ""
    site_name: str = ""
    device_id: str = ""
    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

def _index(values: Iterable[Mapping[str, Any]], key: str) -> dict[str, dict[str, Any]]:
    return {str(item.get(key) or ""): _row(item) for item in values if item.get(key)}

def _device_model_matches_patterns(device: Mapping[str, Any], patterns: list[str]) -> bool:
    if not patterns:
        return False
    actual_model = " ".join(str(device.get("model") or "").strip().split())
    candidate = actual_model or " ".join(str(device.get("hostname") or "").strip().split())
    if not candidate:
        return False
    cand_cf = candidate.casefold()
    for pat in patterns:
        p = str(pat or "").strip()
        if not p:
            continue
        if _model_selector_matches(candidate, p):
            return True
        if "*" not in p and "?" not in p and p.casefold() in cand_cf:
            return True
    return False

def _plan_has_narrow_scope(plan_cfg: Mapping[str, Any]) -> bool:
    ts = plan_cfg.get("target_scope") if isinstance(plan_cfg.get("target_scope"), Mapping) else {}
    mode = str(ts.get("mode") or "").strip().lower()
    if mode in {"ip", "ips", "model", "models", "site", "role", "tag"}:
        return True
    if mode in {"composite", "filters", "filter"}:
        fl = ts.get("filters") if isinstance(ts.get("filters"), Mapping) else ts
        return any(str(fl.get(k) or "").strip() for k in ("site", "role", "category", "platform", "model"))
    return bool([v for v in (plan_cfg.get("target_ips") or []) if str(v).strip()] or [v for v in (plan_cfg.get("device_ids") or []) if str(v).strip()])

def _plan_specificity(plan_row: Mapping[str, Any], plan_cfg: Mapping[str, Any]) -> tuple[int, str]:
    ts = plan_cfg.get("target_scope") if isinstance(plan_cfg.get("target_scope"), Mapping) else {}
    mode = str(ts.get("mode") or "").strip().lower()
    p_plat = str(plan_row.get("cli_platform") or "").strip()
    pid = str(plan_row.get("id") or plan_row.get("name") or p_plat or "")
    has_ip_list = bool([v for v in (plan_cfg.get("target_ips") or []) if str(v).strip()] or [v for v in (plan_cfg.get("device_ids") or []) if str(v).strip()])
    if mode in {"ip", "ips"} or has_ip_list:
        score = 500
    elif mode in {"model", "models"}:
        score = 420
    elif mode == "tag":
        score = 400
    elif mode in {"composite", "filters", "filter"}:
        fl = ts.get("filters") if isinstance(ts.get("filters"), Mapping) else ts
        cnt = sum(1 for k in ("site", "role", "category", "platform", "model") if str(fl.get(k) or "").strip())
        score = 300 + cnt * 20 + (50 if str(fl.get("model") or "").strip() else 0) if cnt else 50
    elif mode in {"site", "role"}:
        score = 250
    elif p_plat and p_plat != "*":
        score = 150
    else:
        score = 50
    if score >= 250 and p_plat and p_plat != "*":
        score += 10
    return (score, pid)

def _plan_for_device(device: Mapping[str, Any], plans: Mapping[str, Mapping[str, Any]] | Iterable[Mapping[str, Any]]) -> tuple[str, dict[str, Any]] | None:
    if dp := (device.get("collection_policy_json") or device.get("collection_policy")):
        try:
            policy = _config_json(dp)
        except CompileError:
            policy = {}
        mon = policy.get("monitoring") or policy.get("monitoring_modules")
        if isinstance(mon, Mapping):
            mc = dict(mon)
            if isinstance(mc.get("modules") or mc.get("assignments"), list):
                return f"device-collection-plan:{device.get('id') or device.get('asset_id')}", mc
            mon = [mc]
        if isinstance(mon, list):
            return f"device-collection-plan:{device.get('id') or device.get('asset_id')}", {"modules": mon}
    raw_plans: list[dict[str, Any]] = []
    if isinstance(plans, Mapping):
        seen_ids: set[int] = set()
        for k, v in plans.items():
            if id(v) in seen_ids:
                continue
            seen_ids.add(id(v))
            row = _row(v)
            if not row.get("cli_platform") and isinstance(k, str):
                row = {**row, "cli_platform": k}
            raw_plans.append(row)
    else:
        raw_plans = [_row(p) for p in plans]
    candidates: list[tuple[tuple[int, str], str, dict[str, Any], dict[str, Any]]] = []
    for p in raw_plans:
        if p.get("enabled", True) is False or p.get("enabled") in {0, "0"}:
            continue
        cfg = _config_json(p.get("config_json") or p.get("config"))
        p_plat = str(p.get("cli_platform") or "").strip()
        pid = str(p.get("id") or ("plan-generic" if p_plat in {"*", ""} else p_plat))
        candidates.append((_plan_specificity(p, cfg), pid, p, cfg))
    candidates.sort(key=lambda item: (-item[0][0], item[0][1]))
    dev_plats = {str(device.get(k) or "").strip().lower() for k in ("platform", "cli_platform", "platform_key") if str(device.get(k) or "").strip()}
    for _, pid, p_row, cfg in candidates:
        p_plat = str(p_row.get("cli_platform") or "").strip()
        if p_plat and p_plat != "*" and p_plat.lower() not in dev_plats:
            continue
        if not plan_target_matches_device(device, cfg):
            continue
        return pid, cfg
    return None

def plan_target_matches_device(device: Mapping[str, Any], plan: Mapping[str, Any]) -> bool:
    ts = plan.get("target_scope") if isinstance(plan.get("target_scope"), Mapping) else {}
    mode = str(ts.get("mode") or "").strip().lower()
    cur_ip = str(device.get("ip_address") or device.get("management_address") or "").strip()
    if mode in {"ip", "ips"}:
        ips = {str(v).strip() for v in (ts.get("values") or ts.get("ips") or ts.get("device_ips") or []) if str(v).strip()}
        return bool(ips) and cur_ip in ips
    if mode in {"model", "models"}:
        pats = _scope_values(ts.get("values") or ts.get("models") or ts.get("value"))
        return _device_model_matches_patterns(device, pats)
    if mode == "site":
        v = str(ts.get("value") or "").strip()
        return bool(v) and v in {str(device.get("site") or "").strip(), str(device.get("site_id") or "").strip()}
    if mode == "role":
        v = str(ts.get("value") or "").strip().lower()
        return bool(v) and v == str(device.get("role") or device.get("device_role") or "").strip().lower()
    if mode == "tag":
        req = {str(v).strip() for v in (ts.get("tag_ids") or ts.get("values") or []) if str(v).strip()}
        act = {str(v).strip() for v in (device.get("tag_ids") or []) if str(v).strip()}
        return bool(req) and (bool(req & act) if str(ts.get("match_mode") or "all").lower() == "or" else req.issubset(act))
    if mode in {"composite", "filters", "filter"}:
        fl = ts.get("filters") if isinstance(ts.get("filters"), Mapping) else ts
        comps = {"site": {str(device.get("site") or "").strip(), str(device.get("site_id") or "").strip()}, "role": {str(device.get("role") or device.get("device_role") or "").strip().lower()}, "category": {str(device.get("device_category") or "").strip().lower()}, "platform": {str(device.get("platform") or "").strip().lower()}}
        if not all(not (e := str(fl.get(k) or "").strip()) or e.lower() in {v.lower() for v in act} for k, act in comps.items()):
            return False
        model_filter = _scope_values(fl.get("model") or fl.get("models"))
        return not model_filter or _device_model_matches_patterns(device, model_filter)
    t_ips = {str(v).strip() for v in (plan.get("target_ips") or []) if str(v).strip()}
    d_ids = {str(v).strip() for v in (plan.get("device_ids") or []) if str(v).strip()}
    return (not t_ips or cur_ip in t_ips) and (not d_ids or str(device.get("id") or device.get("asset_id") or "").strip() in d_ids)

def _selector_values(value: Any) -> list[str]:
    if value is None:
        return []
    vals = value if isinstance(value, (list, tuple, set)) else re.split(r"[,;\n]", str(value))
    return [str(i).strip().lower() for i in vals if str(i).strip()]

def _selector_matches(actual: str, expected: str) -> bool:
    a, e = str(actual or "").strip().lower(), str(expected or "").strip().lower()
    return bool(a and e) and (a == e or a.startswith((f"{e}_", f"{e}-")) or e in a)

def plan_entry_matches_device(entry: Mapping[str, Any], device: Mapping[str, Any]) -> bool:
    vs, ps = _selector_values(entry.get("vendor") or entry.get("vendors")), _selector_values(entry.get("platform") or entry.get("platforms"))
    if not vs and not ps:
        return True
    av = str(device.get("vendor") or device.get("vendor_name") or device.get("manufacturer") or "").strip().lower()
    ap = str(device.get("platform") or device.get("cli_platform") or device.get("platform_key") or "").strip().lower()
    return (not vs or any(_selector_matches(av, v) or _selector_matches(ap, v) for v in vs)) and (not ps or any(_selector_matches(ap, v) for v in ps))

def plan_entry_match_reason(entry: Mapping[str, Any], device: Mapping[str, Any]) -> str:
    vs, ps = _selector_values(entry.get("vendor") or entry.get("vendors")), _selector_values(entry.get("platform") or entry.get("platforms"))
    if not vs and not ps:
        return "generic baseline"
    av = str(device.get("vendor") or device.get("vendor_name") or device.get("manufacturer") or "").strip() or "unknown vendor"
    ap = str(device.get("platform") or device.get("cli_platform") or device.get("platform_key") or "").strip() or "unknown platform"
    return ", ".join(([f"vendor={av}"] if vs else []) + ([f"platform={ap}"] if ps else []))

def _scope_values(value: Any) -> list[str]:
    if value in (None, ""):
        return []
    raw: Any = value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            parsed = None
        raw = parsed if isinstance(parsed, list) else re.split(r"[,;\n]", value)
    if not isinstance(raw, (list, tuple, set, frozenset)):
        raw = [raw]
    out, seen = [], set()
    for item in raw:
        txt = " ".join(str(item or "").strip().split())
        if txt and txt.casefold() not in seen:
            seen.add(txt.casefold())
            out.append(txt)
    return out

def _scope_token(value: Any) -> str:
    return re.sub(r"[\s./-]+", "_", str(value or "").strip().casefold()).strip("_")

def _glob_match(actual: str, selector: str) -> bool:
    return bool(re.fullmatch(re.escape(selector).replace(r"\*", ".*").replace(r"\?", "."), actual, re.IGNORECASE))

def _platform_selector_matches(actual: str, selector: str) -> bool:
    at, st = _scope_token(actual), _scope_token(selector)
    if not at or not st or st in {"*", "any", "all"}:
        return st in {"*", "any", "all"}
    return _glob_match(at, st) or at.startswith(f"{st}_") or (st in _SUPPORTED_FAMILIES and st in at)

def _model_selector_matches(actual: str, selector: str) -> bool:
    at, st = " ".join(str(actual or "").strip().casefold().split()), " ".join(str(selector or "").strip().casefold().split())
    if not st or st in {"*", "any", "all"}:
        return True
    if not at:
        return False
    if _glob_match(at, st) or ("x" in st and _glob_match(at, st.replace("x", "*"))):
        return True
    return at == st or at.startswith((f"{st}-", f"{st} ")) or (at.startswith(st) and len(at) > len(st) and at[len(st)].isdigit())

def _version_selector_matches(actual: str, selector: str) -> bool:
    at, st = " ".join(str(actual or "").strip().casefold().split()), " ".join(str(selector or "").strip().casefold().split())
    if not st or st in {"*", "any", "all"}:
        return True
    if not at:
        return False
    if _glob_match(at, st):
        return True
    ac, sc = re.sub(r"[^a-z0-9]+", "", at), re.sub(r"[^a-z0-9]+", "", st)
    if sc and sc in ac:
        return True
    if sm := re.search(r"(?:v|version|comware|vrp|ios(?:xe)?|nxos|asa|rgos|junos|fortios|zxros|mypower|conplat|stoneos|sangforos|dcos|smartzone|arubaos)?\s*(\d+)", st):
        maj = sm.group(1)
        if maj in re.findall(r"(?:^|[^a-z0-9])v?(\d+)(?:\.|$|[^0-9])", at) or re.search(rf"(?:^|[^a-z0-9])v?{re.escape(maj)}(?:$|[^0-9])", at):
            ftoks = [t for t in _VERSION_FAMILY_TOKENS if t in st]
            return not ftoks or any(t in at for t in ftoks)
    return False

def variant_matches_device(variant: Mapping[str, Any], device: Mapping[str, Any], module: Mapping[str, Any] | None = None) -> bool:
    plats, mods, vers = _scope_values(variant.get("supported_platforms")), _scope_values(variant.get("supported_models")), _scope_values(variant.get("supported_version_scope"))
    p_vals = [str(v).strip() for k in ("platform_code", "platform", "cli_platform", "platform_key") if str(v := device.get(k) or "").strip()]
    v_vals = [str(v).strip() for k in ("software_version", "version", "os_version", "firmware_version") if str(v := device.get(k) or "").strip()]
    m_val = str(device.get("model") or "").strip()
    if plats and p_vals and not any(_platform_selector_matches(a, s) for a in p_vals for s in plats):
        return False
    if mods and m_val and not any(_model_selector_matches(m_val, s) for s in mods):
        return False
    if vers and v_vals and not any(_version_selector_matches(a, s) for a in (*v_vals, *p_vals) for s in vers):
        return False
    return True

def variant_match_reason(variant: Mapping[str, Any], device: Mapping[str, Any], module: Mapping[str, Any] | None = None) -> str:
    specs = (("supported_platforms", "platform", device.get("platform") or device.get("cli_platform")), ("supported_models", "model", device.get("model")), ("supported_version_scope", "version", device.get("version") or device.get("software_version")))
    parts = [f"{lbl}={str(val or 'unknown')}" for k, lbl, val in specs if _scope_values(variant.get(k))]
    return "variant " + ", ".join(parts) if parts else "variant scope unrestricted"

def build_assignments(devices: Iterable[Mapping[str, Any]], plans: Iterable[Mapping[str, Any]], modules: Iterable[Mapping[str, Any]], variants: Iterable[Mapping[str, Any]], collectors: Iterable[Mapping[str, Any]], *, credential_aliases: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    plan_list = [_row(p) for p in plans]
    mod_map, mod_by_id = _index(modules, "module_key"), _index(modules, "id")
    var_map, var_by_id = _index(variants, "variant_key"), _index(variants, "id")
    col_map = _index(collectors, "id")
    aliases, aliases_provided = dict(credential_aliases or {}), credential_aliases is not None
    result, seen, walk_seen = [], {}, {}
    for dv in devices:
        dev = _row(dv)
        if not is_snmp_collection_enabled(dev):
            continue
        asset_id = str(dev.get("asset_id") or dev.get("id") or "").strip()
        target = str(dev.get("snmp_target_address") or dev.get("ip_address") or dev.get("management_address") or "").strip()
        if not asset_id or not target or (pr := _plan_for_device(dev, plan_list)) is None:
            continue
        plan_id, plan = pr
        entries = plan.get("modules") or plan.get("assignments") or []
        if not isinstance(entries, list):
            raise CompileError(f"collection plan {plan_id} modules must be a list")
        collector_id = str(dev.get("collector_id") or "collector-local")
        if col_map and collector_id not in col_map:
            raise CompileError(f"COLLECTOR_NOT_FOUND: {collector_id}")
        cred_id, exp_alias = str(dev.get("snmp_credential_id") or ""), str(dev.get("auth_alias") or "")
        if cred_id and aliases_provided and not exp_alias and cred_id not in aliases:
            raise CompileError(f"AUTH_NOT_FOUND: asset={asset_id} credential={cred_id}")
        auth_alias = str(exp_alias or aliases.get(cred_id) or (opaque_auth_alias(cred_id) if cred_id else ""))
        if not auth_alias:
            raise CompileError(f"AUTH_NOT_CONFIGURED: asset={asset_id}")
        for ev in entries:
            entry = _row(ev)
            if entry.get("enabled", True) is False or not plan_entry_matches_device(entry, dev):
                continue
            mk, vk = str(entry.get("module") or entry.get("module_key") or "").strip(), str(entry.get("variant") or entry.get("variant_key") or "").strip()
            mod, var = mod_map.get(mk) or mod_by_id.get(mk), var_map.get(vk) or var_by_id.get(vk)
            if not mod:
                raise CompileError(f"MODULE_NOT_FOUND: {mk}")
            if not var:
                raise CompileError(f"MODULE_VARIANT_NOT_FOUND: {vk}")
            if not variant_matches_device(var, dev, mod):
                continue
            if str(var.get("status") or "PUBLISHED").upper() not in {"TESTED", "PUBLISHED"}:
                raise CompileError(f"MODULE_VARIANT_NOT_PUBLISHED: {vk}")
            if str(var.get("module_id") or "") not in {"", str(mod.get("id") or "")}:
                raise CompileError(f"MODULE_VARIANT_MISMATCH: {vk}")
            mv = str(mod.get("vendor") or "").strip()
            if mv and mv.casefold() not in {"generic", "standard", ""} and str(dev.get("snmp_profile_verification_status") or "").casefold() not in {"tested", "published", "verified", "passed", "approved"}:
                continue
            if wfp := str(mod.get("walk_fingerprint") or "").strip():
                if (prev_w := walk_seen.get((asset_id, wfp))) and prev_w != vk:
                    raise CompileError(f"DUPLICATE_WALK: asset={asset_id} fingerprint={wfp}")
                walk_seen[(asset_id, wfp)] = vk
            interval = duration_seconds(entry.get("interval", entry.get("interval_seconds", 60)), field="interval")
            timeout = duration_seconds(entry.get("scrape_timeout", entry.get("scrape_timeout_seconds", SNMP_COLLECTION_TIMEOUT_SECONDS)), field="scrape_timeout")
            if timeout >= interval:
                raise CompileError(f"TIMEOUT_INVALID: scrape_timeout ({timeout}s) must be less than interval ({interval}s)")
            port = _normalize_snmp_port(dev.get("snmp_port"))
            ahash = _hash({"asset_id": asset_id, "target": target, "snmp_port": port, "collector_id": collector_id, "module_variant_id": str(var.get("id") or ""), "auth_alias": auth_alias, "interval_seconds": interval, "scrape_timeout_seconds": timeout, "variant_key": vk})
            key = (asset_id, str(var.get("id") or vk))
            if (ex := seen.get(key)) is not None:
                if ex.assignment_hash != ahash:
                    raise CollectionAssignmentConflict(f"CollectionAssignmentConflict: asset={asset_id} variant={vk} has incompatible interval/timeout/collector/auth")
                continue
            vr = variant_match_reason(var, dev, mod)
            pr_txt = plan_entry_match_reason(entry, dev)
            a = Assignment(
                id=f"assignment-{ahash[:16]}", asset_id=asset_id, hostname=str(dev.get("hostname") or dev.get("name") or "").strip(),
                target=target, snmp_port=port, collector_id=collector_id, module_variant_id=str(var.get("id") or ""),
                module_key=str(mod.get("module_key") or mk), variant_key=vk, credential_id=cred_id, auth_alias=auth_alias,
                interval_seconds=interval, scrape_timeout_seconds=timeout, enabled=True, source_type=str(entry.get("source_type") or "PLAN"),
                source_plan_id=plan_id, tenant_id=str(dev.get("tenant_id") or "").strip() or "tenant-default", site_id=str(dev.get("site_id") or dev.get("site") or ""),
                site_name=str(dev.get("site_name") or dev.get("site") or dev.get("site_id") or "").strip(),
                vendor=str(dev.get("vendor") or mod.get("vendor") or ""), platform=str(dev.get("platform") or mod.get("cli_platform") or ""),
                role=str(dev.get("role") or ""), selection_reason=pr_txt if vr == "variant scope unrestricted" else f"{pr_txt}; {vr}", assignment_hash=ahash,
                device_id=str(dev.get("id") or "").strip(),
            )
            seen[key] = a
            result.append(a)
    return [i.as_dict() for i in result]

def build_assignments_isolated(devices: Iterable[Mapping[str, Any]], plans: Iterable[Mapping[str, Any]], modules: Iterable[Mapping[str, Any]], variants: Iterable[Mapping[str, Any]], collectors: Iterable[Mapping[str, Any]], *, credential_aliases: Mapping[str, str] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    d_rows, p_rows, m_rows, v_rows, c_rows = list(devices), list(plans), list(modules), list(variants), list(collectors)
    def _ident(dv: Any) -> dict[str, str]:
        d = _row(dv)
        return {"asset_id": str(d.get("asset_id") or d.get("id") or ""), "hostname": str(d.get("hostname") or d.get("ip_address") or ""), "device_id": str(d.get("id") or "")}
    def _comp(rows: list[Any]) -> list[dict[str, Any]]:
        return build_assignments(rows, p_rows, m_rows, v_rows, c_rows, credential_aliases=credential_aliases)
    accepted, rejected = [], []
    for dv in d_rows:
        try:
            da = _comp([dv])
        except CompileError as exc:
            rejected.append({**_ident(dv), "error": str(exc)})
            continue
        if errs := validate_assignments(da):
            rejected.append({**_ident(dv), "error": ";".join(errs)})
            continue
        accepted.append(dv)
    if rejected and not accepted:
        raise CompileError("ALL_DEVICES_REJECTED: " + "; ".join(f"{i['asset_id'] or i['hostname']}={i['error']}" for i in rejected[:5]))
    return _comp(accepted), rejected

def render_target_snapshot(assignments: Iterable[Mapping[str, Any]], *, collector_id: str | None = None) -> list[dict[str, Any]]:
    output = []
    for av in assignments:
        a = _row(av)
        if a.get("enabled", True) is False or (collector_id and str(a.get("collector_id")) != collector_id):
            continue
        iv = duration_seconds(60 if a.get("interval_seconds") is None else a["interval_seconds"], field="interval")
        to = duration_seconds(SNMP_COLLECTION_TIMEOUT_SECONDS if a.get("scrape_timeout_seconds") is None else a["scrape_timeout_seconds"], field="scrape_timeout")
        if to >= iv:
            raise CompileError("TIMEOUT_INVALID: scrape timeout must be less than interval")
        target = str(a.get("target") or "").strip()
        auth = str(a.get("auth_alias") or "")
        if not auth.startswith("auth_"):
            raise CompileError("AUTH_ALIAS_INVALID")
        labels = {
            "nexora_asset_id": str(a.get("asset_id") or ""), "nexora_hostname": str(a.get("hostname") or "").strip() or target,
            "nexora_tenant_id": str(a.get("tenant_id") or "").strip() or "tenant-default", "nexora_site_id": str(a.get("site_id") or ""),
            "nexora_site_name": str(a.get("site_name") or a.get("site") or a.get("site_id") or "").strip(),
            "nexora_vendor": str(a.get("vendor") or ""), "nexora_platform": str(a.get("platform") or ""),
            "nexora_role": str(a.get("role") or ""), "nexora_module": str(a.get("variant_key") or ""),
            "nexora_auth": auth, "nexora_scrape_interval": f"{iv}s", "nexora_scrape_timeout": f"{to}s",
        }
        if device_id := str(a.get("device_id") or "").strip():
            labels["nexora_device_id"] = device_id
        output.append({"targets": [_snmp_exporter_target(target, _normalize_snmp_port(a.get("snmp_port")))], "labels": labels})
    return sorted(output, key=lambda i: (i["labels"].get("nexora_asset_id", ""), i["labels"].get("nexora_module", "")))

_AGENTLESS_SNMP_PLATFORMS = frozenset({"esxi", "vmware", "synology", "dsm", "nas", "storage", "nvr", "dvr", "ups", "snmp_hardware"})


def render_server_targets(servers: Iterable[Mapping[str, Any]] = ()) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    linux_map: dict[str, tuple[tuple[int, int, str], dict[str, Any]]] = {}
    win_map: dict[str, tuple[tuple[int, int, str], dict[str, Any]]] = {}
    for sv in servers:
        s = _row(sv)
        ip = str(s.get("management_ip") or s.get("ip_address") or s.get("ip") or "").strip()
        if not ip:
            continue
        plat = str(s.get("platform") or s.get("os") or s.get("os_type") or "").strip().lower()
        if plat in _AGENTLESS_SNMP_PLATFORMS:
            continue
        is_win = "windows" in plat or "win" in plat
        addr = f"{f'[{ip}]' if ':' in ip and not (ip.startswith('[') and ip.endswith(']')) else ip}:{9182 if is_win else 9100}"
        tenant_id, asset_id, site_id = str(s.get("tenant_id") or "tenant-default").strip(), str(s.get("id") or s.get("asset_id") or "").strip(), str(s.get("site_id") or "").strip()
        labels = {"instance": addr, "hostname": str(s.get("hostname") or s.get("name") or ip).strip(), "role": "server", "os": "windows" if is_win else "linux", "site_name": str(s.get("site_name") or s.get("site") or "默认站点").strip()}
        for k, v in (("site_id", site_id), ("tenant_id", tenant_id), ("asset_id", asset_id)):
            if v:
                labels[k] = v
        prio = (1 if str(s.get("status") or "").strip().lower() == "online" else 0, 1 if tenant_id != "tenant-default" else 0, asset_id)
        tmap = win_map if is_win else linux_map
        if (ex := tmap.get(addr)) is not None:
            ex_l = ex[1].get("labels") or {}
            same = bool(asset_id and str(ex_l.get("asset_id") or "").strip() == asset_id)
            if not same and any(ex_l.get(k) and labels.get(k) and ex_l[k] != labels[k] for k in ("tenant_id", "site_id")):
                raise CompileError("SERVER_TARGET_SCOPE_CONFLICT: duplicate address has conflicting scope")
        if ex is None or prio > ex[0]:
            tmap[addr] = (prio, {"targets": [addr], "labels": labels})
    return (
        sorted((i for _, i in linux_map.values()), key=lambda x: (x["labels"].get("hostname", ""), x["targets"][0])),
        sorted((i for _, i in win_map.values()), key=lambda x: (x["labels"].get("hostname", ""), x["targets"][0])),
    )

def validate_assignments(assignments: Iterable[Mapping[str, Any]]) -> list[str]:
    errors, seen = [], {}
    for av in assignments:
        a = _row(av)
        aid, vid = str(a.get("asset_id") or ""), str(a.get("module_variant_id") or a.get("variant_key") or "")
        if not aid or not vid:
            errors.append("ASSIGNMENT_IDENTITY_MISSING")
            continue
        if not str(a.get("auth_alias") or ""):
            errors.append(f"AUTH_NOT_CONFIGURED:{aid}")
        try:
            if duration_seconds(a.get("scrape_timeout_seconds", 0), field="scrape_timeout") >= duration_seconds(a.get("interval_seconds", 0), field="interval"):
                errors.append(f"TIMEOUT_INVALID:{aid}:{vid}")
        except CompileError as exc:
            errors.append(str(exc))
        key = (aid, vid)
        sig = lambda x: _hash({k: x.get(k) for k in ("collector_id", "auth_alias", "interval_seconds", "scrape_timeout_seconds")})
        if key in seen and sig(a) != sig(seen[key]):
            errors.append(f"CollectionAssignmentConflict:{aid}:{vid}")
        seen[key] = a
    return sorted(set(errors))

def _profile_metric_relabel_configs(interface_profiles: Iterable[Mapping[str, Any]] = ()) -> list[dict[str, Any]]:
    import math
    default_profile = ("unclassified", "60", "75", "90")
    defaults = [{"source_labels": ["__name__"], "regex": "^ifName$", "target_label": lbl, "replacement": val, "action": "replace"} for lbl, val in zip(("interface_role", "utilization_warn_pct", "utilization_high_pct", "utilization_critical_pct"), default_profile)]
    def _parse_pct(raw: Any, fallback: str) -> str:
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            return fallback
        if isinstance(raw, bool):
            raise ValueError("boolean threshold invalid")
        val = float(raw)
        if not math.isfinite(val):
            raise ValueError("non-finite threshold invalid")
        return f"{val:g}"
    by_id: dict[tuple[str, str, int], set[tuple[str, str, str, str]]] = {}
    for v in interface_profiles:
        p = _row(v)
        tid = str(p.get("tenant_id") or "").strip() or "tenant-default"
        aid, idx_v = str(p.get("asset_id") or "").strip(), p.get("if_index")
        if isinstance(idx_v, bool):
            continue
        if isinstance(idx_v, int) or (isinstance(idx_v, float) and idx_v.is_integer()):
            idx = int(idx_v)
        elif isinstance(idx_v, str) and re.fullmatch(r"\+?\d+", idx_v.strip()):
            idx = int(idx_v.strip())
        else:
            continue
        if idx <= 0 or not aid or ";" in tid or ";" in aid:
            continue
        role = str(p.get("interface_role") or "unclassified").strip().lower() or "unclassified"
        try:
            w = _parse_pct(p.get("utilization_warn_pct", 60), "60")
            h = _parse_pct(p.get("utilization_high_pct", 75), "75")
            c = _parse_pct(p.get("utilization_critical_pct", 90), "90")
        except (TypeError, ValueError):
            continue
        by_id.setdefault((tid, aid, idx), set()).add((role, w, h, c))
    grouped: dict[tuple[str, str, str, str], list[tuple[str, str, int]]] = {}
    for ident, profs in by_id.items():
        # Conflict detection runs BEFORE skipping default_profile so a key with
        # both default and custom values still stays un-overridden.
        if len(profs) != 1:
            continue
        profile = next(iter(profs))
        if profile == default_profile:
            continue
        grouped.setdefault(profile, []).append(ident)
    rules: list[dict[str, Any]] = []
    for (role, w, h, c), idents in sorted(grouped.items()):
        alts = [f"ifName;{re.escape(t)};{re.escape(a)};{i}" for t, a, i in sorted(set(idents))]
        for off in range(0, len(alts), 128):
            rx = "^(?:" + "|".join(alts[off:off + 128]) + ")$"
            rules.extend({"source_labels": ["__name__", "tenant_id", "asset_id", "ifIndex"], "separator": ";", "regex": rx, "target_label": lbl, "replacement": rep, "action": "replace"} for lbl, rep in (("interface_role", role), ("utilization_warn_pct", w), ("utilization_high_pct", h), ("utilization_critical_pct", c)))
    return defaults + rules

def render_vmagent_config(snapshot_path: str = "/etc/nexora-collector/runtime/vmagent/targets/snmp_targets.yml", interface_profiles: Iterable[Mapping[str, Any]] = (), collector_id: str | None = None) -> dict[str, Any]:
    relabels = [
        *({"source_labels": [s], "target_label": d} for s, d in (
            ("__address__", "__param_target"), ("nexora_module", "__param_module"), ("nexora_auth", "__param_auth"),
            ("nexora_scrape_interval", "__scrape_interval__"), ("nexora_scrape_timeout", "__scrape_timeout__"),
            ("__param_target", "instance"), ("nexora_asset_id", "asset_id"), ("nexora_device_id", "device_id"), ("nexora_hostname", "hostname"),
            ("nexora_tenant_id", "tenant_id"), ("nexora_site_id", "site_id"), ("nexora_site_name", "site_name"),
            ("nexora_vendor", "vendor"), ("nexora_platform", "platform"), ("nexora_role", "role"), ("nexora_module", "snmp_module"),
        )),
        {"action": "labeldrop", "regex": "nexora_auth|nexora_.*"},
        {"target_label": "__address__", "replacement": "snmp-exporter:9116"},
    ]
    linux_job: dict[str, Any] = {
        "job_name": "linux_servers",
        "scrape_interval": "15s",
        "scrape_timeout": "10s",
        "metrics_path": "/metrics",
        "file_sd_configs": [{"files": ["/etc/nexora-collector/runtime/vmagent/targets/*linux*.yml", "/etc/nexora-collector/runtime/vmagent/targets/*server*.yml"]}],
    }
    if collector_id == "collector-local":
        node_exporter_port = str(os.getenv("NODE_EXPORTER_PORT", "19100")).strip() or "19100"
        linux_job["static_configs"] = [
            {
                "targets": [f"host.docker.internal:{node_exporter_port}"],
                "labels": {
                    "hostname": "nexora-host",
                    "site_name": "本机平台",
                    "role": "server",
                    "os": "linux",
                    "asset_id": "nexora-local-host",
                },
            }
        ]
    scrape_configs: list[dict[str, Any]] = [
        {"job_name": "network_snmp", "scrape_timeout": f"{SNMP_COLLECTION_TIMEOUT_SECONDS}s", "file_sd_configs": [{"files": [snapshot_path]}], "metrics_path": "/snmp", "relabel_configs": relabels, "metric_relabel_configs": _profile_metric_relabel_configs(interface_profiles)},
        linux_job,
        {"job_name": "windows_servers", "scrape_interval": "15s", "scrape_timeout": "10s", "metrics_path": "/metrics", "file_sd_configs": [{"files": ["/etc/nexora-collector/runtime/vmagent/targets/*windows*.yml"]}]},
    ]
    if collector_id == "collector-local":
        for job, tgt in (("platform_api", "netops:8003"), ("platform_hardware_inventory", "netops:8003"), ("platform_victoriametrics", "victoriametrics:8428"), ("platform_vmagent", "vmagent:8429"), ("platform_snmp_exporter", "snmp-exporter:9116"), ("platform_grafana", "grafana:3000"), ("platform_cadvisor", "cadvisor:8080"), ("platform_postgres_exporter", "postgres-exporter:9187")):
            is_hw = job == "platform_hardware_inventory"
            scrape_configs.append({
                "job_name": job, "scrape_interval": "60s" if is_hw else "30s", "scrape_timeout": "30s" if is_hw else "10s",
                **({"max_scrape_size": "67108864"} if is_hw else {}),
                "metrics_path": "/grafana/metrics" if job == "platform_grafana" else ("/hardware-metrics" if is_hw else "/metrics"),
                "static_configs": [{"targets": [tgt]}],
            })
    return {"global": {"scrape_interval": "60s", "scrape_timeout": "30s"}, "scrape_configs": scrape_configs}

def _normalize_snmpv3_proto(value: Any, default: str, mapping: Mapping[str, str], label: str, alias: str) -> str:
    raw = str(value or default).strip()
    mapped = mapping.get(re.sub(r"[^a-z0-9]+", "", raw.lower()))
    if not mapped:
        raise CompileError(f"AUTH_INVALID: {alias} has unsupported SNMPv3 {label} {raw!r}")
    return mapped

def render_auth_aliases(credentials: Iterable[Mapping[str, Any]], aliases: Mapping[str, str] | None = None) -> dict[str, Any]:
    output, aliases = {}, dict(aliases or {})
    for cv in credentials:
        c = _row(cv)
        cid = str(c.get("id") or "")
        if not cid:
            continue
        alias = str(aliases.get(cid) or opaque_auth_alias(cid))
        if not alias.startswith("auth_"):
            raise CompileError("AUTH_ALIAS_INVALID")
        if str(c.get("credential_type") or "snmpv2").lower() in {"snmpv3", "snmp_v3"}:
            sl_raw = str(c.get("security_level") or "authPriv").strip()
            sl, user = sl_raw.lower(), c.get("username") or ""
            if not user or sl not in {"noauthnopriv", "authnopriv", "authpriv"}:
                raise CompileError(f"AUTH_INVALID: {alias} has an invalid SNMPv3 security level or username")
            auth: dict[str, Any] = {
                "version": 3, "username": user, "security_level": sl_raw,
                "auth_protocol": _normalize_snmpv3_proto(c.get("auth_protocol"), "SHA", _SNMPV3_AUTH_PROTOCOL_MAP, "auth_protocol", alias),
                "password": c.get("password") or c.get("decrypted_password") or "",
                "priv_protocol": _normalize_snmpv3_proto(c.get("priv_protocol"), "AES", _SNMPV3_PRIV_PROTOCOL_MAP, "priv_protocol", alias),
                "priv_password": c.get("priv_password") or "", "context_name": c.get("context_name") or "",
            }
            if sl != "noauthnopriv" and not auth["password"]:
                raise CompileError(f"AUTH_INVALID: {alias} requires an SNMPv3 auth password")
            if sl == "authpriv" and not auth["priv_password"]:
                raise CompileError(f"AUTH_INVALID: {alias} requires an SNMPv3 privacy password")
        else:
            auth = {"version": 2, "community": c.get("community") or c.get("snmp_community") or ""}
            if not auth["community"]:
                raise CompileError(f"AUTH_INVALID: {alias} requires an SNMPv2c community")
        output[alias] = auth
    return {"auths": output}

def compile_artifact(assignments: Iterable[Mapping[str, Any]], *, collector_id: str, config_version: int, credentials: Iterable[Mapping[str, Any]] = (), modules: Iterable[Mapping[str, Any]] = (), variants: Iterable[Mapping[str, Any]] = (), servers: Iterable[Mapping[str, Any]] = (), interface_profiles: Iterable[Mapping[str, Any]] = (), output_root: str | Path | None = None, use_version_subdir: bool = False, compiler_version: str = _COMPILER_VERSION) -> dict[str, Any]:
    cands = [a for a in assignments if str(a.get("collector_id")) == collector_id and a.get("enabled", True) is not False]
    cred_rows, mod_rows, var_rows = list(credentials), list(modules), list(variants)
    selected = [a for a in cands if str(_row(a).get("variant_key") or "") in _BASELINE_EXPORTER_VARIANTS]
    excluded = [a for a in cands if str(_row(a).get("variant_key") or "") not in _BASELINE_EXPORTER_VARIANTS]
    snapshot = render_target_snapshot(selected, collector_id=collector_id)
    exp_mods = render_exporter_modules(selected, modules=mod_rows, variants=var_rows)
    a_aliases = {str(a.get("credential_id") or ""): str(a.get("auth_alias") or "") for a in selected if a.get("credential_id") and a.get("auth_alias")}
    sel_cids = {str(a.get("credential_id") or "") for a in selected}
    auth_payload = render_auth_aliases([r for r in cred_rows if str(r.get("id") or "") in sel_cids], a_aliases)
    missing = sorted(al for al in {str(a.get("auth_alias") or "") for a in selected} if al and al not in (auth_payload.get("auths") or {}))
    if missing:
        raise CompileError(f"AUTH_NOT_FOUND: missing collector auth artifact for {','.join(missing)}")
    v_idx = {str(k): r for v in var_rows for r in (_row(v),) for k in (r.get("variant_key"), r.get("id")) if k}
    mod_manifest = []
    for vk, cfg in sorted(exp_mods.items()):
        var = _BASELINE_EXPORTER_VARIANTS.get(vk) or v_idx.get(vk) or {}
        try:
            ncfg = _parse_variant_oid_config(var.get("oid_config") or var.get("oid_config_json") or {})
        except CompileError:
            ncfg = cfg
        mod_manifest.append({"variant_key": vk, "supported_platforms": _scope_values(var.get("supported_platforms")), "supported_models": _scope_values(var.get("supported_models")), "supported_version_scope": _scope_values(var.get("supported_version_scope")), "mib_bundle_id": str(var.get("mib_bundle_id") or ""), "generator_version": str(var.get("generator_version") or compiler_version), "generator_config_hash": str(var.get("generator_config_hash") or _hash(ncfg)), "walk_count": len(cfg.get("walk") or []), "get_count": len(cfg.get("get") or []), "metric_count": len(cfg.get("metrics") or [])})
    linux_t, win_t = render_server_targets(servers)
    manifest: dict[str, Any] = {
        "schema_version": "1.0", "collector_id": collector_id, "config_version": int(config_version),
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "assignment_count": len(selected), "module_count": len({str(a.get("variant_key")) for a in selected}),
        "excluded_nonbaseline_assignment_count": len(excluded),
        "excluded_nonbaseline_variant_keys": sorted({str(_row(a).get("variant_key") or "unknown") for a in excluded}),
        "auth_alias_count": len(auth_payload.get("auths") or {}), "server_target_count": len(linux_t) + len(win_t),
        "modules": mod_manifest, "compiler_version": compiler_version,
    }
    _dump = lambda obj: yaml.safe_dump(obj, allow_unicode=True, sort_keys=False)
    ifname_variants = {
        vk for vk, cfg in exp_mods.items()
        if any(isinstance(m, Mapping) and m.get("name") == "ifName" for m in (cfg.get("metrics") or ()))
    }
    ifname_keys = {
        (str(_row(a).get("tenant_id") or "").strip() or "tenant-default", str(_row(a).get("asset_id") or "").strip())
        for a in selected
        if str(_row(a).get("variant_key") or "") in ifname_variants
    }
    scoped_profiles = [
        p for p in interface_profiles
        if (str(_row(p).get("tenant_id") or "").strip() or "tenant-default", str(_row(p).get("asset_id") or "").strip()) in ifname_keys
    ] if ifname_keys else []
    snmp_yml_auths = (auth_payload.get("auths") or {}) or {
        "bootstrap_disabled_v2": {
            "version": 2,
            "community": "__nexora_bootstrap_disabled__",
        }
    }
    snmp_yml_modules = exp_mods or {
        "_nexora_bootstrap": {
            "get": ["1.3.6.1.2.1.1.3.0"],
            "metrics": [
                {
                    "name": "sysUpTime",
                    "oid": "1.3.6.1.2.1.1.3.0",
                    "type": "gauge",
                    "help": "Bootstrap placeholder module for snmp_exporter startup validation (never scraped).",
                }
            ],
        }
    }
    files = {
        "vmagent/scrape.yml": _dump(render_vmagent_config(interface_profiles=scoped_profiles, collector_id=collector_id)),
        "vmagent/targets/snmp_targets.yml": _dump(snapshot),
        "vmagent/targets/linux_targets.yml": _dump(linux_t),
        "vmagent/targets/windows_targets.yml": _dump(win_t),
        "snmp_exporter/modules/modules.yml": _dump({"modules": exp_mods}),
        "snmp_exporter/auth/auth.yml": _dump(auth_payload),
        "snmp_exporter/snmp.yml": _dump({"auths": snmp_yml_auths, "modules": snmp_yml_modules}),
        **{f"snmp_exporter/modules/{vk}.yml": _dump({"modules": {vk: cfg}}) for vk, cfg in exp_mods.items()},
    }
    files["checksums.sha256"] = "\n".join(f"{hashlib.sha256(c.encode('utf-8')).hexdigest()}  {n}" for n, c in sorted(files.items())) + "\n"
    manifest["checksum"] = hashlib.sha256(files["checksums.sha256"].encode("utf-8")).hexdigest()
    files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    artifact_path = None
    if output_root is not None:
        root = Path(output_root) / ("versions" if use_version_subdir else "") / (f"{int(config_version):08d}" if use_version_subdir else f"artifact-v{int(config_version):08d}")
        root.parent.mkdir(parents=True, exist_ok=True)
        temp = root.with_name(f".{root.name}.tmp-{uuid.uuid4().hex[:10]}")
        try:
            for name, content in files.items():
                dest = temp / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(content, encoding="utf-8")
                if name.endswith(("auth.yml", "snmp.yml")):
                    try:
                        dest.chmod(0o600)
                    except OSError:
                        pass
            if root.exists():
                shutil.rmtree(root)
            temp.replace(root)
        except Exception:
            if temp.exists():
                shutil.rmtree(temp, ignore_errors=True)
            raise
        artifact_path = str(root)
    return {"manifest": manifest, "files": files, "artifact_path": artifact_path, "snapshot": snapshot}

def validate_artifact(artifact: Mapping[str, Any] | str | Path) -> dict[str, Any]:
    if isinstance(artifact, (str, Path)):
        root = Path(artifact)
        if not root.is_dir():
            raise CompileError("ARTIFACT_NOT_FOUND")
        files = {str(p.relative_to(root)).replace("\\", "/"): p.read_text(encoding="utf-8") for p in root.rglob("*") if p.is_file()}
    else:
        files = {str(n): str(c) for n, c in dict(artifact.get("files") or {}).items()}
    try:
        manifest = json.loads(files.get("manifest.json", "{}"))
    except (TypeError, ValueError) as exc:
        raise CompileError("MANIFEST_INVALID") from exc
    if not isinstance(manifest, dict) or manifest.get("schema_version") != "1.0":
        raise CompileError("MANIFEST_SCHEMA_INVALID")
    if "modules" in manifest and not isinstance(manifest.get("modules"), list):
        raise CompileError("MANIFEST_MODULES_INVALID")
    cs_txt = files.get("checksums.sha256", "")
    if not cs_txt.strip():
        raise CompileError("CHECKSUMS_MISSING")
    if (mc := str(manifest.get("checksum") or "")) and mc != hashlib.sha256(cs_txt.encode("utf-8")).hexdigest():
        raise CompileError("MANIFEST_CHECKSUM_MISMATCH")
    checked = 0
    for line in cs_txt.splitlines():
        if "  " not in line:
            raise CompileError("CHECKSUMS_INVALID")
        exp, name = line.split("  ", 1)
        if (content := files.get(name)) is None or hashlib.sha256(content.encode("utf-8")).hexdigest() != exp:
            raise CompileError(f"CHECKSUM_MISMATCH:{name}")
        checked += 1
    for req in ("vmagent/scrape.yml", "vmagent/targets/snmp_targets.yml", "snmp_exporter/auth/auth.yml", "snmp_exporter/snmp.yml"):
        if req not in files:
            raise CompileError(f"ARTIFACT_FILE_MISSING:{req}")
    try:
        yaml.safe_load(files["vmagent/scrape.yml"])
        targets = yaml.safe_load(files["vmagent/targets/snmp_targets.yml"])
        yaml.safe_load(files["snmp_exporter/auth/auth.yml"])
        exp_cfg = yaml.safe_load(files["snmp_exporter/snmp.yml"])
    except yaml.YAMLError as exc:
        raise CompileError("ARTIFACT_YAML_INVALID") from exc
    if not isinstance(targets, list):
        raise CompileError("TARGET_SNAPSHOT_INVALID")
    if not isinstance(exp_cfg, Mapping) or not isinstance(exp_cfg.get("modules") or {}, Mapping) or not isinstance(exp_cfg.get("auths") or {}, Mapping):
        raise CompileError("EXPORTER_CONFIG_INVALID")
    exp_mods, exp_auths = exp_cfg.get("modules") or {}, exp_cfg.get("auths") or {}
    for tg in targets:
        if not isinstance(tg, Mapping):
            raise CompileError("TARGET_GROUP_INVALID")
        labels = tg.get("labels") or {}
        if not isinstance(labels, Mapping):
            raise CompileError("TARGET_LABELS_INVALID")
        mn, an = str(labels.get("nexora_module") or ""), str(labels.get("nexora_auth") or "")
        if not mn or mn not in exp_mods:
            raise CompileError(f"TARGET_MODULE_NOT_FOUND:{mn or 'missing'}")
        if not an or an not in exp_auths:
            raise CompileError(f"TARGET_AUTH_NOT_FOUND:{an or 'missing'}")
    return {"valid": True, "checked_files": checked, "manifest": manifest}

class AuthAliasRenderer:
    def __init__(self, aliases: Mapping[str, str] | None = None):
        self.aliases = dict(aliases or {})
    def alias_for(self, credential_id: str) -> str:
        cid = str(credential_id or "")
        if not cid:
            return ""
        alias = str(self.aliases.get(cid) or opaque_auth_alias(cid))
        if not alias.startswith("auth_"):
            raise CompileError("AUTH_ALIAS_INVALID")
        self.aliases[cid] = alias
        return alias
    def render(self, credentials: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
        return render_auth_aliases(credentials, self.aliases)

class ConfigCompiler:
    def __init__(self, *, compiler_version: str = _COMPILER_VERSION):
        self.compiler_version = compiler_version
    def assignments(self, devices, plans, modules, variants, collectors, *, credential_aliases=None):
        return build_assignments(devices, plans, modules, variants, collectors, credential_aliases=credential_aliases)
    def artifact(self, assignments, *, collector_id: str, config_version: int, credentials=(), modules=(), variants=(), output_root=None):
        return compile_artifact(assignments, collector_id=collector_id, config_version=config_version, credentials=credentials, modules=modules, variants=variants, output_root=output_root, compiler_version=self.compiler_version)
