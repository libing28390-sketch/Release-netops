"""Read a device model from ENTITY-MIB and verified vendor MIB objects."""
from __future__ import annotations
import asyncio
import re
from typing import Any, Mapping
# OIDs are looked up by symbol in the exact pinned LibreNMS MIB source. Keep
# module paths and symbol names here so an unrelated or user imported MIB
# with the same object name cannot silently supply the address.
_ENTITY_MODEL_SYMBOLS: tuple[tuple[str, str, str], ...] = (
    ("mibs/ENTITY-MIB", "entPhysicalModelName", "column"),
    ("mibs/ENTITY-MIB", "entPhysicalClass", "column"),
    ("mibs/ENTITY-MIB", "entPhysicalContainedIn", "column"),
)
# RFC 4133 standard ENTITY-MIB numeric fallbacks so chassis model discovery
# still works when a deployment has not indexed the local MIB symbol table.
_ENTITY_STANDARD_OIDS: dict[str, str] = {
    "entPhysicalModelName": "1.3.6.1.2.1.47.1.1.1.1.13",
    "entPhysicalClass": "1.3.6.1.2.1.47.1.1.1.1.5",
    "entPhysicalContainedIn": "1.3.6.1.2.1.47.1.1.1.1.4",
}
_VENDOR_MODEL_SYMBOLS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "huawei": (
        ("mibs/huawei/HUAWEI-ENTITY-EXTENT-MIB", "hwEntitySystemModel", "scalar"),
        ("mibs/huawei/HUAWEI-DEVICE-EXT-MIB", "hwProductName", "scalar"),
        ("mibs/huawei/HUAWEI-DEVICE-EXT-MIB", "hwProductModel", "scalar"),
        ("mibs/huawei/HUAWEI-ENTITY-EXTENT-MIB", "hwEntityModel", "entity_table"),
        ("mibs/huawei/HUAWEI-ENTITY-EXTENT-MIB", "hwEntityModelName", "entity_table"),
    ),
    "ruijie": ( ("mibs/ruijie/RUIJIE-ENTITY-MIB", "ruijieDeviceHWVersion", "fixed_index_1"),),
}
# Verified from the pinned HUAWEI-ENTITY-EXTENT-MIB. Keep this numeric fallback
# because the device returns this scalar even when a deployment has not indexed
# the local MIB symbol into its database.
_HUAWEI_SYSTEM_MODEL_OID = "1.3.6.1.4.1.2011.5.25.31.6.5"
# These rules are keyed by the pinned LibreNMS OS definition, so a MIB that is
# only valid for one product family is never probed against every device from
# the same vendor.
_OS_MODEL_SYMBOLS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "ciscoepc": (("mibs/cisco/SA-HARDWARE-MIB", "saHwDescrModel", "fixed_index_0"),),
    "ciscosb": (("mibs/cisco/CISCOSB-Physicaldescription-MIB", "rlPhdUnitGenParamModelName", "fixed_index_1"),),
    "viptela": (("mibs/viptela/VIPTELA-OPER-SYSTEM", "systemStatusModel", "fixed_index_0"),),
    "clearpass": (("mibs/arubaos/CPPM-MIB", "cppmSystemModel", "fixed_index_0"),),
    "ruckuswireless": (("mibs/ruckus/RUCKUS-ZD-SYSTEM-MIB", "ruckusZDSystemModel", "fixed_index_0"),),
    "ruckuswireless-hotzone": (("mibs/ruckus/RUCKUS-HWINFO-MIB", "ruckusHwInfoModelNumber", "fixed_index_0"),),
    "ruckuswireless-unleashed": (("mibs/ruckus/RUCKUS-UNLEASHED-SYSTEM-MIB", "ruckusUnleashedSystemModel", "fixed_index_0"),),
    "airos-af-ltu": (("mibs/ubnt/UBNT-AFLTU-MIB", "afLTUDevModel", "fixed_index_0"),),
    "airos-af60": (("mibs/ubnt/UI-AF60-MIB", "af60DevModel", "fixed_index_1"),),
    "edgeos": (("mibs/ubnt/UBNT-EdgeMAX-MIB", "ubntModel", "fixed_index_0"),),
    "edgeos-ep": (("mibs/ubnt/UBNT-EdgeMAX-MIB", "ubntModel", "fixed_index_0"),),
    "edgeosolt": (("mibs/ubnt/UBNT-UFIBER-MIB", "ubntModel", "fixed_index_0"),),
    "drac": (("mibs/dell/IDRAC-MIB-SMIv2", "systemModelName", "fixed_index_0"),),
    "dell-rpdu": (("mibs/dell/DellrPDU-MIB", "rPDUIdentModelNumberD", "fixed_index_1"),),
    "ciena-sds": (("mibs/ciena/CIENA-CES-CHASSIS-MIB", "cienaCesChassisPartNumber", "fixed_index_0"),),
}
_OS_MODEL_VENDORS = {
    "ciscoepc": "Cisco",
    "ciscosb": "Cisco",
    "viptela": "Cisco",
    "clearpass": "Aruba",
    "ruckuswireless": "Ruckus",
    "ruckuswireless-hotzone": "Ruckus",
    "ruckuswireless-unleashed": "Ruckus",
    "airos-af-ltu": "Ubiquiti",
    "airos-af60": "Ubiquiti",
    "edgeos": "Ubiquiti",
    "edgeos-ep": "Ubiquiti",
    "edgeosolt": "Ubiquiti",
    "drac": "Dell",
    "dell-rpdu": "Dell",
    "ciena-sds": "Ciena",
}
_WALK_MAX_ROWS = 10000
_EMPTY_MODEL_VALUES = frozenset({"", "-", "--", "0", "unknown", "n/a", "na", "none", "not applicable", "not supported"})

