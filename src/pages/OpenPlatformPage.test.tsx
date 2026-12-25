import React from 'react';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, apiRequest } from '../api/http';
import OpenPlatformPage from './OpenPlatformPage';

vi.mock('../api/http', async (importOriginal) => ({ ...(await importOriginal<typeof import('../api/http')>()), apiRequest: vi.fn() }));
const mockedApiRequest = vi.mocked(apiRequest);

const sampleClient = {
  id: 'cli-1', public_id: 'pub-cli-1', name: 'Beijing Zabbix Sync', tenant_id: 'tenant-default',
  source_code: 'zabbix-bj', key_prefix: 'nxk_live_abcd', scopes: ['assets:read', 'assets:write', 'import_jobs:read'],
  allowed_site_ids: ['site-bj'], writable_fields: ['management_ip'], rate_limit_rpm: 120, max_active_jobs: 2,
  allowed_cidrs: [], is_active: true, expires_at: null, revoked_at: null, last_used_at: '2026-12-15T04:10:00Z',
  created_by: 'admin', created_at: '2026-12-15T01:00:00Z', updated_at: '2026-12-15T04:10:00Z',
};
const sampleMapping = { id: 'map-1', tenant_id: 'tenant-default', resource_type: 'asset' as const, resource_public_id: 'ast-pub-001', source_code: 'zabbix-bj', external_id: '0010587', last_synced_at: '2026-12-15T04:05:00Z' };
const sampleImportJob = {
  batch_id: 'imp_20261215_001', client_id: 'cli-1', tenant_id: 'tenant-default', source_code: 'zabbix-bj',
  resource_type: 'asset', operation: 'assets.batch_upsert', dry_run: true, status: 'completed', attempt: 1,
  on_conflict: 'update', enrollment_mode: 'inventory_only',
  summary: { total: 2, created: 0, updated: 1, unchanged: 0, skipped: 0, conflicts: 1, invalid: 0, failed: 0 },
  created_at: '2026-12-15T04:00:00Z', started_at: '2026-12-15T04:00:01Z', finished_at: '2026-12-15T04:00:02Z',
};
const sampleAuditLog = {
  id: 'aud-1', request_id: 'req_01JFX8M2K7Q9', client_id: 'cli-1', source_code: 'zabbix-bj', method: 'POST',
  path: '/api/v1/assets/batch-upsert', status_code: 202, result: 'accepted',
  diff_json: { management_ip: { old: '10.1.1.1', new: '10.1.1.2' }, api_key: '[REDACTED]' }, created_at: '2026-12-15T04:00:00Z',
};
const renderPage = async () => {
  const user = userEvent.setup();
  render(<OpenPlatformPage language="zh" showToast={vi.fn()} />);
  expect(await screen.findByText('Beijing Zabbix Sync')).toBeTruthy();
  return user;
};

