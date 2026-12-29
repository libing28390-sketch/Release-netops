import React, { useEffect, useState, useCallback, useMemo, useRef } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { AnimatePresence, motion } from 'motion/react';
import { Database, Download, Eye, RefreshCw, Search, X, FileText, Copy, CheckCircle2, AlertTriangle, ChevronDown, ChevronUp, ChevronLeft, ChevronRight, CalendarDays, GitCompare, RotateCcw, Play } from 'lucide-react';
import Pagination from '../components/Pagination';
import PageHero from '../components/PageHero';
import { DataTable } from '../components/DataTable';
import { ActionButton, ActionIconButton } from '../components/ui/ActionIconButton';
import { MobileCard, MobileCardField, MobileCardList } from '../components/ui/MobileCardList';
import { TableActionCell, TableActionHeader } from '../components/ui/TableActionColumn';
import { useEscapeClose } from '../hooks/useEscapeClose';
import { useIsMobile } from '../hooks/useIsMobile';
import { authHeaders } from '../api/http';
import { fetchAllPaginatedItems } from '../utils/pagination';
import { buildBackupRunExportData } from './configBackupExport';

interface LatestBackup {
  id: string; device_id: string; hostname: string; ip_address: string; vendor: string; platform: string; device_status: string;
  trigger: string; timestamp: string; size: number; config_type?: string; has_unsaved_changes?: boolean | number; unsaved_diff_summary?: string;
  raw_hash?: string; normalized_hash?: string; line_count?: number; section_count?: number; integrity_status?: string; lifecycle_status?: string;
}
interface BackupRun {
  id: string; trigger: string; author: string; status: string; started_at: string; finished_at?: string | null;
  total_devices: number; success_count: number; failed_count: number; skipped_count: number; error_message?: string;
  site_summary?: Array<{ site: string; total: number; success: number; failed: number; skipped: number; unknown: number }>;
}
interface BackupRunDevice {
  id: string; device_id?: string | null; hostname: string; ip_address: string; platform: string; site?: string; status: string;
  reason?: string; detail?: string; snapshot_id?: string | null; started_at?: string; finished_at?: string | null; duration_ms?: number | null;
}
type DetailStatusFilter = 'all' | 'success' | 'failed' | 'unknown' | 'skipped' | 'abnormal';
interface ConfigBackupTabProps {
  t: (key: string) => string; language: string; isTakingSnapshot: boolean;
  onBackupAllOnline: () => Promise<void> | void; onBackupDevice: (deviceId: string) => Promise<void>;
  onNavigateToDiff: (deviceId: string) => void; showToast: (msg: string, type?: 'success' | 'error' | 'info') => void; activeRunId?: string | null;
}
interface StorageStatus {
  backend: 'local' | 's3' | string; provider: string; endpoint: string; bucket: string; status: 'ready' | 'degraded' | string;
  health_ok: boolean; health_message: string; checked_at: string; configuration_source: string;
  counts: { ready: number; pending: number; error: number; legacy: number; spool: number };
  recent_errors: Array<{ kind: string; id: string; message: string; updated_at: string }>;
}

const copyTextToClipboard = async (text: string): Promise<boolean> => {
  if (window.isSecureContext && navigator.clipboard?.writeText) { try { await navigator.clipboard.writeText(text); return true; } catch { /* fallback */ } }
  const ta = Object.assign(document.createElement('textarea'), { value: text });
  ta.setAttribute('readonly', ''); ta.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0';
  document.body.appendChild(ta);
  try { ta.focus(); ta.select(); ta.setSelectionRange(0, text.length); return document.execCommand('copy'); }
  catch { return false; } finally { document.body.removeChild(ta); }
};

const parseIsoDate = (ts?: string | null): Date | null => {
  if (!ts) return null;
  let s = String(ts).trim();
  if (!s) return null;
  if (s.includes('T') && !s.endsWith('Z') && !/[+-]\d{2}:?\d{2}$/.test(s)) s += 'Z';
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? null : d;
};
const formatSize = (size: number) => (!size ? '--' : size >= 1048576 ? `${(size / 1048576).toFixed(1)} MB` : size >= 1024 ? `${(size / 1024).toFixed(1)} KB` : `${size} B`);

