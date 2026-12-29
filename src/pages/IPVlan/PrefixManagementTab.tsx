import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { Network, Plus, Trash2, Search, Pencil, TableProperties, GitBranch, Info, RefreshCw, Check, AlertTriangle, ChevronDown, ChevronRight, MoreHorizontal } from 'lucide-react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { Link, useNavigate } from 'react-router-dom';
import PageHero from '../../components/PageHero';
import Pagination from '../../components/Pagination';
import { ActionButton, ActionIconGroup } from '../../components/ui/ActionIconButton';
import { CrudModal } from '../../components/ui/CrudModal';
import { TableActionCell, TableActionHeader } from '../../components/ui/TableActionColumn';
import { TableExportMenu } from '../../components/ui/TableExportMenu';
import { MobileCard, MobileCardField, MobileCardList } from '../../components/ui/MobileCardList';
import { useIsMobile } from '../../hooks/useIsMobile';
import { authHeaders } from '../../api/http';
import { cachedIpamFetchJson, invalidateIpamReferenceCache } from './ipamReferenceCache';
import { useEscapeClose } from '../../hooks/useEscapeClose';
import { DEFAULT_TENANT_ID } from '../../types/cmdb';
import { isValidIPv4, isValidIPv6, ipInSubnet, toNum } from './helpers';
import { buildVisibleIpamExportData, fetchAllIpamExportItems } from './ipamExport';
import IPPoolTab from './IPPoolTab';
import InterfaceImportReview, { type InterfaceImportRequest } from './InterfaceImportReview';
import {
  buildGatewayCandidateQuery, getAutomaticGatewayBinding, getGatewayScopePendingMessage, isValidGatewayCandidatePrefix,
  type GatewayBindingSource, type GatewayCandidateEndpoint, type GatewayCandidateResponse,
} from './prefixGatewayBinding';
import { areAllVisiblePrefixIdsSelected, toggleVisiblePrefixSelection } from './prefixManagementSelection';
import {
  canUsePrefixTreeView, buildPrefixClassificationSummaryQuery, buildPrefixListQuery, togglePrefixClassificationFilter,
  type PrefixClassificationCategory, type PrefixClassificationFilter,
} from './prefixClassificationFilters';

interface Prefix {
  id: string; revision: number; prefix: string; network: string; prefix_len: number;
  vrf_id: string | null; vrf_name: string | null; address_space_id?: string | null;
  address_space_name?: string | null; address_space_kind?: 'global' | 'vrf' | null;
  scope_status?: 'resolved' | 'scope_pending' | string;
  vlan_id: number | null; vlan_pk?: string | null; vlan_name: string | null; site_id: string | null; site_name: string | null; site_code: string | null;
  tenant_id: string | null; tenant_name: string | null; status: string; name: string; gateway: string; description: string;
  total_ips: number; used_ips: number; registered_ips?: number; reserved_ips?: number; allocatable_free_ips?: number;
  effective_used_ips?: number; effective_utilization?: number; container_child_ips?: number; container_utilization?: number;
  active_ips: number; active_arp_ips?: number; active_interface_ips?: number; utilization: number;
  network_type: string; classification_status?: string; classification_confidence?: number; manual_override?: number;
  suggested_network_type?: string; suggestion_reason?: 'device_management_ip' | 'loopback_interface' | 'point_to_point_mask' | string;
  mixed_network?: number; conflict_status?: string; cross_site_reuse?: boolean | number; address_roles_json?: string;
  last_seen_at?: string; is_active?: number; gateway_device_id: string | null; gateway_device_name: string | null;
  gateway_interface_id: string | null; traceable: number; created_at?: string; updated_at?: string; children?: Prefix[];
}
interface AddressSpace { id: string; name: string; kind: 'global' | 'vrf'; vrf_id: string | null; vrf_name: string | null; security_tenant_id: string; status: string; revision: number; }
type AddressSpaceBlocker = string | { message?: string; code?: string; network?: string; duplicate_count?: number; sites?: string[] };
interface ImpactCounts { ip_addresses?: number; pools?: number; pools_to_map?: number; vips?: number; leases?: number; conflicting_active_addresses?: number; }
interface AddressSpaceResolutionPreview { expected_updated_at: string; source_space?: AddressSpace; target_space?: AddressSpace; impact?: ImpactCounts; blockers?: AddressSpaceBlocker[]; can_confirm: boolean; }
interface AddressSpaceBatchResolutionItem { prefix_id: string; prefix: string; site_name?: string; current_address_space_id?: string | null; current_vrf_id?: string | null; expected_updated_at: string; expected_revision: number; impact?: ImpactCounts; blockers?: AddressSpaceBlocker[]; can_confirm: boolean; }
interface AddressSpaceBatchResolutionPreview { address_space_id: string; target_space?: AddressSpace; expected_target_revision?: number | null; selected_count: number; can_confirm: boolean; items: AddressSpaceBatchResolutionItem[]; totals?: ImpactCounts; blockers?: Array<{ prefix_id?: string; prefix?: string; message?: string; code?: string }>; }
interface PendingCreateRequest { fingerprint: string; key: string; }
interface PrefixManagementTabProps { language: string; t: (key: string) => string; currentUserRole?: string; }
interface InterfacePrefixCandidate {
  candidate_id: string; prefix: string; tenant_id: string; site_id: string | null; vrf_id: string | null;
  address_space_id?: string | null; status: 'existing' | 'to_create' | 'scope_pending';
  vrf_scope_pending?: boolean; observed_vrf_keys?: string[]; scope_review_reason?: string;
  interface_count: number; ip_count: number;
  interfaces: Array<{ interface_id: string | null; source_ref?: string; device_id: string; device_name: string; device_ip?: string; interface_name: string; address: string; context_type?: string; local_context_key?: string }>;
}
type InterfaceCandidateFilter = 'to_create' | 'existing' | 'scope_pending' | 'all';
interface InterfaceCandidateSummary { candidate_count: number; existing_count: number; to_create_count: number; interface_count: number; vrf_pending_count: number; skipped_count: number; }
interface InterfaceCandidatePage { page: number; page_size: number; filtered_count: number; total_pages: number; }
interface PrefixClassificationSummary { total: number; auto_count: number; manual_count: number; unclassified_count: number; mixed_count: number; conflict_count: number; reuse_count?: number; address_space_pending_count?: number; pending_duplicate_group_count?: number; pending_duplicate_record_count?: number; stale_count: number; }
interface DeletePreview { prefix_id: string; prefix: string; active_ip_count: number; released_ip_count: number; pool_count: number; vip_count: number; lease_count: number; child_prefix_count: number; can_delete: boolean; can_force_delete_active_ips?: boolean; hard_blockers?: string[]; blockers: string[]; }
interface BatchDeletePreview {
  selected_count: number;
  can_delete: boolean;
  can_force_delete_active_ips: boolean;
  has_hard_blockers: boolean;
  totals: { active_ip_count: number; released_ip_count: number; pool_count: number; vip_count: number; lease_count: number; child_prefix_count: number };
  items: DeletePreview[];
}

const DEFAULT_NEW_PREFIX_NETWORK_TYPE = 'unclassified';
const NETWORK_TYPES: Record<string, { label: string; labelZh: string; color: string }> = {
  management: { label: 'Management', labelZh: '管理网', color: 'bg-amber-50 text-amber-600 border-amber-500/10' },
  server: { label: 'Server', labelZh: '服务器网', color: 'bg-blue-50 text-blue-600 border-blue-500/10' },
  user: { label: 'User Access', labelZh: '办公/用户网', color: 'bg-violet-50 text-violet-600 border-violet-500/10' },
  user_access: { label: 'User Access', labelZh: '办公/用户网', color: 'bg-violet-50 text-violet-600 border-violet-500/10' },
  network_service: { label: 'Network Service', labelZh: '网络服务', color: 'bg-cyan-50 text-cyan-600 border-cyan-500/10' },
  unclassified: { label: 'Unclassified', labelZh: '用途未确定', color: 'bg-slate-50 text-slate-600 border-slate-500/10' },
  wireless: { label: 'Wireless', labelZh: '无线网', color: 'bg-sky-50 text-sky-600 border-sky-500/10' },
  voice: { label: 'Voice', labelZh: '语音网', color: 'bg-fuchsia-50 text-fuchsia-600 border-fuchsia-500/10' },
  dmz: { label: 'DMZ', labelZh: 'DMZ隔离', color: 'bg-orange-50 text-orange-600 border-orange-500/10' },
  transit: { label: 'Transit', labelZh: '设备互联', color: 'bg-teal-50 text-teal-600 border-teal-500/10' },
  loopback: { label: 'Loopback', labelZh: 'Loopback', color: 'bg-gray-50 text-gray-600 border-gray-500/10' },
  wan: { label: 'WAN', labelZh: 'WAN骨干', color: 'bg-rose-50 text-rose-600 border-rose-500/10' },
  vpn: { label: 'VPN', labelZh: 'VPN', color: 'bg-purple-50 text-purple-600 border-purple-500/10' },
  storage: { label: 'Storage', labelZh: '存储网', color: 'bg-indigo-50 text-indigo-600 border-indigo-500/10' },
  vip: { label: 'VIP', labelZh: 'VIP业务', color: 'bg-pink-50 text-pink-600 border-pink-500/10' },
  p2p: { label: 'Point-to-Point', labelZh: '点对点', color: 'bg-cyan-50 text-cyan-600 border-cyan-500/10' },
  container: { label: 'Container/K8s', labelZh: '容器网', color: 'bg-emerald-50 text-emerald-600 border-emerald-500/10' },
};
const BLOCKER_LABELS_ZH: Record<string, string> = {
  duplicate_active_ip: '目标地址空间中已存在一个或多个相同的活跃 IP 地址。',
  duplicate_active_ip_in_batch: '所选网段之间存在重复的活跃 IP 地址。',
  duplicate_prefix_cidr: '目标地址空间中已存在相同的 CIDR 网段。',
  duplicate_prefix_cidr_in_batch: '本批次包含多个相同 CIDR 的网段，请先处理重复记录。',
  invalid_prefix: '网段 CIDR 无效。',
  pool_range_invalid: '地址池范围无效或超出所属网段。',
  pool_range_overlap: '地址池范围与目标地址空间内的其他地址池重叠。',
  pool_range_overlap_in_batch: '本批次中多个地址池范围重叠。',
  pool_scope_inconsistent: '地址池与所属网段的地址空间不一致。',
  pool_tenant_mismatch: '地址池与所属网段的安全租户不一致。',
  prefix_already_mapped: '该网段已归属地址空间；此批量操作只处理待归属网段。',
  prefix_tenant_unknown: '网段的安全租户未确认。',
  target_pool_range_invalid: '目标地址空间中存在无效的地址池范围。',
  target_pool_scope_inconsistent: '目标地址空间中存在归属不一致的地址池。',
  target_pool_tenant_mismatch: '目标地址空间中存在租户不一致的地址池。',
  target_space_inactive: '目标地址空间未启用。',
  target_space_unavailable: '目标地址空间不存在或不属于该网段的安全租户。',
  vrf_mismatch: '目标地址空间与网段当前 VRF 不一致。',
};
const GENERIC_GLOBAL_NAMES = new Set(['global', 'global address space', '全局', '全局地址空间']);
const EMPTY_FORM = {
  prefix: '', name: '', vrf_id: '', address_space_id: '', vlan_id: '', site_id: '',
  status: 'active', gateway: '', description: '', network_type: DEFAULT_NEW_PREFIX_NETWORK_TYPE,
  gateway_device_id: '', gateway_interface_id: '', traceable: 1,
};

const getPendingRequestKey = (pendingRef: { current: PendingCreateRequest | null }, payload: unknown): string => {
  const fingerprint = JSON.stringify(payload);
  if (!pendingRef.current || pendingRef.current.fingerprint !== fingerprint) {
    pendingRef.current = { fingerprint, key: globalThis.crypto?.randomUUID?.() || `ipam-${Date.now()}-${Math.random().toString(36).slice(2)}` };
  }
  return pendingRef.current.key;
};

const findPrefixInTree = (items: Prefix[], id: string): Prefix | undefined => {
  for (const item of items) {
    if (item.id === id) return item;
    const child = item.children ? findPrefixInTree(item.children, id) : undefined;
    if (child) return child;
  }
  return undefined;
};

const interfaceCandidateVrfKeys = (c: InterfacePrefixCandidate): string[] => [
  ...new Set([c.vrf_id || '', ...(c.observed_vrf_keys ?? c.interfaces.filter((i) => i.context_type === 'vrf').map((i) => i.local_context_key?.trim() || ''))].filter(Boolean)),
];

const prefixNetworkOwnership = (prefix: Prefix, zh: boolean): { label: string; detail?: string; unconfirmed: boolean } => {
  if (prefix.scope_status === 'scope_pending' || !prefix.address_space_id) return { label: zh ? '网络归属未确认' : 'Network ownership unconfirmed', unconfirmed: true };
  const spaceName = prefix.address_space_name?.trim() || '';
  if (prefix.address_space_kind === 'global') return { label: zh ? '全局（无 VRF）' : 'Global (no VRF)', detail: spaceName && !GENERIC_GLOBAL_NAMES.has(spaceName.toLowerCase()) ? spaceName : undefined, unconfirmed: false };
  if (prefix.address_space_kind === 'vrf') {
    const vrfName = prefix.vrf_name?.trim() || prefix.vrf_id?.trim() || '';
    const label = vrfName ? `VRF ${vrfName}` : spaceName || 'VRF';
    return { label, detail: spaceName && spaceName !== label && spaceName !== vrfName ? spaceName : undefined, unconfirmed: false };
  }
  return { label: spaceName || prefix.address_space_id, unconfirmed: false };
};

const prefixAddressSpaceLabel = (prefix: Prefix, zh: boolean) => { const o = prefixNetworkOwnership(prefix, zh); return [o.label, o.detail].filter(Boolean).join(' · '); };

const extractVlanIdFromInterfaceName = (name?: string | null): number | null => {
  const raw = String(name || '').trim();
  if (!raw) return null;
  const svi = raw.match(/^(?:vlan-?interface|vlanif|vlan|vl)[\s\-_]*(\d+)$/i);
  if (svi) return Number(svi[1]);
  const sub = raw.match(/\.(\d+)$/);
  return sub ? Number(sub[1]) : null;
};

const addressSpaceOptionLabel = (space: AddressSpace, zh: boolean): string => {
  if (space.kind === 'vrf') {
    const vrfName = space.vrf_name || space.vrf_id || space.name;
    return `${zh ? 'VRF：' : 'VRF: '}${vrfName}${space.name && space.name !== vrfName ? ` · ${space.name}` : ''}`;
  }
  return `${zh ? '全局（无 VRF）' : 'Global (no VRF)'}${space.name && !GENERIC_GLOBAL_NAMES.has(space.name.toLowerCase()) ? ` · ${space.name}` : ''}`;
};

const addressSpaceBlockerLabel = (blocker: AddressSpaceBlocker, zh: boolean): string => {
  if (typeof blocker === 'string') return blocker;
  const message = blocker.message || blocker.code || (zh ? '存在未解决冲突' : 'An unresolved conflict exists');
  if (!zh) return message;
  if (blocker.code === 'duplicate_prefix_cidr_in_batch' && blocker.network) {
    return `本批次选中的 ${Number(blocker.duplicate_count || 2)} 条记录使用了相同 CIDR：${blocker.network}。${blocker.sites?.length ? `涉及站点：${blocker.sites.join('、')}。` : ''}同一地址空间不能重复登记。请核实：若是重复记录，取消多余项或先整理数据；若为不同路由域的合法复用，请分开映射到各自的地址空间。`;
  }
  return BLOCKER_LABELS_ZH[blocker.code || ''] || message;
};

const parseAddressRoles = (value: string | undefined): Array<{ address_role?: string }> => {
  if (!value) return [];
  try { const parsed = JSON.parse(value); return Array.isArray(parsed) ? parsed.filter((i) => i && typeof i === 'object') : []; } catch { return []; }
};

const prefixStatusLabel = (status: string, zh: boolean): string => {
  const map: Record<string, [string, string]> = { container: ['容器', 'Container'], active: ['使用中', 'Active'], reserved: ['已保留', 'Reserved'], deprecated: ['已弃用', 'Deprecated'] };
  return map[status] ? map[status][zh ? 0 : 1] : status;
};

const gatewayCandidateEndpointLabel = (ep: GatewayCandidateEndpoint, zh: boolean) =>
  [ep.device_name || ep.device_id || (zh ? '未知设备' : 'Unknown device'), ep.interface_name, ep.address || ep.ip_address].filter(Boolean).join(' · ');

const gatewayCandidateStatusMessage = (res: GatewayCandidateResponse, source: GatewayBindingSource, zh: boolean): string => {
  const m = source === 'manual';
  const pick = (zhM: string, zhA: string, enM: string, enA: string) => (zh ? (m ? zhM : zhA) : (m ? enM : enA));
  if (res.status === 'matched') {
    const ep = res.selected ? gatewayCandidateEndpointLabel(res.selected, zh) : '';
    return pick(`发现唯一候选 ${ep}；已保留当前人工设备选择。`, `已按唯一证据自动关联：${ep || '设备'}`, `Unique candidate found${ep ? `: ${ep}` : ''}; the manual device selection is preserved.`, `Automatically bound from unique evidence: ${ep || 'device'}`);
  }
  if (res.status === 'needs_site') return zh ? '请先选择物理站点，再匹配网关候选。' : 'Choose a physical site to match gateway candidates.';
  if (res.status === 'scope_pending') return getGatewayScopePendingMessage(source, zh);
  if (res.status === 'ambiguous') return pick('多个接口与网关 IP 完全匹配，无法唯一选择；已保留人工设备选择。', '多个接口与网关 IP 完全匹配，无法唯一选择；当前未自动关联。', 'Multiple interfaces exactly match this gateway IP; the manual device selection is preserved.', 'Multiple interfaces exactly match this gateway IP; no automatic binding was selected.');
  if (res.status === 'no_unique_gateway') return pick('发现多个接口端点，没有唯一网关证据；已保留人工设备选择。', '发现多个接口端点，没有唯一网关证据；当前未绑定网关。', 'Multiple interface endpoints have no unique gateway evidence; the manual device selection is preserved.', 'Multiple interface endpoints have no unique gateway evidence; no gateway is bound.');
  if (res.endpoints.length > 0 && res.endpoints.some((e) => e.scope_status !== 'resolved')) return pick('发现接口候选，但它们的 VRF / 全局归属尚未映射到当前地址空间；已保留人工设备选择。', '发现接口候选，但它们的 VRF / 全局归属尚未映射到当前地址空间，因此不能自动关联。可先维护设备路由上下文，或在下方手动选择候选设备。', 'Interface candidates exist, but their VRF / Global scope is not mapped to this address space; the manual device choice is preserved.', 'Interface candidates exist, but their VRF / Global scope is not mapped to this address space, so they cannot be auto-bound. Map the device routing context or choose a candidate below.');
  if (res.gateway_ip) return pick('没有接口与填写的网关 IP 匹配；已保留人工设备选择。', '没有接口与填写的网关 IP 匹配，当前未关联设备。', 'No interface matches the entered gateway IP; the manual device selection is preserved.', 'No interface matches the entered gateway IP; no device is bound.');
  if (res.endpoints.length > 1) return pick(`找到 ${res.endpoints.length} 个接口候选；已保留人工设备选择。`, `找到 ${res.endpoints.length} 个接口候选，无法确定哪一个是网关；请填写网关 IP 或手动选择设备。`, `${res.endpoints.length} interface candidates were found; the manual device choice is preserved.`, `${res.endpoints.length} interface candidates were found; the gateway is ambiguous. Enter its IP or choose a device manually.`);
  if (res.endpoints.length === 1) return pick('找到唯一接口候选；已保留人工设备选择。', '找到一个接口候选，但它没有确认属于当前地址空间；当前未自动关联。', 'A unique interface candidate was found; the manual device choice is preserved.', 'One interface candidate was found, but it is not confirmed in this address space; it was not auto-bound.');
  return pick('当前网段没有接口候选；已保留人工设备选择。', '当前网段没有接口候选；请填写网关 IP 或手动选择设备。', 'No interface candidate was found in this prefix; the manual device choice is preserved.', 'No interface candidate was found in this prefix; enter a gateway IP or choose a device manually.');
};

const ipFromNum = (n: number) => [(n >>> 24) & 0xff, (n >>> 16) & 0xff, (n >>> 8) & 0xff, n & 0xff].join('.');

const computeUsableIpDetails = (prefix: string, gateway: string, excludeNetBroadcast: boolean, excludeGateway: boolean, zh: boolean) => {
  const cidr = prefix.trim();
  if (!cidr || !cidr.includes('/')) return null;
  const [rawIp, rawMask] = cidr.split('/');
  const ipStr = rawIp.trim(), mask = parseInt((rawMask || '').trim(), 10);
  if (Number.isNaN(mask)) return null;
  const gatewayIp = gateway.trim(), hasGateway = gatewayIp !== '';
  if (!ipStr.includes(':')) {
    if (mask < 0 || mask > 32 || !isValidIPv4(ipStr)) return null;
    const maskBin = mask === 0 ? 0 : (0xffffffff << (32 - mask)) >>> 0;
    const netNum = (toNum(ipStr) & maskBin) >>> 0, broadNum = (netNum | ~maskBin) >>> 0;
    const total = Math.pow(2, 32 - mask), hasNetBroadcast = mask <= 30;
    const gatewayValidAndInSubnet = hasGateway && isValidIPv4(gatewayIp) && ((toNum(gatewayIp) & maskBin) === netNum);
    const usable = Math.max(0, total - (hasNetBroadcast && excludeNetBroadcast ? 2 : 0) - (gatewayValidAndInSubnet && excludeGateway ? 1 : 0));
    const first = hasNetBroadcast && excludeNetBroadcast ? netNum + 1 : netNum;
    const last = hasNetBroadcast && excludeNetBroadcast ? broadNum - 1 : broadNum;
    const usableRangeStr = usable === 0 ? (zh ? '无可用地址' : 'No usable addresses') : usable === 1 ? ipFromNum(first)
      : `${ipFromNum(first)} ~ ${ipFromNum(last)}${gatewayValidAndInSubnet && excludeGateway ? (zh ? ` (排除 ${gatewayIp})` : ` (excluding ${gatewayIp})`) : ''}`;
    return { total, usable, networkIp: ipFromNum(netNum), broadcastIp: ipFromNum(broadNum), hasNetBroadcast, hasGateway, gatewayValidAndInSubnet, gatewayIp, usableRangeStr, isV6: false };
  }
  if (mask < 0 || mask > 128 || !isValidIPv6(ipStr)) return null;
  const isMassive = 128 - mask >= 60, total = isMassive ? -1 : Math.pow(2, 128 - mask);
  const hasNetBroadcast = mask <= 126, gatewayValidAndInSubnet = hasGateway && isValidIPv6(gatewayIp) && ipInSubnet(gatewayIp, ipStr, mask);
  const usable = isMassive ? -1 : Math.max(0, total - (hasNetBroadcast && excludeNetBroadcast ? 1 : 0) - (gatewayValidAndInSubnet && excludeGateway ? 1 : 0));
  return {
    total, usable, networkIp: ipStr, broadcastIp: 'N/A', hasNetBroadcast, hasGateway, gatewayValidAndInSubnet, gatewayIp,
    usableRangeStr: isMassive ? (zh ? '海量可用 IP (极多)' : 'Massive usable capacity') : (zh ? `共可分配 ${usable.toLocaleString()} 个 IP` : `${usable.toLocaleString()} usable IPs`),
    isV6: true,
  };
};

const httpErrMsg = (status: number, zh: boolean, permZh: string, permEn: string, fallback: string) =>
  status === 401 ? (zh ? '登录已过期，请重新登录后重试。' : 'Your session has expired. Sign in and retry.') : status === 403 ? (zh ? permZh : permEn) : fallback;

const formatDeleteBlockerZh = (raw: string): string => {
  const mActive = raw.match(/has (\d+) active formal IP/i);
  if (mActive) return `存在 ${mActive[1]} 个活跃正式 IP 地址`;
  const mPool = raw.match(/has (\d+) IP pool/i);
  if (mPool) return `存在 ${mPool[1]} 个地址池 (IP Pool)`;
  const mVip = raw.match(/has (\d+) assigned VIP/i);
  if (mVip) return `存在 ${mVip[1]} 条 VIP 虚地址记录`;
  const mLease = raw.match(/has (\d+) Pool-linked DHCP lease/i);
  if (mLease) return `存在 ${mLease[1]} 条关联 DHCP 租约`;
  return raw;
};

const formatDeleteErrorMsg = (status: number, detail: string, zh: boolean): string => {
  if (status === 401) return zh ? '登录已过期，请重新登录后重试。' : 'Your session has expired. Sign in and retry.';
  if (status === 403) return zh ? '当前账号没有删除所选网段的权限。' : 'You do not have permission to delete the selected prefix(es).';
  const low = detail.toLowerCase();
  if (zh) {
    if (low.includes('active formal ip')) return '所选网段下仍有活跃正式 IP 地址。如需连同活跃 IP 一并删除，请勾选上方“同时清理活跃正式 IP 并删除”选项后再提交。';
    if (low.includes('ip pools')) return '所选网段仍关联地址池（IP Pool），请先删除地址池后再删除网段。';
    if (low.includes('vip record')) return '所选网段仍关联 VIP 虚地址记录，请先迁移或删除 VIP 后再删除网段。';
    if (low.includes('dhcp lease')) return '所选网段仍关联 DHCP 租约，请先清理租约后再删除网段。';
    if (low.includes('revision is stale')) return '网段数据已被更新（版本过期），请关闭弹窗刷新列表后重试。';
    if (low.includes('not found')) return '所选网段中有记录已被删除或不存在，请刷新列表后重试。';
    return detail || `删除失败 (HTTP ${status})`;
  }
  return detail || `Delete failed (HTTP ${status})`;
};

function PrefixNetworkOwnershipCell({ prefix, zh, onQuickResolve }: { prefix: Prefix; zh: boolean; onQuickResolve?: () => void }) {
  const o = prefixNetworkOwnership(prefix, zh);
  if (o.unconfirmed && onQuickResolve) {
    return (
      <button
        type="button"
        onClick={onQuickResolve}
        title={zh ? '点击确认该网段的网络归属' : 'Click to confirm network ownership'}
        className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-left text-amber-700 underline decoration-amber-400/80 underline-offset-2 transition-colors hover:bg-amber-50 hover:text-amber-900"
      >
        <span>{o.label}</span>
      </button>
    );
  }
  return (
    <span className={`block ${o.unconfirmed ? 'text-amber-700' : 'text-gray-700'}`}>
      <span>{o.label}</span>
      {o.detail && <span className="mt-0.5 block text-[10px] font-normal text-gray-500">{o.detail}</span>}
    </span>
  );
}

function ImpactStatsGrid({ impact, zh }: { impact?: ImpactCounts; zh: boolean }) {
  const items: Array<[string, number | undefined]> = [
    [zh ? '登记 IP' : 'Registered IPs', impact?.ip_addresses], [zh ? '地址池' : 'Pools', impact?.pools],
    ['VIP', impact?.vips], [zh ? 'DHCP 租约' : 'DHCP leases', impact?.leases],
  ];
  return (
    <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
      {items.map(([label, value]) => (
        <div key={label} className="rounded-lg border border-white bg-white p-2">
          <div className="text-[10px] text-gray-500">{label}</div>
          <div className="mt-0.5 text-sm font-bold tabular-nums text-gray-800">{Number(value || 0).toLocaleString()}</div>
        </div>
      ))}
    </div>
  );
}

interface PrefixRowActionsProps {
  prefix: Prefix; zh: boolean; canWrite: boolean;
  onEdit: () => void; onResolveOwnership: () => void; onMoveOwnership: () => void; onManagePools: () => void; onDelete: () => void;
}

