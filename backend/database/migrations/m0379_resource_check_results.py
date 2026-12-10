"""Resource check results and resource reservations (PR07).

* resource_check_results – the approved, immutable snapshot of an RC
  (decision, deterministic hash, validity).  Validity is evaluated against the
  server clock whenever it is used; a stored ``validity`` only records
  terminal facts (conditions met, consumed, superseded).
* business_resource_reservations – link from a request to an authoritative
  reservation.  Exclusive resources can have only one active hold.  Resource
  types without an automatic reservation API (PR07a) are recorded as
  ``manual`` with state ``pending_confirmation`` and are never shown as locked.
"""
from __future__ import annotations

VERSION = 379
NAME = "resource_check_results"


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("resource checks require PostgreSQL")
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS resource_check_results (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            request_id TEXT NOT NULL REFERENCES service_requests(id) ON DELETE RESTRICT,
            revision INTEGER NOT NULL CHECK (revision >= 1),
            decision TEXT NOT NULL CHECK (decision IN ('approved', 'conditional')),
            validity TEXT NOT NULL CHECK (validity IN ('approved', 'conditional', 'conditions_met', 'consumed', 'superseded')),
            approved_snapshot JSONB NOT NULL,
            snapshot_hash TEXT NOT NULL,
            conditions JSONB NOT NULL DEFAULT '[]'::jsonb,
            approved_by TEXT NOT NULL,
            approved_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            valid_until TIMESTAMPTZ NOT NULL,
            conditions_confirmed_by TEXT,
            conditions_confirmed_at TIMESTAMPTZ,
            consumed_by_request_id TEXT,
            UNIQUE (request_id, revision)
        )
        """
    )
    cursor.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_resource_check_one_current "
        "ON resource_check_results (request_id) WHERE validity <> 'superseded'"
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS business_resource_reservations (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            check_request_id TEXT NOT NULL REFERENCES service_requests(id) ON DELETE RESTRICT,
            activation_request_id TEXT REFERENCES service_requests(id) ON DELETE RESTRICT,
            resource_type TEXT NOT NULL,
            resource_id TEXT NOT NULL,
            quantity BIGINT NOT NULL DEFAULT 1 CHECK (quantity > 0),
            mode TEXT NOT NULL CHECK (mode IN ('automatic', 'manual')),
            reservation_ref TEXT,
            operation_key TEXT NOT NULL UNIQUE,
            state TEXT NOT NULL CHECK (state IN ('pending', 'held', 'pending_confirmation', 'allocated',
                                                 'released', 'expired', 'failed')),
            expires_at TIMESTAMPTZ,
            failure_reason TEXT NOT NULL DEFAULT '',
            version INTEGER NOT NULL DEFAULT 1,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    # One active claim per exclusive resource (RC-02).
    cursor.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_business_reservation_active "
        "ON business_resource_reservations (tenant_id, resource_type, resource_id) "
        "WHERE state IN ('pending', 'held', 'pending_confirmation', 'allocated')"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS ix_business_reservation_check ON business_resource_reservations (check_request_id)"
    )
