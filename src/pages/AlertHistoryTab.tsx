import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Calendar, ChevronDown, ChevronUp, Eye, History, MapPin, RefreshCw, Repeat, Search, X } from 'lucide-react';
import type { AlertDetailResponse, AlertListResponse, AlertRecord } from '../types';
import PageHero from '../components/PageHero';
import { ActionIconButton } from '../components/ui/ActionIconButton';
import { CrudModal } from '../components/ui/CrudModal';
import { MobileCard, MobileCardField, MobileCardList } from '../components/ui/MobileCardList';
import Pagination from '../components/Pagination';
import { VirtualDataTable, type VirtualColumnDef } from '../components/ui/VirtualDataTable';
import { TableExportMenu, type TableExportData } from '../components/ui/TableExportMenu';
import { severityBadgeClass } from '../components/shared';
import DateTimePicker from '../components/DateTimePicker';
import { authHeaders } from '../api/http';
import { listSites } from '../api/cmdb';
import { useIsMobile } from '../hooks/useIsMobile';
import { fetchAllPaginatedItems } from '../utils/pagination';
import { alertSiteLabel, buildAlertHistoryExportData, buildAlertSiteLabels, getAlertHistoryExportHeaders } from './alertTableExport';
import { useAlertSiteLabels } from './useAlertSiteLabels';
import {
  alertInputClass,
  alertPanelClass,
  AlertPageCommonProps,
  deliveryChannelLabel,
  deliveryErrorLabel,
  deliveryStatusLabel,
  formatDuration,
  formatTs,
  severityLabel,
  workflowLabel,
} from './alertManagementShared';

interface AlertHistoryTabProps extends AlertPageCommonProps { onNavigateToDevice?: (deviceId: string) => void; onNavigateToTopology?: (deviceId: string) => void;}

const NOTIF_BADGE: Record<string, string> = { succeeded: 'bg-emerald-50 text-emerald-700', failed: 'bg-rose-50 text-rose-700', retrying: 'bg-amber-50 text-amber-700', };

