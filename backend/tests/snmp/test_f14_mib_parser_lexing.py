from __future__ import annotations

import hashlib
import json
from collections import ChainMap
from pathlib import Path

import services.librenms_mib_service as librenms_mib_service
from services.librenms_mib_service import (
    _parse_mib_file_in_savepoint,
    build_symbol_index,
    extract_oid_definitions,
    resolve_indexed_oid,
)
from services import snmp_mib_service
from services.snmp_mib_service import MibParser, detect_vendor_from_name, parse_and_store_mib


def _object_type_mib(description: str, oid_assignment: str) -> str:
    return f'''TEST-LEXER-MIB DEFINITIONS ::= BEGIN
IMPORTS enterprises FROM SNMPv2-SMI;
sampleObject OBJECT-TYPE
    SYNTAX      INTEGER
    MAX-ACCESS  read-only
    STATUS      current
    DESCRIPTION "{description}"
    ::= {{ {oid_assignment} }}
END
'''


def test_description_preserves_double_dash_inside_quoted_text() -> None:
    parser = MibParser(_object_type_mib("literal -- marker", "enterprises 999 1"))

    node = parser.parse()[0]

    assert node["description"] == "literal -- marker"
    assert node["oid"] == "1.3.6.1.4.1.999.1"


def test_oid_assignment_inside_description_is_not_parsed_as_the_node_oid() -> None:
    raw_text = _object_type_mib("mentions ::= { enterprises 777 } in documentation", "enterprises 999 1")
    parser = MibParser(raw_text)

    node = parser.parse()[0]

    assert node["oid"] == "1.3.6.1.4.1.999.1"
    assert extract_oid_definitions(raw_text)["sampleObject"] == "enterprises 999 1"


def test_named_arc_numeric_component_is_preserved() -> None:
    parser = MibParser(_object_type_mib("named arc", "enterprises cisco(9) 1"))

    node = parser.parse()[0]

    assert node["oid"] == "1.3.6.1.4.1.9.1"


def test_unknown_oid_arc_is_not_silently_dropped() -> None:
    parser = MibParser(_object_type_mib("unknown arc", "enterprises unknownArc 1"))

    node = parser.parse()[0]

    assert node["oid"] == ""


def test_sequence_object_identifier_field_does_not_swallow_next_oid_declaration() -> None:
    raw_text = """TEST-SEQUENCE-MIB DEFINITIONS ::= BEGIN
sampleRoot OBJECT IDENTIFIER ::= { enterprises 999 }
SampleEntry ::= SEQUENCE {
    sampleField OBJECT IDENTIFIER,
    sampleValue INTEGER
}
sampleTable OBJECT-TYPE
    SYNTAX SEQUENCE OF SampleEntry
    MAX-ACCESS not-accessible
    STATUS current
    DESCRIPTION "table"
    ::= { sampleRoot 1 }
sampleEntry OBJECT-TYPE
    SYNTAX SampleEntry
    MAX-ACCESS not-accessible
    STATUS current
    DESCRIPTION "entry"
    ::= { sampleTable 1 }
END
"""

    definitions = extract_oid_definitions(raw_text)
    nodes = MibParser(raw_text).parse()

    assert definitions["sampleTable"] == "sampleRoot 1"
    assert "sampleField" not in definitions
    assert {node["node_name"]: node["oid"] for node in nodes} == {
        "sampleTable": "1.3.6.1.4.1.999.1",
        "sampleEntry": "1.3.6.1.4.1.999.1.1",
    }


def test_tplink_poe_group_and_column_names_resolve_to_distinct_oid_arcs() -> None:
    mib_path = (
        Path(__file__).resolve().parents[2]
        / "vendor"
        / "librenms"
        / "mibs"
        / "tp-link"
        / "_upstream"
        / "tplink"
        / "TPLINK-POWER-OVER-ETHERNET-MIB"
    )
    raw_text = mib_path.read_text(encoding="utf-8")
    mib_root = mib_path.parents[3]
    entries = librenms_mib_service._source_manifest_entries(mib_root)
    assert entries is not None
    relative_path = "tp-link/_upstream/tplink/TPLINK-POWER-OVER-ETHERNET-MIB"
    expected_hash, expected_size = entries[relative_path]
    content = mib_path.read_bytes()
    assert hashlib.sha256(content).hexdigest() == expected_hash
    assert len(content) == expected_size

    parser = MibParser(
        raw_text,
        external_symbols={"tplinkPoeMIBObjects": "1.3.6.1.4.1.9999"},
    )
    nodes = {
        node["node_name"]: node["oid"]
        for node in parser.parse()
    }
    symbols = parser.symbol_table

    assert symbols["tpPoeRecoveryPortGroup"] == "1.3.6.1.4.1.9999.3.2"
    assert nodes["tpPoeRecoveryPortTable"] == "1.3.6.1.4.1.9999.3.2.1"
    assert nodes["tpPoeRecoveryPort"] == "1.3.6.1.4.1.9999.3.2.1.1.1"
    assert symbols["tpPoeExtendPortGroup"] == "1.3.6.1.4.1.9999.4.1"
    assert nodes["tpPoeExtendPortTable"] == "1.3.6.1.4.1.9999.4.1.1"
    assert nodes["tpPoeExtendPort"] == "1.3.6.1.4.1.9999.4.1.1.1.1"


