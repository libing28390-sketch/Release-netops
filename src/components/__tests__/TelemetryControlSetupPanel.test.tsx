import fs from 'node:fs';
import path from 'node:path';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Device } from '../../types';
import type {
  TelemetryCollectorOption,
  TelemetryProtocolProfile,
  TelemetrySubscriptionTemplate,
} from '../../types/telemetry';
import TelemetryControlSetupPanel, {
  LEGACY_CISCO_IOS_BADGE,
  UNCONFIGURED_TELEMETRY_ENDPOINT_PLACEHOLDER,
  buildTelemetryCliScript,
  findBestProfileForDevice,
  isLegacyCiscoIosDevice,
  protocolOptionLabel,
  telemetryVendorKey,
  templateFriendlyLabel,
} from '../TelemetryControlSetupPanel';
import TelemetryManagementPage, {
  SUPPORTED_MODEL_FAMILIES,
  displayVendor,
  profileDisplayName,
  profileFriendlyVersion,
} from '../TelemetryManagementPage';

const mockTelemetryApi = vi.hoisted(() => ({
  getTelemetryCollectors: vi.fn(),
  getTelemetryTemplates: vi.fn(),
  getTelemetryTlsProfiles: vi.fn(),
  getTelemetryDeviceConfig: vi.fn(),
  getTelemetryProfiles: vi.fn(),
  getTelemetrySubscriptions: vi.fn(),
  getTelemetryCollectorCapacity: vi.fn(),
  getTelemetrySubscriptionStatus: vi.fn(),
  saveTelemetryDeviceConfig: vi.fn(),
  createTelemetrySubscription: vi.fn(),
  runTelemetrySubscriptionAction: vi.fn(),
  simulateTelemetrySubscription: vi.fn(),
  deleteTelemetrySubscription: vi.fn(),
  createTelemetryTemplate: vi.fn(),
  updateTelemetryTemplateDraft: vi.fn(),
  publishTelemetryTemplate: vi.fn(),
  createTelemetryTlsProfile: vi.fn(),
}));

vi.mock('../../api/telemetry', () => mockTelemetryApi);

function makeDevice(overrides: Partial<Device>): Device {
  return {
    id: 'dev-1',
    asset_id: 'asset-1',
    hostname: 'SW-TEST-01',
    ip_address: '10.10.1.10',
    platform: 'huawei_vrp',
    status: 'online',
    compliance: 'compliant',
    sn: 'SN-001',
    model: 'CE6885-48YS8CQ',
    version: 'V200R005C10',
    role: 'core',
    site: 'DC1',
    uptime: '10d',
    connection_method: 'ssh',
    config_history: [],
    vendor: 'Huawei',
    ...overrides,
  };
}