def _entity_index(value: Any) -> int | None:
    text = str(value or "").strip().strip(".")
    if not re.fullmatch(r"\d+", text):
        return None
    index = int(text)
    return index if index > 0 else None

def _column_map(rows: Any) -> dict[int, str] | None:
    """Validate one complete walk and retain values by ENTITY-MIB index."""
    if not isinstance(rows, (list, tuple)) or not rows:
        return None
    if bool(getattr(rows, "truncated", False)) or len(rows) >= _WALK_MAX_ROWS:
        return None
    values: dict[int, str] = {}
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            return None
        index = _entity_index(row[0])
        if index is None:
            return None
        value = str(row[1] if row[1] is not None else "").strip()
        previous = values.get(index)
        if previous is not None and previous != value:
            return None
        values[index] = value
    return values or None

def _entity_integer(value: Any) -> int | None:
    text = str(value or "").strip().casefold()
    if not text:
        return None
    if text == "chassis":
        return 3
    if text == "stack":
        return 11
    if text.isdigit():
        return int(text)
    enum_match = re.fullmatch(r"[a-z][a-z0-9-]*\s*\(\s*(\d+)\s*\)", text)
    if enum_match:
        return int(enum_match.group(1))
    return None

def _parse_entity_columns( model_rows: Any,  class_rows: Any,  contained_in_rows: Any,) -> tuple[dict[int, str], dict[int, int], dict[int, int]] | None:
    models = _column_map(model_rows)
    classes = _column_map(class_rows)
    parents = _column_map(contained_in_rows)
    if models is None or classes is None or parents is None:
        return None
    parsed_classes: dict[int, int] = {}
    parsed_parents: dict[int, int] = {}
    for index, raw_class in classes.items():
        entity_class = _entity_integer(raw_class)
        if entity_class is None:
            return None
        parsed_classes[index] = entity_class
    for index, raw_parent in parents.items():
        parent = _entity_integer(raw_parent)
        if parent is None:
            return None
        parsed_parents[index] = parent
    return models, parsed_classes, parsed_parents