function PrefixRowActions({ prefix, zh, canWrite, onEdit, onResolveOwnership, onMoveOwnership, onManagePools, onDelete }: PrefixRowActionsProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const menuId = React.useId();
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const hasConfirmedOwnership = Boolean(prefix.address_space_id) && prefix.scope_status !== 'scope_pending';
  const closeMenu = useCallback(() => { setMenuOpen(false); triggerRef.current?.focus(); }, []);
  useEscapeClose(menuOpen, closeMenu);
  useEffect(() => {
    if (!menuOpen) return;
    const onDown = (e: PointerEvent) => { if (e.target instanceof Node && !rootRef.current?.contains(e.target)) setMenuOpen(false); };
    document.addEventListener('pointerdown', onDown);
    return () => document.removeEventListener('pointerdown', onDown);
  }, [menuOpen]);
  useEffect(() => { if (menuOpen) menuRef.current?.querySelector<HTMLElement>('a[href], button')?.focus(); }, [menuOpen]);
  const runAction = (fn: () => void) => { setMenuOpen(false); fn(); };
  const menuButtons = [
    ...(canWrite ? [
      { label: zh ? '编辑网段（用途、网关等）' : 'Edit prefix (purpose, gateway, etc.)', onClick: onEdit, cls: 'text-gray-700 hover:bg-gray-50 focus-visible:ring-cyan-500' },
      { label: hasConfirmedOwnership ? (zh ? '迁移网络归属' : 'Move network ownership') : (zh ? '确认网络归属' : 'Confirm network ownership'), onClick: hasConfirmedOwnership ? onMoveOwnership : onResolveOwnership, cls: 'text-gray-700 hover:bg-gray-50 focus-visible:ring-cyan-500' },
    ] : []),
    { label: zh ? '管理地址池' : 'Manage address pools', onClick: onManagePools, cls: 'text-gray-700 hover:bg-gray-50 focus-visible:ring-cyan-500' },
    ...(canWrite ? [{ label: zh ? '删除' : 'Delete', onClick: onDelete, cls: 'text-rose-700 hover:bg-rose-50 focus-visible:ring-rose-500' }] : []),
  ];
  return (
    <div ref={rootRef} className="relative inline-flex items-center gap-1 whitespace-nowrap text-[11px]">
      <Link to={`/ipam/ips?prefix_id=${encodeURIComponent(prefix.id)}&view=all`} className="inline-flex items-center rounded-lg border border-cyan-200 bg-cyan-50/70 px-2 py-1.5 font-semibold text-cyan-800 hover:bg-cyan-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-500" title={zh ? `查看 ${prefix.prefix} 下的 IP` : `View IPs in ${prefix.prefix}`}>{zh ? '查看 IP' : 'IPs'}</Link>
      {canWrite && (
        <button type="button" onClick={onEdit} className="inline-flex items-center rounded-lg border border-gray-200 bg-white px-2 py-1.5 font-semibold text-gray-700 hover:border-cyan-200 hover:bg-cyan-50 hover:text-cyan-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-500" title={zh ? `编辑 ${prefix.prefix}` : `Edit ${prefix.prefix}`}>{zh ? '编辑' : 'Edit'}</button>
      )}
      <button ref={triggerRef} type="button" aria-haspopup="true" aria-expanded={menuOpen} aria-controls={menuId} aria-label={zh ? `管理 ${prefix.prefix}` : `Manage ${prefix.prefix}`} onClick={() => setMenuOpen((c) => !c)} onKeyDown={(e) => { if (e.key === 'ArrowDown' && !menuOpen) { e.preventDefault(); setMenuOpen(true); } }} className="inline-flex items-center gap-1 rounded-lg border border-gray-200 bg-white px-2 py-1.5 font-bold text-gray-600 hover:border-cyan-200 hover:bg-cyan-50 hover:text-cyan-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-500">
        <span>{zh ? '更多' : 'More'}</span><MoreHorizontal size={14} aria-hidden="true" />
      </button>
      {menuOpen && (
        <div ref={menuRef} id={menuId} className="absolute right-0 top-full z-40 mt-1 min-w-40 rounded-lg border border-gray-200 bg-white p-1 text-left shadow-lg">
          <Link to={`/ipam/ips?prefix_id=${encodeURIComponent(prefix.id)}&view=registered`} onClick={() => setMenuOpen(false)} className="block w-full rounded-md px-3 py-2 text-left text-[11px] font-semibold text-cyan-800 hover:bg-cyan-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-500">{zh ? '管理 IP' : 'Manage IPs'}</Link>
          {menuButtons.map((btn) => (
            <button key={btn.label} type="button" onClick={() => runAction(btn.onClick)} className={`block w-full rounded-md px-3 py-2 text-left text-[11px] font-semibold focus-visible:outline-none focus-visible:ring-2 ${btn.cls}`}>{btn.label}</button>
          ))}
        </div>
      )}
    </div>
  );
}

