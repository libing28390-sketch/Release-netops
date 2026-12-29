import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Device } from '../types';
import { resolveRouteModule } from './licenseModules';
import {
  clearAllTopologyReturnContexts,
  consumeTopologyReturnContext,
  isUnmanagedTopologyDevice,
  peekTopologyReturnContext,
  resolveTopologyQuickOpsActions,
  saveTopologyReturnContext,
  TOPOLOGY_QUICK_OPS_ACTIONS,
  validateTopologyReturnSelection,
} from './topologyQuickOps';

const makeDevice = (overrides: Partial<Device> = {}): Device => ({
  id: 'dev-core-01',
  hostname: 'CORE-SW-01',
  ip_address: '10.10.0.1',
  platform: 'huawei_vrp',
  status: 'online',
  compliance: 'compliant',
  sn: 'SN-001',
  model: 'CE6881',
  version: 'V200R021',
  role: 'core',
  site: 'site-a',
  site_id: 'site-a',
  uptime: '10 days',
  connection_method: 'ssh',
  config_history: [],
  // Populate sensitive fields to prove they are NEVER serialized into targets or storage.
  username: 'netadmin',
  password: 'SuperSecretPassword!123',
  enable_password: 'EnableSecret!456',
  normal_password: 'NormalSecret!789',
  admin_password: 'AdminSecret!000',
  snmp_community: 'private-community-secret',
  vault_path: 'secret/data/devices/core-01',
  ...overrides,
});

const hasModules = (mods: string[]) => {
  const set = new Set(mods);
  return (mod: string) => set.has(mod);
};

afterEach(() => {
  clearAllTopologyReturnContexts();
  window.sessionStorage.clear();
  vi.restoreAllMocks();
});