const SAMPLE_PROFILES: TelemetryProtocolProfile[] = [
  {
    id: 'prof-hw-ce6800',
    profile_key: 'huawei_ce6800_v200r005c10_grpc_json',
    vendor: 'huawei',
    platform: 'switch',
    model_scope: 'CE5800, CE6800, CE6885, CE8850, CE12800',
    version_scope: 'VRP8, V200R005C10',
    adapter_key: 'huawei_grpc_dialout_json',
    encoding: 'json',
    support_status: 'DOCUMENTED',
  },
  {
    id: 'prof-hw-v600',
    profile_key: 'huawei_v600_campus_grpc_json',
    vendor: 'huawei',
    platform: 'switch',
    model_scope: 'S5731, S5732, S5735-V2, S5755, S6730, S6750',
    version_scope: 'V600R021, V600R022, V600R023, V600R024',
    adapter_key: 'huawei_grpc_dialout_json',
    encoding: 'json',
    support_status: 'DOCUMENTED',
  },
  {
    id: 'prof-hw-vrp8',
    profile_key: 'huawei_grpc_dialout_json',
    vendor: 'huawei',
    platform: 'router',
    model_scope: 'NE40E, NE8000, USG6000E',
    version_scope: 'VRP8, V800R021',
    adapter_key: 'huawei_grpc_dialout_json',
    encoding: 'json',
    support_status: 'DOCUMENTED',
  },
  {
    id: 'prof-h3c-v2',
    profile_key: 'h3c_grpc_dialout_json_v2',
    vendor: 'h3c',
    platform: 'switch',
    model_scope: 'S6850, S9855',
    version_scope: '7.1.x',
    adapter_key: 'h3c_grpc_dialout_json_v2',
    encoding: 'json',
    support_status: 'DOCUMENTED',
  },
  {
    id: 'prof-h3c-v3',
    profile_key: 'h3c_grpc_dialout_json_v3',
    vendor: 'h3c',
    platform: 'switch',
    model_scope: 'S5135S, S6520X',
    version_scope: '7.1.x',
    adapter_key: 'h3c_grpc_dialout_json_v3',
    encoding: 'json+telemetry-header',
    support_status: 'DOCUMENTED',
  },
  {
    id: 'prof-cisco-iosxe',
    profile_key: 'cisco_iosxe_mdt_grpc',
    vendor: 'cisco',
    platform: 'cisco_xe',
    model_scope: 'Catalyst 9200, Catalyst 9300, Catalyst 9400, Catalyst 9500, Catalyst 9600, ASR1000, ISR4000',
    version_scope: 'IOS-XE 16.12+, 17.x',
    adapter_key: 'cisco_mdt_grpc_dialout',
    encoding: 'kvgpb+json',
    support_status: 'DOCUMENTED',
  },
  {
    id: 'prof-cisco-nxos',
    profile_key: 'cisco_nxos_mdt_grpc',
    vendor: 'cisco',
    platform: 'cisco_nxos',
    model_scope: 'Nexus 9300, Nexus 9500, Nexus 3000',
    version_scope: 'NX-OS 9.3+, 10.x',
    adapter_key: 'cisco_mdt_grpc_dialout',
    encoding: 'kvgpb+json',
    support_status: 'DOCUMENTED',
  },
  {
    id: 'prof-cisco-iosxr',
    profile_key: 'cisco_iosxr_mdt_grpc',
    vendor: 'cisco',
    platform: 'cisco_xr',
    model_scope: 'NCS5500, ASR9000, Cisco 8000',
    version_scope: 'IOS-XR 6.5+, 7.x',
    adapter_key: 'cisco_mdt_grpc_dialout',
    encoding: 'kvgpb+json',
    support_status: 'DOCUMENTED',
  },
];

const SAMPLE_TEMPLATES: TelemetrySubscriptionTemplate[] = [
  {
    id: 'tpl-hw-ce6800',
    profile_id: 'prof-hw-ce6800',
    template_key: 'huawei_ce6800_v200r005c10_grpc_json_official_standard',
    version: 1,
    metric_mappings: [
      { source_path: 'huawei-devm:devm/cpuInfos/cpuInfo', metric_key: 'huawei_cpu_system_usage' },
    ],
    estimated_series: 64,
    default_interval_seconds: 10,
    status: 'PUBLISHED',
  },
  {
    id: 'tpl-cisco-iosxe',
    profile_id: 'prof-cisco-iosxe',
    template_key: 'cisco_iosxe_mdt_grpc_official_standard',
    version: 1,
    metric_mappings: [
      {
        source_path: '/process-cpu-ios-xe-oper:cpu-usage/cpu-utilization',
        metric_key: 'cisco_cpu_usage_percent',
      },
      {
        source_path: '/interfaces-ios-xe-oper:interfaces/interface/statistics',
        metric_key: 'cisco_interface_in_octets',
      },
    ],
    estimated_series: 96,
    default_interval_seconds: 10,
    status: 'PUBLISHED',
  },
];

const UNCONFIGURED_COLLECTOR: TelemetryCollectorOption = {
  id: 'telemetry-collector-local',
  name: 'Local Telemetry Collector',
  target_address: '',
  grpc_port: 10051,
  endpoint_configured: false,
  collector_type: 'LOCAL',
  enabled: true,
};

