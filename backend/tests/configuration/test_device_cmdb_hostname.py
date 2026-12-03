from __future__ import annotations

from api import devices
from database import get_db_connection


def _read_devices(**overrides):
    # Supply the same plain values FastAPI resolves from Query defaults.
    # Direct router calls otherwise receive the Query descriptor itself.
    params = {
        'search': None, 'platform': None, 'role': None, 'status': None,
        'role_exact': False, 'site': None, 'vendor': None,
        'device_category': None, 'include_facets': False,
        'mode': 'full', 'sort_key': 'hostname', 'sort_direction': 'asc',
        'page': 1, 'page_size': 10, 'asset_type': 'all',
    }
    params.update(overrides)
    return devices.read_devices(**params)


def _seed_hostname_projection_rows() -> None:
    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO physical_assets (id, asset_type, hostname, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            ("asset-cmdb-zulu", "network_device", "cmdb-zulu", "2026-10-01", "2026-10-01"),
        )
        conn.execute(
            """
            INSERT INTO physical_assets (id, asset_type, hostname, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            ("asset-cmdb-alpha", "network_device", "cmdb-alpha", "2026-10-01", "2026-10-01"),
        )
        conn.execute(
            """
            INSERT INTO devices (id, asset_id, hostname, ip_address, platform, status)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("device-cmdb-zulu", "asset-cmdb-zulu", "stale-zulu", "192.0.2.10", "cisco_ios", "online"),
        )
        conn.execute(
            """
            INSERT INTO devices (id, asset_id, hostname, ip_address, platform, status)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("device-cmdb-alpha", "asset-cmdb-alpha", "stale-alpha", "192.0.2.11", "cisco_ios", "online"),
        )
        conn.execute(
            """
            INSERT INTO devices (id, hostname, ip_address, platform, status)
            VALUES (?, ?, ?, ?, ?)
            """,
            ("device-legacy", "legacy-charlie", "192.0.2.12", "cisco_ios", "online"),
        )
        conn.commit()


def test_device_list_projects_linked_hostname_from_cmdb_for_full_light_and_paged_reads(isolated_db):
    _seed_hostname_projection_rows()

    full = _read_devices(sort_key="hostname", page=1, page_size=10)
    assert [item["hostname"] for item in full["items"]] == [
        "cmdb-alpha",
        "cmdb-zulu",
        "legacy-charlie",
    ]

    light = _read_devices(mode="light", sort_key="hostname", page=1, page_size=2)
    assert [item["hostname"] for item in light["items"]] == ["cmdb-alpha", "cmdb-zulu"]

    paged = _read_devices(mode="light", sort_key="hostname", page=2, page_size=2)
    assert [item["hostname"] for item in paged["items"]] == ["legacy-charlie"]

    legacy_array = _read_devices(page=None, page_size=None)
    assert [item['hostname'] for item in legacy_array] == ['cmdb-alpha', 'cmdb-zulu', 'legacy-charlie']


def test_topology_device_mode_keeps_interface_data_without_config_history(isolated_db):
    _seed_hostname_projection_rows()
    with get_db_connection() as conn:
        conn.execute(
            'UPDATE devices SET config_history = ? WHERE id = ?',
            ('[{"id":"snapshot-1"}]', 'device-cmdb-alpha'),
        )
        conn.execute(
            'INSERT INTO interfaces (id, device_id, interface_name, oper_status) VALUES (?, ?, ?, ?)',
            ('interface-cmdb-alpha', 'device-cmdb-alpha', 'GigabitEthernet1/0/1', 'up'),
        )
        conn.commit()

    result = _read_devices(
        mode='topology',
        asset_type='network_device',
        sort_key='hostname',
        page=1,
        page_size=10,
    )
    alpha = next(item for item in result['items'] if item['id'] == 'device-cmdb-alpha')

    assert result['total'] == 3
    assert alpha['interface_data'][0]['name'] == 'GigabitEthernet1/0/1'
    assert alpha['interface_data'][0]['status'] == 'up'
    assert alpha['config_history'] == []
    assert 'current_config' not in alpha


def test_device_list_search_and_sort_use_cmdb_hostname(isolated_db):
    _seed_hostname_projection_rows()

    searched = _read_devices(search="cmdb-alpha", mode="light", page=1, page_size=10)
    assert [item["hostname"] for item in searched["items"]] == ["cmdb-alpha"]
    assert _read_devices(search='stale-alpha', mode='light')['total'] == 0

    descending = _read_devices(
        mode="light",
        sort_key="hostname",
        sort_direction="desc",
        page=1,
        page_size=10,
    )
    assert [item["hostname"] for item in descending["items"]] == [
        "legacy-charlie",
        "cmdb-zulu",
        "cmdb-alpha",
    ]


def test_paged_network_device_health_counts_cover_the_filtered_inventory(isolated_db):
    _seed_hostname_projection_rows()
    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO physical_assets (id, asset_type, hostname, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            ("asset-health-server", "server", "health-server", "2026-10-01", "2026-10-01"),
        )
        conn.execute(
            """
            INSERT INTO devices (id, asset_id, hostname, ip_address, platform, status)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("device-health-server", "asset-health-server", "health-server", "192.0.2.99", "linux", "online"),
        )
        conn.commit()

    result = _read_devices(
        mode='light',
        asset_type='network_device',
        page=1,
        page_size=1,
    )

    assert result['total'] == 3
    assert len(result['items']) == 1
    assert result['health_counts']['healthy'] == 3
    assert result['health_counts']['warning'] == 0