def test_pinned_bdcom_smi_dependency_is_manifested_and_defines_imported_roots() -> None:
    mib_root = Path(__file__).resolve().parents[2] / "vendor" / "librenms" / "mibs"
    relative_path = Path("bdcom") / "BDCOM-SMI"
    entries = librenms_mib_service._source_manifest_entries(mib_root)
    assert entries is not None
    expected_hash, expected_size = entries[relative_path.as_posix()]

    content = (mib_root / relative_path).read_bytes()
    assert hashlib.sha256(content).hexdigest() == expected_hash
    assert len(content) == expected_size

    parser = MibParser(content.decode("utf-8"))
    parser.parse()
    assert parser.symbol_table["bdMgmt"] == "1.3.6.1.4.1.3320.9"
    assert parser.symbol_table["bdcomModules"] == "1.3.6.1.4.1.3320.12"
    assert parser.symbol_table["bdcomPibToMib"] == "1.3.6.1.4.1.3320.18.2"

    manifest = json.loads((mib_root.parent / "source-manifest.json").read_text(encoding="utf-8"))
    consumers = [
        next(
            item
            for item in manifest["mibs"]
            if item.get("module") == module_name
            and item.get("platform_vendor_scope") == "Ruijie"
        )
        for module_name in (
            "BDCOM-MEMORY-POOL-MIB",
            "BDCOM-PROCESS-MIB",
            "BDCOM-QOS-PIB-MIB",
        )
    ]
    consumer_paths = [
        mib_root / consumer["bundle_path"].removeprefix("mibs/")
        for consumer in consumers
    ]
    _global_symbols, symbols_by_vendor = build_symbol_index(
        [mib_root / relative_path, *consumer_paths],
        mib_root,
    )
    ruijie_symbols = symbols_by_vendor["ruijie"]
    assert ruijie_symbols["bdMgmt"] == "1.3.6.1.4.1.3320.9"
    assert ruijie_symbols["bdcomPibToMib"] == "1.3.6.1.4.1.3320.18.2"

    for consumer_path in consumer_paths:
        consumer_nodes = MibParser(
            consumer_path.read_text(encoding="utf-8"),
            external_symbols=ruijie_symbols,
        ).parse()
        assert consumer_nodes
        assert all(node["oid"] for node in consumer_nodes)


class _Cursor:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None


class _MibStoreConnection:
    def __init__(self) -> None:
        self.mib_insert_params = None

    def execute(self, statement, params=()):
        if str(statement).lstrip().upper().startswith("SELECT"):
            return _Cursor()
        if "INSERT INTO snmp_mibs" in str(statement):
            self.mib_insert_params = params
        return _Cursor()


def test_unresolved_oid_node_is_not_stored_with_parsed_status() -> None:
    conn = _MibStoreConnection()
    raw_text = _object_type_mib("unresolved dependency", "missingParent 1")

    result = parse_and_store_mib(
        conn,
        filename="TEST-LEXER-MIB.mib",
        raw_text=raw_text,
        vendor="Example",
        source_type="user_upload",
    )

    assert result["parse_status"] == "failed"
    assert conn.mib_insert_params is not None
    assert conn.mib_insert_params[14] == "failed"


def test_index_resolver_rejects_unknown_and_conflicting_arcs() -> None:
    symbols = {
        "enterprises": "1.3.6.1.4.1",
        "cisco": "1.3.6.1.4.1.9",
    }

    assert resolve_indexed_oid("enterprises cisco(9) 1", symbols) == "1.3.6.1.4.1.9.1"
    assert resolve_indexed_oid("enterprises unknownArc 1", symbols) == ""
    assert resolve_indexed_oid("enterprises cisco(10) 1", symbols) == ""


