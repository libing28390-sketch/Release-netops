import { type FormEvent, useEffect, useMemo, useState } from 'react';
import { CheckCircle2, ChevronDown, ChevronRight, Copy, Loader2, Play, Plus, Radio, Search, Server, ShieldCheck, Sparkles, Terminal, UploadCloud, X } from 'lucide-react';
import { ApiError } from '../api/http';
import {
  createTelemetrySubscription, createTelemetryTemplate, createTelemetryTlsProfile, getTelemetryCollectors,
  getTelemetryDeviceConfig, getTelemetryTemplates, getTelemetryTlsProfiles, publishTelemetryTemplate,
  runTelemetrySubscriptionAction, saveTelemetryDeviceConfig, simulateTelemetrySubscription, updateTelemetryTemplateDraft,
} from '../api/telemetry';
import type {
  TelemetryCollectorOption, TelemetryDeviceConfig, TelemetryProtocolProfile, TelemetrySimulationResult,
  TelemetrySubscriptionTemplate, TelemetryTlsProfile,
} from '../types/telemetry';
import type { Device } from '../types';
import Pagination from './Pagination';

interface Props {
  devices: Device[];
  profiles: TelemetryProtocolProfile[];
  canManage: boolean;
  onChanged: () => void;
  onSimulated?: (result: TelemetrySimulationResult) => void;
  onNavigateSubPage?: (subPage: 'onboarding' | 'subscriptions' | 'protocols' | 'capacity') => void;
}
type Notice = { kind: 'success' | 'error' | 'info'; message: string };

const controlClass = 'block w-full min-w-0 rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] px-3 text-xs font-normal leading-5 text-[var(--app-text)] outline-none transition focus:border-cyan-600 focus:ring-2 focus:ring-cyan-500/15';
const fieldClass = `${controlClass} h-10`;
const textareaClass = `${controlClass} resize-y py-2`;
const labelClass = 'flex min-w-0 flex-col gap-1.5 text-xs font-semibold leading-5 text-[var(--app-text)]';

const ERROR_CODE_MAP: Record<string, string> = {
  TELEMETRY_CAPACITY_EXCEEDED: '采集器容量不足，订阅尚未创建。',
  TELEMETRY_PROFILE_UNSUPPORTED: '协议档与设备厂商不匹配。',
  TELEMETRY_VERSION_UNVERIFIED: '设备软件版本不在协议档记录范围内。',
  TELEMETRY_TLS_INVALID: 'TLS 引用或客户端证书指纹不符合要求。',
  TELEMETRY_SUBSCRIPTION_EXISTS: '该设备下已存在同名订阅，请更换订阅名称或直接在下方列表操作。',
};

const errorText = (reason: unknown, fallback: string): string =>
  (reason instanceof ApiError && reason.code && ERROR_CODE_MAP[reason.code])
  || (reason instanceof Error && reason.message ? reason.message : fallback);

const parseList = (value: string): string[] => [...new Set(value.split(/[\n,;]+/).map((i) => i.trim()).filter(Boolean))];

export const UNCONFIGURED_TELEMETRY_ENDPOINT_PLACEHOLDER = '<请配置 TELEMETRY_DEVICE_TARGET_ADDRESS>';
export const LEGACY_CISCO_IOS_BADGE = '传统 IOS 不支持 gRPC MDT，需 IOS-XE 16.12+/NX-OS/IOS-XR';
export type TelemetryCliFlavour = 'huawei' | 'huawei_v600' | 'h3c_v2' | 'h3c_v3' | 'cisco_iosxe' | 'cisco_nxos' | 'cisco_iosxr';
export type TelemetryCliPreviewMode = 'auto' | TelemetryCliFlavour;

export function telemetryVendorKey(value?: string | null): string {
  const v = String(value || '').trim().toLowerCase();
  if (v.includes('huawei') || v.includes('华为')) return 'huawei';
  if (v.includes('h3c') || v.includes('华三') || v.includes('新华三')) return 'h3c';
  if (v.includes('cisco') || v.includes('思科')) return 'cisco';
  return v;
}

export function isLegacyCiscoIosDevice(device: Pick<Device, 'vendor' | 'platform' | 'platform_binding' | 'version' | 'model'>): boolean {
  if (telemetryVendorKey(device.vendor) !== 'cisco') return false;
  const platform = String(device.platform || device.platform_binding?.platform_code || '').trim().toLowerCase();
  const version = String(device.version || '').trim().toLowerCase();
  const model = String(device.model || '').trim().toLowerCase();
  if (/ios[-_ ]?xe|cisco_xe|nx[-_ ]?os|nxos|ios[-_ ]?xr|cisco_xr/.test(`${platform} ${version}`)) return false;
  if (/(?:^|[^\d])(12|15)\.\d/.test(version)) return true;
  if (/(?:^|[^\d])(16|17|18)\.\d/.test(version)) return false;
  if (/(?:vios|iou|iosv|c?2960|c?3560|c?3750)/i.test(model)) return true;
  if (/(?:catalyst\s*9[2-6]\d{2}|c9[2-6]\d{2}|asr\s*1\d{3}|isr\s*4\d{3}|nexus\s*[39]\d{3}|n[39]k|ncs\s*-?55\d{2}|asr\s*-?9\d{3}|cisco\s*8\d{3})/i.test(model)) return false;
  return platform === 'cisco_ios' || platform === 'ios';
}

export function getDeviceTelemetrySupport(device: Pick<Device, 'vendor' | 'platform' | 'platform_binding' | 'version' | 'model'>): { supported: boolean; reason?: string } {
  return isLegacyCiscoIosDevice(device) ? { supported: false, reason: LEGACY_CISCO_IOS_BADGE } : { supported: true };
}

const normalizeModelScope = (value: string) =>
  value.replace(/\[[^\]]+\]/g, '').replace(/\bnetengine\s*(?=\d)/gi, 'ne').replace(/\bcisco\s+(?=[a-z])/gi, '')
    .replace(/\b(?:cloudengine|netengine|hisecengine|airengine|secpath|h3c|huawei|catalyst|nexus)\b/gi, '').replace(/[^a-z0-9]/gi, '').toLowerCase();

function matchModelScopeToken(rawToken: string, rawModel: string): boolean {
  const token = normalizeModelScope(rawToken);
  const model = normalizeModelScope(rawModel);
  if (!token || !model) return false;
  if (model.includes(token)) return true;
  if (rawToken.includes('[')) {
    const base = normalizeModelScope(rawToken.split('-')[0] || '');
    if (base.length >= 4 && model.includes(base)) return true;
  }
  const s2 = /^([a-z]+\d{1,3})00(?:[a-z]{1,4})?$/.exec(token);
  if (s2 && new RegExp(`${s2[1]}\\d{2}`).test(model)) return true;
  const s3 = /^([a-z]+\d)000(?:[a-z]{1,4})?$/.exec(token);
  return Boolean(s3 && new RegExp(`${s3[1]}\\d{3}`).test(model));
}

const PROTOCOL_OPTION_LABELS: Record<string, string> = {
  h3c_grpc_dialout_json_v2_campus_s5135s: '华三园区交换机 · 二层 JSON (S5135S / S5130S / S5170 / S5560X / S5570S / S6520X / S7500E / S10500X)',
  h3c_grpc_dialout_json_v2_sec_wlan: '华三防火墙/无线/路由 · 二层 JSON (F1000 / F1060 / F1090 / F5000 / WX5540H / SR6600 / MSR3600)',
  h3c_grpc_dialout_json_v2_s6850_r6717: '华三数据中心 · 二层 JSON (S6850 / S6820 / S6825 / S6860 / S6861 / S9820 / S9825 / S9855)',
  h3c_grpc_dialout_json_v2: '华三数据中心通用 · 二层 JSON (S6800 / S6805 / S6812 / S6850 / S9850 / S12500G-AF / S12500X-AF)',
  h3c_grpc_dialout_json_v3_s6850_r6717: '华三数据中心 · 三层 JSON v3 (S6850 / S6825 / S6860 / S9825 / S9855)',
  h3c_grpc_dialout_json_v3: '华三园区/汇聚 · 三层 JSON v3 (S5135S / S5130S / S5560X / S5570S / S6520X / S7500E / S10500X)',
  huawei_ce6800_v200r005c10_grpc_json: '华为数据中心 VRP8 · gRPC JSON/GPB (CE5800 / CE6800 / CE6850 / CE6881 / CE6885 / CE8850 / CE9860 / CE12800 / CE16800)',
  huawei_v600_campus_grpc_json: '华为 V600 园区交换机 · YANG 2.0 gRPC JSON (S5731 / S5732 / S5735-V2 / S5755 / S6730 / S6750 / S8700 / S12700E)',
  huawei_grpc_dialout_json: '华为 VRP8 / V800 路由/安全/园区 · gRPC JSON (NE40E / NetEngine 8000 / AR6000 / USG6000E / S12700E)',
  cisco_iosxe_mdt_grpc: '思科 IOS-XE · gRPC MDT kvGPB/JSON (Catalyst 9200 / 9300 / 9400 / 9500 / 9600 / ASR1000 / ISR4000)',
  cisco_nxos_mdt_grpc: '思科 NX-OS · gRPC MDT kvGPB/JSON (Nexus 9300 / 9500 / 3000)',
  cisco_iosxr_mdt_grpc: '思科 IOS-XR · gRPC MDT kvGPB/JSON (NCS5500 / ASR9000 / Cisco 8000)',
};

export function protocolOptionLabel(profile: TelemetryProtocolProfile): string {
  return PROTOCOL_OPTION_LABELS[profile.profile_key] || `${profile.adapter_key || profile.profile_key} · ${profile.model_scope || '通用机型'}`;
}

