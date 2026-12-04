"""Store independent A/Z IF-MIB samples without changing the A-side projection."""

from __future__ import annotations


VERSION = 361
NAME = "wan_endpoint_measurement_samples"


def _backfill_history_measurement_versions(cursor) -> None:
    """Collapse metadata-only endpoint versions into a stable counter binding."""
    cursor.execute(
        """WITH prior AS (
                 SELECT h.id, h.link_id, h.side, h.endpoint_version,
                        h.endpoint_type, h.device_id, h.interface_id, h.if_index,
                        h.counter_orientation, h.measurement_scope,
                        ROW_NUMBER() OVER (
                            PARTITION BY h.link_id, h.side
                            ORDER BY h.endpoint_version, h.id
                        ) AS row_number,
                        LAG(h.endpoint_type) OVER (
                            PARTITION BY h.link_id, h.side
                            ORDER BY h.endpoint_version, h.id
                        ) AS prior_endpoint_type,
                        LAG(h.device_id) OVER (
                            PARTITION BY h.link_id, h.side
                            ORDER BY h.endpoint_version, h.id
                        ) AS prior_device_id,
                        LAG(h.interface_id) OVER (
                            PARTITION BY h.link_id, h.side
                            ORDER BY h.endpoint_version, h.id
                        ) AS prior_interface_id,
                        LAG(h.if_index) OVER (
                            PARTITION BY h.link_id, h.side
                            ORDER BY h.endpoint_version, h.id
                        ) AS prior_if_index,
                        LAG(h.counter_orientation) OVER (
                            PARTITION BY h.link_id, h.side
                            ORDER BY h.endpoint_version, h.id
                        ) AS prior_counter_orientation,
                        LAG(h.measurement_scope) OVER (
                            PARTITION BY h.link_id, h.side
                            ORDER BY h.endpoint_version, h.id
                        ) AS prior_measurement_scope
                   FROM wan_link_endpoint_history h
             ), changed AS (
                 SELECT *,
                        CASE
                            WHEN row_number = 1
                              OR endpoint_type IS DISTINCT FROM prior_endpoint_type
                              OR device_id IS DISTINCT FROM prior_device_id
                              OR interface_id IS DISTINCT FROM prior_interface_id
                              OR if_index IS DISTINCT FROM prior_if_index
                              OR counter_orientation IS DISTINCT FROM prior_counter_orientation
                              OR measurement_scope IS DISTINCT FROM prior_measurement_scope
                            THEN 1 ELSE 0
                        END AS measurement_change
                   FROM prior
             ), grouped AS (
                 SELECT id, link_id, side, endpoint_version,
                        SUM(measurement_change) OVER (
                            PARTITION BY link_id, side
                            ORDER BY endpoint_version, id
                            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
                        ) AS measurement_group
                   FROM changed
             ), versions AS (
                 SELECT id,
                        MIN(endpoint_version) OVER (
                            PARTITION BY link_id, side, measurement_group
                        ) AS measurement_binding_version
                   FROM grouped
             )
             UPDATE wan_link_endpoint_history h
                SET measurement_binding_version = v.measurement_binding_version
               FROM versions v
              WHERE v.id = h.id"""
    )


def _backfill_current_measurement_versions(cursor) -> None:
    cursor.execute(
        """UPDATE wan_link_endpoints e
              SET measurement_binding_version = COALESCE(
                  (
                      SELECT h.measurement_binding_version
                        FROM wan_link_endpoint_history h
                       WHERE h.link_id = e.link_id
                         AND h.side = e.side
                         AND h.endpoint_version = e.binding_version
                         AND h.valid_to IS NULL
                       LIMIT 1
                  ),
                  e.binding_version,
                  1
              )"""
    )


