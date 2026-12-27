"""m0394: Add IPAM and IP locator performance indexes (btree, GiST, partial, optional pg_trgm)."""
from __future__ import annotations

VERSION = 394
NAME = "ipam_locator_perf_indexes"

_INDEX_SPECS: tuple[tuple[str, str, str], ...] = (
    (
        "locator_invalidation_outbox",
        "ix_locator_outbox_scope_active",
        "CREATE INDEX IF NOT EXISTS ix_locator_outbox_scope_active "
        "ON locator_invalidation_outbox (scope_hash) "
        "WHERE status IN ('pending', 'processing')",
    ),
    (
        "ipam_vips",
        "ix_perf_ipam_vips_address",
        "CREATE INDEX IF NOT EXISTS ix_perf_ipam_vips_address ON ipam_vips (address)",
    ),
    (
        "ipam_vips",
        "ix_perf_ipam_vips_prefix_id",
        "CREATE INDEX IF NOT EXISTS ix_perf_ipam_vips_prefix_id "
        "ON ipam_vips (prefix_id) WHERE prefix_id IS NOT NULL",
    ),
    (
        "ipam_vips",
        "ix_perf_ipam_vips_backup_device_id",
        "CREATE INDEX IF NOT EXISTS ix_perf_ipam_vips_backup_device_id "
        "ON ipam_vips (backup_device_id) WHERE backup_device_id IS NOT NULL",
    ),
    (
        "ipam_vips",
        "ix_perf_ipam_vips_address_inet_gist",
        "CREATE INDEX IF NOT EXISTS ix_perf_ipam_vips_address_inet_gist "
        "ON ipam_vips USING gist (address_inet inet_ops)",
    ),
    (
        "ip_addresses",
        "ix_perf_ip_addresses_pool_id",
        "CREATE INDEX IF NOT EXISTS ix_perf_ip_addresses_pool_id "
        "ON ip_addresses (pool_id) WHERE pool_id IS NOT NULL",
    ),
    (
        "ip_addresses",
        "ix_perf_ip_addresses_ip_address",
        "CREATE INDEX IF NOT EXISTS ix_perf_ip_addresses_ip_address "
        "ON ip_addresses (ip_address) WHERE ip_address IS NOT NULL AND ip_address <> ''",
    ),
    (
        "audit_events",
        "ix_perf_audit_events_target_time",
        "CREATE INDEX IF NOT EXISTS ix_perf_audit_events_target_time "
        "ON audit_events (target_type, target_id, created_at DESC)",
    ),
    (
        "route_table",
        "ix_perf_route_table_active_updated",
        "CREATE INDEX IF NOT EXISTS ix_perf_route_table_active_updated "
        "ON route_table (last_updated DESC) WHERE COALESCE(active, 1) = 1",
    ),
    (
        "interface_telemetry_raw",
        "ix_perf_intf_telemetry_raw_dev_ts",
        "CREATE INDEX IF NOT EXISTS ix_perf_intf_telemetry_raw_dev_ts "
        "ON interface_telemetry_raw (device_id, ts DESC)",
    ),
    (
        "ipam_dhcp_leases",
        "ix_perf_ipam_dhcp_leases_address",
        "CREATE INDEX IF NOT EXISTS ix_perf_ipam_dhcp_leases_address "
        "ON ipam_dhcp_leases (address)",
    ),
    (
        "ipam_aggregates",
        "ix_perf_ipam_aggregates_cidr_gist",
        "CREATE INDEX IF NOT EXISTS ix_perf_ipam_aggregates_cidr_gist "
        "ON ipam_aggregates USING gist (prefix_cidr inet_ops)",
    ),
    (
        "vlans",
        "ix_perf_vlans_vlan_id",
        "CREATE INDEX IF NOT EXISTS ix_perf_vlans_vlan_id ON vlans (vlan_id)",
    ),
    (
        "vlan_business_bindings",
        "ix_perf_vlan_business_bindings_vlan_id",
        "CREATE INDEX IF NOT EXISTS ix_perf_vlan_business_bindings_vlan_id "
        "ON vlan_business_bindings (vlan_id)",
    ),
    (
        "network_endpoints",
        "ix_perf_network_endpoints_switch_id",
        "CREATE INDEX IF NOT EXISTS ix_perf_network_endpoints_switch_id "
        "ON network_endpoints (switch_id) WHERE switch_id IS NOT NULL",
    ),
)

_TRGM_INDEX_SPECS: tuple[tuple[str, str, str], ...] = (
    (
        "ipam_vips",
        "ix_perf_ipam_vips_address_trgm",
        "CREATE INDEX IF NOT EXISTS ix_perf_ipam_vips_address_trgm "
        "ON ipam_vips USING gin (address gin_trgm_ops)",
    ),
    (
        "ipam_vips",
        "ix_perf_ipam_vips_description_trgm",
        "CREATE INDEX IF NOT EXISTS ix_perf_ipam_vips_description_trgm "
        "ON ipam_vips USING gin (description gin_trgm_ops)",
    ),
    (
        "ip_addresses",
        "ix_perf_ip_addresses_mac_trgm",
        "CREATE INDEX IF NOT EXISTS ix_perf_ip_addresses_mac_trgm "
        "ON ip_addresses USING gin (mac_address gin_trgm_ops)",
    ),
    (
        "ipam_dhcp_leases",
        "ix_perf_ipam_dhcp_leases_address_trgm",
        "CREATE INDEX IF NOT EXISTS ix_perf_ipam_dhcp_leases_address_trgm "
        "ON ipam_dhcp_leases USING gin (address gin_trgm_ops)",
    ),
    (
        "ipam_dhcp_leases",
        "ix_perf_ipam_dhcp_leases_mac_trgm",
        "CREATE INDEX IF NOT EXISTS ix_perf_ipam_dhcp_leases_mac_trgm "
        "ON ipam_dhcp_leases USING gin (mac_address gin_trgm_ops)",
    ),
)


def _table_exists(cursor, table_name: str) -> bool:
    row = cursor.execute(
        "SELECT to_regclass(format('%I.%I', current_schema(), %s))",
        (table_name,),
    ).fetchone()
    return bool(row and row[0])


def _has_pg_trgm(cursor) -> bool:
    row = cursor.execute(
        "SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'"
    ).fetchone()
    return bool(row)


def upgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        return
    for table_name, _index_name, ddl in _INDEX_SPECS:
        if _table_exists(cursor, table_name):
            cursor.execute(ddl)
    if _has_pg_trgm(cursor):
        for table_name, _index_name, ddl in _TRGM_INDEX_SPECS:
            if _table_exists(cursor, table_name):
                cursor.execute(ddl)


def downgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        return
    for _table_name, index_name, _ddl in (*_TRGM_INDEX_SPECS, *_INDEX_SPECS):
        cursor.execute(f"DROP INDEX IF EXISTS {index_name}")