def test_same_vendor_module_symbol_conflict_is_not_published(tmp_path: Path, monkeypatch) -> None:
    mibs_dir = tmp_path / "mibs"
    vendor_dir = mibs_dir / "cisco"
    vendor_dir.mkdir(parents=True)
    first = vendor_dir / "MODULE-A-MIB.mib"
    second = vendor_dir / "MODULE-B-MIB.mib"
    first.write_text(
        """MODULE-A-MIB DEFINITIONS ::= BEGIN
duplicateSymbol OBJECT IDENTIFIER ::= { enterprises 100 }
childA OBJECT IDENTIFIER ::= { duplicateSymbol 1 }
END
""",
        encoding="utf-8",
    )
    second.write_text(
        """MODULE-B-MIB DEFINITIONS ::= BEGIN
duplicateSymbol OBJECT IDENTIFIER ::= { enterprises 200 }
childB OBJECT IDENTIFIER ::= { duplicateSymbol 2 }
END
""",
        encoding="utf-8",
    )
    seen_scopes = []
    original_resolver = librenms_mib_service.resolve_indexed_oid

    def observe_scope(raw_oid, symbols):
        seen_scopes.append(symbols)
        return original_resolver(raw_oid, symbols)

    monkeypatch.setattr(librenms_mib_service, "resolve_indexed_oid", observe_scope)

    _global_symbols, symbols_by_vendor = build_symbol_index([first, second], mibs_dir)

    assert "duplicateSymbol" not in symbols_by_vendor.get("cisco", {})
    assert symbols_by_vendor["cisco"]["childA"] == "1.3.6.1.4.1.100.1"
    assert symbols_by_vendor["cisco"]["childB"] == "1.3.6.1.4.1.200.2"
    assert seen_scopes
    assert all(isinstance(scope, ChainMap) for scope in seen_scopes)


def test_same_vendor_symbol_with_equivalent_resolved_oid_remains_shareable(tmp_path: Path) -> None:
    mibs_dir = tmp_path / "mibs"
    vendor_dir = mibs_dir / "cisco"
    vendor_dir.mkdir(parents=True)
    first = vendor_dir / "MODULE-A-MIB.mib"
    second = vendor_dir / "MODULE-B-MIB.mib"
    first.write_text(
        """MODULE-A-MIB DEFINITIONS ::= BEGIN
sharedSymbol OBJECT IDENTIFIER ::= { enterprises }
END
""",
        encoding="utf-8",
    )
    second.write_text(
        """MODULE-B-MIB DEFINITIONS ::= BEGIN
sharedSymbol OBJECT IDENTIFIER ::= { private 1 }
END
""",
        encoding="utf-8",
    )

    _global_symbols, symbols_by_vendor = build_symbol_index([first, second], mibs_dir)

    assert symbols_by_vendor["cisco"]["sharedSymbol"] == "1.3.6.1.4.1"


def test_common_vendor_symbol_resolution_uses_lazy_scope_overlay(tmp_path: Path, monkeypatch) -> None:
    mibs_dir = tmp_path / "mibs"
    vendor_dir = mibs_dir / "cisco"
    vendor_dir.mkdir(parents=True)
    mib_file = vendor_dir / "MODULE-LAZY-MIB.mib"
    mib_file.write_text(
        """MODULE-LAZY-MIB DEFINITIONS ::= BEGIN
sampleSymbol OBJECT IDENTIFIER ::= { enterprises 999 }
END
""",
        encoding="utf-8",
    )
    seen_scopes = []
    original_resolver = librenms_mib_service.resolve_indexed_oid

    def observe_scope(raw_oid, symbols):
        seen_scopes.append(symbols)
        return original_resolver(raw_oid, symbols)

    monkeypatch.setattr(librenms_mib_service, "resolve_indexed_oid", observe_scope)

    build_symbol_index([mib_file], mibs_dir)

    assert seen_scopes
    assert all(isinstance(scope, ChainMap) for scope in seen_scopes)


