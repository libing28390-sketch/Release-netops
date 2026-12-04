"""Add explicit WAN service classification and A/Z endpoint context."""

from __future__ import annotations


VERSION = 360
NAME = "wan_endpoint_role_context"


def _ensure_check(cursor, table: str, name: str, expression: str) -> None:
    exists = cursor.execute(
        """SELECT 1
             FROM information_schema.table_constraints
            WHERE table_schema = current_schema()
              AND table_name = ?
              AND constraint_name = ?""",
        (table, name),
    ).fetchone()
    if not exists:
        cursor.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expression}) NOT VALID"
        )
    cursor.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}")


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("WAN endpoint role/context migration requires PostgreSQL")

    for column in ("service_type", "business_purpose", "overlay_type", "access_medium"):
        cursor.execute(
            f"ALTER TABLE wan_links ADD COLUMN IF NOT EXISTS {column} TEXT NOT NULL DEFAULT 'unknown'"
        )

    endpoint_columns = (
        ("endpoint_role", "TEXT NOT NULL DEFAULT 'unknown'"),
        ("management_domain", "TEXT NOT NULL DEFAULT 'unknown'"),
        ("vrf_name", "TEXT"),
        ("peer_ip", "TEXT"),
        ("vlan_id", "INTEGER"),
    )
    for table in ("wan_link_endpoints", "wan_link_endpoint_history"):
        for column, definition in endpoint_columns:
            cursor.execute(
                f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {definition}"
            )

    # Preserve legacy labels and backfill only facts they state explicitly.
    cursor.execute(
        """UPDATE wan_links
              SET business_purpose = 'internet_access'
            WHERE business_purpose = 'unknown'
              AND lower(btrim(link_type)) IN ('internet', 'internet access', '互联网出口')"""
    )
    cursor.execute(
        """UPDATE wan_links
              SET overlay_type = 'sdwan'
            WHERE overlay_type = 'unknown'
              AND lower(btrim(link_type)) IN ('sd-wan', 'sdwan')"""
    )

    _ensure_check(
        cursor,
        "wan_links",
        "ck_wan_links_service_type_m0360",
        "service_type IN ('unknown', 'dia', 'broadband', 'mpls_l3vpn', 'mpls_l2vpn', 'ethernet_private', 'cloud_private', 'dark_fiber', 'other')",
    )
    _ensure_check(
        cursor,
        "wan_links",
        "ck_wan_links_business_purpose_m0360",
        "business_purpose IN ('unknown', 'internet_access', 'branch_interconnect', 'dc_interconnect', 'cloud_interconnect', 'other')",
    )
    _ensure_check(
        cursor,
        "wan_links",
        "ck_wan_links_overlay_type_m0360",
        "overlay_type IN ('unknown', 'none', 'sdwan', 'ipsec', 'gre', 'other')",
    )
    _ensure_check(
        cursor,
        "wan_links",
        "ck_wan_links_access_medium_m0360",
        "access_medium IN ('unknown', 'fiber', 'copper', 'cellular', 'microwave', 'satellite', 'other')",
    )
    for table in ("wan_link_endpoints", "wan_link_endpoint_history"):
        _ensure_check(
            cursor,
            table,
            f"ck_{table}_endpoint_role_m0360",
            "endpoint_role IN ('unknown', 'ce', 'pe', 'internet_edge', 'isp_gateway', 'wan_edge', 'dc_edge', 'cloud_gateway', 'handoff')",
        )
        _ensure_check(
            cursor,
            table,
            f"ck_{table}_management_domain_m0360",
            "management_domain IN ('unknown', 'enterprise', 'provider', 'partner')",
        )
        _ensure_check(
            cursor,
            table,
            f"ck_{table}_vlan_id_m0360",
            "vlan_id IS NULL OR vlan_id BETWEEN 1 AND 4094",
        )
        _ensure_check(
            cursor,
            table,
            f"ck_{table}_vrf_name_length_m0360",
            "vrf_name IS NULL OR char_length(vrf_name) <= 128",
        )

    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_wan_links_tenant_service_type_m0360 "
        "ON wan_links (tenant_id, service_type, site_id)"
    )


def downgrade(cursor, use_pg: bool) -> None:  # noqa: ARG001
    # Retain structured service and endpoint data if an older application is restored.
    return None


__all__ = ["VERSION", "NAME", "upgrade", "downgrade"]
