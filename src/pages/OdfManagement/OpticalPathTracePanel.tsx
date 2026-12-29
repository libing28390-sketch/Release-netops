import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, ArrowRight, Cable, CheckCircle2, ChevronDown, ChevronLeft, ChevronRight, Link2, Plus, RefreshCw, Route, Search, Sparkles, Unlink, X } from 'lucide-react';
import { apiRequest } from '../../api/http';
import { ODF_STYLES } from './odfUtils';

export interface OpticalSiteOption { id: string; site_code: string; site_name: string }
interface FiberCableItem { id: string; site_id: string; cable_code: string; name: string; fiber_mode: string; core_count: number; length_m?: number; status: string }
interface FiberCoreItem { id: string; core_no: number; tube_color?: string; core_color?: string; status: string }
interface FiberEndpointItem { id: string; site_id: string; endpoint_kind: string; label: string; odf_port_no?: number | null; enclosure_port_no?: number | null; status?: string }
interface FiberConnectionItem { id: string; site_id: string; src_endpoint_id: string; dst_endpoint_id: string; src_label?: string | null; dst_label?: string | null; connection_type: string; attenuation_db?: number | null }
interface FiberTraceResult {
  status: 'complete' | 'incomplete' | 'ambiguous' | 'loop_detected';
  direction?: 'forward' | 'reverse';
  graph_revision?: number;
  nodes?: Array<Record<string, unknown>>;
  edges?: Array<Record<string, unknown>>;
  break_point?: Record<string, unknown> | null;
  evidence?: { hop_count?: number; total_attenuation_db?: number | null } | null;
}
export interface OpticalPathTracePanelProps { sites: OpticalSiteOption[]; zh?: boolean }

const CABLE_PAGE_SIZE = 20;
const CORE_PAGE_SIZE = 48;
const CONN_PAGE_SIZE = 20;
const ENDPOINT_PICKER_LIMIT = 30;

interface PagedResult<T> { items: T[]; total: number }
const unwrapPage = <T,>(payload: unknown): PagedResult<T> => {
  if (payload && typeof payload === 'object' && 'data' in payload) {
    const record = payload as { data?: T[]; total?: number };
    const items = Array.isArray(record.data) ? record.data : [];
    return { items, total: typeof record.total === 'number' ? record.total : items.length };
  }
  const items = Array.isArray(payload) ? (payload as T[]) : [];
  return { items, total: items.length };
};
const unwrap = <T,>(payload: unknown): T => (payload && typeof payload === 'object' && 'data' in payload ? (payload as { data: T }).data : payload) as T;

