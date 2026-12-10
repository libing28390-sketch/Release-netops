"""Activation → delivered service mapping (PR08/PR09).

One activation request publishes at most one business service; the unique
``activation_request_id`` makes retries and concurrent publishes harmless.
"""
from __future__ import annotations

VERSION = 380
NAME = "service_delivery_links"


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("service delivery links require PostgreSQL")
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS service_delivery_links (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            activation_request_id TEXT NOT NULL UNIQUE REFERENCES service_requests(id) ON DELETE RESTRICT,
            check_request_id TEXT NOT NULL REFERENCES service_requests(id) ON DELETE RESTRICT,
            service_id TEXT NOT NULL,
            published_by TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT fk_service_delivery_service FOREIGN KEY (tenant_id, service_id)
                REFERENCES wan_services (tenant_id, id) ON DELETE RESTRICT
        )
        """
    )
