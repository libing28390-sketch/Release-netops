import { DataTable } from '../components/DataTable';
import React, { useState, useEffect, useCallback } from 'react';
import PageHero from '../components/PageHero';
import { ActionIconButton, ActionIconGroup } from '../components/ui/ActionIconButton';
import {
  ShieldCheck,
  Terminal,
  Activity,
  User,
  Trash2,
  Download,
  PlayCircle,
  StopCircle,
  Search,
  RefreshCw,
  MoreVertical,
  History,
  WifiOff,
  AlertCircle,
  Timer,
  Info
} from 'lucide-react';
import CastPlayer from '../components/access/CastPlayer';
import GuacRecordingPlayer from '../components/access/GuacRecordingPlayer';
import Pagination from '../components/Pagination';
import { useEscapeClose } from '../hooks/useEscapeClose';
import { useIsMobile } from '../hooks/useIsMobile';
import { MobileCard, MobileCardField, MobileCardList } from '../components/ui/MobileCardList';
import { authHeaders } from '../api/http';

import { TableActionCell, TableActionHeader } from '../components/ui/TableActionColumn';
import type { TableExportData } from '../components/ui/TableExportMenu';
import { fetchAllPaginatedItems } from '../utils/pagination';
interface PAMSession {
  id: string;
  asset_id: string;
  asset_hostname: string;
  requester_username: string;
  access_level: 'normal' | 'admin';
  protocol?: 'rdp' | 'vnc' | 'ssh' | 'web' | string;
  remote_desktop_protocol?: 'rdp' | 'vnc' | string;
  session_kind?: string;
  login_username: string;
  connect_method: 'web' | 'local';
  target_ip: string;
  status: 'connecting' | 'active' | 'closed' | 'error' | 'timeout';
  connected_at: string | null;
  closed_at: string | null;
  close_reason: string;
  duration_seconds: number;
  command_count: number;
  recording_path: string;
  recording_available?: boolean;
  recording_format?: string | null;
  recording_status?: string | null;
  storage_status?: string;
  created_at: string;
  /** Set to 1 when the underlying asset has been deleted; the session row
   *  itself is preserved for audit purposes (Plan A soft-delete). */
  archived?: number;
  risk_level?: number | string;
  risk_summary?: string;
}

interface PAMCommandEvent {
  id: string;
  command_index: number;
  command_safe: string;
  canonical_action: string;
  vendor_platform?: string | null;
  cli_mode?: string | null;
  risk_level: string;
  risk_dimensions: Record<string, unknown>;
  policy_decision: string;
  confirmation_required: number;
  accepted_state?: string | null;
  execution_status?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
}

function isRemoteDesktopSession(session: PAMSession): boolean {
  const protocol = session.remote_desktop_protocol || session.protocol;
  return protocol === 'rdp' || protocol === 'vnc' || session.session_kind === 'remote_desktop';
}

function remoteDesktopProtocol(session: PAMSession): string {
  return String(session.remote_desktop_protocol || session.protocol || 'remote desktop');
}

function isGuacRecording(session: PAMSession): boolean {
  return String(session.recording_format || '').toLowerCase() === 'guac'
    || String(session.recording_path || '').toLowerCase().endsWith('.guac')
    || (isRemoteDesktopSession(session) && ['captured', 'uploaded', 'stored', 'ready'].includes(String(session.recording_status || '').toLowerCase()));
}

function recordingState(session: PAMSession): 'available' | 'pending' | 'error' | 'none' {
  const status = String(session.storage_status || '').toUpperCase();
  const recordStatus = String(session.recording_status || '').toUpperCase();
  if (status === 'READY') return 'available';
  if (['PENDING', 'UPLOADING'].includes(status) || ['RECORDING', 'CAPTURED', 'UPLOADED'].includes(recordStatus)) return 'pending';
  if (['ERROR', 'DELETED'].includes(status) || ['UNAVAILABLE', 'ERROR'].includes(recordStatus)) return 'error';
  if (session.recording_available || session.recording_path) return 'available';
  return 'none';
}

const STATUS_CONFIG = {
  active:     { dot: 'bg-emerald-500 animate-pulse', text: 'text-emerald-700', bg: 'bg-emerald-50', label: '在线', labelEn: 'Online' },
  connecting: { dot: 'bg-amber-400 animate-pulse',  text: 'text-amber-700',   bg: 'bg-amber-50',   label: '连接中', labelEn: 'Connecting' },
  closed:     { dot: 'bg-slate-300',                text: 'text-slate-500',   bg: 'bg-slate-50',   label: '已关闭', labelEn: 'Closed' },
  error:      { dot: 'bg-rose-500',                 text: 'text-rose-700',    bg: 'bg-rose-50',    label: '错误',   labelEn: 'Error' },
  timeout:    { dot: 'bg-orange-400',               text: 'text-orange-700',  bg: 'bg-orange-50',  label: '超时',   labelEn: 'Timeout' },
};

interface PAMAuditTabProps {
  language: string;
  showToast: (msg: string, type?: 'success'|'error'|'info') => void;
  /** Render only the authenticated user's historical sessions. */
  scope?: 'all' | 'mine';
  currentUsername?: string;
}

