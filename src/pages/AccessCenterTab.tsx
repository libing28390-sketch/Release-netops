import React, { useState, useMemo, useEffect, useRef } from 'react';
import {
  Search, Terminal, Monitor, Lock, ChevronRight, ChevronDown,
  Database, Server, Cpu, Key, FolderTree, Globe, Activity, Wifi, Star, Settings, Loader2, AlertCircle,
} from 'lucide-react';
import { DataTable } from '../components/DataTable';
import Pagination from '../components/Pagination';
import PageHero from '../components/PageHero';
import DeviceMfaModal from './AccessCenterTab/components/DeviceMfaModal';
import { createPamWebSession, ensurePamWebAgent, launchPamWebSession, type WebAccessLevel } from '../api/pamWeb';
import { ApiError, authHeaders as getAuthHeaders, createClientRequestId } from '../api/http';
import type { WebAccessProfile, RemoteDesktopProfile, RemoteDesktopProtocol } from './AssetManagement/types';
import { WebAccessRequestModal } from './AssetManagement/components/WebAccessRequestModal';
import WindowsServiceModal from './AccessCenterTab/components/WindowsServiceModal';
import { formatTerminalAgentError, getLocalTerminalConfig, launchTerminalAgent, TERMINAL_APP_LABELS } from '../utils/localTerminal';
import { buildAccessCenterExportData } from './AccessCenterTab/exportData';
import { listAccessEndpointSummariesBatch, type AccessEndpointSummary } from '../api/pamAccessEndpoints';
import type { RemoteDesktopAccessLevel } from '../api/pamRemoteDesktop';
import RemoteDesktopAccessModal from '../components/access/RemoteDesktopAccessModal';

interface Device {
  id: string;
  asset_id?: string;
  hostname: string;
  ip_address: string;
  status: 'online' | 'offline' | 'pending';
  availability_status?: 'online' | 'offline' | 'unknown';
  platform?: string;
  connection_method?: 'ssh' | 'netconf' | 'web' | 'none' | string;
  management_port?: number;
  normal_username?: string;
  admin_username?: string;
  site?: string;
  site_name?: string;
  site_id?: string;
  device_category?: string;
  role?: string;
  vendor?: string;
  web_access_enabled?: boolean;
  web_http_enabled?: boolean;
  web_https_enabled?: boolean;
  winrm_enabled?: boolean;
}

type WebScheme = 'http' | 'https';
type AccessCategory = 'ALL' | 'SSH' | 'RDP' | 'VNC' | 'WEB';
type AccessTreeKind = 'root' | 'site' | 'type' | 'role';
interface AccessTreeNode { id: string; label: string; kind: AccessTreeKind; count: number; children: AccessTreeNode[]; deviceIds: string[]; }

const ROLE_LABELS_ZH: Record<string, string> = {
  switch: '交换机', firewall: '防火墙', router: '路由器', load_balancer: '负载均衡',
  wireless_ap: '无线 AP', wireless_controller: '无线控制器', core: '核心层', distribution: '汇聚层',
  access: '接入层', server: '服务器', network_device: '网络设备', rack_server: '机架式服务器',
  blade_server: '刀片服务器', tower_server: '塔式服务器', high_density: '高密度服务器',
  gpu_server: 'GPU 服务器', storage_server: '存储服务器', virtual_host: '虚拟/物理宿主机', other: '其他',
};

const ROLE_MATCHERS: Array<[RegExp, string, string, string]> = [
  [/(firewall|fw|防火墙)/, 'firewall', '防火墙', 'Firewalls'],
  [/(router|路由)/, 'router', '路由器', 'Routers'],
  [/(load.?balanc|f5|负载)/, 'load_balancer', '负载均衡', 'Load balancers'],
  [/(switch|交换)/, 'switch', '交换机', 'Switches'],
  [/(server|linux|windows|unix)/, 'server', '服务器', 'Servers'],
];

const EXPECTED_ACCESS_MODE: Record<string, string> = {
  ssh: 'pam_terminal', rdp: 'pam_guacamole', vnc: 'pam_guacamole', http: 'pam_web_agent', https: 'pam_web_agent',
};

const STAT_TONES: Record<string, string> = {
  blue: 'border-blue-100 bg-blue-50 text-blue-600',
  cyan: 'border-cyan-100 bg-cyan-50 text-cyan-600',
  emerald: 'border-emerald-100 bg-emerald-50 text-emerald-600',
  violet: 'border-violet-100 bg-violet-50 text-violet-600',
  amber: 'border-amber-100 bg-amber-50 text-amber-600',
};

const TREE_ICON_MAP = {
  root: { Icon: Database, tone: 'bg-cyan-50 text-cyan-600' },
  site: { Icon: Server, tone: 'bg-violet-50 text-violet-600' },
  type: { Icon: Cpu, tone: 'bg-amber-50 text-amber-600' },
  role: { Icon: Key, tone: 'bg-emerald-50 text-emerald-600' },
} as const;

const endpointUsesExpectedMode = (endpoint: AccessEndpointSummary) =>
  EXPECTED_ACCESS_MODE[endpoint.protocol.toLowerCase()] === endpoint.access_mode;

const endpointCanConnect = (endpoint: AccessEndpointSummary) =>
  endpoint.enabled && endpointUsesExpectedMode(endpoint) && (endpoint.normal_allowed || endpoint.privileged_allowed);

function accessSiteOf(device: Device, isZh: boolean) {
  const label = device.site_name || device.site || (isZh ? '未分配站点' : 'Unassigned site');
  return { key: device.site_id || label, label };
}

function accessTypeOf(device: Device, isZh: boolean) {
  const raw = `${device.device_category || ''} ${device.role || ''} ${device.platform || ''}`.toLowerCase();
  if (/(server|linux|windows|unix)/.test(raw)) return { key: 'server', label: isZh ? '服务器' : 'Servers' };
  if (/(firewall|fw|router|switch|network|f5|load.?balanc|wireless|ap)/.test(raw)) return { key: 'network', label: isZh ? '网络设备' : 'Network devices' };
  return { key: 'other', label: isZh ? '其他资产' : 'Other assets' };
}

function accessRoleOf(device: Device, isZh: boolean) {
  const raw = `${device.role || ''} ${device.device_category || ''} ${device.platform || ''}`.toLowerCase();
  const match = ROLE_MATCHERS.find(([re]) => re.test(raw));
  return match ? { key: match[1], label: isZh ? match[2] : match[3] } : { key: 'other', label: isZh ? '其他角色' : 'Other roles' };
}

function accessRoleLabel(device: Device, isZh: boolean): string {
  const raw = String(device.role || device.device_category || '').trim();
  if (!raw) return accessTypeOf(device, isZh).label;
  return isZh ? (ROLE_LABELS_ZH[raw.toLowerCase()] || raw) : raw;
}

function buildAccessTree(devices: Device[], isZh: boolean): AccessTreeNode {
  const root: AccessTreeNode = {
    id: 'root', label: isZh ? '全部资产' : 'All assets', kind: 'root',
    count: devices.length, children: [], deviceIds: devices.map((d) => d.id),
  };
  const findOrCreate = (parent: AccessTreeNode, id: string, label: string, kind: AccessTreeKind) => {
    let node = parent.children.find((item) => item.id === id);
    if (!node) { node = { id, label, kind, count: 0, children: [], deviceIds: [] }; parent.children.push(node); }
    return node;
  };
  devices.forEach((device) => {
    const site = accessSiteOf(device, isZh);
    const type = accessTypeOf(device, isZh);
    const role = accessRoleOf(device, isZh);
    const siteNode = findOrCreate(root, `site:${site.key}`, site.label, 'site');
    const typeNode = findOrCreate(siteNode, `${siteNode.id}:type:${type.key}`, type.label, 'type');
    const roleNode = findOrCreate(typeNode, `${typeNode.id}:role:${role.key}`, role.label, 'role');
    [siteNode, typeNode, roleNode].forEach((n) => { n.count += 1; n.deviceIds.push(device.id); });
  });
  return root;
}

