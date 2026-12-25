"""m0389: Add optional seat/info_point, department, and owner fields with partial indexes on ip_addresses."""
from __future__ import annotations

VERSION = 389
NAME = "ip_address_location_fields"


def upgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        raise RuntimeError("ip_address_location_fields requires PostgreSQL")

    cursor.execute("ALTER TABLE ip_addresses ADD COLUMN IF NOT EXISTS info_point TEXT NOT NULL DEFAULT ''")
    cursor.execute("ALTER TABLE ip_addresses ADD COLUMN IF NOT EXISTS department TEXT NOT NULL DEFAULT ''")
    cursor.execute("ALTER TABLE ip_addresses ADD COLUMN IF NOT EXISTS owner TEXT NOT NULL DEFAULT ''")

    # Partial btree for fast department prefix/exact filtering & suggestions (skips empty rows)
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_ip_addresses_department_partial
        ON ip_addresses (department)
        WHERE department <> ''
        """
    )

    # Partial pg_trgm GIN indexes for ILIKE search without bloating index writes on empty rows
    cursor.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    for col in ("info_point", "department", "owner"):
        cursor.execute(
            f"""
            CREATE INDEX IF NOT EXISTS ix_ip_addresses_{col}_trgm
            ON ip_addresses USING gin ({col} gin_trgm_ops)
            WHERE {col} <> ''
            """
        )


def downgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        raise RuntimeError("ip_address_location_fields requires PostgreSQL")

    for col in ("info_point", "department", "owner"):
        cursor.execute(f"DROP INDEX IF EXISTS ix_ip_addresses_{col}_trgm")
    cursor.execute("DROP INDEX IF EXISTS ix_ip_addresses_department_partial")
    cursor.execute("ALTER TABLE ip_addresses DROP COLUMN IF EXISTS owner")
    cursor.execute("ALTER TABLE ip_addresses DROP COLUMN IF EXISTS department")
    cursor.execute("ALTER TABLE ip_addresses DROP COLUMN IF EXISTS info_point")