describe('topologyQuickOps action registry & authorization matrix', () => {
  it('aligns every action targetModule with src/domain/licenseModules.ts resolveRouteModule and forbids auto-execution', () => {
    const dev = makeDevice();
    for (const action of TOPOLOGY_QUICK_OPS_ACTIONS) {
      expect(resolveRouteModule(action.routePath)).toBe(action.targetModule);
      const target = action.buildTarget(dev);
      expect(target.autoExecute).toBe(false);
      expect(target.deviceId).toBe(dev.id);
      expect(target.path).toContain(`device_id=${encodeURIComponent(dev.id)}`);
      expect(target.path).not.toMatch(/auto=|command=|exec=/i);

      const serialized = JSON.stringify(target);
      expect(serialized).not.toContain('SuperSecretPassword!123');
      expect(serialized).not.toContain('EnableSecret!456');
      expect(serialized).not.toContain('NormalSecret!789');
      expect(serialized).not.toContain('AdminSecret!000');
      expect(serialized).not.toContain('private-community-secret');
      expect(serialized).not.toContain('secret/data/devices/core-01');
      expect(serialized).not.toContain('netadmin');
    }
  });

  it('under cmdb + topology standalone license, exposes ONLY asset_details, interfaces, and neighbors regardless of role', () => {
    const dev = makeDevice();
    const standalone = hasModules(['cmdb', 'topology']);

    for (const role of ['Viewer', 'Operator', 'Administrator'] as const) {
      const result = resolveTopologyQuickOpsActions({
        device: dev,
        userRole: role,
        hasModule: standalone,
        allowedDeviceIds: [dev.id],
      });
      expect(result.actions.map((a) => a.id)).toEqual([
        'asset_details',
        'interfaces',
        'neighbors',
      ]);
      expect(result.actions.every((a) => a.sideEffect === 'readonly')).toBe(true);
    }
  });

  it('enables each optional module independently and gates controlled entries by role (Viewer vs Operator vs Administrator)', () => {
    const dev = makeDevice();
    const allModules = hasModules([
      'cmdb',
      'topology',
      'monitoring',
      'terminal_basic',
      'config_basic',
      'automation',
    ]);

    // Viewer gets ONLY readonly actions even when all modules are licensed.
    const viewerRes = resolveTopologyQuickOpsActions({
      device: dev,
      userRole: 'Viewer',
      hasModule: allModules,
      allowedDeviceIds: [dev.id],
    });
    expect(viewerRes.actions.map((a) => a.id)).toEqual([
      'asset_details',
      'interfaces',
      'neighbors',
      'monitoring',
      'alerts',
    ]);
    expect(viewerRes.actions.every((a) => a.sideEffect === 'readonly')).toBe(true);

    // Operator unlocks controlled entrypoints for licensed modules.
    const operatorRes = resolveTopologyQuickOpsActions({
      device: dev,
      userRole: 'Operator',
      hasModule: allModules,
      allowedDeviceIds: [dev.id],
    });
    expect(operatorRes.actions.map((a) => a.id)).toEqual([
      'asset_details',
      'interfaces',
      'neighbors',
      'monitoring',
      'alerts',
      'ssh_terminal',
      'configuration',
      'config_backup',
      'diagnostics',
    ]);

    // Administrator has full access equal to or above Operator.
    const adminRes = resolveTopologyQuickOpsActions({
      device: dev,
      userRole: 'Administrator',
      hasModule: allModules,
      allowedDeviceIds: [dev.id],
    });
    expect(adminRes.actions.map((a) => a.id)).toEqual(operatorRes.actions.map((a) => a.id));

    // Per-module incremental enablement checks:
    expect(
      resolveTopologyQuickOpsActions({
        device: dev,
        userRole: 'Operator',
        hasModule: hasModules(['cmdb', 'topology', 'monitoring']),
        allowedDeviceIds: [dev.id],
      }).actions.map((a) => a.id),
    ).toEqual(['asset_details', 'interfaces', 'neighbors', 'monitoring', 'alerts', 'diagnostics']);

    expect(
      resolveTopologyQuickOpsActions({
        device: dev,
        userRole: 'Operator',
        hasModule: hasModules(['cmdb', 'topology', 'terminal_basic']),
        allowedDeviceIds: [dev.id],
      }).actions.map((a) => a.id),
    ).toEqual(['asset_details', 'interfaces', 'neighbors', 'ssh_terminal']);

    expect(
      resolveTopologyQuickOpsActions({
        device: dev,
        userRole: 'Operator',
        hasModule: hasModules(['cmdb', 'topology', 'config_basic']),
        allowedDeviceIds: [dev.id],
      }).actions.map((a) => a.id),
    ).toEqual(['asset_details', 'interfaces', 'neighbors', 'config_backup']);

    expect(
      resolveTopologyQuickOpsActions({
        device: dev,
        userRole: 'Operator',
        hasModule: hasModules(['cmdb', 'topology', 'automation']),
        allowedDeviceIds: [dev.id],
      }).actions.map((a) => a.id),
    ).toEqual(['asset_details', 'interfaces', 'neighbors', 'configuration']);
  });

  it('fails closed on unknown/missing role and partial allowedDeviceIds scope', () => {
    const dev1 = makeDevice({ id: 'dev-1' });
    const dev2 = makeDevice({ id: 'dev-2' });
    const allModules = hasModules(['cmdb', 'topology', 'monitoring', 'terminal_basic', 'config_basic', 'automation']);

    const noRole = resolveTopologyQuickOpsActions({
      device: dev1,
      userRole: '',
      hasModule: allModules,
      allowedDeviceIds: ['dev-1'],
    });
    expect(noRole.actions).toEqual([]);
    expect(noRole.unauthorizedRole).toBe(true);

    const outOfScope = resolveTopologyQuickOpsActions({
      device: dev2,
      userRole: 'Administrator',
      hasModule: allModules,
      allowedDeviceIds: new Set(['dev-1']),
    });
    expect(outOfScope.actions).toEqual([]);
    expect(outOfScope.outOfScope).toBe(true);

    const emptyScope = resolveTopologyQuickOpsActions({
      device: dev1,
      userRole: 'Administrator',
      hasModule: allModules,
      allowedDeviceIds: [],
    });
    expect(emptyScope.actions).toEqual([]);
    expect(emptyScope.outOfScope).toBe(true);
  });

  it('never offers managed-device actions for unmanaged neighbors (is_unmanaged flag or unmanaged:: prefix)', () => {
    const allModules = hasModules(['cmdb', 'topology', 'monitoring', 'terminal_basic', 'config_basic', 'automation']);

    const byFlag = makeDevice({
      id: 'neighbor-ext-1',
      hostname: 'ISP-EDGE',
      is_unmanaged: true,
      connected_device_ids: ['dev-core-01'],
    });
    const byPrefix = makeDevice({
      id: 'unmanaged::lldp-00:11:22:33:44:55',
      hostname: 'UNKNOWN-SW',
      is_unmanaged: false,
      connected_device_ids: ['dev-core-01'],
    });

    expect(isUnmanagedTopologyDevice(byFlag)).toBe(true);
    expect(isUnmanagedTopologyDevice(byPrefix)).toBe(true);

    for (const unmanaged of [byFlag, byPrefix]) {
      const res = resolveTopologyQuickOpsActions({
        device: unmanaged,
        userRole: 'Administrator',
        hasModule: allModules,
        allowedDeviceIds: ['dev-core-01'],
      });
      expect(res.isUnmanaged).toBe(true);
      expect(res.actions.map((a) => a.id)).toEqual(['neighbors']);
      expect(res.actions[0].requiresManaged).toBe(false);
      expect(res.actions[0].sideEffect).toBe('readonly');
    }

    // Unmanaged neighbor connected only to an out-of-scope device is blocked.
    const hiddenUnmanaged = makeDevice({
      id: 'unmanaged::hidden-peer',
      is_unmanaged: true,
      connected_device_ids: ['dev-other-site'],
    });
    const blocked = resolveTopologyQuickOpsActions({
      device: hiddenUnmanaged,
      userRole: 'Administrator',
      hasModule: allModules,
      allowedDeviceIds: ['dev-core-01'],
    });
    expect(blocked.actions).toEqual([]);
    expect(blocked.outOfScope).toBe(true);
  });

  it('fires zero network requests when resolving actions', () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    const dev = makeDevice();
    resolveTopologyQuickOpsActions({
      device: dev,
      userRole: 'Viewer',
      hasModule: hasModules(['cmdb', 'topology']),
      allowedDeviceIds: [dev.id],
    });
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});

describe('topologyQuickOps return-context snapshot, restore & mid-session revocation', () => {
  it('saves, scopes by user identity, strips any injected secrets, and consumes once', () => {
    const saved = saveTopologyReturnContext(
      {
        siteFilter: 'site-a',
        searchTerm: 'CORE-SW',
        tagFilter: {
          groups: [
            {
              id: 'g1',
              operator: 'AND',
              conditions: [
                { key: 'env', operator: 'eq', value: 'prod' },
                // Sensitive tag key should be dropped.
                { key: 'snmp_community', operator: 'eq', value: 'public-secret' },
              ],
            },
          ],
        },
        viewMode: 'site',
        sitePresentation: 'grouped',
        zoomTransform: { x: 120.5, y: -40, k: 1.75 },
        selectedDeviceId: 'dev-core-01',
        selectedLinkKey: 'link-core-01::dist-01',
        sourceActionId: 'monitoring',
        // Simulate accidental extra secret property on input object.
        ...({ password: 'LeakPassword!', token: 'eyJhbGciOiJIUzI1NiJ9.secret' } as Record<string, unknown>),
      },
      'user-alice',
    );

    expect(saved.siteFilter).toBe('site-a');
    expect(saved.searchTerm).toBe('CORE-SW');
    expect(saved.tagFilter?.groups[0].conditions).toEqual([{ key: 'env', operator: 'eq', value: 'prod' }]);
    expect(saved.zoomTransform).toEqual({ x: 120.5, y: -40, k: 1.75 });
    expect(saved.selectedDeviceId).toBe('dev-core-01');
    expect(saved.selectedLinkKey).toBe('link-core-01::dist-01');

    // Verify sessionStorage contains ZERO secrets and does not expose raw user identity in keys.
    const dump = Array.from({ length: window.sessionStorage.length }, (_, idx) => {
      const k = window.sessionStorage.key(idx)!;
      return `${k}=${window.sessionStorage.getItem(k)}`;
    }).join('\n');
    expect(dump).not.toContain('LeakPassword!');
    expect(dump).not.toContain('eyJhbGciOiJIUzI1NiJ9');
    expect(dump).not.toContain('public-secret');
    expect(dump).not.toContain('user-alice');

    // Another user cannot read Alice's snapshot.
    expect(peekTopologyReturnContext('user-bob')).toBeNull();
    expect(consumeTopologyReturnContext('user-bob')).toBeNull();

    // Alice consumes snapshot once; subsequent consume returns null.
    const restored = consumeTopologyReturnContext('user-alice');
    expect(restored).toEqual(saved);
    expect(consumeTopologyReturnContext('user-alice')).toBeNull();
  });

  it('expires stale return contexts cleanly', () => {
    const now = 1_700_000_000_000;
    saveTopologyReturnContext(
      { siteFilter: 'site-a', selectedDeviceId: 'dev-1', timestamp: now - 40 * 60 * 1000 },
      'user-alice',
    );
    expect(consumeTopologyReturnContext('user-alice', { now })).toBeNull();
  });

  it('clears selection and returns explicit notice when target device or link is deleted or revoked mid-session', () => {
    const ctx = {
      selectedDeviceId: 'dev-revoked-01',
      selectedLinkKey: 'link-revoked-01',
    };

    // Device and link both still available -> keep selection, no notice.
    const ok = validateTopologyReturnSelection({
      context: ctx,
      availableDeviceIds: ['dev-revoked-01', 'dev-other'],
      availableLinkKeys: ['link-revoked-01'],
      language: 'zh',
    });
    expect(ok).toEqual({
      selectedDeviceId: 'dev-revoked-01',
      selectedLinkKey: 'link-revoked-01',
      deviceCleared: false,
      linkCleared: false,
      notice: null,
    });

    // Mid-session revocation / deletion of target device -> selection cleared + explicit notice.
    const revokedZh = validateTopologyReturnSelection({
      context: { selectedDeviceId: 'dev-revoked-01', selectedLinkKey: null },
      availableDeviceIds: ['dev-other'],
      language: 'zh',
    });
    expect(revokedZh.selectedDeviceId).toBeNull();
    expect(revokedZh.deviceCleared).toBe(true);
    expect(revokedZh.notice?.code).toBe('target_unavailable');
    expect(revokedZh.notice?.message).toContain('清除选中');
    expect(revokedZh.notice?.message).not.toContain('dev-revoked-01');

    const revokedEn = validateTopologyReturnSelection({
      context: ctx,
      availableDeviceIds: ['dev-other'],
      availableLinkKeys: [],
      language: 'en',
    });
    expect(revokedEn.selectedDeviceId).toBeNull();
    expect(revokedEn.selectedLinkKey).toBeNull();
    expect(revokedEn.deviceCleared).toBe(true);
    expect(revokedEn.linkCleared).toBe(true);
    expect(revokedEn.notice?.code).toBe('selection_unavailable');
    expect(revokedEn.notice?.message).toContain('Selection has been cleared');
    expect(revokedEn.notice?.message).not.toContain('dev-revoked-01');
  });
});