describe('Telemetry three-vendor helpers & profile matching', () => {
  it('recognizes Huawei, H3C, and Cisco vendors and formats labels cleanly', () => {
    expect(telemetryVendorKey('Cisco')).toBe('cisco');
    expect(telemetryVendorKey('思科')).toBe('cisco');
    expect(telemetryVendorKey('Huawei')).toBe('huawei');
    expect(telemetryVendorKey('H3C')).toBe('h3c');

    expect(displayVendor('cisco')).toBe('思科 Cisco');
    expect(displayVendor('huawei')).toBe('华为 Huawei');
    expect(displayVendor('h3c')).toBe('华三 H3C');

    const iosxe = SAMPLE_PROFILES.find((p) => p.profile_key === 'cisco_iosxe_mdt_grpc')!;
    const nxos = SAMPLE_PROFILES.find((p) => p.profile_key === 'cisco_nxos_mdt_grpc')!;
    const iosxr = SAMPLE_PROFILES.find((p) => p.profile_key === 'cisco_iosxr_mdt_grpc')!;
    const hwV600 = SAMPLE_PROFILES.find((p) => p.profile_key === 'huawei_v600_campus_grpc_json')!;

    expect(protocolOptionLabel(iosxe)).toContain('思科 IOS-XE');
    expect(protocolOptionLabel(nxos)).toContain('思科 NX-OS');
    expect(protocolOptionLabel(iosxr)).toContain('思科 IOS-XR');
    expect(protocolOptionLabel(hwV600)).toContain('V600');

    expect(profileDisplayName(iosxe)).toContain('思科 IOS-XE');
    expect(profileDisplayName(nxos)).toContain('思科 NX-OS');
    expect(profileDisplayName(iosxr)).toContain('思科 IOS-XR');
    expect(profileDisplayName(hwV600)).toContain('V600');

    expect(profileFriendlyVersion(iosxe)).toBe('IOS-XE 16.12+ / 17.x');
    expect(profileFriendlyVersion(nxos)).toBe('NX-OS 9.3+ / 10.x');
    expect(profileFriendlyVersion(iosxr)).toBe('IOS-XR 6.5+ / 7.x');
    expect(profileFriendlyVersion(hwV600)).toContain('V600');

    expect(templateFriendlyLabel(SAMPLE_TEMPLATES[1])).toContain('思科 IOS-XE');
    expect(SUPPORTED_MODEL_FAMILIES.some((fam) => fam.vendor === 'cisco' && fam.series.includes('Catalyst 9200'))).toBe(true);
    expect(SUPPORTED_MODEL_FAMILIES.some((fam) => fam.vendor === 'cisco' && fam.series.includes('Nexus 9300'))).toBe(true);
    expect(SUPPORTED_MODEL_FAMILIES.some((fam) => fam.vendor === 'cisco' && fam.series.includes('NCS5500'))).toBe(true);
  });

  it('auto-matches Cisco IOS-XE, NX-OS, IOS-XR and rejects legacy Cisco IOS 12/15', () => {
    const cat9300 = makeDevice({
      id: 'c9300',
      vendor: 'Cisco',
      platform: 'cisco_xe',
      model: 'Catalyst 9300-48P',
      version: '17.9.4a',
    });
    const nexus9300 = makeDevice({
      id: 'n9k',
      vendor: 'Cisco',
      platform: 'cisco_nxos',
      model: 'Nexus 93180YC-FX',
      version: '9.3(10)',
    });
    const ncs5500 = makeDevice({
      id: 'ncs',
      vendor: 'Cisco',
      platform: 'cisco_xr',
      model: 'NCS-5501',
      version: '7.5.2',
    });
    const legacyIos15 = makeDevice({
      id: 'ios15',
      vendor: 'Cisco',
      platform: 'cisco_ios',
      model: 'vIOS-L2',
      version: '15.2(7)E',
    });
    const legacyIos12 = makeDevice({
      id: 'ios12',
      vendor: 'Cisco',
      platform: 'cisco_ios',
      model: 'WS-C2960G',
      version: '12.2(55)SE',
    });
    const hwV600 = makeDevice({
      id: 'hw-v600',
      vendor: 'Huawei',
      platform: 'huawei_vrp',
      model: 'CloudEngine S5735-S48T4XE-V2',
      version: 'V600R023C00',
    });

    expect(isLegacyCiscoIosDevice(cat9300)).toBe(false);
    expect(isLegacyCiscoIosDevice(nexus9300)).toBe(false);
    expect(isLegacyCiscoIosDevice(ncs5500)).toBe(false);
    expect(isLegacyCiscoIosDevice(legacyIos15)).toBe(true);
    expect(isLegacyCiscoIosDevice(legacyIos12)).toBe(true);

    expect(findBestProfileForDevice(SAMPLE_PROFILES, cat9300)?.profile_key).toBe('cisco_iosxe_mdt_grpc');
    expect(findBestProfileForDevice(SAMPLE_PROFILES, nexus9300)?.profile_key).toBe('cisco_nxos_mdt_grpc');
    expect(findBestProfileForDevice(SAMPLE_PROFILES, ncs5500)?.profile_key).toBe('cisco_iosxr_mdt_grpc');
    expect(findBestProfileForDevice(SAMPLE_PROFILES, legacyIos15)).toBeUndefined();
    expect(findBestProfileForDevice(SAMPLE_PROFILES, legacyIos12)).toBeUndefined();
    expect(findBestProfileForDevice(SAMPLE_PROFILES, hwV600)?.profile_key).toBe('huawei_v600_campus_grpc_json');
  });
});

