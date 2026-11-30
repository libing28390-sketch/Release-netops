import { useEffect, useRef } from 'react';
import type { Dispatch, SetStateAction } from 'react';

import type { User } from '../types';

interface UseAdminUsersProps {
  isAuthenticated: boolean;
  role?: string;
  token: string | null;
  needsUsersList: boolean;
  setUsers: Dispatch<SetStateAction<User[]>>;
}

export const useAdminUsers = ({
  isAuthenticated,
  role,
  token,
  needsUsersList,
  setUsers,
}: UseAdminUsersProps) => {
  const usersLoadedForTokenRef = useRef('');

  useEffect(() => {
    if (!isAuthenticated || role !== 'Administrator' || !token) {
      usersLoadedForTokenRef.current = '';
      setUsers([]);
      return;
    }
    if (!needsUsersList || usersLoadedForTokenRef.current === token) return;

    usersLoadedForTokenRef.current = token;
    const controller = new AbortController();
    let active = true;
    let settled = false;

    fetch('/api/users', {
      headers: { Authorization: `Bearer ${token}` },
      signal: controller.signal,
    })
      .then(async (response) => {
        if (!active || localStorage.getItem('netops_token') !== token) return null;
        const data = await response.json().catch(() => ({}));
        if (!active || localStorage.getItem('netops_token') !== token) return null;
        if (response.status === 401) {
          usersLoadedForTokenRef.current = '';
          window.dispatchEvent(new Event('netops:auth-expired'));
          return null;
        }
        if (!response.ok) {
          usersLoadedForTokenRef.current = '';
          return null;
        }
        return data;
      })
      .then((data) => {
        if (active && localStorage.getItem('netops_token') === token && Array.isArray(data)) {
          setUsers(data);
        }
      })
      .catch(() => {
        if (active) usersLoadedForTokenRef.current = '';
      })
      .finally(() => {
        settled = true;
      });

    return () => {
      active = false;
      controller.abort();
      if (!settled && usersLoadedForTokenRef.current === token) {
        usersLoadedForTokenRef.current = '';
      }
    };
  }, [isAuthenticated, role, token, needsUsersList, setUsers]);
};