def _select_confirmed_chassis_indexes( class_rows: Any,  contained_in_rows: Any,) -> tuple[int, ...]:
    """Return unambiguous ENTITY-MIB chassis indexes for vendor tables."""
    classes = _column_map(class_rows)
    parents = _column_map(contained_in_rows)
    if classes is None or parents is None:
        return ()
    parsed_classes: dict[int, int] = {}
    parsed_parents: dict[int, int] = {}
    for index, raw_class in classes.items():
        entity_class = _entity_integer(raw_class)
        if entity_class is None:
            return ()
        parsed_classes[index] = entity_class
    for index, raw_parent in parents.items():
        parent = _entity_integer(raw_parent)
        if parent is None:
            return ()
        parsed_parents[index] = parent
    chassis = [index for index, entity_class in parsed_classes.items() if entity_class == 3]
    roots = [index for index in chassis if parsed_parents.get(index) == 0]
    if len(roots) == 1:
        return (roots[0],)
    if roots:
        return ()
    if len(chassis) == 1 and chassis[0] in parsed_parents:
        return (chassis[0],)
    return ()

def _top_level_chassis_indexes(classes: Mapping[int, int], parents: Mapping[int, int]) -> list[int]:
    """Return independent chassis rows reachable from root (including under virtual stack nodes)."""
    top_level: list[int] = []
    for index, entity_class in classes.items():
        if entity_class != 3:
            continue
        current = index
        seen: set[int] = {current}
        valid = False
        while True:
            parent = parents.get(current)
            if parent is None or parent < 0:
                break
            if parent == 0:
                valid = True
                break
            if parent in seen:
                break
            parent_class = classes.get(parent)
            if parent_class is None or parent_class == 3:
                break
            seen.add(parent)
            current = parent
        if valid:
            top_level.append(index)
    return top_level


def _select_chassis_model( model_rows: Any,  class_rows: Any,  contained_in_rows: Any,) -> str:
    """Select a model only when the ENTITY-MIB hierarchy identifies it safely."""
    parsed = _parse_entity_columns(model_rows, class_rows, contained_in_rows)
    if parsed is None:
        return ""
    models, classes, parents = parsed
    models = {index: model for index, model in models.items() if model.casefold() not in _EMPTY_MODEL_VALUES}
    chassis_indexes = [index for index, entity_class in classes.items() if entity_class == 3]
    if chassis_indexes:
        root_indexes = [index for index in chassis_indexes if parents.get(index) == 0]
        if root_indexes:
            root_models = {models.get(index, "") for index in root_indexes}
            return next(iter(root_models)) if len(root_models) == 1 else ""
        # Match chassis serial reader semantics: accept chassis members under a
        # virtual stack(11) or container ancestor when all top-level chassis agree.
        top_level_indexes = _top_level_chassis_indexes(classes, parents)
        if top_level_indexes:
            top_models = {models.get(index, "") for index in top_level_indexes}
            return next(iter(top_models)) if len(top_models) == 1 else ""
        # Without a root chassis, accept only one class-3 entity row. This
        # avoids treating a module or whichever row appeared first as chassis.
        if len(chassis_indexes) == 1 and chassis_indexes[0] in parents:
            model = models.get(chassis_indexes[0], "")
            return model if model else ""
        return ""
    # Some agents expose only a logical stack row. Use it only when no chassis
    # rows exist and all root stack entries agree on one non-empty model.
    root_stack_models = { models[index]  for index, entity_class in classes.items()  if entity_class == 11 and parents.get(index) == 0 and models.get(index, "")}
    return next(iter(root_stack_models)) if len(root_stack_models) == 1 else ""

def _walk_credential(settings: Mapping[str, Any], version: str) -> str | dict[str, str] | None:
    if version == "2c":
        return str(settings.get("community") or "") or None
    username = str(settings.get("username") or "")
    if not username:
        return None
    return {
        "username": username,
        "security_level": str(settings.get("security_level") or ""),
        "auth_password": str(settings.get("auth_password") or ""),
        "auth_protocol": str(settings.get("auth_method") or ""),
        "priv_password": str(settings.get("priv_password") or ""),
        "priv_protocol": str(settings.get("priv_method") or ""),
        "context_name": str(settings.get("context_name") or ""),
    }