export const DateRangeCalendar: React.FC<{ start: string; end: string; today: string; zh: boolean; onChange: (start: string, end: string) => void }> = ({ start, end, today, zh, onChange }) => {
  const [viewMonth, setViewMonth] = useState((start || end || today).slice(0, 7));
  const [selectingEnd, setSelectingEnd] = useState(Boolean(start && !end));
  const [year, month] = viewMonth.split('-').map(Number);
  const firstDay = new Date(year, month - 1, 1).getDay(), daysInMonth = new Date(year, month, 0).getDate();
  const cells = Array.from({ length: Math.ceil((firstDay + daysInMonth) / 7) * 7 }, (_, i) => { const d = i - firstDay + 1; return d > 0 && d <= daysInMonth ? `${year}-${String(month).padStart(2, '0')}-${String(d).padStart(2, '0')}` : ''; });
  const monthLabel = new Date(year, month - 1, 1).toLocaleDateString(zh ? 'zh-CN' : 'en-US', { year: 'numeric', month: 'long' });
  const moveMonth = (off: number) => { const n = new Date(year, month - 1 + off, 1); setViewMonth(`${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, '0')}`); };
  const chooseDay = (key: string) => {
    if (!key || key > today) return;
    if (!start || (start && end) || !selectingEnd) { onChange(key, ''); setSelectingEnd(true); return; }
    onChange(key < start ? key : start, key < start ? start : key); setSelectingEnd(false);
  };
  const quickStart = (days: number) => { const d = new Date(`${today}T00:00:00`); d.setDate(d.getDate() - days + 1); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
  const weekdays = zh ? ['日', '一', '二', '三', '四', '五', '六'] : ['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa'];
  return (
    <div role="group" aria-label={zh ? '日期范围选择' : 'Date range selection'} className="mt-3 rounded-2xl border border-[var(--ui-border)] bg-[var(--ui-surface-muted)] p-2.5 sm:p-3 text-[var(--ui-fg)]">
      <div className="flex items-center justify-between">
        <button type="button" onClick={() => moveMonth(-1)} className="min-h-9 min-w-9 rounded-lg p-1.5 text-[var(--ui-fg-muted)] hover:bg-[var(--ui-surface)] hover:text-[var(--ui-accent)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)]" aria-label={zh ? '上个月' : 'Previous month'}><ChevronLeft size={14} /></button>
        <span aria-live="polite" aria-atomic="true" className="text-xs font-bold text-[var(--ui-fg)]">{monthLabel}</span>
        <button type="button" disabled={viewMonth >= today.slice(0, 7)} onClick={() => moveMonth(1)} className="min-h-9 min-w-9 rounded-lg p-1.5 text-[var(--ui-fg-muted)] hover:bg-[var(--ui-surface)] hover:text-[var(--ui-accent)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)] disabled:cursor-default disabled:opacity-25" aria-label={zh ? '下个月' : 'Next month'}><ChevronRight size={14} /></button>
      </div>
      <div className="mt-2 grid grid-cols-7 gap-0.5 text-center text-[10px] font-semibold text-[var(--ui-fg-subtle)] sm:gap-1">{weekdays.map((l) => <span key={l} className="py-1">{l}</span>)}</div>
      <div className="grid grid-cols-7 gap-0.5 text-center sm:gap-1">
        {cells.map((key, idx) => {
          const disabled = !key || key > today, selected = key === start || key === end, inRange = Boolean(key && start && end && key > start && key < end);
          const dateLabel = key ? new Date(`${key}T00:00:00`).toLocaleDateString(zh ? 'zh-CN' : 'en-US', { year: 'numeric', month: 'long', day: 'numeric' }) : undefined;
          return <button key={`${key}-${idx}`} type="button" disabled={disabled} onClick={() => chooseDay(key)} aria-label={dateLabel} aria-current={key === today ? 'date' : undefined} aria-pressed={selected} className={`min-h-8 min-w-0 rounded-lg px-0 text-[11px] transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)] sm:min-h-9 sm:text-xs ${disabled ? 'cursor-default text-[var(--ui-fg-subtle)] opacity-40' : selected ? 'bg-[var(--ui-accent)] font-bold text-white shadow-sm' : inRange ? 'bg-[var(--ui-accent-subtle)] text-[var(--ui-accent)]' : 'text-[var(--ui-fg)] hover:bg-[var(--ui-surface)] hover:text-[var(--ui-accent)]'}`}>{key ? Number(key.slice(-2)) : ''}</button>;
        })}
      </div>
      <div className="mt-3 flex flex-wrap gap-1.5 border-t border-[var(--ui-border)] pt-2">
        {[7, 30, 90].map((d) => <button key={d} type="button" aria-pressed={start === quickStart(d) && end === today} onClick={() => { const s = quickStart(d); onChange(s, today); setViewMonth(s.slice(0, 7)); setSelectingEnd(false); }} className="min-h-9 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 py-1 text-xs font-semibold text-[var(--ui-accent)] shadow-sm hover:bg-[var(--ui-surface-muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)]">{zh ? `近${d}天` : `Last ${d}d`}</button>)}
        <button type="button" onClick={() => { onChange('', ''); setSelectingEnd(false); }} className="ml-auto min-h-9 rounded-lg px-2.5 py-1 text-xs font-semibold text-[var(--ui-fg-muted)] hover:bg-[var(--ui-surface)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)]">{zh ? '清除' : 'Clear'}</button>
      </div>
    </div>
  );
};

const ConfigBackupTab: React.FC<ConfigBackupTabProps> = ({ language, isTakingSnapshot, onBackupAllOnline, onBackupDevice, onNavigateToDiff, showToast, activeRunId }) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const requestedRunId = searchParams.get('run_id') || '', requestedSite = searchParams.get('site') || 'all', requestedStatus = searchParams.get('status') || 'all';
  const [runs, setRuns] = useState<BackupRun[]>([]);
  const [historyRuns, setHistoryRuns] = useState<BackupRun[]>([]);
  const [runsTotal, setRunsTotal] = useState(0);
  const [runsPage, setRunsPage] = useState(1);
  const runsPageSize = 10;
  const [backupStartDate, setBackupStartDate] = useState('');
  const [backupEndDate, setBackupEndDate] = useState('');
  const [dateDraftStart, setDateDraftStart] = useState('');
  const [dateDraftEnd, setDateDraftEnd] = useState('');
  const [dateRangeOpen, setDateRangeOpen] = useState(false);
  const dateRangeTriggerRef = useRef<HTMLButtonElement>(null);
  const closeDateRange = useCallback(() => { setDateRangeOpen(false); window.requestAnimationFrame(() => dateRangeTriggerRef.current?.focus()); }, []);
  useEscapeClose(dateRangeOpen, closeDateRange);
  const [showHistory, setShowHistory] = useState(true);
  const localToday = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  const backupDateQuery = backupStartDate && backupEndDate ? `${backupStartDate} ~ ${backupEndDate}` : backupStartDate || backupEndDate;

  const [runsLoading, setRunsLoading] = useState(false);
  const [selectedRun, setSelectedRun] = useState<{ run: BackupRun; devices: BackupRunDevice[]; total: number; page: number; page_size: number } | null>(null);
  const [runDetailsLoading, setRunDetailsLoading] = useState(false);
  const [detailSiteFilter, setDetailSiteFilter] = useState('all');
  const [detailStatusFilter, setDetailStatusFilter] = useState<DetailStatusFilter>('all');
  const [detailSearch, setDetailSearch] = useState('');
  const [loadedDetailFilters, setLoadedDetailFilters] = useState({ site: 'all', status: 'all' as DetailStatusFilter, search: '' });
  const [detailPage, setDetailPage] = useState(1);
  const [detailPageSize, setDetailPageSize] = useState(10);
  const [detailExpanded, setDetailExpanded] = useState(false);
  const detailRequestRef = useRef<AbortController | null>(null);
  const openedRunFromQueryRef = useRef('');
  const [storageStatus, setStorageStatus] = useState<StorageStatus | null>(null);
  const [storageStatusLoading, setStorageStatusLoading] = useState(false);
  const [storageExpanded, setStorageExpanded] = useState(false);
  const [showAllSites, setShowAllSites] = useState(false);
  const [retryRunId, setRetryRunId] = useState<string | null>(null);
  const [retrying, setRetrying] = useState(false);
  const [backingUpDeviceId, setBackingUpDeviceId] = useState<string | null>(null);
  const [progress, setProgress] = useState<{ total: number; done: number; success: number; failed: number; finished: boolean } | null>(null);
  const pollRef = useRef<number | null>(null);
  const [viewSnapshot, setViewSnapshot] = useState<LatestBackup | null>(null);
  const [viewContent, setViewContent] = useState('');
  const [viewSearch, setViewSearch] = useState('');
  const [viewLoading, setViewLoading] = useState(false);
  const effectiveActiveRunId = retryRunId || activeRunId || null;

  const formatTime = useCallback((ts: string) => { if (!ts) return '--'; const d = parseIsoDate(ts); return d ? d.toLocaleString(zh ? 'zh-CN' : 'en-US', { hour12: false }) : ts; }, [zh]);

  const loadStorageStatus = useCallback(async () => {
    setStorageStatusLoading(true);
    try { const r = await fetch('/api/storage/status', { headers: authHeaders() }); if (!r.ok) throw new Error(`HTTP ${r.status}`); setStorageStatus(await r.json() as StorageStatus); }
    catch { setStorageStatus(null); } finally { setStorageStatusLoading(false); }
  }, []);

  const loadBackupRuns = useCallback(async () => {
    setRunsLoading(true);
    try {
      const headers = authHeaders(), params = new URLSearchParams({ page: String(runsPage), page_size: String(runsPageSize) });
      if (backupStartDate) params.set('start_date', backupStartDate);
      if (backupEndDate) params.set('end_date', backupEndDate);
      const r = await fetch(`/api/configs/backup-runs?${params}`, { headers });
      if (!r.ok) throw new Error('Failed');
      const data = await r.json(), items = data.items || [];
      setHistoryRuns(items);
      if (runsPage === 1 && !backupStartDate && !backupEndDate) setRuns(items);
      setRunsTotal(data.total || 0);
    } catch { showToast(zh ? '备份批次加载失败' : 'Failed to load backup batches', 'error'); }
    finally { setRunsLoading(false); }
  }, [backupStartDate, backupEndDate, runsPage, zh, showToast]);

  useEffect(() => {
    if (!effectiveActiveRunId) { if (pollRef.current) { window.clearInterval(pollRef.current); pollRef.current = null; } setProgress(null); return; }
    const poll = async () => {
      if (typeof document !== 'undefined' && document.hidden) return;
      try {
        const r = await fetch(`/api/configs/run-now/${effectiveActiveRunId}/progress`, { headers: authHeaders() });
        if (!r.ok) return;
        const p = await r.json(); setProgress(p);
        if (p.finished && pollRef.current) { window.clearInterval(pollRef.current); pollRef.current = null; void loadBackupRuns(); }
      } catch { /* ignore */ }
    };
    void poll();
    pollRef.current = window.setInterval(poll, 1500);
    return () => { if (pollRef.current) { window.clearInterval(pollRef.current); pollRef.current = null; } };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [effectiveActiveRunId]);

  useEffect(() => { if (progress?.finished) { const t = window.setTimeout(() => { setProgress(null); setRetryRunId(null); }, 8000); return () => window.clearTimeout(t); } }, [progress?.finished]);

  const loadBackupRunDetails = async (runId: string, filters: { site?: string; status?: DetailStatusFilter; search?: string; page?: number; pageSize?: number } = {}) => {
    setRunDetailsLoading(true);
    const applied = { site: filters.site ?? detailSiteFilter, status: filters.status ?? detailStatusFilter, search: filters.search ?? detailSearch };
    let controller: AbortController | null = null;
    try {
      detailRequestRef.current?.abort(); controller = new AbortController(); detailRequestRef.current = controller;
      const params = new URLSearchParams({ site: applied.site, status: applied.status, search: applied.search, page: String(filters.page ?? detailPage), page_size: String(filters.pageSize ?? detailPageSize) });
      const r = await fetch(`/api/configs/backup-runs/${encodeURIComponent(runId)}?${params}`, { headers: authHeaders(), signal: controller.signal });
      if (!r.ok) throw new Error('Failed');
      setSelectedRun(await r.json()); setLoadedDetailFilters(applied);
    } catch (e) { if (!(e instanceof DOMException && e.name === 'AbortError')) showToast(zh ? '备份批次详情加载失败' : 'Failed to load backup batch details', 'error'); }
    finally { if (detailRequestRef.current === controller) setRunDetailsLoading(false); }
  };

  const openBackupRunDetails = (runId: string, site = 'all', status: DetailStatusFilter = 'all') => {
    setDetailSiteFilter(site); setDetailStatusFilter(status); setDetailSearch(''); setDetailPage(1); setDetailExpanded(true);
    void loadBackupRunDetails(runId, { site, status, search: '', page: 1, pageSize: detailPageSize });
  };

  useEffect(() => {
    if (!requestedRunId || openedRunFromQueryRef.current === requestedRunId) return;
    openedRunFromQueryRef.current = requestedRunId;
    const validStatus: DetailStatusFilter =
      requestedStatus === 'failed' || requestedStatus === 'unknown' || requestedStatus === 'success' || requestedStatus === 'skipped' || requestedStatus === 'abnormal'
        ? requestedStatus
        : 'all';
    openBackupRunDetails(requestedRunId, requestedSite, validStatus);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [requestedRunId, requestedSite, requestedStatus]);

  const applyDetailFilter = (next: { site?: string; status?: DetailStatusFilter; search?: string; page?: number; pageSize?: number }, options: { expand?: boolean } = {}) => {
    if (!selectedRun) return;
    const site = next.site ?? detailSiteFilter, status = next.status ?? (next.site != null ? 'all' : detailStatusFilter);
    const searchVal = next.search ?? detailSearch, pageVal = next.page ?? 1, expanded = options.expand ?? detailExpanded;
    const pageSizeVal = expanded ? (next.pageSize ?? detailPageSize) : 1;
    setDetailExpanded(expanded); setDetailSiteFilter(site); setDetailStatusFilter(status); setDetailSearch(searchVal); setDetailPage(pageVal);
    if (expanded && next.pageSize != null) setDetailPageSize(pageSizeVal);
    void loadBackupRunDetails(selectedRun.run.id, { site, status, search: searchVal, page: pageVal, pageSize: pageSizeVal });
  };

  const closeBackupRunDetails = () => { detailRequestRef.current?.abort(); detailRequestRef.current = null; setSelectedRun(null); setDetailExpanded(false); };
  useEffect(() => { void loadBackupRuns(); void loadStorageStatus(); }, [loadBackupRuns, loadStorageStatus]);

  const handleView = async (item: LatestBackup) => {
    setViewSnapshot(item); setViewContent(''); setViewSearch(''); setViewLoading(true);
    try { const r = await fetch(`/api/configs/snapshots/${item.id}/content`, { headers: authHeaders() }); if (!r.ok) throw new Error('Failed'); setViewContent((await r.json()).content || ''); }
    catch { showToast(zh ? '加载配置内容失败' : 'Failed to load config', 'error'); } finally { setViewLoading(false); }
  };
  const handleViewBackupDevice = async (d: BackupRunDevice) => {
    if (!d.snapshot_id) { showToast(zh ? '该设备没有可查看的备份内容' : 'No backup content is available for this device', 'info'); return; }
    await handleView({ id: d.snapshot_id, device_id: d.device_id || '', hostname: d.hostname, ip_address: d.ip_address, vendor: '', platform: d.platform, device_status: 'unknown', trigger: 'backup-run', timestamp: d.started_at || selectedRun?.run.started_at || '', size: 0 });
  };
  const handleDownload = async (item: LatestBackup) => {
    try {
      const r = await fetch(`/api/configs/snapshots/${encodeURIComponent(item.id)}/download`, { headers: authHeaders() });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const blob = await r.blob();
      const safeHost = String(item.hostname || 'config').replace(/[^A-Za-z0-9._-]+/g, '_').replace(/^[._]+|[._]+$/g, '') || 'config';
      const ts = new Date().toISOString().replace(/[-:]/g, '').replace('T', '_').slice(0, 15);
      const url = URL.createObjectURL(blob);
      const a = Object.assign(document.createElement('a'), { href: url, download: `${safeHost}_${ts}.cfg` });
      document.body.appendChild(a); a.click(); document.body.removeChild(a);
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch { showToast(zh ? '下载配置文件失败' : 'Failed to download config file', 'error'); }
  };
  const handleRetryFailed = async (runId: string) => {
    setRetrying(true);
    try {
      const r = await fetch(`/api/configs/backup-runs/${encodeURIComponent(runId)}/retry-failed`, { method: 'POST', headers: authHeaders() });
      if (!r.ok) {
        const err = await r.json().catch(() => ({}));
        throw new Error(String(err?.detail || `HTTP ${r.status}`));
      }
      const data = await r.json();
      setRetryRunId(String(data.run_id || ''));
      showToast(zh ? `已触发重试 ${data.device_count || 0} 台异常设备` : `Started retry for ${data.device_count || 0} device(s)`, 'info');
      closeBackupRunDetails();
      void loadBackupRuns();
    } catch (e) {
      showToast(e instanceof Error ? e.message : (zh ? '重试失败' : 'Retry failed'), 'error');
    } finally { setRetrying(false); }
  };
  const handleSingleBackup = async (deviceId?: string | null) => {
    if (!deviceId) return;
    setBackingUpDeviceId(deviceId);
    try { await onBackupDevice(deviceId); void loadBackupRuns(); }
    finally { setBackingUpDeviceId(null); }
  };
  const handleCopy = async () => { if (!viewContent) return; const ok = await copyTextToClipboard(viewContent); showToast(ok ? (zh ? '已复制到剪贴板' : 'Copied') : (zh ? '复制失败' : 'Copy failed'), ok ? 'success' : 'error'); };
  const closeView = () => { setViewSnapshot(null); setViewContent(''); setViewSearch(''); };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      if (viewSnapshot) { e.preventDefault(); closeView(); }
      else if (selectedRun) { e.preventDefault(); closeBackupRunDetails(); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [selectedRun, viewSnapshot]);

  const viewLines = useMemo(() => (viewContent ? viewContent.split('\n') : []), [viewContent]);
  const viewQuery = viewSearch.trim().toLowerCase();
  const matchedViewLines = useMemo(() => {
    if (!viewQuery) return null;
    return viewLines.map((text, idx) => ({ num: idx + 1, text })).filter((row) => row.text.toLowerCase().includes(viewQuery));
  }, [viewLines, viewQuery]);
  const usePlainPre = !viewQuery && viewLines.length > 2000;
  const storageNeedsAttention = Boolean(storageStatus && (!storageStatus.health_ok || storageStatus.status === 'degraded' || storageStatus.counts.pending > 0 || storageStatus.counts.error > 0));
  const showStorageDetail = storageExpanded || storageNeedsAttention;

  const latestRun = runs[0] || null;
  const latestTotal = Number(latestRun?.total_devices || 0), latestOk = Number(latestRun?.success_count || 0), latestFail = Number(latestRun?.failed_count || 0), latestSkip = Number(latestRun?.skipped_count || 0);
  const latestRate = latestTotal > 0 ? Math.round((latestOk / latestTotal) * 100) : null;
  const sortedSiteSummaries = useMemo(() => {
    const list = latestRun?.site_summary || [];
    return [...list].sort((a, b) => {
      const attDiff = (Number(b.failed || 0) + Number(b.unknown || 0)) - (Number(a.failed || 0) + Number(a.unknown || 0));
      if (attDiff !== 0) return attDiff;
      return a.site.localeCompare(b.site);
    });
  }, [latestRun?.site_summary]);
  const visibleSiteSummaries = showAllSites ? sortedSiteSummaries : sortedSiteSummaries.slice(0, 6);
  const selectedRunSiteGroups = selectedRun ? Object.entries(selectedRun.devices.reduce<Record<string, BackupRunDevice[]>>((g, d) => { (g[d.site || 'Unassigned'] ||= []).push(d); return g; }, {})).sort(([a], [b]) => a.localeCompare(b)) : [];
  const selectedRunSiteSummaries = selectedRun?.run.site_summary || [];
  const selectedRunSiteSummary = detailSiteFilter === 'all' ? null : selectedRunSiteSummaries.find((s) => s.site === detailSiteFilter) || null;
  const detailSummary = selectedRunSiteSummary || { total: Number(selectedRun?.run.total_devices || 0), success: Number(selectedRun?.run.success_count || 0), failed: Number(selectedRun?.run.failed_count || 0), skipped: Number(selectedRun?.run.skipped_count || 0), unknown: selectedRunSiteSummaries.reduce((sum, s) => sum + Number(s.unknown || 0), 0) };
  const detailStatusCounts: Record<DetailStatusFilter, number> = { all: detailSummary.total, abnormal: detailSummary.failed + detailSummary.unknown, failed: detailSummary.failed, unknown: detailSummary.unknown, success: detailSummary.success, skipped: detailSummary.skipped };

  const exportBackupRuns = useCallback(async () => {
    const params = new URLSearchParams();
    if (backupStartDate) params.set('start_date', backupStartDate);
    if (backupEndDate) params.set('end_date', backupEndDate);
    return buildBackupRunExportData(await fetchAllPaginatedItems<BackupRun>('/api/configs/backup-runs', params), zh ? 'zh' : 'en', formatTime);
  }, [backupStartDate, backupEndDate, zh, formatTime]);

  const exportBackupRunDetails = useCallback(async () => {
    if (!selectedRun?.run.id) throw new Error('Select a backup batch before exporting its details');
    const devices = await fetchAllPaginatedItems<BackupRunDevice>(`/api/configs/backup-runs/${encodeURIComponent(selectedRun.run.id)}`, new URLSearchParams(loadedDetailFilters), 100, { itemsKey: 'devices' });
    return {
      headers: zh ? ['站点', '设备', '平台', 'IP', '结果', '原因', '详细说明', '耗时'] : ['Site', 'Device', 'Platform', 'IP', 'Result', 'Reason', 'Detail', 'Duration'],
      rows: devices.map((d) => [d.site || (zh ? '未分配' : 'Unassigned'), d.hostname || '--', d.platform || '--', d.ip_address || '--', d.status === 'success' ? (zh ? '成功' : 'Success') : d.status === 'failed' ? (zh ? '失败' : 'Failed') : d.status === 'skipped' ? (zh ? '跳过' : 'Skipped') : (zh ? '未知' : 'Unknown'), d.reason || '--', d.detail || '--', d.duration_ms != null ? `${d.duration_ms} ms` : '--']),
    };
  }, [selectedRun?.run.id, loadedDetailFilters, zh]);

  return (
    <div className="flex flex-col h-full overflow-hidden">
      <PageHero
        icon={Database} title={zh ? '备份中心' : 'Backup Center'}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" onClick={() => navigate('/config/schedule')} className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-black/10 bg-white px-3 text-xs font-semibold text-[#0e7490] hover:bg-cyan-50 cursor-pointer">
              <CalendarDays size={13} />{zh ? '备份策略' : 'Policies'}
            </button>
            <button type="button" onClick={async () => { await onBackupAllOnline(); void loadBackupRuns(); void loadStorageStatus(); }} disabled={isTakingSnapshot} className="inline-flex h-9 items-center justify-center gap-1.5 rounded-xl bg-[#06b6d4] px-3.5 text-xs font-semibold text-white shadow-sm transition hover:bg-[#0891b2] disabled:cursor-not-allowed disabled:opacity-45 cursor-pointer">
              {isTakingSnapshot ? <RefreshCw size={13} className="animate-spin" /> : <Database size={13} />}{zh ? '备份全部在线设备' : 'Backup All Online'}
            </button>
          </div>
        }
      />
      <div className="flex-1 overflow-auto px-3 py-3 sm:px-6 sm:py-3.5 space-y-3">
        {progress && (
          <div className={`flex flex-wrap items-center justify-between gap-3 rounded-2xl border px-4 py-2.5 ${progress.finished && progress.failed > 0 ? 'border-amber-200 bg-amber-50/70' : progress.finished ? 'border-emerald-200 bg-emerald-50/70' : 'border-cyan-200 bg-cyan-50/70'}`}>
            <div className="flex items-center gap-2">{progress.finished && progress.failed === 0 ? <CheckCircle2 size={15} className="text-emerald-600" /> : progress.finished ? <AlertTriangle size={15} className="text-amber-600" /> : <RefreshCw size={15} className="animate-spin text-cyan-600" />}<span className="text-xs font-semibold text-[#164e63]">{progress.finished ? (zh ? '最近批次已完成' : 'Latest batch completed') : (zh ? '备份正在执行' : 'Backup in progress')}</span></div>
            <span className="text-xs text-black/50">{progress.done}/{progress.total} {zh ? '设备' : 'devices'} · {progress.success} {zh ? '成功' : 'success'} · {progress.failed} {zh ? '失败' : 'failed'}</span>
          </div>
        )}

        <div className="rounded-2xl border border-black/5 bg-white shadow-[0_8px_20px_rgba(11,35,64,0.04)]">
          <div className="flex flex-wrap items-center gap-x-5 gap-y-2 px-4 py-2.5 text-xs">
            <div className="flex items-center gap-2 min-w-0">
              <CalendarDays size={14} className="shrink-0 text-cyan-600" />
              <span className="text-[10px] font-bold uppercase tracking-wider text-black/40">{zh ? '最近批次' : 'Latest'}</span>
              <span className="font-bold text-[#164e63] tabular-nums">{latestRun ? formatTime(latestRun.started_at) : '--'}</span>
              {latestRun && <span className="hidden sm:inline text-[11px] text-black/45">({latestRun.trigger || '--'})</span>}
            </div>
            <div className="hidden sm:block h-4 w-px bg-black/10" />
            <div className="flex items-center gap-1.5">
              <CheckCircle2 size={14} className="shrink-0 text-emerald-600" />
              <span className="text-[10px] font-bold uppercase tracking-wider text-black/40">{zh ? '完成率' : 'Rate'}</span>
              <span className="font-bold text-emerald-600 tabular-nums">{latestRate == null ? '--' : `${latestRate}%`}</span>
              <span className="text-[11px] text-black/45 tabular-nums">({latestOk}/{latestTotal})</span>
            </div>
            <div className="hidden sm:block h-4 w-px bg-black/10" />
            <div className="flex items-center gap-1.5">
              <AlertTriangle size={14} className={`shrink-0 ${latestFail > 0 ? 'text-red-500' : 'text-amber-500/70'}`} />
              <span className="text-[10px] font-bold uppercase tracking-wider text-black/40">{zh ? '异常' : 'Failed'}</span>
              <span className={`font-bold tabular-nums ${latestFail > 0 ? 'text-red-600' : 'text-slate-700'}`}>{latestFail}</span>
              <span className="text-[11px] text-black/45 tabular-nums">· {latestSkip} {zh ? '跳过' : 'skip'}</span>
            </div>
            <div className="hidden sm:block h-4 w-px bg-black/10" />
            <div className="flex items-center gap-1.5">
              <Database size={14} className="shrink-0 text-violet-500" />
              <span className="text-[10px] font-bold uppercase tracking-wider text-black/40">{zh ? '批次' : 'Batches'}</span>
              <span className="font-bold text-[#164e63] tabular-nums">{runsTotal}</span>
            </div>
            <div className="ml-auto flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => setStorageExpanded((v) => !v)}
                aria-expanded={showStorageDetail}
                className={`inline-flex h-7 items-center gap-1.5 rounded-full border px-2.5 text-[11px] font-semibold transition cursor-pointer ${storageNeedsAttention ? 'border-amber-200 bg-amber-50 text-amber-700 hover:bg-amber-100/70' : 'border-emerald-200/80 bg-emerald-50/70 text-emerald-700 hover:bg-emerald-100/60'}`}
              >
                {storageNeedsAttention ? <AlertTriangle size={12} className="shrink-0 text-amber-600" /> : <CheckCircle2 size={12} className="shrink-0 text-emerald-600" />}
                <span>
                  {storageStatusLoading
                    ? (zh ? '检查存储…' : 'Checking…')
                    : storageStatus
                      ? `${storageStatus.backend === 's3' ? 'S3' : (zh ? '本地存储' : 'Local')} · ${!storageStatus.health_ok ? (zh ? '连接失败' : 'Unreachable') : storageStatus.counts.error > 0 ? (zh ? `${storageStatus.counts.error} 失败` : `${storageStatus.counts.error} err`) : storageStatus.counts.pending > 0 ? (zh ? `${storageStatus.counts.pending} 待传` : `${storageStatus.counts.pending} pending`) : (zh ? `正常 ${storageStatus.counts.ready}` : `OK ${storageStatus.counts.ready}`)}`
                      : (zh ? '存储不可用' : 'Storage N/A')}
                </span>
                {showStorageDetail ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
              </button>
              <button type="button" onClick={() => void loadStorageStatus()} disabled={storageStatusLoading} title={zh ? '检查存储状态' : 'Check storage status'} className="inline-flex h-7 w-7 items-center justify-center rounded-full border border-black/10 bg-white text-[#0e7490] hover:bg-cyan-50 disabled:opacity-50 cursor-pointer"><RefreshCw size={11} className={storageStatusLoading ? 'animate-spin' : ''} /></button>
            </div>
          </div>
          {storageStatus && showStorageDetail && (
            <div className={`border-t px-4 py-2.5 ${storageNeedsAttention ? 'border-amber-200/80 bg-amber-50/50' : 'border-black/5 bg-slate-50/60'}`}>
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
                {([
                  [storageStatus.backend === 's3' ? (zh ? '已存入 S3' : 'Stored in S3') : (zh ? '已存储' : 'Stored'), storageStatus.counts.ready, 'text-emerald-700'],
                  [zh ? '上传待处理' : 'Pending', storageStatus.counts.pending, 'text-cyan-700'],
                  [zh ? '上传失败' : 'Failed', storageStatus.counts.error, 'text-rose-700'],
                  [zh ? '旧版本地' : 'Legacy', storageStatus.counts.legacy, 'text-slate-600'],
                  [zh ? '暂存副本' : 'Spool', storageStatus.counts.spool, 'text-amber-700'],
                ] as const).map(([l, c, tone]) => <div key={l} className="rounded-xl border border-black/5 bg-white/90 px-3 py-1.5"><p className="text-[10px] font-semibold text-black/40">{l}</p><p className={`mt-0.5 text-sm font-bold tabular-nums ${tone}`}>{c}</p></div>)}
              </div>
              {(!storageStatus.health_ok || storageStatus.recent_errors.length > 0) && (
                <div className="mt-2 rounded-xl border border-amber-200/80 bg-white/80 px-3 py-1.5 text-[10px] text-amber-800">
                  <p className="font-semibold">{storageStatus.health_message}</p>
                  {storageStatus.recent_errors.slice(0, 3).map((e) => <p key={`${e.kind}-${e.id}`} className="mt-0.5 truncate">{e.kind}/{e.id}: {e.message}</p>)}
                </div>
              )}
            </div>
          )}
        </div>

        <div className="rounded-2xl border border-black/5 bg-white px-4 py-3 shadow-[0_8px_20px_rgba(11,35,64,0.04)]">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-black/40">{zh ? '按 Site 汇总最近批次' : 'LATEST BATCH BY SITE'}</p>
              <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-black/50">{sortedSiteSummaries.length} {zh ? '个 Site' : 'sites'}</span>
            </div>
            {sortedSiteSummaries.length > 6 && (
              <button type="button" onClick={() => setShowAllSites((v) => !v)} className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-semibold text-[#0e7490] hover:bg-cyan-50 cursor-pointer">
                {showAllSites ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
                {showAllSites ? (zh ? '收起' : 'Collapse') : (zh ? `展开全部 ${sortedSiteSummaries.length} 个 Site` : `Show all ${sortedSiteSummaries.length} sites`)}
              </button>
            )}
          </div>
          <div className="mt-2.5 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-6">
            {visibleSiteSummaries.length ? visibleSiteSummaries.map((site) => {
              const rate = site.total > 0 ? Math.round((site.success / site.total) * 100) : 0, att = site.failed + site.unknown;
              return (
                <button
                  type="button"
                  key={site.site}
                  onClick={() => latestRun && openBackupRunDetails(latestRun.id, site.site, att > 0 ? 'abnormal' : 'all')}
                  className={`w-full rounded-xl border p-2.5 text-left transition hover:shadow-xs cursor-pointer ${site.failed > 0 ? 'border-red-200 bg-red-50/60' : site.unknown > 0 ? 'border-amber-200 bg-amber-50/60' : 'border-emerald-100 bg-emerald-50/45'}`}
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="truncate text-xs font-bold text-[#164e63]" title={site.site === 'Unassigned' && zh ? '未分配 Site' : site.site}>{site.site === 'Unassigned' && zh ? '未分配 Site' : site.site}</span>
                    <span className="shrink-0 text-[10px] font-semibold text-black/45 tabular-nums">{site.total}</span>
                  </div>
                  <div className="mt-1.5 flex items-center gap-1.5 text-[10px] font-semibold tabular-nums">
                    <span className="text-emerald-700">{site.success}</span>
                    <span className="text-black/20">/</span>
                    <span className={site.failed > 0 ? 'text-red-600' : 'text-black/35'}>{site.failed}</span>
                    <span className="text-black/20">/</span>
                    <span className={site.unknown > 0 ? 'text-amber-700' : 'text-black/35'}>{site.unknown}</span>
                    <div className="ml-auto h-1 w-10 overflow-hidden rounded-full bg-black/10" aria-label={`${rate}% success rate`}>
                      <div className={`h-full rounded-full ${site.failed > 0 ? 'bg-red-400' : site.unknown > 0 ? 'bg-amber-400' : 'bg-emerald-500'}`} style={{ width: `${rate}%` }} />
                    </div>
                  </div>
                </button>
              );
            }) : <div className="col-span-full rounded-xl border border-dashed border-black/10 px-4 py-4 text-center text-xs text-black/35">{zh ? '暂无 Site 汇总数据，请先执行一次备份。' : 'No site summary yet. Run a backup to populate it.'}</div>}
          </div>
        </div>

        <div className="rounded-[28px] border border-black/5 bg-white shadow-[0_16px_36px_rgba(11,35,64,0.06)]">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-black/5 px-5 py-4">
            <div>
              <p className="text-[11px] font-bold uppercase tracking-[0.16em] text-black/35">{zh ? '备份批次历史' : 'BACKUP BATCH HISTORY'}</p>
              <p className="mt-1 text-xs text-black/40">{backupDateQuery ? (zh ? `仅显示 ${backupDateQuery} 的批次` : `Showing batches from ${backupDateQuery}`) : (zh ? '按日期、触发方式和状态快速定位批次，点击详情查看设备结果。' : 'Filter by date, trigger, and status, then open device outcomes on demand.')}</p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative">
                <button ref={dateRangeTriggerRef} type="button" onClick={() => { if (dateRangeOpen) { closeDateRange(); return; } setDateDraftStart(backupStartDate); setDateDraftEnd(backupEndDate); setDateRangeOpen(true); }} className={`inline-flex h-9 items-center gap-2 rounded-xl border px-3 text-xs font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)] ${backupStartDate || backupEndDate ? 'border-[var(--ui-accent)] bg-[var(--ui-accent-subtle)] text-[var(--ui-accent)]' : 'border-[var(--ui-border)] bg-[var(--ui-surface)] text-[var(--ui-fg-muted)] hover:bg-[var(--ui-surface-muted)]'}`} aria-expanded={dateRangeOpen} aria-haspopup="dialog" aria-controls={dateRangeOpen ? 'backup-date-range-dialog' : undefined}>
                  <CalendarDays size={13} className="text-cyan-600" />
                  <span>{backupStartDate && backupEndDate ? `${backupStartDate} — ${backupEndDate}` : backupStartDate || backupEndDate || (zh ? '选择日期范围' : 'Select date range')}</span>
                  <ChevronDown size={13} className={dateRangeOpen ? 'rotate-180 transition-transform' : 'transition-transform'} />
                </button>
                {dateRangeOpen && (
                  <div id="backup-date-range-dialog" role="dialog" aria-label={zh ? '备份批次时间范围' : 'Backup batch date range'} className="fixed inset-x-3 top-1/2 z-40 mx-auto max-h-[85dvh] max-w-[340px] -translate-y-1/2 overflow-y-auto rounded-2xl border border-[var(--ui-border)] bg-[var(--ui-surface)] p-3.5 text-[var(--ui-fg)] shadow-[0_18px_40px_rgba(11,35,64,0.16)] sm:absolute sm:inset-x-auto sm:right-0 sm:top-auto sm:z-30 sm:mx-0 sm:mt-2 sm:max-h-[min(80vh,560px)] sm:w-[310px] sm:max-w-none sm:translate-y-0 sm:p-4">
                    <p className="text-[10px] font-bold uppercase tracking-[0.14em] text-[var(--ui-fg-subtle)]">{zh ? '备份批次时间范围' : 'BACKUP DATE RANGE'}</p>
                    <DateRangeCalendar start={dateDraftStart} end={dateDraftEnd} today={localToday} zh={zh} onChange={(s, e) => { setDateDraftStart(s); setDateDraftEnd(e); setBackupStartDate(s); setBackupEndDate(e); setRunsPage(1); }} />
                    <div className="mt-3 flex items-center justify-between gap-2">
                      <span className="text-[10px] text-black/35">{zh ? '留空一侧可查询单边日期' : 'Leave one side empty for an open range'}</span>
                      <ActionButton type="button" variant="primary" size="sm" onClick={() => { setRunsPage(1); closeDateRange(); }}>{zh ? '完成' : 'Done'}</ActionButton>
                    </div>
                  </div>
                )}
              </div>
              <button type="button" onClick={() => setShowHistory((v) => !v)} className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-black/10 bg-white px-3 text-xs font-semibold text-[#0e7490] hover:bg-[#ecfeff]" aria-expanded={showHistory}>
                {showHistory ? <ChevronUp size={13} /> : <ChevronDown size={13} />}{showHistory ? (zh ? '收起历史' : 'Collapse history') : (zh ? `查看历史 (${runsTotal})` : `View history (${runsTotal})`)}
              </button>
              <button onClick={() => void loadBackupRuns()} className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-black/10 bg-white px-3 text-xs font-semibold text-[#0e7490] hover:bg-[#ecfeff]"><RefreshCw size={13} className={runsLoading ? 'animate-spin' : ''} />{zh ? '刷新' : 'Refresh'}</button>
            </div>
          </div>
          {showHistory && (runsLoading && historyRuns.length === 0 ? <div className="px-5 py-8 text-center text-sm text-black/35">{zh ? '加载中...' : 'Loading...'}</div>
            : historyRuns.length === 0 ? <div className="px-5 py-8 text-center text-sm text-black/35">{zh ? '暂无备份批次记录' : 'No backup batches recorded yet.'}</div>
            : isMobile ? (
              <div className="p-3">
                <MobileCardList>
                  {historyRuns.map((run) => {
                    const failed = Number(run.failed_count || 0), unknown = (run.site_summary || []).reduce((s, x) => s + Number(x.unknown || 0), 0), st = String(run.status || '').toLowerCase();
                    const statusLabel = st === 'completed' && failed === 0 && unknown === 0 ? (zh ? '成功' : 'Success') : st === 'partial' || failed > 0 || unknown > 0 ? (zh ? '需关注' : 'Attention') : st || '--';
                    return (
                      <MobileCard
                        key={run.id}
                        onClick={() => openBackupRunDetails(run.id)}
                        title={formatTime(run.started_at)}
                        subtitle={`${run.trigger || '--'} · ${run.author || '--'}`}
                        badge={<span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${failed > 0 || unknown > 0 ? 'bg-amber-50 text-amber-700' : 'bg-emerald-50 text-emerald-700'}`}>{failed > 0 || unknown > 0 ? <AlertTriangle size={11} /> : <CheckCircle2 size={11} />}{statusLabel}</span>}
                        actions={<ActionButton type="button" icon={Eye} variant="accent" size="sm" onClick={() => openBackupRunDetails(run.id)}>{zh ? '查看详情' : 'View details'}</ActionButton>}
                      >
                        <MobileCardField label={zh ? 'Site' : 'Sites'} value={(run.site_summary || []).map((s) => s.site).join(', ') || '--'} />
                        <MobileCardField label={zh ? '成功 / 失败 / 未知' : 'OK / Fail / Unk'} value={<span className="font-mono">{run.success_count || 0} / {failed} / {unknown}</span>} />
                        <MobileCardField label={zh ? '跳过 / 总数' : 'Skip / Total'} value={<span className="font-mono">{run.skipped_count || 0} / {run.total_devices || 0}</span>} />
                      </MobileCard>
                    );
                  })}
                </MobileCardList>
                <div className="mt-3">
                  <Pagination currentPage={runsPage} totalItems={runsTotal} itemsPerPage={runsPageSize} onPageChange={setRunsPage} language={language} />
                </div>
              </div>
            ) : (
              <div className="overflow-x-auto">
                <DataTable className="min-w-full text-left" exportConfig={{ filename: 'config-backup-history', language: zh ? 'zh' : 'en', disabled: runsLoading || historyRuns.length === 0, exportData: exportBackupRuns }}>
                  <thead className="sticky top-0 z-10"><tr className="border-b border-black/5 bg-[#f8fafc] text-[10px] font-bold uppercase tracking-[0.14em] text-black/40">
                    {([['开始时间', 'Started', ''], ['触发方式', 'Trigger', ''], ['执行人', 'Operator', ''], ['Site', 'Sites', ''], ['站点结果', 'Site Results', ''], ['状态', 'Status', ''], ['成功设备数', 'Successful Devices', 'text-right'], ['失败设备数', 'Failed Devices', 'text-right'], ['未知设备数', 'Unknown Devices', 'text-right'], ['跳过设备数', 'Skipped Devices', 'text-right'], ['设备总数', 'Total Devices', 'text-right']] as const).map(([z, e, cls]) => <th key={e} className={`px-5 py-3 ${cls}`}>{zh ? z : e}</th>)}
                    <TableActionHeader className="px-5 py-3">{zh ? '操作' : 'Action'}</TableActionHeader>
                  </tr></thead>
                  <tbody>
                    {historyRuns.map((run) => {
                      const failed = Number(run.failed_count || 0), unknown = (run.site_summary || []).reduce((s, x) => s + Number(x.unknown || 0), 0), st = String(run.status || '').toLowerCase();
                      const statusLabel = st === 'completed' && failed === 0 && unknown === 0 ? (zh ? '成功' : 'Success') : st === 'partial' || failed > 0 || unknown > 0 ? (zh ? '需关注' : 'Attention') : st || '--';
                      return (
                        <tr key={run.id} className="border-b border-black/5 last:border-0 hover:bg-black/[0.02]">
                          <td className="px-5 py-3 text-sm text-black/60">{formatTime(run.started_at)}</td>
                          <td className="px-5 py-3 text-xs font-semibold text-black/55">{run.trigger || '--'}</td>
                          <td className="px-5 py-3 text-xs text-black/50">{run.author || '--'}</td>
                          <td className="px-5 py-3 text-xs text-black/50"><div className="flex max-w-[280px] flex-wrap gap-1">{(run.site_summary || []).map((s) => <span key={s.site} className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-600">{s.site}</span>)}{!(run.site_summary || []).length && '--'}</div></td>
                          <td className="px-5 py-3 text-xs text-black/50">
                            <div className="flex max-w-[360px] flex-wrap gap-1">
                              {(run.site_summary || []).map((s) => { const att = Number(s.failed || 0) + Number(s.unknown || 0); return <span key={s.site} title={`${s.site}: ${s.success} success, ${s.failed} failed, ${s.unknown} unknown, ${s.skipped} skipped`} className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${att > 0 ? 'bg-red-50 text-red-700' : 'bg-emerald-50 text-emerald-700'}`}>{att > 0 ? `${zh ? '异常' : 'Attention'} ${att}` : `${zh ? '成功' : 'Success'} ${s.success}`}</span>; })}
                              {!(run.site_summary || []).length && '--'}
                            </div>
                          </td>
                          <td className="px-5 py-3"><span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${failed > 0 || unknown > 0 ? 'bg-amber-50 text-amber-700' : 'bg-emerald-50 text-emerald-700'}`}>{failed > 0 || unknown > 0 ? <AlertTriangle size={11} /> : <CheckCircle2 size={11} />}{statusLabel}</span></td>
                          <td className="px-5 py-3 text-right text-xs font-mono text-black/50">{run.success_count || 0}</td>
                          <td className="px-5 py-3 text-right text-xs font-mono text-black/50">{failed}</td>
                          <td className="px-5 py-3 text-right text-xs font-mono text-black/50">{unknown}</td>
                          <td className="px-5 py-3 text-right text-xs font-mono text-black/50">{run.skipped_count || 0}</td>
                          <td className="px-5 py-3 text-right text-xs font-mono text-black/50">{run.total_devices || 0}</td>
                          <TableActionCell className="px-5 py-3"><ActionIconButton icon={Eye} label={zh ? '查看详情' : 'View details'} variant="accent" onClick={() => openBackupRunDetails(run.id)} /></TableActionCell>
                        </tr>
                      );
                    })}
                  </tbody>
                </DataTable>
                <Pagination currentPage={runsPage} totalItems={runsTotal} itemsPerPage={runsPageSize} onPageChange={setRunsPage} language={language} />
              </div>
            ))}
        </div>

        <AnimatePresence>
          {selectedRun && (
            <motion.div className="fixed inset-0 z-50 flex items-end justify-center bg-black/35 p-0 sm:items-center sm:p-4" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onMouseDown={(e) => { if (e.target === e.currentTarget) closeBackupRunDetails(); }}>
              <motion.div className="flex max-h-[92dvh] w-full max-w-full flex-col overflow-hidden rounded-t-3xl bg-white shadow-2xl sm:max-h-[88vh] sm:max-w-5xl sm:rounded-3xl" initial={{ y: 18, opacity: 0, scale: 0.98 }} animate={{ y: 0, opacity: 1, scale: 1 }} exit={{ y: 18, opacity: 0, scale: 0.98 }}>
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-black/5 px-4 py-4 sm:flex-nowrap sm:gap-4 sm:px-6 sm:py-5">
                  <div className="min-w-0">
                    <p className="text-[11px] font-bold uppercase tracking-[0.18em] text-black/35">{zh ? '备份批次详情' : 'BACKUP BATCH DETAILS'}</p>
                    <h3 className="mt-1 text-base sm:text-lg font-semibold text-[#164e63]">{formatTime(selectedRun.run.started_at)}</h3>
                    <p className="mt-1 text-xs text-black/45">{selectedRun.run.trigger || '--'} · {selectedRun.run.author || '--'} · {selectedRun.run.success_count || 0} {zh ? '成功' : 'success'} / {selectedRun.run.failed_count || 0} {zh ? '失败' : 'failed'} / {selectedRun.run.skipped_count || 0} {zh ? '跳过' : 'skipped'}</p>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    {detailSummary.failed + detailSummary.unknown > 0 && (
                      <button type="button" disabled={retrying} onClick={() => void handleRetryFailed(selectedRun.run.id)} className="inline-flex h-9 items-center gap-1.5 rounded-xl bg-amber-500 px-3 text-xs font-semibold text-white hover:bg-amber-600 disabled:opacity-50 cursor-pointer">
                        <RotateCcw size={13} className={retrying ? 'animate-spin' : ''} />{zh ? `重试失败 (${detailSummary.failed + detailSummary.unknown})` : `Retry failed (${detailSummary.failed + detailSummary.unknown})`}
                      </button>
                    )}
                    <button title={zh ? '关闭' : 'Close'} onClick={closeBackupRunDetails} className="min-h-[36px] min-w-[36px] flex items-center justify-center rounded-xl border border-black/10 p-2 text-black/55 hover:bg-black/[0.03] cursor-pointer"><X size={16} /></button>
                  </div>
                </div>
                <div className="flex-1 overflow-auto px-4 pt-4 pb-[calc(1.25rem+var(--safe-bottom))] sm:p-5">
                  <div className="mb-5 rounded-2xl border border-black/5 bg-[#f8fafc] p-4">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="mr-1 text-[10px] font-bold uppercase tracking-[0.14em] text-black/35">Site</span>
                      <button type="button" onClick={() => applyDetailFilter({ site: 'all' }, { expand: true })} className={`rounded-full px-3 py-1.5 text-[11px] font-semibold ${detailSiteFilter === 'all' ? 'bg-[#0e7490] text-white' : 'bg-white text-black/50 hover:bg-cyan-50'}`}>{zh ? '全部 Site' : 'All sites'}</button>
                      {selectedRunSiteSummaries.map((s) => <button type="button" key={s.site} onClick={() => applyDetailFilter({ site: s.site }, { expand: true })} className={`rounded-full px-3 py-1.5 text-[11px] font-semibold ${detailSiteFilter === s.site ? 'bg-[#0e7490] text-white' : 'bg-white text-black/50 hover:bg-cyan-50'}`}>{s.site === 'Unassigned' && zh ? '未分配 Site' : s.site} <span className="ml-1 opacity-70">{s.total}</span></button>)}
                      {selectedRunSiteSummary && (
                        <div className="ml-auto flex items-center gap-1.5 text-[10px]">
                          <span className="rounded-full bg-emerald-100 px-2 py-1 font-semibold text-emerald-700">{zh ? '成功' : 'Success'} {selectedRunSiteSummary.success}</span>
                          <span className={`rounded-full px-2 py-1 font-semibold ${selectedRunSiteSummary.failed > 0 ? 'bg-red-100 text-red-700' : 'bg-slate-100 text-slate-500'}`}>{zh ? '失败' : 'Failed'} {selectedRunSiteSummary.failed}</span>
                          <span className={`rounded-full px-2 py-1 font-semibold ${selectedRunSiteSummary.unknown > 0 ? 'bg-amber-100 text-amber-700' : 'bg-slate-100 text-slate-500'}`}>{zh ? '未知' : 'Unknown'} {selectedRunSiteSummary.unknown}</span>
                        </div>
                      )}
                    </div>
                    <div className="mt-3 flex flex-wrap items-center gap-2">
                      <span className="mr-1 text-[10px] font-bold uppercase tracking-[0.14em] text-black/35">{zh ? '状态' : 'Status'}</span>
                      {([['all', '全部', 'All'], ['failed', '失败', 'Failed'], ['unknown', '未知', 'Unknown'], ['success', '成功', 'Success'], ['skipped', '跳过', 'Skipped']] as [DetailStatusFilter, string, string][]).map(([st, z, e]) => (
                        <button type="button" key={st} onClick={() => applyDetailFilter({ status: st, page: 1 }, { expand: true })} className={`rounded-full px-3 py-1.5 text-[11px] font-semibold ${detailStatusFilter === st ? 'bg-[#164e63] text-white' : 'bg-white text-black/50 hover:bg-cyan-50'}`}>{zh ? z : e} {detailStatusCounts[st]}</button>
                      ))}
                      <span className="rounded-full bg-amber-50 px-3 py-1.5 text-[10px] font-semibold text-amber-700" title={zh ? '需关注 = 失败 + 未知，不是额外的设备状态' : 'Attention = Failed + Unknown; it is not a separate device state'}>
                        {zh ? '需关注' : 'Attention'} {detailStatusCounts.abnormal} ({zh ? `失败${detailStatusCounts.failed} + 未知${detailStatusCounts.unknown}` : `failed ${detailStatusCounts.failed} + unknown ${detailStatusCounts.unknown}`})
                      </span>
                      <div className="ml-auto flex w-full min-w-0 flex-1 items-center gap-2 sm:min-w-[240px] sm:max-w-[360px]">
                        <div className="flex flex-1 items-center gap-2 rounded-xl border border-black/10 bg-white px-3 py-2">
                          <Search size={14} className="text-black/30" />
                          <input value={detailSearch} onChange={(e) => setDetailSearch(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') applyDetailFilter({ search: detailSearch }); }} placeholder={zh ? '设备名称或 IP' : 'Device name or IP'} className="min-w-0 flex-1 bg-transparent text-xs outline-none placeholder:text-black/30" />
                        </div>
                        <button type="button" onClick={() => applyDetailFilter({ site: 'all', status: 'all', search: '', page: 1 }, { expand: false })} className="rounded-xl border border-black/10 bg-white px-3 py-2 text-xs font-semibold text-black/50 hover:bg-cyan-50">{zh ? '重置' : 'Reset'}</button>
                      </div>
                    </div>
                    <div className="mt-3 flex items-center justify-between text-[10px] text-black/35">
                      <span>{detailExpanded ? (zh ? `当前显示 ${selectedRun.devices.length} 台，共 ${selectedRun.total} 台` : `${selectedRun.devices.length} shown of ${selectedRun.total}`) : (zh ? '设备明细已收起，可点击 Site 或状态重新加载' : 'Device details are collapsed; choose a Site or status to load them again')}</span>
                      <span>{detailExpanded ? (zh ? `每页 ${detailPageSize} 台，避免一次加载全部设备` : `${detailPageSize} devices per page to keep large batches responsive`) : (zh ? '批次统计仍保留，设备列表按需分页加载' : 'Batch counts remain available; device rows load on demand with pagination')}</span>
                    </div>
                  </div>
                  {runDetailsLoading ? <div className="flex items-center justify-center py-12 text-sm text-black/35"><RefreshCw size={16} className="mr-2 animate-spin" />{zh ? '加载中...' : 'Loading...'}</div>
                    : !detailExpanded ? <div className="rounded-2xl border border-dashed border-cyan-200 bg-cyan-50/40 px-5 py-12 text-center"><p className="text-sm font-semibold text-[#164e63]">{zh ? '设备明细已收起' : 'Device details are collapsed'}</p><p className="mt-1 text-xs text-black/40">{zh ? '请选择 Site 或状态即可按页显示设备，避免数量过多导致页面变长。' : 'Choose a Site or status to show devices with pagination and keep large batches responsive.'}</p></div>
                    : selectedRun.devices.length === 0 ? <div className="py-12 text-center text-sm text-black/35">{selectedRun.total === 0 ? (zh ? '没有匹配的设备，请调整 Site、状态或搜索条件。' : 'No devices match the current Site, status, or search filters.') : (zh ? '暂无设备结果' : 'No device outcomes recorded.')}</div>
                    : (
                      <>
                        {isMobile ? (
                          <MobileCardList>
                            {selectedRun.devices.map((d) => {
                              const ok = d.status === 'success', failed = d.status === 'failed', skipped = d.status === 'skipped', unk = !ok && !failed && !skipped;
                              return (
                                <MobileCard
                                  key={d.id}
                                  onClick={() => void handleViewBackupDevice(d)}
                                  title={d.hostname || '--'}
                                  subtitle={`${d.site || (zh ? '未分配' : 'Unassigned')} · ${d.ip_address || '--'}`}
                                  badge={<span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${ok ? 'bg-emerald-50 text-emerald-700' : failed ? 'bg-red-50 text-red-700' : unk ? 'bg-amber-50 text-amber-700' : 'bg-slate-100 text-slate-600'}`}>{ok ? <CheckCircle2 size={11} /> : <AlertTriangle size={11} />}{ok ? (zh ? '成功' : 'Success') : failed ? (zh ? '失败' : 'Failed') : skipped ? (zh ? '跳过' : 'Skipped') : (zh ? '未知' : 'Unknown')}</span>}
                                  actions={
                                    d.device_id ? (
                                      <>
                                        <ActionIconButton icon={Play} label={zh ? '立即备份' : 'Backup now'} variant="accent" disabled={backingUpDeviceId === d.device_id} onClick={() => void handleSingleBackup(d.device_id)} />
                                        <ActionIconButton icon={GitCompare} label={zh ? '配置对比' : 'Compare'} onClick={() => { closeBackupRunDetails(); onNavigateToDiff(d.device_id!); }} />
                                      </>
                                    ) : undefined
                                  }
                                >
                                  <MobileCardField label={zh ? '平台' : 'Platform'} value={d.platform || '--'} />
                                  <MobileCardField label={zh ? '耗时' : 'Duration'} value={d.duration_ms != null ? `${d.duration_ms} ms` : '--'} />
                                  {d.reason && <MobileCardField label={zh ? '原因' : 'Reason'} value={d.reason} />}
                                  {d.detail && <p className="break-words text-[11px] leading-relaxed text-black/50">{d.detail}</p>}
                                </MobileCard>
                              );
                            })}
                          </MobileCardList>
                        ) : (
                        <div className="overflow-x-auto rounded-2xl border border-black/5">
                          <DataTable className="min-w-full text-left" exportConfig={{ filename: 'config-backup-run-details', language: zh ? 'zh' : 'en', disabled: runDetailsLoading || selectedRun.total === 0, exportData: exportBackupRunDetails }}>
                            <thead><tr className="border-b border-black/5 bg-[#f8fafc] text-[10px] font-bold uppercase tracking-[0.14em] text-black/40">
                              {([['站点', 'Site', ''], ['设备', 'Device', ''], ['平台', 'Platform', ''], ['IP', 'IP', ''], ['结果', 'Result', ''], ['原因', 'Reason', ''], ['详细说明', 'Detail', ''], ['耗时', 'Duration', 'text-right']] as const).map(([z, e, cls]) => <th key={e} className={`px-4 py-3 ${cls}`}>{zh ? z : e}</th>)}
                              <TableActionHeader className="px-4 py-3">{zh ? '操作' : 'Action'}</TableActionHeader>
                            </tr></thead>
                            <tbody>
                              {selectedRunSiteGroups.map(([site, devs]) => (
                                <React.Fragment key={site}>
                                  {detailSiteFilter === 'all' && <tr className="border-b border-black/5 bg-slate-50/80"><td colSpan={9} className="px-4 py-2.5"><div className="flex flex-wrap items-center gap-2"><span className="text-xs font-bold text-[#164e63]">{site === 'Unassigned' && zh ? '未分配 Site' : site}</span><span className="text-[10px] text-black/40">{devs.length} {zh ? '台设备' : 'devices'}</span></div></td></tr>}
                                  {devs.map((d) => {
                                    const ok = d.status === 'success', failed = d.status === 'failed', skipped = d.status === 'skipped', unk = !ok && !failed && !skipped;
                                    return (
                                      <tr key={d.id} onClick={() => void handleViewBackupDevice(d)} className="cursor-pointer border-b border-black/5 last:border-0 hover:bg-cyan-50/40">
                                        <td className="px-4 py-3 text-xs text-black/50">{d.site || (zh ? '未分配' : 'Unassigned')}</td>
                                        <td className="px-4 py-3"><button data-export-primary type="button" onClick={(e) => { e.stopPropagation(); void handleViewBackupDevice(d); }} className="text-left text-sm font-semibold text-[#0e7490] hover:underline">{d.hostname || '--'}</button></td>
                                        <td className="px-4 py-3 text-xs text-black/50">{d.platform || '--'}</td>
                                        <td className="px-4 py-3 text-xs font-mono text-black/50">{d.ip_address || '--'}</td>
                                        <td className="px-4 py-3"><span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${ok ? 'bg-emerald-50 text-emerald-700' : failed ? 'bg-red-50 text-red-700' : unk ? 'bg-amber-50 text-amber-700' : 'bg-slate-100 text-slate-600'}`}>{ok ? <CheckCircle2 size={11} /> : <AlertTriangle size={11} />}{ok ? (zh ? '成功' : 'Success') : failed ? (zh ? '失败' : 'Failed') : skipped ? (zh ? '跳过' : 'Skipped') : (zh ? '未知' : 'Unknown')}</span></td>
                                        <td className="max-w-[240px] px-4 py-3 text-xs font-semibold text-black/75">{d.reason || '--'}</td>
                                        <td className="max-w-[420px] px-4 py-3 text-[11px] leading-relaxed text-black/45 break-words" title={d.detail}>{d.detail || '--'}</td>
                                        <td className="px-4 py-3 text-right text-xs font-mono text-black/45">{d.duration_ms != null ? `${d.duration_ms} ms` : '--'}</td>
                                        <TableActionCell className="px-3 py-2" onClick={(e) => e.stopPropagation()}>
                                          <div className="inline-flex items-center gap-1">
                                            {d.device_id && <ActionIconButton icon={Play} label={zh ? '立即备份' : 'Backup now'} variant="accent" disabled={backingUpDeviceId === d.device_id} onClick={() => void handleSingleBackup(d.device_id)} />}
                                            {d.device_id && <ActionIconButton icon={GitCompare} label={zh ? '配置对比' : 'Compare'} onClick={() => { closeBackupRunDetails(); onNavigateToDiff(d.device_id!); }} />}
                                          </div>
                                        </TableActionCell>
                                      </tr>
                                    );
                                  })}
                                </React.Fragment>
                              ))}
                            </tbody>
                          </DataTable>
                        </div>
                        )}
                        <Pagination currentPage={selectedRun.page} totalItems={selectedRun.total} itemsPerPage={selectedRun.page_size} onItemsPerPageChange={(s) => applyDetailFilter({ page: 1, pageSize: s })} onPageChange={(p) => applyDetailFilter({ page: p })} language={language} />
                      </>
                    )}
                </div>
              </motion.div>
            </motion.div>
          )}
        </AnimatePresence>

        <AnimatePresence>
          {viewSnapshot && (
            <motion.div className="fixed inset-0 z-50 flex items-end justify-center bg-black/35 p-0 sm:items-center sm:p-4" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.18 }} onMouseDown={(e) => { if (e.target === e.currentTarget) closeView(); }}>
              <motion.div className="flex max-h-[92dvh] w-full max-w-full flex-col overflow-hidden rounded-t-3xl bg-white shadow-2xl pb-[env(safe-area-inset-bottom,0px)] sm:max-h-[90vh] sm:max-w-4xl sm:rounded-3xl sm:pb-0" initial={{ y: 18, opacity: 0, scale: 0.98 }} animate={{ y: 0, opacity: 1, scale: 1 }} exit={{ y: 18, opacity: 0, scale: 0.98 }} transition={{ duration: 0.2 }}>
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-black/5 px-4 py-3.5 sm:flex-nowrap sm:gap-4 sm:px-6 sm:py-5">
                  <div className="min-w-0">
                    <p className="text-[11px] font-bold uppercase tracking-[0.18em] text-black/35">{zh ? '配置查看' : 'Config View'}</p>
                    <h3 className="mt-1 break-words text-base sm:text-lg font-semibold text-[#164e63]">{viewSnapshot.hostname}<span className="ml-2 text-xs sm:text-sm font-normal text-black/40">{viewSnapshot.ip_address}</span></h3>
                    <p className="mt-1 text-xs text-black/40">{formatTime(viewSnapshot.timestamp)} · {formatSize(viewSnapshot.size)}</p>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5 sm:gap-2 shrink-0">
                    {viewContent && (
                      <div className="flex items-center gap-1.5 rounded-xl border border-black/10 bg-slate-50 px-2.5 h-8">
                        <Search size={12} className="text-black/35" />
                        <input value={viewSearch} onChange={(e) => setViewSearch(e.target.value)} placeholder={zh ? '搜索配置关键词' : 'Filter lines'} className="w-28 sm:w-36 bg-transparent text-xs outline-none placeholder:text-black/35" />
                        {matchedViewLines && <span className="text-[10px] font-mono text-black/40">{matchedViewLines.length}</span>}
                      </div>
                    )}
                    {viewSnapshot.device_id && <ActionIconButton icon={GitCompare} label={zh ? '配置对比' : 'Compare'} onClick={() => { const id = viewSnapshot.device_id; closeView(); onNavigateToDiff(id); }} />}
                    <ActionIconButton icon={Copy} label={zh ? '复制' : 'Copy'} variant="accent" disabled={!viewContent} onClick={() => void handleCopy()} />
                    <ActionIconButton icon={Download} label={zh ? '下载' : 'Download'} variant="accent" onClick={() => void handleDownload(viewSnapshot)} />
                    <ActionIconButton icon={X} label={zh ? '关闭' : 'Close'} onClick={closeView} />
                  </div>
                </div>
                <div className="flex flex-1 overflow-hidden">
                  {viewLoading ? <div className="flex flex-1 items-center justify-center bg-[#1E1E1E] text-white/30"><RefreshCw size={20} className="animate-spin" /><span className="ml-2 text-sm">{zh ? '加载中...' : 'Loading...'}</span></div>
                    : viewContent ? (
                      usePlainPre ? (
                        <pre className="flex-1 overflow-auto bg-[#1E1E1E] p-4 font-mono text-xs leading-5 text-[#d4d4d4] whitespace-pre">{viewContent}</pre>
                      ) : (
                        <div className="flex-1 overflow-auto bg-[#1E1E1E] p-3 font-mono text-xs leading-6 text-[#d4d4d4]">
                          {(matchedViewLines || viewLines.map((text, idx) => ({ num: idx + 1, text }))).map(({ num, text }) => (
                            <div key={num} className={`flex gap-3 rounded px-1 hover:bg-white/5 ${text.startsWith('#') || text.startsWith('!') ? 'text-[#6a9955]' : /^(interface|vlan|ip route|ospf|bgp|acl)/.test(text) ? 'text-[#569cd6]' : /shutdown|down/.test(text) ? 'text-[#f48771]' : ''}`}>
                              <span className="w-10 shrink-0 select-none text-right text-white/25 tabular-nums">{num}</span>
                              <span className="whitespace-pre">{text || ' '}</span>
                            </div>
                          ))}
                          {matchedViewLines && matchedViewLines.length === 0 && <div className="py-8 text-center text-white/35">{zh ? '未找到匹配行' : 'No matching lines'}</div>}
                        </div>
                      )
                    ) : <div className="flex flex-1 flex-col items-center justify-center bg-[#1E1E1E] text-white/20"><FileText size={32} strokeWidth={1} /><p className="mt-3 text-sm">{zh ? '无配置内容' : 'No content available'}</p></div>}
                </div>
              </motion.div>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </div>
  );
};

export default ConfigBackupTab;