const TEMPLATE_LABEL_RULES: Array<[RegExp, string]> = [
  [/cisco_iosxe/, '思科 IOS-XE (Catalyst 9K / ASR1K / ISR4K) MDT 官方标准监控包'],
  [/cisco_nxos/, '思科 NX-OS (Nexus 9300 / 9500 / 3000) MDT 官方标准监控包'],
  [/cisco_iosxr/, '思科 IOS-XR (NCS5500 / ASR9000 / Cisco 8000) MDT 官方标准监控包'],
  [/cisco/, '思科 Cisco MDT gRPC 官方标准监控包'],
  [/campus_s5135s/, '华三园区交换机 (S5135S/S5130S/S5560X/S6520X/S7500E) 官方标准监控包'],
  [/sec_wlan/, '华三防火墙/无线/路由 (F1060/F1090/WX5540H/SR6600) 官方标准监控包'],
  [/huawei_v600/, '华为 V600 园区交换机 (YANG 2.0) 官方标准监控包'],
  [/huawei_ce6800/, '华为数据中心 VRP8 (CE5800/CE6800/CE8800/CE12800/CE16800) 官方标准监控包'],
  [/huawei/, '华为 VRP8 / V800 路由/安全/园区 (NE40E/USG6000E/S12700E) 官方标准监控包'],
  [/s6850.*v3|v3.*s6850/, '华三数据中心 (S6850/S6860/S9825/S9855) 三层 JSON 官方标准包'],
  [/s6850/, '华三数据中心 (S6850/S6825/S6860/S9825) 二层 JSON 官方标准包'],
  [/v3/, '华三 Comware V7 园区三层 JSON 标准包'],
  [/h3c/, '华三 Comware V7 数据中心二层 JSON 标准包'],
];

export function templateFriendlyLabel(template: TelemetrySubscriptionTemplate): string {
  const key = template.template_key.toLowerCase();
  const count = Array.isArray(template.metric_mappings) ? template.metric_mappings.length : 0;
  const hit = TEMPLATE_LABEL_RULES.find(([re]) => re.test(key));
  return hit ? `${hit[1]} (${count} 项指标 · v${template.version})` : `${template.template_key} v${template.version} (${count} 项指标)`;
}

const canChooseProfile = (profile: TelemetryProtocolProfile, device: Device) =>
  getDeviceTelemetrySupport(device).supported
  && telemetryVendorKey(profile.vendor) === telemetryVendorKey(device.vendor)
  && !['UNKNOWN', 'UNSUPPORTED'].includes(String(profile.support_status || 'UNKNOWN').toUpperCase());

export function findBestProfileForDevice(profiles: TelemetryProtocolProfile[], device: Device): TelemetryProtocolProfile | undefined {
  const eligible = profiles.filter((p) => canChooseProfile(p, device));
  if (!eligible.length) return undefined;
  const vendor = telemetryVendorKey(device.vendor);
  const platform = String(device.platform || device.platform_binding?.platform_code || '').trim().toLowerCase();
  const version = String(device.version || '').trim().toLowerCase();
  const rawModel = String(device.model || device.hostname || '').trim();
  const modelLower = rawModel.toLowerCase();
  const byKey = (k: string) => eligible.find((p) => p.profile_key === k);
  if (vendor === 'cisco') {
    const pv = `${platform} ${version}`;
    if (/nx[-_ ]?os|nxos/.test(pv) || /(?:nexus\s*[39]\d{3}|n[39]k)/i.test(modelLower)) { const m = byKey('cisco_nxos_mdt_grpc'); if (m) return m; }
    if (/ios[-_ ]?xr|cisco_xr/.test(pv) || /(?:ncs\s*-?55\d{2}|asr\s*-?9\d{3}|cisco\s*8\d{3})/i.test(modelLower)) { const m = byKey('cisco_iosxr_mdt_grpc'); if (m) return m; }
    if (/ios[-_ ]?xe|cisco_xe/.test(pv) || /(?:^|[^\d])(16|17|18)\.\d/.test(version) || /(?:catalyst\s*9[2-6]\d{2}|c9[2-6]\d{2}|asr\s*1\d{3}|isr\s*4\d{3})/i.test(modelLower)) { const m = byKey('cisco_iosxe_mdt_grpc'); if (m) return m; }
  }
  if (vendor === 'huawei') {
    if (version.includes('v600') || platform.includes('v600') || platform.includes('yunshan')) { const m = byKey('huawei_v600_campus_grpc_json'); if (m) return m; }
    if (/(?:ce(?:58|68|88|98|128|168)|xh168)/i.test(modelLower)) { const m = byKey('huawei_ce6800_v200r005c10_grpc_json'); if (m) return m; }
  }
  if (rawModel) {
    const matches = (p: TelemetryProtocolProfile) => String(p.model_scope || '').split(/[,/;]/).map((s) => s.trim()).filter(Boolean).some((s) => matchModelScopeToken(s, rawModel));
    return eligible.find((p) => matches(p) && !String(p.adapter_key || '').includes('v3')) || eligible.find(matches) || eligible[0];
  }
  return eligible[0];
}

function isIpAddressLiteral(value: string): boolean {
  const ip = value.trim();
  if (!ip) return false;
  if (!ip.includes(':')) {
    const o = ip.split('.');
    return o.length === 4 && o.every((p) => /^\d{1,3}$/.test(p) && Number(p) >= 0 && Number(p) <= 255);
  }
  try { new URL(`http://[${ip}]/`); return true; } catch { return false; }
}

const collectorEndpointConfigured = (c?: TelemetryCollectorOption) => Boolean(c?.endpoint_configured && c.target_address.trim() && c.grpc_port != null && c.grpc_port > 0);
const safeCliName = (v: string, fb: string) => v.trim().replace(/[^A-Za-z0-9_]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 28) || fb;

export interface TelemetryCliOptions {
  flavour: TelemetryCliFlavour; collectorAddr: string; collectorPort: number; endpointConfigured: boolean;
  sampleSec: number; srcIp: string; securityMode: 'no_tls' | 'tls'; templateKey?: string;
  subscriptionName?: string; selectedPaths?: string[]; huaweiEncoding?: 'json' | 'gpb'; h3cVpnInstance?: string;
}

const DEFAULT_PATHS_BY_FLAVOUR: Record<TelemetryCliFlavour, string[]> = {
  huawei: ['huawei-devm:devm/cpuInfos/cpuInfo', 'huawei-devm:devm/memoryInfos/memoryInfo', 'huawei-ifm:ifm/interfaces/interface/ifStatistics'],
  huawei_v600: ['huawei-cpu-memory:cpu-memory/board-cpu-infos/board-cpu-info', 'huawei-cpu-memory:cpu-memory/board-memory-infos/board-memory-info', 'huawei-ifm:ifm/interfaces/interface/common-statistics', 'huawei-ifm:ifm/interfaces/interface/mib-statistics'],
  h3c_v2: ['ifmgr/statistics', 'ifmgr/devicecapabilities', 'Syslog/LogBuffer'],
  h3c_v3: ['ifmgr/statistics', 'ifmgr/devicecapabilities', 'Syslog/LogBuffer'],
  cisco_iosxe: ['/process-cpu-ios-xe-oper:cpu-usage/cpu-utilization', '/memory-ios-xe-oper:memory-statistics/memory-statistic', '/interfaces-ios-xe-oper:interfaces/interface/statistics', '/environment-ios-xe-oper:environment-sensors/environment-sensor'],
  cisco_nxos: ['sys/procsys', 'sys/intf', 'sys/ch'],
  cisco_iosxr: ['Cisco-IOS-XR-wdsysmon-fd-oper:system-monitoring/cpu-utilization', 'Cisco-IOS-XR-infra-statsd-oper:infra-statistics/interfaces/interface/latest/generic-counters', 'Cisco-IOS-XR-envmon-oper:envmon/nodes/node/sensor-types/sensor-type/sensor-names/sensor-name'],
};