describe('OpenPlatformPage', () => {
  beforeEach(() => {
    mockedApiRequest.mockImplementation(async (url, init) => {
      const method = init?.method || 'GET';
      if (url === '/api/open-api/clients' && method === 'GET') return { success: true, data: [sampleClient] } as never;
      if (url === '/api/open-api/clients' && method === 'POST') return { success: true, data: { client: { ...sampleClient, id: 'cli-2', name: 'NetBox Prod', source_code: 'netbox-prod', key_prefix: 'nxk_live_9999' }, api_key: 'nxk_live_9999_secret_once_value' } } as never;
      if (url === '/api/open-api/clients/cli-1/rotate' && method === 'POST') return { success: true, data: { client: { ...sampleClient, key_prefix: 'nxk_live_rot2' }, api_key: 'nxk_live_rot2_rotated_secret_value' } } as never;
      if (url === '/api/open-api/clients/cli-1/revoke' && method === 'POST') return { success: true, data: { ...sampleClient, is_active: false, revoked_at: '2026-12-15T04:30:00Z' } } as never;
      if (url.startsWith('/api/open-api/mappings')) return { success: true, data: [sampleMapping] } as never;
      if (url.startsWith('/api/open-api/import-jobs/imp_20261215_001/items')) return {
        success: true,
        data: { job: sampleImportJob, items: [{ id: 'item-1', batch_id: 'imp_20261215_001', row: 12, row_index: 0, external_id: '0010587', action: 'conflict', resource_public_id: null, field: 'management_ip', code: 'EXTERNAL_MAPPING_REQUIRED', message: 'Management IP matched existing asset.', changes: {}, stage_inventory: 'failed', stage_identify: 'skipped', stage_monitor: 'skipped', retryable: true }] },
      } as never;
      if (url.startsWith('/api/open-api/import-jobs')) return { success: true, data: [sampleImportJob] } as never;
      if (url.startsWith('/api/open-api/audit-logs')) return { success: true, data: [sampleAuditLog] } as never;
      return { success: true, data: [] } as never;
    });
  });
  afterEach(() => { cleanup(); vi.clearAllMocks(); });

  it('renders all 5 tabs and loads clients, mappings, import jobs, audit logs, and API docs', async () => {
    const user = await renderPage();
    expect(await screen.findByRole('heading', { name: '开放平台' })).toBeTruthy();
    for (const tab of ['API 客户端', '外部资产映射', '导入任务', '调用审计', 'API 文档']) expect(screen.getByRole('tab', { name: tab })).toBeTruthy();
    await user.click(screen.getByRole('tab', { name: '外部资产映射' }));
    expect(await screen.findByText('0010587')).toBeTruthy();
    expect(screen.getByText('ast-pub-001')).toBeTruthy();
    await user.click(screen.getByRole('tab', { name: '导入任务' }));
    expect(await screen.findByText('imp_20261215_001')).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '查看明细' }));
    expect(await screen.findByText('EXTERNAL_MAPPING_REQUIRED')).toBeTruthy();
    await user.click(screen.getByRole('tab', { name: '调用审计' }));
    expect(await screen.findByText('req_01JFX8M2K7Q9')).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '查看差异' }));
    expect(await screen.findByText(/\[REDACTED\]/)).toBeTruthy();
    await user.click(screen.getByRole('dialog', { name: '脱敏差异详情' }).querySelector('button')!);
    await user.click(screen.getByRole('tab', { name: 'API 文档' }));
    expect(screen.getByRole('link', { name: /Swagger UI/i }).getAttribute('href')).toBe('/api/v1/docs');
    expect(screen.getByRole('link', { name: /OpenAPI JSON/i }).getAttribute('href')).toBe('/api/v1/openapi.json');
    expect(screen.getAllByText(/Authorization: Bearer <API_KEY>/).length).toBeGreaterThan(0);
    expect(screen.getByText(/Idempotency-Key:/)).toBeTruthy();
  });

  it('displays one-time plaintext nxk_live_* key on create and rotate, then clears it on close', async () => {
    const user = await renderPage();
    await user.click(screen.getByRole('button', { name: '新建客户端' }));
    await user.type(screen.getByLabelText(/客户端名称/), 'NetBox Prod');
    await user.type(screen.getByLabelText(/来源标识/), 'netbox-prod');
    await user.click(screen.getByRole('button', { name: '创建并生成密钥' }));
    expect((await screen.findByTestId('one-time-api-key')).textContent).toBe('nxk_live_9999_secret_once_value');
    expect(screen.getByText(/此 API Key 仅展示一次/)).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '我已妥善保存，关闭' }));
    expect(screen.queryByTestId('one-time-api-key')).toBeNull();
    await user.click(screen.getAllByRole('button', { name: '轮换密钥' })[1]);
    expect((await screen.findByTestId('one-time-api-key')).textContent).toBe('nxk_live_rot2_rotated_secret_value');
    await user.click(screen.getByRole('button', { name: '我已妥善保存，关闭' }));
    expect(screen.queryByTestId('one-time-api-key')).toBeNull();
  });

  it('requires confirmation before revoking a client and updates status immediately', async () => {
    const user = await renderPage();
    await user.click(screen.getByRole('button', { name: '吊销' }));
    expect(screen.getByRole('dialog', { name: '确认吊销客户端' })).toBeTruthy();
    expect(screen.getByText(/吊销后立即生效/)).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '确认吊销' }));
    await waitFor(() => expect(mockedApiRequest).toHaveBeenCalledWith('/api/open-api/clients/cli-1/revoke', expect.objectContaining({ method: 'POST' })));
    expect(await screen.findByText('已吊销')).toBeTruthy();
  });

  it('sends query filters for external mappings and audit logs', async () => {
    const user = await renderPage();
    await user.click(screen.getByRole('tab', { name: '外部资产映射' }));
    await screen.findByText('0010587');
    await user.selectOptions(screen.getByLabelText('资源类型'), 'asset');
    await user.type(screen.getByLabelText('来源标识'), 'zabbix-bj');
    await user.type(screen.getByLabelText('外部 ID'), '0010587');
    await user.click(screen.getByRole('button', { name: '筛选映射' }));
    await waitFor(() => expect(mockedApiRequest).toHaveBeenCalledWith('/api/open-api/mappings?resource_type=asset&source_code=zabbix-bj&external_id=0010587'));
    await user.click(screen.getByRole('tab', { name: '调用审计' }));
    await screen.findByText('req_01JFX8M2K7Q9');
    await user.type(screen.getByLabelText('Request ID'), 'req_01JFX8M2K7Q9');
    await user.type(screen.getByLabelText('来源标识'), 'zabbix-bj');
    await user.click(screen.getByRole('button', { name: '筛选审计' }));
    await waitFor(() => expect(mockedApiRequest).toHaveBeenCalledWith('/api/open-api/audit-logs?request_id=req_01JFX8M2K7Q9&source_code=zabbix-bj'));
  });

  it('renders a clear permission error when the backend returns 403', async () => {
    mockedApiRequest.mockRejectedValueOnce(new ApiError(403, 'forbidden'));
    render(<OpenPlatformPage language="zh" showToast={vi.fn()} />);
    expect(await screen.findByText('你没有管理开放平台的权限。')).toBeTruthy();
  });
});