def _probe_profile(settings: Mapping[str, Any]) -> tuple[str | dict[str, str], int, str] | None:
    version_value = str(settings.get("version") or "").strip().casefold()
    if version_value in {"2c", "v2c", "2"}:
        version = "2c"
    elif version_value in {"3", "v3", "snmpv3"}:
        version = "3"
    else:
        return None
    try:
        port = int(settings.get("port") or 161)
    except (TypeError, ValueError):
        return None
    credential = _walk_credential(settings, version)
    if credential is None or not 1 <= port <= 65535:
        return None
    return credential, port, version

async def _read_entity_columns( ip: str,  credential: str | dict[str, str],  port: int,  version: str,) -> tuple[str, tuple[int, ...]]:
    from services.snmp_service import SNMP_COLLECTION_TIMEOUT_SECONDS, _snmp_walk
    resolved = _resolve_model_symbols(_ENTITY_MODEL_SYMBOLS)
    for _path, symbol, kind in _ENTITY_MODEL_SYMBOLS:
        fallback_oid = _ENTITY_STANDARD_OIDS.get(symbol)
        if fallback_oid:
            resolved.setdefault(symbol, (fallback_oid, kind))
    oids = tuple(resolved[symbol][0] for _path, symbol, _kind in _ENTITY_MODEL_SYMBOLS if symbol in resolved)
    if len(oids) != len(_ENTITY_MODEL_SYMBOLS):
        return "", ()
    try:
        results = await asyncio.gather(
            *(
                _snmp_walk( ip,  credential,  oid,  port=port,  timeout=SNMP_COLLECTION_TIMEOUT_SECONDS,  max_rows=_WALK_MAX_ROWS,  version=version,  raise_on_error=True,)
                for oid in oids
            ),
            return_exceptions=True,
        )
    except asyncio.CancelledError:
        raise
    for result in results:
        if isinstance(result, asyncio.CancelledError):
            raise result
    model = _select_chassis_model(results[0], results[1], results[2])
    indexes = _select_confirmed_chassis_indexes(results[1], results[2])
    return model, indexes

def _resolve_model_symbols( symbols: tuple[tuple[str, str, str], ...],) -> dict[str, tuple[str, str]]:
    """Resolve MIB symbols only from the exact pinned LibreNMS MIB files."""
    if not symbols:
        return {}
    from database import get_db_connection
    from services.snmp_hardware_probe_service import _resolve_pinned_librenms_mib_symbol
    conn = get_db_connection()
    try:
        cache: dict[tuple[str, str], str] = {}
        resolved: dict[str, tuple[str, str]] = {}
        for mib_path, symbol, kind in symbols:
            oid = _resolve_pinned_librenms_mib_symbol(conn, mib_path, symbol, cache=cache)
            normalized = str(oid or "").strip().strip(".")
            if normalized and re.fullmatch(r"\d+(?:\.\d+)+", normalized):
                resolved[symbol] = (normalized, kind)
        return resolved
    except Exception:
        return {}
    finally:
        conn.close()

def _resolve_vendor_model_oids(vendor: str) -> dict[str, tuple[str, str]]:
    """Resolve vendor model symbols from the exact pinned MIB files."""
    return _resolve_model_symbols(_VENDOR_MODEL_SYMBOLS.get(vendor.casefold(), ()))

def _vendor_model_candidates( vendor: str,  resolved: Mapping[str, tuple[str, str]],  chassis_indexes: tuple[int, ...],) -> list[str]:
    return _model_candidates( _VENDOR_MODEL_SYMBOLS.get(vendor.casefold(), ()),  resolved,  chassis_indexes,)

def _model_candidates( symbols: tuple[tuple[str, str, str], ...],  resolved: Mapping[str, tuple[str, str]],  chassis_indexes: tuple[int, ...],) -> list[str]:
    candidates: list[str] = []
    for _mib_path, symbol, kind in symbols:
        entry = resolved.get(symbol)
        if not entry:
            continue
        oid, _resolved_kind = entry
        if kind == "scalar":
            candidates.append(f"{oid}.0")
        elif kind.startswith("fixed_index_"):
            index = kind.removeprefix("fixed_index_")
            if index.isdigit():
                candidates.append(f"{oid}.{int(index)}")
        elif kind == "entity_table":
            candidates.extend(f"{oid}.{index}" for index in chassis_indexes)
    return candidates