export function buildTelemetryCliScript(options: TelemetryCliOptions): string {
  const { flavour, collectorAddr, collectorPort, endpointConfigured, sampleSec: rawSampleSec, srcIp, securityMode, templateKey, subscriptionName, selectedPaths = [], huaweiEncoding = 'json', h3cVpnInstance = '' } = options;
  const sampleSec = Math.max(5, Number(rawSampleSec) || 10);
  const sampleMs = sampleSec * 1000;
  const isIpv6 = endpointConfigured && collectorAddr.includes(':');
  const sensorGroup = `${safeCliName(templateKey || 'nexora_telemetry', 'nexora')}_sg`;
  const destGroup = 'nexora_collector';
  const subName = safeCliName(subscriptionName || 'sub_nexora', 'sub_nexora');
  const warn = endpointConfigured ? '' : `# [注意] 未配置接收器外部 IP，请先设置环境变量 TELEMETRY_DEVICE_TARGET_ADDRESS 后替换 ${UNCONFIGURED_TELEMETRY_ENDPOINT_PLACEHOLDER}`;
  const activePaths = selectedPaths.length > 0 ? selectedPaths : DEFAULT_PATHS_BY_FLAVOUR[flavour];
  if (flavour === 'huawei' || flavour === 'huawei_v600') {
    const isV600 = flavour === 'huawei_v600';
    const enc = huaweiEncoding === 'gpb' ? 'gpb' : 'json';
    const addr = `  ${isIpv6 ? 'ipv6' : 'ipv4'}-address ${collectorAddr} port ${collectorPort} protocol grpc${securityMode === 'no_tls' ? ' no-tls' : ''}`;
    const src = srcIp && isIpAddressLiteral(srcIp) ? `  local-source-address ${srcIp.includes(':') ? 'ipv6' : 'ipv4'} ${srcIp}` : '';
    return [
      isV600 ? '# 华为 V600 (YANG 2.0) 园区交换机 gRPC Dial-out 官方标准配置脚本' : '# 华为 VRP8 / CloudEngine gRPC Dial-out 官方标准配置脚本',
      `# 目标接收器: ${collectorAddr}:${collectorPort}  |  采样周期: ${sampleSec}s (${sampleMs} ms)  |  编码: ${enc}`,
      warn,
      '# [版本提示] 老旧园区 VRPv5 (V200R019~R023) 不支持两阶段 commit，且多数接入机型不支持 gRPC YANG Dial-out；请确认设备为 VRP8 / V600 / V800。',
      ...(enc === 'gpb' ? ['# [GPB 兼容模式] 适用于老版 CE6800 V200R005C10 等不支持 encoding json 的补丁版本，接收器已内置 GPB 解码。'] : []),
      'system-view', ...(isV600 ? [] : ['telemetry enable']), 'telemetry',
      ` destination-group ${destGroup}`, addr, ' quit',
      ` sensor-group ${sensorGroup}`, ...activePaths.map((p) => `  sensor-path ${p}`), ' quit',
      ` subscription ${subName}`, src, `  encoding ${enc}`, `  sensor-group ${sensorGroup} sample-interval ${sampleMs}`, `  destination-group ${destGroup}`,
      ' quit', 'quit', 'commit', '', '# ── 设备侧状态核验命令 ──', '# display telemetry destination', '# display telemetry subscription',
    ].filter((l) => l !== '').join('\n');
  }
  if (flavour === 'cisco_iosxe') {
    const cs = sampleSec * 100;
    const proto = securityMode === 'tls' ? 'grpc-tls' : 'grpc-tcp';
    const src = srcIp && isIpAddressLiteral(srcIp) ? ` source-address ${srcIp}` : '';
    return [
      '! 思科 IOS-XE (Catalyst 9K / ASR1K / ISR4K) MDT gRPC Dial-out 官方标准配置脚本',
      `! 目标接收器: ${collectorAddr}:${collectorPort}  |  采样周期: ${sampleSec}s (${cs} 厘秒)  |  编码: encode-kvgpb`,
      ...(warn ? [warn.replace(/^#/, '!')] : []),
      '! 要求 IOS-XE 16.12+ / 17.x（传统 IOS 12.x/15.x 不支持 gRPC MDT）',
      'configure terminal', 'netconf-yang',
      ...activePaths.flatMap((path, idx) => [
        `telemetry ietf subscription ${101 + idx}`, ' encoding encode-kvgpb', ` filter xpath ${path}`, ...(src ? [src] : []),
        ' stream yang-push', ` update-policy periodic ${cs}`, ` receiver ip address ${collectorAddr} ${collectorPort} protocol ${proto}`, 'exit',
      ]),
      'end', '! ── 设备侧状态核验命令 ──', '! show telemetry ietf subscription all detail', '! show telemetry internal connection',
    ].join('\n');
  }
  if (flavour === 'cisco_nxos') {
    const tlsNote = securityMode === 'tls' ? ' ! 如启用 TLS 请在 destination-profile 绑定 trustpoint' : '';
    return [
      '! 思科 NX-OS (Nexus 9300 / 9500 / 3000) MDT gRPC Dial-out 官方标准配置脚本',
      `! 目标接收器: ${collectorAddr}:${collectorPort}  |  采样周期: ${sampleSec}s (${sampleMs} ms)  |  编码: GPB (kvGPB)`,
      ...(warn ? [warn.replace(/^#/, '!')] : []),
      'configure terminal', 'feature telemetry', 'telemetry', ' destination-profile', `  use-vrf management${tlsNote}`,
      ' destination-group 100', `  ip address ${collectorAddr} port ${collectorPort} protocol gRPC encoding GPB`,
      ' sensor-group 100', '  data-source DME', ...activePaths.map((p) => `  path ${p} depth unbounded`),
      ' subscription 100', '  dst-grp 100', `  snsr-grp 100 sample-interval ${sampleMs}`, 'end',
      '! ── 设备侧状态核验命令 ──', '! show telemetry transport all', '! show telemetry data collector details',
    ].join('\n');
  }
  if (flavour === 'cisco_iosxr') {
    return [
      '! 思科 IOS-XR (NCS5500 / ASR9000 / Cisco 8000) MDT gRPC Dial-out 官方标准配置脚本',
      `! 目标接收器: ${collectorAddr}:${collectorPort}  |  采样周期: ${sampleSec}s (${sampleMs} ms)  |  编码: self-describing-gpb`,
      ...(warn ? [warn.replace(/^#/, '!')] : []),
      'configure', 'telemetry model-driven', ` destination-group ${destGroup}`,
      `  address-family ${isIpv6 ? 'ipv6' : 'ipv4'} ${collectorAddr} port ${collectorPort}`,
      '   encoding self-describing-gpb', securityMode === 'no_tls' ? '   protocol grpc no-tls' : '   protocol grpc', '  !', ' !',
      ` sensor-group ${sensorGroup}`, ...activePaths.map((p) => `  sensor-path ${p}`), ' !',
      ` subscription ${subName}`, `  sensor-group-id ${sensorGroup} sample-interval ${sampleMs}`, `  destination-id ${destGroup}`, ' !',
      'commit', 'end', '! ── 设备侧状态核验命令 ──', '! show telemetry model-driven subscription', '! show telemetry model-driven destination',
    ].join('\n');
  }
  const cleanVpn = h3cVpnInstance.trim().replace(/[^A-Za-z0-9_.-]+/g, '');
  const vpnPart = cleanVpn ? ` vpn-instance ${cleanVpn}` : '';
  const addr = `  ${isIpv6 ? 'ipv6' : 'ipv4'}-address ${collectorAddr} port ${collectorPort}${vpnPart}${securityMode === 'tls' ? ' tls' : ''}`;
  const src = srcIp && isIpAddressLiteral(srcIp) ? `  source-address ${srcIp}` : '';
  const isV3 = flavour === 'h3c_v3';
  return [
    `# 华三 Comware V7 gRPC Dial-out (${isV3 ? '三层 JSON v3' : '二层 JSON v2'}) 官方标准配置脚本`,
    `# 目标接收器: ${collectorAddr}:${collectorPort}  |  采样周期: ${sampleSec}s${cleanVpn ? `  |  VPN 实例: ${cleanVpn}` : ''}`,
    warn, ...(isV3 ? ['# [v3 编码提示] Comware V7 三层模型需显式声明 encoding json，确保推送标准 JSON 负载。'] : []),
    'system-view', ...(securityMode === 'tls' ? ['grpc pki domain nexora_telemetry_pki'] : []), 'grpc enable',
    ...(isV3 ? ['grpc data-model 3-layer'] : []), 'telemetry',
    ` sensor-group ${sensorGroup}`, ...activePaths.map((p) => `  sensor path ${p}`), ' quit',
    ` destination-group ${destGroup}`, addr, ' quit',
    ` subscription ${subName}`, src, ...(isV3 ? ['  encoding json'] : []), `  sensor-group ${sensorGroup} sample-interval ${sampleSec}`,
    `  destination-group ${destGroup}`, ' quit', 'quit', '# ── 设备侧状态核验命令 ──', '# display telemetry subscription', '# display grpc',
  ].filter(Boolean).join('\n');
}

const SENSOR_CATS: Array<[RegExp, string, boolean, string]> = [
  [/cpu|memor|procsys|wdsysmon/, '系统性能', true, 'bg-sky-500/10 text-sky-700 dark:text-sky-300'],
  [/ifstatistics|common-statistics|mib-statistics|ifmgr\/(?:statistics|interfaces)|interfaces-ios-xe-oper|infra-statsd-oper|sys\/intf|\/interface$/, '接口状态与流量', true, 'bg-cyan-500/10 text-cyan-800 dark:text-cyan-300'],
  [/optical|transceiver/, '光模块 DDM', false, 'bg-violet-500/10 text-violet-700 dark:text-violet-300'],
  [/buffer|qos|pfc/, 'QoS 缓存 / PFC', false, 'bg-amber-500/10 text-amber-800 dark:text-amber-300'],
  [/temperature|fan|physicalentit|environment-ios-xe-oper|envmon-oper|^sys\/ch$/, '硬件环境', false, 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'],
  [/session|wlan/, '安全 / 无线业务', false, 'bg-rose-500/10 text-rose-700 dark:text-rose-300'],
];

const sensorPathCategory = (path: string) => {
  const hit = SENSOR_CATS.find(([re]) => re.test(path.toLowerCase()));
  return hit ? { label: hit[1], isCore: hit[2], tone: hit[3] } : { label: '设备能力 / 日志', isCore: false, tone: 'bg-slate-500/10 text-slate-600 dark:text-slate-300' };
};

interface PathSummaryItem { path: string; metrics: string[]; }
function templatePathSummaries(template?: TelemetrySubscriptionTemplate): PathSummaryItem[] {
  if (!template || !Array.isArray(template.metric_mappings)) return [];
  const byPath = new Map<string, string[]>();
  for (const m of template.metric_mappings) {
    const raw = typeof m.source_path === 'string' ? m.source_path.trim() : '';
    if (!raw || !/^[A-Za-z0-9_./:-]{1,512}$/.test(raw)) continue;
    const mk = typeof m.metric_key === 'string' ? m.metric_key.trim() : '';
    const list = byPath.get(raw) || [];
    if (mk && !list.includes(mk)) list.push(mk);
    byPath.set(raw, list);
  }
  return Array.from(byPath.entries()).map(([path, metrics]) => ({ path, metrics }));
}

const CLI_MODE_TABS: Array<[TelemetryCliPreviewMode, string]> = [
  ['auto', '跟随协议档'], ['huawei', '华为 VRP8'], ['huawei_v600', '华为 V600'],
  ['h3c_v2', '华三 v2'], ['h3c_v3', '华三 v3'], ['cisco_iosxe', '思科 IOS-XE'],
  ['cisco_nxos', '思科 NX-OS'], ['cisco_iosxr', '思科 IOS-XR'],
];

const DEVICE_PICKER_PAGE_SIZE = 6;
const EMPTY_TLS = { name: '', ca: '', cert: '', key: '', fp: '' };
const EMPTY_TPL = { profileId: '', key: '', version: '1', series: '100', interval: '10', mappings: '[]' };

const TelemetryControlSetupPanel: React.FC<Props> = ({ devices, profiles, canManage, onChanged, onSimulated, onNavigateSubPage }) => {
  const [collectors, setCollectors] = useState<TelemetryCollectorOption[]>([]);
  const [templates, setTemplates] = useState<TelemetrySubscriptionTemplate[]>([]);
  const [tlsProfiles, setTlsProfiles] = useState<TelemetryTlsProfile[]>([]);
  const [resourceIssue, setResourceIssue] = useState('');
  const [saving, setSaving] = useState(false);
  const [publishingId, setPublishingId] = useState('');
  const [editingTemplateId, setEditingTemplateId] = useState('');
  const [notice, setNotice] = useState<Notice | null>(null);
  const [deviceId, setDeviceId] = useState('');
  const [vendorFilter, setVendorFilter] = useState<'all' | 'h3c' | 'huawei' | 'cisco'>('all');
  const [deviceQuery, setDeviceQuery] = useState('');
  const [devicePage, setDevicePage] = useState(1);
  const [profileId, setProfileId] = useState('');
  const [collectorId, setCollectorId] = useState('');
  const [securityMode, setSecurityMode] = useState<'no_tls' | 'tls'>('no_tls');
  const [tlsProfileId, setTlsProfileId] = useState('');
  const [deviceSourceAddress, setDeviceSourceAddress] = useState('');
  const [allowedSources, setAllowedSources] = useState('');
  const [templateId, setTemplateId] = useState('');
  const [subscriptionName, setSubscriptionName] = useState('官方标准遥测订阅');
  const [intervalSeconds, setIntervalSeconds] = useState('10');
  const [selectedPaths, setSelectedPaths] = useState<string[]>([]);
  const [autoEnable, setAutoEnable] = useState(true);
  const [autoSimulate, setAutoSimulate] = useState(false);
  const [cliPreviewMode, setCliPreviewMode] = useState<TelemetryCliPreviewMode>('auto');
  const [huaweiEncoding, setHuaweiEncoding] = useState<'json' | 'gpb'>('json');
  const [h3cVpnInstance, setH3cVpnInstance] = useState('');
  const [tplForm, setTplForm] = useState(EMPTY_TPL);
  const [tlsForm, setTlsForm] = useState(EMPTY_TLS);
  const [showAdvancedPanel, setShowAdvancedPanel] = useState(false);
  const [advancedTab, setAdvancedTab] = useState<'tls' | 'template'>('tls');
  useEffect(() => {
    const ac = new AbortController();
    setResourceIssue('');
    void Promise.allSettled([getTelemetryCollectors(ac.signal), getTelemetryTemplates(ac.signal), getTelemetryTlsProfiles(ac.signal)]).then(([cRes, tRes, tlsRes]) => {
      if (ac.signal.aborted) return;
      const issues: string[] = [];
      if (cRes.status === 'fulfilled') {
        const list = (cRes.value.items || []).filter((i) => i.collector_type === 'LOCAL' && i.enabled !== false && i.enabled !== 0);
        setCollectors(list);
        if (list[0]) setCollectorId((cur) => cur || list[0].id);
      } else issues.push('采集器列表加载失败');
      if (tRes.status === 'fulfilled') setTemplates(tRes.value.items || []); else issues.push('订阅模板加载失败');
      if (tlsRes.status === 'fulfilled') setTlsProfiles(tlsRes.value.items || []); else issues.push('TLS 凭据引用加载失败');
      setResourceIssue(issues.join('；'));
    });
    return () => ac.abort();
  }, []);
  const supportedDevices = useMemo(() => devices.filter((d) => Boolean(d.asset_id) && !d.is_unmanaged && ['huawei', 'h3c', 'cisco'].includes(telemetryVendorKey(d.vendor))), [devices]);
  const selectableDevices = useMemo(() => supportedDevices.filter((d) => getDeviceTelemetrySupport(d).supported), [supportedDevices]);
  const visibleDevices = useMemo(() => {
    const q = deviceQuery.trim().toLowerCase();
    return supportedDevices.filter((d) => (vendorFilter === 'all' || telemetryVendorKey(d.vendor) === vendorFilter)
      && (!q || [d.hostname, d.ip_address, d.model, d.vendor, d.asset_tag, d.version, d.site].filter(Boolean).join(' ').toLowerCase().includes(q)));
  }, [supportedDevices, vendorFilter, deviceQuery]);
  const totalDevicePages = Math.max(1, Math.ceil(visibleDevices.length / DEVICE_PICKER_PAGE_SIZE));
  const safeDevicePage = Math.min(devicePage, totalDevicePages);
  const pagedDevices = useMemo(() => visibleDevices.slice((safeDevicePage - 1) * DEVICE_PICKER_PAGE_SIZE, safeDevicePage * DEVICE_PICKER_PAGE_SIZE), [visibleDevices, safeDevicePage]);
  const publishedTemplates = useMemo(() => templates.filter((t) => t.status === 'PUBLISHED'), [templates]);
  const selectedDevice = supportedDevices.find((d) => d.id === deviceId);
  const selectedProfile = profiles.find((p) => p.id === profileId);
  const selectedTemplate = publishedTemplates.find((t) => t.id === templateId);
  const activeTlsProfiles = tlsProfiles.filter((p) => p.status === 'ACTIVE');
  const selectedCollector = collectors.find((i) => i.id === collectorId) || collectors[0];
  const pathSummaries = useMemo(() => templatePathSummaries(selectedTemplate), [selectedTemplate]);
  const handleSelectProfile = (nextProfileId: string) => {
    setProfileId(nextProfileId);
    setTplForm((f) => ({ ...f, profileId: nextProfileId }));
    const match = publishedTemplates.find((t) => t.profile_id === nextProfileId) || publishedTemplates[0];
    setTemplateId(match?.id || '');
    if (match) { setIntervalSeconds(String(Math.max(10, match.default_interval_seconds || 10))); setSelectedPaths(templatePathSummaries(match).map((i) => i.path)); }
    else setSelectedPaths([]);
  };
  const handleSelectDevice = (nextDeviceId: string) => {
    const dev = supportedDevices.find((d) => d.id === nextDeviceId);
    if (!dev || !getDeviceTelemetrySupport(dev).supported) return;
    setDeviceId(nextDeviceId);
    setCollectorId((cur) => cur || collectors[0]?.id || 'telemetry-collector-local');
    const ip = String(dev.ip_address || '').trim();
    if (ip) { setDeviceSourceAddress(ip); setAllowedSources(ip); }
    const best = findBestProfileForDevice(profiles, dev);
    if (best) handleSelectProfile(best.id);
  };
  useEffect(() => {
    if (!deviceId && selectableDevices.length > 0 && profiles.length > 0) handleSelectDevice(selectableDevices[0].id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectableDevices, profiles, publishedTemplates, collectors]);
  useEffect(() => {
    if (!deviceId) return;
    const ac = new AbortController();
    void getTelemetryDeviceConfig(deviceId, ac.signal).then((cfg) => {
      if (ac.signal.aborted || !cfg) return;
      if (cfg.profile_id) handleSelectProfile(cfg.profile_id);
      if (cfg.collector_id) setCollectorId(cfg.collector_id);
      setSecurityMode(cfg.tls_profile_id ? 'tls' : 'no_tls');
      setTlsProfileId(cfg.tls_profile_id || '');
      if (cfg.device_source_address) setDeviceSourceAddress(cfg.device_source_address);
      if (cfg.allowed_sources?.length) setAllowedSources(cfg.allowed_sources.join(', '));
    }).catch(() => undefined);
    return () => ac.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [deviceId]);
  useEffect(() => {
    if (!selectedTemplate) return;
    setIntervalSeconds(String(Math.max(10, selectedTemplate.default_interval_seconds || 10)));
    setSelectedPaths(templatePathSummaries(selectedTemplate).map((i) => i.path));
  }, [selectedTemplate]);
  const togglePath = (p: string) => setSelectedPaths((cur) => cur.includes(p) ? cur.filter((i) => i !== p) : [...cur, p]);
  const effectiveCliFlavour: TelemetryCliFlavour = useMemo(() => {
    if (cliPreviewMode !== 'auto') return cliPreviewMode;
    const pk = String(selectedProfile?.profile_key || '').toLowerCase();
    const ak = String(selectedProfile?.adapter_key || pk).toLowerCase();
    if (pk === 'cisco_iosxe_mdt_grpc' || pk.includes('iosxe')) return 'cisco_iosxe';
    if (pk === 'cisco_nxos_mdt_grpc' || pk.includes('nxos')) return 'cisco_nxos';
    if (pk === 'cisco_iosxr_mdt_grpc' || pk.includes('iosxr')) return 'cisco_iosxr';
    if (ak.includes('cisco')) return 'cisco_iosxe';
    if (pk === 'huawei_v600_campus_grpc_json' || pk.includes('v600')) return 'huawei_v600';
    if (ak.includes('huawei')) return 'huawei';
    return ak.includes('v3') ? 'h3c_v3' : 'h3c_v2';
  }, [cliPreviewMode, selectedProfile]);
  const isEndpointReady = collectorEndpointConfigured(selectedCollector) && isIpAddressLiteral(selectedCollector!.target_address);
  const collectorDisplayAddr = isEndpointReady ? selectedCollector!.target_address.trim() : UNCONFIGURED_TELEMETRY_ENDPOINT_PLACEHOLDER;
  const collectorDisplayPort = isEndpointReady ? Number(selectedCollector!.grpc_port) : selectedCollector?.grpc_port || 10051;
  const cliPreview = useMemo(() => buildTelemetryCliScript({
    flavour: effectiveCliFlavour, collectorAddr: collectorDisplayAddr, collectorPort: collectorDisplayPort,
    endpointConfigured: isEndpointReady, sampleSec: Math.max(5, Number(intervalSeconds) || 10),
    srcIp: deviceSourceAddress.trim() || selectedDevice?.ip_address || '', securityMode,
    templateKey: selectedTemplate?.template_key, subscriptionName, selectedPaths, huaweiEncoding, h3cVpnInstance,
  }), [collectorDisplayAddr, collectorDisplayPort, deviceSourceAddress, effectiveCliFlavour, h3cVpnInstance, huaweiEncoding, intervalSeconds, isEndpointReady, securityMode, selectedDevice?.ip_address, selectedPaths, selectedTemplate?.template_key, subscriptionName]);
  const copyCliPreview = async () => {
    try { await navigator.clipboard.writeText(cliPreview); setNotice({ kind: 'success', message: '官方 CLI 配置脚本已复制到剪贴板！' }); }
    catch { setNotice({ kind: 'error', message: '无法访问剪贴板，请手动选择并复制右侧脚本。' }); }
  };
  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const err = (message: string) => { setNotice({ kind: 'error', message }); };
    const targetCollectorId = collectorId || collectors[0]?.id || 'telemetry-collector-local';
    if (!selectedDevice || !selectedProfile || !targetCollectorId || !selectedTemplate) return err('请确认已选择设备、协议档和监控模板。');
    if (!selectedPaths.length) return err('请至少勾选一条需要采集的 Sensor Path。');
    const interval = Number(intervalSeconds);
    const minInterval = Math.max(5, selectedProfile.min_interval_seconds || 5);
    if (!Number.isInteger(interval) || interval < minInterval) return err(`采样周期不能低于 ${minInterval} 秒。`);
    const sourceAddress = (deviceSourceAddress.trim() || selectedDevice.ip_address || '').trim();
    if (sourceAddress && !isIpAddressLiteral(sourceAddress)) return err('设备上送源 IP 格式不正确。');
    const rawAllowed = parseList(allowedSources);
    const allowedSourceList = rawAllowed.length ? rawAllowed : sourceAddress ? [sourceAddress] : [];
    if (!allowedSourceList.length || allowedSourceList.some((i) => !isIpAddressLiteral(i))) return err('接收端白名单需包含至少一个有效的设备来源 IP。');
    if (securityMode === 'tls' && !tlsProfileId) return err('启用 TLS 双向证书模式时请选择一项 TLS 客户端证书配置，或切换为无 TLS 直连模式。');
    setSaving(true); setNotice(null);
    try {
      const current = await getTelemetryDeviceConfig(selectedDevice.id);
      const configPayload: TelemetryDeviceConfig = {
        profile_id: selectedProfile.id, collector_id: targetCollectorId, credential_id: current?.credential_id || null,
        tls_profile_id: securityMode === 'tls' ? tlsProfileId || null : null, device_source_address: sourceAddress || null,
        allowed_sources: allowedSourceList, enabled: autoEnable, revision: current?.revision || 1,
      };
      await saveTelemetryDeviceConfig(selectedDevice.id, configPayload);
      const createdSub = await createTelemetrySubscription(selectedDevice.id, {
        name: subscriptionName.trim(), template_id: selectedTemplate.id, template_version: selectedTemplate.version,
        interval_seconds: interval, path_filters: selectedPaths.length === pathSummaries.length ? [] : selectedPaths,
      });
      if (autoEnable && autoSimulate) {
        const sim = await simulateTelemetrySubscription(createdSub.id);
        onSimulated?.(sim);
        setNotice({ kind: 'success', message: `已完成「${selectedDevice.hostname || selectedDevice.ip_address}」订阅创建、启用及官方 ${sim.wire_format} 模拟演练！共生成 ${sim.active_series} 条隔离演练样本（已打标 simulated="true"，不污染生产运行态）。` });
      } else if (autoEnable) {
        await runTelemetrySubscriptionAction(createdSub.id, 'enable');
        setNotice({ kind: 'success', message: `设备配置与订阅「${createdSub.name}」已保存并启用！请将右侧 CLI 脚本刷入设备，或点击下方列表的「模拟推流」验证解析链路。` });
      } else {
        setNotice({ kind: 'success', message: `设备配置与停用订阅「${createdSub.name}」已保存。` });
      }
      onChanged();
    } catch (reason) { setNotice({ kind: 'error', message: errorText(reason, 'Telemetry 配置或订阅创建失败。') }); }
    finally { setSaving(false); }
  };
  const saveTemplate = async (event: FormEvent) => {
    event.preventDefault();
    try {
      const mappings = JSON.parse(tplForm.mappings);
      if (!Array.isArray(mappings)) throw new Error('指标映射必须是 JSON 数组。');
      setSaving(true);
      const saved = editingTemplateId
        ? await updateTelemetryTemplateDraft(editingTemplateId, { metric_mappings: mappings, estimated_series: Number(tplForm.series), default_interval_seconds: Number(tplForm.interval) })
        : await createTelemetryTemplate({ profile_id: tplForm.profileId, template_key: tplForm.key.trim(), version: Number(tplForm.version), metric_mappings: mappings, estimated_series: Number(tplForm.series), default_interval_seconds: Number(tplForm.interval) });
      setTemplates((cur) => editingTemplateId ? cur.map((i) => i.id === saved.id ? saved : i) : [saved, ...cur.filter((i) => i.id !== saved.id)]);
      setEditingTemplateId(''); setTplForm((f) => ({ ...f, key: '', mappings: '[]' }));
      setNotice({ kind: 'success', message: '自定义模板草稿已保存。' });
    } catch (reason) { setNotice({ kind: 'error', message: errorText(reason, '模板 JSON 或字段校验失败。') }); }
    finally { setSaving(false); }
  };
  const publishTemplate = async (id: string) => {
    setPublishingId(id); setNotice(null);
    try {
      const pub = await publishTelemetryTemplate(id);
      setTemplates((cur) => cur.map((i) => i.id === id ? pub : i));
      setNotice({ kind: 'success', message: '模板已发布，可以直接在上方选用。' });
    } catch (reason) { setNotice({ kind: 'error', message: errorText(reason, '模板发布失败。') }); }
    finally { setPublishingId(''); }
  };
  const startEditTemplate = (tpl: TelemetrySubscriptionTemplate) => {
    setEditingTemplateId(tpl.id);
    setTplForm({ profileId: tpl.profile_id, key: tpl.template_key, version: String(tpl.version || 1), series: String(tpl.estimated_series || 100), interval: String(tpl.default_interval_seconds || 10), mappings: JSON.stringify(tpl.metric_mappings || [], null, 2) });
    setAdvancedTab('template'); setShowAdvancedPanel(true);
  };
  const saveTlsProfile = async (event: FormEvent) => {
    event.preventDefault(); setSaving(true); setNotice(null);
    try {
      const created = await createTelemetryTlsProfile({ name: tlsForm.name.trim(), ca_certificate_ref: tlsForm.ca.trim(), client_certificate_ref: tlsForm.cert.trim(), encrypted_private_key_ref: tlsForm.key.trim(), fingerprint: tlsForm.fp.trim() });
      setTlsProfiles((cur) => [...cur, created]);
      if (securityMode === 'tls') setTlsProfileId(created.id);
      setTlsForm(EMPTY_TLS);
      setNotice({ kind: 'success', message: 'TLS 凭据引用已登记，可直接用于 TLS 双向证书模式。' });
    } catch (reason) { setNotice({ kind: 'error', message: errorText(reason, 'TLS 凭据引用登记失败。') }); }
    finally { setSaving(false); }
  };
  const vendorCounts = useMemo(() => ({
    all: supportedDevices.length,
    h3c: supportedDevices.filter((d) => telemetryVendorKey(d.vendor) === 'h3c').length,
    huawei: supportedDevices.filter((d) => telemetryVendorKey(d.vendor) === 'huawei').length,
    cisco: supportedDevices.filter((d) => telemetryVendorKey(d.vendor) === 'cisco').length,
  }), [supportedDevices]);
  return (
    <section className="space-y-4 rounded-2xl border border-[var(--card-border)] bg-[var(--card-bg)] p-4 shadow-sm md:p-5">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--card-border)] pb-3.5">
        <div>
          <h2 className="flex items-center gap-2 text-sm font-extrabold text-[var(--app-text)]"><Radio size={16} className="text-cyan-700" />快速开通设备 Telemetry 订阅（华为 VRP/V600 · 华三 Comware V7 · 思科 IOS-XE/NX-OS/IOS-XR）</h2>
          <p className="mt-1 text-xs text-[var(--muted-text)]">通过关键词检索或厂商筛选点选设备，自动匹配官方协议档、已发布监控模板与源 IP 白名单，右侧同步生成官方 CLI 脚本。</p>
        </div>
        {onNavigateSubPage && (
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" onClick={() => onNavigateSubPage('protocols')} className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-600/30 bg-cyan-500/10 px-2.5 py-1.5 text-[11px] font-bold text-cyan-800 transition hover:bg-cyan-500/20 dark:text-cyan-300"><ShieldCheck size={13} />查看内置协议与三厂商支持型号库</button>
            <button type="button" onClick={() => onNavigateSubPage('subscriptions')} className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--card-border)] bg-black/[0.02] px-2.5 py-1.5 text-[11px] font-bold text-[var(--app-text)] transition hover:bg-black/[0.05] dark:bg-white/[0.04]">进入订阅管理与推流测试</button>
          </div>
        )}
      </div>
      {notice && <div role={notice.kind === 'error' ? 'alert' : 'status'} className={`rounded-xl border px-3.5 py-2.5 text-xs ${notice.kind === 'error' ? 'border-rose-200 bg-rose-50 text-rose-700' : notice.kind === 'info' ? 'border-sky-200 bg-sky-50 text-sky-800' : 'border-emerald-200 bg-emerald-50 text-emerald-700'}`}>{notice.message}</div>}
      {resourceIssue && <p role="status" className="text-[11px] text-amber-700">{resourceIssue}</p>}
      <div className="grid gap-5 xl:grid-cols-12">
        <form onSubmit={handleSubmit} className="space-y-4 xl:col-span-7">
          <div className="rounded-xl border border-[var(--card-border)] bg-black/[0.015] p-3.5 dark:bg-white/[0.02]">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-xs font-extrabold text-[var(--app-text)]"><span className="flex h-5 w-5 items-center justify-center rounded-full bg-cyan-700 text-[10px] font-bold text-white">1</span>检索并点选目标设备（支持按主机名 / IP / 型号快速过滤）</span>
              {selectedDevice && <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[11px] font-bold text-emerald-800 dark:border-emerald-500/30 dark:bg-emerald-950/30 dark:text-emerald-300"><CheckCircle2 size={12} />当前已选：{selectedDevice.hostname || selectedDevice.asset_tag} ({selectedDevice.ip_address})</span>}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative min-w-0 flex-1 sm:min-w-[220px]">
                <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[var(--muted-text)]" />
                <input type="text" value={deviceQuery} onChange={(e) => { setDeviceQuery(e.target.value); setDevicePage(1); }} placeholder="搜索主机名、管理 IP、型号 (如 S6850 / CE6885 / Catalyst 9300 / Nexus 9300)..." aria-label="搜索 Telemetry 设备" className="h-9 w-full rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] pl-8 pr-8 text-xs text-[var(--app-text)] outline-none transition focus:border-cyan-600 focus:ring-2 focus:ring-cyan-500/15" />
                {deviceQuery && <button type="button" onClick={() => { setDeviceQuery(''); setDevicePage(1); }} className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--muted-text)] hover:text-[var(--app-text)]" title="清空搜索"><X size={13} /></button>}
              </div>
              <div className="flex flex-wrap items-center gap-1">
                {([['all', `全部 (${vendorCounts.all})`], ['h3c', `华三 H3C (${vendorCounts.h3c})`], ['huawei', `华为 Huawei (${vendorCounts.huawei})`], ['cisco', `思科 Cisco (${vendorCounts.cisco})`]] as const).map(([key, label]) => (
                  <button key={key} type="button" onClick={() => { setVendorFilter(key); setDevicePage(1); }} className={`h-9 rounded-xl px-2.5 text-[11px] font-semibold transition ${vendorFilter === key ? 'bg-cyan-700 text-white shadow-2xs' : 'border border-[var(--card-border)] bg-[var(--card-bg)] text-[var(--muted-text)] hover:text-[var(--app-text)]'}`}>{label}</button>
                ))}
              </div>
            </div>
            {pagedDevices.length > 0 ? (
              <div className="nx-scroll-hint-x mt-2.5 overflow-x-auto rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)]">
                <table className="w-full min-w-[540px] text-left text-xs">
                  <thead className="bg-black/[0.025] text-[10px] font-bold text-[var(--muted-text)] dark:bg-white/[0.035]">
                    <tr><th className="w-10 px-3 py-2 text-center">选择</th><th className="nx-mobile-sticky-col px-3 py-2">设备主机名</th><th className="px-3 py-2">管理 IP</th><th className="px-3 py-2">厂商</th><th className="px-3 py-2">设备型号</th><th className="px-3 py-2">软件版本</th></tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--card-border)]">
                    {pagedDevices.map((d) => {
                      const isSel = d.id === deviceId;
                      const vk = telemetryVendorKey(d.vendor);
                      const sup = getDeviceTelemetrySupport(d);
                      const dis = !canManage || !sup.supported;
                      return (
                        <tr key={d.id} onClick={() => !dis && handleSelectDevice(d.id)} className={`transition ${!sup.supported ? 'cursor-not-allowed bg-slate-50/70 opacity-70 dark:bg-slate-900/40' : isSel ? 'cursor-pointer bg-cyan-50/80 dark:bg-cyan-950/35' : 'cursor-pointer hover:bg-black/[0.02] dark:hover:bg-white/[0.03]'}`}>
                          <td className="px-3 py-2 text-center"><input type="radio" name="telemetry-target-device" checked={isSel} disabled={dis} onChange={() => handleSelectDevice(d.id)} aria-label={`选择设备 ${d.hostname || d.ip_address}`} className="h-3.5 w-3.5 accent-cyan-700 disabled:cursor-not-allowed" /></td>
                          <td className="nx-mobile-sticky-col px-3 py-2 font-bold text-[var(--app-text)]">
                            <span className="inline-flex items-center gap-1.5"><span className={`h-2 w-2 shrink-0 rounded-full ${d.status === 'online' ? 'bg-emerald-500' : 'bg-slate-400'}`} />{d.hostname || d.asset_tag || d.id}</span>
                            {!sup.supported && sup.reason && <span className="mt-1 inline-flex rounded-md border border-amber-300/80 bg-amber-50 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800 dark:border-amber-500/40 dark:bg-amber-950/40 dark:text-amber-300">{sup.reason}</span>}
                          </td>
                          <td className="px-3 py-2 font-mono text-[11px] text-[var(--app-text)]">{d.ip_address || '—'}</td>
                          <td className="px-3 py-2"><span className={`inline-flex rounded-md px-1.5 py-0.5 text-[10px] font-bold ${vk === 'huawei' ? 'bg-indigo-500/10 text-indigo-700 dark:text-indigo-300' : vk === 'cisco' ? 'bg-blue-500/10 text-blue-700 dark:text-blue-300' : 'bg-cyan-500/10 text-cyan-800 dark:text-cyan-300'}`}>{vk === 'huawei' ? '华为 Huawei' : vk === 'cisco' ? '思科 Cisco' : '华三 H3C'}</span></td>
                          <td className="px-3 py-2 font-mono text-[11px] font-semibold text-[var(--app-text)]">{d.model || '通用型号'}</td>
                          <td className="px-3 py-2 font-mono text-[11px] text-[var(--muted-text)]">{d.version || '—'}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
                <Pagination currentPage={safeDevicePage} totalItems={visibleDevices.length} itemsPerPage={DEVICE_PICKER_PAGE_SIZE} onPageChange={setDevicePage} language="zh" itemLabel="台设备" />
              </div>
            ) : (
              <div className="mt-2.5 flex items-center justify-center gap-2 rounded-xl border border-dashed border-[var(--card-border)] bg-[var(--card-bg)] py-6 text-xs text-[var(--muted-text)]"><Server size={15} /><span>没有匹配「{deviceQuery || (vendorFilter === 'huawei' ? '华为' : vendorFilter === 'cisco' ? '思科' : '华三')}」的纳管设备</span></div>
            )}
            <div className="mt-3 border-t border-[var(--card-border)] pt-3">
              <label className={labelClass}>
                <span>已自动匹配的 Telemetry 协议档（支持华为 VRP8/V600、华三 v2/v3、思科 IOS-XE/NX-OS/IOS-XR）</span>
                <select className={fieldClass} value={profileId} onChange={(e) => handleSelectProfile(e.target.value)} disabled={!canManage} required>
                  <option value="">选择协议档…</option>
                  {profiles.filter((p) => !selectedDevice || canChooseProfile(p, selectedDevice)).map((p) => <option key={p.id} value={p.id}>{protocolOptionLabel(p)}</option>)}
                </select>
              </label>
            </div>
          </div>
          <div className="rounded-xl border border-[var(--card-border)] bg-black/[0.015] p-3.5 dark:bg-white/[0.02]">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-xs font-extrabold text-[var(--app-text)]"><span className="flex h-5 w-5 items-center justify-center rounded-full bg-cyan-700 text-[10px] font-bold text-white">2</span>监控模板、采样周期与传感器路径 (Sensor Paths)</span>
              <div className="flex items-center gap-1">
                <span className="text-[10px] text-[var(--muted-text)]">快捷周期：</span>
                {['10', '30', '60'].map((sec) => <button key={sec} type="button" onClick={() => setIntervalSeconds(sec)} className={`rounded-md px-2 py-0.5 text-[10px] font-bold transition ${intervalSeconds === sec ? 'bg-cyan-700 text-white' : 'border border-[var(--card-border)] bg-[var(--card-bg)] text-[var(--muted-text)] hover:text-[var(--app-text)]'}`}>{sec}s</button>)}
              </div>
            </div>
            <div className="grid gap-3 sm:grid-cols-3">
              <label className={`${labelClass} sm:col-span-2`}>
                <span>官方监控模板</span>
                <select className={fieldClass} value={templateId} onChange={(e) => setTemplateId(e.target.value)} disabled={!canManage} required>
                  <option value="">选择已发布监控模板…</option>
                  {publishedTemplates.filter((t) => !profileId || t.profile_id === profileId).map((t) => <option key={t.id} value={t.id}>{templateFriendlyLabel(t)}</option>)}
                </select>
              </label>
              <label className={labelClass}>
                <span>采样周期（秒）</span>
                <input className={fieldClass} type="number" min={Math.max(5, selectedProfile?.min_interval_seconds || 5)} value={intervalSeconds} onChange={(e) => setIntervalSeconds(e.target.value)} disabled={!canManage} required />
              </label>
            </div>
            {pathSummaries.length > 0 && (
              <div className="mt-3">
                <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 text-[11px]">
                  <span className="font-semibold text-[var(--app-text)]">勾选需要订阅的传感器路径（已选 {selectedPaths.length} / {pathSummaries.length}）</span>
                  <div className="flex items-center gap-2">
                    <button type="button" onClick={() => setSelectedPaths(pathSummaries.filter((p) => sensorPathCategory(p.path).isCore).map((p) => p.path))} className="rounded-md border border-[var(--card-border)] bg-[var(--card-bg)] px-2 py-0.5 text-[10px] font-semibold text-[var(--app-text)] hover:bg-black/[0.04]">仅选基础性能+接口</button>
                    <button type="button" onClick={() => setSelectedPaths(selectedPaths.length === pathSummaries.length ? [] : pathSummaries.map((p) => p.path))} className="text-[11px] font-semibold text-cyan-700 hover:underline">{selectedPaths.length === pathSummaries.length ? '取消全选' : '全选路径'}</button>
                  </div>
                </div>
                <div className="max-h-64 overflow-auto rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)]">
                  <table className="w-full text-left text-[11px]">
                    <thead className="sticky top-0 bg-slate-50 text-[10px] font-bold text-[var(--muted-text)] dark:bg-slate-900">
                      <tr><th className="w-10 px-3 py-1.5 text-center">订阅</th><th className="whitespace-nowrap px-3 py-1.5">监控维度</th><th className="px-3 py-1.5">传感器路径 (Sensor Path)</th><th className="px-3 py-1.5">映射 Prometheus 指标</th></tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--card-border)]">
                      {pathSummaries.map((item) => {
                        const checked = selectedPaths.includes(item.path);
                        const cat = sensorPathCategory(item.path);
                        return (
                          <tr key={item.path} onClick={() => togglePath(item.path)} className={`cursor-pointer transition ${checked ? 'bg-cyan-50/50 dark:bg-cyan-950/20' : 'opacity-65 hover:bg-black/[0.015]'}`}>
                            <td className="px-3 py-2 text-center"><input type="checkbox" checked={checked} onChange={() => togglePath(item.path)} onClick={(e) => e.stopPropagation()} className="rounded border-slate-300 text-cyan-700" /></td>
                            <td className="whitespace-nowrap px-3 py-2"><span className={`inline-flex whitespace-nowrap rounded px-1.5 py-0.5 text-[10px] font-bold ${cat.tone}`}>{cat.label}</span></td>
                            <td className="whitespace-nowrap px-3 py-2 font-mono font-bold text-[var(--app-text)]">{item.path}</td>
                            <td className="px-3 py-2 text-[var(--muted-text)]">{item.metrics.join('、')}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
          <div className="rounded-xl border border-[var(--card-border)] bg-black/[0.015] p-3.5 dark:bg-white/[0.02]">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-xs font-extrabold text-[var(--app-text)]"><span className="flex h-5 w-5 items-center justify-center rounded-full bg-cyan-700 text-[10px] font-bold text-white">3</span>连接安全与源地址（默认自动匹配设备管理 IP）</span>
              <div className="inline-flex rounded-lg border border-[var(--card-border)] bg-[var(--card-bg)] p-0.5 text-[11px]">
                <button type="button" onClick={() => setSecurityMode('no_tls')} className={`rounded-md px-2.5 py-1 font-semibold transition ${securityMode === 'no_tls' ? 'bg-cyan-700 text-white' : 'text-[var(--muted-text)]'}`}>无 TLS 直连 (no-tls · 推荐)</button>
                <button type="button" onClick={() => setSecurityMode('tls')} className={`rounded-md px-2.5 py-1 font-semibold transition ${securityMode === 'tls' ? 'bg-cyan-700 text-white' : 'text-[var(--muted-text)]'}`}>TLS 双向证书</button>
              </div>
            </div>
            <div className="grid gap-3 sm:grid-cols-3">
              <label className={labelClass}><span>订阅名称</span><input className={fieldClass} value={subscriptionName} onChange={(e) => setSubscriptionName(e.target.value)} disabled={!canManage} required maxLength={160} /></label>
              <label className={labelClass}><span>设备上送源 IP</span><input className={fieldClass} value={deviceSourceAddress} onChange={(e) => { setDeviceSourceAddress(e.target.value); if (!allowedSources || allowedSources === deviceSourceAddress) setAllowedSources(e.target.value); }} placeholder="例如 10.254.0.6" disabled={!canManage} /></label>
              <label className={labelClass}><span>接收端允许来源 IP 白名单</span><input className={fieldClass} value={allowedSources} onChange={(e) => setAllowedSources(e.target.value)} placeholder="多个 IP 用逗号分隔" disabled={!canManage} required /></label>
            </div>
            {securityMode === 'tls' && (
              <div className="mt-3 space-y-2">
                <div className={labelClass}>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <label htmlFor="telemetry-tls-profile-select">TLS 客户端证书配置</label>
                    <button type="button" onClick={() => { setAdvancedTab('tls'); setShowAdvancedPanel(true); }} className="text-[11px] font-semibold text-cyan-700 hover:underline dark:text-cyan-300">+ 登记新 TLS 证书引用</button>
                  </div>
                  <select id="telemetry-tls-profile-select" className={fieldClass} value={tlsProfileId} onChange={(e) => setTlsProfileId(e.target.value)} disabled={!canManage} required>
                    <option value="">选择已登记的 TLS 客户端证书…</option>
                    {activeTlsProfiles.map((i) => <option key={i.id} value={i.id}>{i.name} ({i.fingerprint.slice(0, 12)}…)</option>)}
                  </select>
                </div>
                {activeTlsProfiles.length === 0 && <p className="text-[11px] text-amber-700 dark:text-amber-300">当前暂无已登记的 TLS 客户端证书，请点击上方「+ 登记新 TLS 证书引用」在下方高级配置区完成登记。</p>}
              </div>
            )}
            <div className="mt-3.5 flex flex-wrap items-center justify-between gap-3 border-t border-[var(--card-border)] pt-3">
              <div className="flex flex-wrap items-center gap-4 text-xs">
                <label className="inline-flex cursor-pointer items-center gap-1.5 font-semibold text-[var(--app-text)]"><input type="checkbox" checked={autoEnable} onChange={(e) => setAutoEnable(e.target.checked)} className="rounded border-slate-300 text-cyan-700" />保存后立即启用订阅</label>
                {autoEnable && <label className="inline-flex cursor-pointer items-center gap-1.5 font-semibold text-cyan-800 dark:text-cyan-300"><input type="checkbox" checked={autoSimulate} onChange={(e) => setAutoSimulate(e.target.checked)} className="rounded border-slate-300 text-cyan-700" /><Sparkles size={13} />启用后立即执行官方报文模拟推流（模拟演练 · simulated=&quot;true&quot;，不污染生产运行态）</label>}
              </div>
              <button type="submit" disabled={!canManage || saving || !selectedDevice || !selectedProfile || !selectedTemplate} className="inline-flex items-center gap-2 rounded-xl bg-cyan-700 px-4 py-2.5 text-xs font-bold text-white shadow-xs transition hover:bg-cyan-800 disabled:cursor-not-allowed disabled:opacity-50">
                {saving ? <Loader2 size={14} className="animate-spin" /> : autoEnable && autoSimulate ? <Play size={14} /> : <Plus size={14} />}
                {autoEnable && autoSimulate ? '一键开通并执行模拟推流验证' : autoEnable ? '一键保存并启用订阅' : '仅保存配置与草稿订阅'}
              </button>
            </div>
          </div>
        </form>
        <div className="flex flex-col rounded-xl border border-slate-800 bg-slate-950 p-4 text-slate-100 xl:col-span-5">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
            <div className="flex items-center gap-2">
              <Terminal size={15} className="text-cyan-400" />
              <div>
                <p className="text-xs font-extrabold text-white">设备侧官方 CLI 配置脚本生成</p>
                <p className="text-[10px] text-slate-400">支持华为 VRP8/V600、华三 Comware V7 (v2/v3) 与思科 IOS-XE / NX-OS / IOS-XR</p>
              </div>
            </div>
            <button type="button" onClick={() => void copyCliPreview()} className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-500/40 bg-cyan-500/15 px-2.5 py-1 text-[11px] font-bold text-cyan-300 transition hover:bg-cyan-500/25"><Copy size={12} />复制 CLI 脚本</button>
          </div>
          <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
            {CLI_MODE_TABS.map(([key, label]) => <button key={key} type="button" onClick={() => setCliPreviewMode(key)} className={`rounded-md px-2 py-1 text-[10px] font-semibold transition ${cliPreviewMode === key ? 'bg-cyan-600 text-white' : 'bg-slate-900 text-slate-400 hover:bg-slate-800 hover:text-slate-200'}`}>{label}</button>)}
          </div>
          {(effectiveCliFlavour === 'huawei' || effectiveCliFlavour === 'huawei_v600') && (
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900/70 px-2.5 py-1.5 text-[10px]">
              <span className="font-semibold text-slate-300">华为编码模式：</span>
              <div className="inline-flex items-center gap-1">
                <button type="button" onClick={() => setHuaweiEncoding('json')} className={`rounded px-2 py-0.5 font-semibold transition ${huaweiEncoding === 'json' ? 'bg-cyan-600 text-white' : 'bg-slate-800 text-slate-400 hover:text-slate-200'}`}>encoding json（推荐）</button>
                <button type="button" onClick={() => setHuaweiEncoding('gpb')} className={`rounded px-2 py-0.5 font-semibold transition ${huaweiEncoding === 'gpb' ? 'bg-amber-600 text-white' : 'bg-slate-800 text-slate-400 hover:text-slate-200'}`}>encoding gpb（老版 CE6800 兼容）</button>
              </div>
            </div>
          )}
          {(effectiveCliFlavour === 'h3c_v2' || effectiveCliFlavour === 'h3c_v3') && (
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900/70 px-2.5 py-1.5 text-[10px]">
              <label htmlFor="h3c-vpn-instance-input" className="font-semibold text-slate-300">华三 VPN 实例（可选）：</label>
              <input id="h3c-vpn-instance-input" type="text" value={h3cVpnInstance} onChange={(e) => setH3cVpnInstance(e.target.value)} placeholder="例如 mgmt（留空走默认路由表）" aria-label="华三 VPN 实例" className="h-6 w-full sm:w-48 rounded border border-slate-700 bg-slate-950 px-2 font-mono text-[10px] text-cyan-100 outline-none focus:border-cyan-500" />
            </div>
          )}
          <pre className="mt-3 flex-1 overflow-auto rounded-lg border border-slate-800/90 bg-slate-900/80 p-3 font-mono text-[11px] leading-relaxed text-cyan-100">{cliPreview}</pre>
          <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-[10px] text-slate-400">
            <span>接收器端点：<code className={`ml-1 ${isEndpointReady ? 'text-cyan-300' : 'text-amber-300'}`}>{collectorDisplayAddr}:{collectorDisplayPort}</code></span>
            <span>{effectiveCliFlavour === 'cisco_iosxe' ? '思科 IOS-XE periodic 单位为厘秒 (cs = 10ms)' : effectiveCliFlavour === 'h3c_v2' || effectiveCliFlavour === 'h3c_v3' ? '华三 sample-interval 单位为秒 (s)' : 'sample-interval 单位为毫秒 (ms)'}</span>
          </div>
        </div>
      </div>
      <div className="rounded-xl border border-[var(--card-border)] bg-black/[0.015] dark:bg-white/[0.02]">
        <button type="button" aria-expanded={showAdvancedPanel} onClick={() => setShowAdvancedPanel((p) => !p)} className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left transition hover:bg-black/[0.02] dark:hover:bg-white/[0.03]">
          <span className="flex items-center gap-2 text-xs font-extrabold text-[var(--app-text)]">{showAdvancedPanel ? <ChevronDown size={15} className="text-cyan-700" /> : <ChevronRight size={15} className="text-cyan-700" />}高级配置：TLS 客户端证书与自定义模板管理</span>
          <span className="text-[11px] font-medium text-[var(--muted-text)]">已登记 TLS 证书 {tlsProfiles.length} 项 · 模板总数 {templates.length} 项</span>
        </button>
        {showAdvancedPanel && (
          <div className="space-y-4 border-t border-[var(--card-border)] p-4">
            <div className="inline-flex rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] p-1">
              <button type="button" onClick={() => setAdvancedTab('tls')} className={`rounded-lg px-3 py-1.5 text-xs font-bold transition ${advancedTab === 'tls' ? 'bg-cyan-700 text-white' : 'text-[var(--muted-text)] hover:text-[var(--app-text)]'}`}>TLS 客户端证书登记 ({tlsProfiles.length})</button>
              <button type="button" onClick={() => setAdvancedTab('template')} className={`rounded-lg px-3 py-1.5 text-xs font-bold transition ${advancedTab === 'template' ? 'bg-cyan-700 text-white' : 'text-[var(--muted-text)] hover:text-[var(--app-text)]'}`}>自定义模板草稿与发布 ({templates.length})</button>
            </div>
            {advancedTab === 'tls' ? (
              <div className="grid gap-4 lg:grid-cols-12">
                <form onSubmit={saveTlsProfile} className="space-y-3 rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] p-3.5 lg:col-span-6">
                  <p className="text-xs font-extrabold text-[var(--app-text)]">登记 mTLS 客户端证书引用</p>
                  <div className="grid gap-3 sm:grid-cols-2">
                    {([
                      ['证书配置名称', 'name', '例如 dc-core-mtls', false],
                      ['客户端证书 SHA-256 指纹', 'fp', 'SHA256 十六进制指纹', false],
                      ['CA 证书引用路径', 'ca', '/etc/nexora/certs/ca.crt', false],
                      ['客户端证书引用路径', 'cert', '/etc/nexora/certs/client.crt', false],
                      ['加密私钥引用路径', 'key', '/etc/nexora/certs/client.key', true],
                    ] as const).map(([label, field, placeholder, span2]) => (
                      <label key={field} className={`${labelClass}${span2 ? ' sm:col-span-2' : ''}`}>
                        <span>{label}</span>
                        <input className={fieldClass} value={tlsForm[field]} onChange={(e) => setTlsForm((f) => ({ ...f, [field]: e.target.value }))} placeholder={placeholder} disabled={!canManage} required />
                      </label>
                    ))}
                  </div>
                  <div className="flex justify-end">
                    <button type="submit" disabled={!canManage || saving} className="inline-flex items-center gap-1.5 rounded-xl bg-cyan-700 px-3.5 py-2 text-xs font-bold text-white transition hover:bg-cyan-800 disabled:cursor-not-allowed disabled:opacity-50">{saving ? <Loader2 size={13} className="animate-spin" /> : <ShieldCheck size={13} />}登记 TLS 证书配置</button>
                  </div>
                </form>
                <div className="rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] p-3.5 lg:col-span-6">
                  <p className="text-xs font-extrabold text-[var(--app-text)]">已登记 TLS 凭据引用列表</p>
                  {tlsProfiles.length > 0 ? (
                    <div className="mt-2.5 overflow-x-auto rounded-lg border border-[var(--card-border)]">
                      <table className="w-full text-left text-[11px]">
                        <thead className="bg-black/[0.025] text-[10px] font-bold text-[var(--muted-text)] dark:bg-white/[0.035]"><tr><th className="px-3 py-2">名称</th><th className="px-3 py-2">指纹</th><th className="px-3 py-2">状态</th></tr></thead>
                        <tbody className="divide-y divide-[var(--card-border)]">
                          {tlsProfiles.map((i) => <tr key={i.id}><td className="px-3 py-2 font-semibold text-[var(--app-text)]">{i.name}</td><td className="px-3 py-2 font-mono text-[10px] text-[var(--muted-text)]">{i.fingerprint}</td><td className="px-3 py-2"><span className="inline-flex rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-700">{i.status}</span></td></tr>)}
                        </tbody>
                      </table>
                    </div>
                  ) : <p className="mt-3 text-xs text-[var(--muted-text)]">尚未登记任何 TLS 凭据引用。</p>}
                </div>
              </div>
            ) : (
              <div className="grid gap-4 lg:grid-cols-12">
                <form onSubmit={saveTemplate} className="space-y-3 rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] p-3.5 lg:col-span-6">
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-xs font-extrabold text-[var(--app-text)]">{editingTemplateId ? '编辑模板草稿' : '新建自定义订阅模板草稿'}</p>
                    {editingTemplateId && <button type="button" onClick={() => { setEditingTemplateId(''); setTplForm((f) => ({ ...EMPTY_TPL, profileId: f.profileId })); }} className="text-[11px] font-semibold text-[var(--muted-text)] hover:text-[var(--app-text)]">取消编辑</button>}
                  </div>
                  <div className="grid gap-3 sm:grid-cols-2">
                    <label className={`${labelClass} sm:col-span-2`}>
                      <span>所属协议档</span>
                      <select className={fieldClass} value={tplForm.profileId} onChange={(e) => setTplForm((f) => ({ ...f, profileId: e.target.value }))} disabled={!canManage || Boolean(editingTemplateId)} required>
                        <option value="">选择协议档…</option>
                        {profiles.map((p) => <option key={p.id} value={p.id}>{protocolOptionLabel(p)}</option>)}
                      </select>
                    </label>
                    <label className={labelClass}><span>模板标识 (template_key)</span><input className={fieldClass} value={tplForm.key} onChange={(e) => setTplForm((f) => ({ ...f, key: e.target.value }))} placeholder="custom_cisco_core" disabled={!canManage || Boolean(editingTemplateId)} required /></label>
                    <label className={labelClass}><span>版本号</span><input className={fieldClass} type="number" min={1} value={tplForm.version} onChange={(e) => setTplForm((f) => ({ ...f, version: e.target.value }))} disabled={!canManage || Boolean(editingTemplateId)} required /></label>
                    <label className={labelClass}><span>预估序列数</span><input className={fieldClass} type="number" min={1} value={tplForm.series} onChange={(e) => setTplForm((f) => ({ ...f, series: e.target.value }))} disabled={!canManage} required /></label>
                    <label className={labelClass}><span>默认采样周期（秒）</span><input className={fieldClass} type="number" min={5} value={tplForm.interval} onChange={(e) => setTplForm((f) => ({ ...f, interval: e.target.value }))} disabled={!canManage} required /></label>
                    <label className={`${labelClass} sm:col-span-2`}><span>指标映射定义 (metric_mappings JSON 数组)</span><textarea rows={4} className={`${textareaClass} font-mono text-[11px]`} value={tplForm.mappings} onChange={(e) => setTplForm((f) => ({ ...f, mappings: e.target.value }))} disabled={!canManage} required /></label>
                  </div>
                  <div className="flex justify-end">
                    <button type="submit" disabled={!canManage || saving} className="inline-flex items-center gap-1.5 rounded-xl bg-cyan-700 px-3.5 py-2 text-xs font-bold text-white transition hover:bg-cyan-800 disabled:cursor-not-allowed disabled:opacity-50">{saving ? <Loader2 size={13} className="animate-spin" /> : <Plus size={13} />}{editingTemplateId ? '更新模板草稿' : '保存模板草稿'}</button>
                  </div>
                </form>
                <div className="rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] p-3.5 lg:col-span-6">
                  <p className="text-xs font-extrabold text-[var(--app-text)]">模板清单与草稿发布</p>
                  <div className="mt-2.5 max-h-72 overflow-auto rounded-lg border border-[var(--card-border)]">
                    <table className="w-full text-left text-[11px]">
                      <thead className="sticky top-0 bg-slate-50 text-[10px] font-bold text-[var(--muted-text)] dark:bg-slate-900"><tr><th className="px-3 py-2">模板标识</th><th className="px-3 py-2">状态</th><th className="px-3 py-2 text-right">操作</th></tr></thead>
                      <tbody className="divide-y divide-[var(--card-border)]">
                        {templates.map((tpl) => {
                          const isDraft = tpl.status === 'DRAFT';
                          return (
                            <tr key={tpl.id}>
                              <td className="px-3 py-2"><p className="font-mono font-semibold text-[var(--app-text)]">{tpl.template_key}</p><p className="text-[10px] text-[var(--muted-text)]">v{tpl.version} · {Array.isArray(tpl.metric_mappings) ? tpl.metric_mappings.length : 0} 项指标 · {tpl.default_interval_seconds}s</p></td>
                              <td className="px-3 py-2"><span className={`inline-flex rounded-full border px-2 py-0.5 text-[10px] font-bold ${isDraft ? 'border-amber-200 bg-amber-50 text-amber-800' : 'border-emerald-200 bg-emerald-50 text-emerald-700'}`}>{isDraft ? '草稿' : tpl.status}</span></td>
                              <td className="px-3 py-2 text-right">
                                {isDraft ? (
                                  <div className="inline-flex items-center gap-1.5">
                                    <button type="button" disabled={!canManage} onClick={() => startEditTemplate(tpl)} className="rounded-md border border-[var(--card-border)] px-2 py-1 text-[10px] font-semibold text-[var(--app-text)] hover:bg-black/[0.04] disabled:opacity-50">编辑</button>
                                    <button type="button" disabled={!canManage || publishingId === tpl.id} onClick={() => void publishTemplate(tpl.id)} className="inline-flex items-center gap-1 rounded-md bg-emerald-600 px-2 py-1 text-[10px] font-bold text-white hover:bg-emerald-700 disabled:opacity-50">{publishingId === tpl.id ? <Loader2 size={11} className="animate-spin" /> : <UploadCloud size={11} />}发布</button>
                                  </div>
                                ) : <span className="text-[10px] text-[var(--muted-text)]">已发布</span>}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  );
};

export default TelemetryControlSetupPanel;

