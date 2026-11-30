import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowRight,
  Cable,
  Link2,
  Plus,
  RefreshCw,
  Route,
  Sparkles,
} from 'lucide-react';
import { apiRequest } from '../../../api/http';

export interface FiberSiteOption {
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

interface FiberTraceResult {
  status: 'complete' | 'incomplete' | 'ambiguous' | 'loop_detected';
  direction?: 'forward' | 'reverse';
  graph_revision?: number;
  nodes?: Array<Record<string, unknown>>;
  edges?: Array<Record<string, unknown>>;
  break_point?: Record<string, unknown> | null;
}

export interface FiberResourcePanelProps {
  sites: FiberSiteOption[];
  zh?: boolean;
}

function unwrap<T>(payload: unknown): T {
  if (payload && typeof payload === 'object' && 'data' in payload) {
    return (payload as { data: T }).data;
  }
  return payload as T;
}

export const FiberResourcePanel: React.FC<FiberResourcePanelProps> = ({ sites, zh = true }) => {
  const [cables, setCables] = useState<FiberCableItem[]>([]);
  const [selectedCableId, setSelectedCableId] = useState<string>('');
  const [cores, setCores] = useState<FiberCoreItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  // Create cable state
  const [cableSiteId, setCableSiteId] = useState<string>(sites[0]?.id || '');
  const [cableCode, setCableCode] = useState('');
  const [cableName, setCableName] = useState('');
  const [fiberMode, setFiberMode] = useState('OS2');
  const [coreCount, setCoreCount] = useState(12);
  const [lengthM, setLengthM] = useState(120);

  // Endpoint & connection forms
  const [endpointLabel, setEndpointLabel] = useState('');
  const [endpointKind, setEndpointKind] = useState('odf_port');
  const [createdEndpointId, setCreatedEndpointId] = useState('');
  const [connType, setConnType] = useState('patch');
  const [srcEndpointId, setSrcEndpointId] = useState('');
  const [dstEndpointId, setDstEndpointId] = useState('');

  // Bidirectional trace state
  const [traceStartId, setTraceStartId] = useState('');
  const [traceDirection, setTraceDirection] = useState<'forward' | 'reverse'>('forward');
  const [traceResult, setTraceResult] = useState<FiberTraceResult | null>(null);
  const [tracing, setTracing] = useState(false);

  useEffect(() => {
    if (!cableSiteId && sites[0]?.id) {
      setCableSiteId(sites[0].id);
    }
  }, [cableSiteId, sites]);

  const loadCables = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const resp = await apiRequest<unknown>('/api/fiber/cables');
      const items = unwrap<FiberCableItem[]>(resp) || [];
      setCables(items);
      if (items.length > 0 && !items.some((c) => c.id === selectedCableId)) {
        setSelectedCableId(items[0].id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [selectedCableId]);

  useEffect(() => {
    void loadCables();
  }, [loadCables]);

  useEffect(() => {
    if (!selectedCableId) {
      setCores([]);
      return;
    }
    let cancelled = false;
    apiRequest<unknown>(`/api/fiber/cables/${encodeURIComponent(selectedCableId)}/cores`)
      .then((resp) => {
        if (cancelled) return;
        const payload = unwrap<{ cores?: FiberCoreItem[] } | FiberCoreItem[]>(resp);
        const list = Array.isArray(payload) ? payload : payload?.cores || [];
        setCores(list);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [selectedCableId]);

  const handleCreateCable = async () => {
    if (!cableSiteId || !cableName.trim()) {
      setError(zh ? '请选择站点并填写光缆名称' : 'Select a site and enter cable name');
      return;
    }
    setError('');
    setNotice('');
    try {
      const resp = await apiRequest<unknown>('/api/fiber/cables', {
        method: 'POST',
        body: JSON.stringify({
          site_id: cableSiteId,
          cable_code: cableCode.trim() || undefined,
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
      await loadCables();
      setSelectedCableId(created.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleCreateEndpoint = async () => {
    if (!cableSiteId || !endpointLabel.trim()) {
      setError(zh ? '请选择站点并填写端点名称' : 'Select site and enter endpoint label');
      return;
    }
    setError('');
    setNotice('');
    try {
      const resp = await apiRequest<unknown>('/api/fiber/endpoints', {
        method: 'POST',
        body: JSON.stringify({
          site_id: cableSiteId,
          endpoint_kind: endpointKind,
          label: endpointLabel.trim(),
        }),
      });
      const created = unwrap<{ id: string; label: string }>(resp);
      setCreatedEndpointId(created.id);
      if (!srcEndpointId) setSrcEndpointId(created.id);
      else if (!dstEndpointId) setDstEndpointId(created.id);
      if (!traceStartId) setTraceStartId(created.id);
      setEndpointLabel('');
      setNotice(zh ? `已登记端点 ${created.label} (${created.id})` : `Created endpoint ${created.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleConnect = async () => {
    if (!srcEndpointId.trim() || !dstEndpointId.trim()) {
      setError(zh ? '请填写源端与宿端端点 ID' : 'Enter source and destination endpoint IDs');
      return;
    }
    setError('');
    setNotice('');
    try {
      await apiRequest<unknown>('/api/fiber/connections', {
        method: 'POST',
        body: JSON.stringify({
          connection_type: connType,
          src_endpoint_id: srcEndpointId.trim(),
          dst_endpoint_id: dstEndpointId.trim(),
        }),
      });
      setNotice(zh ? '物理光纤连接已登记' : 'Fiber connection created');
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleTrace = async () => {
    if (!traceStartId.trim()) {
      setError(zh ? '请输入追踪起点端点 ID' : 'Enter start endpoint ID');
      return;
    }
    setTracing(true);
    setError('');
    try {
      const resp = await apiRequest<unknown>(
        `/api/fiber/trace?start_endpoint_id=${encodeURIComponent(traceStartId.trim())}&direction=${encodeURIComponent(traceDirection)}`,
      );
      setTraceResult(unwrap<FiberTraceResult>(resp));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setTracing(false);
    }
  };

  return (
    <div className="flex flex-1 flex-col gap-4 overflow-auto p-4">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b pb-3" style={{ borderColor: 'var(--card-border)' }}>
        <div className="flex items-center gap-2">
          <Cable className="h-4 w-4 text-cyan-500" />
          <h3 className="text-sm font-bold" style={{ color: 'var(--heading-text)' }}>
            {zh ? '机房内与园区光纤资源管理 · 正反向光路追踪' : 'Fiber Resources & Bidirectional Optical Trace'}
          </h3>
        </div>
        <button
          type="button"
          onClick={() => void loadCables()}
          className="inline-flex items-center gap-1 rounded-md border px-2.5 py-1 text-xs font-medium"
          style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
          {zh ? '刷新台账' : 'Refresh'}
        </button>
      </div>

      {error && (
        <div className="flex items-center gap-2 rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-xs text-red-500">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}
      {notice && (
        <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-600 dark:text-emerald-400">
          {notice}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        {/* Column 1: Cable inventory + create */}
        <div className="space-y-3 rounded-xl border p-3.5" style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)' }}>
          <div className="text-xs font-bold" style={{ color: 'var(--heading-text)' }}>
            {zh ? '1. 光缆与纤芯台账' : '1. Fiber Cables & Cores'}
          </div>
          <div className="grid grid-cols-2 gap-2 text-xs">
            <select
              aria-label={zh ? '光缆所属站点' : 'Cable Site'}
              value={cableSiteId}
              onChange={(e) => setCableSiteId(e.target.value)}
              className="rounded border px-2 py-1"
              style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)', color: 'var(--body-text)' }}
            >
              {sites.map((s) => (
                <option key={s.id} value={s.id}>{s.site_code} · {s.site_name}</option>
              ))}
            </select>
            <select
              aria-label={zh ? '光纤规格' : 'Fiber Mode'}
              value={fiberMode}
              onChange={(e) => setFiberMode(e.target.value)}
              className="rounded border px-2 py-1"
              style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)', color: 'var(--body-text)' }}
            >
              {['OS2', 'OM3', 'OM4', 'OM5'].map((m) => (
                <option key={m} value={m}>{m}</option>
              ))}
            </select>
            <input
              type="text"
              value={cableCode}
              onChange={(e) => setCableCode(e.target.value)}
              placeholder={zh ? '光缆编码(如 FO-001)' : 'Cable code'}
              className="rounded border px-2 py-1"
              style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)', color: 'var(--body-text)' }}
            />
            <input
              type="text"
              value={cableName}
              onChange={(e) => setCableName(e.target.value)}
              placeholder={zh ? '光缆名称*' : 'Cable name*'}
              className="rounded border px-2 py-1"
              style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)', color: 'var(--body-text)' }}
            />
            <input
              type="number"
              min={1}
              value={coreCount}
              onChange={(e) => setCoreCount(Number(e.target.value) || 1)}
              placeholder={zh ? '芯数' : 'Cores'}
              className="rounded border px-2 py-1"
              style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)', color: 'var(--body-text)' }}
            />
            <button
              type="button"
              onClick={() => void handleCreateCable()}
              className="inline-flex items-center justify-center gap-1 rounded bg-cyan-600 px-2 py-1 font-medium text-white hover:bg-cyan-700"
            >
              <Plus className="h-3.5 w-3.5" />
              {zh ? '新增光缆' : 'Add Cable'}
            </button>
          </div>

          <div className="max-h-56 space-y-1 overflow-auto">
            {cables.length === 0 ? (
              <p className="py-4 text-center text-xs" style={{ color: 'var(--muted-text)' }}>
                {zh ? '暂无登记光缆' : 'No cables yet'}
              </p>
            ) : cables.map((c) => (
              <button
                key={c.id}
                type="button"
                onClick={() => setSelectedCableId(c.id)}
                className={`flex w-full items-center justify-between rounded-lg border px-2.5 py-1.5 text-left text-xs ${
                  c.id === selectedCableId ? 'border-cyan-500 bg-cyan-500/10' : ''
                }`}
                style={{ borderColor: c.id === selectedCableId ? undefined : 'var(--card-border)' }}
              >
                <span className="truncate font-semibold">{c.name} ({c.cable_code})</span>
                <span className="shrink-0 font-mono text-[10px]" style={{ color: 'var(--muted-text)' }}>
                  {c.fiber_mode} · {c.core_count}C
                </span>
              </button>
            ))}
          </div>

          {cores.length > 0 && (
            <div className="border-t pt-2 text-[11px]" style={{ borderColor: 'var(--card-border)' }}>
              <div className="mb-1 font-semibold" style={{ color: 'var(--muted-text)' }}>
                {zh ? `纤芯列表 (${cores.length} 芯)` : `Cores (${cores.length})`}
              </div>
              <div className="flex flex-wrap gap-1 max-h-24 overflow-auto">
                {cores.map((core) => (
                  <span
                    key={core.id}
                    className="rounded border px-1.5 py-0.5 font-mono text-[10px]"
                    style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                    title={`${core.tube_color || ''}/${core.core_color || ''} · ${core.status}`}
                  >
                    #{core.core_no} {core.status}
                  </span>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* Column 2: Endpoints & Connections */}
        <div className="space-y-3 rounded-xl border p-3.5" style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)' }}>
          <div className="text-xs font-bold" style={{ color: 'var(--heading-text)' }}>
            {zh ? '2. 端点登记与跳接/熔接建立' : '2. Endpoints & Connections'}
          </div>
          <div className="grid grid-cols-2 gap-2 text-xs">
            <select
              aria-label={zh ? '端点类型' : 'Endpoint Kind'}
              value={endpointKind}
              onChange={(e) => setEndpointKind(e.target.value)}
              className="rounded border px-2 py-1"
              style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)', color: 'var(--body-text)' }}
            >
              <option value="odf_port">{zh ? 'ODF 端口' : 'ODF Port'}</option>
              <option value="interface_channel">{zh ? '设备光口通道' : 'Interface Channel'}</option>
              <option value="enclosure_port">{zh ? '接续/熔接盒端口' : 'Enclosure Port'}</option>
            </select>
            <input
              type="text"
              value={endpointLabel}
              onChange={(e) => setEndpointLabel(e.target.value)}
              placeholder={zh ? '端点名称(如 ODF-A:01)' : 'Endpoint label'}
              className="rounded border px-2 py-1"
              style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)', color: 'var(--body-text)' }}
            />
          </div>
          <button
            type="button"
            onClick={() => void handleCreateEndpoint()}
            className="inline-flex w-full items-center justify-center gap-1 rounded border px-2 py-1.5 text-xs font-medium hover:bg-cyan-500/10"
            style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
          >
            <Sparkles className="h-3.5 w-3.5 text-cyan-500" />
            {zh ? '创建物理端点' : 'Create Endpoint'}
          </button>
          {createdEndpointId && (
            <div className="rounded bg-slate-900 px-2 py-1 font-mono text-[10px] text-cyan-300">
              last_endpoint_id: {createdEndpointId}
            </div>
          )}

          <div className="space-y-2 border-t pt-2 text-xs" style={{ borderColor: 'var(--card-border)' }}>
            <select
              aria-label={zh ? '连接类型' : 'Connection Type'}
              value={connType}
              onChange={(e) => setConnType(e.target.value)}
              className="w-full rounded border px-2 py-1"
              style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)', color: 'var(--body-text)' }}
            >
              <option value="patch">{zh ? '跳纤 (patch)' : 'Patch'}</option>
              <option value="splice">{zh ? '熔接 (splice)' : 'Splice'}</option>
              <option value="pass_through">{zh ? '前后穿通 (pass_through)' : 'Pass-through'}</option>
            </select>
            <input
              type="text"
              value={srcEndpointId}
              onChange={(e) => setSrcEndpointId(e.target.value)}
              placeholder={zh ? '源端点 ID' : 'Source endpoint ID'}
              className="w-full rounded border px-2 py-1 font-mono"
              style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)', color: 'var(--body-text)' }}
            />
            <input
              type="text"
              value={dstEndpointId}
              onChange={(e) => setDstEndpointId(e.target.value)}
              placeholder={zh ? '宿端点 ID' : 'Destination endpoint ID'}
              className="w-full rounded border px-2 py-1 font-mono"
              style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)', color: 'var(--body-text)' }}
            />
            <button
              type="button"
              onClick={() => void handleConnect()}
              className="inline-flex w-full items-center justify-center gap-1 rounded bg-indigo-600 px-2 py-1.5 font-medium text-white hover:bg-indigo-700"
            >
              <Link2 className="h-3.5 w-3.5" />
              {zh ? '建立物理连接' : 'Create Connection'}
            </button>
          </div>
        </div>

        {/* Column 3: Bidirectional Trace */}
        <div className="space-y-3 rounded-xl border p-3.5" style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)' }}>
          <div className="text-xs font-bold" style={{ color: 'var(--heading-text)' }}>
            {zh ? '3. 有界正反向光路追踪' : '3. Bounded Optical Trace'}
          </div>
          <input
            type="text"
            value={traceStartId}
            onChange={(e) => setTraceStartId(e.target.value)}
            placeholder={zh ? '起点端点 ID' : 'Start endpoint ID'}
            className="w-full rounded border px-2 py-1.5 font-mono text-xs"
            style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)', color: 'var(--body-text)' }}
          />
          <div className="flex items-center gap-2 text-xs">
            <select
              aria-label={zh ? '追踪方向' : 'Trace direction'}
              value={traceDirection}
              onChange={(e) => setTraceDirection(e.target.value as 'forward' | 'reverse')}
              className="rounded border px-2 py-1.5"
              style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)', color: 'var(--body-text)' }}
            >
              <option value="forward">{zh ? '正向追踪' : 'Forward'}</option>
              <option value="reverse">{zh ? '反向追踪' : 'Reverse'}</option>
            </select>
            <button
              type="button"
              disabled={tracing}
              onClick={() => void handleTrace()}
              className="inline-flex flex-1 items-center justify-center gap-1 rounded bg-cyan-600 px-3 py-1.5 font-medium text-white hover:bg-cyan-700 disabled:opacity-50"
            >
              <Route className="h-3.5 w-3.5" />
              {tracing ? (zh ? '追踪中…' : 'Tracing…') : (zh ? '执行光路追踪' : 'Run Trace')}
            </button>
          </div>

          {traceResult && (
            <div className="space-y-2 rounded-lg border p-2.5 text-xs" style={{ borderColor: 'var(--card-border)' }}>
              <div className="flex items-center justify-between">
                <span className="font-semibold">
                  {zh ? '路径状态' : 'Status'}:{' '}
                  <span className={traceResult.status === 'complete' ? 'text-emerald-500' : 'text-amber-500'}>
                    {traceResult.status}
                  </span>
                </span>
                {traceResult.graph_revision != null && (
                  <span className="font-mono text-[10px]" style={{ color: 'var(--muted-text)' }}>
                    rev v{traceResult.graph_revision}
                  </span>
                )}
              </div>
              <div className="max-h-48 space-y-1 overflow-auto font-mono text-[11px]">
                {(traceResult.edges || []).map((edge, idx) => (
                  <div key={idx} className="flex items-center gap-1.5 rounded bg-slate-900/5 dark:bg-slate-900/60 px-2 py-1">
                    <span className="text-cyan-500">#{idx + 1}</span>
                    <span className="truncate">{String(edge.from_label || edge.src_endpoint_id || '')}</span>
                    <ArrowRight className="h-3 w-3 shrink-0 text-slate-400" />
                    <span className="truncate">{String(edge.to_label || edge.dst_endpoint_id || '')}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

export default FiberResourcePanel;
