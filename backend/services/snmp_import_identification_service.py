"""SNMP identity detection performed after asset import."""
from __future__ import annotations
import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Mapping
from core.crypto import decrypt_credential
from database import get_db_connection
from services.config_vendor_platform_service import ( VENDOR_PLATFORM_CATALOG,  canonical_vendor,  validate_vendor_platform,)
from services.librenms_rule_service import ( IdentityProbeIndexRequired,  ensure_rules_available,  identity_snmp_probe_plan,  resolve_rule,)
from services.snmp_discovery_service import ( _resolve_live_librenms_rule,  normalize_model_name,  resolve_snmp_vendor_identity,)
logger = logging.getLogger(__name__)
LIVE_RULE_PROBE_BUDGET_SECONDS = 8.0
IDENTITY_OIDS = {
    "sys_object_id": "1.3.6.1.2.1.1.2.0",
    "sys_descr": "1.3.6.1.2.1.1.1.0",
    "sys_name": "1.3.6.1.2.1.1.5.0",
    "sys_contact": "1.3.6.1.2.1.1.4.0",
    "sys_location": "1.3.6.1.2.1.1.6.0",
}
_SNMPV3_AUTH_METHODS = {
    "md5": "md5",
    "sha": "sha1",
    "sha1": "sha1",
    "sha-1": "sha1",
    "sha224": "sha224",
    "sha-224": "sha224",
    "sha256": "sha256",
    "sha-256": "sha256",
    "sha384": "sha384",
    "sha-384": "sha384",
    "sha512": "sha512",
    "sha-512": "sha512",
}
_SNMPV3_PRIV_METHODS = {
    "aes": "aes",
    "aes128": "aes",
    "aes-128": "aes",
    "aes192": "aes192",
    "aes-192": "aes192",
    "aes256": "aes256",
    "aes-256": "aes256",
    "aes192c": "aes192c",
    "aes-192c": "aes192c",
    "aes-192-c": "aes192c",
    "aes256c": "aes256c",
    "aes-256c": "aes256c",
    "aes-256-c": "aes256c",
    "des": "des",
}
_PLATFORM_FAMILY_ALIASES = {
    "huawei": {
        "huawei": "huawei_vrp",
        "vrp": "huawei_vrp",
        "yunshan": "huawei_yunshan",
        "huawei_yunshan": "huawei_yunshan",
        "smartax": "huawei_smartax",
        "usg": "huawei_usg",
    },
    "h3c": {"h3c": "h3c_comware", "comware": "h3c_comware", "hp": "h3c_comware"},
    "cisco": {
        "cisco": "cisco_ios",
        "ios": "cisco_ios",
        "iosxe": "cisco_iosxe",
        "ios_xe": "cisco_iosxe",
        "iosxr": "cisco_iosxr",
        "ios_xr": "cisco_iosxr",
        "nxos": "cisco_nxos",
        "nexus": "cisco_nxos",
        "asa": "cisco_asa",
    },
    "arista": {"arista": "arista_eos", "eos": "arista_eos"},
    "juniper": {"juniper": "juniper_junos", "junos": "juniper_junos"},
    "ruijie": {"ruijie": "ruijie_rgos", "rgos": "ruijie_rgos"},
    "zte": {"zte": "zte_zxros", "zxros": "zte_zxros"},
    "palo alto": {"paloalto": "paloalto_panos", "panos": "paloalto_panos"},
}

def _canonical_detected_platform(vendor: str, platform: Any) -> str:
    """Translate common LibreNMS OS-family values to Nexora platform keys."""
    vendor_name = canonical_vendor(vendor)
    raw = str(platform or "").strip().casefold().replace("-", "_").replace(" ", "_")
    aliases = _PLATFORM_FAMILY_ALIASES.get(vendor_name.casefold(), {})
    candidate = aliases.get(raw, raw)
    allowed = VENDOR_PLATFORM_CATALOG.get(vendor_name, ())
    if candidate in allowed:
        return candidate
    if raw:
        # LibreNMS may store a vendor's generic OS key instead of the CLI
        # dialect. Use the first registered platform only for these known
        # generic keys; never invent a platform for an unrelated vendor.
        generic = aliases.get(raw)
        if generic in allowed:
            return generic
    try:
        _canonical, default_platform = validate_vendor_platform(vendor_name, "")
        return default_platform
    except ValueError:
        return raw

_SYSDESCR_BANNER_HINTS = (
    "software", "version", "vrp", "comware", "copyright", "release", "ios",
    "linux", "windows", "routing platform", "huawei technologies", "cisco",
)
_HUAWEI_VRP_MODEL_RE = re.compile(r"^(?:Huawei\s+)?([A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+)$")
_H3C_COMWARE_MODEL_RE = re.compile(
    r"^(?:H3C\s+)?((?:SecPath\s+[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9+]+)*)|(?:[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9+]+)*\+?))$",
    re.IGNORECASE,
)
_H3C_VERSION_ONLY_RE = re.compile(r"^(?:V\d[\d.]*|R\d[\d.P]*|ESS\d[\d.]*|SP\d+)$", re.IGNORECASE)


def _is_sysdescr_banner(value: str) -> bool:
    """Return True unless the sysDescr line is a clean single-token hardware model."""
    text = str(value or "").strip()
    if not text:
        return False
    lowered = text.casefold()
    if any(hint in lowered for hint in _SYSDESCR_BANNER_HINTS):
        return True
    if any(ch in text for ch in (",", "(", ")", ";")):
        return True
    match = _HUAWEI_VRP_MODEL_RE.fullmatch(text)
    if match and any(ch.isdigit() for ch in match.group(1)):
        return False
    return True


def _extract_huawei_vrp_first_line_model(vendor: str, sys_descr: str) -> str:
    """Safely extract Huawei VRP 5.x/8.x first-line model (e.g. S6720-30C-EI-24S-AC)."""
    if str(vendor or "").strip().casefold() != "huawei":
        return ""
    lines = [line.strip() for line in str(sys_descr or "").replace("\r\n", "\n").split("\n") if line.strip()]
    if len(lines) < 2:
        return ""
    rest = "\n".join(lines[1:]).casefold()
    if "huawei versatile routing platform" not in rest and "vrp (r) software" not in rest:
        return ""
    first_line = lines[0]
    if _is_sysdescr_banner(first_line):
        return ""
    match = _HUAWEI_VRP_MODEL_RE.fullmatch(first_line)
    if not match or not any(ch.isdigit() for ch in match.group(1)):
        return ""
    return normalize_model_name(vendor, match.group(1))