const PAMAuditTab: React.FC<PAMAuditTabProps> = ({language, showToast, scope = 'all', currentUsername = '',}) => {
  const isZh = language === 'zh';
  const isMine = scope === 'mine';
  const isMobile = useIsMobile();
  // The split navigation gives each audience a dedicated page: controlled
  // audit is the live-session view, while My History is history-only.
  const activeTab: 'active' | 'history' = isMine ? 'history' : 'active';
  const [sessions, setSessions] = useState<PAMSession[]>([]);
  const [loading, setLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [accessFilter, setAccessFilter] = useState('');
  const [methodFilter, setMethodFilter] = useState('');
  const [riskFilter, setRiskFilter] = useState('');
  const [showPlayback, setShowPlayback] = useState(false);
  const [selectedSession, setSelectedSession] = useState<PAMSession | null>(null);
  const [detailsTarget, setDetailsTarget] = useState<PAMSession | null>(null);
  useEscapeClose(Boolean(detailsTarget), () => setDetailsTarget(null));
  const [commandEvents, setCommandEvents] = useState<PAMCommandEvent[]>([]);
  const [commandEventsLoading, setCommandEventsLoading] = useState(false);
  // Kill confirmation modal
  const [killTarget, setKillTarget] = useState<PAMSession | null>(null);
  const [isKilling, setIsKilling] = useState(false);
  // Pagination — server-driven so we never pull the whole history table.
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [totalItems, setTotalItems] = useState(0);
  // Debounce the search box so we don't send a request per keystroke.
  useEffect(() => { const timer = setTimeout(() => setDebouncedSearch(searchQuery.trim()), 250); return () => clearTimeout(timer); }, [searchQuery]);
  const fetchSessions = useCallback(async () => {
    if (isMine && !currentUsername.trim()) {
      setSessions([]);
      setTotalItems(0);
      return;
    }
    setLoading(true);
    try {
      const statusFilter = activeTab === 'active' ? 'active' : 'history';
      const params = new URLSearchParams({ status: statusFilter, page: String(page), page_size: String(pageSize), });
      if (isMine) params.set('requester_username', currentUsername.trim());
      if (debouncedSearch) params.set('search', debouncedSearch);
      if (accessFilter) params.set('access_level', accessFilter);
      if (methodFilter) params.set('connect_method', methodFilter);
      if (riskFilter) params.set('risk_level', riskFilter);
      const res = await fetch(`/api/pam/sessions?${params.toString()}`, { headers: authHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (data.items) {
        setSessions(data.items);
        setTotalItems(typeof data.total === 'number' ? data.total : (data.items?.length || 0));
      }
    } catch (err) {
      showToast(isZh ? '加载会话失败' : 'Failed to load sessions', 'error');
    } finally {
      setLoading(false);
    }
  }, [accessFilter, activeTab, currentUsername, debouncedSearch, isMine, isZh, methodFilter, page, pageSize, riskFilter, showToast]);
  useEffect(() => {
    fetchSessions();
    // Auto-refresh active sessions every 15 seconds while tab is visible.
    if (activeTab === 'active') {
      const timer = setInterval(() => { if (typeof document === 'undefined' || !document.hidden) fetchSessions(); }, 15000);
      const onVisibility = () => { if (!document.hidden) fetchSessions(); };
      document.addEventListener('visibilitychange', onVisibility);
      return () => { clearInterval(timer); document.removeEventListener('visibilitychange', onVisibility); };
    }
  }, [activeTab, fetchSessions]);
  // ESC to dismiss kill confirmation modal
  useEffect(() => {
    if (!killTarget) return;
    const handler = (e: KeyboardEvent) => { if (e.key === 'Escape' && !isKilling) { e.preventDefault(); setKillTarget(null); } };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [killTarget, isKilling]);
  useEffect(() => {
    if (!detailsTarget) {
      setCommandEvents([]);
      return;
    }
    if (isRemoteDesktopSession(detailsTarget)) {
      setCommandEvents([]);
      setCommandEventsLoading(false);
      return;
    }
    let cancelled = false;
    setCommandEventsLoading(true);
    fetch(`/api/pam/sessions/${encodeURIComponent(detailsTarget.id)}/command-events?limit=100`, { headers: authHeaders() })
      .then(async (response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        return response.json();
      })
      .then((payload: { items?: PAMCommandEvent[] }) => {
        if (!cancelled) setCommandEvents(Array.isArray(payload.items) ? payload.items : []);
      })
      .catch(() => {
        if (!cancelled) showToast(isZh ? '加载命令审计失败' : 'Failed to load command audit', 'error');
      })
      .finally(() => {
        if (!cancelled) setCommandEventsLoading(false);
      });
    return () => { cancelled = true; };
  }, [authHeaders, detailsTarget, isZh, showToast]);
  const confirmKill = async () => {
    if (!killTarget) return;
    setIsKilling(true);
    try {
      const res = await fetch(`/api/pam/sessions/${killTarget.id}/kill`, { method: 'POST', headers: authHeaders() });
      if (res.ok) {
        showToast(isZh ? '会话已终止' : 'Session terminated', 'success');
        fetchSessions();
      } else {
        let detail = '';
        try {
          const body = await res.json();
          detail = body?.detail || body?.message || '';
        } catch {
          try { detail = await res.text(); } catch { /* ignore */ }
        }
        showToast(
          (isZh ? '操作失败' : 'Action failed') + (detail ? `: ${detail}` : ` (HTTP ${res.status})`),
          'error'
        );
      }
    } catch (err) {
      showToast(
        (isZh ? '网络错误' : 'Network error') + `: ${err instanceof Error ? err.message : String(err)}`,
        'error'
      );
    } finally {
      setIsKilling(false);
      setKillTarget(null);
    }
  };
  const handleDownload = async (session: PAMSession) => {
    try {
      const response = await fetch(`/api/pam/sessions/${encodeURIComponent(session.id)}/recording`, { headers: authHeaders() });
      if (!response.ok) throw new Error(response.status === 403
        ? (isZh ? '你没有权限下载此录像。' : 'You do not have permission to download this recording.')
        : `HTTP ${response.status}`);
      const blob = await response.blob();
      const objectUrl = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = objectUrl;
      anchor.download = `${session.id}.${isGuacRecording(session) ? 'guac' : 'cast'}`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
    } catch (error) {
      showToast(isZh ? `录像下载失败：${error instanceof Error ? error.message : '未知错误'}` : `Recording download failed: ${error instanceof Error ? error.message : 'Unknown error'}`, 'error');
    }
  };
  const formatDuration = (sec: number) => {
    if (!sec || sec <= 0) return '—';
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    if (h > 0) return `${h}h ${m}m`;
    return m > 0 ? `${m}m ${s}s` : `${s}s`;
  };
  const formatTime = (ts: string | null) => {
    if (!ts) return '—';
    try {
      return new Date(ts).toLocaleString(isZh ? 'zh-CN' : 'en-US', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', });
    } catch { return ts; }
  };
  const exportAllSessions = async (): Promise<TableExportData> => {
    const params = new URLSearchParams({ status: activeTab === 'active' ? 'active' : 'history' });
    if (isMine) params.set('requester_username', currentUsername.trim());
    if (debouncedSearch) params.set('search', debouncedSearch);
    if (accessFilter) params.set('access_level', accessFilter);
    if (methodFilter) params.set('connect_method', methodFilter);
    if (riskFilter) params.set('risk_level', riskFilter);
    const items = await fetchAllPaginatedItems<PAMSession>('/api/pam/sessions', params, 100);
    return {
      headers: isZh
        ? ['状态', '设备', '目标 IP', '请求者', '登录账号', '连接方式', '权限级别', '开始时间', '完成时间', '时长']
        : ['Status', 'Device', 'Target IP', 'Requester', 'Login Account', 'Connection Method', 'Access Level', 'Started', 'Completed', 'Duration'],
      rows: items.map((session) => {
        const isActive = session.status === 'active' || session.status === 'connecting';
        const status = STATUS_CONFIG[session.status] || STATUS_CONFIG.closed;
        return [
          isZh ? status.label : status.labelEn,
          session.asset_hostname || '—',
          session.target_ip || '—',
          session.requester_username || '—',
          session.login_username || '—',
          isRemoteDesktopSession(session)
            ? `${remoteDesktopProtocol(session).toUpperCase()} · ${isZh ? '图形会话' : 'Graphical session'}`
            : session.connect_method === 'local' ? (isZh ? '本地' : 'Local') : (isZh ? '浏览器终端' : 'Browser terminal'),
          session.access_level === 'admin' ? (isZh ? '特权' : 'Admin') : (isZh ? '普通' : 'Normal'),
          formatTime(session.connected_at || session.created_at),
          formatTime(session.closed_at),
          isActive ? (isZh ? '进行中' : 'Live') : formatDuration(session.duration_seconds),
        ];
      }),
    };
  };
  // The server has already filtered + paginated the results.
  // Sessions list is exactly what we need to render.
  const filteredSessions = sessions;
  const paginatedSessions = sessions;
  // Reset to first page whenever the scope or a filter changes (so the user
  // is not stranded on a page that no longer exists).
  useEffect(() => { setPage(1); }, [accessFilter, activeTab, debouncedSearch, methodFilter, riskFilter]);
  // Clamp page if total items shrink (e.g. an active session just closed).
  const totalPages = Math.max(1, Math.ceil(totalItems / pageSize));
  useEffect(() => { if (page > totalPages) setPage(totalPages); }, [page, totalPages]);
  return (
    <div className="flex flex-col h-full overflow-hidden">
      <PageHero
        icon={ShieldCheck}
        title={isMine ? (isZh ? '我的历史记录' : 'My History') : (isZh ? 'PAM 受控会话审计' : 'PAM Session Audit')}
        subtitle={isMine
          ? (isZh ? '查看本人终端会话、风险与回放记录' : 'Review your terminal sessions, risks, and recordings')
          : (isZh ? '实时监控、强制断开及录制回放' : 'Real-time monitoring, termination & playback')}
        actions={
          <div className="flex items-center gap-2">
            <ActionIconButton icon={RefreshCw} label={isZh ? '刷新' : 'Refresh'} disabled={loading} iconClassName={loading ? 'animate-spin' : undefined} onClick={fetchSessions} />
          </div>
        }
        extras={
          <div className="flex flex-wrap items-center justify-end gap-2">
            <div className="relative w-full sm:w-auto">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
              <input
                type="search"
                placeholder={isZh ? '搜索设备、用户、IP...' : 'Search device, user, IP...'}
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="min-h-[40px] sm:min-h-0 pl-10 pr-4 py-2 bg-slate-100 border-none rounded-lg text-sm focus:ring-2 focus:ring-cyan-500 w-full sm:w-64 transition-all outline-none"
              />
            </div>
            <select value={accessFilter} onChange={event => setAccessFilter(event.target.value)} className="min-h-[40px] sm:min-h-0 flex-1 sm:flex-none rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs text-slate-600 outline-none">
              <option value="">{isZh ? '全部权限' : 'All access'}</option>
              <option value="normal">{isZh ? '普通' : 'Normal'}</option>
              <option value="admin">{isZh ? '特权' : 'Privileged'}</option>
            </select>
            <select value={methodFilter} onChange={event => setMethodFilter(event.target.value)} className="min-h-[40px] sm:min-h-0 flex-1 sm:flex-none rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs text-slate-600 outline-none">
              <option value="">{isZh ? '全部方式' : 'All methods'}</option>
              <option value="web">{isZh ? '浏览器终端' : 'Browser'}</option>
              <option value="local">{isZh ? '本地终端' : 'Local'}</option>
            </select>
            <select value={riskFilter} onChange={event => setRiskFilter(event.target.value)} className="min-h-[40px] sm:min-h-0 flex-1 sm:flex-none rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs text-slate-600 outline-none">
              <option value="">{isZh ? '全部风险' : 'All risk'}</option>
              <option value="risky">{isZh ? '存在风险' : 'Risky'}</option>
              <option value="safe">{isZh ? '安全/未命中' : 'Safe'}</option>
            </select>
          </div>
        }
      />
      <div className="flex-1 overflow-auto px-3 py-3 sm:px-6 sm:py-5 pb-[calc(0.75rem+var(--safe-bottom))] sm:pb-5" style={{ background: 'rgba(248, 250, 252, 0.5)' }}>
      {/* ── Table ── */}
      <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
          {filteredSessions.length === 0 && !loading ? (
            /* Empty state */
            <div className="flex flex-col items-center justify-center py-20 gap-4 text-slate-400">
              {activeTab === 'active' ? (
                <>
                  <WifiOff className="w-12 h-12 text-slate-200" />
                  <p className="text-sm font-medium">{isZh ? '当前没有活跃的受控会话' : 'No active sessions right now'}</p>
                  <p className="text-xs text-slate-300"> {isZh ? '通过"操作工作台"发起 Web 登录后，会话将在此显示' : 'Sessions appear here after launching a Web login from the Workspace'} </p>
                </>
              ) : (
                <>
                  <History className="w-12 h-12 text-slate-200" />
                  <p className="text-sm font-medium">{isZh ? '暂无历史会话记录' : 'No session history yet'}</p>
                  <p className="text-xs text-slate-300"> {isZh ? '已关闭的会话将在此归档' : 'Closed sessions will be archived here'} </p>
                </>
              )}
            </div>
          ) : isMobile ? (
            <MobileCardList className="p-3">
              {loading && filteredSessions.length === 0 ? (
                <div className="py-12 text-center text-sm text-slate-400">
                  <RefreshCw className="mr-2 inline-block h-4 w-4 animate-spin" />
                  {isZh ? '加载中...' : 'Loading...'}
                </div>
              ) : paginatedSessions.map((s) => {
                const cfg = STATUS_CONFIG[s.status] || STATUS_CONFIG.closed;
                const isActive = s.status === 'active' || s.status === 'connecting';
                const recState = recordingState(s);
                return (
                  <MobileCard
                    key={s.id}
                    title={s.asset_hostname || '—'}
                    subtitle={s.target_ip || '—'}
                    badge={
                      <span className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[11px] font-semibold ${cfg.bg} ${cfg.text}`}>
                        <span className={`h-1.5 w-1.5 rounded-full ${cfg.dot}`} />
                        {isZh ? cfg.label : cfg.labelEn}
                      </span>
                    }
                    actions={
                      <>
                        <button
                          type="button"
                          onClick={() => setDetailsTarget(s)}
                          className="inline-flex min-h-[40px] items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-700"
                        >
                          <Info size={14} />{isZh ? '详情' : 'Details'}
                        </button>
                        {isActive ? (
                          <button
                            type="button"
                            onClick={() => setKillTarget(s)}
                            className="inline-flex min-h-[40px] items-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-3 text-xs font-semibold text-rose-700"
                          >
                            <StopCircle size={14} />{isZh ? '强制切断' : 'Kill'}
                          </button>
                        ) : recState === 'available' ? (
                          <>
                            <button
                              type="button"
                              onClick={() => void handleDownload(s)}
                              className="inline-flex min-h-[40px] items-center gap-1.5 rounded-lg border border-cyan-200 bg-cyan-50 px-3 text-xs font-semibold text-cyan-700"
                            >
                              <Download size={14} />{isZh ? '下载' : 'Download'}
                            </button>
                            <button
                              type="button"
                              onClick={() => { setSelectedSession(s); setShowPlayback(true); }}
                              className="inline-flex min-h-[40px] items-center gap-1.5 rounded-lg bg-cyan-600 px-3 text-xs font-semibold text-white"
                            >
                              <PlayCircle size={14} />{isZh ? '回放' : 'Play'}
                            </button>
                          </>
                        ) : recState === 'pending' ? (
                          <span className="inline-flex items-center gap-1 rounded-lg bg-amber-50 px-2 py-1 text-[11px] font-semibold text-amber-700">
                            <RefreshCw size={11} className="animate-spin" />{isZh ? '归档中' : 'Archiving'}
                          </span>
                        ) : recState === 'error' ? (
                          <span className="inline-flex items-center gap-1 rounded-lg bg-rose-50 px-2 py-1 text-[11px] font-semibold text-rose-600">
                            <AlertCircle size={11} />{isZh ? '录像不可用' : 'Unavailable'}
                          </span>
                        ) : null}
                      </>
                    }
                  >
                    <MobileCardField label={isZh ? '请求者' : 'Requester'} value={s.requester_username || '—'} />
                    <MobileCardField label={isZh ? '登录账号' : 'Login Account'} value={s.login_username || '—'} />
                    <MobileCardField
                      label={isZh ? '方式 / 权限' : 'Method / Access'}
                      value={`${isRemoteDesktopSession(s) ? remoteDesktopProtocol(s).toUpperCase() : s.connect_method === 'local' ? (isZh ? '本地' : 'Local') : (isZh ? '浏览器终端' : 'Browser')} · ${s.access_level === 'admin' ? (isZh ? '特权' : 'Admin') : (isZh ? '普通' : 'Normal')}`}
                    />
                    <MobileCardField label={isZh ? '开始时间' : 'Started'} value={formatTime(s.connected_at || s.created_at)} />
                    <MobileCardField label={isZh ? '时长' : 'Duration'} value={isActive ? (isZh ? '进行中' : 'Live') : formatDuration(s.duration_seconds)} />
                    {Number((s as any).risk_level || 0) > 0 && (
                      <div className={`mt-1 rounded-lg border px-2 py-1 text-[11px] font-medium ${(s as any).risk_level === 2 ? 'border-rose-200 bg-rose-50 text-rose-700' : 'border-amber-200 bg-amber-50 text-amber-700'}`}>
                        {(s as any).risk_summary || ((s as any).risk_level === 2 ? (isZh ? '极高风险' : 'High risk') : (isZh ? '中等风险' : 'Medium risk'))}
                      </div>
                    )}
                  </MobileCard>
                );
              })}
            </MobileCardList>
          ) : (
            <DataTable unstyled exportConfig={{ filename: 'pam-audit-history', language: isZh ? 'zh' : 'en', exportData: exportAllSessions }} className="nx-data-table text-left">
              <thead>
                <tr className="bg-slate-50 border-b border-slate-200">
                  <th className="px-6 py-4 text-xs font-semibold text-slate-500 uppercase tracking-wider w-28">{isZh ? '状态' : 'Status'}</th>
                  <th className="px-6 py-4 text-xs font-semibold text-slate-500 uppercase tracking-wider">{isZh ? '设备' : 'Device'}</th>
                  <th className="px-6 py-4 text-xs font-semibold text-slate-500 uppercase tracking-wider">{isZh ? '目标 IP' : 'Target IP'}</th>
                  <th className="px-6 py-4 text-xs font-semibold text-slate-500 uppercase tracking-wider">{isZh ? '请求者' : 'Requester'}</th>
                  <th className="px-6 py-4 text-xs font-semibold text-slate-500 uppercase tracking-wider">{isZh ? '登录账号' : 'Login Account'}</th>
                  <th className="px-6 py-4 text-xs font-semibold text-slate-500 uppercase tracking-wider">{isZh ? '连接方式' : 'Connection Method'}</th>
                  <th className="px-6 py-4 text-xs font-semibold text-slate-500 uppercase tracking-wider">{isZh ? '权限级别' : 'Access Level'}</th>
                  <th className="px-6 py-4 text-xs font-semibold text-slate-500 uppercase tracking-wider">{isZh ? '开始时间' : 'Started'}</th>
                  <th className="px-6 py-4 text-xs font-semibold text-slate-500 uppercase tracking-wider">{isZh ? '完成时间' : 'Completed'}</th>
                  <th className="px-6 py-4 text-xs font-semibold text-slate-500 uppercase tracking-wider">{isZh ? '时长' : 'Duration'}</th>
                  <TableActionHeader className="px-6 py-4 text-xs font-semibold text-slate-500 uppercase tracking-wider text-right" style={{ textAlign: 'right' }}>{isZh ? '操作' : 'Actions'}</TableActionHeader>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {loading && filteredSessions.length === 0 ? (
                  <tr>
                    <td colSpan={11} className="px-6 py-12 text-center text-slate-400 text-sm">
                      <RefreshCw className="w-5 h-5 animate-spin inline-block mr-2" />
                      {isZh ? '加载中...' : 'Loading...'}
                    </td>
                  </tr>
                ) : paginatedSessions.map(s => {
                  const cfg = STATUS_CONFIG[s.status] || STATUS_CONFIG.closed;
                  const isActive = s.status === 'active' || s.status === 'connecting';
                  return (
                    <tr key={s.id} className="hover:bg-slate-50/80 transition-colors group">
                      {/* Status */}
                      <td className="px-6 py-4">
                        <div className={`inline-flex items-center gap-2 px-2.5 py-1 rounded-full ${cfg.bg}`}>
                          <span className={`w-2 h-2 rounded-full flex-shrink-0 ${cfg.dot}`} />
                          <span className={`text-xs font-semibold ${cfg.text}`}>
                            {isZh ? cfg.label : cfg.labelEn}
                          </span>
                        </div>
                      </td>
                      {/* Device */}
                      <td className="px-6 py-4">
                        <div className="flex items-center gap-3">
                          <div className="flex flex-col">
                            <div className="flex items-center gap-1.5">
                              <span className="text-sm font-semibold text-slate-900">{s.asset_hostname || '—'}</span>
                              {s.archived ? (
                                <span
                                  className="inline-flex items-center px-1.5 py-0.5 rounded-md text-[11px] font-bold uppercase tracking-wider bg-slate-100 text-slate-500 border border-slate-200"
                                  title={isZh ? '关联资产已删除，会话记录已归档保留' : 'Underlying asset removed; session archived for audit'}
                                >
                                  {isZh ? '已归档' : 'Archived'}
                                </span>
                              ) : null}
                            </div>
                          </div>
                          {(s as any).risk_level > 0 && (
                            <div
                              className={`group relative p-1.5 rounded-lg border ${(s as any).risk_level === 2 ? 'bg-rose-50 border-rose-200 text-rose-500' : 'bg-amber-50 border-amber-200 text-amber-500'}`}
                              title={(s as any).risk_summary}
                            >
                              <AlertCircle className="w-4 h-4" />
                              <div className="absolute bottom-full left-1/2 -translate-x-1/2 mb-2 w-48 p-2 bg-slate-900 text-white text-[10px] rounded shadow-xl opacity-0 group-hover:opacity-100 transition-opacity pointer-events-none z-10">
                                <div className="font-bold mb-1">{(s as any).risk_level === 2 ? '极高风险' : '中等风险'}</div>
                                {(s as any).risk_summary}
                              </div>
                            </div>
                          )}
                        </div>
                      </td>
                      <td className="px-6 py-4 font-mono text-xs text-slate-500">{s.target_ip || '—'}</td>
                      {/* Requester */}
                      <td className="px-6 py-4">
                        <div className="flex items-center gap-2">
                          <div className="w-7 h-7 bg-cyan-50 rounded-full flex items-center justify-center flex-shrink-0"> <User className="w-3.5 h-3.5 text-cyan-500" /> </div>
                          <span className="text-sm text-slate-700">{s.requester_username || '—'}</span>
                        </div>
                      </td>
                      {/* Login account */}
                      <td className="px-6 py-4"> <span className="font-mono text-xs text-slate-600 bg-slate-100 px-2 py-1 rounded"> {s.login_username || '—'} </span> </td>
                      <td className="px-6 py-4 text-xs text-slate-600">
                        {isRemoteDesktopSession(s)
                          ? <span className="inline-flex items-center gap-1.5"><span className="rounded bg-violet-50 px-1.5 py-0.5 text-[11px] font-bold text-violet-700">{remoteDesktopProtocol(s).toUpperCase()}</span>{isZh ? '图形会话' : 'Graphical session'}</span>
                          : s.connect_method === 'local' ? (isZh ? '本地' : 'Local') : (isZh ? '浏览器终端' : 'Browser terminal')}
                      </td>
                      {/* Access level */}
                      <td className="px-6 py-4">
                        <span className={`px-2 py-1 rounded-md text-[11px] font-bold uppercase tracking-wider ${
                          s.access_level === 'admin'
                            ? 'bg-rose-50 text-rose-600'
                            : 'bg-blue-50 text-blue-600'
                        }`}>
                          {s.access_level === 'admin' ? (isZh ? '特权' : 'Admin') : (isZh ? '普通' : 'Normal')}
                        </span>
                      </td>
                      {/* Start / completion timestamps are separate columns for reliable export. */}
                      <td className="px-6 py-4 text-xs text-slate-500">{formatTime(s.connected_at || s.created_at)}</td>
                      <td className="px-6 py-4 text-xs text-slate-500">{formatTime(s.closed_at)}</td>
                      {/* Duration */}
                      <td className="px-6 py-4">
                        <div className="flex items-center gap-1.5 text-sm text-slate-600">
                          <Timer className="w-3.5 h-3.5 text-slate-300 flex-shrink-0" />
                          {isActive ? (
                            <span className="text-emerald-600 font-medium">{isZh ? '进行中' : 'Live'}</span>
                          ) : (
                            formatDuration(s.duration_seconds)
                          )}
                        </div>
                      </td>
                      {/* Actions */}
                      <TableActionCell className="px-6 py-4 text-right">
                        <ActionIconGroup label={isZh ? '会话操作' : 'Session actions'}>
                          <ActionIconButton icon={Info} label={isZh ? '查看详情' : 'View Details'} onClick={() => setDetailsTarget(s)} />
                          {isActive ? (
                            <ActionIconButton icon={StopCircle} label={isZh ? '强制切断' : 'Kill Session'} variant="danger" onClick={() => setKillTarget(s)} />
                          ) : recordingState(s) === 'available' ? (
                            <>
                              <ActionIconButton icon={Download} label={isZh ? '下载录像' : 'Download recording'} variant="accent" onClick={() => void handleDownload(s)} />
                              <ActionIconButton
                                icon={PlayCircle}
                                label={isGuacRecording(s) ? (isZh ? '播放图形录像' : 'Play graphical recording') : (isZh ? '回溯回放' : 'Playback')}
                                variant="accent"
                                onClick={() => {
                                  setSelectedSession(s);
                                  setShowPlayback(true);
                                }}
                              />
                            </>
                          ) : recordingState(s) === 'pending' ? (
                            <span className="inline-flex items-center gap-1.5 rounded-lg bg-amber-50 px-2 py-1 text-[10px] font-semibold text-amber-700">
                              <RefreshCw size={11} className="animate-spin" />{isZh ? '录像归档 / 存储重试中' : 'Recording archive / storage retry in progress'}
                            </span>
                          ) : recordingState(s) === 'error' ? (
                            <span className="inline-flex items-center gap-1.5 rounded-lg bg-rose-50 px-2 py-1 text-[11px] font-semibold text-rose-600" title={isZh ? '录像暂不可用，请检查存储状态' : 'Recording unavailable; check storage status'}>
                              <AlertCircle size={11} />{isZh ? '录像不可用' : 'Recording unavailable'}
                            </span>
                          ) : (
                            <span className="text-[10px] text-slate-300 px-2">
                              {s.connect_method === 'local'
                                ? (isZh ? '本地终端·无录像' : 'Local · No recording')
                                : (isZh ? '无录像' : 'No recording')}
                            </span>
                          )}
                        </ActionIconGroup>
                      </TableActionCell>
                    </tr>
                  );
                })}
              </tbody>
            </DataTable>
          )}
        </div>
        {/* Pagination (matching style used across the app) */}
        {filteredSessions.length > 0 && (
          <div className="mt-4 rounded-2xl bg-white border border-slate-200 overflow-hidden">
            <Pagination
              currentPage={page}
              totalItems={totalItems}
              onPageChange={setPage}
              itemsPerPage={pageSize}
              onItemsPerPageChange={(n) => { setPageSize(n); setPage(1); }}
              language={language}
            />
          </div>
        )}
        {activeTab === 'active' && filteredSessions.length > 0 && (
          <div className="mt-2 flex items-center justify-end text-[11px] text-slate-400 px-2">
            <span className="flex items-center gap-1.5">
              <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
              {isZh ? '每 15 秒自动刷新' : 'Auto-refresh every 15s'}
            </span>
          </div>
        )}
      </div>
      {/* ── CastPlayer Modal ── */}
      {showPlayback && selectedSession && (
        isGuacRecording(selectedSession) ? (
          <GuacRecordingPlayer
            sessionId={selectedSession.id}
            protocol={remoteDesktopProtocol(selectedSession)}
            accessLevel={selectedSession.access_level}
            sessionMeta={{
              hostname: selectedSession.asset_hostname,
              ip: selectedSession.target_ip,
              loginUser: selectedSession.login_username,
              requester: selectedSession.requester_username,
              connectedAt: selectedSession.connected_at,
            }}
            onClose={() => {
              setShowPlayback(false);
              setSelectedSession(null);
            }}
            isZh={isZh}
          />
        ) : (
          <CastPlayer
            sessionId={selectedSession.id}
            totalDuration={selectedSession.duration_seconds || 0}
            sessionMeta={{
              hostname: selectedSession.asset_hostname,
              ip: selectedSession.target_ip,
              loginUser: selectedSession.login_username,
              requester: selectedSession.requester_username,
              connectedAt: selectedSession.connected_at,
            }}
            onClose={() => {
              setShowPlayback(false);
              setSelectedSession(null);
            }}
            isZh={isZh}
          />
        )
      )}
      {detailsTarget && (
        <div className="fixed inset-0 z-[190] flex items-end sm:items-center justify-center bg-black/45 p-0 sm:p-4 backdrop-blur-sm" onClick={() => setDetailsTarget(null)}>
          <div className="max-h-[92dvh] w-full max-w-lg overflow-y-auto rounded-t-2xl sm:rounded-2xl border border-slate-200 bg-white px-4 pt-4 pb-[calc(1rem+var(--safe-bottom))] sm:p-6 shadow-2xl" onClick={event => event.stopPropagation()}>
            <div className="flex items-center justify-between">
              <div className="min-w-0">
                <h3 className="text-base font-bold text-slate-900">{isZh ? '会话审计详情' : 'Session Audit Details'}</h3>
                <p className="mt-1 break-all font-mono text-[10px] text-slate-400">{detailsTarget.id}</p>
              </div>
              <button type="button" onClick={() => setDetailsTarget(null)} aria-label={isZh ? '关闭详情' : 'Close details'} className="flex min-h-[40px] min-w-[40px] shrink-0 items-center justify-center rounded-lg px-2 py-1 text-slate-400 hover:bg-slate-100">×</button>
            </div>
            <dl className="mt-5 grid grid-cols-1 sm:grid-cols-2 gap-x-5 gap-y-3 text-xs">
              {[
                [isZh ? '设备' : 'Device', `${detailsTarget.asset_hostname || '—'} (${detailsTarget.target_ip || '—'})`],
                [isZh ? '请求者' : 'Requester', detailsTarget.requester_username || '—'],
                [isZh ? '登录账号' : 'Login account', detailsTarget.login_username || '—'],
                [isZh ? '协议 / 访问方式' : 'Protocol / Method', isRemoteDesktopSession(detailsTarget) ? `${remoteDesktopProtocol(detailsTarget).toUpperCase()} · ${isZh ? '图形会话' : 'Graphical session'}` : detailsTarget.connect_method === 'local' ? (isZh ? '本地终端' : 'Local terminal') : (isZh ? '浏览器终端' : 'Browser terminal')],
                [isZh ? '权限' : 'Access', detailsTarget.access_level === 'admin' ? (isZh ? '特权' : 'Privileged') : (isZh ? '普通' : 'Normal')],
                [isZh ? '命令数' : 'Commands', isRemoteDesktopSession(detailsTarget) ? '—' : String(detailsTarget.command_count || 0)],
                [isZh ? '开始时间' : 'Started', formatTime(detailsTarget.connected_at || detailsTarget.created_at)],
                [isZh ? '完成时间' : 'Completed', formatTime(detailsTarget.closed_at)],
                [isZh ? '关闭原因' : 'Close reason', detailsTarget.close_reason || '—'],
                [isZh ? '录像' : 'Recording', recordingState(detailsTarget) === 'available'
                  ? `${isGuacRecording(detailsTarget) ? '.guac' : detailsTarget.recording_format || '.cast'} · ${isZh ? '可用' : 'Available'}`
                  : recordingState(detailsTarget) === 'pending' ? (isZh ? '归档或存储重试中' : 'Archiving or storage retrying')
                    : recordingState(detailsTarget) === 'error' ? (isZh ? '暂不可用' : 'Unavailable') : (isZh ? '无' : 'None')],
              ].map(([label, value]) => (
                <div key={label}>
                  <dt className="text-[10px] font-bold uppercase tracking-wider text-slate-400">{label}</dt>
                  <dd className="mt-1 break-words font-medium text-slate-700">{value}</dd>
                </div>
              ))}
            </dl>
            <div className={`mt-5 rounded-xl border px-4 py-3 text-xs ${
              Number(detailsTarget.risk_level || 0) > 0 ? 'border-amber-200 bg-amber-50 text-amber-800' : 'border-slate-200 bg-slate-50 text-slate-600'
            }`}>
              <p className="font-bold">{isZh ? '风险分析' : 'Risk analysis'}</p>
              <p className="mt-1">{detailsTarget.risk_summary || (isZh ? '未命中已知风险命令。' : 'No known risky commands matched.')}</p>
            </div>
            <div className="mt-5 rounded-xl border border-slate-200 bg-slate-50 p-4">
              <div className="flex items-center justify-between"><p className="text-xs font-bold text-slate-700">{isZh ? '结构化命令审计' : 'Structured command audit'}</p><span className="text-[10px] text-slate-400">{commandEvents.length} / {detailsTarget.command_count || 0}</span></div>
              {commandEventsLoading ? <p className="mt-3 text-xs text-slate-400">{isZh ? '加载中...' : 'Loading...'}</p> : commandEvents.length === 0 ? <p className="mt-3 text-xs text-slate-400">{isZh ? '暂无结构化命令事件（旧会话可能只有录像）' : 'No structured command events for this session.'}</p> : (
                <div className="mt-3 max-h-52 space-y-2 overflow-auto">
                  {commandEvents.map((event) => <div key={event.id} className="rounded-lg border border-slate-200 bg-white p-2 text-[11px]"><div className="flex items-center justify-between gap-2"><span className="font-mono text-slate-700">#{event.command_index} {event.command_safe}</span><span className={`rounded px-1.5 py-0.5 font-bold ${event.policy_decision === 'BLOCK' ? 'bg-rose-100 text-rose-700' : event.policy_decision === 'CONFIRM' ? 'bg-amber-100 text-amber-700' : 'bg-emerald-100 text-emerald-700'}`}>{event.policy_decision}</span></div><div className="mt-1 text-slate-400">{event.canonical_action} · {event.risk_level} · {event.cli_mode || 'mode unknown'}</div><div className="mt-1 flex gap-2 text-[10px] text-slate-500"><span>accept: {event.accepted_state || 'unknown'}</span><span>execution: {event.execution_status || 'pending'}</span></div></div>)}
                </div>
              )}
            </div>
          </div>
        </div>
      )}
      {/* ── Kill Session Confirmation Modal ── */}
      {killTarget && (
        <div className="fixed inset-0 z-[200] flex items-end sm:items-center justify-center p-0 sm:p-4">
          <div className="absolute inset-0 bg-black/60 backdrop-blur-sm" onClick={() => !isKilling && setKillTarget(null)} />
          <div className="relative max-h-[92dvh] w-full max-w-md overflow-y-auto bg-white rounded-t-2xl sm:rounded-2xl shadow-2xl border border-rose-100">
            {/* Warning header */}
            <div className="bg-gradient-to-r from-rose-500 to-red-600 px-6 py-4 flex items-center gap-3">
              <div className="w-10 h-10 rounded-full bg-white/20 flex items-center justify-center"> <AlertCircle className="w-5 h-5 text-white" /> </div>
              <div>
                <h3 className="text-base font-bold text-white"> {isZh ? '强制断开会话' : 'Terminate Session'} </h3>
                <p className="text-xs text-rose-100 mt-0.5"> {isZh ? '此操作不可撤销' : 'This action cannot be undone'} </p>
              </div>
            </div>
            {/* Body */}
            <div className="px-6 py-5 space-y-4">
              <p className="text-sm text-slate-700 leading-relaxed">
                {isZh
                  ? '确定要强制断开以下会话吗？用户当前的操作将被立即中断，已执行的命令不会回滚。'
                  : 'Are you sure you want to terminate the following session? The user\'s current operation will be interrupted immediately. Executed commands cannot be rolled back.'}
              </p>
              <div className="bg-slate-50 border border-slate-200 rounded-lg p-4 space-y-2 text-xs">
                <div className="flex items-start justify-between gap-4">
                  <span className="text-slate-400 font-medium">{isZh ? '目标设备' : 'Device'}</span>
                  <span className="font-mono font-bold text-slate-700 text-right truncate"> {killTarget.asset_hostname || killTarget.target_ip} </span>
                </div>
                <div className="flex items-start justify-between gap-4">
                  <span className="text-slate-400 font-medium">{isZh ? 'IP 地址' : 'IP Address'}</span>
                  <span className="font-mono text-slate-600">{killTarget.target_ip}</span>
                </div>
                <div className="flex items-start justify-between gap-4">
                  <span className="text-slate-400 font-medium">{isZh ? '登录账号' : 'Login User'}</span>
                  <span className="font-mono text-slate-600">{killTarget.login_username}</span>
                </div>
                <div className="flex items-start justify-between gap-4">
                  <span className="text-slate-400 font-medium">{isZh ? '请求者' : 'Requester'}</span>
                  <span className="font-mono text-slate-600">{killTarget.requester_username}</span>
                </div>
                <div className="flex items-start justify-between gap-4">
                  <span className="text-slate-400 font-medium">{isZh ? '权限级别' : 'Access Level'}</span>
                  <span className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${
                    killTarget.access_level === 'admin' ? 'bg-amber-100 text-amber-700' : 'bg-cyan-100 text-cyan-700'
                  }`}>
                    {killTarget.access_level.toUpperCase()}
                  </span>
                </div>
              </div>
            </div>
            {/* Actions */}
            <div className="px-4 pt-4 pb-[calc(1rem+var(--safe-bottom))] sm:px-6 sm:py-4 bg-slate-50 border-t border-slate-100 flex items-center justify-end gap-2">
              <button
                onClick={() => setKillTarget(null)}
                disabled={isKilling}
                className="px-4 py-2 text-sm font-semibold text-slate-600 hover:bg-slate-200 rounded-lg transition-colors disabled:opacity-50"
              >
                {isZh ? '取消' : 'Cancel'}
              </button>
              <button
                onClick={confirmKill}
                disabled={isKilling}
                className="px-4 py-2 text-sm font-bold text-white bg-gradient-to-r from-rose-500 to-red-600 hover:from-rose-600 hover:to-red-700 rounded-lg shadow-md shadow-rose-500/30 transition-all disabled:opacity-50 flex items-center gap-2"
              >
                {isKilling ? (
                  <>
                    <RefreshCw className="w-4 h-4 animate-spin" />
                    {isZh ? '断开中...' : 'Terminating...'}
                  </>
                ) : (
                  <>
                    <StopCircle className="w-4 h-4" />
                    {isZh ? '确认强制断开' : 'Confirm Terminate'}
                  </>
                )}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default PAMAuditTab;

