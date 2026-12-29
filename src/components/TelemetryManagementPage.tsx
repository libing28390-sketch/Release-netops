import { Fragment, useCallback, useEffect, useMemo, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  Activity, AlertTriangle, CircleDashed, Clock3, Database, Gauge, Loader2, Pause, Play, Plus,
  RotateCcw, Search, Server, ShieldAlert, ShieldCheck, Sparkles, Trash2, X, XCircle, type LucideIcon,
} from 'lucide-react';
import { ApiError } from '../api/http';
import {
  deleteTelemetrySubscription, getTelemetryCollectorCapacity, getTelemetryCollectors, getTelemetryProfiles,
  getTelemetrySubscriptionStatus, getTelemetrySubscriptions, runTelemetrySubscriptionAction, simulateTelemetrySubscription,
  type TelemetrySubscriptionStateFilter,
} from '../api/telemetry';
import type {
  TelemetryActionAccepted, TelemetryCapacityVector, TelemetryCollectorCapacity, TelemetryCollectorOption,
  TelemetryProtocolProfile, TelemetrySimulationResult, TelemetrySubscription, TelemetrySubscriptionAction,
  TelemetrySubscriptionStatus, TelemetrySubscriptionSummary,
} from '../types/telemetry';
import type { Device } from '../types';
import Pagination from './Pagination';
import TelemetryControlSetupPanel, { UNCONFIGURED_TELEMETRY_ENDPOINT_PLACEHOLDER } from './TelemetryControlSetupPanel';

interface TelemetryManagementPageProps { canManage?: boolean; devices?: Device[]; }
type Notice = { kind: 'success' | 'error'; message: string };
type LoadIssue = { source: string; message: string; forbidden: boolean };
type TelemetrySubPage = 'onboarding' | 'subscriptions' | 'protocols' | 'capacity';

const PAGE_SIZE = 20;
const SUBSCRIPTION_MATCHES = {
  enabled: (s) => s.desired_enabled,
  disabled: (s) => !s.desired_enabled,
  connected: (s) => s.runtime?.connection_state === 'CONNECTED',
  awaiting: (s) => s.runtime?.connection_state === 'AWAITING_DEVICE',
  failed: ({ runtime }) => runtime?.publish_state === 'FAILED' || runtime?.connection_state === 'ERROR' || runtime?.data_state === 'INVALID',
} satisfies Record<Exclude<keyof TelemetrySubscriptionSummary, 'total'>, (sub: TelemetrySubscription) => boolean>;

const PUBLISH_LABELS: Record<string, string> = { DRAFT: '草稿', QUEUED: '排队中', PUBLISHING: '发布中', APPLIED: '已应用', FAILED: '发布失败' };
const CONNECTION_LABELS: Record<string, string> = { DISABLED: '已停用', AWAITING_DEVICE: '等待设备推流', CONNECTING: '连接中', CONNECTED: '已连接', ERROR: '连接异常' };
const DATA_LABELS: Record<string, string> = { NO_DATA: '暂无数据', FRESH: '数据新鲜', PARTIAL: '数据不完整', STALE: '数据过期', INVALID: '数据无效' };
const SUPPORT_LABELS: Record<string, string> = { DOCUMENTED: '官方已核验', SAMPLE_VERIFIED: '样本已验证', DEVICE_VERIFIED: '真机已验证', UNKNOWN: '待确认', UNSUPPORTED: '不支持' };
const KNOWN_ERRORS: Record<string, string> = {
  TELEMETRY_PROFILE_UNSUPPORTED: '所选协议档不支持此设备。', TELEMETRY_VERSION_UNVERIFIED: '设备软件版本尚未验证。',
  TELEMETRY_PATH_UNVERIFIED: '部分采集路径尚未验证。', TELEMETRY_INTERVAL_TOO_SHORT: '采样周期短于设备支持的最小周期。',
  TELEMETRY_CAPACITY_EXCEEDED: '采集器容量不足，操作未提交。', TELEMETRY_TLS_INVALID: '证书或 TLS 配置无效。',
  TELEMETRY_DEVICE_NOT_READY: '设备尚未准备好接收 Telemetry。', TELEMETRY_CONFIG_CONFLICT: '配置已被其他操作更新，请刷新后重试。',
};
const PROFILE_NAMES: Record<string, string> = {
  h3c_grpc_dialout_json_v2: '华三数据中心核心交换机协议 (二层 JSON)', h3c_grpc_dialout_json_v2_s6850_r6717: '华三数据中心 ToR/Spine 协议 (二层 JSON)',
  h3c_grpc_dialout_json_v2_campus_s5135s: '华三园区接入与汇聚交换机协议 (二层 JSON)', h3c_grpc_dialout_json_v2_sec_wlan: '华三安全防火墙 / 无线 AC / 路由器协议',
  h3c_grpc_dialout_json_v3: '华三园区与核心交换机协议 (三层 JSON v3)', h3c_grpc_dialout_json_v3_s6850_r6717: '华三数据中心交换机协议 (三层 JSON v3)',
  huawei_ce6800_v200r005c10_grpc_json: '华为 CloudEngine 数据中心协议 (VRP8 JSON/GPB)', huawei_v600_campus_grpc_json: '华为 V600 园区交换机协议 (YANG 2.0 JSON)',
  huawei_grpc_dialout_json: '华为 VRP8 / V800 路由与安全协议 (gRPC JSON)', cisco_iosxe_mdt_grpc: '思科 IOS-XE MDT 协议 (Catalyst 9K / ASR1K / ISR4K)',
  cisco_nxos_mdt_grpc: '思科 NX-OS MDT 协议 (Nexus 9K / 3K)', cisco_iosxr_mdt_grpc: '思科 IOS-XR MDT 协议 (NCS5500 / ASR9000 / Cisco 8000)',
};
const STATIC_DECODERS = [
  ['华三 Comware V7 二层 JSON 解包器', '/grpc_dialout.GRPCDialout/Dialout', 'DialoutMsg (deviceMsg + sensorPath + jsonData)', '源 IP 白名单匹配'],
  ['华三 Comware V7 三层 JSON 解包器', '/grpc_dialout_v3.gRPCDialoutV3/DialoutV3', 'DialoutV3Args / TelemetryPacked (field 16/19/24)', '源 IP 白名单匹配'],
  ['华为 VRP8 / V600 CloudEngine 解包器', '/huawei_dialout.gRPCDataservice/dataPublish', 'serviceArgs (ReqId + data_json / packed_data_json / GPB data)', '源 IP 白名单匹配 / TLS'],
  ['思科 Cisco MDT gRPC Dial-out 解包器', '/mdt_grpc_dialout.gRPCMdtDialout/MdtDialout', 'MdtDialoutArgs / telemetry.Telemetry (encode-kvgpb + encode-json)', '源 IP 白名单匹配 / TLS'],
] as const;

const errorStatus = (r: unknown): number | undefined => (r instanceof ApiError ? r.status : undefined);
const errorMessage = (r: unknown, fb: string): string => {
  const st = errorStatus(r);
  if (st === 401) return '登录状态已失效，请重新登录。';
  if (st === 403) return '当前账号没有查看或管理 Telemetry 数据的权限。';
  if (st === 404) return '目标资源不存在或已被删除，请刷新后重试。';
  if (r instanceof ApiError && r.code && KNOWN_ERRORS[r.code]) return KNOWN_ERRORS[r.code];
  return r instanceof Error && r.message ? r.message : fb;
};
const loadIssue = (source: string, reason: unknown, fb = `${source}加载失败。`): LoadIssue => ({ source, message: errorMessage(reason, fb), forbidden: errorStatus(reason) === 403 });
const displayDate = (v?: string | null): string => { if (!v) return '—'; const d = new Date(v); return Number.isNaN(d.getTime()) ? v : d.toLocaleString('zh-CN', { hour12: false }); };

export function displayVendor(value?: string): string {
  if (!value) return '—';
  const n = value.toLowerCase();
  if (n.includes('huawei') || n.includes('华为')) return '华为 Huawei';
  if (n.includes('h3c') || n.includes('华三')) return '华三 H3C';
  if (n.includes('cisco') || n.includes('思科')) return '思科 Cisco';
  return value;
}

const statusTone = (status?: string, type: 'publish' | 'connection' | 'data' | 'support' = 'data'): string => {
  const v = (status || '').toUpperCase();
  if (['APPLIED', 'CONNECTED', 'FRESH', 'SUPPORTED', 'VERIFIED', 'SAMPLE_VERIFIED', 'DEVICE_VERIFIED', 'ENABLED', 'DOCUMENTED'].includes(v)) return 'border-emerald-200 bg-emerald-50 text-emerald-700';
  if (['FAILED', 'ERROR', 'INVALID', 'STALE', 'UNSUPPORTED'].includes(v)) return 'border-rose-200 bg-rose-50 text-rose-700';
  if (['UNKNOWN', 'PARTIAL', 'QUEUED', 'PUBLISHING', 'CONNECTING', 'AWAITING_DEVICE', 'UNVERIFIED', 'NO_DATA'].includes(v)) return 'border-amber-200 bg-amber-50 text-amber-800';
  if (type === 'connection' && v === 'DISABLED') return 'border-slate-200 bg-slate-100 text-slate-600';
  return 'border-[var(--card-border)] bg-[var(--card-bg)] text-[var(--muted-text)]';
};
const vendorBadgeCls = (v: string) => v === 'huawei' ? 'bg-indigo-500/10 text-indigo-700 dark:text-indigo-300' : v === 'cisco' ? 'bg-blue-500/10 text-blue-700 dark:text-blue-300' : 'bg-cyan-500/10 text-cyan-800 dark:text-cyan-300';