describe('buildTelemetryCliScript', () => {
  it('generates Huawei VRP8 JSON & GPB compatibility scripts with commit and VRPv5 warning', () => {
    const jsonCli = buildTelemetryCliScript({
      flavour: 'huawei',
      collectorAddr: '10.0.0.50',
      collectorPort: 10051,
      endpointConfigured: true,
      sampleSec: 10,
      srcIp: '10.0.1.10',
      securityMode: 'no_tls',
      huaweiEncoding: 'json',
    });
    expect(jsonCli).toContain('telemetry enable');
    expect(jsonCli).toContain('encoding json');
    expect(jsonCli).toContain('commit');
    expect(jsonCli).toContain('VRPv5');
    expect(jsonCli).not.toContain('192.168.56.1');

    const gpbCli = buildTelemetryCliScript({
      flavour: 'huawei',
      collectorAddr: '10.0.0.50',
      collectorPort: 10051,
      endpointConfigured: true,
      sampleSec: 10,
      srcIp: '10.0.1.10',
      securityMode: 'no_tls',
      huaweiEncoding: 'gpb',
    });
    expect(gpbCli).toContain('encoding gpb');
    expect(gpbCli).toContain('CE6800 V200R005C10');
  });

  it('generates Huawei V600 YANG 2.0 script with V600 paths and encoding json', () => {
    const v600Cli = buildTelemetryCliScript({
      flavour: 'huawei_v600',
      collectorAddr: '10.0.0.50',
      collectorPort: 10051,
      endpointConfigured: true,
      sampleSec: 10,
      srcIp: '10.0.1.20',
      securityMode: 'no_tls',
    });
    expect(v600Cli).toContain('huawei-cpu-memory:cpu-memory/board-cpu-infos/board-cpu-info');
    expect(v600Cli).toContain('encoding json');
    expect(v600Cli).toContain('commit');
    expect(v600Cli).not.toContain('\ntelemetry enable\n');
  });

  it('generates H3C v3 script with encoding json and optional vpn-instance', () => {
    const h3cV3Cli = buildTelemetryCliScript({
      flavour: 'h3c_v3',
      collectorAddr: '10.0.0.50',
      collectorPort: 10051,
      endpointConfigured: true,
      sampleSec: 15,
      srcIp: '10.0.2.10',
      securityMode: 'no_tls',
      h3cVpnInstance: 'mgmt',
    });
    expect(h3cV3Cli).toContain('grpc data-model 3-layer');
    expect(h3cV3Cli).toContain('encoding json');
    expect(h3cV3Cli).toContain('ipv4-address 10.0.0.50 port 10051 vpn-instance mgmt');
  });

  it('generates Cisco IOS-XE, NX-OS, and IOS-XR MDT CLI scripts and uses unconfigured placeholder cleanly', () => {
    const iosxeCli = buildTelemetryCliScript({
      flavour: 'cisco_iosxe',
      collectorAddr: UNCONFIGURED_TELEMETRY_ENDPOINT_PLACEHOLDER,
      collectorPort: 10051,
      endpointConfigured: false,
      sampleSec: 10,
      srcIp: '10.0.3.10',
      securityMode: 'no_tls',
    });
    expect(iosxeCli).toContain('telemetry ietf subscription 101');
    expect(iosxeCli).toContain('encoding encode-kvgpb');
    expect(iosxeCli).toContain('update-policy periodic 1000');
    expect(iosxeCli).toContain(UNCONFIGURED_TELEMETRY_ENDPOINT_PLACEHOLDER);
    expect(iosxeCli).not.toContain('192.168.56.1');

    const nxosCli = buildTelemetryCliScript({
      flavour: 'cisco_nxos',
      collectorAddr: '10.0.0.50',
      collectorPort: 10051,
      endpointConfigured: true,
      sampleSec: 10,
      srcIp: '10.0.3.11',
      securityMode: 'no_tls',
    });
    expect(nxosCli).toContain('feature telemetry');
    expect(nxosCli).toContain('destination-group 100');
    expect(nxosCli).toContain('sensor-group 100');
    expect(nxosCli).toContain('subscription 100');

    const iosxrCli = buildTelemetryCliScript({
      flavour: 'cisco_iosxr',
      collectorAddr: '10.0.0.50',
      collectorPort: 10051,
      endpointConfigured: true,
      sampleSec: 10,
      srcIp: '10.0.3.12',
      securityMode: 'no_tls',
    });
    expect(iosxrCli).toContain('telemetry model-driven');
    expect(iosxrCli).toContain('encoding self-describing-gpb');
    expect(iosxrCli).toContain('commit');
  });
});

