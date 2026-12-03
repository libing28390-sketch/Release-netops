from datetime import datetime, timedelta, timezone
import json
import uuid

import pytest
from fastapi import HTTPException

from api import config_drift, configs, devices
from api.playbooks import routes as playbook_routes
from database import get_db_connection


def _insert_home_site(conn, site_id: str, code: str, name: str) -> None:
    conn.execute(
        "INSERT INTO sites (id, site_code, site_name, status, tenant_id) VALUES (?, ?, ?, 'active', 'tenant-default')",
        (site_id, code, name),
    )


def test_empty_home_summaries_distinguish_no_drift_data_from_valid_zeroes(isolated_db):
    admin = {'role': 'Administrator'}
    conn = get_db_connection()
    try:
        empty_site_id = 'home-empty-' + uuid.uuid4().hex[:8]
        _insert_home_site(conn, empty_site_id, 'EMPTY-' + uuid.uuid4().hex[:8], 'Empty home site')
        conn.commit()
    finally:
        conn.close()

    device_summary = devices.read_devices_summary(asset_type='all', site_id=empty_site_id, user=admin)
    drift_summary = config_drift.read_config_drift_summary(site_id=empty_site_id, user=admin)
    backup_summary = configs.get_backup_failures_summary(site_id=empty_site_id, user=admin)
    automation_summary = playbook_routes.playbook_summary(site_id=empty_site_id, user=admin)

    assert device_summary['total'] == 0
    assert device_summary['online'] + device_summary['offline'] + device_summary['pending'] + device_summary['unknown'] == 0
    assert drift_summary['status'] == 'unavailable'
    assert drift_summary['drifted'] is None
    assert backup_summary['status'] == 'ready' and backup_summary['failed_devices'] == 0
    assert automation_summary['status'] == 'ready' and automation_summary['failed_count'] == 0


def test_home_config_and_automation_summaries_filter_site_and_exclude_backup_playbooks(isolated_db):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    old = (now - timedelta(minutes=3)).isoformat()
    conn = get_db_connection()
    try:
        _insert_home_site(conn, 'site-home-summary-a', 'SUMMARY-A', 'Summary A')
        _insert_home_site(conn, 'site-home-summary-b', 'SUMMARY-B', 'Summary B')
        conn.execute(
            "INSERT INTO devices (id, hostname, status, tenant_id, site_id) VALUES (?, ?, 'online', 'tenant-default', ?)",
            ('home-summary-device-a', 'summary-a', 'site-home-summary-a'),
        )
        conn.execute(
            "INSERT INTO devices (id, hostname, status, tenant_id, site_id) VALUES (?, ?, 'online', 'tenant-default', ?)",
            ('home-summary-device-b', 'summary-b', 'site-home-summary-b'),
        )
        conn.execute(
            '''INSERT INTO config_drift_results
               (id, device_id, hostname, drift_status, checked_at)
               VALUES (?, ?, ?, 'drifted', ?)''',
            ('home-drift-a', 'home-summary-device-a', 'summary-a', old),
        )
        conn.execute(
            '''INSERT INTO config_backup_runs
               (id, trigger, author, status, started_at, total_devices, success_count, failed_count, skipped_count)
               VALUES ('home-backup-a', 'manual', 'admin', 'failed', ?, 1, 0, 1, 0)''',
            (old,),
        )
        conn.execute(
            '''INSERT INTO config_backup_run_devices
               (id, run_id, device_id, hostname, status, started_at)
               VALUES ('home-backup-device-a', 'home-backup-a', 'home-summary-device-a', 'summary-a', 'failed', ?)''',
            (old,),
        )
        for execution_id, device_id, scenario_id, scenario_name in (
            ('home-playbook-a', 'home-summary-device-a', 'custom-a', 'A failed task'),
            ('home-playbook-b', 'home-summary-device-b', 'custom-b', 'B failed task'),
            ('home-playbook-backup', 'home-summary-device-a', 'instant', 'Config Backup · Home'),
        ):
            conn.execute(
                '''INSERT INTO playbook_executions
                   (id, scenario_id, scenario_name, device_ids, status, created_at, updated_at, tenant_id)
                   VALUES (?, ?, ?, ?, 'failed', ?, ?, 'tenant-default')''',
                (execution_id, scenario_id, scenario_name, json.dumps([device_id]), now.isoformat(), now.isoformat()),
            )
        conn.commit()
    finally:
        conn.close()

    admin = {'role': 'Administrator'}
    drift = config_drift.read_config_drift_summary(site_id='site-home-summary-a', user=admin)
    backup = configs.get_backup_failures_summary(site_id='site-home-summary-a', user=admin)
    automation = playbook_routes.playbook_summary(site_id='site-home-summary-a', user=admin)

    assert drift['status'] == 'ready' and drift['drifted'] == 1
    assert backup['failed_devices'] == 1 and backup['run_id'] == 'home-backup-a'
    assert automation['failed_count'] == 1
    drift_b = config_drift.read_config_drift_summary(site_id='site-home-summary-b', user=admin)
    assert drift_b['status'] == 'unavailable' and drift_b['drifted'] is None
    assert configs.get_backup_failures_summary(site_id='site-home-summary-b', user=admin)['failed_devices'] == 0
    assert playbook_routes.playbook_summary(site_id='site-home-summary-b', user=admin)['failed_count'] == 1