function StatusPill({ value, type, fallback = '未知', label }: { value?: string; type?: 'publish' | 'connection' | 'data' | 'support'; fallback?: string; label?: string }) {
  const n = (value || '').toUpperCase();
  const map = type === 'publish' ? PUBLISH_LABELS : type === 'connection' ? CONNECTION_LABELS : type === 'support' ? SUPPORT_LABELS : DATA_LABELS;
  return <span className={`inline-flex items-center whitespace-nowrap rounded-full border px-2.5 py-0.5 text-[11px] font-bold ${statusTone(n, type)}`}>{label || map[n] || value || fallback}</span>;
}

export function profileDisplayName(profile: TelemetryProtocolProfile): string { return PROFILE_NAMES[profile.profile_key] || profile.profile_key; }

function profileSeriesBadges(profile: TelemetryProtocolProfile): { visible: string[]; extraCount: number } {
  const raw = String(profile.model_scope || '').split(/[,/;]+/).map((s) => s.trim()).filter(Boolean);
  const concise = Array.from(new Set(raw.map((t) => t.replace(/^(?:CloudEngine|NetEngine)\s+/i, '').replace(/\[[^\]]+\]/g, '').split('-')[0].trim()))).filter(Boolean);
  return { visible: concise.slice(0, 4), extraCount: Math.max(0, concise.length - 4) };
}

export function profileFriendlyVersion(profile: TelemetryProtocolProfile): string {
  const k = profile.profile_key;
  if (k === 'cisco_iosxe_mdt_grpc') return 'IOS-XE 16.12+ / 17.x';
  if (k === 'cisco_nxos_mdt_grpc') return 'NX-OS 9.3+ / 10.x';
  if (k === 'cisco_iosxr_mdt_grpc') return 'IOS-XR 6.5+ / 7.x';
  if (k.startsWith('cisco_')) return 'IOS-XE 16.12+ / NX-OS 9.3+ / IOS-XR 6.5+';
  if (k.startsWith('h3c_')) return k.includes('s6850_r6717') ? 'Comware V7 (7.1.x / R67xx~R68xx)' : 'Comware V7 (7.1.x / R63xx~R69xx)';
  if (k === 'huawei_v600_campus_grpc_json') return 'V600 (V600R021+ / YANG 2.0)';
  return k.includes('ce6800') ? 'VRP8 (V200R005C10+ / V300R022+)' : 'VRP8 / V800 (V200R019+ / V800R021+)';
}

const FilterSearch = ({ value, onChange, placeholder, className }: { value: string; onChange: (v: string) => void; placeholder: string; className: string }) => (
  <div className={className}>
    <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[var(--muted-text)]" />
    <input type="text" value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} className="h-9 w-full rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] pl-8 pr-8 text-xs text-[var(--app-text)] outline-none transition focus:border-cyan-600" />
    {value && <button type="button" onClick={() => onChange('')} className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--muted-text)] hover:text-[var(--app-text)]"><X size={13} /></button>}
  </div>
);

const MetricValue = ({ label, value, icon: Icon }: { label: string; value: string; icon: LucideIcon }) => (
  <div className="rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] p-3">
    <div className="flex items-center justify-between gap-2 text-[10px] font-bold text-[var(--muted-text)]"><span>{label}</span><Icon size={14} /></div>
    <p className="mt-2 text-lg font-extrabold text-[var(--app-text)]">{value}</p>
  </div>
);

function CapacityTable({ capacity }: { capacity: TelemetryCollectorCapacity }) {
  const fmtB = (v: number) => v >= 1024 ** 3 ? `${(v / 1024 ** 3).toFixed(v % 1024 ** 3 ? 1 : 0)} GiB` : v >= 1024 ** 2 ? `${(v / 1024 ** 2).toFixed(v % 1024 ** 2 ? 1 : 0)} MiB` : v >= 1024 ? `${(v / 1024).toFixed(1)} KiB` : `${v} B`;
  const dims: Array<[keyof TelemetryCapacityVector, string, ((v: number) => string)?]> = [
    ['devices', '设备数'], ['series', '序列数'], ['samples_per_second', '样本/秒', (v) => v.toLocaleString('zh-CN')], ['message_bytes', '消息大小', fmtB], ['queue_bytes', '持久队列', fmtB],
  ];
  const cell = (v: number | null | undefined, f?: (n: number) => string) => (v == null ? '—' : f ? f(v) : v.toLocaleString('zh-CN'));
  return (
    <div className="nx-scroll-hint-x mt-3 overflow-x-auto rounded-xl border border-[var(--card-border)]">
      <table className="w-full min-w-[500px] text-left text-[11px]">
        <thead className="bg-black/[0.025] text-[10px] font-bold text-[var(--muted-text)] dark:bg-white/[0.035]"><tr><th className="nx-mobile-sticky-col px-3 py-2">容量维度</th><th className="px-3 py-2">上限</th><th className="px-3 py-2">已预留</th><th className="px-3 py-2">实测</th></tr></thead>
        <tbody className="divide-y divide-[var(--card-border)]">
          {dims.map(([k, l, f]) => <tr key={k}><th scope="row" className="nx-mobile-sticky-col px-3 py-2 font-semibold text-[var(--app-text)]">{l}</th><td className="px-3 py-2 text-[var(--muted-text)]">{cell(capacity.limit?.[k], f)}</td><td className="px-3 py-2 text-[var(--muted-text)]">{cell(capacity.reserved?.[k], f)}</td><td className="px-3 py-2 font-semibold text-[var(--app-text)]">{cell(capacity.observed?.[k], f)}</td></tr>)}
        </tbody>
      </table>
      <p className="border-t border-[var(--card-border)] px-3 py-2 text-[10px] text-[var(--muted-text)]">容量统计时间：{displayDate(capacity.measured_at)}</p>
    </div>
  );
}

const StatusDetails = ({ status }: { status: TelemetrySubscriptionStatus }) => (
  <div className="grid gap-3 p-3 sm:grid-cols-2 xl:grid-cols-4">
    <div><p className="text-[10px] font-bold text-[var(--muted-text)]">版本</p><p className="mt-1 text-[11px] text-[var(--app-text)]">期望 {status.desired_version ?? '—'} · 已发布 {status.published_version ?? '—'} · 已应用 {status.applied_version ?? '—'}</p></div>
    <div><p className="text-[10px] font-bold text-[var(--muted-text)]">最近接收</p><p className="mt-1 text-[11px] text-[var(--app-text)]">{displayDate(status.last_received_at)}</p></div>
    <div><p className="text-[10px] font-bold text-[var(--muted-text)]">最近有效样本</p><p className="mt-1 text-[11px] text-[var(--app-text)]">{displayDate(status.last_valid_at)}</p></div>
    {status.clock_skew_ms != null && <div><p className="text-[10px] font-bold text-[var(--muted-text)]">设备时钟偏差</p><p className="mt-1 text-[11px] text-[var(--app-text)]">{status.clock_skew_ms.toLocaleString('zh-CN')} 毫秒</p></div>}
    <div><p className="text-[10px] font-bold text-[var(--muted-text)]">活动序列 / 速率</p><p className="mt-1 text-[11px] text-[var(--app-text)]">{status.active_series ?? '—'} / {status.samples_per_second ?? '—'} 样本/秒</p></div>
    {status.error && <div className="sm:col-span-2 xl:col-span-3"><p className="text-[10px] font-bold text-rose-700">{status.error.code}</p><p className="mt-1 text-[11px] text-rose-700">{status.error.message}</p></div>}
  </div>
);