def test_index_prepares_structural_text_once_and_preserves_import_resolution(
    tmp_path: Path,
    monkeypatch,
) -> None:
    mibs_dir = tmp_path / "mibs"
    vendor_dir = mibs_dir / "cisco"
    vendor_dir.mkdir(parents=True)
    target = vendor_dir / "TARGET-MIB.mib"
    source = vendor_dir / "SOURCE-MIB.mib"
    target.write_text(
        '''TARGET-MIB DEFINITIONS ::= BEGIN
IMPORTS importedSymbol FROM SOURCE-MIB;
-- commentGhost OBJECT IDENTIFIER ::= { importedSymbol 88 }
quotedNode OBJECT-TYPE
    SYNTAX INTEGER
    MAX-ACCESS read-only
    STATUS current
    DESCRIPTION "fakeObject OBJECT IDENTIFIER ::= { importedSymbol 77 }"
    ::= { importedSymbol 2 }
END
''',
        encoding="utf-8",
    )
    source.write_text(
        """SOURCE-MIB DEFINITIONS ::= BEGIN
importedSymbol OBJECT IDENTIFIER ::= { enterprises 900 }
END
""",
        encoding="utf-8",
    )
    calls = 0
    original_mask = librenms_mib_service.mask_asn1_string_literals

    def count_mask_calls(text):
        nonlocal calls
        calls += 1
        return original_mask(text)

    monkeypatch.setattr(librenms_mib_service, "mask_asn1_string_literals", count_mask_calls)

    _global_symbols, symbols_by_vendor = build_symbol_index([target, source], mibs_dir)

    assert calls == 2
    assert symbols_by_vendor["cisco"]["quotedNode"] == "1.3.6.1.4.1.900.2"
    assert "commentGhost" not in symbols_by_vendor["cisco"]
    assert "fakeObject" not in symbols_by_vendor["cisco"]


def test_vendor_detection_prefers_mib_module_identity_to_description_mentions() -> None:
    assert detect_vendor_from_name("H3C-HW-MIB.mib") == "H3C"
    assert detect_vendor_from_name("IF-MIB.mib", "Cisco-compatible management description") == "Standard"
    assert detect_vendor_from_name("CISCO-IF-MIB.mib") == "Cisco"


def test_failed_mib_parse_rolls_back_only_the_file_savepoint() -> None:
    class Connection:
        def __init__(self) -> None:
            self.statements = []

        def execute(self, statement):
            self.statements.append(str(statement))

    conn = Connection()

    def partial_write_then_fail():
        conn.execute("INSERT INTO snmp_mib_nodes ...")
        raise RuntimeError("malformed declaration")

    try:
        _parse_mib_file_in_savepoint(conn, partial_write_then_fail)
    except RuntimeError as exc:
        assert str(exc) == "malformed declaration"
    else:
        raise AssertionError("expected the MIB parse error to propagate")

    assert conn.statements == [
        "SAVEPOINT librenms_mib_file",
        "INSERT INTO snmp_mib_nodes ...",
        "ROLLBACK TO SAVEPOINT librenms_mib_file",
        "RELEASE SAVEPOINT librenms_mib_file",
    ]


def test_parser_enforces_file_and_declaration_limits(monkeypatch) -> None:
    monkeypatch.setattr(snmp_mib_service, "MAX_MIB_FILE_SIZE_BYTES", 8)
    try:
        MibParser("TEST-MIB DEFINITIONS ::= BEGIN")
    except ValueError as exc:
        assert "byte parser limit" in str(exc)
    else:
        raise AssertionError("oversized parser input should fail before scanning")

    monkeypatch.setattr(snmp_mib_service, "MAX_MIB_FILE_SIZE_BYTES", 8 * 1024 * 1024)
    monkeypatch.setattr(snmp_mib_service, "MAX_MIB_DECLARATIONS", 1)
    parser = MibParser(
        """TEST-LIMIT-MIB DEFINITIONS ::= BEGIN
firstObject OBJECT-TYPE SYNTAX INTEGER MAX-ACCESS read-only STATUS current DESCRIPTION "first" ::= { enterprises 1 }
secondObject OBJECT-TYPE SYNTAX INTEGER MAX-ACCESS read-only STATUS current DESCRIPTION "second" ::= { enterprises 2 }
END
"""
    )
    try:
        parser.parse()
    except ValueError as exc:
        assert "declarations" in str(exc)
    else:
        raise AssertionError("too many MIB declarations should fail closed")


def test_oid_resolution_depth_cap_leaves_deep_node_unresolved(monkeypatch) -> None:
    monkeypatch.setattr(snmp_mib_service, "MAX_MIB_OID_RESOLUTION_PASSES", 1)
    parser = MibParser(
        """TEST-DEPTH-MIB DEFINITIONS ::= BEGIN
deepObject OBJECT-TYPE SYNTAX INTEGER MAX-ACCESS read-only STATUS current DESCRIPTION "deep" ::= { parentObject 1 }
parentObject OBJECT IDENTIFIER ::= { enterprises 999 }
END
"""
    )

    node = parser.parse()[0]

    assert node["oid"] == ""
