import { DataTable } from '../components/DataTable';
import React, { useState, useEffect, useMemo, useCallback, useRef } from 'react';
import { useLocation } from 'react-router-dom';
import {
  FileSpreadsheet, Download, Activity, Server, Globe, CheckCircle2, AlertCircle, AlertTriangle,
  ChevronDown, ChevronUp, BarChart2, Layers, RefreshCw, Search, Filter, SlidersHorizontal,
  RotateCcw, ArrowUpDown, ArrowUp, ArrowDown, Plus, Pencil, Trash2,
} from 'lucide-react';
import PageHero from '../components/PageHero';
import Pagination from '../components/Pagination';
import { OutboundProbeModal, type OutboundProbeRecord } from '../components/monitoring/OutboundProbeModal';
import { buildMonitoringReportExportData, formatPps, toNullableNumber } from './monitoringReportExport';

interface MonitoringReportsPageProps { language: 'zh' | 'en'; }
type ReportTab = 'interfaces' | 'devices' | 'outbound';
interface ReportFilterState {
  keyword: string; vendor: string; site: string; role: string; status: string;
  minUtil: string; hasErrors: boolean; highLoadOnly: boolean; isp: string;
}

const INITIAL_FILTERS: ReportFilterState = {
  keyword: '', vendor: 'all', site: 'all', role: 'all', status: 'all',
  minUtil: '', hasErrors: false, highLoadOnly: false, isp: 'all',
};
const NA = '—';
const SELECT_CLS = 'rounded-2xl border border-slate-200 dark:border-zinc-700 bg-slate-50/50 dark:bg-zinc-800/50 px-3 py-2 text-xs text-slate-700 dark:text-zinc-200 focus:border-cyan-500 focus:outline-hidden cursor-pointer';
const ADV_SELECT_CLS = 'w-full rounded-xl border border-slate-200 dark:border-zinc-700 bg-slate-50/50 dark:bg-zinc-800/50 px-3 py-1.5 text-xs text-slate-700 dark:text-zinc-200 focus:border-cyan-500 focus:outline-hidden cursor-pointer';

const authHeaders = (): Record<string, string> => {
  const token = localStorage.getItem('netops_token') || localStorage.getItem('sessionToken') || '';
  return token ? { Authorization: `Bearer ${token}` } : {};
};
const fmtMetric = (v: unknown, suffix = '', dec = 1) => { const n = toNullableNumber(v); return n === null ? NA : `${n.toFixed(dec)}${suffix}`; };
const fmtTime = (v: unknown, language: 'zh' | 'en') => {
  if (typeof v !== 'string' || !v) return NA;
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? v : d.toLocaleString(language === 'zh' ? 'zh-CN' : 'en-US');
};
const normQ = (v: unknown, fb = 'UNKNOWN') => String(v || fb).trim().toUpperCase() || fb;
const isCurrentQ = (q: string) => q === 'CURRENT' || q === 'GOOD';
const qClass = (q: string) => {
  if (isCurrentQ(q)) return 'border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-300';
  if (['PARTIAL', 'PARTIAL_DATA', 'STALE'].includes(q)) return 'border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-300';
  if (q === 'NOT_APPLICABLE') return 'border-slate-200 bg-slate-50 text-slate-500 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-400';
  if (['NO_DATA', 'ERROR', 'AMBIGUOUS', 'FAILED'].includes(q)) return 'border-rose-200 bg-rose-50 text-rose-700 dark:border-rose-800 dark:bg-rose-950/50 dark:text-rose-300';
  return 'border-slate-200 bg-slate-50 text-slate-600 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-300';
};
const Q_LABELS: Record<string, [string, string]> = {
  CURRENT: ['当前有效', 'Current'], GOOD: ['当前有效', 'Current'], NOT_APPLICABLE: ['不适用', 'Not applicable'],
  PARTIAL: ['部分数据', 'Partial'], PARTIAL_DATA: ['部分数据', 'Partial'], STALE: ['样本过期', 'Stale'],
  NO_DATA: ['无样本', 'No data'], AMBIGUOUS: ['数据冲突', 'Conflicting data'], ERROR: ['查询错误', 'Error'],
  FAILED: ['探测失败', 'Probe failed'], DISABLED: ['已禁用', 'Disabled'], UNKNOWN: ['未知', 'Unknown'],
};
const qLabel = (q: string, language: 'zh' | 'en') => Q_LABELS[q]?.[language === 'zh' ? 0 : 1] || q;

const KPI_TONES = {
  slate: 'border-slate-200/90 dark:border-zinc-800/90 bg-white dark:bg-zinc-900',
  emerald: 'border-emerald-500/20 bg-emerald-50/40 dark:bg-emerald-950/20',
  amber: 'border-amber-500/20 bg-amber-50/40 dark:bg-amber-950/20',
  rose: 'border-rose-500/20 bg-rose-50/40 dark:bg-rose-950/20',
  violet: 'border-violet-500/20 bg-violet-50/40 dark:bg-violet-950/20',
  cyan: 'border-cyan-500/20 bg-cyan-50/40 dark:bg-cyan-950/20',
  blue: 'border-blue-500/20 bg-blue-50/40 dark:bg-blue-950/20',
} as const;
const KPI_TITLE_CLS = {
  slate: 'text-slate-500 dark:text-zinc-400', emerald: 'text-emerald-700 dark:text-emerald-400',
  amber: 'text-amber-700 dark:text-amber-400', rose: 'text-rose-700 dark:text-rose-400',
  violet: 'text-violet-700 dark:text-violet-400', cyan: 'text-cyan-700 dark:text-cyan-400', blue: 'text-blue-700 dark:text-blue-400',
} as const;
const KPI_VAL_CLS = {
  slate: 'text-slate-900 dark:text-zinc-100', emerald: 'text-emerald-600 dark:text-emerald-400',
  amber: 'text-amber-600 dark:text-amber-400', rose: 'text-rose-600 dark:text-rose-400',
  violet: 'text-violet-600 dark:text-violet-400', cyan: 'text-cyan-600 dark:text-cyan-400', blue: 'text-blue-600 dark:text-blue-400',
} as const;
const KPI_SUB_CLS = {
  slate: 'text-slate-400', emerald: 'text-emerald-600/70', amber: 'text-amber-600/70',
  rose: 'text-rose-600/70', violet: 'text-violet-600/70', cyan: 'text-cyan-600/70', blue: 'text-blue-600/70',
} as const;

type KpiDef = { tone: keyof typeof KPI_TONES; title: string; value: React.ReactNode; sub: React.ReactNode; extra?: React.ReactNode; cls?: string };

const KpiCard: React.FC<KpiDef> = ({ tone, title, value, sub, extra, cls = '' }) => (
  <div className={`rounded-2xl border p-4 shadow-2xs ${KPI_TONES[tone]} ${cls}`}>
    <div className={`text-[11px] font-bold ${KPI_TITLE_CLS[tone]}`}>{title}</div>
    <div className={`text-2xl font-black mt-1 ${KPI_VAL_CLS[tone]}`}>{value}</div>
    <div className={`text-[11px] mt-0.5 ${KPI_SUB_CLS[tone]}`}>{sub}</div>
    {extra}
  </div>
);

const Banner: React.FC<{ tone: 'emerald' | 'rose' | 'amber'; role?: 'alert' | 'status'; text: string; onClose?: () => void; closeLabel?: string }> = ({ tone, role, text, onClose, closeLabel }) => {
  const cls = tone === 'emerald'
    ? 'bg-emerald-50 dark:bg-emerald-950/40 border-emerald-200 dark:border-emerald-800/50 text-emerald-800 dark:text-emerald-300'
    : tone === 'amber'
      ? 'bg-amber-50 dark:bg-amber-950/40 border-amber-200 dark:border-amber-800/60 text-amber-800 dark:text-amber-300'
      : 'bg-rose-50 dark:bg-rose-950/40 border-rose-200 dark:border-rose-800/50 text-rose-800 dark:text-rose-300';
  const Icon = tone === 'emerald' ? CheckCircle2 : tone === 'amber' ? AlertTriangle : AlertCircle;
  const closeCls = tone === 'emerald' ? 'text-emerald-600 hover:text-emerald-800' : 'text-rose-600 hover:text-rose-800';
  return (
    <div role={role} className={`flex items-center justify-between gap-2 rounded-2xl border p-3.5 text-xs shadow-2xs animate-in fade-in ${cls}`}>
      <div className="flex items-center gap-2"><Icon size={18} className="shrink-0" /><span className={tone === 'amber' ? '' : 'font-semibold text-sm'}>{text}</span></div>
      {onClose && <button type="button" onClick={onClose} aria-label={closeLabel} className={`${closeCls} text-xs cursor-pointer font-bold`}>✕</button>}
    </div>
  );
};