export const SUPPORTED_MODEL_FAMILIES: Array<{ vendor: 'h3c' | 'huawei' | 'cisco'; vendorLabel: string; category: string; protocolLabel: string; series: string; models: string[] }> = [
  {
    vendor: 'h3c', vendorLabel: '华三 H3C', category: '园区接入与汇聚交换机', protocolLabel: 'Comware V7 · 二层 / 三层 JSON',
    series: 'S5135S-EI/HI / S5130S-EI/HI / S5170-EI / S5000-EI / S5560X-EI/HI / S5570S-EI / S5590-EI / S6520X-SI/EI/HI',
    models: ['S5135S-24P4S-EI', 'S5135S-48T4S-EI-Q', 'S5135S-28P-EI', 'S5135S-52P-EI', 'S5130S-28P-EI', 'S5130S-52P-EI', 'S5130S-28S-HI', 'S5130S-52S-HI', 'S5170-28S-EI', 'S5170-54S-EI', 'S5024PV5-EI', 'S5048PV5-EI', 'S5560X-30C-EI', 'S5560X-54C-EI', 'S5560X-34S-HI', 'S5560X-54S-HI', 'S5570S-28S-EI', 'S5570S-36F-EI', 'S5570S-54S-EI', 'S5590-28T4XC-EI', 'S5590-48T4XC-EI', 'S6520X-26C-SI', 'S6520X-54XC-UPWR-SI', 'S6520X-30QC-EI', 'S6520X-54QC-EI', 'S6520X-30HF-HI', 'S6520X-54HF-HI'],
  },
  {
    vendor: 'h3c', vendorLabel: '华三 H3C', category: '园区框式核心交换机', protocolLabel: 'Comware V7 · 二层 / 三层 JSON',
    series: 'S7500E / S7500X-G / S10500 / S10500X-G',
    models: ['S7503E', 'S7506E', 'S7510E', 'S7506X-G', 'S7510X-G', 'S10508X', 'S10506X-G', 'S10512X-G'],
  },
  {
    vendor: 'h3c', vendorLabel: '华三 H3C', category: '数据中心交换机 (Leaf / Spine / Core)', protocolLabel: 'Comware V7 · 二层 / 三层 JSON',
    series: 'S6800 / S6805 / S6812 / S6813 / S6820 / S6825 / S6850 / S6860 / S6861 / S6890 / S9820 / S9825 / S9850 / S9855 / S12500G-AF/X-AF/R',
    models: ['S6800-54QF', 'S6800-54HT', 'S6805-54HF', 'S6812', 'S6813', 'S6820-56HF', 'S6825-54HT', 'S6825-54HF', 'S6850', 'S6850-56HF', 'S6850-2C', 'S6860-54HF', 'S6861-54QF', 'S6890-54HF', 'S9820-8C', 'S9820-64H', 'S9825-64D', 'S9850-32H', 'S9850-4C', 'S9855', 'S9855-48CD8D', 'S9855-32D', 'S12508G-AF', 'S12516G-AF', 'S12508X-AF', 'S12516X-AF', 'S12508R'],
  },
  {
    vendor: 'h3c', vendorLabel: '华三 H3C', category: '安全防火墙 / 无线 AC / 路由器', protocolLabel: 'Comware V7 · 二层 JSON',
    series: 'SecPath F1000 / F5000 / M9000 / WX3500H / WX5500E / WX5540H / MSR3600 / MSR5600 / SR6600 / CR16000 / CR19000',
    models: ['F1060', 'F1070', 'F1080', 'F1090', 'F5020', 'F5040', 'F5080', 'M9000', 'WX3520H', 'WX3540H', 'WX5500E', 'WX5540H', 'WX5540H-HCL', 'MSR3620', 'MSR5660', 'SR6604', 'SR6608', 'CR16000', 'CR19000'],
  },
  {
    vendor: 'huawei', vendorLabel: '华为 Huawei', category: '园区接入与汇聚交换机 (CloudEngine S)', protocolLabel: 'V600 YANG 2.0 · gRPC Dial-out JSON',
    series: 'CloudEngine S3700 / S5700 / S5720 / S5730 / S5731-H/S / S5732-H / S5735-L/S/V2 / S5736-S / S5755-H / S6720-EI / S6730-H/S/V2 / S6750-H/S',
    models: ['CloudEngine S5731-H24P4XC', 'CloudEngine S5731-H48T4XC-B', 'CloudEngine S5731-S24P4X', 'CloudEngine S5731-S48T4X', 'CloudEngine S5732-H24S6Q', 'CloudEngine S5732-H48S6Q', 'CloudEngine S5732-H48UM2CC', 'CloudEngine S5735-L24P4S-A', 'CloudEngine S5735-L48P4X-A', 'CloudEngine S5735-L48T4XE-A-V2', 'CloudEngine S5735-S24P4X', 'CloudEngine S5735-S24P4XE-V2', 'CloudEngine S5735-S48T4XE-V2', 'CloudEngine S5736-S24U4XC', 'CloudEngine S5736-S48S4XC', 'CloudEngine S5755-H24U4Y2CZ', 'CloudEngine S5755-H48U4Y2CZ', 'CloudEngine S6720-30C-EI-24S-AC', 'CloudEngine S6720-54C-EI-48S-AC', 'CloudEngine S6730-S24X6Q', 'CloudEngine S6730-S48X6Q', 'CloudEngine S6730-H24X6C', 'CloudEngine S6730-H48X6C', 'CloudEngine S6730-H48X6C-V2', 'CloudEngine S6750-H36C', 'CloudEngine S6750-S48X8C'],
  },
  {
    vendor: 'huawei', vendorLabel: '华为 Huawei', category: '园区框式核心交换机', protocolLabel: 'VRP · gRPC Dial-out JSON',
    series: 'CloudEngine S7700 / S8700 / S9700 / S12700 / S12700E / S16700',
    models: ['CloudEngine S7706', 'CloudEngine S7712', 'CloudEngine S8700-4', 'CloudEngine S8700-6', 'CloudEngine S8700-10', 'CloudEngine S12700E-4', 'CloudEngine S12700E-8', 'CloudEngine S12700E-12', 'CloudEngine S16700-4', 'CloudEngine S16700-8'],
  },
  {
    vendor: 'huawei', vendorLabel: '华为 Huawei', category: '数据中心交换机 (CloudEngine CE)', protocolLabel: 'VRP8 · gRPC Dial-out JSON / GPB',
    series: 'CloudEngine CE5800 / CE6800 / CE8800 / CE9800 / CE12800 / CE16800 / XH16800',
    models: ['CE5855-48T4S2Q-EI', 'CE5881-48T6CQ', 'CE6820-48S6CQ', 'CE6850-48S6Q-HI', 'CE6855-48S6Q-HI', 'CE6857-48S6CQ-EI', 'CE6860-SAN', 'CE6863-48S6CQ', 'CE6863E-48S6CQ', 'CE6865-48S8CQ-EI', 'CE6866-48S8CQ-P', 'CE6870-48S6CQ-EI', 'CE6881-48S6CQ', 'CE6881E-48S6CQ', 'CE6885-48YS8CQ', 'CE8850-64CQ-EI', 'CE8850-HAM', 'CE8851-32CQ8DQ-K', 'CE8855-32CQ4BQ', 'CE8861-4C-EI', 'CE8868-4C-EI', 'CE9860-4C-EI', 'CE9865-4C-EI', 'CE9866-128DQ', 'CE12804', 'CE12808', 'CE12812', 'CE12816', 'CE16804', 'CE16808', 'CE16816', 'XH16800-8', 'XH16800-16'],
  },
  {
    vendor: 'huawei', vendorLabel: '华为 Huawei', category: '安全防火墙 / 无线 AC / 路由器', protocolLabel: 'VRP / VRP8 · gRPC Dial-out JSON',
    series: 'HiSecEngine USG6000E / AirEngine 9700 / AC6508 / AC6805 / NetEngine AR600/6100/6200/6300 / NE40E / NetEngine 8000',
    models: ['HiSecEngine USG6500E', 'HiSecEngine USG6630E', 'HiSecEngine USG6700E', 'AirEngine 9700-M1', 'AC6508', 'AC6805', 'NetEngine AR6280', 'NE40E-X8A', 'NetEngine 8000 M8'],
  },
  {
    vendor: 'cisco', vendorLabel: '思科 Cisco', category: '园区接入与汇聚交换机 / 路由器 (IOS-XE)', protocolLabel: 'IOS-XE 16.12+/17.x · gRPC MDT (kvGPB/JSON)',
    series: 'Catalyst 9200 / 9300 / 9400 / 9500 / 9600 / ASR1000 / ISR4000',
    models: ['Catalyst 9200-24P', 'Catalyst 9200-48P', 'Catalyst 9200L-48T-4X', 'Catalyst 9300-24T', 'Catalyst 9300-48P', 'Catalyst 9300X-48HX', 'Catalyst 9407R', 'Catalyst 9410R', 'Catalyst 9500-24Y4C', 'Catalyst 9500-48Y4C', 'Catalyst 9606R', 'ASR1001-X', 'ASR1002-HX', 'ISR4331', 'ISR4451-X'],
  },
  {
    vendor: 'cisco', vendorLabel: '思科 Cisco', category: '数据中心交换机 (Nexus NX-OS)', protocolLabel: 'NX-OS 9.3+/10.x · gRPC MDT (kvGPB/JSON)',
    series: 'Nexus 9300 / 9500 / 3000',
    models: ['Nexus 93180YC-FX', 'Nexus 93180YC-FX3', 'Nexus 93240YC-FX2', 'Nexus 9336C-FX2', 'Nexus 9364C', 'Nexus 9504', 'Nexus 9508', 'Nexus 9516', 'Nexus 3172PQ', 'Nexus 3232C', 'Nexus 3548-X'],
  },
  {
    vendor: 'cisco', vendorLabel: '思科 Cisco', category: '核心路由器 / 城域骨干 (IOS-XR)', protocolLabel: 'IOS-XR 6.5+/7.x · gRPC MDT (kvGPB/JSON)',
    series: 'NCS5500 / ASR9000 / Cisco 8000',
    models: ['NCS-5501', 'NCS-5502', 'NCS-5504', 'NCS-5508', 'ASR-9006', 'ASR-9010', 'ASR-9904', 'ASR-9910', 'Cisco 8201', 'Cisco 8202', 'Cisco 8808'],
  },
];

