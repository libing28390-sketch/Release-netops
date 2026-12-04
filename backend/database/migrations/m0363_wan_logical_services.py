"""Add tenant-scoped logical WAN services and independent path evidence."""

from __future__ import annotations


VERSION = 363
NAME = "wan_logical_services"


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("WAN logical services migration requires PostgreSQL")

    # PostgreSQL needs a matching unique key for every tenant-aware composite
    # foreign key below.  The entity IDs remain the public primary keys.
    cursor.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_wan_links_tenant_id_m0363 "
        "ON wan_links (tenant_id, id)"
    )
    cursor.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_devices_tenant_id_m0363 "
        "ON devices (tenant_id, id)"
    )
    cursor.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_interfaces_device_id_m0363 "
        "ON interfaces (device_id, id, if_index)"
    )
    # The baseline bootstrap already applies this ownership default.  Repeat
    # it here so the site composite FK is valid on upgraded installations too.
    cursor.execute(
        "UPDATE sites SET tenant_id = 'tenant-default' "
        "WHERE tenant_id IS NULL OR BTRIM(tenant_id) = ''"
    )
    cursor.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_sites_tenant_id_m0363 "
        "ON sites (tenant_id, id)"
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS wan_services (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            service_code TEXT NOT NULL,
            name TEXT NOT NULL,
            service_type TEXT NOT NULL DEFAULT 'unknown',
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            configuration_version INTEGER NOT NULL DEFAULT 1,
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            created_by TEXT NOT NULL DEFAULT '',
            updated_by TEXT NOT NULL DEFAULT '',
            CONSTRAINT uq_wan_services_tenant_id_m0363 UNIQUE (tenant_id, id),
            CONSTRAINT uq_wan_services_tenant_code_m0363 UNIQUE (tenant_id, service_code),
            CONSTRAINT ck_wan_services_type_m0363 CHECK (
                service_type IN ('unknown', 'l3vpn', 'l2vpn', 'sdwan_overlay', 'ipsec_vpn', 'cloud_private', 'other')
            ),
            CONSTRAINT ck_wan_services_status_m0363 CHECK (
                status IN ('active', 'inactive', 'retired')
            ),
            CONSTRAINT ck_wan_services_configuration_version_m0363 CHECK (configuration_version >= 1),
            CONSTRAINT ck_wan_services_name_m0363 CHECK (char_length(btrim(name)) > 0),
            CONSTRAINT ck_wan_services_code_m0363 CHECK (char_length(btrim(service_code)) > 0)
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_wan_services_tenant_status_m0363 "
        "ON wan_services (tenant_id, status, updated_at DESC)"
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS wan_service_configuration_history (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            service_id TEXT NOT NULL,
            configuration_version INTEGER NOT NULL,
            changed_by TEXT NOT NULL DEFAULT '',
            changed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
            CONSTRAINT uq_wan_service_configuration_version_m0363
                UNIQUE (tenant_id, service_id, configuration_version),
            CONSTRAINT fk_wan_service_configuration_history_service_m0363
                FOREIGN KEY (tenant_id, service_id)
                REFERENCES wan_services (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_wan_service_configuration_snapshot_m0363
                CHECK (jsonb_typeof(snapshot) = 'object')
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_wan_service_configuration_history_m0363 "
        "ON wan_service_configuration_history (tenant_id, service_id, configuration_version DESC)"
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS wan_service_endpoints (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            service_id TEXT NOT NULL,
            endpoint_key TEXT NOT NULL,
            endpoint_role TEXT NOT NULL DEFAULT 'unknown',
            endpoint_type TEXT NOT NULL DEFAULT 'unmanaged',
            site_id TEXT NOT NULL,
            endpoint_name TEXT NOT NULL DEFAULT '',
            device_id TEXT,
            interface_id TEXT,
            if_index INTEGER,
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_wan_service_endpoint_key_m0363 UNIQUE (tenant_id, service_id, endpoint_key),
            CONSTRAINT fk_wan_service_endpoint_service_m0363
                FOREIGN KEY (tenant_id, service_id)
                REFERENCES wan_services (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_wan_service_endpoint_site_m0363
                FOREIGN KEY (tenant_id, site_id)
                REFERENCES sites (tenant_id, id) ON DELETE RESTRICT,
            CONSTRAINT fk_wan_service_endpoint_device_m0363
                FOREIGN KEY (tenant_id, device_id)
                REFERENCES devices (tenant_id, id) ON DELETE RESTRICT,
            CONSTRAINT fk_wan_service_endpoint_interface_m0363
                FOREIGN KEY (device_id, interface_id, if_index)
                REFERENCES interfaces (device_id, id, if_index) ON DELETE RESTRICT,
            CONSTRAINT ck_wan_service_endpoint_key_m0363 CHECK (
                char_length(btrim(endpoint_key)) BETWEEN 1 AND 128
            ),
            CONSTRAINT ck_wan_service_endpoint_role_m0363 CHECK (
                endpoint_role IN ('unknown', 'ce', 'pe', 'internet_edge', 'isp_gateway', 'wan_edge', 'dc_edge', 'cloud_gateway', 'handoff')
            ),
            CONSTRAINT ck_wan_service_endpoint_type_m0363 CHECK (endpoint_type IN ('managed', 'unmanaged')),
            CONSTRAINT ck_wan_service_endpoint_site_m0363 CHECK (char_length(btrim(site_id)) > 0),
            CONSTRAINT ck_wan_service_endpoint_identity_m0363 CHECK (
                (device_id IS NULL AND interface_id IS NULL AND if_index IS NULL)
                OR (device_id IS NOT NULL AND interface_id IS NOT NULL AND if_index IS NOT NULL AND if_index > 0)
            ),
            CONSTRAINT ck_wan_service_endpoint_managed_m0363 CHECK (
                endpoint_type = 'unmanaged'
                OR (device_id IS NOT NULL AND interface_id IS NOT NULL AND if_index IS NOT NULL)
            )
        )
        """
    )

    # Keep a previously created draft of migration 0363 upgradeable in place.
    # Logical endpoints now use stable caller-defined keys instead of A/Z.
    cursor.execute(
        """SELECT column_name FROM information_schema.columns
             WHERE table_schema = current_schema()
               AND table_name = 'wan_service_endpoints'"""
    )
    endpoint_columns = {str(row[0]) for row in cursor.fetchall()}
    if "side" in endpoint_columns:
        if "endpoint_key" not in endpoint_columns:
            cursor.execute("ALTER TABLE wan_service_endpoints ADD COLUMN endpoint_key TEXT")
        cursor.execute(
            "UPDATE wan_service_endpoints SET endpoint_key = COALESCE(NULLIF(endpoint_key, ''), side)"
        )
        cursor.execute("ALTER TABLE wan_service_endpoints ALTER COLUMN endpoint_key SET NOT NULL")
        cursor.execute(
            "ALTER TABLE wan_service_endpoints DROP CONSTRAINT IF EXISTS uq_wan_service_endpoint_side_m0363"
        )
        cursor.execute(
            "ALTER TABLE wan_service_endpoints DROP CONSTRAINT IF EXISTS ck_wan_service_endpoint_side_m0363"
        )
        cursor.execute("ALTER TABLE wan_service_endpoints DROP COLUMN side")

    cursor.execute(
        """SELECT 1 FROM information_schema.table_constraints
             WHERE table_schema = current_schema()
               AND table_name = 'wan_service_endpoints'
               AND constraint_name = 'uq_wan_service_endpoint_key_m0363'"""
    )
    if cursor.fetchone() is None:
        cursor.execute(
            "ALTER TABLE wan_service_endpoints ADD CONSTRAINT uq_wan_service_endpoint_key_m0363 "
            "UNIQUE (tenant_id, service_id, endpoint_key)"
        )
    cursor.execute(
        """SELECT 1 FROM information_schema.table_constraints
             WHERE table_schema = current_schema()
               AND table_name = 'wan_service_endpoints'
               AND constraint_name = 'ck_wan_service_endpoint_key_m0363'"""
    )
    if cursor.fetchone() is None:
        cursor.execute(
            "ALTER TABLE wan_service_endpoints ADD CONSTRAINT ck_wan_service_endpoint_key_m0363 "
            "CHECK (char_length(btrim(endpoint_key)) BETWEEN 1 AND 128) NOT VALID"
        )
        cursor.execute(
            "ALTER TABLE wan_service_endpoints VALIDATE CONSTRAINT ck_wan_service_endpoint_key_m0363"
        )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_wan_service_endpoints_tenant_site_m0363 "
        "ON wan_service_endpoints (tenant_id, site_id, service_id)"
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS wan_service_circuit_members (
            tenant_id TEXT NOT NULL,
            service_id TEXT NOT NULL,
            circuit_id TEXT NOT NULL,
            membership_role TEXT NOT NULL DEFAULT 'transport',
            sort_order INTEGER NOT NULL DEFAULT 0,
            added_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            added_by TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (tenant_id, service_id, circuit_id),
            CONSTRAINT fk_wan_service_member_service_m0363
                FOREIGN KEY (tenant_id, service_id)
                REFERENCES wan_services (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_wan_service_member_circuit_m0363
                FOREIGN KEY (tenant_id, circuit_id)
                REFERENCES wan_links (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_wan_service_member_role_m0363 CHECK (
                membership_role IN ('transport', 'access', 'primary', 'backup', 'other')
            ),
            CONSTRAINT ck_wan_service_member_sort_m0363 CHECK (sort_order >= 0)
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_wan_service_members_circuit_m0363 "
        "ON wan_service_circuit_members (tenant_id, circuit_id)"
    )

    # This ledger is populated only by future service-path collectors or a
    # trusted external evidence integration.  Circuit/link health tables are
    # deliberately not referenced by the service SLA read model.
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS wan_service_path_evidence (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            service_id TEXT NOT NULL,
            configuration_version INTEGER NOT NULL,
            path_scope TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'unknown',
            reason TEXT NOT NULL DEFAULT '',
            sample_quality TEXT NOT NULL DEFAULT 'unknown',
            freshness_window_sec INTEGER NOT NULL DEFAULT 300,
            source TEXT NOT NULL DEFAULT '',
            observed_at TIMESTAMPTZ NOT NULL,
            latency_ms NUMERIC,
            packet_loss_percent NUMERIC,
            evidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT fk_wan_service_evidence_service_m0363
                FOREIGN KEY (tenant_id, service_id)
                REFERENCES wan_services (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT ck_wan_service_evidence_scope_m0363 CHECK (
                path_scope IN ('ce_pe', 'ce_ce', 'end_to_end')
            ),
            CONSTRAINT ck_wan_service_evidence_configuration_version_m0363 CHECK (
                configuration_version >= 1
            ),
            CONSTRAINT ck_wan_service_evidence_status_m0363 CHECK (
                status IN ('healthy', 'degraded', 'unhealthy', 'unknown')
            ),
            CONSTRAINT ck_wan_service_evidence_quality_m0363 CHECK (
                sample_quality IN ('valid', 'invalid', 'unknown')
            ),
            CONSTRAINT ck_wan_service_evidence_freshness_m0363 CHECK (
                freshness_window_sec BETWEEN 1 AND 86400
            ),
            CONSTRAINT ck_wan_service_evidence_latency_m0363 CHECK (latency_ms IS NULL OR latency_ms >= 0),
            CONSTRAINT ck_wan_service_evidence_loss_m0363 CHECK (
                packet_loss_percent IS NULL OR packet_loss_percent BETWEEN 0 AND 100
            ),
            CONSTRAINT ck_wan_service_evidence_json_m0363 CHECK (jsonb_typeof(evidence_json) = 'object')
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_wan_service_evidence_latest_m0363 "
        "ON wan_service_path_evidence (tenant_id, service_id, observed_at DESC)"
    )


def downgrade(cursor, use_pg: bool) -> None:  # noqa: ARG001
    # Preserve service configuration and evidence during rollback.
    return None


__all__ = ["VERSION", "NAME", "upgrade", "downgrade"]
