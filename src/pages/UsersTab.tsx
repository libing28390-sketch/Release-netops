import React, { useState } from 'react';
import { Ban, CheckCircle2, KeyRound, Plus, Mail, Pencil, Phone, Trash2, UserRound, Users } from 'lucide-react';
import type { User } from '../types';
import { primaryActionBtnClass } from '../components/shared';
import PageHero from '../components/PageHero';
import { DataTable } from '../components/DataTable';
import { validateUserField } from '../utils/userValidation';
import { ActionIconButton } from '../components/ui/ActionIconButton';
import { IconInputField } from '../components/ui/IconInputField';
import { PasswordInputField } from '../components/ui/PasswordInputField';
import { TableActionCell, TableActionHeader } from '../components/ui/TableActionColumn';
import { CrudModal } from '../components/ui/CrudModal';
import { MobileCard, MobileCardField, MobileCardList } from '../components/ui/MobileCardList';
import { useIsMobile } from '../hooks/useIsMobile';
import UserAssetScopeEditor from './UserAssetScopeEditor';
import { isAdminOnlyChangeGroup, normalizeUserChangeGroups, USER_CHANGE_GROUP_OPTIONS, type UserChangeGroup } from '../utils/userChangeGroups';

type UserFormState = {
  username: string;
  password: string;
  role: string;
  role_profile: string;
  group_name: string;
  change_groups: string[];
  ai_copilot_enabled: boolean;
  display_name: string;
  phone: string;
  email: string;
};

const ADMINISTRATOR_ROLE = 'Administrator';
const SYSTEM_ADMIN_PROFILE = 'System Administrator';
const OPERATOR_ROLE = 'Operator';
const STANDARD_USER_ROLE = 'Viewer';
const CHANGE_REQUESTER_PROFILE = 'Change Requester';
const PLATFORM_VIEWER_PROFILE = 'Platform Viewer';

const createAccountRoleFor = (role: string) => (role === ADMINISTRATOR_ROLE ? ADMINISTRATOR_ROLE : STANDARD_USER_ROLE);
const editAccountRoleFor = (role: string) => ( role === ADMINISTRATOR_ROLE ? ADMINISTRATOR_ROLE : role === OPERATOR_ROLE ? OPERATOR_ROLE : STANDARD_USER_ROLE );
const accountProfileFor = (role: string) => ( role === ADMINISTRATOR_ROLE || role === OPERATOR_ROLE ? '' : CHANGE_REQUESTER_PROFILE );

const SALES_PROFILE = 'Sales';
const BUSINESS_STAFF_PROFILE = 'Business Staff';
const BUSINESS_PROFILES = new Set([SALES_PROFILE, BUSINESS_STAFF_PROFILE]);
const isBusinessProfile = (profile: string | undefined) => BUSINESS_PROFILES.has(profile || '');
const isSystemAdminUser = (user: { role?: string; role_profile?: string } | null | undefined) => (
  Boolean(user && user.role === ADMINISTRATOR_ROLE && user.role_profile === SYSTEM_ADMIN_PROFILE)
);

/** Account-type picker value: role, or role + explicit profile. */
const accountTypeValue = (form: { role: string; role_profile: string }) => {
  if (form.role === ADMINISTRATOR_ROLE && form.role_profile === SYSTEM_ADMIN_PROFILE) {
    return `${ADMINISTRATOR_ROLE}:${SYSTEM_ADMIN_PROFILE}`;
  }
  if (form.role === STANDARD_USER_ROLE && (isBusinessProfile(form.role_profile) || form.role_profile === PLATFORM_VIEWER_PROFILE)) {
    return `${STANDARD_USER_ROLE}:${form.role_profile}`;
  }
  return form.role;
};
const parseAccountType = (value: string): { role: string; role_profile: string } => {
  const [role, profile] = value.split(':');
  if (role === ADMINISTRATOR_ROLE && profile === SYSTEM_ADMIN_PROFILE) return { role, role_profile: profile };
  if (role === STANDARD_USER_ROLE && (isBusinessProfile(profile) || profile === PLATFORM_VIEWER_PROFILE)) {
    return { role, role_profile: profile };
  }
  return { role, role_profile: accountProfileFor(role) };
};
/** Role passed to the change-group and Copilot controls; business accounts get neither. */
const dutyRoleFor = (form: { role: string; role_profile: string }) => isBusinessProfile(form.role_profile) ? 'BusinessProfile' : form.role;

