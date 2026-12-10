"""Customers and sales ownership of WAN business services (PR03).

* ``business_customers`` – minimal customer master data per tenant.
* ``wan_services`` gains customer, contracted bandwidth and delivery status.
  Existing rows keep ``delivery_status = 'legacy'`` and no customer; nothing is
  guessed.
* ``wan_service_sales_assignments`` – append-only ownership history with one
  active owner per service.  Rows may only be revoked once; every other
  update and every delete is rejected by a trigger.

The sales user reference is a plain FK to ``users(id)``: user tenant labels are
not reliable in single-organization mode, so same-tenant checks for users are
enforced in ``services.sales_assignment_service`` under a row lock.
"""
from __future__ import annotations

VERSION = 375
NAME = "business_customers_sales_assignments"


def _add_constraint(cursor, table: str, name: str, ddl: str) -> None:
    cursor.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = '{name}') THEN
                ALTER TABLE {table} ADD CONSTRAINT {name} {ddl};
            END IF;
        END $$;
        """
    )


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("business customers require PostgreSQL")

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS business_customers (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            customer_code TEXT NOT NULL,
            name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
            contact_name TEXT NOT NULL DEFAULT '',
            contact_phone TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_business_customers_tenant_id UNIQUE (tenant_id, id),
            CONSTRAINT uq_business_customers_tenant_code UNIQUE (tenant_id, customer_code),
            CONSTRAINT ck_business_customers_name CHECK (char_length(btrim(name)) > 0),
            CONSTRAINT ck_business_customers_code CHECK (char_length(btrim(customer_code)) > 0)
        )
        """
    )

    for column, kind in (
        ("customer_id", "TEXT"),
        ("contracted_down_bps", "BIGINT"),
        ("contracted_up_bps", "BIGINT"),
        ("delivery_status", "TEXT NOT NULL DEFAULT 'legacy'"),
    ):
        cursor.execute(f"ALTER TABLE wan_services ADD COLUMN IF NOT EXISTS {column} {kind}")
    _add_constraint(
        cursor, "wan_services", "fk_wan_services_customer_m0375",
        "FOREIGN KEY (tenant_id, customer_id) REFERENCES business_customers (tenant_id, id) ON DELETE RESTRICT",
    )
    _add_constraint(
        cursor, "wan_services", "ck_wan_services_delivery_status_m0375",
        "CHECK (delivery_status IN ('legacy', 'delivered'))",
    )
    _add_constraint(
        cursor, "wan_services", "ck_wan_services_contracted_bps_m0375",
        "CHECK ((contracted_down_bps IS NULL OR contracted_down_bps > 0) "
        "AND (contracted_up_bps IS NULL OR contracted_up_bps > 0))",
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS wan_service_sales_assignments (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            service_id TEXT NOT NULL,
            sales_user_id TEXT NOT NULL REFERENCES users (id) ON DELETE RESTRICT,
            assigned_by TEXT NOT NULL,
            assigned_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            revoked_at TIMESTAMPTZ,
            revoked_by TEXT,
            reason TEXT NOT NULL DEFAULT '',
            revoke_reason TEXT NOT NULL DEFAULT '',
            CONSTRAINT fk_wan_sales_service FOREIGN KEY (tenant_id, service_id)
                REFERENCES wan_services (tenant_id, id) ON DELETE RESTRICT,
            CONSTRAINT ck_wan_sales_revoked_after CHECK (revoked_at IS NULL OR revoked_at >= assigned_at),
            CONSTRAINT ck_wan_sales_revoked_pair CHECK ((revoked_at IS NULL) = (revoked_by IS NULL))
        )
        """
    )
    cursor.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_wan_sales_active_owner "
        "ON wan_service_sales_assignments (tenant_id, service_id) WHERE revoked_at IS NULL"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS ix_wan_sales_active_user "
        "ON wan_service_sales_assignments (sales_user_id, tenant_id, service_id) WHERE revoked_at IS NULL"
    )
    cursor.execute(
        """
        CREATE OR REPLACE FUNCTION wan_sales_assignment_append_only() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'wan_service_sales_assignments is append-only';
            END IF;
            IF OLD.revoked_at IS NOT NULL
               OR NEW.revoked_at IS NULL
               OR NEW.id IS DISTINCT FROM OLD.id
               OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.service_id IS DISTINCT FROM OLD.service_id
               OR NEW.sales_user_id IS DISTINCT FROM OLD.sales_user_id
               OR NEW.assigned_by IS DISTINCT FROM OLD.assigned_by
               OR NEW.assigned_at IS DISTINCT FROM OLD.assigned_at
               OR NEW.reason IS DISTINCT FROM OLD.reason THEN
                RAISE EXCEPTION 'a sales assignment can only be revoked once';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    cursor.execute(
        "DROP TRIGGER IF EXISTS trg_wan_sales_assignment_append_only ON wan_service_sales_assignments"
    )
    cursor.execute(
        """
        CREATE TRIGGER trg_wan_sales_assignment_append_only
        BEFORE UPDATE OR DELETE ON wan_service_sales_assignments
        FOR EACH ROW EXECUTE FUNCTION wan_sales_assignment_append_only()
        """
    )