def _extract_h3c_comware_model(vendor: str, sys_descr: str) -> str:
    """Safely extract standalone model line from H3C Comware sysDescr (e.g. 'H3C S5130S-52S-EI')."""
    if str(vendor or "").strip().casefold() not in {"h3c", "hp", "hpe"}:
        return ""
    lines = [line.strip() for line in str(sys_descr or "").replace("\r\n", "\n").split("\n") if line.strip()]
    if len(lines) < 2:
        return ""
    full_lower = "\n".join(lines).casefold()
    if "comware" not in full_lower:
        return ""
    candidates: set[str] = set()
    for line in lines:
        lowered_line = line.casefold()
        if any(hint in lowered_line for hint in _SYSDESCR_BANNER_HINTS):
            continue
        if any(ch in line for ch in (",", "(", ")", ";")):
            continue
        match = _H3C_COMWARE_MODEL_RE.fullmatch(line)
        if not match:
            continue
        token = match.group(1).strip()
        has_explicit_prefix = bool(re.match(r"^(?:H3C|SecPath)\s+", line, re.IGNORECASE))
        if not has_explicit_prefix and "-" not in token:
            continue
        if _H3C_VERSION_ONLY_RE.fullmatch(token) or not any(ch.isdigit() for ch in token):
            continue
        candidates.add(normalize_model_name(vendor, token))
    return next(iter(candidates)) if len(candidates) == 1 else ""


def _select_import_model(
    *,
    declared_model: str,
    current_asset_model: str,
    current_device_model: str,
    chassis_model: str,
    observed_sysdescr_model: str = "",
    vendor: str = "",
) -> str:
    """Keep confirmed model values; never promote an OS banner sysDescr line to hardware model."""
    declared = normalize_model_name(vendor, declared_model)
    asset_model = normalize_model_name(vendor, current_asset_model)
    device_model = normalize_model_name(vendor, current_device_model)
    chassis = normalize_model_name(vendor, chassis_model)
    legacy_description = (
        normalize_model_name(vendor, observed_sysdescr_model).casefold()
        if _is_sysdescr_banner(observed_sysdescr_model)
        else ""
    )
    if declared and declared.casefold() != legacy_description:
        return declared
    for candidate in (asset_model, device_model):
        if candidate and candidate.casefold() != legacy_description:
            return candidate
    return chassis if chassis and chassis.casefold() != legacy_description else ""