const StatusPill: React.FC<{ status: string; goodValues: string[]; badValues: string[]; pulse?: boolean }> = ({ status, goodValues, badValues, pulse }) => {
  const up = String(status).toUpperCase();
  const isGood = goodValues.includes(up), isBad = badValues.includes(up);
  const pill = isGood ? 'bg-emerald-100 dark:bg-emerald-950/70 text-emerald-700 dark:text-emerald-400' : isBad ? 'bg-rose-100 dark:bg-rose-950/70 text-rose-700 dark:text-rose-400' : 'bg-slate-100 dark:bg-zinc-800 text-slate-600 dark:text-zinc-300';
  const dot = isGood ? `bg-emerald-500${pulse ? ' animate-pulse' : ''}` : isBad ? 'bg-rose-500' : 'bg-slate-400';
  return <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-bold ${pill}`}><span className={`h-1.5 w-1.5 rounded-full ${dot}`} /><span>{status}</span></span>;
};

const MeterCell: React.FC<{ value: number | null; quality: string; language: 'zh' | 'en'; warn: number; crit: number; lowBar: string; midBar?: string; widthCls?: string; mutedText?: string; title?: string }> = ({
  value, quality, language, warn, crit, lowBar, midBar, widthCls = 'w-20', mutedText = 'text-slate-400', title,
}) => (
  <td className="py-3 px-4 text-right whitespace-nowrap">
    <div className="font-mono font-bold text-xs">
      <span className={value === null ? mutedText : value >= crit ? 'text-rose-600 dark:text-rose-400' : value >= warn ? 'text-amber-600 dark:text-amber-400' : ''}>{value === null ? NA : `${value.toFixed(1)}%`}</span>
      {!isCurrentQ(quality) && <span className="mt-0.5 block text-[9px] font-medium text-slate-400" title={title}>{qLabel(quality, language)}</span>}
    </div>
    <div className={`mt-1 h-1.5 ${widthCls} ml-auto rounded-full bg-slate-100 dark:bg-zinc-800 overflow-hidden`}>
      <div className={`h-full rounded-full transition-all ${value === null ? 'bg-slate-300 dark:bg-zinc-700' : value >= crit ? 'bg-rose-500' : value >= warn ? 'bg-amber-500' : midBar && value > 30 ? midBar : lowBar}`} style={{ width: `${value === null ? 0 : Math.min(value, 100)}%` }} />
    </div>
  </td>
);

const SampleTimeCell: React.FC<{ quality: string; sampleTime: unknown; language: 'zh' | 'en'; title?: string; cls?: string }> = ({ quality, sampleTime, language, title, cls = 'py-3 px-4' }) => (
  <td className={`${cls} whitespace-nowrap text-[10px] text-slate-500 dark:text-zinc-400`}>
    {!isCurrentQ(quality) && <span className={`mb-1 inline-flex shrink-0 whitespace-nowrap rounded-full border px-2 py-0.5 font-semibold ${qClass(quality)}`} title={title}>{qLabel(quality, language)}</span>}
    <div title={typeof sampleTime === 'string' ? sampleTime : ''}>{fmtTime(sampleTime, language)}</div>
  </td>
);

export const MonitoringReportsPage: React.FC<MonitoringReportsPageProps> = ({ language }) => {
  const location = useLocation();
  const tabFromPath = useMemo((): ReportTab => {
    const sub = location.pathname.split('/').filter(Boolean)[2];
    return sub === 'devices' ? 'devices' : sub === 'outbound' ? 'outbound' : 'interfaces';
  }, [location.pathname]);
  return <ReportView key={tabFromPath} activeTab={tabFromPath} language={language} />;
};

function ReportView({ language, activeTab }: MonitoringReportsPageProps & { activeTab: ReportTab }) {
  const zh = language === 'zh';
  const searchTimer = useRef<number | undefined>(undefined);
  const searchInput = useRef<HTMLInputElement>(null);
  const [searchPending, setSearchPending] = useState(false);
  const [filters, setFilters] = useState<ReportFilterState>(INITIAL_FILTERS);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [reportData, setReportData] = useState<any>(null);
  const [reportDataStale, setReportDataStale] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [exportErrorMessage, setExportErrorMessage] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [downloadingKey, setDownloadingKey] = useState<string | null>(null);
  const [showFullExportMenu, setShowFullExportMenu] = useState(false);
  const [probeModalOpen, setProbeModalOpen] = useState(false);
  const [editingProbe, setEditingProbe] = useState<OutboundProbeRecord | null>(null);
  const [deletingProbeId, setDeletingProbeId] = useState<string | null>(null);
  const reqSeqRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const dataRef = useRef<any>(null);
  const dataKeyRef = useRef<string | null>(null);
  const currentKey = `${activeTab}:${JSON.stringify(filters)}`;
  const currentData = !searchPending && dataKeyRef.current === currentKey ? reportData : null;
  const [sortKey, setSortKey] = useState('');
  const [sortOrder, setSortOrder] = useState<'asc' | 'desc'>('desc');
  const [currentPage, setCurrentPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);

  const activeAdvCount = useMemo(() => (
    [filters.vendor !== 'all', filters.site !== 'all', filters.role !== 'all', filters.status !== 'all', filters.minUtil !== '', filters.hasErrors, filters.highLoadOnly, filters.isp !== 'all'].filter(Boolean).length
  ), [filters]);

  const fetchData = useCallback(async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const seq = ++reqSeqRef.current;
    const key = `${activeTab}:${JSON.stringify(filters)}`;
    const same = dataKeyRef.current === key && dataRef.current !== null;
    if (!same) { dataRef.current = null; dataKeyRef.current = null; setReportData(null); setReportDataStale(false); }
    setLoading(!same); setRefreshing(same); setErrorMessage(null);
    try {
      const params = new URLSearchParams({ report_type: activeTab });
      if (filters.keyword.trim()) params.set('keyword', filters.keyword.trim());
      if (filters.vendor !== 'all') params.set('vendor', filters.vendor);
      if (filters.site !== 'all') params.set('site', filters.site);
      if (filters.role !== 'all') params.set('role', filters.role);
      if (filters.status !== 'all') params.set('status', filters.status);
      if (filters.minUtil) params.set('min_util', filters.minUtil);
      if (filters.hasErrors) params.set('has_errors', 'true');
      if (filters.highLoadOnly) params.set('high_load_only', 'true');
      if (filters.isp !== 'all') params.set('isp', filters.isp);
      const res = await fetch(`/api/monitoring/reports/data?${params}`, { headers: authHeaders(), credentials: 'same-origin', signal: controller.signal });
      if (!res.ok) {
        const msg = res.status === 403 ? (zh ? '你没有权限查看监控报表' : 'You do not have permission to view monitoring reports')
          : res.status === 401 ? (zh ? '登录状态已失效，请重新登录' : 'Your session has expired. Please sign in again.')
            : `Failed to load report data (HTTP ${res.status})`;
        const err = new Error(msg) as Error & { status?: number }; err.status = res.status; throw err;
      }
      const data = await res.json();
      if (seq !== reqSeqRef.current) return;
      if (!data || !Array.isArray(data.items) || typeof data.summary !== 'object' || data.summary === null) {
        throw new Error(zh ? '服务端返回的报表结构无效' : 'The report response has an invalid shape');
      }
      dataRef.current = data; dataKeyRef.current = key;
      setReportData(data); setReportDataStale(false); if (!same) setCurrentPage(1);
    } catch (err: any) {
      if (seq !== reqSeqRef.current || err?.name === 'AbortError') return;
      if (err?.status === 401 || err?.status === 403) { dataRef.current = null; dataKeyRef.current = null; setReportData(null); setReportDataStale(false); }
      else if (dataKeyRef.current === key && dataRef.current !== null) setReportDataStale(true);
      else { dataRef.current = null; dataKeyRef.current = null; setReportData(null); }
      setErrorMessage(err?.message || (zh ? '获取报表数据异常' : 'Error loading report data'));
    } finally {
      if (seq === reqSeqRef.current) { setLoading(false); setRefreshing(false); abortRef.current = null; }
    }
  }, [activeTab, filters, zh]);

  const applyKeyword = (keyword: string) => {
    window.clearTimeout(searchTimer.current);
    setSearchPending(false);
    setFilters(previous => ({ ...previous, keyword }));
  };

  const queueKeyword = (keyword: string) => {
    if (!keyword) return applyKeyword('');
    window.clearTimeout(searchTimer.current);
    setSearchPending(true);
    searchTimer.current = window.setTimeout(() => applyKeyword(keyword), 250);
  };

  const clearFilters = () => {
    window.clearTimeout(searchTimer.current);
    if (searchInput.current) searchInput.current.value = '';
    setSearchPending(false);
    setFilters(INITIAL_FILTERS);
  };

  useEffect(() => () => window.clearTimeout(searchTimer.current), []);
  useEffect(() => {
    if (searchPending) {
      setLoading(true); setRefreshing(false); setErrorMessage(null);
      return;
    }
    void fetchData();
    return () => {
      reqSeqRef.current += 1;
      abortRef.current?.abort();
      abortRef.current = null;
    };
  }, [fetchData, searchPending]);

  useEffect(() => {
    if (currentData) setCurrentPage(page => Math.min(page, Math.max(1, Math.ceil(currentData.items.length / pageSize))));
  }, [currentData, pageSize]);

  const openEditProbe = async (item: any) => {
    const fb: OutboundProbeRecord = {
      id: String(item.id || ''), target_name: String(item.name || ''), host: String(item.target || '').replace(/:\d+$/, ''),
      port: 0, probe_type: String(item.target_type || 'ICMP_PING').toUpperCase(), group_name: String(item.isp || 'business').toLowerCase(),
      url: '', expected_status_code: 200, expected_keyword: '', timeout_ms: 2000, enabled: Boolean(item.is_active ?? true),
    };
    try {
      const res = await fetch('/api/monitoring/outbound-targets', { headers: authHeaders(), credentials: 'same-origin' });
      if (res.ok) {
        const found = ((await res.json())?.items || []).find((t: any) => String(t.id) === String(item.id));
        if (found) {
          setEditingProbe({
            id: String(found.id), target_name: String(found.target_name || fb.target_name), host: String(found.host || fb.host),
            port: Number(found.port ?? 0), probe_type: String(found.probe_type || fb.probe_type).toUpperCase(),
            group_name: String(found.group_name || 'business').toLowerCase(), url: String(found.url || ''),
            expected_status_code: Number(found.expected_status_code ?? 200), expected_keyword: String(found.expected_keyword || ''),
            timeout_ms: Number(found.timeout_ms ?? 2000), enabled: Boolean(found.enabled ?? found.is_active ?? true),
          });
          setProbeModalOpen(true); return;
        }
      }
      throw new Error('Missing probe configuration');
    } catch {
      setErrorMessage(zh ? '读取探针配置失败，请刷新后重试' : 'Failed to load probe configuration. Refresh and try again.');
    }
  };

  const deleteProbe = async (item: any) => {
    const id = String(item.id || '');
    if (!id || !window.confirm(zh ? `确定删除探针「${item.name}」吗？删除后将停止对该目标的拨测。` : `Delete probe "${item.name}"?`)) return;
    setDeletingProbeId(id); setErrorMessage(null);
    try {
      const res = await fetch(`/api/monitoring/outbound-targets/${encodeURIComponent(id)}`, { method: 'DELETE', headers: authHeaders(), credentials: 'same-origin' });
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        throw new Error(body?.detail?.message || (res.status === 403 ? (zh ? '权限不足，需要 Operator 及以上角色' : 'Operator role or above is required') : (zh ? `删除探针失败 (HTTP ${res.status})` : `Failed to delete probe (HTTP ${res.status})`)));
      }
      setSuccessMessage(zh ? `探针「${item.name}」已删除` : `Probe "${item.name}" deleted`);
      void fetchData();
    } catch (err: any) { setErrorMessage(err?.message || (zh ? '删除探针失败' : 'Failed to delete probe')); }
    finally { setDeletingProbeId(null); }
  };

  const handleExport = async (format: 'xlsx' | 'csv') => {
    setDownloadingKey(`${activeTab}-${format}-full`); setSuccessMessage(null); setExportErrorMessage(null); setShowFullExportMenu(false);
    try {
      const res = await fetch(`/api/monitoring/export/${activeTab}?format=${format}`, { headers: authHeaders(), credentials: 'same-origin' });
      if (!res.ok) {
        throw new Error(res.status === 403 ? (zh ? '你没有权限导出此监控报表' : 'You do not have permission to export this monitoring report')
          : res.status === 401 ? (zh ? '登录状态已失效，请重新登录' : 'Your session has expired. Please sign in again.') : `Export failed with HTTP status ${res.status}`);
      }
      const blob = await res.blob();
      const match = (res.headers.get('Content-Disposition') || '').match(/filename="?([^"]+)"?/);
      const filename = match?.[1] || `nexora_${activeTab}_${new Date().toISOString().slice(0, 10)}.${format}`;
      const url = window.URL.createObjectURL(blob);
      const a = Object.assign(document.createElement('a'), { href: url, download: filename });
      document.body.appendChild(a); a.click(); window.URL.revokeObjectURL(url); a.remove();
      setSuccessMessage(zh ? `已成功生成并下载报表：${filename}` : `Successfully exported and downloaded: ${filename}`);
    } catch (err: any) { setExportErrorMessage(zh ? `导出失败：${err?.message || '网络连接或服务端异常'}` : `Export error: ${err?.message || 'Network or server failure'}`); }
    finally { setDownloadingKey(null); }
  };

  const handleSort = (key: string) => { setSortOrder(sortKey === key && sortOrder === 'desc' ? 'asc' : 'desc'); setSortKey(key); };
  const items = useMemo(() => {
    const raw: any[] = currentData?.items || [];
    if (!sortKey) return raw;
    return [...raw].sort((a, b) => {
      const va = a[sortKey], vb = b[sortKey];
      if (va == null || vb == null) return va == null && vb == null ? 0 : va == null ? 1 : -1;
      if (typeof va === 'string') { const c = va.localeCompare(String(vb), 'zh-CN'); return sortOrder === 'asc' ? c : -c; }
      return sortOrder === 'asc' ? va - vb : vb - va;
    });
  }, [currentData?.items, sortKey, sortOrder]);
  const paginatedItems = useMemo(() => items.slice((currentPage - 1) * pageSize, currentPage * pageSize), [items, currentPage, pageSize]);
  const reportExportData = () => buildMonitoringReportExportData(items, activeTab, language, currentData?.summary || {});
  const options = currentData?.options || { vendors: [], sites: [], roles: [], isps: [] };
  const s = currentData?.summary || {};
  const summaryQ = normQ(currentData?.data_source_status || s.sample_quality, 'UNKNOWN');
  const noData = summaryQ === 'NO_DATA' || summaryQ === 'ERROR';
  const sortIcon = (key: string) => sortKey === key ? (sortOrder === 'asc' ? <ArrowUp size={12} /> : <ArrowDown size={12} />) : <ArrowUpDown size={11} className="text-slate-400" />;
  const SortTh: React.FC<{ k: string; label: string; align?: 'left' | 'right'; cls?: string }> = ({ k, label, align = 'left', cls = 'px-4' }) => (
    <th className={`py-3 ${cls} whitespace-nowrap cursor-pointer hover:bg-slate-200/60 dark:hover:bg-zinc-800 transition-colors ${align === 'right' ? 'text-right' : ''}`} onClick={() => handleSort(k)}>
      <div className={`flex items-center gap-1.5 ${align === 'right' ? 'justify-end' : ''}`}><span>{label}</span>{sortIcon(k)}</div>
    </th>
  );

  const kpiCards: KpiDef[] = activeTab === 'interfaces' ? [
    { tone: 'slate', title: zh ? '接口总数' : 'Total Ports', value: s.total_interfaces ?? '--', sub: zh ? '当前筛选总条数' : 'Total matching' },
    { tone: 'emerald', title: zh ? '运行状态 UP' : 'Ports Oper UP', value: s.up_interfaces ?? '--', sub: s.unknown_oper_status_interfaces > 0 ? `${s.unknown_oper_status_interfaces} ${zh ? '运行状态未知' : 'oper status unknown'}` : s.down_interfaces == null ? (zh ? '状态数据不可用' : 'Status unavailable') : s.down_interfaces > 0 ? `${s.down_interfaces} DOWN` : (zh ? '已知状态端口无 DOWN' : 'No known DOWN ports') },
    { tone: 'amber', title: zh ? '高负荷预警 (>70%)' : 'High Load Ports', value: noData ? NA : (s.high_util_count ?? NA), sub: noData || s.critical_util_count == null ? (zh ? '采样数据不可用' : 'Sample unavailable') : s.critical_util_count > 0 ? `${s.critical_util_count} ${zh ? '项严重告警 (>85%)' : 'critical (>85%)'}` : (zh ? '无严重瓶颈' : 'No Critical') },
    { tone: 'rose', title: zh ? '错误 / 丢弃异常端口' : 'Error / Discard Ports', value: s.error_interfaces_count ?? NA, sub: s.error_interfaces_count == null ? (zh ? '速率数据不可用' : 'Rate data unavailable') : s.error_interfaces_count > 0 ? (zh ? '当前样本中出现错误或丢弃' : 'Errors or discards in measured samples') : (zh ? '当前有效样本中未见错误' : 'No errors in measured samples') },
    {
      tone: 'violet', title: zh ? '完整样本覆盖率' : 'Complete sample coverage',
      value: !toNullableNumber(s.eligible_interfaces) || toNullableNumber(s.complete_interfaces) === null ? NA : `${((toNullableNumber(s.complete_interfaces)! / toNullableNumber(s.eligible_interfaces)!) * 100).toFixed(1)}%`,
      sub: `${s.complete_interfaces ?? NA}/${s.eligible_interfaces ?? NA} ${zh ? '统计端口' : 'eligible ports'} · ${s.excluded_interfaces ?? 0} ${zh ? '逻辑/非流量接口已排除' : 'logical or non-traffic interfaces excluded'}`,
      extra: (
        <>
          <div className="text-[10px] leading-4 text-violet-600/70">{`${s.partial_interfaces ?? 0} ${zh ? '部分' : 'partial'} · ${s.stale_interfaces ?? 0} ${zh ? '过期' : 'stale'} · ${s.unknown_interfaces ?? 0} ${zh ? '采样质量未知' : 'quality unknown'}`}</div>
          {Number(s.speed_unknown_interfaces) > 0 && <div className="mt-1 text-[10px] leading-4 text-amber-700 dark:text-amber-300">{zh ? `${s.speed_unknown_interfaces} 个接口缺少物理速率，利用率无法计算` : `${s.speed_unknown_interfaces} interfaces have no reported speed, so utilization cannot be calculated`}</div>}
        </>
      ),
    },
    { tone: 'cyan', cls: 'col-span-2 sm:col-span-1', title: zh ? '全网平均利用率' : 'Avg Utilization', value: fmtMetric(s.avg_utilization, '%'), sub: noData ? (zh ? 'NO_DATA · 无有效采样' : 'NO_DATA · No valid sample') : `${zh ? '完整样本数' : 'Complete samples'}: ${s.complete_interfaces ?? NA} · ${fmtTime(s.sample_time, language)}` },
  ] : activeTab === 'devices' ? [
    { tone: 'slate', title: zh ? '纳管设备总数' : 'Total Devices', value: s.total_devices ?? '--', sub: zh ? '全网设备资产' : 'Managed CMDB' },
    { tone: 'emerald', title: zh ? '在线运行设备' : 'Online Devices', value: s.online_devices ?? '--', sub: s.unknown_devices > 0 ? `${s.offline_devices ?? 0} ${zh ? '离线' : 'offline'} · ${s.unknown_devices} ${zh ? '未知' : 'unknown'}` : s.offline_devices == null ? (zh ? '状态数据不可用' : 'Status unavailable') : s.offline_devices > 0 ? `${s.offline_devices} ${zh ? '离线' : 'offline'}` : (zh ? '已知状态设备无离线' : 'No known offline devices') },
    { tone: 'amber', title: zh ? 'CPU 负荷高 (>70%)' : 'High CPU Devices', value: noData ? NA : (s.high_cpu_count ?? NA), sub: `${zh ? '平均 CPU' : 'Avg CPU'}: ${fmtMetric(s.avg_cpu, '%')}`, extra: <div className="text-[10px] text-slate-400 mt-1">{String(s.sample_quality || NA).toUpperCase()} · {fmtTime(s.sample_time, language)}</div> },
    { tone: 'rose', title: zh ? '内存负荷高 (>75%)' : 'High Mem Devices', value: noData ? NA : (s.high_mem_count ?? NA), sub: `${zh ? '平均内存' : 'Avg Mem'}: ${fmtMetric(s.avg_mem, '%')}`, extra: <div className="text-[10px] text-slate-400 mt-1">{String(s.sample_quality || NA).toUpperCase()} · {fmtTime(s.sample_time, language)}</div> },
    { tone: 'violet', title: zh ? '资源完整覆盖率' : 'Resource coverage', value: toNullableNumber(s.resource_coverage_pct) === null ? NA : `${toNullableNumber(s.resource_coverage_pct)!.toFixed(1)}%`, sub: `${s.complete_resource_devices ?? NA}/${s.eligible_resource_devices ?? NA} ${zh ? '设备' : 'devices'} · ${s.risk_confirmed ?? 0} ${zh ? '风险已确认' : 'risk confirmed'} · ${s.unassessable ?? 0} ${zh ? '不可评估' : 'unassessable'}` },
  ] : [
    { tone: 'slate', title: zh ? '探测目标总数' : 'Total Probes', value: s.total_probes ?? '--', sub: zh ? '全网出口探针' : 'WAN Targets' },
    { tone: 'emerald', title: zh ? '活跃启用探针' : 'Active Probes', value: s.active_probes ?? '--', sub: zh ? '持续轮询中' : 'Polling Active' },
    { tone: 'cyan', title: zh ? '平均探测时延' : 'Avg probe latency', value: fmtMetric(s.avg_latency_ms, ' ms'), sub: zh ? '成功探测样本均值' : 'Successful probe samples' },
    { tone: 'blue', title: zh ? '平均丢包率' : 'Avg Packet Loss', value: fmtMetric(s.avg_packet_loss, '%'), sub: `${zh ? '按实际包数加权' : 'Weighted by measured packets'} · ${s.packets_received ?? NA}/${s.packets_sent ?? NA} ${zh ? '收/发' : 'received/sent'}` },
    { tone: 'amber', title: zh ? '探测失败率' : 'Probe failure rate', value: fmtMetric(s.avg_probe_failure_pct, '%'), sub: `${s.execution_error_count ?? NA} ${zh ? '次执行错误' : 'execution errors'}` },
    { tone: 'violet', title: zh ? '目标样本覆盖率' : 'Probe sample coverage', value: fmtMetric(s.resource_coverage_pct, '%'), sub: `${s.measured_runs ?? NA} ${zh ? '组已测运行' : 'measured runs'} · ${s.unknown_probes ?? NA} ${zh ? '未知目标' : 'unknown probes'}` },
  ];

  const tabMeta = {
    interfaces: { Icon: Activity, title: zh ? '全网接口流量与利用率报表' : 'Interface Traffic & Utilization Report', table: zh ? '全网接口流量与健康明细表' : 'Interfaces Traffic & Health Table', search: zh ? '搜索设备名、管理IP、接口名、描述...' : 'Search device, IP, interface, description...', sheets: '4 Sheets', grid: 'grid-cols-2 sm:grid-cols-3 lg:grid-cols-6' },
    devices: { Icon: Server, title: zh ? '网络设备运行与资源报表' : 'Device Performance & Health Report', table: zh ? '网络设备运行与资源负荷清单' : 'Devices Performance & Load Table', search: zh ? '搜索设备名、IP、平台、厂商...' : 'Search hostname, IP, platform, vendor...', sheets: '2 Sheets', grid: 'grid-cols-2 sm:grid-cols-3 lg:grid-cols-5' },
    outbound: { Icon: Globe, title: zh ? '互联网出口与 WAN 链路报表' : 'Outbound WAN Probes Report', table: zh ? '互联网出口与 WAN 链路运行清单' : 'Outbound Links & Probes Table', search: zh ? '搜索探针名称、目标地址、运营商...' : 'Search probe name, target, ISP...', sheets: '1 Sheet', grid: 'grid-cols-2 sm:grid-cols-3 xl:grid-cols-6' },
  }[activeTab];
  const TabIcon = tabMeta.Icon;

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden bg-slate-50 dark:bg-zinc-950">
      <PageHero
        icon={FileSpreadsheet}
        title={zh ? '监控报表' : 'Monitoring Reports'}
        subtitle={zh ? '全网接口流量利用率、网络设备运行负荷与互联网出口链路多维度报表分析与数据检索' : 'Interactive multi-dimensional reports for interfaces, devices, and outbound WAN links'}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <a href="/monitor/dashboards" className="inline-flex items-center gap-1.5 rounded-xl border border-cyan-500/20 bg-cyan-500/10 px-3.5 py-2 text-xs font-bold text-cyan-700 hover:bg-cyan-500/20 dark:text-cyan-300 transition-colors cursor-pointer shadow-2xs" title={zh ? '前往 Grafana 查看实时可视化时序大盘' : 'Go to Grafana real-time monitoring dashboards'}>
              <BarChart2 size={14} /><span>{zh ? 'Grafana 监控大盘' : 'Grafana Dashboards'}</span>
            </a>
            <button type="button" onClick={() => void fetchData()} disabled={loading || refreshing} className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 px-3 py-2 text-xs font-semibold text-slate-700 dark:text-zinc-200 hover:bg-slate-100 dark:hover:bg-zinc-800 transition-colors disabled:opacity-50 cursor-pointer shadow-2xs">
              <RefreshCw size={13} className={loading || refreshing ? 'animate-spin text-cyan-600' : ''} /><span>{zh ? '刷新数据' : 'Refresh'}</span>
            </button>
          </div>
        }
      />
      <div className="flex-1 overflow-y-auto p-4 md:p-6 space-y-4">
        {successMessage && <Banner tone="emerald" text={successMessage} onClose={() => setSuccessMessage(null)} />}
        {errorMessage && <Banner tone="rose" role="alert" text={errorMessage} onClose={() => setErrorMessage(null)} />}
        {reportDataStale && currentData && (
          <Banner tone="amber" role="status" text={zh ? `刷新失败，当前显示上次成功结果（查询时间：${fmtTime(currentData.queried_at, language)}），样本可能已过期。` : `Refresh failed. Showing the last successful result (queried ${fmtTime(currentData.queried_at, language)}); samples may be stale.`} />
        )}
        {exportErrorMessage && <Banner tone="rose" role="alert" text={exportErrorMessage} onClose={() => setExportErrorMessage(null)} closeLabel={zh ? '关闭导出错误' : 'Dismiss export error'} />}

        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200/80 dark:border-zinc-800 pb-3">
          <div className="flex items-center gap-3">
            <div className="flex items-center gap-2 px-3 py-1.5 rounded-xl bg-cyan-500/10 border border-cyan-500/20 text-cyan-700 dark:text-cyan-400 font-bold text-sm">
              <TabIcon size={17} /><span>{tabMeta.title}</span>
            </div>
            <span className="hidden sm:inline text-xs text-slate-400 dark:text-zinc-500">{zh ? '（已迁移至左侧【监控报表】子菜单，可随时切换并自动折叠）' : '(Switch report types in the left sidebar menu)'}</span>
          </div>
          <div className="flex items-center gap-2 relative">
            {activeTab === 'outbound' && (
              <button type="button" onClick={() => { setEditingProbe(null); setProbeModalOpen(true); }} className="inline-flex items-center gap-1.5 rounded-xl bg-cyan-600 hover:bg-cyan-700 text-white px-3 py-2 text-xs font-semibold shadow-xs transition-colors cursor-pointer">
                <Plus size={14} /><span>{zh ? '新增探针' : 'Add Probe'}</span>
              </button>
            )}
            <div className="relative">
              <button type="button" onClick={() => setShowFullExportMenu(!showFullExportMenu)} className="inline-flex items-center gap-1 rounded-xl border border-slate-200 dark:border-zinc-700 bg-slate-100 dark:bg-zinc-800 text-slate-700 dark:text-zinc-300 px-2.5 py-2 text-xs font-semibold hover:bg-slate-200 dark:hover:bg-zinc-700 cursor-pointer" title={zh ? '下载包含多工作表的权威完整报告' : 'Download multi-sheet full workbook'}>
                <Layers size={13} /><ChevronDown size={13} />
              </button>
              {showFullExportMenu && (
                <div className="absolute right-0 top-full mt-1.5 w-64 max-w-[calc(100vw-2rem)] rounded-2xl bg-white dark:bg-zinc-900 border border-slate-200 dark:border-zinc-800 shadow-xl p-2 z-50 animate-in fade-in">
                  <div className="text-[11px] font-bold text-slate-400 dark:text-zinc-400 px-2 py-1 uppercase tracking-wider">{zh ? '官方权威多工作表导出' : 'Authoritative Multi-Sheet'}</div>
                  <button type="button" onClick={() => void handleExport('xlsx')} className="flex w-full items-center justify-between rounded-xl px-2.5 py-2 text-xs font-medium text-slate-700 dark:text-zinc-200 hover:bg-slate-100 dark:hover:bg-zinc-800 text-left cursor-pointer">
                    <span className="flex items-center gap-2"><FileSpreadsheet size={14} className="text-emerald-600" /><span>{zh ? '导出全量多工作表 Excel' : 'Full Multi-Sheet XLSX'}</span></span>
                    <span className="text-[10px] bg-slate-100 dark:bg-zinc-800 px-1.5 py-0.5 rounded text-slate-500">{tabMeta.sheets}</span>
                  </button>
                  <button type="button" onClick={() => void handleExport('csv')} className="flex w-full items-center gap-2 rounded-xl px-2.5 py-2 text-xs font-medium text-slate-700 dark:text-zinc-200 hover:bg-slate-100 dark:hover:bg-zinc-800 text-left cursor-pointer">
                    <Download size={14} className="text-blue-600" /><span>{zh ? '导出全量合并 CSV' : 'Full Combined CSV'}</span>
                  </button>
                </div>
              )}
            </div>
          </div>
        </div>

        <div className={`grid gap-3 ${tabMeta.grid}`}>{kpiCards.map((c) => <KpiCard key={c.title} {...c} />)}</div>

        <div className="rounded-3xl border border-slate-200/90 dark:border-zinc-800/90 bg-white dark:bg-zinc-900 p-4 shadow-2xs space-y-3">
          <div className="flex flex-wrap items-center gap-2.5">
            <div className="relative flex-1 min-w-0 sm:min-w-[220px]">
              <Search size={15} className="absolute left-3.5 top-1/2 -translate-y-1/2 text-slate-400" />
              <input type="search" ref={searchInput} defaultValue={filters.keyword} onChange={(e) => queueKeyword(e.currentTarget.value)} onKeyDown={(e) => e.key === 'Enter' && !e.nativeEvent.isComposing && applyKeyword(e.currentTarget.value)} placeholder={tabMeta.search} className="w-full rounded-2xl border border-slate-200 dark:border-zinc-700 bg-slate-50/50 dark:bg-zinc-800/50 pl-9 pr-4 py-2 text-xs text-slate-900 dark:text-zinc-100 placeholder-slate-400 focus:border-cyan-500 focus:outline-hidden focus:ring-2 focus:ring-cyan-500/20 transition-all" />
            </div>
            {activeTab === 'interfaces' && (
              <>
                <select value={filters.status} onChange={(e) => setFilters({ ...filters, status: e.target.value })} className={SELECT_CLS}>
                  <option value="all">{zh ? '全部接口状态' : 'All Status'}</option><option value="UP">{zh ? '🟢 仅看 UP 状态' : '🟢 Oper UP Only'}</option><option value="DOWN">{zh ? '🔴 仅看 DOWN 状态' : '🔴 Oper DOWN Only'}</option>
                </select>
                <select value={filters.minUtil} onChange={(e) => setFilters({ ...filters, minUtil: e.target.value })} title={zh ? '无有效采样值的接口不会匹配利用率阈值' : 'Interfaces without valid samples do not match utilization thresholds'} className={SELECT_CLS}>
                  <option value="">{zh ? '全部利用率区间' : 'All Utilization'}</option><option value="50">{zh ? '⚠️ 利用率 ≥ 50%' : '⚠️ Util ≥ 50%'}</option><option value="70">{zh ? '🚨 利用率 ≥ 70%' : '🚨 Util ≥ 70%'}</option><option value="85">{zh ? '🔥 严重过载 ≥ 85%' : '🔥 Critical ≥ 85%'}</option>
                </select>
              </>
            )}
            {activeTab === 'devices' && (
              <select value={filters.status} onChange={(e) => setFilters({ ...filters, status: e.target.value })} className={SELECT_CLS}>
                <option value="all">{zh ? '全部在线状态' : 'All Online Status'}</option><option value="ONLINE">{zh ? '🟢 在线 (Online)' : '🟢 Online'}</option><option value="OFFLINE">{zh ? '🔴 离线 (Offline)' : '🔴 Offline'}</option><option value="UNKNOWN">{zh ? '⚪ 状态未知' : '⚪ Unknown'}</option>
              </select>
            )}
            <button type="button" onClick={() => setShowAdvanced(!showAdvanced)} className={`inline-flex items-center gap-1.5 rounded-2xl border px-3.5 py-2 text-xs font-bold transition-all cursor-pointer ${showAdvanced || activeAdvCount > 0 ? 'border-cyan-500 bg-cyan-50 dark:bg-cyan-950/40 text-cyan-700 dark:text-cyan-300' : 'border-slate-200 dark:border-zinc-700 bg-slate-50 dark:bg-zinc-800 text-slate-700 dark:text-zinc-300 hover:bg-slate-100 dark:hover:bg-zinc-700'}`}>
              <SlidersHorizontal size={13} /><span>{zh ? '高级筛选选项' : 'Advanced Filters'}</span>
              {activeAdvCount > 0 && <span className="flex h-4 w-4 items-center justify-center rounded-full bg-cyan-600 text-[10px] text-white font-black">{activeAdvCount}</span>}
              {showAdvanced ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
            </button>
            {(activeAdvCount > 0 || searchPending || filters.keyword) && (
              <button type="button" onClick={clearFilters} className="inline-flex items-center gap-1 rounded-2xl border border-slate-200 dark:border-zinc-700 bg-white dark:bg-zinc-900 px-3 py-2 text-xs text-slate-500 dark:text-zinc-400 hover:text-slate-800 dark:hover:text-zinc-200 transition-colors cursor-pointer" title={zh ? '重置清空所有筛选条件' : 'Clear all filters'}>
                <RotateCcw size={12} /><span>{zh ? '清空' : 'Reset'}</span>
              </button>
            )}
          </div>
          {showAdvanced && (
            <div className="pt-3 border-t border-slate-200/70 dark:border-zinc-800/80 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 animate-in fade-in">
              {([
                ['vendor', zh ? '设备厂商 (Vendor)' : 'Vendor', zh ? '全部厂商' : 'All Vendors', options.vendors || [], true],
                ['site', zh ? '所属站点 (Site)' : 'Site', zh ? '全部站点' : 'All Sites', options.sites || [], false],
                ['role', zh ? '设备角色 (Device Role)' : 'Role', zh ? '全部角色' : 'All Roles', options.roles || [], true],
              ] as const).map(([key, label, allLbl, vals, upper]) => (
                <div key={key}>
                  <label className="block text-[11px] font-bold text-slate-500 dark:text-zinc-400 mb-1">{label}</label>
                  <select value={filters[key]} onChange={(e) => setFilters({ ...filters, [key]: e.target.value })} className={ADV_SELECT_CLS}>
                    <option value="all">{allLbl}</option>
                    {vals.map((v: string) => <option key={v} value={v}>{upper ? v.toUpperCase() : v}</option>)}
                  </select>
                </div>
              ))}
              <div className="flex flex-col justify-end gap-2 pb-0.5">
                {activeTab === 'interfaces' && (
                  <label className="flex items-center gap-2 text-xs font-semibold text-slate-700 dark:text-zinc-300 cursor-pointer">
                    <input type="checkbox" checked={filters.hasErrors} onChange={(e) => setFilters({ ...filters, hasErrors: e.target.checked })} className="rounded text-cyan-600 focus:ring-cyan-500" />
                    <span>{zh ? '仅显示错误或丢弃速率大于零的端口' : 'Only ports with measured errors or discards'}</span>
                  </label>
                )}
                {activeTab === 'devices' && (
                  <label className="flex items-center gap-2 text-xs font-semibold text-slate-700 dark:text-zinc-300 cursor-pointer">
                    <input type="checkbox" checked={filters.highLoadOnly} onChange={(e) => setFilters({ ...filters, highLoadOnly: e.target.checked })} className="rounded text-cyan-600 focus:ring-cyan-500" />
                    <span title={zh ? '无有效 VM 采样的设备不会按 0% 或正常负荷匹配；筛选导出也使用此规则。' : 'Devices without valid VM samples are not treated as 0% or normal; filtered exports use the same rule.'}>{zh ? '仅显示有效采样的高负荷设备 (CPU>70% 或 内存>75%)' : 'Only sampled high-load devices (CPU >70% or memory >75%)'}</span>
                  </label>
                )}
                {activeTab === 'outbound' && (
                  <div>
                    <label className="block text-[11px] font-bold text-slate-500 dark:text-zinc-400 mb-1">{zh ? '所属运营商 (ISP)' : 'ISP'}</label>
                    <select value={filters.isp} onChange={(e) => setFilters({ ...filters, isp: e.target.value })} className={ADV_SELECT_CLS}>
                      <option value="all">{zh ? '全部运营商' : 'All ISPs'}</option>
                      {(options.isps || []).map((isp: string) => <option key={isp} value={isp}>{isp}</option>)}
                    </select>
                  </div>
                )}
              </div>
            </div>
          )}
        </div>

        <div className="rounded-3xl border border-slate-200/90 dark:border-zinc-800/90 bg-white dark:bg-zinc-900 shadow-2xs overflow-hidden flex flex-col">
          <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-3.5 border-b border-slate-200/70 dark:border-zinc-800/80 bg-slate-50/50 dark:bg-zinc-800/30">
            <div className="flex items-center gap-2 text-xs text-slate-600 dark:text-zinc-300">
              <span className="font-bold text-slate-900 dark:text-zinc-100">{tabMeta.table}</span><span className="text-slate-400">|</span><span>{zh ? `共找到 ${items.length} 条记录` : `${items.length} records found`}</span>
            </div>
          </div>
          <div className="nx-scroll-hint-x overflow-x-auto min-h-[300px]">
            {loading ? (
              <div className="flex flex-col items-center justify-center py-24 text-slate-400 gap-3"><RefreshCw size={24} className="animate-spin text-cyan-600" /><span className="text-xs font-semibold">{zh ? '正在加载最新时序与CMDB元数据…' : 'Loading live telemetry and CMDB metadata…'}</span></div>
            ) : paginatedItems.length === 0 ? (
              <div className="flex flex-col items-center justify-center py-20 text-slate-400 gap-2 text-center">
                <Filter size={32} className="text-slate-300 dark:text-zinc-700 stroke-1" />
                <div className="text-sm font-bold text-slate-700 dark:text-zinc-300">{currentData?.scope_restricted ? (zh ? '当前授权范围内没有匹配记录' : 'No matching records in your authorized scope') : (zh ? '未检索到匹配的监控数据' : 'No matching records found')}</div>
                <p className="text-xs text-slate-400 max-w-sm">{currentData?.scope_restricted ? (zh ? '结果仅包含当前账号可访问的站点和设备组。' : 'Results are limited to sites and device groups available to your account.') : (zh ? '请尝试调整搜索关键词、扩大厂商/站点筛选范围或清空筛选条件' : 'Try modifying search keywords or clearing advanced filter options')}</p>
                {(activeAdvCount > 0 || searchPending || filters.keyword) && <button onClick={clearFilters} className="mt-2 text-xs font-bold text-cyan-600 hover:text-cyan-700 underline cursor-pointer">{zh ? '立即清空所有筛选' : 'Clear all filters'}</button>}
              </div>
            ) : (
              <DataTable unstyled stickyFirstColumn exportConfig={{ filename: 'monitoring-report-results', language: zh ? 'zh' : 'en', disabled: loading || Boolean(downloadingKey) || items.length === 0, exportData: reportExportData }} className={`${activeTab === 'outbound' ? 'min-w-[1760px]' : 'min-w-[1180px]'} w-full text-left text-xs border-collapse`}>
                <thead>
                  <tr className="border-b border-slate-200 dark:border-zinc-800 bg-slate-100/70 dark:bg-zinc-800/60 text-slate-600 dark:text-zinc-300 font-bold">
                    {activeTab === 'interfaces' && (
                      <>
                        <SortTh k="hostname" label={zh ? '设备 / 管理 IP' : 'Device / IP'} />
                        <th className="py-3 px-3 whitespace-nowrap">{zh ? '站点 / 厂商 · 角色' : 'Site / vendor · role'}</th>
                        <SortTh k="interface_name" label={zh ? '接口 / 描述' : 'Interface'} cls="px-3" />
                        <th className="py-3 px-3 whitespace-nowrap text-center">{zh ? '运行 / 管理状态' : 'Oper / admin'}</th>
                        <th className="py-3 px-3 whitespace-nowrap text-right">{zh ? '物理速率' : 'Speed'}</th>
                        <th className="py-3 px-3 whitespace-nowrap text-right">{zh ? '流量（入 / 出）' : 'Traffic (in / out)'}</th>
                        <SortTh k="max_util" label={zh ? '带宽利用率 (峰值)' : 'Bandwidth Util'} align="right" />
                        <th className="py-3 px-3 whitespace-nowrap text-center">{zh ? '错误 / 丢弃速率' : 'Errors / discards'}</th>
                        <th className="py-3 px-3 whitespace-nowrap">{zh ? '预警等级' : 'Alert level'}</th>
                        <th className="py-3 px-4 whitespace-nowrap">{zh ? '最后更新时间' : 'Last Updated'}</th>
                      </>
                    )}
                    {activeTab === 'devices' && (
                      <>
                        <SortTh k="hostname" label={zh ? '设备 / 管理 IP' : 'Device / IP'} />
                        <th className="py-3 px-3 whitespace-nowrap">{zh ? '站点 / 厂商 · 平台 · 角色' : 'Site / vendor · platform · role'}</th>
                        <th className="py-3 px-3 whitespace-nowrap text-center">{zh ? '在线状态' : 'Status'}</th>
                        <SortTh k="cpu_usage" label={zh ? 'CPU 使用率' : 'CPU Load'} align="right" />
                        <SortTh k="memory_usage" label={zh ? '内存利用率' : 'Memory Load'} align="right" />
                        <th className="py-3 px-3 whitespace-nowrap text-right">{zh ? '运行温度' : 'Temp'}</th>
                        <th className="py-3 px-4 whitespace-nowrap">{zh ? '资源风险 / 建议' : 'Risk / advice'}</th>
                        <th className="py-3 px-4 whitespace-nowrap">{zh ? '最后更新时间' : 'Last Updated'}</th>
                      </>
                    )}
                    {activeTab === 'outbound' && (
                      <>
                        {([
                          [zh ? '探针目标名称' : 'Probe Name', 'px-4'], [zh ? '运营商' : 'ISP', 'px-3'], [zh ? '探测地址' : 'Target address', 'px-3'],
                          [zh ? '协议类型' : 'Protocol', 'px-3'], [zh ? '启用状态' : 'Active', 'px-3 text-center'],
                          [zh ? '目标延迟 (ms)' : 'Probe latency', 'px-3 text-right'], [zh ? 'ICMP 实测丢包率' : 'Measured ICMP loss', 'px-3 text-right'],
                          [zh ? '探测失败率' : 'Probe failure rate', 'px-3 text-right'], [zh ? '探测次数' : 'Attempts', 'px-3 text-right'],
                          [zh ? '已测次数' : 'Measured runs', 'px-3 text-right'], [zh ? '发送包数' : 'Packets sent', 'px-3 text-right'],
                          [zh ? '接收包数' : 'Packets received', 'px-3 text-right'], [zh ? '执行错误' : 'Execution errors', 'px-3 text-right'],
                          [zh ? '最后更新时间' : 'Last Updated', 'px-3'], [zh ? '目标探测状态' : 'Probe status', 'px-4'],
                          [zh ? '最新探测结果' : 'Latest probe result', 'px-3'], [zh ? '操作' : 'Actions', 'px-3 text-right whitespace-nowrap'],
                        ] as const).map(([lbl, cls]) => <th key={lbl} className={`py-3 ${cls}`}>{lbl}</th>)}
                      </>
                    )}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200/70 dark:divide-zinc-800/70">
                  {activeTab === 'interfaces' && paginatedItems.map((item: any, idx: number) => {
                    const maxUtil = toNullableNumber(item.max_util);
                    const sq = normQ(item.sample_quality), uq = normQ(item.utilization_quality, sq);
                    const er = toNullableNumber(item.error_rate_pps), dr = toNullableNumber(item.discard_rate_pps);
                    const e5 = toNullableNumber(item.errors_5m), d5 = toNullableNumber(item.discards_5m);
                    return (
                      <tr key={item.id || idx} className="hover:bg-cyan-50/30 dark:hover:bg-cyan-950/20 transition-colors text-slate-700 dark:text-zinc-200">
                        <td className="py-3 px-4 max-w-[200px]"><div className="truncate font-bold text-slate-900 dark:text-zinc-100" title={item.hostname}>{item.hostname}</div><div className="whitespace-nowrap font-mono text-[11px] text-slate-500">{item.ip_address}</div></td>
                        <td className="py-3 px-3 max-w-[170px]"><div className="truncate font-medium text-slate-700 dark:text-zinc-300" title={item.site_name}>{item.site_name}</div><div className="truncate text-[10px] uppercase tracking-wider text-slate-400" title={[item.vendor, item.role].filter(Boolean).join(' · ')}>{[item.vendor, item.role].filter(Boolean).join(' · ')}</div></td>
                        <td className="py-3 px-3 max-w-[240px]"><div className="whitespace-nowrap font-mono font-semibold text-cyan-700 dark:text-cyan-400">{item.interface_name}</div>{item.description && <div className="truncate text-[11px] text-slate-400" title={item.description}>{item.description}</div>}</td>
                        <td className="py-3 px-3 text-center whitespace-nowrap"><StatusPill status={item.oper_status} goodValues={['UP']} badValues={['DOWN']} pulse /><div className="mt-1 text-[9px] text-slate-400">{zh ? '管理' : 'Admin'} {item.admin_status || 'UNKNOWN'}</div></td>
                        <td className="py-3 px-3 text-right whitespace-nowrap font-mono font-medium text-slate-600 dark:text-zinc-400">{item.speed_str ?? NA}</td>
                        <td className="py-3 px-3 text-right whitespace-nowrap font-mono text-slate-800 dark:text-zinc-200"><div><span className="mr-1 text-[10px] text-slate-400">{zh ? '入' : 'In'}</span><span>{item.in_bps_str ?? NA}</span></div><div><span className="mr-1 text-[10px] text-slate-400">{zh ? '出' : 'Out'}</span><span>{item.out_bps_str ?? NA}</span></div></td>
                        <MeterCell value={maxUtil} quality={uq} language={language} warn={70} crit={85} lowBar="bg-emerald-500" midBar="bg-cyan-500" widthCls="w-24" mutedText="text-slate-700 dark:text-zinc-200" title={!item.utilization_eligible ? (zh ? '该逻辑、管理或未识别接口不纳入链路利用率统计。' : 'Logical, management and unclassified interfaces are excluded from link utilization statistics.') : undefined} />
                        <td className="py-3 px-3 text-center whitespace-nowrap font-mono">
                          <span className={er !== null && er > 0 ? 'font-bold text-rose-700 dark:text-rose-400' : 'text-slate-600 dark:text-zinc-300'}>E {formatPps(er)}</span>
                          <span className="block text-slate-500 dark:text-zinc-400">D {formatPps(dr)}</span>
                          {(e5 !== null || d5 !== null) && <span className="block text-[9px] text-slate-400">5m E {e5 === null ? NA : e5.toFixed(0)} / D {d5 === null ? NA : d5.toFixed(0)}</span>}
                        </td>
                        <td className="py-3 px-3 whitespace-nowrap text-[10px] font-bold" title={!item.utilization_eligible ? (zh ? '不纳入链路利用率统计' : 'Excluded from link utilization statistics') : maxUtil === null ? (zh ? '利用率暂不可评估' : 'Utilization not assessed') : item.advice}>
                          {!item.utilization_eligible ? <span className="text-slate-400">{zh ? '不统计' : 'NOT COUNTED'}</span> : maxUtil === null ? <span className="text-slate-500">{zh ? '未评估' : 'NOT ASSESSED'}</span> : item.alert_level === 'CRITICAL' ? <span className="text-rose-700 dark:text-rose-300">{zh ? '严重' : 'Critical'}</span> : item.alert_level === 'WARNING' ? <span className="text-amber-700 dark:text-amber-300">{zh ? '预警' : 'Warning'}</span> : NA}
                        </td>
                        <SampleTimeCell quality={sq} sampleTime={item.sample_time} language={language} title={item.speed == null && sq === 'PARTIAL' ? (zh ? '缺少接口物理速率，无法计算利用率；其他指标按样本情况显示。' : 'Interface speed is missing, so utilization cannot be calculated. Other metrics reflect their own sample quality.') : Object.values(item.metric_reason_codes || {}).join(', ')} />
                      </tr>
                    );
                  })}
                  {activeTab === 'devices' && paginatedItems.map((item: any, idx: number) => {
                    const cpu = toNullableNumber(item.cpu_usage), mem = toNullableNumber(item.memory_usage);
                    const sq = normQ(item.sample_quality);
                    const cq = normQ(item.metric_quality?.cpu_usage, sq), mq = normQ(item.metric_quality?.memory_usage, sq), tq = normQ(item.metric_quality?.temperature, sq);
                    const missing = cpu === null && mem === null;
                    const risk = normQ(item.risk_level, 'UNKNOWN');
                    const dispRisk = missing && risk === 'NORMAL' ? 'UNKNOWN' : risk;
                    const notAssessed = missing || ['NO_DATA', 'STALE', 'ERROR', 'AMBIGUOUS', 'UNKNOWN'].includes(dispRisk);
                    const advice = item.advice || (notAssessed ? (zh ? '资源样本不完整或设备状态不可评估' : 'Resource samples are incomplete or status is unknown') : '');
                    const meta = [item.vendor, item.platform, item.role].filter(Boolean).join(' · ');
                    return (
                      <tr key={item.id || idx} className="hover:bg-cyan-50/30 dark:hover:bg-cyan-950/20 transition-colors text-slate-700 dark:text-zinc-200">
                        <td className="py-3 px-4 max-w-[200px]"><div className="truncate font-bold text-slate-900 dark:text-zinc-100" title={item.hostname}>{item.hostname}</div><div className="whitespace-nowrap font-mono text-[11px] text-slate-500">{item.ip_address}</div></td>
                        <td className="py-3 px-3 max-w-[200px]"><div className="truncate text-slate-700 dark:text-zinc-300" title={item.site_name}>{item.site_name}</div><div className="truncate text-[10px] uppercase tracking-wider text-slate-400" title={meta}>{meta}</div></td>
                        <td className="py-3 px-3 text-center whitespace-nowrap"><StatusPill status={item.status} goodValues={['ONLINE']} badValues={['OFFLINE', 'DOWN', 'UNREACHABLE']} /></td>
                        <MeterCell value={cpu} quality={cq} language={language} warn={70} crit={85} lowBar="bg-cyan-500" />
                        <MeterCell value={mem} quality={mq} language={language} warn={75} crit={90} lowBar="bg-emerald-500" />
                        <td className="py-3 px-3 text-right whitespace-nowrap font-mono text-slate-600 dark:text-zinc-400">{item.temperature_str ?? NA}{!isCurrentQ(tq) && <span className="mt-0.5 block text-[9px] text-slate-400">{qLabel(tq, language)}</span>}</td>
                        <td className="py-3 px-4 max-w-[260px]"><div className="whitespace-nowrap text-[10px] font-bold">{notAssessed ? (dispRisk === 'NO_DATA' ? 'NO_DATA' : qLabel(dispRisk, language)) : dispRisk}</div>{advice && <div className="truncate text-[11px] text-slate-500 dark:text-zinc-400" title={advice}>{advice}</div>}</td>
                        <SampleTimeCell quality={sq} sampleTime={item.sample_time} language={language} title={Object.values(item.metric_reason_codes || {}).join(', ')} />
                      </tr>
                    );
                  })}
                  {activeTab === 'outbound' && paginatedItems.map((item: any, idx: number) => {
                    const enabled = !['disabled', 'false', '0'].includes(String(item.active_str || '').toLowerCase());
                    const status = item.status || 'UNKNOWN';
                    return (
                      <tr key={item.id || idx} className="hover:bg-cyan-50/30 dark:hover:bg-cyan-950/20 transition-colors text-slate-700 dark:text-zinc-200">
                        <td className="py-3 px-4 font-bold text-slate-900 dark:text-zinc-100">{item.name}</td>
                        <td className="py-3 px-3 font-medium text-slate-700 dark:text-zinc-300">{item.isp}</td>
                        <td className="py-3 px-3 font-mono text-cyan-700 dark:text-cyan-400">{item.target}</td>
                        <td className="py-3 px-3">{item.target_type}</td>
                        <td className="py-3 px-3 text-center"><span className={`rounded-full border px-2 py-0.5 text-[10px] font-bold ${enabled ? 'border-slate-200 bg-slate-50 text-slate-600 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-300' : 'border-slate-300 bg-slate-100 text-slate-500 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-400'}`}>{item.active_str || (zh ? '未知' : 'Unknown')}</span></td>
                        <td className="py-3 px-3 text-right font-mono">{fmtMetric(item.latency_ms, ' ms')}</td>
                        <td className="py-3 px-3 text-right font-mono text-slate-600 dark:text-zinc-400">{fmtMetric(item.packet_loss, '%')}</td>
                        <td className="py-3 px-3 text-right font-mono text-slate-600 dark:text-zinc-400">{fmtMetric(item.probe_failure_pct, '%')}</td>
                        {[item.attempts ?? item.attempt_count, item.measured_runs, item.packets_sent, item.packets_received, item.execution_error_count].map((v, i) => <td key={i} className="py-3 px-3 text-right font-mono">{fmtMetric(v, '', 0)}</td>)}
                        <SampleTimeCell quality={normQ(item.sample_quality)} sampleTime={item.sample_time} language={language} cls="py-3 px-3" />
                        <td className="py-3 px-4"><span className={`inline-flex rounded-full border px-2 py-0.5 text-xs font-semibold ${qClass(normQ(status))}`}>{status}</span></td>
                        <td className="py-3 px-3 text-[10px] text-slate-500 dark:text-zinc-400">{item.probe_status || 'UNKNOWN'}</td>
                        <td className="py-3 px-3 text-right whitespace-nowrap">
                          <div className="inline-flex items-center justify-end gap-1">
                            <button type="button" onClick={() => void openEditProbe(item)} title={zh ? '编辑探针' : 'Edit probe'} aria-label={zh ? `编辑探针 ${item.name}` : `Edit probe ${item.name}`} className="rounded-lg p-1.5 text-slate-500 hover:bg-cyan-50 hover:text-cyan-700 dark:text-zinc-400 dark:hover:bg-cyan-950/40 dark:hover:text-cyan-300 cursor-pointer"><Pencil size={13} /></button>
                            <button type="button" onClick={() => void deleteProbe(item)} disabled={deletingProbeId === String(item.id)} title={zh ? '删除探针' : 'Delete probe'} aria-label={zh ? `删除探针 ${item.name}` : `Delete probe ${item.name}`} className="rounded-lg p-1.5 text-slate-500 hover:bg-rose-50 hover:text-rose-600 dark:text-zinc-400 dark:hover:bg-rose-950/40 dark:hover:text-rose-400 disabled:opacity-50 cursor-pointer"><Trash2 size={13} /></button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </DataTable>
            )}
          </div>
          {items.length > 0 && (
            <Pagination currentPage={currentPage} totalItems={items.length} itemsPerPage={pageSize} onPageChange={setCurrentPage} onItemsPerPageChange={(size) => { setPageSize(size); setCurrentPage(1); }} language={language} itemLabel={zh ? '条报表记录' : 'records'} />
          )}
        </div>
      </div>
      <OutboundProbeModal open={probeModalOpen} language={language} initialTarget={editingProbe} onClose={() => setProbeModalOpen(false)} onSaved={(msg) => { setSuccessMessage(msg); void fetchData(); }} />
    </div>
  );
};

export default MonitoringReportsPage;
