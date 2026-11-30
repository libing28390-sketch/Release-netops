import React, { useState } from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import UsersTab from './UsersTab';
import type { User } from '../types';
import { listSites } from '../api/cmdb';
import { getUserResourceScopes, replaceUserResourceScopes } from '../api/userScopes';

vi.mock('../api/cmdb', () => ({ listSites: vi.fn() }));
vi.mock('../api/userScopes', () => ({
  getUserResourceScopes: vi.fn(),
  replaceUserResourceScopes: vi.fn(),
}));

const operatorUser: User = {
  id: 'operator-user',
  username: 'op-reader',
  role: 'Operator',
  role_profile: 'Automation Operator',
  status: 'active',
  group_name: 'Ops',
  change_groups: [],
  display_name: 'Operator Reader',
};

const viewerUser: User = {
  id: 'viewer-user',
  username: 'viewer-reader',
  role: 'Viewer',
  role_profile: 'Change Requester',
  ai_copilot_enabled: false,
  status: 'active',
  group_name: 'Ops',
  change_groups: [],
  display_name: 'Viewer Reader',
};

const UserEditHarness: React.FC<{ user?: User }> = ({ user = operatorUser }) => {
  const [showEditUserModal, setShowEditUserModal] = useState(false);
  const [editingUser, setEditingUser] = useState<User | null>(null);
  const [editUserForm, setEditUserForm] = useState({
    username: '', password: '', role: 'Viewer', role_profile: '', group_name: '',
    change_groups: [] as string[], ai_copilot_enabled: false, display_name: '', phone: '', email: '',
  });
  const [showEditUserPwd, setShowEditUserPwd] = useState(false);
  const [showNewUserPwd, setShowNewUserPwd] = useState(false);
  const [newUserForm, setNewUserForm] = useState({
    username: '', password: '', role: 'Viewer', role_profile: '', group_name: '',
    change_groups: [] as string[], ai_copilot_enabled: false, display_name: '', phone: '', email: '',
  });

  return (
    <UsersTab
      users={[user]}
      showAddUserModal={false}
      setShowAddUserModal={() => undefined}
      showEditUserModal={showEditUserModal}
      setShowEditUserModal={setShowEditUserModal}
      editingUser={editingUser}
      setEditingUser={setEditingUser}
      newUserForm={newUserForm}
      setNewUserForm={setNewUserForm}
      editUserForm={editUserForm}
      setEditUserForm={setEditUserForm}
      showNewUserPwd={showNewUserPwd}
      setShowNewUserPwd={setShowNewUserPwd}
      showEditUserPwd={showEditUserPwd}
      setShowEditUserPwd={setShowEditUserPwd}
      handleAddUser={() => undefined}
      handleEditUser={() => undefined}
      language="zh"
      t={(key) => key}
    />
  );
};

describe('UsersTab existing operator accounts', () => {
  beforeEach(() => {
    vi.mocked(listSites).mockResolvedValue([
      { id: 'site-a', site_code: 'A', site_name: '站点 A', tenant_id: 'tenant-default', status: 'active' },
    ]);
    vi.mocked(getUserResourceScopes).mockResolvedValue({
      target: { id: operatorUser.id, username: operatorUser.username, tenant_id: 'tenant-default', scope_mode: 'restricted' },
      items: [{ resource_type: 'asset', scope_type: 'site', scope_id: 'site-a', actions: ['view'] }],
    });
    vi.mocked(replaceUserResourceScopes).mockResolvedValue([]);
  });

  afterEach(() => cleanup());

  it('keeps the Operator role selected while exposing its site scope editor', async () => {
    render(<UserEditHarness />);

    fireEvent.click(screen.getByRole('button', { name: '编辑 op-reader' }));

    const roleSelect = screen.getByTitle('账号类型') as HTMLSelectElement;
    expect(roleSelect.value).toBe('Operator');
    expect(screen.getByRole('option', { name: '运维操作员' })).toBeTruthy();
    expect(await screen.findByText('资产与 Copilot 设备范围')).toBeTruthy();
    expect(await screen.findByRole('checkbox', { name: /站点 A/ })).toBeTruthy();
  });

  it('shows the dedicated Copilot grant for a Viewer account', () => {
    render(<UserEditHarness user={viewerUser} />);
    fireEvent.click(screen.getByRole('button', { name: '编辑 viewer-reader' }));

    const copilotAccess = screen.getByRole('checkbox', { name: /允许使用 Copilot 对话/ }) as HTMLInputElement;
    expect(copilotAccess.checked).toBe(false);
    fireEvent.click(copilotAccess);
    expect(copilotAccess.checked).toBe(true);
  });
});
