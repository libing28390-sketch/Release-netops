import React, { useState, useMemo, useEffect, useRef } from 'react';
import {
  Search, Terminal, Monitor, Lock, Info,
  Copy, ShieldCheck, RefreshCw, ChevronLeft, ChevronRight, Send, ChevronDown, UserCheck,
  Database, Server, Cpu, Key, FolderTree, Globe, X, Activity, Wifi, Star, Settings, Loader2, AlertCircle
} from 'lucide-react';
import { motion, AnimatePresence } from 'motion/react';
import TerminalWindow from '../components/access/TerminalWindow';
import { DataTable } from '../components/DataTable';
import { PasswordInputField } from '../components/ui/PasswordInputField';
import Pagination from '../components/Pagination';
import PageHero from '../components/PageHero';
import DeviceMfaModal from './AccessCenterTab/components/DeviceMfaModal';
import { createPamWebSession, ensurePamWebAgent, launchPamWebSession, type WebAccessLevel } from '../api/pamWeb';
import { createClientRequestId } from '../api/http';
import type { WebAccessProfile, RemoteDesktopProfile, RemoteDesktopProtocol } from './AssetManagement/types';
import { WebAccessRequestModal } from './AssetManagement/components/WebAccessRequestModal';
import WindowsServiceModal from './AccessCenterTab/components/WindowsServiceModal';
import { formatTerminalAgentError, getLocalTerminalConfig, TERMINAL_APP_LABELS } from '../utils/localTerminal';
import { buildAccessCenterExportData } from './AccessCenterTab/exportData';
import { listAccessEndpointSummariesBatch, type AccessEndpointSummary } from '../api/pamAccessEndpoints';
import type { RemoteDesktopAccessLevel } from '../api/pamRemoteDesktop';
import { ApiError } from '../api/http';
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
  /** True when the linked asset has at least one enabled HTTP(S) entry. */
  web_access_enabled?: boolean;
  web_http_enabled?: boolean;
  web_https_enabled?: boolean;
  winrm_enabled?: boolean;
}

type WebScheme = 'http' | 'https';
type AccessCategory = 'ALL' | 'SSH' | 'RDP' | 'VNC' | 'WEB';


type AccessTreeKind = 'root' | 'site' | 'type' | 'role';
interface AccessTreeNode {
  id: string;
  label: string;
  kind: AccessTreeKind;
  count: number;
  children: AccessTreeNode[];
  deviceIds: string[];
}

function accessSiteOf(device: Device, isZh: boolean): { key: string; label: string } {
  const label = device.site_name || device.site || (isZh ? '未分配站点' : 'Unassigned site');
  return { key: device.site_id || label, label };
}

function accessTypeOf(device: Device, isZh: boolean): { key: string; label: string } {
  const raw = `${device.device_category || ''} ${device.role || ''} ${device.platform || ''}`.toLowerCase();
  if (/(server|linux|windows|unix)/.test(raw)) return { key: 'server', label: isZh ? '服务器' : 'Servers' };
  if (/(firewall|fw|router|switch|network|f5|load.?balanc|wireless|ap)/.test(raw)) return { key: 'network', label: isZh ? '网络设备' : 'Network devices' };
  return { key: 'other', label: isZh ? '其他资产' : 'Other assets' };
}

function accessRoleOf(device: Device, isZh: boolean): { key: string; label: string } {
  const raw = `${device.role || ''} ${device.device_category || ''} ${device.platform || ''}`.toLowerCase();
  if (/(firewall|fw|防火墙)/.test(raw)) return { key: 'firewall', label: isZh ? '防火墙' : 'Firewalls' };
  if (/(router|路由)/.test(raw)) return { key: 'router', label: isZh ? '路由器' : 'Routers' };
  if (/(load.?balanc|f5|负载)/.test(raw)) return { key: 'load_balancer', label: isZh ? '负载均衡' : 'Load balancers' };
  if (/(switch|交换)/.test(raw)) return { key: 'switch', label: isZh ? '交换机' : 'Switches' };
  if (/(server|linux|windows|unix)/.test(raw)) return { key: 'server', label: isZh ? '服务器' : 'Servers' };
  return { key: 'other', label: isZh ? '其他角色' : 'Other roles' };
}

function accessRoleLabel(device: Device, isZh: boolean): string {
  const raw = String(device.role || device.device_category || '').trim();
  if (!raw) return accessTypeOf(device, isZh).label;
  if (!isZh) return raw;
  const known: Record<string, string> = {
    switch: '交换机',
    firewall: '防火墙',
    router: '路由器',
    load_balancer: '负载均衡',
    wireless_ap: '无线 AP',
    wireless_controller: '无线控制器',
    core: '核心层',
    distribution: '汇聚层',
    access: '接入层',
    server: '服务器',
    network_device: '网络设备',
    rack_server: '机架式服务器',
    blade_server: '刀片服务器',
    tower_server: '塔式服务器',
    high_density: '高密度服务器',
    gpu_server: 'GPU 服务器',
    storage_server: '存储服务器',
    virtual_host: '虚拟/物理宿主机',
    other: '其他',
  };
  return known[raw.toLowerCase()] || raw;
}

function buildAccessTree(devices: Device[], isZh: boolean): AccessTreeNode {
  const root: AccessTreeNode = {
    id: 'root',
    label: isZh ? '全部资产' : 'All assets',
    kind: 'root',
    count: devices.length,
    children: [],
    deviceIds: devices.map((device) => device.id),
  };
  const findOrCreate = (parent: AccessTreeNode, id: string, label: string, kind: AccessTreeKind) => {
    let node = parent.children.find((item) => item.id === id);
    if (!node) {
      node = { id, label, kind, count: 0, children: [], deviceIds: [] };
      parent.children.push(node);
    }
    return node;
  };
  devices.forEach((device) => {
    const site = accessSiteOf(device, isZh);
    const type = accessTypeOf(device, isZh);
    const role = accessRoleOf(device, isZh);
    const siteNode = findOrCreate(root, `site:${site.key}`, site.label, 'site');
    const typeNode = findOrCreate(siteNode, `${siteNode.id}:type:${type.key}`, type.label, 'type');
    const roleNode = findOrCreate(typeNode, `${typeNode.id}:role:${role.key}`, role.label, 'role');
    [siteNode, typeNode, roleNode].forEach((node) => {
      node.count += 1;
      node.deviceIds.push(device.id);
    });
  });
  return root;
}

interface AccessCenterTabProps {
  devices: Device[];
  assetsTotal: number | null;
  assetsTotalError: string | null;
  language: string;
  showToast: (msg: string, type: 'success' | 'error' | 'info') => void;
  favoriteDeviceIds?: string[];
  onToggleFavorite?: (device: Device) => void;
}

