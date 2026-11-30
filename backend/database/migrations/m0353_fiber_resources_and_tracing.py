"""Add physical fiber resource inventory, endpoint topology, measurements, and graph revision metadata."""

from __future__ import annotations

VERSION = 353
NAME = "fiber_resources_and_tracing"


def upgrade(cursor, use_pg: bool) -> None:
    del use_pg
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS fiber_enclosures (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT 'tenant-default',
            site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
            enclosure_code TEXT NOT NULL,
            name TEXT NOT NULL,
            enclosure_type TEXT NOT NULL DEFAULT 'splice_box' CHECK (
                enclosure_type IN (
                    'splice_box',
                    'terminal_box',
                    'fdt',
                    'fat',
                    'joint_closure',
                    'patch_panel',
                    'other'
                )
            ),
            location_id TEXT NULL REFERENCES locations(id) ON DELETE SET NULL,
            rack_id TEXT NULL REFERENCES racks(id) ON DELETE SET NULL,
            capacity_cores INTEGER NOT NULL DEFAULT 24 CHECK (capacity_cores >= 0),
            status TEXT NOT NULL DEFAULT 'active' CHECK (
                status IN ('active', 'planned', 'maintenance', 'retired')
            ),
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (site_id, enclosure_code)
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_enclosures_site ON fiber_enclosures(site_id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_enclosures_location ON fiber_enclosures(location_id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_enclosures_rack ON fiber_enclosures(rack_id)"
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS fiber_cables (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT 'tenant-default',
            site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
            cable_code TEXT NOT NULL,
            name TEXT NOT NULL,
            fiber_mode TEXT NOT NULL DEFAULT 'OS2' CHECK (
                fiber_mode IN ('OS2', 'OM3', 'OM4', 'OM5', 'OTHER')
            ),
            core_count INTEGER NOT NULL CHECK (core_count > 0),
            length_m DOUBLE PRECISION NULL CHECK (length_m IS NULL OR length_m >= 0),
            status TEXT NOT NULL DEFAULT 'active' CHECK (
                status IN ('active', 'planned', 'maintenance', 'fault', 'retired')
            ),
            a_location_id TEXT NULL REFERENCES locations(id) ON DELETE SET NULL,
            z_location_id TEXT NULL REFERENCES locations(id) ON DELETE SET NULL,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (site_id, cable_code)
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_cables_site ON fiber_cables(site_id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_cables_tenant_site ON fiber_cables(tenant_id, site_id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_cables_locations ON fiber_cables(a_location_id, z_location_id)"
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS fiber_cores (
            id TEXT PRIMARY KEY,
            cable_id TEXT NOT NULL REFERENCES fiber_cables(id) ON DELETE CASCADE,
            core_no INTEGER NOT NULL CHECK (core_no > 0),
            tube_color TEXT NOT NULL DEFAULT '',
            core_color TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'free' CHECK (
                status IN ('free', 'in_use', 'reserved', 'fault')
            ),
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (cable_id, core_no)
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_cores_cable_status ON fiber_cores(cable_id, status)"
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS fiber_endpoints (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT 'tenant-default',
            site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
            endpoint_kind TEXT NOT NULL CHECK (
                endpoint_kind IN ('interface_channel', 'odf_port', 'enclosure_port', 'core_end')
            ),
            label TEXT NOT NULL DEFAULT '',
            device_id TEXT NULL,
            interface_id TEXT NULL,
            odf_frame_id TEXT NULL,
            odf_port_no INTEGER NULL,
            enclosure_id TEXT NULL REFERENCES fiber_enclosures(id) ON DELETE CASCADE,
            enclosure_port_no INTEGER NULL,
            port_face TEXT NOT NULL DEFAULT 'none' CHECK (
                port_face IN ('front', 'rear', 'none')
            ),
            channel TEXT NOT NULL DEFAULT 'single',
            core_id TEXT NULL REFERENCES fiber_cores(id) ON DELETE CASCADE,
            end_side TEXT NOT NULL DEFAULT 'none' CHECK (
                end_side IN ('A', 'Z', 'none')
            ),
            status TEXT NOT NULL DEFAULT 'active' CHECK (
                status IN ('active', 'reserved', 'fault', 'retired')
            ),
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_endpoints_site_kind ON fiber_endpoints(site_id, endpoint_kind)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_endpoints_core ON fiber_endpoints(core_id, end_side)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_endpoints_iface ON fiber_endpoints(interface_id, channel)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_endpoints_odf ON fiber_endpoints(odf_frame_id, odf_port_no)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_endpoints_enclosure ON fiber_endpoints(enclosure_id, enclosure_port_no)"
    )
    cursor.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_fiber_endpoints_core_end
        ON fiber_endpoints(core_id, end_side)
        WHERE endpoint_kind = 'core_end' AND core_id IS NOT NULL AND end_side IN ('A', 'Z')
        """
    )
    cursor.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_fiber_endpoints_iface_channel
        ON fiber_endpoints(interface_id, channel)
        WHERE endpoint_kind = 'interface_channel' AND interface_id IS NOT NULL AND TRIM(interface_id) <> ''
        """
    )
    cursor.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_fiber_endpoints_odf_port
        ON fiber_endpoints(odf_frame_id, odf_port_no, port_face, channel)
        WHERE endpoint_kind = 'odf_port' AND odf_frame_id IS NOT NULL AND TRIM(odf_frame_id) <> '' AND odf_port_no IS NOT NULL
        """
    )
    cursor.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_fiber_endpoints_enclosure_port
        ON fiber_endpoints(enclosure_id, enclosure_port_no, port_face, channel)
        WHERE endpoint_kind = 'enclosure_port' AND enclosure_id IS NOT NULL AND enclosure_port_no IS NOT NULL
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS fiber_connections (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT 'tenant-default',
            site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
            connection_type TEXT NOT NULL CHECK (
                connection_type IN ('patch', 'splice', 'pass_through', 'breakout')
            ),
            src_endpoint_id TEXT NOT NULL REFERENCES fiber_endpoints(id) ON DELETE RESTRICT,
            dst_endpoint_id TEXT NOT NULL REFERENCES fiber_endpoints(id) ON DELETE RESTRICT,
            is_exclusive INTEGER NOT NULL DEFAULT 1 CHECK (is_exclusive IN (0, 1)),
            attenuation_db DOUBLE PRECISION NULL,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK (src_endpoint_id <> dst_endpoint_id)
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_connections_src ON fiber_connections(src_endpoint_id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_connections_dst ON fiber_connections(dst_endpoint_id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_connections_site ON fiber_connections(site_id)"
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS fiber_route_segments (
            id TEXT PRIMARY KEY,
            cable_id TEXT NOT NULL REFERENCES fiber_cables(id) ON DELETE CASCADE,
            seq_no INTEGER NOT NULL CHECK (seq_no > 0),
            segment_kind TEXT NOT NULL DEFAULT 'conduit' CHECK (
                segment_kind IN (
                    'conduit', 'tray', 'duct', 'shaft', 'manhole',
                    'aerial', 'riser', 'direct_buried', 'other'
                )
            ),
            location_id TEXT NULL REFERENCES locations(id) ON DELETE SET NULL,
            plan_id TEXT NULL,
            shared_duct_code TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (cable_id, seq_no)
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_route_segments_cable ON fiber_route_segments(cable_id, seq_no)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_route_segments_duct ON fiber_route_segments(shared_duct_code)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_route_segments_location ON fiber_route_segments(location_id)"
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS fiber_circuits (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT 'tenant-default',
            site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
            circuit_code TEXT NOT NULL,
            name TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'standalone' CHECK (
                role IN ('primary', 'backup', 'standalone')
            ),
            status TEXT NOT NULL DEFAULT 'active' CHECK (
                status IN ('active', 'planned', 'degraded', 'down', 'retired')
            ),
            endpoint_a_id TEXT NULL REFERENCES fiber_endpoints(id) ON DELETE RESTRICT,
            endpoint_z_id TEXT NULL REFERENCES fiber_endpoints(id) ON DELETE RESTRICT,
            core_ids_json TEXT NOT NULL DEFAULT '[]',
            cable_ids_json TEXT NOT NULL DEFAULT '[]',
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (site_id, circuit_code)
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_circuits_site ON fiber_circuits(site_id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_circuits_endpoints ON fiber_circuits(endpoint_a_id, endpoint_z_id)"
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS fiber_measurements (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT 'tenant-default',
            site_id TEXT NULL REFERENCES sites(id) ON DELETE SET NULL,
            target_type TEXT NOT NULL CHECK (
                target_type IN ('core', 'cable', 'connection', 'circuit', 'endpoint')
            ),
            target_id TEXT NOT NULL,
            direction TEXT NOT NULL DEFAULT 'A_to_Z' CHECK (
                direction IN ('A_to_Z', 'Z_to_A', 'bidirectional', 'forward', 'reverse')
            ),
            wavelength_nm INTEGER NULL CHECK (wavelength_nm IS NULL OR wavelength_nm > 0),
            loss_db DOUBLE PRECISION NOT NULL,
            unit TEXT NOT NULL DEFAULT 'dB',
            source TEXT NOT NULL DEFAULT 'otdr',
            measured_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_fiber_measurements_target ON fiber_measurements(target_type, target_id, measured_at)"
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS fiber_graph_meta (
            scope_key TEXT PRIMARY KEY,
            graph_revision INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cursor.execute(
        """
        INSERT INTO fiber_graph_meta (scope_key, graph_revision, updated_at)
        VALUES ('global', 1, CURRENT_TIMESTAMP)
        ON CONFLICT (scope_key) DO NOTHING
        """
    )


def downgrade(cursor, use_pg: bool) -> None:
    del cursor, use_pg
    return None