async def _read_vendor_model(
    ip: str,
    credential: str | dict[str, str],
    port: int,
    version: str,
    vendor: str,
    chassis_indexes: tuple[int, ...],
    *,
    symbols: tuple[tuple[str, str, str], ...] | None = None,
) -> str:
    selected_symbols = symbols if symbols is not None else _VENDOR_MODEL_SYMBOLS.get(vendor.casefold(), ())
    resolved = _resolve_model_symbols(selected_symbols)
    if ( vendor.casefold() == "huawei"  and any(symbol == "hwEntitySystemModel" and kind == "scalar" for _path, symbol, kind in selected_symbols)):
        resolved.setdefault("hwEntitySystemModel", (_HUAWEI_SYSTEM_MODEL_OID, "scalar"))
    candidates = _model_candidates(selected_symbols, resolved, chassis_indexes)
    if not candidates:
        return ""
    from services.snmp_service import SNMP_COLLECTION_TIMEOUT_SECONDS, coalesced_get_many_versioned
    from services.snmp_discovery_service import normalize_model_name, normalize_vendor
    try:
        values = await asyncio.wait_for( coalesced_get_many_versioned(ip, credential, candidates, port, version, consumer="entity_model"),  timeout=SNMP_COLLECTION_TIMEOUT_SECONDS,)
    except asyncio.CancelledError:
        raise
    except Exception:
        return ""
    canonical_vendor = normalize_vendor(vendor)
    for oid in candidates:
        value = str(values.get(oid.strip(".")) or "").strip()
        if value.casefold() not in _EMPTY_MODEL_VALUES:
            return normalize_model_name(canonical_vendor, value)
    return ""

async def read_chassis_model(ip: str, settings: Mapping[str, Any], vendor: str = "") -> str:
    """Read the standard ENTITY-MIB chassis model; return empty on uncertainty."""
    profile = _probe_profile(settings)
    if profile is None:
        return ""
    credential, port, version = profile
    chassis_model, _indexes = await _read_entity_columns(ip, credential, port, version)
    if not chassis_model:
        return ""
    from services.snmp_discovery_service import normalize_model_name, normalize_vendor
    # Review #48: normalize with the device's real vendor. Guessing the vendor
    # from the model string made vendor-prefix rules silently not apply.
    resolved_vendor = normalize_vendor(vendor) if str(vendor or "").strip() else normalize_vendor(chassis_model)
    return normalize_model_name(resolved_vendor, chassis_model)

async def read_device_model( ip: str,  settings: Mapping[str, Any],  vendor: Any,  *,  os_key: Any = "",) -> tuple[str, str]:
    """Read standard chassis identity first, then safe vendor model objects."""
    from services.snmp_discovery_service import normalize_model_name, normalize_vendor
    canonical_vendor = normalize_vendor(vendor)
    profile = _probe_profile(settings)
    if profile is None:
        return "", ""
    credential, port, version = profile
    entity_model, chassis_indexes = await _read_entity_columns(ip, credential, port, version)
    if entity_model:
        return normalize_model_name(canonical_vendor, entity_model), "entity_mib"
    normalized_os_key = str(os_key or "").strip().casefold()
    os_symbols = _OS_MODEL_SYMBOLS.get(normalized_os_key, ())
    os_vendor = _OS_MODEL_VENDORS.get(normalized_os_key, "")
    if os_symbols and os_vendor.casefold() == canonical_vendor.casefold():
        os_model = await _read_vendor_model( ip,  credential,  port,  version,  canonical_vendor,  chassis_indexes,  symbols=os_symbols,)
        if os_model:
            return os_model, "vendor_mib"
    if canonical_vendor.casefold() not in _VENDOR_MODEL_SYMBOLS:
        return "", ""
    vendor_model = await _read_vendor_model( ip, credential, port, version, canonical_vendor, chassis_indexes)
    return (vendor_model, "vendor_mib") if vendor_model else ("", "")
__all__ = ["read_chassis_model", "read_device_model"]
