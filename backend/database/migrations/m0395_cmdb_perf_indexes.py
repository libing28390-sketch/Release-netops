"""m0395: Add CMDB, locations, tags, credentials, business views, and VLAN join performance indexes."""
from __future__ import annotations

VERSION = 395
NAME = "cmdb_perf_indexes"

# (table_name, required_columns, index_name, ddl)
_INDEX_SPECS: tuple[tuple[str, tuple[str, ...], str, str], ...] = (
    (
        "devices",
        ("admin_credential_id",),
        "ix_perf_devices_admin_cred",
        "CREATE INDEX IF NOT EXISTS ix_perf_devices_admin_cred "
        "ON devices (admin_credential_id) "
        "WHERE admin_credential_id IS NOT NULL AND admin_credential_id <> ''",
    ),
    (
        "devices",
        ("snmp_credential_id",),
        "ix_perf_devices_snmp_cred",
        "CREATE INDEX IF NOT EXISTS ix_perf_devices_snmp_cred "
        "ON devices (snmp_credential_id) "
        "WHERE snmp_credential_id IS NOT NULL AND snmp_credential_id <> ''",
    ),
    (
        "physical_assets",
        ("credential_id",),
        "ix_perf_pa_cred",
        "CREATE INDEX IF NOT EXISTS ix_perf_pa_cred "
        "ON physical_assets (credential_id) "
        "WHERE credential_id IS NOT NULL AND credential_id <> ''",
    ),
    (
        "physical_assets",
        ("admin_credential_id",),
        "ix_perf_pa_admin_cred",
        "CREATE INDEX IF NOT EXISTS ix_perf_pa_admin_cred "
        "ON physical_assets (admin_credential_id) "
        "WHERE admin_credential_id IS NOT NULL AND admin_credential_id <> ''",
    ),
    (
        "physical_assets",
        ("snmp_credential_id",),
        "ix_perf_pa_snmp_cred",
        "CREATE INDEX IF NOT EXISTS ix_perf_pa_snmp_cred "
        "ON physical_assets (snmp_credential_id) "
        "WHERE snmp_credential_id IS NOT NULL AND snmp_credential_id <> ''",
    ),
    (
        "spatial_plans",
        ("location_id",),
        "ix_perf_spatial_plans_location",
        "CREATE INDEX IF NOT EXISTS ix_perf_spatial_plans_location "
        "ON spatial_plans (location_id)",
    ),
    (
        "spatial_layout_items",
        ("anchor_location_id",),
        "ix_perf_spatial_layout_anchor",
        "CREATE INDEX IF NOT EXISTS ix_perf_spatial_layout_anchor "
        "ON spatial_layout_items (anchor_location_id)",
    ),
    (
        "locations",
        ("parent_id",),
        "ix_perf_locations_parent",
        "CREATE INDEX IF NOT EXISTS ix_perf_locations_parent "
        "ON locations (parent_id) WHERE parent_id IS NOT NULL",
    ),
    (
        "sites",
        ("site_code",),
        "ix_perf_sites_code_lower",
        "CREATE INDEX IF NOT EXISTS ix_perf_sites_code_lower "
        "ON sites (lower(btrim(site_code)))",
    ),
    (
        "sites",
        ("site_name",),
        "ix_perf_sites_name_lower",
        "CREATE INDEX IF NOT EXISTS ix_perf_sites_name_lower "
        "ON sites (lower(btrim(site_name)))",
    ),
    (
        "service_requests",
        ("tenant_id", "business_kind", "workflow_state", "updated_at"),
        "ix_perf_service_requests_biz",
        "CREATE INDEX IF NOT EXISTS ix_perf_service_requests_biz "
        "ON service_requests (tenant_id, business_kind, workflow_state, updated_at DESC) "
        "WHERE business_kind <> 'legacy'",
    ),
    (
        "service_request_relations",
        ("child_request_id", "relation_type"),
        "ix_perf_sr_relations_child",
        "CREATE INDEX IF NOT EXISTS ix_perf_sr_relations_child "
        "ON service_request_relations (child_request_id, relation_type)",
    ),
    (
        "wan_services",
        ("tenant_id", "customer_id"),
        "ix_perf_wan_services_tenant_cust",
        "CREATE INDEX IF NOT EXISTS ix_perf_wan_services_tenant_cust "
        "ON wan_services (tenant_id, customer_id) "
        "WHERE customer_id IS NOT NULL",
    ),
    (
        "arp_table",
        ("vlan_id",),
        "ix_perf_arp_table_vlan",
        "CREATE INDEX IF NOT EXISTS ix_perf_arp_table_vlan ON arp_table (vlan_id)",
    ),
    (
        "mac_table",
        ("vlan_id",),
        "ix_perf_mac_table_vlan",
        "CREATE INDEX IF NOT EXISTS ix_perf_mac_table_vlan ON mac_table (vlan_id)",
    ),
    (
        "prefixes",
        ("vlan_id",),
        "ix_perf_prefixes_vlan",
        "CREATE INDEX IF NOT EXISTS ix_perf_prefixes_vlan "
        "ON prefixes (vlan_id) WHERE vlan_id IS NOT NULL",
    ),
    (
        "tag_assignments",
        ("resource_type", "tag_id", "resource_id"),
        "ix_perf_tag_assign_type_tag_res",
        "CREATE INDEX IF NOT EXISTS ix_perf_tag_assign_type_tag_res "
        "ON tag_assignments (resource_type, tag_id, resource_id)",
    ),
)


def _table_exists(cursor, table_name: str) -> bool:
    row = cursor.execute(
        "SELECT to_regclass(format('%I.%I', current_schema(), %s))",
        (table_name,),
    ).fetchone()
    return bool(row and row[0])


def _columns_exist(cursor, table_name: str, columns: tuple[str, ...]) -> bool:
    rows = cursor.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = %s",
        (table_name,),
    ).fetchall()
    existing = {str(row[0]) for row in rows}
    return all(col in existing for col in columns)


def upgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        return
    for table_name, required_columns, _index_name, ddl in _INDEX_SPECS:
        if _table_exists(cursor, table_name) and _columns_exist(cursor, table_name, required_columns):
            cursor.execute(ddl)


def downgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        return
    for _table_name, _required_columns, index_name, _ddl in reversed(_INDEX_SPECS):
        cursor.execute(f"DROP INDEX IF EXISTS {index_name}")
