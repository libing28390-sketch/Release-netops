from __future__ import annotations

from services import snmp_result_types, snmp_service


def test_snmp_service_reexports_shared_result_types_without_changing_identity() -> None:
    assert snmp_service.SnmpTypedValue is snmp_result_types.SnmpTypedValue
    assert snmp_service.SnmpWalkResult is snmp_result_types.SnmpWalkResult
    assert snmp_service.SnmpInterfaceResult is snmp_result_types.SnmpInterfaceResult
    assert snmp_service.SnmpWalkTimeoutError is snmp_result_types.SnmpWalkTimeoutError


def test_shared_walk_contract_remains_list_compatible_and_keeps_failure_evidence() -> None:
    walk = snmp_result_types.SnmpWalkResult(
        [("1", "value")],
        status="partial",
        complete=False,
        reason_code="timeout",
        oid="1.3.6.1.2.1.1",
        duration_ms=12.5,
    )

    assert walk == [("1", "value")]
    assert walk.rows == [("1", "value")]
    assert walk.status == "partial"
    assert walk.complete is False
    assert walk.reason_code == "timeout"
    assert walk.oid == "1.3.6.1.2.1.1"
    assert walk.duration_ms == 12.5


def test_interface_contract_keeps_required_and_optional_coverage() -> None:
    walk = snmp_result_types.SnmpWalkResult(
        [], status="timeout", complete=False, reason_code="timeout"
    )
    result = snmp_result_types.SnmpInterfaceResult(
        [],
        collection_status="timeout",
        incomplete_oids=["ifName", "ifAlias"],
        required_incomplete_oids=["ifName"],
        optional_incomplete_oids=["ifAlias"],
        walk_results={"ifName": walk},
    )

    assert result == []
    assert result.rows == []
    assert result.complete is False
    assert result.required_incomplete_oids == ["ifName"]
    assert result.optional_incomplete_oids == ["ifAlias"]
    assert result.walk_results["ifName"] is walk