const ACTION_BTN_BASE = 'inline-flex h-8 items-center gap-1.5 whitespace-nowrap rounded-lg border border-slate-200 bg-white px-2 text-[10px] font-semibold text-slate-700';
const ACTION_TONE = {
  emerald: 'hover:border-emerald-500 hover:bg-emerald-50 hover:text-emerald-700',
  cyan: 'hover:border-cyan-500 hover:bg-cyan-50 hover:text-cyan-800',
  orange: 'hover:border-orange-500 hover:bg-orange-50 hover:text-orange-700',
} as const;

interface ActionBtnProps {
  icon: React.FC<{ size?: number; className?: string; 'aria-hidden'?: boolean }>;
  label: string;
  ariaLabel: string;
  title?: string;
  tone: keyof typeof ACTION_TONE;
  onClick: () => void;
}

const EntryActionButton: React.FC<ActionBtnProps> = ({ icon: Icon, label, ariaLabel, title, tone, onClick }) => (
  <button type="button" onClick={onClick} aria-label={ariaLabel} title={title} className={`${ACTION_BTN_BASE} ${ACTION_TONE[tone]}`}>
    <Icon size={13} aria-hidden />{label}
  </button>
);

interface AccessCenterTabProps {
  devices: Device[];
  assetsTotal: number | null;
  assetsTotalError: string | null;
  language: string;
  showToast: (msg: string, type: 'success' | 'error' | 'info') => void;
  favoriteDeviceIds?: string[];
  onToggleFavorite?: (device: Device) => void;
}

const CONNECTION_COL_WIDTH = 224;

