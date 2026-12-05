"""SNMP MIB Repository and ASN.1 Symbol Node Parser Service.

Parses RFC standard and multi-vendor proprietary MIB definition files (.mib, .my, .txt),
extracts OID symbols, SYNTAX types, and descriptions, and provides fast search
and OID-to-metric mappings.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from database import get_db_connection
from services.mib_repository_service import PARSER_VERSION

logger = logging.getLogger(__name__)
MAX_MIB_FILE_SIZE_BYTES = 8 * 1024 * 1024
MAX_MIB_DECLARATIONS = 100_000
MAX_MIB_OID_RESOLUTION_PASSES = 256
OID_DECLARATION_KIND_PATTERN = (
    r"(?:MODULE-IDENTITY|OBJECT-IDENTITY|OBJECT\s+IDENTIFIER|OBJECT-TYPE|"
    r"NOTIFICATION-TYPE|MODULE-COMPLIANCE|OBJECT-GROUP|NOTIFICATION-GROUP)"
)
OID_DECLARATION_START_PATTERN = (
    r"[A-Za-z0-9_-]+\s+" + OID_DECLARATION_KIND_PATTERN + r"\b"
)

# Standard well-known root OID symbol mappings
STANDARD_ROOT_OIDS: dict[str, str] = {
    "iso": "1",
    "org": "1.3",
    "dod": "1.3.6",
    "internet": "1.3.6.1",
    "directory": "1.3.6.1.1",
    "mgmt": "1.3.6.1.2",
    "mib-2": "1.3.6.1.2.1",
    "transmission": "1.3.6.1.2.1.10",
    "experimental": "1.3.6.1.3",
    "private": "1.3.6.1.4",
    "enterprises": "1.3.6.1.4.1",
    "snmpV2": "1.3.6.1.6",
    "snmpModules": "1.3.6.1.6.3",
    # MIB-2 Subtrees
    "system": "1.3.6.1.2.1.1",
    "interfaces": "1.3.6.1.2.1.2",
    "ifTable": "1.3.6.1.2.1.2.2",
    "ifEntry": "1.3.6.1.2.1.2.2.1",
    "at": "1.3.6.1.2.1.3",
    "ip": "1.3.6.1.2.1.4",
    "icmp": "1.3.6.1.2.1.5",
    "tcp": "1.3.6.1.2.1.6",
    "udp": "1.3.6.1.2.1.7",
    "egp": "1.3.6.1.2.1.8",
    "snmp": "1.3.6.1.2.1.11",
    "host": "1.3.6.1.2.1.25",
    "ifMIB": "1.3.6.1.2.1.31",
    "ifMIBObjects": "1.3.6.1.2.1.31.1",
    "ifXTable": "1.3.6.1.2.1.31.1.1",
    "ifXEntry": "1.3.6.1.2.1.31.1.1.1",
    "entityMIB": "1.3.6.1.2.1.47",
    "entitySensorMIB": "1.3.6.1.2.1.99",
    # Cisco Enterprise SMI
    "cisco": "1.3.6.1.4.1.9",
    "ciscoProducts": "1.3.6.1.4.1.9.1",
    "ciscoLocal": "1.3.6.1.4.1.9.2",
    "ciscoTemporary": "1.3.6.1.4.1.9.3",
    "ciscoExperiment": "1.3.6.1.4.1.9.7",
    "ciscoAdmin": "1.3.6.1.4.1.9.8",
    "ciscoMgmt": "1.3.6.1.4.1.9.9",
    "ciscoModules": "1.3.6.1.4.1.9.12",
    # Huawei Enterprise SMI
    "huawei": "1.3.6.1.4.1.2011",
    "huaweiMgmt": "1.3.6.1.4.1.2011.5",
    "hwDatacomm": "1.3.6.1.4.1.2011.5.25",
    "huaweiUtility": "1.3.6.1.4.1.2011.6",
    # H3C Enterprise SMI
    "hh3c": "1.3.6.1.4.1.25506",
    "hh3cCommon": "1.3.6.1.4.1.25506.2",
    "hh3cEntities": "1.3.6.1.4.1.25506.2.6",
    "h3c": "1.3.6.1.4.1.2011.10",
    # Arista Enterprise SMI
    "arista": "1.3.6.1.4.1.30065",
    "aristaProducts": "1.3.6.1.4.1.30065.1",
    "aristaModules": "1.3.6.1.4.1.30065.2",
    "aristaMibs": "1.3.6.1.4.1.30065.3",
    "aristaExperiment": "1.3.6.1.4.1.30065.4",
    # Juniper Enterprise SMI
    "juniperMIB": "1.3.6.1.4.1.2636",
    "jnxProducts": "1.3.6.1.4.1.2636.1",
    "jnxServices": "1.3.6.1.4.1.2636.2",
    "jnxMibs": "1.3.6.1.4.1.2636.3",
    "jnxExperiment": "1.3.6.1.4.1.2636.4",
    # Ruijie Enterprise SMI
    "ruijie": "1.3.6.1.4.1.4881",
    "ruijieProducts": "1.3.6.1.4.1.4881.1",
    "ruijieModules": "1.3.6.1.4.1.4881.1.1",
    # Other Vendors
    "zte": "1.3.6.1.4.1.3902",
    "raisecom": "1.3.6.1.4.1.8886",
    "fortinet": "1.3.6.1.4.1.12356",
    "fnCoreMib": "1.3.6.1.4.1.12356.100",
    "fnFortiGateMib": "1.3.6.1.4.1.12356.101",
    "dell": "1.3.6.1.4.1.674",
    "hp": "1.3.6.1.4.1.11",
    "hpicfObjects": "1.3.6.1.4.1.11.2.14.11.5",
    "mikrotik": "1.3.6.1.4.1.14988",
    "maipu": "1.3.6.1.4.1.5651",
    "dptech": "1.3.6.1.4.1.35084",
    "f5": "1.3.6.1.4.1.3375",
    "checkpoint": "1.3.6.1.4.1.2620",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def strip_asn1_comments(text: str) -> str:
    """Remove ASN.1 comments while preserving quoted strings and source offsets."""
    output = list(text)
    index = 0
    in_string = False
    while index < len(text):
        char = text[index]
        if in_string:
            if char == '"':
                if index + 1 < len(text) and text[index + 1] == '"':
                    index += 2
                    continue
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            index += 1
            continue
        if text.startswith("--", index):
            line_end = text.find("\n", index + 2)
            if line_end < 0:
                line_end = len(text)
            comment_end = text.find("--", index + 2, line_end)
            end = comment_end + 2 if comment_end >= 0 else line_end
            for offset in range(index, end):
                if output[offset] not in "\r\n":
                    output[offset] = " "
            index = end
            continue
        index += 1
    return "".join(output)


def mask_asn1_string_literals(text: str) -> str:
    """Mask string contents for structural scans without changing offsets."""
    output = list(text)
    index = 0
    in_string = False
    while index < len(text):
        char = text[index]
        if char == '"':
            if in_string and index + 1 < len(text) and text[index + 1] == '"':
                output[index] = output[index + 1] = " "
                index += 2
                continue
            in_string = not in_string
            output[index] = " "
            index += 1
            continue
        if in_string and char not in "\r\n":
            output[index] = " "
        index += 1
    return "".join(output)


def resolve_oid_body(body: str, symbols: Mapping[str, str]) -> tuple[str, str]:
    """Resolve numeric/symbolic OID arcs; reject every unknown or conflicting token."""
    tokens = body.replace("{", " ").replace("}", " ").split()
    if not tokens:
        return "", ""

    def numeric_oid(value: Any) -> str:
        raw = str(value or "").strip().strip(".")
        return raw if re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", raw) else ""

    if all(token.isdigit() for token in tokens):
        full_oid = ".".join(tokens)
        return full_oid, ".".join(tokens[:-1])

    first = re.fullmatch(r"([A-Za-z0-9_-]+)(?:\(([0-9]+)\))?", tokens[0])
    if not first:
        return "", ""
    parent_name, declared_number = first.groups()
    if tokens[0].isdigit():
        current_oid = tokens[0]
    else:
        current_oid = numeric_oid(symbols.get(parent_name, ""))
        if not current_oid:
            return "", ""
        if declared_number is not None and current_oid.split(".")[-1] != declared_number:
            return "", ""

    for token in tokens[1:]:
        if token.isdigit():
            current_oid = f"{current_oid}.{token}"
            continue
        named_arc = re.fullmatch(r"([A-Za-z0-9_-]+)\(([0-9]+)\)", token)
        if named_arc:
            arc_name, arc_number = named_arc.groups()
            expected = f"{current_oid}.{arc_number}"
            known_oid = numeric_oid(symbols.get(arc_name, ""))
            if known_oid and known_oid != expected:
                return "", ""
            current_oid = expected
            continue
        symbol_oid = numeric_oid(symbols.get(token, ""))
        if not symbol_oid or not symbol_oid.startswith(current_oid + "."):
            return "", ""
        current_oid = symbol_oid

    return current_oid, ".".join(current_oid.split(".")[:-1])


def detect_vendor_from_name(name: str, content: str = "") -> str:
    """Infer vendor from the file/module identity before descriptive text."""
    name_text = str(name or "").upper()
    content_text = str(content or "")[:2000]
    module_match = re.search(
        r"\b([A-Za-z0-9_-]+)\s+DEFINITIONS\s*::=\s*BEGIN\b",
        mask_asn1_string_literals(strip_asn1_comments(content_text)),
        re.I,
    )
    module_text = module_match.group(1).upper() if module_match else ""

    def vendor_hint(text: str) -> str:
        if "HH3C" in text or "H3C" in text or "COMWARE" in text:
            return "H3C"
        if "HUAWEI" in text or re.search(r"(?:^|[-_.])HW(?:[-_.]|$)", text):
            return "Huawei"
        if "CISCO" in text:
            return "Cisco"
        if "ARISTA" in text:
            return "Arista"
        if "JUNIPER" in text or "JUNOS" in text:
            return "Juniper"
        if "RUIJIE" in text or "RG-" in text or "RGOS" in text:
            return "Ruijie"
        if "ZTE" in text or "ZXROS" in text:
            return "ZTE"
        if "RAISECOM" in text or "ROS_5." in text or "ISCOM" in text:
            return "Raisecom"
        if "FORTINET" in text or "FORTIOS" in text:
            return "Fortinet"
        if "DPTECH" in text:
            return "Dptech"
        if "MAIPU" in text:
            return "Maipu"
        return ""

    # Explicit vendor module names take precedence over the generic "HW"
    # substring and over manufacturer names mentioned in DESCRIPTION text.
    for identity in (name_text, module_text):
        identified_vendor = vendor_hint(identity)
        if identified_vendor:
            return identified_vendor

    standard_markers = ("RFC", "IANA", "IETF", "IF-MIB", "HOST-RESOURCES", "ENTITY-MIB", "SNMPV2-")
    if any(marker in module_text for marker in standard_markers):
        return "Standard"
    if any(marker in name_text for marker in standard_markers):
        return "Standard"

    content_upper = content_text.upper()
    identified_vendor = vendor_hint(content_upper)
    if identified_vendor:
        return identified_vendor
    if any(marker in content_upper for marker in standard_markers):
        return "Standard"
    return "General"


class MibParser:
    """High-performance ASN.1 MIB tokenizer and multi-pass DAG symbol parser."""

    def __init__(self, raw_text: str, external_symbols: dict[str, str] | None = None):
        if len(raw_text.encode("utf-8")) > MAX_MIB_FILE_SIZE_BYTES:
            raise ValueError(f"MIB file exceeds {MAX_MIB_FILE_SIZE_BYTES} byte parser limit")
        self.raw_text = raw_text
        self.clean_text = self._strip_comments(raw_text)
        self.structural_text = mask_asn1_string_literals(self.clean_text)
        self.module_name = self._extract_module_name()
        self.symbol_table: dict[str, str] = dict(STANDARD_ROOT_OIDS)
        if external_symbols:
            self.symbol_table.update(external_symbols)
        self.nodes: list[dict[str, Any]] = []

    def _strip_comments(self, text: str) -> str:
        return strip_asn1_comments(text)

    def _extract_module_name(self) -> str:
        match = re.search(r"^\s*([A-Za-z0-9_-]+)\s+DEFINITIONS\s*::=\s*BEGIN", self.structural_text, re.MULTILINE)
        if match:
            return match.group(1).strip()
        return "UNKNOWN-MIB"

    def parse(self) -> list[dict[str, Any]]:
        """Parse all ASN.1 declarations and extract structured OID symbol nodes."""
        # 1. Strip IMPORTS and EXPORTS blocks to prevent keyword collision
        body_text = re.sub(
            r"\b(?:IMPORTS|EXPORTS)\b[\s\S]*?;",
            lambda match: re.sub(r"[^\r\n]", " ", match.group(0)),
            self.structural_text,
            flags=re.I,
        )

        # 2. Extract all top-level ASN.1 constructs with OID assignments
        construct_pattern = re.compile(
            rf"\b([A-Za-z0-9_-]+)\s+({OID_DECLARATION_KIND_PATTERN})\b"
            rf"((?:(?!^[ \t]*{OID_DECLARATION_START_PATTERN})[\s\S])*?)"
            rf"::=\s*\{{\s*([^}}]+)\s*\}}",
            re.I | re.M,
        )

        raw_definitions: dict[str, dict[str, Any]] = {}
        for match in construct_pattern.finditer(body_text):
            name = match.group(1).strip()
            kind = match.group(2).upper().replace(" ", "-")
            inner_body = body_text[match.start(3):match.end(3)]
            source_inner_body = self.clean_text[match.start(3):match.end(3)]
            oid_body = match.group(4).strip()

            is_type = kind in ("OBJECT-TYPE", "NOTIFICATION-TYPE")
            syntax = ""
            access = "read-only"
            status = "current"
            description = ""

            if is_type:
                syntax_m = re.search(r"SYNTAX\s+([\s\S]*?)(?=(?:UNITS|MAX-ACCESS|ACCESS|STATUS|DESCRIPTION|INDEX|AUGMENTS|DEFVAL|$))", inner_body, re.I)
                syntax = re.sub(r"\s+", " ", (syntax_m.group(1) if syntax_m else "").strip())[:64]

                access_m = re.search(r"(?:MAX-ACCESS|ACCESS)\s+([A-Za-z0-9_-]+)", inner_body, re.I)
                access = (access_m.group(1) if access_m else "read-only").strip().lower()[:32]

                status_m = re.search(r"STATUS\s+([A-Za-z0-9_-]+)", inner_body, re.I)
                status = (status_m.group(1) if status_m else "current").strip().lower()[:32]

                desc_m = re.search(r'DESCRIPTION\s+"((?:[^"]|"")*)"', source_inner_body, re.I)
                raw_desc = (desc_m.group(1).replace('""', '"') if desc_m else "").strip()
                description = "\n".join(l.strip() for l in raw_desc.splitlines() if l.strip())[:2000]

            raw_definitions[name] = {
                "kind": kind,
                "raw_oid": oid_body,
                "is_type": is_type,
                "syntax": syntax,
                "access": access,
                "status": status,
                "description": description,
            }

        if len(raw_definitions) > MAX_MIB_DECLARATIONS:
            raise ValueError(f"MIB contains more than {MAX_MIB_DECLARATIONS} declarations")

        # 3. Multi-pass iterative DAG symbol resolution (handles arbitrary inheritance depth)
        for _ in range(min(len(raw_definitions) + 1, MAX_MIB_OID_RESOLUTION_PASSES)):
            progress = False
            for name, item in raw_definitions.items():
                if name in self.symbol_table:
                    continue
                resolved_oid, _parent_oid = resolve_oid_body(item["raw_oid"], self.symbol_table)
                if resolved_oid:
                    self.symbol_table[name] = resolved_oid
                    progress = True
            if not progress:
                break

        # 4. Assemble final node list
        self.nodes = []
        for name, item in raw_definitions.items():
            if not item["is_type"]:
                continue
            calculated_oid = self.symbol_table.get(name, "")
            parent_oid = ".".join(calculated_oid.split(".")[:-1]) if calculated_oid else ""
            self.nodes.append({
                "node_name": name,
                "oid": calculated_oid,
                "parent_oid": parent_oid,
                "syntax_type": item["syntax"],
                "access_type": item["access"],
                "status": item["status"],
                "description": item["description"],
            })

        # Return all discovered nodes (including those with resolved OIDs)
        return self.nodes

    def _register_oid_definition(self, name: str, body: str) -> None:
        resolved, _ = self._resolve_oid(body)
        if resolved:
            self.symbol_table[name] = resolved

    def _resolve_oid(self, body: str) -> tuple[str, str]:
        """Convert an ASN.1 OID body like '{ cpmCPUTotalEntry 1 }' or '{ 1 3 6 1 4 1 9 9 109 1 1 1 1 8 }' to dotted decimal."""
        return resolve_oid_body(body, self.symbol_table)


def parse_and_store_mib(
    conn,
    filename: str,
    raw_text: str,
    vendor: str = "",
    source_type: str = "user_upload",
    description: str = "",
    external_symbols: dict[str, str] | None = None,
    *,
    source_id: str = "",
    source_commit: str = "",
    relative_path: str = "",
    raw_file_path: str = "",
    sha256: str = "",
    import_run_id: str = "",
    parser_version: str = PARSER_VERSION,
    store_content: bool = True,
    existing_id: str = "",
) -> dict[str, Any]:
    """Parse one MIB file text and persist it and its symbols to PostgreSQL."""
    parser = MibParser(raw_text, external_symbols=external_symbols)
    nodes = parser.parse()
    module_name = parser.module_name if parser.module_name != "UNKNOWN-MIB" else filename.rsplit(".", 1)[0]
    detected_vendor = vendor or detect_vendor_from_name(module_name, raw_text)

    content_hash = sha256 or hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
    mib_id = existing_id or f"mib-{uuid.uuid4().hex[:12]}"
    now = _utc_now()
    file_size = len(raw_text.encode("utf-8"))
    parse_status = "failed" if any(not str(node.get("oid") or "").strip() for node in nodes) else "parsed" if nodes else "zero_node"
    content_text = raw_text if store_content else ""

    # Source imports are identified by logical source/path, not module name or
    # commit hash. The hash is used to detect a no-op; a changed upstream file
    # updates the same current catalog row. A single module name may
    # legitimately exist in multiple vendor folders. User uploads retain the
    # legacy filename/hash replacement behavior when no source identity exists.
    existing = None
    if existing_id:
        existing = conn.execute("SELECT id FROM snmp_mibs WHERE id = ?", (existing_id,)).fetchone()
    elif source_id and relative_path:
        existing = conn.execute(
            "SELECT id FROM snmp_mibs WHERE source_id = ? AND relative_path = ? "
            "ORDER BY updated_at DESC LIMIT 1",
            (source_id, relative_path),
        ).fetchone()
    elif source_type == "user_upload":
        existing = conn.execute(
            "SELECT id FROM snmp_mibs WHERE source_type = ? AND filename = ? AND sha256 = ? "
            "ORDER BY updated_at DESC LIMIT 1",
            (source_type, filename, content_hash),
        ).fetchone()

    # Built-in seeds use a deterministic ID. Remove stale symbol rows before
    # either updating or upserting that ID so concurrent seed calls remain
    # idempotent.
    if existing_id:
        conn.execute("DELETE FROM snmp_mib_nodes WHERE mib_id = ?", (mib_id,))

    if existing:
        mib_id = str(existing[0] if isinstance(existing, tuple) else existing["id"])
        if not existing_id:
            conn.execute("DELETE FROM snmp_mib_nodes WHERE mib_id = ?", (mib_id,))
        conn.execute(
            """
            UPDATE snmp_mibs
            SET name = ?, vendor = ?, filename = ?, file_size = ?, node_count = ?,
                source_type = ?, description = ?, content_text = ?,
                source_id = ?, source_commit = ?, relative_path = ?,
                raw_file_path = ?, sha256 = ?, parse_status = ?, parse_error = '',
                parser_version = ?, import_run_id = ?, is_active = 1, updated_at = ?
            WHERE id = ?
            """,
            (
                module_name,
                detected_vendor,
                filename,
                file_size,
                len(nodes),
                source_type,
                description,
                content_text,
                source_id,
                source_commit,
                relative_path,
                raw_file_path,
                content_hash,
                parse_status,
                parser_version,
                import_run_id,
                now,
                mib_id,
            ),
        )
    else:
        conn.execute(
            """
            INSERT INTO snmp_mibs
                (id, name, vendor, filename, file_size, node_count,
                 source_type, description, content_text, source_id, source_commit,
                 relative_path, raw_file_path, sha256, parse_status, parse_error,
                 parser_version, import_run_id, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (id) DO UPDATE SET
                name = excluded.name,
                vendor = excluded.vendor,
                filename = excluded.filename,
                file_size = excluded.file_size,
                node_count = excluded.node_count,
                source_type = excluded.source_type,
                description = excluded.description,
                content_text = excluded.content_text,
                source_id = excluded.source_id,
                source_commit = excluded.source_commit,
                relative_path = excluded.relative_path,
                raw_file_path = excluded.raw_file_path,
                sha256 = excluded.sha256,
                parse_status = excluded.parse_status,
                parse_error = excluded.parse_error,
                parser_version = excluded.parser_version,
                import_run_id = excluded.import_run_id,
                is_active = excluded.is_active,
                updated_at = excluded.updated_at
            """,
            (
                mib_id,
                module_name,
                detected_vendor,
                filename,
                file_size,
                len(nodes),
                source_type,
                description,
                content_text,
                source_id,
                source_commit,
                relative_path,
                raw_file_path,
                content_hash,
                parse_status,
                "",
                parser_version,
                import_run_id,
                1,
                now,
                now,
            ),
        )

    # Insert parsed nodes
    for node in nodes:
        node_id = f"node-{uuid.uuid4().hex[:14]}"
        conn.execute(
            """
            INSERT INTO snmp_mib_nodes
                (id, mib_id, node_name, oid, parent_oid, syntax_type,
                 access_type, status, description, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                node_id,
                mib_id,
                node["node_name"],
                node["oid"],
                node.get("parent_oid", ""),
                node.get("syntax_type", ""),
                node.get("access_type", ""),
                node.get("status", "current"),
                node.get("description", ""),
                now,
            ),
        )

    return {
        "id": mib_id,
        "name": module_name,
        "vendor": detected_vendor,
        "filename": filename,
        "file_size": file_size,
        "node_count": len(nodes),
        "source_type": source_type,
        "description": description,
        "source_id": source_id,
        "source_commit": source_commit,
        "relative_path": relative_path,
        "raw_file_path": raw_file_path,
        "sha256": content_hash,
        "parse_status": parse_status,
        "parser_version": parser_version,
        "symbols": parser.symbol_table,
    }