def test_device_list_displays_rack_name_instead_of_internal_rack_identifier(isolated_db):
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO sites (id, site_code, site_name) VALUES (?, ?, ?)",
            ("site-rack-display", "SITE-RACK-DISPLAY", "Rack Display Site"),
        )
        conn.execute(
            """
            INSERT INTO racks (id, site_id, rack_code, rack_name, name)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                "RACK_7606EAF9A973",
                "site-rack-display",
                "RACK-CODE-001",
                "RACK_7606EAF9A973",
                "WH-DC-02-R01",
            ),
        )
        conn.execute(
            """
            INSERT INTO physical_assets (
                id, asset_type, hostname, site_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "asset-rack-display-001",
                "network_device",
                "switch-rack-display",
                "site-rack-display",
                "2026-10-01",
                "2026-10-01",
            ),
        )
        conn.execute(
            """
            INSERT INTO devices (id, asset_id, rack_id, hostname, ip_address, platform, status)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "device-rack-display-001",
                "asset-rack-display-001",
                "RACK_7606EAF9A973",
                "switch-rack-display",
                "192.0.2.30",
                "h3c_comware",
                "online",
            ),
        )
        conn.commit()

    devices = _read_devices(mode="light", search="switch-rack-display", page=1, page_size=10)

    assert len(devices["items"]) == 1
    assert devices["items"][0]["rack_name"] == "WH-DC-02-R01"
    assert devices["items"][0]["rack_name"] != "RACK_7606EAF9A973"


def test_device_list_paginates_logical_devices_once_when_asset_has_stack_placements(isolated_db):
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO sites (id, site_code, site_name) VALUES (?, ?, ?)",
            ("site-stack-list", "SITE-STACK-LIST", "Stack List Site"),
        )
        conn.execute(
            """INSERT INTO racks (id, site_id, rack_code, rack_name, name, datacenter)
               VALUES (?, ?, ?, ?, ?, ?)""",
            ("rack-stack-list-a", "site-stack-list", "RACK-STACK-A", "Rack A", "Rack A", "DC-A"),
        )
        conn.execute(
            """INSERT INTO racks (id, site_id, rack_code, rack_name, name, datacenter)
               VALUES (?, ?, ?, ?, ?, ?)""",
            ("rack-stack-list-b", "site-stack-list", "RACK-STACK-B", "Rack B", "Rack B", "DC-B"),
        )
        conn.execute(
            "INSERT INTO device_types (id, vendor, model) VALUES (?, ?, ?)",
            ("device-type-stack-list", "H3C", "Stack List Switch"),
        )
        conn.execute(
            """INSERT INTO physical_assets (
                   id, asset_type, hostname, management_ip, site_id, created_at, updated_at
               ) VALUES (?, 'network_device', ?, ?, ?, ?, ?)""",
            (
                "asset-stack-list",
                "logical-stack",
                "192.0.2.40",
                "site-stack-list",
                "2026-10-01",
                "2026-10-01",
            ),
        )
        conn.execute(
            """INSERT INTO devices (id, asset_id, hostname, ip_address, platform, status, site_id)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                "device-stack-list",
                "asset-stack-list",
                "logical-stack",
                "192.0.2.40",
                "h3c_comware",
                "online",
                "site-stack-list",
            ),
        )
        conn.execute(
            """INSERT INTO devices (id, hostname, ip_address, platform, status, site_id)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                "device-unlinked-list",
                "unlinked-device",
                "192.0.2.41",
                "h3c_comware",
                "online",
                "site-stack-list",
            ),
        )
        conn.execute(
            """INSERT INTO asset_stack_members (id, asset_id, member_number, role, serial_number)
               VALUES (?, ?, ?, ?, ?)""",
            ("stack-member-list-1", "asset-stack-list", 1, "master", "STACK-SN-1"),
        )
        conn.execute(
            """INSERT INTO asset_stack_members (id, asset_id, member_number, role, serial_number)
               VALUES (?, ?, ?, ?, ?)""",
            ("stack-member-list-2", "asset-stack-list", 2, "standby", "STACK-SN-2"),
        )
        conn.execute(
            """INSERT INTO rack_devices (
                   id, name, rack_id, device_type_id, start_u, position, asset_id,
                   stack_member_id, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "rack-placement-stack-list-1",
                "logical-stack member 1",
                "rack-stack-list-a",
                "device-type-stack-list",
                40,
                "front",
                "asset-stack-list",
                "stack-member-list-1",
                "2026-10-01",
                "2026-10-01",
            ),
        )
        conn.execute(
            """INSERT INTO rack_devices (
                   id, name, rack_id, device_type_id, start_u, position, asset_id,
                   stack_member_id, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                "rack-placement-stack-list-2",
                "logical-stack member 2",
                "rack-stack-list-b",
                "device-type-stack-list",
                38,
                "rear",
                "asset-stack-list",
                "stack-member-list-2",
                "2026-10-01",
                "2026-10-01",
            ),
        )
        conn.commit()

    first_page = _read_devices(
        mode="light", asset_type="network_device", sort_key="hostname", page=1, page_size=1,
    )
    second_page = _read_devices(
        mode="light", asset_type="network_device", sort_key="hostname", page=2, page_size=1,
    )

    assert first_page["total"] == second_page["total"] == 2
    assert [item["id"] for item in first_page["items"]] == ["device-stack-list"]
    assert [item["id"] for item in second_page["items"]] == ["device-unlinked-list"]

    with get_db_connection() as conn:
        placements = conn.execute(
            """SELECT stack_member_id, rack_id, start_u, position
                 FROM rack_devices WHERE asset_id = ? ORDER BY stack_member_id""",
            ("asset-stack-list",),
        ).fetchall()
    assert [tuple(row) for row in placements] == [
        ("stack-member-list-1", "rack-stack-list-a", 40, "front"),
        ("stack-member-list-2", "rack-stack-list-b", 38, "rear"),
    ]


def test_device_list_legacy_rack_alias_does_not_choose_an_ambiguous_location(isolated_db):
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO sites (id, site_code, site_name) VALUES (?, ?, ?)",
            ("site-legacy-rack-list", "SITE-LEGACY-RACK-LIST", "Legacy Rack List Site"),
        )
        conn.execute(
            """INSERT INTO racks (id, site_id, rack_code, rack_name, name, datacenter)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                "rack-legacy-list-a",
                "site-legacy-rack-list",
                "RACK-LEGACY-A",
                "legacy-rack-alias",
                "Rack A",
                "DC-A",
            ),
        )
        conn.execute(
            """INSERT INTO racks (id, site_id, rack_code, rack_name, name, datacenter)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                "rack-legacy-list-b",
                "site-legacy-rack-list",
                "RACK-LEGACY-B",
                "legacy-rack-alias",
                "Rack B",
                "DC-B",
            ),
        )
        conn.execute(
            """INSERT INTO physical_assets (
                   id, asset_type, hostname, management_ip, site_id, rack, created_at, updated_at
               ) VALUES (?, 'network_device', ?, ?, ?, ?, ?, ?)""",
            (
                "asset-legacy-rack-list",
                "legacy-rack-device",
                "192.0.2.50",
                "site-legacy-rack-list",
                "legacy-rack-alias",
                "2026-10-01",
                "2026-10-01",
            ),
        )
        conn.execute(
            """INSERT INTO devices (id, asset_id, hostname, ip_address, platform, status, site_id)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                "device-legacy-rack-list",
                "asset-legacy-rack-list",
                "legacy-rack-device",
                "192.0.2.50",
                "h3c_comware",
                "online",
                "site-legacy-rack-list",
            ),
        )
        conn.commit()

    result = _read_devices(mode="light", asset_type="network_device", page=1, page_size=10)

    assert result["total"] == 1
    assert len(result["items"]) == 1
    assert result["items"][0]["id"] == "device-legacy-rack-list"
    assert result["items"][0]["rack_code"] == ""
    assert result["items"][0]["rack_name"] == ""