export default function AccessCenterTab({
  devices, assetsTotal, assetsTotalError, language, showToast, favoriteDeviceIds = [], onToggleFavorite,
}: AccessCenterTabProps) {
  const isZh = language === 'zh';
  const [searchQuery, setSearchQuery] = useState('');
  const [activeCategory, setActiveCategory] = useState<AccessCategory>('ALL');
  const [currentPage, setCurrentPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [selectedTreeKey, setSelectedTreeKey] = useState('root');
  const [expandedTreeKeys, setExpandedTreeKeys] = useState<Set<string>>(new Set(['root']));
  const [accessTreeCollapsed, setAccessTreeCollapsed] = useState(false);
  const [showMFAModal, setShowMFAModal] = useState(false);
  const [fixedPassword, setFixedPassword] = useState('');
  const [showFixedPassword, setShowFixedPassword] = useState(false);
  const [dynamicCode, setDynamicCode] = useState('');
  const [mfaTarget, setMfaTarget] = useState<{ device: Device; appType: 'xshell' | 'web'; identity: 'normal' | 'privileged'; sshProfileId?: string; requestId?: string } | null>(null);
  const [webAccessTarget, setWebAccessTarget] = useState<Device | null>(null);
  const [webAccessProfiles, setWebAccessProfiles] = useState<WebAccessProfile[]>([]);
  const [webAccessProfileId, setWebAccessProfileId] = useState('');
  const [webAccessLevel, setWebAccessLevel] = useState<WebAccessLevel>('normal');
  const [webAccessAllowPrivileged, setWebAccessAllowPrivileged] = useState(false);
  const [webAccessRequestId, setWebAccessRequestId] = useState('');
  const [webAccessReason, setWebAccessReason] = useState('');
  const [webAccessRequesting, setWebAccessRequesting] = useState(false);
  const [windowsServiceTarget, setWindowsServiceTarget] = useState<Device | null>(null);
  const [accessEndpointsByAssetId, setAccessEndpointsByAssetId] = useState<Record<string, AccessEndpointSummary[]>>({});
  const [accessEndpointsLoading, setAccessEndpointsLoading] = useState(false);
  const [accessEndpointsError, setAccessEndpointsError] = useState<{ status: number | null; message: string } | null>(null);
  const [accessEndpointsRetry, setAccessEndpointsRetry] = useState(0);
  const [remoteDesktopTarget, setRemoteDesktopTarget] = useState<{ device: Device; protocol: RemoteDesktopProtocol; profile: RemoteDesktopProfile; accessLevel: RemoteDesktopAccessLevel; allowNormal: boolean; allowPrivileged: boolean } | null>(null);
  const [currentUsername, setCurrentUsername] = useState('');
  const [autoLoginInProgress, setAutoLoginInProgress] = useState(() => {
    try { return new URLSearchParams(window.location.search).get('auto') === 'normal'; } catch { return false; }
  });
  const webAccessInFlightRef = useRef(false);
  const sshSessionRequestIdsRef = useRef(new Map<string, string>());
  const sshSessionInFlightKeysRef = useRef(new Set<string>());
  const autoLoginDeviceRef = useRef<string | null>(null);
  const autoLoginModeRef = useRef(autoLoginInProgress);

  // Read ?q= URL param on mount to pre-fill search (deep-link from NPA hop popover)
  useEffect(() => {
    try { const q = new URLSearchParams(window.location.search).get('q'); if (q) setSearchQuery(q); } catch { /* ignore */ }
  }, []);
  useEffect(() => {
    if (webAccessTarget) setWebAccessRequestId(createClientRequestId('pam-web'));
  }, [webAccessTarget, webAccessProfileId, webAccessLevel, webAccessReason]);

  const accessAssetIdsKey = useMemo(
    () => Array.from(new Set((devices || []).map((d) => String(d.asset_id || '').trim()).filter(Boolean))).join(','),
    [devices],
  );
  useEffect(() => {
    const assetIds = accessAssetIdsKey ? accessAssetIdsKey.split(',') : [];
    const controller = new AbortController();
    let active = true;
    if (assetIds.length === 0) {
      setAccessEndpointsByAssetId({}); setAccessEndpointsError(null); setAccessEndpointsLoading(false);
      return () => controller.abort();
    }
    setAccessEndpointsLoading(true); setAccessEndpointsError(null);
    listAccessEndpointSummariesBatch(assetIds, controller.signal)
      .then((endpoints) => {
        if (!active) return;
        const grouped: Record<string, AccessEndpointSummary[]> = {};
        endpoints.forEach((ep) => { const id = String(ep.asset_id || '').trim(); if (id) (grouped[id] ||= []).push(ep); });
        setAccessEndpointsByAssetId(grouped);
      })
      .catch((error: unknown) => {
        if (!active || (error instanceof DOMException && error.name === 'AbortError')) return;
        const status = error instanceof ApiError ? error.status : null;
        const message = status === 401
          ? (isZh ? '登录状态已失效，请重新登录后查看接入入口。' : 'Your session has expired. Sign in again to view access entries.')
          : status === 403
            ? (isZh ? '你没有权限读取部分资产的接入配置。' : 'You do not have permission to read access entries for some assets.')
            : (error instanceof Error ? error.message : (isZh ? '接入入口加载失败。' : 'Access entries could not be loaded.'));
        setAccessEndpointsByAssetId({}); setAccessEndpointsError({ status, message });
      })
      .finally(() => { if (active) setAccessEndpointsLoading(false); });
    return () => { active = false; controller.abort(); };
  }, [isZh, accessAssetIdsKey, accessEndpointsRetry]);

  useEffect(() => {
    const token = localStorage.getItem('netops_token');
    fetch('/api/session', { headers: token ? { Authorization: `Bearer ${token}` } : {} })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => { if (data) setCurrentUsername(data.user?.username || ''); })
      .catch((err) => console.error('Failed to fetch current user', err));
  }, []);

  const getAccessEndpoints = (dev: Device, protocol?: string) => {
    const endpoints = accessEndpointsByAssetId[String(dev.asset_id || '').trim()] || [];
    return protocol ? endpoints.filter((ep) => ep.protocol.toLowerCase() === protocol) : endpoints;
  };
  const hasActiveProtocol = (dev: Device, protocols: string[]) =>
    getAccessEndpoints(dev).some((ep) => protocols.includes(ep.protocol.toLowerCase()) && ep.enabled && endpointUsesExpectedMode(ep) && (protocols[0] !== 'rdp' && protocols[0] !== 'vnc' || ep.profile_id));
  const hasTerminal = (dev: Device) => hasActiveProtocol(dev, ['ssh']);
  const hasRdp = (dev: Device) => hasActiveProtocol(dev, ['rdp']);
  const hasVnc = (dev: Device) => hasActiveProtocol(dev, ['vnc']);
  const hasHttpWebAccess = (dev: Device) => hasActiveProtocol(dev, ['http', 'https']);

  const baseFilteredDevices = useMemo(() => {
    const query = (searchQuery || '').toLowerCase();
    return (Array.isArray(devices) ? devices : []).filter((d) => {
      const matchesCategory = activeCategory === 'ALL'
        || (activeCategory === 'WEB' ? hasHttpWebAccess(d)
          : activeCategory === 'SSH' ? hasTerminal(d)
            : activeCategory === 'RDP' ? hasRdp(d)
              : activeCategory === 'VNC' ? hasVnc(d) : false);
      return matchesCategory && [d?.hostname, d?.ip_address, d?.role, d?.device_category, d?.site_name, d?.site]
        .some((v) => String(v || '').toLowerCase().includes(query));
    });
  }, [devices, searchQuery, activeCategory, accessEndpointsByAssetId]);

  const accessTree = useMemo(() => buildAccessTree(baseFilteredDevices, isZh), [baseFilteredDevices, isZh]);
  const accessTreeIndex = useMemo(() => {
    const index = new Map<string, AccessTreeNode>();
    const visit = (node: AccessTreeNode) => { index.set(node.id, node); node.children.forEach(visit); };
    visit(accessTree);
    return index;
  }, [accessTree]);
  const filteredDevices = useMemo(() => {
    const node = accessTreeIndex.get(selectedTreeKey);
    if (!node || selectedTreeKey === 'root') return baseFilteredDevices;
    const ids = new Set(node.deviceIds);
    return baseFilteredDevices.filter((d) => ids.has(d.id));
  }, [accessTreeIndex, baseFilteredDevices, selectedTreeKey]);
  const accessExportData = useMemo(
    () => buildAccessCenterExportData(
      filteredDevices.map((d) => ({ ...d, rdp_access_enabled: hasRdp(d), vnc_access_enabled: hasVnc(d) })),
      activeCategory, isZh,
    ),
    [filteredDevices, activeCategory, isZh, accessEndpointsByAssetId],
  );
  const selectedTreeLabel = accessTreeIndex.get(selectedTreeKey)?.label || accessTree.label;
  const totalCount = filteredDevices.length;
  const currentData = useMemo(
    () => filteredDevices.slice((currentPage - 1) * pageSize, currentPage * pageSize),
    [filteredDevices, currentPage, pageSize],
  );
  const nodeStats = {
    total: filteredDevices.length,
    online: filteredDevices.filter((d) => (d.availability_status || d.status) === 'online').length,
    terminal: filteredDevices.filter((d) => hasTerminal(d) || hasRdp(d) || hasVnc(d)).length,
    web: filteredDevices.filter(hasHttpWebAccess).length,
  };
  useEffect(() => {
    if (selectedTreeKey !== 'root' && !accessTreeIndex.has(selectedTreeKey)) { setSelectedTreeKey('root'); setCurrentPage(1); }
  }, [accessTreeIndex, selectedTreeKey]);

  const toggleTreeNode = (node: AccessTreeNode) => {
    if (!node.children.length) return;
    setExpandedTreeKeys((cur) => { const next = new Set(cur); next.has(node.id) ? next.delete(node.id) : next.add(node.id); return next; });
  };
  const resetMFAState = () => { setFixedPassword(''); setShowFixedPassword(false); setDynamicCode(''); };
  const openMFAModal = (target: { device: Device; appType: 'xshell' | 'web'; identity: 'normal' | 'privileged' }) => {
    resetMFAState(); setMfaTarget(target); setShowMFAModal(true);
  };
  const closeMFAModal = () => { setShowMFAModal(false); setMfaTarget(null); resetMFAState(); };
  const resetWebAccessState = () => {
    setWebAccessTarget(null); setWebAccessProfiles([]); setWebAccessProfileId('');
    setWebAccessAllowPrivileged(false); setWebAccessRequestId(''); setWebAccessReason('');
  };
  const closeWebAccess = () => { if (!webAccessRequesting) resetWebAccessState(); };

  const openWebAccess = async (dev: Device, level: WebAccessLevel = 'normal', preferredScheme?: WebScheme, selectedEndpoint?: AccessEndpointSummary) => {
    if (!String(dev.asset_id || '').trim()) {
      showToast(isZh ? '该设备尚未关联物理资产' : 'This device is not linked to a physical asset', 'info');
      return;
    }
    try {
      const endpoints = selectedEndpoint
        ? [selectedEndpoint]
        : getAccessEndpoints(dev).filter((ep) => ['http', 'https'].includes(ep.protocol.toLowerCase()) && ep.enabled);
      const matching = preferredScheme ? endpoints.filter((ep) => ep.protocol.toLowerCase() === preferredScheme) : endpoints;
      const endpoint = matching.find((ep) => endpointUsesExpectedMode(ep) && (level === 'admin' ? ep.privileged_allowed : ep.normal_allowed));
      if (!endpoint) {
        const label = preferredScheme ? preferredScheme.toUpperCase() : 'HTTP/HTTPS';
        showToast(isZh ? `没有可用的 ${label} Web 入口` : `No authorized ${label} Web entry is available for this asset`, 'info');
        return;
      }
      const profile: WebAccessProfile = {
        id: endpoint.profile_id, asset_id: endpoint.asset_id, profile_name: endpoint.name,
        target_host: endpoint.host, scheme: endpoint.protocol.toLowerCase() === 'http' ? 'http' : 'https',
        port: endpoint.port, path: endpoint.path || '/', enabled: endpoint.enabled,
        credential_mode: 'inherit_asset', privileged_allowed: endpoint.privileged_allowed,
      };
      setWebAccessTarget(dev); setWebAccessProfiles([profile]); setWebAccessProfileId(String(profile.id || ''));
      setWebAccessLevel(level); setWebAccessAllowPrivileged(endpoint.privileged_allowed); setWebAccessReason('');
    } catch {
      showToast(isZh ? '无法加载 Web 入口' : 'Unable to load Web entries', 'error');
    }
  };

  const requestWebAccess = async () => {
    const assetId = String(webAccessTarget?.asset_id || '').trim();
    if (!webAccessTarget || !assetId || !webAccessProfileId || webAccessInFlightRef.current) return;
    webAccessInFlightRef.current = true; setWebAccessRequesting(true);
    try {
      await ensurePamWebAgent();
      const session = await createPamWebSession({ assetId, profileId: webAccessProfileId, accessLevel: webAccessLevel, reason: webAccessReason, requestId: webAccessRequestId });
      await launchPamWebSession(session.session_token);
      showToast(isZh ? 'Web PAM 会话已交由本地 Agent 打开' : 'Web PAM session opened by the local Agent', 'success');
      resetWebAccessState();
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error || '');
      showToast(
        message === 'WEB_AGENT_UPGRADE_REQUIRED'
          ? (isZh ? '当前 Agent 暂不支持 Web 会话' : 'The current Agent does not support Web sessions yet')
          : (isZh ? `Web PAM 会话启动失败：${formatTerminalAgentError(error, true)}` : `Unable to start Web PAM session: ${formatTerminalAgentError(error, false)}`),
        'error',
      );
    } finally { webAccessInFlightRef.current = false; setWebAccessRequesting(false); }
  };

  const openWindowsServiceManagement = (dev: Device) => {
    if (!String(dev.asset_id || '').trim()) {
      showToast(isZh ? '该设备尚未关联物理资产，无法管理 Windows 服务' : 'This device is not linked to a physical asset, so Windows services cannot be managed', 'info');
      return;
    }
    setWindowsServiceTarget(dev);
  };

  const openRemoteDesktop = (dev: Device, endpoint: AccessEndpointSummary, accessLevel: RemoteDesktopAccessLevel) => {
    if (accessEndpointsError) {
      showToast(accessEndpointsError.message, accessEndpointsError.status === 401 || accessEndpointsError.status === 403 ? 'info' : 'error');
      return;
    }
    const protocol = endpoint.protocol.toLowerCase() as RemoteDesktopProtocol;
    if (!endpoint.enabled || !endpoint.profile_id || !endpointUsesExpectedMode(endpoint) || (accessLevel === 'normal' ? !endpoint.normal_allowed : !endpoint.privileged_allowed)) {
      showToast(isZh ? '当前入口未启用或不允许此访问级别' : 'This entry is disabled or does not allow this access level', 'info');
      return;
    }
    if (!dev.asset_id) { showToast(isZh ? '该设备尚未关联物理资产' : 'This device is not linked to a physical asset', 'info'); return; }
    const profile: RemoteDesktopProfile = {
      id: endpoint.profile_id, asset_id: endpoint.asset_id, protocol,
      profile_name: endpoint.name, target_host: endpoint.host, port: Number(endpoint.port), enabled: endpoint.enabled,
    };
    setRemoteDesktopTarget({ device: dev, protocol, profile, accessLevel, allowNormal: endpoint.normal_allowed, allowPrivileged: endpoint.privileged_allowed });
  };

  const handleAccessRequest = async (dev: Device, appType: 'xshell' | 'web', identity: 'normal' | 'privileged', webScheme?: WebScheme) => {
    if (appType === 'web') { openWebAccess(dev, identity === 'privileged' ? 'admin' : 'normal', webScheme); return; }
    const { path: terminalPath, app: terminalType } = getLocalTerminalConfig();
    if (terminalType !== 'standard' && !terminalPath) {
      showToast(isZh ? '请先在个人信息中配置终端路径' : 'Please configure terminal path in Profile first', 'info');
      return;
    }
    if (identity === 'privileged') { openMFAModal({ device: dev, appType: 'xshell', identity }); return; }
    launchLocalTerminal(dev, terminalPath, terminalType, 'normal');
  };

  const launchLocalTerminal = async (
    dev: Device, terminalPath: string, terminalType: string, level: 'normal' | 'admin',
    mfaCode?: string, fixedPw?: string, mfaNonce?: string,
  ) => {
    if (level === 'admin' && (!mfaCode || !fixedPw)) {
      openMFAModal({ device: dev, appType: 'xshell', identity: 'privileged' });
      return;
    }
    const user = level === 'admin' ? (dev.admin_username || 'admin') : (dev.normal_username || 'user');
    let sessionToken = '';
    let terminalMode: string | undefined;
    try {
      const payload = {
        app_type: terminalType, path: terminalPath, host: dev.ip_address, user,
        requester_username: currentUsername || 'unknown', access_level: level,
        ...(level === 'admin' ? { mfa_code: mfaCode, fixed_pin: fixedPw, mfa_nonce: mfaNonce } : {}),
      };
      const res = await fetch('/api/system/launch-terminal', { method: 'POST', headers: getAuthHeaders(true), body: JSON.stringify(payload) });
      const result = await res.json();
      if (level === 'admin' && !res.ok) {
        showToast(result.detail || (isZh ? '无法创建本地终端会话' : 'Unable to create local terminal session'), 'error');
        return;
      }
      if (level === 'admin' && result.requires_mfa) { openMFAModal({ device: dev, appType: 'xshell', identity: 'privileged' }); return; }
      if (level === 'admin' && !result.success && result.error && !result.error.includes('path not found') && !result.error.includes('Executable')) {
        showToast(result.error, 'error'); return;
      }
      if (result.success && result.session_token) { sessionToken = result.session_token; terminalMode = result.terminal_mode; }
      if (result.success && !result.client_side) {
        showToast(isZh ? '正在启动本地终端' : 'Launching local terminal', 'success');
        return;
      }
      if (level !== 'admin' && !result.success) {
        showToast(result.error || result.detail || (isZh ? '无法创建本地终端会话' : 'Unable to create local terminal session'), 'error');
        return;
      }
    } catch (err) {
      if (level === 'admin') { showToast(isZh ? 'MFA 验证请求失败' : 'MFA verification failed', 'error'); }
      else {
        console.error('Failed to fetch password for normal user launch', err);
        showToast(isZh ? '无法获取本地终端会话，请重试' : 'Unable to create the local terminal session. Please retry.', 'error');
      }
      return;
    }
    try {
      if (!sessionToken) {
        showToast(isZh ? '本地终端会话无效，请重试' : 'The local terminal session is invalid. Please retry.', 'error');
        return;
      }
      await launchTerminalAgent(sessionToken, terminalType, terminalPath || '', terminalMode);
      showToast(isZh ? `正在拉起 ${TERMINAL_APP_LABELS[terminalType] || 'Terminal'}` : `Launching ${TERMINAL_APP_LABELS[terminalType] || 'Terminal'}`, 'success');
    } catch (err) {
      console.error('Local Terminal Agent launch failed', err);
      showToast(formatTerminalAgentError(err, isZh), 'error');
    }
  };

  const handleMFAVerify = () => {
    if (fixedPassword.length < 6 || dynamicCode.length < 6) {
      showToast(isZh ? '请输入完整的验证码' : 'Enter complete code', 'info');
      return;
    }
    if (!mfaTarget) return;
    const { device, appType, sshProfileId, requestId } = mfaTarget;
    const [code, pin] = [dynamicCode, fixedPassword];
    if (appType === 'xshell') {
      const { path: terminalPath, app: terminalType } = getLocalTerminalConfig();
      if (terminalType !== 'standard' && !terminalPath) {
        showToast(isZh ? '请先在个人信息中配置终端路径' : 'Please configure terminal path in Profile first', 'info');
        return;
      }
      closeMFAModal();
      launchLocalTerminal(device, terminalPath, terminalType, 'admin', code, pin);
      return;
    }
    closeMFAModal();
    requestSession(device, 'admin', sshProfileId, code, pin, requestId);
  };

  const stopAutoLogin = () => {
    if (autoLoginModeRef.current) { autoLoginModeRef.current = false; setAutoLoginInProgress(false); }
  };

  const requestSession = async (dev: Device, accessLevel: 'normal' | 'admin', sshProfileId?: string, mfaCode?: string, fixedPw?: string, requestIdOverride?: string) => {
    const assetId = String(dev.asset_id || dev.id);
    const requestKey = JSON.stringify([assetId, sshProfileId || '', accessLevel]);
    if (sshSessionInFlightKeysRef.current.has(requestKey)) return;
    const requestId = requestIdOverride || sshSessionRequestIdsRef.current.get(requestKey) || createClientRequestId('pam-ssh');
    sshSessionRequestIdsRef.current.set(requestKey, requestId);
    sshSessionInFlightKeysRef.current.add(requestKey);
    try {
      const res = await fetch('/api/pam/sessions', {
        method: 'POST',
        headers: getAuthHeaders(true),
        body: JSON.stringify({
          asset_id: assetId, ...(sshProfileId ? { ssh_profile_id: sshProfileId } : {}),
          access_level: accessLevel, request_id: requestId, reason: '', mfa_code: mfaCode, fixed_pin: fixedPw,
        }),
      });
      const result = await res.json();
      if (!res.ok) {
        if (res.status === 409) sshSessionRequestIdsRef.current.delete(requestKey);
        showToast(result.detail || result.error || 'Failed to request session', 'error');
        stopAutoLogin();
        return;
      }
      if (result.requires_mfa) {
        setMfaTarget({ device: dev, appType: 'web', identity: 'privileged', sshProfileId, requestId });
        setFixedPassword(''); setDynamicCode(''); setShowMFAModal(true);
        return;
      }
      if (result.session_token) {
        sshSessionRequestIdsRef.current.delete(requestKey);
        const terminalUrl = `/terminal?session=${result.session_token}&hostname=${encodeURIComponent(dev.hostname || 'Terminal')}`;
        let opened = false;
        if (!autoLoginModeRef.current) {
          try {
            const popup = window.open(terminalUrl, '_blank');
            opened = Boolean(popup && !popup.closed);
            if (popup) popup.opener = null;
          } catch {
            opened = false;
          }
        }
        if (!opened) window.location.assign(terminalUrl);
      } else {
        stopAutoLogin();
      }
    } catch {
      showToast('Session request failed', 'error');
      stopAutoLogin();
    } finally {
      sshSessionInFlightKeysRef.current.delete(requestKey);
    }
  };

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get('auto') !== 'normal') return;
    const deviceId = params.get('device_id');
    if (!deviceId || autoLoginDeviceRef.current === deviceId) return;
    const target = devices.find((d) => d.id === deviceId);
    if (!target) { if (devices.length > 0) stopAutoLogin(); return; }
    autoLoginDeviceRef.current = deviceId; autoLoginModeRef.current = true; setAutoLoginInProgress(true);
    void requestSession(target, 'normal');
    params.delete('auto'); params.delete('device_id');
    window.history.replaceState(window.history.state, '', `${window.location.pathname}${params.toString() ? `?${params.toString()}` : ''}`);
  }, [devices]);

  const renderTreeNode = (node: AccessTreeNode, depth = 0): React.ReactNode => {
    const expanded = expandedTreeKeys.has(node.id);
    const selected = selectedTreeKey === node.id;
    const { Icon, tone } = TREE_ICON_MAP[node.kind];
    return (
      <div key={node.id}>
        <div className="group relative flex items-center gap-1.5" style={{ paddingLeft: `${depth * 14}px` }}>
          <button type="button" onClick={() => toggleTreeNode(node)} aria-label={expanded ? 'Collapse' : 'Expand'}
            className={`flex h-8 w-6 shrink-0 items-center justify-center rounded-lg transition-colors ${node.children.length ? 'text-slate-400 hover:bg-cyan-50 hover:text-cyan-700' : 'pointer-events-none text-transparent'}`}>
            {node.children.length ? (expanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />) : <span className="w-3" />}
          </button>
          <button type="button" onClick={() => { setSelectedTreeKey(node.id); setCurrentPage(1); }} aria-current={selected ? 'page' : undefined}
            className={`flex min-w-0 flex-1 items-center gap-2 rounded-xl border px-2.5 py-2 text-left text-xs transition-all ${selected ? 'border-cyan-200 bg-gradient-to-r from-cyan-50 to-white font-semibold text-cyan-800 shadow-sm' : 'border-transparent text-slate-600 hover:border-slate-100 hover:bg-slate-50'}`}>
            <span className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-lg ${selected ? 'bg-cyan-100 text-cyan-700' : tone}`}><Icon size={14} /></span>
            <span className="min-w-0 flex-1 truncate font-medium">{node.label}</span>
            <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold tabular-nums ${selected ? 'bg-white text-cyan-700 ring-1 ring-cyan-100' : 'bg-slate-100 text-slate-500'}`}>{node.count}</span>
          </button>
        </div>
        {expanded && node.children.length > 0 && <div>{node.children.map((child) => renderTreeNode(child, depth + 1))}</div>}
      </div>
    );
  };

  const renderEndpointActions = (dev: Device, endpoint: AccessEndpointSummary, isWinService: boolean) => {
    const protocol = endpoint.protocol.toLowerCase();
    const addr = `${endpoint.name} · ${endpoint.host}:${endpoint.port}`;
    const webAddr = `${addr}${endpoint.path || '/'}`;
    const suffix = endpoint.profile_id ? ` · ${endpoint.name}` : '';
    const buttons: React.ReactNode[] = [];
    if (protocol === 'ssh') {
      if (endpoint.normal_allowed) {
        buttons.push(<EntryActionButton key="wssh" icon={Globe} label="Web SSH" tone="cyan" title={addr}
          ariaLabel={isZh ? `在网页终端中以普通凭据连接 ${dev.hostname}${suffix}` : `Connect to ${dev.hostname} via Web SSH${suffix}`}
          onClick={() => { void requestSession(dev, 'normal', endpoint.profile_id || undefined); }} />);
        if (!endpoint.profile_id) {
          buttons.push(<EntryActionButton key="lssh" icon={Terminal} label={isZh ? '本地 SSH' : 'Local SSH'} tone="cyan"
            title={isZh ? '使用本地终端连接' : 'Connect using the local terminal'}
            ariaLabel={isZh ? `使用本地 SSH 连接 ${dev.hostname}` : `Connect to ${dev.hostname} via local SSH`}
            onClick={() => void handleAccessRequest(dev, 'xshell', 'normal')} />);
        }
      }
      if (endpoint.privileged_allowed) {
        buttons.push(<EntryActionButton key="pssh" icon={Lock} label={isZh ? '特权 SSH' : 'Privileged SSH'} tone="orange"
          title={`${addr} · ${isZh ? '需要 MFA' : 'MFA required'}`}
          ariaLabel={isZh ? `在网页终端中以特权凭据连接 ${dev.hostname}${suffix}` : `Open a privileged browser terminal for ${dev.hostname}${suffix}`}
          onClick={() => { void requestSession(dev, 'admin', endpoint.profile_id || undefined); }} />);
        if (!endpoint.profile_id) {
          buttons.push(<EntryActionButton key="lpriv" icon={Lock} label={isZh ? '本地特权' : 'Local privileged'} tone="orange"
            ariaLabel={isZh ? `使用特权凭据通过本地终端连接 ${dev.hostname}` : `Open a local terminal for ${dev.hostname} with privileged credentials`}
            onClick={() => void handleAccessRequest(dev, 'xshell', 'privileged')} />);
        }
      }
    } else if (protocol === 'rdp' || protocol === 'vnc') {
      const proto = protocol.toUpperCase();
      if (endpoint.normal_allowed) buttons.push(<EntryActionButton key="rn" icon={Monitor} label={isZh ? '普通' : 'Normal'} tone="emerald" title={addr}
        ariaLabel={isZh ? `使用普通凭据通过 ${proto} 连接 ${dev.hostname}，${endpoint.name}` : `Connect to ${dev.hostname} over ${proto} with standard credentials, ${endpoint.name}`}
        onClick={() => openRemoteDesktop(dev, endpoint, 'normal')} />);
      if (endpoint.privileged_allowed) buttons.push(<EntryActionButton key="rp" icon={Lock} label={isZh ? '特权' : 'Privileged'} tone="orange" title={addr}
        ariaLabel={isZh ? `使用管理员凭据通过 ${proto} 连接 ${dev.hostname}，${endpoint.name}` : `Connect to ${dev.hostname} over ${proto} with administrator credentials, ${endpoint.name}`}
        onClick={() => openRemoteDesktop(dev, endpoint, 'admin')} />);
    } else if (protocol === 'http' || protocol === 'https') {
      if (endpoint.normal_allowed) buttons.push(<EntryActionButton key="wn" icon={Globe} label={isZh ? '普通' : 'Normal'} tone="cyan" title={webAddr}
        ariaLabel={isZh ? `普通访问 ${dev.hostname} 的 Web 入口 ${endpoint.name}` : `Open ${dev.hostname}'s Web entry ${endpoint.name} with standard access`}
        onClick={() => void openWebAccess(dev, 'normal', protocol as WebScheme, endpoint)} />);
      if (endpoint.privileged_allowed) buttons.push(<EntryActionButton key="wp" icon={Lock} label={isZh ? '特权' : 'Privileged'} tone="orange" title={webAddr}
        ariaLabel={isZh ? `特权访问 ${dev.hostname} 的 Web 入口 ${endpoint.name}` : `Open ${dev.hostname}'s Web entry ${endpoint.name} with privileged access`}
        onClick={() => void openWebAccess(dev, 'admin', protocol as WebScheme, endpoint)} />);
    }
    if (isWinService) {
      buttons.push(
        <button key="winsvc" type="button" onClick={() => openWindowsServiceManagement(dev)} title={isZh ? '管理 Windows 服务' : 'Manage Windows services'}
          className="inline-flex items-center gap-2 rounded-xl border border-cyan-200 bg-cyan-50 px-3 py-2 text-[10px] font-black text-cyan-700 transition-all hover:border-cyan-500 hover:bg-cyan-100">
          <Settings className="h-3.5 w-3.5" />{isZh ? '服务管理' : 'Services'}
        </button>,
      );
    }
    return buttons;
  };

  const renderEndpointRows = (dev: Device) => {
    const endpoints = getAccessEndpoints(dev);
    if (!endpoints.length) {
      if (accessEndpointsLoading) return <span role="status" className="px-3 text-xs text-slate-400">{isZh ? '加载入口…' : 'Loading entries…'}</span>;
      return <span className="px-3 text-xs text-slate-400">{accessEndpointsError ? (isZh ? '入口状态不可用' : 'Entry state unavailable') : (isZh ? '未配置接入方式' : 'No configured access method')}</span>;
    }
    const windowsServiceEndpoint = (dev.platform || '').toLowerCase().includes('windows')
      ? endpoints.find((ep) => ep.protocol.toLowerCase() === 'rdp' && endpointCanConnect(ep))
      : undefined;
    return (
      <div className="min-w-0 space-y-1">
        {endpoints.map((endpoint) => {
          const protocol = endpoint.protocol.toLowerCase();
          const name = isZh && endpoint.source_type === 'legacy_ssh' ? '主通道' : endpoint.name;
          const host = endpoint.host.includes(':') ? `[${endpoint.host}]` : endpoint.host;
          const label = `${protocol.toUpperCase()} · ${name} · ${host}:${endpoint.port}${endpoint.path || ''}`;
          const canConnect = endpointCanConnect(endpoint);
          return (
            <div key={endpoint.id} className="grid min-h-8 min-w-0 items-center" style={{ gridTemplateColumns: `minmax(0, 1fr) ${CONNECTION_COL_WIDTH}px` }}>
              <span title={label} className="min-w-0 truncate px-3 text-[11px] font-medium text-slate-700">{label}</span>
              <div className="flex flex-wrap items-center gap-1.5 px-3">
                {canConnect ? renderEndpointActions(dev, endpoint, endpoint === windowsServiceEndpoint) : (
                  <span className="text-[11px] text-slate-500">{!endpoint.enabled ? (isZh ? '已停用' : 'Disabled') : (isZh ? '不可连接' : 'Unavailable')}</span>
                )}
              </div>
            </div>
          );
        })}
      </div>
    );
  };

  const renderAccessTable = () => {
    const availability = (dev: Device) => {
      const value = dev.availability_status || (dev.status === 'online' || dev.status === 'offline' ? dev.status : 'unknown');
      return value === 'online' ? { label: isZh ? '在线' : 'Online', className: 'bg-emerald-50 text-emerald-700' }
        : value === 'offline' ? { label: isZh ? '离线' : 'Offline', className: 'bg-rose-50 text-rose-700' }
          : { label: isZh ? '未知' : 'Unknown', className: 'bg-slate-100 text-slate-600' };
    };
    const thCls = 'sticky top-0 z-10 bg-slate-50/95 px-3 py-3 text-left text-[11px] font-semibold text-slate-500';
    return (
      <DataTable className="w-full text-left" style={{ minWidth: 860, tableLayout: 'fixed' }}
        exportConfig={{ filename: 'access-center', language: isZh ? 'zh' : 'en', disabled: filteredDevices.length === 0, exportData: accessExportData }}>
        <colgroup><col style={{ width: '22%' }} /><col style={{ width: '13%' }} /><col style={{ width: '11%' }} /><col style={{ width: '9%' }} /><col /><col style={{ width: CONNECTION_COL_WIDTH }} /></colgroup>
        <thead>
          <tr className="border-b border-slate-200 bg-slate-50/80">
            <th className={thCls}>{isZh ? '设备 / IP' : 'Device / IP'}</th>
            <th className={thCls}>{isZh ? '角色 / 类型' : 'Role / type'}</th>
            <th className={thCls}>{isZh ? '站点' : 'Site'}</th>
            <th className={thCls} title={isZh ? '设备状态不代表 SSH、RDP、VNC 或 Web 登录已成功' : 'Device status does not mean SSH, RDP, VNC, or Web login succeeded'}>{isZh ? '设备状态' : 'Device status'}</th>
            <th style={{ paddingInline: 12 }} className="sticky top-0 z-20 bg-slate-50/95 py-3 text-left text-[11px] font-semibold text-slate-500">{isZh ? '接入入口' : 'Access entry'}</th>
            <th style={{ paddingInline: 12 }} className="sticky top-0 z-20 bg-slate-50/95 py-3 text-left text-[11px] font-semibold text-slate-500">{isZh ? '连接' : 'Connect'}</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {currentData.length ? currentData.map((dev) => {
            const state = availability(dev);
            const roleOrType = accessRoleLabel(dev, isZh);
            const isFav = favoriteDeviceIds.includes(dev.id);
            return (
              <tr key={dev.id} className="group hover:bg-slate-50">
                <td className="px-3 py-2.5">
                  <div className="flex min-w-0 items-center gap-2">
                    <Server className={`h-4 w-4 shrink-0 ${state.label === (isZh ? '在线' : 'Online') ? 'text-emerald-600' : 'text-slate-400'}`} />
                    <span className="min-w-0 flex-1 truncate text-sm font-semibold text-slate-800" title={dev.hostname || dev.ip_address}>{dev.hostname || dev.ip_address || '—'}</span>
                    <button type="button" onClick={(e) => { e.stopPropagation(); onToggleFavorite?.(dev); }}
                      aria-label={isFav ? (isZh ? `取消收藏 ${dev.hostname}` : `Remove ${dev.hostname} from favorites`) : (isZh ? `收藏 ${dev.hostname}` : `Add ${dev.hostname} to favorites`)}
                      title={isFav ? (isZh ? '取消收藏' : 'Remove from favorites') : (isZh ? '加入收藏' : 'Add to favorites')}
                      className={`shrink-0 rounded p-1 ${isFav ? 'text-amber-500' : 'text-slate-300 hover:text-amber-500'}`}>
                      <Star size={13} fill={isFav ? 'currentColor' : 'none'} />
                    </button>
                  </div>
                  <div className="ml-6 truncate font-mono text-[11px] text-slate-500" title={dev.ip_address}>{dev.ip_address || '—'}</div>
                </td>
                <td className="px-3 py-2.5"><span className="block truncate text-xs font-medium text-slate-700" title={roleOrType}>{roleOrType}</span></td>
                <td className="px-3 py-2.5"><span className="block truncate text-xs text-slate-600" title={dev.site_name || dev.site}>{dev.site_name || dev.site || (isZh ? '未分配站点' : 'Unassigned site')}</span></td>
                <td className="px-3 py-2.5"><span className={`inline-flex rounded-full px-2 py-1 text-[11px] font-semibold ${state.className}`}>{state.label}</span></td>
                <td colSpan={2} style={{ paddingInline: 0 }} className="bg-white py-2.5 group-hover:bg-slate-50">{renderEndpointRows(dev)}</td>
              </tr>
            );
          }) : (
            <tr><td colSpan={6} className="py-12 text-center text-sm text-slate-400">{isZh ? '当前筛选下没有匹配设备' : 'No devices match these filters'}</td></tr>
          )}
        </tbody>
      </DataTable>
    );
  };

  if (autoLoginInProgress) {
    return (
      <div className="flex h-full min-h-[320px] items-center justify-center bg-slate-950 text-white">
        <div className="text-center">
          <div className="mx-auto h-9 w-9 animate-spin rounded-full border-2 border-cyan-400/30 border-t-cyan-400" />
          <p className="mt-4 text-sm font-semibold">正在建立普通账号会话...</p>
          <p className="mt-1 text-xs text-white/45">登录成功后将自动进入终端</p>
        </div>
      </div>
    );
  }

  const statCards = [
    {
      label: isZh ? 'CMDB 资产' : 'CMDB assets', value: assetsTotal ?? '—', icon: Server, tone: 'blue',
      note: assetsTotalError ? (isZh ? '统计暂不可用，自动重试中' : 'Summary unavailable; retrying')
        : assetsTotal === null ? (isZh ? '正在读取资产管理汇总' : 'Loading Asset Management summary')
          : (isZh ? '网络设备 + 服务器' : 'Network devices + servers'),
    },
    { label: isZh ? '工作台设备' : 'Workspace devices', value: nodeStats.total, note: selectedTreeLabel, icon: Database, tone: 'cyan' },
    { label: isZh ? '设备在线' : 'Device online', value: nodeStats.online, note: isZh ? '不代表协议登录成功' : 'Does not confirm login', icon: Activity, tone: 'emerald' },
    { label: isZh ? '终端入口' : 'Terminal entries', value: nodeStats.terminal, note: 'SSH / RDP / VNC', icon: Terminal, tone: 'violet' },
    { label: isZh ? 'Web 入口' : 'Web entries', value: nodeStats.web, note: 'HTTP / HTTPS', icon: Wifi, tone: 'amber' },
  ];

  return (
    <div className="flex flex-col h-full animate-in fade-in duration-500 overflow-hidden text-slate-700 font-sans" style={{ background: '#f8fafc' }}>
      <PageHero
        icon={Database}
        title={isZh ? '操作工作台' : 'Operation Workspace'}
        subtitle={isZh ? '资产统一入口 · 安全受控访问' : 'Unified asset gateway · Controlled secure access'}
        extras={
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
            <div className="group relative w-full min-w-0 sm:w-72 lg:w-80">
              <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--ui-fg-subtle)] transition-colors group-focus-within:text-[var(--ui-accent)]" aria-hidden="true" />
              <input type="search" autoComplete="off" value={searchQuery} onChange={(e) => { setSearchQuery(e.target.value); setCurrentPage(1); }}
                placeholder={isZh ? '搜索名称、IP、角色或站点…' : 'Search name, IP, role, or site…'}
                aria-label={isZh ? '搜索名称、IP、角色或站点' : 'Search name, IP, role, or site'}
                className="h-10 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] pl-9 pr-3 text-sm font-medium text-[var(--ui-fg)] outline-none transition focus:border-[var(--ui-accent)] focus:ring-2 focus:ring-[var(--ui-accent)]/15" />
            </div>
            <div role="group" aria-label={isZh ? '按接入方式筛选' : 'Filter by access method'} className="grid w-full grid-cols-5 gap-1 rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface-muted)] p-1 sm:w-auto">
              {(['ALL', 'SSH', 'RDP', 'VNC', 'WEB'] as AccessCategory[]).map((category) => (
                <button key={category} type="button" onClick={() => { setActiveCategory(category); setCurrentPage(1); }} aria-pressed={activeCategory === category}
                  className={`min-h-9 min-w-0 rounded-lg border px-2 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)] ${activeCategory === category ? 'border-[var(--ui-accent)] bg-[var(--ui-accent)] text-white shadow-sm' : 'border-transparent bg-transparent text-[var(--ui-fg-muted)] hover:border-[var(--ui-border-strong)] hover:bg-[var(--ui-surface)] hover:text-[var(--ui-fg)]'}`}>
                  {category}
                </button>
              ))}
            </div>
          </div>
        }
      />
      <div className="min-h-0 flex-1 overflow-auto p-3 custom-scrollbar">
        {(accessEndpointsLoading || accessEndpointsError) && (
          <div role={accessEndpointsError ? 'alert' : 'status'} aria-live={accessEndpointsError ? 'assertive' : 'polite'}
            className={`mb-4 flex flex-wrap items-center gap-2 rounded-xl border px-3.5 py-2.5 text-xs ${accessEndpointsError ? 'border-amber-200 bg-amber-50 text-amber-800' : 'border-cyan-100 bg-cyan-50/60 text-cyan-800'}`}>
            {accessEndpointsError ? <AlertCircle size={14} className="shrink-0" /> : <Loader2 size={14} className="shrink-0 animate-spin" />}
            <span className="flex-1">{accessEndpointsError?.message || (isZh ? '正在批量加载接入入口…' : 'Loading access entries in batches…')}</span>
            {accessEndpointsError && accessEndpointsError.status !== 401 && accessEndpointsError.status !== 403 && (
              <button type="button" onClick={() => setAccessEndpointsRetry((c) => c + 1)} className="font-bold underline underline-offset-2">{isZh ? '重试' : 'Retry'}</button>
            )}
          </div>
        )}
        <div className="mb-3 flex flex-wrap gap-2">
          {statCards.map(({ label, value, note, icon: StatIcon, tone }) => (
            <div key={label} className="flex min-w-[155px] flex-1 items-center gap-2.5 rounded-xl border border-slate-200/80 bg-white px-3 py-2 shadow-sm">
              <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border ${STAT_TONES[tone]}`}><StatIcon size={15} /></span>
              <div className="min-w-0">
                <div className="truncate text-[10px] font-semibold text-slate-500">{label}</div>
                <div className="mt-0.5 flex items-baseline gap-2">
                  <span className="text-lg font-bold tabular-nums text-slate-800">{value}</span>
                  <span className="truncate text-[10px] text-slate-400">{note}</span>
                </div>
              </div>
            </div>
          ))}
        </div>
        <p className="mb-2 text-[11px] text-slate-500">
          {isZh ? '资产数来自 CMDB 资产台账；列表按逻辑设备统计。在线状态、入口配置和连接成功分别显示。' : 'CMDB counts physical assets; the list counts logical devices. Online state, configured entries, and connection success are separate.'}
        </p>
        <div className={`grid min-h-0 grid-cols-1 gap-3 ${accessTreeCollapsed ? 'xl:grid-cols-[48px_minmax(0,1fr)]' : 'xl:grid-cols-[245px_minmax(0,1fr)]'}`}>
          <aside className={`relative rounded-2xl border border-slate-200 bg-white shadow-sm ${accessTreeCollapsed ? 'p-2' : 'p-3'}`}>
            <div className={`mb-3 border-b border-slate-100 px-2 pb-3 ${accessTreeCollapsed ? 'hidden' : ''}`}>
              <div className="flex items-center gap-2.5">
                <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-gradient-to-br from-cyan-50 to-violet-50 text-cyan-600"><FolderTree size={16} /></span>
                <div className="min-w-0">
                  <div className="text-sm font-bold text-slate-800">{isZh ? '节点分类' : 'Node groups'}</div>
                  <div className="mt-0.5 truncate text-[11px] text-slate-400">{isZh ? '按站点、类型和角色定位' : 'Find by site, type, or role'}</div>
                </div>
              </div>
              <div className="mt-3 flex items-center justify-between rounded-xl bg-slate-50 px-2.5 py-2 text-[10px] font-semibold text-slate-500">
                <span>{isZh ? '已筛选节点' : 'Filtered nodes'}</span>
                <span className="font-mono font-bold text-cyan-700">{baseFilteredDevices.length}</span>
              </div>
            </div>
            <button type="button" onClick={() => setAccessTreeCollapsed((c) => !c)}
              title={accessTreeCollapsed ? (isZh ? '展开资产分类树' : 'Expand asset tree') : (isZh ? '折叠资产分类树' : 'Collapse asset tree')}
              aria-label={accessTreeCollapsed ? (isZh ? '展开资产分类树' : 'Expand asset tree') : (isZh ? '折叠资产分类树' : 'Collapse asset tree')}
              className={`rounded-lg p-1.5 text-slate-400 transition-colors hover:bg-cyan-50 hover:text-cyan-700 ${accessTreeCollapsed ? 'mx-auto block' : 'absolute right-3 top-3'}`}>
              {accessTreeCollapsed ? <FolderTree size={15} /> : <ChevronRight size={15} className="rotate-180" />}
            </button>
            <div className={accessTreeCollapsed ? 'hidden' : ''}>{renderTreeNode(accessTree)}</div>
          </aside>
          <div className="min-w-0 overflow-visible rounded-2xl border border-slate-200 bg-white shadow-sm">
            <div className="flex flex-wrap items-center gap-2 border-b border-slate-100 bg-gradient-to-r from-white to-cyan-50/30 px-3 py-2 text-xs text-slate-500">
              <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-cyan-50 text-cyan-600"><Database size={14} /></span>
              <div>
                <div className="text-[10px] font-bold uppercase tracking-[0.12em] text-slate-400">{isZh ? '节点清单' : 'Node inventory'}</div>
                <div className="mt-0.5 flex items-center gap-1.5"><span>{isZh ? '当前分类' : 'Current branch'}:</span><span className="font-semibold text-cyan-700">{selectedTreeLabel}</span></div>
              </div>
              <span className="ml-auto tabular-nums">{totalCount} {isZh ? '台设备' : 'devices'}</span>
            </div>
            <div className="min-h-0 overflow-visible">{renderAccessTable()}</div>
          </div>
        </div>
      </div>
      <Pagination currentPage={currentPage} totalItems={totalCount} itemsPerPage={pageSize}
        onItemsPerPageChange={(size) => { setPageSize(size); setCurrentPage(1); }} onPageChange={setCurrentPage} language={language} />
      {showMFAModal && mfaTarget && (
        <DeviceMfaModal isZh={isZh} currentUsername={currentUsername} target={mfaTarget}
          fixedPin={fixedPassword} dynamicCode={dynamicCode} showFixedPin={showFixedPassword}
          onFixedPinChange={setFixedPassword} onDynamicCodeChange={setDynamicCode}
          onToggleFixedPin={() => setShowFixedPassword((v) => !v)} onClose={closeMFAModal} onVerify={handleMFAVerify} />
      )}
      <WebAccessRequestModal
        isOpen={Boolean(webAccessTarget)}
        asset={webAccessTarget ? { hostname: webAccessTarget.hostname, management_ip: webAccessTarget.ip_address } : null}
        profiles={webAccessProfiles} accessLevel={webAccessLevel} profileId={webAccessProfileId}
        allowPrivileged={webAccessAllowPrivileged} reason={webAccessReason} requesting={webAccessRequesting}
        language={language} onAccessLevelChange={setWebAccessLevel} onProfileChange={setWebAccessProfileId}
        onReasonChange={(reason) => { if (reason.trim() !== webAccessReason.trim()) setWebAccessRequestId(createClientRequestId('pam-web')); setWebAccessReason(reason); }}
        onClose={closeWebAccess} onSubmit={() => void requestWebAccess()} />
      <WindowsServiceModal isOpen={Boolean(windowsServiceTarget)} assetId={windowsServiceTarget?.asset_id || null}
        hostname={windowsServiceTarget?.hostname} language={language} showToast={showToast} onClose={() => setWindowsServiceTarget(null)} />
      {remoteDesktopTarget && (
        <RemoteDesktopAccessModal assetId={remoteDesktopTarget.device.asset_id || ''} hostname={remoteDesktopTarget.device.hostname}
          ipAddress={remoteDesktopTarget.profile.target_host || remoteDesktopTarget.device.ip_address}
          protocol={remoteDesktopTarget.protocol} profile={remoteDesktopTarget.profile}
          allowNormal={remoteDesktopTarget.allowNormal} allowPrivileged={remoteDesktopTarget.allowPrivileged}
          initialAccessLevel={remoteDesktopTarget.accessLevel} language={language} onClose={() => setRemoteDesktopTarget(null)} />
      )}
    </div>
  );
}
