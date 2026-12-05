"""Current ARP rows need evidence classes before they can be called hosts."""

from services.ipam_discovery_service import (
    _classify_current_endpoint_rows,
    _collapse_pending_current_endpoint_duplicates,
    _current_infrastructure_ip_keys,
    _endpoint_inventory_observations,
)


def _arp(ip: str, mac: str, vlan: str = '7') -> dict:
    return {
        'ip': ip, 'mac': mac, 'vlan': vlan, 'tenant_id': 'tenant-default',
        'site_id': 'site-a', 'source_device_id': 'switch-a',
        'context_source': 'snmp', 'context_type': 'unknown', 'local_context_key': '',
        'evidence_status': 'recent', 'coverage_complete': True,
    }


def _fdb(mac: str, *, vlan: str = '7', path: str = 'access_edge') -> dict:
    return {
        'mac': mac, 'vlan': vlan, 'tenant_id': 'tenant-default',
        'site_id': 'site-a', 'source_device_id': 'switch-a',
        'context_source': 'snmp', 'context_type': 'unknown', 'local_context_key': '',
        'path_classification': path, 'path_ambiguity': False,
        'evidence_status': 'recent', 'coverage_complete': True,
        'switch_id': 'switch-a', 'switch_name': 'SW-A', 'switch_port': 'GE1/0/2',
    }


def test_current_arp_classification_requires_access_path_and_excludes_infrastructure():
    rows = [
        _arp('10.0.0.1', '02:00:00:00:00:01'),
        _arp('10.0.0.2', '02:00:00:00:00:02'),
        _arp('10.0.0.3', '00:00:5e:00:01:14'),
        _arp('10.0.0.4', '02:00:00:00:00:04'),
        _arp('10.0.0.5', '02:00:00:00:00:05'),
        _arp('10.0.0.6', '02:00:00:00:00:06'),
        _arp('10.0.0.7', '02:00:00:00:00:07'),
    ]
    fdb = [
        _fdb('00:00:5e:00:01:14'),
        _fdb('02:00:00:00:00:05'),
        _fdb('02:00:00:00:00:06', vlan='8'),
        _fdb('02:00:00:00:00:07', path='trunk_tagged_interface'),
    ]
    _classify_current_endpoint_rows(
        rows, fdb,
        {('tenant-default', 'site-a', '10.0.0.1')},
        {('tenant-default', 'site-a', '10.0.0.2')},
        {('tenant-default', '10.0.0.2'), ('tenant-default', '10.0.0.4')},
    )

    assert [item['endpoint_class'] for item in rows] == [
        'infrastructure', 'infrastructure', 'infrastructure', 'infrastructure',
        'access_host', 'candidate', 'candidate',
    ]
    assert rows[3]['endpoint_class_reason'] == 'managed_device_site_mismatch'
    assert rows[4]['switch_port'] == 'GE1/0/2'
    assert rows[4]['path_classification'] == 'access_edge'
    assert not rows[5].get('switch_port')


def test_core_gateway_arp_does_not_claim_a_disconnected_access_fdb_path():
    arp = _arp('10.0.0.50', '02:00:00:00:00:50')
    arp.update({
        'source_device_id': 'core-1', 'scope_status': 'resolved',
        'address_space_id': 'global-space', 'vrf_id': '',
    })
    fdb = []
    for device_id, port, path in (
        ('core-1', 'BAGG2', 'trunk_tagged_interface'),
        ('dist-1', 'BAGG3', 'trunk_tagged_interface'),
        ('access-1', 'GE1/0/3', 'access_edge'),
    ):
        row = _fdb(arp['mac'], path=path)
        row.update({
            'source_device_id': device_id, 'switch_id': device_id,
            'switch_name': device_id.upper(), 'switch_port': port,
            'scope_status': 'resolved', 'address_space_id': 'global-space',
            'vrf_id': '',
        })
        fdb.append(row)

    _classify_current_endpoint_rows([arp], fdb, set(), set(), set())

    assert arp['endpoint_class'] == 'candidate'
    assert arp['endpoint_class_reason'] == 'access_path_not_confirmed'
    assert arp['source_device_id'] == 'core-1'
    assert arp.get('switch_id', '') == ''
    assert arp.get('switch_port', '') == ''


def test_resolved_same_endpoint_observations_merge_sources_but_keep_conflicting_macs():
    first = _arp('10.254.1.254', '1c:06:e5:ef:12:02', '254')
    first.update({
        'id': 'obs-dist', 'source_device_id': 'dist-19', 'source_device_name': 's6850_19',
        'scope_status': 'resolved', 'address_space_id': 'global-space',
        'vrf_id': '', 'context_source': 'snmp', 'context_type': 'global',
        'local_context_key': 'global', 'source_type': 'arp', 'endpoint_class': 'candidate',
        'coverage_complete': True, 'observed_at': '2026-12-05T19:55:24+08:00',
    })
    second = {
        **first, 'id': 'obs-access', 'source_device_id': 'access-20',
        'source_device_name': 's6850_20',
    }
    conflicting = {
        **first, 'id': 'obs-other-mac', 'source_device_id': 'access-21',
        'source_device_name': 's6850_21', 'mac': '1c:06:e5:ef:12:03',
    }
    different_scope = {
        **first, 'id': 'obs-other-space', 'source_device_id': 'access-blue',
        'source_device_name': 's6850_blue', 'address_space_id': 'blue-space',
    }

    rows = _collapse_pending_current_endpoint_duplicates([
        first, second, conflicting, different_scope,
    ])

    assert len(rows) == 3
    merged = next(row for row in rows if row['mac'] == '1c:06:e5:ef:12:02')
    assert merged['source_device_names'] == ['s6850_20', 's6850_19']
    assert merged['source_device_ids'] == ['access-20', 'dist-19']
    assert next(
        row for row in rows if row['mac'] == '1c:06:e5:ef:12:03'
    )['source_device_id'] == 'access-21'
    assert next(
        row for row in rows if row.get('address_space_id') == 'blue-space'
    )['source_device_id'] == 'access-blue'