const AlertHistoryTab: React.FC<AlertHistoryTabProps> = ({ language, showToast, onNavigateToDevice, onNavigateToTopology }) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const L = <T,>(z: T, e: T): T => (zh ? z : e);
  const [rows, setRows] = useState<AlertRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [loadFailed, setLoadFailed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [severityFilter, setSeverityFilter] = useState('all');
  const [notificationStatusFilter, setNotificationStatusFilter] = useState('all');
  const [search, setSearch] = useState('');
  const [draftSearch, setDraftSearch] = useState('');
  const listRequest = useRef<AbortController | null>(null);
  useEffect(() => {
    if (draftSearch === search) return;
    const timer = window.setTimeout(() => { setPage(1); setSearch(draftSearch); }, 250);
    return () => window.clearTimeout(timer);
  }, [draftSearch, search]);
  useEffect(() => () => listRequest.current?.abort(), []);
  const [createdFrom, setCreatedFrom] = useState('');
  const [createdTo, setCreatedTo] = useState('');
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [selectedAlertId, setSelectedAlertId] = useState<string | null>(null);
  const [selectedDetail, setSelectedDetail] = useState<AlertDetailResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const siteLabels = useAlertSiteLabels();
  const exportHeaders = getAlertHistoryExportHeaders(language);
  const selectedItem = selectedDetail?.item ?? rows.find((r) => r.id === selectedAlertId) ?? null;
  const notificationLabel = useCallback((status?: string) => {
    if (status === 'succeeded') return L('已发送', 'Sent');
    if (status === 'failed') return L('失败', 'Failed');
    if (status === 'retrying') return L('重试中', 'Retrying');
    if (status === 'none') return L('无', 'None');
    return status || '--';
  }, [zh]);
  const buildFilterParams = useCallback((withPage = false) => {
    const params = new URLSearchParams({ status: 'resolved', include_filters: 'false', severity: severityFilter, notification_status: notificationStatusFilter, site: 'all', assignee: 'all', search, });
    if (withPage) { params.set('page', String(page)); params.set('page_size', String(pageSize)); }
    if (createdFrom) params.set('created_from', new Date(createdFrom).toISOString().slice(0, 19));
    if (createdTo) {
      const end = new Date(createdTo);
      end.setSeconds(59, 999);
      params.set('created_to', end.toISOString());
    }
    return params;
  }, [page, pageSize, severityFilter, notificationStatusFilter, search, createdFrom, createdTo]);
  const loadAlerts = useCallback(async () => {
    listRequest.current?.abort();
    const controller = new AbortController();
    listRequest.current = controller;
    setLoading(true);
    try {
      if (!localStorage.getItem('netops_token')) throw new Error('Sign in required');
      const resp = await fetch(`/api/alerts?${buildFilterParams(true).toString()}`, { headers: authHeaders(), signal: controller.signal });
      if (!resp.ok) throw new Error('Failed');
      const data: AlertListResponse = await resp.json();
      if (controller.signal.aborted) return;
      if (!Array.isArray(data.items)) throw new Error('Invalid list');
      const items = data.items;
      if (page > 1 && !items.length && Number(data.total) <= (page - 1) * pageSize) {
        setPage(Math.max(1, Math.ceil(Number(data.total) / pageSize)));
        return;
      }
      setLoadFailed(false);
      setRows(items);
      setTotal(data.total && data.total > 0 ? data.total : items.length);
    } catch {
      if (controller.signal.aborted) return;
      setRows([]); setTotal(0); setSelectedAlertId(null); setSelectedDetail(null); setLoadFailed(true);
      showToast(L('加载历史告警失败', 'Failed to load alert history'), 'error');
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, [buildFilterParams, showToast, zh]);
  useEffect(() => { void loadAlerts(); }, [loadAlerts]);
  useEffect(() => {
    if (!selectedAlertId) return;
    setSelectedDetail(null);
    setDetailLoading(true);
    const controller = new AbortController();
    fetch(`/api/alerts/${encodeURIComponent(selectedAlertId)}`, { headers: authHeaders(), signal: controller.signal })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error('Failed'))))
      .then((data: AlertDetailResponse) => { if (!controller.signal.aborted) setSelectedDetail(data); })
      .catch(() => { if (!controller.signal.aborted) showToast(L('加载详情失败', 'Failed to load detail'), 'error'); })
      .finally(() => { if (!controller.signal.aborted) setDetailLoading(false); });
    return () => controller.abort();
  }, [selectedAlertId]);
  const exportAllAlerts = async (): Promise<TableExportData> => {
    const [items, sites] = await Promise.all([ fetchAllPaginatedItems<AlertRecord>('/api/alerts', buildFilterParams(false), 100), listSites().catch(() => []), ]);
    return buildAlertHistoryExportData(items, language, {
      severity: (v) => severityLabel(v, language),
      notification: notificationLabel,
      timestamp: formatTs,
      duration: (v) => formatDuration(v, language),
      unassigned: L('未分派', 'Unassigned'),
    }, buildAlertSiteLabels(sites));
  };
  const applyQuickRange = (days: number) => {
    const now = new Date();
    const from = new Date(now.getTime() - days * 86400000);
    const pad2 = (n: number) => String(n).padStart(2, '0');
    setCreatedFrom(`${from.getFullYear()}-${pad2(from.getMonth() + 1)}-${pad2(from.getDate())}T00:00`);
    setCreatedTo(`${now.getFullYear()}-${pad2(now.getMonth() + 1)}-${pad2(now.getDate())}T23:59`);
    setPage(1);
  };
  const columns = useMemo<VirtualColumnDef<AlertRecord>[]>(() => [
    { key: 'title', header: exportHeaders[0], minWidth: 130, renderCell: (row) => <button onClick={() => setSelectedAlertId(row.id)} className="text-left" title={L('查看详情', 'View detail')}><p title={row.title || '--'} className="max-w-[165px] truncate text-sm font-semibold text-[#164e63]">{row.title || '--'}</p></button> },
    { key: 'message', header: exportHeaders[1], minWidth: 180, renderCell: (row) => <div title={row.message || '--'} className="max-w-[260px] truncate text-black/60">{row.message || '--'}</div> },
    {
      key: 'hostname', header: exportHeaders[3], minWidth: 130, renderCell: (row) => (
        row.device_id
          ? <button onClick={() => onNavigateToDevice?.(row.device_id!)} title={row.hostname || '--'} className="block max-w-[165px] truncate text-left text-[#2b6b8f] hover:underline">{row.hostname || '--'}</button>
          : <span title={row.hostname || '--'} className="block max-w-[165px] truncate">{row.hostname || '--'}</span>
      ),
    },
    {
      key: 'severity', header: exportHeaders[7], minWidth: 68,
      renderCell: (row) => <span className={`inline-flex whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-bold ${severityBadgeClass(row.severity)}`}>{severityLabel(row.severity, language)}</span>,
    },
    {
      key: 'notification', header: exportHeaders[8], minWidth: 68,
      renderCell: (row) => (
        <span className={`inline-flex whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-bold ${NOTIF_BADGE[row.notification_status || ''] || 'bg-slate-100 text-slate-500'}`}>
          {notificationLabel(row.notification_status)}
        </span>
      ),
    },
    { key: 'createdAt', header: exportHeaders[10], minWidth: 132, renderCell: (row) => <span className="whitespace-nowrap text-xs">{formatTs(row.created_at)}</span> },
    { key: 'duration', header: exportHeaders[12], minWidth: 72, renderCell: (row) => <span className="whitespace-nowrap text-xs">{formatDuration(row.duration_seconds, language)}</span> },
    {
      key: 'action', header: L('操作', 'Action'), isAction: true, align: 'right', width: 64,
      headerClassName: 'sticky right-0 z-[2] bg-slate-50 dark:bg-slate-800 shadow-[-1px_0_0_rgba(148,163,184,0.2)]',
      className: 'sticky right-0 z-[1] bg-white dark:bg-slate-900 shadow-[-1px_0_0_rgba(148,163,184,0.2)]',
      renderCell: (row) => <ActionIconButton icon={Eye} label={L('查看详情', 'View detail')} variant="accent" onClick={() => setSelectedAlertId(row.id)} />,
    },
  ], [exportHeaders, language, notificationLabel, onNavigateToDevice, zh]);
  const closeDetail = () => { setSelectedAlertId(null); setSelectedDetail(null); };
  return (
    <>
      <div className="flex-1 flex flex-col overflow-hidden min-h-0">
        <PageHero
          icon={History}
          eyebrow={L('告警中心', 'Alerts')}
          title={L('历史告警', 'Alert History')}
        />
        <div className="flex-1 flex flex-col overflow-hidden px-3 py-3 sm:px-6 sm:py-4 min-h-0">
          <div className={`${alertPanelClass} flex-1 min-h-0 flex flex-col overflow-hidden`}>
            <div className="flex flex-col gap-2 border-b border-black/5 px-3 py-3 sm:px-4 max-md:max-h-[55dvh] max-md:overflow-y-auto max-md:shrink-0">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <label className="alert-management-search max-md:!basis-full max-md:!min-w-0 relative min-w-0 w-full flex-1 sm:min-w-[200px] sm:max-w-[280px]">
                  <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-black/30 dark:text-white/40" />
                  <input
                    type="search" value={draftSearch} onChange={(e) => setDraftSearch(e.target.value)}
                    placeholder={L('搜索标题、设备、接口、IP', 'Search title, device, interface, IP')}
                    className={`${alertInputClass} h-9 rounded-lg py-0 pl-9 pr-3 text-xs`}
                  />
                </label>
                <select title={L('按级别筛选', 'Filter by severity')} value={severityFilter} onChange={(e) => { setPage(1); setSeverityFilter(e.target.value); }} className="h-9 min-w-0 flex-1 max-md:!basis-[45%] whitespace-nowrap rounded-lg border border-black/10 bg-white px-2.5 text-xs text-[#164e63] outline-none sm:flex-none">
                  <option value="all">{L('全部级别', 'All Severity')}</option>
                  {(['critical', 'major', 'warning'] as const).map((s) => <option key={s} value={s}>{severityLabel(s, language)}</option>)}
                </select>
                <select title={L('按通知投递状态筛选', 'Filter by notification delivery')} value={notificationStatusFilter} onChange={(e) => { setPage(1); setNotificationStatusFilter(e.target.value); }} className="h-9 min-w-0 flex-1 max-md:!basis-[45%] whitespace-nowrap rounded-lg border border-black/10 bg-white px-2.5 text-xs text-[#164e63] outline-none sm:flex-none">
                  <option value="all">{L('全部通知状态', 'All Delivery Status')}</option>
                  <option value="succeeded">{L('已发送', 'Sent')}</option>
                  <option value="retrying">{L('重试中', 'Retrying')}</option>
                  <option value="failed">{L('最终失败', 'Failed')}</option>
                  <option value="skipped">{L('已跳过', 'Skipped')}</option>
                </select>
                <button
                  onClick={() => setShowAdvanced((v) => !v)}
                  className={`flex h-9 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg border px-2.5 text-xs font-medium transition-colors ${
                    showAdvanced || createdFrom || createdTo ? 'border-[#06b6d4]/30 bg-[#ecfeff] text-[#0e7490]' : 'border-black/10 bg-white text-black/55 hover:bg-black/[0.02]'
                  }`}
                >
                  <Calendar size={14} />{L('时间筛选', 'Time Filter')}
                  {showAdvanced ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                  {(createdFrom || createdTo) && !showAdvanced && <span className="ml-1 h-2 w-2 rounded-full bg-[#06b6d4]" />}
                </button>
                <div className="ml-auto flex shrink-0 items-center gap-1.5">
                  <TableExportMenu filename="alert-history" language={zh ? 'zh' : 'en'} disabled={loading || rows.length === 0} exportData={exportAllAlerts} className="shrink-0" buttonSize="sm" buttonClassName="h-9 w-9 rounded-lg border border-black/10 bg-white" />
                  <ActionIconButton icon={RefreshCw} label={L('刷新历史告警', 'Refresh alert history')} size="sm" iconClassName={loading ? 'animate-spin' : ''} className="h-9 w-9 shrink-0 rounded-lg border border-black/10 bg-white" onClick={() => void loadAlerts()} />
                </div>
              </div>
              {showAdvanced && (
                <div className="max-w-full overflow-x-auto max-md:shrink-0">
                  <div className="flex w-full flex-col items-stretch gap-2.5 rounded-xl border border-black/5 bg-[#f8fafc] px-3 py-2.5 sm:w-max sm:flex-row sm:flex-nowrap sm:items-end sm:gap-3">
                    <div className="alert-management-time-search max-sm:!flex-none max-sm:!min-w-0">
                      <p className="mb-1 text-[11px] font-semibold text-black/45">{L('开始时间', 'From')}</p>
                      <DateTimePicker value={createdFrom} onChange={(v) => { setCreatedFrom(v); setPage(1); }} language={language} placeholder={L('选择开始时间', 'Select start time')} />
                    </div>
                    <div className="alert-management-time-search max-sm:!flex-none max-sm:!min-w-0">
                      <p className="mb-1 text-[11px] font-semibold text-black/45">{L('结束时间', 'To')}</p>
                      <DateTimePicker value={createdTo} onChange={(v) => { setCreatedTo(v); setPage(1); }} language={language} placeholder={L('选择结束时间', 'Select end time')} />
                    </div>
                    <div className="flex h-9 shrink-0 items-center gap-2 max-sm:h-auto max-sm:flex-wrap">
                      <div className="flex h-9 items-center rounded-lg border border-black/10 bg-white p-0.5">
                        {[{ label: L('近7天', '7d'), days: 7 }, { label: L('近30天', '30d'), days: 30 }, { label: L('近90天', '90d'), days: 90 }].map((q) => (
                          <button key={q.days} onClick={() => applyQuickRange(q.days)} className="h-8 rounded-md px-2.5 text-xs font-medium text-black/55 hover:bg-[#ecfeff] hover:text-[#0e7490]">{q.label}</button>
                        ))}
                      </div>
                      {(createdFrom || createdTo) && (
                        <button onClick={() => { setCreatedFrom(''); setCreatedTo(''); setPage(1); }} aria-label={L('清除时间范围', 'Clear time range')} title={L('清除时间范围', 'Clear time range')} className="flex h-9 w-9 items-center justify-center rounded-lg border border-black/10 bg-white text-black/40 hover:bg-black/[0.03]">
                          <X size={14} />
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              )}
            </div>
            {isMobile ? (
              <div className="flex-1 min-h-0 overflow-y-auto px-3 py-3">
                {loading && rows.length === 0 ? (
                  <div className="px-4 py-12 text-center text-sm text-black/40">{L('正在加载历史告警...', 'Loading alert history...')}</div>
                ) : loadFailed && rows.length === 0 ? (
                  <div role="alert" className="flex flex-col items-center gap-2 px-4 py-10 text-center text-sm text-rose-700">
                    <span className="font-semibold">{L('加载失败，请刷新重试', 'Load failed. Refresh to retry.')}</span>
                    <button type="button" onClick={() => void loadAlerts()} className="min-h-10 rounded-lg border border-rose-300 px-3 py-1.5 text-xs font-semibold hover:bg-rose-50">{L('重试', 'Retry')}</button>
                  </div>
                ) : rows.length > 0 ? (
                  <MobileCardList>
                    {rows.map((row) => (
                      <MobileCard
                        key={row.id}
                        title={
                          <button type="button" onClick={() => setSelectedAlertId(row.id)} className="max-w-full text-left [overflow-wrap:anywhere] text-[#164e63]">
                            {row.title || '--'}
                          </button>
                        }
                        subtitle={
                          row.device_id
                            ? <button type="button" onClick={() => onNavigateToDevice?.(row.device_id!)} className="max-w-full text-left [overflow-wrap:anywhere] text-[#2b6b8f] hover:underline">{row.hostname || '--'}</button>
                            : (row.hostname || '--')
                        }
                        badge={
                          <div className="flex flex-col items-end gap-1">
                            <span className={`inline-flex whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-bold ${severityBadgeClass(row.severity)}`}>{severityLabel(row.severity, language)}</span>
                            <span className={`inline-flex whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-bold ${NOTIF_BADGE[row.notification_status || ''] || 'bg-slate-100 text-slate-500'}`}>{notificationLabel(row.notification_status)}</span>
                          </div>
                        }
                        actions={
                          <button
                            type="button"
                            onClick={() => setSelectedAlertId(row.id)}
                            className="inline-flex min-h-10 flex-1 items-center justify-center gap-1.5 rounded-lg border border-black/10 bg-white px-3 text-xs font-semibold text-black/75 active:bg-black/5"
                          >
                            <Eye size={14} />{L('查看详情', 'View detail')}
                          </button>
                        }
                      >
                        {row.message && <p className="line-clamp-2 break-words text-xs leading-4 text-black/55">{row.message}</p>}
                        <MobileCardField label={L('发生时间', 'Created')} value={formatTs(row.created_at)} />
                        <MobileCardField label={L('持续时间', 'Duration')} value={formatDuration(row.duration_seconds, language)} />
                        <MobileCardField label={L('站点', 'Site')} value={alertSiteLabel(row, siteLabels, L('未分配站点', 'Unassigned site'))} />
                      </MobileCard>
                    ))}
                  </MobileCardList>
                ) : (
                  <div className="px-4 py-12 text-center text-sm text-black/40">{L('当前筛选条件下没有历史告警。', 'No historical alerts found.')}</div>
                )}
              </div>
            ) : (
            <div className="flex-1 min-h-0 overflow-auto px-2">
              <VirtualDataTable
                rows={rows}
                columns={columns}
                getRowKey={(row) => row.id}
                language={language}
                loading={loading}
                emptyTitle={loadFailed ? L('加载失败，请刷新重试', 'Load failed. Refresh to retry.') : L('当前筛选条件下没有历史告警。', 'No historical alerts found.')}
              />
            </div>
            )}
            <div className="shrink-0 border-t border-black/5 px-3 pt-2.5 pb-[calc(0.625rem+var(--safe-bottom))] sm:px-5 sm:py-3">
              <Pagination
                currentPage={page}
                totalItems={total}
                itemsPerPage={pageSize}
                onItemsPerPageChange={(v) => { setPage(1); setPageSize(v); }}
                onPageChange={setPage}
                language={language}
                alwaysVisible
                compactWhenSinglePage
              />
            </div>
          </div>
        </div>
      </div>
      <CrudModal
        open={Boolean(selectedAlertId)}
        onClose={closeDetail}
        title={selectedItem?.title || L('告警详情', 'Alert Detail')}
        description={selectedItem && (selectedItem.occurrence_count ?? 1) > 1 ? (
          <span className="inline-flex items-center gap-1 rounded-full bg-indigo-50 px-2 py-0.5 text-xs font-bold text-indigo-600">
            <Repeat size={11} />{L(`出现 ${selectedItem.occurrence_count} 次`, `${selectedItem.occurrence_count} occurrences`)}
          </span>
        ) : undefined}
        language={language}
        size="lg"
        hideSubmit
        cancelLabel={L('关闭', 'Close')}
      >
        {detailLoading || !selectedItem ? (
          <div className="py-12 text-center text-sm text-black/40">{L('正在加载告警详情...', 'Loading alert details...')}</div>
        ) : (
          <div className="space-y-5 max-md:[overflow-wrap:anywhere]">
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <div className="rounded-2xl bg-[#f7f8fb] p-4 text-sm text-black/65">
                <p className="text-[11px] font-bold uppercase tracking-[0.18em] text-black/35">{L('基本信息', 'Basic Info')}</p>
                <div className="mt-3 space-y-2">
                  <p><span className="text-black/35">IP:</span> {selectedItem.ip_address || '--'}</p>
                  <p>
                    <span className="text-black/35">{L('主机名', 'Hostname')}:</span>{' '}
                    {selectedItem.device_id
                      ? <button onClick={() => { closeDetail(); onNavigateToDevice?.(selectedItem.device_id!); }} className="text-[#2b6b8f] hover:underline">{selectedItem.hostname || '--'}</button>
                      : (selectedItem.hostname || '--')}
                  </p>
                  <p><span className="text-black/35">{L('站点', 'Site')}:</span> {alertSiteLabel(selectedItem, siteLabels, L('未分配站点', 'Unassigned site'))}</p>
                  <p><span className="text-black/35">{L('接口', 'Interface')}:</span> {selectedItem.interface_name || '--'}</p>
                </div>
                {selectedItem.device_id && (
                  <button onClick={() => { closeDetail(); onNavigateToTopology?.(selectedItem.device_id!); }} className="mt-3 inline-flex items-center gap-1.5 text-xs font-medium text-[#2b6b8f] hover:underline">
                    <MapPin size={12} />{L('在拓扑中定位', 'Locate in Topology')}
                  </button>
                )}
              </div>
              <div className="rounded-2xl bg-[#f7f8fb] p-4 text-sm text-black/65">
                <p className="text-[11px] font-bold uppercase tracking-[0.18em] text-black/35">{L('状态信息', 'Status')}</p>
                <div className="mt-3 space-y-2">
                  <p><span className="text-black/35">{L('级别', 'Severity')}:</span> {severityLabel(selectedItem.severity, language)}</p>
                  <p><span className="text-black/35">{L('状态', 'Status')}:</span> {workflowLabel(selectedItem.workflow_status, language)}</p>
                  <p><span className="text-black/35">{L('创建时间', 'Created')}:</span> {formatTs(selectedItem.created_at)}</p>
                  <p><span className="text-black/35">{L('恢复时间', 'Resolved')}:</span> {formatTs(selectedItem.resolved_at)}</p>
                  <p><span className="text-black/35">{L('持续时间', 'Duration')}:</span> {formatDuration(selectedItem.duration_seconds, language)}</p>
                  <p><span className="text-black/35">{L('责任人', 'Assignee')}:</span> {selectedItem.assignee || L('未分派', '--')}</p>
                </div>
              </div>
            </div>
            <div>
              <p className="text-[11px] font-bold uppercase tracking-[0.18em] text-black/35">{L('告警内容', 'Alert Message')}</p>
              <div className="mt-2 rounded-2xl border border-black/8 bg-white p-4 text-sm leading-6 text-black/70">{selectedItem.message}</div>
            </div>
            {selectedDetail?.deliveries?.items?.length ? (
              <div>
                <p className="text-[11px] font-bold uppercase tracking-[0.18em] text-black/35">{L('通知投递历史', 'Notification Delivery History')}</p>
                <div className="mt-2 grid gap-2 md:grid-cols-2">
                  {Object.entries(selectedDetail.deliveries.summary || {}).map(([channel, summary]) => {
                    const stKey = String(summary.status || '').toLowerCase();
                    const errLbl = deliveryErrorLabel(summary.error_code, language);
                    return (
                      <div key={channel} className="rounded-2xl border border-black/8 bg-white p-3">
                        <div className="flex items-center gap-2">
                          <span className="text-sm font-semibold text-[#164e63]">{deliveryChannelLabel(channel, language)}</span>
                          <span className={`rounded-full px-2 py-0.5 text-[11px] font-bold ${NOTIF_BADGE[stKey] || 'bg-amber-50 text-amber-700'}`}>
                            {deliveryStatusLabel(summary.status, language)}
                          </span>
                        </div>
                        <p className="mt-1 text-xs text-black/45">
                          {L(`尝试 ${summary.attempt_no || 0} 次`, `${summary.attempt_no || 0} attempt(s)`)}{errLbl ? ` · ${errLbl}` : ''}
                        </p>
                      </div>
                    );
                  })}
                </div>
              </div>
            ) : null}
            {selectedItem.note && (
              <div>
                <p className="text-[11px] font-bold uppercase tracking-[0.18em] text-black/35">{L('处置备注', 'Response Note')}</p>
                <div className="mt-2 rounded-2xl border border-black/8 bg-white p-4 text-sm leading-6 text-black/70">{selectedItem.note}</div>
              </div>
            )}
            {selectedDetail?.timeline && selectedDetail.timeline.length > 1 && (
              <div>
                <p className="text-[11px] font-bold uppercase tracking-[0.18em] text-black/35">
                  {L('关联告警时间轴', 'Related Alert Timeline')} <span className="ml-1.5 text-black/25">({selectedDetail.timeline.length})</span>
                </p>
                <div className="mt-2 max-h-[200px] overflow-y-auto rounded-2xl border border-black/8 bg-[#fafbfc]">
                  {selectedDetail.timeline.map((tl, idx) => (
                    <div key={tl.id} className={`flex items-start gap-3 px-4 py-3 ${idx !== selectedDetail.timeline.length - 1 ? 'border-b border-black/5' : ''} ${tl.id === selectedItem.id ? 'bg-blue-50/50' : ''}`}>
                      <div className={`mt-1 h-2 w-2 flex-shrink-0 rounded-full ${tl.resolved_at ? 'bg-emerald-400' : 'bg-amber-400'}`} />
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <span className="truncate text-sm font-medium text-[#164e63]">{tl.title}</span>
                          <span className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-bold uppercase ${severityBadgeClass(tl.severity)}`}>{severityLabel(tl.severity, language)}</span>
                          {tl.id === selectedItem.id && <span className="rounded bg-blue-100 px-1.5 py-0.5 text-[11px] font-bold text-blue-600">{L('当前', 'Current')}</span>}
                        </div>
                        <div className="mt-1 flex items-center gap-3 text-xs text-black/40">
                          <span>{formatTs(tl.created_at)}</span>
                          {tl.resolved_at && <span className="text-emerald-600">{L('已恢复', 'Resolved')}</span>}
                          {tl.ack_by && <span>{L(`确认人: ${tl.ack_by}`, `Ack: ${tl.ack_by}`)}</span>}
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </CrudModal>
    </>
  );
};

export default AlertHistoryTab;

