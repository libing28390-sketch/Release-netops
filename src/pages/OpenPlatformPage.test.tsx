import React from 'react';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, apiRequest } from '../api/http';
import OpenPlatformPage from './OpenPlatformPage';

vi.mock('../api/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../api/http')>()),
  apiRequest: vi.fn(),
}));
const mockedApiRequest = vi.mocked(apiRequest);

const sampleClient = {
  id: 'cli-1',
  public_id: 'pub-cli-1',
  name: 'Beijing Zabbix Sync',
  tenant_id: 'tenant-default',
  source_code: 'zabbix-bj',
  key_prefix: 'nxk_live_abcd',
  scopes: ['assets:read', 'assets:write', 'import_jobs:read'],
  allowed_site_ids: ['site-bj'],
  writable_fields: ['management_ip'],
  rate_limit_rpm: 120,
  max_active_jobs: 2,
  allowed_cidrs: [],
  is_active: true,
  expires_at: null,
  revoked_at: null,
  last_used_at: '2026-12-15T04:10:00Z',
  created_by: 'admin',
  created_at: '2026-12-15T01:00:00Z',
  updated_at: '2026-12-15T04:10:00Z',
};

const sampleOpenApiSpec = {
  openapi: '3.1.0',
  info: { title: 'Nexora 开放平台 API v1', version: '1.0.0' },
  paths: {
    '/me': {
      get: {
        tags: ['身份与基础主数据'],
        summary: '查询当前 API 客户端身份',
        description: '返回当前 API Key 对应的客户端身份与权限范围。',
        parameters: [],
        responses: { '200': { description: '成功' } },
      },
    },
    '/assets': {
      post: {
        tags: ['物理资产读写'],
        summary: '创建单个资产',
        description: '创建新的物理资产记录。',
        parameters: [{ name: 'Idempotency-Key', in: 'header', required: true, schema: { type: 'string' } }],
        responses: { '201': { description: '已创建' } },
      },
    },
  },
};

const renderPage = async () => {
  const user = userEvent.setup();
  render(<OpenPlatformPage language="zh" showToast={vi.fn()} />);
  expect(await screen.findByText('Beijing Zabbix Sync')).toBeTruthy();
  return user;
};

