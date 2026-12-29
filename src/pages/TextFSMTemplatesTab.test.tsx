import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import TextFSMTemplatesTab from './TextFSMTemplatesTab';
import { deferred, jsonResponse, parseJsonBody, stubFetchRoutes } from '../test/http';

const builtinTemplate = {
  filename: 'cisco_ios_show_version.textfsm', platform: 'cisco_ios', platform_family: 'cisco_ios',
  vendor: 'cisco', version: 'common', command: 'show version', source: 'builtin', action_code: 'get_version',
};
const actionOptions = [
  { action_code: 'get_version', name_zh: '版本信息', name_en: 'Version information', command: 'show version', group_zh: '系统状态监控', group_en: 'System status monitoring', available: true },
  { action_code: 'get_interfaces', name_zh: '接口信息', name_en: 'Interface information', command: 'show interfaces', group_zh: '基础网络查询', group_en: 'Basic network queries', available: true },
];
const operatorPermissions = { can_create: true, can_edit: true, can_test: true, can_delete: false };
const listResponse = (items: unknown[], permissions = operatorPermissions) => jsonResponse({ success: true, data: { total: items.length, items, page: 1, page_size: 20, permissions }, message: '' });
const detailUrl = `/api/textfsm/templates/${builtinTemplate.filename}`;