const ENDPOINT_KIND_LABELS: Record<string, { zh: string; en: string; color: string }> = {
  odf_port: { zh: 'ODF 端子', en: 'ODF Port', color: 'border-cyan-500/40 bg-cyan-500/10 text-cyan-600 dark:text-cyan-300' },
  interface_channel: { zh: '设备光口', en: 'Device Optical Port', color: 'border-indigo-500/40 bg-indigo-500/10 text-indigo-600 dark:text-indigo-300' },
  enclosure_port: { zh: '光交/接头盒', en: 'Enclosure Port', color: 'border-amber-500/40 bg-amber-500/10 text-amber-600 dark:text-amber-300' },
  core_end: { zh: '光缆纤芯', en: 'Cable Core', color: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-600 dark:text-emerald-300' },
  cable_core: { zh: '光缆纤芯', en: 'Cable Core', color: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-600 dark:text-emerald-300' },
};

const CONNECTION_TYPE_LABELS: Record<string, [string, string]> = {
  patch: ['跳纤', 'Patch'],
  splice: ['熔接', 'Splice'],
  pass_through: ['直通', 'Pass-Through'],
  breakout: ['分支', 'Breakout'],
  core: ['光缆纤芯', 'Fiber Core'],
  termination: ['成端', 'Term'],
  direct: ['直连', 'Direct'],
};

const TRACE_STATUS_BANNER: Record<string, { zh: string; en: string; cls: string }> = {
  complete: { zh: '端到端光路完整闭合', en: 'End-to-end optical path complete', cls: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300' },
  incomplete: { zh: '光路存在断点 / 缺少下游端接', en: 'Optical path incomplete / missing downstream termination', cls: 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300' },
  ambiguous: { zh: '检测到多条分支光路', en: 'Multiple optical branches detected', cls: 'border-cyan-500/40 bg-cyan-500/10 text-cyan-700 dark:text-cyan-300' },
  loop_detected: { zh: '警告：光路存在环路', en: 'Warning: optical loop detected', cls: 'border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300' },
};

const CORE_TONE: Record<string, string> = {
  in_use: 'border-emerald-500/50 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300',
  occupied: 'border-emerald-500/50 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300',
  fault: 'border-rose-500/50 bg-rose-500/15 text-rose-700 dark:text-rose-300',
  reserved: 'border-amber-500/50 bg-amber-500/15 text-amber-700 dark:text-amber-300',
};
const DEFAULT_CORE_TONE = 'border-slate-300/60 dark:border-slate-700 bg-slate-500/5 text-slate-600 dark:text-slate-300';

const formatEndpointOption = (ep: FiberEndpointItem, zh: boolean): string => {
  const meta = ENDPOINT_KIND_LABELS[ep.endpoint_kind];
  const kindLabel = meta ? (zh ? meta.zh : meta.en) : ep.endpoint_kind;
  return `[${kindLabel}] ${ep.label}${ep.odf_port_no ? ` · P${ep.odf_port_no}` : ''}`;
};

interface CompactPagerProps {
  offset: number;
  pageSize: number;
  total: number;
  onChange: (nextOffset: number) => void;
  zh: boolean;
}
const CompactPager: React.FC<CompactPagerProps> = ({ offset, pageSize, total, onChange, zh }) => {
  if (total <= pageSize) return null;
  const start = offset + 1;
  const end = Math.min(total, offset + pageSize);
  const canPrev = offset > 0;
  const canNext = offset + pageSize < total;
  return (
    <div className="flex items-center justify-between gap-2 pt-1.5 text-[10px]" style={ODF_STYLES.muted}>
      <span className="font-mono tabular-nums">{start}–{end} / {total}</span>
      <div className="flex items-center gap-1">
        <button type="button" disabled={!canPrev} onClick={() => onChange(Math.max(0, offset - pageSize))} aria-label={zh ? '上一页' : 'Previous page'} className="rounded border p-0.5 hover:bg-slate-500/10 disabled:opacity-40" style={ODF_STYLES.borderedBody}>
          <ChevronLeft className="h-3 w-3" />
        </button>
        <button type="button" disabled={!canNext} onClick={() => onChange(offset + pageSize)} aria-label={zh ? '下一页' : 'Next page'} className="rounded border p-0.5 hover:bg-slate-500/10 disabled:opacity-40" style={ODF_STYLES.borderedBody}>
          <ChevronRight className="h-3 w-3" />
        </button>
      </div>
    </div>
  );
};

interface RemoteEndpointPickerProps {
  value: string;
  selectedLabel: string;
  siteFilter: string;
  refreshKey: number;
  seedItems: FiberEndpointItem[];
  placeholder: string;
  ariaLabel: string;
  onSelect: (ep: FiberEndpointItem | null) => void;
  zh: boolean;
}
const RemoteEndpointPicker: React.FC<RemoteEndpointPickerProps> = ({
  value, selectedLabel, siteFilter, refreshKey, seedItems, placeholder, ariaLabel, onSelect, zh,
}) => {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState(selectedLabel);
  const [options, setOptions] = useState<FiberEndpointItem[]>(seedItems);
  const [totalMatches, setTotalMatches] = useState(seedItems.length);
  const [loading, setLoading] = useState(false);
  const boxRef = useRef<HTMLDivElement>(null);
  const reqIdRef = useRef(0);
  useEffect(() => { if (!open) setQuery(selectedLabel); }, [open, selectedLabel]);
  useEffect(() => { if (!open) { setOptions(seedItems); setTotalMatches(seedItems.length); } }, [open, seedItems]);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('mousedown', onDown); document.removeEventListener('keydown', onKey); };
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const trimmed = query.trim();
    const effectiveQ = trimmed === selectedLabel ? '' : trimmed;
    const reqId = ++reqIdRef.current;
    const timer = window.setTimeout(async () => {
      setLoading(true);
      try {
        const params = new URLSearchParams({ limit: String(ENDPOINT_PICKER_LIMIT), offset: '0' });
        if (siteFilter) params.set('site_id', siteFilter);
        if (effectiveQ) params.set('keyword', effectiveQ);
        const page = unwrapPage<FiberEndpointItem>(await apiRequest<unknown>(`/api/fiber/endpoints?${params.toString()}`));
        if (reqId !== reqIdRef.current) return;
        setOptions(page.items);
        setTotalMatches(page.total);
      } catch {
        if (reqId === reqIdRef.current) { setOptions([]); setTotalMatches(0); }
      } finally {
        if (reqId === reqIdRef.current) setLoading(false);
      }
    }, 200);
    return () => window.clearTimeout(timer);
  }, [open, query, selectedLabel, siteFilter, refreshKey]);
  return (
    <div ref={boxRef} className="relative min-w-0">
      <div className="flex items-center gap-1 rounded-lg border px-2 py-1.5" style={{ background: 'var(--input-bg)', borderColor: open ? '#06b6d4' : 'var(--card-border)' }}>
        <Search className="h-3.5 w-3.5 shrink-0 text-slate-400" />
        <input
          value={query}
          onFocus={() => setOpen(true)}
          onChange={e => { setQuery(e.target.value); if (!open) setOpen(true); }}
          placeholder={placeholder}
          aria-label={ariaLabel}
          className="min-w-0 flex-1 bg-transparent text-xs outline-none"
          style={ODF_STYLES.body}
        />
        {value && (
          <button type="button" onClick={() => { onSelect(null); setQuery(''); }} aria-label={zh ? '清空选择' : 'Clear'} className="rounded p-0.5 text-slate-400 hover:bg-slate-500/15">
            <X className="h-3 w-3" />
          </button>
        )}
        <button type="button" onClick={() => setOpen(o => !o)} aria-label={zh ? '展开端点列表' : 'Toggle endpoint list'} className="rounded p-0.5 text-slate-400 hover:text-slate-600">
          <ChevronDown className={`h-3 w-3 transition-transform ${open ? 'rotate-180' : ''}`} />
        </button>
      </div>
      {open && (
        <div role="listbox" aria-label={ariaLabel} className="absolute left-0 right-0 z-40 mt-1 max-h-60 overflow-y-auto rounded-xl border p-1 shadow-2xl" style={ODF_STYLES.card}>
          {loading ? (
            <div className="flex items-center justify-center gap-1.5 py-4 text-[11px]" style={ODF_STYLES.muted}>
              <RefreshCw className="h-3 w-3 animate-spin text-cyan-500" />{zh ? '检索端点…' : 'Searching…'}
            </div>
          ) : options.length === 0 ? (
            <div className="px-2.5 py-3 text-center text-[11px]" style={ODF_STYLES.muted}>
              {zh ? '无匹配物理端点' : 'No matching endpoints'}
            </div>
          ) : (
            <>
              {options.map(ep => {
                const meta = ENDPOINT_KIND_LABELS[ep.endpoint_kind];
                const isSelected = ep.id === value;
                return (
                  <button
                    key={ep.id}
                    type="button"
                    role="option"
                    aria-selected={isSelected}
                    onClick={() => { onSelect(ep); setQuery(formatEndpointOption(ep, zh)); setOpen(false); }}
                    className={`flex w-full items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-left text-xs transition-colors ${isSelected ? 'bg-cyan-500/15' : 'hover:bg-slate-500/10'}`}
                  >
                    <span className="flex min-w-0 items-center gap-1.5">
                      <span className={`shrink-0 rounded border px-1 py-0.2 text-[9px] font-semibold ${meta?.color || ''}`}>
                        {meta ? (zh ? meta.zh : meta.en) : ep.endpoint_kind}
                      </span>
                      <span className="truncate font-medium" style={ODF_STYLES.heading}>{ep.label}</span>
                    </span>
                    {ep.odf_port_no != null && <span className="shrink-0 font-mono text-[10px]" style={ODF_STYLES.muted}>P{ep.odf_port_no}</span>}
                  </button>
                );
              })}
              {totalMatches > options.length && (
                <div className="border-t px-2 py-1 text-center text-[10px]" style={ODF_STYLES.borderedMuted}>
                  {zh ? `仅展示前 ${options.length} / 共 ${totalMatches} 个，请输入关键词筛选` : `Showing ${options.length} of ${totalMatches}; type to filter`}
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
};

export const OpticalPathTracePanel: React.FC<OpticalPathTracePanelProps> = ({ sites, zh = true }) => {
  const [siteFilter, setSiteFilter] = useState('');
  const [refreshKey, setRefreshKey] = useState(0);
  const [cables, setCables] = useState<FiberCableItem[]>([]);
  const [cablesTotal, setCablesTotal] = useState(0);
  const [cableSearch, setCableSearch] = useState('');
  const [cableKeyword, setCableKeyword] = useState('');
  const [cableOffset, setCableOffset] = useState(0);
  const [selectedCableId, setSelectedCableId] = useState('');
  const [selectedCableInfo, setSelectedCableInfo] = useState<FiberCableItem | null>(null);
  const [cores, setCores] = useState<FiberCoreItem[]>([]);
  const [coreOffset, setCoreOffset] = useState(0);
  const [endpointSeed, setEndpointSeed] = useState<FiberEndpointItem[]>([]);
  const [endpointsTotal, setEndpointsTotal] = useState(0);
  const [connections, setConnections] = useState<FiberConnectionItem[]>([]);
  const [connectionsTotal, setConnectionsTotal] = useState(0);
  const [connSearch, setConnSearch] = useState('');
  const [connKeyword, setConnKeyword] = useState('');
  const [connOffset, setConnOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [cableSiteId, setCableSiteId] = useState(sites[0]?.id || '');
  const [cableCode, setCableCode] = useState('');
  const [cableName, setCableName] = useState('');
  const [fiberMode, setFiberMode] = useState('OS2');
  const [coreCount, setCoreCount] = useState(12);
  const [lengthM, setLengthM] = useState(120);
  const [endpointLabel, setEndpointLabel] = useState('');
  const [endpointKind, setEndpointKind] = useState('odf_port');
  const [connType, setConnType] = useState('patch');
  const [srcEndpointId, setSrcEndpointId] = useState('');
  const [srcEndpointLabel, setSrcEndpointLabel] = useState('');
  const [dstEndpointId, setDstEndpointId] = useState('');
  const [dstEndpointLabel, setDstEndpointLabel] = useState('');
  const [traceStartId, setTraceStartId] = useState('');
  const [traceStartLabel, setTraceStartLabel] = useState('');
  const [traceDirection, setTraceDirection] = useState<'forward' | 'reverse'>('forward');
  const [traceResult, setTraceResult] = useState<FiberTraceResult | null>(null);
  const [tracing, setTracing] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const cablesReqRef = useRef(0);
  const endpointsReqRef = useRef(0);
  const connsReqRef = useRef(0);
  const traceReqIdRef = useRef(0);
  useEffect(() => { if (!cableSiteId && sites[0]?.id) setCableSiteId(sites[0].id); }, [cableSiteId, sites]);
  useEffect(() => { setTraceResult(null); }, [siteFilter, traceStartId, traceDirection]);
  useEffect(() => {
    const t = window.setTimeout(() => { setCableKeyword(cableSearch.trim()); setCableOffset(0); }, 250);
    return () => window.clearTimeout(t);
  }, [cableSearch]);
  useEffect(() => {
    const t = window.setTimeout(() => { setConnKeyword(connSearch.trim()); setConnOffset(0); }, 250);
    return () => window.clearTimeout(t);
  }, [connSearch]);
  useEffect(() => { setCableOffset(0); setConnOffset(0); setCoreOffset(0); }, [siteFilter]);
  const siteNameById = React.useMemo(() => new Map(sites.map(s => [s.id, s.site_name || s.site_code])), [sites]);
  const loadWorkspaceData = useCallback(() => { setRefreshKey(k => k + 1); }, []);
  useEffect(() => {
    const reqId = ++cablesReqRef.current;
    setLoading(true);
    setError('');
    const params = new URLSearchParams({ limit: String(CABLE_PAGE_SIZE), offset: String(cableOffset) });
    if (siteFilter) params.set('site_id', siteFilter);
    if (cableKeyword) params.set('keyword', cableKeyword);
    apiRequest<unknown>(`/api/fiber/cables?${params.toString()}`)
      .then(resp => {
        if (reqId !== cablesReqRef.current) return;
        const page = unwrapPage<FiberCableItem>(resp);
        setCables(page.items);
        setCablesTotal(page.total);
        setSelectedCableId(prev => {
          if (prev && page.items.some(c => c.id === prev)) {
            const found = page.items.find(c => c.id === prev) || null;
            if (found) setSelectedCableInfo(found);
            return prev;
          }
          if (!prev && page.items[0]) {
            setSelectedCableInfo(page.items[0]);
            return page.items[0].id;
          }
          return prev;
        });
      })
      .catch(err => { if (reqId === cablesReqRef.current) setError(err instanceof Error ? err.message : String(err)); })
      .finally(() => { if (reqId === cablesReqRef.current) setLoading(false); });
  }, [siteFilter, cableKeyword, cableOffset, refreshKey]);
  useEffect(() => {
    const reqId = ++endpointsReqRef.current;
    const params = new URLSearchParams({ limit: String(ENDPOINT_PICKER_LIMIT), offset: '0' });
    if (siteFilter) params.set('site_id', siteFilter);
    apiRequest<unknown>(`/api/fiber/endpoints?${params.toString()}`)
      .then(resp => {
        if (reqId !== endpointsReqRef.current) return;
        const page = unwrapPage<FiberEndpointItem>(resp);
        setEndpointSeed(page.items);
        setEndpointsTotal(page.total);
        if (!traceStartId && page.items[0]) {
          setTraceStartId(page.items[0].id);
          setTraceStartLabel(formatEndpointOption(page.items[0], zh));
        }
        if (!srcEndpointId && page.items[0]) {
          setSrcEndpointId(page.items[0].id);
          setSrcEndpointLabel(formatEndpointOption(page.items[0], zh));
        }
        if (!dstEndpointId && page.items[1]) {
          setDstEndpointId(page.items[1].id);
          setDstEndpointLabel(formatEndpointOption(page.items[1], zh));
        }
      })
      .catch(err => { if (reqId === endpointsReqRef.current) setError(err instanceof Error ? err.message : String(err)); });
  }, [siteFilter, refreshKey, zh]);
  useEffect(() => {
    const reqId = ++connsReqRef.current;
    const params = new URLSearchParams({ limit: String(CONN_PAGE_SIZE), offset: String(connOffset) });
    if (siteFilter) params.set('site_id', siteFilter);
    if (connKeyword) params.set('keyword', connKeyword);
    apiRequest<unknown>(`/api/fiber/connections?${params.toString()}`)
      .then(resp => {
        if (reqId !== connsReqRef.current) return;
        const page = unwrapPage<FiberConnectionItem>(resp);
        setConnections(page.items);
        setConnectionsTotal(page.total);
      })
      .catch(err => { if (reqId === connsReqRef.current) setError(err instanceof Error ? err.message : String(err)); });
  }, [siteFilter, connKeyword, connOffset, refreshKey]);
  useEffect(() => {
    setCoreOffset(0);
    if (!selectedCableId) { setCores([]); return; }
    let cancelled = false;
    apiRequest<unknown>(`/api/fiber/cables/${encodeURIComponent(selectedCableId)}/cores`)
      .then(resp => { if (!cancelled) setCores(unwrap<FiberCoreItem[]>(resp) || []); })
      .catch(err => { if (!cancelled) { setCores([]); setError(err instanceof Error ? err.message : String(err)); } });
    return () => { cancelled = true; };
  }, [selectedCableId]);
  const postFiber = async <T,>(url: string, body: Record<string, unknown>, onSuccess: (created: T) => void) => {
    if (submitting) return;
    setSubmitting(true);
    setError('');
    setNotice('');
    try {
      const created = unwrap<T>(await apiRequest<unknown>(url, { method: 'POST', body: JSON.stringify(body) }));
      loadWorkspaceData();
      onSuccess(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };
  const targetSite = siteFilter || cableSiteId || sites[0]?.id || '';
  const handleCreateCable = (e: React.FormEvent) => {
    e.preventDefault();
    if (!targetSite || !cableCode.trim() || !cableName.trim()) {
      setError(zh ? '请填写站点、光缆编号与名称' : 'Site, cable code, and cable name are required');
      return;
    }
    void postFiber<FiberCableItem>('/api/fiber/cables', {
      site_id: targetSite, cable_code: cableCode.trim(), name: cableName.trim(),
      fiber_mode: fiberMode, core_count: Math.max(1, Number(coreCount) || 12), length_m: Math.max(0, Number(lengthM) || 0),
    }, created => {
      setCableCode('');
      setCableName('');
      setNotice(zh ? `已创建光缆 ${created.name}` : `Created cable ${created.name}`);
      setSelectedCableId(created.id);
      setSelectedCableInfo(created);
    });
  };
  const handleCreateEndpoint = (e: React.FormEvent) => {
    e.preventDefault();
    if (!targetSite || !endpointLabel.trim()) {
      setError(zh ? '请填写站点与端点名称' : 'Site and endpoint label are required');
      return;
    }
    void postFiber<FiberEndpointItem>('/api/fiber/endpoints', {site_id: targetSite, endpoint_kind: endpointKind, label: endpointLabel.trim(),}, created => {
      setEndpointLabel('');
      setNotice(zh ? `已登记物理端点：${created.label}` : `Created endpoint ${created.label}`);
      setTraceStartId(created.id);
      setTraceStartLabel(formatEndpointOption(created, zh));
    });
  };
  const handleCreateConnection = (e: React.FormEvent) => {
    e.preventDefault();
    if (!targetSite || !srcEndpointId || !dstEndpointId || srcEndpointId === dstEndpointId) {
      setError(zh ? '请选择两个不同的源、宿物理端点' : 'Select two distinct source and target endpoints');
      return;
    }
    void postFiber('/api/fiber/connections', {
      site_id: targetSite, src_endpoint_id: srcEndpointId, dst_endpoint_id: dstEndpointId, connection_type: connType,
    }, () => setNotice(zh ? '物理光纤连接已登记，可直接点击上方“执行光路追踪”' : 'Connection created. Run trace above.'));
  };
  const handleRunTrace = async () => {
    if (!traceStartId) { setError(zh ? '请先选择一个起点物理端点' : 'Select a start endpoint first'); return; }
    const reqId = ++traceReqIdRef.current;
    setTracing(true);
    setError('');
    try {
      const resp = await apiRequest<unknown>(
        `/api/fiber/trace?start_endpoint_id=${encodeURIComponent(traceStartId)}&direction=${encodeURIComponent(traceDirection)}`,
      );
      if (reqId !== traceReqIdRef.current) return;
      setTraceResult(unwrap<FiberTraceResult>(resp));
    } catch (err) {
      if (reqId !== traceReqIdRef.current) return;
      setError(err instanceof Error ? err.message : String(err));
      setTraceResult(null);
    } finally {
      if (reqId === traceReqIdRef.current) setTracing(false);
    }
  };
  const selectedCable = cables.find(c => c.id === selectedCableId) || selectedCableInfo;
  const pagedCores = cores.slice(coreOffset, coreOffset + CORE_PAGE_SIZE);
  const traceBanner = traceResult ? TRACE_STATUS_BANNER[traceResult.status] : null;
  const traceNodes = traceResult?.nodes || [];
  const traceEdges = traceResult?.edges || [];
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-hidden">
      {(error || notice) && (
        <div className="flex shrink-0 flex-col gap-1.5">
          {error && (
            <div className="flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs text-rose-600 dark:text-rose-300">
              <AlertTriangle className="h-4 w-4 shrink-0" /><span>{error}</span>
            </div>
          )}
          {notice && (
            <div className="flex items-center gap-2 rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-1.5 text-xs text-emerald-700 dark:text-emerald-300">
              <CheckCircle2 className="h-4 w-4 shrink-0" /><span>{notice}</span>
            </div>
          )}
        </div>
      )}
      <div className="grid min-h-0 flex-1 grid-cols-1 gap-3 lg:grid-cols-[340px_minmax(0,1fr)]">
        <div className="flex min-h-0 flex-col gap-3 overflow-y-auto rounded-xl border p-3.5" style={ODF_STYLES.card}>
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Cable className="h-4 w-4 text-cyan-500" />
              <span className="text-xs font-bold" style={ODF_STYLES.heading}> {zh ? '光缆台账与纤芯状态' : 'Fiber Cables & Core Matrix'} </span>
            </div>
            <button
              type="button"
              onClick={() => void loadWorkspaceData()}
              className="rounded-lg border px-2 py-1 text-[11px]"
              style={ODF_STYLES.borderedBody}
              title={zh ? '刷新数据' : 'Reload'}
            >
              <RefreshCw className={`h-3 w-3 ${loading ? 'animate-spin' : ''}`} />
            </button>
          </div>
          <select
            value={siteFilter}
            onChange={e => {
              setSiteFilter(e.target.value);
              setSelectedCableId('');
              setSelectedCableInfo(null);
              setTraceStartId('');
              setTraceStartLabel('');
              setSrcEndpointId('');
              setSrcEndpointLabel('');
              setDstEndpointId('');
              setDstEndpointLabel('');
            }}
            className="w-full rounded-lg border px-2.5 py-1.5 text-xs"
            style={ODF_STYLES.input}
          >
            <option value="">{zh ? '全部站点光缆' : 'All Sites'}</option>
            {sites.map(s => <option key={s.id} value={s.id}>{s.site_name || s.site_code}</option>)}
          </select>
          <details className="rounded-lg border p-2.5" style={ODF_STYLES.border}>
            <summary className="cursor-pointer select-none text-[11px] font-semibold text-cyan-600 dark:text-cyan-400">
              + {zh ? '新增光缆（自动生成 1..N 纤芯）' : 'New Fiber Cable (auto-generates cores)'}
            </summary>
            <form onSubmit={handleCreateCable} className="mt-2.5 grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
              <select value={cableSiteId} onChange={e => setCableSiteId(e.target.value)} className="rounded border px-2 py-1 text-xs sm:col-span-2" style={ODF_STYLES.input}>
                {sites.map(s => <option key={s.id} value={s.id}>{s.site_name || s.site_code}</option>)}
              </select>
              <input value={cableCode} onChange={e => setCableCode(e.target.value)} placeholder={zh ? '编号 (CAB-01)' : 'Code'} className="rounded border px-2 py-1 text-xs" style={ODF_STYLES.input} />
              <input value={cableName} onChange={e => setCableName(e.target.value)} placeholder={zh ? '名称 (主干光缆)' : 'Name'} className="rounded border px-2 py-1 text-xs" style={ODF_STYLES.input} />
              <select value={fiberMode} onChange={e => setFiberMode(e.target.value)} className="rounded border px-2 py-1 text-xs" style={ODF_STYLES.input}>
                {['OS2', 'OM3', 'OM4', 'OM5'].map(m => <option key={m} value={m}>{m}</option>)}
              </select>
              <input type="number" min={1} max={576} value={coreCount} onChange={e => setCoreCount(Number(e.target.value))} placeholder={zh ? '芯数' : 'Cores'} className="rounded border px-2 py-1 text-xs" style={ODF_STYLES.input} />
              <input type="number" min={0} value={lengthM} onChange={e => setLengthM(Number(e.target.value))} placeholder={zh ? '长度(m)' : 'Length (m)'} className="rounded border px-2 py-1 text-xs" style={ODF_STYLES.input} />
              <button type="submit" className="inline-flex items-center justify-center gap-1 rounded bg-cyan-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-cyan-500">
                <Plus className="h-3.5 w-3.5" /> {zh ? '创建' : 'Create'}
              </button>
            </form>
          </details>
          <div className="flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5" style={ODF_STYLES.inputShell}>
            <Search className="h-3.5 w-3.5 shrink-0 text-slate-400" />
            <input
              value={cableSearch}
              onChange={e => setCableSearch(e.target.value)}
              placeholder={zh ? '搜索光缆名称 / 编号…' : 'Search cable name / code…'}
              aria-label={zh ? '搜索光缆' : 'Search fiber cables'}
              className="min-w-0 flex-1 bg-transparent text-xs outline-none"
              style={ODF_STYLES.body}
            />
            {cableSearch && (
              <button type="button" onClick={() => setCableSearch('')} aria-label={zh ? '清空光缆搜索' : 'Clear cable search'} className="rounded p-0.5 text-slate-400 hover:text-slate-600">
                <X className="h-3 w-3" />
              </button>
            )}
          </div>
          <div className="space-y-1.5">
            {cables.length === 0 ? (
              <div className="rounded-lg border border-dashed p-4 text-center text-xs" style={ODF_STYLES.borderedMuted}>
                {cableKeyword ? (zh ? '没有匹配的光缆记录' : 'No matching cables') : (zh ? '暂无光缆记录，可在上方展开“新增光缆”。' : 'No fiber cables yet.')}
              </div>
            ) : (
              cables.map(c => (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => { setSelectedCableId(c.id); setSelectedCableInfo(c); }}
                  className={`flex w-full items-center justify-between rounded-lg border px-2.5 py-2 text-left text-xs transition-all ${
                    c.id === selectedCableId ? 'border-cyan-500 bg-cyan-500/10' : 'border-transparent hover:border-slate-500/30 hover:bg-slate-500/5'
                  }`}
                >
                  <div className="min-w-0">
                    <div className="truncate font-semibold" style={ODF_STYLES.heading}>{c.name}</div>
                    <div className="truncate text-[10px]" style={ODF_STYLES.muted}> {c.cable_code} · {siteNameById.get(c.site_id) || c.site_id} </div>
                  </div>
                  <span className="shrink-0 rounded bg-slate-500/15 px-1.5 py-0.5 font-mono text-[10px]" style={ODF_STYLES.body}> {c.fiber_mode} · {c.core_count}C </span>
                </button>
              ))
            )}
            <CompactPager offset={cableOffset} pageSize={CABLE_PAGE_SIZE} total={cablesTotal} onChange={setCableOffset} zh={zh} />
          </div>
          {selectedCable && (
            <div className="border-t pt-3" style={ODF_STYLES.border}>
              <div className="mb-2 flex items-center justify-between text-[11px] font-semibold" style={ODF_STYLES.heading}>
                <span className="truncate">{selectedCable.name} · {zh ? `纤芯矩阵 (${cores.length} 芯)` : `Cores (${cores.length})`}</span>
                <span className="shrink-0 text-[10px] font-normal" style={ODF_STYLES.muted}>{zh ? '绿:在用 灰:空闲' : 'Green:Used Gray:Free'}</span>
              </div>
              <div className="grid grid-cols-3 gap-1 sm:grid-cols-6">
                {pagedCores.map(core => (
                  <div
                    key={core.id}
                    title={`#${core.core_no} · ${core.status}${core.core_color ? ` · ${core.core_color}` : ''}`}
                    className={`flex flex-col items-center rounded border px-1 py-1 font-mono text-[10px] ${CORE_TONE[core.status] || DEFAULT_CORE_TONE}`}
                  >
                    <span className="font-bold">#{core.core_no}</span>
                  </div>
                ))}
              </div>
              <CompactPager offset={coreOffset} pageSize={CORE_PAGE_SIZE} total={cores.length} onChange={setCoreOffset} zh={zh} />
            </div>
          )}
        </div>
        <div className="flex min-h-0 flex-col gap-3 overflow-y-auto">
          <div className="flex flex-col gap-3 rounded-xl border p-4" style={ODF_STYLES.card}>
            <div className="flex flex-wrap items-center justify-between gap-2 border-b pb-2.5" style={ODF_STYLES.border}>
              <div className="flex items-center gap-2">
                <Route className="h-4 w-4 text-cyan-500" />
                <div>
                  <div className="text-sm font-bold" style={ODF_STYLES.heading}> {zh ? '可视化正反向光路追踪' : 'Visual Bidirectional Optical Path Trace'} </div>
                  <div className="text-[11px]" style={ODF_STYLES.muted}>
                    {zh
                      ? '直接从已有端接点中搜索选择，自动绘制每一跳的设备光口、ODF 端子、光交接头与断点位置'
                      : 'Select any optical endpoint and trace forward or reverse hops with break-point diagnostics'}
                  </div>
                </div>
              </div>
              <span className="rounded-full bg-cyan-500/10 px-2.5 py-0.5 text-[11px] font-semibold text-cyan-600 dark:text-cyan-400">
                {endpointsTotal} {zh ? '个端点' : 'Endpoints'} · {connectionsTotal} {zh ? '条跳纤/熔接' : 'Links'}
              </span>
            </div>
            <div className="grid grid-cols-1 gap-2 md:grid-cols-[minmax(0,1fr)_auto_auto]">
              <RemoteEndpointPicker
                value={traceStartId}
                selectedLabel={traceStartLabel}
                siteFilter={siteFilter}
                refreshKey={refreshKey}
                seedItems={endpointSeed}
                placeholder={zh ? '搜索并选择起点物理端点…' : 'Search start endpoint…'}
                ariaLabel={zh ? '追踪起点物理端点' : 'Trace start endpoint'}
                onSelect={ep => { setTraceStartId(ep?.id || ''); setTraceStartLabel(ep ? formatEndpointOption(ep, zh) : ''); }}
                zh={zh}
              />
              <div className="flex rounded-lg border p-0.5" style={ODF_STYLES.hover}>
                {([['forward', zh ? '正向 (A→Z)' : 'Forward'], ['reverse', zh ? '反向 (Z→A)' : 'Reverse']] as const).map(([dir, dirLabel]) => (
                  <button
                    key={dir}
                    type="button"
                    onClick={() => setTraceDirection(dir)}
                    className={`rounded-md px-2.5 py-1 text-xs font-semibold transition-all ${traceDirection === dir ? 'bg-cyan-600 text-white shadow-sm' : ''}`}
                    style={traceDirection !== dir ? ODF_STYLES.muted : undefined}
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
            {traceResult ? (
              <div className="space-y-3 pt-1">
                {traceBanner && (
                  <div className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-xs font-semibold ${traceBanner.cls}`}>
                    <div className="flex items-center gap-2">
                      {traceResult.status === 'complete' ? <CheckCircle2 className="h-4 w-4 shrink-0" /> : <AlertTriangle className="h-4 w-4 shrink-0" />}
                      <span>{zh ? traceBanner.zh : traceBanner.en}</span>
                    </div>
                    <span className="font-mono text-[11px] font-normal">
                      {traceNodes.length} {zh ? '个节点' : 'nodes'} · {traceEdges.length} {zh ? '跳' : 'hops'}
                      {traceResult.evidence?.total_attenuation_db != null ? ` · ${zh ? '总衰耗' : 'Loss'} ${traceResult.evidence.total_attenuation_db} dB` : ''}
                      {traceResult.graph_revision != null ? ` · graph rev v${traceResult.graph_revision}` : ''}
                    </span>
                  </div>
                )}
                <div className="overflow-x-auto rounded-xl border p-4" style={ODF_STYLES.hover}>
                  <div className="flex min-w-max items-center gap-2">
                    {traceNodes.map((node, idx) => {
                      const meta = ENDPOINT_KIND_LABELS[String(node.endpoint_kind || 'odf_port')] || ENDPOINT_KIND_LABELS.odf_port;
                      const portNo = node.odf_port_no || node.enclosure_port_no;
                      const edge = traceEdges[idx];
                      const edgeType = edge ? String(edge.edge_type || edge.connection_type || 'patch') : '';
                      const edgeLabel = CONNECTION_TYPE_LABELS[edgeType];
                      return (
                        <React.Fragment key={String(node.id || idx)}>
                          <div className="flex w-44 shrink-0 flex-col gap-1.5 rounded-xl border-2 bg-white p-3 shadow-sm dark:bg-slate-900" style={{ borderColor: idx === 0 ? '#06b6d4' : 'var(--card-border)' }}>
                            <div className="flex items-center justify-between gap-1">
                              <span className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold ${meta.color}`}>
                                {zh ? meta.zh : meta.en}
                              </span>
                              <span className="font-mono text-[10px]" style={ODF_STYLES.muted}>#{idx + 1}</span>
                            </div>
                            <div className="break-words text-xs font-bold leading-snug" style={ODF_STYLES.heading}>
                              {String(node.label || node.id || `Node ${idx + 1}`)}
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
                                {edgeLabel ? edgeLabel[zh ? 0 : 1] : edgeType}
                              </span>
                              <ArrowRight className="my-0.5 h-4 w-4 text-cyan-500" />
                              {edge.attenuation_db != null && (
                                <span className="font-mono text-[9px]" style={ODF_STYLES.muted}>-{String(edge.attenuation_db)} dB</span>
                              )}
                            </div>
                          )}
                        </React.Fragment>
                      );
                    })}
                    {traceResult.break_point && (
                      <>
                        <div className="flex shrink-0 flex-col items-center px-1 text-rose-500"><Unlink className="h-4 w-4" /></div>
                        <div className="flex w-44 shrink-0 flex-col gap-1 rounded-xl border-2 border-dashed border-rose-500/60 bg-rose-500/10 p-3">
                          <span className="text-[10px] font-bold text-rose-600 dark:text-rose-400">{zh ? '断点 / 未成端' : 'Break Point'}</span>
                          <span className="text-xs font-semibold text-rose-700 dark:text-rose-300">{String(traceResult.break_point.reason || 'missing_termination')}</span>
                          {traceResult.break_point.label && (
                            <span className="truncate text-[10px] text-rose-600/80 dark:text-rose-300/80">{String(traceResult.break_point.label)}</span>
                          )}
                        </div>
                      </>
                    )}
                  </div>
                </div>
              </div>
            ) : (
              <div className="flex flex-col items-center justify-center gap-1.5 rounded-xl border border-dashed py-8 text-center text-xs" style={ODF_STYLES.borderedMuted}>
                <Route className="h-6 w-6 text-cyan-500/70" />
                <span> {zh ? '选择任意物理端点并点击“执行光路追踪”，将在此以拓扑节点链展示完整正反向光路。' : 'Choose an endpoint and click Run Trace to inspect the full optical path diagram.'} </span>
              </div>
            )}
          </div>
          <div className="rounded-xl border p-3.5" style={ODF_STYLES.card}>
            <details open={endpointsTotal < 2}>
              <summary className="cursor-pointer select-none text-xs font-bold" style={ODF_STYLES.heading}>
                {zh
                  ? `物理端点登记与跳纤 / 熔接建模（当前 ${endpointsTotal} 个端点 · ${connectionsTotal} 条连接）`
                  : `Endpoint & Patch/Splice Builder (${endpointsTotal} endpoints · ${connectionsTotal} links)`}
              </summary>
              <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-2">
                <form onSubmit={handleCreateEndpoint} className="space-y-2 rounded-lg border p-3 text-xs" style={ODF_STYLES.border}>
                  <div className="font-semibold" style={ODF_STYLES.heading}>{zh ? '1. 登记物理光端点' : '1. Register Optical Endpoint'}</div>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <select value={endpointKind} onChange={e => setEndpointKind(e.target.value)} className="rounded border px-2 py-1.5 text-xs" style={ODF_STYLES.input}>
                      <option value="odf_port">{zh ? 'ODF 端子' : 'ODF Port'}</option>
                      <option value="enclosure_port">{zh ? '光交/接头盒端子' : 'Enclosure Port'}</option>
                      <option value="interface_channel">{zh ? '设备光口' : 'Device Optical Port'}</option>
                    </select>
                    <input value={endpointLabel} onChange={e => setEndpointLabel(e.target.value)} placeholder={zh ? '例如 CORE-SW-01:Eth1/1' : 'Endpoint label'} className="rounded border px-2 py-1.5 text-xs" style={ODF_STYLES.input} />
                  </div>
                  <button type="submit" className="inline-flex items-center gap-1 rounded bg-indigo-600 px-3 py-1 text-xs font-semibold text-white hover:bg-indigo-500">
                    <Plus className="h-3.5 w-3.5" /> {zh ? '登记端点' : 'Add Endpoint'}
                  </button>
                </form>
                <form onSubmit={handleCreateConnection} className="space-y-2 rounded-lg border p-3 text-xs" style={ODF_STYLES.border}>
                  <div className="font-semibold" style={ODF_STYLES.heading}>{zh ? '2. 搜索建立跳纤 / 熔接连接' : '2. Connect Two Endpoints'}</div>
                  <div className="grid grid-cols-1 gap-1.5 xl:grid-cols-[minmax(0,1fr)_92px_minmax(0,1fr)]">
                    <RemoteEndpointPicker
                      value={srcEndpointId}
                      selectedLabel={srcEndpointLabel}
                      siteFilter={siteFilter}
                      refreshKey={refreshKey}
                      seedItems={endpointSeed}
                      placeholder={zh ? '搜索起点 A…' : 'Search A…'}
                      ariaLabel={zh ? '选择起点 A' : 'Source A'}
                      onSelect={ep => { setSrcEndpointId(ep?.id || ''); setSrcEndpointLabel(ep ? formatEndpointOption(ep, zh) : ''); }}
                      zh={zh}
                    />
                    <select value={connType} onChange={e => setConnType(e.target.value)} className="rounded-lg border px-1.5 py-1.5 text-xs" style={ODF_STYLES.input}>
                      {(['patch', 'splice', 'pass_through', 'breakout'] as const).map(k => ( <option key={k} value={k}>{CONNECTION_TYPE_LABELS[k][zh ? 0 : 1]}</option> ))}
                    </select>
                    <RemoteEndpointPicker
                      value={dstEndpointId}
                      selectedLabel={dstEndpointLabel}
                      siteFilter={siteFilter}
                      refreshKey={refreshKey}
                      seedItems={endpointSeed}
                      placeholder={zh ? '搜索终点 Z…' : 'Search Z…'}
                      ariaLabel={zh ? '选择终点 Z' : 'Target Z'}
                      onSelect={ep => { setDstEndpointId(ep?.id || ''); setDstEndpointLabel(ep ? formatEndpointOption(ep, zh) : ''); }}
                      zh={zh}
                    />
                  </div>
                  <button type="submit" className="inline-flex items-center gap-1 rounded bg-emerald-600 px-3 py-1 text-xs font-semibold text-white hover:bg-emerald-500">
                    <Link2 className="h-3.5 w-3.5" /> {zh ? '建立连接' : 'Connect'}
                  </button>
                </form>
              </div>
              {(connectionsTotal > 0 || connKeyword) && (
                <div className="mt-3 space-y-2 border-t pt-2.5 text-xs" style={ODF_STYLES.border}>
                  <div className="flex items-center gap-1.5 rounded-lg border px-2.5 py-1" style={ODF_STYLES.inputShell}>
                    <Search className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                    <input
                      value={connSearch}
                      onChange={e => setConnSearch(e.target.value)}
                      placeholder={zh ? '搜索连接两端端点或类型…' : 'Search connection endpoints or type…'}
                      aria-label={zh ? '搜索跳纤连接' : 'Search fiber connections'}
                      className="min-w-0 flex-1 bg-transparent text-xs outline-none"
                      style={ODF_STYLES.body}
                    />
                    {connSearch && (
                      <button type="button" onClick={() => setConnSearch('')} aria-label={zh ? '清空连接搜索' : 'Clear connection search'} className="rounded p-0.5 text-slate-400 hover:text-slate-600">
                        <X className="h-3 w-3" />
                      </button>
                    )}
                  </div>
                  <div className="max-h-56 space-y-1 overflow-y-auto">
                    {connections.length === 0 ? (
                      <div className="py-3 text-center text-[11px]" style={ODF_STYLES.muted}>{zh ? '无匹配连接记录' : 'No matching connections'}</div>
                    ) : connections.map(conn => {
                      const lbl = CONNECTION_TYPE_LABELS[conn.connection_type];
                      const srcText = conn.src_label || conn.src_endpoint_id;
                      const dstText = conn.dst_label || conn.dst_endpoint_id;
                      return (
                        <div key={conn.id} className="flex items-center justify-between gap-2 rounded border px-2.5 py-1" style={ODF_STYLES.border}>
                          <div className="flex min-w-0 items-center gap-1.5">
                            <span className="truncate font-medium" style={ODF_STYLES.heading}>{srcText}</span>
                            <span className="shrink-0 rounded bg-cyan-500/15 px-1.5 py-0.2 text-[10px] font-semibold text-cyan-600 dark:text-cyan-400">
                              {lbl ? lbl[zh ? 0 : 1] : conn.connection_type}
                            </span>
                            <span className="truncate font-medium" style={ODF_STYLES.heading}>{dstText}</span>
                          </div>
                          <button
                            type="button"
                            onClick={() => { setTraceStartId(conn.src_endpoint_id); setTraceStartLabel(srcText); setTraceDirection('forward'); }}
                            className="shrink-0 whitespace-nowrap text-[10px] font-semibold text-cyan-600 hover:underline dark:text-cyan-400"
                          >
                            {zh ? '设为追踪起点' : 'Trace from A'}
                          </button>
                        </div>
                      );
                    })}
                  </div>
                  <CompactPager offset={connOffset} pageSize={CONN_PAGE_SIZE} total={connectionsTotal} onChange={setConnOffset} zh={zh} />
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

