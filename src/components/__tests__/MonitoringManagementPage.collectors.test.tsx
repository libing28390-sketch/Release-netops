// @vitest-environment jsdom
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import MonitoringManagementPage from '../MonitoringManagementPage';
import { buildMonitoringCollectorExportData } from '../MonitoringManagementPage.export';

const jsonResponse = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });

describe('MonitoringManagementPage collectors Phase 2B hardening', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(window, 'confirm').mockReturnValue(true);
  });

  afterEach(() => {
    cleanup();
  });

  it('keeps collector editor inputs stable when cleared, handles [REDACTED], hides max_concurrency, and collapses unconfigured storage protection', async () => {
    const patchPayloads: Array<Record<string, unknown>> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === '/api/monitoring/collectors' && (!init?.method || init.method === 'GET')) {
        return jsonResponse({
          items: [
            {
              id: 'collector-edge-1',
              name: '上海边缘采集器',
              code: 'edge-sh',
              site_id: 'site-sh',
              collector_type: 'REMOTE',
              management_address: '10.10.1.5',
              remote_write_endpoint: '[REDACTED]',
              status: 'UNKNOWN',
              enabled: 1,
              collection_probe: {
                state: 'UNKNOWN',
                error_code: 'HEARTBEAT_NOT_RECEIVED',
              },
            },
          ],
        });
      }
      if (url === '/api/monitoring/storage-protection') {
        return jsonResponse({
          managed: false,
          min_free_disk_space_bytes: 10 * 1024 ** 3,
          active_min_free_disk_space_bytes: null,
          runtime_state: 'UNMANAGED',
          env_sync_ready: false,
          env_sync_state: 'UNAVAILABLE',
        });
      }
      if (url === '/api/monitoring/collectors/collector-edge-1' && init?.method === 'PATCH') {
        patchPayloads.push(JSON.parse(String(init.body || '{}')));
        return jsonResponse({ id: 'collector-edge-1', name: '上海边缘采集器', code: 'edge-sh', collector_type: 'REMOTE', enabled: 1 });
      }
      return jsonResponse({});
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<MonitoringManagementPage language="zh" mode="collectors" showToast={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByText('上海边缘采集器')).toBeTruthy();
    });

    // StorageProtectionSettingsCard collapses into a neutral <details> without permanent red role="alert"
    expect(screen.getByText('当前部署未启用')).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();

    // Open collector edit modal
    fireEvent.click(screen.getByRole('button', { name: '编辑采集器' }));

    // Decorative max_concurrency input is removed
    expect(screen.queryByLabelText('最大并发数')).toBeNull();

    const siteInput = screen.getByLabelText('站点 ID') as HTMLInputElement;
    const mgmtInput = screen.getByLabelText('管理地址') as HTMLInputElement;
    const remoteWriteInput = screen.getByLabelText('远程写入地址') as HTMLInputElement;

    // [REDACTED] renders as blank input with explicit placeholder
    expect(remoteWriteInput.value).toBe('');
    expect(remoteWriteInput.placeholder).toContain('已配置，留空保持不变');

    // Clearing site_id and management_address must NOT make the inputs disappear!
    fireEvent.change(siteInput, { target: { value: '' } });
    fireEvent.change(mgmtInput, { target: { value: '' } });
    expect(screen.getByLabelText('站点 ID')).toBeTruthy();
    expect(screen.getByLabelText('管理地址')).toBeTruthy();

    // Overwriting [REDACTED] remote_write_endpoint submits the new URL
    fireEvent.change(remoteWriteInput, { target: { value: 'https://vm-new.example.com/api/v1/write' } });
    fireEvent.click(screen.getByRole('button', { name: '保存' }));

    await waitFor(() => {
      expect(patchPayloads).toHaveLength(1);
    });
    expect(patchPayloads[0]).toMatchObject({
      site_id: '',
      management_address: '',
      remote_write_endpoint: 'https://vm-new.example.com/api/v1/write',
    });
    expect(patchPayloads[0]).not.toHaveProperty('max_concurrency');
  });

  it('wires Ops modal to /configs, /validate, /test, /rollback, and renders structured publish reload warning', async () => {
    const calledUrls: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      calledUrls.push(`${init?.method || 'GET'} ${url}`);
      if (url === '/api/monitoring/collectors') {
        return jsonResponse({
          items: [
            {
              id: 'collector-local',
              name: '本地采集器',
              code: 'local',
              collector_type: 'LOCAL',
              status: 'ONLINE',
              enabled: 1,
              collection_probe: {
                state: 'HEALTHY',
                target_count: 3,
                healthy_count: 3,
                failed_count: 0,
                hardware_poller: { state: 'HEALTHY', last_successful: 12, last_failed: 0 },
              },
            },
          ],
        });
      }
      if (url === '/api/monitoring/storage-protection') {
        return jsonResponse({
          managed: false,
          min_free_disk_space_bytes: 10 * 1024 ** 3,
          active_min_free_disk_space_bytes: null,
          runtime_state: 'UNMANAGED',
          env_sync_ready: false,
          env_sync_state: 'UNAVAILABLE',
        });
      }
      if (url === '/api/monitoring/collectors/collector-local/configs') {
        return jsonResponse({
          items: [
            { id: 'c-2', collector_id: 'collector-local', config_version: 2, status: 'APPLIED', manifest: { assignment_count: 4 }, applied_at: '2026-12-02T10:00:00Z' },
            { id: 'c-1', collector_id: 'collector-local', config_version: 1, status: 'ROLLED_BACK', manifest: { assignment_count: 3 }, created_at: '2026-12-01T10:00:00Z' },
          ],
        });
      }
      if (url === '/api/monitoring/collectors/collector-local/validate') {
        return jsonResponse({ collector_id: 'collector-local', config_version: 2, valid: true, errors: [] });
      }
      if (url === '/api/monitoring/collectors/collector-local/test') {
        return jsonResponse({ collector_id: 'collector-local', status: 'PASS', runtime_status: 'ONLINE', runtime_components: { vmagent: 'ONLINE', snmp_exporter: 'ONLINE' } });
      }
      if (url === '/api/monitoring/collectors/collector-local/publish') {
        return jsonResponse(
          {
            detail: {
              code: 'VMAGENT_RELOAD_PENDING',
              artifact_written: true,
              config_version: 2,
              reload_status: { snmp_exporter: true, vmagent: false },
            },
          },
          503,
        );
      }
      if (url === '/api/monitoring/collectors/collector-local/rollback') {
        return jsonResponse({
          status: 'ROLLED_BACK',
          collector_id: 'collector-local',
          config_version: 1,
          snmp_exporter_reload: true,
          vmagent_reload: true,
          reload_status: { snmp_exporter: true, vmagent: true },
        });
      }
      return jsonResponse({});
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<MonitoringManagementPage language="zh" mode="collectors" showToast={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByText('本地采集器')).toBeTruthy();
    });

    fireEvent.click(screen.getByRole('button', { name: '采集器运维操作' }));

    await waitFor(() => {
      expect(screen.getByText('v2')).toBeTruthy();
      expect(screen.getByText('v1')).toBeTruthy();
    });

    // Validate
    fireEvent.click(screen.getByRole('button', { name: /校验当前配置/ }));
    await waitFor(() => {
      expect(screen.getAllByText(/配置 v2 校验通过/).length).toBeGreaterThan(0);
    });

    // Test
    fireEvent.click(screen.getByRole('button', { name: /连通性探测/ }));
    await waitFor(() => {
      expect(screen.getAllByText(/vmagent=ONLINE/).length).toBeGreaterThan(0);
    });

    // Publish with 503 structured pending reload shows amber warning (not generic error)
    fireEvent.click(screen.getByRole('button', { name: /发布配置/ }));
    await waitFor(() => {
      expect(screen.getAllByText(/已写入磁盘，但 vmagent 热重载待重试/).length).toBeGreaterThan(0);
    });

    // Rollback
    fireEvent.click(screen.getByRole('button', { name: /回滚上一版本/ }));
    await waitFor(() => {
      expect(screen.getAllByText(/已回滚到 v1/).length).toBeGreaterThan(0);
    });

    expect(calledUrls).toContain('GET /api/monitoring/collectors/collector-local/configs');
    expect(calledUrls).toContain('POST /api/monitoring/collectors/collector-local/validate');
    expect(calledUrls).toContain('POST /api/monitoring/collectors/collector-local/test');
    expect(calledUrls).toContain('POST /api/monitoring/collectors/collector-local/publish');
    expect(calledUrls).toContain('POST /api/monitoring/collectors/collector-local/rollback');
  });

  it('exports collector summary probe state and target counts instead of raw status', () => {
    const collectors = [
      {
        id: 'collector-local',
        name: 'Primary',
        code: 'local',
        collector_type: 'LOCAL',
        status: 'ONLINE',
        enabled: 1,
        collection_probe: { state: 'DEGRADED', target_count: 4, healthy_count: 3, failed_count: 1 },
      },
      {
        id: 'collector-off',
        name: 'Disabled Node',
        code: 'off',
        collector_type: 'REMOTE',
        status: 'ONLINE',
        enabled: 0,
        collection_probe: { state: 'DISABLED' },
      },
    ];
    const data = buildMonitoringCollectorExportData(
      collectors,
      true,
      type => type || 'LOCAL',
      status => status || 'UNKNOWN',
      (collector) =>
        collector.enabled
          ? { label: '部分异常', detail: '3/4 正常 · 1 异常' }
          : { label: '已停用', detail: '' },
    );
    expect(data.rows[0][3]).toBe('部分异常 · 3/4 正常 · 1 异常');
    expect(data.rows[1][3]).toBe('已停用');
  });
});
