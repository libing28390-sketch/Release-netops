import { DataTable } from '../components/DataTable';
import React, { useEffect, useState, useCallback, useMemo, useRef } from 'react';
import { useLocation } from 'react-router-dom';
import { Plus, X, Trash2, Pencil, Search, Terminal, XCircle, Wand2, ChevronDown, ChevronUp, CheckCircle2, MessageSquare, AlertCircle, SearchCode, Copy, Filter, RotateCcw } from 'lucide-react';
import { authHeaders } from '../api/http';
import Pagination from '../components/Pagination';
import PageHero from '../components/PageHero';
import { ActionButton, ActionIconButton, ActionIconGroup } from '../components/ui/ActionIconButton';
import { CrudModal } from '../components/ui/CrudModal';
import { ListToolbar } from '../components/ui/TableListControls';
import { useEscapeClose } from '../hooks/useEscapeClose';
import { fetchAllPaginatedItems } from '../utils/pagination';
import { TEXTFSM_VENDOR_OPTIONS, getEditorSelection, getPlatformFamilyOption, getVendorOption, TEXTFSM_VERSION_LABELS } from './textfsmPlatformCatalog';
import { TableActionHeader } from '../components/ui/TableActionColumn';
import { useIsMobile } from '../hooks/useIsMobile';
import { MobileCard, MobileCardField, MobileCardList } from '../components/ui/MobileCardList';

interface Script {
  id: string; name: string; content: string; description: string; platform: string; category: string;
  script_type: string; author: string; version: string; status: string; submitter_name?: string;
  approver_username?: string; rejected_reason?: string; updated_at?: string; risk_level?: 'low' | 'medium' | 'high'; risk_findings?: string[];
}
interface UserInfo { id?: string; username: string; role?: string }