const UserCopilotAccessToggle: React.FC<{role: string; enabled: boolean; onChange: (enabled: boolean) => void; isZh: boolean;}> = ({ role, enabled, onChange, isZh }) => (
  role === STANDARD_USER_ROLE ? (
    <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-black/10 bg-slate-50/60 p-3">
      <input type="checkbox" checked={enabled} onChange={(event) => onChange(event.target.checked)} className="mt-0.5" />
      <span>
        <span className="block text-xs font-semibold text-black/75">{isZh ? '允许使用 Copilot 对话' : 'Allow Copilot chat'}</span>
        <span className="mt-1 block text-[11px] text-black/45">
          {isZh ? '只开放对话、本人会话与附件预检；设备数据继续按上方站点范围过滤，MCP 和 Agent 权限不变。' : 'Enables chat, personal conversations and attachment checks. Device data remains site-scoped; MCP and Agent access stay unchanged.'}
        </span>
      </span>
    </label>
  ) : null
);

const UserChangeGroupSelector: React.FC<{role: string; value: string[]; onChange: (groups: string[]) => void; isZh: boolean;}> = ({ role, value, onChange, isZh }) => {
  const groups = normalizeUserChangeGroups(value, role);
  const toggleGroup = (group: UserChangeGroup, checked: boolean) => {
    const nextGroups = checked ? [...groups, group] : groups.filter((v) => v !== group);
    onChange(normalizeUserChangeGroups(nextGroups, role));
  };
  return (
    <fieldset className="rounded-xl border border-black/10 bg-slate-50/60 p-3">
      <legend className="px-1 text-xs font-semibold text-black/60">{isZh ? '工单职责' : 'Ticket responsibilities'}</legend>
      <p className="mb-2 text-[11px] text-black/40">
        {isZh ? '与账号基础角色分开配置；初审和终审职责仅管理员可选。' : 'Separate from the account role. Initial and final review are administrator-only.'}
      </p>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {USER_CHANGE_GROUP_OPTIONS.map((option) => {
          const disabled = isAdminOnlyChangeGroup(option.key) && role !== ADMINISTRATOR_ROLE;
          return (
            <label
              key={option.key}
              className={`flex items-center gap-2 rounded-lg border border-black/5 bg-white px-3 py-2 text-xs ${disabled ? 'cursor-not-allowed opacity-50' : 'cursor-pointer hover:border-black/15'}`}
            >
              <input type="checkbox" checked={groups.includes(option.key)} disabled={disabled} onChange={(event) => toggleGroup(option.key, event.target.checked)} />
              <span>{isZh ? option.labelZh : option.labelEn}</span>
              {disabled && <span className="ml-auto text-[10px] text-black/35">{isZh ? '管理员专属' : 'Admin only'}</span>}
            </label>
          );
        })}
      </div>
    </fieldset>
  );
};

interface UsersTabProps {
  users: User[];
  showAddUserModal: boolean;
  setShowAddUserModal: (v: boolean) => void;
  showEditUserModal: boolean;
  setShowEditUserModal: (v: boolean) => void;
  editingUser: User | null;
  setEditingUser: (u: User | null) => void;
  newUserForm: UserFormState;
  setNewUserForm: (v: UserFormState) => void;
  editUserForm: UserFormState;
  setEditUserForm: (v: UserFormState) => void;
  showNewUserPwd: boolean;
  setShowNewUserPwd: React.Dispatch<React.SetStateAction<boolean>>;
  showEditUserPwd: boolean;
  setShowEditUserPwd: React.Dispatch<React.SetStateAction<boolean>>;
  handleAddUser: () => void;
  handleEditUser: () => void;
  handleToggleUserStatus?: (user: User, nextStatus: 'active' | 'disabled') => Promise<boolean>;
  handleResetUserPassword?: (user: User, newPassword: string) => Promise<boolean>;
  handleDeleteUser?: (user: User) => Promise<boolean>;
  currentUser?: { id?: string; role?: string; role_profile?: string };
  language: string;
  t: (key: string) => string;
}

