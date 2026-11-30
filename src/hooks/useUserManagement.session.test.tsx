import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { User } from '../types';
import { useUserManagement } from './useUserManagement';

const makeUserManagement = (initialProps: {
  sessionIdentity: string;
  currentUser: { id?: string; username?: string; role?: string };
}) => renderHook(
  ({ sessionIdentity, currentUser }) => useUserManagement({
    sessionIdentity,
    currentUser,
    setCurrentUser: vi.fn(),
    language: 'en',
    showToast: vi.fn(),
  }),
  { initialProps },
);

describe('useUserManagement session isolation', () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    localStorage.clear();
  });

  it('clears account lists and drafts on logout and the next account session', () => {
    const { result, rerender } = makeUserManagement({
      sessionIdentity: 'admin-id:admin-session',
      currentUser: { id: 'admin-id', username: 'admin', role: 'Administrator' },
    });
    const cachedAdmin = { id: 'admin-id', username: 'admin' } as User;

    act(() => {
      result.current.setUsers([cachedAdmin]);
      result.current.setShowAddUserModal(true);
      result.current.setShowEditUserModal(true);
      result.current.setShowNewUserPwd(true);
      result.current.setShowEditUserPwd(true);
      result.current.setEditingUser(cachedAdmin);
      result.current.setNewUserForm({ ...result.current.createEmptyUserForm(), username: 'stale-draft' });
      result.current.setEditUserForm({ ...result.current.createEmptyUserForm(), password: 'stale-password' });
    });

    rerender({
      sessionIdentity: '',
      currentUser: { id: 'admin-id', username: 'admin', role: 'Administrator' },
    });

    expect(result.current.users).toEqual([]);
    expect(result.current.showAddUserModal).toBe(false);
    expect(result.current.showEditUserModal).toBe(false);
    expect(result.current.showNewUserPwd).toBe(false);
    expect(result.current.showEditUserPwd).toBe(false);
    expect(result.current.editingUser).toBeNull();
    expect(result.current.newUserForm.username).toBe('');
    expect(result.current.editUserForm.password).toBe('');

    rerender({
      sessionIdentity: 'viewer-id:viewer-session',
      currentUser: { id: 'viewer-id', username: 'viewer', role: 'Viewer' },
    });

    expect(result.current.users).toEqual([]);
    expect(result.current.newUserForm.username).toBe('');
    expect(result.current.editUserForm.password).toBe('');
  });

  it('ignores a create response from the previous session', async () => {
    const setCurrentUser = vi.fn();
    const showToast = vi.fn();
    const initialProps = {
      sessionIdentity: 'admin-id:admin-session',
      currentUser: { id: 'admin-id', username: 'admin', role: 'Administrator' },
    };
    let resolveFetch: ((response: Response) => void) | undefined;
    vi.stubGlobal('fetch', vi.fn(() => new Promise((resolve) => {
      resolveFetch = resolve as (response: Response) => void;
    })));
    const { result, rerender } = renderHook(
      ({ sessionIdentity, currentUser }) => useUserManagement({
        sessionIdentity,
        currentUser,
        setCurrentUser,
        language: 'en',
        showToast,
      }),
      { initialProps },
    );

    act(() => {
      result.current.setNewUserForm({
        ...result.current.createEmptyUserForm(),
        username: 'new-user',
        password: 'Strong-Test!257',
        display_name: 'New User',
        phone: '+1 555 010 3434',
        email: 'new-user@example.test',
      });
    });
    let createPromise: Promise<void> = Promise.resolve();
    act(() => {
      createPromise = result.current.handleAddUser();
    });
    await waitFor(() => expect(fetch).toHaveBeenCalledOnce());

    rerender({ sessionIdentity: '', currentUser: initialProps.currentUser });
    await act(async () => {
      resolveFetch?.({
        status: 201,
        ok: true,
        json: async () => ({ id: 'created-user', username: 'new-user' }),
      } as Response);
      await createPromise;
    });

    expect(result.current.users).toEqual([]);
    expect(result.current.showAddUserModal).toBe(false);
    expect(showToast).not.toHaveBeenCalled();
  });

  it('does not merge a previous administrator edit into the next account', async () => {
    const setCurrentUser = vi.fn();
    const showToast = vi.fn();
    const admin = { id: 'admin-id', username: 'admin', role: 'Administrator' };
    const initialProps = { sessionIdentity: 'admin-id:admin-session', currentUser: admin };
    let resolveFetch: ((response: Response) => void) | undefined;
    vi.stubGlobal('fetch', vi.fn(() => new Promise((resolve) => {
      resolveFetch = resolve as (response: Response) => void;
    })));
    const { result, rerender } = renderHook(
      ({ sessionIdentity, currentUser }) => useUserManagement({
        sessionIdentity,
        currentUser,
        setCurrentUser,
        language: 'en',
        showToast,
      }),
      { initialProps },
    );

    act(() => {
      result.current.setUsers([admin as User]);
      result.current.setEditingUser(admin as User);
      result.current.setShowEditUserModal(true);
      result.current.setEditUserForm({
        ...result.current.createEmptyUserForm(),
        username: 'admin-updated',
      });
    });
    let editPromise: Promise<void> = Promise.resolve();
    act(() => {
      editPromise = result.current.handleEditUser();
    });
    await waitFor(() => expect(fetch).toHaveBeenCalledOnce());

    rerender({ sessionIdentity: 'viewer-id:viewer-session', currentUser: { id: 'viewer-id', username: 'viewer', role: 'Viewer' } });
    await act(async () => {
      resolveFetch?.({
        status: 200,
        ok: true,
        json: async () => ({ id: 'admin-id', username: 'admin', role: 'Administrator' }),
      } as Response);
      await editPromise;
    });

    expect(result.current.users).toEqual([]);
    expect(result.current.showEditUserModal).toBe(false);
    expect(setCurrentUser).not.toHaveBeenCalled();
    expect(showToast).not.toHaveBeenCalled();
  });
});
