import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import UserAssetScopeEditor from './UserAssetScopeEditor';
import { listSites } from '../api/cmdb';
import { getUserResourceScopes, replaceUserResourceScopes } from '../api/userScopes';

vi.mock('../api/cmdb', () => ({ listSites: vi.fn() }));
vi.mock('../api/userScopes', () => ({
  getUserResourceScopes: vi.fn(),
  replaceUserResourceScopes: vi.fn(),
}));

describe('UserAssetScopeEditor', () => {
  beforeEach(() => {
    vi.mocked(listSites).mockResolvedValue([
      { id: 'site-a', site_code: 'A', site_name: '站点 A', tenant_id: 'tenant-a', status: 'active' },
      { id: 'site-b', site_code: 'B', site_name: '站点 B', tenant_id: 'tenant-a', status: 'active' },
      { id: 'site-c', site_code: 'C', site_name: '其他租户', tenant_id: 'tenant-b', status: 'active' },
    ]);
    vi.mocked(getUserResourceScopes).mockResolvedValue({
      target: { id: 'user-1', username: 'operator-a', tenant_id: 'tenant-a', scope_mode: 'restricted' },
      items: [
        { resource_type: 'asset', scope_type: 'tenant', scope_id: 'tenant-a', actions: ['view'] },
        { resource_type: 'pam', scope_type: 'tenant', scope_id: 'tenant-a', actions: ['view', 'create_change'] },
      ],
    });
    vi.mocked(replaceUserResourceScopes).mockImplementation(async (_userId, scopes) => scopes);
  });

  afterEach(() => cleanup());

  it('saves selected site scope while preserving other resource grants', async () => {
    render(<UserAssetScopeEditor userId="user-1" isZh />);

    const specifiedSites = await screen.findByLabelText('限定到指定站点');
    fireEvent.click(specifiedSites);
    fireEvent.click(screen.getByRole('checkbox', { name: /站点 A/ }));
    fireEvent.click(screen.getByRole('button', { name: '保存资产范围' }));

    await waitFor(() => expect(replaceUserResourceScopes).toHaveBeenCalledTimes(1));
    const [, savedScopes] = vi.mocked(replaceUserResourceScopes).mock.calls[0];
    expect(savedScopes).toContainEqual({
      resource_type: 'asset', scope_type: 'site', scope_id: 'site-a', actions: ['view'],
    });
    expect(savedScopes.some((scope) => scope.resource_type === 'asset' && scope.scope_id === 'site-b')).toBe(false);
    expect(savedScopes.some((scope) => scope.resource_type === 'asset' && scope.scope_id === 'tenant-a')).toBe(false);
    expect(savedScopes).toContainEqual({
      resource_type: 'pam', scope_type: 'tenant', scope_id: 'tenant-a', actions: ['view', 'create_change'],
    });
    expect(screen.queryByLabelText('其他租户')).toBeNull();
    expect((await screen.findByRole('status')).textContent).toContain('资产范围已保存');
  });
});