const UsersTab: React.FC<UsersTabProps> = ({
  users, showAddUserModal, setShowAddUserModal,
  showEditUserModal, setShowEditUserModal,
  editingUser, setEditingUser,
  newUserForm, setNewUserForm, editUserForm, setEditUserForm,
  showNewUserPwd, setShowNewUserPwd, showEditUserPwd, setShowEditUserPwd,
  handleAddUser, handleEditUser,
  handleToggleUserStatus, handleResetUserPassword, handleDeleteUser,
  currentUser, language, t,
}) => {
  const isZh = language === 'zh';
  const isMobile = useIsMobile();
  const [resetTarget, setResetTarget] = useState<User | null>(null);
  const [resetPassword, setResetPassword] = useState('');
  const [resetAttempted, setResetAttempted] = useState(false);
  const [showResetPwd, setShowResetPwd] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<User | null>(null);
  const actorIsSysAdmin = isSystemAdminUser(currentUser);
  const fieldError = (field: Parameters<typeof validateUserField>[0], value: string) => validateUserField(field, value, isZh);
  const inputClass = (error?: string) => `w-full px-4 py-3 rounded-xl border ${error ? 'border-red-400 focus:border-red-500 focus:ring-red-100' : 'border-black/10 focus:border-black focus:ring-black/5'} focus:ring-4 outline-none transition-all`;
  const openAddUserModal = () => {
    const role = createAccountRoleFor(newUserForm.role);
    const allowedRole = role === ADMINISTRATOR_ROLE && !actorIsSysAdmin ? STANDARD_USER_ROLE : role;
    setNewUserForm({
      ...newUserForm,
      role: allowedRole,
      role_profile: accountProfileFor(allowedRole),
      change_groups: normalizeUserChangeGroups(newUserForm.change_groups, allowedRole),
      ai_copilot_enabled: allowedRole === STANDARD_USER_ROLE && newUserForm.ai_copilot_enabled,
    });
    setShowAddUserModal(true);
  };
  const updateAccountRole = (form: UserFormState, setter: (v: UserFormState) => void, accountType: string) => {
    const { role, role_profile } = parseAccountType(accountType);
    const business = isBusinessProfile(role_profile);
    setter({
      ...form,
      role,
      role_profile,
      change_groups: business ? [] : normalizeUserChangeGroups(form.change_groups, role),
      ai_copilot_enabled: !business && role === STANDARD_USER_ROLE && form.ai_copilot_enabled,
    });
  };
  const isEditMode = showEditUserModal && Boolean(editingUser);
  const modalOpen = showAddUserModal || isEditMode;
  const activeForm = isEditMode ? editUserForm : newUserForm;
  const setActiveForm = isEditMode ? setEditUserForm : setNewUserForm;
  const showPwd = isEditMode ? showEditUserPwd : showNewUserPwd;
  const setShowPwd = isEditMode ? setShowEditUserPwd : setShowNewUserPwd;
  const idPrefix = isEditMode ? 'edit-user' : 'new-user';
  const isEditingSelf = isEditMode && Boolean(currentUser?.id && String(editingUser?.id) === String(currentUser.id));
  const closeModal = () => { if (isEditMode) { setShowEditUserModal(false); setEditingUser(null); } else { setShowAddUserModal(false); } };
  const roleLabel = (user: User) => {
    if (isSystemAdminUser(user)) return isZh ? '超级管理员' : 'System Administrator';
    if (user.role === ADMINISTRATOR_ROLE) return isZh ? '管理员' : 'Administrator';
    if (user.role === OPERATOR_ROLE) return isZh ? '运维操作员' : 'Operator';
    if (user.role_profile === PLATFORM_VIEWER_PROFILE) return isZh ? '只读访客' : 'Platform Viewer';
    if (user.role_profile === SALES_PROFILE) return isZh ? '销售人员' : 'Sales';
    if (user.role_profile === BUSINESS_STAFF_PROFILE) return isZh ? '业务人员' : 'Business Staff';
    return isZh ? '普通用户' : 'Standard User';
  };
  const submitResetPassword = async () => {
    if (!resetTarget || !handleResetUserPassword) return;
    setResetAttempted(true);
    const err = fieldError('password', resetPassword);
    if (err) return;
    const ok = await handleResetUserPassword(resetTarget, resetPassword);
    if (ok) { setResetTarget(null); setResetPassword(''); setResetAttempted(false); setShowResetPwd(false); }
  };
  const submitDeleteUser = async () => {
    if (!deleteTarget || !handleDeleteUser) return;
    const ok = await handleDeleteUser(deleteTarget);
    if (ok) setDeleteTarget(null);
  };
  return (
    <div className="flex flex-col h-full overflow-hidden">
      <PageHero
        icon={Users}
        title={t('userManagement')}
        subtitle={t('manageAccess')}
        actions={(
          <button onClick={openAddUserModal} className={`${primaryActionBtnClass} max-md:min-h-[40px]`}> <Plus size={18} /> {t('addUser')} </button>
        )}
      />
      <div className="flex-1 overflow-auto px-3 py-4 sm:px-6 sm:py-5 space-y-6 sm:space-y-8">
        <div className="bg-white rounded-2xl border border-black/5 shadow-sm overflow-hidden">
          {isMobile ? (
            <div className="p-3" data-testid="users-mobile-card-list">
              {users.length === 0 ? (
                <p className="py-8 text-center text-sm text-black/45">{isZh ? '暂无用户' : 'No users found'}</p>
              ) : (
                <MobileCardList>
                  {users.map((user) => {
                    const isSelf = Boolean(currentUser?.id && String(user.id) === String(currentUser.id));
                    const canManageTarget = isSelf || user.role !== ADMINISTRATOR_ROLE || actorIsSysAdmin;
                    const canMutateTarget = !isSelf && (user.role !== ADMINISTRATOR_ROLE || actorIsSysAdmin);
                    const isDisabled = user.status === 'disabled';
                    const changeGroups = normalizeUserChangeGroups(user.change_groups, user.role);
                    return (
                      <MobileCard
                        key={user.id}
                        title={(
                          <div className="flex items-center gap-2.5">
                            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-black/5 text-xs font-bold">
                              {user.username.substring(0, 2).toUpperCase()}
                            </div>
                            <span className="min-w-0 break-all">{user.username}</span>
                          </div>
                        )}
                        subtitle={user.display_name || (isZh ? '未填写姓名' : 'No display name')}
                        badge={(
                          <span className={`text-[10px] font-bold uppercase px-2 py-1 rounded ${isDisabled ? 'bg-rose-100 text-rose-700' : 'bg-emerald-100 text-emerald-700'}`}>
                            {isDisabled ? (isZh ? '已停用' : 'disabled') : user.status}
                          </span>
                        )}
                        actions={(
                          <>
                            <ActionIconButton
                              icon={Pencil}
                              label={isZh ? `编辑 ${user.username}` : `Edit ${user.username}`}
                              tooltip={canManageTarget ? t('edit') : (isZh ? '仅超级管理员可编辑' : 'System Administrator only')}
                              disabled={!canManageTarget}
                              className="min-h-[40px] min-w-[40px]"
                              onClick={() => {
                                setEditingUser(user);
                                const role = editAccountRoleFor(user.role);
                                setEditUserForm({
                                  username: user.username,
                                  password: '',
                                  role,
                                  role_profile:
                                    role === OPERATOR_ROLE
                                    || (role === ADMINISTRATOR_ROLE && user.role_profile === SYSTEM_ADMIN_PROFILE)
                                    || (role === STANDARD_USER_ROLE && (isBusinessProfile(user.role_profile) || user.role_profile === PLATFORM_VIEWER_PROFILE))
                                      ? user.role_profile || ''
                                      : accountProfileFor(role),
                                  group_name: user.group_name || '',
                                  change_groups: normalizeUserChangeGroups(user.change_groups, role),
                                  ai_copilot_enabled: Boolean(user.ai_copilot_enabled),
                                  display_name: user.display_name || '',
                                  phone: user.phone || '',
                                  email: user.email || '',
                                });
                                setShowEditUserModal(true);
                              }}
                            />
                            {actorIsSysAdmin && !isSelf && handleResetUserPassword && (
                              <ActionIconButton
                                icon={KeyRound}
                                label={isZh ? `重置 ${user.username} 密码` : `Reset password for ${user.username}`}
                                tooltip={isZh ? '重置密码' : 'Reset password'}
                                className="min-h-[40px] min-w-[40px]"
                                onClick={() => { setResetTarget(user); setResetPassword(''); setResetAttempted(false); setShowResetPwd(false); }}
                              />
                            )}
                            {canMutateTarget && handleToggleUserStatus && (
                              <ActionIconButton
                                icon={isDisabled ? CheckCircle2 : Ban}
                                label={isZh ? `${isDisabled ? '启用' : '停用'} ${user.username}` : `${isDisabled ? 'Enable' : 'Disable'} ${user.username}`}
                                tooltip={isDisabled ? (isZh ? '启用账号' : 'Enable') : (isZh ? '停用账号' : 'Disable')}
                                className="min-h-[40px] min-w-[40px]"
                                onClick={() => { void handleToggleUserStatus(user, isDisabled ? 'active' : 'disabled'); }}
                              />
                            )}
                            {canMutateTarget && handleDeleteUser && (
                              <ActionIconButton
                                icon={Trash2}
                                label={isZh ? `删除 ${user.username}` : `Delete ${user.username}`}
                                tooltip={isZh ? '删除无历史记录账号' : 'Delete unused account'}
                                className="min-h-[40px] min-w-[40px]"
                                onClick={() => setDeleteTarget(user)}
                              />
                            )}
                          </>
                        )}
                      >
                        <MobileCardField label={isZh ? '基础角色' : 'Account Role'} value={roleLabel(user)} />
                        <MobileCardField label={isZh ? '用户分组' : 'User Group'} value={user.group_name || (isZh ? '未分组' : 'Ungrouped')} />
                        {user.phone && <MobileCardField label={isZh ? '手机号' : 'Phone'} value={<span className="font-mono break-all">{user.phone}</span>} />}
                        {user.email && <MobileCardField label={isZh ? '邮箱' : 'Email'} value={<span className="font-mono break-all">{user.email}</span>} />}
                        <MobileCardField
                          label={isZh ? '工单职责' : 'Ticket Responsibilities'}
                          value={changeGroups.length > 0 ? (
                            <span className="inline-flex flex-wrap justify-end gap-1">
                              {changeGroups.map((group) => {
                                const option = USER_CHANGE_GROUP_OPTIONS.find((item) => item.key === group);
                                return <span key={group} className="rounded-md bg-cyan-50 px-1.5 py-0.5 text-[10px] font-medium text-cyan-800">{isZh ? option?.labelZh : option?.labelEn}</span>;
                              })}
                            </span>
                          ) : (isZh ? '未配置' : 'Not set')}
                        />
                        {user.lastLogin && <MobileCardField label={t('lastLogin')} value={user.lastLogin} />}
                      </MobileCard>
                    );
                  })}
                </MobileCardList>
              )}
            </div>
          ) : (
          <div className="overflow-x-auto">
            <DataTable className="text-left" exportConfig={{ filename: 'users', language: isZh ? 'zh' : 'en', disabled: users.length === 0 }}>
              <thead>
                <tr className="bg-black/[0.01] border-b border-black/5">
                  <th className="px-6 py-4 text-[10px] font-bold uppercase tracking-widest text-black/40">{t('username')}</th>
                  <th className="px-6 py-4 text-[10px] font-bold uppercase tracking-widest text-black/40">{isZh ? '真实姓名' : 'Display Name'}</th>
                  <th className="px-6 py-4 text-[10px] font-bold uppercase tracking-widest text-black/40">{isZh ? '手机号' : 'Phone'}</th>
                  <th className="px-6 py-4 text-[10px] font-bold uppercase tracking-widest text-black/40">{isZh ? '邮箱' : 'Email'}</th>
                  <th className="px-6 py-4 text-[10px] font-bold uppercase tracking-widest text-black/40">{isZh ? '基础角色' : 'Account Role'}</th>
                  <th className="px-6 py-4 text-[10px] font-bold uppercase tracking-widest text-black/40">{isZh ? '工单职责' : 'Ticket Responsibilities'}</th>
                  <th className="px-6 py-4 text-[10px] font-bold uppercase tracking-widest text-black/40">{isZh ? '用户分组' : 'User Group'}</th>
                  <th className="px-6 py-4 text-[10px] font-bold uppercase tracking-widest text-black/40">{t('status')}</th>
                  <th className="px-6 py-4 text-[10px] font-bold uppercase tracking-widest text-black/40">{t('lastLogin')}</th>
                  <TableActionHeader className="px-6 py-4 text-[10px] font-bold uppercase tracking-widest text-black/40">{t('actions')}</TableActionHeader>
                </tr>
              </thead>
              <tbody>
                {users.map((user) => (
                  <tr key={user.id} className="border-b border-black/5 hover:bg-black/[0.01] transition-colors">
                    <td className="px-6 py-4">
                      <div className="flex items-center gap-3">
                        <div className="w-8 h-8 bg-black/5 rounded-full flex items-center justify-center text-xs font-bold"> {user.username.substring(0, 2).toUpperCase()} </div>
                        <span className="text-sm font-medium">{user.username}</span>
                      </div>
                    </td>
                    <td className="px-6 py-4 text-sm font-medium text-black/80">{user.display_name || <span className="text-black/25 text-xs">{isZh ? '未填写' : 'Not set'}</span>}</td>
                    <td className="px-6 py-4 text-xs font-mono text-black/60">{user.phone || '—'}</td>
                    <td className="px-6 py-4 text-xs font-mono text-black/60">{user.email || '—'}</td>
                    <td className="px-6 py-4 text-xs">{roleLabel(user)}</td>
                    <td className="px-6 py-4">
                      {normalizeUserChangeGroups(user.change_groups, user.role).length > 0 ? (
                        <div className="flex max-w-[240px] flex-wrap gap-1">
                          {normalizeUserChangeGroups(user.change_groups, user.role).map((group) => {
                            const option = USER_CHANGE_GROUP_OPTIONS.find((item) => item.key === group);
                            return <span key={group} className="rounded-md bg-cyan-50 px-1.5 py-0.5 text-[10px] font-medium text-cyan-800">{isZh ? option?.labelZh : option?.labelEn}</span>;
                          })}
                        </div>
                      ) : (
                        <span className="text-xs text-black/35">{isZh ? '未配置' : 'Not set'}</span>
                      )}
                    </td>
                    <td className="px-6 py-4 text-xs text-black/60">{user.group_name || (isZh ? '未分组' : 'Ungrouped')}</td>
                    <td className="px-6 py-4">
                      <span className={`text-[10px] font-bold uppercase px-2 py-1 rounded ${user.status === 'disabled' ? 'bg-rose-100 text-rose-700' : 'bg-emerald-100 text-emerald-700'}`}>
                        {user.status === 'disabled' ? (isZh ? '已停用' : 'disabled') : user.status}
                      </span>
                    </td>
                    <td className="px-6 py-4 text-xs text-black/40">{user.lastLogin}</td>
                    <TableActionCell className="px-6 py-4" label={isZh ? `${user.username} 的操作` : `Actions for ${user.username}`}>
                      {(() => {
                        const isSelf = Boolean(currentUser?.id && String(user.id) === String(currentUser.id));
                        const canManageTarget = isSelf || user.role !== ADMINISTRATOR_ROLE || actorIsSysAdmin;
                        const canMutateTarget = !isSelf && (user.role !== ADMINISTRATOR_ROLE || actorIsSysAdmin);
                        const isDisabled = user.status === 'disabled';
                        return (
                          <div className="flex items-center gap-1">
                            <ActionIconButton
                              icon={Pencil}
                              label={isZh ? `编辑 ${user.username}` : `Edit ${user.username}`}
                              tooltip={canManageTarget ? t('edit') : (isZh ? '仅超级管理员可编辑' : 'System Administrator only')}
                              disabled={!canManageTarget}
                              onClick={() => {
                                setEditingUser(user);
                                const role = editAccountRoleFor(user.role);
                                setEditUserForm({
                                  username: user.username,
                                  password: '',
                                  role,
                                  role_profile:
                                    role === OPERATOR_ROLE
                                    || (role === ADMINISTRATOR_ROLE && user.role_profile === SYSTEM_ADMIN_PROFILE)
                                    || (role === STANDARD_USER_ROLE && (isBusinessProfile(user.role_profile) || user.role_profile === PLATFORM_VIEWER_PROFILE))
                                      ? user.role_profile || ''
                                      : accountProfileFor(role),
                                  group_name: user.group_name || '',
                                  change_groups: normalizeUserChangeGroups(user.change_groups, role),
                                  ai_copilot_enabled: Boolean(user.ai_copilot_enabled),
                                  display_name: user.display_name || '',
                                  phone: user.phone || '',
                                  email: user.email || '',
                                });
                                setShowEditUserModal(true);
                              }}
                            />
                            {actorIsSysAdmin && !isSelf && handleResetUserPassword && (
                              <ActionIconButton
                                icon={KeyRound}
                                label={isZh ? `重置 ${user.username} 密码` : `Reset password for ${user.username}`}
                                tooltip={isZh ? '重置密码' : 'Reset password'}
                                onClick={() => { setResetTarget(user); setResetPassword(''); setResetAttempted(false); setShowResetPwd(false); }}
                              />
                            )}
                            {canMutateTarget && handleToggleUserStatus && (
                              <ActionIconButton
                                icon={isDisabled ? CheckCircle2 : Ban}
                                label={isZh ? `${isDisabled ? '启用' : '停用'} ${user.username}` : `${isDisabled ? 'Enable' : 'Disable'} ${user.username}`}
                                tooltip={isDisabled ? (isZh ? '启用账号' : 'Enable') : (isZh ? '停用账号' : 'Disable')}
                                onClick={() => { void handleToggleUserStatus(user, isDisabled ? 'active' : 'disabled'); }}
                              />
                            )}
                            {canMutateTarget && handleDeleteUser && (
                              <ActionIconButton
                                icon={Trash2}
                                label={isZh ? `删除 ${user.username}` : `Delete ${user.username}`}
                                tooltip={isZh ? '删除无历史记录账号' : 'Delete unused account'}
                                onClick={() => setDeleteTarget(user)}
                              />
                            )}
                          </div>
                        );
                      })()}
                    </TableActionCell>
                  </tr>
                ))}
              </tbody>
            </DataTable>
          </div>
          )}
        </div>
        <CrudModal
          open={modalOpen}
          onClose={closeModal}
          title={isEditMode ? (isZh ? '编辑用户' : 'Edit User') : t('addNewUser')}
          language={language}
          size="md"
          cancelLabel={t('cancel')}
          submitLabel={isEditMode ? (isZh ? '保存' : 'Save') : t('create')}
          onSubmit={isEditMode ? handleEditUser : handleAddUser}
        >
          <div className="space-y-4">
            <div className="space-y-2">
              <label className="text-xs font-semibold uppercase tracking-wider text-black/40 ml-1">{t('username')}</label>
              <input
                type="text"
                title={t('username')}
                value={activeForm.username}
                onChange={(e) => setActiveForm({ ...activeForm, username: e.target.value })}
                className={inputClass(!isEditMode ? fieldError('username', activeForm.username) : undefined)}
                placeholder="e.g. jdoe"
              />
              {!isEditMode && fieldError('username', activeForm.username) && (
                <p className="text-[10px] text-red-500">{fieldError('username', activeForm.username)}</p>
              )}
            </div>
            {(!isEditMode || isEditingSelf) && (
              <div className="space-y-2">
                <label className="text-xs font-semibold uppercase tracking-wider text-black/40 ml-1">
                  {t('password')}
                  {isEditMode && <span className="text-black/30 normal-case font-normal">（留空则不修改）</span>}
                </label>
                <PasswordInputField
                  visible={showPwd}
                  onVisibilityChange={setShowPwd}
                  showPasswordLabel={isZh ? '显示密码' : 'Show password'}
                  hidePasswordLabel={isZh ? '隐藏密码' : 'Hide password'}
                  title={t('password')}
                  value={activeForm.password}
                  onChange={(e) => setActiveForm({ ...activeForm, password: e.target.value })}
                  className={inputClass(!isEditMode ? fieldError('password', activeForm.password) : undefined)}
                  placeholder="••••••••"
                />
                {!isEditMode && fieldError('password', activeForm.password) && (
                  <p className="text-[10px] text-red-500">{fieldError('password', activeForm.password)}</p>
                )}
              </div>
            )}
            <div className="space-y-2">
              <label className="text-xs font-semibold uppercase tracking-wider text-black/40 ml-1">{isZh ? '账号类型' : 'Account Type'}</label>
              <select
                title={isZh ? '账号类型' : 'Account Type'}
                value={accountTypeValue(activeForm)}
                onChange={(e) => updateAccountRole(activeForm, setActiveForm, e.target.value)}
                disabled={isEditingSelf}
                className="w-full px-4 py-3 rounded-xl border border-black/10 focus:border-black focus:ring-4 focus:ring-black/5 outline-none transition-all bg-white disabled:bg-slate-50 disabled:text-black/40"
              >
                {(actorIsSysAdmin || (isEditMode && isSystemAdminUser(editingUser))) && (
                  <option value={`${ADMINISTRATOR_ROLE}:${SYSTEM_ADMIN_PROFILE}`}>{isZh ? '超级管理员' : 'System Administrator'}</option>
                )}
                {(actorIsSysAdmin || (isEditMode && editingUser?.role === ADMINISTRATOR_ROLE)) && (
                  <option value={ADMINISTRATOR_ROLE}>{isZh ? '管理员' : 'Administrator'}</option>
                )}
                {isEditMode && editingUser?.role === OPERATOR_ROLE && (
                  <option value={OPERATOR_ROLE}>{isZh ? '运维操作员' : 'Operator'}</option>
                )}
                <option value={`${STANDARD_USER_ROLE}:${PLATFORM_VIEWER_PROFILE}`}>{isZh ? '只读访客（全模块查看）' : 'Platform Viewer (Read-only)'}</option>
                <option value={STANDARD_USER_ROLE}>{isZh ? '普通用户（提单）' : 'Standard User (Requester)'}</option>
                <option value={`${STANDARD_USER_ROLE}:${SALES_PROFILE}`}>{isZh ? '销售人员' : 'Sales'}</option>
                <option value={`${STANDARD_USER_ROLE}:${BUSINESS_STAFF_PROFILE}`}>{isZh ? '业务人员（核查/审核）' : 'Business Staff'}</option>
              </select>
            </div>
            <UserChangeGroupSelector
              role={dutyRoleFor(activeForm)}
              value={activeForm.change_groups}
              onChange={(change_groups) => setActiveForm({ ...activeForm, change_groups })}
              isZh={isZh}
            />
            <UserCopilotAccessToggle
              role={dutyRoleFor(activeForm)}
              enabled={activeForm.ai_copilot_enabled}
              onChange={(ai_copilot_enabled) => setActiveForm({ ...activeForm, ai_copilot_enabled })}
              isZh={isZh}
            />
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <IconInputField
                id={`${idPrefix}-display-name`}
                label={isZh ? '真实姓名 / 昵称' : 'Display Name'}
                icon={UserRound}
                value={activeForm.display_name}
                onChange={(e) => setActiveForm({ ...activeForm, display_name: e.target.value })}
                placeholder={isZh ? '如：韩梅梅' : 'e.g. Han Meimei'}
                autoComplete="name"
                error={!isEditMode ? fieldError('display_name', activeForm.display_name) : undefined}
              />
              <IconInputField
                id={`${idPrefix}-phone`}
                label={isZh ? '手机号码' : 'Phone'}
                icon={Phone}
                type="tel"
                value={activeForm.phone}
                onChange={(e) => setActiveForm({ ...activeForm, phone: e.target.value })}
                placeholder={isZh ? '如：138xxxx8888' : 'e.g. 138xxxx8888'}
                autoComplete="tel"
                error={!isEditMode ? fieldError('phone', activeForm.phone) : undefined}
              />
              <IconInputField
                id={`${idPrefix}-email`}
                label={isZh ? '电子邮箱' : 'Email'}
                icon={Mail}
                type="email"
                value={activeForm.email}
                onChange={(e) => setActiveForm({ ...activeForm, email: e.target.value })}
                placeholder={isZh ? '如：han.meimei@example.com' : 'e.g. han.meimei@example.com'}
                autoComplete="email"
                error={!isEditMode ? fieldError('email', activeForm.email) : undefined}
              />
            </div>
            {isEditMode && editingUser && editingUser.role !== ADMINISTRATOR_ROLE && (
              <UserAssetScopeEditor userId={editingUser.id} isZh={isZh} />
            )}
          </div>
        </CrudModal>
        <CrudModal
          open={Boolean(resetTarget)}
          onClose={() => { setResetTarget(null); setResetPassword(''); setResetAttempted(false); setShowResetPwd(false); }}
          title={isZh ? `重置 ${resetTarget?.username || ''} 的密码` : `Reset password for ${resetTarget?.username || ''}`}
          language={language}
          size="sm"
          cancelLabel={t('cancel')}
          submitLabel={isZh ? '确认重置' : 'Reset'}
          onSubmit={submitResetPassword}
        >
          <div className="space-y-2">
            <p className="text-xs text-black/55">
              {isZh ? '重置后将立即踢掉该用户的全部在线会话，并写入高危审计日志。' : 'All active sessions for this user will be revoked and audited.'}
            </p>
            <PasswordInputField
              visible={showResetPwd}
              onVisibilityChange={setShowResetPwd}
              showPasswordLabel={isZh ? '显示密码' : 'Show password'}
              hidePasswordLabel={isZh ? '隐藏密码' : 'Hide password'}
              title={isZh ? '新密码' : 'New Password'}
              value={resetPassword}
              onChange={(e) => setResetPassword(e.target.value)}
              className={inputClass(resetAttempted || resetPassword ? fieldError('password', resetPassword) : undefined)}
              placeholder="••••••••"
            />
            {(resetAttempted || resetPassword) && fieldError('password', resetPassword) && (
              <p className="text-[10px] text-red-500">{fieldError('password', resetPassword)}</p>
            )}
          </div>
        </CrudModal>
        <CrudModal
          open={Boolean(deleteTarget)}
          onClose={() => setDeleteTarget(null)}
          title={isZh ? `删除用户 ${deleteTarget?.username || ''}` : `Delete user ${deleteTarget?.username || ''}`}
          language={language}
          size="sm"
          cancelLabel={t('cancel')}
          submitLabel={isZh ? '确认删除' : 'Delete'}
          onSubmit={submitDeleteUser}
        >
          <p className="text-sm text-black/70">
            {isZh
              ? '仅允许删除无业务及审计操作历史的账号；若删除被拒绝，请改用“停用”以保留审计可追溯性。'
              : 'Only accounts without business or audit history can be deleted. Disable accounts with history instead.'}
          </p>
        </CrudModal>
      </div>
    </div>
  );
};

export default UsersTab;

