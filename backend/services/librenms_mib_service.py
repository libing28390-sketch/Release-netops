"""LibreNMS Full MIB Repository Synchronizer and Parser Service.

Clones or pulls the official LibreNMS `mibs/` directory from GitHub
(https://github.com/librenms/librenms) using git sparse-checkout, then parses
all vendor MIB definition files into the Nexora SNMP MIB repository.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import time
from collections import ChainMap
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from database import get_db_connection
from services.snmp_mib_service import (
    OID_DECLARATION_KIND_PATTERN,
    OID_DECLARATION_START_PATTERN,
    STANDARD_ROOT_OIDS,
    mask_asn1_string_literals,
    parse_and_store_mib,
    resolve_oid_body,
    strip_asn1_comments,
)
from services.mib_repository_service import (
    LIBRENMS_SOURCE_ID,
    PARSER_VERSION,
    git_commit,
    iter_mib_files,
    new_id,
    relative_mib_path,
    sha256_file,
    utc_now,
    vendor_key_from_relative_path,
    vendor_name_from_key,
    write_manifest,
)

logger = logging.getLogger("librenms_mib_service")

BACKEND_DIR = Path(__file__).resolve().parent.parent
LIBRENMS_REPO_URL = "https://github.com/librenms/librenms.git"
# Runtime collectors and the explicit import action use this tracked snapshot.
# TARGET_DIR remains an optional scratch checkout for source-maintenance tools.
LIBRENMS_BUNDLE_DIR = BACKEND_DIR / "vendor" / "librenms"
TARGET_DIR = BACKEND_DIR / "data" / "librenms_repo"
MIBS_DIR = LIBRENMS_BUNDLE_DIR / "mibs"
SYMBOL_INDEX_MAX_PASSES = 8
MIB_CACHE_VERSION = "librenms-mib-import-v1"
LIBRENMS_SPARSE_PATHS = (
    "mibs/",
    "resources/definitions/os_detection/",
    "resources/definitions/os_discovery/",
    "LibreNMS/OS/",
    "includes/discovery/sensors/",
)

# Vendor folder name normalizer
VENDOR_DIR_MAP: dict[str, str] = {
    "cisco": "Cisco",
    "huawei": "Huawei",
    "h3c": "H3C",
    "comware": "H3C",
    "edgecore": "Edgecore",
    "edgecos": "Edgecore",
    "juniper": "Juniper",
    "arista": "Arista",
    "ruijie": "Ruijie",
    "dcn": "DCN",
    "dptech": "DPtech",
    "fiberhome": "FiberHome",
    "maipu": "Maipu",
    "nokia": "Nokia",
    "extreme": "Extreme Networks",
    "extreme-networks": "Extreme Networks",
    "ruckus": "Ruckus",
    "ubnt": "Ubiquiti",
    "ubiquiti": "Ubiquiti",
    "edgeswitch": "Ubiquiti",
    "allied": "Allied Telesis",
    "allied-telesis": "Allied Telesis",
    "awplus": "Allied Telesis",
    "fortinet": "Fortinet",
    "a10": "A10 Networks",
    "a10-networks": "A10 Networks",
    "mikrotik": "MikroTik",
    "paloalto": "Palo Alto",
    "paloaltonetworks": "Palo Alto",
    "palo-alto": "Palo Alto",
    "dell": "Dell",
    "hp": "HP",
    "hpe": "HPE",
    "aruba": "Aruba",
    "arubaos-cx": "Aruba",
    "f5": "F5",
    "checkpoint": "Check Point",
    "check-point": "Check Point",
    "hillstone": "Hillstone",
    "sophos": "Sophos",
    "sonicwall": "SonicWall",
    "barracuda": "Barracuda",
    "watchguard": "WatchGuard",
    "sangfor": "Sangfor",
    "venustech": "Venustech",
    "nsfocus": "NSFOCUS",
    "topsec": "Topsec",
    "qianxin": "Qi An Xin",
    "qi-an-xin": "Qi An Xin",
    "zte": "ZTE",
    "raisecom": "Raisecom",
    "raisecom-mibs": "Raisecom",
    "dlink": "D-Link",
    "d-link": "D-Link",
    "dlink_dgs1250": "D-Link",
    "tplink": "TP-Link",
    "tp-link": "TP-Link",
    "brocade": "Brocade",
    "ciena": "Ciena",
    "alcatel": "Alcatel-Lucent Enterprise",
    "alcatel-lucent-enterprise": "Alcatel-Lucent Enterprise",
    "zyxel": "Zyxel",
    "netgear": "Netgear",
    "rad": "RAD",
    "synology": "Synology",
    "qnap": "QNAP",
    "bdcom": "BDCOM",
    "nvidia": "NVIDIA",
    "mellanox": "NVIDIA",
    "cumulus": "NVIDIA",
    "citrix": "Citrix",
    "netscaler": "Citrix",
    "radware": "Radware",
    "alteonos": "Radware",
    "apc": "APC",
    "eaton": "Eaton",
    "powerware": "Eaton",
    "vertiv": "Vertiv",
    "liebert": "Vertiv",
    "raritan": "Raritan",
    "standard": "Standard",
    "rfc": "Standard",
    "net-snmp": "Standard",
    "iana": "Standard",
    "ietf": "Standard",
}


def normalize_vendor_from_dir(dir_name: str) -> str:
    key = dir_name.lower().strip()
    if key in VENDOR_DIR_MAP:
        return VENDOR_DIR_MAP[key]
    return dir_name.capitalize()


def _vendor_scope_token(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def _relative_mib_vendor_key(relative_path: str) -> str:
    normalized = str(relative_path or "").replace("\\", "/").strip("/")
    return vendor_key_from_relative_path(normalized)


def _vendor_in_scope(vendor_key: str, target_vendors: set[str] | None, target_tokens: set[str]) -> bool:
    if target_vendors is None:
        return True
    key = str(vendor_key or "standard").strip().lower()
    candidates = {
        key,
        vendor_name_from_key(key),
        normalize_vendor_from_dir(key),
    }
    return any(_vendor_scope_token(candidate) in target_tokens for candidate in candidates if candidate)


def fetch_librenms_mibs(target_dir: Path = TARGET_DIR) -> bool:
    """Clone or pull the LibreNMS MIB and OS discovery sources."""
    return fetch_librenms_sources(target_dir)


def fetch_librenms_sources(target_dir: Path = TARGET_DIR) -> bool:
    """Refresh a scratch upstream checkout for explicit source maintenance only.

    Device discovery and collection must use ``LIBRENMS_BUNDLE_DIR`` and never
    call this network-backed helper as part of a monitoring request.
    """
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    mibs_path = target_dir / "mibs"
    detection_path = target_dir / "resources" / "definitions" / "os_detection"
    discovery_path = target_dir / "resources" / "definitions" / "os_discovery"

    if (target_dir / ".git").exists():
        logger.info("Existing LibreNMS repository found at %s. Pulling latest updates...", target_dir)
        try:
            # Older Nexora checkouts may have been created for MIB import only.
            # Refresh their sparse patterns so the rule importer can see the
            # LibreNMS OS detection and discovery YAML as well.
            subprocess.run(
                ["git", "sparse-checkout", "set", "--no-cone", *LIBRENMS_SPARSE_PATHS],
                cwd=target_dir,
                check=True,
                capture_output=True,
                text=True,
            )
            # Existing source checkouts are not guaranteed to have an upstream
            # branch configured. Fetch the authoritative LibreNMS master and
            # update the source worktree directly; checkout refuses to replace
            # conflicting untracked files and tracked edits are never forced.
            dirty_tracked = subprocess.run(
                ["git", "status", "--porcelain", "--untracked-files=no"],
                cwd=target_dir,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            if dirty_tracked:
                logger.warning("LibreNMS source checkout has tracked edits; keeping the current revision")
                return mibs_path.exists() and detection_path.exists() and discovery_path.exists()
            subprocess.run(
                ["git", "fetch", "--depth", "1", "origin", "master"],
                cwd=target_dir,
                check=True,
                capture_output=True,
                text=True,
            )
            subprocess.run(
                ["git", "checkout", "--detach", "FETCH_HEAD"],
                cwd=target_dir,
                check=True,
                capture_output=True,
                text=True,
            )
            return mibs_path.exists() and detection_path.exists() and discovery_path.exists()
        except Exception as exc:
            logger.warning("LibreNMS source refresh failed: %s; using existing local sources", exc)
            return mibs_path.exists() and detection_path.exists() and discovery_path.exists()

    logger.info("Cloning LibreNMS repository (MIB and OS discovery sources) from %s...", LIBRENMS_REPO_URL)
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init"], cwd=target_dir, check=True, capture_output=True)
        subprocess.run(["git", "remote", "add", "origin", LIBRENMS_REPO_URL], cwd=target_dir, check=True, capture_output=True)
        subprocess.run(["git", "config", "core.sparseCheckout", "true"], cwd=target_dir, check=True, capture_output=True)
        sparse_file = target_dir / ".git" / "info" / "sparse-checkout"
        sparse_file.parent.mkdir(parents=True, exist_ok=True)
        sparse_file.write_text("".join(f"{path}\n" for path in LIBRENMS_SPARSE_PATHS), encoding="utf-8")
        subprocess.run(["git", "pull", "--depth", "1", "origin", "master"], cwd=target_dir, check=True, capture_output=True, text=True)
        logger.info("Successfully fetched LibreNMS sources to %s", target_dir)
        return mibs_path.exists() and detection_path.exists() and discovery_path.exists()
    except Exception as exc:
        logger.error("Failed to fetch LibreNMS sources: %s", exc)
        return False


def read_mib_text(file_path: Path) -> str:
    """Read a repository MIB using the common UTF-8/Latin-1 fallback."""
    try:
        return file_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return file_path.read_text(encoding="latin-1", errors="replace")


# Enterprise root OIDs shared across multiple vendor directories in the
# bundled LibreNMS MIB tree (for example, Ciena optical MIBs import `nortel`
# from Extreme Networks' NORTEL-MIB).
LIBRENMS_EXTRA_ROOT_OIDS: dict[str, str] = {
    "nortel": "1.3.6.1.4.1.562",
}

_INDEX_OID_DECLARATION_PATTERN = re.compile(
    r"\b([A-Za-z0-9_-]+)\s+"
    + OID_DECLARATION_KIND_PATTERN
    + r"\b(?:(?!^[ \t]*"
    + OID_DECLARATION_START_PATTERN
    + r")[\s\S])*?::=\s*\{\s*([^}]+)\s*\}",
    re.I | re.M,
)
_MIB_MODULE_HEADER_PATTERN = re.compile(
    r"\b([A-Za-z0-9_-]+)\s+DEFINITIONS\s*::=\s*BEGIN\b",
    re.I,
)
_MIB_IMPORTS_BLOCK_PATTERN = re.compile(r"\bIMPORTS\b([\s\S]*?);", re.I)
_MIB_IMPORT_CLAUSE_PATTERN = re.compile(
    r"([\s\S]*?)\bFROM\s+([A-Za-z0-9_-]+)",
    re.I,
)


def _strip_mib_comments(raw_text: str) -> str:
    return strip_asn1_comments(raw_text)


def _extract_mib_module_and_imports_from_structural_text(
    clean_text: str,
) -> tuple[str, dict[str, set[str]]]:
    header = _MIB_MODULE_HEADER_PATTERN.search(clean_text)
    module_name = header.group(1).strip() if header else ""
    imports_by_module: dict[str, set[str]] = {}
    for block in _MIB_IMPORTS_BLOCK_PATTERN.finditer(clean_text):
        for clause in _MIB_IMPORT_CLAUSE_PATTERN.finditer(block.group(1)):
            raw_symbols = clause.group(1)
            source_module = clause.group(2).strip()
            if not source_module:
                continue
            symbols = {
                token.strip()
                for token in re.split(r"[,\s]+", raw_symbols)
                if token.strip() and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", token.strip())
            }
            if symbols:
                imports_by_module.setdefault(source_module, set()).update(symbols)
    return module_name, imports_by_module


def extract_mib_module_and_imports(raw_text: str) -> tuple[str, dict[str, set[str]]]:
    """Extract the MIB module name and explicit `IMPORTS ... FROM <MODULE>` mapping."""
    structural_text = mask_asn1_string_literals(_strip_mib_comments(raw_text))
    return _extract_mib_module_and_imports_from_structural_text(structural_text)


def _extract_oid_definitions_from_structural_text(clean_text: str) -> dict[str, str]:
    body_text = re.sub(r"\b(?:IMPORTS|EXPORTS)\b[\s\S]*?;", "", clean_text, flags=re.I)
    return {
        match.group(1): match.group(2).strip()
        for match in _INDEX_OID_DECLARATION_PATTERN.finditer(body_text)
    }


def extract_oid_definitions(raw_text: str) -> dict[str, str]:
    """Extract only symbol-to-parent declarations for the fast index pass."""
    structural_text = mask_asn1_string_literals(_strip_mib_comments(raw_text))
    return _extract_oid_definitions_from_structural_text(structural_text)


def resolve_indexed_oid(raw_oid: str, symbols: Mapping[str, str]) -> str:
    """Resolve the same simple ASN.1 OID forms supported by MibParser."""
    resolved, _parent_oid = resolve_oid_body(raw_oid, symbols)
    return resolved


def _parse_mib_file_in_savepoint(conn: Any, parse_file) -> Any:
    """Keep one malformed MIB from leaving the shared import transaction aborted."""
    savepoint = "librenms_mib_file"
    conn.execute(f"SAVEPOINT {savepoint}")
    try:
        result = parse_file()
    except Exception as exc:
        try:
            conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        except Exception as recovery_exc:
            logger.warning(
                "MIB file savepoint recovery failed: %s",
                type(recovery_exc).__name__,
            )
            raise recovery_exc from exc
        raise
    try:
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
    except Exception as exc:
        try:
            conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        except Exception as recovery_exc:
            raise recovery_exc from exc
        raise
    return result


def build_symbol_index(
    files: list[Path],
    mibs_dir: Path,
    max_passes: int = SYMBOL_INDEX_MAX_PASSES,
) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """Build dependency symbols before persisting MIB nodes, including cross-dir IMPORTS."""
    vendor_file_records: dict[str, list[tuple[str, dict[str, str], dict[str, set[str]]]]] = {}
    root_file_records: list[tuple[str, dict[str, str]]] = []
    for file_path in files:
        try:
            raw_text = read_mib_text(file_path)
            if len(raw_text) < 20:
                continue
            structural_text = mask_asn1_string_literals(_strip_mib_comments(raw_text))
            module_name, imports_by_module = _extract_mib_module_and_imports_from_structural_text(
                structural_text
            )
            module_name = module_name or file_path.stem
            definitions = _extract_oid_definitions_from_structural_text(structural_text)
        except Exception as exc:
            logger.debug("Could not read MIB for dependency index %s: %s", file_path.name, exc)
            continue
        relative_path = relative_mib_path(file_path, mibs_dir)
        vendor_key = vendor_key_from_relative_path(relative_path)
        if "/" not in relative_path:
            root_file_records.append((module_name, definitions))
        else:
            vendor_file_records.setdefault(vendor_key, []).append(
                (module_name, definitions, imports_by_module)
            )

    global_symbols = {**STANDARD_ROOT_OIDS, **LIBRENMS_EXTRA_ROOT_OIDS}
    symbols_by_vendor: dict[str, dict[str, str]] = {
        vendor_key: {} for vendor_key in vendor_file_records
    }
    vendor_modules = {
        vendor_key: {module_name for module_name, _definitions, _imports in records if module_name}
        for vendor_key, records in vendor_file_records.items()
    }
    vendor_symbol_declarations: dict[str, dict[str, set[str]]] = {}
    for vendor_key, records in vendor_file_records.items():
        declarations: dict[str, set[str]] = {}
        for module_name, definitions, _imports in records:
            for name in definitions:
                declarations.setdefault(name, set()).add(module_name)
        vendor_symbol_declarations[vendor_key] = declarations
    vendor_symbol_conflicts = {
        vendor_key: {name for name, modules in declarations.items() if len(modules) > 1}
        for vendor_key, declarations in vendor_symbol_declarations.items()
    }
    vendor_module_symbols: dict[tuple[str, str], dict[str, str]] = {}
    module_symbols: dict[str, dict[str, str]] = {}
    pass_count = 0

    for pass_number in range(max(1, max_passes)):
        added = 0
        for module_name, definitions in root_file_records:
            for name, raw_oid in definitions.items():
                if name not in global_symbols:
                    oid = resolve_indexed_oid(raw_oid, global_symbols)
                    if oid:
                        global_symbols[name] = oid
                        if module_name:
                            module_symbols.setdefault(module_name, {})[name] = oid
                        added += 1
                elif module_name and name not in module_symbols.get(module_name, {}):
                    module_symbols.setdefault(module_name, {})[name] = global_symbols[name]

        for vendor_key, records in vendor_file_records.items():
            vendor_symbols = symbols_by_vendor[vendor_key]
            # Keep the shared symbol tables as a lazy overlay. Copying both
            # growing maps for every declaration made a full bundle scan
            # quadratic in the number of indexed symbols.
            scope_symbols = ChainMap(vendor_symbols, global_symbols)

            # Pull explicitly imported symbols from other vendor/standard modules
            # (e.g., Ciena NORTEL-OPTICAL-GENERIC-MIB importing `nortel` from
            # Extreme Networks' NORTEL-MIB) before resolving local declarations.
            for module_name, _definitions, imports_by_module in records:
                scoped_module_symbols = vendor_module_symbols.setdefault((vendor_key, module_name), {})
                for source_module, imported_names in imports_by_module.items():
                    resolved_from_module = vendor_module_symbols.get((vendor_key, source_module))
                    if resolved_from_module is None and source_module not in vendor_modules[vendor_key]:
                        resolved_from_module = module_symbols.get(source_module)
                    if not resolved_from_module:
                        continue
                    for sym_name in imported_names:
                        imported_oid = resolved_from_module.get(sym_name)
                        if imported_oid and sym_name in vendor_symbol_conflicts[vendor_key]:
                            scoped_module_symbols.setdefault(sym_name, imported_oid)
                            continue
                        if imported_oid and sym_name not in scope_symbols:
                            vendor_symbols[sym_name] = imported_oid
                            scope_symbols[sym_name] = imported_oid
                            added += 1

            for module_name, definitions, _imports_by_module in records:
                scoped_module_symbols = vendor_module_symbols.setdefault((vendor_key, module_name), {})
                module_resolution_scope: Mapping[str, str] = ChainMap(
                    scoped_module_symbols,
                    scope_symbols,
                )
                for name, raw_oid in definitions.items():
                    ambiguous_vendor_symbol = name in vendor_symbol_conflicts[vendor_key]
                    if name in scoped_module_symbols:
                        continue
                    if not ambiguous_vendor_symbol and name in vendor_symbols:
                        scoped_module_symbols.setdefault(name, vendor_symbols[name])
                        module_symbols.setdefault(module_name, {}).setdefault(name, vendor_symbols[name])
                        continue
                    if not ambiguous_vendor_symbol and name in global_symbols:
                        scoped_module_symbols.setdefault(name, global_symbols[name])
                        module_symbols.setdefault(module_name, {}).setdefault(name, global_symbols[name])
                        continue
                    resolution_scope = module_resolution_scope
                    if ambiguous_vendor_symbol:
                        # Mask the ambiguous name in every layer so it cannot
                        # resolve through itself; keep this path lazy as well.
                        resolution_scope = ChainMap(
                            {name: ""},
                            scoped_module_symbols,
                            scope_symbols,
                        )
                    oid = resolve_indexed_oid(raw_oid, resolution_scope)
                    if oid:
                        scoped_module_symbols[name] = oid
                        if not ambiguous_vendor_symbol:
                            module_symbols.setdefault(module_name, {}).setdefault(name, oid)
                            vendor_symbols[name] = oid
                            scope_symbols[name] = oid
                        added += 1

            for name in vendor_symbol_conflicts[vendor_key]:
                declaring_modules = vendor_symbol_declarations[vendor_key].get(name, set())
                module_oids = {
                    vendor_module_symbols.get((vendor_key, module_name), {}).get(name, "")
                    for module_name in declaring_modules
                }
                if declaring_modules and "" not in module_oids and len(module_oids) == 1 and name not in vendor_symbols:
                    shared_oid = next(iter(module_oids))
                    vendor_symbols[name] = shared_oid
                    scope_symbols[name] = shared_oid
                    added += 1

        pass_count = pass_number + 1
        logger.info("MIB dependency index pass %d: %d new symbols", pass_count, added)
        if added == 0:
            break

    logger.info(
        "MIB dependency index ready after %d pass(es): %d shared symbols, %d vendor scopes",
        pass_count,
        len(global_symbols),
        len(symbols_by_vendor),
    )
    return global_symbols, symbols_by_vendor


def _source_manifest_entries(mibs_path: Path) -> dict[str, tuple[str, int]] | None:
    """Read the pinned bundle manifest used as the source snapshot identity.

    The bundled source manifest records the inventory of the pinned MIB
    snapshot. The cache check separately hashes the current files because a
    local bundle can be edited without changing the upstream commit. A
    missing or malformed manifest disables the cache fast path. The fixed
    bundled directory also fails closed during import instead of scanning
    files that are not listed in its pinned manifest; caller-supplied MIB
    directories retain their existing scan behavior.
    """
    manifest_path = mibs_path.parent / "source-manifest.json"
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, TypeError):
        return None
    raw_entries = payload.get("mibs") if isinstance(payload, dict) else None
    if not isinstance(raw_entries, list):
        return None

    entries: dict[str, tuple[str, int]] = {}
    for item in raw_entries:
        if not isinstance(item, dict):
            return None
        bundle_path = str(item.get("bundle_path") or "").replace("\\", "/").strip("/")
        if bundle_path.startswith("mibs/"):
            relative_path = bundle_path[5:]
        else:
            relative_path = bundle_path
        file_hash = str(item.get("sha256") or "").strip().lower()
        try:
            file_size = int(item.get("size_bytes"))
        except (TypeError, ValueError):
            return None
        if not relative_path or len(file_hash) != 64 or file_size < 0:
            return None
        if relative_path in entries and entries[relative_path] != (file_hash, file_size):
            return None
        entries[relative_path] = (file_hash, file_size)
    return entries or None


def _manifest_whitelisted_files(
    mibs_path: Path,
    files: list[Path],
    manifest_entries: dict[str, tuple[str, int]],
) -> tuple[list[Path], int, list[str]]:
    """Keep only files explicitly present in the pinned bundle manifest."""
    allowed_paths = set(manifest_entries)
    discovered_paths = {relative_mib_path(path, mibs_path) for path in files}
    selected = [
        path for path in files
        if relative_mib_path(path, mibs_path) in allowed_paths
    ]
    missing_paths = sorted(allowed_paths - discovered_paths)
    return selected, len(files) - len(selected), missing_paths


def _row_value(row: Any, index: int, key: str | None = None) -> Any:
    """Read a tuple or PostgreSQL DictRow without coupling cache checks to it."""
    if row is None:
        return None
    if key is not None:
        try:
            return row[key]
        except (KeyError, IndexError, TypeError):
            pass
    try:
        return row[index]
    except (KeyError, IndexError, TypeError):
        return None


def _rules_dependency_is_current(
    conn: Any,
    *,
    source_commit: str,
    contract_version: str,
) -> bool:
    """Ensure a MIB cache cannot hide a rule source/contract change."""
    if not source_commit and not contract_version:
        return True
    try:
        rows = conn.execute(
            "SELECT source_commit, detection_json FROM snmp_librenms_rules "
            "WHERE id LIKE 'librenms-%' AND rule_status IN ('active', 'identity_only')"
        ).fetchall()
    except Exception:
        # A rules table missing from an incompletely migrated database must not
        # turn a potentially stale MIB catalog into a cache hit.
        return False
    if not rows:
        return False

    for row in rows:
        row_source_commit = str(_row_value(row, 0, "source_commit") or "")
        if source_commit and row_source_commit != source_commit:
            return False
        if contract_version:
            try:
                detection = json.loads(str(_row_value(row, 1, "detection_json") or "{}"))
            except (TypeError, ValueError):
                return False
            if str(detection.get("rule_contract_version") or "") != contract_version:
                return False
    return True


def _persistent_cache_marker(
    conn: Any,
    *,
    mibs_path: Path,
    files: list[Path],
    source_id: str,
    source_commit: str,
    rules_source_commit: str = "",
    rules_contract_version: str = "",
    max_files: int | None = None,
) -> dict[str, Any] | None:
    """Return the last completed snapshot when it is safe to reuse.

    The marker is entirely derived from durable PostgreSQL rows plus the
    pinned source manifest.  It is intentionally conservative: partial runs,
    parser changes, missing files, stale rule rows, duplicate active paths and
    missing node records force the normal importer path.  Unresolved OIDs are
    part of the stable parser output and are not a reason to repeat the same
    import when the source and parser inputs are unchanged.
    """
    if max_files is not None:
        return None
    manifest_entries = _source_manifest_entries(mibs_path)
    if not manifest_entries:
        return None
    relative_paths = {relative_mib_path(path, mibs_path) for path in files}
    if not relative_paths or not relative_paths.issubset(manifest_entries):
        return None

    source_row = conn.execute(
        "SELECT source_commit, file_count, status, error FROM snmp_mib_sources "
        "WHERE id = ? AND source_type = 'librenms' LIMIT 1",
        (source_id,),
    ).fetchone()
    if not source_row:
        return None
    if str(_row_value(source_row, 0, "source_commit") or "") != source_commit:
        return None
    if int(_row_value(source_row, 1, "file_count") or 0) != len(files):
        return None
    if str(_row_value(source_row, 2, "status") or "").lower() != "ready":
        return None
    if str(_row_value(source_row, 3, "error") or ""):
        return None
    if not _rules_dependency_is_current(
        conn,
        source_commit=rules_source_commit,
        contract_version=rules_contract_version,
    ):
        return None

    run_row = conn.execute(
        "SELECT id, total_nodes, zero_node_files, status, total_files, failed_files "
        "FROM snmp_mib_import_runs "
        "WHERE source_id = ? AND source_type = 'librenms' AND source_commit = ? "
        "AND parser_version = ? ORDER BY started_at DESC, updated_at DESC LIMIT 1",
        (source_id, source_commit, PARSER_VERSION),
    ).fetchone()
    if (
        not run_row
        or str(_row_value(run_row, 3, "status") or "") != "completed"
        or int(_row_value(run_row, 4, "total_files") or 0) != len(files)
        or int(_row_value(run_row, 5, "failed_files") or 0) != 0
    ):
        return None

    current_files: dict[str, str] = {}
    for file_path in files:
        relative_path = relative_mib_path(file_path, mibs_path)
        try:
            file_hash = sha256_file(file_path)
        except OSError:
            return None
        current_files[relative_path] = file_hash

    rows = conn.execute(
        "SELECT m.relative_path, m.sha256, m.parse_status, "
        "m.parser_version, m.source_commit, m.node_count, "
        "(SELECT COUNT(*) FROM snmp_mib_nodes AS n "
        " WHERE n.mib_id = m.id) AS node_record_count "
        "FROM snmp_mibs AS m "
        "WHERE m.source_type = 'librenms' AND m.source_id = ? AND m.is_active = 1 "
        "AND m.relative_path <> ''",
        (source_id,),
    ).fetchall()
    rows_by_path: dict[str, Any] = {}
    for row in rows:
        relative_path = str(_row_value(row, 0, "relative_path") or "")
        if relative_path in relative_paths:
            if relative_path in rows_by_path:
                return None
            rows_by_path[relative_path] = row
    if set(rows_by_path) != relative_paths:
        return None

    for relative_path in relative_paths:
        row = rows_by_path[relative_path]
        current_hash = current_files[relative_path]
        node_count = int(_row_value(row, 5, "node_count") or 0)
        node_record_count = int(_row_value(row, 6, "node_record_count") or 0)
        if str(_row_value(row, 1, "sha256") or "").strip().lower() != current_hash:
            return None
        if str(_row_value(row, 2, "parse_status") or "") not in {"parsed", "zero_node"}:
            return None
        if str(_row_value(row, 3, "parser_version") or "") != PARSER_VERSION:
            return None
        if str(_row_value(row, 4, "source_commit") or "") != source_commit:
            return None
        if node_record_count != node_count:
            return None

    return {
        "run_id": str(_row_value(run_row, 0, "id") or ""),
        "nodes": int(_row_value(run_row, 1, "total_nodes") or 0),
        "zero_node": int(_row_value(run_row, 2, "zero_node_files") or 0),
    }


def _acquire_import_lock(conn: Any, source_id: str) -> bool:
    """Serialize source initialization across backend workers."""
    conn.execute(
        "SELECT pg_advisory_lock(hashtext(?))",
        (f"nexora:{MIB_CACHE_VERSION}:{source_id}",),
    )
    return True


def _release_import_lock(conn: Any, source_id: str, held: bool) -> None:
    if not held:
        return
    try:
        conn.rollback()
    except Exception:
        pass
    try:
        conn.execute(
            "SELECT pg_advisory_unlock(hashtext(?))",
            (f"nexora:{MIB_CACHE_VERSION}:{source_id}",),
        )
        conn.commit()
    except Exception:
        # Closing a PostgreSQL session also releases a session advisory lock.
        # Keep this best-effort path free of a second exception that could hide
        # the original import failure.
        try:
            conn.rollback()
        except Exception:
            pass


def import_mibs_from_directory(
    mibs_dir: Path = MIBS_DIR,
    target_vendors: list[str] | None = None,
    max_files: int | None = None,
    retire_out_of_scope: bool = False,
    retire_missing_files: bool = True,
    rules_source_commit: str = "",
    rules_contract_version: str = "",
) -> dict[str, Any]:
    """Scan and parse a local LibreNMS snapshot into the MIB repository.

    A completed snapshot is reused across process restarts when its durable
    PostgreSQL marker still matches the pinned source and parser/rule
    dependencies.  The lock and marker are acquired before building the
    dependency symbol index so concurrent workers cannot duplicate the
    expensive initialization.
    """
    mibs_path = Path(mibs_dir).resolve()
    if not mibs_path.exists():
        logger.error("MIBs directory does not exist: %s", mibs_path)
        return {"success": False, "imported": 0, "errors": 1, "message": "MIBs directory not found"}

    start_time = time.time()
    now = utc_now()
    source_commit = git_commit(mibs_path.parent)
    source_id = LIBRENMS_SOURCE_ID
    target_vendors_set = None if target_vendors is None else {v.strip().lower() for v in target_vendors if v.strip()}
    target_vendor_tokens = {
        _vendor_scope_token(value)
        for value in target_vendors_set or set()
        if value
    }
    all_files = iter_mib_files(mibs_path)
    if mibs_path.resolve() == MIBS_DIR.resolve():
        bundle_manifest = _source_manifest_entries(mibs_path)
        if not bundle_manifest:
            logger.error("Pinned LibreNMS MIB bundle has no valid source manifest")
            return {
                "success": False,
                "imported": 0,
                "errors": 1,
                "message": "Pinned LibreNMS MIB manifest missing or invalid",
            }
        all_files, ignored_unlisted, missing_listed = _manifest_whitelisted_files(
            mibs_path,
            all_files,
            bundle_manifest,
        )
        if missing_listed:
            logger.error(
                "Pinned LibreNMS MIB bundle is incomplete: %d manifest file(s) are missing",
                len(missing_listed),
            )
            return {
                "success": False,
                "imported": 0,
                "errors": 1,
                "message": (
                    "Pinned LibreNMS MIB bundle is incomplete: "
                    f"{len(missing_listed)} manifest file(s) are missing"
                ),
            }
        if ignored_unlisted:
            logger.warning(
                "Ignoring %d MIB file(s) absent from the pinned LibreNMS source manifest",
                ignored_unlisted,
            )
    files = [
        path
        for path in all_files
        if _vendor_in_scope(
            _relative_mib_vendor_key(relative_mib_path(path, mibs_path)),
            target_vendors_set,
            target_vendor_tokens,
        )
    ]
    if max_files is not None:
        files = files[: max(0, max_files)]

    conn = get_db_connection()
    lock_held = False
    run_id = new_id("mib-run")
    manifest_entries: list[dict[str, Any]] = []
    seen_relative_paths: set[str] = set()
    deactivated_files = 0
    stats = {
        "total_files": len(files),
        "processed_files": 0,
        "imported_files": 0,
        "updated_files": 0,
        "skipped_files": 0,
        "failed_files": 0,
        "duplicate_files": 0,
        "zero_node_files": 0,
        "total_nodes": 0,
    }

    def _value(row, key: str, index: int = 0):
        if row is None:
            return None
        if isinstance(row, tuple):
            return row[index]
        return row[key]

    def _upsert_source() -> None:
        source_row = conn.execute("SELECT id FROM snmp_mib_sources WHERE id = ?", (source_id,)).fetchone()
        if source_row:
            conn.execute(
                "UPDATE snmp_mib_sources SET source_commit = ?, root_path = ?, file_count = ?, "
                "status = 'ready', error = '', updated_at = ? WHERE id = ?",
                (source_commit, str(mibs_path.resolve()), len(files), now, source_id),
            )
        else:
            conn.execute(
                "INSERT INTO snmp_mib_sources "
                "(id, source_type, source_name, source_commit, root_path, manifest_path, file_count, status, error, created_at, updated_at) "
                "VALUES (?, 'librenms', 'librenms', ?, ?, '', ?, 'ready', '', ?, ?)",
                (source_id, source_commit, str(mibs_path.resolve()), len(files), now, now),
            )

    def _record_item(
        *,
        file_path: Path,
        relative_path: str,
        vendor_key: str,
        vendor_name: str,
        file_hash: str,
        file_size: int,
        status: str,
        mib_id: str = "",
        module_name: str = "",
        node_count: int = 0,
        error: str = "",
    ) -> None:
        conn.execute(
            "INSERT INTO snmp_mib_import_items "
            "(id, run_id, source_id, relative_path, vendor_key, vendor_name, filename, sha256, file_size, "
            "raw_file_path, status, mib_id, module_name, node_count, error, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                new_id("mib-item"),
                run_id,
                source_id,
                relative_path,
                vendor_key,
                vendor_name,
                file_path.name,
                file_hash,
                file_size,
                str(file_path.resolve()),
                status,
                mib_id,
                module_name,
                node_count,
                error,
                now,
                utc_now(),
            ),
        )

    def _update_run(status: str = "running", error: str = "", current_path: str = "") -> None:
        completed_at = utc_now() if status in {"completed", "failed"} else ""
        conn.execute(
            "UPDATE snmp_mib_import_runs SET status = ?, total_files = ?, processed_files = ?, "
            "imported_files = ?, updated_files = ?, skipped_files = ?, failed_files = ?, "
            "duplicate_files = ?, zero_node_files = ?, total_nodes = ?, current_path = ?, error = ?, "
            "completed_at = ?, updated_at = ? WHERE id = ?",
            (
                status,
                stats["total_files"],
                stats["processed_files"],
                stats["imported_files"],
                stats["updated_files"],
                stats["skipped_files"],
                stats["failed_files"],
                stats["duplicate_files"],
                stats["zero_node_files"],
                stats["total_nodes"],
                current_path,
                error,
                completed_at,
                utc_now(),
                run_id,
            ),
        )

    def _path_is_in_scope(relative_path: str) -> bool:
        return _vendor_in_scope(
            _relative_mib_vendor_key(relative_path),
            target_vendors_set,
            target_vendor_tokens,
        )

    def _deactivate_missing_files() -> int:
        """Retire removed upstream files without touching uploads or built-ins."""
        if max_files is not None or not retire_missing_files or not files:
            return 0
        rows = conn.execute(
            "SELECT id, relative_path FROM snmp_mibs "
            "WHERE source_type = 'librenms' AND is_active = 1 AND relative_path <> ''"
        ).fetchall()
        retired = 0
        retired_at = utc_now()
        for row in rows:
            mib_id = str(_value(row, "id", 0) or "")
            relative_path = str(_value(row, "relative_path", 1) or "")
            if not mib_id or not _path_is_in_scope(relative_path) or relative_path in seen_relative_paths:
                continue
            conn.execute(
                "UPDATE snmp_mibs SET is_active = 0, updated_at = ? WHERE id = ?",
                (retired_at, mib_id),
            )
            retired += 1
        return retired

    def _deactivate_out_of_scope_files() -> int:
        """Retire prior LibreNMS vendor rows excluded by a restricted full sync."""
        if target_vendors_set is None or not retire_out_of_scope:
            return 0
        rows = conn.execute(
            "SELECT id, relative_path, vendor FROM snmp_mibs "
            "WHERE source_type = 'librenms' AND is_active = 1"
        ).fetchall()
        retired = 0
        retired_at = utc_now()
        for row in rows:
            mib_id = str(_value(row, "id", 0) or "")
            relative_path = str(_value(row, "relative_path", 1) or "")
            vendor_name = str(_value(row, "vendor", 2) or "")
            in_scope = _path_is_in_scope(relative_path) if relative_path else _vendor_in_scope(
                vendor_name,
                target_vendors_set,
                target_vendor_tokens,
            )
            if not mib_id or in_scope:
                continue
            conn.execute(
                "UPDATE snmp_mibs SET is_active = 0, updated_at = ? WHERE id = ?",
                (retired_at, mib_id),
            )
            retired += 1
        return retired

    try:
        lock_held = _acquire_import_lock(conn, source_id)
        cache_marker = _persistent_cache_marker(
            conn,
            mibs_path=mibs_path,
            files=files,
            source_id=source_id,
            source_commit=source_commit,
            rules_source_commit=rules_source_commit,
            rules_contract_version=rules_contract_version,
            max_files=max_files,
        )
        if cache_marker is not None:
            logger.info(
                "Reusing completed LibreNMS MIB snapshot %s (%d files, parser %s)",
                cache_marker["run_id"],
                len(files),
                PARSER_VERSION,
            )
            return {
                "success": True,
                "cached": True,
                "run_id": cache_marker["run_id"],
                "source_id": source_id,
                "source_commit": source_commit,
                "imported": 0,
                "updated": 0,
                "processed": 0,
                "total_files": len(files),
                "nodes": cache_marker["nodes"],
                "errors": 0,
                "skipped": len(files),
                "duplicates": len(files),
                "zero_node": cache_marker["zero_node"],
                "deactivated": 0,
                "deactivated_out_of_scope": 0,
                "elapsed_seconds": round(time.time() - start_time, 2),
            }

        logger.info("Scanning %d MIB candidates in %s...", len(files), mibs_path)
        _upsert_source()
        conn.execute(
            "INSERT INTO snmp_mib_import_runs "
            "(id, source_id, source_type, source_commit, source_path, parser_version, status, total_files, started_at, created_at, updated_at) "
            "VALUES (?, ?, 'librenms', ?, ?, ?, 'running', ?, ?, ?, ?)",
            (run_id, source_id, source_commit, str(mibs_path.resolve()), PARSER_VERSION, len(files), now, now, now),
        )
        conn.commit()

        # Build the dependency index only after the durable cache check and
        # while the session advisory lock is held.
        global_symbols, symbols_by_vendor = build_symbol_index(all_files, mibs_path)

        for file_path in files:
            relative_path = relative_mib_path(file_path, mibs_path)
            seen_relative_paths.add(relative_path)
            vendor_key = _relative_mib_vendor_key(relative_path)
            vendor_name = VENDOR_DIR_MAP.get(vendor_key.lower()) or vendor_name_from_key(vendor_key)
            file_hash = sha256_file(file_path)
            file_size = file_path.stat().st_size
            manifest_entries.append(
                {
                    "relative_path": relative_path,
                    "vendor_key": vendor_key,
                    "vendor_name": vendor_name,
                    "sha256": file_hash,
                    "file_size": file_size,
                }
            )

            try:
                exact_row = conn.execute(
                    "SELECT m.id, m.name, m.node_count, m.parse_status, "
                    "m.parser_version, m.source_commit, "
                    "(SELECT COUNT(*) FROM snmp_mib_nodes AS n "
                    " WHERE n.mib_id = m.id AND TRIM(COALESCE(n.oid, '')) <> '') AS resolved_node_count "
                    "FROM snmp_mibs AS m "
                    "WHERE m.source_type = 'librenms' AND m.is_active = 1 "
                    "AND m.relative_path = ? AND m.sha256 = ? "
                    "ORDER BY CASE WHEN m.source_id = ? THEN 0 ELSE 1 END, m.updated_at DESC LIMIT 1",
                    (relative_path, file_hash, source_id),
                ).fetchone()
                exact_mib_id = str(_value(exact_row, "id", 0) or "") if exact_row else ""
                exact_node_count = int(_value(exact_row, "node_count", 2) or 0) if exact_row else 0
                exact_resolved_count = int(_value(exact_row, "resolved_node_count", 6) or 0) if exact_row else 0
                needs_oid_repair = bool(exact_row and exact_node_count > 0 and exact_resolved_count < exact_node_count)
                exact_is_current = bool(
                    exact_row
                    and str(_value(exact_row, "parser_version", 4) or "") == PARSER_VERSION
                    and str(_value(exact_row, "source_commit", 5) or "") == source_commit
                )
                if exact_is_current and str(_value(exact_row, "parse_status", 3) or "") in {"parsed", "zero_node"} and not needs_oid_repair:
                    mib_id = str(_value(exact_row, "id", 0))
                    node_count = int(_value(exact_row, "node_count", 2) or 0)
                    stats["processed_files"] += 1
                    stats["skipped_files"] += 1
                    stats["duplicate_files"] += 1
                    stats["total_nodes"] += node_count
                    stats["zero_node_files"] += int(node_count == 0)
                    _record_item(
                        file_path=file_path,
                        relative_path=relative_path,
                        vendor_key=vendor_key,
                        vendor_name=vendor_name,
                        file_hash=file_hash,
                        file_size=file_size,
                        status="skipped_existing",
                        mib_id=mib_id,
                        module_name=str(_value(exact_row, "name", 1) or ""),
                        node_count=node_count,
                    )
                    continue

                path_row = conn.execute(
                    "SELECT m.id, m.name, m.node_count, m.parse_status, "
                    "(SELECT COUNT(*) FROM snmp_mib_nodes AS n "
                    " WHERE n.mib_id = m.id AND TRIM(COALESCE(n.oid, '')) <> '') AS resolved_node_count "
                    "FROM snmp_mibs AS m "
                    "WHERE m.source_type = 'librenms' AND m.relative_path = ? "
                    "ORDER BY m.is_active DESC, CASE WHEN m.source_id = ? THEN 0 ELSE 1 END, "
                    "m.updated_at DESC LIMIT 1",
                    (relative_path, source_id),
                ).fetchone()
                path_mib_id = str(_value(path_row, "id", 0) or "") if path_row else ""

                legacy_row = conn.execute(
                    "SELECT id FROM snmp_mibs WHERE source_id = '' AND source_type = 'librenms' "
                    "AND filename = ? AND LOWER(vendor) = LOWER(?) ORDER BY updated_at DESC LIMIT 1",
                    (file_path.name, vendor_name),
                ).fetchone()
                existing_id = (
                    exact_mib_id
                    if needs_oid_repair
                    else (path_mib_id or str(_value(legacy_row, "id", 0) or ""))
                )

                raw_text = read_mib_text(file_path)

                if not raw_text or len(raw_text) < 20:
                    stats["processed_files"] += 1
                    stats["skipped_files"] += 1
                    _record_item(
                        file_path=file_path,
                        relative_path=relative_path,
                        vendor_key=vendor_key,
                        vendor_name=vendor_name,
                        file_hash=file_hash,
                        file_size=file_size,
                        status="skipped_empty",
                        error="empty_or_too_small",
                    )
                    continue

                if not existing_id:
                    builtin_row = conn.execute(
                        "SELECT id FROM snmp_mibs WHERE source_type = 'builtin' AND is_active = 1 "
                        "AND LOWER(filename) = LOWER(?) AND LOWER(vendor) = LOWER(?) AND sha256 = ? "
                        "ORDER BY updated_at DESC LIMIT 1",
                        (file_path.name, vendor_name, file_hash),
                    ).fetchone()
                    existing_id = str(_value(builtin_row, "id", 0)) if builtin_row else ""

                vendor_symbols = dict(global_symbols)
                vendor_symbols.update(symbols_by_vendor.get(vendor_key, {}))
                result = _parse_mib_file_in_savepoint(
                    conn,
                    lambda: parse_and_store_mib(
                        conn,
                        filename=file_path.name,
                        raw_text=raw_text,
                        vendor=vendor_name,
                        source_type="librenms",
                        description=f"Official LibreNMS MIB for {vendor_name} ({relative_path})",
                        external_symbols=vendor_symbols,
                        source_id=source_id,
                        source_commit=source_commit,
                        relative_path=relative_path,
                        raw_file_path=str(file_path.resolve()),
                        sha256=file_hash,
                        import_run_id=run_id,
                        parser_version=PARSER_VERSION,
                        store_content=False,
                        existing_id=existing_id,
                    ),
                )

                node_count = int(result.get("node_count", 0) or 0)
                stats["processed_files"] += 1
                stats["total_nodes"] += node_count
                stats["zero_node_files"] += int(node_count == 0)
                parse_failed = str(result.get("parse_status") or "") == "failed"
                if existing_id:
                    stats["updated_files"] += 1
                    item_status = "updated"
                else:
                    stats["imported_files"] += 1
                    item_status = "imported"
                if node_count == 0:
                    item_status = "zero_node"
                if parse_failed:
                    stats["failed_files"] += 1
                    item_status = "failed"
                _record_item(
                    file_path=file_path,
                    relative_path=relative_path,
                    vendor_key=vendor_key,
                    vendor_name=vendor_name,
                    file_hash=file_hash,
                    file_size=file_size,
                    status=item_status,
                    error="unresolved_oid_nodes" if parse_failed else "",
                    mib_id=str(result.get("id", "")),
                    module_name=str(result.get("name", "")),
                    node_count=node_count,
                )
            except Exception as exc:
                stats["processed_files"] += 1
                stats["failed_files"] += 1
                _record_item(
                    file_path=file_path,
                    relative_path=relative_path,
                    vendor_key=vendor_key,
                    vendor_name=vendor_name,
                    file_hash=file_hash,
                    file_size=file_size,
                    status="failed",
                    error=str(exc)[:2000],
                )
                logger.warning("Failed parsing MIB %s: %s", relative_path, exc)

            if stats["processed_files"] % 50 == 0:
                _update_run(current_path=relative_path)
                conn.commit()
                logger.info(
                    "Processed %d/%d MIB files (%d nodes, %d failures)",
                    stats["processed_files"],
                    stats["total_files"],
                    stats["total_nodes"],
                    stats["failed_files"],
                )

        deactivated_files = _deactivate_missing_files()
        deactivated_out_of_scope = _deactivate_out_of_scope_files()
        if deactivated_files:
            logger.info("Retired %d MIB files removed from the current LibreNMS snapshot", deactivated_files)
        if deactivated_out_of_scope:
            logger.info("Retired %d LibreNMS MIBs from vendors outside the platform scope", deactivated_out_of_scope)

        manifest_path = write_manifest(
            source_type="librenms",
            source_name="librenms",
            source_commit=source_commit,
            source_root=mibs_path,
            files=manifest_entries,
        )
        conn.execute(
            "UPDATE snmp_mib_sources SET manifest_path = ?, file_count = ?, updated_at = ? WHERE id = ?",
            (str(manifest_path), len(manifest_entries), utc_now(), source_id),
        )
        _update_run(status="completed", current_path="")
        conn.commit()
    except Exception as exc:
        logger.exception("MIB import run %s failed", run_id)
        _update_run(status="failed", error=str(exc)[:2000])
        conn.commit()
        raise
    finally:
        _release_import_lock(conn, source_id, lock_held)
        conn.close()

    elapsed = time.time() - start_time
    logger.info(
        "Import completed in %.2fs: %d files processed, %d new, %d updated, %d skipped, %d failed, %d zero-node",
        elapsed,
        stats["processed_files"],
        stats["imported_files"],
        stats["updated_files"],
        stats["skipped_files"],
        stats["failed_files"],
        stats["zero_node_files"],
    )

    return {
        "success": stats["failed_files"] == 0,
        "run_id": run_id,
        "source_id": source_id,
        "source_commit": source_commit,
        "imported": stats["imported_files"],
        "updated": stats["updated_files"],
        "processed": stats["processed_files"],
        "total_files": stats["total_files"],
        "nodes": stats["total_nodes"],
        "errors": stats["failed_files"],
        "skipped": stats["skipped_files"],
        "duplicates": stats["duplicate_files"],
        "zero_node": stats["zero_node_files"],
        "deactivated": deactivated_files,
        "deactivated_out_of_scope": deactivated_out_of_scope,
        "elapsed_seconds": round(elapsed, 2),
    }