function protocolDefaults({ vendor, category }: (typeof SUPPORTED_MODEL_FAMILIES)[number], model: string) {
  if (vendor === 'h3c') {
    const v = 'Comware V7 (7.1.070+ / R63xx~R69xx)';
    if (category.includes('园区')) return ['h3c_grpc_dialout_json_v2_campus_s5135s', v];
    if (category.includes('安全')) return ['h3c_grpc_dialout_json_v2_sec_wlan', v];
    return [/^S(?:682|685|686|689|982|985)/.test(model) ? 'h3c_grpc_dialout_json_v2_s6850_r6717' : 'h3c_grpc_dialout_json_v2', v];
  }
  if (vendor === 'cisco') {
    if (category.includes('NX-OS')) return ['cisco_nxos_mdt_grpc', 'NX-OS 9.3+ / 10.x'];
    if (category.includes('IOS-XR')) return ['cisco_iosxr_mdt_grpc', 'IOS-XR 6.5+ / 7.x'];
    return ['cisco_iosxe_mdt_grpc', 'IOS-XE 16.12+ / 17.x'];
  }
  if (category.includes('数据中心')) return ['huawei_ce6800_v200r005c10_grpc_json', 'VRP8 (V200R005C10+ / V300R023+)'];
  if (category.includes('园区')) return ['huawei_v600_campus_grpc_json', 'V600 (V600R021+ / YANG 2.0)'];
  return ['huawei_grpc_dialout_json', 'VRP8 / V800 (V200R019+ / V800R021+)'];
}