export default function AccessCenterTab({
  devices,
  assetsTotal,
  assetsTotalError,
  language,
  showToast,
  favoriteDeviceIds = [],
  onToggleFavorite,
}: AccessCenterTabProps) {
  const isZh = language === 'zh';
  const [searchQuery, setSearchQuery] = useState('');

  // Read ?q= URL param on mount to pre-fill search (deep-link from NPA hop popover)
  useEffect(() => {
    try {
      const params = new URLSearchParams(window.location.search);
      const q = params.get('q');
      if (q) setSearchQuery(q);
    } catch { /* ignore */ }
  }, []);
  const [activeCategory, setActiveCategory] = useState<AccessCategory>('ALL');
  const [currentPage, setCurrentPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [selectedTreeKey, setSelectedTreeKey] = useState('root');
  const [expandedTreeKeys, setExpandedTreeKeys] = useState<Set<string>>(new Set(['root']));
  const [accessTreeCollapsed, setAccessTreeCollapsed] = useState(false);

  // --- MFA Logic ---
  const [showMFAModal, setShowMFAModal] = useState(false);
  const [fixedPassword, setFixedPassword] = useState('');
  const [showFixedPassword, setShowFixedPassword] = useState(false);
  const [dynamicCode, setDynamicCode] = useState('');
  // Kept only for backward-compatible request payloads; the active flow uses
  // the authenticator TOTP code directly and never requests a webhook code.
  const [mfaNonce, setMfaNonce] = useState('');
  const [mfaTarget, setMfaTarget] = useState<{ device: Device; appType: 'xshell' | 'web'; identity: 'normal' | 'privileged'; sshProfileId?: string; requestId?: string } | null>(null);
  // Legacy webhook-request state is retained for old sessions only; the
  // rendered authorization dialog no longer exposes it.
  const [isSending, setIsSending] = useState(false);
  const [countdown, setCountdown] = useState(0);
  const [approvers] = useState<Array<{ id: string; username: string }>>([]);
  const [selectedApproverId, setSelectedApproverId] = useState('');

  // Web PAM uses the asset's configured HTTP(S) entries. Credentials are
  // entered by the user inside the workstation system browser.
  const [webAccessTarget, setWebAccessTarget] = useState<Device | null>(null);
  const [webAccessProfiles, setWebAccessProfiles] = useState<WebAccessProfile[]>([]);
  const [webAccessProfileId, setWebAccessProfileId] = useState('');
  const [webAccessLevel, setWebAccessLevel] = useState<WebAccessLevel>('normal');
  const [webAccessAllowPrivileged, setWebAccessAllowPrivileged] = useState(false);
  const [webAccessRequestId, setWebAccessRequestId] = useState('');
  const [webAccessReason, setWebAccessReason] = useState('');
  const [webAccessRequesting, setWebAccessRequesting] = useState(false);
  const webAccessInFlightRef = useRef(false);
  const sshSessionRequestIdsRef = useRef(new Map<string, string>());
  const sshSessionInFlightKeysRef = useRef(new Set<string>());
  const [windowsServiceTarget, setWindowsServiceTarget] = useState<Device | null>(null);
  const [accessEndpointsByAssetId, setAccessEndpointsByAssetId] = useState<Record<string, AccessEndpointSummary[]>>({});
  const [accessEndpointsLoading, setAccessEndpointsLoading] = useState(false);
  const [accessEndpointsError, setAccessEndpointsError] = useState<{ status: number | null; message: string } | null>(null);
  const [accessEndpointsRetry, setAccessEndpointsRetry] = useState(0);
  const [remoteDesktopTarget, setRemoteDesktopTarget] = useState<{ device: Device; protocol: RemoteDesktopProtocol; profile: RemoteDesktopProfile; accessLevel: RemoteDesktopAccessLevel; allowNormal: boolean; allowPrivileged: boolean } | null>(null);

  useEffect(() => {
    if (!webAccessTarget) return;
    setWebAccessRequestId(createClientRequestId('pam-web'));
  }, [webAccessTarget, webAccessProfileId, webAccessLevel, webAccessReason]);

  const accessAssetIds = useMemo(
    () => Array.from(new Set((devices || []).map(device => String(device.asset_id || '').trim()).filter(Boolean))),
    [devices],
  );
  const accessAssetIdsKey = accessAssetIds.join(',');

  useEffect(() => {
    const assetIds = accessAssetIdsKey ? accessAssetIdsKey.split(',') : [];
    const controller = new AbortController();
    let active = true;
    if (assetIds.length === 0) {
      setAccessEndpointsByAssetId({});
      setAccessEndpointsError(null);
      setAccessEndpointsLoading(false);
      return () => controller.abort();
    }

    setAccessEndpointsLoading(true);
    setAccessEndpointsError(null);
    listAccessEndpointSummariesBatch(assetIds, controller.signal)
      .then(endpoints => {
        if (!active) return;
        const grouped: Record<string, AccessEndpointSummary[]> = {};
        endpoints.forEach(endpoint => {
          const assetId = String(endpoint.asset_id || '').trim();
          if (!assetId) return;
          (grouped[assetId] ||= []).push(endpoint);
        });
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
        setAccessEndpointsByAssetId({});
        setAccessEndpointsError({ status, message });
      })
      .finally(() => {
        if (active) setAccessEndpointsLoading(false);
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [isZh, accessAssetIdsKey, accessEndpointsRetry]);

  // Real current username from session
  const [currentUsername, setCurrentUsername] = useState<string>('');
  const autoLoginDeviceRef = useRef<string | null>(null);
  const [autoLoginInProgress, setAutoLoginInProgress] = useState(() => {
    try {
      return new URLSearchParams(window.location.search).get('auto') === 'normal';
    } catch {
      return false;
    }
  });
  const autoLoginModeRef = useRef(autoLoginInProgress);

  // Resolve the real requester from the authenticated session.  Device
  // authorization must never trust a username supplied by the browser.
  useEffect(() => {
    const fetchCurrentUser = async () => {
      try {
        const token = localStorage.getItem('netops_token');
        const headers = token ? { Authorization: `Bearer ${token}` } : {};
        const sessionRes = await fetch('/api/session', { headers });
        if (sessionRes.ok) {
          const sessionData = await sessionRes.json();
          setCurrentUsername(sessionData.user?.username || '');
        }
      } catch (err) {
        console.error('Failed to fetch current user', err);
      }
    };
    fetchCurrentUser();
  }, []);

  const getAccessEndpoints = (dev: Device, protocol?: string) => {
    const assetId = String(dev.asset_id || '').trim();
    const endpoints = accessEndpointsByAssetId[assetId] || [];
    return protocol ? endpoints.filter(endpoint => endpoint.protocol.toLowerCase() === protocol) : endpoints;
  };

  const endpointUsesExpectedMode = (endpoint: AccessEndpointSummary) => {
    const protocol = endpoint.protocol.toLowerCase();
    if (protocol === 'ssh') return endpoint.access_mode === 'pam_terminal';
    if (protocol === 'rdp' || protocol === 'vnc') return endpoint.access_mode === 'pam_guacamole';
    if (protocol === 'http' || protocol === 'https') return endpoint.access_mode === 'pam_web_agent';
    return false;
  };

  const getTerminalProtocol = (dev: Device): 'SSH' | null =>
    getAccessEndpoints(dev, 'ssh').some(endpoint => endpoint.enabled && endpointUsesExpectedMode(endpoint)) ? 'SSH' : null;

  const getRemoteDesktopProfiles = (dev: Device, protocol: RemoteDesktopProtocol): RemoteDesktopProfile[] =>
    getAccessEndpoints(dev, protocol).filter(endpoint => endpoint.enabled && endpointUsesExpectedMode(endpoint) && endpoint.profile_id).map(endpoint => ({
      id: endpoint.profile_id,
      asset_id: endpoint.asset_id,
      protocol,
      profile_name: endpoint.name,
      target_host: endpoint.host,
      port: Number(endpoint.port),
      enabled: endpoint.enabled,
    }));

  const getRemoteDesktopProfile = (dev: Device, protocol: RemoteDesktopProtocol) => getRemoteDesktopProfiles(dev, protocol)[0];

  const hasHttpWebAccess = (dev: Device) => getAccessEndpoints(dev).some(endpoint =>
    (endpoint.protocol.toLowerCase() === 'http' || endpoint.protocol.toLowerCase() === 'https') && endpoint.enabled && endpointUsesExpectedMode(endpoint),
  );

  const baseFilteredDevices = useMemo(() => {
    const list = Array.isArray(devices) ? devices : [];
    const query = (searchQuery || '').toLowerCase();

    return list.filter(d => {
      const terminalProtocol = getTerminalProtocol(d);
      const matchesCategory = activeCategory === 'ALL'
        || (activeCategory === 'WEB' ? hasHttpWebAccess(d)
          : activeCategory === 'SSH' ? terminalProtocol === 'SSH'
            : activeCategory === 'RDP' ? Boolean(getRemoteDesktopProfile(d, 'rdp'))
              : activeCategory === 'VNC' ? Boolean(getRemoteDesktopProfile(d, 'vnc'))
                : false);
      const searchFields = [d?.hostname, d?.ip_address, d?.role, d?.device_category, d?.site_name, d?.site]
        .map((value) => String(value || '').toLowerCase());
      const matchesSearch = searchFields.some((value) => value.includes(query));
      return matchesCategory && matchesSearch;
    });
  }, [devices, searchQuery, activeCategory, accessEndpointsByAssetId]);

  const accessTree = useMemo(
    () => buildAccessTree(baseFilteredDevices, isZh),
    [baseFilteredDevices, isZh],
  );
  const accessTreeIndex = useMemo(() => {
    const index = new Map<string, AccessTreeNode>();
    const visit = (node: AccessTreeNode) => {
      index.set(node.id, node);
      node.children.forEach(visit);
    };
    visit(accessTree);
    return index;
  }, [accessTree]);
  const filteredDevices = useMemo(() => {
    const node = accessTreeIndex.get(selectedTreeKey);
    if (!node || selectedTreeKey === 'root') return baseFilteredDevices;
    const ids = new Set(node.deviceIds);
    return baseFilteredDevices.filter((device) => ids.has(device.id));
  }, [accessTreeIndex, baseFilteredDevices, selectedTreeKey]);
  const accessExportData = useMemo(
    () => buildAccessCenterExportData(
      filteredDevices.map(device => ({
        ...device,
        rdp_access_enabled: Boolean(getRemoteDesktopProfile(device, 'rdp')),
        vnc_access_enabled: Boolean(getRemoteDesktopProfile(device, 'vnc')),
      })),
      activeCategory,
      isZh,
    ),
    [filteredDevices, activeCategory, isZh, accessEndpointsByAssetId],
  );
  const selectedTreeLabel = accessTreeIndex.get(selectedTreeKey)?.label || accessTree.label;
  const totalCount = filteredDevices.length;
  const totalPages = Math.ceil(totalCount / pageSize);
  const currentData = useMemo(() => {
    const start = (currentPage - 1) * pageSize;
    return filteredDevices.slice(start, start + pageSize);
  }, [filteredDevices, currentPage, pageSize]);

  const nodeStats = {
    total: filteredDevices.length,
    online: filteredDevices.filter((device) => (device.availability_status || device.status) === 'online').length,
    terminal: filteredDevices.filter((device) => Boolean(getTerminalProtocol(device) || getRemoteDesktopProfile(device, 'rdp') || getRemoteDesktopProfile(device, 'vnc'))).length,
    web: filteredDevices.filter((device) => hasHttpWebAccess(device)).length,
  };

  useEffect(() => {
    if (selectedTreeKey !== 'root' && !accessTreeIndex.has(selectedTreeKey)) {
      setSelectedTreeKey('root');
      setCurrentPage(1);
    }
  }, [accessTreeIndex, selectedTreeKey]);

  const toggleTreeNode = (node: AccessTreeNode) => {
    if (!node.children.length) return;
    setExpandedTreeKeys((current) => {
      const next = new Set(current);
      if (next.has(node.id)) next.delete(node.id);
      else next.add(node.id);
      return next;
    });
  };

  const renderTreeNode = (node: AccessTreeNode, depth = 0): React.ReactNode => {
    const expanded = expandedTreeKeys.has(node.id);
    const selected = selectedTreeKey === node.id;
    const Icon = node.kind === 'root' ? Database : node.kind === 'site' ? Server : node.kind === 'type' ? Cpu : Key;
    const iconTone = node.kind === 'root'
      ? 'bg-cyan-50 text-cyan-600'
      : node.kind === 'site'
        ? 'bg-violet-50 text-violet-600'
        : node.kind === 'type'
          ? 'bg-amber-50 text-amber-600'
          : 'bg-emerald-50 text-emerald-600';
    return (
      <div key={node.id}>
        <div className="group relative flex items-center gap-1.5" style={{ paddingLeft: `${depth * 14}px` }}>
          <button
            type="button"
            onClick={() => toggleTreeNode(node)}
            className={`flex h-8 w-6 shrink-0 items-center justify-center rounded-lg transition-colors ${node.children.length ? 'text-slate-400 hover:bg-cyan-50 hover:text-cyan-700' : 'pointer-events-none text-transparent'}`}
            aria-label={expanded ? 'Collapse' : 'Expand'}
          >
            {node.children.length ? (expanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />) : <span className="w-3" />}
          </button>
          <button
            type="button"
            onClick={() => { setSelectedTreeKey(node.id); setCurrentPage(1); }}
            aria-current={selected ? 'page' : undefined}
            className={`flex min-w-0 flex-1 items-center gap-2 rounded-xl border px-2.5 py-2 text-left text-xs transition-all ${selected ? 'border-cyan-200 bg-gradient-to-r from-cyan-50 to-white font-semibold text-cyan-800 shadow-sm' : 'border-transparent text-slate-600 hover:border-slate-100 hover:bg-slate-50'}`}
          >
            <span className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-lg ${selected ? 'bg-cyan-100 text-cyan-700' : iconTone}`}>
              <Icon size={14} />
            </span>
            <span className="min-w-0 flex-1 truncate font-medium">{node.label}</span>
            <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold tabular-nums ${selected ? 'bg-white text-cyan-700 ring-1 ring-cyan-100' : 'bg-slate-100 text-slate-500'}`}>{node.count}</span>
          </button>
        </div>
        {expanded && node.children.length > 0 && (
          <div>{node.children.map((child) => renderTreeNode(child, depth + 1))}</div>
        )}
      </div>
    );
  };

  // Reset all MFA-related state to a clean slate.
  const resetMFAState = () => {
    setFixedPassword('');
    setShowFixedPassword(false);
    setDynamicCode('');
  };

  const openMFAModal = (target: { device: Device; appType: 'xshell' | 'web'; identity: 'normal' | 'privileged' }) => {
    resetMFAState();
    setMfaTarget(target);
    setShowMFAModal(true);
  };

  const toWebAccessProfile = (endpoint: AccessEndpointSummary): WebAccessProfile => ({
    id: endpoint.profile_id,
    asset_id: endpoint.asset_id,
    profile_name: endpoint.name,
    target_host: endpoint.host,
    scheme: endpoint.protocol.toLowerCase() === 'http' ? 'http' : 'https',
    port: endpoint.port,
    path: endpoint.path || '/',
    enabled: endpoint.enabled,
    credential_mode: 'inherit_asset',
    privileged_allowed: endpoint.privileged_allowed,
  });

  const openWebAccess = async (dev: Device, level: WebAccessLevel = 'normal', preferredScheme?: WebScheme, selectedEndpoint?: AccessEndpointSummary) => {
    const assetId = String(dev.asset_id || '').trim();
    if (!assetId) {
      showToast(isZh ? '\u8be5\u8bbe\u5907\u5c1a\u672a\u5173\u8054\u7269\u7406\u8d44\u4ea7' : 'This device is not linked to a physical asset', 'info');
      return;
    }
    try {
      const endpoints = selectedEndpoint
        ? [selectedEndpoint]
        : getAccessEndpoints(dev).filter(endpoint => ['http', 'https'].includes(endpoint.protocol.toLowerCase()) && endpoint.enabled);
      const matchingEndpoints = preferredScheme
        ? endpoints.filter(endpoint => endpoint.protocol.toLowerCase() === preferredScheme)
        : endpoints;
      const endpoint = matchingEndpoints.find(item => endpointUsesExpectedMode(item) && (level === 'admin' ? item.privileged_allowed : item.normal_allowed));
      if (!endpoint) {
        const protocolLabel = preferredScheme ? preferredScheme.toUpperCase() : 'HTTP/HTTPS';
        showToast(isZh ? `没有可用的 ${protocolLabel} Web 入口` : `No authorized ${protocolLabel} Web entry is available for this asset`, 'info');
        return;
      }
      const profile = toWebAccessProfile(endpoint);
      setWebAccessTarget(dev);
      setWebAccessProfiles([profile]);
      setWebAccessProfileId(String(profile.id || ''));
      setWebAccessLevel(level);
      setWebAccessAllowPrivileged(endpoint.privileged_allowed);
      setWebAccessReason('');
    } catch {
      showToast(isZh ? '\u65e0\u6cd5\u52a0\u8f7d Web \u5165\u53e3' : 'Unable to load Web entries', 'error');
    }
  };

  const requestWebAccess = async () => {
    const target = webAccessTarget;
    const assetId = String(target?.asset_id || '').trim();
    if (!target || !assetId || !webAccessProfileId || webAccessInFlightRef.current) return;
    webAccessInFlightRef.current = true;
    setWebAccessRequesting(true);
    try {
      await ensurePamWebAgent();
      const session = await createPamWebSession({
        assetId,
        profileId: webAccessProfileId,
        accessLevel: webAccessLevel,
        reason: webAccessReason,
        requestId: webAccessRequestId,
      });
      await launchPamWebSession(session.session_token);
      showToast(isZh ? 'Web PAM \u4f1a\u8bdd\u5df2\u4ea4\u7531\u672c\u5730 Agent \u6253\u5f00' : 'Web PAM session opened by the local Agent', 'success');
      setWebAccessTarget(null);
      setWebAccessProfiles([]);
      setWebAccessProfileId('');
      setWebAccessAllowPrivileged(false);
      setWebAccessRequestId('');
      setWebAccessReason('');
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error || '');
      showToast(
        message === 'WEB_AGENT_UPGRADE_REQUIRED'
          ? (isZh ? '\u5f53\u524d Agent \u6682\u4e0d\u652f\u6301 Web \u4f1a\u8bdd' : 'The current Agent does not support Web sessions yet')
          : (isZh ? `Web PAM \u4f1a\u8bdd\u542f\u52a8\u5931\u8d25\uff1a${formatTerminalAgentError(error, true)}` : `Unable to start Web PAM session: ${formatTerminalAgentError(error, false)}`),
        'error',
      );
    } finally {
      webAccessInFlightRef.current = false;
      setWebAccessRequesting(false);
    }
  };

  const closeWebAccess = () => {
    if (webAccessRequesting) return;
    setWebAccessTarget(null);
    setWebAccessProfiles([]);
    setWebAccessProfileId('');
    setWebAccessAllowPrivileged(false);
    setWebAccessRequestId('');
    setWebAccessReason('');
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
    if (!dev.asset_id) {
      showToast(isZh ? '该设备尚未关联物理资产' : 'This device is not linked to a physical asset', 'info');
      return;
    }
    const profile: RemoteDesktopProfile = {
      id: endpoint.profile_id,
      asset_id: endpoint.asset_id,
      protocol,
      profile_name: endpoint.name,
      target_host: endpoint.host,
      port: Number(endpoint.port),
      enabled: endpoint.enabled,
    };
    setRemoteDesktopTarget({ device: dev, protocol, profile, accessLevel, allowNormal: endpoint.normal_allowed, allowPrivileged: endpoint.privileged_allowed });
  };

  const closeMFAModal = () => {
    setShowMFAModal(false);
    setMfaTarget(null);
    resetMFAState();
  };

  const handleAccessRequest = async (dev: Device, appType: 'xshell' | 'web', identity: 'normal' | 'privileged', webScheme?: WebScheme) => {
    if (appType === 'xshell') {
      // Read the normalized configuration for the workstation running this browser.
      const { path: terminalPath, app: terminalType } = getLocalTerminalConfig();

      if (terminalType !== 'standard' && !terminalPath) {
        showToast(isZh ? '请先在个人信息中配置终端路径' : 'Please configure terminal path in Profile first', 'info');
        return;
      }

      // Privileged local terminal MUST pass MFA before the backend will release credentials
      if (identity === 'privileged') {
        openMFAModal({ device: dev, appType: 'xshell', identity });
        return;
      }

      // Normal identity: launch directly
      launchLocalTerminal(dev, terminalPath, terminalType, 'normal');
      return;
    }

    // Web access is a user-operated browser session. Normal/privileged are
    // audit labels only for now; the device page itself owns authentication.
    openWebAccess(dev, identity === 'privileged' ? 'admin' : 'normal', webScheme);
  };

  const launchLocalTerminal = async (
    dev: Device,
    terminalPath: string,
    terminalType: string,
    level: 'normal' | 'admin',
    mfaCode?: string,
    fixedPw?: string,
    mfaNonce?: string,
  ) => {
    const host = dev.ip_address;
    const user = level === 'admin' ? (dev.admin_username || 'admin') : (dev.normal_username || 'user');
    let port = Number(dev.management_port || 22) || 22;
    let sessionToken = '';
    const authToken = localStorage.getItem('netops_token');
    const authHeaders = authToken
      ? { 'Content-Type': 'application/json', Authorization: `Bearer ${authToken}` }
      : { 'Content-Type': 'application/json' };

    // MFA verification for privileged access — still goes through backend
    if (level === 'admin') {
      if (!mfaCode || !fixedPw) {
        openMFAModal({ device: dev, appType: 'xshell', identity: 'privileged' });
        return;
      }
      try {
        const res = await fetch('/api/system/launch-terminal', {
          method: 'POST',
            headers: authHeaders,
          body: JSON.stringify({
            app_type: terminalType,
            path: terminalPath,
            host, user,
            requester_username: currentUsername || 'unknown',
            access_level: 'admin',
            mfa_code: mfaCode,
            fixed_pin: fixedPw,
            mfa_nonce: mfaNonce,
          })
        });
        const result = await res.json();
        if (result.requires_mfa) { openMFAModal({ device: dev, appType: 'xshell', identity: 'privileged' }); return; }
        if (!result.success && result.error && !result.error.includes('path not found') && !result.error.includes('Executable')) {
          showToast(result.error, 'error'); return;
        }
        if (result.success && result.session_token) {
          sessionToken = result.session_token;
        }
        if (result.success && result.port) {
          port = Number(result.port) || port;
        }
        if (result.success && !result.client_side) {
          showToast(isZh ? '\u6b63\u5728\u542f\u52a8\u672c\u5730\u7ec8\u7aef' : 'Launching local terminal', 'success');
          return;
        }
        // A remote/container backend cannot execute the Windows client. In
        // that case it returns a short-lived token and we use the protocol
        // fallback below.
      } catch {
        showToast(isZh ? 'MFA 验证请求失败' : 'MFA verification failed', 'error');
        return;
      }
    } else {
      // Normal level: Fetch password from backend first (which also writes the audit log)
      try {
        const res = await fetch('/api/system/launch-terminal', {
          method: 'POST',
            headers: authHeaders,
          body: JSON.stringify({
            app_type: terminalType,
            path: terminalPath,
            host, user,
            requester_username: currentUsername || 'unknown',
            access_level: level,
          })
        });
        const result = await res.json();
        if (result.success && result.session_token) {
          sessionToken = result.session_token;
        }
        if (result.success && result.port) {
          port = Number(result.port) || port;
        }
        if (result.success && !result.client_side) {
          showToast(isZh ? '\u6b63\u5728\u542f\u52a8\u672c\u5730\u7ec8\u7aef' : 'Launching local terminal', 'success');
          return;
        }
        if (!result.success) {
          showToast(result.error || (isZh ? '无法创建本地终端会话' : 'Unable to create local terminal session'), 'error');
          return;
        }
      } catch (err) {
        console.error('Failed to fetch password for normal user launch', err);
        showToast(isZh ? '无法获取本地终端会话，请重试' : 'Unable to create the local terminal session. Please retry.', 'error');
        return;
      }
    }

    // Remote Docker/Ubuntu deployments cannot execute a Windows terminal
    // process. Delegate the one-time session token to the local loopback
    // Terminal Agent instead of using a browser custom protocol. This avoids
    // browser confirmation dialogs and transient blank tabs.
    try {
      if (!sessionToken) {
        showToast(isZh ? '\u672c\u5730\u7ec8\u7aef\u4f1a\u8bdd\u65e0\u6548\uff0c\u8bf7\u91cd\u8bd5' : 'The local terminal session is invalid. Please retry.', 'error');
        return;
      }

      const agentBase = (localStorage.getItem('terminal_agent_url') || 'http://127.0.0.1:17890').replace(/\/$/, '');
      const agentRes = await fetch(`${agentBase}/v1/terminal/launch`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          backend_url: window.location.origin,
          session_token: sessionToken,
          client: terminalType,
          path: terminalPath || '',
        }),
      });
      const agentResult = await agentRes.json().catch(() => ({}));
      if (!agentRes.ok || !agentResult.success) {
        throw new Error(agentResult.error || `HTTP ${agentRes.status}`);
      }

      const appName = TERMINAL_APP_LABELS[terminalType] || 'Terminal';

      showToast(
        isZh ? `正在拉起 ${appName}` : `Launching ${appName}`,
        'success'
      );

    } catch (err) {
      console.error('Local Terminal Agent launch failed', err);
      showToast(formatTerminalAgentError(err, isZh), 'error');
    }
  };

  const sendMFACode = async () => {
    if (!selectedApproverId) {
      showToast(isZh ? '请先选择审批人' : 'Select approver first', 'info');
      return;
    }
    if (isSending || countdown > 0) return;
    setIsSending(true);
    try {
      const res = await fetch('/api/pam/mfa/request', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          user_id: 'current_user',
          username: currentUsername || 'Admin',
          approver_id: selectedApproverId
        })
      });
      const result = await res.json();
      if (result.success) {
        showToast(result.message, 'success');
        if (result.index) setMfaNonce(result.index);
        setCountdown(60);
      } else {
        showToast(result.error, 'error');
      }
    } catch (err) {
      showToast('MFA Request Failed', 'error');
    } finally {
      setIsSending(false);
    }
  };

  const handleMFAVerify = () => {
    if (fixedPassword.length < 6 || dynamicCode.length < 6) {
      showToast(isZh ? '请输入完整的验证码' : 'Enter complete code', 'info');
      return;
    }

    if (!mfaTarget) return;

    // Snapshot codes + target before closing, so state reset doesn't clear them.
    const target = mfaTarget;
    const code = dynamicCode;
    const pin = fixedPassword;

    if (target.appType === 'xshell') {
      const { path: terminalPath, app: terminalType } = getLocalTerminalConfig();
      if (terminalType !== 'standard' && !terminalPath) {
        showToast(isZh ? '请先在个人信息中配置终端路径' : 'Please configure terminal path in Profile first', 'info');
        return;
      }
      closeMFAModal();
      launchLocalTerminal(target.device, terminalPath, terminalType, 'admin', code, pin);
      return;
    }

    // Privileged web login via PAM Session Gateway
    closeMFAModal();
    requestSession(target.device, 'admin', target.sshProfileId, code, pin, target.requestId);
  };

  const requestSession = async (dev: Device, accessLevel: 'normal' | 'admin', sshProfileId?: string, mfaCode?: string, fixedPw?: string, requestIdOverride?: string) => {
    const assetId = String(dev.asset_id || dev.id); // Fallback to id if asset_id is not mapped in UI properly yet
    const requestKey = JSON.stringify([assetId, sshProfileId || '', accessLevel]);
    if (sshSessionInFlightKeysRef.current.has(requestKey)) return;
    const requestId = requestIdOverride || sshSessionRequestIdsRef.current.get(requestKey) || createClientRequestId('pam-ssh');
    sshSessionRequestIdsRef.current.set(requestKey, requestId);
    sshSessionInFlightKeysRef.current.add(requestKey);

    try {
      const res = await fetch('/api/pam/sessions', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(localStorage.getItem('netops_token') ? { Authorization: `Bearer ${localStorage.getItem('netops_token')}` } : {}),
        },
        body: JSON.stringify({
          asset_id: assetId,
          ...(sshProfileId ? { ssh_profile_id: sshProfileId } : {}),
          access_level: accessLevel,
          request_id: requestId,
          reason: '',
          mfa_code: mfaCode,
          fixed_pin: fixedPw,
        })
      });
      const result = await res.json();

      if (!res.ok) {
        if (res.status === 409) sshSessionRequestIdsRef.current.delete(requestKey);
        showToast(result.detail || result.error || 'Failed to request session', 'error');
        if (autoLoginModeRef.current) {
          autoLoginModeRef.current = false;
          setAutoLoginInProgress(false);
        }
        return;
      }

      if (result.requires_mfa) {
        // Only trigger MFA if the backend says we need it (should only happen for admin without provided codes)
        setMfaTarget({ device: dev, appType: 'web', identity: 'privileged', sshProfileId, requestId });
        setFixedPassword('');
        setDynamicCode('');
        setShowMFAModal(true);
        return;
      }

      if (result.session_token) {
        sshSessionRequestIdsRef.current.delete(requestKey);
        const terminalUrl = `/terminal?session=${result.session_token}&hostname=${encodeURIComponent(dev.hostname || 'Terminal')}`;
        if (autoLoginModeRef.current) {
          // The new tab is intentionally still on the loading gate. Replace
          // that tab directly so the workspace UI never flashes first.
          window.location.assign(terminalUrl);
          return;
        }
        const terminalWindow = window.open(terminalUrl, '_blank');
        // A deep-link auto login may be considered a popup by the browser;
        // fall back to the same tab so the user is never left without a
        // terminal after the normal session has been created.
        if (!terminalWindow) window.location.assign(terminalUrl);
      } else if (autoLoginModeRef.current) {
        autoLoginModeRef.current = false;
        setAutoLoginInProgress(false);
      }
    } catch (err) {
      showToast('Session request failed', 'error');
      if (autoLoginModeRef.current) {
        autoLoginModeRef.current = false;
        setAutoLoginInProgress(false);
      }
    } finally {
      sshSessionInFlightKeysRef.current.delete(requestKey);
    }
  };

  // Topology hover actions arrive here as a deep link. Execute only once per
  // device so a state refresh cannot create duplicate PAM sessions.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get('auto') !== 'normal') return;
    const deviceId = params.get('device_id');
    if (!deviceId || autoLoginDeviceRef.current === deviceId) return;
    const target = devices.find((device) => device.id === deviceId);
    if (!target) {
      if (devices.length > 0) {
        autoLoginModeRef.current = false;
        setAutoLoginInProgress(false);
      }
      return;
    }

    autoLoginDeviceRef.current = deviceId;
    autoLoginModeRef.current = true;
    setAutoLoginInProgress(true);
    void requestSession(target, 'normal');
    params.delete('auto');
    params.delete('device_id');
    const nextUrl = `${window.location.pathname}${params.toString() ? `?${params.toString()}` : ''}`;
    window.history.replaceState(window.history.state, '', nextUrl);
  }, [devices]);

  const renderRemoteDesktopActions = (dev: Device, protocol: RemoteDesktopProtocol, endpoint: AccessEndpointSummary) => {
    return <>
      {endpoint.normal_allowed && <button
        type="button"
        onClick={() => openRemoteDesktop(dev, endpoint, 'normal')}
        aria-label={isZh ? `使用普通凭据通过 ${protocol.toUpperCase()} 连接 ${dev.hostname}，${endpoint.name}` : `Connect to ${dev.hostname} over ${protocol.toUpperCase()} with standard credentials, ${endpoint.name}`}
        title={`${endpoint.name} · ${endpoint.host}:${endpoint.port}`}
        className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2 text-[10px] font-semibold text-slate-700 hover:border-emerald-500 hover:bg-emerald-50 hover:text-emerald-700"
      ><Monitor size={13} />{isZh ? '普通' : 'Normal'}</button>}
      {endpoint.privileged_allowed && <button
        type="button"
        onClick={() => openRemoteDesktop(dev, endpoint, 'admin')}
        aria-label={isZh ? `使用管理员凭据通过 ${protocol.toUpperCase()} 连接 ${dev.hostname}，${endpoint.name}` : `Connect to ${dev.hostname} over ${protocol.toUpperCase()} with administrator credentials, ${endpoint.name}`}
        title={`${endpoint.name} · ${endpoint.host}:${endpoint.port}`}
        className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2 text-[10px] font-semibold text-slate-700 hover:border-orange-500 hover:bg-orange-50 hover:text-orange-700"
      ><Lock size={13} />{isZh ? '特权' : 'Privileged'}</button>}
    </>;
  };

  const renderWindowsServicesButton = (dev: Device) => (
    <button
      type="button"
      onClick={() => openWindowsServiceManagement(dev)}
      className="inline-flex items-center gap-2 rounded-xl border border-cyan-200 bg-cyan-50 px-3 py-2 text-[10px] font-black text-cyan-700 transition-all hover:border-cyan-500 hover:bg-cyan-100"
      title={isZh ? '管理 Windows 服务' : 'Manage Windows services'}
    >
      <Settings className="h-3.5 w-3.5" />{isZh ? '服务管理' : 'Services'}
    </button>
  );

  const renderHttpWebActions = (dev: Device, endpoint: AccessEndpointSummary) => {
    return <>
      {endpoint.normal_allowed && <button
        type="button"
        onClick={() => void openWebAccess(dev, 'normal', endpoint.protocol.toLowerCase() as WebScheme, endpoint)}
        aria-label={isZh ? `普通访问 ${dev.hostname} 的 Web 入口 ${endpoint.name}` : `Open ${dev.hostname}'s Web entry ${endpoint.name} with standard access`}
        title={`${endpoint.name} · ${endpoint.host}:${endpoint.port}${endpoint.path || '/'}`}
        className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2 text-[10px] font-semibold text-slate-700 hover:border-cyan-500 hover:bg-cyan-50 hover:text-cyan-800"
      ><Globe size={13} />{isZh ? '普通' : 'Normal'}</button>}
      {endpoint.privileged_allowed && <button
        type="button"
        onClick={() => void openWebAccess(dev, 'admin', endpoint.protocol.toLowerCase() as WebScheme, endpoint)}
        aria-label={isZh ? `特权访问 ${dev.hostname} 的 Web 入口 ${endpoint.name}` : `Open ${dev.hostname}'s Web entry ${endpoint.name} with privileged access`}
        title={`${endpoint.name} · ${endpoint.host}:${endpoint.port}${endpoint.path || '/'}`}
        className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2 text-[10px] font-semibold text-slate-700 hover:border-orange-500 hover:bg-orange-50 hover:text-orange-800"
      ><Lock size={13} />{isZh ? '特权' : 'Privileged'}</button>}
    </>;
  };

  const renderSshWebActions = (dev: Device, endpoint: AccessEndpointSummary, level: 'normal' | 'admin') => {
    const suffix = endpoint.profile_id ? ` · ${endpoint.name}` : '';
    return <>
      {level === 'normal' && endpoint.normal_allowed && <button
        type="button"
        onClick={() => { void requestSession(dev, 'normal', endpoint.profile_id || undefined); }}
        aria-label={isZh ? `在网页终端中以普通凭据连接 ${dev.hostname}${suffix}` : `Connect to ${dev.hostname} via Web SSH${suffix}`}
        title={`${endpoint.name} · ${endpoint.host}:${endpoint.port}`}
        className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2 text-[10px] font-semibold text-slate-700 hover:border-cyan-500 hover:bg-cyan-50 hover:text-cyan-800"
      ><Globe size={13} />Web SSH</button>}
      {level === 'admin' && endpoint.privileged_allowed && <button
        type="button"
        onClick={() => { void requestSession(dev, 'admin', endpoint.profile_id || undefined); }}
        aria-label={isZh ? `在网页终端中以特权凭据连接 ${dev.hostname}${suffix}` : `Open a privileged browser terminal for ${dev.hostname}${suffix}`}
        title={`${endpoint.name} · ${endpoint.host}:${endpoint.port} · ${isZh ? '需要 MFA' : 'MFA required'}`}
        className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2 text-[10px] font-semibold text-slate-700 hover:border-orange-500 hover:bg-orange-50 hover:text-orange-800"
      ><Lock size={13} />{isZh ? '特权 SSH' : 'Privileged SSH'}</button>}
    </>;
  };

  const connectionColumnWidth = 224;

  const renderEndpointRows = (dev: Device) => {
    const endpoints = getAccessEndpoints(dev);
    if (!endpoints.length) {
      if (accessEndpointsLoading) return <span role="status" className="px-3 text-xs text-slate-400">{isZh ? '加载入口…' : 'Loading entries…'}</span>;
      return <span className="px-3 text-xs text-slate-400">{accessEndpointsError
        ? (isZh ? '入口状态不可用' : 'Entry state unavailable')
        : (isZh ? '未配置接入方式' : 'No configured access method')}</span>;
    }

    const windowsServiceEndpoint = (dev.platform || '').toLowerCase().includes('windows')
      ? endpoints.find(endpoint => endpoint.protocol.toLowerCase() === 'rdp' && endpoint.enabled
        && endpointUsesExpectedMode(endpoint) && (endpoint.normal_allowed || endpoint.privileged_allowed))
      : undefined;
    return (
      <div className="min-w-0 space-y-1">
        {endpoints.map(endpoint => {
          const protocol = endpoint.protocol.toLowerCase();
          const name = isZh && endpoint.source_type === 'legacy_ssh' ? '主通道' : endpoint.name;
          const host = endpoint.host.includes(':') ? `[${endpoint.host}]` : endpoint.host;
          const label = `${protocol.toUpperCase()} · ${name} · ${host}:${endpoint.port}${endpoint.path || ''}`;
          const canConnect = endpoint.enabled && endpointUsesExpectedMode(endpoint) && (endpoint.normal_allowed || endpoint.privileged_allowed);
          const status = !endpoint.enabled ? (isZh ? '已停用' : 'Disabled') : (isZh ? '不可连接' : 'Unavailable');
          const actions = protocol === 'ssh' ? renderSshWebActions(dev, endpoint, 'normal')
            : protocol === 'rdp' || protocol === 'vnc' ? renderRemoteDesktopActions(dev, protocol, endpoint)
              : protocol === 'http' || protocol === 'https' ? renderHttpWebActions(dev, endpoint) : null;
          return (
            <div key={endpoint.id} className="grid min-h-8 min-w-0 items-center" style={{ gridTemplateColumns: `minmax(0, 1fr) ${connectionColumnWidth}px` }}>
              <span title={label} className="min-w-0 truncate px-3 text-[11px] font-medium text-slate-700">{label}</span>
              <div className="flex flex-wrap items-center gap-1.5 px-3">
                {canConnect ? actions : <span className="text-[11px] text-slate-500">{status}</span>}
                {canConnect && protocol === 'ssh' && !endpoint.profile_id && endpoint.normal_allowed && (
                  <button
                    type="button"
                    onClick={() => void handleAccessRequest(dev, 'xshell', 'normal')}
                    aria-label={isZh ? `使用本地 SSH 连接 ${dev.hostname}` : `Connect to ${dev.hostname} via local SSH`}
                    title={isZh ? '使用本地终端连接' : 'Connect using the local terminal'}
                    className="inline-flex h-8 items-center gap-1.5 whitespace-nowrap rounded-lg border border-slate-200 bg-white px-2 text-[10px] font-semibold text-slate-700 hover:border-cyan-500 hover:bg-cyan-50 hover:text-cyan-800"
                  >
                    <Terminal size={13} aria-hidden="true" />
                    {isZh ? '本地 SSH' : 'Local SSH'}
                  </button>
                )}
                {canConnect && protocol === 'ssh' && renderSshWebActions(dev, endpoint, 'admin')}
                {canConnect && protocol === 'ssh' && !endpoint.profile_id && endpoint.privileged_allowed && (
                  <button
                    type="button"
                    onClick={() => void handleAccessRequest(dev, 'xshell', 'privileged')}
                    aria-label={isZh ? `使用特权凭据通过本地终端连接 ${dev.hostname}` : `Open a local terminal for ${dev.hostname} with privileged credentials`}
                    className="inline-flex h-8 items-center gap-1.5 whitespace-nowrap rounded-lg border border-slate-200 bg-white px-2 text-[10px] font-semibold text-slate-700 hover:border-orange-500 hover:bg-orange-50 hover:text-orange-700"
                  ><Lock size={13} aria-hidden="true" />{isZh ? '本地特权' : 'Local privileged'}</button>
                )}
                {endpoint === windowsServiceEndpoint && renderWindowsServicesButton(dev)}
              </div>
            </div>
          );
        })}
      </div>
    );
  };

  const renderAccessTable = () => {
    const availability = (dev: Device) => {
      const value = dev.availability_status || (
        dev.status === 'online' || dev.status === 'offline' ? dev.status : 'unknown'
      );
      if (value === 'online') return { label: isZh ? '在线' : 'Online', className: 'bg-emerald-50 text-emerald-700' };
      if (value === 'offline') return { label: isZh ? '离线' : 'Offline', className: 'bg-rose-50 text-rose-700' };
      return { label: isZh ? '未知' : 'Unknown', className: 'bg-slate-100 text-slate-600' };
    };

    return (
      <DataTable
        className="w-full text-left"
        style={{ minWidth: 860, tableLayout: 'fixed' }}
        exportConfig={{
          filename: 'access-center',
          language: isZh ? 'zh' : 'en',
          disabled: filteredDevices.length === 0,
          exportData: accessExportData,
        }}
      >
        <colgroup>
          <col style={{ width: '22%' }} />
          <col style={{ width: '13%' }} />
          <col style={{ width: '11%' }} />
          <col style={{ width: '9%' }} />
          <col />
          <col style={{ width: connectionColumnWidth }} />
        </colgroup>
        <thead>
          <tr className="border-b border-slate-200 bg-slate-50/80">
            <th className="sticky top-0 z-10 bg-slate-50/95 px-3 py-3 text-left text-[11px] font-semibold text-slate-500">{isZh ? '设备 / IP' : 'Device / IP'}</th>
            <th className="sticky top-0 z-10 bg-slate-50/95 px-3 py-3 text-left text-[11px] font-semibold text-slate-500">{isZh ? '角色 / 类型' : 'Role / type'}</th>
            <th className="sticky top-0 z-10 bg-slate-50/95 px-3 py-3 text-left text-[11px] font-semibold text-slate-500">{isZh ? '站点' : 'Site'}</th>
            <th
              className="sticky top-0 z-10 bg-slate-50/95 px-3 py-3 text-left text-[11px] font-semibold text-slate-500"
              title={isZh ? '设备状态不代表 SSH、RDP、VNC 或 Web 登录已成功' : 'Device status does not mean SSH, RDP, VNC, or Web login succeeded'}
            >
              {isZh ? '设备状态' : 'Device status'}
            </th>
            <th style={{ paddingInline: 12 }} className="sticky top-0 z-20 bg-slate-50/95 py-3 text-left text-[11px] font-semibold text-slate-500">
              {isZh ? '接入入口' : 'Access entry'}
            </th>
            <th style={{ paddingInline: 12 }} className="sticky top-0 z-20 bg-slate-50/95 py-3 text-left text-[11px] font-semibold text-slate-500">
              {isZh ? '连接' : 'Connect'}
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {currentData.length ? currentData.map((dev) => {
            const state = availability(dev);
            const roleOrType = accessRoleLabel(dev, isZh);

            return (
              <tr key={dev.id} className="group hover:bg-slate-50">
                <td className="px-3 py-2.5">
                  <div className="flex min-w-0 items-center gap-2">
                    <Server className={'h-4 w-4 shrink-0 ' + (state.label === (isZh ? '在线' : 'Online') ? 'text-emerald-600' : 'text-slate-400')} />
                    <span className="min-w-0 flex-1 truncate text-sm font-semibold text-slate-800" title={dev.hostname || dev.ip_address}>
                      {dev.hostname || dev.ip_address || '—'}
                    </span>
                    <button
                      type="button"
                      aria-label={favoriteDeviceIds.includes(dev.id)
                        ? (isZh ? '取消收藏 ' + dev.hostname : 'Remove ' + dev.hostname + ' from favorites')
                        : (isZh ? '收藏 ' + dev.hostname : 'Add ' + dev.hostname + ' to favorites')}
                      title={favoriteDeviceIds.includes(dev.id)
                        ? (isZh ? '取消收藏' : 'Remove from favorites')
                        : (isZh ? '加入收藏' : 'Add to favorites')}
                      onClick={(event) => { event.stopPropagation(); onToggleFavorite?.(dev); }}
                      className={'shrink-0 rounded p-1 ' + (favoriteDeviceIds.includes(dev.id) ? 'text-amber-500' : 'text-slate-300 hover:text-amber-500')}
                    >
                      <Star size={13} fill={favoriteDeviceIds.includes(dev.id) ? 'currentColor' : 'none'} />
                    </button>
                  </div>
                  <div className="ml-6 truncate font-mono text-[11px] text-slate-500" title={dev.ip_address}>{dev.ip_address || '—'}</div>
                </td>
                <td className="px-3 py-2.5">
                  <span className="block truncate text-xs font-medium text-slate-700" title={roleOrType}>{roleOrType}</span>
                </td>
                <td className="px-3 py-2.5">
                  <span className="block truncate text-xs text-slate-600" title={dev.site_name || dev.site}>
                    {dev.site_name || dev.site || (isZh ? '未分配站点' : 'Unassigned site')}
                  </span>
                </td>
                <td className="px-3 py-2.5">
                  <span className={'inline-flex rounded-full px-2 py-1 text-[11px] font-semibold ' + state.className}>{state.label}</span>
                </td>
                <td colSpan={2} style={{ paddingInline: 0 }} className="bg-white py-2.5 group-hover:bg-slate-50">
                  {renderEndpointRows(dev)}
                </td>
              </tr>
            );
          }) : (
            <tr>
              <td colSpan={6} className="py-12 text-center text-sm text-slate-400">
                {isZh ? '当前筛选下没有匹配设备' : 'No devices match these filters'}
              </td>
            </tr>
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
              <input
                type="search"
                placeholder={isZh ? '搜索名称、IP、角色或站点…' : 'Search name, IP, role, or site…'}
                aria-label={isZh ? '搜索名称、IP、角色或站点' : 'Search name, IP, role, or site'}
                autoComplete="off"
                className="h-10 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] pl-9 pr-3 text-sm font-medium text-[var(--ui-fg)] outline-none transition focus:border-[var(--ui-accent)] focus:ring-2 focus:ring-[var(--ui-accent)]/15"
                value={searchQuery}
                onChange={(e) => { setSearchQuery(e.target.value); setCurrentPage(1); }}
              />
            </div>
            <div role="group" aria-label={isZh ? '按接入方式筛选' : 'Filter by access method'} className="grid w-full grid-cols-5 gap-1 rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface-muted)] p-1 sm:w-auto">
            {(['ALL', 'SSH', 'RDP', 'VNC', 'WEB'] as AccessCategory[]).map((category) => (
              <button
                type="button"
                key={category}
                onClick={() => { setActiveCategory(category); setCurrentPage(1); }}
                aria-pressed={activeCategory === category}
                className={`min-h-9 min-w-0 rounded-lg border px-2 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)] ${
                  activeCategory === category
                  ? 'border-[var(--ui-accent)] bg-[var(--ui-accent)] text-white shadow-sm'
                  : 'border-transparent bg-transparent text-[var(--ui-fg-muted)] hover:border-[var(--ui-border-strong)] hover:bg-[var(--ui-surface)] hover:text-[var(--ui-fg)]'
                }`}
              >
                {category}
              </button>
            ))}
          </div>
          </div>
        }
      />

      {/* Table Section */}
      <div className="min-h-0 flex-1 overflow-auto p-3 custom-scrollbar">
        {(accessEndpointsLoading || accessEndpointsError) && (
          <div
            role={accessEndpointsError ? 'alert' : 'status'}
            aria-live={accessEndpointsError ? 'assertive' : 'polite'}
            className={`mb-4 flex flex-wrap items-center gap-2 rounded-xl border px-3.5 py-2.5 text-xs ${accessEndpointsError ? 'border-amber-200 bg-amber-50 text-amber-800' : 'border-cyan-100 bg-cyan-50/60 text-cyan-800'}`}
          >
            {accessEndpointsError ? <AlertCircle size={14} className="shrink-0" /> : <Loader2 size={14} className="shrink-0 animate-spin" />}
            <span className="flex-1">{accessEndpointsError?.message || (isZh ? '正在批量加载接入入口…' : 'Loading access entries in batches…')}</span>
            {accessEndpointsError && accessEndpointsError.status !== 401 && accessEndpointsError.status !== 403 && (
              <button type="button" onClick={() => setAccessEndpointsRetry(count => count + 1)} className="font-bold underline underline-offset-2">{isZh ? '重试' : 'Retry'}</button>
            )}
          </div>
        )}
        <div className="mb-3 flex flex-wrap gap-2">
          {[
            {
              label: isZh ? 'CMDB 资产' : 'CMDB assets',
              value: assetsTotal ?? '—',
              note: assetsTotalError
                ? (isZh ? '统计暂不可用，自动重试中' : 'Summary unavailable; retrying')
                : assetsTotal === null
                  ? (isZh ? '正在读取资产管理汇总' : 'Loading Asset Management summary')
                  : (isZh ? '网络设备 + 服务器' : 'Network devices + servers'),
              icon: Server,
              tone: 'blue',
            },
            { label: isZh ? '工作台设备' : 'Workspace devices', value: nodeStats.total, note: selectedTreeLabel, icon: Database, tone: 'cyan' },
            { label: isZh ? '设备在线' : 'Device online', value: nodeStats.online, note: isZh ? '不代表协议登录成功' : 'Does not confirm login', icon: Activity, tone: 'emerald' },
            { label: isZh ? '终端入口' : 'Terminal entries', value: nodeStats.terminal, note: 'SSH / RDP / VNC', icon: Terminal, tone: 'violet' },
            { label: isZh ? 'Web 入口' : 'Web entries', value: nodeStats.web, note: 'HTTP / HTTPS', icon: Wifi, tone: 'amber' },
          ].map((item) => {
            const StatIcon = item.icon;
            const tone = item.tone === 'blue'
              ? 'border-blue-100 bg-blue-50 text-blue-600'
              : item.tone === 'emerald'
                ? 'border-emerald-100 bg-emerald-50 text-emerald-600'
                : item.tone === 'violet'
                  ? 'border-violet-100 bg-violet-50 text-violet-600'
                  : item.tone === 'amber'
                    ? 'border-amber-100 bg-amber-50 text-amber-600'
                    : 'border-cyan-100 bg-cyan-50 text-cyan-600';
            return (
              <div key={item.label} className="flex min-w-[155px] flex-1 items-center gap-2.5 rounded-xl border border-slate-200/80 bg-white px-3 py-2 shadow-sm">
                <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border ${tone}`}>
                  <StatIcon size={15} />
                </span>
                <div className="min-w-0">
                  <div className="truncate text-[10px] font-semibold text-slate-500">{item.label}</div>
                  <div className="mt-0.5 flex items-baseline gap-2">
                    <span className="text-lg font-bold tabular-nums text-slate-800">{item.value}</span>
                    <span className="truncate text-[10px] text-slate-400">{item.note}</span>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
        <p className="mb-2 text-[11px] text-slate-500">
          {isZh
            ? '资产数来自 CMDB 资产台账；列表按逻辑设备统计。在线状态、入口配置和连接成功分别显示。'
            : 'CMDB counts physical assets; the list counts logical devices. Online state, configured entries, and connection success are separate.'}
        </p>
        <div className={`grid min-h-0 grid-cols-1 gap-3 ${accessTreeCollapsed ? 'xl:grid-cols-[48px_minmax(0,1fr)]' : 'xl:grid-cols-[245px_minmax(0,1fr)]'}`}>
          <aside className={`relative rounded-2xl border border-slate-200 bg-white shadow-sm ${accessTreeCollapsed ? 'p-2' : 'p-3'}`}>
            <div className={`mb-3 border-b border-slate-100 px-2 pb-3 ${accessTreeCollapsed ? 'hidden' : ''}`}>
              <div className="flex items-center gap-2.5">
                <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-gradient-to-br from-cyan-50 to-violet-50 text-cyan-600">
                  <FolderTree size={16} />
                </span>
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
            <button
              type="button"
              onClick={() => setAccessTreeCollapsed((current) => !current)}
              className={`rounded-lg p-1.5 text-slate-400 transition-colors hover:bg-cyan-50 hover:text-cyan-700 ${accessTreeCollapsed ? 'mx-auto block' : 'absolute right-3 top-3'}`}
              title={accessTreeCollapsed ? (isZh ? '展开资产分类树' : 'Expand asset tree') : (isZh ? '折叠资产分类树' : 'Collapse asset tree')}
              aria-label={accessTreeCollapsed ? (isZh ? '展开资产分类树' : 'Expand asset tree') : (isZh ? '折叠资产分类树' : 'Collapse asset tree')}
            >
              {accessTreeCollapsed ? <FolderTree size={15} /> : <ChevronRight size={15} className="rotate-180" />}
            </button>
            <div className={accessTreeCollapsed ? 'hidden' : ''}>
              {renderTreeNode(accessTree)}
            </div>
          </aside>
          <div className="min-w-0 overflow-visible rounded-2xl border border-slate-200 bg-white shadow-sm">
            <div className="flex flex-wrap items-center gap-2 border-b border-slate-100 bg-gradient-to-r from-white to-cyan-50/30 px-3 py-2 text-xs text-slate-500">
              <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-cyan-50 text-cyan-600"><Database size={14} /></span>
              <div>
                <div className="text-[10px] font-bold uppercase tracking-[0.12em] text-slate-400">{isZh ? '节点清单' : 'Node inventory'}</div>
                <div className="mt-0.5 flex items-center gap-1.5">
                  <span>{isZh ? '当前分类' : 'Current branch'}:</span>
                  <span className="font-semibold text-cyan-700">{selectedTreeLabel}</span>
                </div>
              </div>
              <span className="ml-auto tabular-nums">{totalCount} {isZh ? '台设备' : 'devices'}</span>
            </div>
            <div className="min-h-0 overflow-visible">
              {renderAccessTable()}
            </div>
        </div>
      </div>
      </div>

      {/* Pagination Bar */}
      <Pagination
        currentPage={currentPage}
        totalItems={totalCount}
        itemsPerPage={pageSize}
        onItemsPerPageChange={(size) => { setPageSize(size); setCurrentPage(1); }}
        onPageChange={setCurrentPage}
        language={language}
      />

      {showMFAModal && mfaTarget && (
        <DeviceMfaModal
          isZh={isZh}
          currentUsername={currentUsername}
          target={mfaTarget}
          fixedPin={fixedPassword}
          dynamicCode={dynamicCode}
          showFixedPin={showFixedPassword}
          onFixedPinChange={setFixedPassword}
          onDynamicCodeChange={setDynamicCode}
          onToggleFixedPin={() => setShowFixedPassword((value) => !value)}
          onClose={closeMFAModal}
          onVerify={handleMFAVerify}
        />
      )}

      <WebAccessRequestModal
        isOpen={Boolean(webAccessTarget)}
        asset={webAccessTarget ? { hostname: webAccessTarget.hostname, management_ip: webAccessTarget.ip_address } : null}
        profiles={webAccessProfiles}
        accessLevel={webAccessLevel}
        profileId={webAccessProfileId}
        allowPrivileged={webAccessAllowPrivileged}
        reason={webAccessReason}
        requesting={webAccessRequesting}
        language={language}
        onAccessLevelChange={setWebAccessLevel}
        onProfileChange={setWebAccessProfileId}
        onReasonChange={reason => {
          if (reason.trim() !== webAccessReason.trim()) setWebAccessRequestId(createClientRequestId('pam-web'));
          setWebAccessReason(reason);
        }}
        onClose={closeWebAccess}
        onSubmit={() => void requestWebAccess()}
      />

      <WindowsServiceModal
        isOpen={Boolean(windowsServiceTarget)}
        assetId={windowsServiceTarget?.asset_id || null}
        hostname={windowsServiceTarget?.hostname}
        language={language}
        showToast={showToast}
        onClose={() => setWindowsServiceTarget(null)}
      />

      {remoteDesktopTarget && (
        <RemoteDesktopAccessModal
          assetId={remoteDesktopTarget.device.asset_id || ''}
          hostname={remoteDesktopTarget.device.hostname}
          ipAddress={remoteDesktopTarget.profile.target_host || remoteDesktopTarget.device.ip_address}
          protocol={remoteDesktopTarget.protocol}
          profile={remoteDesktopTarget.profile}
          allowNormal={remoteDesktopTarget.allowNormal}
          allowPrivileged={remoteDesktopTarget.allowPrivileged}
          initialAccessLevel={remoteDesktopTarget.accessLevel}
          language={language}
          onClose={() => setRemoteDesktopTarget(null)}
        />
      )}

      {/* Legacy webhook approval dialog kept unreachable for old state recovery. */}
      <AnimatePresence>
        {false && showMFAModal && (
          <div className="fixed inset-0 z-[80] flex items-center justify-center p-4 bg-slate-900/60 backdrop-blur-sm">
            <motion.div
              initial={{ scale: 0.95, opacity: 0 }}
              animate={{ scale: 1, opacity: 1 }}
              exit={{ scale: 0.95, opacity: 0 }}
              className="w-full max-w-[500px] bg-white rounded-[2.5rem] shadow-2xl overflow-hidden border border-slate-100 flex flex-col"
            >
              {/* Modal Header */}
              <div className="bg-slate-50/50 border-b border-slate-100 px-8 py-6 flex items-center justify-between">
                <div className="flex items-center gap-4">
                  <div className="w-12 h-12 bg-cyan-100 text-[#00bceb] rounded-2xl flex items-center justify-center shadow-sm">
                    <ShieldCheck className="w-7 h-7" />
                  </div>
                  <div>
                    <h3 className="font-bold text-slate-800 text-lg tracking-tight">资产特权访问授权</h3>
                    <div className="flex items-center gap-1.5 mt-0.5">
                       <span className="w-1.5 h-1.5 rounded-full bg-cyan-500 animate-pulse"></span>
                       <p className="text-[9px] text-slate-400 font-black uppercase tracking-widest">Dual-Control Audit Required</p>
                    </div>
                  </div>
                </div>
                <button onClick={closeMFAModal} className="p-2.5 hover:bg-white rounded-xl transition-all text-slate-300 hover:text-slate-500 hover:shadow-sm">
                  <X className="w-5 h-5" />
                </button>
              </div>

              <div className="p-10 space-y-8 overflow-y-auto max-h-[80vh] custom-scrollbar">
                {/* Step 1: Approver */}
                <div className="space-y-3">
                  <div className="flex items-center justify-between">
                    <label className="text-[10px] font-black text-slate-400 uppercase tracking-widest ml-1">Step 01. 选择授权审批人</label>
                  </div>
                  <div className="relative group">
                    <div className="absolute left-4 top-1/2 -translate-y-1/2 w-8 h-8 bg-white rounded-lg border border-slate-100 flex items-center justify-center text-slate-300 group-focus-within:text-[#00bceb] group-focus-within:border-cyan-100 transition-all shadow-sm">
                       <UserCheck className="w-4 h-4" />
                    </div>
                    <select
                      value={selectedApproverId}
                      onChange={(e) => setSelectedApproverId(e.target.value)}
                      className="w-full pl-14 pr-10 py-4 bg-slate-50/50 border border-slate-100 rounded-2xl outline-none focus:border-[#00bceb] focus:bg-white focus:ring-4 focus:ring-[#00bceb]/5 transition-all text-sm font-bold text-slate-700 appearance-none cursor-pointer"
                    >
                      <option value="" disabled>请选择具备授权权限的管理员...</option>
                      {approvers.map(u => (
                        <option key={u.id} value={u.id}>{u.username} (Administrator)</option>
                      ))}
                    </select>
                    <ChevronDown className="absolute right-4 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400 pointer-events-none" />
                  </div>
                </div>

                {/* Step 2: Fixed Password */}
                <div className="space-y-3">
                  <label className="text-[10px] font-black text-slate-400 uppercase tracking-widest ml-1">Step 02. 个人身份固定码 (6位 PIN)</label>
                  <div className="relative group">
                    <div className="absolute left-4 top-1/2 -translate-y-1/2 w-8 h-8 bg-white rounded-lg border border-slate-100 flex items-center justify-center text-slate-300 group-focus-within:text-[#00bceb] group-focus-within:border-cyan-100 transition-all shadow-sm">
                       <Key className="w-4 h-4" />
                    </div>
                    <PasswordInputField
                      visible={showFixedPassword}
                      onVisibilityChange={setShowFixedPassword}
                      showPasswordLabel="显示固定码"
                      hidePasswordLabel="隐藏固定码"
                      aria-label="个人身份固定码 (6位 PIN)"
                      maxLength={6}
                      value={fixedPassword}
                      onChange={(e) => setFixedPassword(e.target.value.replace(/\D/g, ''))}
                      wrapperClassName="w-full"
                      className="w-full pl-14 pr-12 py-4 bg-slate-50/50 border border-slate-100 rounded-2xl outline-none focus:border-[#00bceb] focus:bg-white focus:ring-4 focus:ring-[#00bceb]/5 transition-all text-2xl font-black tracking-[0.5em] text-slate-800 placeholder:text-slate-200"
                      placeholder="••••••"
                    />
                  </div>
                </div>

                {/* Step 3: Dynamic Code */}
                <div className="space-y-3">
                  <div className="flex items-center justify-between px-1">
                    <label className="text-[10px] font-black text-slate-400 uppercase tracking-widest">Step 03. 动态授权验证码</label>
                    {mfaNonce && (
                      <span className="px-2 py-0.5 bg-cyan-100 text-[#00bceb] text-[10px] font-black rounded-md animate-bounce">
                        索引编号: #{mfaNonce}
                      </span>
                    )}
                  </div>
                  <div className="flex gap-3">
                    <div className="relative flex-1 group">
                      <div className="absolute left-4 top-1/2 -translate-y-1/2 w-8 h-8 bg-white rounded-lg border border-slate-100 flex items-center justify-center text-slate-300 group-focus-within:text-[#00bceb] group-focus-within:border-cyan-100 transition-all shadow-sm">
                         <RefreshCw className={`w-4 h-4 ${isSending ? 'animate-spin' : ''}`} />
                      </div>
                      <input
                        type="text"
                        maxLength={6}
                        value={dynamicCode}
                        onChange={(e) => setDynamicCode(e.target.value.replace(/\D/g, ''))}
                        className="w-full pl-14 pr-4 py-4 bg-slate-50/50 border border-slate-100 rounded-2xl outline-none focus:border-[#00bceb] focus:bg-white focus:ring-4 focus:ring-[#00bceb]/5 transition-all text-2xl font-black tracking-[0.5em] text-slate-800 placeholder:text-slate-200"
                        placeholder="000000"
                      />
                    </div>
                    <button
                      onClick={sendMFACode}
                      disabled={isSending || countdown > 0 || !selectedApproverId}
                      className="min-w-[100px] bg-white border border-slate-200 text-[#00bceb] rounded-2xl font-black text-[10px] uppercase tracking-widest hover:border-[#00bceb] hover:bg-cyan-50 disabled:bg-slate-50 disabled:text-slate-300 disabled:border-slate-100 transition-all flex flex-col items-center justify-center gap-1 shadow-sm"
                    >
                      {countdown > 0 ? (
                        <>
                          <span className="text-sm">{countdown}s</span>
                          <span className="text-[8px] opacity-50">后重发</span>
                        </>
                      ) : (
                        <>
                          <Send className="w-4 h-4" />
                          <span>获取验证码</span>
                        </>
                      )}
                    </button>
                  </div>
                </div>

                {/* Footer Actions */}
                <div className="pt-4 space-y-4">
                  <button
                    onClick={handleMFAVerify}
                    className="w-full py-5 bg-gradient-to-r from-[#00bceb] to-cyan-600 text-white font-black rounded-[1.5rem] hover:shadow-xl hover:shadow-[#00bceb]/30 active:scale-[0.98] transition-all flex items-center justify-center gap-3 text-sm uppercase tracking-widest group"
                  >
                    <ShieldCheck className="w-5 h-5 group-hover:scale-110 transition-transform" />
                    验证并授权访问
                  </button>
                  <div className="bg-slate-50 p-4 rounded-2xl border border-slate-100">
                    <p className="text-[10px] text-center text-slate-400 leading-relaxed font-bold">
                      验证码将发送至选中审批人的飞书，请向其获取。<br/>
                      <span className="text-[#00bceb]">本次操作将记录于特权访问审计日志中。</span>
                    </p>
                  </div>
                </div>
              </div>
            </motion.div>
          </div>
        )}
      </AnimatePresence>
    </div>
  );
}
