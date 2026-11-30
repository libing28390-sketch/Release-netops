import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { User } from '../types';
import { useAdminUsers } from './useAdminUsers';

const adminProps = (overrides: Partial<Parameters<typeof useAdminUsers>[0]> = {}) => ({
  isAuthenticated: true,
  role: 'Administrator',
  token: 'admin-token',
  needsUsersList: true,
  setUsers: vi.fn(),
  ...overrides,
});

describe('useAdminUsers session isolation', () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    localStorage.clear();
  });

  it('ignores a delayed 401 after the session token changes', async () => {
    localStorage.setItem('netops_token', 'admin-token');
    let rejectJson: ((error: Error) => void) | undefined;
    let requestSignal: AbortSignal | undefined;
    const json = vi.fn(() => new Promise((_resolve, reject) => {
      rejectJson = reject;
    }));
    vi.stubGlobal('fetch', vi.fn((_url: string, init: RequestInit) => {
      requestSignal = init.signal as AbortSignal;
      return Promise.resolve({ status: 401, ok: false, json } as unknown as Response);
    }));
    const authExpired = vi.fn();
    window.addEventListener('netops:auth-expired', authExpired);
    const setUsers = vi.fn();
    const props = adminProps({ setUsers });
    const { rerender } = renderHook((hookProps) => useAdminUsers(hookProps), { initialProps: props });

    await waitFor(() => expect(json).toHaveBeenCalledOnce());
    localStorage.setItem('netops_token', 'viewer-token');
    rerender({ ...props, role: 'Viewer', token: 'viewer-token', needsUsersList: false });
    await act(async () => {
      await Promise.resolve();
      rejectJson?.(new DOMException('The operation was aborted.', 'AbortError'));
      await Promise.resolve();
    });

    expect(requestSignal?.aborted).toBe(true);
    expect(localStorage.getItem('netops_token')).toBe('viewer-token');
    expect(authExpired).not.toHaveBeenCalled();
    expect(setUsers).toHaveBeenCalledOnce();
    expect(setUsers).toHaveBeenCalledWith([]);
    window.removeEventListener('netops:auth-expired', authExpired);
  });

  it('retries the user list after leaving the page cancels an unfinished request', async () => {
    localStorage.setItem('netops_token', 'admin-token');
    const signals: AbortSignal[] = [];
    const resolvers: Array<(response: Response) => void> = [];
    vi.stubGlobal('fetch', vi.fn((_url: string, init: RequestInit) => new Promise((resolve) => {
      signals.push(init.signal as AbortSignal);
      resolvers.push(resolve as (response: Response) => void);
    })));
    const setUsers = vi.fn();
    const props = adminProps({ setUsers });
    const { rerender } = renderHook((hookProps) => useAdminUsers(hookProps), { initialProps: props });
    await waitFor(() => expect(signals).toHaveLength(1));

    rerender({ ...props, needsUsersList: false });
    expect(signals[0].aborted).toBe(true);
    rerender(props);
    await waitFor(() => expect(signals).toHaveLength(2));
    const users = [{ id: 'viewer-1', username: 'viewer' }] as User[];
    await act(async () => {
      resolvers[1]({ status: 200, ok: true, json: async () => users } as Response);
      await Promise.resolve();
    });

    await waitFor(() => expect(setUsers).toHaveBeenCalledWith(users));
  });
});
