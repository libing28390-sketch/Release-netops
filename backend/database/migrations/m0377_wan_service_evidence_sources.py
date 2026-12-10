"""Registered evidence sources for business-service path quality (PR05).

``wan_service_path_evidence`` (m0363) had readers but no producer.  Link-level
samples already exist (platform line probes, device NQA).  A sample becomes
business evidence only through an explicit, approved registration that names
the service, the source, the path scope and the service configuration version
it was approved for; scope is never inferred from addresses or device types.

``source_sample_key`` makes projection idempotent: a sample is projected into a
service at most once.
"""
from __future__ import annotations

VERSION = 377
NAME = "wan_service_evidence_sources"


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("WAN service evidence sources require PostgreSQL")
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS wan_service_evidence_sources (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            service_id TEXT NOT NULL,
            source_kind TEXT NOT NULL CHECK (source_kind IN ('line_probe', 'nqa')),
            source_ref TEXT NOT NULL,
            link_id TEXT NOT NULL,
            path_scope TEXT NOT NULL CHECK (path_scope IN ('ce_pe', 'ce_ce', 'end_to_end')),
            direction TEXT NOT NULL DEFAULT 'round_trip' CHECK (direction IN ('round_trip', 'a_to_z', 'z_to_a')),
            configuration_version INTEGER NOT NULL CHECK (configuration_version >= 1),
            freshness_window_sec INTEGER NOT NULL DEFAULT 300 CHECK (freshness_window_sec BETWEEN 30 AND 86400),
            approved_by TEXT NOT NULL,
            approved_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            enabled BOOLEAN NOT NULL DEFAULT TRUE,
            watermark TIMESTAMPTZ,
            CONSTRAINT fk_wan_evidence_source_service FOREIGN KEY (tenant_id, service_id)
                REFERENCES wan_services (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT uq_wan_evidence_source UNIQUE (tenant_id, service_id, source_kind, source_ref)
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS ix_wan_evidence_sources_enabled "
        "ON wan_service_evidence_sources (source_kind) WHERE enabled"
    )
    cursor.execute(
        "ALTER TABLE wan_service_path_evidence ADD COLUMN IF NOT EXISTS source_sample_key TEXT"
    )
    cursor.execute(
        "ALTER TABLE wan_service_path_evidence ADD COLUMN IF NOT EXISTS evidence_source_id TEXT"
    )
    cursor.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_wan_service_evidence_sample "
        "ON wan_service_path_evidence (tenant_id, service_id, source_sample_key) WHERE source_sample_key IS NOT NULL"
    )
