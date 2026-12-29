import React, { useState } from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import UsersTab from './UsersTab';
import type { User } from '../types';
import { listSites } from '../api/cmdb';
import { getUserResourceScopes, replaceUserResourceScopes } from '../api/userScopes';

vi.mock('../api/cmdb', () => ({ listSites: vi.fn() }));
vi.mock('../api/userScopes', () => ({ getUserResourceScopes: vi.fn(), replaceUserResourceScopes: vi.fn(), }));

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

const UserEditHarness: React.FC<{
  user?: User;
  users?: User[];
  currentUser?: { id?: string; role?: string; role_profile?: string };
  handleToggleUserStatus?: (u: User, s: 'active' | 'disabled') => Promise<boolean>;
  handleResetUserPassword?: (u: User, p: string) => Promise<boolean>;
  handleDeleteUser?: (u: User) => Promise<boolean>;
}> = ({
  user = operatorUser,
  users,
  currentUser,
  handleToggleUserStatus,
  handleResetUserPassword,
  handleDeleteUser,
}) => {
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
      users={users ?? [user]}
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
      handleToggleUserStatus={handleToggleUserStatus}
      handleResetUserPassword={handleResetUserPassword}
      handleDeleteUser={handleDeleteUser}
      currentUser={currentUser}
      language="zh"
      t={(key) => key}
    />
  );
};

describe('UsersTab existing operator accounts', () => {
  beforeEach(() => {
    vi.mocked(listSites).mockResolvedValue([ { id: 'site-a', site_code: 'A', site_name: '站点 A', tenant_id: 'tenant-default', status: 'active' }, ]);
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
  it('supports Platform Viewer option, System Administrator protection, and lifecycle actions', async () => {
    const sysAdmin: User = { id: 'sys-1', username: 'admin', role: 'Administrator', role_profile: 'System Administrator', status: 'active' };
    const plainAdmin: User = { id: 'adm-2', username: 'subadmin', role: 'Administrator', role_profile: '', status: 'active' };
    const guest: User = { id: 'guest-1', username: 'guest', role: 'Viewer', role_profile: 'Platform Viewer', status: 'active' };
    const onToggle = vi.fn().mockResolvedValue(true);
    const onReset = vi.fn().mockResolvedValue(true);
    const onDelete = vi.fn().mockResolvedValue(true);

    // Regular admin cannot edit/disable/delete/reset System Administrator.
    render(
      <UserEditHarness
        users={[sysAdmin, plainAdmin, guest]}
        currentUser={plainAdmin}
        handleToggleUserStatus={onToggle}
        handleResetUserPassword={onReset}
        handleDeleteUser={onDelete}
      />,
    );
    expect((screen.getByRole('button', { name: '编辑 admin' }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByRole('button', { name: '停用 admin' })).toBeNull();
    expect(screen.queryByRole('button', { name: '删除 admin' })).toBeNull();
    expect(screen.queryByRole('button', { name: '重置 guest 密码' })).toBeNull();

    // Platform Viewer displays correctly and can be edited/disabled/deleted.
    expect(screen.getByText('只读访客')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '编辑 guest' }));
    expect((screen.getByTitle('账号类型') as HTMLSelectElement).value).toBe('Viewer:Platform Viewer');
    fireEvent.click(screen.getByRole('button', { name: 'cancel' }));

    fireEvent.click(screen.getByRole('button', { name: '停用 guest' }));
    expect(onToggle).toHaveBeenCalledWith(guest, 'disabled');

    fireEvent.click(screen.getByRole('button', { name: '删除 guest' }));
    fireEvent.click(screen.getByRole('button', { name: '确认删除' }));
    expect(onDelete).toHaveBeenCalledWith(guest);

    cleanup();

    // System Administrator sees password reset button for other users.
    render(
      <UserEditHarness
        users={[sysAdmin, guest]}
        currentUser={sysAdmin}
        handleResetUserPassword={onReset}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: '重置 guest 密码' }));
    fireEvent.change(screen.getByTitle('新密码'), { target: { value: 'Strong-Test!257' } });
    fireEvent.click(screen.getByRole('button', { name: '确认重置' }));
    expect(onReset).toHaveBeenCalledWith(guest, 'Strong-Test!257');
  });
});

describe('UsersTab mobile card view', () => {
  const originalMatchMedia = window.matchMedia;
  afterEach(() => {
    cleanup();
    Object.defineProperty(window, 'matchMedia', { configurable: true, writable: true, value: originalMatchMedia });
  });

  it('renders MobileCardList with RBAC-preserving actions below 768px', () => {
    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      writable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: query.includes('max-width: 767px'),
        media: query,
        onchange: null,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        addListener: vi.fn(),
        removeListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    });
    const sysAdmin: User = { id: 'sys-1', username: 'admin', role: 'Administrator', role_profile: 'System Administrator', status: 'active' };
    const plainAdmin: User = { id: 'adm-2', username: 'subadmin', role: 'Administrator', role_profile: '', status: 'active' };
    const onToggle = vi.fn().mockResolvedValue(true);
    render(
      <UserEditHarness
        users={[sysAdmin, viewerUser]}
        currentUser={plainAdmin}
        handleToggleUserStatus={onToggle}
      />,
    );
    expect(screen.getByTestId('users-mobile-card-list')).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();
    expect((screen.getByRole('button', { name: '编辑 admin' }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByRole('button', { name: '停用 admin' })).toBeNull();
    const disableViewerBtn = screen.getByRole('button', { name: '停用 viewer-reader' });
    expect(disableViewerBtn.className).toContain('min-h-[40px]');
    fireEvent.click(disableViewerBtn);
    expect(onToggle).toHaveBeenCalledWith(viewerUser, 'disabled');
  });
});