def test_linked_device_update_keeps_current_cmdb_hostname_when_payload_differs_or_omits_it(isolated_db):
    with get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO physical_assets (id, asset_type, hostname, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            ("asset-update-cmdb", "network_device", "cmdb-authoritative", "2026-10-01", "2026-10-01"),
        )
        conn.execute(
            """
            INSERT INTO devices (id, asset_id, hostname, ip_address, platform, status)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("device-update-cmdb", "asset-update-cmdb", "stale-device-name", "192.0.2.20", "cisco_ios", "online"),
        )
        conn.commit()

    devices.update_device(
        "device-update-cmdb",
        {
            "hostname": "payload-name-must-be-ignored",
            "ip_address": "192.0.2.21",
            "platform": "cisco_ios",
        },
    )
    devices.update_device(
        "device-update-cmdb",
        {
            "ip_address": "192.0.2.22",
            "platform": "cisco_ios",
        },
    )

    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT d.hostname AS device_hostname, pa.hostname AS asset_hostname
            FROM devices d
            JOIN physical_assets pa ON pa.id = d.asset_id
            WHERE d.id = ?
            """,
            ("device-update-cmdb",),
        ).fetchone()

    assert row["asset_hostname"] == "cmdb-authoritative"
    assert row["device_hostname"] == "cmdb-authoritative"
