from __future__ import annotations

import asyncio
import json
import logging

import pytest

from services import snmp_discovery_service
from services import snmp_import_identification_service
from services import snmp_service
from database import get_db_connection


def test_librenms_os_display_name_is_not_used_as_device_model(monkeypatch):
    monkeypatch.setattr(snmp_discovery_service, "ensure_rules_available", lambda: {"status": "cached"})
    monkeypatch.setattr(
        snmp_discovery_service,
        "_resolve_optional_identity_rule",
        lambda *_args, **_kwargs: {
            "vendor": "H3C",
            "platform": "h3c_comware",
            "os_key": "comware",
            "display_name": "HPE Comware",
        },
    )

    identity = snmp_discovery_service.resolve_snmp_vendor_identity(
        object(),
        sys_object_id=".1.3.6.1.4.1.25506.11.1.1",
        sys_descr="H3C Comware Version 7.1.070",
    )

    assert identity["vendor"] == "H3C"
    assert identity["model"] == ""
    assert identity["os_key"] == "comware"


def test_sysdescr_supplies_software_version_without_supplying_model():
    identity = snmp_discovery_service.classify_identity(
        sys_object_id=".1.3.6.1.4.1.2011.2.23.13",
        sys_descr="Huawei Versatile Routing Platform Software, Version 5.170 (S12700E-8 V200R019C10SPC500)",
    )
    assert identity["model"] == ""
    assert identity["software_version"] == "5.170"


def test_snmp_identity_preserves_explicit_h3c_model_without_vendor_prefix(monkeypatch):
    monkeypatch.setattr(snmp_discovery_service, "ensure_rules_available", lambda: {"status": "cached"})
    monkeypatch.setattr(snmp_discovery_service, "_resolve_optional_identity_rule", lambda *_args, **_kwargs: None)

    identity = snmp_discovery_service.resolve_snmp_vendor_identity(
        object(),
        sys_object_id=".1.3.6.1.4.1.25506.11.1.1",
        sys_descr=(
            "H3C Comware Platform Software, Software Version 7.1.070\r\n"
            "H3C S6850\r\nCopyright (c) New H3C Technologies Co., Ltd."
        ),
        asset_vendor="H3C",
        asset_model="H3C S5130",
    )

    assert identity["vendor"] == "H3C"
    assert identity["model"] == "S5130"


def test_model_name_strips_only_the_exact_canonical_vendor_prefix():
    normalize = snmp_discovery_service.normalize_model_name

    assert normalize("H3C", "H3C S6850") == "S6850"
    assert normalize("Cisco", "Cisco Catalyst 9300") == "Catalyst 9300"
    assert normalize("Huawei", "NE40E") == "NE40E"
    assert normalize("H3C", "SecPath F1090") == "SecPath F1090"
    assert normalize("H3C", "XH3C S6850") == "XH3C S6850"


def test_import_model_prefers_operator_and_chassis_over_stale_sysdescr_values() -> None:
    assert snmp_import_identification_service._select_import_model(
        vendor="H3C",
        declared_model="",
        current_asset_model="H3C Comware Platform Software, Version 7.1.064",
        current_device_model="H3C Comware Platform Software, Version 7.1.064",
        chassis_model="H3C F1060",
        observed_sysdescr_model="H3C Comware Platform Software, Version 7.1.064",
    ) == "F1060"
    assert snmp_import_identification_service._select_import_model(
        vendor="H3C",
        declared_model="H3C F1060",
        current_asset_model="H3C Comware Platform Software, Version 7.1.064",
        current_device_model="H3C Comware Platform Software, Version 7.1.064",
        chassis_model="H3C WX5540H-HCL",
        observed_sysdescr_model="H3C Comware Platform Software, Version 7.1.064",
    ) == "F1060"
    assert snmp_import_identification_service._select_import_model(
        vendor="H3C",
        declared_model="",
        current_asset_model="H3C S6850",
        current_device_model="H3C S6850",
        chassis_model="H3C S6850",
        observed_sysdescr_model="H3C Comware Platform Software, Version 7.1.070",
    ) == "S6850"


