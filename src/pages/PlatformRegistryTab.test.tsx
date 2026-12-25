import React from 'react';
import { MemoryRouter } from 'react-router-dom';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import PlatformRegistryTab from './PlatformRegistryTab';
import { jsonResponse, stubFetchRoutes, type FetchRouteHandler } from '../test/http';

const ok = (data: unknown, status = 200) => jsonResponse({ success: true, data }, status);
const installPlatformFetch = (writeEnabled: boolean, profiles: unknown[] = [], detail: unknown = {}, actions: unknown[] = [], override?: FetchRouteHandler) =>
  stubFetchRoutes((url, init, parsed) => {
    const custom = override?.(url, init, parsed);
    if (custom) return custom;
    if (url.includes('/api/platform-registry/capabilities')) return ok({ write_enabled: writeEnabled, allowed_connection_drivers: ['netmiko'], legacy_textfsm_fallback_enabled: false, legacy_command_catalog_enabled: false });
    if (url.endsWith('/profiles')) return ok(profiles);
    if (url.includes('/actions')) return ok(actions);
    if (url.match(/\/profiles\/[^/]+$/)) return ok(detail);
    if (url.includes('/identification-conflicts')) return ok([]);
    return ok({});
  });

const makeProfile = (overrides: Record<string, unknown> = {}) => ({
  id: 'profile-1', platform_code: 'acme_lab', parser_platform: 'cisco_ios', connection_driver: 'netmiko',
  name_zh: '测试平台', name_en: 'Test platform', vendor: 'Acme', source: 'CUSTOM', status: 'ACTIVE',
  bound_device_count: 0, current_release_id: null, ...overrides,
});
const makeRelease = (id: string, profile_id: string, release_number: number, status: 'DRAFT' | 'PUBLISHED') => ({
  id, profile_id, release_number, status, parser_platform: 'cisco_ios', connection_driver: 'netmiko',
});
const renderTab = (currentUser: Record<string, unknown> = { role: 'Operator' }) => render(
  <MemoryRouter><PlatformRegistryTab language="zh" currentUser={currentUser as any} /></MemoryRouter>,
);

