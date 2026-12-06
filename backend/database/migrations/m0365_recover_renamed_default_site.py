"""Recover the business site name from a renamed system fallback site."""

from uuid import uuid4


VERSION = 365
NAME = "recover_renamed_default_site"
_SYSTEM_NAMES = {"", "default site", "default_site", "默认站点", "系统默认站点"}


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("Default site recovery requires PostgreSQL")

    cursor.execute(
        """SELECT site_name
             FROM sites
            WHERE id = 'site-default'
            FOR UPDATE"""
    )
    row = cursor.fetchone()
    if row is None or str(row[0] or "").strip().casefold() in _SYSTEM_NAMES:
        return

    site_key = uuid4().hex[:12]
    cursor.execute(
        """INSERT INTO sites (
               id, site_code, site_name, country, state_province, city, district,
               contact_name, contact_phone, contact_email, timezone, address,
               status, tenant_id, created_at, updated_at
           )
           SELECT ?, ?, BTRIM(source.site_name), source.country, source.state_province,
                  source.city, source.district, source.contact_name, source.contact_phone,
                  source.contact_email, source.timezone, source.address,
                  source.status, source.tenant_id, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
             FROM sites AS source
            WHERE source.id = 'site-default'
              AND NOT EXISTS (
                  SELECT 1
                    FROM sites AS existing
                   WHERE existing.id <> source.id
                     AND LOWER(BTRIM(existing.site_code)) <> 'default_site'
                     AND existing.tenant_id IS NOT DISTINCT FROM source.tenant_id
                     AND LOWER(BTRIM(existing.site_name)) = LOWER(BTRIM(source.site_name))
              )""",
        (f"site-{site_key}", f"SITE-{site_key.upper()}"),
    )
    cursor.execute(
        """UPDATE sites
              SET site_name = 'Default Site', updated_at = CURRENT_TIMESTAMP
            WHERE id = 'site-default'"""
    )


def downgrade(cursor, use_pg: bool) -> None:
    # The recovered business site can have assignments after the upgrade.
    # Keep it and the original system row intact.
    return None
