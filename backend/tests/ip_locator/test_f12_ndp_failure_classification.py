from __future__ import annotations

from services.ipam_current_ndp_collection_service import _failure_status


class InvalidSNMPWalkResponse(RuntimeError):
    reason_code = "invalid_response"


def test_ambiguous_no_such_object_walk_response_is_not_unsupported() -> None:
    error = InvalidSNMPWalkResponse("SNMP walk returned NoSuchObject/NoSuchInstance")

    assert _failure_status(error) == ("partial", "snmp_table_partial")