const TelemetryManagementPage: React.FC<TelemetryManagementPageProps> = ({ canManage = true, devices = [] }) => {
  const location = useLocation();
  const navigate = useNavigate();
  const activeSubPage: TelemetrySubPage = useMemo(() => {
    const seg = location.pathname.split('/').filter(Boolean)[2] || 'onboarding';
    return seg === 'subscriptions' || seg === 'protocols' || seg === 'capacity' ? seg : 'onboarding';
  }, [location.pathname]);
  const switchSubPage = useCallback((t: TelemetrySubPage) => navigate(`/monitor/telemetry-management/${t}`), [navigate]);

  const [profiles, setProfiles] = useState<TelemetryProtocolProfile[]>([]);
  const [collectors, setCollectors] = useState<TelemetryCollectorOption[]>([]);
  const [subscriptions, setSubscriptions] = useState<TelemetrySubscription[]>([]);
  const [totalSubscriptions, setTotalSubscriptions] = useState(0);
  const [subscriptionSummary, setSubscriptionSummary] = useState<TelemetrySubscriptionSummary | null>(null);
  const [page, setPage] = useState(1);
  const [loadedPage, setLoadedPage] = useState(0);
  const [reloadKey, setReloadKey] = useState(0);
  const [isLoading, setIsLoading] = useState(true);
  const [metadataLoading, setMetadataLoading] = useState(true);
  const [metadataIssues, setMetadataIssues] = useState<LoadIssue[]>([]);
  const [subscriptionIssue, setSubscriptionIssue] = useState<LoadIssue | null>(null);
  const [mutationDenied, setMutationDenied] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busyActions, setBusyActions] = useState<Record<string, string>>({});
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [expandedStatus, setExpandedStatus] = useState<TelemetrySubscriptionStatus | null>(null);
  const [statusLoading, setStatusLoading] = useState(false);
  const [statusIssue, setStatusIssue] = useState<string | null>(null);
  const [selectedCollectorId, setSelectedCollectorId] = useState('');
  const [capacity, setCapacity] = useState<TelemetryCollectorCapacity | null>(null);
  const [capacityLoading, setCapacityLoading] = useState(false);
  const [capacityIssue, setCapacityIssue] = useState<LoadIssue | null>(null);
  const [latestSimulation, setLatestSimulation] = useState<TelemetrySimulationResult | null>(null);
  const [subSearch, setSubSearch] = useState('');
  const [debouncedSubSearch, setDebouncedSubSearch] = useState('');
  const [subStateFilter, setSubStateFilter] = useState<TelemetrySubscriptionStateFilter>('all');
  const [protocolViewTab, setProtocolViewTab] = useState<'profiles' | 'models'>('profiles');
  const [modelVendorFilter, setModelVendorFilter] = useState<'all' | 'h3c' | 'huawei' | 'cisco'>('all');
  const [modelCategoryFilter, setModelCategoryFilter] = useState('all');
  const [modelSearch, setModelSearch] = useState('');
  const [modelPage, setModelPage] = useState(1);
  const [modelPageSize, setModelPageSize] = useState(20);
  const [expandedProfileId, setExpandedProfileId] = useState<string | null>(null);

  useEffect(() => { const t = window.setTimeout(() => setDebouncedSubSearch(subSearch), 150); return () => window.clearTimeout(t); }, [subSearch]);

  useEffect(() => {
    const c = new AbortController();
    setMetadataLoading(true); setMetadataIssues([]);
    void Promise.allSettled([getTelemetryProfiles(c.signal), getTelemetryCollectors(c.signal)])
      .then(([pr, cr]) => {
        if (c.signal.aborted) return;
        const issues: LoadIssue[] = [];
        if (pr.status === 'fulfilled') setProfiles(pr.value.items || []); else issues.push(loadIssue('协议档', pr.reason));
        if (cr.status === 'fulfilled') setCollectors((cr.value.items || []).filter((i) => i.collector_type === 'LOCAL' && i.enabled !== false && i.enabled !== 0));
        else issues.push(loadIssue('采集器列表', cr.reason));
        setMetadataIssues(issues);
      })
      .finally(() => { if (!c.signal.aborted) setMetadataLoading(false); });
    return () => c.abort();
  }, [reloadKey]);

  const trimmedQ = debouncedSubSearch.trim();
  const searchPending = subSearch.trim() !== trimmedQ;
  useEffect(() => {
    setIsLoading(true); setSubscriptionIssue(null);
    if (searchPending) return;
    const c = new AbortController();
    void getTelemetrySubscriptions({ page, page_size: PAGE_SIZE, ...(trimmedQ ? { q: trimmedQ } : {}), ...(subStateFilter !== 'all' ? { state: subStateFilter } : {}) }, c.signal)
      .then((r) => { if (c.signal.aborted) return; setSubscriptions(r.items || []); setTotalSubscriptions(r.total || 0); setSubscriptionSummary(r.summary ?? null); setLoadedPage(page); })
      .catch((r: unknown) => { if (!c.signal.aborted) setSubscriptionIssue(loadIssue('订阅列表', r)); })
      .finally(() => { if (!c.signal.aborted) setIsLoading(false); });
    return () => c.abort();
  }, [page, trimmedQ, searchPending, subStateFilter, reloadKey]);

  const loadIssues = useMemo(() => (subscriptionIssue ? [...metadataIssues, subscriptionIssue] : metadataIssues), [metadataIssues, subscriptionIssue]);
  const currentPageSubscriptions = loadedPage === page ? subscriptions : [];
  const collectorOptions = useMemo(() => collectors.map((c) => ({ id: c.id, label: c.name || c.id })), [collectors]);
  useEffect(() => { if (!collectorOptions.some((i) => i.id === selectedCollectorId)) setSelectedCollectorId(collectorOptions[0]?.id || ''); }, [collectorOptions, selectedCollectorId]);

  useEffect(() => {
    if (!selectedCollectorId) { setCapacity(null); setCapacityIssue(null); setCapacityLoading(false); return; }
    const c = new AbortController();
    setCapacityLoading(true); setCapacityIssue(null);
    void getTelemetryCollectorCapacity(selectedCollectorId, c.signal)
      .then((p) => { if (!c.signal.aborted) setCapacity(p); })
      .catch((r: unknown) => { if (!c.signal.aborted) { setCapacity(null); setCapacityIssue(loadIssue('容量摘要', r, '采集器容量摘要加载失败。')); } })
      .finally(() => { if (!c.signal.aborted) setCapacityLoading(false); });
    return () => c.abort();
  }, [selectedCollectorId, reloadKey]);

  useEffect(() => {
    if (!expandedId) { setExpandedStatus(null); setStatusIssue(null); return; }
    const c = new AbortController();
    setExpandedStatus(null); setStatusIssue(null); setStatusLoading(true);
    void getTelemetrySubscriptionStatus(expandedId, c.signal)
      .then((p) => { if (!c.signal.aborted) setExpandedStatus(p); })
      .catch((r: unknown) => { if (!c.signal.aborted) setStatusIssue(errorMessage(r, '订阅状态加载失败。')); })
      .finally(() => { if (!c.signal.aborted) setStatusLoading(false); });
    return () => c.abort();
  }, [expandedId, reloadKey]);

  const refresh = useCallback(() => { setNotice(null); setReloadKey((k) => k + 1); }, []);
  const runBusy = useCallback(async (id: string, key: string, fn: () => Promise<void>, fallbackErr: string, checkForbidden = false) => {
    setBusyActions((c) => ({ ...c, [id]: key })); setNotice(null);
    try { await fn(); setReloadKey((k) => k + 1); }
    catch (r) { if (checkForbidden && errorStatus(r) === 403) setMutationDenied(true); setNotice({ kind: 'error', message: errorMessage(r, fallbackErr) }); }
    finally { setBusyActions((c) => { const n = { ...c }; delete n[id]; return n; }); }
  }, []);

  const submitAction = useCallback((sub: TelemetrySubscription, action: TelemetrySubscriptionAction) => runBusy(sub.id, action, async () => {
    const acc: TelemetryActionAccepted = await runTelemetrySubscriptionAction(sub.id, action);
    setNotice({ kind: 'success', message: `${action === 'enable' ? '启用' : action === 'disable' ? '停用' : '重试'}请求已提交（版本 ${acc.desired_version}）。` });
  }, '操作提交失败。', true), [runBusy]);

  const handleSimulate = useCallback((sub: TelemetrySubscription) => runBusy(sub.id, 'simulate', async () => {
    const sim = await simulateTelemetrySubscription(sub.id);
    setLatestSimulation(sim);
    setNotice({ kind: 'success', message: `模拟演练完成！「${sim.hostname}」通过 ${sim.wire_format} 解码生成 ${sim.active_series} 条隔离演练样本（已打标 simulated="true"，不污染生产运行态）。` });
  }, '模拟推流执行失败。'), [runBusy]);

  const handleDelete = useCallback((sub: TelemetrySubscription) => runBusy(sub.id, 'delete', async () => {
    await deleteTelemetrySubscription(sub.id);
    setNotice({ kind: 'success', message: `订阅「${sub.name}」已移除。` });
    if (latestSimulation?.subscription_id === sub.id) setLatestSimulation(null);
  }, '删除订阅失败。'), [latestSimulation?.subscription_id, runBusy]);

  const managedDisabled = !canManage || mutationDenied || loadIssues.some((i) => i.forbidden);
  const summaryTotal = subscriptionSummary?.total ?? totalSubscriptions;
  const count = (state: keyof typeof SUBSCRIPTION_MATCHES) => subscriptionSummary?.[state] ?? currentPageSubscriptions.filter(SUBSCRIPTION_MATCHES[state]).length;
  const failedCount = count('failed');
  const filteredSubscriptions = useMemo(() => {
    if (subscriptionSummary) return currentPageSubscriptions;
    const q = subSearch.trim().toLowerCase();
    return currentPageSubscriptions.filter((s) => (subStateFilter === 'all' || SUBSCRIPTION_MATCHES[subStateFilter](s)) && (!q || [s.device_name, s.asset_tag, s.device_id, s.name, s.profile_name, s.template_name].filter(Boolean).join(' ').toLowerCase().includes(q)));
  }, [subscriptionSummary, currentPageSubscriptions, subSearch, subStateFilter]);

  const allModelRows = useMemo(() => SUPPORTED_MODEL_FAMILIES.flatMap((f) => f.models.map((sku) => {
    const m = sku.replace(/^(?:CloudEngine|HiSecEngine|NetEngine|AirEngine)\s+/i, '');
    const [defaultProfileKey, osVersion] = protocolDefaults(f, m);
    return { vendor: f.vendor, vendorLabel: f.vendorLabel, sku, seriesName: `${m.split('-')[0] || m} 系列`, category: f.category, protocolLabel: f.protocolLabel, defaultProfileKey, osVersion };
  })), []);
  const filteredModelRows = useMemo(() => {
    const q = modelSearch.trim().toLowerCase();
    return allModelRows.filter((r) => {
      if (modelVendorFilter !== 'all' && r.vendor !== modelVendorFilter) return false;
      if (modelCategoryFilter !== 'all' && !(r.category === modelCategoryFilter || r.category.includes(modelCategoryFilter.slice(0, 4)) || (modelCategoryFilter.includes('路由器') && r.category.includes('路由')))) return false;
      return !q || [r.sku, r.seriesName, r.category, r.defaultProfileKey, r.vendorLabel].some((s) => s.toLowerCase().includes(q));
    });
  }, [allModelRows, modelVendorFilter, modelCategoryFilter, modelSearch]);
  const safeModelPage = Math.min(modelPage, Math.max(1, Math.ceil(filteredModelRows.length / modelPageSize)));
  const pagedModelRows = useMemo(() => filteredModelRows.slice((safeModelPage - 1) * modelPageSize, safeModelPage * modelPageSize), [filteredModelRows, safeModelPage, modelPageSize]);
  const filteredProfiles = useMemo(() => {
    const q = modelSearch.trim().toLowerCase();
    return profiles.filter((p) => (modelVendorFilter === 'all' || String(p.vendor || '').toLowerCase().includes(modelVendorFilter)) && (!q || [profileDisplayName(p), p.profile_key, p.model_scope, p.version_scope, ...(p.paths || []).map((x) => x.path)].some((s) => String(s || '').toLowerCase().includes(q))));
  }, [profiles, modelVendorFilter, modelSearch]);

  return (
    <section className="space-y-4">
      {canManage === false && <div role="status" className="flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2.5 text-xs text-amber-800"><ShieldCheck size={15} className="mt-0.5 shrink-0" />当前账号仅有查看权限，配置与仿真操作已禁用。</div>}
      {loadIssues.map((i) => (
        <div key={`${i.source}:${i.message}`} role="alert" className={`flex items-start gap-2 rounded-xl border px-3 py-2.5 text-xs ${i.forbidden ? 'border-rose-200 bg-rose-50 text-rose-700' : 'border-amber-200 bg-amber-50 text-amber-800'}`}>
          {i.forbidden ? <ShieldAlert size={15} className="mt-0.5 shrink-0" /> : <AlertTriangle size={15} className="mt-0.5 shrink-0" />}<span><b>{i.source}：</b>{i.message}</span>
        </div>
      ))}
      {notice && <div role={notice.kind === 'error' ? 'alert' : 'status'} className={`rounded-xl border px-3 py-2.5 text-xs ${notice.kind === 'error' ? 'border-rose-200 bg-rose-50 text-rose-700' : 'border-emerald-200 bg-emerald-50 text-emerald-700'}`}>{notice.message}</div>}

      {latestSimulation && (activeSubPage === 'onboarding' || activeSubPage === 'subscriptions') && (
        <section className="rounded-2xl border border-emerald-300/80 bg-emerald-50/40 p-4 shadow-sm dark:border-emerald-500/30 dark:bg-emerald-950/20 md:p-5">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <p className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-emerald-700 dark:text-emerald-300"><Sparkles size={13} />模拟演练结果 · 已打标 simulated=&quot;true&quot;，不污染生产运行态</p>
              <h3 className="mt-1 text-sm font-extrabold text-[var(--app-text)]">{latestSimulation.hostname}（{displayVendor(latestSimulation.vendor)}）· {latestSimulation.wire_format}</h3>
              <p className="mt-0.5 text-xs text-[var(--muted-text)]">已按厂商官方 Protobuf 帧结构完成二进制编码 → wire.py 解包 → normalizer.py 指标归一化（仅输出隔离仿真预览，不修改生产订阅运行态）。</p>
            </div>
            <div className="flex items-center gap-2">
              {activeSubPage === 'onboarding' && <button type="button" onClick={() => switchSubPage('subscriptions')} className="rounded-lg bg-emerald-700 px-2.5 py-1 text-[11px] font-bold text-white hover:bg-emerald-800">去订阅列表查看状态 →</button>}
              <button type="button" onClick={() => setLatestSimulation(null)} className="rounded-lg border border-[var(--card-border)] bg-[var(--card-bg)] px-2.5 py-1 text-[11px] font-semibold text-[var(--muted-text)] hover:text-[var(--app-text)]">关闭报告</button>
            </div>
          </div>
          <div className="mt-3 grid gap-2 sm:grid-cols-3">
            {latestSimulation.decoded_frames.map((f, idx) => (
              <div key={`${f.sensor_path}:${idx}`} className="rounded-xl border border-[var(--card-border)] bg-[var(--card-bg)] p-2.5 text-xs">
                <code className="block truncate font-mono text-[11px] font-bold text-cyan-800 dark:text-cyan-300">{f.sensor_path}</code>
                <p className="mt-1 text-[10px] text-[var(--muted-text)]">Protobuf 帧大小：{f.wire_bytes} Bytes · 产出指标：{f.sample_count} 条</p>
              </div>
            ))}
          </div>
          <div className="mt-3">
            <p className="mb-1.5 text-[11px] font-bold text-[var(--app-text)]">归一化产出的 Prometheus 指标样本（共 {latestSimulation.normalized_samples.length} 条）：</p>
            <pre className="max-h-48 overflow-auto rounded-xl bg-slate-950 p-3 font-mono text-[11px] leading-relaxed text-emerald-300">{latestSimulation.normalized_samples.join('\n')}</pre>
          </div>
        </section>
      )}

      {activeSubPage === 'onboarding' && <TelemetryControlSetupPanel devices={devices} profiles={profiles} canManage={canManage && !mutationDenied} onChanged={refresh} onSimulated={setLatestSimulation} onNavigateSubPage={switchSubPage} />}

      {activeSubPage === 'subscriptions' && (
        <div className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-3">
            <MetricValue label="已配置订阅总数" value={loadedPage === page ? summaryTotal.toLocaleString('zh-CN') : '—'} icon={Activity} />
            <MetricValue label="已启用订阅" value={count('enabled').toLocaleString('zh-CN')} icon={Play} />
            <MetricValue label="异常 / 告警订阅" value={failedCount.toLocaleString('zh-CN')} icon={AlertTriangle} />
          </div>
          <section className="rounded-2xl border border-[var(--card-border)] bg-[var(--card-bg)] p-4 shadow-sm md:p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="flex items-center gap-2 text-sm font-extrabold text-[var(--app-text)]"><Activity size={16} className="text-violet-600" />订阅列表与无真机推流测试</h2>
                <p className="mt-1 text-[11px] text-[var(--muted-text)]">可随时启停订阅，或点击「模拟推流」验证华为 / 华三 / 思科官方 Protobuf 报文解析（已打标 simulated=&quot;true&quot;，不污染生产运行态）。</p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="inline-flex items-center gap-1 rounded-full bg-black/[0.04] px-2.5 py-1 text-[10px] font-bold text-[var(--muted-text)] dark:bg-white/[0.06]"><Clock3 size={12} />支持无真机隔离模拟演练</span>
                <button type="button" onClick={() => switchSubPage('onboarding')} className="inline-flex items-center gap-1.5 rounded-xl bg-cyan-700 px-3 py-1.5 text-xs font-bold text-white shadow-2xs transition hover:bg-cyan-800"><Plus size={14} />新增设备订阅</button>
              </div>
            </div>
            <div className="mt-3.5 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--card-border)] pt-3">
              <FilterSearch className="relative min-w-0 flex-1 sm:min-w-[220px] max-w-md" placeholder="搜索订阅设备、订阅名称或协议档..." value={subSearch} onChange={(v) => { setSubSearch(v); setPage(1); }} />
              <div className="flex flex-wrap items-center gap-1">
                {([['all', `全部 (${summaryTotal})`], ['connected', `已连接推流 (${count('connected')})`], ['awaiting', `等待设备推流 (${count('awaiting')})`], ['disabled', `已停用 (${count('disabled')})`], ['failed', `异常 / 告警 (${failedCount})`]] as const).map(([k, l]) => (
                  <button key={k} type="button" onClick={() => { setSubStateFilter(k); setPage(1); }} className={`rounded-lg px-2.5 py-1 text-[11px] font-semibold transition ${subStateFilter === k ? 'bg-cyan-700 text-white' : 'border border-[var(--card-border)] bg-black/[0.02] text-[var(--muted-text)] hover:text-[var(--app-text)] dark:bg-white/[0.04]'}`}>{l}</button>
                ))}
              </div>
            </div>
            {isLoading && currentPageSubscriptions.length === 0 ? (
              <div className="mt-4 flex items-center justify-center gap-2 rounded-xl border border-dashed border-[var(--card-border)] py-12 text-xs text-[var(--muted-text)]"><Loader2 size={15} className="animate-spin" />正在加载订阅…</div>
            ) : filteredSubscriptions.length ? (
              <div className="nx-scroll-hint-x mt-3 overflow-x-auto rounded-xl border border-[var(--card-border)]">
                <table className="w-full min-w-[980px] text-left text-[11px]">
                  <thead className="bg-black/[0.025] text-[10px] font-bold text-[var(--muted-text)] dark:bg-white/[0.035]">
                    <tr>{['设备', '订阅 / 协议档', '期望', '发布', '连接', '数据', '最近有效样本', '操作'].map((h, i) => <th key={h} className={`${i === 0 ? 'nx-mobile-sticky-col ' : ''}px-3 py-2.5`}>{h}</th>)}</tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--card-border)]">
                    {filteredSubscriptions.map((sub) => {
                      const busy = busyActions[sub.id], rt = sub.runtime, label = sub.device_name || sub.asset_tag || sub.device_id;
                      return (
                        <Fragment key={sub.id}>
                          <tr className="align-top">
                            <td className="nx-mobile-sticky-col px-3 py-3"><p className="font-bold text-[var(--app-text)]">{label}</p><p className="mt-0.5 font-mono text-[10px] text-[var(--muted-text)]">{sub.asset_tag || sub.device_id}</p></td>
                            <td className="px-3 py-3">
                              <p className="font-semibold text-[var(--app-text)]">{sub.name}</p>
                              <p className="mt-0.5 text-[10px] text-[var(--muted-text)]">{sub.profile_name || '未关联协议档'}{sub.template_name ? ` · ${sub.template_name} v${sub.template_version ?? '—'}` : ''}</p>
                              <p className="mt-0.5 text-[10px] text-[var(--muted-text)]">{sub.interval_seconds ? `${sub.interval_seconds} 秒周期` : '周期未知'}{sub.collector_name ? ` · ${sub.collector_name}` : ''}</p>
                            </td>
                            <td className="px-3 py-3"><StatusPill value={sub.desired_enabled ? 'ENABLED' : 'DISABLED'} type={sub.desired_enabled ? 'support' : 'connection'} label={sub.desired_enabled ? '已启用' : '已停用'} /></td>
                            <td className="px-3 py-3"><StatusPill value={rt?.publish_state} type="publish" /></td>
                            <td className="px-3 py-3"><StatusPill value={rt?.connection_state} type="connection" /></td>
                            <td className="px-3 py-3"><StatusPill value={rt?.data_state} type="data" /></td>
                            <td className="px-3 py-3 text-[10px] text-[var(--muted-text)]">{displayDate(rt?.last_valid_at)}</td>
                            <td className="px-3 py-3">
                              <div className="flex flex-wrap gap-1.5">
                                <button type="button" disabled={managedDisabled || Boolean(busy)} onClick={() => void handleSimulate(sub)} className="inline-flex items-center gap-1 rounded-md bg-cyan-700 px-2.5 py-1.5 text-[10px] font-bold text-white transition hover:bg-cyan-800 disabled:cursor-not-allowed disabled:opacity-50" title="使用厂商官方 Protobuf + JSON 样本模拟设备推流">{busy === 'simulate' ? <Loader2 size={12} className="animate-spin" /> : <Sparkles size={12} />}模拟推流</button>
                                <button type="button" disabled={managedDisabled || Boolean(busy)} onClick={() => void submitAction(sub, sub.desired_enabled ? 'disable' : 'enable')} className={`inline-flex items-center gap-1 rounded-md px-2 py-1.5 text-[10px] font-bold text-white disabled:cursor-not-allowed disabled:opacity-50 ${sub.desired_enabled ? 'bg-slate-600 hover:bg-slate-700' : 'bg-emerald-600 hover:bg-emerald-700'}`}>{busy === 'enable' || busy === 'disable' ? <Loader2 size={12} className="animate-spin" /> : sub.desired_enabled ? <Pause size={12} /> : <Play size={12} />}{sub.desired_enabled ? '停用' : '启用'}</button>
                                <button type="button" disabled={managedDisabled || Boolean(busy)} onClick={() => void submitAction(sub, 'retry')} className="inline-flex items-center gap-1 rounded-md border border-[var(--card-border)] px-2 py-1.5 text-[10px] font-bold text-[var(--app-text)] hover:bg-black/[0.04] disabled:cursor-not-allowed disabled:opacity-50 dark:hover:bg-white/[0.06]">{busy === 'retry' ? <Loader2 size={12} className="animate-spin" /> : <RotateCcw size={12} />}重试</button>
                                <button type="button" aria-expanded={expandedId === sub.id} onClick={() => setExpandedId((c) => (c === sub.id ? null : sub.id))} className="rounded-md px-2 py-1.5 text-[10px] font-bold text-cyan-700 hover:bg-cyan-50">{expandedId === sub.id ? '收起' : '详情'}</button>
                                <button type="button" disabled={managedDisabled || Boolean(busy)} onClick={() => void handleDelete(sub)} className="inline-flex items-center gap-1 rounded-md border border-rose-200 px-2 py-1.5 text-[10px] font-bold text-rose-600 hover:bg-rose-50 disabled:cursor-not-allowed disabled:opacity-50" title="删除此订阅">{busy === 'delete' ? <Loader2 size={12} className="animate-spin" /> : <Trash2 size={12} />}</button>
                              </div>
                            </td>
                          </tr>
                          {expandedId === sub.id && (
                            <tr><td colSpan={8} className="bg-black/[0.02] dark:bg-white/[0.025]">
                              {statusLoading ? <p className="flex items-center gap-2 p-3 text-[11px] text-[var(--muted-text)]"><Loader2 size={13} className="animate-spin" />正在加载状态详情…</p>
                                : statusIssue ? <p role="alert" className="p-3 text-[11px] text-rose-700">{statusIssue}</p>
                                : expandedStatus ? <StatusDetails status={expandedStatus} /> : <p className="p-3 text-[11px] text-[var(--muted-text)]">暂无状态详情。</p>}
                            </td></tr>
                          )}
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
                <Pagination currentPage={page} totalItems={totalSubscriptions} itemsPerPage={PAGE_SIZE} onPageChange={setPage} language="zh" itemLabel="条订阅" alwaysVisible />
              </div>
            ) : (
              <div className="mt-4 rounded-xl border border-dashed border-[var(--card-border)] px-4 py-10 text-center">
                {isLoading ? <Loader2 size={16} className="mx-auto animate-spin text-[var(--muted-text)]" /> : subscriptionIssue ? <XCircle size={18} className="mx-auto text-rose-500" /> : <CircleDashed size={18} className="mx-auto text-[var(--muted-text)]" />}
                <p className="mt-2 text-xs font-semibold text-[var(--app-text)]">{subscriptionIssue ? '订阅列表暂不可用' : '暂无匹配的 Telemetry 订阅'}</p>
                <p className="mt-1 text-[10px] text-[var(--muted-text)]">点击右上角「新增设备订阅」进入向导页，一键创建并模拟推流验证。</p>
              </div>
            )}
          </section>
        </div>
      )}

      {activeSubPage === 'protocols' && (
        <section className="rounded-2xl border border-[var(--card-border)] bg-[var(--card-bg)] p-4 shadow-sm md:p-5">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--card-border)] pb-3.5">
            <div className="flex flex-wrap items-center gap-3">
              <div className="inline-flex rounded-xl border border-[var(--card-border)] bg-black/[0.025] p-1 dark:bg-white/[0.04]">
                {([['profiles', ShieldCheck, 'text-cyan-700', 'bg-cyan-500/10 text-cyan-700', '内置协议档列表', filteredProfiles.length], ['models', Server, 'text-indigo-600', 'bg-indigo-500/10 text-indigo-700', '支持设备型号名录', filteredModelRows.length]] as const).map(([k, Icon, icls, bcls, lbl, cnt]) => (
                  <button key={k} type="button" onClick={() => setProtocolViewTab(k)} className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition ${protocolViewTab === k ? 'bg-[var(--card-bg)] text-[var(--app-text)] shadow-2xs' : 'text-[var(--muted-text)] hover:text-[var(--app-text)]'}`}>
                    <Icon size={14} className={icls} />{lbl}<span className={`rounded-full px-1.5 py-0.2 text-[10px] font-extrabold ${bcls}`}>{cnt}</span>
                  </button>
                ))}
              </div>
              {protocolViewTab === 'models' && (
                <div className="flex flex-wrap items-center gap-1">
                  {([['all', '全部分类'], ['园区接入与汇聚交换机', '园区接入/汇聚'], ['园区框式核心交换机', '园区框式核心'], ['数据中心交换机 (Leaf / Spine / Core)', '数据中心'], ['安全防火墙 / 无线 AC / 路由器', '防火墙/无线/路由']] as const).map(([k, l]) => {
                    const active = k === 'all' ? modelCategoryFilter === 'all' : modelCategoryFilter.includes(k.slice(0, 4));
                    return <button key={k} type="button" onClick={() => { setModelCategoryFilter(k); setModelPage(1); }} className={`rounded-lg px-2.5 py-1 text-[11px] font-semibold transition ${active ? 'bg-slate-800 text-white dark:bg-slate-200 dark:text-slate-900' : 'text-[var(--muted-text)] hover:bg-black/[0.04] hover:text-[var(--app-text)]'}`}>{l}</button>;
                  })}
                </div>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <FilterSearch className="relative w-full sm:w-64" placeholder={protocolViewTab === 'profiles' ? '搜索协议名称或 Sensor Path...' : '搜索型号 (如 S5135S / CE6885 / Catalyst 9300 / Nexus 9300)...'} value={modelSearch} onChange={(v) => { setModelSearch(v); setModelPage(1); }} />
              <div className="inline-flex rounded-xl border border-[var(--card-border)] bg-black/[0.02] p-0.5 dark:bg-white/[0.04]">
                {([['all', '全部'], ['h3c', '华三 H3C'], ['huawei', '华为 Huawei'], ['cisco', '思科 Cisco']] as const).map(([k, l]) => (
                  <button key={k} type="button" onClick={() => { setModelVendorFilter(k); setModelPage(1); }} className={`rounded-lg px-2.5 py-1 text-[11px] font-semibold transition ${modelVendorFilter === k ? 'bg-cyan-700 text-white' : 'text-[var(--muted-text)] hover:text-[var(--app-text)]'}`}>{l}</button>
                ))}
              </div>
            </div>
          </div>

          {protocolViewTab === 'profiles' && (
            <div className="nx-scroll-hint-x mt-3.5 overflow-x-auto rounded-xl border border-[var(--card-border)]">
              <table className="w-full min-w-[960px] text-left text-xs">
                <thead className="bg-black/[0.02] text-[11px] font-bold text-[var(--muted-text)] dark:bg-white/[0.03]">
                  <tr>
                    {['协议档名称', '厂商', '封装协议', '适用机型系列', '软件版本', '默认采集路径 (Sensor Paths)', '状态'].map((h, i) => <th key={h} className={`whitespace-nowrap ${i === 0 ? 'nx-mobile-sticky-col px-3.5' : 'px-3'} py-2.5`}>{h}</th>)}
                    <th className="whitespace-nowrap px-3.5 py-2.5 text-right">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--card-border)]">
                  {filteredProfiles.map((profile) => {
                    const vl = String(profile.vendor || '').toLowerCase(), vKey = vl.includes('huawei') ? 'huawei' : vl.includes('cisco') ? 'cisco' : 'h3c';
                    const uniquePaths = Array.from(new Set((profile.paths || []).map((i) => i.path))), badges = profileSeriesBadges(profile), isExp = expandedProfileId === profile.id;
                    const encap = vKey === 'cisco' ? 'gRPC MDT (kvGPB / JSON)' : profile.profile_key === 'huawei_ce6800_v200r005c10_grpc_json' ? 'gRPC JSON / GPB (serviceArgs)' : profile.profile_key === 'huawei_v600_campus_grpc_json' ? 'gRPC JSON (V600 YANG 2.0)' : vKey === 'huawei' ? 'gRPC JSON (serviceArgs)' : String(profile.adapter_key || profile.profile_key).includes('v3') ? '三层 JSON (v3)' : '二层 JSON (v2)';
                    return (
                      <Fragment key={profile.id}>
                        <tr className="align-middle transition hover:bg-black/[0.015] dark:hover:bg-white/[0.02]">
                          <td className="nx-mobile-sticky-col px-3.5 py-3"><p className="whitespace-nowrap font-bold text-[var(--app-text)]">{profileDisplayName(profile)}</p><code className="mt-0.5 block whitespace-nowrap font-mono text-[10px] text-[var(--muted-text)]">{profile.profile_key}</code></td>
                          <td className="whitespace-nowrap px-3 py-3"><span className={`inline-flex items-center whitespace-nowrap rounded-md px-2 py-0.5 text-[11px] font-bold ${vendorBadgeCls(vKey)}`}>{vKey === 'huawei' ? '华为 Huawei' : vKey === 'cisco' ? '思科 Cisco' : '华三 H3C'}</span></td>
                          <td className="whitespace-nowrap px-3 py-3"><span className="inline-flex whitespace-nowrap rounded-md border border-[var(--card-border)] bg-black/[0.02] px-2 py-0.5 font-mono text-[11px] font-semibold text-[var(--app-text)] dark:bg-white/[0.04]">{encap}</span></td>
                          <td className="px-3 py-3">
                            <div className="flex flex-wrap items-center gap-1">
                              {badges.visible.map((s) => <span key={s} className="inline-flex whitespace-nowrap rounded border border-[var(--card-border)] bg-black/[0.015] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[var(--app-text)] dark:bg-white/[0.03]">{s}</span>)}
                              {badges.extraCount > 0 && <button type="button" onClick={() => setProtocolViewTab('models')} className="inline-flex whitespace-nowrap rounded bg-cyan-500/10 px-1.5 py-0.5 text-[10px] font-bold text-cyan-700 hover:bg-cyan-500/20 dark:text-cyan-300" title={profile.model_scope}>+{badges.extraCount} 系列</button>}
                            </div>
                          </td>
                          <td className="whitespace-nowrap px-3 py-3 font-mono text-[11px] text-[var(--muted-text)]">{profileFriendlyVersion(profile)}</td>
                          <td className="px-3 py-3">
                            <div className="flex flex-wrap items-center gap-1">
                              {uniquePaths.slice(0, 2).map((p) => <code key={p} className="whitespace-nowrap rounded bg-black/[0.04] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[var(--app-text)] dark:bg-white/[0.06]">{p}</code>)}
                              {uniquePaths.length > 2 && <span className="whitespace-nowrap rounded bg-black/[0.04] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--muted-text)]">+{uniquePaths.length - 2} 路径</span>}
                            </div>
                          </td>
                          <td className="whitespace-nowrap px-3 py-3"><StatusPill value={profile.support_status} type="support" /></td>
                          <td className="whitespace-nowrap px-3.5 py-3 text-right">
                            <div className="inline-flex items-center gap-1.5">
                              <button type="button" onClick={() => setExpandedProfileId((c) => (c === profile.id ? null : profile.id))} className="whitespace-nowrap rounded-lg border border-[var(--card-border)] px-2.5 py-1 text-[11px] font-semibold text-[var(--app-text)] transition hover:bg-black/[0.04]">{isExp ? '收起' : `指标明细 (${(profile.paths || []).length})`}</button>
                              <button type="button" onClick={() => switchSubPage('onboarding')} className="whitespace-nowrap rounded-lg bg-cyan-700 px-2.5 py-1 text-[11px] font-bold text-white transition hover:bg-cyan-800">去开通</button>
                            </div>
                          </td>
                        </tr>
                        {isExp && (
                          <tr><td colSpan={8} className="bg-black/[0.015] px-4 py-3 dark:bg-white/[0.02]">
                            <div className="space-y-2">
                              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                                <span className="text-[var(--muted-text)]">完整支持机型范围：<code className="font-mono text-[var(--app-text)]">{profile.model_scope}</code></span>
                                {profile.official_sources?.[0] && <a href={profile.official_sources[0]} target="_blank" rel="noreferrer" className="font-semibold text-cyan-700 hover:underline">查看厂商官方 Telemetry 配置手册 ↗</a>}
                              </div>
                              <div className="overflow-x-auto rounded-lg border border-[var(--card-border)] bg-[var(--card-bg)]">
                                <table className="w-full text-left text-[11px]">
                                  <thead className="bg-black/[0.02] text-[10px] font-bold text-[var(--muted-text)]"><tr><th className="px-3 py-1.5">官方传感器路径 (Sensor Path)</th><th className="px-3 py-1.5">标准化 Prometheus 指标名</th><th className="px-3 py-1.5">状态</th></tr></thead>
                                  <tbody className="divide-y divide-[var(--card-border)]">
                                    {(profile.paths || []).map((item, idx) => <tr key={`${item.path}:${item.metric_key}:${idx}`}><td className="px-3 py-1.5 font-mono font-bold text-[var(--app-text)]">{item.path}</td><td className="px-3 py-1.5 font-mono text-cyan-800 dark:text-cyan-300">nexora_telemetry_{item.metric_key}</td><td className="px-3 py-1.5"><StatusPill value={item.validation_status} type="support" /></td></tr>)}
                                  </tbody>
                                </table>
                              </div>
                            </div>
                          </td></tr>
                        )}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          {protocolViewTab === 'models' && (
            <div className="nx-scroll-hint-x mt-3.5 overflow-x-auto rounded-xl border border-[var(--card-border)]">
              <table className="w-full min-w-[920px] text-left text-xs">
                <thead className="bg-black/[0.02] text-[11px] font-bold text-[var(--muted-text)] dark:bg-white/[0.03]">
                  <tr><th className="w-12 whitespace-nowrap px-3 py-2.5 text-center">#</th>{['设备具体型号 (SKU)', '厂商', '所属系列', '设备分类', '软件版本要求', '默认匹配协议档', '状态'].map((h, colIdx) => <th key={h} className={`${colIdx === 0 ? 'nx-mobile-sticky-col ' : ''}whitespace-nowrap px-3 py-2.5`}>{h}</th>)}</tr>
                </thead>
                <tbody className="divide-y divide-[var(--card-border)]">
                  {pagedModelRows.map((row, idx) => (
                    <tr key={`${row.vendor}:${row.sku}`} className="hover:bg-black/[0.015] dark:hover:bg-white/[0.02]">
                      <td className="whitespace-nowrap px-3 py-2.5 text-center font-mono text-[11px] text-[var(--muted-text)]">{(safeModelPage - 1) * modelPageSize + idx + 1}</td>
                      <td className="nx-mobile-sticky-col whitespace-nowrap px-3 py-2.5 font-mono font-extrabold text-[var(--app-text)]">{row.sku}</td>
                      <td className="whitespace-nowrap px-3 py-2.5"><span className={`inline-flex items-center whitespace-nowrap rounded-md px-2 py-0.5 text-[11px] font-bold ${vendorBadgeCls(row.vendor)}`}>{row.vendorLabel}</span></td>
                      <td className="whitespace-nowrap px-3 py-2.5 font-semibold text-[var(--app-text)]">{row.seriesName}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-[var(--muted-text)]">{row.category}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 font-mono text-[11px] text-[var(--muted-text)]">{row.osVersion}</td>
                      <td className="whitespace-nowrap px-3 py-2.5 font-mono text-[11px] text-cyan-800 dark:text-cyan-300">{row.defaultProfileKey}</td>
                      <td className="whitespace-nowrap px-3 py-2.5"><StatusPill value="DOCUMENTED" type="support" label="已内置支持" /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <Pagination currentPage={safeModelPage} totalItems={filteredModelRows.length} itemsPerPage={modelPageSize} onItemsPerPageChange={(s) => { setModelPageSize(s); setModelPage(1); }} onPageChange={setModelPage} language="zh" itemLabel="款官方核验型号" alwaysVisible />
            </div>
          )}
        </section>
      )}

      {activeSubPage === 'capacity' && (
        <div className="space-y-4">
          <section className="rounded-2xl border border-[var(--card-border)] bg-[var(--card-bg)] p-4 shadow-sm md:p-5">
            <h2 className="flex items-center gap-2 text-sm font-extrabold text-[var(--app-text)]"><Server size={16} className="text-cyan-700" />gRPC Dial-out 接收器端点与协议解包服务列表</h2>
            <div className="nx-scroll-hint-x mt-3 overflow-x-auto rounded-xl border border-[var(--card-border)]">
              <table className="w-full min-w-[760px] text-left text-[11px]">
                <thead className="bg-black/[0.025] text-[10px] font-bold text-[var(--muted-text)] dark:bg-white/[0.035]">
                  <tr>{['服务模块', 'gRPC 服务标识 / 监听端点', 'Protobuf 消息帧格式', '安全与认证模式', '运行状态'].map((h, colIdx) => <th key={h} className={`${colIdx === 0 ? 'nx-mobile-sticky-col ' : ''}px-3 py-2.5`}>{h}</th>)}</tr>
                </thead>
                <tbody className="divide-y divide-[var(--card-border)]">
                  <tr>
                    <td className="nx-mobile-sticky-col px-3 py-2.5 font-bold text-[var(--app-text)]">本地 Telemetry gRPC 接收器</td>
                    <td className={`px-3 py-2.5 font-mono font-bold ${collectors[0]?.endpoint_configured && collectors[0]?.target_address ? 'text-cyan-700 dark:text-cyan-300' : 'text-amber-700 dark:text-amber-300'}`}>
                      {collectors[0]?.endpoint_configured && collectors[0]?.target_address ? `${collectors[0].target_address}:${collectors[0].grpc_port || 10051}` : `${UNCONFIGURED_TELEMETRY_ENDPOINT_PLACEHOLDER}:${collectors[0]?.grpc_port || 10051}`}
                    </td>
                    <td className="px-3 py-2.5 text-[var(--muted-text)]">HTTP/2 + Protobuf 双向流</td>
                    <td className="px-3 py-2.5 text-[var(--muted-text)]">无 TLS 直连 (no-tls + IP 白名单) / mTLS 双向证书</td>
                    <td className="px-3 py-2.5">
                      {metadataLoading && !collectors.length ? <StatusPill value="CONNECTING" type="connection" label="探测中…" />
                        : collectors[0]?.runtime_health?.listener_online ? (
                          <div>
                            <StatusPill value="CONNECTED" type="connection" label="监听就绪" />
                            {(collectors[0].runtime_health.accepted_messages != null || collectors[0].runtime_health.forwarded_samples != null) && (
                              <p className="mt-1 font-mono text-[10px] text-[var(--muted-text)]">已接收 {(collectors[0].runtime_health.accepted_messages ?? 0).toLocaleString('zh-CN')} 帧 · 已转发 {(collectors[0].runtime_health.forwarded_samples ?? 0).toLocaleString('zh-CN')} 样本</p>
                            )}
                          </div>
                        ) : (
                          <div>
                            <StatusPill value="ERROR" type="connection" label="未启动 / 不可达" />
                            {collectors[0]?.runtime_health?.checked_at && <p className="mt-1 font-mono text-[10px] text-[var(--muted-text)]">最近探测：{displayDate(collectors[0].runtime_health.checked_at)}</p>}
                          </div>
                        )}
                    </td>
                  </tr>
                  {STATIC_DECODERS.map(([name, svc, fmt, auth]) => (
                    <tr key={svc}>
                      <td className="nx-mobile-sticky-col px-3 py-2.5 font-bold text-[var(--app-text)]">{name}</td>
                      <td className="px-3 py-2.5 font-mono text-[var(--app-text)]">{svc}</td>
                      <td className="px-3 py-2.5 font-mono text-[var(--muted-text)]">{fmt}</td>
                      <td className="px-3 py-2.5 text-[var(--muted-text)]">{auth}</td>
                      <td className="px-3 py-2.5"><StatusPill value="DOCUMENTED" type="support" label="已启用" /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <section className="rounded-2xl border border-[var(--card-border)] bg-[var(--card-bg)] p-4 shadow-sm md:p-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div><h2 className="flex items-center gap-2 text-sm font-extrabold text-[var(--app-text)]"><Gauge size={16} className="text-amber-600" />采集器容量摘要</h2><p className="mt-1 text-[11px] text-[var(--muted-text)]">对比准入上限、已预留和实际观测值。</p></div>
              <label className="flex items-center gap-2 text-[10px] font-semibold text-[var(--muted-text)] max-md:w-full max-md:[&>select]:min-w-0 max-md:[&>select]:flex-1">采集器
                <select value={selectedCollectorId} onChange={(e) => setSelectedCollectorId(e.target.value)} disabled={!collectorOptions.length} className="max-w-[240px] rounded-lg border border-[var(--card-border)] bg-[var(--card-bg)] px-2 py-1.5 text-[11px] text-[var(--app-text)] disabled:opacity-50">
                  {collectorOptions.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
                </select>
              </label>
            </div>
            {capacityLoading ? <div className="mt-3 flex items-center gap-2 rounded-xl border border-dashed border-[var(--card-border)] px-3 py-7 text-xs text-[var(--muted-text)]"><Loader2 size={14} className="animate-spin" />正在加载容量摘要…</div>
              : capacityIssue ? <div role="alert" className={`mt-3 flex items-start gap-2 rounded-xl border px-3 py-3 text-xs ${capacityIssue.forbidden ? 'border-rose-200 bg-rose-50 text-rose-700' : 'border-amber-200 bg-amber-50 text-amber-800'}`}>{capacityIssue.forbidden ? <ShieldAlert size={14} className="mt-0.5 shrink-0" /> : <AlertTriangle size={14} className="mt-0.5 shrink-0" />}{capacityIssue.message}</div>
              : capacity ? <CapacityTable capacity={capacity} />
              : <div className="mt-3 rounded-xl border border-dashed border-[var(--card-border)] px-4 py-8 text-center">{collectorOptions.length ? <Database size={18} className="mx-auto text-[var(--muted-text)]" /> : <Server size={18} className="mx-auto text-[var(--muted-text)]" />}<p className="mt-2 text-xs font-semibold text-[var(--app-text)]">{collectorOptions.length ? '暂无容量摘要' : '当前订阅页没有关联采集器'}</p></div>}
          </section>
        </div>
      )}
    </section>
  );
};

export default TelemetryManagementPage;
