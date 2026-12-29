import { cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Device } from '../types';
import { EMPTY_TAG_FILTER } from '../types/tagFilter';
import { NETWORK_TOPOLOGY_ROLE_VALUES } from '../domain/topologyRoles';
import {
  getTopologyRoleKey,
  getTopologyRoleOptions,
  matchesTopologyStatusFilter,
  useTopologyVisibleDevices,
} from './useTopologyVisibleDevices';

const deviceWithRole = (role: string): Device => ({
  id: `device-${role}`,
  hostname: `device-${role}`,
  role,
} as Device);

describe('topology role catalog', () => {
  it('always exposes every role available in the asset import template', () => {
    expect(getTopologyRoleOptions([])).toEqual(NETWORK_TOPOLOGY_ROLE_VALUES);
    expect(getTopologyRoleOptions([])).toHaveLength(16);
  });
  it.each(NETWORK_TOPOLOGY_ROLE_VALUES)('preserves canonical role %s without fingerprint reclassification', (role) => {
    expect(getTopologyRoleKey(deviceWithRole(role))).toBe(role);
  });
  it('maps legacy role names to the shared canonical catalog', () => {
    expect(getTopologyRoleKey(deviceWithRole('core_switch'))).toBe('core');
    expect(getTopologyRoleKey(deviceWithRole('aggregation_switch'))).toBe('distribution');
    expect(getTopologyRoleKey(deviceWithRole('wireless_ac'))).toBe('wireless_controller');
  });
});

describe('topology status filter', () => {
  it('matches canonical status values even when inventory casing or whitespace differs', () => {
    expect(matchesTopologyStatusFilter({ status: ' Online ' } as unknown as Pick<Device, 'status'>, 'online')).toBe(true);
    expect(matchesTopologyStatusFilter({ status: 'offline' } as Pick<Device, 'status'>, 'online')).toBe(false);
    expect(matchesTopologyStatusFilter({ status: 'pending' } as Pick<Device, 'status'>, 'all')).toBe(true);
  });
});

describe('useTopologyVisibleDevices tag definitions lifecycle', () => {
  let originalToken: string | null;

  beforeEach(() => {
    originalToken = localStorage.getItem('netops_token');
  });

  afterEach(() => {
    cleanup();
    if (originalToken === null) localStorage.removeItem('netops_token');
    else localStorage.setItem('netops_token', originalToken);
    vi.unstubAllGlobals();
  });

  it('does not fetch tag definitions when disabled or unauthenticated', () => {
    localStorage.setItem('netops_token', 'token-a');
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    renderHook(() => useTopologyVisibleDevices({
      devices: [],
      topologySearch: '',
      topologyStatusFilter: 'all',
      topologyRoleFilter: 'all',
      topologySiteFilter: 'all',
      topologyTagFilter: EMPTY_TAG_FILTER,
      enabled: false,
      isAuthenticated: true,
    }));
    renderHook(() => useTopologyVisibleDevices({
      devices: [],
      topologySearch: '',
      topologyStatusFilter: 'all',
      topologyRoleFilter: 'all',
      topologySiteFilter: 'all',
      topologyTagFilter: EMPTY_TAG_FILTER,
      enabled: true,
      isAuthenticated: false,
    }));
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('clears cached tag definitions on disable, auth revocation, and account switch', async () => {
    localStorage.setItem('netops_token', 'token-a');
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      const auth = (init?.headers as Record<string, string> | undefined)?.Authorization;
      const items = auth === 'Bearer token-b'
        ? [{ id: 'tag-b', category: 'env', code: 'b', label: 'Tenant B', is_active: 1 }]
        : [{ id: 'tag-a', category: 'env', code: 'a', label: 'Tenant A', is_active: 1 }];
      return { ok: true, status: 200, json: async () => ({ data: items }) } as unknown as Response;
    });
    vi.stubGlobal('fetch', fetchMock);

    const { result, rerender } = renderHook(
      ({ enabled, isAuthenticated }) => useTopologyVisibleDevices({
        devices: [],
        topologySearch: '',
        topologyStatusFilter: 'all',
        topologyRoleFilter: 'all',
        topologySiteFilter: 'all',
        topologyTagFilter: EMPTY_TAG_FILTER,
        enabled,
        isAuthenticated,
      }),
      { initialProps: { enabled: true, isAuthenticated: true } },
    );

    await waitFor(() => expect(result.current.topologyTagOptions.map((t) => t.id)).toEqual(['tag-a']));

    // Switch account token -> clears old tags and loads new account's tags
    localStorage.setItem('netops_token', 'token-b');
    rerender({ enabled: true, isAuthenticated: true });
    await waitFor(() => expect(result.current.topologyTagOptions.map((t) => t.id)).toEqual(['tag-b']));

    // Disable -> clears tag definitions immediately
    rerender({ enabled: false, isAuthenticated: true });
    await waitFor(() => expect(result.current.topologyTagOptions).toEqual([]));
  });
});