describe('TelemetryControlSetupPanel & TelemetryManagementPage UI', () => {
  afterEach(() => {
    cleanup();
  });

  beforeEach(() => {
    mockTelemetryApi.getTelemetryCollectors.mockResolvedValue({ items: [UNCONFIGURED_COLLECTOR] });
    mockTelemetryApi.getTelemetryTemplates.mockResolvedValue({ items: SAMPLE_TEMPLATES, total: 2, page: 1, page_size: 100 });
    mockTelemetryApi.getTelemetryTlsProfiles.mockResolvedValue({ items: [] });
    mockTelemetryApi.getTelemetryDeviceConfig.mockResolvedValue(null);
    mockTelemetryApi.getTelemetryProfiles.mockResolvedValue({ items: SAMPLE_PROFILES, total: SAMPLE_PROFILES.length, page: 1, page_size: 100 });
    mockTelemetryApi.getTelemetrySubscriptions.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 20 });
    mockTelemetryApi.getTelemetryCollectorCapacity.mockResolvedValue(null);
  });

  it('defaults autoSimulate to false, disables legacy Cisco IOS 15 with badge, and removes 192.168.56.1 fallback', async () => {
    const legacyIos = makeDevice({
      id: 'legacy-ios',
      asset_id: 'asset-legacy',
      hostname: 'AC_20_LEGACY',
      ip_address: '10.10.9.20',
      vendor: 'Cisco',
      platform: 'cisco_ios',
      model: 'vIOS-L2',
      version: '15.2(7)E',
    });
    const cat9300 = makeDevice({
      id: 'cat-9300',
      asset_id: 'asset-9300',
      hostname: 'CORE-C9300',
      ip_address: '10.10.9.30',
      vendor: 'Cisco',
      platform: 'cisco_xe',
      model: 'Catalyst 9300-48P',
      version: '17.9.4a',
    });

    render(
      <TelemetryControlSetupPanel
        devices={[legacyIos, cat9300]}
        profiles={SAMPLE_PROFILES}
        canManage
        onChanged={vi.fn()}
      />,
    );

    // Wait for initial async effects
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /思科 Cisco \(2\)/ })).toBeTruthy();
    });

    // Legacy Cisco IOS 15 is visible with clear unsupported badge and disabled radio
    expect(screen.getByText('AC_20_LEGACY')).toBeTruthy();
    expect(screen.getByText(LEGACY_CISCO_IOS_BADGE)).toBeTruthy();
    const legacyRadio = screen.getByLabelText('选择设备 AC_20_LEGACY') as HTMLInputElement;
    expect(legacyRadio.disabled).toBe(true);
    expect(legacyRadio.checked).toBe(false);

    // Auto-select skipped legacy IOS and selected Catalyst 9300
    const modernRadio = screen.getByLabelText('选择设备 CORE-C9300') as HTMLInputElement;
    expect(modernRadio.disabled).toBe(false);
    expect(modernRadio.checked).toBe(true);

    // autoSimulate defaults to false
    const simCheckbox = screen.getByLabelText(/启用后立即执行官方报文模拟推流/) as HTMLInputElement;
    expect(simCheckbox.checked).toBe(false);

    // Unconfigured collector uses placeholder and NEVER 192.168.56.1
    expect(document.body.textContent).toContain(UNCONFIGURED_TELEMETRY_ENDPOINT_PLACEHOLDER);
    expect(document.body.textContent).not.toContain('192.168.56.1');

    // Switching CLI preview to Huawei allows toggling GPB compatibility
    fireEvent.click(screen.getByRole('button', { name: '华为 VRP8' }));
    expect(document.body.textContent).toContain('encoding json');
    fireEvent.click(screen.getByRole('button', { name: /encoding gpb/ }));
    expect(document.body.textContent).toContain('encoding gpb');

    // Switching CLI preview to H3C v3 supports optional vpn-instance
    fireEvent.click(screen.getByRole('button', { name: '华三 v3' }));
    const vpnInput = screen.getByLabelText('华三 VPN 实例');
    fireEvent.change(vpnInput, { target: { value: 'mgmt_vrf' } });
    expect(document.body.textContent).toContain('vpn-instance mgmt_vrf');
    expect(document.body.textContent).toContain('encoding json');
  });

  it('wires TLS client certificate registration and custom template draft/edit/publish inside collapsible advanced panel', async () => {
    const draftTemplate: TelemetrySubscriptionTemplate = {
      id: 'tpl-draft-1',
      profile_id: 'prof-cisco-iosxe',
      template_key: 'custom_cisco_draft',
      version: 1,
      metric_mappings: [{ source_path: '/sys/cpu', metric_key: 'cisco_cpu_usage_percent' }],
      estimated_series: 40,
      default_interval_seconds: 15,
      status: 'DRAFT',
    };
    mockTelemetryApi.getTelemetryTemplates.mockResolvedValue({
      items: [...SAMPLE_TEMPLATES, draftTemplate],
      total: 3,
      page: 1,
      page_size: 100,
    });
    mockTelemetryApi.createTelemetryTlsProfile.mockResolvedValue({
      id: 'tls-new-1',
      name: 'dc-core-mtls',
      fingerprint: 'aabbccddeeff001122334455',
      status: 'ACTIVE',
    });
    const createdDraft: TelemetrySubscriptionTemplate = {
      id: 'tpl-draft-2',
      profile_id: 'prof-cisco-iosxe',
      template_key: 'custom_nxos_lab',
      version: 1,
      metric_mappings: [],
      estimated_series: 120,
      default_interval_seconds: 20,
      status: 'DRAFT',
    };
    mockTelemetryApi.createTelemetryTemplate.mockResolvedValue(createdDraft);
    mockTelemetryApi.publishTelemetryTemplate.mockResolvedValue({
      ...createdDraft,
      status: 'PUBLISHED',
    });

    const cat9300 = makeDevice({
      id: 'cat-9300',
      asset_id: 'asset-9300',
      hostname: 'CORE-C9300',
      ip_address: '10.10.9.30',
      vendor: 'Cisco',
      platform: 'cisco_xe',
      model: 'Catalyst 9300-48P',
      version: '17.9.4a',
    });

    render(
      <TelemetryControlSetupPanel
        devices={[cat9300]}
        profiles={SAMPLE_PROFILES}
        canManage
        onChanged={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /高级配置：TLS 客户端证书与自定义模板管理/ })).toBeTruthy();
    });

    // Switch to TLS mode and open collapsible advanced panel
    fireEvent.click(screen.getByRole('button', { name: 'TLS 双向证书' }));
    fireEvent.click(screen.getByRole('button', { name: '+ 登记新 TLS 证书引用' }));

    fireEvent.change(screen.getByPlaceholderText('例如 dc-core-mtls'), { target: { value: 'dc-core-mtls' } });
    fireEvent.change(screen.getByPlaceholderText('SHA256 十六进制指纹'), { target: { value: 'aabbccddeeff001122334455' } });
    fireEvent.change(screen.getByPlaceholderText('/etc/nexora/certs/ca.crt'), { target: { value: '/etc/certs/ca.crt' } });
    fireEvent.change(screen.getByPlaceholderText('/etc/nexora/certs/client.crt'), { target: { value: '/etc/certs/client.crt' } });
    fireEvent.change(screen.getByPlaceholderText('/etc/nexora/certs/client.key'), { target: { value: '/etc/certs/client.key' } });
    fireEvent.click(screen.getByRole('button', { name: '登记 TLS 证书配置' }));

    await waitFor(() => {
      expect(mockTelemetryApi.createTelemetryTlsProfile).toHaveBeenCalledWith({
        name: 'dc-core-mtls',
        ca_certificate_ref: '/etc/certs/ca.crt',
        client_certificate_ref: '/etc/certs/client.crt',
        encrypted_private_key_ref: '/etc/certs/client.key',
        fingerprint: 'aabbccddeeff001122334455',
      });
    });

    // Switch to custom template tab, create a draft, and publish an existing draft
    fireEvent.click(screen.getByRole('button', { name: /自定义模板草稿与发布/ }));
    expect(screen.getByText('custom_cisco_draft')).toBeTruthy();

    fireEvent.change(screen.getByPlaceholderText('custom_cisco_core'), { target: { value: 'custom_nxos_lab' } });
    fireEvent.click(screen.getByRole('button', { name: '保存模板草稿' }));

    await waitFor(() => {
      expect(mockTelemetryApi.createTelemetryTemplate).toHaveBeenCalledTimes(1);
    });

    fireEvent.click(screen.getAllByRole('button', { name: '发布' })[0]);
    await waitFor(() => {
      expect(mockTelemetryApi.publishTelemetryTemplate).toHaveBeenCalledWith('tpl-draft-2');
    });
  });

  it('renders Cisco MDT gRPC Dial-out service row and unconfigured placeholder on capacity sub-page', async () => {
    render(
      <MemoryRouter initialEntries={['/monitor/telemetry-management/capacity']}>
        <TelemetryManagementPage canManage devices={[]} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText('/mdt_grpc_dialout.gRPCMdtDialout/MdtDialout')).toBeTruthy();
    });
    expect(document.body.textContent).toContain(UNCONFIGURED_TELEMETRY_ENDPOINT_PLACEHOLDER);
    expect(document.body.textContent).not.toContain('192.168.56.1');
  });

  it('includes Cisco vendor filter tab on protocols sub-page', async () => {
    render(
      <MemoryRouter initialEntries={['/monitor/telemetry-management/protocols']}>
        <TelemetryManagementPage canManage devices={[]} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByRole('button', { name: '思科 Cisco' })).toBeTruthy();
    });
    fireEvent.click(screen.getByRole('button', { name: '思科 Cisco' }));
    expect(screen.getByText('cisco_iosxe_mdt_grpc')).toBeTruthy();
    expect(screen.getByText('cisco_nxos_mdt_grpc')).toBeTruthy();
    expect(screen.getByText('cisco_iosxr_mdt_grpc')).toBeTruthy();
  });
});

