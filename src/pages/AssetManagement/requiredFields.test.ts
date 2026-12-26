import { describe, expect, it } from 'vitest';
import { getMissingAssetRequiredFields } from './requiredFields';

describe('new asset required fields', () => {
  it('allows missing SNMP identity when the asset tag and management IP exist', () => {
    expect(getMissingAssetRequiredFields({ asset_tag: 'NET-TEST-01', management_ip: '192.0.2.10' })).toEqual([]);
  });
  it('rejects whitespace identifiers and does not substitute hostname for asset tag', () => {
    expect(getMissingAssetRequiredFields({ asset_tag: '  ', management_ip: '  ' })).toEqual(['asset_tag', 'management_ip']);
    expect(getMissingAssetRequiredFields({ management_ip: '192.0.2.10' })).toEqual(['asset_tag']);
    expect(getMissingAssetRequiredFields({ asset_tag: 'NET-TEST-01' })).toEqual(['management_ip']);
  });
  it('validates dumb_device required fields and allows empty IP when probe method is none', () => {
    expect(getMissingAssetRequiredFields({
      asset_type: 'dumb_device',
      asset_tag: 'PRT-3F-001',
      hostname: '3F行政打印机',
      device_category: 'printer',
      connection_method: 'icmp_only',
      management_ip: '10.0.10.50',
    })).toEqual([]);
    expect(getMissingAssetRequiredFields({
      asset_type: 'dumb_device',
      asset_tag: 'PRT-3F-001',
      hostname: '3F行政打印机',
      device_category: 'printer',
      connection_method: 'icmp_only',
      management_ip: '',
    })).toEqual(['management_ip']);
    expect(getMissingAssetRequiredFields({
      asset_type: 'dumb_device',
      asset_tag: 'SW-DUMB-01',
      hostname: '茶水间傻瓜交换机',
      device_category: 'unmanaged_switch',
      connection_method: 'none',
      management_ip: '',
    })).toEqual([]);
  });

  it('A06: allows empty management_ip for servers and network devices when requireManagementIp is false while keeping asset_tag required', () => {
    expect(
      getMissingAssetRequiredFields(
        { asset_type: 'server', asset_tag: 'SRV-PILOT-01', management_ip: '' },
        { requireManagementIp: false },
      ),
    ).toEqual([]);
    expect(
      getMissingAssetRequiredFields(
        { asset_type: 'network_device', asset_tag: 'SW-PILOT-01', management_ip: '   ' },
        { requireManagementIp: false },
      ),
    ).toEqual([]);
    expect(
      getMissingAssetRequiredFields(
        { asset_type: 'server', asset_tag: '  ', management_ip: '' },
        { requireManagementIp: false },
      ),
    ).toEqual(['asset_tag']);
    expect(
      getMissingAssetRequiredFields(
        { asset_type: 'network_device', hostname: 'core-sw-01' },
        { requireManagementIp: false },
      ),
    ).toEqual(['asset_tag']);
  });

  it('A06: still requires management_ip when requireManagementIp is true (legacy mode)', () => {
    expect(
      getMissingAssetRequiredFields(
        { asset_type: 'server', asset_tag: 'SRV-LEG-01', management_ip: '' },
        { requireManagementIp: true },
      ),
    ).toEqual(['management_ip']);
    expect(
      getMissingAssetRequiredFields(
        { asset_type: 'network_device', asset_tag: 'SW-LEG-01', management_ip: '' },
        { requireManagementIp: true },
      ),
    ).toEqual(['management_ip']);
    expect(
      getMissingAssetRequiredFields(
        { asset_type: 'network_device', asset_tag: 'SW-LEG-01', management_ip: '10.0.0.1' },
        { requireManagementIp: true },
      ),
    ).toEqual([]);
  });
});
