import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeftRight,
  ArrowRight,
  CheckCircle2,
  Clock,
  ExternalLink,
  GitBranch,
  Layers,
  Loader2,
  Network,
  Route,
  ShieldAlert,
  Square,
  X,
  XCircle,
} from 'lucide-react';
import { authHeaders } from '../api/http';
import { pickLang } from '../i18n.tsx';

export interface TopologyPathHighlight {
  hopDeviceIds: string[];
  hopEdgeKeys?: string[];
  complete?: boolean;
  stopReason?: string | null;
}

export interface TopologyPathBoundary {
  code: string;
  severity: 'info' | 'warning' | 'error' | string;
  layer: 'endpoint_location' | 'physical_adjacency' | 'forwarding_path' | string;
  device_id?: string | null;
  hostname?: string | null;
  vrf?: string | null;
  interface?: string | null;
  observed_at?: string | null;
  detail: string;
  candidate_vrfs?: string[];
  branch_count?: number;
}

export interface TopologyPathEcmpBranch {
  out_interface?: string | null;
  next_hop?: string | null;
  next_device_id?: string | null;
  next_hostname?: string | null;
  next_in_interface?: string | null;
  protocol?: string;
  prefix?: string;
  metric?: number;
  aggregate_group?: string | null;
  edge_key?: string | null;
  observed_at?: string | null;
  unauthorized?: boolean;
}

export interface TopologyPathHop {
  hop_index: number;
  device_id: string;
  hostname: string;
  in_interface?: string | null;
  out_interface?: string | null;
  next_hop?: string | null;
  vrf: string;
  vlan?: number | null;
  evidence_type: string;
  observed_at?: string | null;
  aggregate_group?: string | null;
  ecmp_branches?: TopologyPathEcmpBranch[];
  edge_key?: string | null;
}

export interface TopologyPathEndpoint {
  query: string;
  ip?: string | null;
  resolved: boolean;
  device_id?: string | null;
  hostname?: string | null;
  interface?: string | null;
  mac?: string | null;
  vlan?: number | null;
  vrf?: string | null;
  gateway_device_id?: string | null;
  gateway_hostname?: string | null;
  gateway_interface?: string | null;
  subnet?: string | null;
  evidence_type?: string | null;
  observed_at?: string | null;
  candidates?: Array<{
    device_id?: string;
    hostname?: string;
    interface?: string | null;
    vrf?: string;
    vlan?: number | null;
    evidence_type?: string;
  }>;
}

export interface TopologyPathPhysicalAdjacency {
  link_key: string;
  source_device_id: string;
  source_hostname: string;
  source_port: string;
  target_device_id: string;
  target_hostname: string;
  target_port: string;
  link_kind: string;
  aggregate_group?: string | null;
  discovery_source: string;
  observed_at?: string | null;
}

export interface TopologyPathVerifyResponse {
  mode: 'snapshot_only' | string;
  direction: 'forward' | string;
  auto_mirrored_reverse: boolean;
  source: string;
  destination: string;
  requested_vrf?: string | null;
  resolved_vrf?: string | null;
  address_family: 'ipv4' | 'ipv6' | string;
  time_window_minutes?: number | null;
  status: 'verified' | 'partial' | 'blocked' | 'unverifiable' | string;
  complete: boolean;
  stop_reason?: string | null;
  path_type: 'same_subnet_l2' | 'cross_subnet_l3' | 'unknown' | string;
  boundaries: TopologyPathBoundary[];
  endpoint_location: {
    layer: 'endpoint_location' | string;
    source: TopologyPathEndpoint;
    destination: TopologyPathEndpoint;
  };
  physical_adjacency: {
    layer: 'physical_only' | string;
    is_forwarding_path: boolean;
    disclaimer: string;
    adjacencies: TopologyPathPhysicalAdjacency[];
  };
  forwarding_path: {
    layer: 'forwarding_path' | string;
    verified: boolean;
    path_type: string;
    hops: TopologyPathHop[];
    ecmp_divergent?: boolean;
    branches?: TopologyPathEcmpBranch[];
  };
  highlight?: TopologyPathHighlight;
  verified_at?: string;
}