describe('Grafana Telemetry Realtime Dashboard JSON contract', () => {
  it('is valid JSON and covers all 7 Cisco Prometheus metrics alongside Huawei and H3C', () => {
    const dashboardPath = path.resolve(
      __dirname,
      '../../../monitoring/grafana/dashboards/nexora-telemetry-realtime.json',
    );
    const raw = fs.readFileSync(dashboardPath, 'utf-8');
    const parsed = JSON.parse(raw) as {
      tags: string[];
      description: string;
      panels: Array<{ targets?: Array<{ expr?: string }> }>;
    };

    expect(parsed.tags).toContain('cisco');
    expect(parsed.description).toContain('思科');

    const allExprs = parsed.panels
      .flatMap((panel) => panel.targets || [])
      .map((target) => target.expr || '')
      .join('\n');

    const requiredCiscoMetrics = [
      'nexora_telemetry_cisco_cpu_usage_percent',
      'nexora_telemetry_cisco_memory_usage_percent',
      'nexora_telemetry_cisco_interface_in_octets',
      'nexora_telemetry_cisco_interface_out_octets',
      'nexora_telemetry_cisco_interface_in_errors',
      'nexora_telemetry_cisco_interface_out_discards',
      'nexora_telemetry_cisco_board_temperature_celsius',
    ];
    for (const metric of requiredCiscoMetrics) {
      expect(allExprs).toContain(metric);
    }
  });
});