def deduplicate_builtin_mibs(conn) -> int:
    """Remove duplicate built-in rows while retaining the richest copy.

    Built-in definitions are catalog seeds, not versioned user documents.  A
    concurrent first request used to seed the same definition twice because
    both requests could observe an empty repository.  The cleanup is limited
    to the built-in identity (name/vendor/filename) and keeps the row with the
    most parsed nodes, then the newest update, so user uploads and LibreNMS
    source records are never removed here.
    """
    rows = conn.execute(
        "SELECT id, name, vendor, filename, node_count, updated_at "
        "FROM snmp_mibs WHERE source_type = 'builtin' AND is_active = 1 "
        "ORDER BY name, vendor, filename, updated_at, id"
    ).fetchall()
    grouped: dict[tuple[str, str, str], list[Any]] = {}
    for row in rows:
        key = tuple(str(row[index] or "").strip().lower() for index in (1, 2, 3))
        grouped.setdefault(key, []).append(row)

    removed = 0
    for candidates in grouped.values():
        if len(candidates) < 2:
            continue
        winner = max(
            candidates,
            key=lambda row: (
                int(row[4] or 0),
                str(row[5] or ""),
                str(row[0] or ""),
            ),
        )
        winner_id = str(winner[0])
        for row in candidates:
            loser_id = str(row[0])
            if loser_id == winner_id:
                continue
            conn.execute("DELETE FROM snmp_mib_nodes WHERE mib_id = ?", (loser_id,))
            conn.execute("DELETE FROM snmp_mibs WHERE id = ?", (loser_id,))
            removed += 1
    return removed