def test_site_scoped_home_summary_rejects_ungranted_site(isolated_db):
    conn = get_db_connection()
    try:
        _insert_home_site(conn, 'site-home-restricted', 'SUMMARY-RESTRICTED', 'Restricted')
        conn.execute(
            "INSERT INTO devices (id, hostname, status, tenant_id, site_id) VALUES (?, ?, 'online', 'tenant-default', ?)",
            ('home-restricted-device', 'restricted', 'site-home-restricted'),
        )
        conn.commit()
    finally:
        conn.close()

    restricted = {'role': 'Viewer', 'user_id': str(uuid.uuid4()), 'scope_mode': 'restricted'}
    with pytest.raises(HTTPException) as denied:
        devices.read_devices_summary(asset_type='all', site_id='site-home-restricted', user=restricted)
    assert denied.value.status_code == 403


def test_offline_inventory_drilldown_uses_exact_authorized_site_id(isolated_db):
    conn = get_db_connection()
    try:
        _insert_home_site(conn, 'site-home-offline-a', 'OFFLINE-A', 'Offline A')
        _insert_home_site(conn, 'site-home-offline-b', 'OFFLINE-B', 'Offline B')
        conn.execute(
            "INSERT INTO devices (id, hostname, status, tenant_id, site_id) VALUES (?, ?, 'offline', 'tenant-default', ?)",
            ('home-offline-a', 'offline-a', 'site-home-offline-a'),
        )
        conn.execute(
            "INSERT INTO devices (id, hostname, status, tenant_id, site_id) VALUES (?, ?, 'offline', 'tenant-default', ?)",
            ('home-offline-b', 'offline-b', 'site-home-offline-b'),
        )
        conn.commit()
    finally:
        conn.close()

    result = devices.read_devices(
        search='', platform='all', role='all', role_exact=False, status='offline', site=None,
        site_id='site-home-offline-a', vendor='all', device_category=None, mode='light',
        sort_key='hostname', sort_direction='asc', page=1, page_size=20,
        include_facets=False, asset_type='network_device', user={'role': 'Administrator'},
    )
    assert result['total'] == 1
    assert [item['id'] for item in result['items']] == ['home-offline-a']

    restricted = {'role': 'Viewer', 'user_id': str(uuid.uuid4()), 'scope_mode': 'restricted'}
    with pytest.raises(HTTPException) as denied:
        devices.read_devices(
            search='', platform='all', role='all', role_exact=False, status='offline', site=None,
            site_id='site-home-offline-a', vendor='all', device_category=None, mode='light',
            sort_key='hostname', sort_direction='asc', page=1, page_size=20,
            include_facets=False, asset_type='network_device', user=restricted,
        )
    assert denied.value.status_code == 403