def _persist_import_identity_discovery(
    conn: Any,
    *,
    device_id: str,
    vendor: str,
    platform: str,
    model: str,
    software_version: str,
    sys_object_id: str,
    sys_descr: str,
    sys_name: str,
    identity_source: str,
    identity_reason: str,
    model_source: str,
    identity_differences: list[dict[str, str]] | None = None,
) -> None:
    """Keep secret-free identity evidence; observed_at tracks the last non-empty raw identity."""
    updated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    observed_at = updated_at if any( str(value or "").strip() for value in (sys_object_id, sys_descr, sys_name)) else None
    identity_json = json.dumps(
        {
            "identity_source": identity_source,
            "identity_reason": identity_reason,
            "hardware_model_source": model_source or "unknown",
            # Review #34: operator values that were kept although SNMP saw otherwise.
            "differences": list(identity_differences or []),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    conn.execute(
        """
        INSERT INTO snmp_device_discoveries (
            device_id, vendor, platform, model, software_version, sys_object_id,
            sys_descr, sys_name, status, reason, identity_json, observed_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'identified', ?, ?, ?, ?)
        ON CONFLICT (device_id) DO UPDATE SET
            vendor = EXCLUDED.vendor,
            platform = EXCLUDED.platform,
            model = EXCLUDED.model,
            software_version = CASE WHEN BTRIM(EXCLUDED.software_version) <> ''
                                    THEN EXCLUDED.software_version
                                    ELSE snmp_device_discoveries.software_version END,
            sys_object_id = CASE WHEN BTRIM(EXCLUDED.sys_object_id) <> ''
                                 THEN EXCLUDED.sys_object_id
                                 ELSE snmp_device_discoveries.sys_object_id END,
            sys_descr = CASE WHEN BTRIM(EXCLUDED.sys_descr) <> ''
                             THEN EXCLUDED.sys_descr
                             ELSE snmp_device_discoveries.sys_descr END,
            sys_name = CASE WHEN BTRIM(EXCLUDED.sys_name) <> ''
                            THEN EXCLUDED.sys_name
                            ELSE snmp_device_discoveries.sys_name END,
            status = CASE WHEN EXCLUDED.observed_at IS NOT NULL
                          THEN EXCLUDED.status ELSE snmp_device_discoveries.status END,
            reason = CASE WHEN EXCLUDED.observed_at IS NOT NULL
                          THEN EXCLUDED.reason ELSE snmp_device_discoveries.reason END,
            identity_json = CASE WHEN EXCLUDED.observed_at IS NOT NULL
                                 THEN EXCLUDED.identity_json ELSE snmp_device_discoveries.identity_json END,
            observed_at = COALESCE(EXCLUDED.observed_at, snmp_device_discoveries.observed_at),
            updated_at = EXCLUDED.updated_at
        """,
        ( device_id,  vendor,  platform,  model,  software_version,  sys_object_id,  sys_descr,  sys_name,  identity_reason,  identity_json,  observed_at,  updated_at,),
    )

def _probe_settings_from_collector(device: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """Map ``resolve_collector_credentials`` output to the probe settings shape."""
    from services.vault_service import resolve_collector_credentials
    try:
        snmp = (resolve_collector_credentials(dict(device)) or {}).get("snmp") or {}
    except Exception as exc:
        logger.warning("Vault SNMP credential lookup failed for import probe (%s)", type(exc).__name__)
        return None, "credential_missing"
    port = int(snmp.get("port") or device.get("snmp_port") or 161)
    server = str(snmp.get("server") or device.get("snmp_server") or "").strip()
    version = str(snmp.get("version") or "2c").strip().casefold()
    if version == "3":
        if snmp.get("configuration_error"):
            return None, "credential_incomplete"
        level = str(snmp.get("security_level") or "authPriv").strip().casefold()
        auth_method = _SNMPV3_AUTH_METHODS.get(str(snmp.get("auth_protocol") or "SHA").strip().casefold())
        priv_method = _SNMPV3_PRIV_METHODS.get(str(snmp.get("priv_protocol") or "AES").strip().casefold())
        if level != "noauthnopriv" and not auth_method:
            return None, "snmpv3_auth_unsupported"
        if level == "authpriv" and not priv_method:
            return None, "snmpv3_priv_unsupported"
        return {
            "version": "3",
            "username": str(snmp.get("username") or ""),
            "auth_password": str(snmp.get("auth_password") or ""),
            "auth_method": auth_method if level != "noauthnopriv" else "",
            "priv_password": str(snmp.get("priv_password") or ""),
            "priv_method": priv_method if level == "authpriv" else "",
            "context_name": str(snmp.get("context_name") or ""),
            "security_level": level,
            "server": server,
            "port": port,
        }, ""
    community = str(snmp.get("community") or "")
    if not community:
        return None, "missing_credentials"
    return {"version": "2c", "community": community, "server": server, "port": port}, ""

def _resolve_probe_settings( conn: Any,  device: Mapping[str, Any],  configured: bool,) -> tuple[dict[str, Any] | None, str]:
    """Load decrypted probe credentials only for the duration of the probe."""
    if str(device.get("credential_source") or "local").strip().casefold() == "vault":
        # Review #27: Vault-backed devices use the same resolver as background
        # collection; the local credentials table does not hold their secrets.
        return _probe_settings_from_collector(device)
    if not configured:
        return None, "missing_credentials"
    credential_id = str(device.get("snmp_credential_id") or "").strip()
    credential = None
    if credential_id:
        row = conn.execute("SELECT * FROM credentials WHERE id = ?", (credential_id,)).fetchone()
        if row:
            credential = dict(row)
        else:
            return None, "credential_missing"
    port = int(device.get("snmp_port") or 161)
    if credential:
        credential_type = str(credential.get("credential_type") or "").strip().casefold()
        if credential_type == "snmpv2":
            community = decrypt_credential(credential.get("snmp_community") or "") or ""
            if not community:
                return None, "credential_incomplete"
            return { "version": "2c",  "community": community,  "server": str(credential.get("snmp_server") or device.get("snmp_server") or "").strip(),  "port": port,}, ""
        if credential_type == "snmpv3":
            username = str(credential.get("username") or "").strip()
            level = str(credential.get("snmp_security_level") or "authPriv").strip().casefold()
            auth_method = _SNMPV3_AUTH_METHODS.get( str(credential.get("snmp_auth_protocol") or "SHA").strip().casefold())
            priv_method = _SNMPV3_PRIV_METHODS.get( str(credential.get("snmp_priv_protocol") or "AES").strip().casefold())
            auth_password = decrypt_credential(credential.get("snmp_auth_password") or "") or ""
            priv_password = decrypt_credential(credential.get("snmp_priv_password") or "") or ""
            if not username or level not in {"noauthnopriv", "authnopriv", "authpriv"}:
                return None, "credential_incomplete"
            if level != "noauthnopriv" and (not auth_password or not auth_method):
                return None, "snmpv3_auth_unsupported" if not auth_method else "credential_incomplete"
            if level == "authpriv" and (not priv_password or not priv_method):
                return None, "snmpv3_priv_unsupported" if not priv_method else "credential_incomplete"
            return {
                "version": "3",
                "username": username,
                "auth_password": auth_password,
                "auth_method": auth_method if level != "noauthnopriv" else "",
                "priv_password": priv_password,
                "priv_method": priv_method if level == "authpriv" else "",
                "context_name": str(credential.get("snmp_context_name") or ""),
                "security_level": level,
                "server": str(credential.get("snmp_server") or device.get("snmp_server") or "").strip(),
                "port": port,
            }, ""
        return None, "credential_type_unsupported"
    community = decrypt_credential(device.get("snmp_community") or "") or ""
    if not community:
        return None, "missing_credentials"
    return { "version": "2c",  "community": community,  "server": str(device.get("snmp_server") or "").strip(),  "port": port,}, ""

def _snmp_auth_from_settings(settings: Mapping[str, Any]) -> tuple[str | dict[str, Any], str]:
    version = str(settings.get("version") or "2c").strip().lower()
    if version in {"3", "v3", "snmpv3"}:
        return (
            {
                "username": str(settings.get("username") or ""),
                "auth_password": str(settings.get("auth_password") or ""),
                "auth_protocol": str(settings.get("auth_method") or settings.get("auth_protocol") or ""),
                "priv_password": str(settings.get("priv_password") or ""),
                "priv_protocol": str(settings.get("priv_method") or settings.get("priv_protocol") or ""),
                "context_name": str(settings.get("context_name") or ""),
                "security_level": str(settings.get("security_level") or ""),
            },
            "3",
        )
    return str(settings.get("community") or ""), (version or "2c")

async def _read_identity(ip: str, settings: Mapping[str, Any]) -> dict[str, str]:
    from services import snmp_service
    fields = tuple(IDENTITY_OIDS.items())
    port = int(settings.get("port") or 161)
    identity: dict[str, str] = {}
    # Review #17: always use the production multi-get; tests mock it.
    snmp_auth, snmp_version = _snmp_auth_from_settings(settings)
    oids = [oid for _field, oid in fields]
    loop = asyncio.get_running_loop()
    deadline = loop.time() + snmp_service.SNMP_COLLECTION_TIMEOUT_SECONDS
    try:
        batch = await snmp_service.coalesced_get_many_versioned(ip, snmp_auth, oids, port, snmp_version, consumer="import_identification")
    except Exception as exc:
        identity["_probe_error"] = type(exc).__name__
        return identity
    # Retry only transient gaps inside the original time budget. Never retry
    # authentication errors, unsupported OIDs or backpressure from the limiter.
    errors = getattr(batch, "errors", {}) or {}
    needed = [IDENTITY_OIDS[k] for k in ("sys_name", "sys_object_id", "sys_descr")]
    retry = [oid for oid in needed if not batch.get(oid) and errors.get(oid) in {
        "transport_error", "device_timeout", "invalid_response_id",
    }] if isinstance(batch, Mapping) else []
    if retry and not {"security_error", "access_denied", "queue_timeout"}.intersection(errors.values()) and deadline - loop.time() > 0.1:
        try:
            async with asyncio.timeout_at(deadline):
                extra = await snmp_service.coalesced_get_many_versioned(
                    ip, snmp_auth, retry, port, snmp_version, consumer="import_identification", deadline=deadline,
                )
            batch = {**batch, **{oid: extra[oid] for oid in retry if extra.get(oid)}}
        except Exception as exc:
            logger.debug("Import identity partial retry failed (%s)", type(exc).__name__)
    for field, oid in fields:
        value = batch.get(oid) if isinstance(batch, Mapping) else None
        if value is not None:
            identity[field] = str(value).strip()
    if errors:
        identity["_probe_error"] = next((errors[oid] for oid in needed if oid in errors and not batch.get(oid)), "")
    return identity

def _safe_result( item: Mapping[str, Any],  status: str,  message: str,  *,  hostname_sync: Mapping[str, Any] | None = None,  **details: Any,) -> dict[str, Any]:
    result = {
        "device_id": str(item.get("device_id") or ""),
        "row": item.get("row"),
        "asset_tag": str(item.get("asset_tag") or ""),
        "hostname": str(item.get("hostname") or ""),
        "ip": str(item.get("ip") or ""),
        "status": status,
        "message": message,
        **details,
    }
    if hostname_sync is not None:
        result["hostname_sync"] = dict(hostname_sync)
    return result

def _sync_hostname_from_sys_name(item: Mapping[str, Any], raw_sys_name: Any) -> dict[str, str]:
    """Persist the sysName already read for identity detection, without another SNMP GET."""
    from services.hostname_sync_service import ( clean_system_hostname,  schedule_monitoring_target_sync_if_hostname_changed,  sync_device_hostname_metadata,)
    clean_name = clean_system_hostname(raw_sys_name)
    if not clean_name:
        return {"status": "failed", "hostname": "", "error": "设备未返回有效的 SNMP sysName.0"}
    device_id = str(item.get("device_id") or "").strip()
    conn = get_db_connection()
    try:
        sync_result = sync_device_hostname_metadata(conn, device_id, raw_sys_name)
        if not sync_result:
            conn.rollback()
            return {"status": "failed", "hostname": "", "error": "主机名无法写回 CMDB：设备记录不存在"}
        conn.commit()
    except Exception as exc:
        conn.rollback()
        logger.warning( "Asset import hostname write failed for device %s (%s)",  device_id,  type(exc).__name__,)
        return {"status": "failed", "hostname": "", "error": "SNMP 主机名无法写回 CMDB"}
    finally:
        conn.close()
    schedule_monitoring_target_sync_if_hostname_changed(sync_result)
    return {"status": "synced", "hostname": clean_name, "error": ""}

def _auto_bind_imported_platform(
    *,
    device: Mapping[str, Any],
    device_id: str,
    vendor: str,
    platform: str,
    observed_version: str,
    user: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Bind only a visible, active, compatible Profile using this SNMP result."""
    skipped = { "platform_binding_status": "skipped",  "platform_profile_id": None,  "platform_profile_name": None,}
    if not isinstance(user, Mapping):
        return {**skipped, "platform_binding_message": "缺少导入操作者上下文，未执行平台自动绑定"}
    if str(device.get("platform_profile_id") or "").strip() or bool(device.get("platform_locked")):
        return {**skipped, "platform_binding_message": "设备已有平台绑定或锁定标记，已保留现有绑定"}
    from services.platform_identification_service import ( _assert_device_profile_platform,  bind_device,  resolve_inventory_profile_candidate,)
    from services.platform_registry_service import PlatformRegistryError
    try:
        candidate = resolve_inventory_profile_candidate( platform,  observed_version,  vendor,  dict(user),)
    except PlatformRegistryError as exc:
        logger.info( "Imported device platform candidate is not visible for device %s (%s)",  device_id,  exc.code,)
        return { "platform_binding_status": "unbound",  "platform_profile_id": None,  "platform_profile_name": None,  "platform_binding_message": "没有可访问的匹配平台 Profile，设备信息已保存",}
    except Exception as exc:  # noqa: BLE001
        logger.warning( "Imported device platform candidate lookup failed for device %s (%s)",  device_id,  type(exc).__name__,)
        return { "platform_binding_status": "unbound",  "platform_profile_id": None,  "platform_profile_name": None,  "platform_binding_message": "平台 Profile 匹配查询失败，设备信息已保存",}
    if not candidate:
        return { "platform_binding_status": "unbound",  "platform_profile_id": None,  "platform_profile_name": None,  "platform_binding_message": "未找到可访问的精确平台 Profile 匹配，设备信息已保存",}
    profile_id = str(candidate.get("platform_profile_id") or "")
    profile_name = str(candidate.get("name_zh") or candidate.get("name_en") or candidate.get("platform_code") or "")
    suggestion = { "platform_binding_status": "suggested",  "platform_profile_id": profile_id or None,  "platform_profile_name": profile_name or None,}
    if str(candidate.get("status") or "").upper() != "ACTIVE":
        return { **suggestion,  "platform_binding_message": "匹配到的平台 Profile 当前未激活，未自动绑定",}
    # Check the fresh SNMP evidence against the mapped Profile before calling
    # the normal binder. The binder repeats these checks against the persisted
    # device row after the latest observed version has been written.
    observed_device = { "vendor": vendor,  "platform": platform,  "version": observed_version,}
    try:
        _assert_device_profile_platform(observed_device, candidate)
    except PlatformRegistryError as exc:
        return { **suggestion,  "platform_binding_message": f"SNMP 识别结果与平台 Profile 不兼容（{exc.code}），需人工确认",}
    try:
        bound = bind_device( device_id,  profile_id,  dict(user),  binding_source="SNMP_AUTO",)
    except PlatformRegistryError as exc:
        if exc.code == "PLATFORM_BINDING_LOCKED":
            return { **skipped,  "platform_binding_message": "设备绑定状态已变化或已锁定，保留现有绑定",}
        logger.info( "Imported device automatic platform binding was not applied for device %s (%s)",  device_id,  exc.code,)
        return { **suggestion,  "platform_binding_message": "平台候选已识别，但当前权限或设备状态不允许自动绑定",}
    except Exception as exc:  # noqa: BLE001
        logger.warning( "Imported device automatic platform binding failed for device %s (%s)",  device_id,  type(exc).__name__,)
        return { **suggestion,  "platform_binding_message": "平台候选已识别，但绑定保存失败，设备信息已保留",}
    bound_profile = bound.get("platform_profile") if isinstance(bound.get("platform_profile"), dict) else {}
    return {
        "platform_binding_status": "auto_bound",
        "platform_profile_id": str(bound_profile.get("id") or profile_id) or None,
        "platform_profile_name": profile_name or None,
        "platform_binding_message": "已根据本次 SNMP 身份识别自动绑定平台 Profile",
    }

async def _identify_imported_device_core(
    item: Mapping[str, Any],
    semaphore: Any,
    model_semaphore: Any | None = None,
    *,
    user: Mapping[str, Any] | None = None,
    auto_bind_platform: bool = False,
) -> dict[str, Any]:
    """Probe one committed device and enrich its LibreNMS-derived identity fields."""
    def result( item: Mapping[str, Any],  status: str,  message: str,  *,  hostname_sync: Mapping[str, Any] | None = None,  **details: Any,) -> dict[str, Any]:
        if auto_bind_platform and "platform_binding_status" not in details:
            details.update({
                "platform_binding_status": "skipped",
                "platform_profile_id": None,
                "platform_profile_name": None,
                "platform_binding_message": f"SNMP 身份状态为“{status}”，未执行平台自动绑定",
            })
        return _safe_result( item,  status,  message,  hostname_sync=hostname_sync,  **details,)
    device_id = str(item.get("device_id") or "").strip()
    if not device_id:
        return result( item,  "device_missing",  "导入结果中缺少设备记录",  hostname_sync={"status": "failed", "hostname": "", "error": "设备记录不存在"},)
    def _load_device_and_probe_settings():
        conn = get_db_connection()
        try:
            row = conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()
            if not row:
                return None, None, None, result( item,  "device_missing",  "设备记录不存在",  hostname_sync={"status": "failed", "hostname": "", "error": "设备记录不存在"},)
            device_row = dict(row)
            from services.snmp_collection_policy_service import is_snmp_collection_enabled
            if not is_snmp_collection_enabled(device_row):
                return None, None, None, result(
                    item,
                    "collection_disabled",
                    "该设备已关闭 SNMP 采集，未执行自动识别",
                    hostname_sync={"status": "skipped", "hostname": "", "error": "SNMP 采集已关闭"},
                )
            probe_settings, probe_error = _resolve_probe_settings( conn,  device_row,  bool(item.get("snmp_configured")),)
            return device_row, probe_settings, probe_error, None
        finally:
            conn.close()
    device, settings, settings_error, early_result = await asyncio.to_thread(_load_device_and_probe_settings)
    if early_result is not None:
        return early_result
    if settings_error:
        messages = {
            "missing_credentials": "未配置 SNMP 凭据，已保留资产，未执行自动识别",
            "credential_missing": "绑定的 SNMP 凭据已不存在，未执行自动识别",
            "credential_incomplete": "SNMP 凭据字段不完整，未执行自动识别",
            "credential_type_unsupported": "当前凭据类型不支持 SNMP 识别",
            "snmpv3_auth_unsupported": "当前识别探测不支持该 SNMPv3 认证算法",
            "snmpv3_priv_unsupported": "当前识别探测不支持该 SNMPv3 加密算法",
        }
        failure = messages.get(settings_error, "SNMP 凭据不可用于识别")
        return result( item,  settings_error,  failure,  hostname_sync={"status": "failed", "hostname": "", "error": failure},)
    ip = str(settings.get("server") or device.get("ip_address") or item.get("ip") or "").strip()
    if not ip:
        return result( item,  "missing_ip",  "缺少管理 IP，未执行自动识别",  hostname_sync={"status": "failed", "hostname": "", "error": "缺少管理 IP"},)
    try:
        async with semaphore:
            observed = await _read_identity(ip, settings or {})
    except Exception as exc:
        logger.warning( "Asset import SNMP identity probe failed for device %s (%s)",  device_id,  type(exc).__name__,)
        failure = f"SNMP 主机名读取失败（{type(exc).__name__}）"
        return result( item,  "probe_failed",  "SNMP 身份读取失败，请检查管理 IP、端口、凭据及访问控制",  hostname_sync={"status": "failed", "hostname": "", "error": failure},)
    raw_sys_name = str(observed.get("sys_name") or "").strip()
    # Review #25: sysName is written back only after the SNMP identity has been
    # checked against the declared asset. A vendor conflict or ambiguous rule
    # may mean the management IP answers for a different device, so the CMDB
    # hostname must not be overwritten before that decision.
    missing_hostname_sync = {
        "status": "failed",
        "hostname": "",
        "error": ( f"SNMP 主机名读取失败（{observed['_probe_error']}）"  if observed.get("_probe_error")  else "设备未返回 SNMP sysName.0"),
    }
    hostname_sync: dict[str, Any] = ( {"status": "skipped", "hostname": "", "error": "设备身份未确认，未写回主机名"}  if raw_sys_name else dict(missing_hostname_sync))
    async def _write_confirmed_hostname() -> dict[str, Any]:
        if not raw_sys_name:
            return dict(missing_hostname_sync)
        return await asyncio.to_thread(_sync_hostname_from_sys_name, item, raw_sys_name)
    if not any(observed.get(field) for field in IDENTITY_OIDS):
        return result( item,  "probe_failed",  "设备未返回 SNMP 系统身份信息，请检查管理 IP、端口、凭据及访问控制",  hostname_sync=hostname_sync,)
    # Hostname writeback uses the sysName already fetched above. Resolve the
    # vendor and SNMP identity before starting the optional model walk.
    declared_vendor = str(item.get("declared_vendor", device.get("vendor")) or "")
    declared_model = normalize_model_name( declared_vendor,  item.get("declared_model", device.get("model")),)
    observed_sysdescr_model = str(observed.get("sys_descr") or "").split("\r\n")[0].split("\n")[0].strip()[:256]
    # A model copied from sysDescr requires an ENTITY/vendor walk. Vendor
    # normalization strips a prefix only, so unequal final words rule out a
    # stale copy. Keep the full path for absent or ambiguous model evidence.
    can_defer = bool(declared_model) and ( declared_model.casefold().split()[-1:] != observed_sysdescr_model.casefold().split()[-1:])
    def _bootstrap(*, defer: bool) -> bool:
        try:
            if defer:
                state = ensure_rules_available(identity_only=True)
                return state.get("status") == "synced_identity" or bool(state.get("deferred"))
            ensure_rules_available()
        except Exception as exc:
            logger.warning("Local LibreNMS rules unavailable during import identity probe (%s)", type(exc).__name__)
        return False
    identity_probe = {
        "vendor": "",
        "platform": "",
        "sys_object_id": observed.get("sys_object_id", ""),
        "sys_descr": observed.get("sys_descr", ""),
        "sys_name": observed.get("sys_name", ""),
        "sys_contact": observed.get("sys_contact", ""),
        "sys_location": observed.get("sys_location", ""),
    }
    def _load_import_rule_plan(defer: bool):
        deferred = _bootstrap(defer=defer)
        conn = get_db_connection()
        try:
            initial_rule = resolve_rule(conn, identity_probe, defer_probe_oids=deferred)
            best_score = int(((initial_rule or {}).get("identity_match") or {}).get("score") or 0)
            has_plan = bool(identity_snmp_probe_plan(  conn, identity_probe, minimum_score=best_score, defer_probe_oids=deferred, ))
            return initial_rule, has_plan, deferred
        finally:
            conn.close()
    try:
        # A model walk needs pinned ENTITY/vendor symbols. Otherwise try system
        # fields first; release the DB lease before indexing and re-reading.
        try:
            initial_rule, has_live_plan, deferred = await asyncio.to_thread(_load_import_rule_plan, can_defer)
        except IdentityProbeIndexRequired:
            initial_rule, has_live_plan, deferred = await asyncio.to_thread(_load_import_rule_plan, False)
        live_probe_attempted = bool(has_live_plan)
        live_rule: dict[str, Any] | None = None
        if live_probe_attempted:
            snmp_auth, snmp_version = _snmp_auth_from_settings(settings or {})
            try:
                async with semaphore:
                    live_rule = await asyncio.wait_for(
                        _resolve_live_librenms_rule(
                            ip=ip,
                            community=snmp_auth,
                            port=int((settings or {}).get("port") or 161),
                            snmp_version=snmp_version,
                            identity=identity_probe,
                        ),
                        timeout=LIVE_RULE_PROBE_BUDGET_SECONDS,
                    )
            except asyncio.TimeoutError:
                logger.debug("Live LibreNMS identity probe timed out after %.1fs for %s", LIVE_RULE_PROBE_BUDGET_SECONDS, ip)
            except Exception as exc:
                logger.debug("Live LibreNMS identity probe failed for %s (%s)", ip, type(exc).__name__)
        declared_platform = str(item.get("declared_platform", device.get("platform")) or "")
        def _resolve_import_identity_snapshot():
            conn = get_db_connection()
            try:
                final_rule = live_rule if live_rule is not None else initial_rule
                if live_probe_attempted and live_rule is None:
                    # A timeout/failure can overlap a rule refresh. Re-read the
                    # current static rule after the network wait.
                    final_rule = resolve_rule(conn, identity_probe)
                resolved_identity = resolve_snmp_vendor_identity(
                    conn,
                    sys_object_id=observed.get("sys_object_id", ""),
                    sys_descr=observed.get("sys_descr", ""),
                    sys_name=observed.get("sys_name", ""),
                    asset_vendor=declared_vendor,
                    asset_platform=declared_platform,
                    asset_model=declared_model,
                    system_fields_only=deferred,
                )
                return final_rule, resolved_identity
            finally:
                conn.close()
        rule, identity = await asyncio.to_thread(_resolve_import_identity_snapshot)
        rule_conflicts = (rule or {}).get("identity_match", {}).get("conflicts") or []
        if rule_conflicts:
            return result(
                item,
                "rule_ambiguous",
                "多条 LibreNMS 识别规则同分匹配，未自动选择设备身份",
                hostname_sync=hostname_sync,
                detected_vendor=str((rule or {}).get("vendor") or ""),
                detected_platform=str((rule or {}).get("platform") or ""),
                identity_source="librenms",
                **({
                    "platform_binding_status": "unbound",
                    "platform_profile_id": None,
                    "platform_profile_name": None,
                    "platform_binding_message": "SNMP 身份规则存在冲突，未自动选择平台 Profile",
                } if auto_bind_platform else {}),
            )
        if rule and rule.get("vendor"):
            rule_vendor = canonical_vendor(str(rule.get("vendor") or ""))
            declared_canonical = canonical_vendor(declared_vendor) if declared_vendor else ""
            if declared_canonical and rule_vendor and declared_canonical.casefold() != rule_vendor.casefold():
                identity["status"] = "conflict"
                identity["vendor"] = rule_vendor
                identity["source"] = "librenms"
            elif str(identity.get("status") or "") != "conflict":
                identity["status"] = "identified"
                identity["vendor"] = rule_vendor or str(identity.get("vendor") or "")
                identity["platform"] = str(rule.get("platform") or identity.get("platform") or "")
                identity["os_key"] = str(rule.get("os_key") or identity.get("os_key") or "")
                identity["source"] = "librenms"
        identity_status = str(identity.get("status") or "unidentified")
        detected_vendor = str(identity.get("vendor") or "")
        if identity_status == "conflict":
            return result(
                item,
                "identity_conflict",
                "SNMP 识别到的厂商与导入填写的厂商不一致，未覆盖资产信息",
                hostname_sync=hostname_sync,
                detected_vendor=detected_vendor,
                detected_model=normalize_model_name(detected_vendor, identity.get("model")),
                identity_source=str(identity.get("source") or ""),
                **({
                    "platform_binding_status": "unbound",
                    "platform_profile_id": None,
                    "platform_profile_name": None,
                    "platform_binding_message": "SNMP 识别厂商与导入信息冲突，未自动绑定平台 Profile",
                } if auto_bind_platform else {}),
            )
        # No vendor conflict and no ambiguous rule: the device answering on
        # this IP is consistent with the asset, so sysName may be written back.
        hostname_sync = await _write_confirmed_hostname()
        if identity_status != "identified" or not detected_vendor:
            return result(
                item,
                "unidentified",
                "已读取 SNMP 信息，但本地 LibreNMS 规则和厂商映射未能识别设备",
                hostname_sync=hostname_sync,
                identity_source=str(identity.get("source") or "none"),
                **({
                    "platform_binding_status": "unbound",
                    "platform_profile_id": None,
                    "platform_profile_name": None,
                    "platform_binding_message": "本次 SNMP 结果未能确定厂商和平台，未自动绑定",
                } if auto_bind_platform else {}),
            )
    except Exception as exc:
        logger.warning("Asset import SNMP identity resolution failed for device %s (%s)", device_id, type(exc).__name__)
        return result( item, "identification_failed", "SNMP 身份识别失败，资产数据已保留", hostname_sync=hostname_sync,)
    detected_platform = _canonical_detected_platform(detected_vendor, identity.get("platform") or declared_platform)
    declared_model = normalize_model_name(detected_vendor, declared_model)
    legacy_description = (
        normalize_model_name(detected_vendor, observed_sysdescr_model).casefold()
        if _is_sysdescr_banner(observed_sysdescr_model)
        else ""
    )
    declared_model_is_sysdescr = bool( declared_model and legacy_description and declared_model.casefold() == legacy_description)
    if declared_model_is_sysdescr:
        declared_model = ""
    chassis_model, model_source = "", ""
    prefetched_serial_snapshot: dict[str, Any] | None = None
    prefetched_serial_error: BaseException | None = None

    async def _probe_model_task() -> tuple[str, str]:
        if declared_model:
            return "", ""
        from services.snmp_entity_model_service import read_device_model
        model_limit = model_semaphore if model_semaphore is not None else semaphore
        async with model_limit:
            model_os_key = str(identity.get("os_key") or "").strip()
            if model_os_key:
                return await read_device_model(ip, settings or {}, detected_vendor, os_key=model_os_key)
            return await read_device_model(ip, settings or {}, detected_vendor)

    linked_asset_id = str(device.get("asset_id") or item.get("asset_id") or "").strip()

    async def _probe_serial_task() -> dict[str, Any] | None:
        if not linked_asset_id or not ip or not settings:
            return None
        from services.asset_chassis_serial_service import read_chassis_serials
        async with semaphore:
            return await read_chassis_serials(ip, settings or {}, vendor=detected_vendor)

    if not declared_model or (linked_asset_id and ip and settings):
        model_outcome, serial_outcome = await asyncio.gather(
            _probe_model_task(),
            _probe_serial_task(),
            return_exceptions=True,
        )
        if isinstance(model_outcome, BaseException):
            logger.warning("Asset import SNMP chassis model probe failed for device %s (%s)", device_id, type(model_outcome).__name__)
        elif isinstance(model_outcome, tuple) and len(model_outcome) == 2:
            chassis_model, model_source = model_outcome
        if isinstance(serial_outcome, BaseException):
            prefetched_serial_error = serial_outcome
        elif isinstance(serial_outcome, dict):
            prefetched_serial_snapshot = serial_outcome
        if not declared_model and not chassis_model:
            vrp_model = _extract_huawei_vrp_first_line_model(detected_vendor, str(observed.get("sys_descr") or ""))
            if vrp_model:
                chassis_model, model_source = vrp_model, "sysdescr_huawei_vrp"
            else:
                comware_model = _extract_h3c_comware_model(detected_vendor, str(observed.get("sys_descr") or ""))
                if comware_model:
                    chassis_model, model_source = comware_model, "sysdescr_h3c_comware"
    detected_model = normalize_model_name(detected_vendor, chassis_model or declared_model)
    if declared_model:
        model_source = "operator"
    elif declared_model_is_sysdescr and not chassis_model:
        model_source = "sysdescr_rejected"
    def _persist_identity_snapshot():
        conn = get_db_connection()
        try:
            detected_version = str(identity.get("software_version") or "").strip()
            # Review #34: the probe above can take seconds. Lock the rows and
            # decide from their current values, not from the snapshot read
            # before the probe, so concurrent operator edits are never lost.
            conn.execute("SET LOCAL lock_timeout = '5s'")
            # Review #47: lock physical_assets BEFORE devices, the same order as
            # the chassis-serial sync (asset_chassis_serial_service), so a manual
            # SN sync and a repeated import of one device cannot deadlock.
            current_asset_model = ""
            current_asset_identity = None
            asset_id = str(device.get("asset_id") or "").strip()
            if asset_id:
                current_asset_row = conn.execute( "SELECT model FROM physical_assets WHERE id = ? FOR UPDATE",  (asset_id,),).fetchone()
                current_asset_model = str((current_asset_row or {}).get("model") or "").strip()
                current_asset_identity = conn.execute( "SELECT vendor, platform FROM physical_assets WHERE id = ?",  (asset_id,),).fetchone()
            current_device_row = conn.execute( "SELECT model, version FROM devices WHERE id = ? FOR UPDATE",  (device_id,),).fetchone()
            locked_identity = conn.execute( "SELECT vendor, platform FROM devices WHERE id = ?",  (device_id,),).fetchone()
            snapshot_vendor = str(device.get("vendor") or "").strip()
            snapshot_platform = str(device.get("platform") or "").strip()
            current_vendor = ( str((locked_identity or {}).get("vendor") or "").strip()  if locked_identity is not None else snapshot_vendor)
            current_platform = ( str((locked_identity or {}).get("platform") or "").strip()  if locked_identity is not None else snapshot_platform)
            platform_changed_during_probe = current_platform != snapshot_platform
            # Existing values win; SNMP only fills blanks.
            next_vendor = current_vendor or detected_vendor
            # The importer may fill a default platform before the first probe. Use
            # the explicit input snapshot to distinguish that default from a
            # platform the operator deliberately selected. A platform edited
            # while this probe ran is an operator choice as well.
            if platform_changed_during_probe or declared_platform:
                next_platform = current_platform or detected_platform
            else:
                next_platform = detected_platform
            current_device_model = str((current_device_row or {}).get("model") or "").strip()
            next_model = _select_import_model(
                declared_model=declared_model,
                current_asset_model=current_asset_model,
                current_device_model=current_device_model,
                chassis_model=chassis_model,
                observed_sysdescr_model=observed_sysdescr_model,
                vendor=detected_vendor,
            )
            # The latest SNMP sysDescr observation is fresher than an existing
            # inventory value. Keep the stored version when this probe yields no
            # version, but never let an older value override a current observation.
            detected_minor_version = str(identity.get("software_minor_version") or "").strip()
            next_version = detected_version or str((current_device_row or {}).get("version") or "")
            next_os_version = detected_minor_version or str((current_device_row or {}).get("os_version") or next_version or "")
            conn.execute( "UPDATE devices SET vendor = ?, platform = ?, model = ?, version = ?, os_version = ? WHERE id = ?",  (next_vendor, next_platform, next_model, next_version, next_os_version, device_id),)
            identity_differences: list[dict[str, str]] = []
            def _same(field: str, left: str, right: str) -> bool:
                left, right = str(left or "").strip(), str(right or "").strip()
                if field == "vendor":
                    try:
                        left, right = canonical_vendor(left) or left, canonical_vendor(right) or right
                    except Exception:
                        pass
                elif field == "model":
                    left = normalize_model_name(detected_vendor, left)
                    right = normalize_model_name(detected_vendor, right)
                return left.casefold() == right.casefold()
            chassis_observed = normalize_model_name(detected_vendor, chassis_model) if chassis_model else ""
            for field, kept, snmp_value in ( ("vendor", next_vendor, detected_vendor),  ("platform", next_platform, detected_platform),  ("model", next_model, chassis_observed),):
                if kept and snmp_value and not _same(field, kept, snmp_value):
                    identity_differences.append({  "table": "devices",  "field": field,  "kept": str(kept),  "snmp_detected": str(snmp_value),  "reason": "existing_value_kept", })
            if asset_id:
                # The asset row is edited on its own page. Copy a device value
                # only into a blank asset field, or one that still mirrors the
                # previous device value; otherwise keep the asset's own value.
                device_before = { "vendor": current_vendor,  "platform": current_platform,  "model": current_device_model,}
                device_after = {"vendor": next_vendor, "platform": next_platform, "model": next_model}
                asset_current = {"model": current_asset_model}
                if current_asset_identity is not None:
                    asset_current["vendor"] = str((current_asset_identity or {}).get("vendor") or "").strip()
                    asset_current["platform"] = str((current_asset_identity or {}).get("platform") or "").strip()
                asset_updates: dict[str, str] = {}
                for field in ("vendor", "platform", "model"):
                    target = device_after[field]
                    if field not in asset_current:
                        asset_updates[field] = target  # unknown current value: legacy behavior
                        continue
                    existing = asset_current[field]
                    if ( not existing  or _same(field, existing, device_before[field])  or _same(field, existing, target)):
                        asset_updates[field] = target
                    else:
                        identity_differences.append({ "table": "physical_assets",  "field": field,  "kept": existing,  "device_value": str(target),  "reason": "asset_value_kept",})
                if asset_updates:
                    assignments = ", ".join(f"{field} = ?" for field in asset_updates)
                    conn.execute( f"UPDATE physical_assets SET {assignments} WHERE id = ?",  (*asset_updates.values(), asset_id),)
            if identity_differences:
                logger.info(
                    "Asset import SNMP identity kept %d existing value(s) for device %s: %s",
                    len(identity_differences),
                    device_id,
                    ", ".join(f"{item['table']}.{item['field']}" for item in identity_differences),
                )
            observed_sysdescr_key = legacy_description
            stale_model_is_sysdescr = declared_model_is_sysdescr or any(
                candidate
                and observed_sysdescr_key
                and normalize_model_name(detected_vendor, candidate).casefold() == observed_sysdescr_key
                for candidate in (current_asset_model, current_device_model)
            )
            selected_model_source = (
                model_source if next_model and next_model == detected_model
                else "existing" if next_model
                else "sysdescr_rejected" if stale_model_is_sysdescr
                else "unknown"
            )
            identity_reason = str(identity.get("reason") or "")
            if selected_model_source == "sysdescr_rejected":
                identity_reason = (identity_reason + "; " if identity_reason else "") + "sysDescr is retained as evidence, not hardware model"
            _persist_import_identity_discovery(
                conn,
                device_id=device_id,
                vendor=next_vendor,
                platform=next_platform,
                model=next_model,
                software_version=next_version,
                sys_object_id=str(observed.get("sys_object_id") or "")[:256],
                sys_descr=str(observed.get("sys_descr") or "")[:2048],
                sys_name=str(observed.get("sys_name") or "")[:256],
                identity_source=str(identity.get("source") or ""),
                identity_reason=identity_reason,
                model_source=selected_model_source,
                identity_differences=identity_differences,
            )
            conn.commit()
            platform_binding = {}
            if auto_bind_platform:
                # Review #29: bind against the platform actually stored on the
                # device (a kept manual platform wins over the detected one),
                # so the binding cannot disagree with the inventory row.
                platform_binding = _auto_bind_imported_platform(
                    device=device,
                    device_id=device_id,
                    vendor=next_vendor or detected_vendor,
                    platform=next_platform or detected_platform,
                    observed_version=detected_version,
                    user=user,
                )
            return result(
                item,
                "identified",
                "已识别设备厂商和平台，型号按整机 MIB 或资产记录同步",
                hostname_sync=hostname_sync,
                detected_vendor=detected_vendor,
                detected_platform=detected_platform,
                detected_model=detected_model,
                synced_model=next_model,
                model_source=selected_model_source,
                identity_source=str(identity.get("source") or ""),
                identity_differences=identity_differences,
                _prefetched_serial_snapshot=prefetched_serial_snapshot,
                _prefetched_serial_error=prefetched_serial_error,
                **platform_binding,
            )
        except Exception as exc:
            conn.rollback()
            logger.warning("Asset import SNMP identity resolution failed for device %s (%s)", device_id, type(exc).__name__)
            return result( item,  "identification_failed",  "SNMP 身份识别失败，资产数据已保留",  hostname_sync=hostname_sync,)
        finally:
            conn.close()
    return await asyncio.to_thread(_persist_identity_snapshot)
_SERIAL_SYNC_BLOCKED_STATUSES = frozenset({
    "collection_disabled",
    "device_missing",
    "identity_conflict",
    "rule_ambiguous",
    "probe_failed",
    "identification_failed",
    "unidentified",
})

async def _sync_import_chassis_serials( item: Mapping[str, Any],  identity_result: dict[str, Any],  semaphore: Any,) -> dict[str, Any]:
    """Collect confirmed chassis SN without holding a DB lease over I/O."""
    prefetched_snapshot = identity_result.pop("_prefetched_serial_snapshot", None)
    prefetched_error = identity_result.pop("_prefetched_serial_error", None)
    serial_sync: dict[str, Any] = { "status": "skipped", "members_count": 0,  "message": "仅在网络设备已关联资产且 SNMP 采集启用时同步整机 SN",}
    identity_result["serial_sync"] = serial_sync
    if identity_result.get("status") in _SERIAL_SYNC_BLOCKED_STATUSES:
        # Review #26: chassis SNs are asset identity data. Only write them when
        # the SNMP identity was confirmed (or this is an existing-asset refresh).
        if identity_result.get("status") not in {"collection_disabled", "device_missing"}:
            serial_sync["message"] = "设备身份未确认（识别失败、冲突或规则不唯一），未读取整机 SN"
        return identity_result
    device_id = str(item.get("device_id") or "").strip()
    def _load_serial_probe_settings():
        conn = get_db_connection()
        try:
            row = conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()
            if not row:
                return None, "", None, None
            device_row = dict(row)
            from services.snmp_collection_policy_service import is_snmp_collection_enabled
            if not is_snmp_collection_enabled(device_row):
                return None, "", None, None
            vendor_name = canonical_vendor( identity_result.get("detected_vendor") or device_row.get("vendor") or item.get("declared_vendor") or "")
            if not device_row.get("asset_id"):
                return None, "", None, None
            probe_settings, probe_error = _resolve_probe_settings( conn, device_row, bool(item.get("snmp_configured")),)
            return device_row, vendor_name, probe_settings, probe_error
        finally:
            conn.close()
    device, vendor, settings, settings_error = await asyncio.to_thread(_load_serial_probe_settings)
    if device is None:
        return identity_result
    if settings_error:
        serial_sync.update(status="failed", message="SNMP 凭据不可用于整机 SN 读取")
        return identity_result
    ip = str( (settings or {}).get("server")  or device.get("ip_address")  or item.get("ip")  or "").strip()
    if not ip:
        serial_sync.update(status="failed", message="缺少整机 SN 采集地址")
        return identity_result
    try:
        from services.asset_chassis_serial_service import read_chassis_serials, sync_asset_chassis_members
        if prefetched_error is not None:
            raise prefetched_error
        if isinstance(prefetched_snapshot, dict):
            snapshot = prefetched_snapshot
        else:
            # Model probes use a single-flight gate because HCL agents can stall
            # under parallel model walks. Chassis SN collection has its own
            # per-device and global SNMP limits, so use the batch gate here and
            # avoid serializing every imported device behind the model gate.
            async with semaphore:
                snapshot = await read_chassis_serials(ip, settings or {}, vendor=vendor)
        def _persist_serial_snapshot():
            conn = get_db_connection()
            try:
                sync_result = sync_asset_chassis_members( conn, str(device["asset_id"]), snapshot,  device_id=device_id,  management_ip=str(device.get("ip_address") or ""),)
                conn.commit()
                return sync_result
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        sync_result = await asyncio.to_thread(_persist_serial_snapshot)
        serial_sync.update(sync_result)
        serial_sync["collection_status"] = str(snapshot.get("status") or "failed")
    except Exception as exc:
        logger.warning("Asset chassis serial synchronization failed for device %s (%s)", device_id, type(exc).__name__)
        serial_sync.update(status="failed", message="整机 SN 采集或保存失败，原有资产数据已保留")
    return identity_result

async def sync_imported_device_chassis_serials( item: Mapping[str, Any],  semaphore: Any,  model_semaphore: Any | None = None,) -> dict[str, Any]:
    """Refresh only chassis serials for an existing import match."""
    result = _safe_result( item,  "serial_sync_only",  "重复资产仅刷新整机 SN，不修改主机名、型号或平台信息",)
    try:
        result = await _sync_import_chassis_serials( item, result, semaphore,)
    except Exception as exc:
        logger.warning( "Existing asset chassis serial refresh failed for device %s (%s)",  item.get("device_id") or "", type(exc).__name__,)
        result["serial_sync"] = { "status": "failed",  "members_count": 0,  "message": "整机 SN 同步暂时失败，原有设备身份信息未修改",}
    serial_sync = result.get("serial_sync") or {}
    result["message"] = str( serial_sync.get("message")  or "重复资产整机 SN 同步已完成")
    return result

async def identify_imported_device(
    item: Mapping[str, Any],
    semaphore: Any,
    model_semaphore: Any | None = None,
    *,
    user: Mapping[str, Any] | None = None,
    auto_bind_platform: bool = False,
) -> dict[str, Any]:
    """Enrich identity first, then independently collect confirmed chassis SNs."""
    identity_result = await _identify_imported_device_core( item, semaphore, model_semaphore,  user=user, auto_bind_platform=auto_bind_platform,)
    try:
        return await _sync_import_chassis_serials(item, identity_result, semaphore)
    except Exception as exc:
        logger.warning( "Optional chassis serial stage failed for device %s (%s)",  item.get("device_id") or "", type(exc).__name__,)
        identity_result["serial_sync"] = { "status": "failed", "members_count": 0,  "message": "整机 SN 同步暂时失败，已保留本次设备身份识别结果",}
        return identity_result
__all__ = [ "IDENTITY_OIDS",  "identify_imported_device",  "sync_imported_device_chassis_serials",]