_MIB_LIST_COLUMNS = (
    "id, name, vendor, filename, file_size, node_count, source_type, "
    "source_id, source_commit, relative_path, sha256, parse_status, parse_error, "
    "parser_version, import_run_id, is_active, created_at, updated_at"
 )


def _mib_list_filter(
    search: str = "",
    vendor: str = "",
    status: str = "",
    allowed_vendors: list[str] | None = None,
) -> tuple[str, list[Any]]:
    """Build the shared list filter without loading MIB source text."""
    where = ["is_active = 1"]
    params: list[Any] = []
    clean_search = search.strip().lower()
    if clean_search:
        # Keep list responses small: descriptions are detail-only data and are
        # intentionally not searched on every keystroke in the large list.
        where.append("(LOWER(name) LIKE ? OR LOWER(filename) LIKE ?)")
        term = f"%{clean_search}%"
        params.extend([term, term])
    clean_vendor = vendor.strip().lower()
    if clean_vendor:
        where.append("LOWER(vendor) LIKE ?")
        params.append(f"%{clean_vendor}%")

    if allowed_vendors is not None:
        allowed_values = sorted({str(value or "").strip().casefold() for value in allowed_vendors if str(value or "").strip()})
        if allowed_values:
            placeholders = ",".join("?" for _ in allowed_values)
            where.append(
                "(LOWER(COALESCE(source_type, '')) <> 'librenms' "
                f"OR LOWER(TRIM(COALESCE(vendor, ''))) IN ({placeholders}))"
            )
            params.extend(allowed_values)
        else:
            where.append("LOWER(COALESCE(source_type, '')) <> 'librenms'")

    clean_status = status.strip().lower()
    if clean_status == "unresolved_oid":
        where.append(
            "EXISTS ("
            "SELECT 1 FROM snmp_mib_nodes AS unresolved_node "
            "WHERE unresolved_node.mib_id = snmp_mibs.id "
            "AND TRIM(COALESCE(unresolved_node.oid, '')) = ''"
            ")"
        )
    elif clean_status in {"parsed", "zero_node", "failed"}:
        where.append("parse_status = ?")
        params.append(clean_status)
    return " AND ".join(where), params