export interface TopologyPathPanelProps {
  open?: boolean;
  language?: string;
  hasIpamModule: boolean;
  initialSource?: string;
  initialDestination?: string;
  siteId?: string;
  onHighlightChange: (highlight: TopologyPathHighlight | null) => void;
  onClose: () => void;
  onOpenIpLocator?: (params: { source: string; destination: string; vrf?: string }) => void;
}

const STOP_REASON_LABELS: Record<string, [string, string]> = {
  same_subnet_l2: ['同子网二层转发', 'Same-Subnet L2 Forwarding'],
  cross_subnet_l3: ['跨网段三层转发', 'Cross-Subnet L3 Forwarding'],
  ambiguous_vrf: ['VRF 不明确（存在多 VRF 重复地址）', 'Ambiguous VRF (Duplicate IP across VRFs)'],
  duplicate_ip_multi_device: ['同 VRF 多设备重复地址冲突', 'Duplicate IP across Multiple Devices'],
  ecmp_divergent: ['检测到 ECMP 等价多路径分叉', 'ECMP Divergent Multi-Path'],
  pbr_detected: ['命中策略路由 (PBR) 边界', 'Policy-Based Routing (PBR) Boundary'],
  nat_boundary: ['命中 NAT 地址转换边界', 'NAT Translation Boundary'],
  routing_loop: ['检测到路由/转发环路', 'Routing / Forwarding Loop Detected'],
  missing_arp: ['缺少目标 ARP 快照证据', 'Missing ARP Snapshot Evidence'],
  missing_nd: ['缺少目标 IPv6 ND 快照证据', 'Missing IPv6 ND Snapshot Evidence'],
  missing_mac: ['缺少交换机 MAC 转发表证据', 'Missing MAC Forwarding Entry'],
  device_offline: ['路径途经离线设备', 'Device Offline on Path'],
  evidence_conflict: ['快照证据冲突或缺少路由', 'Snapshot Evidence Conflict / Missing Route'],
  stale_evidence: ['快照证据超出时间窗口（已过期）', 'Stale Snapshot Evidence'],
  unauthorized_region: ['路径进入未授权区域（已隐藏受限对象）', 'Unauthorized Region (Restricted Objects Hidden)'],
  max_hops_exceeded: ['超出最大跳数限制', 'Maximum Hop Limit Exceeded'],
};

const formatReasonLabel = (code: string | null | undefined, lang: string): string => {
  if (!code) return '';
  const entry = STOP_REASON_LABELS[code];
  return entry ? pickLang(lang, entry[0], entry[1]) : code;
};

const buildHighlightFromResult = (res: TopologyPathVerifyResponse): TopologyPathHighlight => {
  if (res.highlight && Array.isArray(res.highlight.hopDeviceIds)) {
    return {
      hopDeviceIds: res.highlight.hopDeviceIds,
      hopEdgeKeys: res.highlight.hopEdgeKeys || [],
      complete: Boolean(res.highlight.complete),
      stopReason: res.highlight.stopReason ?? res.stop_reason ?? null,
    };
  }
  const hopDeviceIds = Array.from(
    new Set((res.forwarding_path?.hops || []).map((h) => h.device_id).filter(Boolean)),
  );
  const hopEdgeKeys = Array.from(
    new Set((res.forwarding_path?.hops || []).map((h) => h.edge_key).filter((k): k is string => Boolean(k))),
  );
  return {
    hopDeviceIds,
    hopEdgeKeys,
    complete: Boolean(res.complete),
    stopReason: res.stop_reason ?? null,
  };
};