def test_core_gateway_arp_kept_while_non_edge_mac_rows_are_hidden():
    rows = [
        {'id': 'core-arp', 'source_type': 'arp', 'source_device_id': 'core-1', 'ip': '10.0.0.50'},
        {'id': 'core-fdb', 'source_type': 'mac', 'source_device_id': 'core-1'},
        {
            'id': 'access-fdb', 'source_type': 'mac', 'source_device_id': 'access-1',
            'path_classification': 'access_edge', 'path_ambiguity': False,
            'evidence_status': 'recent', 'coverage_complete': True, 'switch_port': 'GE1/0/3',
        },
        {
            'id': 'access-uplink', 'source_type': 'mac', 'source_device_id': 'access-1',
            'path_classification': 'trunk_tagged_interface', 'evidence_status': 'recent',
            'coverage_complete': True, 'switch_port': 'BAGG1',
        },
        {
            'id': 'stale-edge-fdb', 'source_type': 'mac', 'source_device_id': 'access-1',
            'path_classification': 'access_edge', 'evidence_status': 'stale',
            'coverage_complete': True, 'switch_port': 'GE1/0/4',
        },
        {'id': 'dist-ndp', 'source_type': 'ndp', 'source_device_id': 'dist-1', 'ip': '2001:db8::50'},
    ]

    visible = _endpoint_inventory_observations(rows, {'access-1'})

    assert [item['id'] for item in visible] == ['core-arp', 'access-fdb', 'dist-ndp']


def test_current_discovered_endpoint_list_includes_core_arp_as_terminal_candidate(monkeypatch):
    from datetime import datetime, timezone

    from services import ipam_discovery_service as discovery

    arp = _arp('172.16.10.100', '1a:c2:e7:97:10:06', vlan='10')
    arp.update({
        'id': 'core-arp-observation', 'source_device_id': 'core-1',
        'source_device_name': 's6850_18', 'scope_status': 'resolved',
        'source_type': 'arp',
        'address_space_id': 'global-space', 'vrf_id': '',
        'vrf_context_status': 'explicit_global', 'evidence_status': 'recent',
        'coverage_complete': True, 'observed_at': datetime.now(timezone.utc).isoformat(),
        'registration_status': 'unregistered', 'site_name': 'WH-DC-01',
        'switch_id': '', 'switch_name': '', 'switch_port': '',
    })

    class Result:
        def fetchall(self):
            return [{'id': 'core-1', 'role': 'core'}]

    class Connection:
        closed = False

        def execute(self, _sql, _params=()):
            return Result()

        def close(self):
            self.closed = True

    connection = Connection()
    monkeypatch.setattr(discovery, 'get_db_connection', lambda: connection)
    monkeypatch.setattr(
        discovery, '_current_endpoint_projection',
        lambda _conn, *, observation_source, **_kwargs: [arp] if observation_source == 'arp' else [],
    )
    monkeypatch.setattr(discovery, '_current_fdb_endpoint_projection', lambda _conn: [])
    monkeypatch.setattr(
        discovery, '_current_infrastructure_ip_keys',
        lambda _conn, _visible: (set(), set(), set()),
    )

    result = discovery.list_current_discovered_endpoints(
        kind='ip', endpoint_class='terminal', network_scope='all',
    )

    assert result['total'] == 1
    assert result['items'][0]['ip'] == '172.16.10.100'
    assert result['items'][0]['endpoint_class'] == 'candidate'
    assert result['items'][0]['source_device_name'] == 's6850_18'
    assert result['items'][0]['switch_port'] == ''
    assert connection.closed is True


def test_infrastructure_catalog_respects_visible_sites(monkeypatch):
    monkeypatch.setattr(
        'services.ipam_service._current_cmdb_interface_ip_observations',
        lambda _conn: [],
    )

    class Connection:
        def execute(self, _sql):
            return self

        def fetchall(self):
            return [
                {'tenant_id': 'tenant-default', 'site_id': 'site-a', 'ip_address': '10.0.0.1'},
                {'tenant_id': 'tenant-default', 'site_id': 'site-b', 'ip_address': '10.0.0.2'},
            ]

    _, managed, managed_addresses = _current_infrastructure_ip_keys(
        Connection(), {('tenant-default', 'site-a')},
    )
    assert managed == {('tenant-default', 'site-a', '10.0.0.1')}
    assert managed_addresses == {('tenant-default', '10.0.0.1')}