const PrefixManagementTab: React.FC<PrefixManagementTabProps> = ({ language, t, currentUserRole }) => {
  const treeTableRef = useRef<HTMLTableElement>(null);
  const tableScrollContainerRef = useRef<HTMLDivElement>(null);
  const prefixTableRef = useRef<HTMLTableElement>(null);
  const hasLoadedPrefixDataRef = useRef(false);
  const loadAbortRef = useRef<AbortController | null>(null);
  const loadRequestIdRef = useRef(0);
  const treeAbortRef = useRef<AbortController | null>(null);
  const modalLookupAbortRef = useRef<AbortController | null>(null);
  const parentPrefixesAbortRef = useRef<AbortController | null>(null);
  const vlanAutoResolvedForPrefixRef = useRef<string>('');
  const interfaceCandidateAbortRef = useRef<AbortController | null>(null);
  const selectedInterfaceCandidatesRef = useRef<Set<string>>(new Set());
  const pendingCreateRequest = useRef<PendingCreateRequest | null>(null);
  const pendingInterfaceGeneration = useRef<PendingCreateRequest | null>(null);
  const interfaceCandidateRequestId = useRef(0);
  const gatewayBindingSourceRef = useRef<GatewayBindingSource>('none');
  const gatewayCandidateRequestId = useRef(0);
  const navigate = useNavigate();
  const isMobile = useIsMobile();
  const zh = language === 'zh';
  const normalizedRole = (currentUserRole || '').trim().toLowerCase();
  const canWrite = !currentUserRole || normalizedRole === 'administrator' || normalizedRole === 'admin' || normalizedRole === 'operator';
  const [prefixes, setPrefixes] = useState<Prefix[]>([]);
  const [parentPrefixes, setParentPrefixes] = useState<Prefix[]>([]);
  const [treeData, setTreeData] = useState<Prefix[]>([]);
  const [treeLoading, setTreeLoading] = useState(false);
  const [treeError, setTreeError] = useState('');
  const [treeRetryNonce, setTreeRetryNonce] = useState(0);
  const [classificationSummary, setClassificationSummary] = useState<PrefixClassificationSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [viewMode, setViewMode] = useState<'table' | 'tree'>('table');
  const [familyFilter, setFamilyFilter] = useState<'all' | 'ipv4' | 'ipv6'>('all');
  const [siteFilter, setSiteFilter] = useState('all');
  const [statusFilter, setStatusFilter] = useState('all');
  const [classificationFilter, setClassificationFilter] = useState<PrefixClassificationFilter>('all');
  const [classificationMethodOpen, setClassificationMethodOpen] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [selectedRevisions, setSelectedRevisions] = useState<Record<string, number>>({});
  const [collapsedSites, setCollapsedSites] = useState<Record<string, boolean>>({});
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [totalPrefixes, setTotalPrefixes] = useState(0);
  const [sites, setSites] = useState<any[]>([]);
  const [addressSpaces, setAddressSpaces] = useState<AddressSpace[]>([]);
  const [addressSpacesLoading, setAddressSpacesLoading] = useState(false);
  const [addressSpacesError, setAddressSpacesError] = useState('');
  const [globalSpaceName, setGlobalSpaceName] = useState('');
  const [globalSpaceCreating, setGlobalSpaceCreating] = useState(false);
  const [vlans, setVlans] = useState<any[]>([]);
  const [devices, setDevices] = useState<any[]>([]);
  const [showAddEdit, setShowAddEdit] = useState(false);
  const [editingPrefix, setEditingPrefix] = useState<Prefix | null>(null);
  const [form, setForm] = useState(EMPTY_FORM);
  const [errorMsg, setErrorMsg] = useState('');
  const [isSaving, setIsSaving] = useState(false);
  const [gatewayDeviceSearch, setGatewayDeviceSearch] = useState('');
  const [parentSubnetId, setParentSubnetId] = useState('');
  const [desiredPrefixLen, setDesiredPrefixLen] = useState(24);
  const [showSubnetRecommendation, setShowSubnetRecommendation] = useState(false);
  const [showIpPlanningHelper, setShowIpPlanningHelper] = useState(false);
  const [excludeNetBroadcast, setExcludeNetBroadcast] = useState(true);
  const [excludeGateway, setExcludeGateway] = useState(true);
  const [gatewayCandidates, setGatewayCandidates] = useState<GatewayCandidateResponse | null>(null);
  const [gatewayCandidatesLoading, setGatewayCandidatesLoading] = useState(false);
  const [gatewayCandidatesError, setGatewayCandidatesError] = useState('');
  const [showDeleteConfirm, setShowDeleteConfirm] = useState<string | null>(null);
  const [deletePreview, setDeletePreview] = useState<DeletePreview | null>(null);
  const [deletePreviewLoading, setDeletePreviewLoading] = useState(false);
  const [deletePreviewError, setDeletePreviewError] = useState('');
  const [singleDeleting, setSingleDeleting] = useState(false);
  const [singleDeleteProgress, setSingleDeleteProgress] = useState(0);
  const [singleDeleteStage, setSingleDeleteStage] = useState('');
  const [singleDeleteError, setSingleDeleteError] = useState('');
  const [singleForceDeleteActiveIps, setSingleForceDeleteActiveIps] = useState(false);
  const [showBatchDeleteConfirm, setShowBatchDeleteConfirm] = useState(false);
  const [batchDeletePreview, setBatchDeletePreview] = useState<BatchDeletePreview | null>(null);
  const [batchDeletePreviewLoading, setBatchDeletePreviewLoading] = useState(false);
  const [batchDeletePreviewError, setBatchDeletePreviewError] = useState('');
  const [batchDeleting, setBatchDeleting] = useState(false);
  const [batchDeleteProgress, setBatchDeleteProgress] = useState(0);
  const [batchDeleteStage, setBatchDeleteStage] = useState('');
  const [batchDeleteError, setBatchDeleteError] = useState('');
  const [batchDeleteResult, setBatchDeleteResult] = useState('');
  const [batchForceDeleteActiveIps, setBatchForceDeleteActiveIps] = useState(false);
  const [poolManagerPrefix, setPoolManagerPrefix] = useState<Prefix | null>(null);
  const [showBatchNetworkTypeModal, setShowBatchNetworkTypeModal] = useState(false);
  const [batchNetworkType, setBatchNetworkType] = useState('server');
  const [batchNetworkTypeError, setBatchNetworkTypeError] = useState('');
  const [batchNetworkTypeUpdating, setBatchNetworkTypeUpdating] = useState(false);
  const [batchNetworkTypeResult, setBatchNetworkTypeResult] = useState('');
  const [showBatchAddressSpaceModal, setShowBatchAddressSpaceModal] = useState(false);
  const [batchAddressSpaceTargetId, setBatchAddressSpaceTargetId] = useState('');
  const [batchAddressSpacePreview, setBatchAddressSpacePreview] = useState<AddressSpaceBatchResolutionPreview | null>(null);
  const [batchAddressSpaceLoading, setBatchAddressSpaceLoading] = useState(false);
  const [batchAddressSpaceSaving, setBatchAddressSpaceSaving] = useState(false);
  const [batchAddressSpaceConfirmed, setBatchAddressSpaceConfirmed] = useState(false);
  const [batchAddressSpaceError, setBatchAddressSpaceError] = useState('');
  const [batchAddressSpaceResult, setBatchAddressSpaceResult] = useState('');
  const [scopeResolutionPrefix, setScopeResolutionPrefix] = useState<Prefix | null>(null);
  const [scopeResolutionMode, setScopeResolutionMode] = useState<'resolve' | 'move'>('resolve');
  const [scopeResolutionSpaceId, setScopeResolutionSpaceId] = useState('');
  const [scopeResolutionPreview, setScopeResolutionPreview] = useState<AddressSpaceResolutionPreview | null>(null);
  const [scopeResolutionLoading, setScopeResolutionLoading] = useState(false);
  const [scopeResolutionSaving, setScopeResolutionSaving] = useState(false);
  const [scopeResolutionConfirmed, setScopeResolutionConfirmed] = useState(false);
  const [scopeResolutionError, setScopeResolutionError] = useState('');
  const [showInterfaceGeneration, setShowInterfaceGeneration] = useState(false);
  const [interfaceImportReviewRequest, setInterfaceImportReviewRequest] = useState<InterfaceImportRequest | null>(null);
  const [interfaceCandidates, setInterfaceCandidates] = useState<InterfacePrefixCandidate[]>([]);
  const [selectedInterfaceCandidates, setSelectedInterfaceCandidates] = useState<Set<string>>(new Set());
  const [selectedInterfaceCandidateSnapshots, setSelectedInterfaceCandidateSnapshots] = useState<Record<string, InterfacePrefixCandidate>>({});
  const [selectedInterfaceSpaces, setSelectedInterfaceSpaces] = useState<Record<string, string>>({});
  const [bulkInterfaceSpaceId, setBulkInterfaceSpaceId] = useState('');
  const [bulkGlobalInterfaceSpaceId, setBulkGlobalInterfaceSpaceId] = useState('');
  const [interfaceSkipped, setInterfaceSkipped] = useState<Array<{ device_name: string; interface_name: string; address: string; reason: string }>>([]);
  const [interfaceCandidateSummary, setInterfaceCandidateSummary] = useState<InterfaceCandidateSummary>({ candidate_count: 0, existing_count: 0, to_create_count: 0, interface_count: 0, vrf_pending_count: 0, skipped_count: 0 });
  const [interfaceCandidatePage, setInterfaceCandidatePage] = useState<InterfaceCandidatePage>({ page: 1, page_size: 25, filtered_count: 0, total_pages: 0 });
  const [interfaceCandidateFilter, setInterfaceCandidateFilter] = useState<InterfaceCandidateFilter>('all');
  const [interfaceCandidateSearchInput, setInterfaceCandidateSearchInput] = useState('');
  const [interfaceCandidateSearch, setInterfaceCandidateSearch] = useState('');
  const [interfaceGenerationLoading, setInterfaceGenerationLoading] = useState(false);
  const [interfaceCandidatesLoading, setInterfaceCandidatesLoading] = useState(false);
  const [interfaceGenerationError, setInterfaceGenerationError] = useState('');
  const [interfaceGenerationScopeError, setInterfaceGenerationScopeError] = useState('');
  const [interfaceGenerationResult, setInterfaceGenerationResult] = useState('');
  const [showSkippedDetails, setShowSkippedDetails] = useState(false);
  const [showGenerateAllPendingConfirm, setShowGenerateAllPendingConfirm] = useState(false);
  const [confirmApplySuggestions, setConfirmApplySuggestions] = useState(false);
  const [applyingSuggestions, setApplyingSuggestions] = useState(false);
  const [suggestionApplyError, setSuggestionApplyError] = useState('');
  const findVrfAddressSpace = useCallback(
    (vrfId: string | null | undefined) => addressSpaces.find((s) => s.kind === 'vrf' && s.vrf_id === vrfId && s.status === 'active'),
    [addressSpaces],
  );
  const interfaceCandidateAddressSpaceId = useCallback(
    (c: InterfacePrefixCandidate) => selectedInterfaceSpaces[c.candidate_id] || c.address_space_id || findVrfAddressSpace(c.vrf_id)?.id || '',
    [selectedInterfaceSpaces, findVrfAddressSpace],
  );
  const interfaceCandidateHasResolvedSpace = useCallback(
    (c: InterfacePrefixCandidate) => Boolean(selectedInterfaceSpaces[c.candidate_id] || c.address_space_id || (!c.vrf_scope_pending && c.vrf_id && findVrfAddressSpace(c.vrf_id))),
    [selectedInterfaceSpaces, findVrfAddressSpace],
  );
  const interfaceCandidateNeedsManualSpace = useCallback(
    (c: InterfacePrefixCandidate) => Boolean(c.vrf_scope_pending || (!c.vrf_id && !c.address_space_id)),
    [],
  );
  const interfaceCandidateAllowsSpace = useCallback((c: InterfacePrefixCandidate, s: AddressSpace) => {
    const vrfKeys = interfaceCandidateVrfKeys(c);
    return s.status === 'active' && (!c.tenant_id || s.security_tenant_id === c.tenant_id) && (vrfKeys.length === 0 || (s.kind === 'vrf' && vrfKeys.every((k) => k === s.vrf_id)));
  }, []);
  const interfaceCandidateSpaceOptions = useCallback(
    (c: InterfacePrefixCandidate) => addressSpaces.filter((s) => interfaceCandidateAllowsSpace(c, s)),
    [addressSpaces, interfaceCandidateAllowsSpace],
  );
  const selectedInterfaceCandidateItems = useMemo(
    () => Array.from(selectedInterfaceCandidates)
      .map((id) => selectedInterfaceCandidateSnapshots[id] || interfaceCandidates.find((c) => c.candidate_id === id))
      .filter((c): c is InterfacePrefixCandidate => Boolean(c)),
    [selectedInterfaceCandidates, selectedInterfaceCandidateSnapshots, interfaceCandidates],
  );
  const selectedInterfacePendingScopeCandidates = useMemo(
    () => selectedInterfaceCandidateItems.filter((c) => Boolean(c.vrf_scope_pending) && !interfaceCandidateHasResolvedSpace(c)),
    [selectedInterfaceCandidateItems, interfaceCandidateHasResolvedSpace],
  );
  const selectedInterfaceUnscopedCandidates = useMemo(
    () => selectedInterfacePendingScopeCandidates.filter((c) => interfaceCandidateVrfKeys(c).length === 0),
    [selectedInterfacePendingScopeCandidates],
  );
  const selectedInterfaceCommonVrfSpaces = useMemo(
    () => addressSpaces.filter((s) => s.status === 'active' && s.kind === 'vrf' && selectedInterfacePendingScopeCandidates.length > 0 && selectedInterfacePendingScopeCandidates.every((c) => interfaceCandidateAllowsSpace(c, s))),
    [addressSpaces, selectedInterfacePendingScopeCandidates, interfaceCandidateAllowsSpace],
  );
  const activeGlobalInterfaceSpaces = useMemo(
    () => addressSpaces.filter((s) => s.status === 'active' && s.kind === 'global'),
    [addressSpaces],
  );
  const activeAddressSpaces = useMemo(
    () => addressSpaces.filter((i) => i.status === 'active'),
    [addressSpaces],
  );
  const selectedInterfaceCommonGlobalSpaces = useMemo(
    () => activeGlobalInterfaceSpaces.filter((s) => selectedInterfaceUnscopedCandidates.length > 0 && selectedInterfaceUnscopedCandidates.every((c) => !c.tenant_id || c.tenant_id === s.security_tenant_id)),
    [activeGlobalInterfaceSpaces, selectedInterfaceUnscopedCandidates],
  );
  const selectedInterfaceCandidatesMissingSpace = useMemo(
    () => selectedInterfaceCandidateItems.filter((c) => !interfaceCandidateHasResolvedSpace(c) && Boolean(c.vrf_scope_pending || !c.vrf_id)),
    [selectedInterfaceCandidateItems, interfaceCandidateHasResolvedSpace],
  );
  const selectedInterfaceCandidateMetadataMissing = selectedInterfaceCandidates.size - selectedInterfaceCandidateItems.length;
  const selectedInterfaceHasMissingSpace = selectedInterfaceCandidatesMissingSpace.length > 0 || selectedInterfaceCandidateMetadataMissing > 0;
  const selectedInterfaceMissingSpaceLabels = selectedInterfaceCandidatesMissingSpace.map((c) => c.prefix);
  const selectedInterfaceMissingSpaceMessage = selectedInterfaceHasMissingSpace
    ? (zh
      ? `已选候选中有 ${selectedInterfaceCandidatesMissingSpace.length + selectedInterfaceCandidateMetadataMissing} 项尚未确认地址空间${selectedInterfaceMissingSpaceLabels.length > 0 ? `：${selectedInterfaceMissingSpaceLabels.slice(0, 3).join('、')}${selectedInterfaceMissingSpaceLabels.length > 3 ? '…' : ''}` : ''}。请先批量或逐项选择地址空间，再生成。`
      : `${selectedInterfaceCandidatesMissingSpace.length + selectedInterfaceCandidateMetadataMissing} selected candidates still need an address space${selectedInterfaceMissingSpaceLabels.length > 0 ? `: ${selectedInterfaceMissingSpaceLabels.slice(0, 3).join(', ')}${selectedInterfaceMissingSpaceLabels.length > 3 ? '…' : ''}` : ''}. Choose a space for each candidate before generating.`)
    : '';
  const gatewayCandidateDevices = useMemo(
    () => Array.from(new Map((gatewayCandidates?.endpoints || []).filter((ep) => ep.device_id).map((ep) => [ep.device_id as string, ep])).values()),
    [gatewayCandidates],
  );
  const sitesById = useMemo(() => new Map(sites.map((s: any) => [s.id, s])), [sites]);
  const filteredDevices = useMemo(() => {
    const q = gatewayDeviceSearch.trim().toLowerCase();
    return devices.filter((d: any) => !q || String(d.id) === form.gateway_device_id || String(d.hostname || '').toLowerCase().includes(q) || String(d.ip_address || '').toLowerCase().includes(q));
  }, [devices, gatewayDeviceSearch, form.gateway_device_id]);
  const sortedScopedVlans = useMemo(() => {
    const activeSiteId = form.site_id || devices.find((d: any) => String(d.id) === form.gateway_device_id)?.site_id || '';
    const scoped = activeSiteId ? vlans.filter((v) => !v.site_id || v.site_id === activeSiteId || v.id === form.vlan_id) : vlans;
    const seen = new Set<string>();
    return [...scoped].sort((a, b) => Number(a.vlan_id || 0) - Number(b.vlan_id || 0)).filter((i) => {
      if (i.id === form.vlan_id) return true;
      const k = `${i.vlan_id}|${i.name || ''}|${i.site_id || ''}`;
      if (seen.has(k)) return false;
      seen.add(k);
      return true;
    }).map((i) => ({ item: i, activeSiteId, site: sitesById.get(i.site_id) }));
  }, [vlans, devices, sitesById, form.site_id, form.gateway_device_id, form.vlan_id]);
  const canUseTreeView = canUsePrefixTreeView({ q: search, site: siteFilter, status: statusFilter, classification: classificationFilter });
  const usableIpDetails = useMemo(() => computeUsableIpDetails(form.prefix, form.gateway, excludeNetBroadcast, excludeGateway, zh), [form.prefix, form.gateway, excludeNetBroadcast, excludeGateway, zh]);
  const fetchLookups = useCallback(async () => {
    const headers = authHeaders();
    setAddressSpacesLoading(true); setAddressSpacesError('');
    try {
      const [sitesRes, spacesRes] = await Promise.all([
        cachedIpamFetchJson('/api/cmdb/sites', { headers }),
        cachedIpamFetchJson('/api/ipam/address-spaces', { headers }),
      ]);
      const unwrap = (j: any) => (Array.isArray(j) ? j : (j?.data ?? j?.items ?? []));
      if (sitesRes.ok) setSites(unwrap(sitesRes.data));
      if (spacesRes.ok) {
        const p: any = spacesRes.data;
        setAddressSpaces(Array.isArray(p) ? p : (Array.isArray(p?.items) ? p.items : []));
      } else {
        const p: any = spacesRes.data || {};
        setAddressSpaces([]);
        setAddressSpacesError(httpErrMsg(spacesRes.status, zh, '当前账号没有查看地址空间的权限。', 'You do not have permission to view address spaces.', p?.detail || (zh ? '加载地址空间失败，请重试。' : 'Failed to load address spaces.')));
      }
    } catch (e) {
      console.error('Failed to load CMDB lookup data:', e);
      setAddressSpacesError(zh ? '加载地址空间失败，请检查网络后重试。' : 'Failed to load address spaces. Check the connection and retry.');
    } finally { setAddressSpacesLoading(false); }
  }, [zh]);
  useEffect(() => {
    if (!showAddEdit) {
      modalLookupAbortRef.current?.abort();
      modalLookupAbortRef.current = null;
      return undefined;
    }
    const controller = new AbortController();
    modalLookupAbortRef.current?.abort();
    modalLookupAbortRef.current = controller;
    const headers = authHeaders();
    const unwrap = (j: any) => (Array.isArray(j) ? j : (j?.data ?? j?.items ?? []));
    void Promise.all([
      cachedIpamFetchJson('/api/cmdb/vlans', { headers, signal: controller.signal }),
      cachedIpamFetchJson('/api/devices?mode=light', { headers, signal: controller.signal }),
    ])
      .then(([vlansRes, devicesRes]) => {
        if (controller.signal.aborted) return;
        if (vlansRes.ok) setVlans(unwrap(vlansRes.data));
        if (devicesRes.ok) setDevices(unwrap(devicesRes.data));
      })
      .catch(() => { /* best-effort modal dropdown lookups; aborted requests ignored */ });
    return () => {
      controller.abort();
      if (modalLookupAbortRef.current === controller) modalLookupAbortRef.current = null;
    };
  }, [showAddEdit]);
  useEffect(() => {
    if (!showAddEdit || !editingPrefix || editingPrefix.vlan_pk || editingPrefix.vlan_id == null || vlans.length === 0) return;
    if (vlanAutoResolvedForPrefixRef.current === editingPrefix.id) return;
    const matched = vlans.find((v) => Number(v.vlan_id) === Number(editingPrefix.vlan_id) && (!editingPrefix.site_id || v.site_id === editingPrefix.site_id))
      || vlans.find((v) => Number(v.vlan_id) === Number(editingPrefix.vlan_id));
    vlanAutoResolvedForPrefixRef.current = editingPrefix.id;
    if (matched?.id) {
      setForm((c) => (c.vlan_id ? c : { ...c, vlan_id: String(matched.id) }));
    }
  }, [showAddEdit, editingPrefix, vlans]);
  useEffect(() => {
    if (!showAddEdit || editingPrefix || !showSubnetRecommendation) {
      parentPrefixesAbortRef.current?.abort();
      parentPrefixesAbortRef.current = null;
      return undefined;
    }
    const controller = new AbortController();
    parentPrefixesAbortRef.current?.abort();
    parentPrefixesAbortRef.current = controller;
    cachedIpamFetchJson<Prefix[]>('/api/ipam/subnets?include_metrics=false', { headers: authHeaders(), signal: controller.signal })
      .then((res) => {
        if (controller.signal.aborted || !res.ok) return;
        const data = res.data as unknown;
        const list = Array.isArray(data) ? data : (Array.isArray((data as { items?: unknown })?.items) ? (data as { items: Prefix[] }).items : []);
        setParentPrefixes(list);
      })
      .catch(() => { /* aborted or best-effort */ });
    return () => {
      controller.abort();
      if (parentPrefixesAbortRef.current === controller) parentPrefixesAbortRef.current = null;
    };
  }, [showAddEdit, editingPrefix, showSubnetRecommendation]);
  useEffect(() => {
    selectedInterfaceCandidatesRef.current = selectedInterfaceCandidates;
  }, [selectedInterfaceCandidates]);
  useEffect(() => {
    if (search.trim() === '') {
      setDebouncedSearch((prev) => (prev === '' ? prev : ''));
      setPage(1);
      return;
    }
    const timer = window.setTimeout(() => {
      setDebouncedSearch((prev) => (prev === search ? prev : search));
      setPage(1);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [search]);
  useEffect(() => {
    setSelectedIds((prev) => (prev.size === 0 ? prev : new Set()));
    setSelectedRevisions((prev) => (Object.keys(prev).length === 0 ? prev : {}));
  }, [debouncedSearch, siteFilter, statusFilter, familyFilter, classificationFilter, page, pageSize]);
  const loadData = useCallback(async (options?: { silent?: boolean }) => {
    loadAbortRef.current?.abort();
    const controller = new AbortController();
    loadAbortRef.current = controller;
    const requestId = ++loadRequestIdRef.current;
    const silent = options?.silent === true || hasLoadedPrefixDataRef.current;
    let reloadingPage = false;
    if (!silent) setLoading(true);
    setLoadError('');
    try {
      const headers = authHeaders();
      const prefixQuery = buildPrefixListQuery({ q: debouncedSearch, site: siteFilter, status: statusFilter, family: familyFilter, page, pageSize, classification: classificationFilter });
      const summaryQuery = buildPrefixClassificationSummaryQuery({ q: debouncedSearch, site: siteFilter, status: statusFilter, family: familyFilter });
      const [prefixRes, summaryRes] = await Promise.all([
        fetch(`/api/ipam/subnets?${prefixQuery.toString()}`, { headers, signal: controller.signal }),
        fetch(`/api/ipam/prefixes/classification-summary?${summaryQuery.toString()}`, { headers, signal: controller.signal }),
      ]);
      if (controller.signal.aborted || requestId !== loadRequestIdRef.current) return;
      if (prefixRes.ok) {
        const p = await prefixRes.json();
        if (controller.signal.aborted || requestId !== loadRequestIdRef.current) return;
        const nextItems: Prefix[] = Array.isArray(p) ? p : (p.items || []);
        const nextTotal = Array.isArray(p) ? p.length : Number(p.total || 0);
        const totalPages = Math.max(1, Math.ceil(nextTotal / pageSize));
        setTotalPrefixes(nextTotal);
        hasLoadedPrefixDataRef.current = true;
        if (page > totalPages) {
          reloadingPage = true;
          setPage(totalPages);
        } else {
          setPrefixes(nextItems);
          setSelectedRevisions((cur) => {
            if (Object.keys(cur).length === 0) return cur;
            let changed = false;
            const next = { ...cur };
            for (const item of nextItems) {
              if (item.id in next && next[item.id] !== item.revision) {
                next[item.id] = item.revision;
                changed = true;
              }
            }
            return changed ? next : cur;
          });
        }
      } else {
        setLoadError(httpErrMsg(prefixRes.status, zh, '当前账号没有查看网段的权限。', 'You do not have permission to view prefixes.', zh ? '加载网段列表失败，请重试。' : 'Failed to load prefixes. Please retry.'));
      }
      if (!reloadingPage) {
        if (summaryRes.ok) {
          const summaryData = await summaryRes.json();
          if (controller.signal.aborted || requestId !== loadRequestIdRef.current) return;
          setClassificationSummary(summaryData);
        } else {
          setClassificationSummary(null);
          if (prefixRes.ok) setLoadError(summaryRes.status === 401 || summaryRes.status === 403 ? (zh ? '当前账号无法读取网段分类汇总。' : 'You do not have permission to view the prefix summary.') : (zh ? '加载网段分类汇总失败。' : 'Failed to load prefix classification summary.'));
        }
      }
    } catch (e) {
      if (controller.signal.aborted || requestId !== loadRequestIdRef.current) return;
      console.error(e);
      setLoadError(zh ? '加载网段信息失败，请检查网络后重试。' : 'Failed to load prefix data. Check the connection and retry.');
    } finally {
      if (!reloadingPage && requestId === loadRequestIdRef.current) setLoading(false);
    }
  }, [debouncedSearch, siteFilter, statusFilter, familyFilter, page, pageSize, classificationFilter, zh]);
  useEffect(() => { void loadData(); }, [loadData]);
  useEffect(() => () => {
    loadAbortRef.current?.abort();
    treeAbortRef.current?.abort();
    modalLookupAbortRef.current?.abort();
    parentPrefixesAbortRef.current?.abort();
    interfaceCandidateAbortRef.current?.abort();
  }, []);
  useEffect(() => { void fetchLookups(); }, [fetchLookups]);
  useEffect(() => {
    if (viewMode !== 'tree' || search !== '') return;
    treeAbortRef.current?.abort();
    const controller = new AbortController();
    treeAbortRef.current = controller;
    setTreeLoading(true);
    setTreeError('');
    fetch('/api/ipam/subnets/tree', { headers: authHeaders(), signal: controller.signal })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(httpErrMsg(r.status, zh, '当前账号没有查看网段层次树的权限。', 'You do not have permission to view the prefix tree.', zh ? `加载层次树失败 (HTTP ${r.status})` : `Failed to load prefix tree (HTTP ${r.status})`)))))
      .then((data) => { if (!controller.signal.aborted) setTreeData(Array.isArray(data) ? data : []); })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setTreeData([]);
          setTreeError(err instanceof Error ? err.message : (zh ? '加载层次树失败，请重试。' : 'Failed to load prefix tree. Retry.'));
        }
      })
      .finally(() => { if (!controller.signal.aborted) setTreeLoading(false); });
    return () => controller.abort();
  }, [viewMode, search, treeRetryNonce, zh]);
  useEffect(() => {
    if (!showDeleteConfirm) {
      setDeletePreview(null); setDeletePreviewLoading(false); setDeletePreviewError('');
      setSingleDeleteError(''); setSingleDeleting(false); setSingleDeleteProgress(0); setSingleDeleteStage(''); setSingleForceDeleteActiveIps(false);
      return;
    }
    const controller = new AbortController();
    setDeletePreview(null); setDeletePreviewLoading(true); setDeletePreviewError(''); setSingleDeleteError(''); setSingleForceDeleteActiveIps(false);
    fetch(`/api/ipam/subnets/${encodeURIComponent(showDeleteConfirm)}/delete-preview`, { headers: authHeaders(), signal: controller.signal })
      .then(async (r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
      .then((p) => { if (!controller.signal.aborted && p && typeof p.can_delete === 'boolean') setDeletePreview({ ...p, blockers: Array.isArray(p.blockers) ? p.blockers : [] }); })
      .catch((err) => { if (!controller.signal.aborted) setDeletePreviewError(err instanceof Error ? err.message : String(err)); })
      .finally(() => { if (!controller.signal.aborted) setDeletePreviewLoading(false); });
    return () => controller.abort();
  }, [showDeleteConfirm]);
  useEffect(() => {
    if (!showBatchDeleteConfirm || selectedIds.size === 0) {
      setBatchDeletePreview(null); setBatchDeletePreviewLoading(false); setBatchDeletePreviewError('');
      setBatchDeleteError(''); setBatchDeleting(false); setBatchDeleteProgress(0); setBatchDeleteStage(''); setBatchForceDeleteActiveIps(false);
      return;
    }
    const controller = new AbortController();
    const ids = Array.from(selectedIds);
    setBatchDeletePreview(null); setBatchDeletePreviewLoading(true); setBatchDeletePreviewError(''); setBatchDeleteError(''); setBatchForceDeleteActiveIps(false);
    fetch('/api/ipam/subnets/batch-delete-preview', {
      method: 'POST',
      headers: authHeaders(true),
      body: JSON.stringify({ ids }),
      signal: controller.signal,
    })
      .then(async (r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
      })
      .then((p) => {
        if (!controller.signal.aborted && p && Array.isArray(p.items)) {
          setBatchDeletePreview(p as BatchDeletePreview);
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) setBatchDeletePreviewError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setBatchDeletePreviewLoading(false);
      });
    return () => controller.abort();
  }, [showBatchDeleteConfirm, selectedIds]);
  useEffect(() => {
    const requestId = ++gatewayCandidateRequestId.current;
    setGatewayCandidatesError('');
    if (!showAddEdit || !isValidGatewayCandidatePrefix(form.prefix)) { setGatewayCandidates(null); setGatewayCandidatesLoading(false); return; }
    if (!form.site_id) {
      setGatewayCandidates({ status: 'needs_site', selected: null, endpoints: [] }); setGatewayCandidatesLoading(false);
      if (gatewayBindingSourceRef.current === 'auto') {
        gatewayBindingSourceRef.current = 'none';
        setForm((c) => (gatewayBindingSourceRef.current === 'manual' ? c : { ...c, gateway_device_id: '', gateway_interface_id: '' }));
      }
      return;
    }
    setGatewayCandidates(null); setGatewayCandidatesLoading(true);
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const query = buildGatewayCandidateQuery({ prefix: form.prefix, siteId: form.site_id, gatewayIp: form.gateway, addressSpaceId: form.address_space_id });
        const response = await fetch(`/api/ipam/prefixes/gateway-candidates?${query.toString()}`, { headers: authHeaders(), signal: controller.signal });
        const data = await response.json().catch(() => ({})) as GatewayCandidateResponse & { detail?: unknown };
        if (requestId !== gatewayCandidateRequestId.current) return;
        if (!response.ok) {
          setGatewayCandidatesError(httpErrMsg(response.status, zh, '当前账号没有读取网关候选的权限。', 'You do not have permission to read gateway candidates.', zh ? '读取网关候选失败，请稍后重试。' : 'Failed to load gateway candidates. Retry shortly.'));
          setGatewayCandidates(null); return;
        }
        const auto = getAutomaticGatewayBinding(gatewayBindingSourceRef.current, data, form.address_space_id);
        const autoEp = auto ? (data.selected?.device_id === auto.deviceId ? data.selected : (Array.isArray(data.endpoints) ? data.endpoints : []).find((ep) => ep.device_id === auto.deviceId && (ep.interface_id || '') === auto.interfaceId)) : null;
        setGatewayCandidates({ status: auto && autoEp ? 'matched' : data.status, selected: autoEp || data.selected || null, endpoints: Array.isArray(data.endpoints) ? data.endpoints : [], gateway_ip: data.gateway_ip || null });
        if (auto && autoEp) {
          gatewayBindingSourceRef.current = 'auto';
          setForm((c) => (gatewayBindingSourceRef.current === 'manual' ? c : { ...c, gateway_device_id: auto.deviceId, gateway_interface_id: auto.interfaceId }));
        } else if (gatewayBindingSourceRef.current === 'auto') {
          gatewayBindingSourceRef.current = 'none';
          setForm((c) => (gatewayBindingSourceRef.current === 'manual' ? c : { ...c, gateway_device_id: '', gateway_interface_id: '' }));
        }
      } catch {
        if (controller.signal.aborted || requestId !== gatewayCandidateRequestId.current) return;
        setGatewayCandidatesError(zh ? '查询网关候选时发生网络错误。' : 'A network error occurred while loading gateway candidates.');
        setGatewayCandidates(null);
      } finally { if (requestId === gatewayCandidateRequestId.current) setGatewayCandidatesLoading(false); }
    }, 250);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [showAddEdit, form.prefix, form.site_id, form.gateway, form.address_space_id, zh]);
  useEffect(() => {
    if (!scopeResolutionPrefix || !scopeResolutionSpaceId) { setScopeResolutionPreview(null); setScopeResolutionLoading(false); return; }
    const controller = new AbortController();
    setScopeResolutionLoading(true); setScopeResolutionError('');
    const path = scopeResolutionMode === 'move' ? 'address-space-move-preview' : 'address-space-preview';
    fetch(`/api/ipam/subnets/${encodeURIComponent(scopeResolutionPrefix.id)}/${path}?address_space_id=${encodeURIComponent(scopeResolutionSpaceId)}`, { headers: authHeaders(), signal: controller.signal })
      .then(async (r) => {
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(httpErrMsg(r.status, zh, '当前账号没有查看此网段归属的权限。', 'You do not have permission to review this prefix.', d?.detail || (zh ? '无法预览地址空间映射。' : 'Unable to preview address-space mapping.')));
        setScopeResolutionPreview(d);
      })
      .catch((err) => { if (err?.name !== 'AbortError') { setScopeResolutionPreview(null); setScopeResolutionError(err instanceof Error ? err.message : String(err)); } })
      .finally(() => { if (!controller.signal.aborted) setScopeResolutionLoading(false); });
    return () => controller.abort();
  }, [scopeResolutionPrefix, scopeResolutionSpaceId, scopeResolutionMode, zh]);
  useEffect(() => {
    if (!showBatchAddressSpaceModal || !batchAddressSpaceTargetId) { setBatchAddressSpacePreview(null); setBatchAddressSpaceLoading(false); return; }
    const ids = Array.from(selectedIds);
    if (ids.length === 0 || ids.length > 100) {
      setBatchAddressSpacePreview(null); setBatchAddressSpaceLoading(false);
      setBatchAddressSpaceError(ids.length > 100 ? (zh ? '一次最多批量处理 100 个网段，请缩小选择范围。' : 'Select no more than 100 prefixes per batch.') : (zh ? '请先选择网段。' : 'Select prefixes first.'));
      return;
    }
    const controller = new AbortController();
    setBatchAddressSpaceLoading(true); setBatchAddressSpaceError('');
    fetch('/api/ipam/subnets/address-space-batch-preview', { method: 'POST', headers: authHeaders(true), body: JSON.stringify({ ids, address_space_id: batchAddressSpaceTargetId }), signal: controller.signal })
      .then(async (r) => {
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(httpErrMsg(r.status, zh, '当前账号没有查看全部所选网段的权限。', 'You do not have permission to review every selected prefix.', (typeof d?.detail === 'string' ? d.detail : '') || (zh ? '无法预览批量地址空间映射。' : 'Unable to preview the batch address-space mapping.')));
        setBatchAddressSpacePreview(d as AddressSpaceBatchResolutionPreview); setBatchAddressSpaceConfirmed(false);
      })
      .catch((err) => { if (err?.name !== 'AbortError') { setBatchAddressSpacePreview(null); setBatchAddressSpaceConfirmed(false); setBatchAddressSpaceError(err instanceof Error ? err.message : String(err)); } })
      .finally(() => { if (!controller.signal.aborted) setBatchAddressSpaceLoading(false); });
    return () => controller.abort();
  }, [showBatchAddressSpaceModal, batchAddressSpaceTargetId, selectedIds, zh]);
  const clearInterfaceSelection = () => {
    selectedInterfaceCandidatesRef.current = new Set();
    setSelectedInterfaceCandidates(new Set()); setSelectedInterfaceCandidateSnapshots({}); setSelectedInterfaceSpaces({});
    setBulkInterfaceSpaceId(''); setBulkGlobalInterfaceSpaceId(''); setInterfaceGenerationScopeError('');
  };
  const loadInterfaceCandidates = async (requestedPage = 1, status: InterfaceCandidateFilter = interfaceCandidateFilter, searchQuery = interfaceCandidateSearch) => {
    interfaceCandidateAbortRef.current?.abort();
    const controller = new AbortController();
    interfaceCandidateAbortRef.current = controller;
    const requestId = ++interfaceCandidateRequestId.current;
    setInterfaceCandidatesLoading(true); setInterfaceGenerationError(''); setInterfaceGenerationScopeError('');
    try {
      const query = new URLSearchParams({ page: String(requestedPage), page_size: '25', status });
      if (searchQuery.trim()) query.set('q', searchQuery.trim());
      const res = await fetch(`/api/ipam/prefixes/interface-candidates?${query.toString()}`, { headers: authHeaders(), signal: controller.signal });
      const data = await res.json().catch(() => ({}));
      if (controller.signal.aborted || requestId !== interfaceCandidateRequestId.current) return;
      if (!res.ok) throw new Error(httpErrMsg(res.status, zh, '当前账号没有读取接口候选项的权限。', 'You do not have permission to read interface candidates.', data?.detail || (zh ? '无法读取当前接口采集结果。' : 'Unable to load interface collection.')));
      const activeSelection = selectedInterfaceCandidatesRef.current;
      const candidates: InterfacePrefixCandidate[] = Array.isArray(data?.candidates) ? data.candidates : [];
      setInterfaceCandidates(candidates);
      setSelectedInterfaceCandidateSnapshots((cur) => { const n = { ...cur }; candidates.forEach((c) => { if (activeSelection.has(c.candidate_id)) n[c.candidate_id] = c; }); return n; });
      setSelectedInterfaceSpaces((cur) => { const n = { ...cur }; candidates.forEach((c) => { if (activeSelection.has(c.candidate_id) && !c.vrf_scope_pending) delete n[c.candidate_id]; }); return n; });
      setInterfaceSkipped(Array.isArray(data?.skipped) ? data.skipped : []);
      setInterfaceCandidateSummary({
        candidate_count: Number(data?.candidate_count || 0), existing_count: Number(data?.existing_count || 0),
        to_create_count: Number(data?.to_create_count || 0), interface_count: Number(data?.interface_count || 0),
        vrf_pending_count: Number(data?.vrf_pending_count || 0), skipped_count: Number(data?.skipped_count || 0),
      });
      setInterfaceCandidatePage({ page: Number(data?.page || requestedPage), page_size: Number(data?.page_size || 25), filtered_count: Number(data?.filtered_count || 0), total_pages: Number(data?.total_pages || 0) });
    } catch (error) {
      if (controller.signal.aborted || requestId !== interfaceCandidateRequestId.current) return;
      setInterfaceGenerationError(error instanceof Error ? error.message : String(error));
    } finally {
      if (!controller.signal.aborted && requestId === interfaceCandidateRequestId.current) setInterfaceCandidatesLoading(false);
    }
  };
  const openInterfaceGeneration = async () => {
    if (!canWrite) return;
    setInterfaceGenerationError(''); setInterfaceGenerationResult(''); clearInterfaceSelection();
    setInterfaceCandidateFilter('all'); setInterfaceCandidateSearchInput(''); setInterfaceCandidateSearch('');
    setInterfaceCandidatePage((c) => ({ ...c, page: 1 })); setShowSkippedDetails(false); setShowGenerateAllPendingConfirm(false);
    setShowInterfaceGeneration(true); await loadInterfaceCandidates(1, 'all', '');
  };
  const toggleInterfaceCandidate = (c: InterfacePrefixCandidate) => {
    const id = c.candidate_id, next = new Set(selectedInterfaceCandidates), had = next.has(id);
    had ? next.delete(id) : next.add(id);
    setSelectedInterfaceCandidates(next);
    setSelectedInterfaceCandidateSnapshots((cur) => { const u = { ...cur }; had ? delete u[id] : (u[id] = c); return u; });
    setBulkInterfaceSpaceId(''); setBulkGlobalInterfaceSpaceId(''); setInterfaceGenerationScopeError('');
  };
  const selectVisibleInterfaceCandidates = () => {
    const visibleIds = interfaceCandidates.map((c) => c.candidate_id);
    const allSel = visibleIds.length > 0 && visibleIds.every((id) => selectedInterfaceCandidates.has(id));
    const next = new Set(selectedInterfaceCandidates), nextSnaps = { ...selectedInterfaceCandidateSnapshots };
    visibleIds.forEach((id) => {
      if (allSel) { next.delete(id); delete nextSnaps[id]; }
      else { next.add(id); const c = interfaceCandidates.find((i) => i.candidate_id === id); if (c) nextSnaps[id] = c; }
    });
    setSelectedInterfaceCandidates(next); setSelectedInterfaceCandidateSnapshots(nextSnaps);
    setBulkInterfaceSpaceId(''); setBulkGlobalInterfaceSpaceId(''); setInterfaceGenerationScopeError('');
  };
  const applyBulkInterfaceSpace = () => {
    const target = selectedInterfaceCommonVrfSpaces.find((s) => s.id === bulkInterfaceSpaceId);
    if (!target || selectedInterfacePendingScopeCandidates.length === 0) return;
    setSelectedInterfaceSpaces((cur) => ({ ...cur, ...Object.fromEntries(selectedInterfacePendingScopeCandidates.map((c) => [c.candidate_id, target.id])) }));
    setInterfaceGenerationScopeError('');
  };
  const confirmUnscopedCandidatesUseGlobal = () => {
    const target = selectedInterfaceCommonGlobalSpaces.find((s) => s.id === bulkGlobalInterfaceSpaceId) || (selectedInterfaceCommonGlobalSpaces.length === 1 ? selectedInterfaceCommonGlobalSpaces[0] : undefined);
    if (!target || selectedInterfaceUnscopedCandidates.length === 0) return;
    setSelectedInterfaceSpaces((cur) => ({ ...cur, ...Object.fromEntries(selectedInterfaceUnscopedCandidates.map((c) => [c.candidate_id, target.id])) }));
    setInterfaceGenerationScopeError('');
  };
  const runInterfaceSearch = (q: string) => {
    setInterfaceCandidateSearch(q); setInterfaceCandidatePage((c) => ({ ...c, page: 1 }));
    void loadInterfaceCandidates(1, interfaceCandidateFilter, q);
  };
  const generateFromInterfaces = async (allPending = false, confirmedRequest?: InterfaceImportRequest) => {
    if (!confirmedRequest && (allPending ? interfaceCandidateSummary.to_create_count === 0 : selectedInterfaceCandidates.size === 0)) return;
    if (!confirmedRequest && !allPending) {
      const missing = selectedInterfaceCandidateItems.filter((c) => !(selectedInterfaceSpaces[c.candidate_id] || c.address_space_id) && Boolean(c.vrf_scope_pending || !c.vrf_id));
      const invalidVrf = selectedInterfaceCandidateItems.find((c) => {
        const oid = selectedInterfaceSpaces[c.candidate_id];
        if (!oid) return false;
        const target = addressSpaces.find((s) => s.id === oid && s.status === 'active');
        return !target || !interfaceCandidateAllowsSpace(c, target);
      });
      if (missing.length > 0 || selectedInterfaceCandidateMetadataMissing > 0) {
        const names = missing.map((c) => c.prefix).slice(0, 5);
        setInterfaceGenerationScopeError(zh
          ? `所选候选仍缺少地址空间${names.length ? `：${names.join('、')}${missing.length > names.length ? '…' : ''}` : ''}${selectedInterfaceCandidateMetadataMissing ? `；另有 ${selectedInterfaceCandidateMetadataMissing} 项候选信息已失效，请刷新` : ''}。`
          : `Selected candidates still need an address space${names.length ? `: ${names.join(', ')}${missing.length > names.length ? '…' : ''}` : ''}${selectedInterfaceCandidateMetadataMissing ? `; ${selectedInterfaceCandidateMetadataMissing} candidate records are unavailable. Refresh the preview` : ''}.`);
        return;
      }
      if (invalidVrf) {
        setInterfaceGenerationScopeError(zh ? `${invalidVrf.prefix} 已知 VRF ${invalidVrf.vrf_id}，只能使用该 VRF 的地址空间。` : `${invalidVrf.prefix} has known VRF ${invalidVrf.vrf_id}; choose an address space for that VRF.`);
        return;
      }
    }
    setInterfaceGenerationScopeError('');
    if (!confirmedRequest) {
      let candidateIds = Array.from(selectedInterfaceCandidates);
      const overrides = Object.fromEntries(Object.entries(selectedInterfaceSpaces).filter(([id, sid]) => candidateIds.includes(id) && Boolean(sid) && selectedInterfaceCandidateItems.some((c) => c.candidate_id === id && !c.address_space_id)));
      if (allPending) {
        setInterfaceGenerationLoading(true);
        setInterfaceGenerationError('');
        try {
          const firstRes = await fetch('/api/ipam/prefixes/interface-candidates?page=1&page_size=100&status=to_create', { headers: authHeaders() });
          const firstPage = await firstRes.json().catch(() => ({}));
          if (!firstRes.ok || !Array.isArray(firstPage.candidates)) throw new Error(firstPage?.detail || (zh ? '无法读取待创建候选，请刷新后重试。' : 'Could not load pending candidates. Refresh and retry.'));
          candidateIds = firstPage.candidates.map((c: InterfacePrefixCandidate) => c.candidate_id);
          for (let p = 2; p <= Math.max(1, Number(firstPage.total_pages) || 1); p += 1) {
            const res = await fetch(`/api/ipam/prefixes/interface-candidates?page=${p}&page_size=100&status=to_create`, { headers: authHeaders() });
            const pageData = await res.json().catch(() => ({}));
            if (!res.ok || !Array.isArray(pageData.candidates)) throw new Error(pageData?.detail || (zh ? '待创建候选已变化，请刷新后重试。' : 'Pending candidates changed. Refresh and retry.'));
            candidateIds.push(...pageData.candidates.map((c: InterfacePrefixCandidate) => c.candidate_id));
          }
        } catch (err) {
          setShowGenerateAllPendingConfirm(false);
          setInterfaceGenerationError(err instanceof Error ? err.message : String(err));
          return;
        } finally {
          setInterfaceGenerationLoading(false);
        }
        setShowGenerateAllPendingConfirm(false);
      }
      setInterfaceImportReviewRequest({ candidate_ids: candidateIds, ...(Object.keys(overrides).length > 0 ? { address_space_overrides: overrides } : {}) });
      return;
    }
    setInterfaceGenerationLoading(true); setInterfaceGenerationError('');
    try {
      const requestBody = allPending ? { all_pending: true } : confirmedRequest;
      const res = await fetch('/api/ipam/prefixes/generate-from-interfaces', {
        method: 'POST', headers: { ...authHeaders(true), 'Idempotency-Key': getPendingRequestKey(pendingInterfaceGeneration, requestBody) },
        body: JSON.stringify(requestBody),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(httpErrMsg(res.status, zh, '当前账号没有生成 IPAM 网段的权限。', 'You do not have permission to generate IPAM prefixes.', data?.detail || (zh ? '生成前缀失败' : 'Prefix generation failed')));
      invalidateIpamReferenceCache('/api/ipam/subnets');
      pendingInterfaceGeneration.current = null; setInterfaceImportReviewRequest(null);
      setInterfaceGenerationResult(zh
        ? `已创建 ${data.created_prefixes || 0} 个网段${data.updated_prefixes ? `、补齐同步 ${data.updated_prefixes} 个已有网段（网关/接口/VLAN）` : ''}，并登记 ${data.created_addresses || 0} 个接口 IP`
        : `Created ${data.created_prefixes || 0} prefixes${data.updated_prefixes ? `, synced ${data.updated_prefixes} existing prefixes` : ''}, and registered ${data.created_addresses || 0} interface IPs`);
      setShowGenerateAllPendingConfirm(false); clearInterfaceSelection(); setInterfaceCandidateFilter('all');
      await loadData({ silent: true }); await loadInterfaceCandidates(1, 'all');
    } catch (err) { setShowGenerateAllPendingConfirm(false); setInterfaceGenerationError(err instanceof Error ? err.message : String(err)); }
    finally { setInterfaceGenerationLoading(false); }
  };
  const openForm = (p: Prefix | null = null) => {
    if (!canWrite) return;
    pendingCreateRequest.current = null; gatewayCandidateRequestId.current += 1;
    vlanAutoResolvedForPrefixRef.current = '';
    setGatewayDeviceSearch('');
    setGatewayCandidates(null); setGatewayCandidatesError(''); setGatewayCandidatesLoading(false); setErrorMsg('');
    setParentSubnetId(''); setDesiredPrefixLen(24); setShowSubnetRecommendation(false); setShowIpPlanningHelper(false);
    setIsSaving(false); setExcludeNetBroadcast(true); setExcludeGateway(true);
    if (p) {
      gatewayBindingSourceRef.current = p.gateway_device_id || p.gateway_interface_id ? 'manual' : 'none';
      const resolvedVlanPk = p.vlan_pk
        ? String(p.vlan_pk)
        : p.vlan_id != null
          ? String(
              vlans.find((v) => Number(v.vlan_id) === Number(p.vlan_id) && (!p.site_id || v.site_id === p.site_id))?.id
              ?? vlans.find((v) => Number(v.vlan_id) === Number(p.vlan_id))?.id
              ?? ''
            )
          : '';
      if (p.vlan_pk || resolvedVlanPk) vlanAutoResolvedForPrefixRef.current = p.id;
      setEditingPrefix(p);
      setForm({
        prefix: p.prefix, name: p.name || '', vrf_id: p.vrf_id || '', address_space_id: p.address_space_id || '',
        vlan_id: resolvedVlanPk, site_id: p.site_id || '', status: p.status || 'active',
        gateway: p.gateway || '', description: p.description || '',
        network_type: p.network_type === 'user' ? 'user_access' : (p.network_type || DEFAULT_NEW_PREFIX_NETWORK_TYPE),
        gateway_device_id: p.gateway_device_id || '', gateway_interface_id: p.gateway_interface_id || '', traceable: p.traceable ?? 1,
      });
    } else { gatewayBindingSourceRef.current = 'none'; setEditingPrefix(null); setForm(EMPTY_FORM); }
    setShowAddEdit(true);
  };
  const applyGatewaySelection = (deviceId: string, ep?: GatewayCandidateEndpoint | null) => {
    gatewayBindingSourceRef.current = 'manual';
    const vlanNum = extractVlanIdFromInterfaceName(ep?.interface_name);
    const matchedVlan = vlanNum !== null ? (vlans.find((v) => Number(v.vlan_id) === vlanNum && (!form.site_id || v.site_id === form.site_id)) || vlans.find((v) => Number(v.vlan_id) === vlanNum)) : null;
    setForm((c) => ({ ...c, gateway_device_id: deviceId, gateway_interface_id: ep?.interface_id || '', ...(matchedVlan ? { vlan_id: matchedVlan.id } : {}) }));
  };
  const createGlobalAddressSpace = async (selectInPrefixForm = true) => {
    const name = globalSpaceName.trim();
    if (!name || globalSpaceCreating) return;
    setAddressSpacesError(''); setGlobalSpaceCreating(true);
    try {
      const response = await fetch('/api/ipam/address-spaces', { method: 'POST', headers: authHeaders(true), body: JSON.stringify({ name, kind: 'global' }) });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        const detail = typeof data?.detail === 'string' ? data.detail : data?.detail?.message;
        throw new Error(response.status === 403 ? (zh ? '当前账号没有创建地址空间的权限。' : 'You do not have permission to create address spaces.') : detail || (zh ? '创建全局地址空间失败。' : 'Failed to create global address space.'));
      }
      const created = data?.item || data;
      if (!created?.id) throw new Error(zh ? '服务端未返回地址空间 ID。' : 'The server did not return an address-space ID.');
      const createdSpace: AddressSpace = { ...created, id: String(created.id), name: String(created.name || name), kind: 'global', vrf_id: null, vrf_name: null, security_tenant_id: String(created.security_tenant_id || ''), status: String(created.status || 'active'), revision: Number(created.revision || 1) };
      invalidateIpamReferenceCache('/api/ipam/address-spaces');
      let refreshed = [...addressSpaces.filter((i) => i.id !== createdSpace.id), createdSpace];
      try {
        const rr = await fetch('/api/ipam/address-spaces', { headers: authHeaders() });
        if (rr.ok) {
          const rd = await rr.json().catch(() => ({}));
          const ret = Array.isArray(rd) ? rd : rd?.items;
          if (Array.isArray(ret)) refreshed = ret.some((i: AddressSpace) => i.id === createdSpace.id) ? ret : [...ret, createdSpace];
        } else setAddressSpacesError(rr.status === 403 ? (zh ? '地址空间已创建，但当前账号不能刷新地址空间列表。' : 'The address space was created, but you cannot refresh the list.') : (zh ? '地址空间已创建，但刷新列表失败。' : 'The address space was created, but refreshing the list failed.'));
      } catch { setAddressSpacesError(zh ? '地址空间已创建，但刷新列表失败。' : 'The address space was created, but refreshing the list failed.'); }
      setAddressSpaces(refreshed);
      if (selectInPrefixForm) setForm((c) => ({ ...c, address_space_id: createdSpace.id, vrf_id: '' }));
      else if (scopeResolutionPrefix) { setScopeResolutionSpaceId(createdSpace.id); setScopeResolutionPreview(null); setScopeResolutionConfirmed(false); setScopeResolutionError(''); }
      else if (showBatchAddressSpaceModal) { setBatchAddressSpaceTargetId(createdSpace.id); setBatchAddressSpacePreview(null); setBatchAddressSpaceConfirmed(false); setBatchAddressSpaceError(''); }
      setGlobalSpaceName('');
    } catch (error) { setAddressSpacesError(error instanceof Error ? error.message : String(error)); }
    finally { setGlobalSpaceCreating(false); }
  };
  const openScopeModal = (prefix: Prefix, mode: 'resolve' | 'move') => {
    if (!canWrite) return;
    setScopeResolutionMode(mode); setScopeResolutionPrefix(prefix); setScopeResolutionSpaceId('');
    setScopeResolutionPreview(null); setScopeResolutionConfirmed(false); setScopeResolutionError('');
  };
  const openBatchAddressSpaceResolution = () => {
    if (!canWrite || selectedIds.size === 0) return;
    setBatchAddressSpaceTargetId(''); setBatchAddressSpacePreview(null); setBatchAddressSpaceConfirmed(false); setBatchAddressSpaceError(''); setShowBatchAddressSpaceModal(true);
  };
  const refreshTreeIfActive = async () => {
    if (viewMode === 'tree' && !search) {
      treeAbortRef.current?.abort();
      const controller = new AbortController();
      treeAbortRef.current = controller;
      setTreeLoading(true);
      setTreeError('');
      try {
        const r = await fetch('/api/ipam/subnets/tree', { headers: authHeaders(), signal: controller.signal });
        if (!controller.signal.aborted) {
          if (r.ok) {
            const data = await r.json();
            if (!controller.signal.aborted) setTreeData(Array.isArray(data) ? data : []);
          } else {
            setTreeData([]);
            setTreeError(httpErrMsg(r.status, zh, '当前账号没有查看网段层次树的权限。', 'You do not have permission to view the prefix tree.', zh ? `加载层次树失败 (HTTP ${r.status})` : `Failed to load prefix tree (HTTP ${r.status})`));
          }
        }
      } catch (err) {
        if (!controller.signal.aborted) {
          setTreeData([]);
          setTreeError(err instanceof Error ? err.message : (zh ? '加载层次树失败，请重试。' : 'Failed to load prefix tree. Retry.'));
        }
      } finally {
        if (!controller.signal.aborted) setTreeLoading(false);
      }
    }
  };
  const clearRowSelection = () => { setSelectedIds(new Set()); setSelectedRevisions({}); };
  const resolveAddressSpace = async () => {
    if (!scopeResolutionPrefix || !scopeResolutionPreview?.can_confirm || !scopeResolutionConfirmed || scopeResolutionSaving) return;
    setScopeResolutionSaving(true); setScopeResolutionError('');
    try {
      const opPath = scopeResolutionMode === 'move' ? 'move-address-space' : 'resolve-address-space';
      const res = await fetch(`/api/ipam/subnets/${encodeURIComponent(scopeResolutionPrefix.id)}/${opPath}`, {
        method: 'POST', headers: authHeaders(true),
        body: JSON.stringify({ address_space_id: scopeResolutionSpaceId, expected_revision: scopeResolutionPrefix.revision, expected_updated_at: scopeResolutionPreview.expected_updated_at, confirmed: true }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(httpErrMsg(res.status, zh, '当前账号没有修改此网段归属的权限。', 'You do not have permission to change this prefix scope.', data?.detail || (zh ? (scopeResolutionMode === 'move' ? '迁移地址空间失败。请刷新预览并重试。' : '确认地址空间失败。请刷新预览并重试。') : (scopeResolutionMode === 'move' ? 'Address-space move failed. Refresh the preview and retry.' : 'Address-space resolution failed. Refresh the preview and retry.'))));
      invalidateIpamReferenceCache('/api/ipam/subnets');
      setScopeResolutionPrefix(null); await loadData({ silent: true }); await refreshTreeIfActive();
    } catch (err) { setScopeResolutionError(err instanceof Error ? err.message : String(err)); }
    finally { setScopeResolutionSaving(false); }
  };
  const resolveBatchAddressSpace = async () => {
    const preview = batchAddressSpacePreview;
    if (!preview?.can_confirm || !preview.expected_target_revision || !batchAddressSpaceConfirmed || batchAddressSpaceSaving || preview.items.length !== selectedIds.size) return;
    setBatchAddressSpaceSaving(true); setBatchAddressSpaceError('');
    try {
      const res = await fetch('/api/ipam/subnets/address-space-batch-resolve', {
        method: 'POST', headers: authHeaders(true),
        body: JSON.stringify({ address_space_id: batchAddressSpaceTargetId, expected_target_revision: preview.expected_target_revision, items: preview.items.map((i) => ({ prefix_id: i.prefix_id, expected_updated_at: i.expected_updated_at, expected_revision: i.expected_revision })), confirmed: true }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(httpErrMsg(res.status, zh, '当前账号没有修改全部所选网段的权限。', 'You do not have permission to update every selected prefix.', (typeof data?.detail === 'string' ? data.detail : '') || (zh ? '批量修改地址空间失败；没有提交部分结果，请刷新预览后重试。' : 'Batch mapping failed; no partial changes were committed. Refresh the preview and retry.')));
      const count = Number(data?.updated || preview.items.length), targetName = String(data?.address_space_name || preview.target_space?.name || '');
      setBatchAddressSpaceResult(zh ? `已将 ${count} 个网段映射到 ${targetName}。` : `Mapped ${count} prefixes to ${targetName}.`);
      invalidateIpamReferenceCache('/api/ipam/subnets');
      setShowBatchAddressSpaceModal(false); clearRowSelection(); await loadData({ silent: true }); await refreshTreeIfActive();
    } catch (err) { setBatchAddressSpaceError(err instanceof Error ? err.message : String(err)); }
    finally { setBatchAddressSpaceSaving(false); }
  };
  const handleGetSuggestedPrefix = async () => {
    setErrorMsg('');
    if (!parentSubnetId) { setErrorMsg(zh ? '请先选择父网段' : 'Please select a parent prefix'); return; }
    try {
      const res = await fetch(`/api/ipam/subnets/${parentSubnetId}/next-available-prefix?prefix_len=${desiredPrefixLen}`, { headers: authHeaders() });
      if (res.ok) { const d = await res.json(); setForm((prev) => ({ ...prev, prefix: d.next_available_prefix })); }
      else { const err = await res.json().catch(() => null); setErrorMsg(err?.detail || (zh ? '无法获取推荐子网，父网段容量可能已满或存在冲突。' : 'Failed to fetch suggested prefix. Parent subnet might be full or conflicting.')); }
    } catch { setErrorMsg(zh ? '获取推荐子网出错' : 'Error fetching suggested prefix'); }
  };
  const handleSave = async () => {
    if (isSaving || !canWrite) return;
    setErrorMsg('');
    if (!form.prefix) { setErrorMsg(zh ? 'Prefix网段是必填项' : 'Prefix CIDR is required'); return; }
    if (!editingPrefix && !form.address_space_id) { setErrorMsg(zh ? '请选择明确的地址空间；不能根据站点或空 VRF 自动推断。' : 'Select an explicit address space. Site or an empty VRF cannot determine it.'); return; }
    const payload: Record<string, unknown> = {
      ...form, vrf_id: addressSpaces.find((s) => s.id === form.address_space_id)?.vrf_id || null,
      vlan_id: form.vlan_id || null, site_id: form.site_id || null, tenant_id: DEFAULT_TENANT_ID,
      gateway_device_id: form.gateway_device_id || null, gateway_interface_id: form.gateway_interface_id || null,
      ...(editingPrefix ? { expected_revision: editingPrefix.revision } : {}),
    };
    if (editingPrefix) { delete payload.address_space_id; delete payload.vrf_id; }
    setIsSaving(true);
    try {
      const res = await fetch(editingPrefix ? `/api/ipam/subnets/${editingPrefix.id}` : '/api/ipam/subnets', {
        method: editingPrefix ? 'PUT' : 'POST',
        headers: { ...authHeaders(true), ...(!editingPrefix ? { 'Idempotency-Key': getPendingRequestKey(pendingCreateRequest, payload) } : {}) },
        body: JSON.stringify(payload),
      });
      if (res.ok) { invalidateIpamReferenceCache('/api/ipam/subnets'); if (!editingPrefix) pendingCreateRequest.current = null; setShowAddEdit(false); await loadData({ silent: true }); await refreshTreeIfActive(); }
      else {
        const err = await res.json().catch(() => ({}));
        const detailText = Array.isArray(err.detail) ? err.detail.map((i: any) => i?.msg || JSON.stringify(i)).join('；') : typeof err.detail === 'string' ? err.detail : (err.detail ? JSON.stringify(err.detail) : '');
        setErrorMsg(httpErrMsg(res.status, zh, '当前账号没有保存网段的权限。', 'You do not have permission to save this prefix.', detailText || (zh ? `保存失败 (HTTP ${res.status})` : `Operation failed (HTTP ${res.status})`)));
      }
    } catch { setErrorMsg(zh ? '网络请求出错' : 'Network request error'); }
    finally { setIsSaving(false); }
  };
  const handleDelete = async (id: string) => {
    if (singleDeleting || !canWrite) return;
    const prefix = prefixes.find((i) => i.id === id) || findPrefixInTree(treeData, id);
    if (!prefix) {
      setSingleDeleteError(zh ? '未在当前列表中找到该网段，请关闭后刷新重试。' : 'Prefix not found in current list. Refresh and retry.');
      return;
    }
    setSingleDeleting(true); setSingleDeleteError(''); setSingleDeleteProgress(35);
    setSingleDeleteStage(zh ? `正在删除网段 ${prefix.prefix}…` : `Deleting prefix ${prefix.prefix}…`);
    try {
      const qs = new URLSearchParams({ expected_revision: String(prefix.revision) });
      if (singleForceDeleteActiveIps) qs.set('force_delete_active_ips', 'true');
      const res = await fetch(`/api/ipam/subnets/${encodeURIComponent(id)}?${qs.toString()}`, { method: 'DELETE', headers: authHeaders() });
      const data = await res.json().catch(() => ({})) as { detail?: unknown };
      if (!res.ok) {
        const detail = typeof data.detail === 'string' ? data.detail : (data.detail ? JSON.stringify(data.detail) : '');
        setSingleDeleteError(formatDeleteErrorMsg(res.status, detail, zh));
        setSingleDeleteProgress(0); setSingleDeleteStage('');
        return;
      }
      setSingleDeleteProgress(80);
      setSingleDeleteStage(zh ? '删除已提交，正在刷新网段列表…' : 'Deleted. Refreshing prefix list…');
      invalidateIpamReferenceCache('/api/ipam/subnets');
      setSelectedIds((cur) => { if (!cur.has(id)) return cur; const next = new Set(cur); next.delete(id); return next; });
      setSelectedRevisions((cur) => { if (!(id in cur)) return cur; const next = { ...cur }; delete next[id]; return next; });
      await loadData({ silent: true });
      await refreshTreeIfActive();
      setSingleDeleteProgress(100);
      setBatchDeleteResult(zh ? `已成功删除网段 ${prefix.prefix}。` : `Deleted prefix ${prefix.prefix}.`);
      setShowDeleteConfirm(null);
    } catch {
      setSingleDeleteError(zh ? '网络请求失败或超时，请刷新列表确认结果后重试。' : 'Network request failed. Refresh the list and retry.');
      setSingleDeleteProgress(0); setSingleDeleteStage('');
    } finally {
      setSingleDeleting(false);
    }
  };
  const handleBatchDelete = async () => {
    if (batchDeleting || !canWrite || selectedIds.size === 0) return;
    const ids = Array.from(selectedIds);
    const missingRev = ids.filter((id) => typeof selectedRevisions[id] !== 'number');
    if (missingRev.length > 0) {
      setBatchDeleteError(zh ? '部分选中网段缺少版本信息，请清除选择并刷新列表后重试。' : 'Some selected prefixes are missing revision data. Clear selection and refresh.');
      return;
    }
    const expected_revisions = Object.fromEntries(ids.map((id) => [id, selectedRevisions[id]]));
    setBatchDeleting(true); setBatchDeleteError(''); setBatchDeleteResult(''); setBatchDeleteProgress(30);
    setBatchDeleteStage(zh ? `正在提交批量删除（共 ${ids.length} 个网段）…` : `Deleting ${ids.length} selected prefixes…`);
    try {
      const payload: Record<string, unknown> = { ids, expected_revisions };
      if (batchForceDeleteActiveIps) payload.force_delete_active_ips = true;
      const res = await fetch('/api/ipam/subnets/batch-delete', { method: 'POST', headers: authHeaders(true), body: JSON.stringify(payload) });
      const data = await res.json().catch(() => ({})) as { detail?: unknown; deleted?: number };
      if (!res.ok) {
        const detail = typeof data.detail === 'string' ? data.detail : (data.detail ? JSON.stringify(data.detail) : '');
        setBatchDeleteError(formatDeleteErrorMsg(res.status, detail, zh));
        setBatchDeleteProgress(0); setBatchDeleteStage('');
        return;
      }
      const deletedCount = Number(data.deleted ?? ids.length);
      setBatchDeleteProgress(80);
      setBatchDeleteStage(zh ? `已删除 ${deletedCount} 个网段，正在刷新列表与统计…` : `Deleted ${deletedCount} prefixes. Refreshing list…`);
      invalidateIpamReferenceCache('/api/ipam/subnets');
      clearRowSelection();
      await loadData({ silent: true });
      await refreshTreeIfActive();
      setBatchDeleteProgress(100);
      setBatchDeleteResult(zh ? `已成功删除 ${deletedCount} 个网段。` : `Deleted ${deletedCount} prefixes.`);
      setShowBatchDeleteConfirm(false);
    } catch {
      setBatchDeleteError(zh ? '网络请求失败或超时，请刷新列表确认是否已删除。' : 'Network request failed. Refresh the list to confirm status.');
      setBatchDeleteProgress(0); setBatchDeleteStage('');
    } finally {
      setBatchDeleting(false);
    }
  };
  const handleBatchNetworkTypeUpdate = async () => {
    if (batchNetworkTypeUpdating || !canWrite || selectedIds.size === 0) return;
    setBatchNetworkTypeError(''); setBatchNetworkTypeResult(''); setBatchNetworkTypeUpdating(true);
    const selectedCount = selectedIds.size;
    const expected_revisions = Object.fromEntries(Array.from(selectedIds, (id) => [id, selectedRevisions[id]]));
    try {
      const res = await fetch('/api/ipam/subnets/batch-update-network-type', { method: 'POST', headers: authHeaders(true), body: JSON.stringify({ ids: Array.from(selectedIds), expected_revisions, network_type: batchNetworkType }) });
      const data = await res.json().catch(() => ({})) as { detail?: unknown };
      if (!res.ok) {
        const detail = typeof data.detail === 'string' ? data.detail.trim().slice(0, 300) : '';
        setBatchNetworkTypeError(httpErrMsg(res.status, zh, '当前账号没有批量修改网段用途的权限。', 'You do not have permission to batch update prefix purposes.', detail || (zh ? '批量修改网段用途失败，请检查所选记录后重试。' : 'Batch purpose update failed. Review the selected prefixes and retry.')));
        return;
      }
      invalidateIpamReferenceCache('/api/ipam/subnets');
      clearRowSelection(); setShowBatchNetworkTypeModal(false);
      setBatchNetworkTypeResult(zh ? `已将 ${selectedCount} 个网段设为人工保护。` : `${selectedCount} prefixes were updated and protected from automatic classification.`);
      await loadData({ silent: true });
    } catch { setBatchNetworkTypeError(zh ? '网络请求失败，所选网段未更新，请重试。' : 'The request failed; selected prefixes were not updated. Retry.'); }
    finally { setBatchNetworkTypeUpdating(false); }
  };
  const suggestedPrefixes = useMemo(
    () => prefixes.filter((i) => i.suggested_network_type && !i.manual_override && (!i.network_type || i.network_type === 'unclassified')),
    [prefixes],
  );
  const suggestionGroups = useMemo(
    () => suggestedPrefixes.reduce<Record<string, Prefix[]>>((acc, item) => { const k = String(item.suggested_network_type); (acc[k] = acc[k] || []).push(item); return acc; }, {}),
    [suggestedPrefixes],
  );
  const suggestionReasonLabel = (reason?: string) =>
    reason === 'device_management_ip' ? (zh ? '网段内地址是 CMDB 设备的管理 IP' : 'Contains a CMDB device management IP')
      : reason === 'loopback_interface' ? (zh ? '网段内地址都配置在 Loopback 接口上' : 'All addresses are on loopback interfaces')
      : reason === 'point_to_point_mask' ? (zh ? '/30、/31 掩码，典型的设备互联链路' : '/30 or /31 mask: a point-to-point link') : '';
  const handleApplySuggestions = async () => {
    if (applyingSuggestions || !canWrite || suggestedPrefixes.length === 0) return;
    setApplyingSuggestions(true); setBatchNetworkTypeResult(''); setSuggestionApplyError('');
    let applied = 0; const failures: string[] = [];
    try {
      for (const [networkType, items] of Object.entries(suggestionGroups)) {
        const nt = NETWORK_TYPES[networkType], label = (zh ? nt?.labelZh : nt?.label) || networkType;
        try {
          const res = await fetch('/api/ipam/subnets/batch-update-network-type', { method: 'POST', headers: authHeaders(true), body: JSON.stringify({ ids: items.map((i) => i.id), expected_revisions: Object.fromEntries(items.map((i) => [i.id, i.revision])), network_type: networkType }) });
          if (res.ok) applied += items.length;
          else { const d = await res.json().catch(() => ({})) as { detail?: unknown }; failures.push(`${label} · ${typeof d.detail === 'string' ? d.detail.slice(0, 120) : `HTTP ${res.status}`}`); }
        } catch { failures.push(zh ? `${label} · 连接中断，提交结果待确认` : `${label} · Connection interrupted. Update result unconfirmed.`); }
      }
      if (applied > 0) invalidateIpamReferenceCache('/api/ipam/subnets');
      setConfirmApplySuggestions(false); await loadData({ silent: true });
      if (applied > 0) setBatchNetworkTypeResult(zh ? `已采纳推荐用途：${applied} 个网段（已人工锁定，可随时在“管理”中修改）。` : `Applied suggested purposes to ${applied} prefixes.`);
      if (failures.length > 0) setSuggestionApplyError((zh ? '请核对以下用途组：' : 'Review these purpose groups: ') + failures.join('；'));
    } finally { setApplyingSuggestions(false); }
  };
  const visiblePrefixIds = prefixes.filter((p) => !collapsedSites[String(p.site_id || 'unassigned')]).map((p) => p.id);
  const toggleSelectRow = (id: string) => {
    setBatchNetworkTypeResult(''); setBatchAddressSpaceResult(''); setBatchDeleteResult('');
    const next = new Set(selectedIds), had = next.has(id);
    had ? next.delete(id) : next.add(id);
    setSelectedIds(next);
    setSelectedRevisions((cur) => { const revs = { ...cur }; if (had) delete revs[id]; else { const p = prefixes.find((i) => i.id === id); if (p) revs[id] = p.revision; } return revs; });
  };
  const toggleSelectAll = () => {
    setBatchNetworkTypeResult(''); setBatchAddressSpaceResult(''); setBatchDeleteResult('');
    const next = toggleVisiblePrefixSelection(selectedIds, visiblePrefixIds);
    setSelectedIds(next);
    setSelectedRevisions((cur) => {
      const revs = { ...cur };
      visiblePrefixIds.forEach((id) => { if (!next.has(id)) delete revs[id]; else { const p = prefixes.find((i) => i.id === id); if (p) revs[id] = p.revision; } });
      return revs;
    });
  };
  const matchFamily = useCallback((p: Prefix) => familyFilter === 'all' || (familyFilter === 'ipv6' ? (p.prefix || '').includes(':') : !(p.prefix || '').includes(':')), [familyFilter]);
  const exportData = useCallback(async () => {
    const table = viewMode === 'tree' ? treeTableRef.current : prefixTableRef.current;
    const flatten = (p: Prefix): Prefix[] => [p, ...(p.children || []).flatMap(flatten)];
    const allPrefixes = viewMode === 'tree'
      ? treeData.filter(matchFamily).flatMap(flatten)
      : await fetchAllIpamExportItems<Prefix>('/api/ipam/subnets', buildPrefixListQuery({ q: debouncedSearch, site: siteFilter, status: statusFilter, family: familyFilter, page: 1, pageSize, classification: classificationFilter }));
    const roleText = (p: Prefix) => {
      const nt = NETWORK_TYPES[p.network_type || ''] || NETWORK_TYPES.unclassified, roles = parseAddressRoles(p.address_roles_json);
      return [
        zh ? nt.labelZh : nt.label,
        roles.some((r) => r.address_role && r.address_role !== 'dhcp_lease') ? 'VIP' : '',
        roles.some((r) => r.address_role === 'dhcp_lease') ? 'DHCP' : '',
        ...(viewMode !== 'tree' ? [
          p.manual_override ? (zh ? '人工' : 'Manual') : '', p.mixed_network ? (zh ? '混合' : 'Mixed') : '',
          p.conflict_status ? (zh ? '冲突' : 'Conflict') : '', p.cross_site_reuse ? (zh ? '跨站点复用（同租户同 CIDR）' : 'Cross-site reuse (same tenant/CIDR)') : '',
        ] : []),
      ].filter(Boolean).join(' · ');
    };
    return buildVisibleIpamExportData(table, [
      { header: zh ? '网段 / 名称' : 'Prefix / Name', value: (p) => (p.name && p.name.trim() && p.name.trim() !== p.prefix ? `${p.prefix} (${p.name.trim()})` : p.prefix) },
      { header: zh ? '用途' : 'Role', value: roleText },
      { header: zh ? '网络归属' : 'Ownership', value: (p) => prefixAddressSpaceLabel(p, zh) },
      { header: 'VLAN', value: (p) => (p.vlan_id ? `VLAN ${p.vlan_id}` : '-') },
      { header: zh ? '网关 / 设备' : 'Gateway / Device', value: (p) => ([p.gateway, p.gateway_device_name].filter(Boolean).join(' · ') || '-') },
      { header: zh ? '状态' : 'Status', value: (p) => prefixStatusLabel(p.status, zh) },
      { header: zh ? '容量 / 利用率' : 'Capacity / Util', value: (p) => `${p.used_ips ?? 0} / ${p.total_ips ?? 0} (${p.utilization ?? 0}%)` },
    ], allPrefixes);
  }, [viewMode, treeData, matchFamily, debouncedSearch, siteFilter, statusFilter, familyFilter, classificationFilter, pageSize, zh]);
  const classificationCards = classificationSummary ? [
    { key: 'unclassified', label: zh ? '用途未确定' : 'Purpose unconfirmed', value: classificationSummary.unclassified_count, tone: 'text-slate-700 bg-slate-100' },
    { key: 'mixed', label: zh ? '混合网段' : 'Mixed', value: classificationSummary.mixed_count, tone: 'text-amber-700 bg-amber-50' },
    { key: 'conflict', label: zh ? '地址冲突' : 'Address conflicts', value: classificationSummary.conflict_count, tone: 'text-rose-700 bg-rose-50' },
    { key: 'reuse', label: zh ? '跨站点复用' : 'Cross-site reuse', value: classificationSummary.reuse_count ?? 0, tone: 'text-blue-700 bg-blue-50' },
    { key: 'stale', label: zh ? '已老化' : 'Stale', value: classificationSummary.stale_count, tone: 'text-gray-600 bg-gray-100' },
  ] as const : [];
  const classificationMethodCards = classificationSummary ? [
    { key: 'auto', label: zh ? '系统维护' : 'System maintained', value: classificationSummary.auto_count, tone: 'text-cyan-700 bg-cyan-50' },
    { key: 'manual', label: zh ? '人工锁定' : 'Manually locked', value: classificationSummary.manual_count, tone: 'text-violet-700 bg-violet-50' },
  ] as const : [];
  const activeClassificationLabel = [...classificationCards, ...classificationMethodCards].find((i) => i.key === classificationFilter)?.label || '';
  const handleClassificationCardClick = (c: PrefixClassificationCategory) => { setClassificationFilter((cur) => togglePrefixClassificationFilter(cur, c)); setPage(1); setViewMode('table'); };
  const flattenedTreeRows = useMemo(() => {
    const rows: Array<{ node: Prefix; depth: number }> = [];
    const visit = (node: Prefix, depth: number) => { rows.push({ node, depth }); node.children?.forEach((ch) => visit(ch, depth + 1)); };
    treeData.filter(matchFamily).forEach((root) => visit(root, 0));
    return rows;
  }, [treeData, matchFamily]);
  const flatDisplayRows = useMemo(() => {
    const items: Array<{ kind: 'site'; siteKey: string; siteLabel: string; collapsed: boolean } | { kind: 'prefix'; node: Prefix }> = [];
    prefixes.forEach((node, index) => {
      const siteKey = String(node.site_id || 'unassigned'), prevSiteKey = index > 0 ? String(prefixes[index - 1].site_id || 'unassigned') : '';
      const collapsed = Boolean(collapsedSites[siteKey]);
      if (siteKey !== prevSiteKey) items.push({ kind: 'site', siteKey, siteLabel: node.site_name || node.site_code || (zh ? '未分配站点' : 'Unassigned'), collapsed });
      if (!collapsed) items.push({ kind: 'prefix', node });
    });
    return items;
  }, [prefixes, collapsedSites, zh]);
  const activeRowCount = viewMode === 'tree' ? flattenedTreeRows.length : flatDisplayRows.length;
  const shouldVirtualize = activeRowCount > 50;
  const rowVirtualizer = useVirtualizer({ count: shouldVirtualize ? activeRowCount : 0, getScrollElement: () => tableScrollContainerRef.current, estimateSize: () => 56, overscan: 12 });
  const renderClassificationBtn = (item: { key: PrefixClassificationCategory; label: string; value: number; tone: string }) => {
    const active = classificationFilter === item.key;
    const isZero = item.value === 0;
    return (
      <button
        key={item.key}
        type="button"
        aria-pressed={active}
        aria-label={`${item.label}: ${item.value}. ${zh ? '点击筛选此类网段' : 'Click to filter this category'}`}
        onClick={() => handleClassificationCardClick(item.key)}
        className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-500 ${
          active
            ? 'border-cyan-500 bg-cyan-50 font-bold text-cyan-900 shadow-xs ring-1 ring-cyan-500/40'
            : isZero
              ? 'border-gray-200/80 bg-white text-gray-400 hover:border-gray-300 hover:text-gray-600'
              : `border-black/5 font-semibold hover:brightness-95 ${item.tone}`
        }`}
      >
        <span className="whitespace-nowrap">{item.label}</span>
        <span className={`font-mono text-xs font-bold tabular-nums ${isZero && !active ? 'text-gray-400' : ''}`}>{item.value}</span>
      </button>
    );
  };
  const addressSpacesById = useMemo(() => new Map(addressSpaces.map((s) => [s.id, s])), [addressSpaces]);
  const renderPrefixDataCells = (node: Prefix, isTree: boolean) => {
    const nt = NETWORK_TYPES[node.network_type] || NETWORK_TYPES.unclassified;
    const roles = parseAddressRoles(node.address_roles_json);
    const hasVip = roles.some((r) => r.address_role && r.address_role !== 'dhcp_lease'), hasDhcp = roles.some((r) => r.address_role === 'dhcp_lease');
    const matchedSpace = node.address_space_id && (!node.address_space_kind || !node.address_space_name) ? addressSpacesById.get(node.address_space_id) : undefined;
    const displayNode = matchedSpace ? { ...node, address_space_kind: node.address_space_kind || matchedSpace.kind, address_space_name: node.address_space_name || matchedSpace.name, vrf_name: node.vrf_name || matchedSpace.vrf_name } : node;
    const statusCls = node.status === 'active' ? 'bg-emerald-50 text-emerald-700 border border-emerald-500/15' : node.status === 'reserved' ? 'bg-amber-50 text-amber-700 border border-amber-500/15' : 'bg-rose-50 text-rose-700 border border-rose-500/15';
    const dotCls = node.status === 'active' ? 'bg-emerald-500' : node.status === 'reserved' ? 'bg-amber-500' : 'bg-rose-500';
    const actionsNode = <PrefixRowActions prefix={node} zh={zh} canWrite={canWrite} onEdit={() => openForm(node)} onResolveOwnership={() => openScopeModal(node, 'resolve')} onMoveOwnership={() => openScopeModal(node, 'move')} onManagePools={() => setPoolManagerPrefix(node)} onDelete={() => setShowDeleteConfirm(node.id)} />;
    const utilPct = Math.min(100, Math.max(0, Number(node.utilization || 0)));
    const utilBarCls = utilPct >= 85 ? 'bg-rose-500' : utilPct >= 65 ? 'bg-amber-500' : 'bg-cyan-500';
    return (
      <>
        <td className="px-3 py-2.5">
          <div className="flex flex-wrap gap-1 items-center">
            <span className={`whitespace-nowrap px-2 py-0.5 rounded-full text-[10px] font-bold border ${nt.color}`}>{zh ? nt.labelZh : nt.label}</span>
            {!isTree && node.suggested_network_type && !node.manual_override && NETWORK_TYPES[node.suggested_network_type] && (
              <span title={zh ? `推荐依据：${suggestionReasonLabel(node.suggestion_reason)}。点击上方“采纳推荐用途”或在“管理 → 编辑网段”中设置。` : `Why: ${suggestionReasonLabel(node.suggestion_reason)}`} className="whitespace-nowrap px-1.5 py-0.5 rounded-full text-[9px] font-bold bg-amber-50 text-amber-700 border border-dashed border-amber-300">
                {zh ? `推荐：${NETWORK_TYPES[node.suggested_network_type].labelZh}` : `Suggested: ${NETWORK_TYPES[node.suggested_network_type].label}`}
              </span>
            )}
            {hasVip && <span className="whitespace-nowrap px-1.5 py-0.5 rounded-full text-[9px] font-bold bg-pink-50 text-pink-700 border border-pink-200">VIP</span>}
            {hasDhcp && <span className="whitespace-nowrap px-1.5 py-0.5 rounded-full text-[9px] font-bold bg-sky-50 text-sky-700 border border-sky-200">DHCP</span>}
            {!isTree && Boolean(node.manual_override) && <span title={zh ? '用途由人工锁定，系统维护不会改写' : 'Purpose is manually locked and will not be changed by system maintenance'} className="whitespace-nowrap px-1.5 py-0.5 rounded-full text-[9px] font-bold bg-violet-50 text-violet-700 border border-violet-200">{zh ? '人工锁定' : 'Manually locked'}</span>}
            {!isTree && Boolean(node.mixed_network) && <span title={zh ? '同一网段存在多种接口角色，需要确认' : 'Multiple interface roles detected; review required'} className="inline-flex items-center gap-0.5 whitespace-nowrap px-1.5 py-0.5 rounded-full text-[9px] font-bold bg-amber-50 text-amber-700 border border-amber-200"><AlertTriangle size={10} />{zh ? '混合' : 'Mixed'}</span>}
            {!isTree && Boolean(node.conflict_status) && <span title={zh ? `IPAM 检测到地址冲突：${node.conflict_status}。请核对所属站点、VRF 与地址规划。` : `IPAM detected an address conflict (${node.conflict_status}). Review the site, VRF, and address plan.`} className="inline-flex items-center gap-0.5 whitespace-nowrap px-1.5 py-0.5 rounded-full text-[9px] font-bold bg-rose-50 text-rose-700 border border-rose-200"><AlertTriangle size={10} />{zh ? '冲突' : 'Conflict'}</span>}
            {!isTree && Boolean(node.cross_site_reuse) && <span title={zh ? '同一租户、相同 CIDR 位于不同站点，且已有相同明确地址空间归属，因此显示为跨站点复用提示；它不等同于地址冲突。未映射重复记录会单列待裁决。' : 'The same tenant and CIDR appear at different sites with the same explicit address-space mapping, so this is shown as a cross-site reuse notice, not an address-conflict finding. Unmapped duplicates are listed separately as pending.'} className="inline-flex items-center gap-0.5 whitespace-nowrap px-1.5 py-0.5 rounded-full text-[9px] font-bold bg-blue-50 text-blue-700 border border-blue-200">{zh ? '跨站点复用' : 'Cross-site reuse'}</span>}
          </div>
        </td>
        <td className="whitespace-nowrap px-3 py-2.5 text-xs font-medium"><PrefixNetworkOwnershipCell prefix={displayNode} zh={zh} onQuickResolve={canWrite ? () => openScopeModal(node, 'resolve') : undefined} /></td>
        <td className="whitespace-nowrap px-3 py-2.5">{node.vlan_id ? <span className="whitespace-nowrap px-2 py-0.5 rounded-full text-[10px] font-bold bg-indigo-50 text-indigo-600 border border-indigo-500/10">VLAN {node.vlan_id}</span> : <span className="text-xs text-gray-300">—</span>}</td>
        <td className="px-3 py-2.5 max-w-[190px]">
          <div className="truncate font-mono text-xs font-semibold text-gray-700">{node.gateway || <span className="font-sans font-normal text-gray-300">—</span>}</div>
          {(node.gateway_device_name || (isTree && (node.site_name || node.site_code))) && (
            <div className="mt-0.5 truncate text-[10px] text-gray-500" title={[node.gateway_device_name, isTree ? (node.site_name || node.site_code) : ''].filter(Boolean).join(' · ')}>
              {[node.gateway_device_name, isTree ? (node.site_name || node.site_code) : ''].filter(Boolean).join(' · ')}
            </div>
          )}
        </td>
        <td className="whitespace-nowrap px-3 py-2.5"><span className={`inline-flex items-center gap-1.5 whitespace-nowrap px-2 py-0.5 rounded-full text-[10px] font-bold ${statusCls}`}><span className={`w-1.5 h-1.5 rounded-full ${dotCls}`} />{prefixStatusLabel(node.status, zh)}</span></td>
        <td className="whitespace-nowrap px-3 py-2.5 text-xs tabular-nums" title={zh ? `登记及网关 ${node.used_ips ?? 0} / 可用容量 ${node.total_ips ?? 0} · ARP/ND 近期观察到 ${node.active_arp_ips ?? 0} 个；设备接口 up ${node.active_interface_ips ?? 0} 个` : `Allocated ${node.used_ips ?? 0} / Capacity ${node.total_ips ?? 0} · Active ${node.active_ips ?? 0}`}>
          <div className="w-32">
            <div className="flex items-center justify-between gap-2">
              <span className="font-semibold text-gray-700">{node.used_ips ?? 0} <span className="font-normal text-gray-400">/ {node.total_ips ?? 0}</span></span>
              <span className="shrink-0 font-mono text-[11px] font-bold text-gray-600">{node.utilization ?? 0}%</span>
            </div>
            <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-gray-100">
              <div className={`h-full rounded-full ${utilBarCls}`} style={{ width: `${utilPct > 0 ? Math.max(4, utilPct) : 0}%` }} />
            </div>
            <div className="mt-0.5 text-[10px] text-gray-400">
              {node.status === 'container'
                ? (zh ? '容器子网占比' : 'Child prefix space')
                : (zh
                  ? `近期活跃 ${node.active_ips ?? '—'}${(node.reserved_ips ?? 0) > 0 ? ` · 保留 ${node.reserved_ips}` : ''}`
                  : `Recently active ${node.active_ips ?? '—'}${(node.reserved_ips ?? 0) > 0 ? ` · Blocked ${node.reserved_ips}` : ''}`)}
            </div>
          </div>
        </td>
        {isTree
          ? <td className="sticky right-0 z-10 w-px whitespace-nowrap focus-within:z-40 [&:has([aria-expanded='true'])]:z-40 bg-white group-hover:bg-gray-50 pl-3 pr-4 py-2.5 text-right shadow-[-8px_0_12px_-8px_rgba(15,23,42,0.12)]"><ActionIconGroup label={zh ? '前缀操作' : 'Prefix actions'}>{actionsNode}</ActionIconGroup></td>
          : <TableActionCell className="sticky right-0 z-10 w-px whitespace-nowrap focus-within:z-40 [&:has([aria-expanded='true'])]:z-40 bg-white group-hover:bg-gray-50 pl-3 pr-4 py-2.5 text-right shadow-[-8px_0_12px_-8px_rgba(15,23,42,0.12)]" label={zh ? '前缀操作' : 'Prefix actions'}>{actionsNode}</TableActionCell>}
      </>
    );
  };
  const renderTreeRow = (node: Prefix, depth = 0) => (
    <tr key={node.id} className="hover:bg-gray-50/60 transition-colors border-b border-gray-100 group">
      <td className="pl-5 pr-3 py-2.5">
        <div className="flex items-start gap-2" style={{ paddingLeft: `${depth * 20}px` }}>
          <GitBranch size={13} className="mt-0.5 text-gray-300 flex-shrink-0" />
          <div className="min-w-0">
            <button type="button" onClick={() => navigate(`/ipam/ips?prefix_id=${encodeURIComponent(node.id)}&view=all`)} className="whitespace-nowrap font-mono text-xs font-bold text-cyan-700 hover:text-cyan-800 hover:underline">{node.prefix}</button>
            {node.name && node.name.trim() !== node.prefix && (
              <div className="mt-0.5 max-w-[200px] truncate text-[10px] text-gray-500" title={node.name}>{node.name}</div>
            )}
          </div>
        </div>
      </td>
      {renderPrefixDataCells(node, true)}
    </tr>
  );
  const renderFlatRow = (item: (typeof flatDisplayRows)[number]) => {
    if (item.kind === 'site') {
      return (
        <tr key={`site-${item.siteKey}`} className="border-b border-cyan-100 bg-cyan-50/50">
          <td colSpan={canWrite ? 9 : 8} className="px-4 py-2">
            <button type="button" onClick={() => setCollapsedSites((c) => ({ ...c, [item.siteKey]: !c[item.siteKey] }))} className="flex w-full items-center justify-between text-left">
              <span className="inline-flex items-center gap-2 text-xs font-bold text-cyan-800">{item.collapsed ? <ChevronRight size={14} /> : <ChevronDown size={14} />}{item.siteLabel}</span>
              <span className="rounded-full bg-white px-2 py-0.5 text-[10px] font-semibold text-cyan-700 shadow-xs">{zh ? '本页网段' : 'Prefixes on page'}</span>
            </button>
          </td>
        </tr>
      );
    }
    const { node } = item, isSelected = selectedIds.has(node.id);
    const hasDistinctName = Boolean(node.name && node.name.trim() && node.name.trim() !== node.prefix);
    return (
      <tr key={node.id} className={`hover:bg-gray-50/60 transition-colors border-b border-gray-100 group ${isSelected ? 'bg-cyan-50/20' : ''}`}>
        {canWrite && <td className="pl-4 pr-2 py-2.5 w-10"><input type="checkbox" checked={isSelected} onChange={() => toggleSelectRow(node.id)} className="rounded border-gray-300 text-cyan-600 focus:ring-cyan-500" /></td>}
        <td className="px-3 py-2.5 max-w-[210px]">
          <button type="button" onClick={() => navigate(`/ipam/ips?prefix_id=${encodeURIComponent(node.id)}&view=all`)} className="whitespace-nowrap font-mono text-xs font-bold text-cyan-700 hover:text-cyan-800 hover:underline">{node.prefix}</button>
          {hasDistinctName && (
            <div className="mt-0.5 truncate text-[10px] text-gray-500" title={node.name}>{node.name}</div>
          )}
        </td>
        {renderPrefixDataCells(node, false)}
      </tr>
    );
  };
  const renderInlineGlobalCreator = (selectInPrefixForm: boolean, disabled: boolean, subtitle: string, buttonLabel: string, inputAriaLabel?: string) => (
    <div className="flex flex-col gap-2 rounded-xl border border-gray-100 bg-gray-50/70 p-3 sm:flex-row sm:items-center">
      <div className="min-w-0 flex-1">
        <p className="text-[11px] font-semibold text-gray-700">{zh ? '需要新的独立全局域？' : 'Need a new independent global domain?'}</p>
        <p className="mt-0.5 text-[10px] text-gray-500">{subtitle}</p>
      </div>
      <input aria-label={inputAriaLabel || (zh ? '新全局地址空间名称' : 'New global address-space name')} value={globalSpaceName} onChange={(e) => setGlobalSpaceName(e.target.value)} placeholder={zh ? '全局空间名称' : 'Global space name'} disabled={globalSpaceCreating || disabled} className="min-w-0 rounded-lg border border-gray-200 bg-white px-3 py-2 text-[11px] sm:w-48" />
      <button type="button" onClick={() => void createGlobalAddressSpace(selectInPrefixForm)} disabled={globalSpaceCreating || disabled || !globalSpaceName.trim()} className="rounded-lg border border-cyan-200 bg-white px-3 py-2 text-[11px] font-semibold text-cyan-700 hover:bg-cyan-50 disabled:cursor-not-allowed disabled:opacity-50">{globalSpaceCreating ? (zh ? '创建中…' : 'Creating…') : buttonLabel}</button>
    </div>
  );
  const tableHeaders = (isTree: boolean) => (
    <thead className="sticky top-0 z-20">
      <tr className="border-b border-gray-100 bg-gray-50/90 text-[11px] font-bold text-gray-500 select-none">
        {!isTree && canWrite && <th className="pl-4 pr-2 py-3 w-10"><input type="checkbox" aria-label={zh ? '选择本页可见网段' : 'Select visible prefixes on this page'} checked={areAllVisiblePrefixIdsSelected(selectedIds, visiblePrefixIds)} onChange={toggleSelectAll} className="rounded border-gray-300 text-cyan-600 focus:ring-cyan-500" /></th>}
        <th className={isTree ? 'pl-5 pr-3 py-3' : 'px-3 py-3'}>{zh ? '网段 / 名称' : 'Prefix / Name'}</th>
        <th className="px-3 py-3">{zh ? '用途' : 'Role'}</th>
        <th className="px-3 py-3">{zh ? '网络归属' : 'Ownership'}</th>
        <th className="px-3 py-3">VLAN</th>
        <th className="px-3 py-3">{zh ? '网关 / 设备' : 'Gateway / Device'}</th>
        <th className="px-3 py-3">{zh ? '状态' : 'Status'}</th>
        <th className="px-3 py-3" title={zh ? '登记及网关 / 可用容量、利用率与当前存活发现 IP 数' : 'Allocated / Capacity, utilization, and live active IPs'}>{zh ? '容量 / 利用率' : 'Capacity / Util'}</th>
        <TableActionHeader className="sticky right-0 z-30 w-px whitespace-nowrap bg-gray-50 pl-3 pr-4 py-3 text-right shadow-[-8px_0_12px_-8px_rgba(15,23,42,0.12)]">{zh ? '操作' : 'Actions'}</TableActionHeader>
      </tr>
    </thead>
  );
  const renderVirtualizedBody = (colSpan: number, emptyLabel: string, renderIndex: (idx: number) => React.ReactNode) => {
    if (activeRowCount === 0) return <tr><td colSpan={colSpan} className="py-12 text-center text-xs text-gray-400 font-medium">{emptyLabel}</td></tr>;
    if (!shouldVirtualize) return Array.from({ length: activeRowCount }, (_, i) => renderIndex(i));
    const vItems = rowVirtualizer.getVirtualItems();
    const padTop = vItems.length > 0 ? vItems[0].start : 0;
    const padBottom = vItems.length > 0 ? Math.max(0, rowVirtualizer.getTotalSize() - vItems[vItems.length - 1].end) : 0;
    return (
      <>
        {padTop > 0 && <tr aria-hidden="true"><td colSpan={colSpan} style={{ height: `${padTop}px`, padding: 0, border: 0 }} /></tr>}
        {vItems.map((v) => renderIndex(v.index))}
        {padBottom > 0 && <tr aria-hidden="true"><td colSpan={colSpan} style={{ height: `${padBottom}px`, padding: 0, border: 0 }} /></tr>}
      </>
    );
  };
  return (
    <div className="flex h-full min-h-0 w-full min-w-0 flex-1 flex-col overflow-hidden max-md:overflow-y-auto space-y-2.5 px-4 py-3 sm:px-5 sm:py-3.5">
      <PageHero
        icon={Network}
        title={zh ? '网段管理' : 'Prefix Management'}
        subtitle={zh ? '网段台账、路由归属与容量管理' : 'Prefixes, routing ownership, and capacity'}
        className="!py-3 [&>div:first-child]:flex-wrap [&>div:first-child>div:last-child]:max-w-full"
        actions={
          <div className="flex flex-wrap items-center justify-end gap-2">
            <TableExportMenu tableRef={viewMode === 'tree' ? treeTableRef : prefixTableRef} exportData={exportData} filename="ipam-prefixes" language={zh ? 'zh' : 'en'} disabled={loading} />
            {canWrite && (
              <>
                <ActionButton icon={RefreshCw} variant="accent" onClick={() => void openInterfaceGeneration()}>{zh ? '从设备接口导入' : 'Import from Interfaces'}</ActionButton>
                <ActionButton icon={Plus} variant="primary" onClick={() => openForm(null)}>{zh ? '新增网段' : 'Add Prefix'}</ActionButton>
              </>
            )}
          </div>
        }
        extras={
          <div className="flex flex-wrap items-center gap-2 w-full">
            <select value={siteFilter} onChange={(e) => { setSiteFilter(e.target.value); setPage(1); if (viewMode === 'tree') setViewMode('table'); }} className="min-w-[130px] px-2.5 py-1.5 rounded-lg border border-black/10 bg-white text-xs font-semibold text-gray-600 outline-none">
              <option value="all">{zh ? '全部站点' : 'All Sites'}</option>
              {sites.map((site) => <option key={site.id} value={site.id}>{site.site_name || site.site_code || site.id}</option>)}
            </select>
            <select value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); setPage(1); if (viewMode === 'tree') setViewMode('table'); }} className="px-2.5 py-1.5 rounded-lg border border-black/10 bg-white text-xs font-semibold text-gray-600 outline-none">
              <option value="all">{zh ? '所有状态' : 'All Status'}</option>
              {(['active', 'reserved', 'deprecated', 'container'] as const).map((s) => <option key={s} value={s}>{prefixStatusLabel(s, zh)}</option>)}
            </select>
            <div className="flex rounded-lg bg-gray-100 p-0.5 border border-black/5">
              {([{ key: 'all', label: zh ? '全部' : 'All' }, { key: 'ipv4', label: 'IPv4' }, { key: 'ipv6', label: 'IPv6' }] as const).map((opt) => (
                <button key={opt.key} type="button" onClick={() => { setFamilyFilter(opt.key); setPage(1); }} className={`px-2.5 py-1 rounded-md text-xs font-bold transition-all ${familyFilter === opt.key ? 'bg-white text-gray-800 shadow-xs' : 'text-gray-500 hover:text-gray-700'}`}>{opt.label}</button>
              ))}
            </div>
            <div className="flex rounded-lg bg-gray-100 p-0.5 border border-black/5">
              <button type="button" onClick={() => { setViewMode('table'); setPage(1); }} className={`flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-bold transition-all ${viewMode === 'table' ? 'bg-white text-gray-800 shadow-xs' : 'text-gray-500 hover:text-gray-700'}`}><TableProperties size={13} />{zh ? '列表视图' : 'Flat List'}</button>
              {search === '' && (
                <button type="button" disabled={!canUseTreeView} title={!canUseTreeView ? (zh ? '层次树不支持搜索、站点、状态或分类筛选；请先清除这些条件。' : 'Hierarchy view does not support search, site, status, or classification filters. Clear them first.') : undefined} onClick={() => setViewMode('tree')} className={`flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-bold transition-all ${viewMode === 'tree' ? 'bg-white text-gray-800 shadow-xs' : 'text-gray-500 hover:text-gray-700'} ${!canUseTreeView ? 'cursor-not-allowed opacity-40' : ''}`}><GitBranch size={13} />{zh ? '层次树视图' : 'Hierarchy Tree'}</button>
              )}
            </div>
            <div className="relative min-w-0 w-full flex-1 sm:min-w-[200px] md:max-w-xs">
              <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" />
              <input type="search" value={search} onChange={(e) => { setSearch(e.target.value); if (viewMode === 'tree') setViewMode('table'); }} placeholder={zh ? '搜索前缀、网段、名称...' : 'Search prefixes, subnets...'} className="w-full pl-9 pr-3 py-1.5 text-xs rounded-lg border border-black/10 bg-white outline-none focus:border-cyan-400 font-medium" />
            </div>
          </div>
        }
      />
      {loadError && (
        <div role="alert" className="flex items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2 text-xs font-semibold text-rose-700">
          <span>{loadError}</span>
          <button type="button" onClick={() => void loadData()} className="shrink-0 rounded-lg bg-white px-3 py-1 text-rose-700 shadow-xs hover:bg-rose-100">{zh ? '重试' : 'Retry'}</button>
        </div>
      )}
      {classificationSummary && (
        <div className="space-y-1.5">
          {((classificationSummary.address_space_pending_count ?? 0) > 0 || (classificationSummary.pending_duplicate_group_count ?? 0) > 0) && (
            <div role="status" aria-label={zh ? '待确认地址归属与重复网段' : 'Pending address scope and duplicate prefixes'} className="flex flex-wrap items-center gap-x-2 gap-y-0.5 rounded-lg border border-amber-200/80 bg-amber-50/70 px-3 py-1.5 text-xs text-amber-900">
              <span className="font-semibold">
                {zh ? `待分配地址空间 ${classificationSummary.address_space_pending_count ?? 0} 条 · 跨站点重复网段 ${classificationSummary.pending_duplicate_group_count ?? 0} 组（共 ${classificationSummary.pending_duplicate_record_count ?? 0} 条）`
                  : `${classificationSummary.address_space_pending_count ?? 0} prefixes need an address space · ${classificationSummary.pending_duplicate_group_count ?? 0} cross-site duplicate groups (${classificationSummary.pending_duplicate_record_count ?? 0} prefixes)`}
              </span>
              {(classificationSummary.pending_duplicate_group_count ?? 0) > 0 && <span className="text-[11px] text-amber-800/80">{zh ? '（重复网段归属待确认，不计为已确认冲突或合法复用；可点“网络归属未确认”或勾选批量分配）' : '(Unresolved duplicates do not count as confirmed conflicts or valid reuse.)'}</span>}
            </div>
          )}
          <div className="flex flex-wrap items-center gap-1.5">
            <div aria-label={zh ? '用途与异常筛选' : 'Purpose and anomaly filters'} className="flex flex-wrap items-center gap-1.5">
              {classificationCards.map((item) => renderClassificationBtn(item))}
            </div>
            <span className="mx-1 hidden h-4 w-px bg-gray-200 sm:inline-block" aria-hidden="true" />
            <details open={classificationMethodOpen || classificationFilter === 'auto' || classificationFilter === 'manual'} onToggle={(e) => setClassificationMethodOpen(e.currentTarget.open)} className="inline-flex flex-wrap items-center gap-1.5">
              <summary className="inline-flex cursor-pointer list-none items-center gap-1 rounded-lg border border-gray-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-gray-600 hover:bg-gray-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cyan-500">
                <ChevronRight size={12} aria-hidden="true" />
                <span>{zh ? '按识别方式筛选（自动识别 / 人工指定）' : 'Filter by source (auto / manual)'}</span>
              </summary>
              <div className="inline-flex flex-wrap items-center gap-1.5 pl-1">{classificationMethodCards.map((item) => renderClassificationBtn(item))}</div>
            </details>
            {classificationFilter !== 'all' && (
              <div className="ml-auto inline-flex items-center gap-2 rounded-lg border border-cyan-100 bg-cyan-50/80 px-2.5 py-1 text-[11px] text-cyan-900" role="status" aria-live="polite">
                <span>{zh ? `当前分类筛选：${activeClassificationLabel} · ${totalPrefixes} 条网段记录` : `Classification filter: ${activeClassificationLabel} · ${totalPrefixes} prefix records`}</span>
                <button type="button" onClick={() => { setClassificationFilter('all'); setPage(1); }} className="rounded px-1.5 py-0.5 font-bold text-cyan-800 hover:bg-white hover:underline">{zh ? '清除分类筛选' : 'Clear'}</button>
              </div>
            )}
          </div>
        </div>
      )}
      {canWrite && suggestedPrefixes.length > 0 && (
        <div role="note" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50/80 px-3 py-2 text-xs text-amber-900">
          <p className="min-w-0 flex-1 font-semibold">
            {zh ? `本页有 ${suggestedPrefixes.length} 个网段待确认用途：` : `${suggestedPrefixes.length} prefixes have suggested purposes: `}
            <span className="font-normal">{Object.entries(suggestionGroups).map(([type, items]) => `${NETWORK_TYPES[type] ? (zh ? NETWORK_TYPES[type].labelZh : NETWORK_TYPES[type].label) : type} ${items.length} 个`).join('、')}</span>
          </p>
          {confirmApplySuggestions ? (
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold">{zh ? `确认将这 ${suggestedPrefixes.length} 个网段设为推荐用途？` : `Apply to ${suggestedPrefixes.length} prefixes?`}</span>
              <button type="button" disabled={applyingSuggestions} onClick={handleApplySuggestions} className="rounded-lg bg-amber-600 px-2.5 py-1 font-bold text-white hover:bg-amber-700 disabled:opacity-60">{applyingSuggestions ? (zh ? '应用中…' : 'Applying…') : (zh ? '确认采纳' : 'Confirm')}</button>
              <button type="button" disabled={applyingSuggestions} onClick={() => setConfirmApplySuggestions(false)} className="rounded-lg border border-amber-300 bg-white px-2.5 py-1 font-semibold text-amber-800 hover:bg-amber-100">{zh ? '取消' : 'Cancel'}</button>
            </div>
          ) : (
            <button type="button" onClick={() => setConfirmApplySuggestions(true)} className="shrink-0 rounded-lg bg-amber-600 px-2.5 py-1 font-bold text-white hover:bg-amber-700">{zh ? '采纳推荐用途' : 'Apply suggestions'}</button>
          )}
        </div>
      )}
      {suggestionApplyError && <div role="alert" className="border-b border-amber-200 bg-amber-50 px-3 py-1.5 text-xs text-amber-900">{suggestionApplyError}</div>}
      {batchNetworkTypeResult && <div role="status" aria-live="polite" className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-800">{batchNetworkTypeResult}</div>}
      {batchAddressSpaceResult && <div role="status" aria-live="polite" className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-800">{batchAddressSpaceResult}</div>}
      {batchDeleteResult && <div role="status" aria-live="polite" className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-800">{batchDeleteResult}</div>}
      {canWrite && selectedIds.size > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-cyan-200 bg-cyan-50/80 px-3.5 py-2" aria-label={zh ? '所选网段操作' : 'Selected prefix actions'}>
          <div className="text-xs font-bold text-cyan-900">{zh ? `已选 ${selectedIds.size} 个网段` : `${selectedIds.size} prefixes selected`}</div>
          <div className="flex flex-wrap items-center gap-1.5">
            <ActionButton icon={Network} variant="default" disabled={batchAddressSpaceSaving || selectedIds.size > 100} onClick={openBatchAddressSpaceResolution}>{zh ? '批量修改地址空间' : 'Batch change address space'}</ActionButton>
            <ActionButton icon={Pencil} variant="default" onClick={() => { setBatchNetworkTypeError(''); setBatchNetworkTypeResult(''); setShowBatchNetworkTypeModal(true); }}>{zh ? '批量修改用途' : 'Batch change purpose'}</ActionButton>
            <ActionButton icon={Trash2} variant="danger" onClick={() => setShowBatchDeleteConfirm(true)}>{zh ? '批量删除' : 'Batch delete'}</ActionButton>
            <button type="button" onClick={() => { clearRowSelection(); setBatchNetworkTypeResult(''); setBatchAddressSpaceResult(''); setBatchDeleteResult(''); }} className="rounded-lg px-2 py-1.5 text-xs font-semibold text-cyan-800 hover:bg-white">{zh ? '清除选择' : 'Clear selection'}</button>
          </div>
        </div>
      )}
      <div className={`flex-1 min-h-0 max-md:min-h-[22rem] min-w-0 w-full overflow-hidden flex flex-col ${isMobile ? 'gap-2.5' : 'bg-white rounded-2xl border border-black/5 shadow-xs'}`}>
        <div ref={tableScrollContainerRef} className="min-h-0 min-w-0 flex-1 overflow-auto overscroll-contain">
          {loading ? (
            <div className="h-full min-h-[160px] flex items-center justify-center rounded-2xl bg-white text-xs text-gray-400 font-semibold">{zh ? '加载中...' : 'Loading prefixes data...'}</div>
          ) : viewMode === 'tree' ? (
            treeLoading ? (
              <div role="status" className="h-full min-h-[160px] flex items-center justify-center rounded-2xl bg-white text-xs text-gray-400 font-semibold">{zh ? '正在加载层次树…' : 'Loading hierarchy tree…'}</div>
            ) : treeError ? (
              <div role="alert" className="h-full min-h-[160px] flex flex-col items-center justify-center gap-2 rounded-2xl bg-white px-4 text-center text-xs font-semibold text-rose-700">
                <span>{treeError}</span>
                <button type="button" onClick={() => setTreeRetryNonce((n) => n + 1)} className="rounded-lg border border-rose-200 bg-white px-3 py-1.5 text-rose-700 hover:bg-rose-50">{zh ? '重试' : 'Retry'}</button>
              </div>
            ) : isMobile ? (
              flattenedTreeRows.length === 0 ? (
                <div className="rounded-xl border border-black/5 bg-white py-12 text-center text-xs text-gray-400 font-medium">{zh ? '无层次树数据' : 'No subnet structure tree available'}</div>
              ) : (
                <MobileCardList>
                  {flattenedTreeRows.map(({ node, depth }) => {
                    const nt = NETWORK_TYPES[node.network_type] || NETWORK_TYPES.unclassified;
                    const utilPct = Math.min(100, Math.max(0, Number(node.utilization || 0)));
                    const utilBarCls = utilPct >= 85 ? 'bg-rose-500' : utilPct >= 65 ? 'bg-amber-500' : 'bg-cyan-500';
                    const matchedSpace = node.address_space_id && (!node.address_space_kind || !node.address_space_name) ? addressSpacesById.get(node.address_space_id) : undefined;
                    const displayNode = matchedSpace ? { ...node, address_space_kind: node.address_space_kind || matchedSpace.kind, address_space_name: node.address_space_name || matchedSpace.name, vrf_name: node.vrf_name || matchedSpace.vrf_name } : node;
                    return (
                      <MobileCard
                        key={node.id}
                        title={
                          <button type="button" onClick={() => navigate(`/ipam/ips?prefix_id=${encodeURIComponent(node.id)}&view=all`)} className="break-all font-mono text-left text-cyan-700 hover:underline">
                            {depth > 0 ? `${'· '.repeat(Math.min(depth, 4))}` : ''}{node.prefix}
                          </button>
                        }
                        subtitle={node.name && node.name.trim() !== node.prefix ? node.name : undefined}
                        badge={<span className={`rounded-full border px-2 py-0.5 text-[10px] font-bold ${nt.color}`}>{zh ? nt.labelZh : nt.label}</span>}
                        actions={<PrefixRowActions prefix={node} zh={zh} canWrite={canWrite} onEdit={() => openForm(node)} onResolveOwnership={() => openScopeModal(node, 'resolve')} onMoveOwnership={() => openScopeModal(node, 'move')} onManagePools={() => setPoolManagerPrefix(node)} onDelete={() => setShowDeleteConfirm(node.id)} />}
                      >
                        <MobileCardField label={zh ? '归属' : 'Ownership'} value={prefixAddressSpaceLabel(displayNode, zh)} />
                        {node.vlan_id && <MobileCardField label="VLAN" value={`VLAN ${node.vlan_id}`} />}
                        <MobileCardField label={zh ? '状态' : 'Status'} value={prefixStatusLabel(node.status, zh)} />
                        <MobileCardField label={zh ? '容量' : 'Capacity'} value={<span className="tabular-nums">{node.used_ips ?? 0} / {node.total_ips ?? 0} ({node.utilization ?? 0}%)</span>} />
                        <div className="h-1.5 w-full overflow-hidden rounded-full bg-gray-100"><div className={`h-full rounded-full ${utilBarCls}`} style={{ width: `${utilPct > 0 ? Math.max(4, utilPct) : 0}%` }} /></div>
                      </MobileCard>
                    );
                  })}
                </MobileCardList>
              )
            ) : (
              <table ref={treeTableRef} className="nx-data-table w-full min-w-[980px] text-left">
                {tableHeaders(true)}
                <tbody>{renderVirtualizedBody(8, zh ? '无层次树数据' : 'No subnet structure tree available', (idx) => { const row = flattenedTreeRows[idx]; return row ? renderTreeRow(row.node, row.depth) : null; })}</tbody>
              </table>
            )
          ) : isMobile ? (
            flatDisplayRows.length === 0 ? (
              <div className="rounded-xl border border-black/5 bg-white py-12 text-center text-xs text-gray-400 font-medium">{zh ? '无前缀网段数据' : 'No prefixes data registered'}</div>
            ) : (
              <MobileCardList>
                {flatDisplayRows.map((item) => {
                  if (item.kind === 'site') {
                    return (
                      <button key={`site-${item.siteKey}`} type="button" onClick={() => setCollapsedSites((c) => ({ ...c, [item.siteKey]: !c[item.siteKey] }))} className="flex w-full items-center justify-between rounded-xl border border-cyan-100 bg-cyan-50/70 px-3.5 py-2 text-left">
                        <span className="inline-flex items-center gap-1.5 text-xs font-bold text-cyan-800">{item.collapsed ? <ChevronRight size={14} /> : <ChevronDown size={14} />}{item.siteLabel}</span>
                        <span className="rounded-full bg-white px-2 py-0.5 text-[10px] font-semibold text-cyan-700">{zh ? '本页网段' : 'Prefixes'}</span>
                      </button>
                    );
                  }
                  const { node } = item;
                  const nt = NETWORK_TYPES[node.network_type] || NETWORK_TYPES.unclassified;
                  const isSelected = selectedIds.has(node.id);
                  const utilPct = Math.min(100, Math.max(0, Number(node.utilization || 0)));
                  const utilBarCls = utilPct >= 85 ? 'bg-rose-500' : utilPct >= 65 ? 'bg-amber-500' : 'bg-cyan-500';
                  const matchedSpace = node.address_space_id && (!node.address_space_kind || !node.address_space_name) ? addressSpacesById.get(node.address_space_id) : undefined;
                  const displayNode = matchedSpace ? { ...node, address_space_kind: node.address_space_kind || matchedSpace.kind, address_space_name: node.address_space_name || matchedSpace.name, vrf_name: node.vrf_name || matchedSpace.vrf_name } : node;
                  return (
                    <MobileCard
                      key={node.id}
                      className={isSelected ? 'ring-2 ring-cyan-500/40' : undefined}
                      title={
                        <div className="flex items-center gap-2">
                          {canWrite && <input type="checkbox" checked={isSelected} onChange={() => toggleSelectRow(node.id)} className="h-4 w-4 rounded border-gray-300 text-cyan-600" aria-label={node.prefix} />}
                          <button type="button" onClick={() => navigate(`/ipam/ips?prefix_id=${encodeURIComponent(node.id)}&view=all`)} className="break-all font-mono text-left text-cyan-700 hover:underline">{node.prefix}</button>
                        </div>
                      }
                      subtitle={node.name && node.name.trim() !== node.prefix ? node.name : undefined}
                      badge={<span className={`rounded-full border px-2 py-0.5 text-[10px] font-bold ${nt.color}`}>{zh ? nt.labelZh : nt.label}</span>}
                      actions={<PrefixRowActions prefix={node} zh={zh} canWrite={canWrite} onEdit={() => openForm(node)} onResolveOwnership={() => openScopeModal(node, 'resolve')} onMoveOwnership={() => openScopeModal(node, 'move')} onManagePools={() => setPoolManagerPrefix(node)} onDelete={() => setShowDeleteConfirm(node.id)} />}
                    >
                      <MobileCardField label={zh ? '归属' : 'Ownership'} value={prefixAddressSpaceLabel(displayNode, zh)} />
                      {node.vlan_id && <MobileCardField label="VLAN" value={`VLAN ${node.vlan_id}`} />}
                      {(node.gateway || node.gateway_device_name) && <MobileCardField label={zh ? '网关 / 设备' : 'Gateway'} value={[node.gateway, node.gateway_device_name].filter(Boolean).join(' · ')} />}
                      <MobileCardField label={zh ? '状态' : 'Status'} value={prefixStatusLabel(node.status, zh)} />
                      <MobileCardField label={zh ? '容量' : 'Capacity'} value={<span className="tabular-nums">{node.used_ips ?? 0} / {node.total_ips ?? 0} ({node.utilization ?? 0}%)</span>} />
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-gray-100"><div className={`h-full rounded-full ${utilBarCls}`} style={{ width: `${utilPct > 0 ? Math.max(4, utilPct) : 0}%` }} /></div>
                    </MobileCard>
                  );
                })}
              </MobileCardList>
            )
          ) : (
            <table ref={prefixTableRef} className="nx-data-table w-full min-w-[1040px] text-left">
              {tableHeaders(false)}
              <tbody>{renderVirtualizedBody(canWrite ? 9 : 8, zh ? '无前缀网段数据' : 'No prefixes data registered', (idx) => { const row = flatDisplayRows[idx]; return row ? renderFlatRow(row) : null; })}</tbody>
            </table>
          )}
        </div>
        {viewMode === 'table' && (
          <div className={`shrink-0 px-3 py-2 sm:px-5 ${isMobile ? 'rounded-xl border border-black/5 bg-white' : 'border-t border-gray-100'}`}>
            <Pagination currentPage={page} totalItems={totalPrefixes} itemsPerPage={pageSize} onPageChange={setPage} onItemsPerPageChange={(s) => { setPageSize(s); setPage(1); }} language={language} alwaysVisible />
          </div>
        )}
      </div>
      <CrudModal
        open={showInterfaceGeneration} onClose={() => setShowInterfaceGeneration(false)} size="xl" language={language} submitting={interfaceGenerationLoading}
        title={zh ? '从接口采集生成 IPAM 网段' : 'Generate IPAM Prefixes from Interfaces'}
        description={zh ? '基于最新设备接口快照提取候选网段：勾选需要导入的网段，为待确认项指定路由域（全局或对应 VRF），点击导入即可。' : 'Extract candidate prefixes from the latest device interface snapshot: select prefixes, assign a routing domain (Global or matching VRF) for pending items, and import.'}
        submitLabel={interfaceGenerationLoading ? (zh ? '处理中…' : 'Processing…') : (zh ? `导入 / 同步所选 (${selectedInterfaceCandidates.size})` : `Import / Sync selected (${selectedInterfaceCandidates.size})`)}
        cancelLabel={zh ? '关闭' : 'Close'}
        submitDisabled={interfaceCandidatesLoading || Boolean(interfaceGenerationError) || selectedInterfaceCandidates.size === 0 || selectedInterfaceHasMissingSpace}
        onSubmit={() => void generateFromInterfaces(false)}
        footerExtra={
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-gray-600">{zh ? `已明确选择 ${selectedInterfaceCandidates.size.toLocaleString()} 个网段` : `${selectedInterfaceCandidates.size.toLocaleString()} prefixes explicitly selected`}</span>
            <button type="button" onClick={() => setShowGenerateAllPendingConfirm(true)} disabled={interfaceGenerationLoading || interfaceCandidatesLoading || Boolean(interfaceGenerationError) || interfaceCandidateSummary.to_create_count === 0} className="rounded-xl border border-cyan-200 bg-white px-3 py-1.5 text-[11px] font-bold text-cyan-700 hover:bg-cyan-50 disabled:opacity-50">{zh ? `生成全部待创建项 (${interfaceCandidateSummary.to_create_count.toLocaleString()})` : `Generate all pending (${interfaceCandidateSummary.to_create_count.toLocaleString()})`}</button>
          </div>
        }
      >
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-end gap-2">
            {interfaceCandidates.length > 0 && (
              <TableExportMenu filename="ipam-interface-prefix-candidates" language={zh ? 'zh' : 'en'} disabled={interfaceGenerationLoading || interfaceCandidatesLoading} exportData={{ headers: [zh ? '候选前缀' : 'Candidate Prefix', zh ? '接口数' : 'Interfaces', zh ? '状态' : 'Status'], rows: interfaceCandidates.map((c) => [c.prefix, c.interface_count, c.status === 'existing' ? (zh ? '已存在' : 'Existing') : (zh ? '新建项' : 'New')]) }} />
            )}
            <button type="button" onClick={() => void loadInterfaceCandidates(interfaceCandidatePage.page, interfaceCandidateFilter)} disabled={interfaceCandidatesLoading || interfaceGenerationLoading} aria-label={zh ? '刷新候选项' : 'Refresh candidates'} className="rounded-lg border border-gray-200 p-2 text-gray-500 hover:bg-gray-50 hover:text-cyan-600 disabled:opacity-50"><RefreshCw size={14} className={interfaceCandidatesLoading ? 'animate-spin' : ''} /></button>
          </div>
          {interfaceGenerationError && (
            <div role="alert" className="flex items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs font-semibold text-rose-700">
              <span>{interfaceGenerationError}</span>
              <button type="button" onClick={() => void loadInterfaceCandidates(interfaceCandidatePage.page, interfaceCandidateFilter)} disabled={interfaceCandidatesLoading} className="shrink-0 rounded-lg bg-white px-3 py-1.5 text-rose-700 shadow-sm hover:bg-rose-100 disabled:opacity-50">{zh ? '重试' : 'Retry'}</button>
            </div>
          )}
          {(interfaceGenerationScopeError || selectedInterfaceMissingSpaceMessage) && <div role="alert" className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs font-semibold text-amber-800">{interfaceGenerationScopeError || selectedInterfaceMissingSpaceMessage}</div>}
          {addressSpacesError && <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs font-semibold text-rose-700">{addressSpacesError}</div>}
          {activeGlobalInterfaceSpaces.length === 0 && (
            <div className="flex flex-col gap-2 rounded-xl border border-amber-200 bg-amber-50/70 p-3 sm:flex-row sm:items-center">
              <p className="flex-1 text-[11px] text-amber-800">{zh ? '当前没有全局地址空间。若已确认目标属于独立全局路由域，可在此显式创建；不会按站点自动创建。' : 'No global address space is available. If the target is a verified independent global domain, create it explicitly here; no space is inferred from site.'}</p>
              <input aria-label={zh ? '接口生成用全局空间名称' : 'Global space name for interface generation'} value={globalSpaceName} onChange={(e) => setGlobalSpaceName(e.target.value)} placeholder={zh ? '全局空间名称' : 'Global space name'} className="min-w-0 rounded-lg border border-amber-200 bg-white px-3 py-2 text-[11px] sm:w-52" />
              <button type="button" onClick={() => void createGlobalAddressSpace(false)} disabled={globalSpaceCreating || !globalSpaceName.trim()} className="rounded-lg border border-amber-300 bg-white px-3 py-2 text-[11px] font-semibold text-amber-800 disabled:opacity-50">{globalSpaceCreating ? (zh ? '创建中…' : 'Creating…') : (zh ? '创建全局空间' : 'Create global space')}</button>
            </div>
          )}
          {interfaceGenerationResult && <div role="status" className="rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs font-semibold text-emerald-700">{interfaceGenerationResult}</div>}
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
            {[[zh ? '候选网段' : 'Candidates', interfaceCandidateSummary.candidate_count], [zh ? '待创建' : 'To create', interfaceCandidateSummary.to_create_count], [zh ? '已存在' : 'Existing', interfaceCandidateSummary.existing_count], [zh ? '接口 IP' : 'Interface IPs', interfaceCandidateSummary.interface_count], [zh ? '范围待确认' : 'Scope needs confirmation', interfaceCandidateSummary.vrf_pending_count]].map(([label, value]) => (
              <div key={String(label)} className="rounded-xl border border-gray-100 bg-gray-50/70 px-3 py-2.5">
                <div className="text-[10px] font-semibold text-gray-500">{label}</div>
                <div className="mt-0.5 text-sm font-extrabold tabular-nums text-gray-800">{Number(value).toLocaleString()}</div>
              </div>
            ))}
          </div>
          {selectedInterfaceCandidates.size > 0 && (
            <section aria-label={zh ? '批量确认接口候选地址空间' : 'Bulk interface candidate address-space assignment'} className="space-y-3 rounded-2xl border border-cyan-100 bg-cyan-50/50 p-3.5">
              <div>
                <div className="text-xs font-bold text-gray-800">{zh ? `已选 ${selectedInterfaceCandidates.size} 个候选；其中 ${selectedInterfacePendingScopeCandidates.length} 个待确认地址空间` : `${selectedInterfaceCandidates.size} candidates selected; ${selectedInterfacePendingScopeCandidates.length} need address-space confirmation`}</div>
                <p className="mt-1 text-[10px] leading-relaxed text-gray-600">{zh ? '仅对本次勾选的候选项生效（含 VRF 的候选需选对应 VRF 空间）。' : 'Applies to selected candidates in this import only.'}</p>
              </div>
              {selectedInterfaceCommonVrfSpaces.length > 0 && (
                <div className="grid gap-2 sm:grid-cols-[minmax(180px,1fr)_auto] sm:items-end">
                  <label className="block text-[10px] font-semibold text-gray-700">
                    <span>{zh ? '统一选择待确认候选的 VRF 地址空间' : 'Choose one VRF space for the selected pending candidates'}</span>
                    <select aria-label={zh ? '批量目标 VRF 地址空间' : 'Bulk target VRF address space'} value={bulkInterfaceSpaceId} onChange={(e) => setBulkInterfaceSpaceId(e.target.value)} disabled={addressSpacesLoading || Boolean(addressSpacesError) || interfaceCandidatesLoading || interfaceGenerationLoading || Boolean(interfaceGenerationError)} className="mt-1 block w-full rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs font-normal text-gray-700 disabled:opacity-50">
                      <option value="">{zh ? '请选择 VRF 地址空间' : 'Select a VRF address space'}</option>
                      {selectedInterfaceCommonVrfSpaces.map((s) => <option key={s.id} value={s.id}>{addressSpaceOptionLabel(s, zh)}</option>)}
                    </select>
                  </label>
                  <button type="button" onClick={applyBulkInterfaceSpace} disabled={!bulkInterfaceSpaceId || !selectedInterfaceCommonVrfSpaces.some((s) => s.id === bulkInterfaceSpaceId) || addressSpacesLoading || Boolean(addressSpacesError) || interfaceCandidatesLoading || interfaceGenerationLoading || Boolean(interfaceGenerationError)} className="rounded-lg border border-cyan-200 bg-white px-3 py-2 text-[10px] font-bold text-cyan-800 hover:bg-cyan-100 disabled:opacity-50">{zh ? `应用到已选待确认项 (${selectedInterfacePendingScopeCandidates.length})` : `Apply to selected pending items (${selectedInterfacePendingScopeCandidates.length})`}</button>
                </div>
              )}
              {selectedInterfaceUnscopedCandidates.length > 0 && (
                <div className="grid gap-2 rounded-xl border border-amber-200 bg-white/80 p-3 sm:grid-cols-[minmax(180px,1fr)_auto] sm:items-end">
                  {selectedInterfaceCommonGlobalSpaces.length === 1 ? (
                    <div className="text-[10px] font-semibold text-amber-900">
                      <span>{zh ? `确认以下 ${selectedInterfaceUnscopedCandidates.length} 个无 VRF 候选使用唯一可用的 Global 空间：` : `Confirm these ${selectedInterfaceUnscopedCandidates.length} candidates have no VRF and use the only available Global space:`}</span>
                      <div className="mt-1 rounded-lg border border-amber-200 bg-white px-3 py-2 text-xs font-normal text-gray-700">{addressSpaceOptionLabel(selectedInterfaceCommonGlobalSpaces[0], zh)}</div>
                    </div>
                  ) : selectedInterfaceCommonGlobalSpaces.length > 1 ? (
                    <label className="block text-[10px] font-semibold text-amber-900">
                      <span>{zh ? `确认以下 ${selectedInterfaceUnscopedCandidates.length} 个无 VRF 候选使用 Global：选择目标全局地址空间` : `Confirm these ${selectedInterfaceUnscopedCandidates.length} candidates have no VRF: choose the target Global space`}</span>
                      <select aria-label={zh ? '无 VRF 候选的目标 Global 地址空间' : 'Target Global address space for candidates without VRF'} value={bulkGlobalInterfaceSpaceId} onChange={(e) => setBulkGlobalInterfaceSpaceId(e.target.value)} disabled={addressSpacesLoading || Boolean(addressSpacesError) || interfaceCandidatesLoading || interfaceGenerationLoading || Boolean(interfaceGenerationError)} className="mt-1 block w-full rounded-lg border border-amber-200 bg-white px-3 py-2 text-xs font-normal text-gray-700 disabled:opacity-50">
                        <option value="">{zh ? '请选择具体 Global 地址空间' : 'Select a specific Global address space'}</option>
                        {selectedInterfaceCommonGlobalSpaces.map((s) => <option key={s.id} value={s.id}>{addressSpaceOptionLabel(s, zh)}</option>)}
                      </select>
                    </label>
                  ) : (
                    <div className="text-[10px] font-semibold text-amber-900">
                      {activeGlobalInterfaceSpaces.length === 0 ? (zh ? '当前没有可用的 Global 地址空间。请先使用上方“创建全局空间”入口创建并刷新列表，再确认无 VRF。' : 'No active Global space is available. Create one with the “Create global space” control above and refresh before confirming no VRF.') : (zh ? '没有一个 Global 同时属于全部已选候选的安全租户。请按租户分批选择，或逐项指定地址空间。' : 'No Global space belongs to every selected candidate tenant. Select candidates by tenant or assign spaces individually.')}
                    </div>
                  )}
                  <button type="button" onClick={confirmUnscopedCandidatesUseGlobal} disabled={(selectedInterfaceCommonGlobalSpaces.length === 0 || (selectedInterfaceCommonGlobalSpaces.length > 1 && !selectedInterfaceCommonGlobalSpaces.some((s) => s.id === bulkGlobalInterfaceSpaceId))) || addressSpacesLoading || Boolean(addressSpacesError) || interfaceCandidatesLoading || interfaceGenerationLoading || Boolean(interfaceGenerationError)} className="rounded-lg bg-amber-600 px-3 py-2 text-[10px] font-bold text-white hover:bg-amber-700 disabled:opacity-50">{zh ? `确认无 VRF，使用 Global 并应用 (${selectedInterfaceUnscopedCandidates.length})` : `Confirm no VRF, use Global and apply (${selectedInterfaceUnscopedCandidates.length})`}</button>
                  <p className="text-[10px] leading-relaxed text-amber-800 sm:col-span-2">{zh ? `必须明确确认无 VRF 并使用 Global${selectedInterfaceCommonGlobalSpaces.length > 1 ? '；存在多个可用 Global 时需选择目标。' : '。'}已知 VRF 的候选不会被此操作覆盖。` : `Explicitly confirm no VRF and use Global${selectedInterfaceCommonGlobalSpaces.length > 1 ? '; choose the target from the available Global spaces.' : '.'} Candidates with a known VRF are excluded from this action.`}</p>
                </div>
              )}
            </section>
          )}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap gap-1.5" role="tablist" aria-label={zh ? '候选状态筛选' : 'Candidate status filter'}>
              {([['to_create', zh ? '待创建' : 'To create', interfaceCandidateSummary.to_create_count], ['existing', zh ? '已存在' : 'Existing', interfaceCandidateSummary.existing_count], ['scope_pending', zh ? '范围待确认' : 'Scope needs confirmation', interfaceCandidateSummary.vrf_pending_count], ['all', zh ? '全部候选' : 'All candidates', interfaceCandidateSummary.candidate_count]] as Array<[InterfaceCandidateFilter, string, number]>).map(([status, label, count]) => (
                <button key={status} type="button" role="tab" aria-selected={interfaceCandidateFilter === status} disabled={interfaceGenerationLoading} onClick={() => { setInterfaceCandidateFilter(status); void loadInterfaceCandidates(1, status); }} className={`rounded-lg px-3 py-2 text-[11px] font-bold transition-colors disabled:opacity-50 ${interfaceCandidateFilter === status ? 'bg-cyan-50 text-cyan-700 ring-1 ring-cyan-200' : 'text-gray-500 hover:bg-gray-50'}`}>{label} <span className="ml-1 tabular-nums opacity-75">{count.toLocaleString()}</span></button>
              ))}
            </div>
            <div className="flex items-center gap-2 text-[10px] text-gray-500">
              <span>{interfaceCandidatesLoading ? (zh ? '正在更新候选项…' : 'Updating candidates…') : (zh ? `当前筛选 ${interfaceCandidatePage.filtered_count.toLocaleString()} 项` : `${interfaceCandidatePage.filtered_count.toLocaleString()} filtered`)}</span>
              <button type="button" onClick={selectVisibleInterfaceCandidates} disabled={interfaceCandidates.length === 0 || interfaceCandidatesLoading || interfaceGenerationLoading} className="rounded-lg border border-gray-200 px-2.5 py-1.5 font-semibold text-gray-600 hover:bg-gray-50 disabled:opacity-50">{interfaceCandidates.length > 0 && interfaceCandidates.every((c) => selectedInterfaceCandidates.has(c.candidate_id)) ? (zh ? '取消本页选择' : 'Clear page selection') : (zh ? '选择本页' : 'Select page')}</button>
            </div>
          </div>
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
            <label className="relative min-w-0 flex-1">
              <Search size={14} aria-hidden="true" className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" />
              <input type="search" aria-label={zh ? '搜索接口候选网段' : 'Search interface prefix candidates'} value={interfaceCandidateSearchInput} maxLength={120} placeholder={zh ? '按网段、IP、设备或接口搜索' : 'Search by prefix, IP, device, or interface'} onChange={(e) => setInterfaceCandidateSearchInput(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); runInterfaceSearch(interfaceCandidateSearchInput.trim()); } }} disabled={interfaceGenerationLoading} className="h-9 w-full rounded-lg border border-gray-200 bg-white pl-9 pr-3 text-xs outline-none focus:border-cyan-400" />
            </label>
            <div className="flex shrink-0 gap-2">
              <button type="button" onClick={() => runInterfaceSearch(interfaceCandidateSearchInput.trim())} disabled={interfaceCandidatesLoading || interfaceGenerationLoading} className="rounded-lg bg-cyan-600 px-3 py-2 text-[11px] font-bold text-white hover:bg-cyan-700 disabled:opacity-50">{zh ? '搜索' : 'Search'}</button>
              {(interfaceCandidateSearch || interfaceCandidateSearchInput) && <button type="button" onClick={() => { setInterfaceCandidateSearchInput(''); runInterfaceSearch(''); }} disabled={interfaceCandidatesLoading || interfaceGenerationLoading} className="rounded-lg border border-gray-200 px-3 py-2 text-[11px] font-semibold text-gray-600 hover:bg-gray-50 disabled:opacity-50">{zh ? '清除' : 'Clear'}</button>}
            </div>
          </div>
          <div className="min-h-[220px] overflow-x-auto rounded-2xl border border-gray-100">
            <div className="grid min-w-[650px] grid-cols-[42px_minmax(220px,1fr)_72px_72px_minmax(160px,0.8fr)_100px] gap-3 bg-gray-50 px-4 py-3 text-[10px] font-bold uppercase text-gray-400">
              <span aria-label={zh ? '选择' : 'Select'} /><span>{zh ? '精确候选网段与接口样例' : 'Exact candidate prefix and interface samples'}</span>
              <span>{zh ? '接口数' : 'Interfaces'}</span><span>{zh ? 'IP 数' : 'IPs'}</span><span>{zh ? '地址空间' : 'Address space'}</span><span>{zh ? '状态' : 'Status'}</span>
            </div>
            {interfaceCandidatesLoading && interfaceCandidates.length === 0 ? (
              <div role="status" className="py-16 text-center text-xs font-semibold text-gray-400">{zh ? '正在读取接口候选项…' : 'Loading interface candidates…'}</div>
            ) : interfaceCandidates.length === 0 ? (
              <div className="py-16 text-center text-xs text-gray-400">
                {interfaceCandidateSummary.candidate_count === 0 && interfaceCandidateSummary.interface_count === 0 ? (zh ? '没有可生成的接口 IP。请先完成接口采集。' : 'No interface IP candidates. Run interface collection first.')
                  : interfaceCandidateSummary.candidate_count === 0 ? (zh ? `已读取 ${interfaceCandidateSummary.interface_count} 个接口 IP，但没有可生成的网段。请查看下方未纳入原因。` : `${interfaceCandidateSummary.interface_count} interface IPs were read, but none can be generated. Review the skipped reasons below.`)
                  : (zh ? '此状态下没有候选网段。' : 'No candidates match this status.')}
              </div>
            ) : (
              <div className="max-h-[340px] min-w-[650px] overflow-y-auto">
                {interfaceCandidates.map((c) => {
                  const needsManual = interfaceCandidateNeedsManualSpace(c), resolved = interfaceCandidateHasResolvedSpace(c);
                  const spaceObj = addressSpaces.find((i) => i.id === interfaceCandidateAddressSpaceId(c));
                  return (
                    <div key={c.candidate_id} className="grid min-w-[650px] grid-cols-[42px_minmax(220px,1fr)_72px_72px_minmax(160px,0.8fr)_100px] items-center gap-3 border-t border-gray-100 px-4 py-3 hover:bg-cyan-50/30">
                      <input aria-label={`${zh ? '选择网段' : 'Select prefix'} ${c.prefix}`} type="checkbox" checked={selectedInterfaceCandidates.has(c.candidate_id)} onChange={() => toggleInterfaceCandidate(c)} disabled={interfaceCandidatesLoading || interfaceGenerationLoading || Boolean(interfaceGenerationError)} className="rounded border-gray-300 text-cyan-600 focus:ring-cyan-500" />
                      <div className="min-w-0">
                        <div className="truncate font-mono text-xs font-bold text-gray-800 sm:text-sm">{c.prefix}</div>
                        {!!c.observed_vrf_keys?.length && <div className="mt-0.5 break-words text-[10px] text-gray-600">{zh ? '设备 VRF' : 'Device VRF'} {c.observed_vrf_keys.join(', ')}</div>}
                        <div className="mt-1 space-y-0.5 text-[10px] text-gray-500">
                          {c.interfaces.slice(0, 3).map((item, i) => <div key={`${item.interface_id}-${i}`} className="truncate">{item.device_name} · {item.interface_name} · {item.address}</div>)}
                          {c.interface_count > c.interfaces.length && <div className="text-gray-400">{zh ? `另有 ${c.interface_count - c.interfaces.length} 个接口` : `${c.interface_count - c.interfaces.length} more interfaces`}</div>}
                        </div>
                      </div>
                      <span className="text-xs tabular-nums text-gray-600">{c.interface_count.toLocaleString()}</span>
                      <span className="text-xs tabular-nums text-gray-600">{c.ip_count.toLocaleString()}</span>
                      {needsManual && interfaceCandidateVrfKeys(c).length > 0 && !addressSpacesLoading && !addressSpacesError && interfaceCandidateSpaceOptions(c).length === 0 ? (
                        <a href={`/ipam/routing-contexts?device_id=${encodeURIComponent(c.interfaces[0]?.device_id || '')}`} className="text-[10px] font-semibold text-cyan-700 underline">{zh ? '配置设备上下文映射' : 'Configure device context mapping'}</a>
                      ) : needsManual ? (
                        <select aria-label={`${zh ? '为' : 'Choose address space for'} ${c.prefix}`} value={selectedInterfaceSpaces[c.candidate_id] || c.address_space_id || ''} onChange={(e) => { setSelectedInterfaceSpaces((cur) => ({ ...cur, [c.candidate_id]: e.target.value })); setInterfaceGenerationScopeError(''); }} disabled={addressSpacesLoading || Boolean(addressSpacesError) || interfaceCandidatesLoading || interfaceGenerationLoading} className="min-w-0 rounded-lg border border-amber-200 bg-white px-2 py-1.5 text-[10px] text-gray-700">
                          <option value="">{zh ? '请选择地址空间' : 'Select address space'}</option>
                          {interfaceCandidateSpaceOptions(c).map((i) => <option key={i.id} value={i.id}>{addressSpaceOptionLabel(i, zh)}</option>)}
                        </select>
                      ) : (
                        <span className="truncate text-[10px] text-gray-600">{spaceObj ? addressSpaceOptionLabel(spaceObj, zh) : (zh ? '地址空间待配置' : 'Address space pending')}</span>
                      )}
                      <span className={`inline-flex items-center gap-1 text-[10px] font-bold ${c.status === 'existing' ? 'text-emerald-600' : c.status === 'scope_pending' && !resolved ? 'text-amber-600' : 'text-cyan-600'}`}>
                        {c.status === 'existing' || (c.status === 'scope_pending' && resolved) ? <Check size={13} /> : c.status === 'scope_pending' ? <AlertTriangle size={13} /> : <Plus size={13} />}
                        {c.status === 'existing' ? (zh ? '已存在' : 'Existing') : c.status === 'scope_pending' && resolved ? (zh ? '本次已确认 · 待生成' : 'Confirmed for this run · Ready to generate') : c.status === 'scope_pending' ? (zh ? '归属待确认' : 'Scope review') : (zh ? '待创建' : 'To create')}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
          <div className="flex items-center justify-between gap-3 text-[10px] text-gray-500">
            <span>{zh ? `第 ${interfaceCandidatePage.page} / ${Math.max(interfaceCandidatePage.total_pages, 1)} 页` : `Page ${interfaceCandidatePage.page} of ${Math.max(interfaceCandidatePage.total_pages, 1)}`}</span>
            <div className="flex items-center gap-2">
              <button type="button" onClick={() => void loadInterfaceCandidates(interfaceCandidatePage.page - 1)} disabled={interfaceCandidatesLoading || interfaceGenerationLoading || interfaceCandidatePage.page <= 1} className="rounded-lg border border-gray-200 px-3 py-1.5 font-semibold hover:bg-gray-50 disabled:opacity-40">{zh ? '上一页' : 'Previous'}</button>
              <button type="button" onClick={() => void loadInterfaceCandidates(interfaceCandidatePage.page + 1)} disabled={interfaceCandidatesLoading || interfaceGenerationLoading || interfaceCandidatePage.page >= interfaceCandidatePage.total_pages} className="rounded-lg border border-gray-200 px-3 py-1.5 font-semibold hover:bg-gray-50 disabled:opacity-40">{zh ? '下一页' : 'Next'}</button>
            </div>
          </div>
          {(interfaceCandidateSummary.skipped_count > 0 || interfaceSkipped.length > 0) && (
            <div className="rounded-2xl border border-amber-200/70 bg-amber-50/60 p-3.5 text-xs text-amber-800">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 font-bold"><AlertTriangle size={14} className="text-amber-500" /><span>{zh ? `${interfaceCandidateSummary.skipped_count.toLocaleString()} 个接口未纳入，显示 ${interfaceSkipped.length} 条样例` : `${interfaceCandidateSummary.skipped_count.toLocaleString()} interfaces skipped; showing ${interfaceSkipped.length} examples`}</span></div>
                {interfaceSkipped.length > 0 && <button type="button" onClick={() => setShowSkippedDetails(!showSkippedDetails)} className="text-[10px] font-semibold text-amber-700 underline">{showSkippedDetails ? (zh ? '收起样例' : 'Hide examples') : (zh ? '查看样例' : 'Show examples')}</button>}
              </div>
              {showSkippedDetails && interfaceSkipped.length > 0 && (
                <div className="mt-2 max-h-28 space-y-1 overflow-y-auto pr-1">
                  {interfaceSkipped.slice(0, 10).map((item, i) => (
                    <div key={`${item.device_name}-${item.interface_name}-${i}`} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-100/60 bg-white/70 p-1.5 text-[10px]">
                      <span className="font-semibold text-slate-700">{item.device_name}/{item.interface_name}{item.address ? ` · ${item.address}` : ''}</span>
                      <span className="font-medium text-amber-700">{item.reason}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      </CrudModal>
      <CrudModal open={showGenerateAllPendingConfirm} onClose={() => setShowGenerateAllPendingConfirm(false)} title={zh ? '生成全部待创建网段？' : 'Generate all pending prefixes?'} size="sm" language={language} submitting={interfaceGenerationLoading} submitLabel={interfaceGenerationLoading ? (zh ? '处理中…' : 'Processing…') : (zh ? '确认生成全部' : 'Confirm all')} submitDisabled={Boolean(interfaceGenerationError) || interfaceCandidateSummary.to_create_count === 0} onSubmit={() => void generateFromInterfaces(true)}>
        <p className="text-xs leading-relaxed text-gray-600">{zh ? `将处理全部 ${interfaceCandidateSummary.to_create_count.toLocaleString()} 个范围已明确的待创建候选网段，并按原始 CIDR 登记接口 IP。待确认范围和已有网段不包含在全量操作中。` : `This will process all ${interfaceCandidateSummary.to_create_count.toLocaleString()} pending candidates with resolved address spaces and register their interface IPs using the exact CIDRs. Scope-pending and existing prefixes are excluded.`}</p>
      </CrudModal>
      {interfaceImportReviewRequest && (
        <InterfaceImportReview
          request={interfaceImportReviewRequest}
          spaceLabels={Object.fromEntries(addressSpaces.map((s) => [s.id, s.kind === 'global' ? (zh ? '全局（无 VRF）' : 'Global (no VRF)') : `VRF: ${s.name || s.vrf_id || s.id}`]))}
          zh={zh} submitting={interfaceGenerationLoading} generationError={interfaceGenerationError}
          onBack={() => setInterfaceImportReviewRequest(null)} onConfirm={(req) => void generateFromInterfaces(false, req)}
        />
      )}
      <CrudModal open={showAddEdit} onClose={() => { setShowAddEdit(false); setEditingPrefix(null); }} title={editingPrefix ? (zh ? '编辑网段' : 'Edit Prefix') : (zh ? '新增网段' : 'Add Prefix')} description={zh ? '先选择明确的地址空间并填写 CIDR；站点只记录位置，不会推断地址空间。' : 'Select an explicit address space and enter the CIDR. Site records location and never determines the address space.'} size="lg" language={language} error={errorMsg || null} submitting={isSaving} submitLabel={isSaving ? (zh ? '保存中…' : 'Saving…') : (zh ? '确定保存' : 'Save')} onSubmit={handleSave}>
        <div className="space-y-4">
          <section className="space-y-2 rounded-2xl border border-cyan-100 bg-cyan-50/30 p-3.5" aria-label={zh ? '前缀地址空间' : 'Prefix address space'}>
            <label className="block text-[10px] font-bold uppercase tracking-wider text-cyan-800">
              {zh ? '所属地址空间 *' : 'Address space *'}
              <select aria-label={zh ? '所属地址空间' : 'Address space'} value={form.address_space_id} onChange={(e) => { const s = addressSpaces.find((i) => i.id === e.target.value); setForm((c) => ({ ...c, address_space_id: e.target.value, vrf_id: s?.vrf_id || '' })); }} disabled={addressSpacesLoading || Boolean(editingPrefix)} className="mt-1.5 h-10 w-full rounded-xl border border-cyan-100 bg-white px-3 text-xs font-medium text-gray-800 disabled:cursor-not-allowed disabled:bg-gray-100">
                <option value="">{addressSpacesLoading ? (zh ? '正在加载地址空间…' : 'Loading address spaces…') : (zh ? '请选择，不会自动推断' : 'Select explicitly; no scope is inferred')}</option>
                {activeAddressSpaces.map((i) => <option key={i.id} value={i.id}>{addressSpaceOptionLabel(i, zh)}</option>)}
              </select>
            </label>
            {addressSpacesError && <p role="alert" className="text-[10px] font-medium text-rose-700">{addressSpacesError}</p>}
            {!addressSpacesError && activeAddressSpaces.length === 0 && !addressSpacesLoading && <p role="status" className="text-[10px] text-amber-800">{zh ? '当前没有可选地址空间。创建一个全局空间，或先在 CMDB 中创建 VRF。' : 'No address spaces are available. Create a global space or add a VRF in CMDB.'}</p>}
            {form.address_space_id && (() => {
              const sel = addressSpaces.find((i) => i.id === form.address_space_id);
              return <p className="text-[10px] text-gray-600">{sel?.kind === 'vrf' ? (zh ? `VRF：${sel.vrf_name || form.vrf_id || '—'}；物理站点只表示位置，不参与地址空间判定。` : `VRF: ${sel.vrf_name || form.vrf_id || '—'}; site records location only.`) : (zh ? '已明确选择独立全局地址空间；物理站点只表示位置，不参与地址空间判定。' : 'An explicit global address space is selected. Site records location only.')}</p>;
            })()}
            {!editingPrefix && (
              <div className="flex flex-col gap-2 sm:flex-row">
                <input aria-label={zh ? '新全局地址空间名称' : 'New global address-space name'} value={globalSpaceName} onChange={(e) => setGlobalSpaceName(e.target.value)} placeholder={zh ? '需要新的独立全局域时输入名称' : 'Name a new independent global space'} className="min-w-0 flex-1 rounded-lg border border-gray-200 bg-white px-3 py-2 text-[11px]" />
                <button type="button" onClick={() => void createGlobalAddressSpace()} disabled={globalSpaceCreating || !globalSpaceName.trim()} className="rounded-lg border border-cyan-200 bg-white px-3 py-2 text-[11px] font-semibold text-cyan-700 hover:bg-cyan-50 disabled:opacity-50">{globalSpaceCreating ? (zh ? '创建中…' : 'Creating…') : (zh ? '创建全局空间' : 'Create global space')}</button>
              </div>
            )}
            {editingPrefix && !editingPrefix.address_space_id && <p role="status" className="text-[10px] text-amber-800">{zh ? '此旧网段的地址空间尚未确认。普通编辑不会替它选择全局域，请使用列表中的“确认地址空间”操作。' : 'This legacy prefix has no confirmed address space. Regular editing will not assign a global domain; use “Resolve address space” from the list.'}</p>}
          </section>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="space-y-1.5 sm:col-span-2">
              <label className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '前缀/CIDR网段 *' : 'Prefix / CIDR *'}</label>
              <input type="text" value={form.prefix} onChange={(e) => {
                const val = e.target.value;
                setForm((prev) => {
                  const next = { ...prev, prefix: val }, m = val.match(/\/(\d{1,3})\s*$/);
                  if (m && prev.network_type === 'server') { const len = parseInt(m[1], 10), isV6 = val.includes(':'); if ((!isV6 && (len === 30 || len === 31)) || (isV6 && len === 127)) next.network_type = 'transit'; }
                  return next;
                });
              }} placeholder="e.g. 10.1.1.0/24" disabled={editingPrefix !== null} className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 outline-none focus:border-cyan-400 focus:bg-white font-medium bg-gray-50/50" />
              <button type="button" onClick={() => setShowIpPlanningHelper((v) => !v)} disabled={!usableIpDetails} aria-expanded={showIpPlanningHelper && !!usableIpDetails} className="mt-1 inline-flex items-center gap-2 rounded-lg border border-cyan-100 bg-cyan-50/50 px-3 py-2 text-[11px] font-semibold text-cyan-700 hover:bg-cyan-50 disabled:border-gray-100 disabled:bg-gray-50 disabled:text-gray-400">
                <Info size={13} />
                <span>{usableIpDetails ? (showIpPlanningHelper ? (zh ? '收起 IP 规划助手' : 'Hide IP planning helper') : (zh ? '查看 IP 规划助手' : 'View IP planning helper')) : (zh ? '输入有效 CIDR 后可查看 IP 规划' : 'Enter a valid CIDR to view IP planning')}</span>
                {usableIpDetails && <ChevronDown size={13} className={`transition-transform ${showIpPlanningHelper ? 'rotate-180' : ''}`} />}
              </button>
              {showIpPlanningHelper && usableIpDetails && (
                <div className="p-4 bg-cyan-50/30 rounded-2xl border border-cyan-500/10 mt-1 space-y-3">
                  <div className="flex items-center justify-between text-[10px] font-bold">
                    <span className="text-cyan-600 uppercase tracking-wider flex items-center gap-1.5"><Info size={12} />{zh ? '网段 IP 规划助手' : 'Subnet IP Allocator Helper'}</span>
                    <span className="text-gray-500 bg-gray-100 px-2 py-0.5 rounded-md">{usableIpDetails.isV6 ? 'IPv6' : 'IPv4'}</span>
                  </div>
                  <div className="flex flex-wrap gap-4 text-[10px] font-semibold text-gray-600 bg-white/60 p-2.5 rounded-xl border border-black/5">
                    <label className="flex items-center gap-2 cursor-pointer"><input type="checkbox" checked={excludeNetBroadcast} onChange={(e) => setExcludeNetBroadcast(e.target.checked)} className="rounded border-gray-300 text-cyan-600" />{zh ? '排除网络与广播地址 (首尾 IP)' : 'Exclude Network & Broadcast (First/Last IP)'}</label>
                    <label className={`flex items-center gap-2 ${!usableIpDetails.hasGateway ? 'opacity-50' : 'cursor-pointer'}`}><input type="checkbox" checked={excludeGateway} disabled={!usableIpDetails.hasGateway} onChange={(e) => setExcludeGateway(e.target.checked)} className="rounded border-gray-300 text-cyan-600" />{zh ? '排除默认网关' : 'Exclude Default Gateway'}</label>
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[10px]">
                    {[[zh ? '总 IP 数量' : 'Total IPs', usableIpDetails.total === -1 ? (zh ? '海量' : 'Massive') : usableIpDetails.total.toLocaleString()], [zh ? '网络/首地址' : 'Network/First IP', usableIpDetails.networkIp], [zh ? '广播/尾地址' : 'Broadcast/Last IP', usableIpDetails.broadcastIp], [zh ? '默认网关' : 'Default Gateway', usableIpDetails.hasGateway ? usableIpDetails.gatewayIp : (zh ? '未配置' : 'Not configured')]].map(([label, val]) => (
                      <div key={label} className="p-2 bg-white/40 rounded-lg border border-black/5 flex flex-col"><span className="text-gray-400 font-medium">{label}</span><span className="font-mono font-bold text-gray-800 mt-0.5">{val}</span></div>
                    ))}
                  </div>
                  <div className="p-3 bg-gradient-to-r from-cyan-500/10 to-blue-500/10 rounded-xl border border-cyan-500/20 flex flex-col sm:flex-row justify-between sm:items-center gap-2">
                    <div><span className="text-[10px] text-gray-500 font-bold block">{zh ? '可用主机 IP 范围' : 'Usable Host Range'}</span><span className="font-mono text-xs font-bold text-gray-700 mt-0.5 block">{usableIpDetails.usableRangeStr}</span></div>
                    <div className="text-right"><span className="text-[10px] text-gray-500 font-bold block">{zh ? '最终可用 IP 数量' : 'Final Usable IPs'}</span><span className="text-sm font-extrabold text-cyan-600 block">{usableIpDetails.usable === -1 ? (zh ? '海量' : 'Massive') : `${usableIpDetails.usable.toLocaleString()} 个`}</span></div>
                  </div>
                </div>
              )}
            </div>
            <div className="space-y-1.5">
              <label className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '网络用途 (Role)' : 'Network Role'}</label>
              <select value={form.network_type} onChange={(e) => setForm({ ...form, network_type: e.target.value })} className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 outline-none focus:border-cyan-400 focus:bg-white font-medium bg-gray-50/50">
                {Object.entries(NETWORK_TYPES).filter(([k]) => k !== 'user').map(([k, v]) => <option key={k} value={k}>{zh ? v.labelZh : v.label}</option>)}
              </select>
            </div>
            {!editingPrefix && (
              <div className="sm:col-span-2">
                <button type="button" aria-expanded={showSubnetRecommendation} onClick={() => setShowSubnetRecommendation((v) => !v)} className="flex w-full items-center justify-between rounded-xl border border-gray-200 bg-gray-50 px-4 py-3 text-left text-xs font-semibold text-gray-600 hover:bg-gray-100">
                  <span>{zh ? '父网段切分推荐（可选）' : 'Parent subnet recommendation (optional)'}</span><ChevronDown size={15} className={`text-gray-400 transition-transform ${showSubnetRecommendation ? 'rotate-180' : ''}`} />
                </button>
                {showSubnetRecommendation && (
                  <div className="mt-2 space-y-3 rounded-2xl border border-gray-200 bg-gray-50 p-4">
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      <select value={parentSubnetId} onChange={(e) => setParentSubnetId(e.target.value)} className="w-full rounded-xl border border-gray-200 bg-white px-3 py-2 text-xs">
                        <option value="">{zh ? '— 选择父网段 —' : '— Select parent —'}</option>
                        {parentPrefixes.map((p) => <option key={p.id} value={p.id}>{p.prefix} {p.name ? `(${p.name})` : ''}</option>)}
                      </select>
                      <div className="flex gap-2">
                        <input type="number" value={desiredPrefixLen} onChange={(e) => setDesiredPrefixLen(parseInt(e.target.value, 10) || 24)} min={1} max={128} className="w-24 rounded-xl border border-gray-200 bg-white px-3 py-2 text-xs" />
                        <button type="button" onClick={handleGetSuggestedPrefix} className="flex-1 rounded-xl bg-cyan-500 px-3 py-2 text-[10px] font-bold text-white hover:bg-cyan-600">{zh ? '推荐可用网段' : 'Find available subnet'}</button>
                      </div>
                    </div>
                  </div>
                )}
              </div>
            )}
            <div className="space-y-1.5">
              <label className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '网段名称' : 'Name'}</label>
              <input type="text" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder={zh ? '可选识别名称；留空使用 CIDR' : 'Optional label; leave blank to use the CIDR'} className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 outline-none focus:border-cyan-400 focus:bg-white font-medium bg-gray-50/50" />
            </div>
            <div className="space-y-1.5">
              <label className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '默认网关 IP（可选）' : 'Default gateway IP (optional)'}</label>
              <input type="text" value={form.gateway} onChange={(e) => setForm({ ...form, gateway: e.target.value })} placeholder="e.g. 10.1.1.1" className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 outline-none focus:border-cyan-400 focus:bg-white font-medium bg-gray-50/50" />
            </div>
            <div className="space-y-1.5">
              <label className="text-[10px] font-bold uppercase tracking-wider text-gray-500 ml-1">{zh ? '网关设备' : 'Gateway Device'}</label>
              <div className="relative">
                <Search size={13} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" />
                <input type="search" value={gatewayDeviceSearch} onChange={(e) => setGatewayDeviceSearch(e.target.value)} placeholder={zh ? '搜索设备名或管理 IP 过滤下拉列表…' : 'Filter devices by hostname or IP…'} className="w-full pl-8 pr-3 py-1.5 text-xs rounded-lg border border-gray-200 bg-white outline-none focus:border-cyan-400" />
              </div>
              <select value={form.gateway_device_id} onChange={(e) => {
                const eps = e.target.value ? (gatewayCandidates?.endpoints.filter((ep) => ep.device_id === e.target.value) || []) : [];
                applyGatewaySelection(e.target.value, eps.length === 1 ? eps[0] : null);
              }} className="w-full px-3 py-2 text-xs rounded-lg border border-gray-200 outline-none focus:border-cyan-400 focus:bg-white font-medium bg-gray-50/70">
                <option value="">{zh ? '未绑定' : 'None'}</option>
                {form.gateway_device_id && !devices.some((d: any) => String(d.id) === form.gateway_device_id) && !gatewayCandidateDevices.some((ep) => ep.device_id === form.gateway_device_id) && (
                  <option value={form.gateway_device_id}>{gatewayCandidates?.selected?.device_id === form.gateway_device_id ? gatewayCandidates.selected.device_name || form.gateway_device_id : form.gateway_device_id}</option>
                )}
                {filteredDevices.map((d: any) => <option key={d.id} value={d.id}>{d.hostname} ({d.ip_address})</option>)}
                {gatewayCandidateDevices.filter((ep) => !devices.some((d: any) => String(d.id) === ep.device_id)).map((ep) => <option key={ep.device_id} value={ep.device_id || ''}>{gatewayCandidateEndpointLabel(ep, zh)}</option>)}
              </select>
              {(gatewayCandidatesLoading || gatewayCandidatesError || gatewayCandidates) && (
                <div role={gatewayCandidatesError ? 'alert' : 'status'} aria-live="polite" className={`rounded-lg border px-3 py-2 text-[10px] leading-relaxed ${gatewayCandidatesError ? 'border-rose-200 bg-rose-50 text-rose-700' : gatewayCandidates?.status === 'matched' ? 'border-emerald-200 bg-emerald-50 text-emerald-800' : 'border-amber-200 bg-amber-50 text-amber-900'}`}>
                  <p>{gatewayCandidatesError || (gatewayCandidatesLoading ? (zh ? '正在匹配网关候选设备…' : 'Checking gateway candidates…') : gatewayCandidateStatusMessage(gatewayCandidates as GatewayCandidateResponse, gatewayBindingSourceRef.current, zh))}</p>
                  {gatewayCandidates && gatewayCandidates.endpoints.length > 0 && (
                    <div className="mt-1.5 flex flex-wrap gap-1.5">
                      {gatewayCandidates.endpoints.map((ep) => (
                        <button key={`${ep.device_id || ep.device_name}-${ep.interface_name}-${ep.address || ep.ip_address || ''}`} type="button" disabled={!ep.device_id} onClick={() => { if (ep.device_id) applyGatewaySelection(ep.device_id, ep); }} className="inline-flex items-center gap-1 rounded-md border border-amber-300 bg-white px-2 py-0.5 text-[10px] font-semibold text-amber-900 hover:bg-amber-100 disabled:opacity-50">
                          <span>{gatewayCandidateEndpointLabel(ep, zh)}</span><span className="text-cyan-700">{zh ? '· 绑定' : '· Bind'}</span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
            <div className="sm:col-span-2">
              <details className="overflow-hidden rounded-2xl border border-gray-200 bg-gray-50/60">
                <summary className="flex cursor-pointer list-none items-center justify-between gap-3 px-4 py-3 text-xs font-bold text-gray-700">
                  <span>{zh ? '高级设置' : 'Advanced settings'}</span>
                  <span className="text-[10px] font-medium text-gray-400">{zh ? '作用域、状态、描述与追踪' : 'Scope, status, description and traceability'}</span>
                </summary>
                <div className="grid grid-cols-1 gap-4 border-t border-gray-100 p-4 sm:grid-cols-2">
                  <div className="space-y-1.5">
                    <label className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '已保存的接口关联 ID' : 'Saved interface association ID'}</label>
                    <div className="w-full rounded-xl border border-gray-200 bg-gray-100/70 px-4 py-2.5 font-mono text-xs text-gray-500" aria-readonly="true">{form.gateway_interface_id || (zh ? '无' : 'None')}</div>
                  </div>
                  <div className="space-y-1.5">
                    <label className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '关联VLAN' : 'VLAN'}</label>
                    <select value={form.vlan_id} onChange={(e) => { vlanAutoResolvedForPrefixRef.current = editingPrefix?.id || '__manual__'; setForm({ ...form, vlan_id: e.target.value }); }} className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 bg-gray-50/50">
                      <option value="">{zh ? '请选择VLAN' : 'None'}</option>
                      {form.vlan_id && !vlans.some((v) => String(v.id) === form.vlan_id) && (
                        <option value={form.vlan_id}>
                          {editingPrefix?.vlan_id != null
                            ? `VLAN ${editingPrefix.vlan_id}${editingPrefix.vlan_name ? ` (${editingPrefix.vlan_name})` : ''}`
                            : form.vlan_id}
                        </option>
                      )}
                      {sortedScopedVlans.map(({ item: i, activeSiteId, site: s }) => (
                        <option key={i.id} value={i.id}>VLAN {i.vlan_id} ({i.name}){!activeSiteId && s ? ` · ${s.site_name || s.site_code}` : ''}</option>
                      ))}
                    </select>
                  </div>
                  <div className="space-y-1.5">
                    <label className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '物理站点' : 'Site'}</label>
                    <select value={form.site_id} onChange={(e) => setForm({ ...form, site_id: e.target.value })} className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 bg-gray-50/50">
                      <option value="">{zh ? '请选择站点' : 'None'}</option>
                      {sites.map((i) => <option key={i.id} value={i.id}>{i.site_name} ({i.site_code})</option>)}
                    </select>
                  </div>
                  <div className="space-y-1.5">
                    <label className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '网段状态' : 'Status'}</label>
                    <select value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value })} className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 bg-gray-50/50">
                      {(['active', 'reserved', 'deprecated'] as const).map((s) => <option key={s} value={s}>{prefixStatusLabel(s, zh)}</option>)}
                    </select>
                  </div>
                  <div className="space-y-1.5 sm:col-span-2">
                    <label className="text-[10px] font-bold uppercase tracking-wider text-gray-400 ml-1">{zh ? '备注描述说明' : 'Description'}</label>
                    <textarea value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} rows={3} placeholder={zh ? '在此输入前缀网段的用途或其他详细说明信息...' : 'Describe prefix routing purposes...'} className="w-full px-4 py-2.5 text-xs rounded-xl border border-gray-200 bg-gray-50/50 resize-none" />
                  </div>
                  <div className="flex items-center justify-between rounded-xl border border-gray-200 bg-gray-50/50 px-4 py-3 sm:col-span-2">
                    <div>
                      <p className="text-xs font-bold text-gray-700">{zh ? '可追踪 (Traceable)' : 'Traceable'}</p>
                      <p className="text-[10px] text-gray-400 mt-0.5">{zh ? '是否允许该网段参与 Smart Trace 路径分析与终端定位' : 'Allow this prefix to participate in Smart Trace path analysis.'}</p>
                    </div>
                    <button type="button" onClick={() => setForm({ ...form, traceable: form.traceable ? 0 : 1 })} aria-pressed={!!form.traceable} className={`relative inline-flex h-6 w-11 flex-shrink-0 items-center rounded-full transition-colors ${form.traceable ? 'bg-cyan-500' : 'bg-gray-300'}`}>
                      <span className={`inline-block h-4 w-4 transform rounded-full bg-white shadow transition-transform ${form.traceable ? 'translate-x-6' : 'translate-x-1'}`} />
                    </button>
                  </div>
                </div>
              </details>
            </div>
          </div>
        </div>
      </CrudModal>
      <CrudModal open={Boolean(scopeResolutionPrefix)} onClose={() => setScopeResolutionPrefix(null)} title={zh ? (scopeResolutionMode === 'move' ? '迁移地址空间' : '确认地址空间') : (scopeResolutionMode === 'move' ? 'Move address space' : 'Resolve address space')} description={scopeResolutionPrefix ? `${scopeResolutionPrefix.prefix} · ${scopeResolutionPrefix.site_name || (zh ? '站点未指定' : 'Site not set')}` : undefined} size="md" language={language} submitting={scopeResolutionSaving} submitLabel={scopeResolutionSaving ? (zh ? (scopeResolutionMode === 'move' ? '迁移中…' : '确认中…') : (scopeResolutionMode === 'move' ? 'Moving…' : 'Resolving…')) : (zh ? (scopeResolutionMode === 'move' ? '确认迁移' : '确认地址空间') : (scopeResolutionMode === 'move' ? 'Move address space' : 'Resolve address space'))} submitDisabled={scopeResolutionLoading || !scopeResolutionPreview?.can_confirm || !scopeResolutionConfirmed} onSubmit={resolveAddressSpace}>
        {scopeResolutionPrefix && (
          <div className="space-y-3">
            <p className="text-[10px] text-amber-700">{scopeResolutionMode === 'move' ? (zh ? '迁移会同步更新该 Prefix 和其正式登记 IP；若关联地址池、VIP 或 DHCP 租约，系统会阻止迁移并要求先单独处理。' : 'The move updates this Prefix and its registered IPs together. Pools, VIPs, or DHCP leases block the move and must be handled separately first.') : (zh ? '系统不会按站点或空 VRF 推断归属；请根据实际路由域选择。' : 'The system will not infer scope from site or an empty VRF. Choose the verified routing domain.')}</p>
            <label className="block text-xs font-semibold text-gray-700">
              {zh ? '目标地址空间' : 'Target address space'}
              <select aria-label={zh ? '目标地址空间' : 'Target address space'} value={scopeResolutionSpaceId} onChange={(e) => { setScopeResolutionSpaceId(e.target.value); setScopeResolutionConfirmed(false); setScopeResolutionPreview(null); }} disabled={addressSpacesLoading || scopeResolutionSaving} className="mt-1.5 h-10 w-full rounded-lg border border-gray-200 bg-white px-3 text-xs">
                <option value="">{addressSpacesLoading ? (zh ? '加载地址空间…' : 'Loading address spaces…') : (zh ? '请选择，不会自动选择' : 'Select explicitly; none is assumed')}</option>
                {addressSpaces.filter((i) => i.status === 'active' && (scopeResolutionMode !== 'move' || i.id !== scopeResolutionPrefix.address_space_id)).map((s) => <option key={s.id} value={s.id}>{addressSpaceOptionLabel(s, zh)}</option>)}
              </select>
            </label>
            {renderInlineGlobalCreator(false, scopeResolutionSaving, zh ? '显式创建后会刷新列表并选中，不会按站点自动创建。' : 'Create it explicitly to refresh and select it; no space is inferred from site.', zh ? '创建并选中' : 'Create and select')}
            {addressSpacesError && <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 p-2.5 text-xs text-rose-700">{addressSpacesError}</div>}
            {scopeResolutionLoading && <div role="status" className="rounded-lg border border-gray-100 bg-gray-50 p-3 text-xs text-gray-500">{zh ? '正在读取影响预览…' : 'Loading impact preview…'}</div>}
            {scopeResolutionError && <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 p-2.5 text-xs text-rose-700">{scopeResolutionError}</div>}
            {scopeResolutionPreview && (
              <div className="space-y-3 rounded-xl border border-gray-100 bg-gray-50/60 p-3">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  {scopeResolutionMode === 'move' && (<><span className="font-semibold text-gray-600">{zh ? '当前空间' : 'Current space'}</span><span className="font-bold text-gray-800">{scopeResolutionPreview.source_space ? addressSpaceOptionLabel(scopeResolutionPreview.source_space, zh) : scopeResolutionPrefix.address_space_name || scopeResolutionPrefix.address_space_id}</span></>)}
                  <span className="font-semibold text-gray-600">{zh ? '目标空间' : 'Target space'}</span>
                  <span className="font-bold text-gray-800">{scopeResolutionPreview.target_space ? addressSpaceOptionLabel(scopeResolutionPreview.target_space, zh) : (addressSpaces.find((i) => i.id === scopeResolutionSpaceId) ? addressSpaceOptionLabel(addressSpaces.find((i) => i.id === scopeResolutionSpaceId)!, zh) : scopeResolutionSpaceId)}</span>
                </div>
                <ImpactStatsGrid impact={scopeResolutionPreview.impact} zh={zh} />
                {(scopeResolutionPreview.blockers || []).length > 0 && (
                  <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 p-2.5 text-xs text-rose-700">
                    <strong>{zh ? '当前不能确认' : 'Cannot resolve yet'}</strong>
                    <ul className="mt-1 list-disc space-y-0.5 pl-4">{(scopeResolutionPreview.blockers || []).map((b, i) => <li key={i}>{addressSpaceBlockerLabel(b, zh)}</li>)}</ul>
                  </div>
                )}
                {scopeResolutionPreview.can_confirm && (
                  <label className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-2.5 text-[11px] leading-relaxed text-amber-900">
                    <input type="checkbox" checked={scopeResolutionConfirmed} onChange={(e) => setScopeResolutionConfirmed(e.target.checked)} className="mt-0.5 rounded border-amber-300 text-cyan-600" />
                    <span>{scopeResolutionMode === 'move' ? (zh ? '我已核实设备的真实路由域，并确认迁移该 Prefix 及其正式登记 IP 到所选地址空间。' : 'I verified the device routing domain and confirm moving this Prefix and its registered IPs to the selected address space.') : (zh ? '我已核实此网段的真实路由域，并理解映射会更新该 Prefix 及其正式登记 IP 的 VRF/地址空间。' : 'I verified the routing domain and understand this maps the Prefix and its registered IPs to the selected address space.')}</span>
                  </label>
                )}
              </div>
            )}
          </div>
        )}
      </CrudModal>
      <CrudModal open={showBatchAddressSpaceModal} onClose={() => setShowBatchAddressSpaceModal(false)} title={zh ? '批量修改地址空间' : 'Batch change address space'} description={zh ? `将为已选的 ${selectedIds.size} 个网段设置同一个目标地址空间。` : `Map all ${selectedIds.size} selected prefixes to one target address space.`} size="lg" language={language} submitting={batchAddressSpaceSaving} submitLabel={batchAddressSpaceSaving ? (zh ? '批量映射中…' : 'Mapping batch…') : (zh ? `确认映射 ${selectedIds.size} 个网段` : `Map ${selectedIds.size} prefixes`)} submitDisabled={batchAddressSpaceLoading || !batchAddressSpacePreview?.can_confirm || !batchAddressSpaceConfirmed} onSubmit={resolveBatchAddressSpace}>
        <div className="space-y-3">
          <p className="text-[10px] text-amber-700">{zh ? '仅处理待确认归属的网段；已归属的网段会显示阻断，不会被自动迁移。先逐条预览，任一网段有阻断，整批都不会写入；地址空间不会按站点或空 VRF 推断。' : 'This operation maps pending prefixes only; already-mapped prefixes are blocked and never moved automatically. Every prefix is previewed first, and any blocker prevents the entire batch. Scope is never inferred from site or an empty VRF.'}</p>
          <label className="block text-xs font-semibold text-gray-700">
            {zh ? '目标地址空间' : 'Target address space'}
            <select aria-label={zh ? '批量目标地址空间' : 'Batch target address space'} value={batchAddressSpaceTargetId} onChange={(e) => { setBatchAddressSpaceTargetId(e.target.value); setBatchAddressSpacePreview(null); setBatchAddressSpaceConfirmed(false); setBatchAddressSpaceError(''); }} disabled={addressSpacesLoading || batchAddressSpaceSaving} className="mt-1.5 h-10 w-full rounded-lg border border-gray-200 bg-white px-3 text-xs">
              <option value="">{addressSpacesLoading ? (zh ? '加载地址空间…' : 'Loading address spaces…') : (zh ? '请选择，不会自动选择' : 'Select explicitly; none is assumed')}</option>
              {addressSpaces.filter((i) => i.status === 'active').map((s) => <option key={s.id} value={s.id}>{addressSpaceOptionLabel(s, zh)}</option>)}
            </select>
          </label>
          {renderInlineGlobalCreator(false, batchAddressSpaceSaving, zh ? '只有确认这些网段实际不属于 VRF 时才创建 Global。' : 'Create a Global space only when these prefixes truly have no VRF.', zh ? '创建并选中' : 'Create and select')}
          {addressSpacesError && <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 p-2.5 text-xs text-rose-700">{addressSpacesError}</div>}
          {batchAddressSpaceError && <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 p-2.5 text-xs text-rose-700">{batchAddressSpaceError}</div>}
          {selectedIds.size > 100 && <div role="alert" className="rounded-lg border border-amber-200 bg-amber-50 p-2.5 text-xs text-amber-800">{zh ? '一次最多批量处理 100 个网段，请先减少选择数量。' : 'A batch can include at most 100 prefixes. Reduce the selection to continue.'}</div>}
          {batchAddressSpaceLoading && <div role="status" className="rounded-lg border border-gray-100 bg-gray-50 p-3 text-xs text-gray-500">{zh ? '正在逐条检查影响与冲突…' : 'Checking each prefix impact and conflict…'}</div>}
          {batchAddressSpacePreview && (
            <div className="space-y-3">
              <div className="rounded-xl border border-gray-100 bg-gray-50/60 p-3">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <span className="font-semibold text-gray-600">{zh ? '目标空间' : 'Target space'}</span>
                  <span className="font-bold text-gray-800">{batchAddressSpacePreview.target_space ? addressSpaceOptionLabel(batchAddressSpacePreview.target_space, zh) : batchAddressSpaceTargetId}</span>
                </div>
                <ImpactStatsGrid impact={batchAddressSpacePreview.totals} zh={zh} />
              </div>
              <div className="max-h-64 space-y-2 overflow-y-auto rounded-xl border border-gray-100 p-3" aria-label={zh ? '逐条映射预览' : 'Per-prefix mapping preview'}>
                {batchAddressSpacePreview.items.map((item) => (
                  <div key={item.prefix_id} className="rounded-lg border border-gray-100 bg-white p-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                      <span className="font-semibold text-gray-800">{item.prefix}</span>
                      <span className="text-[10px] text-gray-500">{item.site_name || (zh ? '站点未指定' : 'Site not set')}</span>
                    </div>
                    {item.blockers?.length ? (
                      <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-[10px] text-rose-700">{item.blockers.map((b, i) => <li key={`${item.prefix_id}-${i}`}>{addressSpaceBlockerLabel(b, zh)}</li>)}</ul>
                    ) : <p className="mt-1.5 text-[10px] font-medium text-emerald-700">{zh ? '无阻断，可纳入本批次' : 'No blocker; eligible for this batch'}</p>}
                  </div>
                ))}
              </div>
              {batchAddressSpacePreview.can_confirm && (
                <label className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-2.5 text-[11px] leading-relaxed text-amber-900">
                  <input type="checkbox" checked={batchAddressSpaceConfirmed} onChange={(e) => setBatchAddressSpaceConfirmed(e.target.checked)} className="mt-0.5 rounded border-amber-300 text-cyan-600" />
                  <span>{zh ? '我已逐条核实所有选中网段的真实路由域，并确认将它们全部映射到同一地址空间。' : 'I verified the routing domain for every selected prefix and confirm they all belong in the same address space.'}</span>
                </label>
              )}
            </div>
          )}
        </div>
      </CrudModal>
      <CrudModal
        open={Boolean(showDeleteConfirm)}
        onClose={() => { if (!singleDeleting) setShowDeleteConfirm(null); }}
        title={zh ? '确认删除网段？' : 'Delete Prefix?'}
        size="md"
        language={language}
        error={singleDeleteError || null}
        submitting={singleDeleting}
        submitLabel={singleDeleting ? (zh ? '正在删除…' : 'Deleting…') : (zh ? '确认删除' : 'Delete')}
        submitDisabled={
          deletePreviewLoading ||
          (deletePreview !== null &&
            !deletePreview.can_delete &&
            !((deletePreview.can_force_delete_active_ips ?? (deletePreview.active_ip_count > 0 && deletePreview.pool_count === 0 && deletePreview.vip_count === 0 && deletePreview.lease_count === 0)) && singleForceDeleteActiveIps))
        }
        onSubmit={() => { if (showDeleteConfirm) void handleDelete(showDeleteConfirm); }}
      >
        <div className="space-y-3">
          <p className="text-xs text-gray-500 leading-relaxed">{zh ? '删除前会先核查该网段下是否仍有活跃正式 IP、地址池、VIP 或 DHCP 租约依赖；存在地址池/VIP/租约依赖时将禁止删除。' : 'Deletion checks for active formal IPs, pools, VIPs, and DHCP leases first. Pools, VIPs, and leases block deletion.'}</p>
          {singleDeleting && (
            <div role="status" aria-live="polite" className="space-y-1.5 rounded-xl border border-cyan-200 bg-cyan-50/70 px-3.5 py-2.5">
              <div className="flex items-center justify-between text-xs font-semibold text-cyan-900">
                <span>{singleDeleteStage || (zh ? '正在删除网段…' : 'Deleting prefix…')}</span>
                <span className="font-mono tabular-nums">{singleDeleteProgress}%</span>
              </div>
              <div className="h-2 w-full overflow-hidden rounded-full bg-cyan-100">
                <div className="h-full rounded-full bg-cyan-600 transition-all duration-300" style={{ width: `${Math.max(12, singleDeleteProgress)}%` }} />
              </div>
            </div>
          )}
          {deletePreviewLoading && <div className="text-xs text-slate-500">{zh ? '正在检查删除影响…' : 'Checking deletion impact…'}</div>}
          {deletePreviewError && <div role="alert" className="rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">{zh ? `影响预览加载失败（${deletePreviewError}），后端仍会在提交时校验依赖。` : `Impact preview unavailable (${deletePreviewError}); server-side checks still apply.`}</div>}
          {deletePreview && (
            <div className="space-y-2.5">
              <div className="grid grid-cols-2 gap-2 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700">
                {[[zh ? '活跃正式 IP' : 'Active formal IPs', deletePreview.active_ip_count], [zh ? '地址池' : 'IP Pools', deletePreview.pool_count], [zh ? 'VIP 记录' : 'VIPs', deletePreview.vip_count], [zh ? '关联 DHCP 租约' : 'DHCP Leases', deletePreview.lease_count], [zh ? '下级子网段' : 'Child Prefixes', deletePreview.child_prefix_count], [zh ? '已释放历史 IP' : 'Released IPs', deletePreview.released_ip_count]].map(([l, v]) => (
                  <div key={String(l)}>{l}: <strong className="tabular-nums">{v}</strong></div>
                ))}
              </div>
              {!deletePreview.can_delete && (
                <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700 space-y-1">
                  <div className="font-bold">{zh ? '存在以下依赖，默认无法直接删除：' : 'Blocked by active dependencies:'}</div>
                  <ul className="list-disc pl-4 space-y-0.5">{(deletePreview.blockers || []).map((b, i) => <li key={i}>{zh ? formatDeleteBlockerZh(b) : b}</li>)}</ul>
                </div>
              )}
              {(deletePreview.can_force_delete_active_ips ?? (deletePreview.active_ip_count > 0 && deletePreview.pool_count === 0 && deletePreview.vip_count === 0 && deletePreview.lease_count === 0)) && (
                <label className="flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2.5 text-xs leading-relaxed text-amber-900 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={singleForceDeleteActiveIps}
                    disabled={singleDeleting}
                    onChange={(e) => { setSingleForceDeleteActiveIps(e.target.checked); setSingleDeleteError(''); }}
                    className="mt-0.5 rounded border-amber-400 text-rose-600 focus:ring-rose-500"
                  />
                  <span>
                    {zh
                      ? `同时清理该网段下的 ${deletePreview.active_ip_count} 个活跃正式 IP 地址并强制删除（无地址池/VIP/DHCP 依赖）`
                      : `Also delete all ${deletePreview.active_ip_count} active formal IP(s) in this prefix (no pools/VIPs/leases)`}
                  </span>
                </label>
              )}
            </div>
          )}
        </div>
      </CrudModal>
      <CrudModal
        open={showBatchDeleteConfirm}
        onClose={() => { if (!batchDeleting) setShowBatchDeleteConfirm(false); }}
        title={zh ? '确认批量删除选中的网段？' : 'Batch Delete Prefixes?'}
        size="md"
        language={language}
        error={batchDeleteError || null}
        submitting={batchDeleting}
        submitLabel={batchDeleting ? (zh ? '正在批量删除…' : 'Deleting…') : (zh ? '确定批量删除' : 'Batch Delete')}
        submitDisabled={
          batchDeletePreviewLoading ||
          (batchDeletePreview !== null &&
            !batchDeletePreview.can_delete &&
            !(batchDeletePreview.can_force_delete_active_ips && batchForceDeleteActiveIps))
        }
        onSubmit={handleBatchDelete}
      >
        <div className="space-y-3">
          <p className="text-xs text-gray-500 leading-relaxed">
            {zh
              ? `您已选中 ${selectedIds.size} 个前缀网段。系统会先检查各网段的活跃 IP、地址池、VIP 与 DHCP 租约依赖。`
              : `You have selected ${selectedIds.size} prefixes. Dependencies (active IPs, pools, VIPs, DHCP leases) are checked before deletion.`}
          </p>
          {batchDeleting && (
            <div role="status" aria-live="polite" className="space-y-1.5 rounded-xl border border-cyan-200 bg-cyan-50/70 px-3.5 py-2.5">
              <div className="flex items-center justify-between text-xs font-semibold text-cyan-900">
                <span>{batchDeleteStage || (zh ? '正在批量删除…' : 'Deleting selected prefixes…')}</span>
                <span className="font-mono tabular-nums">{batchDeleteProgress}%</span>
              </div>
              <div className="h-2 w-full overflow-hidden rounded-full bg-cyan-100">
                <div className="h-full rounded-full bg-cyan-600 transition-all duration-300" style={{ width: `${Math.max(12, batchDeleteProgress)}%` }} />
              </div>
            </div>
          )}
          {batchDeletePreviewLoading && (
            <div role="status" className="rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs text-slate-600">
              {zh ? `正在检查 ${selectedIds.size} 个网段的依赖关系…` : `Checking dependencies for ${selectedIds.size} prefixes…`}
            </div>
          )}
          {batchDeletePreview && (
            <div className="space-y-2.5">
              <div className="grid grid-cols-2 gap-2 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700 sm:grid-cols-4">
                <div>{zh ? '活跃正式 IP' : 'Active IPs'}: <strong className="tabular-nums">{batchDeletePreview.totals.active_ip_count}</strong></div>
                <div>{zh ? '地址池' : 'Pools'}: <strong className="tabular-nums">{batchDeletePreview.totals.pool_count}</strong></div>
                <div>VIP: <strong className="tabular-nums">{batchDeletePreview.totals.vip_count}</strong></div>
                <div>{zh ? 'DHCP 租约' : 'Leases'}: <strong className="tabular-nums">{batchDeletePreview.totals.lease_count}</strong></div>
              </div>
              <div className="max-h-44 space-y-1.5 overflow-y-auto rounded-xl border border-gray-100 p-2.5">
                {batchDeletePreview.items.map((item) => (
                  <div key={item.prefix_id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-gray-100 bg-white px-2.5 py-1.5 text-xs">
                    <span className="font-mono font-semibold text-gray-800">{item.prefix}</span>
                    {item.can_delete ? (
                      <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-700">{zh ? '可直接删除' : 'Ready'}</span>
                    ) : item.can_force_delete_active_ips ? (
                      <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[10px] font-bold text-amber-800">{zh ? `含 ${item.active_ip_count} 个活跃 IP` : `${item.active_ip_count} active IP(s)`}</span>
                    ) : (
                      <span className="rounded-full bg-rose-50 px-2 py-0.5 text-[10px] font-bold text-rose-700">{(item.hard_blockers || item.blockers).map((b) => (zh ? formatDeleteBlockerZh(b) : b)).join('；')}</span>
                    )}
                  </div>
                ))}
              </div>
              {batchDeletePreview.has_hard_blockers && (
                <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                  {zh ? '部分网段仍关联地址池、VIP 或 DHCP 租约，请先清理这些依赖或取消勾选对应网段后再删除。' : 'Some selected prefixes still have IP pools, VIPs, or DHCP leases. Remove those dependencies or deselect them first.'}
                </div>
              )}
              {batchDeletePreview.can_force_delete_active_ips && (
                <label className="flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2.5 text-xs leading-relaxed text-amber-900 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={batchForceDeleteActiveIps}
                    disabled={batchDeleting}
                    onChange={(e) => { setBatchForceDeleteActiveIps(e.target.checked); setBatchDeleteError(''); }}
                    className="mt-0.5 rounded border-amber-400 text-rose-600 focus:ring-rose-500"
                  />
                  <span>
                    {zh
                      ? `同时清理所选网段下的 ${batchDeletePreview.totals.active_ip_count} 个活跃正式 IP 地址并强制删除这 ${batchDeletePreview.selected_count} 个网段`
                      : `Also delete all ${batchDeletePreview.totals.active_ip_count} active formal IP(s) and delete these ${batchDeletePreview.selected_count} prefix(es)`}
                  </span>
                </label>
              )}
            </div>
          )}
          {!batchDeletePreview && batchDeletePreviewError && (
            <div className="rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] text-amber-800">
              {zh ? '未能预先拉取依赖明细，点击确认后仍由服务端校验；若网段内仍有活跃 IP、地址池、VIP 或租约，删除将被阻止。' : 'Dependency preview unavailable; server checks still apply and active IPs, pools, VIPs, or leases will block deletion.'}
            </div>
          )}
        </div>
      </CrudModal>
      <CrudModal open={showBatchNetworkTypeModal} onClose={() => setShowBatchNetworkTypeModal(false)} title={zh ? '批量修改网段用途' : 'Batch change prefix purpose'} description={zh ? `将更新已选的 ${selectedIds.size} 个网段` : `Update ${selectedIds.size} selected prefixes`} size="md" language={language} error={batchNetworkTypeError || null} submitting={batchNetworkTypeUpdating} submitLabel={batchNetworkTypeUpdating ? (zh ? '更新中…' : 'Updating…') : (zh ? '确认修改' : 'Apply changes')} submitDisabled={selectedIds.size === 0} onSubmit={handleBatchNetworkTypeUpdate}>
        <div className="space-y-4">
          <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] leading-relaxed text-amber-900">{zh ? '保存后，这些网段会设为人工保护，自动分类不会再覆盖所选用途。' : 'Saving marks these prefixes as manually protected; automatic classification will not overwrite the selected purpose.'}</div>
          <div className="space-y-1.5">
            <label htmlFor="batch-prefix-network-type" className="text-xs font-semibold text-gray-700">{zh ? '网络用途' : 'Network purpose'}</label>
            <select id="batch-prefix-network-type" value={batchNetworkType} onChange={(e) => setBatchNetworkType(e.target.value)} disabled={batchNetworkTypeUpdating} className="w-full rounded-xl border border-gray-200 bg-white px-3 py-2.5 text-xs font-medium text-gray-700">
              {Object.entries(NETWORK_TYPES).filter(([k]) => k !== 'user').map(([k, v]) => <option key={k} value={k}>{zh ? v.labelZh : v.label}</option>)}
            </select>
          </div>
        </div>
      </CrudModal>
      <CrudModal open={Boolean(poolManagerPrefix)} onClose={() => setPoolManagerPrefix(null)} title={zh ? '网段分配范围 / 地址池' : 'Prefix Allocation Ranges / Pools'} description={poolManagerPrefix ? `${poolManagerPrefix.prefix}${poolManagerPrefix.name ? ` · ${poolManagerPrefix.name}` : ''}` : undefined} size="xl" language={language} hideSubmit cancelLabel={zh ? '关闭' : 'Close'}>
        {poolManagerPrefix && <div className="h-[68vh] min-h-[420px] overflow-hidden"><IPPoolTab language={language} t={t} prefixId={poolManagerPrefix.id} embedded currentUserRole={currentUserRole} /></div>}
      </CrudModal>
    </div>
  );
};

export default PrefixManagementTab;

