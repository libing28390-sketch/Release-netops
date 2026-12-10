"""Lightweight multi-step workflow on top of service requests (PR06).

Only new business request kinds use steps; every existing service request is
``business_kind = 'legacy'`` and keeps its original state machine.

* workflow_templates / _versions / _steps – published versions are immutable.
* service_request_steps – one row per step attempt; history is append-only
  (a return creates a new attempt) and at most one step is active.
* service_request_relations – check → activation links (append-only, revoke).
* business_request_idempotency – replay protection for business actions.
* business_number_counters – atomic per-day business numbers.
"""
from __future__ import annotations

VERSION = 378
NAME = "service_request_workflow"


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("service request workflow requires PostgreSQL")

    for column, kind in (
        ("business_kind", "TEXT NOT NULL DEFAULT 'legacy'"),
        ("workflow_version_id", "TEXT"),
        ("workflow_state", "TEXT"),
        ("row_version", "INTEGER NOT NULL DEFAULT 1"),
        ("customer_id", "TEXT"),
    ):
        cursor.execute(f"ALTER TABLE service_requests ADD COLUMN IF NOT EXISTS {column} {kind}")
    cursor.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_service_requests_business_kind_m0378') THEN
                ALTER TABLE service_requests ADD CONSTRAINT ck_service_requests_business_kind_m0378
                    CHECK (business_kind IN ('legacy', 'resource_check', 'activation'));
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_service_requests_workflow_m0378') THEN
                ALTER TABLE service_requests ADD CONSTRAINT ck_service_requests_workflow_m0378
                    CHECK ((business_kind = 'legacy') = (workflow_version_id IS NULL));
            END IF;
        END $$;
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS workflow_templates (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            template_key TEXT NOT NULL,
            name TEXT NOT NULL,
            business_kind TEXT NOT NULL CHECK (business_kind IN ('resource_check', 'activation')),
            catalog_item_id TEXT NOT NULL REFERENCES service_catalog_items(id) ON DELETE RESTRICT,
            active BOOLEAN NOT NULL DEFAULT TRUE,
            current_version INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, template_key)
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS workflow_template_versions (
            id TEXT PRIMARY KEY,
            template_id TEXT NOT NULL REFERENCES workflow_templates(id) ON DELETE RESTRICT,
            version INTEGER NOT NULL CHECK (version >= 1),
            catalog_version_id TEXT NOT NULL REFERENCES service_catalog_versions(id) ON DELETE RESTRICT,
            form_schema_json JSONB NOT NULL DEFAULT '{"fields": []}'::jsonb,
            state TEXT NOT NULL DEFAULT 'published' CHECK (state IN ('published', 'retired')),
            published_by TEXT NOT NULL,
            published_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (template_id, version)
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS workflow_template_steps (
            id TEXT PRIMARY KEY,
            version_id TEXT NOT NULL REFERENCES workflow_template_versions(id) ON DELETE RESTRICT,
            step_key TEXT NOT NULL,
            ordinal INTEGER NOT NULL CHECK (ordinal >= 1),
            action_kind TEXT NOT NULL CHECK (action_kind IN ('check', 'approve', 'execute', 'accept', 'archive', 'publish')),
            group_id TEXT NOT NULL REFERENCES ticket_assignment_groups(id) ON DELETE RESTRICT,
            required_fields_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            allowed_return_step TEXT,
            due_minutes INTEGER CHECK (due_minutes IS NULL OR due_minutes > 0),
            UNIQUE (version_id, step_key),
            UNIQUE (version_id, ordinal)
        )
        """
    )
    cursor.execute(
        """
        CREATE OR REPLACE FUNCTION workflow_template_steps_immutable() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'published workflow steps are immutable; publish a new version';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    cursor.execute("DROP TRIGGER IF EXISTS trg_workflow_template_steps_immutable ON workflow_template_steps")
    cursor.execute(
        "CREATE TRIGGER trg_workflow_template_steps_immutable BEFORE UPDATE OR DELETE ON workflow_template_steps "
        "FOR EACH ROW EXECUTE FUNCTION workflow_template_steps_immutable()"
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS service_request_steps (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            request_id TEXT NOT NULL REFERENCES service_requests(id) ON DELETE RESTRICT,
            step_key TEXT NOT NULL,
            ordinal INTEGER NOT NULL,
            action_kind TEXT NOT NULL,
            attempt INTEGER NOT NULL DEFAULT 1 CHECK (attempt >= 1),
            state TEXT NOT NULL CHECK (state IN ('queued', 'ready', 'in_progress', 'passed', 'rejected',
                                                 'returned', 'skipped', 'cancelled', 'invalidated')),
            group_id TEXT NOT NULL,
            assignee_id TEXT,
            actor_id TEXT,
            activated_at TIMESTAMPTZ,
            started_at TIMESTAMPTZ,
            finished_at TIMESTAMPTZ,
            reason TEXT NOT NULL DEFAULT '',
            result_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            evidence_refs JSONB NOT NULL DEFAULT '[]'::jsonb,
            row_version INTEGER NOT NULL DEFAULT 1,
            UNIQUE (request_id, step_key, attempt)
        )
        """
    )
    cursor.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_sr_steps_one_active "
        "ON service_request_steps (request_id) WHERE state IN ('ready', 'in_progress')"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS ix_sr_steps_group_queue "
        "ON service_request_steps (group_id, state) WHERE state IN ('ready', 'in_progress')"
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS service_request_relations (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            parent_request_id TEXT NOT NULL REFERENCES service_requests(id) ON DELETE RESTRICT,
            child_request_id TEXT NOT NULL REFERENCES service_requests(id) ON DELETE RESTRICT,
            relation_type TEXT NOT NULL CHECK (relation_type IN ('activation_from_check')),
            approved_revision INTEGER,
            approved_snapshot_hash TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            revoked_at TIMESTAMPTZ,
            revoked_by TEXT,
            revoke_reason TEXT NOT NULL DEFAULT '',
            CHECK (parent_request_id <> child_request_id)
        )
        """
    )
    cursor.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_sr_relation_one_active_activation "
        "ON service_request_relations (parent_request_id) "
        "WHERE relation_type = 'activation_from_check' AND revoked_at IS NULL"
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS business_request_idempotency (
            tenant_id TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            operation TEXT NOT NULL,
            idem_key TEXT NOT NULL,
            payload_hash TEXT NOT NULL,
            response_json JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, actor_id, operation, idem_key)
        )
        """
    )
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS business_number_counters (
            number_scope TEXT NOT NULL,
            kind TEXT NOT NULL,
            business_date DATE NOT NULL,
            last_value INTEGER NOT NULL,
            PRIMARY KEY (number_scope, kind, business_date)
        )
        """
    )