def test_cisco_sysdescr_software_description_is_not_exposed_as_hardware_model() -> None:
    sys_descr = (
        "Cisco IOS Software, C2960 Software (C2960-LANBASEK9-M), "
        "Version 15.7(3)M, RELEASE SOFTWARE"
    )
    identity = snmp_discovery_service.classify_identity(
        vendor="Cisco",
        sys_object_id=".1.3.6.1.4.1.9.1.1208",
        sys_descr=sys_descr,
    )

    assert identity["software_version"] == "15.7(3)M"
    assert identity["model"] == ""
    assert snmp_import_identification_service._select_import_model(
        vendor="Cisco",
        declared_model="",
        current_asset_model=sys_descr,
        current_device_model=sys_descr,
        chassis_model="",
        observed_sysdescr_model=sys_descr,
    ) == ""
    assert snmp_import_identification_service._select_import_model(
        vendor="Cisco",
        declared_model=sys_descr,
        current_asset_model="",
        current_device_model="",
        chassis_model="",
        observed_sysdescr_model=sys_descr,
    ) == ""


def test_import_model_keeps_confirmed_model_without_a_current_chassis_probe() -> None:
    assert snmp_import_identification_service._select_import_model(
        vendor="Cisco",
        declared_model="C2960-24TT-L",
        current_asset_model="C2960-24TT-L",
        current_device_model="C2960-24TT-L",
        chassis_model="",
        observed_sysdescr_model="Cisco IOS Software, Version 15.7(3)M",
    ) == "C2960-24TT-L"


