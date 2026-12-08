"""List-compatible SNMP result contracts shared by collectors and adapters."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
import logging
import re
from typing import Any, Optional

from services.snmp_observability import SNMP_OBSERVABILITY

logger = logging.getLogger(__name__)

_STRUCTURED_WALK_STATUSES = frozenset({
    "success", "complete_empty", "partial", "timeout", "transport_error",
    "auth_failed", "access_denied", "unsupported", "truncated",
    "invalid_response", "other",
})


# ---------------------------------------------------------------------------
# Coverage status (device interface-inventory completeness) is intentionally
# modeled as an axis independent from walk_status (protocol-level OID
# traversal completeness). A walk finishing cleanly ("success"/"complete_empty")
# proves the *protocol exchange* ended normally; it does NOT by itself prove
# the device's full interface list was captured (SNMP View restrictions,
# unreadable ifNumber, cross-table index mismatches, etc. can all still hide
# interfaces). See: Nexora SNMP Large Interface Collection Remediation V1.0,
# ch. 0.2 / 3.1 / 4.2-4.3. `complete` walk_status must never be silently
# treated as "verified" coverage_status.
# ---------------------------------------------------------------------------

_WALK_COMPLETE_STATUSES = frozenset({"success", "complete_empty"})

COVERAGE_STATUSES = frozenset({"verified", "unverified", "mismatch", "partial", "unknown"})


def determine_coverage_status(
    *,
    walk_status: str | None,
    required_oids_complete: bool = True,
    index_sets_consistent: bool = True,
    expected_count: int | None,
    observed_count: int | None,
    expected_count_readable: bool = True,
) -> str:
    """Pure, independently unit-testable coverage decision (doc ch.4.3).

    Returns one of COVERAGE_STATUSES. Never returns "verified" unless an
    independent expected-count reference agrees with the observed count AND
    the required walks finished AND cross-table indices agree.
    """
    status = str(walk_status or "").casefold()
    walk_complete = status in _WALK_COMPLETE_STATUSES

    # A required-table walk that did not finish cleanly can only ever yield
    # partial coverage evidence, regardless of any count data available.
    if not walk_complete or not required_oids_complete:
        return "partial"

    # Disagreeing index sets across required tables (ifName/ifAdminStatus/
    # ifOperStatus/...) mean the data can't be trusted as one consistent
    # inventory, but already-collected rows must still be kept.
    if not index_sets_consistent:
        return "mismatch"

    if expected_count is None or not expected_count_readable:
        return "unverified"

    if observed_count is None:
        return "unknown"

    return "verified" if expected_count == observed_count else "mismatch"


def _snmp_walk_failure_status(reason_code: str, *, timed_out: bool = False) -> str:
    """Classify explicit protocol evidence; ambiguous failures stay transport errors."""
    code = re.sub(r"[^a-z0-9]", "", str(reason_code or "").casefold())
    if timed_out or code in {"timeout", "requesttimeout", "timeouterror", "asynciotimeouterror", "sockettimeout"}:
        return "timeout"
    if code in {"invalidresponse", "invalidsnmpwalkresponse"}:
        return "invalid_response"
    if code in {"authorizationerror", "noaccess", "accessdenied"}:
        return "access_denied"
    if code in {
        "authenticationerror", "authenticationfailure", "authfailed",
        "wrongdigest", "unknownusername", "unknownuser",
    }:
        return "auth_failed"
    if code in {"unsupportedoid", "unsupportedobject", "oidnotsupported", "objectnotsupported"}:
        return "unsupported"
    return "transport_error"


SNMP_WALK_FAILURE_STATUSES = frozenset({
    "timeout", "transport_error", "auth_failed", "access_denied", "unsupported", "truncated",
    "invalid_response",
})


@dataclass(frozen=True)
class SnmpTypedValue:
    """A numeric SNMP value with its ASN.1 semantics preserved."""

    number: int | float | None
    snmp_type: str
    counter_bits: int | None = None


class SnmpWalkResult(list[tuple[str, Any]]):
    """List-compatible SNMP walk result with transport and completeness evidence."""

    def __init__(
        self,
        values: Optional[list[tuple[str, Any]]] = None,
        *,
        truncated: bool = False,
        octet_values: Optional[Mapping[str, bytes]] = None,
        status: str | None = None,
        complete: bool | None = None,
        reason_code: str = "",
        oid: str = "",
        duration_ms: float | None = None,
    ) -> None:
        super().__init__(values or [])
        self.truncated = bool(truncated)
        if status is not None:
            self.status = str(status)
        elif self.truncated:
            self.status = "truncated"
        elif complete is False:
            self.status = "partial"
        else:
            self.status = "success" if self else "complete_empty"
        self.complete = bool(
            complete
            if complete is not None
            else self.status in {"success", "complete_empty"}
        )
        self.reason_code = str(
            reason_code
            or ("row_limit_reached" if self.truncated else "")
            or ("empty_walk_capability_unverified" if self.status == "complete_empty" else "")
        )
        self.oid = str(oid or "")
        self.duration_ms = max(0.0, float(duration_ms or 0.0))
        self.octet_values: dict[str, bytes] = {
            str(suffix): bytes(value)
            for suffix, value in (octet_values or {}).items()
            if isinstance(value, (bytes, bytearray))
        }
        self._metrics_recorded = False

    def _record_metrics_once(self) -> None:
        if self._metrics_recorded:
            return
        self._metrics_recorded = True
        decoded_bytes = 0
        for suffix, value in self:
            decoded_bytes += len(str(suffix).encode("utf-8", errors="replace"))
            raw_octets = self.octet_values.get(str(suffix))
            if raw_octets is not None:
                decoded_bytes += len(raw_octets)
            elif isinstance(value, bytes):
                decoded_bytes += len(value)
            else:
                decoded_bytes += len(str(value).encode("utf-8", errors="replace"))
        SNMP_OBSERVABILITY.record_walk(
            status=self.status,
            duration_ms=self.duration_ms,
            rows=len(self),
            decoded_bytes=decoded_bytes,
            truncated=self.truncated,
        )
        if logger.isEnabledFor(logging.DEBUG):
            safe_status = self.status if self.status in _STRUCTURED_WALK_STATUSES else "other"
            logger.debug(
                "SNMP walk result finalized",
                extra={
                    "event_name": "snmp_walk_result",
                    "snmp_status": safe_status,
                    "duration_ms": round(self.duration_ms, 3),
                    "row_count": len(self),
                    "decoded_bytes": decoded_bytes,
                    "truncated": bool(self.truncated),
                },
            )

    def record_metrics(self) -> None:
        """Record this finalized walk once, including adapter-created results."""
        self._record_metrics_once()

    @property
    def rows(self) -> list[tuple[str, Any]]:
        """Expose rows explicitly without changing legacy list behavior."""
        return list(self)

    def mark_completed(self, *, duration_ms: float | None = None) -> None:
        self.complete = not self.truncated
        self.status = (
            "truncated" if self.truncated
            else "success" if self
            else "complete_empty"
        )
        self.reason_code = (
            "row_limit_reached" if self.truncated
            else "empty_walk_capability_unverified" if not self
            else ""
        )
        if duration_ms is not None:
            self.duration_ms = max(0.0, float(duration_ms))
        self._record_metrics_once()

    def mark_failed(
        self,
        reason_code: str,
        *,
        timed_out: bool = False,
        duration_ms: float | None = None,
    ) -> None:
        self.complete = False
        self.status = (
            "truncated" if self.truncated
            else "partial" if self
            else _snmp_walk_failure_status(reason_code, timed_out=timed_out)
        )
        self.reason_code = str(
            "row_limit_reached" if self.truncated
            else reason_code or ("timeout" if timed_out else "transport_error")
        )
        if duration_ms is not None:
            self.duration_ms = max(0.0, float(duration_ms))
        self._record_metrics_once()


class SnmpInterfaceResult(list[dict[str, Any]]):
    """List-compatible interface sample with required/optional walk coverage."""

    collection_started_at: datetime | None = None
    collection_finished_at: datetime | None = None

    def __init__(
        self,
        values: Optional[list[dict[str, Any]]] = None,
        *,
        collection_status: str = "success",
        incomplete_oids: Optional[list[str]] = None,
        required_incomplete_oids: Optional[list[str]] = None,
        optional_incomplete_oids: Optional[list[str]] = None,
        truncated_oids: Optional[list[str]] = None,
        walk_results: Optional[Mapping[str, SnmpWalkResult]] = None,
        coverage_status: str | None = None,
        expected_interface_count: int | None = None,
        observed_interface_count: int | None = None,
        physical_interface_count: int | None = None,
        logical_interface_count: int | None = None,
        unknown_interface_count: int | None = None,
        missing_ifindices: Optional[list[int]] = None,
        unexpected_ifindices: Optional[list[int]] = None,
    ) -> None:
        super().__init__(values or [])
        self.collection_status = str(collection_status or "unknown")
        # `walk_status` is the explicit, documented name for this axis
        # (protocol-level OID traversal completeness). Kept as an alias of
        # collection_status so existing call sites are untouched.
        self.walk_status = self.collection_status
        self.status = self.collection_status
        self.complete = self.collection_status == "success"
        self.incomplete_oids = list(dict.fromkeys(incomplete_oids or []))
        self.required_incomplete_oids = list(dict.fromkeys(required_incomplete_oids or []))
        self.optional_incomplete_oids = list(dict.fromkeys(optional_incomplete_oids or []))
        self.truncated_oids = list(dict.fromkeys(truncated_oids or []))
        self.walk_results = dict(walk_results or {})

        # --- Coverage axis (device interface-inventory completeness). See
        # module-level note above determine_coverage_status(): a caller that
        # doesn't pass these explicitly gets a computed, non-fabricated
        # default -- never an implicit "verified".
        self.expected_interface_count = expected_interface_count
        self.observed_interface_count = observed_interface_count
        self.physical_interface_count = physical_interface_count
        self.logical_interface_count = logical_interface_count
        self.unknown_interface_count = unknown_interface_count
        self.missing_ifindices = list(dict.fromkeys(missing_ifindices or []))
        self.unexpected_ifindices = list(dict.fromkeys(unexpected_ifindices or []))
        self.coverage_status = str(
            coverage_status
            if coverage_status is not None
            else determine_coverage_status(
                walk_status=self.walk_status,
                required_oids_complete=not self.required_incomplete_oids,
                index_sets_consistent=not (self.missing_ifindices or self.unexpected_ifindices),
                expected_count=self.expected_interface_count,
                observed_count=self.observed_interface_count,
            )
        )

    @property
    def rows(self) -> list[dict[str, Any]]:
        """Expose structured rows while preserving list compatibility."""
        return list(self)


class SnmpWalkTimeoutError(Exception):
    """A diagnostic SNMP walk timed out, optionally after collecting partial values."""

    def __init__(self, partial_results: list[tuple[str, str]]):
        super().__init__("SNMP WALK timed out")
        if isinstance(partial_results, SnmpWalkResult):
            self.partial_results = partial_results
        else:
            self.partial_results = SnmpWalkResult(
                list(partial_results or []),
                status="partial" if partial_results else "timeout",
                complete=False,
                reason_code="timeout",
            )
        self.reason_code = "timeout"