export const TopologyPathPanel: React.FC<TopologyPathPanelProps> = ({
  open = true,
  language = 'zh',
  hasIpamModule,
  initialSource = '',
  initialDestination = '',
  siteId,
  onHighlightChange,
  onClose,
  onOpenIpLocator,
}) => {
  const L = useCallback(<T,>(zh: T, en: T): T => pickLang(language, zh, en), [language]);

  const [source, setSource] = useState(initialSource);
  const [destination, setDestination] = useState(initialDestination);
  const [vrf, setVrf] = useState('');
  const [addressFamily, setAddressFamily] = useState<'auto' | 'ipv4' | 'ipv6'>('auto');
  const [timeWindowMinutes, setTimeWindowMinutes] = useState('');
  const [loading, setLoading] = useState(false);
  const [cancelled, setCancelled] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<TopologyPathVerifyResponse | null>(null);
  const [showPhysical, setShowPhysical] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  const requestSeqRef = useRef(0);
  const mountedRef = useRef(true);
  const onHighlightChangeRef = useRef(onHighlightChange);
  onHighlightChangeRef.current = onHighlightChange;

  const abortInFlight = useCallback(() => {
    requestSeqRef.current += 1;
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      abortInFlight();
      onHighlightChangeRef.current(null);
    };
  }, [abortInFlight]);

  useEffect(() => {
    if (!open) {
      abortInFlight();
      setLoading(false);
      setResult(null);
      setError(null);
      onHighlightChangeRef.current(null);
    }
  }, [open, abortInFlight]);

  // Clear stale result/highlight whenever site scope changes
  const prevSiteRef = useRef(siteId);
  useEffect(() => {
    if (prevSiteRef.current !== siteId) {
      prevSiteRef.current = siteId;
      abortInFlight();
      setLoading(false);
      setResult(null);
      setError(null);
      onHighlightChangeRef.current(null);
    }
  }, [siteId, abortInFlight]);

  useEffect(() => {
    if (initialSource) setSource(initialSource);
  }, [initialSource]);

  useEffect(() => {
    if (initialDestination) setDestination(initialDestination);
  }, [initialDestination]);

  const handleCancel = useCallback(() => {
    abortInFlight();
    setLoading(false);
    setCancelled(true);
    setError(null);
  }, [abortInFlight]);

  const handleClose = useCallback(() => {
    abortInFlight();
    setLoading(false);
    setResult(null);
    setError(null);
    setCancelled(false);
    onHighlightChangeRef.current(null);
    onClose();
  }, [abortInFlight, onClose]);

  const handleSwapDirection = useCallback(() => {
    abortInFlight();
    setLoading(false);
    setCancelled(false);
    setError(null);
    setResult(null);
    onHighlightChangeRef.current(null);
    setSource(destination);
    setDestination(source);
  }, [abortInFlight, destination, source]);

  const handleVerify = useCallback(async (event?: React.FormEvent) => {
    if (event) event.preventDefault();
    const cleanSrc = source.trim();
    const cleanDst = destination.trim();
    if (!cleanSrc || !cleanDst) {
      setError(L('请同时填写源地址和目的地址。', 'Please provide both source and destination.'));
      return;
    }

    let parsedWindow: number | null = null;
    if (timeWindowMinutes.trim() !== '') {
      const num = Number(timeWindowMinutes.trim());
      if (!Number.isFinite(num) || num <= 0) {
        setError(L('时间窗口必须为正整数（分钟）。', 'Time window must be a positive number of minutes.'));
        return;
      }
      parsedWindow = Math.floor(num);
    }

    abortInFlight();
    const seq = requestSeqRef.current;
    const controller = new AbortController();
    abortRef.current = controller;

    setLoading(true);
    setCancelled(false);
    setError(null);

    try {
      const payload: Record<string, unknown> = {
        source: cleanSrc,
        destination: cleanDst,
        address_family: addressFamily,
      };
      if (vrf.trim()) payload.vrf = vrf.trim();
      if (parsedWindow !== null) payload.time_window_minutes = parsedWindow;

      const response = await fetch('/api/topology/path-verify', {
        method: 'POST',
        headers: authHeaders(true),
        body: JSON.stringify(payload),
        signal: controller.signal,
      });

      const body = await response.json().catch(() => ({}));
      if (!mountedRef.current || seq !== requestSeqRef.current) {
        return;
      }

      if (!response.ok) {
        const detail = typeof body?.detail === 'string'
          ? body.detail
          : body?.error?.message || `HTTP ${response.status}`;
        setError(detail);
        setResult(null);
        onHighlightChangeRef.current(null);
        return;
      }

      const verified = body as TopologyPathVerifyResponse;
      setResult(verified);
      onHighlightChangeRef.current(buildHighlightFromResult(verified));
    } catch (err: unknown) {
      if (!mountedRef.current || seq !== requestSeqRef.current) {
        return;
      }
      if (err instanceof DOMException && err.name === 'AbortError') {
        setCancelled(true);
        return;
      }
      if (typeof err === 'object' && err !== null && (err as { name?: string }).name === 'AbortError') {
        setCancelled(true);
        return;
      }
      const message = err instanceof Error ? err.message : L('路径验证请求失败', 'Path verification request failed');
      setError(message);
      setResult(null);
      onHighlightChangeRef.current(null);
    } finally {
      if (mountedRef.current && seq === requestSeqRef.current) {
        setLoading(false);
        if (abortRef.current === controller) {
          abortRef.current = null;
        }
      }
    }
  }, [source, destination, addressFamily, vrf, timeWindowMinutes, abortInFlight, L]);

  const statusMeta = useMemo(() => {
    if (!result) return null;
    switch (result.status) {
      case 'verified':
        return {
          label: L('已验证转发路径', 'Verified Forwarding Path'),
          tone: 'border-emerald-200 bg-emerald-50/80 text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-200',
          icon: <CheckCircle2 className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />,
        };
      case 'partial':
        return {
          label: L('部分已验证（存在边界或缺失）', 'Partially Verified (Boundary / Gap)'),
          tone: 'border-amber-200 bg-amber-50/80 text-amber-800 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200',
          icon: <AlertTriangle className="h-4 w-4 text-amber-600 dark:text-amber-400" />,
        };
      case 'blocked':
        return {
          label: L('验证受阻（策略/权限/环路/离线）', 'Verification Blocked'),
          tone: 'border-rose-200 bg-rose-50/80 text-rose-800 dark:border-rose-800 dark:bg-rose-950/40 dark:text-rose-200',
          icon: <ShieldAlert className="h-4 w-4 text-rose-600 dark:text-rose-400" />,
        };
      default:
        return {
          label: L('无法验证（快照证据不足）', 'Unverifiable (Insufficient Snapshot Evidence)'),
          tone: 'border-slate-200 bg-slate-50 text-slate-700 dark:border-slate-700 dark:bg-slate-800/70 dark:text-slate-200',
          icon: <XCircle className="h-4 w-4 text-slate-500" />,
        };
    }
  }, [result, L]);

  if (!open) return null;

  return (
    <aside
      aria-label={L('可验证路径分析面板', 'Verifiable Path Analysis Panel')}
      data-testid="topology-path-panel"
      className="flex h-full w-full max-w-[420px] flex-col rounded-2xl border border-slate-200 bg-white/95 shadow-xl backdrop-blur dark:border-slate-700 dark:bg-slate-900/95"
    >
      {/* Header */}
      <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3 dark:border-slate-700">
        <div className="flex items-center gap-2">
          <Route className="h-4 w-4 text-cyan-600 dark:text-cyan-400" />
          <div>
            <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
              {L('可验证路径分析（仅快照）', 'Verifiable Path (Snapshot-Only)')}
            </h3>
            <p className="text-[11px] text-slate-500 dark:text-slate-400">
              {L('基于已授权快照逐跳验证，不发起实时探测，不自动镜像反向路径', 'Hop-by-hop snapshot verification; no live probes, no auto-mirrored reverse')}
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={handleClose}
          aria-label={L('关闭路径面板', 'Close path panel')}
          className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-200"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Form */}
      <form onSubmit={handleVerify} className="space-y-2.5 border-b border-slate-200 px-4 py-3 dark:border-slate-700">
        <div className="grid grid-cols-[1fr_auto_1fr] items-end gap-1.5">
          <label className="block">
            <span className="mb-1 block text-[11px] font-medium text-slate-600 dark:text-slate-300">
              {L('源地址 / 设备', 'Source')}
            </span>
            <input
              type="text"
              value={source}
              onChange={(e) => setSource(e.target.value)}
              placeholder="10.10.1.10"
              aria-label={L('源地址', 'Source')}
              className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 focus:border-cyan-500 focus:outline-none dark:border-slate-600 dark:bg-slate-800 dark:text-slate-100"
            />
          </label>
          <button
            type="button"
            onClick={handleSwapDirection}
            title={L('交换方向（反向路径需独立验证）', 'Swap direction (reverse path verified independently)')}
            aria-label={L('交换源和目的', 'Swap source and destination')}
            className="mb-0.5 rounded-lg border border-slate-200 p-1.5 text-slate-500 hover:border-cyan-400 hover:text-cyan-600 dark:border-slate-700 dark:text-slate-400"
          >
            <ArrowLeftRight className="h-3.5 w-3.5" />
          </button>
          <label className="block">
            <span className="mb-1 block text-[11px] font-medium text-slate-600 dark:text-slate-300">
              {L('目的地址 / 设备', 'Destination')}
            </span>
            <input
              type="text"
              value={destination}
              onChange={(e) => setDestination(e.target.value)}
              placeholder="10.20.1.20"
              aria-label={L('目的地址', 'Destination')}
              className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 focus:border-cyan-500 focus:outline-none dark:border-slate-600 dark:bg-slate-800 dark:text-slate-100"
            />
          </label>
        </div>

        <div className="grid grid-cols-3 gap-2">
          <label className="block">
            <span className="mb-1 block text-[11px] font-medium text-slate-600 dark:text-slate-300">
              {L('VRF（可选）', 'VRF (Optional)')}
            </span>
            <input
              type="text"
              value={vrf}
              onChange={(e) => setVrf(e.target.value)}
              placeholder="default"
              aria-label="VRF"
              className="w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs text-slate-900 focus:border-cyan-500 focus:outline-none dark:border-slate-600 dark:bg-slate-800 dark:text-slate-100"
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-[11px] font-medium text-slate-600 dark:text-slate-300">
              {L('地址族', 'Address Family')}
            </span>
            <select
              value={addressFamily}
              onChange={(e) => setAddressFamily(e.target.value as 'auto' | 'ipv4' | 'ipv6')}
              aria-label={L('地址族', 'Address Family')}
              className="w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs text-slate-900 focus:border-cyan-500 focus:outline-none dark:border-slate-600 dark:bg-slate-800 dark:text-slate-100"
            >
              <option value="auto">{L('自动识别', 'Auto')}</option>
              <option value="ipv4">IPv4</option>
              <option value="ipv6">IPv6</option>
            </select>
          </label>
          <label className="block">
            <span className="mb-1 block text-[11px] font-medium text-slate-600 dark:text-slate-300">
              {L('时间窗(分)', 'Window (min)')}
            </span>
            <input
              type="number"
              min={1}
              value={timeWindowMinutes}
              onChange={(e) => setTimeWindowMinutes(e.target.value)}
              placeholder={L('不限', 'Any')}
              aria-label={L('时间窗口（分钟）', 'Time window (minutes)')}
              className="w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs text-slate-900 focus:border-cyan-500 focus:outline-none dark:border-slate-600 dark:bg-slate-800 dark:text-slate-100"
            />
          </label>
        </div>

        <div className="flex items-center gap-2 pt-1">
          <button
            type="submit"
            disabled={loading}
            className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-cyan-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-cyan-700 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Route className="h-3.5 w-3.5" />}
            {loading ? L('正在验证快照...', 'Verifying snapshots...') : L('验证快照路径', 'Verify Snapshot Path')}
          </button>
          {loading && (
            <button
              type="button"
              onClick={handleCancel}
              className="inline-flex items-center gap-1 rounded-lg border border-rose-300 bg-rose-50 px-2.5 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-100 dark:border-rose-700 dark:bg-rose-950/40 dark:text-rose-300"
            >
              <Square className="h-3 w-3" />
              {L('取消', 'Cancel')}
            </button>
          )}
        </div>

        {/* Strict IPAM module handoff boundary */}
        <div className="flex items-center justify-between rounded-lg bg-slate-50 px-2.5 py-1.5 text-[11px] dark:bg-slate-800/60">
          {hasIpamModule ? (
            <>
              <span className="text-slate-600 dark:text-slate-300">
                {L('需主动探测时可手动跳转受控诊断流程', 'For active probes, hand off manually to IP Locator')}
              </span>
              <button
                type="button"
                data-testid="path-open-ip-locator"
                onClick={() => onOpenIpLocator?.({ source: source.trim(), destination: destination.trim(), vrf: vrf.trim() || undefined })}
                disabled={!onOpenIpLocator || (!source.trim() && !destination.trim())}
                className="inline-flex items-center gap-1 rounded-md border border-cyan-300 bg-white px-2 py-0.5 font-medium text-cyan-700 hover:bg-cyan-50 disabled:cursor-not-allowed disabled:opacity-50 dark:border-cyan-700 dark:bg-slate-900 dark:text-cyan-300"
              >
                <ExternalLink className="h-3 w-3" />
                {L('IP 定位诊断', 'IP Locator')}
              </button>
            </>
          ) : (
            <span data-testid="path-topology-only-notice" className="text-slate-500 dark:text-slate-400">
              {L('当前仅授权拓扑模块：仅使用快照验证，不调用 IPAM 主动定位接口', 'Topology-only license: snapshot verification only (IPAM locator disabled)')}
            </span>
          )}
        </div>
      </form>

      {/* Body */}
      <div className="flex-1 space-y-3 overflow-y-auto px-4 py-3 text-xs">
        {cancelled && !loading && (
          <div role="status" className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">
            {L('已取消路径验证，已丢弃在途响应。', 'Path verification cancelled; in-flight response discarded.')}
          </div>
        )}

        {error && (
          <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-rose-700 dark:border-rose-800 dark:bg-rose-950/40 dark:text-rose-200">
            {error}
          </div>
        )}

        {result && statusMeta && (
          <>
            {/* Status Banner */}
            <div className={`rounded-xl border px-3 py-2.5 ${statusMeta.tone}`}>
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 font-semibold">
                  {statusMeta.icon}
                  <span>{statusMeta.label}</span>
                </div>
                <span className="rounded bg-white/70 px-1.5 py-0.5 font-mono text-[10px] uppercase dark:bg-slate-900/50">
                  {result.address_family} · VRF: {result.resolved_vrf || 'auto'}
                </span>
              </div>
              {result.stop_reason && (
                <p className="mt-1 text-[11px] font-medium">
                  {L('终止原因：', 'Stop reason: ')}
                  <span data-testid="path-stop-reason">{formatReasonLabel(result.stop_reason, language)}</span>
                  <span className="ml-1 font-mono text-[10px] opacity-75">({result.stop_reason})</span>
                </p>
              )}
              <p className="mt-1 text-[10px] opacity-80">
                {L('仅代表当前单向快照结果（源 → 目的），不自动等价于反向路径。', 'Forward direction only (source -> destination); reverse path is NOT auto-mirrored.')}
              </p>
            </div>

            {/* Boundaries / Warnings */}
            {result.boundaries.length > 0 && (
              <section aria-label={L('边界与告警', 'Boundaries and Warnings')} className="space-y-1.5">
                <h4 className="flex items-center gap-1 font-semibold text-slate-700 dark:text-slate-200">
                  <AlertTriangle className="h-3.5 w-3.5 text-amber-500" />
                  {L('已知边界与说明', 'Boundaries & Notices')}
                </h4>
                <ul className="space-y-1">
                  {result.boundaries.map((b, idx) => (
                    <li
                      key={`${b.code}-${idx}`}
                      className="rounded-lg border border-slate-200 bg-slate-50/80 px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800/60"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium text-slate-800 dark:text-slate-100">
                          {formatReasonLabel(b.code, language)}
                        </span>
                        <span className="font-mono text-[10px] text-slate-500">{b.code}</span>
                      </div>
                      <p className="mt-0.5 text-[11px] text-slate-600 dark:text-slate-300">{b.detail}</p>
                      {b.observed_at && (
                        <p className="mt-0.5 flex items-center gap-1 text-[10px] text-slate-400">
                          <Clock className="h-2.5 w-2.5" />
                          {b.observed_at}
                        </p>
                      )}
                    </li>
                  ))}
                </ul>
              </section>
            )}

            {/* Layer 1: Endpoint Location */}
            <section
              aria-label={L('层级 1：终端接入定位', 'Layer 1: Endpoint Location')}
              data-testid="path-layer-endpoint"
              className="rounded-xl border border-slate-200 p-2.5 dark:border-slate-700"
            >
              <h4 className="mb-2 flex items-center gap-1.5 font-semibold text-slate-800 dark:text-slate-100">
                <Layers className="h-3.5 w-3.5 text-indigo-500" />
                {L('1. 终端接入定位', '1. Endpoint Location')}
              </h4>
              <div className="grid grid-cols-2 gap-2 text-[11px]">
                {([
                  [L('源端', 'Source'), result.endpoint_location.source],
                  [L('目的端', 'Destination'), result.endpoint_location.destination],
                ] as const).map(([label, ep]) => (
                  <div key={label} className="rounded-lg bg-slate-50 p-2 dark:bg-slate-800/60">
                    <div className="font-semibold text-slate-700 dark:text-slate-200">{label}</div>
                    <div className="font-mono text-slate-900 dark:text-slate-100">{ep.ip || ep.query}</div>
                    <div className="mt-0.5 text-slate-600 dark:text-slate-300">
                      {ep.hostname ? `${ep.hostname}${ep.interface ? ` · ${ep.interface}` : ''}` : L('未解析', 'Unresolved')}
                    </div>
                    {ep.mac && <div className="font-mono text-[10px] text-slate-500">MAC: {ep.mac}</div>}
                    {ep.vlan !== null && ep.vlan !== undefined && (
                      <div className="text-[10px] text-slate-500">VLAN {ep.vlan}</div>
                    )}
                    {ep.observed_at && (
                      <div className="mt-0.5 flex items-center gap-1 text-[10px] text-slate-400">
                        <Clock className="h-2.5 w-2.5" />
                        {ep.observed_at}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </section>

            {/* Layer 2: Forwarding Path */}
            <section
              aria-label={L('层级 2：逐跳转发路径', 'Layer 2: Forwarding Path')}
              data-testid="path-layer-forwarding"
              className="rounded-xl border border-slate-200 p-2.5 dark:border-slate-700"
            >
              <div className="mb-2 flex items-center justify-between">
                <h4 className="flex items-center gap-1.5 font-semibold text-slate-800 dark:text-slate-100">
                  <Route className="h-3.5 w-3.5 text-cyan-600" />
                  {L('2. 逐跳转发路径', '2. Forwarding Path')}
                </h4>
                <span className="text-[10px] text-slate-500">
                  {result.forwarding_path.hops.length} {L('跳', 'hop(s)')}
                </span>
              </div>
              {result.forwarding_path.hops.length === 0 ? (
                <p className="rounded-lg bg-slate-50 px-2.5 py-2 text-[11px] text-slate-500 dark:bg-slate-800/60">
                  {L('无已验证的转发跳（未用物理最短路径替代）。', 'No verified forwarding hops (physical shortest path is never substituted).')}
                </p>
              ) : (
                <ol className="space-y-2">
                  {result.forwarding_path.hops.map((hop) => (
                    <li
                      key={`${hop.hop_index}-${hop.device_id}`}
                      className="rounded-lg border border-slate-200 bg-slate-50/70 p-2 dark:border-slate-700 dark:bg-slate-800/50"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-slate-900 dark:text-slate-100">
                          #{hop.hop_index} {hop.hostname}
                        </span>
                        <span className="rounded bg-cyan-50 px-1.5 py-0.5 font-mono text-[10px] text-cyan-700 dark:bg-cyan-950/60 dark:text-cyan-300">
                          {hop.evidence_type}
                        </span>
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-1 font-mono text-[11px] text-slate-700 dark:text-slate-300">
                        <span>{hop.in_interface || '-'}</span>
                        <ArrowRight className="h-3 w-3 text-slate-400" />
                        <span>{hop.out_interface || '-'}</span>
                        {hop.next_hop && (
                          <span className="ml-1 text-slate-500">
                            ({L('下一跳', 'Next-Hop')}: {hop.next_hop})
                          </span>
                        )}
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-2 text-[10px] text-slate-500">
                        <span>VRF: {hop.vrf}</span>
                        {hop.aggregate_group && (
                          <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-indigo-700 dark:bg-indigo-950/50 dark:text-indigo-300">
                            LAG: {hop.aggregate_group}
                          </span>
                        )}
                        {hop.observed_at && (
                          <span className="inline-flex items-center gap-0.5">
                            <Clock className="h-2.5 w-2.5" />
                            {hop.observed_at}
                          </span>
                        )}
                      </div>
                      {hop.ecmp_branches && hop.ecmp_branches.length > 0 && (
                        <div className="mt-1.5 rounded border border-amber-200 bg-amber-50/70 p-1.5 text-[10px] dark:border-amber-800 dark:bg-amber-950/30">
                          <div className="mb-1 flex items-center gap-1 font-semibold text-amber-800 dark:text-amber-200">
                            <GitBranch className="h-3 w-3" />
                            {L(`ECMP 分支 (${hop.ecmp_branches.length})`, `ECMP Branches (${hop.ecmp_branches.length})`)}
                          </div>
                          <ul className="space-y-0.5 font-mono text-amber-900 dark:text-amber-100">
                            {hop.ecmp_branches.map((br, bIdx) => (
                              <li key={bIdx}>
                                {br.out_interface || '-'} → {br.unauthorized ? L('[未授权区域]', '[Unauthorized]') : (br.next_hostname || br.next_hop || '-')}
                              </li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </li>
                  ))}
                </ol>
              )}
            </section>

            {/* Layer 3: Physical Adjacency Only (Explicit Disclaimer) */}
            <section
              aria-label={L('层级 3：仅物理邻接（非转发路径）', 'Layer 3: Physical Adjacency Only')}
              data-testid="path-layer-physical"
              className="rounded-xl border border-dashed border-slate-300 p-2.5 dark:border-slate-700"
            >
              <button
                type="button"
                onClick={() => setShowPhysical((prev) => !prev)}
                className="flex w-full items-center justify-between text-left"
              >
                <span className="flex items-center gap-1.5 font-semibold text-slate-700 dark:text-slate-200">
                  <Network className="h-3.5 w-3.5 text-slate-500" />
                  {L('3. 物理邻接（仅物理层，非转发路径）', '3. Physical Adjacency (Physical Only, NOT Forwarding)')}
                </span>
                <span className="text-[10px] text-slate-500">
                  {result.physical_adjacency.adjacencies.length} {L('条', 'links')}
                </span>
              </button>
              <p className="mt-1 text-[10px] text-slate-500 dark:text-slate-400">
                {L('物理 LLDP/拓扑邻接仅供参考，不等同于实际三层/二层转发路径。', result.physical_adjacency.disclaimer)}
              </p>
              {showPhysical && result.physical_adjacency.adjacencies.length > 0 && (
                <ul className="mt-2 space-y-1 text-[11px]">
                  {result.physical_adjacency.adjacencies.map((adj) => (
                    <li
                      key={adj.link_key}
                      className="rounded bg-slate-50 px-2 py-1 font-mono text-slate-600 dark:bg-slate-800/60 dark:text-slate-300"
                    >
                      {adj.source_hostname}:{adj.source_port} ↔ {adj.target_hostname}:{adj.target_port}
                      {adj.aggregate_group ? ` [${adj.aggregate_group}]` : ''}
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </>
        )}
      </div>
    </aside>
  );
};

export default TopologyPathPanel;