def list_mibs(conn, search: str = "", vendor: str = "", status: str = "") -> list[dict[str, Any]]:
    """List all imported MIB modules for internal callers and tests.

    The HTTP endpoint uses :func:`list_mibs_page` so the browser never loads
    the whole repository into the DOM. This legacy helper remains unpaged for
    service callers that explicitly need the complete catalog.
    """
    where, params = _mib_list_filter(search, vendor, status)
    query = f"SELECT {_MIB_LIST_COLUMNS} FROM snmp_mibs WHERE {where} ORDER BY vendor, name"
    rows = conn.execute(query, tuple(params)).fetchall()
    return [dict(r) for r in rows]


def list_mibs_page(
    conn,
    search: str = "",
    vendor: str = "",
    page: int = 1,
    page_size: int = 40,
    status: str = "",
    allowed_vendors: list[str] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Return one bounded MIB list page and the filtered total count."""
    safe_page = max(1, int(page))
    safe_page_size = max(10, min(100, int(page_size)))
    where, params = _mib_list_filter(search, vendor, status, allowed_vendors)

    count_row = conn.execute(
        f"SELECT COUNT(*) AS total FROM snmp_mibs WHERE {where}",
        tuple(params),
    ).fetchone()
    total = int(count_row[0] if isinstance(count_row, tuple) else count_row["total"]) if count_row else 0

    offset = (safe_page - 1) * safe_page_size
    rows = conn.execute(
        f"SELECT {_MIB_LIST_COLUMNS} FROM snmp_mibs WHERE {where} "
        "ORDER BY vendor, name LIMIT ? OFFSET ?",
        tuple(params + [safe_page_size, offset]),
    ).fetchall()
    return [dict(r) for r in rows], total


def get_mib_repository_stats(
    conn,
    search: str = "",
    vendor: str = "",
    status: str = "",
    allowed_vendors: list[str] | None = None,
) -> dict[str, Any]:
    """Return import/parse health for the current list filters.

    Vendor counts remain global so the vendor suggestions stay available while
    a vendor/search filter is active. The module and health counters use the
    same filters as the paged MIB list, keeping the summary and footer totals
    consistent.
    """
    filtered_where, filtered_params = _mib_list_filter(search, vendor, status, allowed_vendors)
    total_row = conn.execute(
        f"SELECT COUNT(*) FROM snmp_mibs WHERE {filtered_where}",
        tuple(filtered_params),
    ).fetchone()
    total = int(total_row[0] if isinstance(total_row, tuple) else total_row[0]) if total_row else 0
    status_counts: dict[str, int] = {}
    for row in conn.execute(
        f"SELECT parse_status, COUNT(*) FROM snmp_mibs WHERE {filtered_where} GROUP BY parse_status",
        tuple(filtered_params),
    ).fetchall():
        status_counts[str(row[0] or "unknown")] = int(row[1] or 0)

    vendor_counts: dict[str, int] = {}
    vendor_count_where = "WHERE is_active = 1 AND TRIM(COALESCE(vendor, '')) <> '' "
    vendor_count_params: list[str] = []
    if allowed_vendors is not None:
        allowed_values = sorted({str(value or "").strip().casefold() for value in allowed_vendors if str(value or "").strip()})
        if allowed_values:
            placeholders = ",".join("?" for _ in allowed_values)
            vendor_count_where += (
                "AND (LOWER(COALESCE(source_type, '')) <> 'librenms' "
                f"OR LOWER(TRIM(COALESCE(vendor, ''))) IN ({placeholders})) "
            )
            vendor_count_params.extend(allowed_values)
        else:
            vendor_count_where += "AND LOWER(COALESCE(source_type, '')) <> 'librenms' "
    vendor_count_query = (
        "SELECT TRIM(vendor), COUNT(*) FROM snmp_mibs "
        f"{vendor_count_where}GROUP BY TRIM(vendor) ORDER BY LOWER(TRIM(vendor))"
    )
    for row in conn.execute(vendor_count_query, tuple(vendor_count_params)).fetchall():
        vendor_name = str(row[0] or "").strip()
        if vendor_name:
            vendor_counts[vendor_name] = int(row[1] or 0)

    unresolved_oid_row = conn.execute(
        "SELECT COUNT(*) FROM snmp_mib_nodes AS n "
        "WHERE TRIM(COALESCE(n.oid, '')) = '' "
        f"AND n.mib_id IN (SELECT id FROM snmp_mibs WHERE {filtered_where})",
        tuple(filtered_params),
    ).fetchone()
    unresolved_oid_node_count = int(unresolved_oid_row[0] or 0) if unresolved_oid_row else 0

    latest_row = conn.execute(
        "SELECT id, source_id, source_commit, status, total_files, processed_files, imported_files, "
        "updated_files, skipped_files, failed_files, duplicate_files, zero_node_files, total_nodes, "
        "current_path, error, started_at, completed_at FROM snmp_mib_import_runs "
        "ORDER BY started_at DESC LIMIT 1"
    ).fetchone()
    latest = dict(latest_row) if latest_row is not None and not isinstance(latest_row, tuple) else None
    if isinstance(latest_row, tuple):
        fields = (
            "id", "source_id", "source_commit", "status", "total_files", "processed_files",
            "imported_files", "updated_files", "skipped_files", "failed_files", "duplicate_files",
            "zero_node_files", "total_nodes", "current_path", "error", "started_at", "completed_at",
        )
        latest = dict(zip(fields, latest_row))
    if latest:
        latest.pop("current_path", None)

    return {
        "module_count": total,
        "status_counts": status_counts,
        "vendor_counts": vendor_counts,
        "parsed_module_count": status_counts.get("parsed", 0),
        "zero_node_module_count": status_counts.get("zero_node", 0),
        "failed_module_count": status_counts.get("failed", 0),
        "unresolved_oid_node_count": unresolved_oid_node_count,
        "latest_import": latest,
    }


def get_mib_detail(conn, mib_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT id, name, vendor, filename, file_size, node_count, source_type, description, "
        "source_id, source_commit, relative_path, sha256, parse_status, parse_error, "
        "parser_version, import_run_id, module_oid, is_active, created_at, updated_at "
        "FROM snmp_mibs WHERE id = ? AND is_active = 1",
        (mib_id,),
    ).fetchone()
    if not row:
        return None
    mib_data = dict(row)
    nodes = conn.execute(
        "SELECT id, node_name, oid, parent_oid, syntax_type, access_type, status, description "
        "FROM snmp_mib_nodes WHERE mib_id = ? ORDER BY oid",
        (mib_id,),
    ).fetchall()
    node_list = [dict(n) for n in nodes]
    resolved_node_count = sum(1 for node in node_list if str(node.get("oid") or "").strip())
    mib_data["nodes"] = node_list
    mib_data["resolved_node_count"] = resolved_node_count
    mib_data["unresolved_node_count"] = len(node_list) - resolved_node_count
    return mib_data


def delete_mib(conn, mib_id: str) -> bool:
    row = conn.execute("SELECT id FROM snmp_mibs WHERE id = ?", (mib_id,)).fetchone()
    if not row:
        return False
    conn.execute("DELETE FROM snmp_mibs WHERE id = ?", (mib_id,))
    return True


def search_mib_nodes(
    conn,
    query: str = "",
    vendor: str = "",
    mib_id: str = "",
    limit: int = 50,
    scope: str = "all",
    offset: int = 0,
    category: str = "all",
    allowed_vendors: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Fast search for OID symbol nodes across the MIB repository.

    Supports keyword search by node name (e.g., 'cpu', 'temp', 'fan'),
    dotted OID prefix, or description. ``scope='node'`` restricts keyword
    searches to the visible node name (and keeps dotted OID prefix search),
    which is useful when a caller needs every displayed result to match the
    node itself rather than hidden description or MIB metadata.
    """
    where, params = _mib_node_search_filter(
        query=query,
        vendor=vendor,
        mib_id=mib_id,
        scope=scope,
        category=category,
        allowed_vendors=allowed_vendors,
    )
    sql = f"""
    SELECT n.id, n.mib_id, m.name AS mib_name, m.vendor, m.source_type, n.node_name, n.oid,
           n.syntax_type, n.access_type, n.status, n.description
    FROM snmp_mib_nodes n
    JOIN snmp_mibs m ON n.mib_id = m.id
    WHERE {where}
    """
    clean_q = query.strip().lower()
    safe_limit = max(1, min(200, limit))
    safe_offset = max(0, int(offset))
    sql += " ORDER BY (CASE WHEN LOWER(n.node_name) = ? THEN 0 WHEN LOWER(n.node_name) LIKE ? THEN 1 ELSE 2 END), n.node_name LIMIT ? OFFSET ?"
    params.extend([clean_q, f"{clean_q}%", safe_limit, safe_offset])

    rows = conn.execute(sql, tuple(params)).fetchall()
    results = []
    for r in rows:
        item = dict(r)
        # Recommend metric mode based on SYNTAX
        syntax = str(item.get("syntax_type") or "").lower()
        if "counter64" in syntax:
            item["recommended_mode"] = "counter_rate_percent"
            item["recommended_counter_bits"] = 64
        elif "counter" in syntax:
            item["recommended_mode"] = "counter_rate_percent"
            item["recommended_counter_bits"] = 32
        elif "gauge" in syntax or "percent" in syntax:
            item["recommended_mode"] = "direct_percent"
        elif "temperature" in item["node_name"].lower() or "voltage" in item["node_name"].lower() or "power" in item["node_name"].lower():
            item["recommended_mode"] = "direct_value"
        elif "state" in item["node_name"].lower() or "status" in item["node_name"].lower():
            item["recommended_mode"] = "status_code"
        else:
            item["recommended_mode"] = "direct_value"
        results.append(item)
    return results


def count_mib_nodes(
    conn,
    query: str = "",
    vendor: str = "",
    mib_id: str = "",
    scope: str = "all",
    category: str = "all",
    allowed_vendors: list[str] | None = None,
) -> int:
    """Count MIB symbols for a search/category before applying pagination."""
    where, params = _mib_node_search_filter(
        query=query,
        vendor=vendor,
        mib_id=mib_id,
        scope=scope,
        category=category,
        allowed_vendors=allowed_vendors,
    )
    row = conn.execute(
        f"SELECT COUNT(*) AS total FROM snmp_mib_nodes n JOIN snmp_mibs m ON n.mib_id = m.id WHERE {where}",
        tuple(params),
    ).fetchone()
    return int((row[0] if isinstance(row, tuple) else row["total"]) or 0) if row else 0


def list_mib_node_vendors(
    conn,
    category: str = "private",
    allowed_vendors: list[str] | None = None,
) -> list[str]:
    """Return vendors that have searchable MIB nodes in the requested category."""
    where, params = _mib_node_search_filter(
        query="",
        vendor="",
        mib_id="",
        scope="all",
        category=category,
        allowed_vendors=allowed_vendors,
    )
    rows = conn.execute(
        f"""SELECT MIN(TRIM(m.vendor)) AS vendor
            FROM snmp_mib_nodes n
            JOIN snmp_mibs m ON n.mib_id = m.id
            WHERE {where} AND TRIM(COALESCE(m.vendor, '')) <> ''
            GROUP BY LOWER(TRIM(m.vendor))
            ORDER BY LOWER(TRIM(m.vendor))""",
        tuple(params),
    ).fetchall()
    return [str(row[0] if isinstance(row, tuple) else row["vendor"]).strip() for row in rows]


def _mib_node_search_filter(
    *,
    query: str,
    vendor: str,
    mib_id: str,
    scope: str,
    category: str,
    allowed_vendors: list[str] | None = None,
) -> tuple[str, list[Any]]:
    """Build filters shared by paged and legacy MIB node searches."""
    where = ["m.is_active = 1"]
    params: list[Any] = []
    clean_q = query.strip().lower()
    node_scope = scope.strip().lower() == "node"
    if clean_q:
        if re.match(r"^[0-9.]+$", clean_q):
            where.append("n.oid LIKE ?")
            params.append(f"{clean_q}%")
        elif node_scope:
            where.append("LOWER(n.node_name) LIKE ?")
            params.append(f"%{clean_q}%")
        else:
            where.append("(LOWER(n.node_name) LIKE ? OR LOWER(n.description) LIKE ? OR LOWER(m.name) LIKE ?)")
            term = f"%{clean_q}%"
            params.extend([term, term, term])

    clean_vendor = vendor.strip().lower()
    if clean_vendor:
        where.append("LOWER(TRIM(COALESCE(m.vendor, ''))) = ?")
        params.append(clean_vendor)

    clean_mib_id = mib_id.strip()
    if clean_mib_id:
        where.append("n.mib_id = ?")
        params.append(clean_mib_id)

    clean_category = category.strip().lower()
    if clean_category == "public":
        where.append("LOWER(TRIM(COALESCE(m.vendor, ''))) = 'standard'")
    elif clean_category == "private":
        where.append("LOWER(TRIM(COALESCE(m.vendor, ''))) <> 'standard'")

    if allowed_vendors is not None:
        allowed_vendor_values = sorted({str(value or "").strip().casefold() for value in allowed_vendors if str(value or "").strip()})
        if allowed_vendor_values:
            placeholders = ",".join("?" for _ in allowed_vendor_values)
            where.append(f"LOWER(TRIM(COALESCE(m.vendor, ''))) IN ({placeholders})")
            params.extend(allowed_vendor_values)
        else:
            where.append("1 = 0")

    return " AND ".join(where), params


def resolve_mib_nodes_for_oids(
    conn,
    oids: list[str],
    *,
    vendor: str = "",
) -> dict[str, dict[str, Any]]:
    """Resolve walked numeric OIDs to their longest imported MIB node prefix.

    The lookup batches all numeric OID prefixes into bounded ``IN`` queries,
    avoiding a database request per varbind while keeping each PostgreSQL
    query's parameter count bounded.
    """
    prefixes_by_oid: dict[str, list[str]] = {}
    oids_by_prefix: dict[str, set[str]] = {}
    for raw_oid in oids:
        oid = str(raw_oid or "").strip().lstrip(".").rstrip(".")
        if not oid or not re.fullmatch(r"\d+(?:\.\d+)*", oid):
            continue
        parts = oid.split(".")
        prefixes = [".".join(parts[:index]) for index in range(1, len(parts) + 1)]
        prefixes_by_oid[oid] = prefixes
        for prefix in prefixes:
            oids_by_prefix.setdefault(prefix, set()).add(oid)

    if not oids_by_prefix:
        return {}

    requested_vendor = str(vendor or "").strip().casefold()
    node_by_oid: dict[str, dict[str, Any]] = {}
    prefixes = list(oids_by_prefix)
    for offset in range(0, len(prefixes), 500):
        batch = prefixes[offset:offset + 500]
        placeholders = ",".join("?" for _ in batch)
        rows = conn.execute(
            f"""SELECT n.oid, n.node_name, n.syntax_type, n.access_type,
                       n.status, n.description, m.name AS mib_name, m.vendor
                  FROM snmp_mib_nodes n
                  JOIN snmp_mibs m ON m.id = n.mib_id
                 WHERE m.is_active = 1 AND n.oid IN ({placeholders})""",
            tuple(batch),
        ).fetchall()
        for row in rows:
            node = dict(row)
            node_oid = str(node.get("oid") or "")
            previous = node_by_oid.get(node_oid)
            rank = (
                int(bool(requested_vendor) and str(node.get("vendor") or "").strip().casefold() == requested_vendor),
                int(str(node.get("status") or "").strip().casefold() == "current"),
                int(bool(str(node.get("syntax_type") or "").strip())),
                int(bool(str(node.get("description") or "").strip())),
                str(node.get("node_name") or "").casefold(),
            )
            if previous is None:
                node["_resolve_rank"] = rank
                node_by_oid[node_oid] = node
            elif rank > previous.get("_resolve_rank", ()):
                node["_resolve_rank"] = rank
                node_by_oid[node_oid] = node

    resolved: dict[str, dict[str, Any]] = {}
    for oid, candidate_prefixes in prefixes_by_oid.items():
        matches = [node_by_oid[prefix] for prefix in candidate_prefixes if prefix in node_by_oid]
        if not matches:
            continue
        node = max(matches, key=lambda item: len(str(item.get("oid") or "")))
        base_oid = str(node.get("oid") or "")
        resolved[oid] = {
            "mib_node": str(node.get("node_name") or ""),
            "mib_name": str(node.get("mib_name") or ""),
            "mib_vendor": str(node.get("vendor") or ""),
            "mib_oid": base_oid,
            "syntax_type": str(node.get("syntax_type") or ""),
            "access_type": str(node.get("access_type") or ""),
            "mib_status": str(node.get("status") or ""),
            "description": str(node.get("description") or ""),
            "instance_suffix": oid[len(base_oid):].lstrip("."),
        }
    return resolved