describe('TextFSMTemplatesTab', () => {
  let fetchMock: ReturnType<typeof vi.fn>;
  const defaultHandler = (url: string, init?: RequestInit) => {
    const method = init?.method || 'GET';
    if (url.startsWith('/api/textfsm/templates?')) return listResponse([builtinTemplate]);
    if (url === detailUrl) {
      return method === 'PUT'
        ? jsonResponse({ success: true, data: { ...builtinTemplate, source: 'custom' }, message: '模板已更新' })
        : jsonResponse({ success: true, data: { ...builtinTemplate, content: 'Value VERSION (\\S+)\\n\\nStart\\n  ^Version: \\${VERSION} -> Record\\n', default_sample: '', content_hash: 'builtin-content-hash', source: 'builtin' }, message: '' });
    }
    if (url.startsWith('/api/textfsm/action-options?')) return jsonResponse({ success: true, data: actionOptions, message: '' });
    return jsonResponse({ success: true, data: {}, message: '' });
  };

  beforeEach(() => { fetchMock = stubFetchRoutes(defaultHandler); });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('hides template changes and test controls when the API grants view-only access', async () => {
    const customTemplate = { ...builtinTemplate, filename: 'cisco_ios_custom.textfsm', source: 'custom' as const };
    stubFetchRoutes((url) => url.startsWith('/api/textfsm/templates?') ? listResponse([customTemplate], { can_create: false, can_edit: false, can_test: false, can_delete: false }) : jsonResponse({ success: true, data: {} }));
    render(<TextFSMTemplatesTab t={(key) => key} language="zh" />);
    await screen.findByText(customTemplate.filename);
    expect(screen.queryByRole('button', { name: '新建' })).toBeNull();
    for (const title of ['编辑', '编辑并创建自定义覆盖', '删除']) expect(screen.queryByTitle(title)).toBeNull();
  });

  it('opens built-in templates as editable copy-on-write overrides', async () => {
    const { container } = render(<TextFSMTemplatesTab t={(key) => key} language="zh" />);
    await screen.findByText(builtinTemplate.filename);
    const editBtn = screen.getByTitle('编辑并创建自定义覆盖');
    expect(editBtn).toBeTruthy();
    fireEvent.click(editBtn);
    expect(await screen.findByRole('heading', { name: /^编辑模板/ })).toBeTruthy();
    expect(screen.getByText('这是内置模板。保存后会在持久化数据目录创建同名的自定义覆盖，不会修改镜像中的内置版本。')).toBeTruthy();
    const editor = Array.from(container.querySelectorAll('textarea')).find((el) => !el.placeholder) as HTMLTextAreaElement;
    expect(editor).toBeTruthy();
    expect(editor.readOnly).toBe(false);
    fireEvent.change(editor, { target: { value: 'Value VERSION (\\S+)\\n\\nStart\\n  ^Version: \\${VERSION} -> Record\\n' } });
    fireEvent.click(screen.getByRole('button', { name: '保存模板' }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([input, init]) => {
      if (String(input) !== detailUrl || init?.method !== 'PUT') return false;
      const body = parseJsonBody(init);
      return String(body.content).includes('Value VERSION') && body.expected_hash === 'builtin-content-hash' && body.expected_source === 'builtin';
    })).toBe(true));
  });

  it('ignores an older template list response when a newer filter has loaded', async () => {
    const slowTemplate = { ...builtinTemplate, filename: 'cisco_ios_slow.textfsm' };
    const fastTemplate = { ...builtinTemplate, filename: 'cisco_ios_fast.textfsm' };
    const slow = deferred<Response>();
    stubFetchRoutes((url, init, parsed) => {
      if (url.startsWith('/api/textfsm/templates?')) {
        const query = parsed.searchParams.get('search');
        if (query === 'slow') return slow.promise;
        if (query === 'fast') return listResponse([fastTemplate]);
      }
      return defaultHandler(url, init);
    });
    render(<TextFSMTemplatesTab t={(key) => key} language="zh" />);
    await screen.findByText(builtinTemplate.filename);
    const search = screen.getByRole('searchbox');
    fireEvent.change(search, { target: { value: 'slow' } });
    fireEvent.change(search, { target: { value: 'fast' } });
    await screen.findByText(fastTemplate.filename);
    slow.resolve(listResponse([slowTemplate]));
    await waitFor(() => { expect(screen.getByText(fastTemplate.filename)).toBeTruthy(); expect(screen.queryByText(slowTemplate.filename)).toBeNull(); });
  });

  it('ignores an older detail response when another template was opened later', async () => {
    const customTemplate = { ...builtinTemplate, filename: 'cisco_ios_show_interfaces.textfsm', command: 'show interfaces', source: 'custom' as const };
    const oldDetail = deferred<Response>();
    stubFetchRoutes((url, init) => {
      if (url.startsWith('/api/textfsm/templates?')) return listResponse([builtinTemplate, customTemplate]);
      if (url === detailUrl) return oldDetail.promise;
      if (url === `/api/textfsm/templates/${customTemplate.filename}`) return jsonResponse({ success: true, data: { ...customTemplate, content: 'new template', content_hash: 'custom-hash', source: 'custom' } });
      return defaultHandler(url, init);
    });
    render(<TextFSMTemplatesTab t={(key) => key} language="zh" />);
    await screen.findByText(customTemplate.filename);
    fireEvent.click(screen.getByTitle('编辑并创建自定义覆盖'));
    fireEvent.click(screen.getByTitle('编辑'));
    expect(await screen.findByRole('heading', { name: /show_interfaces/ })).toBeTruthy();
    oldDetail.resolve(jsonResponse({ success: true, data: { ...builtinTemplate, content: 'old template', content_hash: 'old-hash', source: 'builtin' } }));
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /show_interfaces/ })).toBeTruthy();
      expect(screen.queryByRole('heading', { name: /show_version/ })).toBeNull();
    });
  });

  it('invalidates a pending test preview when the template content changes', async () => {
    const pendingTest = deferred<Response>();
    fetchMock = stubFetchRoutes((url, init) => url === '/api/textfsm/test' ? pendingTest.promise : defaultHandler(url, init));
    const { container } = render(<TextFSMTemplatesTab t={(key) => key} language="zh" />);
    await screen.findByText(builtinTemplate.filename);
    fireEvent.click(screen.getByTitle('编辑并创建自定义覆盖'));
    await screen.findByRole('heading', { name: /^编辑模板/ });
    fireEvent.change(screen.getByPlaceholderText('粘贴设备真实 CLI 输出...'), { target: { value: 'sample output' } });
    fireEvent.click(screen.getByRole('button', { name: '测试解析' }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([input]) => String(input) === '/api/textfsm/test')).toBe(true));
    fireEvent.change(Array.from(container.querySelectorAll('textarea')).find((el) => !el.placeholder) as HTMLTextAreaElement, { target: { value: 'changed template' } });
    pendingTest.resolve(jsonResponse({ success: true, data: { count: 1, fields: ['RESULT'], records: [{ RESULT: 'STALE_RECORD' }] } }));
    await waitFor(() => { expect(screen.queryByText(/STALE_RECORD/)).toBeNull(); expect(screen.getByText('粘贴样本输出后点击"测试解析"')).toBeTruthy(); });
  });

  it('shows an object-shaped API conflict detail as a readable toast', async () => {
    stubFetchRoutes((url, init) => (url === detailUrl && init?.method === 'PUT'
      ? jsonResponse({ success: false, detail: { message: '模板版本已变化，请重新打开' } }, 409)
      : defaultHandler(url, init)));
    render(<TextFSMTemplatesTab t={(key) => key} language="zh" />);
    await screen.findByText(builtinTemplate.filename);
    fireEvent.click(screen.getByTitle('编辑并创建自定义覆盖'));
    await screen.findByRole('heading', { name: /^编辑模板/ });
    fireEvent.click(screen.getByRole('button', { name: '保存模板' }));
    expect(await screen.findByText('模板版本已变化，请重新打开')).toBeTruthy();
  });

  it('allows changing the action association while editing an existing template', async () => {
    render(<TextFSMTemplatesTab t={(key) => key} language="zh" />);
    await screen.findByText(builtinTemplate.filename);
    fireEvent.click(screen.getByTitle('编辑并创建自定义覆盖'));
    const actionSelect = await screen.findByRole('combobox', { name: '关联 Action' }) as HTMLSelectElement;
    await screen.findByRole('option', { name: /get_interfaces/ });
    expect(actionSelect.disabled).toBe(false);
    expect(actionSelect.value).toBe('get_version');
    fireEvent.change(actionSelect, { target: { value: 'get_interfaces' } });
    expect(actionSelect.value).toBe('get_interfaces');
    fireEvent.click(screen.getByRole('button', { name: '保存模板' }));
    await waitFor(() => {
      const saveCall = fetchMock.mock.calls.find(([input, init]) => String(input) === detailUrl && init?.method === 'PUT');
      expect(saveCall).toBeTruthy();
      expect(parseJsonBody(saveCall?.[1]).action_code).toBe('get_interfaces');
    });
  });

  it('keeps the action column width and row controls aligned', async () => {
    render(<TextFSMTemplatesTab t={(key) => key} language="zh" />);
    await screen.findByText(builtinTemplate.filename);
    const table = screen.getByRole('table');
    expect(screen.getByRole('heading', { name: 'TextFSM 解析模板' }).className).toContain('nx-page-title');
    expect(screen.getByText('管理设备 CLI 输出解析模板；内置模板可保存为自定义覆盖').className).toContain('nx-page-subtitle');
    expect(table.className).toContain('nx-data-table');
    expect(table.className).toContain('table-fixed');
    expect(table.querySelectorAll('col')).toHaveLength(9);
    expect(screen.getByRole('columnheader', { name: '平台系列' })).toBeTruthy();
    expect(screen.getByRole('columnheader', { name: '平台标识' })).toBeTruthy();
    const actionHeader = screen.getByRole('columnheader', { name: '操作' });
    const actionCell = table.querySelector('tbody tr td:last-child');
    expect(actionHeader.className).toContain('w-28');
    expect((actionHeader as HTMLElement).style.textAlign).toBe('right');
    expect(actionCell?.className).toContain('w-28');
    expect(actionCell?.firstElementChild?.className).toContain('w-full');
  });

  it('renders mobile cards instead of the desktop table on <768px viewports', async () => {
    vi.stubGlobal(
      'matchMedia',
      vi.fn().mockImplementation((query: string) => ({
        matches: query.includes('max-width: 767px'),
        media: query,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    );
    render(<TextFSMTemplatesTab t={(key) => key} language="zh" />);
    expect(await screen.findByText(builtinTemplate.filename)).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();
    const card = screen.getByRole('article');
    expect(within(card).getByText('show version')).toBeTruthy();
    expect(within(card).getByText('内置')).toBeTruthy();
    expect(within(card).getByTitle('编辑并创建自定义覆盖')).toBeTruthy();
  });
});
