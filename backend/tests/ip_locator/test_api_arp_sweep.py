from __future__ import annotations

import asyncio

from api import ip_locator
from services import ip_locator_service


def test_arp_sweep_reports_backoff_instead_of_no_eligible_devices(monkeypatch):
    async def sweep():
        return {
            'eligible_devices': 0,
            'total_eligible_devices': 2,
            'skipped_backoff_devices': 2,
            'collected_entries': 0,
            'device_results': [],
        }

    async def table():
        return {'total': 3, 'entries': []}

    monkeypatch.setattr(ip_locator, 'run_arp_sweep_async', sweep)
    monkeypatch.setattr(ip_locator, 'get_arp_table_async', table)
    monkeypatch.setattr(ip_locator_service, 'project_endpoint_evidence', lambda: None)

    result = asyncio.run(ip_locator.api_trigger_arp_sweep(user={'role': 'Operator'}))

    assert result['sweep']['total_eligible_devices'] == 2
    assert '2 台设备在 ARP 采集范围内' in result['message']
    assert '2 台因上次失败处于退避期' in result['message']
    assert '没有配置可用于 ARP 采集的在线设备' not in result['message']
