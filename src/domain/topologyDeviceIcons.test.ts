import { describe, expect, it } from 'vitest';
import {
  getBuiltInTopologyIconUrl,
  getLocalFallbackTopologyIconUrl,
  getTopologyDeviceIconType,
  isSafeLocalTopologyIconUrl,
  resolveTopologyDeviceIcon,
  resolveTopologyIconErrorFallback,
  TOPOLOGY_ICON_TYPES,
} from './topologyDeviceIcons';

describe('topology device icon type', () => {
  it('uses explicit device categories instead of the hostname or topology tier', () => {
    expect(getTopologyDeviceIconType({ device_category: 'Firewall', role: 'edge', hostname: 'SW99' })).toBe('firewall');
    expect(getTopologyDeviceIconType({ role: '汇聚层', hostname: 'office-01' })).toBe('switch');
  });

  it('keeps wireless access points and controllers in separate icon libraries', () => {
    expect(getTopologyDeviceIconType({ role: '无线接入点', device_category: 'wireless', hostname: 'access-point-1' })).toBe('wireless_ap');
    expect(getTopologyDeviceIconType({ role_identity: 'wireless_controller', device_category: 'wireless', role: 'access' })).toBe('wireless_controller');
  });

  it('prevents wireless categories from overriding explicit wired switch roles while keeping wired category overrides', () => {
    expect(getTopologyDeviceIconType({ role: 'distribution', device_category: 'wireless', hostname: 'DIST-SW-01' })).toBe('switch');
    expect(getTopologyDeviceIconType({ role: '汇聚层', device_category: 'wireless_ap', hostname: 'DIST-SW-02' })).toBe('switch');
    expect(getTopologyDeviceIconType({ role: 'core', device_category: 'wireless_controller', hostname: 'CORE-SW-01' })).toBe('switch');
    expect(getTopologyDeviceIconType({ role: 'access', device_category: 'wireless', hostname: 'ACC-SW-01' })).toBe('switch');
    expect(getTopologyDeviceIconType({ role: 'oob_switch', device_category: 'wireless', hostname: 'OOB-SW-01' })).toBe('switch');
    expect(getTopologyDeviceIconType({ role: 'distribution', device_category: 'router', hostname: 'DIST-RTR-01' })).toBe('router');
    expect(getTopologyDeviceIconType({ role: 'core', device_category: 'firewall', hostname: 'CORE-FW-01' })).toBe('firewall');
  });

  it('blocks external icon URLs and guarantees local fallback for every icon type', () => {
    expect(isSafeLocalTopologyIconUrl('https://evil.example.com/icon.svg')).toBe(false);
    expect(isSafeLocalTopologyIconUrl('http://cdn.example.com/sw.png')).toBe(false);
    expect(isSafeLocalTopologyIconUrl('//cdn.example.com/sw.png')).toBe(false);
    expect(isSafeLocalTopologyIconUrl('javascript:alert(1)')).toBe(false);
    expect(isSafeLocalTopologyIconUrl('data:image/svg+xml;base64,PHN2Zy8+')).toBe(true);
    expect(isSafeLocalTopologyIconUrl('/api/topology/icons/123')).toBe(true);

    for (const type of TOPOLOGY_ICON_TYPES) {
      const builtIn = getBuiltInTopologyIconUrl(type);
      const localInline = getLocalFallbackTopologyIconUrl(type);
      expect(builtIn).toBeTruthy();
      expect(localInline.startsWith('data:image/svg+xml;charset=utf-8,')).toBe(true);
    }

    // External user URL is rejected and falls back locally
    const blocked = resolveTopologyDeviceIcon({ role: 'firewall', hostname: 'FW-01' }, 'https://cdn.external.test/fw.svg');
    expect(blocked.source).not.toBe('user');
    expect(blocked.primaryUrl).not.toContain('cdn.external.test');
    expect(blocked.fallbackUrl.startsWith('data:image/svg+xml')).toBe(true);

    // Valid local user icon is accepted and keeps a guaranteed 2-step error fallback chain
    const userIcon = resolveTopologyDeviceIcon({ role: 'router', hostname: 'RTR-01' }, 'data:image/png;base64,AAAA');
    expect(userIcon.source).toBe('user');
    expect(userIcon.primaryUrl).toBe('data:image/png;base64,AAAA');
    const step1 = resolveTopologyIconErrorFallback({ role: 'router', hostname: 'RTR-01' }, userIcon.primaryUrl);
    expect(step1).toBe(getBuiltInTopologyIconUrl('router'));
    const step2 = resolveTopologyIconErrorFallback({ role: 'router', hostname: 'RTR-01' }, step1);
    expect(step2).toBe(getLocalFallbackTopologyIconUrl('router'));
  });
});