def test_import_identity_snapshot_keeps_raw_sysdescr_and_preserves_other_discovery_data(isolated_db) -> None:
    device_id = "device-snmp-identity-snapshot"
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO devices (id, hostname, ip_address, platform, status) VALUES (?, ?, ?, ?, ?)",
            (device_id, "edge-01", "192.0.2.60", "cisco_ios", "online"),
        )
        conn.execute(
            """INSERT INTO snmp_device_discoveries (
                   device_id, model, software_version, sys_object_id, sys_descr, sys_name,
                   metrics_json, interface_json, exporter_json, observed_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                device_id,
                "legacy-software-description",
                "15.7(2)M",
                ".1.3.6.1.4.1.9.1.1",
                "Old Cisco IOS sysDescr",
                "edge-old",
                '{"cpu":"retained"}',
                '{"ports":"retained"}',
                '{"export":"retained"}',
                "2026-10-01T00:00:00+00:00",
                "2026-10-01T00:00:00+00:00",
            ),
        )
        snmp_import_identification_service._persist_import_identity_discovery(
            conn,
            device_id=device_id,
            vendor="Cisco",
            platform="cisco_ios",
            model="",
            software_version="15.7(3)M",
            sys_object_id=".1.3.6.1.4.1.9.1.1208",
            sys_descr="Cisco IOS Software, C2960 Software, Version 15.7(3)M",
            sys_name="edge-01",
            identity_source="sysObjectID",
            identity_reason="Cisco identity matched",
            model_source="sysdescr_rejected",
        )
        conn.commit()
        first_observed_at = conn.execute(
            "SELECT observed_at FROM snmp_device_discoveries WHERE device_id = ?",
            (device_id,),
        ).fetchone()["observed_at"]
        snmp_import_identification_service._persist_import_identity_discovery(
            conn,
            device_id=device_id,
            vendor="Cisco",
            platform="cisco_ios",
            model="",
            software_version="",
            sys_object_id="",
            sys_descr="",
            sys_name="",
            identity_source="",
            identity_reason="Partial probe returned no identity fields",
            model_source="unknown",
        )
        conn.commit()
        row = conn.execute(
            """SELECT vendor, platform, model, software_version, sys_object_id,
                      sys_descr, sys_name, status, reason, identity_json,
                      metrics_json, interface_json, exporter_json, observed_at
                 FROM snmp_device_discoveries WHERE device_id = ?""",
            (device_id,),
        ).fetchone()

    assert row["vendor"] == "Cisco"
    assert row["model"] == ""
    assert row["software_version"] == "15.7(3)M"
    assert row["sys_descr"] == "Cisco IOS Software, C2960 Software, Version 15.7(3)M"
    assert row["sys_name"] == "edge-01"
    assert row["status"] == "identified"
    assert row["observed_at"] == first_observed_at
    assert json.loads(row["identity_json"])["hardware_model_source"] == "sysdescr_rejected"
    assert row["metrics_json"] == '{"cpu":"retained"}'
    assert row["interface_json"] == '{"ports":"retained"}'
    assert row["exporter_json"] == '{"export":"retained"}'


@pytest.mark.parametrize("field", ["snmp_get", "snmp_walk"])
def test_optional_librenms_identity_read_failure_is_logged_without_sensitive_details(
    monkeypatch,
    caplog,
    field: str,
) -> None:
    best_system_rule = {
        "vendor": "Cisco",
        "identity_match": {"score": 10},
    }

    monkeypatch.setattr(
        snmp_discovery_service,
        "resolve_rule",
        lambda _conn, identity: best_system_rule
        if "snmp_get" not in identity and "snmp_walk" not in identity
        else None,
    )
    monkeypatch.setattr(
        snmp_discovery_service,
        "identity_snmp_probe_plan",
        lambda *_args, **_kwargs: [{"field": field, "oid": "1.3.6.1.2.1.1.1.0"}],
    )
    monkeypatch.setattr(
        snmp_discovery_service,
        "get_db_connection",
        lambda: type("ClosedConnection", (), {"close": lambda _self: None})(),
    )

    async def fail_read(*_args, **_kwargs):
        raise RuntimeError("community=secret-community; target=203.0.113.10")

    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", fail_read)
    monkeypatch.setattr(snmp_service, "_snmp_walk_versioned", fail_read)
    caplog.set_level(logging.DEBUG)

    result = asyncio.run(
        snmp_discovery_service._resolve_live_librenms_rule(
            ip="203.0.113.10",
            community="secret-community",
            port=161,
            snmp_version="2c",
            identity={"sys_object_id": ".1.3.6.1.4.1.9.1.1208"},
        )
    )

    assert result is best_system_rule
    assert "secret-community" not in caplog.text
    assert "203.0.113.10" not in caplog.text


def test_librenms_bootstrap_failure_keeps_builtin_identity_available(monkeypatch, caplog) -> None:
    class RecordingConnection:
        statements: list[str]

        def __init__(self) -> None:
            self.statements = []

        def execute(self, statement: str) -> None:
            self.statements.append(statement)

    def fail_bootstrap() -> None:
        raise RuntimeError("bootstrap secret: repository-token")

    monkeypatch.setattr(snmp_discovery_service, "ensure_rules_available", fail_bootstrap)
    monkeypatch.setattr(snmp_discovery_service, "resolve_rule", lambda *_args: None)
    caplog.set_level(logging.DEBUG)
    conn = RecordingConnection()

    result = snmp_discovery_service.resolve_snmp_vendor_identity(
        conn,
        sys_object_id=".1.3.6.1.4.1.9.1.1208",
    )

    assert result["status"] == "identified"
    assert result["vendor"] == "Cisco"
    assert result["source"] == "sysObjectID"
    assert conn.statements == [
        "SAVEPOINT snmp_identity_rule_resolution",
        "RELEASE SAVEPOINT snmp_identity_rule_resolution",
    ]
    assert "repository-token" not in caplog.text


def test_librenms_rule_query_failure_recovers_only_to_savepoint(monkeypatch, caplog) -> None:
    class RecordingConnection:
        def __init__(self) -> None:
            self.statements: list[str] = []
            self.pending_writes = ["caller-owned write"]
            self.savepoints: dict[str, list[str]] = {}
            self.rollback_calls = 0

        def execute(self, statement: str) -> None:
            self.statements.append(statement)
            if statement == "SAVEPOINT snmp_identity_rule_resolution":
                self.savepoints["snmp_identity_rule_resolution"] = list(self.pending_writes)
            elif statement == "ROLLBACK TO SAVEPOINT snmp_identity_rule_resolution":
                self.pending_writes = list(self.savepoints["snmp_identity_rule_resolution"])
            elif statement == "RELEASE SAVEPOINT snmp_identity_rule_resolution":
                self.savepoints.pop("snmp_identity_rule_resolution", None)

        def rollback(self) -> None:
            self.rollback_calls += 1
            self.pending_writes.clear()

    def fail_rule_query(*_args) -> None:
        raise RuntimeError("rule query secret: database-password")

    monkeypatch.setattr(snmp_discovery_service, "ensure_rules_available", lambda: None)
    monkeypatch.setattr(snmp_discovery_service, "resolve_rule", fail_rule_query)
    caplog.set_level(logging.DEBUG)
    conn = RecordingConnection()

    result = snmp_discovery_service.resolve_snmp_vendor_identity(
        conn,
        sys_object_id=".1.3.6.1.4.1.9.1.1208",
    )

    assert result["vendor"] == "Cisco"
    assert result["source"] == "sysObjectID"
    assert conn.statements == [
        "SAVEPOINT snmp_identity_rule_resolution",
        "ROLLBACK TO SAVEPOINT snmp_identity_rule_resolution",
        "RELEASE SAVEPOINT snmp_identity_rule_resolution",
    ]
    assert conn.pending_writes == ["caller-owned write"]
    assert conn.rollback_calls == 0
    assert "database-password" not in caplog.text


def test_optional_rule_failure_preserves_prior_postgres_transaction_state(isolated_db, monkeypatch) -> None:
    connection = isolated_db["module"].get_db_connection()
    try:
        connection.execute("CREATE TEMP TABLE caller_owned_identity_write (value TEXT NOT NULL)")
        connection.execute(
            "INSERT INTO caller_owned_identity_write (value) VALUES (?)",
            ("before optional lookup",),
        )

        def fail_rule_query(*_args):
            raise RuntimeError("optional rule lookup failed")

        monkeypatch.setattr(snmp_discovery_service, "ensure_rules_available", lambda: None)
        monkeypatch.setattr(snmp_discovery_service, "resolve_rule", fail_rule_query)
        result = snmp_discovery_service.resolve_snmp_vendor_identity(
            connection,
            sys_object_id=".1.3.6.1.4.1.9.1.1208",
        )

        assert result["vendor"] == "Cisco"
        assert connection.execute(
            "SELECT value FROM caller_owned_identity_write"
        ).fetchone()["value"] == "before optional lookup"
        connection.execute(
            "INSERT INTO caller_owned_identity_write (value) VALUES (?)",
            ("after optional lookup",),
        )
        connection.commit()
        assert connection.execute(
            "SELECT COUNT(*) AS count FROM caller_owned_identity_write"
        ).fetchone()["count"] == 2
    finally:
        connection.close()


@pytest.mark.parametrize(
    "failed_statement, expected_statements",
    [
        (
            "SAVEPOINT snmp_identity_rule_resolution",
            ["SAVEPOINT snmp_identity_rule_resolution"],
        ),
        (
            "ROLLBACK TO SAVEPOINT snmp_identity_rule_resolution",
            [
                "SAVEPOINT snmp_identity_rule_resolution",
                "ROLLBACK TO SAVEPOINT snmp_identity_rule_resolution",
            ],
        ),
        (
            "RELEASE SAVEPOINT snmp_identity_rule_resolution",
            [
                "SAVEPOINT snmp_identity_rule_resolution",
                "ROLLBACK TO SAVEPOINT snmp_identity_rule_resolution",
                "RELEASE SAVEPOINT snmp_identity_rule_resolution",
            ],
        ),
    ],
)
def test_savepoint_database_failures_propagate_without_connection_rollback(
    monkeypatch,
    caplog,
    failed_statement: str,
    expected_statements: list[str],
) -> None:
    class DatabaseFailure(RuntimeError):
        pass

    class RecordingConnection:
        def __init__(self) -> None:
            self.statements: list[str] = []
            self.pending_writes = ["caller-owned write"]
            self.rollback_calls = 0

        def execute(self, statement: str) -> None:
            self.statements.append(statement)
            if statement == failed_statement:
                raise DatabaseFailure("database operation failed")

        def rollback(self) -> None:
            self.rollback_calls += 1
            self.pending_writes.clear()

    def fail_rule_query(*_args) -> None:
        raise RuntimeError("optional rule unavailable")

    monkeypatch.setattr(snmp_discovery_service, "ensure_rules_available", lambda: None)
    monkeypatch.setattr(snmp_discovery_service, "resolve_rule", fail_rule_query)
    caplog.set_level(logging.DEBUG)
    conn = RecordingConnection()

    with pytest.raises(DatabaseFailure, match="database operation failed") as exc_info:
        snmp_discovery_service.resolve_snmp_vendor_identity(
            conn,
            sys_object_id=".1.3.6.1.4.1.9.1.1208",
        )

    assert conn.statements == expected_statements
    assert conn.pending_writes == ["caller-owned write"]
    assert conn.rollback_calls == 0
    assert "database operation failed" not in caplog.text
    if failed_statement != "SAVEPOINT snmp_identity_rule_resolution":
        assert isinstance(exc_info.value.__cause__, RuntimeError)
        assert str(exc_info.value.__cause__) == "optional rule unavailable"
