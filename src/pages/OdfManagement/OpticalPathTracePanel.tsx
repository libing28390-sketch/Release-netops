import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  ArrowRight,
  Cable,
  CheckCircle2,
  Link2,
  Plus,
  RefreshCw,
  Route,
  Search,
  Sparkles,
  Unlink,
} from 'lucide-react';
import { apiRequest } from '../../api/http';

export interface OpticalSiteOption {
  id: string;
  site_code: string;
  site_name: string;
}

interface FiberCableItem {
  id: string;
  site_id: string;
  cable_code: string;
  name: string;
  fiber_mode: string;
  core_count: number;
  length_m?: number;
  status: string;
}

interface FiberCoreItem {
  id: string;
  core_no: number;
  tube_color?: string;
  core_color?: string;
  status: string;
}

interface FiberEndpointItem {
  id: string;
  site_id: string;
  endpoint_kind: string;
  label: string;
  odf_port_no?: number | null;
  enclosure_port_no?: number | null;
  status?: string;
}

interface FiberConnectionItem {
  id: string;
  site_id: string;
  src_endpoint_id: string;
  dst_endpoint_id: string;
  connection_type: string;
  attenuation_db?: number | null;
}

interface FiberTraceResult {
  status: 'complete' | 'incomplete' | 'ambiguous' | 'loop_detected';
  direction?: 'forward' | 'reverse';
  graph_revision?: number;
  nodes?: Array<Record<string, unknown>>;
  edges?: Array<Record<string, unknown>>;
  break_point?: Record<string, unknown> | null;
  evidence?: {
    hop_count?: number;
    total_attenuation_db?: number | null;
  } | null;
}

export interface OpticalPathTracePanelProps {
  sites: OpticalSiteOption[];
  zh?: boolean;
}

function unwrap<T>(payload: unknown): T {
  if (payload && typeof payload === 'object' && 'data' in payload) {
    return (payload as { data: T }).data;
  }
  return payload as T;
}

