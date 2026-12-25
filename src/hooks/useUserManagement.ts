import { useState, useCallback, useLayoutEffect, useRef } from 'react';

import type { User } from '../types';
import { validateNewUserForm } from '../utils/userValidation';

interface UseUserManagementProps {
  currentUser: { id?: string; username?: string; role?: string; avatar_url?: string };
  sessionIdentity: string;
  setCurrentUser: React.Dispatch<React.SetStateAction<any>>;
  language: string;
  showToast: (msg: string, type: string) => void;
}

const createEmptyUserForm = () => ({
  username: '', password: '', role: 'Operator', role_profile: '', group_name: '', change_groups: [] as string[],
  ai_copilot_enabled: false,
  display_name: '\u5f20\u4e09', phone: '', email: '',
});

export const useUserManagement = ({ currentUser, sessionIdentity, setCurrentUser, language, showToast }: UseUserManagementProps) => {
  const [users, setUsers] = useState<User[]>([]);
  const [showAddUserModal, setShowAddUserModal] = useState(false);
  const [showEditUserModal, setShowEditUserModal] = useState(false);
  const [showNewUserPwd, setShowNewUserPwd] = useState(false);
  const [showEditUserPwd, setShowEditUserPwd] = useState(false);
  const [editingUser, setEditingUser] = useState<User | null>(null);
  const [editUserForm, setEditUserForm] = useState(createEmptyUserForm);
  const [newUserForm, setNewUserForm] = useState(createEmptyUserForm);
  const sessionIdentityRef = useRef(sessionIdentity);
  useLayoutEffect(() => {
    if (sessionIdentityRef.current === sessionIdentity) return;
    sessionIdentityRef.current = sessionIdentity;
    setUsers([]);
    setShowAddUserModal(false);
    setShowEditUserModal(false);
    setShowNewUserPwd(false);
    setShowEditUserPwd(false);
    setEditingUser(null);
    setEditUserForm(createEmptyUserForm());
    setNewUserForm(createEmptyUserForm());
  }, [sessionIdentity]);
  const handleAddUser = useCallback(async () => {
    const validationErrors = validateNewUserForm({
      username: newUserForm.username,
      password: newUserForm.password,
      display_name: newUserForm.display_name,
      phone: newUserForm.phone,
      email: newUserForm.email,
      group_name: newUserForm.group_name,
      role: newUserForm.role,
    }, language === 'zh');
    const firstValidationError = Object.values(validationErrors)[0];
    if (firstValidationError) {
      showToast(firstValidationError, 'error');
      return;
    }
    if (!newUserForm.username.trim() || !newUserForm.password.trim()) {
      showToast(language === 'zh' ? '请填写用户名和密码' : 'Username and password are required', 'error');
      return;
    }
    const requestSessionIdentity = sessionIdentityRef.current;
    try {
      const token = localStorage.getItem('netops_token');
      const response = await fetch('/api/users', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
        body: JSON.stringify({ ...newUserForm, actor_username: currentUser.username || 'admin', actor_role: currentUser.role || 'Administrator', }),
      });
      const data = await response.json().catch(() => ({}));
      if (sessionIdentityRef.current !== requestSessionIdentity) return;
      if (!response.ok) throw new Error(data.detail || response.statusText);
      setUsers((prev) => [...prev, data]);
      setShowAddUserModal(false);
      setNewUserForm(createEmptyUserForm());
      setShowNewUserPwd(false);
      showToast(language === 'zh' ? '用户已创建' : 'User created', 'success');
    } catch (error) {
      if (sessionIdentityRef.current !== requestSessionIdentity) return;
      const message = error instanceof Error ? error.message : 'Unknown error';
      showToast(language === 'zh' ? `创建用户失败: ${message}` : `Failed to create user: ${message}`, 'error');
    }
  }, [newUserForm, currentUser, language, showToast]);
  const handleEditUser = useCallback(async () => {
    if (!editingUser) return;
    if (!editUserForm.username.trim()) {
      showToast(language === 'zh' ? '请输入用户名' : 'Username is required', 'error');
      return;
    }
    const requestSessionIdentity = sessionIdentityRef.current;
    try {
      const token = localStorage.getItem('netops_token');
      const response = await fetch(`/api/users/${editingUser.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
        body: JSON.stringify({
          username: editUserForm.username.trim(),
          password: editUserForm.password,
          role: editUserForm.role,
          role_profile: editUserForm.role_profile,
          ai_copilot_enabled: editUserForm.ai_copilot_enabled,
          group_name: editUserForm.group_name,
          change_groups: editUserForm.change_groups,
          display_name: editUserForm.display_name,
          phone: editUserForm.phone,
          email: editUserForm.email,
          actor_username: currentUser.username || 'admin',
          actor_role: currentUser.role || 'Administrator',
        }),
      });
      const data = await response.json().catch(() => ({}));
      if (sessionIdentityRef.current !== requestSessionIdentity) return;
      if (!response.ok) throw new Error(data.detail || response.statusText);
      setUsers((prev) => prev.map((user) => (String(user.id) === String(editingUser.id) ? { ...user, ...data } : user)));
      if (String(currentUser.id) === String(editingUser.id)) {
        setCurrentUser((prev: any) => ({ ...prev, ...data }));
      }
      setShowEditUserModal(false);
      setEditingUser(null);
      setEditUserForm(createEmptyUserForm());
      setShowEditUserPwd(false);
      showToast(language === 'zh' ? '用户已更新' : 'User updated', 'success');
    } catch (error) {
      if (sessionIdentityRef.current !== requestSessionIdentity) return;
      const message = error instanceof Error ? error.message : 'Unknown error';
      showToast(language === 'zh' ? `更新用户失败: ${message}` : `Failed to update user: ${message}`, 'error');
    }
  }, [editingUser, editUserForm, currentUser, setCurrentUser, language, showToast]);
  const handleToggleUserStatus = useCallback(async (user: User, nextStatus: 'active' | 'disabled'): Promise<boolean> => {
    const requestSessionIdentity = sessionIdentityRef.current;
    try {
      const token = localStorage.getItem('netops_token');
      const response = await fetch(`/api/users/${encodeURIComponent(user.id)}/status`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
        body: JSON.stringify({ status: nextStatus }),
      });
      const data = await response.json().catch(() => ({}));
      if (sessionIdentityRef.current !== requestSessionIdentity) return false;
      if (!response.ok) throw new Error(data.detail || response.statusText);
      setUsers((prev) => prev.map((item) => (String(item.id) === String(user.id) ? { ...item, ...data } : item)));
      showToast(
        nextStatus === 'disabled'
          ? (language === 'zh' ? `已停用用户 ${user.username}` : `Disabled user ${user.username}`)
          : (language === 'zh' ? `已启用用户 ${user.username}` : `Enabled user ${user.username}`),
        'success',
      );
      return true;
    } catch (error) {
      if (sessionIdentityRef.current !== requestSessionIdentity) return false;
      const message = error instanceof Error ? error.message : 'Unknown error';
      showToast(language === 'zh' ? `更新用户状态失败: ${message}` : `Failed to update status: ${message}`, 'error');
      return false;
    }
  }, [language, showToast]);
  const handleResetUserPassword = useCallback(async (user: User, newPassword: string): Promise<boolean> => {
    const requestSessionIdentity = sessionIdentityRef.current;
    try {
      const token = localStorage.getItem('netops_token');
      const response = await fetch(`/api/users/${encodeURIComponent(user.id)}/reset-password`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
        body: JSON.stringify({ new_password: newPassword }),
      });
      const data = await response.json().catch(() => ({}));
      if (sessionIdentityRef.current !== requestSessionIdentity) return false;
      if (!response.ok) throw new Error(data.detail || response.statusText);
      showToast(language === 'zh' ? `已重置 ${user.username} 的密码并强制下线` : `Reset password for ${user.username}`, 'success');
      return true;
    } catch (error) {
      if (sessionIdentityRef.current !== requestSessionIdentity) return false;
      const message = error instanceof Error ? error.message : 'Unknown error';
      showToast(language === 'zh' ? `重置密码失败: ${message}` : `Failed to reset password: ${message}`, 'error');
      return false;
    }
  }, [language, showToast]);
  const handleDeleteUser = useCallback(async (user: User): Promise<boolean> => {
    const requestSessionIdentity = sessionIdentityRef.current;
    try {
      const token = localStorage.getItem('netops_token');
      const response = await fetch(`/api/users/${encodeURIComponent(user.id)}`, {
        method: 'DELETE',
        headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      });
      const data = await response.json().catch(() => ({}));
      if (sessionIdentityRef.current !== requestSessionIdentity) return false;
      if (!response.ok) throw new Error(data.detail || response.statusText);
      setUsers((prev) => prev.filter((item) => String(item.id) !== String(user.id)));
      showToast(language === 'zh' ? `已删除用户 ${user.username}` : `Deleted user ${user.username}`, 'success');
      return true;
    } catch (error) {
      if (sessionIdentityRef.current !== requestSessionIdentity) return false;
      const message = error instanceof Error ? error.message : 'Unknown error';
      showToast(language === 'zh' ? `删除用户失败: ${message}` : `Failed to delete user: ${message}`, 'error');
      return false;
    }
  }, [language, showToast]);
  return {
    users, setUsers,
    showAddUserModal, setShowAddUserModal,
    showEditUserModal, setShowEditUserModal,
    showNewUserPwd, setShowNewUserPwd,
    showEditUserPwd, setShowEditUserPwd,
    editingUser, setEditingUser,
    editUserForm, setEditUserForm,
    newUserForm, setNewUserForm,
    createEmptyUserForm,
    handleAddUser,
    handleEditUser,
    handleToggleUserStatus,
    handleResetUserPassword,
    handleDeleteUser,
  };
};