const HIGH_RISK_RULES: Array<[RegExp, string, string]> = [
  [/\brm\s+-[a-z]*r[a-z]*f\b|\brm\s+-[a-z]*f[a-z]*r\b/i, '强制递归删除文件 (rm -rf)', 'Recursive force delete (rm -rf)'],
  [/\bmkfs(?:\.[a-z0-9]+)?\b/i, '格式化磁盘分区 (mkfs)', 'Filesystem format (mkfs)'],
  [/\bdd\s+if=.*\bof=\/dev\//i, '直接覆写块设备 (dd of=/dev/)', 'Direct block device write (dd)'],
  [/\b(?:reboot|shutdown|poweroff|halt|init\s+[06])\b/i, '主机重启或关机指令', 'Host reboot / shutdown command'],
  [/\breset\s+saved-configuration\b|\bwrite\s+erase\b|\berase\s+startup-config\b/i, '清空网络设备启动配置', 'Erase network device startup config'],
  [/\b(?:reload|format\s+flash:|delete\s+\/unreserved)\b/i, '网络设备重启或不可恢复删除', 'Network device reload / unreserved delete'],
  [/\biptables\s+-F\b|\bufw\s+disable\b/i, '清空或关闭主机防火墙', 'Flush or disable host firewall'],
];
const MEDIUM_RISK_RULES: Array<[RegExp, string, string]> = [
  [/\bdisplay\s+ip\s+routing-table\s+verbose\b/i, '拉取全量详细路由表（大网易超时）', 'Full verbose routing table dump'],
  [/\bsystemctl\s+(?:stop|restart|disable)\b|\bservice\s+\S+\s+(?:stop|restart)\b/i, '停止或重启系统服务', 'Stop or restart system service'],
  [/\bkill\s+-9\b|\bpkill\s+-9\b/i, '强制终止进程 (kill -9)', 'Force kill process (kill -9)'],
  [/^\s*(?:system-view|configure\s+terminal)\b/im, '进入网络设备配置视图', 'Enter device configuration mode'],
];
const analyzeScriptRisk = (content: string | undefined, zh: boolean): { level: 'low' | 'medium' | 'high'; findings: string[] } => {
  const eff = String(content || '').split('\n').filter((l) => !l.trimStart().startsWith('#')).join('\n');
  const high = HIGH_RISK_RULES.filter(([re]) => re.test(eff)).map(([, z, e]) => (zh ? z : e));
  const med = MEDIUM_RISK_RULES.filter(([re]) => re.test(eff)).map(([, z, e]) => (zh ? z : e));
  return high.length ? { level: 'high', findings: [...high, ...med] } : med.length ? { level: 'medium', findings: med } : { level: 'low', findings: [] };
};
const STATUS_MAP: Record<string, { zh: string; en: string; cls: string }> = {
  draft: { zh: '草稿', en: 'Draft', cls: 'text-slate-500 bg-slate-50 dark:bg-slate-800/50 border-slate-200 dark:border-slate-700' },
  pending_audit: { zh: '待审核', en: 'Pending', cls: 'text-amber-500 bg-amber-50 dark:bg-amber-500/10 border-amber-200 dark:border-amber-500/20' },
  released: { zh: '已发布', en: 'Released', cls: 'text-emerald-500 bg-emerald-50 dark:bg-emerald-500/10 border-emerald-200 dark:border-emerald-500/20' },
  rejected: { zh: '已驳回', en: 'Rejected', cls: 'text-rose-500 bg-rose-50 dark:bg-rose-500/10 border-rose-200 dark:border-rose-500/20' },
};
const SCRIPT_TYPE_OPTIONS: Array<[string, string, string]> = [['shell', 'Shell', 'Shell'], ['python', 'Python', 'Python'], ['cli', 'CLI 网络命令行', 'CLI (Network)']];
const PLATFORM_OPTIONS = [{ value: 'All', zh: '全部平台', en: 'All platforms' }, { value: 'Linux', zh: 'Linux', en: 'Linux' }, ...TEXTFSM_VENDOR_OPTIONS.map((v) => ({ value: v.value, zh: v.label, en: v.labelEn }))];

const ScriptManagementTab: React.FC<{ language: string; showToast: (msg: string, type: 'success' | 'error' | 'info') => void; view?: 'scripts' | 'nsot' }> = ({ language, showToast, view = 'scripts' }) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const L = <T,>(a: T, b: T): T => (zh ? a : b);
  const location = useLocation();
  const scriptDomain: 'all' | 'network' | 'server' = location.pathname.endsWith('/network') ? 'network' : location.pathname.endsWith('/server') ? 'server' : 'all';
  const [scripts, setScripts] = useState<Script[]>([]);
  const [users, setUsers] = useState<UserInfo[]>([]);
  const [currentUser, setCurrentUser] = useState('');
  const [loading, setLoading] = useState(true);
  const [searchQuery, setSearchQuery] = useState(() => new URLSearchParams(location.search).get('q') || '');
  const [platformFilter, setPlatformFilter] = useState('All');
  const [nsotVendorFilter, setNsotVendorFilter] = useState('All');
  const [categoryFilter, setCategoryFilter] = useState<'all' | 'inspection' | 'change' | 'system'>('all');
  const [typeFilter, setTypeFilter] = useState('All');
  const [statusFilter, setStatusFilter] = useState('All');
  const [showAdvancedFilters, setShowAdvancedFilters] = useState(false);
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [modalMode, setModalMode] = useState<'create' | 'edit'>('create');
  const [editForm, setEditForm] = useState<Partial<Script>>({});
  const [showConfirmModal, setShowConfirmModal] = useState(false);
  const [showRejectPrompt, setShowRejectPrompt] = useState(false);
  const [rejectReason, setRejectReason] = useState('');
  const [auditorSearch, setAuditorSearch] = useState('');
  const [showAuditorDropdown, setShowAuditorDropdown] = useState(false);
  const [validating, setValidating] = useState(false);
  const [validationResult, setValidationResult] = useState<{ valid: boolean; syntax_errors: string[]; syntax_warnings: string[]; output_validation?: { passed: boolean; checks: Array<{ rule: string; passed: boolean; detail: string }> } | null } | null>(null);
  const [showOutputChecker, setShowOutputChecker] = useState(false);
  const [outputFormat, setOutputFormat] = useState<'any' | 'json' | 'key_value' | 'numeric'>('key_value');
  const [mustContain, setMustContain] = useState('');
  const [mustNotContain, setMustNotContain] = useState('Traceback, SyntaxError, % Invalid input');
  const [outputRegex, setOutputRegex] = useState('');
  const [sampleOutput, setSampleOutput] = useState('');
  const [currentPage, setCurrentPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [totalScripts, setTotalScripts] = useState(0);
  const [loadError, setLoadError] = useState<'auth' | 'permission' | 'request' | ''>('');
  const reqSeqRef = useRef(0);
  const activeReqRef = useRef<AbortController | null>(null);
  const closeEditor = () => { setIsModalOpen(false); setValidationResult(null); setShowOutputChecker(false); };
  useEscapeClose(isModalOpen && !showConfirmModal && !showRejectPrompt, closeEditor);
  useEffect(() => { setSearchQuery(new URLSearchParams(location.search).get('q') || ''); setPlatformFilter('All'); setCurrentPage(1); }, [location.search, scriptDomain]);
  const fetchScripts = useCallback(async () => {
    activeReqRef.current?.abort();
    const ctrl = new AbortController(); activeReqRef.current = ctrl;
    const seq = ++reqSeqRef.current;
    setLoading(true); setLoadError(''); setScripts([]); setTotalScripts(0);
    try {
      const p = new URLSearchParams({
        q: searchQuery.trim(), platform: platformFilter === 'All' ? '' : platformFilter,
        category: categoryFilter === 'all' ? '' : categoryFilter, script_type: typeFilter === 'All' ? '' : typeFilter,
        status: statusFilter === 'All' ? '' : statusFilter, page: String(currentPage), page_size: String(pageSize),
      });
      if (scriptDomain !== 'all') p.set('domain', scriptDomain);
      const res = await fetch(`/api/scripts?${p}`, { headers: authHeaders(true), signal: ctrl.signal });
      if (ctrl.signal.aborted || seq !== reqSeqRef.current) return;
      if (res.ok) {
        const pl = await res.json();
        if (ctrl.signal.aborted || seq !== reqSeqRef.current) return;
        if (Array.isArray(pl)) { setScripts(pl); setTotalScripts(pl.length); }
        else { const d = pl?.data || pl || {}; setScripts(Array.isArray(d.items) ? d.items : []); setTotalScripts(Number(d.total || 0)); }
      } else setLoadError(res.status === 401 ? 'auth' : res.status === 403 ? 'permission' : 'request');
    } catch { if (!ctrl.signal.aborted && seq === reqSeqRef.current) setLoadError('request'); }
    finally { if (seq === reqSeqRef.current) { setLoading(false); if (activeReqRef.current === ctrl) activeReqRef.current = null; } }
  }, [searchQuery, platformFilter, categoryFilter, typeFilter, statusFilter, currentPage, pageSize, scriptDomain]);
  useEffect(() => {
    if (view === 'scripts') void fetchScripts();
    else { activeReqRef.current?.abort(); reqSeqRef.current += 1; setScripts([]); setTotalScripts(0); setLoadError(''); setLoading(false); }
    return () => { reqSeqRef.current += 1; activeReqRef.current?.abort(); activeReqRef.current = null; };
  }, [fetchScripts, view]);
  useEffect(() => {
    void (async () => {
      try {
        const [uRes, meRes] = await Promise.all([fetch('/api/scripts/approvers', { headers: authHeaders(true) }), fetch('/api/session', { headers: authHeaders(true) })]);
        if (uRes.ok) { const pl = await uRes.json(); setUsers(Array.isArray(pl.items) ? pl.items : []); }
        if (meRes.ok) { const d = await meRes.json(); setCurrentUser(d.user?.username || 'admin'); }
      } catch { /* ignore */ }
    })();
  }, []);
  useEffect(() => { setCurrentPage(1); }, [searchQuery, platformFilter, categoryFilter, typeFilter, statusFilter]);
  const handleValidateScript = async (includeOutput = false) => {
    setValidating(true);
    try {
      const body: Record<string, unknown> = { content: editForm.content || '', script_type: editForm.script_type || 'shell' };
      if (includeOutput) body.sample_output = sampleOutput, body.output_contract = { format: outputFormat, must_contain: mustContain.split(/[,\n]/).map((s) => s.trim()).filter(Boolean), must_not_contain: mustNotContain.split(/[,\n]/).map((s) => s.trim()).filter(Boolean), regex: outputRegex.trim() };
      const res = await fetch('/api/scripts/validate', { method: 'POST', headers: authHeaders(true), body: JSON.stringify(body) });
      if (res.ok) {
        const data = await res.json(); setValidationResult(data);
        showToast(data.valid ? L('语法与输出校验通过', 'Validation passed') : L('校验未通过，请查看下方详情', 'Validation failed'), data.valid ? 'success' : 'error');
      } else showToast(L('校验接口调用失败', 'Validation request failed'), 'error');
    } catch { showToast(L('校验请求异常', 'Validation error'), 'error'); }
    finally { setValidating(false); }
  };
  const handleAction = async (targetStatus: string, reason?: string) => {
    const isEdit = modalMode === 'edit';
    try {
      const res = await fetch(isEdit ? `/api/scripts/${encodeURIComponent(editForm.id!)}` : '/api/scripts', {
        method: isEdit ? 'PUT' : 'POST', headers: authHeaders(true),
        body: JSON.stringify({ ...editForm, status: targetStatus, rejected_reason: reason || '', updated_at: new Date().toISOString() }),
      });
      if (res.ok) { showToast(L('操作成功', 'Success'), 'success'); closeEditor(); setShowConfirmModal(false); setShowRejectPrompt(false); void fetchScripts(); }
      else { const b = await res.json().catch(() => ({})); showToast(b?.detail || L('操作失败，请检查表单或权限', 'Operation failed'), 'error'); }
    } catch { showToast(L('同步失败', 'Failed'), 'error'); }
  };
  const getStatusLabel = (s: string) => { const m = STATUS_MAP[s] || STATUS_MAP.draft; return zh ? m.zh : m.en; };
  const getPlatformLabel = (p: string): string => {
    if (!p) return '—'; if (p.toLowerCase() === 'linux') return 'Linux';
    const sel = getEditorSelection(p); const v = getVendorOption(sel.vendor); const f = getPlatformFamilyOption(sel.platformFamily);
    const ver = TEXTFSM_VERSION_LABELS[sel.version];
    return `${(zh ? v?.label : v?.labelEn) || sel.vendor} ${(zh ? f?.label : f?.labelEn) || sel.platformFamily}${sel.version !== 'common' && ver ? ` ${zh ? ver.label : ver.labelEn}` : ''}`;
  };
  const exportScripts = useCallback(async () => {
    const p = new URLSearchParams({ q: searchQuery.trim(), platform: platformFilter === 'All' ? '' : platformFilter, category: categoryFilter === 'all' ? '' : categoryFilter, script_type: typeFilter === 'All' ? '' : typeFilter, status: statusFilter === 'All' ? '' : statusFilter });
    if (scriptDomain !== 'all') p.set('domain', scriptDomain);
    const all = await fetchAllPaginatedItems<Script>('/api/scripts', p);
    return {
      headers: [L('脚本名称', 'Name'), L('适用平台', 'OS/Platform'), L('分类', 'Category'), L('类型', 'Type'), L('状态', 'Status'), L('提交人', 'Author'), L('描述', 'Description')],
      rows: all.map((s) => [s.name, getPlatformLabel(s.platform), s.category === 'change' ? L('配置下发', 'Change') : s.category === 'standard' ? L('性能指标', 'Metric') : L('周期巡检', 'Inspection'), s.script_type, getStatusLabel(s.status), s.submitter_name || s.author || 'system', s.description || '—']),
    };
  }, [searchQuery, platformFilter, categoryFilter, typeFilter, statusFilter, scriptDomain, zh]);
  const availableReviewers = useMemo(() => users.filter((u) => u.username !== currentUser && u.username.toLowerCase().includes(auditorSearch.toLowerCase())), [users, currentUser, auditorSearch]);
  const isSystemScript = editForm.submitter_name === 'system' || editForm.author === 'system';
  const isReviewMode = editForm.status === 'pending_audit' && editForm.approver_username === currentUser;
  const isReadOnly = isReviewMode || editForm.status === 'released' || (editForm.status === 'pending_audit' && editForm.submitter_name === currentUser) || isSystemScript;
  const editorRisk = useMemo(() => analyzeScriptRisk(editForm.content, zh), [editForm.content, zh]);
  const inputCls = `w-full bg-slate-50 dark:bg-slate-800/80 border border-slate-200 dark:border-slate-700 rounded-xl px-4 py-2.5 text-[13px] outline-none transition-all ${isReadOnly ? 'text-slate-400 cursor-not-allowed opacity-70' : 'text-slate-700 dark:text-slate-100 focus:ring-2 focus:ring-[#2563eb]/20'}`;
  const labelCls = 'text-[11px] font-bold text-slate-400 dark:text-slate-500 uppercase tracking-widest mb-1.5 flex items-center gap-1.5';
  const filterSelCls = 'rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 outline-none focus:border-[#2563eb] dark:border-white/10 dark:bg-slate-900 dark:text-slate-200';
  return (
    <div className="flex flex-col h-full bg-transparent overflow-hidden">
      <PageHero
        icon={Terminal}
        title={scriptDomain === 'network' ? L('网络设备脚本', 'Network Device Scripts') : scriptDomain === 'server' ? L('服务器脚本', 'Server Scripts') : L('操作管理', 'Ops')}
        subtitle={scriptDomain === 'network' ? L('交换机 / 防火墙 / 无线 AC / 路由器巡检与运维脚本', 'Switch, firewall, wireless AC & router scripts') : scriptDomain === 'server' ? L('Linux / Windows 服务器性能指标、一键深度巡检与系统脚本', 'Linux & Windows server metrics, inspection & ops scripts') : L('自动化脚本与系统操作', 'Automation scripts and system operations')}
        accent="#2563eb"
        compact={view === 'nsot'}
      />
      <div className={`flex-1 overflow-y-auto px-3 sm:px-6 no-scrollbar ${view === 'nsot' ? 'py-3 space-y-3' : 'py-4 sm:py-5 space-y-4 sm:space-y-6'}`}>
        <ListToolbar className="py-1" leadingAction={view === 'scripts' ? <ActionButton icon={Plus} variant="primary" size="md" onClick={() => { setModalMode('create'); setEditForm({ platform: scriptDomain === 'network' ? 'h3c_comware' : 'Linux', script_type: scriptDomain === 'network' ? 'cli' : 'shell', category: 'inspection', version: 'v1.0.0', status: 'draft' }); setIsModalOpen(true); }}>{L('新建', 'New')}</ActionButton> : undefined}>
          <div className="relative min-w-0 w-full sm:min-w-[220px] sm:max-w-md flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" size={14} />
            <input type="search" aria-label={L('搜索操作名称、命令或描述', 'Search operation name, command, or description')} placeholder={L('搜索操作名称、命令或描述...', 'Search operation name, command, or description...')} value={searchQuery} onChange={(e) => { setSearchQuery(e.target.value); setCurrentPage(1); }} className="w-full rounded-xl border border-slate-200 bg-white py-2 pl-9 pr-3 text-xs text-slate-700 outline-none focus:border-blue-500 dark:border-white/10 dark:bg-slate-900 dark:text-white" />
          </div>
          <button type="button" onClick={() => setShowAdvancedFilters((c) => !c)} className={`flex shrink-0 items-center gap-2 rounded-xl border px-4 py-2.5 text-xs font-bold ${showAdvancedFilters ? 'border-blue-200 bg-blue-50 text-blue-700' : 'border-slate-200 text-slate-500 hover:border-blue-200 hover:text-blue-700'}`}>
            <Filter size={15} />{L('高级搜索', 'Advanced search')}{showAdvancedFilters ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
          </button>
        </ListToolbar>
        {view === 'scripts' && showAdvancedFilters && (
          <div className="flex flex-col gap-4 rounded-2xl border border-slate-200 bg-slate-50/70 p-4 dark:border-white/10 dark:bg-slate-900/20">
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4">
              <label className="flex flex-col gap-1.5 text-[11px] font-bold text-slate-500"><span>{L('平台', 'Platform')}</span><select value={platformFilter} onChange={(e) => { setPlatformFilter(e.target.value); setCurrentPage(1); }} className={filterSelCls}>{PLATFORM_OPTIONS.map((o) => <option key={o.value} value={o.value}>{zh ? o.zh : o.en}</option>)}</select></label>
              <label className="flex flex-col gap-1.5 text-[11px] font-bold text-slate-500"><span>{L('分类', 'Category')}</span><select value={categoryFilter} onChange={(e) => { setCategoryFilter(e.target.value as typeof categoryFilter); setCurrentPage(1); }} className={filterSelCls}><option value="all">{L('全部分类', 'All categories')}</option><option value="inspection">{L('巡检采集', 'Inspection / collect')}</option><option value="change">{L('配置下发', 'Change / push')}</option><option value="system">{L('系统内置', 'System built-in')}</option></select></label>
              <label className="flex flex-col gap-1.5 text-[11px] font-bold text-slate-500"><span>{L('类型', 'Type')}</span><select value={typeFilter} onChange={(e) => { setTypeFilter(e.target.value); setCurrentPage(1); }} className={filterSelCls}><option value="All">{L('全部类型', 'All types')}</option><option value="shell">Shell</option><option value="python">Python</option><option value="cli">CLI</option></select></label>
              <label className="flex flex-col gap-1.5 text-[11px] font-bold text-slate-500"><span>{L('状态', 'Status')}</span><select value={statusFilter} onChange={(e) => { setStatusFilter(e.target.value); setCurrentPage(1); }} className={filterSelCls}><option value="All">{L('全部状态', 'All statuses')}</option><option value="draft">{L('草稿', 'Draft')}</option><option value="pending_audit">{L('待审核', 'Pending audit')}</option><option value="released">{L('已发布', 'Released')}</option><option value="rejected">{L('已驳回', 'Rejected')}</option></select></label>
            </div>
            <div className="flex items-center justify-between gap-3 border-t border-slate-200/70 pt-3 text-xs">
              <span className="text-slate-400">{L('平台名称与版本沿用 TextFSM 平台目录；脚本审核状态仅对脚本来源生效。', 'Platform names and versions follow the TextFSM catalog; script review status applies only to script sources.')}</span>
              <button type="button" onClick={() => { setSearchQuery(''); setPlatformFilter('All'); setCategoryFilter('all'); setTypeFilter('All'); setStatusFilter('All'); setCurrentPage(1); }} className="inline-flex shrink-0 items-center gap-1.5 font-semibold text-slate-500 hover:text-[#2563eb]"><RotateCcw size={13} />{L('重置筛选', 'Reset')}</button>
            </div>
          </div>
        )}
        {view === 'nsot' && showAdvancedFilters && (
          <div className="flex flex-col gap-3 rounded-2xl border border-slate-200 bg-slate-50/70 p-4 sm:flex-row sm:items-end sm:justify-between">
            <label className="flex w-full flex-col gap-1.5 text-[11px] font-bold text-slate-500 sm:max-w-xs"><span>{L('厂商', 'Vendor')}</span><select value={nsotVendorFilter} onChange={(e) => setNsotVendorFilter(e.target.value)} className={filterSelCls}><option value="All">{L('全部厂商', 'All vendors')}</option>{TEXTFSM_VENDOR_OPTIONS.map((v) => <option key={v.value} value={v.value}>{zh ? v.label : v.labelEn}</option>)}</select></label>
            <button type="button" onClick={() => setNsotVendorFilter('All')} className="inline-flex shrink-0 items-center gap-1.5 text-xs font-semibold text-slate-500 hover:text-[#2563eb]"><RotateCcw size={13} />{L('重置', 'Reset')}</button>
          </div>
        )}
        {view === 'scripts' && (
          isMobile ? (
            <div>
              {loading ? (
                <div role="status" className="rounded-2xl border border-slate-100 bg-white px-4 py-10 text-center text-xs text-slate-400 italic">{L('正在加载脚本…', 'Loading scripts…')}</div>
              ) : loadError ? (
                <div role="alert" className="flex flex-col items-center gap-3 rounded-2xl border border-rose-100 bg-rose-50/60 px-4 py-8 text-center text-xs text-rose-700">
                  <span>{loadError === 'auth' ? L('登录状态已失效，请重新登录。', 'Your session has expired. Please sign in again.') : loadError === 'permission' ? L('你没有查看操作脚本的权限。', 'You do not have permission to view operation scripts.') : L('脚本列表加载失败，请重试。', 'Failed to load scripts. Please retry.')}</span>
                  <button type="button" onClick={() => void fetchScripts()} className="rounded-lg border border-rose-200 bg-white px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-50">{L('重试', 'Retry')}</button>
                </div>
              ) : scripts.length > 0 ? (
                <MobileCardList>
                  {scripts.map((s) => {
                    const isSys = s.submitter_name === 'system' || s.author === 'system';
                    return (
                      <MobileCard
                        key={s.id}
                        title={
                          <span className="flex flex-wrap items-center gap-1.5">
                            <span>{s.name}</span>
                            {s.risk_level === 'high' && <span className="shrink-0 rounded-full border border-rose-500/30 bg-rose-500/10 px-2 py-0.5 text-[10px] font-bold text-rose-600">{L('高危', 'High Risk')}</span>}
                            {s.risk_level === 'medium' && <span className="shrink-0 rounded-full border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[10px] font-bold text-amber-600">{L('中危', 'Med Risk')}</span>}
                          </span>
                        }
                        subtitle={<span className="font-mono">{s.id}</span>}
                        badge={<span className={`inline-flex px-2 py-0.5 rounded-full text-[9px] font-bold uppercase border ${(STATUS_MAP[s.status] || STATUS_MAP.draft).cls}`}>{getStatusLabel(s.status)}</span>}
                        actions={
                          <ActionIconGroup label={L('脚本操作', 'Script actions')}>
                            <ActionIconButton icon={Copy} label={L('克隆/复制为自定义脚本', 'Clone/Copy as custom script')} variant="accent" onClick={() => { setModalMode('create'); setEditForm({ ...s, id: `${s.id}_copy`, name: zh ? `${s.name} - 副本` : `${s.name} (Copy)`, status: 'draft', submitter_name: currentUser, approver_username: '', rejected_reason: '' }); setIsModalOpen(true); }} />
                            <ActionIconButton icon={Pencil} label={L('编辑脚本', 'Edit script')} variant="accent" onClick={() => { setModalMode('edit'); setEditForm(s); setIsModalOpen(true); }} />
                            <ActionIconButton icon={Trash2} label={isSys ? L('系统脚本不可删除', 'System script cannot be deleted') : L('删除脚本', 'Delete script')} variant="danger" disabled={isSys} onClick={() => { if (window.confirm(L('删除？', 'Delete?'))) void fetch(`/api/scripts/${s.id}`, { method: 'DELETE', headers: authHeaders(true) }).then(fetchScripts); }} />
                          </ActionIconGroup>
                        }
                      >
                        <MobileCardField label={L('适用平台', 'OS/Platform')} value={getPlatformLabel(s.platform)} />
                        <MobileCardField label={L('分类', 'Category')} value={s.category === 'change' ? L('配置下发', 'Change') : s.category === 'standard' ? L('性能指标', 'Metric') : L('周期巡检', 'Inspection')} />
                        <MobileCardField label={L('类型', 'Type')} value={<span className="uppercase font-mono">{s.script_type}</span>} />
                        <MobileCardField label={L('提交人', 'Author')} value={s.submitter_name || s.author || 'system'} />
                        {s.description && <MobileCardField label={L('描述', 'Description')} value={s.description} />}
                      </MobileCard>
                    );
                  })}
                </MobileCardList>
              ) : (
                <div className="rounded-2xl border border-slate-100 bg-white px-4 py-10 text-center text-xs text-slate-400 italic">{L('暂无匹配的脚本数据', 'No scripts found matching the filters')}</div>
              )}
            </div>
          ) : (
          <div className="rounded-[24px] border border-slate-100 dark:border-white/5 overflow-hidden bg-white dark:bg-slate-900/20 shadow-lg">
            <div className="overflow-x-auto no-scrollbar">
              <DataTable unstyled exportConfig={{ filename: 'scripts', language: zh ? 'zh' : 'en', disabled: loading || scripts.length === 0, exportData: exportScripts }} className="nx-data-table text-left text-sm">
                <thead>
                  <tr className="bg-slate-50/50 dark:bg-slate-800/30 border-b border-slate-100 dark:border-white/5">
                    {[L('脚本名称', 'Name'), L('适用平台', 'OS/Platform'), L('分类', 'Category'), L('类型', 'Type'), L('状态', 'Status'), L('提交人', 'Author'), L('描述', 'Description')].map((h) => (
                      <th key={h} className="px-6 py-4 text-[11px] font-bold text-slate-400 uppercase tracking-wider">{h}</th>
                    ))}
                    <TableActionHeader className="px-6 py-4 text-[11px] font-bold text-slate-400 uppercase tracking-wider w-28 text-right">{L('操作', 'Actions')}</TableActionHeader>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-white/5">
                  {loading ? (
                    <tr><td colSpan={8} role="status" className="px-6 py-12 text-center text-[12px] text-slate-400 italic">{L('正在加载脚本…', 'Loading scripts…')}</td></tr>
                  ) : loadError ? (
                    <tr><td colSpan={8}><div role="alert" className="flex flex-col items-center gap-3 px-6 py-10 text-center text-[12px] text-rose-700"><span>{loadError === 'auth' ? L('登录状态已失效，请重新登录。', 'Your session has expired. Please sign in again.') : loadError === 'permission' ? L('你没有查看操作脚本的权限。', 'You do not have permission to view operation scripts.') : L('脚本列表加载失败，请重试。', 'Failed to load scripts. Please retry.')}</span><button type="button" onClick={() => void fetchScripts()} className="rounded-lg border border-rose-200 bg-white px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-50">{L('重试', 'Retry')}</button></div></td></tr>
                  ) : scripts.length > 0 ? scripts.map((s) => {
                    const isSys = s.submitter_name === 'system' || s.author === 'system';
                    return (
                      <tr key={s.id} className="hover:bg-slate-50/40 dark:hover:bg-slate-800/20 transition-colors group">
                        <td className="px-6 py-3.5">
                          <div data-export-primary className="flex items-center gap-2 font-bold text-slate-700 dark:text-slate-200 text-[13px]">
                            <span>{s.name}</span>
                            {s.risk_level === 'high' && <span title={(s.risk_findings || []).join('；')} className="shrink-0 rounded-full border border-rose-500/30 bg-rose-500/10 px-2 py-0.5 text-[10px] font-bold text-rose-600">{L('高危', 'High Risk')}</span>}
                            {s.risk_level === 'medium' && <span title={(s.risk_findings || []).join('；')} className="shrink-0 rounded-full border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[10px] font-bold text-amber-600">{L('中危', 'Med Risk')}</span>}
                          </div>
                          <div data-export-ignore className="text-[10px] text-slate-400 font-mono mt-0.5">{s.id}</div>
                        </td>
                        <td className="px-6 py-3.5 text-[12px] font-semibold text-slate-600 dark:text-slate-300">{getPlatformLabel(s.platform)}</td>
                        <td className="px-6 py-3.5"><span className={`px-2 py-0.5 rounded text-[11px] font-medium ${s.category === 'change' ? 'bg-amber-500/10 text-amber-500' : 'bg-cyan-500/10 text-[#2563eb]'}`}>{s.category === 'change' ? L('配置下发', 'Change') : s.category === 'standard' ? L('性能指标', 'Metric') : L('周期巡检', 'Inspection')}</span></td>
                        <td className="px-6 py-3.5"><span className="inline-flex px-2.5 py-0.5 rounded-md text-[10px] font-bold uppercase bg-slate-100 dark:bg-slate-800/80 text-slate-500 border border-slate-200/50">{s.script_type}</span></td>
                        <td className="px-6 py-3.5"><span className={`inline-flex px-2.5 py-0.5 rounded-full text-[9px] font-bold uppercase border ${(STATUS_MAP[s.status] || STATUS_MAP.draft).cls}`}>{getStatusLabel(s.status)}</span></td>
                        <td className="px-6 py-3.5 text-[12px] text-slate-500 font-medium">{s.submitter_name || s.author || 'system'}</td>
                        <td className="px-6 py-3.5 text-[12px] text-slate-400 max-w-xs truncate" title={s.description}>{s.description || '—'}</td>
                        <td className="px-6 py-3.5 text-right whitespace-nowrap">
                          <ActionIconGroup label={L('脚本操作', 'Script actions')}>
                            <ActionIconButton icon={Copy} label={L('克隆/复制为自定义脚本', 'Clone/Copy as custom script')} variant="accent" onClick={() => { setModalMode('create'); setEditForm({ ...s, id: `${s.id}_copy`, name: zh ? `${s.name} - 副本` : `${s.name} (Copy)`, status: 'draft', submitter_name: currentUser, approver_username: '', rejected_reason: '' }); setIsModalOpen(true); }} />
                            <ActionIconButton icon={Pencil} label={L('编辑脚本', 'Edit script')} variant="accent" onClick={() => { setModalMode('edit'); setEditForm(s); setIsModalOpen(true); }} />
                            <ActionIconButton icon={Trash2} label={isSys ? L('系统脚本不可删除', 'System script cannot be deleted') : L('删除脚本', 'Delete script')} variant="danger" disabled={isSys} onClick={() => { if (window.confirm(L('删除？', 'Delete?'))) void fetch(`/api/scripts/${s.id}`, { method: 'DELETE', headers: authHeaders(true) }).then(fetchScripts); }} />
                          </ActionIconGroup>
                        </td>
                      </tr>
                    );
                  }) : <tr><td colSpan={8} className="px-6 py-12 text-center text-[12px] text-slate-400 italic">{L('暂无匹配的脚本数据', 'No scripts found matching the filters')}</td></tr>}
                </tbody>
              </DataTable>
            </div>
          </div>
          )
        )}
      </div>
      {view === 'scripts' && <div className="px-3 sm:px-10 pt-3 pb-[calc(0.75rem+var(--safe-bottom))] sm:py-5 border-t border-slate-200/10"><Pagination currentPage={currentPage} totalItems={totalScripts} itemsPerPage={pageSize} onPageChange={setCurrentPage} onItemsPerPageChange={(sz) => { setPageSize(sz); setCurrentPage(1); }} language={language} /></div>}
      {isModalOpen && (
        <div className="fixed inset-0 z-[100] flex items-center justify-center p-0 sm:p-6">
          <div onClick={closeEditor} className="absolute inset-0 bg-black/60 backdrop-blur-sm" />
          <div className="relative bg-white dark:bg-slate-900 shadow-2xl flex flex-col overflow-hidden border border-white/10 rounded-none sm:rounded-[32px] w-full max-w-[1020px] h-[100dvh] sm:h-[760px] max-h-[100dvh] sm:max-h-[92dvh]">
            <div className="px-4 sm:px-10 pt-[calc(0.75rem+var(--safe-top))] pb-3 sm:py-5 border-b border-slate-100 dark:border-white/5 flex items-center justify-between gap-2 shrink-0">
              <div className="flex items-center gap-2 sm:gap-4 min-w-0">
                <div className="hidden sm:flex gap-1.5 mr-2"><div className="w-3 h-3 rounded-full bg-red-500/80" /><div className="w-3 h-3 rounded-full bg-yellow-500/80" /><div className="w-3 h-3 rounded-full bg-green-500/80" /></div>
                <h3 className="text-[15px] font-bold text-slate-800 dark:text-white flex items-center gap-2 sm:gap-3 truncate">
                  {isReviewMode ? L('脚本审核', 'Review Script') : (modalMode === 'create' ? L('新建脚本', 'New Script') : L('脚本详情', 'Script Detail'))}
                  {modalMode === 'edit' && <span className={`px-2 py-0.5 rounded-md text-[9px] font-bold border ${(STATUS_MAP[editForm.status!] || STATUS_MAP.draft).cls}`}>{getStatusLabel(editForm.status!)}</span>}
                </h3>
              </div>
              <button onClick={closeEditor} className="p-2 text-slate-400 hover:text-slate-800"><X size={20} /></button>
            </div>
            <div className="flex-1 flex flex-col lg:flex-row overflow-y-auto lg:overflow-hidden">
              <div className="w-full lg:w-[280px] p-4 sm:p-8 border-b lg:border-b-0 lg:border-r border-slate-100 dark:border-white/5 space-y-4 sm:space-y-5 lg:overflow-y-auto no-scrollbar shrink-0">
                <div><label className={labelCls}>{L('脚本名称', 'NAME')}</label><input readOnly={isReadOnly} className={inputCls} value={editForm.name ?? ''} onChange={(e) => setEditForm({ ...editForm, name: e.target.value })} /></div>
                <div><label className={labelCls}>{L('唯一标识', 'ID')}</label><input disabled={modalMode === 'edit' || isReadOnly} className={inputCls} value={editForm.id ?? ''} onChange={(e) => setEditForm({ ...editForm, id: e.target.value.replace(/[^a-zA-Z0-9_\-]/g, '') })} /></div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div><label className={labelCls}>{L('类型', 'TYPE')}</label><select disabled={isReadOnly} className={inputCls} value={editForm.script_type ?? 'shell'} onChange={(e) => setEditForm({ ...editForm, script_type: e.target.value })}>{SCRIPT_TYPE_OPTIONS.map(([v, z, e]) => <option key={v} value={v}>{zh ? z : e}</option>)}{editForm.script_type && !SCRIPT_TYPE_OPTIONS.some(([v]) => v === editForm.script_type) && <option value={editForm.script_type}>{editForm.script_type}</option>}</select></div>
                  <div><label className={labelCls}>{L('平台', 'OS')}</label><select disabled={isReadOnly} className={inputCls} value={editForm.platform ?? 'Linux'} onChange={(e) => setEditForm({ ...editForm, platform: e.target.value })}>{PLATFORM_OPTIONS.map((o) => <option key={o.value} value={o.value}>{zh ? o.zh : o.en}</option>)}{editForm.platform && !PLATFORM_OPTIONS.some((o) => o.value === editForm.platform) && <option value={editForm.platform}>{editForm.platform}</option>}</select></div>
                </div>
                <div><label className={labelCls}>{L('脚本分类', 'CATEGORY')}</label><select disabled={isReadOnly} className={inputCls} value={editForm.category ?? 'inspection'} onChange={(e) => setEditForm({ ...editForm, category: e.target.value })}><option value="inspection">{L('周期巡检/数据采集', 'Inspection / Collection')}</option><option value="change">{L('自动化变更/配置下发', 'Automation Change')}</option></select></div>
                <div><label className={labelCls}>{L('描述信息', 'DESC')}</label><textarea readOnly={isReadOnly} className={`${inputCls} h-32 resize-none`} value={editForm.description ?? ''} onChange={(e) => setEditForm({ ...editForm, description: e.target.value })} /></div>
                {editForm.rejected_reason && <section className="p-5 bg-rose-500/5 border border-rose-500/10 rounded-2xl"><label className={`${labelCls} text-rose-500`}><MessageSquare size={11} /> {L('驳回原因', 'REASON')}</label><p className="text-[12px] text-rose-600 leading-relaxed font-medium mt-2">{editForm.rejected_reason}</p></section>}
              </div>
              <div className="flex-1 min-h-[360px] lg:min-h-0 flex flex-col bg-slate-50/30 dark:bg-black/10">
                <div className="min-h-10 bg-slate-100/50 dark:bg-black/20 border-b border-slate-200/50 flex flex-wrap items-center justify-between gap-2 px-3 sm:px-6 py-2 shrink-0">
                  <div className="flex items-center gap-2 text-[10px] font-bold text-slate-500 uppercase"><Terminal size={14} className="text-[#2563eb]" />{L('编辑器', 'EDITOR')} / {editForm.script_type}</div>
                  <div className="flex flex-wrap items-center gap-2">
                    <button type="button" disabled={validating} onClick={() => void handleValidateScript(false)} className="px-3 py-1 bg-emerald-500/10 text-emerald-600 rounded-lg text-[10px] font-bold border border-emerald-500/20 flex items-center gap-1.5 disabled:opacity-50"><CheckCircle2 size={12} /> {validating ? L('校验中...', 'CHECKING...') : L('语法预检', 'SYNTAX CHECK')}</button>
                    <button type="button" onClick={() => setShowOutputChecker((c) => !c)} className={`px-3 py-1 rounded-lg text-[10px] font-bold border flex items-center gap-1.5 ${showOutputChecker ? 'bg-indigo-600 text-white border-indigo-600' : 'bg-indigo-500/10 text-indigo-600 border-indigo-500/20'}`}><SearchCode size={12} /> {L('输出校验', 'OUTPUT CHECK')}</button>
                    {!isReadOnly && <button type="button" onClick={() => { if (!editForm.content) return; setEditForm({ ...editForm, content: editForm.content.split('\n').map((l) => l.trimEnd()).join('\n') }); showToast(L('格式已整理', 'Formatted'), 'info'); }} className="px-3 py-1 bg-[#2563eb]/10 text-[#2563eb] rounded-lg text-[10px] font-bold border border-[#2563eb]/20 flex items-center gap-1.5"><Wand2 size={12} /> {L('格式化', 'FORMAT')}</button>}
                  </div>
                </div>
                {editorRisk.level !== 'low' && (
                  <div className={`mx-3 sm:mx-6 mt-3 flex items-start gap-2.5 rounded-xl border px-4 py-2.5 text-[12px] ${editorRisk.level === 'high' ? 'border-rose-500/30 bg-rose-500/10 text-rose-700' : 'border-amber-500/30 bg-amber-500/10 text-amber-700'}`}>
                    <AlertCircle size={15} className="mt-0.5 shrink-0" />
                    <div><span className="font-bold">{editorRisk.level === 'high' ? L('高危命令静态检测告警：', 'High-risk command detected: ') : L('中危操作风险提示：', 'Medium-risk command notice: ')}</span><span>{editorRisk.findings.join('；')}</span></div>
                  </div>
                )}
                {validationResult && (
                  <div className={`mx-3 sm:mx-6 mt-2.5 rounded-xl border px-4 py-2.5 text-[11px] ${validationResult.valid ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700' : 'border-rose-500/30 bg-rose-500/10 text-rose-700'}`}>
                    <div className="font-bold flex items-center gap-1.5">{validationResult.valid ? <CheckCircle2 size={13} /> : <XCircle size={13} />}<span>{validationResult.valid ? L('语法与输出契约校验通过', 'Syntax & output validation passed') : L('发现以下校验问题：', 'Validation issues found:')}</span></div>
                    {validationResult.syntax_errors.map((e, i) => <div key={`se-${i}`} className="mt-1">• {e}</div>)}
                    {validationResult.syntax_warnings.map((w, i) => <div key={`sw-${i}`} className="mt-1 text-amber-600">! {w}</div>)}
                    {validationResult.output_validation?.checks?.map((c, i) => <div key={`oc-${i}`} className={`mt-1 ${c.passed ? 'text-emerald-700' : 'text-rose-600'}`}>{c.passed ? '✓' : '✗'} {c.rule}：{c.detail}</div>)}
                  </div>
                )}
                {showOutputChecker && (
                  <div className="mx-3 sm:mx-6 mt-2.5 rounded-xl border border-indigo-200/70 bg-white dark:bg-slate-900/70 p-3.5 space-y-2.5 text-[11px]">
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      <label className="flex flex-col gap-1"><span className="font-bold text-slate-500">{L('期望输出格式', 'Expected Format')}</span><select value={outputFormat} onChange={(e) => setOutputFormat(e.target.value as typeof outputFormat)} className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs"><option value="any">{L('任意文本', 'Any text')}</option><option value="key_value">{L('KEY=VALUE / KEY:VALUE 键值', 'Key-Value pairs')}</option><option value="json">{L('JSON 结构化对象', 'Valid JSON')}</option><option value="numeric">{L('纯数值指标', 'Numeric metric')}</option></select></label>
                      <label className="flex flex-col gap-1"><span className="font-bold text-slate-500">{L('正则断言（可选）', 'Regex (optional)')}</span><input value={outputRegex} onChange={(e) => setOutputRegex(e.target.value)} placeholder="OVERALL_STATUS=PASS" className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-mono" /></label>
                      <label className="flex flex-col gap-1"><span className="font-bold text-slate-500">{L('必须包含关键字（逗号分隔）', 'Must contain')}</span><input value={mustContain} onChange={(e) => setMustContain(e.target.value)} placeholder="OVERALL_STATUS, CPU_UTIL" className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs" /></label>
                      <label className="flex flex-col gap-1"><span className="font-bold text-slate-500">{L('禁止包含异常词（逗号分隔）', 'Must not contain')}</span><input value={mustNotContain} onChange={(e) => setMustNotContain(e.target.value)} className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs" /></label>
                    </div>
                    <textarea value={sampleOutput} onChange={(e) => setSampleOutput(e.target.value)} placeholder={L('粘贴一段样本输出（stdout）后点击“执行输出校验”...', 'Paste sample stdout here...')} className="w-full h-16 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 font-mono text-[11px] resize-none" />
                    <div className="flex justify-end"><button type="button" disabled={validating} onClick={() => void handleValidateScript(true)} className="rounded-lg bg-indigo-600 px-3.5 py-1.5 text-[11px] font-bold text-white hover:bg-indigo-700 disabled:opacity-50">{L('执行输出校验', 'Run Output Check')}</button></div>
                  </div>
                )}
                <textarea readOnly={isReadOnly} spellCheck={false} className={`flex-1 min-h-[200px] bg-transparent font-mono text-[13px] p-4 sm:p-8 focus:outline-none resize-none leading-6 no-scrollbar ${isReadOnly ? 'text-slate-500 opacity-60' : 'text-slate-700 dark:text-slate-300'}`} value={editForm.content ?? ''} onChange={(e) => setEditForm({ ...editForm, content: e.target.value })} />
                <div className="min-h-16 sm:h-20 bg-white dark:bg-black/10 border-t border-slate-100 px-4 sm:px-10 pt-3 pb-[calc(0.75rem+var(--safe-bottom))] sm:py-0 flex flex-wrap items-center justify-end gap-2 sm:gap-3 shrink-0">
                  {isReviewMode ? (<><button onClick={() => setShowRejectPrompt(true)} className="px-6 sm:px-10 py-2.5 bg-red-500/10 text-red-500 rounded-xl text-[12px] font-bold border border-red-500/20 hover:bg-red-500 hover:text-white uppercase">{L('驳回审核', 'REJECT')}</button><button onClick={() => void handleAction('released')} className="px-8 sm:px-14 py-2.5 bg-green-600 text-white rounded-xl text-[12px] font-bold uppercase">{L('通过并发布', 'APPROVE')}</button></>) : isReadOnly ? (
                    <>
                      <button type="button" onClick={() => {
                        setModalMode('create'); const rootId = (editForm as any).parent_script_id || editForm.id || 'script';
                        const m = String(editForm.version || 'v1.0.0').trim().match(/^v?(\d+)\.(\d+)\.(\d+)$/i);
                        const nextVer = m ? `v${m[1]}.${m[2]}.${Number(m[3]) + 1}` : 'v1.0.1';
                        setEditForm({ ...editForm, id: `${rootId}_${nextVer.replace(/\./g, '_')}`, name: editForm.name || L('脚本', 'Script'), version: nextVer, parent_script_id: rootId, status: 'draft', submitter_name: currentUser, author: currentUser, approver_username: '', rejected_reason: '' } as any);
                        showToast(L('已克隆为可编辑草稿，请修改标识与内容后提交审核', 'Cloned as editable draft'), 'info');
                      }} className="inline-flex items-center gap-1.5 px-5 sm:px-6 py-2.5 bg-[#2563eb]/10 text-[#2563eb] rounded-xl text-[12px] font-bold border border-[#2563eb]/20"><Copy size={14} />{L('克隆为新版本', 'CLONE AS NEW VERSION')}</button>
                      <button onClick={closeEditor} className="px-6 sm:px-10 py-2.5 bg-slate-100 text-slate-500 rounded-xl text-[12px] font-bold uppercase">{L('关闭窗口', 'CLOSE')}</button>
                    </>
                  ) : (<><button onClick={() => void handleAction('draft')} className="px-6 sm:px-10 py-2.5 bg-slate-100 text-slate-500 rounded-xl text-[12px] font-bold uppercase">{L('保存草稿', 'DRAFT')}</button><button onClick={() => setShowConfirmModal(true)} className="px-8 sm:px-14 py-2.5 bg-[#2563eb] text-white rounded-xl text-[12px] font-bold uppercase">{L('提交审核', 'SUBMIT')}</button></>)}
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
      <CrudModal open={showConfirmModal} onClose={() => setShowConfirmModal(false)} title={L('指派审核人', 'Assign Reviewer')} size="sm" language={language} submitLabel={L('发送审核申请', 'SUBMIT FOR REVIEW')} submitDisabled={!editForm.approver_username} onSubmit={() => handleAction('pending_audit')}>
        <label htmlFor="script-reviewer-search" className={labelCls}>{L('审核人搜索', 'SEARCH AUDITOR')}</label>
        <div className="relative">
          <Search className="absolute left-4 top-1/2 -translate-y-1/2 text-slate-400" size={14} />
          <input id="script-reviewer-search" type="search" placeholder={L('输入用户名搜索...', 'Search user...')} value={auditorSearch} onFocus={() => setShowAuditorDropdown(true)} onChange={(e) => setAuditorSearch(e.target.value)} aria-autocomplete="list" aria-expanded={showAuditorDropdown} aria-controls="script-reviewer-results" className="w-full rounded-lg border border-slate-200 bg-slate-50 py-2.5 pl-10 pr-4 text-[13px] outline-none focus:border-blue-500" />
        </div>
        {showAuditorDropdown && (
          <div id="script-reviewer-results" role="listbox" aria-label={L('审核人搜索结果', 'Reviewer search results')} className="mt-2 max-h-40 overflow-y-auto rounded-lg border border-slate-200 bg-white">
            {availableReviewers.length > 0 ? availableReviewers.map((u) => (
              <button key={u.username} type="button" role="option" aria-selected={editForm.approver_username === u.username} onClick={() => { setEditForm({ ...editForm, approver_username: u.username }); setAuditorSearch(u.username); setShowAuditorDropdown(false); }} className={`flex min-h-10 w-full items-center justify-between px-3 py-2.5 text-left text-[13px] hover:bg-slate-50 ${editForm.approver_username === u.username ? 'bg-blue-50 text-blue-700' : 'text-slate-600'}`}>
                {u.username}{editForm.approver_username === u.username && <CheckCircle2 size={14} />}
              </button>
            )) : <div className="px-3 py-4 text-center text-xs text-slate-400">{L('未找到相关用户', 'No users found')}</div>}
          </div>
        )}
      </CrudModal>
      <CrudModal open={showRejectPrompt} onClose={() => setShowRejectPrompt(false)} title={L('驳回审核', 'Reject Submission')} description={L('请说明驳回原因，提交人将收到反馈。', 'Provide a reason for rejection.')} size="sm" language={language} submitLabel={L('执行驳回', 'REJECT')} submitDisabled={!rejectReason.trim()} onSubmit={() => handleAction('rejected', rejectReason)}>
        <textarea value={rejectReason} onChange={(e) => setRejectReason(e.target.value)} className="w-full bg-slate-50 border border-slate-200 rounded-xl px-4 py-3 text-[13px] h-32 resize-none outline-none" placeholder={L('请输入驳回原因...', 'Reason...')} />
      </CrudModal>
    </div>
  );
};

export default ScriptManagementTab;