const ENDPOINT_KIND_LABELS: Record<string, { zh: string; en: string; color: string }> = {
  odf_port: { zh: 'ODF 端子', en: 'ODF Port', color: 'border-cyan-500/40 bg-cyan-500/10 text-cyan-600 dark:text-cyan-300' },
  interface_channel: { zh: '设备光口', en: 'Device Optical Port', color: 'border-indigo-500/40 bg-indigo-500/10 text-indigo-600 dark:text-indigo-300' },
  enclosure_port: { zh: '光交/接头盒', en: 'Enclosure Port', color: 'border-amber-500/40 bg-amber-500/10 text-amber-600 dark:text-amber-300' },
  core_end: { zh: '光缆纤芯', en: 'Cable Core', color: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-600 dark:text-emerald-300' },
  cable_core: { zh: '光缆纤芯', en: 'Cable Core', color: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-600 dark:text-emerald-300' },
};

const CONNECTION_TYPE_LABELS: Record<string, { zh: string; en: string }> = {
  patch: { zh: '跳纤', en: 'Patch' },
  splice: { zh: '熔接', en: 'Splice' },
  pass_through: { zh: '直通', en: 'Pass-Through' },
  breakout: { zh: '分支', en: 'Breakout' },
  core: { zh: '光缆纤芯', en: 'Fiber Core' },
  termination: { zh: '成端', en: 'Term' },
  direct: { zh: '直连', en: 'Direct' },
};

const TRACE_STATUS_BANNER: Record<string, { zh: string; en: string; cls: string }> = {
  complete: {
    zh: '端到端光路完整闭合',
    en: 'End-to-end optical path complete',
    cls: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300',
  },
  incomplete: {
    zh: '光路存在断点 / 缺少下游端接',
    en: 'Optical path incomplete / missing downstream termination',
    cls: 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300',
  },
  ambiguous: {
    zh: '检测到多条分支光路',
    en: 'Multiple optical branches detected',
    cls: 'border-cyan-500/40 bg-cyan-500/10 text-cyan-700 dark:text-cyan-300',
  },
  loop_detected: {
    zh: '警告：光路存在环路',
    en: 'Warning: optical loop detected',
    cls: 'border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300',
  },
};

export const OpticalPathTracePanel: React.FC<OpticalPathTracePanelProps> = ({ sites, zh = true }) => {
  const [siteFilter, setSiteFilter] = useState('');
  const [cables, setCables] = useState<FiberCableItem[]>([]);
  const [selectedCableId, setSelectedCableId] = useState<string>('');
  const [cores, setCores] = useState<FiberCoreItem[]>([]);
  const [endpoints, setEndpoints] = useState<FiberEndpointItem[]>([]);
  const [connections, setConnections] = useState<FiberConnectionItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  // Cable creation
  const [cableSiteId, setCableSiteId] = useState<string>(sites[0]?.id || '');
  const [cableCode, setCableCode] = useState('');
  const [cableName, setCableName] = useState('');
  const [fiberMode, setFiberMode] = useState('OS2');
  const [coreCount, setCoreCount] = useState(12);
  const [lengthM, setLengthM] = useState(120);

  // Endpoint & connection quick forms
  const [endpointLabel, setEndpointLabel] = useState('');
  const [endpointKind, setEndpointKind] = useState('odf_port');
  const [connType, setConnType] = useState('patch');
  const [srcEndpointId, setSrcEndpointId] = useState('');
  const [dstEndpointId, setDstEndpointId] = useState('');

  // Trace controls
  const [endpointSearch, setEndpointSearch] = useState('');
  const [traceStartId, setTraceStartId] = useState('');
  const [traceDirection, setTraceDirection] = useState<'forward' | 'reverse'>('forward');
  const [traceResult, setTraceResult] = useState<FiberTraceResult | null>(null);
  const [tracing, setTracing] = useState(false);

  useEffect(() => {
    if (!cableSiteId && sites[0]?.id) {
      setCableSiteId(sites[0].id);
    }
  }, [cableSiteId, sites]);

  const siteNameById = useMemo(
    () => new Map(sites.map((s) => [s.id, s.site_name || s.site_code])),
    [sites],
  );

  const endpointById = useMemo(
    () => new Map(endpoints.map((ep) => [ep.id, ep])),
    [endpoints],
  );

  const loadWorkspaceData = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const qs = siteFilter ? `?site_id=${encodeURIComponent(siteFilter)}` : '';
      const [cableResp, epResp, connResp] = await Promise.all([
        apiRequest<unknown>(`/api/fiber/cables${qs}`),
        apiRequest<unknown>(`/api/fiber/endpoints${qs}`),
        apiRequest<unknown>(`/api/fiber/connections${qs}`),
      ]);
      const cableList = unwrap<FiberCableItem[]>(cableResp) || [];
      const epList = unwrap<FiberEndpointItem[]>(epResp) || [];
      const connList = unwrap<FiberConnectionItem[]>(connResp) || [];
      setCables(cableList);
      setEndpoints(epList);
      setConnections(connList);
      setSelectedCableId((prev) =>
        prev && cableList.some((c) => c.id === prev) ? prev : (cableList[0]?.id || ''),
      );
      setTraceStartId((prev) =>
        prev && epList.some((ep) => ep.id === prev) ? prev : (epList[0]?.id || ''),
      );
      setSrcEndpointId((prev) =>
        prev && epList.some((ep) => ep.id === prev) ? prev : (epList[0]?.id || ''),
      );
      setDstEndpointId((prev) =>
        prev && epList.some((ep) => ep.id === prev) ? prev : (epList[1]?.id || epList[0]?.id || ''),
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [siteFilter]);

  const loadCores = useCallback(async (cableId: string) => {
    if (!cableId) {
      setCores([]);
      return;
    }
    try {
      const resp = await apiRequest<unknown>(`/api/fiber/cables/${encodeURIComponent(cableId)}/cores`);
      setCores(unwrap<FiberCoreItem[]>(resp) || []);
    } catch {
      setCores([]);
    }
  }, []);

  useEffect(() => {
    void loadWorkspaceData();
  }, [loadWorkspaceData]);

  useEffect(() => {
    void loadCores(selectedCableId);
  }, [loadCores, selectedCableId]);

  const handleCreateCable = async (e: React.FormEvent) => {
    e.preventDefault();
    const targetSite = cableSiteId || siteFilter || sites[0]?.id || '';
    if (!targetSite || !cableCode.trim() || !cableName.trim()) {
      setError(zh ? '请填写站点、光缆编号与名称' : 'Site, cable code, and cable name are required');
      return;
    }
    setError('');
    setNotice('');
    try {
      const resp = await apiRequest<unknown>('/api/fiber/cables', {
        method: 'POST',
        body: JSON.stringify({
          site_id: targetSite,
          cable_code: cableCode.trim(),
          name: cableName.trim(),
          fiber_mode: fiberMode,
          core_count: Number(coreCount) || 12,
          length_m: Number(lengthM) || 0,
        }),
      });
      const created = unwrap<FiberCableItem>(resp);
      setCableCode('');
      setCableName('');
      setNotice(zh ? `已创建光缆 ${created.name}` : `Created cable ${created.name}`);
      await loadWorkspaceData();
      setSelectedCableId(created.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleCreateEndpoint = async (e: React.FormEvent) => {
    e.preventDefault();
    const targetSite = cableSiteId || siteFilter || sites[0]?.id || '';
    if (!targetSite || !endpointLabel.trim()) {
      setError(zh ? '请填写站点与端点名称' : 'Site and endpoint label are required');
      return;
    }
    setError('');
    setNotice('');
    try {
      const resp = await apiRequest<unknown>('/api/fiber/endpoints', {
        method: 'POST',
        body: JSON.stringify({
          site_id: targetSite,
          endpoint_kind: endpointKind,
          label: endpointLabel.trim(),
        }),
      });
      const created = unwrap<FiberEndpointItem>(resp);
      setEndpointLabel('');
      setNotice(zh ? `已登记物理端点：${created.label}` : `Created endpoint ${created.label}`);
      await loadWorkspaceData();
      setTraceStartId(created.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleCreateConnection = async (e: React.FormEvent) => {
    e.preventDefault();
    const targetSite = cableSiteId || siteFilter || sites[0]?.id || '';
    if (!targetSite || !srcEndpointId || !dstEndpointId || srcEndpointId === dstEndpointId) {
      setError(zh ? '请选择两个不同的源、宿物理端点' : 'Select two distinct source and target endpoints');
      return;
    }
    setError('');
    setNotice('');
    try {
      await apiRequest<unknown>('/api/fiber/connections', {
        method: 'POST',
        body: JSON.stringify({
          site_id: targetSite,
          src_endpoint_id: srcEndpointId,
          dst_endpoint_id: dstEndpointId,
          connection_type: connType,
        }),
      });
      setNotice(zh ? '物理光纤连接已登记，可直接点击上方“执行光路追踪”' : 'Connection created. Run trace above.');
      await loadWorkspaceData();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleRunTrace = async () => {
    if (!traceStartId) {
      setError(zh ? '请先选择一个起点物理端点' : 'Select a start endpoint first');
      return;
    }
    setTracing(true);
    setError('');
    try {
      const resp = await apiRequest<unknown>(
        `/api/fiber/trace?start_endpoint_id=${encodeURIComponent(traceStartId)}&direction=${encodeURIComponent(traceDirection)}`,
      );
      setTraceResult(unwrap<FiberTraceResult>(resp));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setTraceResult(null);
    } finally {
      setTracing(false);
    }
  };

  const filteredEndpoints = useMemo(() => {
    const q = endpointSearch.trim().toLowerCase();
    if (!q) return endpoints;
    return endpoints.filter(
      (ep) =>
        ep.label.toLowerCase().includes(q) ||
        ep.endpoint_kind.toLowerCase().includes(q) ||
        ep.id.toLowerCase().includes(q),
    );
  }, [endpointSearch, endpoints]);

  const selectedCable = cables.find((c) => c.id === selectedCableId) || null;
  const traceBanner = traceResult ? TRACE_STATUS_BANNER[traceResult.status] : null;
  const traceNodes = traceResult?.nodes || [];
  const traceEdges = traceResult?.edges || [];

  return (
    <div className="flex flex-1 min-h-0 flex-col gap-3 overflow-hidden">
      {(error || notice) && (
        <div className="flex flex-col gap-1.5 shrink-0">
          {error && (
            <div className="flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs text-rose-600 dark:text-rose-300">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}
          {notice && (
            <div className="flex items-center gap-2 rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-1.5 text-xs text-emerald-700 dark:text-emerald-300">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              <span>{notice}</span>
            </div>
          )}
        </div>
      )}

      <div className="grid flex-1 min-h-0 grid-cols-1 gap-3 lg:grid-cols-[340px_minmax(0,1fr)]">
        {/* Left: Cable Ledger + Visual Core Color Matrix */}
        <div
          className="flex min-h-0 flex-col gap-3 overflow-y-auto rounded-xl border p-3.5"
          style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)' }}
        >
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Cable className="h-4 w-4 text-cyan-500" />
              <span className="text-xs font-bold" style={{ color: 'var(--heading-text)' }}>
                {zh ? '光缆台账与纤芯状态' : 'Fiber Cables & Core Matrix'}
              </span>
            </div>
            <button
              type="button"
              onClick={() => void loadWorkspaceData()}
              className="rounded-lg border px-2 py-1 text-[11px]"
              style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
              title={zh ? '刷新数据' : 'Reload'}
            >
              <RefreshCw className={`h-3 w-3 ${loading ? 'animate-spin' : ''}`} />
            </button>
          </div>

          <select
            value={siteFilter}
            onChange={(e) => setSiteFilter(e.target.value)}
            className="w-full rounded-lg border px-2.5 py-1.5 text-xs"
            style={{ background: 'var(--input-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
          >
            <option value="">{zh ? '全部站点光缆' : 'All Sites'}</option>
            {sites.map((s) => (
              <option key={s.id} value={s.id}>
                {s.site_name || s.site_code}
              </option>
            ))}
          </select>

          {/* Collapsible Create Cable */}
          <details className="rounded-lg border p-2.5" style={{ borderColor: 'var(--card-border)' }}>
            <summary className="cursor-pointer select-none text-[11px] font-semibold text-cyan-600 dark:text-cyan-400">
              + {zh ? '新增光缆（自动生成 1..N 纤芯）' : 'New Fiber Cable (auto-generates cores)'}
            </summary>
            <form onSubmit={handleCreateCable} className="mt-2.5 grid grid-cols-2 gap-2 text-xs">
              <select
                value={cableSiteId}
                onChange={(e) => setCableSiteId(e.target.value)}
                className="col-span-2 rounded border px-2 py-1 text-xs"
                style={{ background: 'var(--input-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
              >
                {sites.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.site_name || s.site_code}
                  </option>
                ))}
              </select>
              <input
                value={cableCode}
                onChange={(e) => setCableCode(e.target.value)}
                placeholder={zh ? '编号 (CAB-01)' : 'Code'}
                className="rounded border px-2 py-1 text-xs"
                style={{ background: 'var(--input-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
              />
              <input
                value={cableName}
                onChange={(e) => setCableName(e.target.value)}
                placeholder={zh ? '名称 (主干光缆)' : 'Name'}
                className="rounded border px-2 py-1 text-xs"
                style={{ background: 'var(--input-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
              />
              <select
                value={fiberMode}
                onChange={(e) => setFiberMode(e.target.value)}
                className="rounded border px-2 py-1 text-xs"
                style={{ background: 'var(--input-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
              >
                {['OS2', 'OM3', 'OM4', 'OM5'].map((m) => (
                  <option key={m} value={m}>{m}</option>
                ))}
              </select>
              <input
                type="number"
                min={1}
                max={576}
                value={coreCount}
                onChange={(e) => setCoreCount(Number(e.target.value))}
                placeholder={zh ? '芯数' : 'Cores'}
                className="rounded border px-2 py-1 text-xs"
                style={{ background: 'var(--input-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
              />
              <input
                type="number"
                min={0}
                value={lengthM}
                onChange={(e) => setLengthM(Number(e.target.value))}
                placeholder={zh ? '长度(m)' : 'Length (m)'}
                className="rounded border px-2 py-1 text-xs"
                style={{ background: 'var(--input-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
              />
              <button
                type="submit"
                className="inline-flex items-center justify-center gap-1 rounded bg-cyan-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-cyan-500"
              >
                <Plus className="h-3.5 w-3.5" /> {zh ? '创建' : 'Create'}
              </button>
            </form>
          </details>

          {/* Cable list */}
          <div className="space-y-1.5">
            {cables.length === 0 ? (
              <div className="rounded-lg border border-dashed p-4 text-center text-xs" style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}>
                {zh ? '暂无光缆记录，可在上方展开“新增光缆”。' : 'No fiber cables yet.'}
              </div>
            ) : (
              cables.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => setSelectedCableId(c.id)}
                  className={`flex w-full items-center justify-between rounded-lg border px-2.5 py-2 text-left text-xs transition-all ${
                    c.id === selectedCableId
                      ? 'border-cyan-500 bg-cyan-500/10'
                      : 'border-transparent hover:border-slate-500/30 hover:bg-slate-500/5'
                  }`}
                >
                  <div className="min-w-0">
                    <div className="truncate font-semibold" style={{ color: 'var(--heading-text)' }}>
                      {c.name}
                    </div>
                    <div className="truncate text-[10px]" style={{ color: 'var(--muted-text)' }}>
                      {c.cable_code} · {siteNameById.get(c.site_id) || c.site_id}
                    </div>
                  </div>
                  <span className="shrink-0 rounded bg-slate-500/15 px-1.5 py-0.5 font-mono text-[10px]" style={{ color: 'var(--body-text)' }}>
                    {c.fiber_mode} · {c.core_count}C
                  </span>
                </button>
              ))
            )}
          </div>

          {/* Core Matrix */}
          {selectedCable && (
            <div className="border-t pt-3" style={{ borderColor: 'var(--card-border)' }}>
              <div className="mb-2 flex items-center justify-between text-[11px] font-semibold" style={{ color: 'var(--heading-text)' }}>
                <span>{selectedCable.name} · {zh ? `纤芯矩阵 (${cores.length} 芯)` : `Cores (${cores.length})`}</span>
                <span className="text-[10px] font-normal" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '绿:在用 灰:空闲' : 'Green:Used Gray:Free'}
                </span>
              </div>
              <div className="grid grid-cols-6 gap-1">
                {cores.map((core) => {
                  const tone =
                    core.status === 'in_use' || core.status === 'occupied'
                      ? 'border-emerald-500/50 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                      : core.status === 'fault'
                        ? 'border-rose-500/50 bg-rose-500/15 text-rose-700 dark:text-rose-300'
                        : core.status === 'reserved'
                          ? 'border-amber-500/50 bg-amber-500/15 text-amber-700 dark:text-amber-300'
                          : 'border-slate-300/60 dark:border-slate-700 bg-slate-500/5 text-slate-600 dark:text-slate-300';
                  return (
                    <div
                      key={core.id}
                      title={`#${core.core_no} · ${core.status}${core.core_color ? ` · ${core.core_color}` : ''}`}
                      className={`flex flex-col items-center rounded border px-1 py-1 font-mono text-[10px] ${tone}`}
                    >
                      <span className="font-bold">#{core.core_no}</span>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>

        {/* Right: Visual Bidirectional Optical Path Tracer + Quick Topology Builder */}
        <div className="flex min-h-0 flex-col gap-3 overflow-y-auto">
          <div
            className="flex flex-col gap-3 rounded-xl border p-4"
            style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)' }}
          >
            <div className="flex flex-wrap items-center justify-between gap-2 border-b pb-2.5" style={{ borderColor: 'var(--card-border)' }}>
              <div className="flex items-center gap-2">
                <Route className="h-4 w-4 text-cyan-500" />
                <div>
                  <div className="text-sm font-bold" style={{ color: 'var(--heading-text)' }}>
                    {zh ? '可视化正反向光路追踪' : 'Visual Bidirectional Optical Path Trace'}
                  </div>
                  <div className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                    {zh
                      ? '直接从已有端接点中搜索选择，自动绘制每一跳的设备光口、ODF 端子、光交接头与断点位置'
                      : 'Select any optical endpoint and trace forward or reverse hops with break-point diagnostics'}
                  </div>
                </div>
              </div>
              <span className="rounded-full bg-cyan-500/10 px-2.5 py-0.5 text-[11px] font-semibold text-cyan-600 dark:text-cyan-400">
                {endpoints.length} {zh ? '个端点' : 'Endpoints'} · {connections.length} {zh ? '条跳纤/熔接' : 'Links'}
              </span>
            </div>

            {/* Search & Pick Endpoint + Direction Toggle */}
            <div className="grid grid-cols-1 gap-2 md:grid-cols-[180px_minmax(0,1fr)_auto_auto]">
              <div className="flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5" style={{ background: 'var(--input-bg)', borderColor: 'var(--card-border)' }}>
                <Search className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                <input
                  value={endpointSearch}
                  onChange={(e) => setEndpointSearch(e.target.value)}
                  placeholder={zh ? '筛选端点名称…' : 'Filter endpoints…'}
                  className="w-full bg-transparent text-xs outline-none"
                  style={{ color: 'var(--body-text)' }}
                />
              </div>

              <select
                value={traceStartId}
                onChange={(e) => setTraceStartId(e.target.value)}
                className="rounded-lg border px-2.5 py-1.5 text-xs"
                style={{ background: 'var(--input-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
              >
                {filteredEndpoints.length === 0 ? (
                  <option value="">{zh ? '暂无可选物理端点，请先在下方登记' : 'No endpoints yet'}</option>
                ) : (
                  filteredEndpoints.map((ep) => {
                    const meta = ENDPOINT_KIND_LABELS[ep.endpoint_kind];
                    return (
                      <option key={ep.id} value={ep.id}>
                        [{meta ? (zh ? meta.zh : meta.en) : ep.endpoint_kind}] {ep.label}
                        {ep.odf_port_no ? ` · P${ep.odf_port_no}` : ''}
                      </option>
                    );
                  })
                )}
              </select>

              <div className="flex rounded-lg border p-0.5" style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' }}>
                {([
                  ['forward', zh ? '正向 (A→Z)' : 'Forward'],
                  ['reverse', zh ? '反向 (Z→A)' : 'Reverse'],
                ] as const).map(([dir, dirLabel]) => (
                  <button
                    key={dir}
                    type="button"
                    onClick={() => setTraceDirection(dir)}
                    className={`rounded-md px-2.5 py-1 text-xs font-semibold transition-all ${
                      traceDirection === dir ? 'bg-cyan-600 text-white shadow-sm' : ''
                    }`}
                    style={traceDirection !== dir ? { color: 'var(--muted-text)' } : {}}
                  >
                    {dirLabel}
                  </button>
                ))}
              </div>

              <button
                type="button"
                disabled={tracing || !traceStartId}
                onClick={() => void handleRunTrace()}
                className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-cyan-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
              >
                <Sparkles className="h-3.5 w-3.5" />
                {tracing ? (zh ? '追踪中…' : 'Tracing…') : (zh ? '执行光路追踪' : 'Run Trace')}
              </button>
            </div>

            {/* Visual Hop-by-Hop Diagram */}
            {traceResult ? (
              <div className="space-y-3 pt-1">
                {traceBanner && (
                  <div className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-xs font-semibold ${traceBanner.cls}`}>
                    <div className="flex items-center gap-2">
                      {traceResult.status === 'complete' ? (
                        <CheckCircle2 className="h-4 w-4 shrink-0" />
                      ) : (
                        <AlertTriangle className="h-4 w-4 shrink-0" />
                      )}
                      <span>{zh ? traceBanner.zh : traceBanner.en}</span>
                    </div>
                    <span className="font-mono text-[11px] font-normal">
                      {traceNodes.length} {zh ? '个节点' : 'nodes'} · {traceEdges.length} {zh ? '跳' : 'hops'}
                      {traceResult.evidence?.total_attenuation_db != null
                        ? ` · ${zh ? '总衰耗' : 'Loss'} ${traceResult.evidence.total_attenuation_db} dB`
                        : ''}
                      {traceResult.graph_revision != null ? ` · graph rev v${traceResult.graph_revision}` : ''}
                    </span>
                  </div>
                )}

                {/* Horizontal Visual Topology Flow */}
                <div
                  className="overflow-x-auto rounded-xl border p-4"
                  style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' }}
                >
                  <div className="flex min-w-max items-center gap-2">
                    {traceNodes.map((node, idx) => {
                      const kind = String(node.endpoint_kind || 'odf_port');
                      const meta = ENDPOINT_KIND_LABELS[kind] || ENDPOINT_KIND_LABELS.odf_port;
                      const label = String(node.label || node.id || `Node ${idx + 1}`);
                      const portNo = node.odf_port_no || node.enclosure_port_no;
                      const edge = traceEdges[idx];
                      const edgeType = edge ? String(edge.edge_type || edge.connection_type || 'patch') : '';
                      const edgeLabel = CONNECTION_TYPE_LABELS[edgeType];
                      const atten = edge?.attenuation_db;

                      return (
                        <React.Fragment key={String(node.id || idx)}>
                          <div
                            className="flex w-44 shrink-0 flex-col gap-1.5 rounded-xl border-2 bg-white dark:bg-slate-900 p-3 shadow-sm"
                            style={{ borderColor: idx === 0 ? '#06b6d4' : 'var(--card-border)' }}
                          >
                            <div className="flex items-center justify-between gap-1">
                              <span className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold ${meta.color}`}>
                                {zh ? meta.zh : meta.en}
                              </span>
                              <span className="font-mono text-[10px]" style={{ color: 'var(--muted-text)' }}>
                                #{idx + 1}
                              </span>
                            </div>
                            <div className="break-words text-xs font-bold leading-snug" style={{ color: 'var(--heading-text)' }}>
                              {label}
                            </div>
                            {portNo != null && (
                              <div className="font-mono text-[10px] text-cyan-600 dark:text-cyan-400">
                                {zh ? `端口 #${portNo}` : `Port #${portNo}`}
                              </div>
                            )}
                          </div>

                          {edge && (
                            <div className="flex shrink-0 flex-col items-center px-1 text-center">
                              <span className="rounded bg-cyan-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-cyan-600 dark:text-cyan-300">
                                {edgeLabel ? (zh ? edgeLabel.zh : edgeLabel.en) : edgeType}
                              </span>
                              <ArrowRight className="my-0.5 h-4 w-4 text-cyan-500" />
                              {atten != null && (
                                <span className="font-mono text-[9px]" style={{ color: 'var(--muted-text)' }}>
                                  -{String(atten)} dB
                                </span>
                              )}
                            </div>
                          )}
                        </React.Fragment>
                      );
                    })}

                    {/* Break point indicator when path ends prematurely */}
                    {traceResult.break_point && (
                      <>
                        <div className="flex shrink-0 flex-col items-center px-1 text-rose-500">
                          <Unlink className="h-4 w-4" />
                        </div>
                        <div className="flex w-44 shrink-0 flex-col gap-1 rounded-xl border-2 border-dashed border-rose-500/60 bg-rose-500/10 p-3">
                          <span className="text-[10px] font-bold text-rose-600 dark:text-rose-400">
                            {zh ? '断点 / 未成端' : 'Break Point'}
                          </span>
                          <span className="text-xs font-semibold text-rose-700 dark:text-rose-300">
                            {String(traceResult.break_point.reason || 'missing_termination')}
                          </span>
                          {traceResult.break_point.label && (
                            <span className="truncate text-[10px] text-rose-600/80 dark:text-rose-300/80">
                              {String(traceResult.break_point.label)}
                            </span>
                          )}
                        </div>
                      </>
                    )}
                  </div>
                </div>
              </div>
            ) : (
              <div
                className="flex flex-col items-center justify-center gap-1.5 rounded-xl border border-dashed py-8 text-center text-xs"
                style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
              >
                <Route className="h-6 w-6 text-cyan-500/70" />
                <span>
                  {zh
                    ? '选择任意物理端点并点击“执行光路追踪”，将在此以拓扑节点链展示完整正反向光路。'
                    : 'Choose an endpoint and click Run Trace to inspect the full optical path diagram.'}
                </span>
              </div>
            )}
          </div>

          {/* Collapsible Quick Topology Builder (no UUID copy-paste) */}
          <div
            className="rounded-xl border p-3.5"
            style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)' }}
          >
            <details open={endpoints.length < 2}>
              <summary className="cursor-pointer select-none text-xs font-bold" style={{ color: 'var(--heading-text)' }}>
                {zh
                  ? `物理端点登记与跳纤 / 熔接建模（当前 ${endpoints.length} 个端点 · ${connections.length} 条连接）`
                  : `Endpoint & Patch/Splice Builder (${endpoints.length} endpoints · ${connections.length} links)`}
              </summary>

              <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-2">
                <form onSubmit={handleCreateEndpoint} className="space-y-2 rounded-lg border p-3 text-xs" style={{ borderColor: 'var(--card-border)' }}>
                  <div className="font-semibold" style={{ color: 'var(--heading-text)' }}>
                    {zh ? '1. 登记物理光端点' : '1. Register Optical Endpoint'}
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <select
                      value={endpointKind}
                      onChange={(e) => setEndpointKind(e.target.value)}
                      className="rounded border px-2 py-1.5 text-xs"
                      style={{ background: 'var(--input-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                    >
                      <option value="odf_port">{zh ? 'ODF 端子' : 'ODF Port'}</option>
                      <option value="enclosure_port">{zh ? '光交/接头盒端子' : 'Enclosure Port'}</option>
                      <option value="interface_channel">{zh ? '设备光口' : 'Device Optical Port'}</option>
                    </select>
                    <input
                      value={endpointLabel}
                      onChange={(e) => setEndpointLabel(e.target.value)}
                      placeholder={zh ? '例如 CORE-SW-01:Eth1/1' : 'Endpoint label'}
                      className="rounded border px-2 py-1.5 text-xs"
                      style={{ background: 'var(--input-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                    />
                  </div>
                  <button type="submit" className="inline-flex items-center gap-1 rounded bg-indigo-600 px-3 py-1 text-xs font-semibold text-white hover:bg-indigo-500">
                    <Plus className="h-3.5 w-3.5" /> {zh ? '登记端点' : 'Add Endpoint'}
                  </button>
                </form>

                <form onSubmit={handleCreateConnection} className="space-y-2 rounded-lg border p-3 text-xs" style={{ borderColor: 'var(--card-border)' }}>
                  <div className="font-semibold" style={{ color: 'var(--heading-text)' }}>
                    {zh ? '2. 下拉建立跳纤 / 熔接连接' : '2. Connect Two Endpoints'}
                  </div>
                  <div className="grid grid-cols-[1fr_100px_1fr] gap-1.5">
                    <select
                      value={srcEndpointId}
                      onChange={(e) => setSrcEndpointId(e.target.value)}
                      className="rounded border px-2 py-1.5 text-xs"
                      style={{ background: 'var(--input-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                    >
                      <option value="">{zh ? '选择起点 A' : 'Source A'}</option>
                      {endpoints.map((ep) => (
                        <option key={ep.id} value={ep.id}>{ep.label}</option>
                      ))}
                    </select>
                    <select
                      value={connType}
                      onChange={(e) => setConnType(e.target.value)}
                      className="rounded border px-1.5 py-1.5 text-xs"
                      style={{ background: 'var(--input-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                    >
                      <option value="patch">{zh ? '跳纤' : 'Patch'}</option>
                      <option value="splice">{zh ? '熔接' : 'Splice'}</option>
                      <option value="pass_through">{zh ? '直通' : 'Pass-Through'}</option>
                      <option value="breakout">{zh ? '分支' : 'Breakout'}</option>
                    </select>
                    <select
                      value={dstEndpointId}
                      onChange={(e) => setDstEndpointId(e.target.value)}
                      className="rounded border px-2 py-1.5 text-xs"
                      style={{ background: 'var(--input-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                    >
                      <option value="">{zh ? '选择终点 Z' : 'Target Z'}</option>
                      {endpoints.map((ep) => (
                        <option key={ep.id} value={ep.id}>{ep.label}</option>
                      ))}
                    </select>
                  </div>
                  <button type="submit" className="inline-flex items-center gap-1 rounded bg-emerald-600 px-3 py-1 text-xs font-semibold text-white hover:bg-emerald-500">
                    <Link2 className="h-3.5 w-3.5" /> {zh ? '建立连接' : 'Connect'}
                  </button>
                </form>
              </div>

              {connections.length > 0 && (
                <div className="mt-3 max-h-36 space-y-1 overflow-y-auto border-t pt-2.5 text-xs" style={{ borderColor: 'var(--card-border)' }}>
                  {connections.slice(0, 20).map((conn) => {
                    const src = endpointById.get(conn.src_endpoint_id);
                    const dst = endpointById.get(conn.dst_endpoint_id);
                    const lbl = CONNECTION_TYPE_LABELS[conn.connection_type];
                    return (
                      <div key={conn.id} className="flex items-center justify-between gap-2 rounded border px-2.5 py-1" style={{ borderColor: 'var(--card-border)' }}>
                        <div className="flex min-w-0 items-center gap-1.5">
                          <span className="truncate font-medium" style={{ color: 'var(--heading-text)' }}>
                            {src?.label || conn.src_endpoint_id}
                          </span>
                          <span className="shrink-0 rounded bg-cyan-500/15 px-1.5 py-0.2 text-[10px] font-semibold text-cyan-600 dark:text-cyan-400">
                            {lbl ? (zh ? lbl.zh : lbl.en) : conn.connection_type}
                          </span>
                          <span className="truncate font-medium" style={{ color: 'var(--heading-text)' }}>
                            {dst?.label || conn.dst_endpoint_id}
                          </span>
                        </div>
                        <button
                          type="button"
                          onClick={() => {
                            setTraceStartId(conn.src_endpoint_id);
                            setTraceDirection('forward');
                          }}
                          className="shrink-0 text-[10px] font-semibold text-cyan-600 hover:underline dark:text-cyan-400"
                        >
                          {zh ? '设为追踪起点' : 'Trace from A'}
                        </button>
                      </div>
                    );
                  })}
                </div>
              )}
            </details>
          </div>
        </div>
      </div>
    </div>
  );
};

export default OpticalPathTracePanel;
