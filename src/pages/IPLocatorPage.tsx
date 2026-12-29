import React, { useState, useCallback, useEffect, useRef, useMemo } from 'react';
import {
  Search, MapPin, ArrowRight, Loader2, Server, Monitor, Network, AlertCircle, ChevronDown, ChevronUp,
  Cable, Clock, RotateCcw, Activity, Wifi, Globe, Zap, CheckCircle2, XCircle, Minus, Database,
  RefreshCw, Filter, Download, X, ShieldAlert, Check, Play, FileText, Copy, Router, ExternalLink,
  Cpu, MemoryStick, Eye, Users, Terminal,
} from 'lucide-react';
import { useSearchParams } from 'react-router-dom';
import PageHero from '../components/PageHero';
import { ActionButton } from '../components/ui/ActionIconButton';
import { CrudModal } from '../components/ui/CrudModal';
import { IconInputField } from '../components/ui/IconInputField';
import { TableExportMenu } from '../components/ui/TableExportMenu';
import { VirtualDataTable, type VirtualColumnDef } from '../components/ui/VirtualDataTable';
import { MobileCard, MobileCardField, MobileCardList } from '../components/ui/MobileCardList';
import Pagination from '../components/Pagination';
import { useIsMobile } from '../hooks/useIsMobile';
import { DevicePanoramaPanel } from '../components/ipam/DevicePanoramaPanel';
import { authHeaders } from '../api/http';
import { formatMacAddress } from '../utils/resourceFormatters';
import { formatMacLookupMessage, macLookupStatusLabel, type MacLookupInfo } from '../utils/macLookup';
import { formatLocationType } from '../utils/ipLocator';
import { locateIpWithRun, type LocatorRunStage } from '../utils/ipLocatorRuns';
import { summarizeLocatorCache } from '../utils/ipLocatorCacheSummary';
import { buildMacChangeExportData, filterMacChangeEntries, loadAllMacChangeEntries } from './ipLocatorExport';

interface IPLocatorPageProps { language: string; t: (key: string) => string; mode?: 'diagnose-only' | 'toolbox' | 'nsot-only'; }
interface LocationEntry { switch_id: string; switch_name: string; port: string; vlan: string; vlan_source?: string; type: string; is_uplink: boolean; uplink_neighbor?: string; uplink_port?: string; note?: string; }
interface TraceHop { switch_id?: string; switch_name?: string; port?: string; vlan?: string; type?: string; is_uplink?: boolean; is_aggregation?: boolean; is_trunk?: boolean; neighbor_name?: string; neighbor_port?: string; evidence?: string; }
interface VlanMemberCandidate { device_id?: string; interface_name: string; description?: string; interface_type?: string; port_mode?: string; tagging?: string; source?: string; last_seen?: string; mac_match?: boolean; mac_match_last_updated?: string; mac_match_fresh?: boolean; access_confirmed?: boolean; evidence?: string[]; }
interface AdjDevice { device: string; device_id?: string; port?: string; peer_port?: string; }
interface LocatorContext {
  address: { ip: string; type: string; prefix: string; prefix_length?: number | null; netmask: string; network_type: string; purpose: string; status: string; ledger_status?: string; last_seen: string };
  l2: { mac: string; vlan: string; vlan_name: string; vlan_source: string; switch_id: string; switch_name: string; port: string; description: string; admin_status: string; oper_status: string; mode: string; native_vlan: string; allowed_vlans: string; last_seen: string; port_confidence?: 'unknown' | 'candidate' | 'confirmed' | 'ambiguous' | 'device_interface'; port_source?: string; arp_device_id?: string; arp_device?: string; arp_interface?: string; vlan_member_candidates?: VlanMemberCandidate[] };
  l3: { gateway: string; gateway_device: string; gateway_device_id?: string; gateway_interface: string; vrf: string; next_hop: string; route_source: string; route_interface: string; route_last_updated: string; upstream_devices?: AdjDevice[]; downstream_devices?: AdjDevice[]; adjacent_devices?: AdjDevice[] };
  business: { hostname: string; asset_type: string; department: string; tenant: string; site: string; owner: string; criticality: string; description: string; config_backup_at: string; business_systems?: string[]; business_level?: string; open_alerts: Array<{ id: string; severity: string; title: string; created_at: string; interface: string }> };
  freshness: { endpoint_last_seen: string; arp_last_updated: string; mac_last_updated: string; interface_last_seen: string; collected_at: string };
  path: Array<{ kind: string; label: string; detail: string }>;
}
interface VipInfo {
  id?: string; address?: string; vip_type?: string; status?: string; interface_name?: string; prefix_cidr?: string; address_space_id?: string; address_space_name?: string; updated_at?: string | null;
  primary?: { device_id: string; hostname: string } | null; backup?: { device_id: string; hostname: string } | null;
  fhrp_group?: { protocol: string; group_id: string; display_name: string } | null;
  collection_states?: Array<{ device_id: string; hostname: string; latest_status: string; last_error_code: string; last_attempt_at: string | null; last_success_at: string | null }>;
  observations?: Array<{ device_id: string; hostname: string; protocol: string; group_id: number; interface_name: string; state: string; priority: number | null; observed_at: string | null; virtual_mac: string }>;
  current_master?: { hostname: string; state: string; observed_at: string | null } | null; controller_scope_complete?: boolean; ambiguous?: boolean; candidates?: VipInfo[];
}
interface HistoricalLastSeen { status: string; ip: string; mac: string; device_id: string; device: string; port: string; vlan: string; last_seen: string; source: string; }
interface LocateResult {
  target_ip: string; ip?: string; query_type?: 'ip' | 'mac'; queried_mac_display?: string;
  related_ips?: Array<{ ip: string; source?: string; device_name?: string; interface_name?: string; vlan?: string; observed_at?: string }>;
  found: boolean; mac: string | null; mac_display: string | null;
  arp_source: { device_id: string; device: string; interface: string; vlan?: string } | null;
  locations: LocationEntry[]; searched_devices: { arp: string[]; mac: string[]; lldp: string[] };
  cache?: { enabled: boolean; arp_cache_hit: boolean; ttl_seconds: number; force_refresh: boolean; cached_at: string | null; endpoint_cache_stale?: boolean; endpoint_cache_age_seconds?: number | null };
  evidence_collected_at?: string | null;
  cache_provenance?: Array<{ stage: string; device_id: string; device: string; vrf: string; variant: string; source: string; redis_write_attempted?: boolean; redis_write_ack?: boolean }>;
  timestamp: string; errors: string[]; trace_status?: string; trace_hops?: TraceHop[]; trace_steps?: string[];
  mac_lookup?: MacLookupInfo; mac_lookup_attempts?: MacLookupInfo[]; context?: LocatorContext; vip_info?: VipInfo;
  location?: { device_id?: string; device?: string; port?: string; ip_classification?: string; is_down?: boolean; canonical_mgmt_ip?: string; endpoint_classification?: string; edge_port_warning?: { code: string; active_mac_count: number; message: string }; peer_relationship?: { peer_hostname: string; peer_interface: string; peer_ip: string; peer_mgmt_ip?: string } };
  historical_last_seen?: HistoricalLastSeen;
}
interface ProbeResult {
  target: string; mode: string; source_device: string | null; timestamp: string;
  tests: { ping?: { success: boolean; loss_percent: number; rtt: { min?: number; avg?: number; max?: number }; output: string; device?: string }; tcp?: Array<{ success: boolean; port: number; latency_ms: number; detail: string }>; traceroute?: { success: boolean; hops: Array<{ hop: number; ip: string; rtt_ms: number[]; timeout: boolean }>; output: string; device?: string }; error?: string };
}
interface ArpEntry { ip: string; mac: string; mac_raw: string; interface: string; device: string; device_id: number | null; cached_at: string; ttl_remaining: number; vendor: string; vlan?: string; vlan_id?: number | null; vlan_source?: string; age_seconds?: number | null; freshness?: 'fresh' | 'stale' | 'unknown'; collection_scope?: 'in_scope' | 'out_of_scope' | 'unknown'; }
interface ArpTableData { total: number; out_of_scope_total?: number; ttl_seconds: number; sweep_interval_seconds: number; entries: ArpEntry[]; timestamp: string; }
interface MacChangeEntry { id: number; ip: string; old_mac: string; new_mac: string; old_vendor: string; new_vendor: string; old_device: string; new_device: string; detected_at: string; }
interface MacChangesData { total: number; entries: MacChangeEntry[]; timestamp: string; }
interface DeviceLite { id: number; hostname: string; ip_address: string; platform?: string; cpu_usage?: number; memory_usage?: number; status?: string; model?: string; vendor?: string; role?: string; device_category?: string; username?: string; }
type TabMode = 'locate' | 'probe' | 'arp-table' | 'mac-changes' | 'diagnose' | 'nsot';
type NsotSubTab = 'endpoints' | 'neighbors' | 'bgp_stats' | 'bfd_sessions';

const PATH_KIND_LABELS: Record<string, [string, string]> = {
  ip: ['IP 地址', 'IP Address'], mac: ['MAC 地址', 'MAC Address'], access: ['接入设备', 'Access Device'],
  vlan: ['二层 VLAN', 'Layer 2 VLAN'], transit: ['中间设备', 'Transit Device'], gateway: ['网关设备', 'Gateway Device'], network: ['目标网段', 'Target Network'],
};
const VLAN_SOURCE_LABELS: Record<string, [string, string]> = {
  arp: ['ARP 表', 'ARP table'], arp_table: ['ARP 表', 'ARP table'], arp_interface: ['ARP 接口', 'ARP interface'],
  mac_table: ['MAC 表', 'MAC table'], interface_snapshot: ['接口快照', 'Interface snapshot'], cmdb_cli_snapshot: ['CMDB VLAN 快照', 'CMDB VLAN snapshot'], unknown: ['未知', 'Unknown'],
};
const ADDRESS_TYPE_LABELS: Record<string, [string, string]> = {
  management: ['管理网', 'Management'], transit: ['互联/传输网', 'Transit'], loopback: ['环回地址', 'Loopback'], user_access: ['用户接入网', 'User Access'],
  network_service: ['网络服务网', 'Network Service'], wan: ['广域网', 'WAN'], vpn: ['VPN 网络', 'VPN'], vip: ['虚拟服务地址', 'VIP'],
  server: ['服务器网', 'Server'], unclassified: ['未分类', 'Unclassified'], unknown: ['未知', 'Unknown'],
};
const ROUTE_PROTO_ALIASES: Record<string, string> = {
  c: 'connected', connected: 'connected', direct: 'connected', l: 'local', local: 'local', s: 'static', static: 'static',
  p: 'periodic_static', periodic_static: 'periodic_static', 'periodic static': 'periodic_static', u: 'user_static', user_static: 'user_static', 'user static': 'user_static',
  o: 'ospf', ospf: 'ospf', b: 'bgp', bgp: 'bgp', d: 'eigrp', eigrp: 'eigrp', i: 'isis', isis: 'isis', 'is-is': 'isis', r: 'rip', rip: 'rip',
};
const PROTO_BADGE_COLORS: Record<string, string> = {
  ospf: 'bg-blue-50 dark:bg-blue-900/20 text-blue-600 dark:text-blue-400', bgp: 'bg-purple-50 dark:bg-purple-900/20 text-purple-600 dark:text-purple-400',
  eigrp: 'bg-orange-50 dark:bg-orange-900/20 text-orange-600 dark:text-orange-400', isis: 'bg-cyan-50 dark:bg-cyan-900/20 text-cyan-600 dark:text-cyan-400',
  rip: 'bg-pink-50 dark:bg-pink-900/20 text-pink-600 dark:text-pink-400', static: 'bg-amber-50 dark:bg-amber-900/20 text-amber-600 dark:text-amber-400',
  periodic_static: 'bg-amber-50 dark:bg-amber-900/20 text-amber-600 dark:text-amber-400', user_static: 'bg-amber-50 dark:bg-amber-900/20 text-amber-600 dark:text-amber-400',
  connected: 'bg-emerald-50 dark:bg-emerald-900/20 text-emerald-600 dark:text-emerald-400', local: 'bg-teal-50 dark:bg-teal-900/20 text-teal-600 dark:text-teal-400',
  direct: 'bg-emerald-50 dark:bg-emerald-900/20 text-emerald-600 dark:text-emerald-400',
};
const INV_TYPE_COLORS: Record<string, string> = {
  loopback: 'bg-violet-50 dark:bg-violet-900/20 text-violet-600 dark:text-violet-400', physical: 'bg-cyan-50 dark:bg-cyan-900/20 text-cyan-600 dark:text-cyan-400',
  vlan: 'bg-amber-50 dark:bg-amber-900/20 text-amber-600 dark:text-amber-400', tunnel: 'bg-rose-50 dark:bg-rose-900/20 text-rose-600 dark:text-rose-400',
};
const EMPTY_NSOT_FILTERS: Record<string, string> = {
  epIp: '', epMac: '', epSwitch: '', epVlan: '', epStatus: 'all', epSource: 'all', invIp: '', invDevice: '', invType: 'all',
  routeDevice: '', routePrefix: '', routeNextHop: '', routeProtocol: 'all', neighDevice: '', neighProtocol: 'all',
  bgpDevice: '', bgpVrf: '', bgpAf: 'all',
  bfdDevice: '', bfdPeer: '', bfdState: 'all',
};
const P8_FAIL_RE = /(?:100(?:\.0+)?%\s*(?:packet\s+loss|loss)|丢包率\s*100(?:\.0+)?%|request\s*time\s*out|request\s*timeout|timeout|未收到响应|探测失败|验证失败)/i;
const findP8Step = (steps?: any[]) => (Array.isArray(steps) ? steps : []).find((s) => /^P8\.(?!5\.)/.test(String(s?.name || '')));
const isP8Failed = (step: any) => Boolean(step && (step.status !== 'success' || P8_FAIL_RE.test(`${step.message || ''}\n${step.log || ''}`)));

const formatPathKind = (k: string, zh: boolean) => (PATH_KIND_LABELS[k] || [k, k])[zh ? 0 : 1];
const formatVlanSrc = (src: string, zh: boolean) => { const k = String(src || '').trim().toLowerCase(); return !k ? (zh ? '未知' : 'Unknown') : (VLAN_SOURCE_LABELS[k]?.[zh ? 0 : 1] || src); };
const formatExactTime = (v: string, zh: boolean) => {
  if (!v) return zh ? '暂无时间' : 'No timestamp';
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? v : new Intl.DateTimeFormat(zh ? 'zh-CN' : 'en-US', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }).format(d);
};
const formatRelTime = (iso: string, zh: boolean) => {
  try {
    const t = new Date(iso);
    if (Number.isNaN(t.getTime())) return iso;
    const s = Math.max(0, Math.round((Date.now() - t.getTime()) / 1000));
    if (s < 5) return zh ? '刚刚' : 'just now';
    if (s < 60) return zh ? `${s} 秒前` : `${s}s ago`;
    const m = Math.floor(s / 60);
    if (m < 60) return zh ? `${m} 分钟前` : `${m}m ago`;
    const h = Math.floor(m / 60);
    return h < 48 ? (zh ? `${h} 小时前` : `${h}h ago`) : (zh ? `${Math.floor(h / 24)} 天前` : `${Math.floor(h / 24)}d ago`);
  } catch { return iso; }
};
const isPrivateIpv4 = (ip: string) => {
  const p = String(ip || '').trim().split('.').map(Number);
  return p.length === 4 && !p.some((n) => Number.isNaN(n) || n < 0 || n > 255) && (p[0] === 10 || (p[0] === 172 && p[1] >= 16 && p[1] <= 31) || (p[0] === 192 && p[1] === 168) || (p[0] === 100 && p[1] >= 64 && p[1] <= 127));
};
const formatAddressRole = (typeVal: string, ip: string, zh: boolean) => {
  const c = String(typeVal || '').trim().toLowerCase();
  if (!c || c === 'unknown' || c === 'unclassified') return isPrivateIpv4(ip) ? (zh ? '未登记（私网地址）' : 'Unregistered (Private)') : (zh ? '未登记' : 'Unregistered');
  return (ADDRESS_TYPE_LABELS[typeVal] || [typeVal, typeVal])[zh ? 0 : 1] || typeVal;
};
const formatVlanLabel = (vlan: string, name?: string) => {
  const v = String(vlan || '').trim(), n = String(name || '').trim();
  return !v ? '' : (!n || new RegExp(`^vlan[\\s_-]*0*${v}$`, 'i').test(n) ? `VLAN ${v}` : `VLAN ${v} · ${n}`);
};
const formatPortState = (admin?: string, oper?: string, mode?: string) => {
  const clean = (v?: string) => { const s = String(v || '').trim(); return s && s.toLowerCase() !== 'unknown' && s !== '-' && s !== '--' ? s : ''; };
  const states = [clean(admin), clean(oper)].filter(Boolean).map((v) => v.toUpperCase()).join('/');
  const cm = clean(mode);
  return [states, cm ? cm[0].toUpperCase() + cm.slice(1).toLowerCase() : ''].filter(Boolean).join(' · ');
};
const formatVrf = (vrf?: string) => { const c = String(vrf || '').trim(); return !c ? '' : ['default', 'global'].includes(c.toLowerCase()) ? 'Global (default)' : c; };
const formatNextHop = (nh: string, zh: boolean) => { const c = String(nh || '').trim(); return !c ? '' : c.toLowerCase() === 'directly connected' ? (zh ? '直连 (Directly Connected)' : 'Directly Connected') : c; };
const formatRouteProto = (proto: string, zh: boolean) => {
  const c = String(proto || '').trim(), l = c.toLowerCase();
  if (['connected', 'direct', 'local'].includes(l)) return zh ? 'Direct (直连)' : 'Direct';
  if (l === 'static') return zh ? 'Static (静态)' : 'Static';
  return ['bgp', 'ospf', 'isis', 'rip', 'eigrp'].includes(l) ? l.toUpperCase() : c;
};
const normProto = (proto: string) => {
  const p = (proto || '').trim().toLowerCase();
  if (ROUTE_PROTO_ALIASES[p]) return ROUTE_PROTO_ALIASES[p];
  for (const k of ['ospf', 'bgp', 'eigrp', 'isis', 'rip']) if (p.startsWith(k)) return k;
  return p.startsWith('is-is') ? 'isis' : p;
};
const isServerPlatform = (p: string) => ['linux', 'ubuntu', 'centos', 'debian', 'redhat', 'rocky', 'alma', 'server', 'windows'].some((k) => (p || '').toLowerCase().includes(k));
const isMacQuery = (v: string) => /^([0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}$/.test(v.trim()) || /^([0-9a-fA-F]{4}[.:-]){2}[0-9a-fA-F]{4}$/.test(v.trim()) || /^[0-9a-fA-F]{12}$/.test(v.trim());
const fmtAdjList = (list?: AdjDevice[]) => list?.map((i) => `${i.device}${i.port ? ` (${i.port}${i.peer_port ? ` ↔ ${i.peer_port}` : ''})` : ''}`).join(', ');
const fmtTs = (s?: string) => s?.replace('T', ' ').slice(0, 19) || '';

const FreshnessItem: React.FC<{ label: string; value: string; thresholdSeconds: number; zhLang: boolean }> = ({ label, value, thresholdSeconds, zhLang }) => {
  const parsed = value ? new Date(value).getTime() : NaN;
  const age = Number.isNaN(parsed) ? null : Math.max(0, Math.round((Date.now() - parsed) / 1000));
  const status = age === null ? (zhLang ? '未知' : 'Unknown') : age <= thresholdSeconds ? (zhLang ? '较新' : 'Fresh') : (zhLang ? '较旧' : 'Stale');
  const cls = age === null ? 'text-black/35 dark:text-white/35' : age <= thresholdSeconds ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400';
  return (
    <div className="rounded-lg border border-black/5 dark:border-white/10 bg-white/80 dark:bg-white/[0.04] px-3 py-2" title={value || (zhLang ? '该类数据尚未采集' : 'No observation yet')}>
      <div className="flex items-center gap-1.5 text-[10px] text-black/45 dark:text-white/45"><Clock size={10} /><span>{label}</span><span className={`ml-auto font-medium ${cls}`}>{status}</span></div>
      <div className="mt-1 text-[11px] font-medium text-black/70 dark:text-white/70">{value ? formatExactTime(value, zhLang) : (zhLang ? '暂无采集记录' : 'No observation')}</div>
      {value && <div className="mt-0.5 text-[10px] text-black/35 dark:text-white/35">{formatRelTime(value, zhLang)}</div>}
    </div>
  );
};

const ContextCard: React.FC<{ title: string; icon: React.ComponentType<any>; fields: Array<[string, string | number | null | undefined, boolean?, string?]>; footer?: React.ReactNode }> = ({ title, icon: Icon, fields, footer }) => (
  <div className="rounded-xl border border-black/5 dark:border-white/10 bg-white/70 dark:bg-white/[0.04] p-4">
    <div className="flex items-center gap-2 mb-3"><Icon size={14} className="text-[#0891b2]" /><p className="text-xs font-semibold text-[#164e63] dark:text-[var(--app-text)]">{title}</p></div>
    <div className="space-y-2">
      {fields.map(([label, value, mono, tone]) => (
        <div key={label} className="flex items-start justify-between gap-3 text-xs">
          <span className="text-black/40 dark:text-white/40 flex-shrink-0">{label}</span>
          <span className={`${mono ? 'font-mono' : ''} ${tone || 'text-black/70 dark:text-white/70'} text-right break-all`}>{value || '-'}</span>
        </div>
      ))}
      {footer}
    </div>
  </div>
);

const HistoricalLastSeenBox: React.FC<{ data: HistoricalLastSeen; zh: boolean }> = ({ data, zh }) => (
  <div className="mt-3 rounded-xl border border-amber-300/60 dark:border-amber-500/30 bg-white/80 dark:bg-black/20 px-3.5 py-2.5 text-xs">
    <p className="font-semibold text-amber-800 dark:text-amber-300">{zh ? '历史最后观测位置（当前未确认）' : 'Last observed location (not confirmed current)'}</p>
    <p className="mt-1 break-all font-mono text-black/75 dark:text-white/80">{data.device} : {data.port || '-'}{data.vlan ? ` (VLAN ${data.vlan})` : ''}{data.mac ? ` · MAC ${data.mac}` : ''}</p>
    <p className="mt-0.5 text-[11px] text-black/50 dark:text-white/50">{zh ? '最后观测时间' : 'Last observed'}: {formatExactTime(data.last_seen, zh)}</p>
  </div>
);

const generateSequenceEvents = (result: any, lanes?: any[]) => {
  if (!result?.hops) return [];
  const events: any[] = [];
  const { hops, protocol: proto = 'ICMP', port = 80 } = result;
  const probeStep = findP8Step(result.steps);
  const probeText = `${probeStep?.message || ''}\n${probeStep?.log || ''}`;
  const probeFailed = isP8Failed(probeStep);
  const getCol = (id: string, fb: number) => { const idx = lanes ? lanes.findIndex((l) => l.id === id) : -1; return idx !== -1 ? idx : fb; };
  const targetIdx = lanes ? lanes.length - 1 : hops.length + 1;
  const lastIsTarget = hops.length > 0 && hops[hops.length - 1].ip === result.target_ip;
  hops.forEach((hop: any, idx: number) => {
    if (lastIsTarget && idx === hops.length - 1) return;
    const hopIdx = getCol(`hop-${idx}`, idx + 1), ttl = idx + 1;
    events.push({ id: `probe-${idx}`, type: 'probe', startCol: 0, endCol: hopIdx, status: hop.status, direction: 'forward', label: proto === 'TCP' ? `Probe SYN (TTL=${ttl})` : `Probe Ping (TTL=${ttl})` });
    if (hop.status !== 'blocked' && hop.status !== 'timeout' && !probeFailed) {
      const lat = hop.rtt_ms?.length ? ` (${Math.round(hop.rtt_ms[0])}ms)` : '';
      events.push({ id: `response-${idx}`, type: 'response', startCol: 0, endCol: hopIdx, status: 'active', direction: 'backward', label: `ICMP TTL Expired${lat}` });
    }
  });
  const isReachable = Boolean(result.report?.conclusion === 'reachable' && !probeFailed);
  const isPortFailed = Boolean(probeFailed || result.report?.conclusion === 'interrupted');
  const isTimeout = isPortFailed && (proto === 'ICMP' || /timeout|超时|no response|request\s*time\s*out|未收到响应/i.test(`${result.report?.reason || ''} ${probeText}`));
  if (isReachable || isPortFailed) {
    const finalHop = hops[hops.length - 1] || null;
    events.push({ id: 'final-probe', type: 'probe', startCol: 0, endCol: targetIdx, status: isTimeout ? 'timeout' : 'active', direction: 'forward', label: isTimeout ? (proto === 'TCP' ? 'TCP SYN (Timeout)' : 'ICMP Request (Timeout)') : (proto === 'TCP' ? `TCP SYN (Port ${port})` : 'ICMP Echo Request') });
    if (!isTimeout) {
      const lat = finalHop?.rtt_ms?.length ? ` (${Math.round(finalHop.rtt_ms[0])}ms)` : '';
      events.push({ id: 'final-response', type: 'response', startCol: 0, endCol: targetIdx, status: isReachable ? 'active' : 'refused', direction: 'backward', label: isReachable ? (proto === 'TCP' ? `TCP SYN-ACK (Reachable)${lat}` : `ICMP Echo Reply${lat}`) : (proto === 'TCP' ? `TCP RST (Closed)${lat}` : `Destination Unreachable${lat}`) });
    }
  }
  return events;
};

const reconcileDiagnosticProbeResult = (raw: any) => {
  if (!raw || !isP8Failed(findP8Step(raw.steps))) return raw;
  const targetIp = String(raw.target_ip || '').trim();
  return {
    ...raw,
    hops: (raw.hops || []).map((h: any) => String(h?.ip || '').trim() === targetIp ? { ...h, status: 'timeout', detail: 'P8 当前探测未收到响应；控制平面路径或历史 ARP/MAC 记录不代表目标当前可达。' } : h),
    report: {
      ...(raw.report || {}), conclusion: 'interrupted', interrupted_at: raw.report?.interrupted_at || '目标主机/策略层',
      reason: 'P8 当前源设备探测失败，目标端未返回响应；不能依据历史路由或 ARP/MAC 记录判定路径可达。',
      impact: `${raw.protocol || 'ICMP'} 探测不可达`,
      evidence: [...(Array.isArray(raw.report?.evidence) ? raw.report.evidence : []), 'P8 当前探测失败，已覆盖历史控制面可达结论'],
    },
  };
};

const isAbortError = (e: unknown) => e instanceof Error && e.name === 'AbortError';

const apiJson = async (url: string, init?: RequestInit) => {
  const res = await fetch(url, { headers: authHeaders(Boolean(init?.body)), ...init });
  const payload = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof payload?.detail === 'string' ? payload.detail : `HTTP ${res.status}`);
  return payload;
};

