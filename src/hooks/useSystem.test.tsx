import { afterEach, describe, expect, it, vi } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';
import { resetSystemInfoCache, useSystem } from './useSystem';

describe('useSystem feature gating', () => {
  afterEach(() => {
    resetSystemInfoCache();
    vi.restoreAllMocks();
  });

  const mockSystemInfoResponse = (modules: string[], edition = 'Enterprise') => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true,
      json: async () => ({
        version: '1.10.0',
        edition,
        build_date: '2026-12-22',
        project_name: 'Nexora',
        system_name: 'Nexora',
        license: {
          valid: edition !== 'Basic',
          tier: edition === 'Basic' ? 'free' : 'commercial',
          degraded_to_free: edition === 'Basic',
          effective_state: edition === 'Basic' ? 'degraded_free' : 'active',
          customer_id: 'test',
          edition,
          expiration_date: null,
          current_version: '1.10.0',
          modules,
        },
      }),
    } as Response);
  };

  it('enables assets, compliance, user_management, and audit_logs under Enterprise license', async () => {
    mockSystemInfoResponse([
      'ai',
      'automation',
      'cmdb',
      'config_basic',
      'dcim',
      'enterprise',
      'ipam',
      'monitoring',
      'pam',
      'terminal_basic',
      'topology',
    ]);

    const { result } = renderHook(() => useSystem());
    await waitFor(() => expect(result.current.loading).toBe(false));

    expect(result.current.isFeatureEnabled('assets')).toBe(true);
    expect(result.current.isFeatureEnabled('compliance')).toBe(true);
    expect(result.current.isFeatureEnabled('user_management')).toBe(true);
    expect(result.current.isFeatureEnabled('audit_logs')).toBe(true);
    expect(result.current.isFeatureEnabled('monitoring_advanced')).toBe(true);
  });

  it('keeps assets enabled under Basic free tier (cmdb base module) while locking paid compliance', async () => {
    mockSystemInfoResponse(['cmdb', 'monitoring', 'config_basic', 'terminal_basic'], 'Basic');

    const { result } = renderHook(() => useSystem());
    await waitFor(() => expect(result.current.loading).toBe(false));

    expect(result.current.isFeatureEnabled('assets')).toBe(true);
    expect(result.current.isFeatureEnabled('user_management')).toBe(true);
    expect(result.current.isFeatureEnabled('audit_logs')).toBe(true);
    expect(result.current.isFeatureEnabled('compliance')).toBe(false);
    expect(result.current.isFeatureEnabled('monitoring_advanced')).toBe(false);
  });
});