def _backfill_legacy_a_sample_versions(cursor, table: str) -> None:
    cursor.execute(
        f"""UPDATE {table} s
                SET quality_flags = jsonb_set(
                    CASE WHEN jsonb_typeof(s.quality_flags) = 'object'
                         THEN s.quality_flags ELSE '{{}}'::jsonb END,
                    '{{measurement_scope_version}}',
                    to_jsonb(COALESCE((
                        SELECT h.measurement_binding_version
                          FROM wan_link_endpoint_history h
                         WHERE h.link_id = s.link_id
                           AND h.side = 'A'
                           AND h.valid_from <= s.sampled_at
                           AND (h.valid_to IS NULL OR h.valid_to > s.sampled_at)
                         ORDER BY h.endpoint_version DESC
                         LIMIT 1
                    ), 0)),
                    TRUE
                )
              WHERE jsonb_exists(s.quality_flags, 'measurement_scope_version')"""
    )


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("WAN endpoint measurement samples require PostgreSQL")

    for table in ("wan_link_endpoints", "wan_link_endpoint_history"):
        cursor.execute(
            f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS measurement_binding_version INTEGER NOT NULL DEFAULT 1"
        )
        constraint_name = f"ck_{table}_measurement_binding_version_m0361"
        cursor.execute(
            """SELECT 1
                 FROM information_schema.table_constraints
                WHERE table_schema = current_schema()
                  AND table_name = ?
                  AND constraint_name = ?""",
            (table, constraint_name),
        )
        if cursor.fetchone() is None:
            cursor.execute(
                f"ALTER TABLE {table} ADD CONSTRAINT {constraint_name} "
                "CHECK (measurement_binding_version >= 1) NOT VALID"
            )
        cursor.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {constraint_name}")

    _backfill_history_measurement_versions(cursor)
    _backfill_current_measurement_versions(cursor)

    # Old A samples tagged a metadata binding version. Map that value to the
    # measurement identity effective at the sample time. Samples without a
    # provable history row get version 0 so the next poll starts a safe baseline.
    _backfill_legacy_a_sample_versions(cursor, "wan_link_samples_1m")
    _backfill_legacy_a_sample_versions(cursor, "wan_link_samples_1m_partitioned")

    cursor.execute(
        """CREATE TABLE IF NOT EXISTS wan_endpoint_samples (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            link_id TEXT NOT NULL,
            side TEXT NOT NULL,
            endpoint_id TEXT NOT NULL,
            binding_version INTEGER NOT NULL,
            measurement_binding_version INTEGER NOT NULL,
            device_id TEXT,
            interface_id TEXT,
            if_index INTEGER,
            counter_orientation TEXT NOT NULL DEFAULT 'normal',
            measurement_scope TEXT NOT NULL DEFAULT 'shared_interface',
            sampled_at TIMESTAMPTZ NOT NULL,
            in_octets NUMERIC(20,0),
            out_octets NUMERIC(20,0),
            in_octets_hc NUMERIC(20,0),
            out_octets_hc NUMERIC(20,0),
            in_octets_32 BIGINT,
            out_octets_32 BIGINT,
            counter_width INTEGER,
            counter_source TEXT NOT NULL DEFAULT 'unknown',
            counter_quality TEXT NOT NULL DEFAULT 'unknown',
            counter_discontinuity_time BIGINT,
            device_uptime_cs BIGINT,
            speed_mbps NUMERIC(14,3),
            in_errors NUMERIC(20,0),
            out_errors NUMERIC(20,0),
            in_discards NUMERIC(20,0),
            out_discards NUMERIC(20,0),
            download_bps BIGINT,
            upload_bps BIGINT,
            download_util_pct NUMERIC(7,3),
            upload_util_pct NUMERIC(7,3),
            admin_status TEXT NOT NULL DEFAULT 'unknown',
            oper_status TEXT NOT NULL DEFAULT 'unknown',
            collection_status TEXT NOT NULL DEFAULT 'unknown',
            quality_flags JSONB NOT NULL DEFAULT '{}'::jsonb,
            collection_latency_ms INTEGER,
            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            CONSTRAINT ck_wan_endpoint_samples_side_m0361 CHECK (side IN ('A', 'Z')),
            CONSTRAINT ck_wan_endpoint_samples_binding_version_m0361 CHECK (binding_version >= 1),
            CONSTRAINT ck_wan_endpoint_samples_measurement_binding_version_m0361 CHECK (measurement_binding_version >= 1),
            CONSTRAINT ck_wan_endpoint_samples_orientation_m0361 CHECK (counter_orientation IN ('normal', 'reversed')),
            CONSTRAINT ck_wan_endpoint_samples_scope_m0361 CHECK (measurement_scope IN ('dedicated', 'shared_interface')),
            CONSTRAINT ck_wan_endpoint_samples_counter_width_m0361 CHECK (counter_width IS NULL OR counter_width IN (32, 64)),
            CONSTRAINT uq_wan_endpoint_samples_measurement_time_m0361 UNIQUE (
                tenant_id, link_id, side, endpoint_id, measurement_binding_version, sampled_at
            )
        )"""
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_wan_endpoint_samples_scope_time_m0361 "
        "ON wan_endpoint_samples (tenant_id, link_id, side, sampled_at DESC)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_wan_endpoint_samples_binding_time_m0361 "
        "ON wan_endpoint_samples (link_id, side, endpoint_id, measurement_binding_version, sampled_at DESC)"
    )

    current_status_columns = (
        "z_admin_status",
        "z_oper_status",
        "transport_status",
        "application_status",
    )
    for column in current_status_columns:
        cursor.execute(
            f"ALTER TABLE wan_link_current_status ADD COLUMN IF NOT EXISTS {column} TEXT NOT NULL DEFAULT 'unknown'"
        )


def downgrade(cursor, use_pg: bool) -> None:  # noqa: ARG001
    # Keep endpoint samples and their identity history if application code rolls back.
    return None


__all__ = ["VERSION", "NAME", "upgrade", "downgrade"]