const IPLocatorPage: React.FC<IPLocatorPageProps> = ({ language, mode }) => {
  const isMobile = useIsMobile();
  const zh = language === 'zh';
  const token = localStorage.getItem('netops_token') || '';
  const [searchParams] = useSearchParams();
  const requestedIp = searchParams.get('ip')?.trim() || '';
  const autoLocateIpRef = useRef('');
  const defaultTab: TabMode = mode === 'diagnose-only' ? 'diagnose' : mode === 'nsot-only' ? 'nsot' : 'locate';
  const [activeTab, setActiveTab] = useState<TabMode>(defaultTab);
  useEffect(() => { setActiveTab(defaultTab); }, [defaultTab]);

  // Locate, Probe, ARP, MAC, NSOT, Diagnose states
  const [ip, setIp] = useState('');
  const [showL2L3Detail, setShowL2L3Detail] = useState(false);
  const [loading, setLoading] = useState(false);
  const [locateStage, setLocateStage] = useState<LocatorRunStage | 'idle'>('idle');
  const [result, setResult] = useState<LocateResult | null>(null);
  const [error, setError] = useState('');
  const [showDetails, setShowDetails] = useState(false);
  const [history, setHistory] = useState<Array<{ ip: string; found: boolean; mac: string; switch_name: string; port: string; time: string }>>([]);

  const [probeIp, setProbeIp] = useState('');
  const [probeLoading, setProbeLoading] = useState(false);
  const [probeResult, setProbeResult] = useState<ProbeResult | null>(null);
  const [probeError, setProbeError] = useState('');
  const [probePorts, setProbePorts] = useState('22, 80, 443');
  const [probeTests, setProbeTests] = useState<Set<string>>(new Set(['ping']));
  const probeRevRef = useRef(0);
  const probeAbortRef = useRef<AbortController | null>(null);
  const locateReqIdRef = useRef(0);
  const locateAbortRef = useRef<AbortController | null>(null);
  const arpReqIdRef = useRef(0);
  const arpAbortRef = useRef<AbortController | null>(null);
  const macReqIdRef = useRef(0);
  const macAbortRef = useRef<AbortController | null>(null);
  const nsotReqIdRef = useRef(0);
  const nsotAbortRef = useRef<AbortController | null>(null);
  const diagReqIdRef = useRef(0);
  const diagAbortRef = useRef<AbortController | null>(null);
  const diagIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mountedRef = useRef(true);
  const [devices, setDevices] = useState<DeviceLite[]>([]);
  const [allDevices, setAllDevices] = useState<DeviceLite[]>([]);
  const [sourceDeviceId, setSourceDeviceId] = useState<number | null>(null);

  const [arpTable, setArpTable] = useState<ArpTableData | null>(null);
  const [arpLoading, setArpLoading] = useState(false);
  const [arpError, setArpError] = useState('');
  const [arpFilter, setArpFilter] = useState('');
  const [arpSweeping, setArpSweeping] = useState(false);
  const [arpSweepStatus, setArpSweepStatus] = useState<{ kind: 'success' | 'warning'; message: string } | null>(null);
  const [arpPage, setArpPage] = useState(1);
  const [arpPageSize, setArpPageSize] = useState(20);
  const [showOutOfScopeArp, setShowOutOfScopeArp] = useState(false);

  const [macChanges, setMacChanges] = useState<MacChangesData | null>(null);
  const [macChangesLoading, setMacChangesLoading] = useState(false);
  const [macChangesError, setMacChangesError] = useState('');
  const [macFilter, setMacFilter] = useState('');
  const [macPage, setMacPage] = useState(1);
  const [macPageSize, setMacPageSize] = useState(20);

  const [nsotSubTab, setNsotSubTab] = useState<NsotSubTab>('endpoints');
  const [nsotData, setNsotData] = useState<Record<NsotSubTab, any>>({ endpoints: null, neighbors: null, bgp_stats: null, bfd_sessions: null });
  const [nsotLoading, setNsotLoading] = useState(false);
  const [nsotError, setNsotError] = useState('');
  const [nsotFilter, setNsotFilter] = useState('');
  const [nsotSweeping, setNsotSweeping] = useState(false);
  const [nsotSweepSuccessMsg, setNsotSweepSuccessMsg] = useState('');
  const [nsotPage, setNsotPage] = useState(1);
  const [nsotPageSize, setNsotPageSize] = useState(20);
  const [nsotShowAdvanced, setNsotShowAdvanced] = useState(false);
  const [nsotFilters, setNsotFilters] = useState<Record<string, string>>(EMPTY_NSOT_FILTERS);
  const setNf = (k: string, v: string) => { setNsotFilters((p) => ({ ...p, [k]: v })); setNsotPage(1); };

  const [diagHistory, setDiagHistory] = useState<Array<{ source_ip: string; target_ip: string; protocol: string; port: string; vrf: string; conclusion: string; timestamp: string }>>(() => {
    try { return JSON.parse(localStorage.getItem('nexora_npa_history') || '[]'); } catch { return []; }
  });
  const [diagSourceIp, setDiagSourceIp] = useState('');
  const [diagTargetIp, setDiagTargetIp] = useState('');
  const [diagPort, setDiagPort] = useState('443');
  const [diagProtocol, setDiagProtocol] = useState('TCP');
  const [diagVrf, setDiagVrf] = useState('');
  const [diagLoading, setDiagLoading] = useState(false);
  const [diagResult, setDiagResult] = useState<any>(null);
  const [diagError, setDiagError] = useState('');
  const [diagCurrentStep, setDiagCurrentStep] = useState(-1);
  const [copiedCmd, setCopiedCmd] = useState(false);
  const [selectedStepIdx, setSelectedStepIdx] = useState<number | null>(null);
  const [activeHopIdx, setActiveHopIdx] = useState<number | null>(null);
  const [activeSubHopIdx, setActiveSubHopIdx] = useState(0);
  const [viewMode, setViewMode] = useState<'topology' | 'sequence'>('topology');
  const [openDropdown, setOpenDropdown] = useState<'source' | 'target' | null>(null);
  const dropdownWrapRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    mountedRef.current = true;
    const controller = new AbortController();
    fetch('/api/devices?mode=light&page_size=500', { headers: authHeaders(), signal: controller.signal })
      .then((r) => (r.ok ? r.json() : { items: [] }))
      .then((d) => { const list: DeviceLite[] = Array.isArray(d) ? d : d?.items || d?.data || []; if (mountedRef.current) { setAllDevices(list); setDevices(list.filter((x) => x.status === 'online' && x.username)); } })
      .catch(() => {});
    const onDown = (e: MouseEvent) => { if (dropdownWrapRef.current && !dropdownWrapRef.current.contains(e.target as Node)) setOpenDropdown(null); };
    document.addEventListener('mousedown', onDown);
    return () => {
      mountedRef.current = false;
      controller.abort();
      locateAbortRef.current?.abort();
      probeAbortRef.current?.abort();
      arpAbortRef.current?.abort();
      macAbortRef.current?.abort();
      nsotAbortRef.current?.abort();
      diagAbortRef.current?.abort();
      if (diagIntervalRef.current) { clearInterval(diagIntervalRef.current); diagIntervalRef.current = null; }
      if (copyTimerRef.current) { clearTimeout(copyTimerRef.current); copyTimerRef.current = null; }
      document.removeEventListener('mousedown', onDown);
    };
  }, []);

  const filteredArpEntries = useMemo(() => {
    if (!arpTable) return [];
    const base = showOutOfScopeArp ? arpTable.entries : arpTable.entries.filter((e) => e.collection_scope !== 'out_of_scope');
    const q = arpFilter.trim().toLowerCase();
    return q ? base.filter((e) => [e.ip, e.mac, e.mac_raw, e.device, e.interface, String(e.vlan ?? ''), e.vendor || ''].some((s) => s.toLowerCase().includes(q))) : base;
  }, [arpTable, arpFilter, showOutOfScopeArp]);
  const filteredMacChanges = useMemo(() => (macChanges ? filterMacChangeEntries(macChanges.entries, macFilter) : []), [macChanges, macFilter]);
  const loadAllMacChangesForExport = useCallback(() => loadAllMacChangeEntries((offset, limit) => apiJson(`/api/ip-locator/mac-changes?limit=${limit}&offset=${offset}`), 1000), []);

  const fetchArpTable = useCallback(async (options?: { preserveError?: boolean }) => {
    arpAbortRef.current?.abort();
    const controller = new AbortController();
    arpAbortRef.current = controller;
    const reqId = ++arpReqIdRef.current;
    setArpLoading(true);
    if (!options?.preserveError) setArpError('');
    try {
      const data = await apiJson('/api/ip-locator/arp-table', { signal: controller.signal });
      if (mountedRef.current && reqId === arpReqIdRef.current) setArpTable(data);
    } catch (e: unknown) {
      if (isAbortError(e) || controller.signal.aborted) return;
      if (mountedRef.current && reqId === arpReqIdRef.current && !options?.preserveError) setArpError(e instanceof Error ? e.message : 'Failed to load ARP table');
    } finally {
      if (mountedRef.current && reqId === arpReqIdRef.current) setArpLoading(false);
    }
  }, []);
  const triggerArpSweep = useCallback(async () => {
    setArpSweeping(true); setArpError(''); setArpSweepStatus(null);
    try {
      const data = await apiJson('/api/ip-locator/arp-sweep', { method: 'POST' });
      if (!mountedRef.current) return;
      if (data.data) setArpTable(data.data);
      setArpSweepStatus({ kind: Number(data?.sweep?.collected_entries || 0) > 0 ? 'success' : 'warning', message: data.message || (zh ? 'ARP 采集已完成。' : 'ARP collection completed.') });
    } catch (e: unknown) {
      if (!mountedRef.current) return;
      setArpError(e instanceof Error ? e.message : (zh ? 'ARP 采集失败' : 'ARP collection failed'));
      await fetchArpTable({ preserveError: true });
    } finally {
      if (mountedRef.current) setArpSweeping(false);
    }
  }, [fetchArpTable, zh]);
  const fetchMacChanges = useCallback(async () => {
    macAbortRef.current?.abort();
    const controller = new AbortController();
    macAbortRef.current = controller;
    const reqId = ++macReqIdRef.current;
    setMacChangesLoading(true); setMacChangesError('');
    try {
      const data = await apiJson('/api/ip-locator/mac-changes?limit=1000', { signal: controller.signal });
      if (mountedRef.current && reqId === macReqIdRef.current) { setMacChanges(data); setMacPage(1); }
    } catch (e: unknown) {
      if (isAbortError(e) || controller.signal.aborted) return;
      if (mountedRef.current && reqId === macReqIdRef.current) setMacChangesError(e instanceof Error ? e.message : 'Failed to load MAC changes');
    } finally {
      if (mountedRef.current && reqId === macReqIdRef.current) setMacChangesLoading(false);
    }
  }, []);
  const fetchNsotData = useCallback(async () => {
    nsotAbortRef.current?.abort();
    const controller = new AbortController();
    nsotAbortRef.current = controller;
    const reqId = ++nsotReqIdRef.current;
    setNsotLoading(true); setNsotError('');
    try {
      const [endpoints, neighbors, bgp_stats, bfd_sessions] = await Promise.all([
        apiJson('/api/ip-locator/network-endpoints', { signal: controller.signal }),
        apiJson('/api/ip-locator/routing-neighbors', { signal: controller.signal }),
        apiJson('/api/ip-locator/bgp-route-stats', { signal: controller.signal }).catch((e) => { if (isAbortError(e) || controller.signal.aborted) throw e; return { total: 0, total_routes: 0, global_total: 0, vpnv4_total: 0, entries: [], timestamp: '' }; }),
        apiJson('/api/ip-locator/bfd-sessions', { signal: controller.signal }).catch((e) => { if (isAbortError(e) || controller.signal.aborted) throw e; return { total: 0, up_count: 0, down_count: 0, entries: [], timestamp: '' }; }),
      ]);
      if (mountedRef.current && reqId === nsotReqIdRef.current && !controller.signal.aborted) {
        setNsotData({ endpoints, neighbors, bgp_stats, bfd_sessions });
      }
    } catch (e: unknown) {
      if (isAbortError(e) || controller.signal.aborted) return;
      if (mountedRef.current && reqId === nsotReqIdRef.current) setNsotError(e instanceof Error ? e.message : 'Failed to load NSOT data');
    } finally {
      if (mountedRef.current && reqId === nsotReqIdRef.current) setNsotLoading(false);
    }
  }, []);
  const handleNsotSweep = useCallback(async () => {
    setNsotSweeping(true); setNsotError(''); setNsotSweepSuccessMsg('');
    try {
      await apiJson('/api/ip-locator/nsot-sweep', { method: 'POST' });
      if (mountedRef.current) setNsotSweepSuccessMsg(zh ? '数据采集任务已在后台启动，同步过程可能需要 1~2 分钟，请稍后刷新查看。' : 'Data collection task started in the background. It may take 1-2 minutes, please refresh later.');
    } catch (e: unknown) {
      if (mountedRef.current) setNsotError(e instanceof Error ? e.message : 'Failed to trigger NSOT sweep');
    } finally {
      if (mountedRef.current) setNsotSweeping(false);
    }
  }, [zh]);

  useEffect(() => {
    if (activeTab === 'arp-table' && !arpTable && !arpLoading && !arpError) void fetchArpTable();
    if (activeTab === 'mac-changes' && !macChanges && !macChangesLoading && !macChangesError) void fetchMacChanges();
    if (activeTab === 'nsot' && !nsotData.endpoints && !nsotLoading && !nsotError) void fetchNsotData();
  }, [activeTab, arpTable, arpLoading, arpError, fetchArpTable, macChanges, macChangesLoading, macChangesError, fetchMacChanges, nsotData.endpoints, nsotLoading, nsotError, fetchNsotData]);

  const doLocate = useCallback(async (targetIp?: string, forceRefresh = false) => {
    const trimmed = (targetIp ?? ip).trim();
    if (!trimmed) return;
    locateAbortRef.current?.abort();
    const controller = new AbortController();
    locateAbortRef.current = controller;
    const reqId = ++locateReqIdRef.current;
    const onStage = (stage: LocatorRunStage) => {
      if (mountedRef.current && reqId === locateReqIdRef.current) setLocateStage(stage);
    };
    setIp(trimmed); setLoading(true); setLocateStage('queued'); setError(''); setResult(null);
    try {
      let data: LocateResult;
      if (isMacQuery(trimmed)) {
        data = await apiJson('/api/ip-locator/locate-mac', { method: 'POST', body: JSON.stringify({ mac: trimmed }), signal: controller.signal });
        if (mountedRef.current && reqId === locateReqIdRef.current && data.found && data.ip && !(data.locations || []).some((l) => !l.is_uplink)) {
          try { data = { ...(await locateIpWithRun<LocateResult>({ ip: data.ip, token, forceRefresh, onStage })), query_type: 'mac', related_ips: data.related_ips, queried_mac_display: data.mac_display } as LocateResult; } catch { /* retain MAC snapshot */ }
        }
      } else {
        data = await locateIpWithRun<LocateResult>({ ip: trimmed, token, forceRefresh, onStage });
      }
      if (!mountedRef.current || reqId !== locateReqIdRef.current) return;
      setResult(data);
      const primary = data.locations?.find((l) => !l.is_uplink) || data.locations?.[0];
      setHistory((prev) => [{ ip: data.ip || trimmed, found: data.found, mac: formatMacAddress(data.mac_display || '-'), switch_name: primary?.switch_name || '-', port: primary?.port || '-', time: new Date().toLocaleTimeString() }, ...prev.filter((h) => h.ip !== (data.ip || trimmed))].slice(0, 20));
    } catch (e: unknown) {
      if (isAbortError(e) || controller.signal.aborted) return;
      if (mountedRef.current && reqId === locateReqIdRef.current) setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (mountedRef.current && reqId === locateReqIdRef.current) { setLoading(false); setLocateStage('idle'); }
    }
  }, [ip, token]);

  useEffect(() => {
    if (mode === 'diagnose-only' || mode === 'nsot-only' || !requestedIp || autoLocateIpRef.current === requestedIp) return;
    autoLocateIpRef.current = requestedIp; setActiveTab('locate'); void doLocate(requestedIp);
  }, [doLocate, mode, requestedIp]);

  const clearProbeResult = () => {
    probeAbortRef.current?.abort();
    probeAbortRef.current = null;
    probeRevRef.current += 1;
    setProbeLoading(false);
    setProbeResult(null);
    setProbeError('');
  };
  const doProbe = useCallback(async () => {
    const trimmed = probeIp.trim();
    if (!trimmed) return;
    probeAbortRef.current?.abort();
    const controller = new AbortController();
    probeAbortRef.current = controller;
    const rev = ++probeRevRef.current;
    setProbeLoading(true); setProbeError(''); setProbeResult(null);
    const ports = probePorts.split(/[,\s]+/).map((s) => parseInt(s, 10)).filter((n) => n >= 1 && n <= 65535);
    try {
      const data = await apiJson('/api/ip-locator/probe', { method: 'POST', signal: controller.signal, body: JSON.stringify({ target: trimmed, tests: Array.from(probeTests), tcp_ports: ports.length ? ports : [22, 80, 443], source_device_id: sourceDeviceId, ping_count: 4 }) });
      if (mountedRef.current && rev === probeRevRef.current) setProbeResult(data);
    } catch (e: unknown) {
      if (isAbortError(e) || controller.signal.aborted) return;
      if (mountedRef.current && rev === probeRevRef.current) setProbeError(e instanceof Error ? e.message : String(e));
    } finally {
      if (mountedRef.current && rev === probeRevRef.current) setProbeLoading(false);
    }
  }, [probeIp, probeTests, probePorts, sourceDeviceId]);
  const toggleTest = (name: string) => { clearProbeResult(); setProbeTests((prev) => { const n = new Set(prev); if (n.has(name)) n.delete(name); else n.add(name); return n; }); };

  const templateSteps = useMemo(() => ([
    ['P0. VRF 发现 (VRF Discovery)', '感知多路由上下文/VRF状态', 'Discover VRF contexts'],
    ['P1. 资产发现 (Asset Discovery)', '关联CMDB与基础数据收集', 'Associate asset details and collect data'],
    ['P2. 目标分类 (Target Classification)', '判定目标为直连还是远程网段', 'Determine subnet classification'],
    ['P3. ARP 分析 (ARP Analysis)', '查询网关 ARP 获取 MAC 地址', 'Retrieve MAC from gateway ARP table'],
    ['P4. MAC 定位 (MAC Analysis)', '在二层交换机定位物理接口与STP', 'Track MAC to switch port and check STP'],
    ['P4.5. 实时接口链路验证 (Live Interface Validation)', '实时核验路径出接口和目标接入接口 admin/oper 状态', 'Live-check path egress and target access interface state'],
    ['P5. 路由递归 (Route Recursion)', '多跳路由路径递归跟踪', 'Recursively track routing hops'],
    ['P5.5. FIB 验证 (FIB Verification)', '控制面与转发面(CEF/FIB)一致性校验', 'Verify CEF/FIB forwarding plane'],
    ['P6. 策略分析 (Policy Analysis)', '核验接口 ACL 与防火墙策略过滤', 'Check ACLs and firewall security policies'],
    ['P6.5. BGP 分析 (BGP Analysis)', '边界路由 BGP 接收与宣告核验', 'Analyze BGP routing and policies'],
    ['P7. Overlay 分析 (Overlay Analysis)', '分析底层隧道(VXLAN/EVPN/IPsec)', 'Inspect Overlay tunnel status'],
    ['P7.5. HA 分析 (HA Analysis)', '核验冗余双机(VRRP/HSRP)与脑裂状态', 'Check HA redundancy and split-brain'],
    [diagProtocol === 'ICMP' ? 'P8. ICMP 验证 (ICMP Validation)' : `P8. ${diagProtocol} 验证 (${diagProtocol} Validation)`, diagProtocol === 'ICMP' ? '目标主机 ICMP Ping 验证' : `目标端口 ${diagProtocol} 探测验证`, diagProtocol === 'ICMP' ? 'Probe ICMP Ping connection' : `Probe ${diagProtocol} port connection`],
    ['P8.5. 性能分析 (Performance Analysis)', '收集端口错包(CRC)、丢包与CPU负荷', 'Analyze packet drops, CRC errors and CPU'],
    ['P9. AI 根因推导 (AI Root Cause Engine)', '多维证据链关联与置信度推算', 'Correlate evidence & calculate confidence'],
    ['P9.5. 证据一致性检查 (Evidence Consistency)', '核对实时探测、接口、ARP与路径证据', 'Check probe, interface, ARP and path evidence consistency'],
    ['P10. 智能报告 (Smart Report)', '生成精确 CLI 配置建议与修复结论', 'Format suggestion report & CLI commands'],
  ] as const).map(([name, z, e]) => ({ name, desc: zh ? z : e })), [diagProtocol, zh]);

  const doDiagnose = useCallback(async () => {
    const srcIp = diagSourceIp.trim(), tgtIp = diagTargetIp.trim();
    if (!srcIp || !tgtIp) return;
    diagAbortRef.current?.abort();
    const controller = new AbortController();
    diagAbortRef.current = controller;
    const reqId = ++diagReqIdRef.current;
    if (diagIntervalRef.current) { clearInterval(diagIntervalRef.current); diagIntervalRef.current = null; }
    setDiagLoading(true); setDiagError(''); setDiagResult(null); setDiagCurrentStep(0); setSelectedStepIdx(null); setActiveHopIdx(null); setActiveSubHopIdx(0);
    let idx = 0;
    const interval = setInterval(() => {
      if (!mountedRef.current || reqId !== diagReqIdRef.current) { clearInterval(interval); if (diagIntervalRef.current === interval) diagIntervalRef.current = null; return; }
      if (idx < 5) setDiagCurrentStep(++idx);
      else { clearInterval(interval); if (diagIntervalRef.current === interval) diagIntervalRef.current = null; }
    }, 500);
    diagIntervalRef.current = interval;
    try {
      const raw = await apiJson('/api/ip-locator/diagnose', { method: 'POST', signal: controller.signal, body: JSON.stringify({ source_ip: srcIp, target_ip: tgtIp, port: parseInt(diagPort, 10) || 443, protocol: diagProtocol, vrf: diagVrf.trim() || undefined }) });
      if (!mountedRef.current || reqId !== diagReqIdRef.current) return;
      const data = reconcileDiagnosticProbeResult(raw);
      clearInterval(interval); if (diagIntervalRef.current === interval) diagIntervalRef.current = null;
      setDiagCurrentStep(templateSteps.length - 1); setDiagResult(data);
      setDiagHistory((prev) => {
        const entry = { source_ip: srcIp, target_ip: tgtIp, protocol: diagProtocol, port: diagProtocol === 'ICMP' ? 'N/A' : diagPort, vrf: diagVrf.trim(), conclusion: data.report?.conclusion || 'unknown', timestamp: new Date().toISOString() };
        const updated = [entry, ...prev.filter((h) => !(h.source_ip === srcIp && h.target_ip === tgtIp && h.protocol === diagProtocol && h.port === entry.port && h.vrf === entry.vrf))].slice(0, 10);
        try { localStorage.setItem('nexora_npa_history', JSON.stringify(updated)); } catch { /* noop */ }
        return updated;
      });
    } catch (e: unknown) {
      clearInterval(interval); if (diagIntervalRef.current === interval) diagIntervalRef.current = null;
      if (isAbortError(e) || controller.signal.aborted) return;
      if (mountedRef.current && reqId === diagReqIdRef.current) setDiagError(e instanceof Error ? e.message : String(e));
    } finally {
      if (mountedRef.current && reqId === diagReqIdRef.current) setDiagLoading(false);
    }
  }, [diagSourceIp, diagTargetIp, diagPort, diagProtocol, diagVrf, templateSteps.length]);

  const exportToMarkdown = (res: any) => {
    if (!res?.report) return;
    const rep = res.report;
    const stepsText = (res.steps || []).map((s: any) => `- [${s.status === 'success' ? 'x' : s.status === 'failed' ? '!' : s.status === 'warning' ? '?' : '-'}] **${s.name}**: ${s.message || s.desc || ''}`).join('\n');
    const evText = rep.evidence?.length ? rep.evidence.map((ev: string) => `- ⚠️ ${ev}`).join('\n') : (zh ? '无' : 'None');
    const md = `# Smart NPA 智能路径诊断报告\n\n- **诊断时间**: ${fmtTs(res.timestamp)}\n- **源 IP 地址**: ${res.source_ip || ''}\n- **目标 IP 地址**: ${res.target_ip || ''}\n- **协议/端口**: ${res.protocol || 'TCP'}${res.protocol !== 'ICMP' ? `:${res.port || '443'}` : ''}\n- **诊断结论**: ${rep.conclusion === 'interrupted' ? (zh ? '检测到阻断' : 'Blocked') : (zh ? '路径可达' : 'Reachable')}\n- **AI 置信度**: ${rep.confidence || 'N/A'}\n\n---\n\n## 🛠 诊断验证清单\n\n${stepsText}\n\n---\n\n## ⚠️ 关键根因证据\n\n${evText}\n\n---\n\n## 📄 诊断结论与分析\n\n### 1. 结论详情\n${rep.conclusion === 'interrupted' ? (zh ? `路径中断于设备：${rep.interrupted_at}` : `Path blocked at device: ${rep.interrupted_at}`) : (zh ? '全路径网络连通性正常' : 'End-to-end connectivity is normal')}\n\n### 2. 根因分析\n${rep.reason || ''}\n\n### 3. 业务影响范围\n${rep.impact || ''}\n\n### 4. 修复与优化建议\n${rep.suggestion || ''}\n${rep.repair_commands ? `\n---\n\n## 💻 修复命令\n\n\`\`\`\n${rep.repair_commands}\n\`\`\`\n` : ''}`;
    const url = URL.createObjectURL(new Blob([md], { type: 'text/markdown;charset=utf-8;' }));
    const a = Object.assign(document.createElement('a'), { href: url, download: `NPA_Report_${res.target_ip || 'npa'}_${new Date().toISOString().slice(0, 10)}.md` });
    document.body.appendChild(a); a.click(); document.body.removeChild(a); URL.revokeObjectURL(url);
  };

  const filterCmdbDevices = useCallback((q: string) => {
    const s = q.trim().toLowerCase();
    return (s ? allDevices.filter((d) => [d.hostname, d.ip_address, d.model].some((f) => (f || '').toLowerCase().includes(s))) : allDevices).slice(0, 12);
  }, [allDevices]);
  const findDeviceByIp = useCallback((addr: string) => allDevices.find((d) => d.ip_address === addr) || null, [allDevices]);

  const accessLocations = result?.locations?.filter((l) => !l.is_uplink) || [];
  const uplinkLocations = result?.locations?.filter((l) => l.is_uplink) || [];
  const vipInfo = result?.vip_info;
  const locatorContext = result?.context;
  const cacheSummary = summarizeLocatorCache(result?.cache_provenance, result?.evidence_collected_at, result?.cache?.cached_at, { cacheEnabled: result?.cache?.enabled, forceRefresh: result?.cache?.force_refresh });
  const macLookup = result?.mac_lookup;
  const macLookupMessage = formatMacLookupMessage(macLookup, zh);
  const macLookupStatusClass = macLookup?.status === 'found' ? 'bg-emerald-100/70 dark:bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 border-emerald-200/70' : macLookup?.status === 'query_failed' ? 'bg-rose-50 dark:bg-rose-500/10 text-rose-700 dark:text-rose-300 border-rose-200/70' : 'bg-amber-50 dark:bg-amber-500/10 text-amber-700 dark:text-amber-300 border-amber-200/70';
  const hasUnconfirmedIpAccess = Boolean(result && result.query_type !== 'mac' && ((result.mac && result.mac !== 'N/A') || ((result.searched_devices?.arp?.length ?? 0) > 0 && result.arp_source?.vlan)));
  const ledger = locatorContext?.address?.ledger_status;
  const ledgerLabels: Record<string, string> = zh
    ? { active: '使用中', reserved: '已保留', released: '已释放', deprecated: '已弃用', available: '空闲', ambiguous: '归属待确认' }
    : { ambiguous: 'Ambiguous assignment' };
  const notFoundTitle = result?.query_type === 'mac'
    ? (zh ? '未确认该 MAC 的接入口' : 'MAC access port unconfirmed')
    : ledger === 'ambiguous' ? (zh ? '多个台账记录匹配，归属待确认' : 'Multiple ledger matches')
    : ledger ? (zh ? 'IP 已登记，接入口未确认' : 'Registered IP, access port unconfirmed')
    : (zh ? '未确认该 IP 的接入口' : 'IP access port unconfirmed');

  const arpColumns = useMemo<VirtualColumnDef<ArpEntry>[]>(() => [
    { key: 'ip', header: 'IP', width: '16%', renderCell: (e) => <span className="font-mono font-semibold text-[#164e63]">{e.ip}</span> },
    { key: 'mac', header: 'MAC', width: '21%', renderCell: (e) => <span className="font-mono text-[var(--ops-muted)]">{formatMacAddress(e.mac)}</span> },
    { key: 'vlan', header: 'VLAN', width: '7%', renderCell: (e) => <span className="font-mono text-cyan-700 dark:text-cyan-400">{e.vlan || '-'}</span> },
    { key: 'vendor', header: zh ? '厂商' : 'Vendor', width: '11%', renderCell: (e) => <span className="truncate block text-[var(--ops-muted)]" title={e.vendor}>{e.vendor || '-'}</span> },
    { key: 'interface', header: zh ? '接口' : 'Interface', width: '13%', renderCell: (e) => <span className="truncate block text-[var(--ops-muted)]" title={e.interface}>{e.interface || '-'}</span> },
    { key: 'device', header: zh ? '来源设备' : 'Device', width: '17%', renderCell: (e) => <span className="truncate block font-medium text-[#0891b2]" title={e.device}>{e.device || '-'}</span> },
    {
      key: 'cached_at', header: zh ? '采集时间' : 'Collected', width: '15%',
      renderCell: (e) => (
        <span className={`whitespace-nowrap ${e.collection_scope === 'out_of_scope' ? 'text-slate-400' : e.freshness === 'stale' ? 'text-amber-600' : 'text-[var(--ops-muted)]'}`} title={`${e.cached_at} · ${e.vlan_source || 'unknown VLAN source'}`}>
          {formatRelTime(e.cached_at, zh)}{e.collection_scope === 'out_of_scope' ? (zh ? ' · 未纳入采集范围' : ' · out of scope') : e.freshness === 'stale' ? (zh ? ' · 已过期' : ' · stale') : ''}
        </span>
      ),
    },
  ], [zh]);

  const macColumns = useMemo<VirtualColumnDef<MacChangeEntry>[]>(() => [
    { key: 'ip', header: 'IP', renderCell: (e) => <button type="button" onClick={() => { setIp(e.ip); setActiveTab('locate'); }} className="font-mono font-semibold text-[#164e63] hover:text-[#0891b2]">{e.ip}</button> },
    { key: 'old_mac', header: zh ? '旧 MAC' : 'Old MAC', renderCell: (e) => <span className="font-mono text-red-400">{e.old_mac}</span> },
    { key: 'new_mac', header: zh ? '新 MAC' : 'New MAC', renderCell: (e) => <span className="font-mono text-emerald-600 dark:text-emerald-400">{e.new_mac}</span> },
    { key: 'old_vendor', header: zh ? '旧厂商' : 'Old vendor', renderCell: (e) => <span className="text-black/45 dark:text-white/45">{e.old_vendor || '?'}</span> },
    { key: 'new_vendor', header: zh ? '新厂商' : 'New vendor', renderCell: (e) => <span className="text-black/45 dark:text-white/45">{e.new_vendor || '?'}</span> },
    { key: 'new_device', header: zh ? '来源设备' : 'Device', renderCell: (e) => <span className="font-medium text-[#0891b2]">{e.new_device || '-'}</span> },
    { key: 'detected_at', header: zh ? '检测时间' : 'Detected', renderCell: (e) => <span className="text-black/35 dark:text-white/35" title={e.detected_at}>{formatRelTime(e.detected_at, zh)}</span> },
  ], [zh]);

  const nsotSpec = useMemo(() => {
    const raw: Record<NsotSubTab, Array<[string, string, string]>> = {
      endpoints: [['ip', 'IP', 'IP'], ['mac_display', 'MAC', 'MAC'], ['vendor', '厂商', 'Vendor'], ['switch_name', '交换机', 'Switch'], ['site', '站点', 'Site'], ['switch_port', '端口', 'Port'], ['vlan', 'VLAN', 'VLAN'], ['confidence', '置信度', 'Confidence'], ['source_type', '来源', 'Source'], ['is_active', '状态', 'Status'], ['last_seen', '最后发现', 'Last Seen']],
      neighbors: [['site_name', '站点', 'Site'], ['device_name', '设备', 'Device'], ['protocol', '协议', 'Protocol'], ['vrf_name', 'VRF / 实例', 'VRF'], ['neighbor_id', '邻居 Router ID', 'Neighbor ID'], ['neighbor_ip', '邻居 IP', 'Neighbor IP'], ['local_interface', '本地接口', 'Local Intf'], ['state', '状态', 'State'], ['uptime', '持续时间', 'Uptime'], ['remote_as', '对端 AS', 'Remote AS'], ['neighbor_type', '邻居类型', 'Neighbor Type'], ['area_id', 'OSPF 区域', 'Area ID'], ['last_update', '最后更新', 'Last Update']],
      bgp_stats: [['site_name', '站点', 'Site'], ['device_name', '设备', 'Device'], ['vrf_name', 'VRF / VPN 实例', 'VRF / VPN'], ['route_count', 'VPNv4 路由数', 'VPNv4 Routes'], ['last_update', '最后更新', 'Last Update']],
      bfd_sessions: [['site_name', '站点', 'Site'], ['device_name', '设备', 'Device'], ['session_name', '会话名称', 'Session Name'], ['vrf_name', 'VRF', 'VRF'], ['local_interface', '本地接口', 'Interface'], ['local_ip', '本地 IP', 'Local IP'], ['peer_ip', '对端 IP', 'Peer IP'], ['state', '会话状态', 'State'], ['last_update', '最后更新', 'Last Update']],
    };
    return raw[nsotSubTab].map(([key, z, e]) => ({ key, label: zh ? z : e }));
  }, [nsotSubTab, zh]);

  const nsotFilteredRows = useMemo(() => {
    const entries: any[] = nsotData[nsotSubTab]?.entries || [];
    const q = nsotFilter.trim().toLowerCase(), f = nsotFilters;
    const inc = (v: unknown, n: string) => !n || String(v ?? '').toLowerCase().includes(n.toLowerCase());
    return entries.filter((e) => {
      if (q && !nsotSpec.some((c) => (c.key === 'neighbor_type' ? (e.local_as && e.remote_as ? (e.local_as === e.remote_as ? 'ibgp' : 'ebgp') : '') : String(e[c.key] ?? '').toLowerCase()).includes(q))) return false;
      if (!nsotShowAdvanced) return true;
      if (nsotSubTab === 'endpoints') return inc(e.ip, f.epIp) && inc(e.mac_display ?? e.mac, f.epMac) && inc(`${e.switch_name ?? ''} ${e.site ?? ''}`, f.epSwitch) && inc(e.vlan, f.epVlan) && !(f.epStatus === 'active' && !e.is_active) && !(f.epStatus === 'inactive' && e.is_active) && (f.epSource === 'all' || inc(e.source_type, f.epSource));
      if (nsotSubTab === 'neighbors') return inc(e.device_name, f.neighDevice) && (f.neighProtocol === 'all' || normProto(e.protocol) === f.neighProtocol.toLowerCase());
      if (nsotSubTab === 'bfd_sessions') return inc(e.device_name, f.bfdDevice) && inc(e.peer_ip, f.bfdPeer) && (f.bfdState === 'all' || String(e.state || '').toLowerCase() === f.bfdState);
      return inc(e.device_name, f.bgpDevice) && inc(e.vrf_name, f.bgpVrf);
    });
  }, [nsotData, nsotSubTab, nsotFilter, nsotShowAdvanced, nsotFilters, nsotSpec]);

  const nsotExportValue = useCallback((row: any, key: string): string => {
    const val = row[key];
    if (key === 'neighbor_type') return row.local_as && row.remote_as ? (row.local_as === row.remote_as ? 'IBGP' : 'EBGP') : '—';
    if (key === 'remote_as') return row.protocol === 'bgp' ? String(row.remote_as ?? '—') : '—';
    if (key === 'area_id') return row.protocol === 'ospf' ? String(row.area_id || '0.0.0.0') : '—';
    if (key === 'is_active') return val ? (zh ? '活跃' : 'Active') : (zh ? '离线' : 'Inactive');
    if (key === 'address_family') return String(val || '').toLowerCase() === 'vpnv4' ? 'VPNv4' : (zh ? 'IPv4 全局' : 'IPv4 Global');
    if (key === 'protocol') return normProto(val) || '—';
    if (key === 'last_seen' || key === 'last_update') return val ? formatRelTime(val, zh) : '—';
    return val == null || val === '' ? '—' : String(val);
  }, [nsotSubTab, zh]);

  const nsotColumns = useMemo<VirtualColumnDef<any>[]>(() => nsotSpec.map((col) => ({
    key: col.key, header: col.label, className: 'whitespace-nowrap',
    renderCell: (row) => {
      const val = row[col.key];
      if (col.key === 'address_family' && nsotSubTab === 'bgp_stats') {
        const isVpn = String(val || '').toLowerCase() === 'vpnv4';
        return <span className={`inline-flex items-center px-2 py-0.5 rounded-md text-[10px] font-semibold border ${isVpn ? 'bg-violet-50 text-violet-700 border-violet-200/70' : 'bg-sky-50 text-sky-700 border-sky-200/70'}`}>{isVpn ? 'VPNv4' : (zh ? 'IPv4 全局' : 'IPv4 Global')}</span>;
      }
      if (col.key === 'route_count' && nsotSubTab === 'bgp_stats') return <span className="font-mono font-semibold text-black/80 tabular-nums">{val ?? 0}</span>;
      if (col.key === 'is_active') return val ? <span className="inline-flex items-center gap-1 text-emerald-500 text-[11px]"><CheckCircle2 size={11} />{zh ? '活跃' : 'Active'}</span> : <span className="inline-flex items-center gap-1 text-black/30 text-[11px]"><Minus size={11} />{zh ? '离线' : 'Inactive'}</span>;
      if (col.key === 'protocol') { const n = normProto(val); return <span className={`inline-block px-2 py-0.5 rounded-md text-[10px] font-semibold ${PROTO_BADGE_COLORS[n] || 'bg-gray-50 text-gray-600'}`}>{n || '—'}</span>; }
      if (col.key === 'state' && nsotSubTab === 'bfd_sessions') {
        const s = String(val || '').toLowerCase();
        const cls = s === 'up'
          ? 'bg-emerald-50 text-emerald-700 border-emerald-200/70'
          : s === 'down'
            ? 'bg-rose-50 text-rose-700 border-rose-200/70'
            : 'bg-amber-50 text-amber-700 border-amber-200/70';
        const label = s === 'up' ? 'UP' : s === 'down' ? 'DOWN' : (s ? String(val).toUpperCase() : '—');
        return <span className={`inline-flex items-center px-2 py-0.5 rounded-md text-[10px] font-semibold border ${cls}`}>{label}</span>;
      }
      if (col.key === 'neighbor_type' || col.key === 'remote_as' || col.key === 'area_id') return <span className="font-mono">{nsotExportValue(row, col.key)}</span>;
      if (col.key === 'last_seen' || col.key === 'last_update') return <span className="text-black/40 dark:text-white/40">{val ? formatRelTime(val, zh) : '—'}</span>;
      return <span className="font-mono">{val ?? '—'}</span>;
    },
  })), [nsotSpec, nsotSubTab, nsotExportValue, zh]);

  const activeHop = diagResult?.hops && activeHopIdx !== null ? diagResult.hops[activeHopIdx] : null;
  const currentModalHop = activeHop ? (activeHop.is_ecmp ? (activeHop.paths[activeSubHopIdx] || activeHop.paths[0] || activeHop) : activeHop) : null;
  const modalCmdbDevice = currentModalHop ? findDeviceByIp(currentModalHop.ip) : null;
  const modalIsSrv = modalCmdbDevice ? isServerPlatform(modalCmdbDevice.platform || '') : false;

  const renderCmdbInput = (kind: 'source' | 'target', label: string, value: string, onChange: (v: string) => void, placeholder: string) => {
    const matches = filterCmdbDevices(value);
    return (
      <div className="relative">
        <label className="block text-xs font-semibold text-black/50 dark:text-white/50 mb-1.5">{label}</label>
        <div className="relative">
          <input type="text" value={value} onChange={(e) => { onChange(e.target.value); setOpenDropdown(kind); }} onFocus={() => setOpenDropdown(kind)} placeholder={placeholder} autoComplete="off" className="w-full px-3.5 py-2.5 rounded-xl border border-black/10 dark:border-white/10 text-sm bg-white dark:bg-black/[0.08] focus:ring-2 focus:ring-[#06b6d4]/30 focus:border-[#06b6d4] outline-none font-mono dark:text-white pr-8" />
          <Database size={13} className="absolute right-3 top-1/2 -translate-y-1/2 text-black/25 pointer-events-none" />
        </div>
        {openDropdown === kind && matches.length > 0 && (
          <div className="absolute z-50 left-0 right-0 mt-1.5 bg-white/95 dark:bg-zinc-900/95 backdrop-blur-xl border border-black/10 dark:border-white/10 rounded-xl shadow-xl max-h-56 overflow-y-auto">
            <div className="px-3 py-2 border-b border-black/5"><span className="text-[10px] font-semibold text-black/35 uppercase tracking-wider">CMDB {zh ? '资产匹配' : 'Asset Matches'} · {matches.length}</span></div>
            {matches.map((d) => (
              <button key={d.id} type="button" onClick={() => { onChange(d.ip_address); setOpenDropdown(null); }} className="w-full flex items-center gap-2.5 px-3 py-2 text-left hover:bg-[#06b6d4]/5">
                <div className={`w-7 h-7 rounded-lg flex items-center justify-center flex-shrink-0 ${isServerPlatform(d.platform || '') ? 'bg-violet-50' : 'bg-cyan-50'}`}>
                  {isServerPlatform(d.platform || '') ? <Monitor size={13} className="text-violet-500" /> : <Router size={13} className="text-[#0891b2]" />}
                </div>
                <div className="min-w-0 flex-1">
                  <div className="text-xs font-semibold text-[#164e63] dark:text-[var(--app-text)] truncate">{d.hostname}</div>
                  <div className="text-[10px] text-black/40 font-mono">{d.ip_address} · {d.platform || 'Unknown'}</div>
                </div>
                <span className={`w-1.5 h-1.5 rounded-full flex-shrink-0 ${d.status === 'online' ? 'bg-emerald-400' : 'bg-neutral-300'}`} />
              </button>
            ))}
          </div>
        )}
      </div>
    );
  };

  const heroMeta = mode === 'diagnose-only'
    ? [ShieldAlert, zh ? 'NPA 智能路径诊断' : 'NPA Path Diagnostics', zh ? '网络协议与路径全链条故障排查与一键式诊断' : 'End-to-end network protocol and path diagnostics'] as const
    : mode === 'nsot-only'
      ? [Database, zh ? '网络事实库' : 'Network Source of Truth', zh ? '全网在线终端、路由邻居、BGP 路由统计与 BFD 会话快照' : 'Live snapshots of endpoints, routing neighbors, BGP route stats, and BFD sessions'] as const
      : [MapPin, zh ? 'IP 定位' : 'IP Locator', zh ? 'IP 地址定位 · 连通性探测 · 全链路诊断' : 'IP Locate · Connectivity Probe · Full-path Diagnostics'] as const;

  const locateErrorText = /^HTTP 5\d\d$/.test(error) ? (zh ? `后端服务暂时不可用（${error}），请稍后重试。` : `The backend is temporarily unavailable (${error}); retry in a moment.`)
    : /^HTTP 401$/.test(error) ? (zh ? '登录已失效，请刷新页面重新登录后再查询。' : 'Your session expired; sign in again and retry.')
    : /^HTTP 403$/.test(error) ? (zh ? '当前账号没有 IP 定位权限，请联系管理员。' : 'Your account lacks IP locator permission.') : error;

  const nsotCards = [
    { key: 'endpoints' as NsotSubTab, icon: Monitor, grad: 'from-cyan-400 to-cyan-600', ring: 'border-[#06b6d4] ring-[#06b6d4]/20', numCls: 'text-[#0891b2]', title: zh ? '在线终端' : 'Endpoints', val: nsotData.endpoints?.total ?? '—', meta: nsotData.endpoints?.site_stats ? `${zh ? '覆盖' : 'Sites'} ${Object.keys(nsotData.endpoints.site_stats).length} ${zh ? '个站点' : ''}` : (zh ? '活跃接入终端' : 'Active endpoints') },
    { key: 'neighbors' as NsotSubTab, icon: Users, grad: 'from-indigo-400 to-indigo-600', ring: 'border-indigo-400 ring-indigo-400/20', numCls: 'text-indigo-500', title: zh ? '路由邻居' : 'Neighbors', val: nsotData.neighbors?.total ?? '—', meta: nsotData.neighbors?.site_stats ? `${zh ? '覆盖' : 'Sites'} ${Object.keys(nsotData.neighbors.site_stats).length} ${zh ? '个站点' : ''}` : 'BGP / VPNv4 / OSPF' },
    { key: 'bgp_stats' as NsotSubTab, icon: Activity, grad: 'from-amber-400 to-amber-600', ring: 'border-amber-400 ring-amber-400/20', numCls: 'text-amber-500', title: zh ? 'BGP VPNv4 路由' : 'BGP VPNv4 Routes', val: nsotData.bgp_stats?.total_routes ?? '—', meta: zh ? `${nsotData.bgp_stats?.total ?? 0} 个 VPN 实例` : `${nsotData.bgp_stats?.total ?? 0} VPN instances` },
    { key: 'bfd_sessions' as NsotSubTab, icon: ShieldAlert, grad: 'from-rose-400 to-rose-600', ring: 'border-rose-400 ring-rose-400/20', numCls: 'text-rose-500', title: zh ? 'BFD 会话' : 'BFD Sessions', val: nsotData.bfd_sessions?.total ?? '—', meta: zh ? `正常 ${nsotData.bfd_sessions?.up_count ?? 0} · 异常 ${nsotData.bfd_sessions?.down_count ?? 0}` : `Up ${nsotData.bfd_sessions?.up_count ?? 0} · Down ${nsotData.bfd_sessions?.down_count ?? 0}` },
  ];
  const nsotFilterDefs: Record<NsotSubTab, Array<{ k: string; lbl: string; ph?: string; opts?: string[][] }>> = {
    endpoints: [
      { k: 'epIp', lbl: zh ? 'IP 地址' : 'IP Address', ph: '192.168.1.1' }, { k: 'epMac', lbl: zh ? 'MAC 地址' : 'MAC Address', ph: 'aa-bb-cc' },
      { k: 'epSwitch', lbl: zh ? '交换机/设备' : 'Switch/Device', ph: 'R1' }, { k: 'epVlan', lbl: 'VLAN', ph: '10' },
      { k: 'epStatus', lbl: zh ? '终端状态' : 'Status', opts: [['all', zh ? '全部状态' : 'All Status'], ['active', zh ? '活跃' : 'Active'], ['inactive', zh ? '离线' : 'Inactive']] },
      { k: 'epSource', lbl: zh ? '采集来源' : 'Source', opts: [['all', zh ? '全部来源' : 'All Sources'], ['arp', 'ARP'], ['mac', 'MAC'], ['lldp', 'LLDP']] },
    ],
    neighbors: [
      { k: 'neighDevice', lbl: zh ? '所属设备' : 'Device', ph: 'R1' },
      { k: 'neighProtocol', lbl: zh ? '路由协议' : 'Protocol', opts: [['all', zh ? '全部协议' : 'All Protocols'], ['ospf', 'OSPF'], ['bgp', 'BGP'], ['eigrp', 'EIGRP'], ['isis', 'IS-IS'], ['rip', 'RIP']] },
    ],
    bgp_stats: [
      { k: 'bgpDevice', lbl: zh ? '所属设备' : 'Device', ph: 'S9300' },
      { k: 'bgpVrf', lbl: zh ? 'VRF / VPN 实例' : 'VRF / VPN', ph: 'CNIDC' },
    ],
    bfd_sessions: [
      { k: 'bfdDevice', lbl: zh ? '所属设备' : 'Device', ph: '9303' },
      { k: 'bfdPeer', lbl: zh ? '对端 IP' : 'Peer IP', ph: '10.0.0.1' },
      { k: 'bfdState', lbl: zh ? '会话状态' : 'State', opts: [['all', zh ? '全部状态' : 'All States'], ['up', 'UP'], ['down', 'DOWN'], ['init', 'INIT'], ['admindown', 'AdminDown']] },
    ],
  };

  return (
    <div className="flex h-full w-full min-w-0 flex-col overflow-hidden">
      <PageHero icon={heroMeta[0]} title={heroMeta[1]} subtitle={heroMeta[2]} />
      <div className={`flex-1 min-h-0 px-4 py-4 sm:px-6 sm:py-5 space-y-5 ${activeTab === 'arp-table' ? 'flex flex-col overflow-hidden' : 'overflow-auto'}`}>
        {mode !== 'diagnose-only' && mode !== 'nsot-only' && (
          <div role="group" aria-label={zh ? 'IP 定位工具视图' : 'IP locator views'} className="flex w-full sm:w-fit max-w-full flex-wrap gap-1 bg-black/[0.03] dark:bg-white/[0.04] rounded-xl p-1">
            {[
              ...(mode !== 'toolbox' ? [{ id: 'diagnose' as TabMode, icon: ShieldAlert, iconCls: 'text-rose-500', label: zh ? 'NPA 智能路径诊断' : 'NPA Path Diagnostics' }] : []),
              { id: 'locate' as TabMode, icon: MapPin, label: zh ? 'IP 定位' : 'IP Locate' },
              { id: 'probe' as TabMode, icon: Activity, label: zh ? '连通性探测' : 'Connectivity Probe' },
              { id: 'arp-table' as TabMode, icon: Database, label: zh ? 'ARP 表' : 'ARP Table', badge: arpTable?.total, badgeCls: 'bg-[#06b6d4]/10 text-[#0891b2]' },
              { id: 'mac-changes' as TabMode, icon: RefreshCw, label: zh ? 'MAC 变更' : 'MAC Changes', badge: macChanges && macChanges.total > 0 ? macChanges.total : undefined, badgeCls: 'bg-amber-100 text-amber-600' },
            ].map((tab) => {
              const Icon = tab.icon;
              return (
                <button key={tab.id} type="button" aria-pressed={activeTab === tab.id} onClick={() => setActiveTab(tab.id)} className={`min-h-[44px] sm:min-h-10 px-3 sm:px-4 py-2 rounded-lg text-xs sm:text-sm font-medium transition-all flex items-center gap-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)] ${activeTab === tab.id ? 'bg-white dark:bg-white/[0.08] text-[#164e63] dark:text-[var(--app-text)] shadow-sm' : 'text-black/40 dark:text-white/40 hover:text-black/60'}`}>
                  <Icon size={14} className={tab.iconCls} />{tab.label}
                  {tab.badge !== undefined && <span className={`text-[10px] rounded-full px-1.5 py-0.5 font-mono ${tab.badgeCls}`}>{tab.badge}</span>}
                </button>
              );
            })}
          </div>
        )}

        {activeTab === 'locate' && (
          <>
            <div className="bg-white rounded-2xl border border-black/5 shadow-sm p-4 sm:p-5">
              <form className="flex flex-col items-stretch gap-3 sm:flex-row sm:items-center" aria-busy={loading} onSubmit={(e) => { e.preventDefault(); if (!loading) void doLocate(); }}>
                <div className="relative w-full min-w-0 sm:flex-1 sm:max-w-lg">
                  <MapPin size={16} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-[#0891b2]" />
                  <label htmlFor="ip-locator-search" className="sr-only">{zh ? 'IP 或 MAC 地址' : 'IP or MAC address'}</label>
                  <input id="ip-locator-search" type="text" value={ip} onChange={(e) => setIp(e.target.value)} aria-describedby="ip-locator-search-help" placeholder={zh ? '输入 IP 或 MAC 地址，如 10.1.1.100、aa:bb:cc:dd:ee:ff 或 aabb.ccdd.eeff' : 'Enter IP or MAC address, e.g. 10.1.1.100 or aa:bb:cc:dd:ee:ff'} className="w-full pl-10 pr-4 py-3 rounded-xl border border-black/10 text-sm bg-white focus:ring-2 focus:ring-[#06b6d4]/30 focus:border-[#06b6d4] outline-none placeholder:text-black/30" autoFocus />
                </div>
                <button type="submit" disabled={loading || !ip.trim()} className="inline-flex min-h-11 w-full items-center justify-center gap-2 rounded-xl bg-[#0891b2] px-4 py-3 text-sm font-semibold text-white shadow-sm hover:bg-[#0e7490] disabled:cursor-not-allowed disabled:opacity-40 sm:w-auto">
                  {loading ? <Loader2 size={15} className="animate-spin" /> : <Search size={15} />}{zh ? '定位' : 'Locate'}
                </button>
                {result && (
                  <button type="button" onClick={() => doLocate(undefined, true)} disabled={loading} title={zh ? '跳过缓存，从设备实时采集最新数据' : 'Skip cache and query devices in real-time'} className="inline-flex min-h-11 w-full items-center justify-center gap-1.5 rounded-xl border border-amber-300 px-3 py-3 text-sm font-medium text-amber-600 hover:bg-amber-50 disabled:opacity-40 sm:w-auto">
                    <RotateCcw size={14} />{zh ? '实时刷新' : 'Refresh'}
                  </button>
                )}
              </form>
              <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-black/45">
                <span id="ip-locator-search-help">{zh ? '按回车或点击“定位”开始查询' : 'Press Enter or select Locate to search'}</span><span>·</span>
                <span>{zh ? '流程：精确 IP / 最长前缀匹配网关 → 网关 ARP 取 MAC → MAC 表逐跳追踪端口 → LLDP 穿透上联到接入口（支持输入 IP 或 MAC）' : 'Flow: exact IP / longest-prefix gateway → gateway ARP → hop-by-hop MAC/FDB → LLDP uplink penetration to access port (IP or MAC input)'}</span>
              </div>
            </div>
            {loading && (
              <div role="status" aria-live="polite" className="bg-[#ecfeff]/60 dark:bg-cyan-500/5 border border-[#06b6d4]/20 rounded-2xl px-6 py-5 flex items-center gap-3">
                <Loader2 size={20} className="animate-spin text-[#0891b2]" />
                <div>
                  <p className="text-sm font-semibold text-[#164e63] dark:text-[var(--app-text)]">{zh ? '正在定位...' : 'Locating...'}</p>
                  <p className="text-xs text-[#0891b2] mt-0.5">{locateStage === 'queued' ? (zh ? '定位任务已排队，等待设备采集配额…' : 'Locator queued, waiting for a device collection slot…') : locateStage === 'legacy' ? (zh ? '正在使用兼容定位接口…' : 'Using the compatible locator endpoint…') : (zh ? '正在按路由、ARP、MAC 和拓扑逐跳追踪…' : 'Tracing route, ARP, MAC and topology hop by hop…')}</p>
                </div>
              </div>
            )}
            {error && !loading && (
              <div role="alert" className="bg-red-50 dark:bg-red-500/10 border border-red-200 dark:border-red-500/20 rounded-2xl px-5 py-4 flex items-start gap-3">
                <AlertCircle size={18} className="text-red-500 mt-0.5 flex-shrink-0" />
                <div><p className="text-sm font-semibold text-red-700 dark:text-red-300">{zh ? '查询失败' : 'Locate Failed'}</p><p className="text-xs text-red-500 mt-0.5">{locateErrorText}</p></div>
              </div>
            )}
            {result && !loading && (
              <div className="space-y-4">
                {result.cache?.endpoint_cache_stale && (
                  <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-800">
                    {zh ? `历史端点缓存已超过 ${Math.round((result.cache.endpoint_cache_age_seconds || 0) / 60)} 分钟，系统已跳过该缓存并重新查询设备。` : `The endpoint cache is ${Math.round((result.cache.endpoint_cache_age_seconds || 0) / 60)} minutes old; it was skipped and devices were queried again.`}
                  </div>
                )}
                {vipInfo ? (
                  <div className="rounded-2xl border border-cyan-200/70 bg-gradient-to-r from-cyan-50/80 to-white overflow-hidden">
                    <div className="flex items-start gap-3 border-b border-cyan-200/50 px-5 py-4">
                      <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-cyan-600 text-white"><Router size={16} /></div>
                      <div>
                        <p className="text-sm font-semibold text-cyan-950">{vipInfo.ambiguous ? (zh ? '该地址在多个范围登记为 VIP' : 'VIP is registered in multiple scopes') : (zh ? `已识别为 IPAM 登记的 ${vipInfo.vip_type || 'VIP'} 虚拟地址` : `Registered ${vipInfo.vip_type || 'VIP'} virtual address`)}</p>
                        <p className="mt-1 text-xs text-cyan-800/80">{vipInfo.ambiguous ? (zh ? '请根据地址空间或网段确认具体范围。' : 'Confirm the address space or prefix to select the correct scope.') : (zh ? '已确认这是台账中的虚拟地址；以下设备是登记的主备控制设备，不代表当前 Master 或物理终端接入口。' : 'This address is registered as a VIP. The devices below are configured controllers, not proof of the current Master or a physical endpoint port.')}</p>
                      </div>
                    </div>
                    <div className="space-y-3 p-4">
                      {(vipInfo.ambiguous ? vipInfo.candidates || [] : [vipInfo]).map((vip, idx) => {
                        const unsupported = vip.collection_states?.some((s) => s.latest_status === 'unsupported');
                        const stateMsg = vip.current_master ? `${zh ? '最近确认的主用设备' : 'Most recently confirmed Master'}: ${vip.current_master.hostname} (${vip.current_master.state})${vip.current_master.observed_at ? ` · ${formatExactTime(vip.current_master.observed_at, zh)}` : ''}`
                          : unsupported ? (zh ? '当前 VRRP/HSRP 状态采集不支持，无法确认 Master。' : 'VRRP/HSRP state collection is unsupported; the current Master is unknown.')
                          : !vip.fhrp_group ? (zh ? '该 VIP 尚未关联 FHRP 组，无法将运行态与此地址核对。' : 'No FHRP group is linked to this VIP, so runtime state cannot be matched to this address.')
                          : (zh ? '没有可用的最新 FHRP 观测，当前 Master 未确认。' : 'No usable current FHRP observation is available; the current Master is unconfirmed.');
                        return (
                          <div key={vip.id || `${vip.address}-${idx}`} className="rounded-xl border border-black/5 bg-white/80 p-4 space-y-3">
                            <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-xs">
                              <div><p className="text-[10px] text-black/40">VIP</p><p className="font-mono text-sm font-semibold text-[#164e63]">{vip.address || result.target_ip}</p></div>
                              <div><p className="text-[10px] text-black/40">{zh ? '地址空间 / 网段' : 'Address Space / Prefix'}</p><p className="text-[#164e63]">{vip.address_space_name || vip.address_space_id || '—'}{vip.prefix_cidr ? ` · ${vip.prefix_cidr}` : ''}</p></div>
                              <div><p className="text-[10px] text-black/40">{zh ? '接口' : 'Interface'}</p><p className="font-mono text-[#164e63]">{vip.interface_name || '—'}</p></div>
                              <div><p className="text-[10px] text-black/40">{zh ? 'FHRP 组 / VRID' : 'FHRP Group / VRID'}</p><p className="text-[#164e63]">{vip.fhrp_group ? `${vip.fhrp_group.protocol.toUpperCase()} ${vip.fhrp_group.group_id}` : (zh ? '未关联' : 'Not linked')}</p></div>
                            </div>
                            <div className="flex flex-wrap gap-x-6 gap-y-1 text-xs">
                              <span>{zh ? '登记主设备' : 'Registered primary'}: <strong>{vip.primary?.hostname || '—'}</strong></span>
                              <span>{zh ? '登记备用设备' : 'Registered backup'}: <strong>{vip.backup?.hostname || '—'}</strong></span>
                              <span>{zh ? '台账状态' : 'Registry status'}: <strong>{vip.status || '—'}</strong></span>
                            </div>
                            <p className="rounded-lg bg-amber-50/80 px-3 py-2 text-xs text-amber-800">{stateMsg}</p>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ) : result.found && accessLocations.length > 0 ? (
                  <div className="bg-gradient-to-r from-emerald-50 to-[#ecfeff] dark:from-emerald-950/40 dark:to-cyan-950/30 border border-emerald-200/60 rounded-2xl overflow-hidden">
                    <div className="px-5 py-3.5 border-b border-emerald-200/40 bg-white/40 flex items-center gap-2 flex-wrap">
                      <div className="w-6 h-6 rounded-full bg-emerald-500 flex items-center justify-center"><MapPin size={13} className="text-white" /></div>
                      <span className="text-sm font-bold text-emerald-800">{zh ? '定位成功' : 'Located'}</span>
                      <span className={`text-[10px] rounded-full px-2.5 py-1 font-medium ${cacheSummary.redisUsage === 'used' ? 'bg-cyan-100/70 text-cyan-700' : cacheSummary.redisUsage === 'not_used' ? 'bg-slate-100 text-slate-600' : 'bg-amber-100/70 text-amber-700'}`}>
                        {cacheSummary.redisUsage === 'used' ? (zh ? '结果含 Redis 缓存数据' : 'Result includes Redis data') : cacheSummary.redisUsage === 'not_used' ? (zh ? '结果未使用 Redis 缓存' : 'Redis cache not used') : (zh ? 'Redis 使用情况未记录' : 'Redis usage not recorded')}
                      </span>
                      <span className="text-[10px] text-emerald-700/70 ml-auto">{zh ? '数据更新时间' : 'Data updated'} · {cacheSummary.dataUpdatedAt ? `${formatExactTime(cacheSummary.dataUpdatedAt, zh)} (${formatRelTime(cacheSummary.dataUpdatedAt, zh)})` : (zh ? '暂无记录' : 'No timestamp')}</span>
                    </div>
                    {result.trace_status === 'partial' && (
                      <div className="mx-5 mt-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-800">
                        <p className="font-semibold">{zh ? '接入端口已定位，路径部分待核' : 'Access port located; path partly unverified'}</p>
                        {result.errors?.map((e, i) => <p key={i} className="mt-1">{e}</p>)}
                      </div>
                    )}
                    <div className="px-4 py-4 sm:px-5 sm:py-5">
                      <div className="flex flex-col items-stretch gap-2 sm:flex-row sm:items-center sm:flex-wrap sm:gap-1.5">
                        <div className="flex min-w-0 items-center gap-2.5 bg-white rounded-xl px-3.5 py-3 border border-black/8 shadow-sm sm:px-4"><Monitor size={16} className="shrink-0 text-violet-500" /><div className="min-w-0"><p className="text-[10px] text-black/40 font-medium uppercase">IP</p><p className="break-all text-base font-bold text-[#164e63] font-mono">{result.target_ip}</p></div></div>
                        <ArrowRight size={16} className="hidden text-black/20 mx-1 flex-shrink-0 sm:block" />
                        <div className="flex min-w-0 items-center gap-2.5 bg-white rounded-xl px-3.5 py-3 border border-black/8 shadow-sm sm:px-4">
                          <Cable size={16} className="shrink-0 text-amber-500" />
                          <div className="min-w-0">
                            <p className="text-[10px] text-black/40 font-medium uppercase">MAC</p>
                            <p className="break-all text-base font-bold text-[#164e63] font-mono">{formatMacAddress(result.mac_display)}</p>
                            {result.arp_source && <p className="break-all text-[10px] text-black/35 mt-0.5">via {result.arp_source.device} ({result.arp_source.interface})</p>}
                          </div>
                        </div>
                        <ArrowRight size={16} className="hidden text-black/20 mx-1 flex-shrink-0 sm:block" />
                        {accessLocations.map((loc, i) => (
                          <React.Fragment key={i}>
                            {i > 0 && <span className="hidden text-xs text-black/30 mx-1 sm:inline">/</span>}
                            <div className="flex min-w-0 items-center gap-2.5 bg-white rounded-xl px-3.5 py-3 border border-[#06b6d4]/30 shadow-sm ring-1 ring-[#06b6d4]/10 sm:px-4">
                              <Server size={16} className="shrink-0 text-[#0891b2]" />
                              <div className="min-w-0">
                                <p className="text-[10px] text-black/40 font-medium uppercase">{loc.type === 'ARP_DIRECT' ? (zh ? 'ARP 来源设备:接口' : 'ARP Source:Interface') : (zh ? '交换机:端口' : 'Switch:Port')}</p>
                                <p className="break-all text-base font-bold text-[#164e63] font-mono">{loc.switch_name}<span className="text-[#0891b2] mx-1">:</span><span className="text-[#0891b2]">{loc.port}</span></p>
                                <div className="flex items-center gap-2 mt-1">
                                  {loc.vlan && <span className="text-[10px] bg-cyan-50 text-cyan-700 rounded px-1.5 py-0.5 font-medium">VLAN {loc.vlan}</span>}
                                  {loc.type === 'ARP_DIRECT' ? <span className="text-[10px] bg-amber-50 text-amber-700 rounded px-1.5 py-0.5 font-medium">{zh ? '直连/网关' : 'Direct/Gateway'}</span> : loc.type && <span className="text-[10px] text-black/35">{formatLocationType(loc.type, zh)}</span>}
                                </div>
                                {loc.note && loc.type !== 'PATH_TRACED' && <p className="text-[10px] text-amber-600 mt-1">{loc.type === 'ARP_DIRECT' && macLookupMessage ? macLookupMessage : loc.note}</p>}
                                {loc.uplink_neighbor && <p className="text-[10px] text-black/35 mt-1 flex items-center gap-1"><Network size={10} />{zh ? '上联' : 'Uplink'}: {loc.uplink_neighbor} ({loc.uplink_port})</p>}
                              </div>
                            </div>
                          </React.Fragment>
                        ))}
                      </div>
                      {uplinkLocations.length > 0 && (
                        <div className="mt-4 pt-3 border-t border-emerald-200/40">
                          <p className="text-[10px] text-black/35 font-medium mb-2">{zh ? '上联口也匹配到该 MAC（可忽略）' : 'Also seen on uplink ports (can ignore)'}:</p>
                          <div className="flex flex-wrap gap-1.5">{uplinkLocations.map((l, i) => <span key={i} className="text-[10px] bg-black/5 text-black/50 rounded px-2 py-0.5 font-mono">{l.switch_name}:{l.port}</span>)}</div>
                        </div>
                      )}
                    </div>
                  </div>
                ) : result.trace_status === 'arp_only' || result.trace_status === 'incomplete' || !result.found ? (
                  <div className="bg-amber-50 border border-amber-200 rounded-2xl px-5 py-4 flex items-start gap-3">
                    <AlertCircle size={18} className="text-amber-500 mt-0.5 flex-shrink-0" />
                    <div className="min-w-0">
                      {result.trace_status === 'arp_only' ? (
                        <>
                          <p className="text-sm font-semibold text-amber-800">{locatorContext?.l2.port_confidence === 'device_interface' ? (zh ? '已定位到 MAC 所在物理接口' : 'MAC mapped to a physical interface') : (zh ? '已找到 ARP 和 VLAN，物理端口待确认' : 'ARP and VLAN found; physical port needs confirmation')}</p>
                          <p className="text-xs text-amber-700 mt-0.5">{locatorContext?.l2.port_confidence === 'device_interface' ? (zh ? 'ARP 来源接口是三层接口；当前 VLAN 成员记录与新鲜 MAC 表已关联到下方物理接口，但端口模式未知，因此暂不认定为主机接入口。' : 'The ARP source is an L3 interface. Current VLAN membership and a fresh MAC-table hit identify the physical interface below; its access role remains unverified because the port mode is unknown.') : (zh ? 'ARP 来源接口是三层接口。下方 VLAN 成员端口显示当前可核对的接口证据。' : 'The ARP source is an L3 interface. VLAN member ports below show the available interface evidence.')}</p>
                        </>
                      ) : result.trace_status === 'incomplete' ? (
                        <>
                          <div className="flex items-center gap-2 flex-wrap">
                            <p className="text-sm font-semibold text-amber-800">{zh ? '链路追踪未完成' : 'Path Trace Incomplete'}</p>
                            {macLookup && macLookup.status !== 'not_attempted' && <span className={`inline-flex items-center gap-1 text-[10px] rounded-full px-2 py-0.5 font-medium border ${macLookupStatusClass}`}><Cable size={10} />{macLookupStatusLabel(macLookup.status, zh)}</span>}
                          </div>
                          {macLookupMessage && macLookup?.status !== 'not_attempted' && <p className="text-xs text-amber-600 mt-1">{macLookupMessage}</p>}
                          {result.errors?.map((e, i) => <p key={i} className="text-xs text-amber-600 mt-1">{e}</p>)}
                          {result.historical_last_seen && <HistoricalLastSeenBox data={result.historical_last_seen} zh={zh} />}
                          {(result.trace_hops?.length ?? 0) > 0 && (
                            <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[10px] text-amber-800">
                              {result.trace_hops!.map((h, i) => <React.Fragment key={i}>{i > 0 && <ArrowRight size={11} className="text-amber-400" />}<span className="rounded bg-white/70 px-2 py-1 font-mono">{h.switch_name || h.switch_id || '-'}:{h.port || '-'}{h.is_aggregation ? ' · LAG' : h.is_trunk ? ' · Trunk' : ''}</span></React.Fragment>)}
                            </div>
                          )}
                        </>
                      ) : (
                        <>
                          <p className="text-sm font-semibold text-amber-800">{hasUnconfirmedIpAccess ? (zh ? '当前接入口未确认' : 'Current access port unconfirmed') : notFoundTitle}</p>
                          {result.errors?.map((e, i) => <p key={i} className="text-xs text-amber-600 mt-0.5">{e}</p>)}
                          {result.mac && macLookupMessage && <p className="text-xs text-amber-600 mt-1.5">{macLookupMessage}</p>}
                          {result.historical_last_seen && <HistoricalLastSeenBox data={result.historical_last_seen} zh={zh} />}
                        </>
                      )}
                    </div>
                  </div>
                ) : null}
                {result.location?.edge_port_warning && <div className="rounded-xl border border-amber-300/70 bg-amber-50/90 px-4 py-3 text-xs text-amber-900 flex items-center gap-2"><AlertCircle size={15} className="text-amber-600" /><span>{result.location.edge_port_warning.message}</span></div>}
                {result.location?.peer_relationship && <div className="rounded-xl border border-cyan-200/70 bg-cyan-50/70 px-4 py-3 text-xs text-cyan-900 flex items-center gap-2 flex-wrap"><Network size={15} className="text-[#0891b2]" /><span className="font-semibold">{zh ? '对端三层互联设备' : 'P2P Interconnect Peer'}:</span><span className="font-mono">{result.location.peer_relationship.peer_hostname} ({result.location.peer_relationship.peer_interface} · {result.location.peer_relationship.peer_ip})</span></div>}
                {result.query_type === 'mac' && (result.related_ips?.length ?? 0) > 0 && (
                  <div className="rounded-xl border border-cyan-200/60 bg-cyan-50/40 px-4 py-3 text-xs">
                    <p className="font-semibold text-cyan-800">{zh ? `MAC ${result.queried_mac_display || result.mac_display || ''} 关联 ${result.related_ips!.length} 个 IP（按 ARP 反查）` : `MAC ${result.queried_mac_display || result.mac_display || ''} maps to ${result.related_ips!.length} IP(s)`}</p>
                    <div className="mt-2 flex flex-wrap gap-2">
                      {result.related_ips!.map((item) => <button key={`${item.ip}-${item.device_name}-${item.vlan}`} type="button" onClick={() => void doLocate(item.ip)} className="px-2.5 py-1 rounded-md border border-cyan-200 bg-white/80 hover:bg-cyan-50 font-mono">{item.ip} · {item.device_name || '-'} {item.interface_name ? `/ ${item.interface_name}` : ''}</button>)}
                    </div>
                  </div>
                )}
                {(result.location?.device_id || accessLocations[0]?.switch_id) && <DevicePanoramaPanel deviceId={String(result.location?.device_id || accessLocations[0]?.switch_id || '')} highlightPort={String(result.location?.port || accessLocations[0]?.port || '')} zh={zh} />}
                {locatorContext && (
                  <div className="rounded-2xl border border-black/5 bg-slate-50/70 p-4 space-y-4">
                    <div className="flex items-center gap-2">
                      <Network size={15} className="text-[#0891b2]" /><p className="text-sm font-semibold text-[#164e63]">{zh ? '定位详情' : 'Location Details'}</p>
                      <span className="text-[10px] text-black/35 ml-auto">{zh ? '查询时间' : 'Query time'} · {formatExactTime(locatorContext.freshness.collected_at, zh)}</span>
                      <button type="button" onClick={() => setShowL2L3Detail((v) => !v)} className="text-[11px] px-2 py-0.5 rounded-md border border-cyan-200 text-cyan-700 hover:bg-cyan-50">{showL2L3Detail ? (zh ? '收起二/三层详情' : 'Hide L2/L3') : (zh ? '展开二/三层详情' : 'Show L2/L3')}</button>
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-3">
                      <ContextCard title={zh ? '基础信息' : 'Address'} icon={Globe} fields={[
                        ['IP', locatorContext.address.ip, true],
                        [zh ? '地址归属' : 'Address Role', formatAddressRole(locatorContext.address.type || locatorContext.address.network_type, locatorContext.address.ip, zh)],
                        [zh ? '所属网段' : 'Prefix', locatorContext.address.prefix, true], [zh ? '掩码' : 'Netmask', locatorContext.address.netmask, true],
                        [zh ? '网段用途' : 'Purpose', locatorContext.address.purpose || locatorContext.address.network_type],
                        [zh ? '台账状态' : 'IPAM Status', ledger === undefined ? (zh ? '未知' : 'Unknown') : ledger ? ledgerLabels[ledger] || ledger : (zh ? '未登记' : 'Not registered'), false, ledger === 'active' ? 'text-emerald-600' : undefined],
                      ]} />
                      {showL2L3Detail && (
                        <ContextCard title={zh ? '二层定位' : 'Layer 2'} icon={Cable} fields={[
                          ['MAC', formatMacAddress(locatorContext.l2.mac || result.mac_display), true],
                          ['VLAN', formatVlanLabel(locatorContext.l2.vlan, locatorContext.l2.vlan_name), true],
                          [zh ? 'VLAN 来源' : 'VLAN Source', formatVlanSrc(locatorContext.l2.vlan_source, zh)],
                          [locatorContext.l2.port_confidence === 'device_interface' ? (zh ? 'MAC 所在设备' : 'MAC Device') : (zh ? '接入设备' : 'Access Device'), ['confirmed', 'device_interface'].includes(locatorContext.l2.port_confidence || '') ? locatorContext.l2.switch_name : ''],
                          [locatorContext.l2.port_confidence === 'device_interface' ? (zh ? 'MAC 所在接口' : 'MAC Interface') : (zh ? '接入接口' : 'Access Port'), ['confirmed', 'device_interface'].includes(locatorContext.l2.port_confidence || '') ? locatorContext.l2.port : '', true],
                          [zh ? 'ARP 学习设备' : 'ARP Gateway Device', locatorContext.l2.arp_device], [zh ? 'ARP 三层口 (SVI)' : 'ARP L3 Interface', locatorContext.l2.arp_interface, true],
                          ...(locatorContext.l2.port_confidence !== 'confirmed' ? [[zh ? 'VLAN 成员接口候选' : 'VLAN Member Port Candidates', locatorContext.l2.vlan_member_candidates?.map((i) => `${i.interface_name}${i.description ? ` · ${i.description}` : ''}${i.mac_match ? (zh ? ' · MAC 命中' : ' · MAC hit') : ''}`).join('；')] as [string, string | undefined]] : []),
                          [zh ? '接口描述' : 'Description', locatorContext.l2.description],
                          [zh ? '端口状态 / 模式' : 'Port State / Mode', formatPortState(locatorContext.l2.admin_status, locatorContext.l2.oper_status, locatorContext.l2.mode)],
                        ]} />
                      )}
                      {showL2L3Detail && (
                        <ContextCard title={zh ? '三层定位' : 'Layer 3'} icon={Router} fields={[
                          [zh ? '默认网关' : 'Gateway', locatorContext.l3.gateway, true], [zh ? '网关设备' : 'Gateway Device', locatorContext.l3.gateway_device],
                          [zh ? '三层接口' : 'L3 Interface', locatorContext.l3.gateway_interface || locatorContext.l3.route_interface, true],
                          [zh ? '路由实例 (VRF)' : 'Routing Instance (VRF)', formatVrf(locatorContext.l3.vrf)],
                          [zh ? '下一跳' : 'Next Hop', formatNextHop(locatorContext.l3.next_hop, zh), true],
                          [zh ? '路由协议' : 'Route Protocol', formatRouteProto(locatorContext.l3.route_source, zh)],
                          [zh ? '路由更新时间' : 'Route Updated', locatorContext.l3.route_last_updated ? formatRelTime(locatorContext.l3.route_last_updated, zh) : ''],
                          [zh ? '上联设备' : 'Upstream Devices', fmtAdjList(locatorContext.l3.upstream_devices)],
                          [zh ? '下联网络设备' : 'Downstream Devices', fmtAdjList(locatorContext.l3.downstream_devices) || (locatorContext.l2.port_confidence === 'confirmed' ? (zh ? '无（末端接入）' : 'None (edge access)') : (zh ? '未发现下联网络设备' : 'No downstream network device'))],
                        ]} />
                      )}
                      <ContextCard title={zh ? '业务关联' : 'Business'} icon={Users} fields={[
                        [zh ? '主机名称' : 'Hostname', locatorContext.business.hostname], [zh ? '业务/租户' : 'Tenant', locatorContext.business.tenant],
                        [zh ? '区域/站点' : 'Site', locatorContext.business.site], [zh ? '部门' : 'Department', locatorContext.business.department],
                        [zh ? '负责人' : 'Owner', locatorContext.business.owner], [zh ? '重要级别' : 'Criticality', locatorContext.business.criticality],
                        [zh ? '关联业务系统' : 'Business Systems', locatorContext.business.business_systems?.join(', ')],
                        [zh ? '最近配置备份' : 'Last Config Backup', locatorContext.business.config_backup_at ? formatRelTime(locatorContext.business.config_backup_at, zh) : ''],
                      ]} footer={locatorContext.business.open_alerts.length > 0 ? <div className="pt-1 flex items-center gap-1.5 text-amber-600 text-xs"><AlertCircle size={12} /><span>{zh ? `${locatorContext.business.open_alerts.length} 条未恢复告警` : `${locatorContext.business.open_alerts.length} open alert(s)`}</span></div> : undefined} />
                    </div>
                    {locatorContext.path.length > 1 && (
                      <div className="rounded-xl border border-cyan-200/60 bg-cyan-50/40 p-3">
                        <div className="flex items-center gap-2 mb-3"><Network size={14} className="text-cyan-600" /><p className="text-xs font-semibold text-cyan-800">{zh ? '已确认的网络路径' : 'Evidence-backed Network Path'}</p></div>
                        <div className="flex items-center gap-1.5 overflow-x-auto pb-1">
                          {locatorContext.path.map((n, i) => (
                            <React.Fragment key={i}>
                              {i > 0 && <ArrowRight size={13} className="text-cyan-500/50 flex-shrink-0" />}
                              <div className="min-w-[148px] rounded-lg border border-white/80 bg-white/90 px-3.5 py-3 shadow-sm">
                                <p className="text-[10px] font-semibold text-cyan-700/70">{formatPathKind(n.kind, zh)}</p>
                                <p className="mt-1 text-sm font-semibold text-[#164e63] truncate" title={n.label}>{n.label}</p>
                                {n.detail && <p className="mt-1 text-[11px] text-black/50 truncate" title={n.detail}>{n.detail}</p>}
                              </div>
                            </React.Fragment>
                          ))}
                        </div>
                      </div>
                    )}
                    {(result.trace_steps?.length ?? 0) > 0 && (
                      <details className="group rounded-xl border border-slate-200/80 bg-slate-950 text-slate-200 overflow-hidden" open>
                        <summary className="flex items-center justify-between gap-2 px-4 py-2.5 cursor-pointer bg-slate-900/90 text-xs font-semibold list-none">
                          <span className="flex items-center gap-2"><Terminal size={13} className="text-cyan-400" />{zh ? '逐步查找过程' : 'Step-by-Step Trace Log'}<span className="rounded-full bg-cyan-500/15 text-cyan-300 px-2 py-0.5 text-[10px] font-mono">{result.trace_steps!.length}</span></span>
                          <ChevronDown size={13} className="text-slate-400 group-open:rotate-180" />
                        </summary>
                        <div className="px-4 py-3 font-mono text-[11.5px] leading-relaxed space-y-1 max-h-72 overflow-y-auto whitespace-pre-wrap break-all select-text">{result.trace_steps!.map((s, i) => <div key={i}>{s}</div>)}</div>
                      </details>
                    )}
                    <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-2 pt-3 border-t border-black/5">
                      {([
                        [zh ? '端点定位' : 'Endpoint', locatorContext.freshness.endpoint_last_seen, 900],
                        ['ARP', locatorContext.freshness.arp_last_updated, 600],
                        [zh ? '接口快照' : 'Interface', locatorContext.freshness.interface_last_seen, 7200],
                        [zh ? '路由快照' : 'Route', locatorContext.l3.route_last_updated, 900],
                      ] as const).map(([l, v, thr]) => <FreshnessItem key={l} label={l} value={v} thresholdSeconds={thr} zhLang={zh} />)}
                    </div>
                  </div>
                )}
                {result.searched_devices && (
                  <>
                    <button type="button" onClick={() => setShowDetails(!showDetails)} className="flex items-center gap-1.5 text-xs text-black/40 hover:text-black/60 ml-1">
                      {showDetails ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
                      {zh ? `查询详情（扫描了 ${result.searched_devices.arp?.length || 0} 台 ARP + ${result.searched_devices.mac?.length || 0} 台 MAC）` : `Details (scanned ${result.searched_devices.arp?.length || 0} ARP + ${result.searched_devices.mac?.length || 0} MAC devices)`}
                    </button>
                    {showDetails && (
                      <div className="bg-black/[0.02] rounded-xl border border-black/5 px-5 py-3.5 text-xs text-black/50 space-y-1.5">
                        <div><strong>{zh ? 'ARP 查询设备' : 'ARP Devices'}:</strong> {result.searched_devices.arp?.join(', ') || '-'}</div>
                        <div><strong>{zh ? 'MAC 查询设备' : 'MAC Devices'}:</strong> {result.searched_devices.mac?.join(', ') || '-'}</div>
                        {(result.searched_devices.lldp?.length ?? 0) > 0 && <div><strong>{zh ? 'LLDP 查询设备' : 'LLDP Devices'}:</strong> {result.searched_devices.lldp.join(', ')}</div>}
                      </div>
                    )}
                  </>
                )}
              </div>
            )}
            {history.length > 0 && !loading && (
              <div className="bg-white rounded-2xl border border-black/5 shadow-sm p-5">
                <div className="flex items-center gap-2 mb-3">
                  <Clock size={14} className="text-black/30" /><p className="text-xs font-semibold text-black/40 uppercase tracking-wider">{zh ? '查询历史' : 'Recent Queries'}</p>
                  <button type="button" onClick={() => setHistory([])} className="ml-auto text-[10px] text-black/30 hover:text-black/60 flex items-center gap-1"><RotateCcw size={10} />{zh ? '清空' : 'Clear'}</button>
                </div>
                <div className="flex flex-wrap gap-2">
                  {history.map((h, i) => (
                    <button key={i} type="button" onClick={() => doLocate(h.ip)} className={`inline-flex items-center gap-2 px-3 py-1.5 rounded-lg border text-xs font-mono ${h.found ? 'border-emerald-200 bg-emerald-50/50 text-emerald-700' : 'border-amber-200 bg-amber-50/50 text-amber-700'}`}>
                      <span className={`w-1.5 h-1.5 rounded-full ${h.found ? 'bg-emerald-400' : 'bg-amber-400'}`} />{h.ip}{h.found && <span className="text-[10px] text-black/30 font-sans">→ {h.switch_name}:{h.port}</span>}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </>
        )}

        {activeTab === 'probe' && (
          <>
            <div className="bg-white rounded-2xl border border-black/5 shadow-sm p-4 sm:p-5 space-y-4">
              <div className="flex flex-col items-stretch gap-3 sm:flex-row sm:items-center">
                <div className="relative w-full min-w-0 sm:flex-1 sm:max-w-lg">
                  <Activity size={16} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-[#0891b2]" />
                  <input type="text" value={probeIp} onChange={(e) => { clearProbeResult(); setProbeIp(e.target.value); }} onKeyDown={(e) => { if (e.key === 'Enter' && !probeLoading) doProbe(); }} placeholder={zh ? '输入目标 IP，如 10.1.1.1 或 192.168.1.1' : 'Target IP, e.g. 10.1.1.1'} className="w-full pl-10 pr-4 py-3 rounded-xl border border-black/10 text-sm bg-white focus:ring-2 focus:ring-[#06b6d4]/30 outline-none" />
                </div>
                <button type="button" onClick={doProbe} disabled={probeLoading || !probeIp.trim()} className="min-h-11 w-full sm:w-auto px-6 py-3 rounded-xl bg-[#0891b2] text-white text-sm font-semibold hover:bg-[#0e7490] disabled:opacity-40 flex items-center justify-center gap-2 shadow-sm">
                  {probeLoading ? <Loader2 size={15} className="animate-spin" /> : <Zap size={15} />}{zh ? '探测' : 'Probe'}
                </button>
              </div>
              <div className="flex flex-wrap items-center gap-4 text-xs">
                <div className="flex items-center gap-2">
                  <span className="text-black/40 font-medium">{zh ? '测试项:' : 'Tests:'}</span>
                  {(['ping', 'tcp', 'traceroute'] as const).map((k) => <button key={k} type="button" onClick={() => toggleTest(k)} className={`px-2.5 py-1 rounded-lg font-medium border ${probeTests.has(k) ? 'bg-[#ecfeff] border-[#06b6d4]/30 text-[#0891b2]' : 'bg-black/[0.02] border-black/5 text-black/30'}`}>{k === 'ping' ? 'PING' : k === 'tcp' ? 'TCP' : 'Traceroute'}</button>)}
                </div>
                {probeTests.has('tcp') && <div className="flex items-center gap-2"><span className="text-black/40 font-medium">{zh ? '端口:' : 'Ports:'}</span><input type="text" value={probePorts} onChange={(e) => { clearProbeResult(); setProbePorts(e.target.value); }} placeholder="22, 80, 443" className="w-36 px-3 py-1 rounded-lg border border-black/10 font-mono bg-white" /></div>}
                <div className="flex items-center gap-2">
                  <span className="text-black/40 font-medium">{zh ? '探测源:' : 'Source:'}</span>
                  <select value={sourceDeviceId ?? ''} onChange={(e) => { clearProbeResult(); setSourceDeviceId(e.target.value ? Number(e.target.value) : null); }} className="px-3 py-1 rounded-lg border border-black/10 bg-white min-w-[120px]">
                    <option value="">{zh ? '服务器（本机）' : 'Server (local)'}</option>
                    {devices.map((d) => <option key={d.id} value={d.id}>{d.hostname || d.ip_address}</option>)}
                  </select>
                </div>
              </div>
            </div>
            {probeLoading && <div className="bg-[#ecfeff]/60 border border-[#06b6d4]/20 rounded-2xl px-6 py-5 flex items-center gap-3"><Loader2 size={20} className="animate-spin text-[#0891b2]" /><p className="text-sm font-semibold text-[#164e63]">{zh ? '正在执行 PING/TCP/Traceroute 探测...' : 'Running PING/TCP/Traceroute tests...'}</p></div>}
            {probeError && !probeLoading && <div className="bg-red-50 border border-red-200 rounded-2xl px-5 py-4 text-xs text-red-600">{probeError}</div>}
            {probeResult && !probeLoading && (
              <div className="bg-white rounded-2xl border border-black/5 shadow-sm overflow-hidden">
                <div className="px-5 py-3.5 border-b border-black/5 bg-gradient-to-r from-[#ecfeff]/50 to-transparent flex flex-wrap items-center gap-3">
                  <div className="w-7 h-7 rounded-full bg-[#0891b2] flex items-center justify-center"><Activity size={14} className="text-white" /></div>
                  <span className="text-sm font-bold text-[#164e63]">{zh ? '探测结果' : 'Probe Results'}</span>
                  <span className="text-xs text-black/40 font-mono">{probeResult.target}</span>
                  {probeResult.source_device && <span className="text-xs text-[#0891b2]">via {probeResult.source_device}</span>}
                  <span className="text-[10px] text-black/30 ml-auto font-mono">{fmtTs(probeResult.timestamp)}</span>
                </div>
                <div className="p-5 space-y-5">
                  {probeResult.tests.ping && (
                    <div className="space-y-2">
                      <div className="flex items-center gap-2"><Wifi size={14} className="text-[#0891b2]" /><span className="text-xs font-bold uppercase">PING</span>{probeResult.tests.ping.success ? <CheckCircle2 size={14} className="text-emerald-500" /> : <XCircle size={14} className="text-red-500" />}</div>
                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                        {[
                          [zh ? '状态' : 'Status', probeResult.tests.ping.success ? (zh ? '可达' : 'Reachable') : (zh ? '不可达' : 'Unreachable'), probeResult.tests.ping.success ? 'text-emerald-600' : 'text-red-600'],
                          [zh ? '丢包率' : 'Loss', `${probeResult.tests.ping.loss_percent}%`, probeResult.tests.ping.loss_percent === 0 ? 'text-emerald-600' : 'text-amber-600'],
                          [zh ? '平均延迟' : 'Avg RTT', probeResult.tests.ping.rtt.avg != null ? `${probeResult.tests.ping.rtt.avg} ms` : '-', 'text-[#164e63] font-mono'],
                          [zh ? '延迟范围' : 'RTT Range', probeResult.tests.ping.rtt.min != null && probeResult.tests.ping.rtt.max != null ? `${probeResult.tests.ping.rtt.min} – ${probeResult.tests.ping.rtt.max} ms` : '-', 'text-black/50 font-mono'],
                        ].map(([lbl, val, cls]) => <div key={lbl} className="bg-black/[0.02] rounded-xl px-4 py-3"><p className="text-[10px] text-black/40">{lbl}</p><p className={`text-sm font-bold ${cls}`}>{val}</p></div>)}
                      </div>
                    </div>
                  )}
                  {probeResult.tests.tcp && probeResult.tests.tcp.length > 0 && (
                    <div className="space-y-2">
                      <div className="flex items-center gap-2"><Globe size={14} className="text-[#0891b2]" /><span className="text-xs font-bold uppercase">TCP</span></div>
                      <div className="flex flex-wrap gap-2">
                        {probeResult.tests.tcp.map((tc, i) => (
                          <div key={i} className={`flex items-center gap-2.5 rounded-xl px-4 py-3 border ${tc.success ? 'bg-emerald-50/50 border-emerald-200/60' : 'bg-red-50/50 border-red-200/60'}`}>
                            {tc.success ? <CheckCircle2 size={14} className="text-emerald-500" /> : <XCircle size={14} className="text-red-400" />}
                            <div><p className="text-sm font-bold font-mono">:{tc.port}</p><p className={`text-[10px] ${tc.success ? 'text-emerald-600' : 'text-red-500'}`}>{tc.success ? `${tc.latency_ms} ms` : tc.detail}</p></div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                  {probeResult.tests.traceroute && (
                    <div className="space-y-2">
                      <div className="flex items-center gap-2"><Network size={14} className="text-[#0891b2]" /><span className="text-xs font-bold uppercase">Traceroute</span><span className="text-[10px] text-black/35">{probeResult.tests.traceroute.hops?.length || 0} {zh ? '跳' : 'hops'}</span></div>
                      <VirtualDataTable rows={probeResult.tests.traceroute.hops || []} getRowKey={(h) => String(h.hop)} language={language} emptyTitle={zh ? '未获取到路由跳数' : 'No hops captured'} exportFilename="ip-locator-traceroute" columns={[
                        { key: 'hop', header: zh ? '跳数' : 'Hop', width: 64, renderCell: (h) => <span className="font-mono text-black/50">{h.hop}</span> },
                        { key: 'ip', header: 'IP', renderCell: (h) => <span className={`font-mono ${h.timeout ? 'text-black/30' : h.ip === probeResult.target ? 'text-emerald-700 font-semibold' : 'text-[#164e63]'}`}>{h.ip}</span> },
                        { key: 'rtt', header: zh ? '延迟' : 'RTT', width: 140, renderCell: (h) => <span className="font-mono text-black/50">{h.rtt_ms.length ? h.rtt_ms.map((r) => `${r}ms`).join(' / ') : (h.timeout ? '*' : '-')}</span> },
                      ]} />
                    </div>
                  )}
                </div>
              </div>
            )}
          </>
        )}

        {activeTab === 'arp-table' && (
          <div className="flex min-h-0 flex-1 flex-col gap-4">
            <div className="shrink-0 rounded-2xl border border-black/5 bg-white p-4 shadow-sm sm:p-5">
              <div className="flex flex-wrap items-end gap-3">
                <div className="w-full min-w-0 flex-1 sm:w-auto sm:min-w-[18rem] sm:max-w-md">
                  <IconInputField id="arp-table-filter" label={zh ? '搜索 ARP 表' : 'Search ARP table'} labelClassName="sr-only" icon={Filter} type="search" value={arpFilter} onChange={(e) => { setArpFilter(e.target.value); setArpPage(1); }} placeholder={zh ? '搜索 IP / MAC / 厂商 / 设备 / 接口...' : 'Filter by IP / MAC / vendor / device / interface...'} />
                </div>
                <TableExportMenu filename="ip-locator-arp-table" language={zh ? 'zh' : 'en'} disabled={arpLoading || filteredArpEntries.length === 0} exportData={() => ({ headers: ['IP', 'MAC', 'VLAN', zh ? '厂商' : 'Vendor', zh ? '接口' : 'Interface', zh ? '来源设备' : 'Device', zh ? '采集时间' : 'Collected'], rows: filteredArpEntries.map((e) => [e.ip, formatMacAddress(e.mac), e.vlan || '-', e.vendor || '-', e.interface || '-', e.device || '-', formatRelTime(e.cached_at, zh)]) })} />
                <ActionButton icon={RotateCcw} size="md" onClick={() => void fetchArpTable()} disabled={arpLoading} iconClassName={arpLoading ? 'animate-spin' : undefined}>{zh ? '刷新' : 'Refresh'}</ActionButton>
                <ActionButton icon={arpSweeping ? Loader2 : RefreshCw} variant="primary" size="md" onClick={triggerArpSweep} disabled={arpSweeping || arpLoading} iconClassName={arpSweeping ? 'animate-spin' : undefined}>{zh ? '立即采集' : 'Sweep Now'}</ActionButton>
              </div>
              {arpTable && (
                <div className="flex items-center gap-4 mt-3 text-[11px] text-black/40 flex-wrap">
                  <span>{arpTable.total} {zh ? '条记录' : 'entries'}</span><span>·</span>
                  <span>{zh ? `采集间隔 ${Math.round(arpTable.sweep_interval_seconds / 60)} 分钟` : `Sweep every ${Math.round(arpTable.sweep_interval_seconds / 60)}m`}</span><span>·</span>
                  <span>{zh ? `TTL ${Math.round(arpTable.ttl_seconds / 60)} 分钟` : `TTL ${Math.round(arpTable.ttl_seconds / 60)}m`}</span><span>·</span>
                  <span>{zh ? '更新时间' : 'Updated'}: {fmtTs(arpTable.timestamp)}</span>
                  {(arpTable.out_of_scope_total ?? 0) > 0 && <button type="button" onClick={() => { setShowOutOfScopeArp((v) => !v); setArpPage(1); }} className="text-[#0891b2] hover:underline">{showOutOfScopeArp ? (zh ? `隐藏 ${arpTable.out_of_scope_total} 条未纳入采集设备的历史记录` : `Hide ${arpTable.out_of_scope_total} out-of-scope legacy entries`) : (zh ? `已隐藏 ${arpTable.out_of_scope_total} 条未纳入采集设备的历史记录（点击显示）` : `${arpTable.out_of_scope_total} out-of-scope legacy entries hidden (show)`)}</button>}
                </div>
              )}
              {arpSweepStatus && <div className={`mt-3 rounded-xl border px-3.5 py-2.5 text-xs flex items-start gap-2 ${arpSweepStatus.kind === 'success' ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'border-amber-200 bg-amber-50 text-amber-700'}`}>{arpSweepStatus.kind === 'success' ? <CheckCircle2 size={14} className="mt-0.5" /> : <AlertCircle size={14} className="mt-0.5" />}<span>{arpSweepStatus.message}</span></div>}
            </div>
            <div className="flex min-h-0 flex-1 flex-col gap-2.5 overflow-hidden">
              {isMobile ? (
                <>
                  <div className="min-h-0 flex-1 overflow-y-auto pr-0.5">
                    {arpLoading && filteredArpEntries.length === 0 ? (
                      <div className="flex min-h-[160px] items-center justify-center rounded-xl border border-black/5 bg-white text-xs text-black/50">{zh ? '加载中...' : 'Loading...'}</div>
                    ) : arpError ? (
                      <div role="alert" className="flex min-h-[160px] flex-col items-center justify-center gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 text-center text-xs text-rose-700">
                        <span>{arpError}</span>
                        <button type="button" onClick={() => void fetchArpTable()} className="rounded-lg bg-white px-3 py-1.5 font-semibold text-rose-700">{zh ? '重试' : 'Retry'}</button>
                      </div>
                    ) : filteredArpEntries.length === 0 ? (
                      <div className="flex min-h-[160px] items-center justify-center rounded-xl border border-black/5 bg-white px-4 text-center text-xs text-black/50">{arpFilter ? (zh ? `未找到匹配 "${arpFilter}" 的记录` : `No entries matching "${arpFilter}"`) : (zh ? '暂无 ARP 数据。点击「立即采集」从在线设备获取 ARP 表。' : 'No ARP data. Click "Sweep Now" to collect from online devices.')}</div>
                    ) : (
                      <MobileCardList>
                        {filteredArpEntries.slice((arpPage - 1) * arpPageSize, arpPage * arpPageSize).map((e) => (
                          <MobileCard
                            key={`${e.ip}-${e.mac}-${e.device}`}
                            title={<span className="break-all font-mono text-[#164e63]">{e.ip}</span>}
                            subtitle={<span className="break-all font-mono">{formatMacAddress(e.mac)}</span>}
                            badge={e.vlan ? <span className="rounded bg-cyan-50 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-cyan-700">VLAN {e.vlan}</span> : undefined}
                            onClick={() => { setIp(e.ip); setActiveTab('locate'); }}
                          >
                            <MobileCardField label={zh ? '来源设备' : 'Device'} value={e.device || '-'} />
                            {e.interface && <MobileCardField label={zh ? '接口' : 'Interface'} value={<span className="break-all font-mono">{e.interface}</span>} />}
                            {e.vendor && <MobileCardField label={zh ? '厂商' : 'Vendor'} value={e.vendor} />}
                            <MobileCardField label={zh ? '采集时间' : 'Collected'} value={formatRelTime(e.cached_at, zh)} />
                          </MobileCard>
                        ))}
                      </MobileCardList>
                    )}
                  </div>
                  <div className="shrink-0 rounded-xl border border-black/5 bg-white px-2 py-1.5">
                    <Pagination currentPage={arpPage} totalItems={filteredArpEntries.length} itemsPerPage={arpPageSize} onPageChange={setArpPage} onItemsPerPageChange={(v) => { setArpPage(1); setArpPageSize(v); }} language={language} alwaysVisible />
                  </div>
                </>
              ) : (
                <VirtualDataTable className="min-h-0 flex-1" rows={filteredArpEntries.slice((arpPage - 1) * arpPageSize, arpPage * arpPageSize)} columns={arpColumns} getRowKey={(e) => `${e.ip}-${e.mac}-${e.device}`} loading={arpLoading} error={arpError || null} onRetry={() => void fetchArpTable()} language={language} emptyTitle={arpFilter ? (zh ? `未找到匹配 "${arpFilter}" 的记录` : `No entries matching "${arpFilter}"`) : (zh ? '暂无 ARP 数据。点击「立即采集」从在线设备获取 ARP 表。' : 'No ARP data. Click "Sweep Now" to collect from online devices.')} onRowClick={(e) => { setIp(e.ip); setActiveTab('locate'); }} pagination={{ currentPage: arpPage, totalItems: filteredArpEntries.length, itemsPerPage: arpPageSize, onPageChange: setArpPage, onItemsPerPageChange: (v) => { setArpPage(1); setArpPageSize(v); }, alwaysVisible: true }} />
              )}
            </div>
          </div>
        )}

        {activeTab === 'mac-changes' && (
          <>
            <div className="bg-white rounded-2xl border border-black/5 shadow-sm p-4 sm:p-5">
              <div className="flex items-center gap-3 flex-wrap">
                <div className="relative w-full min-w-0 flex-1 sm:min-w-[200px]">
                  <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-black/30" />
                  <input type="text" value={macFilter} onChange={(e) => { setMacFilter(e.target.value); setMacPage(1); }} placeholder={zh ? '搜索 IP / MAC / 厂商 / 设备...' : 'Search IP / MAC / Vendor / Device...'} className="w-full pl-9 pr-8 py-2.5 text-sm bg-black/[0.02] border border-black/8 rounded-xl outline-none" />
                  {macFilter && <button type="button" onClick={() => { setMacFilter(''); setMacPage(1); }} aria-label={zh ? '清空搜索' : 'Clear search'} className="absolute right-2.5 top-1/2 -translate-y-1/2"><X size={13} /></button>}
                </div>
                <TableExportMenu filename="ip-locator-mac-changes" language={zh ? 'zh' : 'en'} disabled={macChangesLoading || !macChanges?.total} exportData={async () => buildMacChangeExportData(filterMacChangeEntries(await loadAllMacChangesForExport(), macFilter), zh, (v) => formatRelTime(v, zh))} />
                <ActionButton icon={RotateCcw} size="md" onClick={fetchMacChanges} disabled={macChangesLoading} iconClassName={macChangesLoading ? 'animate-spin' : undefined}>{zh ? '刷新' : 'Refresh'}</ActionButton>
              </div>
              {macChanges && <div className="mt-3 text-[11px] text-black/40">{macChanges.total} {zh ? '条变更记录' : 'change records'} · {zh ? '更新时间' : 'Updated'}: {fmtTs(macChanges.timestamp)}</div>}
            </div>
            {isMobile ? (
              <div className="space-y-2.5">
                {macChangesLoading && filteredMacChanges.length === 0 ? (
                  <div className="rounded-xl border border-black/5 bg-white py-10 text-center text-xs text-black/50">{zh ? '加载中...' : 'Loading...'}</div>
                ) : macChangesError ? (
                  <div role="alert" className="flex flex-col items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 py-8 text-center text-xs text-rose-700">
                    <span>{macChangesError}</span>
                    <button type="button" onClick={fetchMacChanges} className="rounded-lg bg-white px-3 py-1.5 font-semibold text-rose-700">{zh ? '重试' : 'Retry'}</button>
                  </div>
                ) : filteredMacChanges.length === 0 ? (
                  <div className="rounded-xl border border-black/5 bg-white px-4 py-10 text-center text-xs text-black/50">{macFilter ? (zh ? `未找到匹配 "${macFilter}" 的记录` : `No entries matching "${macFilter}"`) : (zh ? '暂无 MAC 变更记录。所有 IP-MAC 绑定关系稳定。' : 'No MAC changes detected. All IP-MAC bindings are stable.')}</div>
                ) : (
                  <MobileCardList>
                    {filteredMacChanges.slice((macPage - 1) * macPageSize, macPage * macPageSize).map((e) => (
                      <MobileCard
                        key={String(e.id)}
                        title={<span className="break-all font-mono text-[#164e63]">{e.ip}</span>}
                        subtitle={e.new_device || '-'}
                        onClick={() => { setIp(e.ip); setActiveTab('locate'); }}
                      >
                        <MobileCardField label={zh ? '旧 MAC' : 'Old MAC'} value={<span className="break-all font-mono text-red-500">{e.old_mac}</span>} />
                        <MobileCardField label={zh ? '新 MAC' : 'New MAC'} value={<span className="break-all font-mono text-emerald-600">{e.new_mac}</span>} />
                        {(e.old_vendor || e.new_vendor) && <MobileCardField label={zh ? '厂商变化' : 'Vendor'} value={`${e.old_vendor || '?'} → ${e.new_vendor || '?'}`} />}
                        <MobileCardField label={zh ? '检测时间' : 'Detected'} value={formatRelTime(e.detected_at, zh)} />
                      </MobileCard>
                    ))}
                  </MobileCardList>
                )}
                <div className="rounded-xl border border-black/5 bg-white px-2 py-1.5">
                  <Pagination currentPage={macPage} totalItems={filteredMacChanges.length} itemsPerPage={macPageSize} onPageChange={setMacPage} onItemsPerPageChange={(v) => { setMacPage(1); setMacPageSize(v); }} language={language} alwaysVisible />
                </div>
              </div>
            ) : (
              <VirtualDataTable rows={filteredMacChanges.slice((macPage - 1) * macPageSize, macPage * macPageSize)} columns={macColumns} getRowKey={(e) => String(e.id)} loading={macChangesLoading} error={macChangesError || null} onRetry={fetchMacChanges} language={language} emptyTitle={macFilter ? (zh ? `未找到匹配 "${macFilter}" 的记录` : `No entries matching "${macFilter}"`) : (zh ? '暂无 MAC 变更记录。所有 IP-MAC 绑定关系稳定。' : 'No MAC changes detected. All IP-MAC bindings are stable.')} pagination={{ currentPage: macPage, totalItems: filteredMacChanges.length, itemsPerPage: macPageSize, onPageChange: setMacPage, onItemsPerPageChange: (v) => { setMacPage(1); setMacPageSize(v); }, alwaysVisible: true }} />
            )}
          </>
        )}

        {activeTab === 'nsot' && (
          <>
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-3.5">
              {nsotCards.map((c) => {
                const Icon = c.icon, ts = nsotData[c.key]?.timestamp;
                return (
                  <button key={c.key} type="button" onClick={() => { setNsotSubTab(c.key); setNsotPage(1); setNsotFilter(''); setNsotFilters(EMPTY_NSOT_FILTERS); }} className={`text-left bg-white dark:bg-[#1f2937]/30 rounded-2xl border shadow-sm p-4 transition-all ${nsotSubTab === c.key ? `${c.ring} ring-2` : 'border-black/5 hover:border-black/15'}`}>
                    <div className="flex items-center gap-2.5 mb-2.5"><div className={`w-9 h-9 rounded-xl bg-gradient-to-br ${c.grad} flex items-center justify-center`}><Icon size={17} className="text-white" /></div><div className="text-sm font-semibold text-black/80 dark:text-white/80">{c.title}</div></div>
                    <div className={`text-3xl font-bold mb-1 tabular-nums ${c.numCls}`}>{c.val}</div>
                    <div className="text-[11px] text-black/45 truncate">{c.meta}</div>
                    {ts && <div className="text-[10px] text-black/30 mt-1">{zh ? '更新于' : 'Updated'} {formatRelTime(ts, zh)}</div>}
                  </button>
                );
              })}
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <div className="relative flex-1 max-w-sm"><Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-black/30" /><input type="search" className="w-full pl-9 pr-3 py-2 bg-white rounded-xl border border-black/5 text-sm outline-none focus:ring-2 focus:ring-[#06b6d4]/30" placeholder={zh ? '搜索...' : 'Search...'} value={nsotFilter} onChange={(e) => { setNsotFilter(e.target.value); setNsotPage(1); }} /></div>
              <button type="button" onClick={() => setNsotShowAdvanced(!nsotShowAdvanced)} className={`flex items-center gap-1.5 px-3 py-2 rounded-xl text-sm font-medium border ${nsotShowAdvanced ? 'bg-[#06b6d4]/10 border-[#06b6d4] text-[#0891b2]' : 'bg-white border-black/5 text-black/50'}`}><Filter size={13} />{zh ? '高级搜索' : 'Advanced'}</button>
              <TableExportMenu filename={`ip-locator-${nsotSubTab}`} language={zh ? 'zh' : 'en'} disabled={nsotLoading || nsotFilteredRows.length === 0} exportData={() => ({ headers: nsotSpec.map((c) => c.label), rows: nsotFilteredRows.map((r) => nsotSpec.map((c) => nsotExportValue(r, c.key))) })} />
              <button type="button" onClick={handleNsotSweep} disabled={nsotLoading || nsotSweeping} className="flex items-center gap-1.5 px-4 py-2 bg-[#06b6d4] hover:bg-[#0891b2] text-white rounded-xl text-sm font-medium disabled:opacity-50">{nsotSweeping ? <Loader2 size={13} className="animate-spin" /> : <Play size={13} />}{zh ? '立即同步全网数据' : 'Sync All Data'}</button>
              <button type="button" onClick={() => { setNsotData({ endpoints: null, neighbors: null, bgp_stats: null, bfd_sessions: null }); fetchNsotData(); }} disabled={nsotLoading || nsotSweeping} className="flex items-center gap-1.5 px-4 py-2 bg-[#06b6d4]/10 hover:bg-[#06b6d4]/20 text-[#0891b2] rounded-xl text-sm font-medium disabled:opacity-50"><RotateCcw size={13} className={nsotLoading ? 'animate-spin' : ''} />{zh ? '刷新' : 'Refresh'}</button>
            </div>
            {nsotShowAdvanced && (
              <div className="bg-white rounded-2xl border border-black/5 p-4 space-y-3">
                <div className="flex items-center justify-between pb-2 border-b border-black/5"><span className="flex items-center gap-2 text-xs font-semibold text-black/50"><Filter size={13} className="text-[#06b6d4]" />{zh ? '高级过滤条件' : 'Advanced Filter Options'}</span><button type="button" onClick={() => setNsotFilters(EMPTY_NSOT_FILTERS)} className="flex items-center gap-1 text-[11px] text-rose-500 font-medium"><RotateCcw size={11} />{zh ? '重置条件' : 'Reset Filters'}</button></div>
                <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-3">
                  {nsotFilterDefs[nsotSubTab].map((f) => (
                    <div key={f.k}>
                      <label className="block text-[11px] font-semibold text-black/40 mb-1">{f.lbl}</label>
                      {f.opts ? <select value={nsotFilters[f.k]} onChange={(e) => setNf(f.k, e.target.value)} className="w-full px-3 py-1.5 rounded-lg border border-black/10 text-xs bg-white">{f.opts.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
                        : <input type="text" value={nsotFilters[f.k]} onChange={(e) => setNf(f.k, e.target.value)} placeholder={f.ph} className="w-full px-3 py-1.5 rounded-lg border border-black/10 text-xs bg-white font-mono" />}
                    </div>
                  ))}
                </div>
              </div>
            )}
            {nsotSweepSuccessMsg && <div className="bg-emerald-50 border border-emerald-200 rounded-xl p-3 text-sm text-emerald-600 flex items-center justify-between"><span className="flex items-center gap-2"><CheckCircle2 size={16} />{nsotSweepSuccessMsg}</span><button type="button" onClick={() => setNsotSweepSuccessMsg('')}><X size={14} /></button></div>}
            {isMobile ? (
              <div className="space-y-2.5">
                {nsotLoading && nsotFilteredRows.length === 0 ? (
                  <div className="rounded-xl border border-black/5 bg-white py-10 text-center text-xs text-black/50">{zh ? '加载中...' : 'Loading...'}</div>
                ) : nsotError ? (
                  <div role="alert" className="flex flex-col items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 py-8 text-center text-xs text-rose-700">
                    <span>{nsotError}</span>
                    <button type="button" onClick={fetchNsotData} className="rounded-lg bg-white px-3 py-1.5 font-semibold text-rose-700">{zh ? '重试' : 'Retry'}</button>
                  </div>
                ) : nsotFilteredRows.length === 0 ? (
                  <div className="rounded-xl border border-black/5 bg-white px-4 py-10 text-center text-xs text-black/50">{zh ? '暂无数据' : 'No data yet'}</div>
                ) : (
                  <MobileCardList>
                    {nsotFilteredRows.slice((nsotPage - 1) * nsotPageSize, nsotPage * nsotPageSize).map((row, i) => {
                      const titleKey = nsotSubTab === 'endpoints' ? 'ip' : nsotSubTab === 'neighbors' ? 'neighbor_ip' : nsotSubTab === 'bgp_stats' ? 'vrf_name' : 'peer_ip';
                      const subKey = nsotSubTab === 'endpoints' ? 'mac_display' : 'device_name';
                      return (
                        <MobileCard
                          key={`${nsotSubTab}-${(nsotPage - 1) * nsotPageSize + i}`}
                          title={<span className="break-all font-mono">{row[titleKey] ?? '—'}</span>}
                          subtitle={<span className="break-all">{row[subKey] ?? '—'}</span>}
                        >
                          {nsotSpec.filter((c) => c.key !== titleKey && c.key !== subKey).slice(0, 5).map((c) => (
                            <MobileCardField key={c.key} label={c.label} value={<span className="break-all font-mono">{nsotExportValue(row, c.key)}</span>} />
                          ))}
                        </MobileCard>
                      );
                    })}
                  </MobileCardList>
                )}
                <div className="rounded-xl border border-black/5 bg-white px-2 py-1.5">
                  <Pagination currentPage={nsotPage} totalItems={nsotFilteredRows.length} itemsPerPage={nsotPageSize} onPageChange={setNsotPage} onItemsPerPageChange={(v) => { setNsotPage(1); setNsotPageSize(v); }} language={language} alwaysVisible />
                </div>
              </div>
            ) : (
              <VirtualDataTable key={nsotSubTab} rows={nsotFilteredRows.slice((nsotPage - 1) * nsotPageSize, nsotPage * nsotPageSize)} columns={nsotColumns} getRowKey={(_r, i) => `${nsotSubTab}-${(nsotPage - 1) * nsotPageSize + i}`} loading={nsotLoading} error={nsotError || null} onRetry={fetchNsotData} language={language} emptyTitle={zh ? '暂无数据' : 'No data yet'} emptyDescription={zh ? '点击上方「立即同步全网数据」或等待定时采集任务自动刷新' : 'Click "Sync All Data" above or wait for scheduled sync'} pagination={{ currentPage: nsotPage, totalItems: nsotFilteredRows.length, itemsPerPage: nsotPageSize, onPageChange: setNsotPage, onItemsPerPageChange: (v) => { setNsotPage(1); setNsotPageSize(v); }, alwaysVisible: true }} />
            )}
          </>
        )}

        {activeTab === 'diagnose' && (
          <>
            <div ref={dropdownWrapRef} className="bg-white rounded-2xl border border-black/5 shadow-sm p-5 space-y-4">
              <div className="grid grid-cols-1 sm:grid-cols-5 gap-4">
                {renderCmdbInput('source', zh ? '源 IP 地址' : 'Source IP', diagSourceIp, setDiagSourceIp, 'e.g. 10.1.1.10')}
                {renderCmdbInput('target', zh ? '目标 IP 地址' : 'Target IP', diagTargetIp, setDiagTargetIp, 'e.g. 172.16.1.100')}
                <div><label className="block text-xs font-semibold text-black/50 mb-1.5">{zh ? '协议' : 'Protocol'}</label><select value={diagProtocol} onChange={(e) => setDiagProtocol(e.target.value)} className="w-full px-3.5 py-2.5 rounded-xl border border-black/10 text-sm bg-white"><option value="TCP">TCP</option><option value="UDP">UDP</option><option value="ICMP">ICMP</option></select></div>
                <div><label className="block text-xs font-semibold text-black/50 mb-1.5">{zh ? '目标端口' : 'Target Port'}</label><input type="text" value={diagProtocol === 'ICMP' ? '' : diagPort} onChange={(e) => setDiagPort(e.target.value)} disabled={diagProtocol === 'ICMP'} placeholder={diagProtocol === 'ICMP' ? 'N/A' : '443'} className="w-full px-3.5 py-2.5 rounded-xl border border-black/10 text-sm bg-white font-mono disabled:opacity-50" /></div>
                <div><label className="block text-xs font-semibold text-black/50 mb-1.5">{zh ? 'VRF 路由表 (选填)' : 'VRF Context (Optional)'}</label><input type="text" value={diagVrf} onChange={(e) => setDiagVrf(e.target.value)} placeholder="e.g. VRF-Busi" className="w-full px-3.5 py-2.5 rounded-xl border border-black/10 text-sm bg-white font-mono" /></div>
              </div>
              <div className="flex flex-col items-stretch gap-3 pt-2 sm:flex-row sm:items-center sm:justify-between">
                <div className="text-[11px] text-black/40 flex items-center gap-1.5"><Zap size={12} className="shrink-0 text-[#06b6d4]" /><span>{zh ? '所有结论均来自本次实时采集；未取得的证据会标记为未知并限制置信度。' : 'All conclusions use evidence collected for this run; missing evidence is marked unknown and caps confidence.'}</span></div>
                <button type="button" onClick={doDiagnose} disabled={diagLoading || !diagSourceIp.trim() || !diagTargetIp.trim()} className="min-h-11 w-full sm:w-auto px-6 py-2.5 rounded-xl bg-gradient-to-r from-[#0891b2] to-[#06b6d4] text-white text-sm font-semibold disabled:opacity-40 flex items-center justify-center gap-2 shadow-sm">{diagLoading ? <Loader2 size={15} className="animate-spin" /> : <Play size={15} />}{zh ? '开始诊断' : 'Start Diagnose'}</button>
              </div>
            </div>
            {diagHistory.length > 0 && !diagLoading && (
              <div className="bg-white rounded-2xl border border-black/5 shadow-sm p-5">
                <div className="flex items-center gap-2 mb-3"><Clock size={14} className="text-black/30" /><p className="text-xs font-semibold text-black/40 uppercase tracking-wider">{zh ? '最近路径诊断记录' : 'Recent NPA Diagnostics'}</p><button type="button" onClick={() => { setDiagHistory([]); localStorage.removeItem('nexora_npa_history'); }} className="ml-auto text-[10px] text-black/30 hover:text-black/60 flex items-center gap-1"><RotateCcw size={10} />{zh ? '清空记录' : 'Clear'}</button></div>
                <div className="flex flex-wrap gap-2">
                  {diagHistory.map((h, i) => (
                    <button key={i} type="button" onClick={() => { setDiagSourceIp(h.source_ip); setDiagTargetIp(h.target_ip); setDiagProtocol(h.protocol); setDiagPort(h.port === 'N/A' ? '' : h.port); setDiagVrf(h.vrf || ''); }} className={`inline-flex items-center gap-2 px-3 py-1.5 rounded-lg border text-xs font-mono ${h.conclusion === 'reachable' ? 'border-emerald-200 bg-emerald-50/50 text-emerald-700' : 'border-rose-200 bg-rose-50/50 text-rose-700'}`}>
                      <span className={`w-1.5 h-1.5 rounded-full ${h.conclusion === 'reachable' ? 'bg-emerald-400' : 'bg-rose-400'}`} /><span>{h.source_ip} ➔ {h.target_ip}</span><span className="text-[10px] text-black/35 font-sans">({h.protocol}{h.protocol !== 'ICMP' ? `:${h.port}` : ''})</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
            {diagError && <div className="bg-red-50 border border-red-200 rounded-2xl px-5 py-4 text-xs text-red-600">{diagError}</div>}
            {(diagLoading || diagResult) && (
              <div className="grid grid-cols-1 md:grid-cols-12 gap-5">
                <div className="md:col-span-5 bg-white rounded-2xl border border-black/5 shadow-sm p-5 space-y-4">
                  <h3 className="text-sm font-bold text-[#164e63] flex items-center gap-2"><Activity size={15} className="text-[#0891b2]" />{zh ? '诊断步骤进度' : 'Diagnosis Stepper'}</h3>
                  <div className="relative pl-6 space-y-4">
                    <div className="absolute left-[9px] top-2 bottom-2 w-0.5 bg-black/5" />
                    {(diagResult?.steps?.length ? diagResult.steps : templateSteps).map((step: any, idx: number) => {
                      const real = diagResult?.steps?.[idx];
                      const st = real ? real.status : (diagLoading ? (diagCurrentStep > idx ? 'success' : diagCurrentStep === idx ? 'loading' : 'pending') : 'pending');
                      return (
                        <div key={idx} onClick={() => real && setSelectedStepIdx(selectedStepIdx === idx ? null : idx)} className={`relative pl-2 pr-1.5 py-1.5 rounded-xl select-none ${real ? 'cursor-pointer hover:bg-neutral-50' : ''} ${selectedStepIdx === idx ? 'bg-[#06b6d4]/10 border border-[#06b6d4]/20' : ''}`}>
                          <div className={`absolute -left-[23px] top-2.5 w-4 h-4 rounded-full flex items-center justify-center border z-10 ${st === 'success' ? 'bg-emerald-500 border-emerald-500 text-white' : st === 'failed' ? 'bg-rose-500 border-rose-500 text-white' : st === 'warning' ? 'bg-amber-500 border-amber-500 text-white' : st === 'loading' ? 'bg-[#ecfeff] border-[#0891b2] text-[#0891b2]' : 'bg-white border-black/10'}`}>
                            {st === 'success' ? <Check size={10} strokeWidth={3} /> : st === 'failed' ? <X size={10} strokeWidth={3} /> : st === 'warning' ? <AlertCircle size={10} strokeWidth={3} /> : st === 'loading' ? <Loader2 size={10} className="animate-spin" /> : null}
                          </div>
                          <div className="text-xs font-bold text-black/70">{step.name}</div>
                          <div className="text-[10px] text-black/40 mt-0.5">{real?.message || step.desc}</div>
                        </div>
                      );
                    })}
                  </div>
                </div>
                <div className="md:col-span-7 bg-slate-50/70 rounded-2xl border border-slate-200/80 p-4 flex flex-col min-h-[420px]">
                  <div className="flex items-center justify-between pb-2.5 border-b border-slate-200/80 mb-2.5 text-[10px] font-semibold text-slate-500 uppercase">
                    <span>{selectedStepIdx === null ? (zh ? '实时执行日志' : 'Execution Logs') : `Step P${selectedStepIdx}`}</span>
                    {selectedStepIdx !== null && <button type="button" onClick={() => setSelectedStepIdx(null)} className="text-[#06b6d4] hover:underline">{zh ? '(显示全部)' : '(Show All)'}</button>}
                  </div>
                  <div className="flex-1 overflow-auto space-y-2 font-mono text-xs text-slate-600">
                    {selectedStepIdx !== null && diagResult?.steps?.[selectedStepIdx] ? (
                      <pre className="whitespace-pre-wrap bg-white/80 p-3 rounded-xl border border-slate-200/60 text-[11px]">{diagResult.steps[selectedStepIdx].log || diagResult.steps[selectedStepIdx].message}</pre>
                    ) : diagResult?.steps ? diagResult.steps.map((st: any, i: number) => (
                      <div key={i} className="border-b border-slate-200/40 pb-2">
                        <div className="flex items-center justify-between">
                          <button type="button" onClick={() => setSelectedStepIdx(i)} className={`font-semibold hover:underline ${st.status === 'success' ? 'text-emerald-600' : st.status === 'failed' ? 'text-rose-600' : st.status === 'warning' ? 'text-amber-600' : 'text-slate-500'}`}>[{st.name}]</button>
                          {st.log && <button type="button" onClick={() => setSelectedStepIdx(i)} className="text-[10px] text-[#06b6d4] font-sans">{zh ? '查看原始日志 ➔' : 'View CLI Log ➔'}</button>}
                        </div>
                        <p className="mt-1 text-[11px] text-slate-500 pl-3 border-l border-slate-200">{st.message}</p>
                      </div>
                    )) : diagLoading && diagCurrentStep >= 0 ? <div className="text-[#0891b2] animate-pulse">&gt; {zh ? '正在执行：' : 'Executing: '} {templateSteps[diagCurrentStep]?.name}...</div>
                      : <div className="text-slate-400 italic mt-12 text-center">{zh ? '等待诊断开始...' : 'Waiting for diagnostics...'}</div>}
                  </div>
                </div>
              </div>
            )}
            {diagResult?.hops && (() => {
              const hops: any[] = diagResult.hops || [], lastIsTarget = hops.length > 0 && hops[hops.length - 1].ip === diagResult.target_ip;
              const probeOk = findP8Step(diagResult.steps)?.status === 'success';
              const lanes = [
                { id: 'source', name: zh ? '源主机' : 'Source Host', ip: diagResult.source_ip },
                ...hops.map((h, i) => ({ id: `hop-${i}`, name: i === hops.length - 1 && lastIsTarget ? (zh ? '目标主机' : 'Target Host') : (h.device_name || `Hop ${i + 1}`), ip: h.ip })),
                ...(!lastIsTarget ? [{ id: 'target', name: zh ? '目标主机' : 'Target Host', ip: diagResult.target_ip, ok: diagResult.report?.conclusion === 'reachable' && probeOk }] : []),
              ];
              const events = generateSequenceEvents(diagResult, lanes);
              return (
                <div className="bg-white rounded-2xl border border-black/5 shadow-sm p-6 space-y-5">
                  <div className="flex flex-wrap justify-between items-center border-b border-slate-100 pb-3 gap-2">
                    <h3 className="text-sm font-bold text-[#164e63] flex items-center gap-2"><Network size={15} className="text-[#0891b2]" />{zh ? '可视化链路路径拓扑' : 'Visual Link Path Topology'}</h3>
                    <div className="flex gap-1 bg-slate-100 p-1 rounded-xl text-xs">
                      {(['topology', 'sequence'] as const).map((m) => <button key={m} type="button" onClick={() => setViewMode(m)} className={`px-3 py-1.5 rounded-lg font-semibold ${viewMode === m ? 'bg-white shadow-sm text-[#0891b2]' : 'text-slate-500'}`}>{m === 'topology' ? (zh ? '拓扑视图' : 'Topology View') : (zh ? '时序流向' : 'Sequence Flow')}</button>)}
                    </div>
                  </div>
                  {viewMode === 'topology' ? (
                    <div className="flex flex-col sm:flex-row items-center justify-center gap-2 pt-4 pb-2 overflow-x-auto">
                      <div className="flex flex-col items-center bg-white border border-violet-200 rounded-2xl p-4 w-36 shadow-sm flex-shrink-0"><div className="w-10 h-10 rounded-full bg-violet-100 flex items-center justify-center mb-2"><Monitor className="text-violet-500" size={18} /></div><span className="text-xs font-bold text-[#164e63]">{zh ? '源主机' : 'Source Host'}</span><span className="text-[10px] text-black/35 font-mono mt-0.5">{diagResult.source_ip}</span></div>
                      {hops.map((hop, idx) => (
                        <React.Fragment key={idx}>
                          <ArrowRight size={18} className={hop.status === 'blocked' ? 'text-rose-400' : hop.status === 'timeout' ? 'text-neutral-300' : 'text-emerald-400'} />
                          {hop.is_ecmp ? (
                            <div className="flex flex-col gap-3 flex-shrink-0">
                              {(hop.paths || []).map((sub: any, sIdx: number) => <button key={sIdx} type="button" onClick={() => { setActiveHopIdx(idx); setActiveSubHopIdx(sIdx); }} className={`relative flex flex-col items-center bg-white border rounded-2xl p-3 w-36 shadow-sm ${sub.status === 'blocked' ? 'border-rose-400' : 'border-[#06b6d4]/25'}`}><span className="text-[11px] font-bold truncate w-full">{sub.device_name}</span><span className="text-[9px] text-black/35 font-mono">{sub.ip}</span></button>)}
                            </div>
                          ) : (
                            <button type="button" onClick={() => { setActiveHopIdx(activeHopIdx === idx ? null : idx); setActiveSubHopIdx(0); }} className={`relative flex flex-col items-center bg-white border rounded-2xl p-4 w-36 shadow-sm flex-shrink-0 hover:shadow-md ${hop.status === 'blocked' ? 'border-rose-400 ring-2 ring-rose-500/20' : hop.status === 'timeout' ? 'border-neutral-200 opacity-60' : 'border-[#06b6d4]/20'}`}>
                              <div className={`w-10 h-10 rounded-full flex items-center justify-center mb-2 ${hop.status === 'blocked' ? 'bg-rose-100 text-rose-500' : 'bg-cyan-50 text-[#0891b2]'}`}>{hop.status === 'blocked' || hop.device_type === 'firewall' ? <ShieldAlert size={18} /> : <Server size={18} />}</div>
                              <span className="text-xs font-bold truncate w-full text-center" title={hop.device_name}>{hop.device_name}</span>
                              <span className="text-[10px] text-black/35 font-mono mt-0.5">{hop.ip}</span>
                              <span className="text-[8px] text-black/40 font-mono mt-1 truncate w-full">in {hop.ingress_interface || '?'} · out {hop.egress_interface || '?'}</span>
                              {findDeviceByIp(hop.ip) && <Eye size={10} className="absolute top-2 right-2 text-black/25" />}
                            </button>
                          )}
                        </React.Fragment>
                      ))}
                      {diagResult.report?.conclusion === 'reachable' && (
                        <>
                          <ArrowRight size={18} className="text-emerald-400" />
                          <div className="flex flex-col items-center bg-white border border-emerald-200 rounded-2xl p-4 w-36 shadow-sm flex-shrink-0"><div className="w-10 h-10 rounded-full bg-emerald-100 flex items-center justify-center mb-2"><Globe className="text-emerald-500" size={18} /></div><span className="text-xs font-bold text-[#164e63]">{zh ? '目标主机' : 'Target Host'}</span><span className="text-[10px] text-black/35 font-mono mt-0.5">{diagResult.target_ip}</span></div>
                        </>
                      )}
                    </div>
                  ) : (
                    <div className="overflow-x-auto">
                      <div style={{ minWidth: lanes.length * 145, gridTemplateColumns: `repeat(${lanes.length}, minmax(135px, 1fr))` }} className="grid relative">
                        {lanes.map((l) => <div key={l.id} className="flex flex-col items-center pb-6 px-2"><div className="flex flex-col items-center bg-slate-50 border rounded-xl p-2.5 w-full text-center"><span className="text-[11px] font-bold truncate max-w-full">{l.name}</span><span className="text-[9px] text-black/40 font-mono">{l.ip}</span></div></div>)}
                        <div className="col-span-full space-y-2 pb-4">
                          {events.map((ev) => (
                            <div key={ev.id} className="relative h-11 flex items-center">
                              <div className={`absolute h-7 border-b-2 flex items-center justify-center text-[10px] font-semibold ${ev.status === 'blocked' || ev.status === 'refused' ? 'border-rose-400 text-rose-600' : ev.status === 'timeout' ? 'border-dashed border-neutral-300 text-neutral-400' : ev.type === 'response' ? 'border-cyan-400 text-cyan-700' : 'border-emerald-400 text-emerald-700'}`} style={{ left: `${(Math.min(ev.startCol, ev.endCol) + 0.5) * (100 / lanes.length)}%`, width: `${Math.abs(ev.startCol - ev.endCol) * (100 / lanes.length)}%` }}>
                                <span className="bg-white px-1.5 rounded border text-[9px]">{ev.direction === 'forward' ? '→ ' : '← '}{ev.label}</span>
                              </div>
                            </div>
                          ))}
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              );
            })()}
            {diagResult?.return_path && (
              <div className="bg-white rounded-2xl border border-black/5 shadow-sm p-5 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div><h3 className="text-sm font-bold text-[#164e63]">{zh ? '回程路径实时验证' : 'Return Path Validation'}</h3><p className="text-[11px] text-black/45 mt-1">{diagResult.return_path.reason}</p></div>
                  <span className={`text-[10px] px-2.5 py-1 rounded-full border font-bold ${diagResult.return_path.status === 'collected' ? 'bg-emerald-50 text-emerald-700 border-emerald-200' : 'bg-amber-50 text-amber-700 border-amber-200'}`}>{diagResult.return_path.status === 'collected' ? (zh ? '已实时采集' : 'Live collected') : (zh ? '未知 / 未完成' : 'Unknown / incomplete')}</span>
                </div>
                {diagResult.return_path.hops?.length ? (
                  <div className="grid gap-2 md:grid-cols-3">{diagResult.return_path.hops.map((h: any, i: number) => <div key={i} className="rounded-xl border border-black/5 px-3 py-2 text-xs"><div className="font-semibold">{i + 1}. {h.device_name || h.ip}</div><div className="font-mono text-[10px] text-neutral-500 mt-1">{h.ip} · in {h.ingress_interface || '?'} · out {h.egress_interface || '?'}</div></div>)}</div>
                ) : <div className="rounded-xl bg-amber-50/70 px-3 py-2 text-xs text-amber-800">{zh ? '当前没有可验证的回程跳点；这不是“回程正常”，而是证据未知。' : 'No return hops could be verified; this is unknown, not healthy.'}</div>}
              </div>
            )}
            {diagResult?.report && (
              <div id="npa-report-card" className="bg-white border border-neutral-200 rounded-2xl overflow-hidden shadow-lg">
                <div className="px-6 py-5 border-b border-neutral-100 bg-neutral-50/50 flex flex-wrap items-center justify-between gap-4">
                  <div className="flex items-center gap-3">
                    <div className={`w-10 h-10 rounded-full flex items-center justify-center text-white ${diagResult.report.conclusion === 'interrupted' ? 'bg-rose-500' : 'bg-emerald-500'}`}><FileText size={18} /></div>
                    <div><h3 className="text-base font-bold text-neutral-800">{zh ? 'Smart NPA 智能故障分析报告' : 'Smart NPA Path Diagnostics Report'}</h3><p className="text-xs text-neutral-400">{fmtTs(diagResult.timestamp)}{diagResult.diagnosis_run_id && ` · Run ${diagResult.diagnosis_run_id}`}</p></div>
                  </div>
                  <div className="flex items-center gap-2 flex-wrap">
                    <ActionButton icon={Download} variant="accent" onClick={() => exportToMarkdown(diagResult)}>{zh ? '导出 Markdown' : 'Export MD'}</ActionButton>
                    <ActionButton icon={FileText} variant="default" onClick={() => window.print()}>{zh ? '打印 / 导出 PDF' : 'Print / PDF'}</ActionButton>
                    {diagResult.report.confidence && <span className="text-xs font-bold text-violet-600 bg-violet-50 border border-violet-100 px-3 py-1.5 rounded-full">{zh ? '置信度' : 'Confidence'}: {diagResult.report.confidence}</span>}
                    <span className={`text-xs px-3 py-1.5 rounded-full font-bold uppercase border ${diagResult.report.conclusion === 'interrupted' ? 'bg-rose-100 text-rose-600 border-rose-200' : 'bg-emerald-100 text-emerald-600 border-emerald-200'}`}>
                      {diagResult.report.diagnostic_status === 'evidence_conflict' ? (zh ? '证据冲突' : 'Evidence Conflict') : diagResult.report.diagnostic_status === 'incomplete_evidence' ? (zh ? '证据不完整' : 'Incomplete Evidence') : diagResult.report.conclusion === 'interrupted' ? (zh ? '检测到阻断' : 'Blocked') : (zh ? '路径可达' : 'Reachable')}
                    </span>
                  </div>
                </div>
                <div className="p-6 space-y-5">
                  <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
                    <div className="lg:col-span-5 bg-neutral-50/50 rounded-2xl p-5 border border-neutral-100 space-y-3">
                      <h4 className="text-xs font-bold text-neutral-800 uppercase">{zh ? 'AI 诊断验证清单' : 'AI Diagnostic Checklist'}</h4>
                      {(diagResult.steps || []).map((s: any, i: number) => (
                        <div key={i} className="flex items-start gap-2 text-xs">
                          {s.status === 'success' ? <CheckCircle2 size={14} className="text-emerald-500 mt-0.5" /> : s.status === 'failed' ? <XCircle size={14} className="text-rose-500 mt-0.5" /> : s.status === 'warning' ? <AlertCircle size={14} className="text-amber-500 mt-0.5" /> : <Minus size={14} className="text-neutral-400 mt-0.5" />}
                          <div><div className="font-semibold text-neutral-700">{s.name}</div>{s.message && <div className="text-[10px] text-neutral-500 font-mono">{s.message}</div>}</div>
                        </div>
                      ))}
                      {diagResult.report.evidence?.length > 0 && (
                        <div className="pt-3 border-t border-neutral-200/50 space-y-1.5">
                          <span className="text-[10px] font-bold text-neutral-400 uppercase block">{zh ? '关键根因证据' : 'Key Evidences'}</span>
                          {diagResult.report.evidence.map((ev: string, i: number) => <div key={i} className="flex items-start gap-2 bg-rose-50/60 border border-rose-100 rounded-lg p-2 text-xs text-rose-700"><ShieldAlert size={13} className="mt-0.5 shrink-0" /><span>{ev}</span></div>)}
                        </div>
                      )}
                    </div>
                    <div className="lg:col-span-7 space-y-3">
                      {[
                        [zh ? '诊断结论' : 'Diagnostic Conclusion', diagResult.report.conclusion === 'interrupted' ? (zh ? `路径中断于设备：${diagResult.report.interrupted_at}` : `Path blocked at device: ${diagResult.report.interrupted_at}`) : (zh ? '全路径网络连通性正常' : 'End-to-end connectivity is normal')],
                        [zh ? '根因分析' : 'Root Cause Analysis', diagResult.report.reason],
                        [zh ? '业务影响范围' : 'Business Impact', diagResult.report.impact],
                        [zh ? '优化与修复建议' : 'Actionable Suggestion', diagResult.report.suggestion],
                      ].map(([title, content]) => <div key={title} className="bg-white border border-neutral-200 rounded-xl p-4 space-y-1"><span className="text-[10px] font-bold text-neutral-400 uppercase">{title}</span><p className="text-xs text-neutral-700 leading-relaxed whitespace-pre-wrap">{content || '—'}</p></div>)}
                    </div>
                  </div>
                  {diagResult.report.repair_commands && (
                    <div className="bg-neutral-900 rounded-xl p-5 space-y-3">
                      <div className="flex items-center justify-between">
                        <span className="text-[10px] text-neutral-400 font-mono">{zh ? `建议配置修复指令 (${diagResult.report.interrupted_at})` : `Recommended CLI Fixes (${diagResult.report.interrupted_at})`}</span>
                        <ActionButton icon={copiedCmd ? Check : Copy} variant={copiedCmd ? 'success' : 'accent'} onClick={() => { if (!navigator.clipboard?.writeText) return; void navigator.clipboard.writeText(diagResult.report.repair_commands).then(() => { if (!mountedRef.current) return; setCopiedCmd(true); if (copyTimerRef.current) clearTimeout(copyTimerRef.current); copyTimerRef.current = setTimeout(() => { copyTimerRef.current = null; if (mountedRef.current) setCopiedCmd(false); }, 2000); }).catch(() => {}); }}>{copiedCmd ? (zh ? '已复制' : 'Copied!') : (zh ? '复制代码' : 'Copy Code')}</ActionButton>
                      </div>
                      <pre className="text-xs text-neutral-300 font-mono overflow-x-auto whitespace-pre max-h-60">{diagResult.report.repair_commands}</pre>
                    </div>
                  )}
                </div>
              </div>
            )}
          </>
        )}
      </div>
      <CrudModal open={Boolean(currentModalHop)} onClose={() => setActiveHopIdx(null)} title={currentModalHop?.device_name || (zh ? '跳点设备详情' : 'Hop Device Details')} description={currentModalHop?.ip} size="sm" language={language} hideSubmit cancelLabel={zh ? '关闭' : 'Close'}>
        {currentModalHop && (
          <div className="space-y-4">
            {activeHop?.is_ecmp && <div className="flex flex-wrap gap-2">{(activeHop.paths || []).map((p: any, i: number) => <button key={i} type="button" onClick={() => setActiveSubHopIdx(i)} className={`text-xs font-semibold px-2.5 py-1 rounded-lg ${activeSubHopIdx === i ? 'bg-[#0891b2] text-white' : 'bg-gray-100 text-gray-600'}`}>{p.device_name || `Path ${i + 1}`}</button>)}</div>}
            {modalCmdbDevice ? (
              <div className="space-y-3">
                <div className="grid grid-cols-2 gap-3 text-xs">
                  <div className="bg-neutral-50 border border-black/5 rounded-xl px-3 py-2"><div className="text-[10px] text-black/40">{zh ? '设备型号' : 'Model'}</div><div className="font-mono font-semibold mt-0.5 truncate">{modalCmdbDevice.model || '—'}</div></div>
                  <div className="bg-neutral-50 border border-black/5 rounded-xl px-3 py-2"><div className="text-[10px] text-black/40">{zh ? '系统平台' : 'Platform'}</div><div className="font-mono font-semibold mt-0.5 truncate">{modalCmdbDevice.platform || '—'}</div></div>
                </div>
                {[{ icon: Cpu, label: 'CPU', value: modalCmdbDevice.cpu_usage, cls: 'from-[#0891b2] to-[#06b6d4]' }, { icon: MemoryStick, label: zh ? '内存' : 'MEM', value: modalCmdbDevice.memory_usage, cls: 'from-violet-400 to-violet-500' }].map(({ icon: Icon, label, value, cls }) => (
                  <div key={label}><div className="flex justify-between text-xs"><span className="flex items-center gap-1 text-black/50"><Icon size={12} />{label}</span><span className="font-mono font-bold">{value ?? '—'}%</span></div><div className="h-2 rounded-full bg-neutral-100 mt-1 overflow-hidden"><div className={`h-full rounded-full bg-gradient-to-r ${cls}`} style={{ width: `${value ?? 0}%` }} /></div></div>
                ))}
                <div className="flex items-center gap-2 text-xs pt-2 border-t border-black/5">
                  <span className={`w-2.5 h-2.5 rounded-full ${modalCmdbDevice.status === 'online' ? 'bg-emerald-500' : 'bg-rose-500'}`} />
                  <span>{modalCmdbDevice.status === 'online' ? (zh ? '设备在线 (Online)' : 'Online') : (zh ? '设备离线 (Offline)' : 'Offline')}</span>
                  {modalCmdbDevice.vendor && <span className="ml-auto font-mono text-[10px] uppercase text-black/40">{modalCmdbDevice.vendor}</span>}
                </div>
              </div>
            ) : <div className="text-center py-4 text-xs text-black/40">{zh ? '该 IP 设备未在 CMDB 资产中注册' : 'Device not found in CMDB'}</div>}
            <div className="flex gap-3 pt-2">
              <a href={modalIsSrv ? `/monitor/servers?q=${encodeURIComponent(currentModalHop.ip || activeHop?.ip || '')}` : `/assets/network-devices?q=${encodeURIComponent(currentModalHop.ip || activeHop?.ip || '')}`} className="flex-1 flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl bg-[#06b6d4]/10 text-[#0891b2] text-xs font-semibold"><Activity size={13} />{zh ? '监控中心' : 'Monitor'}<ExternalLink size={10} /></a>
              <a href={`/access/workspace?q=${encodeURIComponent(currentModalHop.ip || activeHop?.ip || '')}`} className="flex-1 flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl bg-violet-50 text-violet-600 text-xs font-semibold"><Cable size={13} />{zh ? '登录排障' : 'SSH'}<ExternalLink size={10} /></a>
            </div>
          </div>
        )}
      </CrudModal>
    </div>
  );
};

export default IPLocatorPage;