describe('PlatformRegistryTab', () => {
  beforeEach(() => { installPlatformFetch(false); });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('renders the default read-only state for Viewer', async () => {
    renderTab({ role: 'Viewer' });
    expect(await screen.findByText('平台注册')).toBeTruthy();
    expect(screen.getByText('当前阶段为只读审查模式')).toBeTruthy();
    expect(screen.queryByRole('button', { name: '新建平台' })).toBeNull();
  });

  it('opens and completes the two-step create wizard for Platform Maintainer', async () => {
    installPlatformFetch(true, [
      { id: 'system-cisco', platform_code: 'cisco_ios', name_zh: 'Cisco IOS', name_en: 'Cisco IOS', vendor: 'Cisco', source: 'SYSTEM', status: 'ACTIVE' },
      { id: 'system-huawei', platform_code: 'huawei_vrp', name_zh: 'Huawei VRP', name_en: 'Huawei VRP', vendor: 'Huawei', source: 'SYSTEM', status: 'ACTIVE' },
    ]);
    const user = userEvent.setup();
    renderTab({ role: 'Operator', role_profile: 'Platform Maintainer' });
    await screen.findByText('平台注册');
    await user.click(screen.getByRole('button', { name: '新建自定义平台' }));
    expect(screen.getByRole('dialog')).toBeTruthy();
    const vendorPicker = screen.getByRole('combobox', { name: '厂商' }) as HTMLSelectElement;
    expect(Array.from(vendorPicker.options).some((o) => o.value === 'Cisco')).toBe(true);
    await user.selectOptions(vendorPicker, 'Huawei');
    expect(vendorPicker.value).toBe('Huawei');
    expect(screen.getByRole('combobox', { name: '连接驱动' })).toBeTruthy();
    expect(screen.getByRole('textbox', { name: '解析平台' })).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '下一步' }));
    expect(screen.getByText(/确认/)).toBeTruthy();
    expect(screen.getByText('自定义 / 启用 / 草稿 Release')).toBeTruthy();
    expect(screen.getAllByRole('option', { name: '系统' }).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByRole('option', { name: '自定义' }).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByRole('button', { name: '创建平台' })).toBeTruthy();
  });

  it('shows custom CRUD controls and marks built-in CRUD controls as read-only', async () => {
    const custom = makeProfile({ id: 'profile-crud', platform_code: 'crud_lab', name_zh: '自定义平台', name_en: 'Custom platform' });
    installPlatformFetch(true, [custom], { ...custom, releases: [] });
    renderTab();
    await screen.findByRole('heading', { name: '自定义平台' });
    expect((screen.getByRole('button', { name: '编辑平台' }) as HTMLButtonElement).disabled).toBe(false);
    expect((screen.getByRole('button', { name: '删除平台' }) as HTMLButtonElement).disabled).toBe(false);
    cleanup();
    const system = makeProfile({ id: 'system-crud', platform_code: 'crud_lab', source: 'SYSTEM', name_zh: '系统平台', name_en: 'System platform' });
    installPlatformFetch(true, [system], { ...system, releases: [] });
    renderTab();
    await screen.findByRole('heading', { name: '系统平台' });
    expect((screen.getByRole('button', { name: '编辑平台' }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole('button', { name: '删除平台' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('saves an exact action command without a TextFSM version binding', async () => {
    const profile = makeProfile({ current_release_id: 'release-1' });
    const fetchMock = installPlatformFetch(true, [profile], { ...profile, releases: [makeRelease('release-1', 'profile-1', 1, 'DRAFT')] }, [{ action_code: 'get_clock', name_zh: '获取时钟', name_en: 'Get clock', command: 'show clock', field_contract_json: '{}' }]);
    const user = userEvent.setup();
    renderTab();
    await screen.findByRole('heading', { name: '测试平台' });
    await user.click(screen.getByRole('button', { name: '命令映射' }));
    expect(await screen.findByText('get_clock')).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '编辑动作命令' }));
    await user.click(screen.getByRole('button', { name: '保存命令' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/platform-registry/releases/release-1/actions/get_clock', expect.objectContaining({ method: 'PUT', body: JSON.stringify({ command: 'show clock', field_contract: {} }) })));
  });

  it('lets an operator delete the selected draft release', async () => {
    const profile = makeProfile({ id: 'profile-delete', platform_code: 'delete_lab', name_zh: '删除草稿平台', name_en: 'Delete draft platform', current_release_id: 'release-published' });
    const releases = [makeRelease('release-draft', profile.id, 2, 'DRAFT'), makeRelease('release-published', profile.id, 1, 'PUBLISHED')];
    const fetchMock = installPlatformFetch(true, [profile], { ...profile, releases }, [{ action_code: 'get_clock', command: 'show clock' }]);
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const user = userEvent.setup();
    renderTab();
    await screen.findByRole('heading', { name: '删除草稿平台' });
    await user.click(screen.getByRole('button', { name: '命令映射' }));
    await user.selectOptions(screen.getAllByRole('combobox').at(-1)!, 'release-draft');
    await user.click(screen.getByRole('button', { name: '删除草稿' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/platform-registry/releases/release-draft', expect.objectContaining({ method: 'DELETE' })));
  });

  it('keeps a newly created draft selected and editable in command mappings', async () => {
    const profile = makeProfile({ id: 'profile-create-draft', platform_code: 'draft_lab', name_zh: '草稿平台', name_en: 'Draft platform', current_release_id: 'release-published' });
    const published = makeRelease('release-published', profile.id, 1, 'PUBLISHED');
    const draft = makeRelease('release-new-draft', profile.id, 2, 'DRAFT');
    let draftCreated = false;
    const fetchMock = installPlatformFetch(true, [profile], {}, [{ action_code: 'get_clock', name_zh: '获取时钟', name_en: 'Get clock', command: 'show clock', field_contract_json: '{}' }], (url, init) => {
      if (url.endsWith(`/profiles/${profile.id}/releases`) && init?.method === 'POST') { draftCreated = true; return ok(draft, 201); }
      if (url.match(new RegExp(`/profiles/${profile.id}$`))) return ok({ ...profile, releases: draftCreated ? [draft, published] : [published] });
      return undefined;
    });
    const user = userEvent.setup();
    renderTab();
    await screen.findByRole('heading', { name: '草稿平台' });
    await user.click(screen.getByRole('button', { name: '命令映射' }));
    await user.click(screen.getByRole('button', { name: '新建草稿' }));
    await waitFor(() => expect((screen.getAllByRole('combobox').at(-1) as HTMLSelectElement).value).toBe('release-new-draft'));
    expect(screen.getByRole('button', { name: '删除草稿' })).toBeTruthy();
    expect(screen.getByRole('button', { name: '编辑动作命令' })).toBeTruthy();
    expect(fetchMock.mock.calls.some(([input, init]) => String(input).endsWith(`/profiles/${profile.id}/releases`) && init?.method === 'POST')).toBe(true);
  });
});