describe('OpenPlatformPage', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) === '/api/v1/openapi.json') {
        return new Response(JSON.stringify(sampleOpenApiSpec), { status: 200, headers: { 'Content-Type': 'application/json' } });
      }
      return new Response(JSON.stringify({ client_id: 'cli-2' }), { status: 200, headers: { 'Content-Type': 'application/json' } });
    }));
    mockedApiRequest.mockImplementation(async (url, init) => {
      const method = init?.method || 'GET';
      if (url === '/api/open-api/clients' && method === 'GET') return { success: true, data: [sampleClient] } as never;
      if (url === '/api/open-api/clients' && method === 'POST') {
        return {
          success: true,
          data: {
            client: { ...sampleClient, id: 'cli-2', name: 'NetBox Prod', source_code: 'netbox-prod', key_prefix: 'nxk_live_9999' },
            api_key: 'nxk_live_9999_secret_once_value',
          },
        } as never;
      }
      if (url === '/api/open-api/clients/cli-1/rotate' && method === 'POST') {
        return {
          success: true,
          data: {
            client: { ...sampleClient, key_prefix: 'nxk_live_rot2' },
            api_key: 'nxk_live_rot2_rotated_secret_value',
          },
        } as never;
      }
      if (url === '/api/open-api/clients/cli-1/revoke' && method === 'POST') {
        return { success: true, data: { ...sampleClient, is_active: false, revoked_at: '2026-12-15T04:30:00Z' } } as never;
      }
      return { success: true, data: [] } as never;
    });
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    vi.unstubAllGlobals();
  });

  it('renders only the 2 core tabs (API 客户端 and API Explorer) with client ID visible', async () => {
    await renderPage();
    expect(screen.getAllByRole('tab').map((el) => el.textContent)).toEqual(['API 客户端', 'API Explorer']);
    expect(screen.queryByRole('tab', { name: '外部资产映射' })).toBeNull();
    expect(screen.queryByRole('tab', { name: '导入任务' })).toBeNull();
    expect(screen.queryByRole('tab', { name: '调用审计' })).toBeNull();
    expect(screen.queryByRole('tab', { name: 'API 文档' })).toBeNull();
    expect(screen.getAllByText('cli-1').length).toBeGreaterThan(0);
  });

  it('displays one-time client_id and nxk_live_* key on create and rotate, then clears on close', async () => {
    const user = await renderPage();
    await user.click(screen.getByRole('button', { name: '新建客户端' }));
    await user.type(screen.getByLabelText(/客户端名称/), 'NetBox Prod');
    await user.type(screen.getByLabelText(/来源标识/), 'netbox-prod');
    await user.click(screen.getByRole('button', { name: '创建并生成密钥' }));
    expect((await screen.findByTestId('one-time-client-id')).textContent).toBe('cli-2');
    expect((await screen.findByTestId('one-time-api-key')).textContent).toBe('nxk_live_9999_secret_once_value');
    await user.click(screen.getByRole('button', { name: '我已妥善保存，关闭' }));
    expect(screen.queryByTestId('one-time-api-key')).toBeNull();

    await user.click(screen.getAllByRole('button', { name: '轮换密钥' })[1]);
    expect((await screen.findByTestId('one-time-client-id')).textContent).toBe('cli-1');
    expect((await screen.findByTestId('one-time-api-key')).textContent).toBe('nxk_live_rot2_rotated_secret_value');
    await user.click(screen.getByRole('button', { name: '我已妥善保存，关闭' }));
    expect(screen.queryByTestId('one-time-api-key')).toBeNull();
  });

  it('opens native API Explorer from one-time key dialog, injects key in memory, and renders Python-only SDK code', async () => {
    const user = await renderPage();
    await user.click(screen.getByRole('button', { name: '新建客户端' }));
    await user.type(screen.getByLabelText(/客户端名称/), 'NetBox Prod');
    await user.type(screen.getByLabelText(/来源标识/), 'netbox-prod');
    await user.click(screen.getByRole('button', { name: '创建并生成密钥' }));
    await screen.findByTestId('one-time-api-key');
    await user.click(screen.getByRole('button', { name: '在 API Explorer 中调试' }));

    expect(await screen.findByLabelText('API Explorer 在线调试台')).toBeTruthy();
    expect(await screen.findByRole('heading', { name: '查询客户端信息' })).toBeTruthy();
    expect(screen.getByText('即将发送的请求预览')).toBeTruthy();
    expect(screen.getByRole('button', { name: '发起调用' })).toBeTruthy();
    expect((screen.getByLabelText(/API Key（Bearer nxk_live_\*）/) as HTMLInputElement).value).toBe('nxk_live_9999_secret_once_value');

    await user.click(screen.getByRole('tab', { name: '代码示例' }));
    const codeEl = await screen.findByTestId('explorer-python-code');
    expect(codeEl.textContent).toContain('NexoraOpenClient');
    expect(codeEl.textContent).toContain('client.me()');
    expect(codeEl.textContent).toContain('nxk_live_***REDACTED***');
    expect(codeEl.textContent).not.toContain('nxk_live_9999_secret_once_value');
    expect(screen.getByTestId('explorer-python-preview')).toBeTruthy();
    expect(screen.getByRole('button', { name: '运行并预览输出' })).toBeTruthy();
  });

  it('requires confirmation before deleting a client and removes it from list immediately', async () => {
    const user = await renderPage();
    await user.click(screen.getByRole('button', { name: '删除' }));
    expect(screen.getByRole('dialog', { name: '确认删除客户端' })).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '确认删除' }));
    await waitFor(() => expect(mockedApiRequest).toHaveBeenCalledWith('/api/open-api/clients/cli-1/revoke', expect.objectContaining({ method: 'POST' })));
    await waitFor(() => expect(screen.queryByText('Beijing Zabbix Sync')).toBeNull());
  });

  it('renders a clear permission error when the backend returns 403', async () => {
    mockedApiRequest.mockRejectedValueOnce(new ApiError(403, 'Forbidden'));
    render(<OpenPlatformPage language="zh" showToast={vi.fn()} />);
    expect(await screen.findByText('你没有管理开放平台的权限。')).toBeTruthy();
  });
});
