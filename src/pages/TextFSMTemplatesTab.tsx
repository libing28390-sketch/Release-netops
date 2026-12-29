import { DataTable } from '../components/DataTable';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { authHeaders as sharedAuthHeaders } from '../api/http';
import { FileCode, Plus, Search, RefreshCw, Pencil, Trash2, CheckCircle2, AlertCircle, Loader2, PlayCircle, Sparkles, TrendingUp } from 'lucide-react';
import { ActionButton, ActionIconButton, ActionIconGroup } from '../components/ui/ActionIconButton';
import { CrudModal } from '../components/ui/CrudModal';
import { ListToolbar } from '../components/ui/TableListControls';
import PageHero from '../components/PageHero';
import Pagination from '../components/Pagination';
import { alertPanelClass } from '../components/shared';
import { fetchAllPaginatedItems } from '../utils/pagination';
import {
  TEXTFSM_PLATFORM_FAMILIES as PLATFORM_FAMILIES, TEXTFSM_VENDOR_OPTIONS as VENDOR_OPTIONS,
  TEXTFSM_VERSION_LABELS as VERSION_LABELS, TEXTFSM_VERSION_ORDER, getConcreteEditorPlatform,
  getEditorSelection, getPlatformFamilyOption, getVendorOption,
} from './textfsmPlatformCatalog';
import { TableActionCell, TableActionHeader } from '../components/ui/TableActionColumn';
import { useIsMobile } from '../hooks/useIsMobile';
import { MobileCard, MobileCardField, MobileCardList } from '../components/ui/MobileCardList';

interface Template { filename: string; platform: string; command: string; source: 'builtin' | 'custom'; stem?: string; vendor?: string; platform_family?: string; version?: string; template_variant?: string; action_code?: string }
interface ActionOption { action_code: string; name_zh: string; name_en: string; purpose?: string; command?: string | null; group_zh?: string; group_en?: string; available?: boolean }
interface ContractValidation { action_code: string; required_fields: string[]; optional_fields?: string[]; present_fields: string[]; missing_required_fields: string[]; passed: boolean; message: string }
interface TestResult { records: Array<Record<string, any>>; count: number; fields: string[]; contract_validation?: ContractValidation | null; generator_mode?: 'ai' | 'heuristic' }
interface ParseGapItem {
  platform_code: string;
  parser_platform: string;
  vendor: string;
  action_code: string;
  action_name_zh: string;
  action_name_en: string;
  required_fields: string[];
  command: string;
  gap_count: number;
  affected_device_count: number;
  sample_devices: string[];
  error_codes: string[];
  last_seen_at: string;
  latest_sample_run_id: string | null;
  has_sample_output: boolean;
  has_template: boolean;
}
interface TemplatePermissions { can_create: boolean; can_edit: boolean; can_test: boolean; can_delete: boolean }

const NO_PERMS: TemplatePermissions = { can_create: false, can_edit: false, can_test: false, can_delete: false };
const EXCLUDED_ACTIONS = new Set(['get_running_config', 'get_startup_config']);
const DEFAULT_TPL = `Value EXAMPLE_FIELD (\\S+)\n\nStart\n  # 示例：匹配 "CPU: 23%"\n  ^CPU:\\s+\${EXAMPLE_FIELD}% -> Record\n`;

const getMeta = (tpl: Template) => {
  const sel = getEditorSelection(String(tpl.platform || '').toLowerCase(), tpl.version || tpl.template_variant);
  const vVal = tpl.vendor || sel.vendor; const fVal = tpl.platform_family || sel.platformFamily;
  const verVal = String(tpl.version || tpl.template_variant || sel.version || 'common').toLowerCase();
  const v = getVendorOption(vVal); const f = getPlatformFamilyOption(fVal);
  return {
    vendor: v ? { label: v.label, labelEn: v.labelEn } : { label: vVal, labelEn: vVal },
    family: f ? { label: f.label, labelEn: f.labelEn } : { label: fVal, labelEn: fVal },
    version: VERSION_LABELS[verVal] || { label: verVal.toUpperCase(), labelEn: verVal.toUpperCase() },
  };
};

const readJson = async (r: Response): Promise<Record<string, any>> => {
  try { const p: unknown = await r.json(); return p && typeof p === 'object' && !Array.isArray(p) ? p as Record<string, any> : {}; } catch { return {}; }
};
const readMsg = (v: unknown): string | null => {
  if (typeof v === 'string') return v.trim() || null;
  if (Array.isArray(v)) { const ms = v.map(readMsg).filter((m): m is string => Boolean(m)); return ms.length ? ms.join('；') : null; }
  if (v && typeof v === 'object') for (const k of ['message', 'msg', 'detail', 'error', 'reason']) { const m = readMsg((v as Record<string, unknown>)[k]); if (m) return m; }
  return null;
};
const errMsg = (p: Record<string, any>, status: number, zh: boolean, fb: string) =>
  readMsg(p.detail) || readMsg(p.message) || readMsg(p.error)
  || (status === 401 ? (zh ? '登录状态已失效，请重新登录' : 'Your session has expired. Please sign in again.') : '')
  || (status === 403 ? (zh ? '没有权限执行此操作' : 'You do not have permission to perform this action.') : '')
  || (status === 409 ? (zh ? '模板已发生变化，请重新打开后再保存' : 'The template changed. Reopen it before saving again.') : '') || fb;

const TextFSMTemplatesTab: React.FC<{ t: (key: string) => string; language: string }> = ({ language }) => {
  const isZh = language === 'zh';
  const isMobile = useIsMobile();
  const L = <T,>(a: T, b: T): T => (isZh ? a : b);
  const authHeaders = useMemo(() => sharedAuthHeaders(false), []);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [perms, setPerms] = useState<TemplatePermissions>(NO_PERMS);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState('');
  const [vendorFilter, setVendorFilter] = useState('');
  const [platformFamilyFilter, setPlatformFamilyFilter] = useState('');
  const [versionFilter, setVersionFilter] = useState('');
  const [sourceFilter, setSourceFilter] = useState<'' | 'builtin' | 'custom'>('');
  const [listError, setListError] = useState('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [total, setTotal] = useState(0);
  const [editorOpen, setEditorOpen] = useState(false);
  const [editingTemplate, setEditingTemplate] = useState<Template | null>(null);
  const [editingHash, setEditingHash] = useState<string | null>(null);
  const [editingSource, setEditingSource] = useState<Template['source'] | null>(null);
  const [editorVendor, setEditorVendor] = useState('cisco');
  const [editorPlatformFamily, setEditorPlatformFamily] = useState('cisco_ios');
  const [editorVersion, setEditorVersion] = useState('common');
  const [editorCommand, setEditorCommand] = useState('');
  const [editorActionCode, setEditorActionCode] = useState('');
  const [actionOptions, setActionOptions] = useState<ActionOption[]>([]);
  const [actionOptionsLoading, setActionOptionsLoading] = useState(false);
  const [editorContent, setEditorContent] = useState(DEFAULT_TPL);
  const [actionOptionsError, setActionOptionsError] = useState('');
  const [saving, setSaving] = useState(false);
  const [sampleOutput, setSampleOutput] = useState('');
  const [defaultSample, setDefaultSample] = useState('');
  const [testResult, setTestResult] = useState<TestResult | null>(null);
  const [testError, setTestError] = useState('');
  const [testing, setTesting] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [activeView, setActiveView] = useState<'templates' | 'gaps'>('templates');
  const [parseGaps, setParseGaps] = useState<ParseGapItem[]>([]);
  const [gapsLoading, setGapsLoading] = useState(false);
  const [gapsError, setGapsError] = useState('');
  const [loadingGapKey, setLoadingGapKey] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<Template | null>(null);
  const [toast, setToast] = useState<{ type: 'success' | 'error'; text: string } | null>(null);
  const listReqId = useRef(0); const editorReqId = useRef(0); const testReqId = useRef(0);
  const showToast = (type: 'success' | 'error', text: string) => { setToast({ type, text }); setTimeout(() => setToast(null), 3500); };
  const invalidateTest = () => { testReqId.current += 1; setTestResult(null); setTestError(''); setTesting(false); };
  const fetchTemplates = useCallback(async () => {
    const rid = ++listReqId.current; setLoading(true); setListError('');
    try {
      const p = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
      if (vendorFilter) p.set('vendor', vendorFilter);
      if (platformFamilyFilter) p.set('platform_family', platformFamilyFilter);
      if (versionFilter) p.set('version', versionFilter);
      if (search) p.set('search', search);
      if (sourceFilter) p.set('source', sourceFilter);
      const res = await fetch(`/api/textfsm/templates?${p}`, { headers: authHeaders });
      const json = await readJson(res);
      if (rid !== listReqId.current) return;
      if (!res.ok || json.success === false) setListError(errMsg(json, res.status, isZh, L('加载模板失败', 'Failed to load templates')));
      else {
        setTemplates(Array.isArray(json?.data?.items) ? json.data.items : []);
        setTotal(Number(json?.data?.total) || 0);
        const pm = json?.data?.permissions;
        setPerms(pm && typeof pm === 'object' ? { can_create: pm.can_create === true, can_edit: pm.can_edit === true, can_test: pm.can_test === true, can_delete: pm.can_delete === true } : NO_PERMS);
      }
    } catch { if (rid === listReqId.current) setListError(L('网络错误，无法加载模板', 'Network error while loading templates')); }
    finally { if (rid === listReqId.current) setLoading(false); }
  }, [vendorFilter, platformFamilyFilter, versionFilter, search, sourceFilter, page, pageSize, authHeaders, isZh]);
  const fetchRef = useRef(fetchTemplates); fetchRef.current = fetchTemplates;
  const fetchParseGaps = useCallback(async () => {
    setGapsLoading(true);
    setGapsError('');
    try {
      const res = await fetch('/api/textfsm/parse-gaps?days=30&limit=30', { headers: authHeaders });
      const json = await readJson(res);
      if (!res.ok || json.success === false) {
        setGapsError(errMsg(json, res.status, isZh, L('加载解析缺口失败', 'Failed to load parse gaps')));
        setParseGaps([]);
      } else {
        setParseGaps(Array.isArray(json?.data?.items) ? json.data.items : []);
      }
    } catch {
      setGapsError(L('网络错误，无法加载解析缺口', 'Network error while loading parse gaps'));
    } finally {
      setGapsLoading(false);
    }
  }, [authHeaders, isZh]);
  useEffect(() => { void fetchTemplates(); return () => { listReqId.current += 1; }; }, [fetchTemplates]);
  useEffect(() => { if (activeView === 'gaps') void fetchParseGaps(); }, [activeView, fetchParseGaps]);
  useEffect(() => { setPage(1); }, [search, vendorFilter, platformFamilyFilter, versionFilter, sourceFilter]);
  const availFamilies = useMemo(() => PLATFORM_FAMILIES.filter((i) => !vendorFilter || i.vendor === vendorFilter), [vendorFilter]);
  const availVersions = useMemo(() => {
    const fams = platformFamilyFilter ? PLATFORM_FAMILIES.filter((i) => i.value === platformFamilyFilter) : availFamilies;
    return Array.from(new Set(fams.flatMap((i) => i.versions))).sort((a, b) => TEXTFSM_VERSION_ORDER.indexOf(a) - TEXTFSM_VERSION_ORDER.indexOf(b));
  }, [availFamilies, platformFamilyFilter]);
  const exportTemplates = useCallback(async () => {
    const p = new URLSearchParams();
    if (vendorFilter) p.set('vendor', vendorFilter); if (platformFamilyFilter) p.set('platform_family', platformFamilyFilter);
    if (versionFilter) p.set('version', versionFilter); if (search.trim()) p.set('search', search.trim()); if (sourceFilter) p.set('source', sourceFilter);
    const all = await fetchAllPaginatedItems<Template>('/api/textfsm/templates', p);
    return {
      headers: isZh ? ['文件名', '厂商', '平台系列', '平台标识', '版本', '命令', '动作代码', '来源'] : ['Filename', 'Vendor', 'Platform Family', 'Platform', 'Version', 'Command', 'Action Code', 'Source'],
      rows: all.map((tpl) => {
        const m = getMeta(tpl);
        return [tpl.filename, isZh ? m.vendor.label : m.vendor.labelEn, isZh ? m.family.label : m.family.labelEn, tpl.platform || '—', isZh ? m.version.label : m.version.labelEn, tpl.command || '—', tpl.action_code || '—', tpl.source === 'custom' ? L('自定义', 'Custom') : L('内置', 'Built-in')];
      }),
    };
  }, [vendorFilter, platformFamilyFilter, versionFilter, search, sourceFilter, isZh]);
  const editorPlatform = useMemo(() => getConcreteEditorPlatform(editorPlatformFamily, editorVersion), [editorPlatformFamily, editorVersion]);
  const editorFamilies = useMemo(() => PLATFORM_FAMILIES.filter((i) => i.vendor === editorVendor), [editorVendor]);
  const editorVersions = useMemo(() => getPlatformFamilyOption(editorPlatformFamily)?.versions || [], [editorPlatformFamily]);
  const actionGroups = useMemo(() => {
    const map = new Map<string, ActionOption[]>();
    actionOptions.filter((o) => !EXCLUDED_ACTIONS.has(o.action_code) && (o.available || o.action_code === editorActionCode)).forEach((o) => {
      const g = isZh ? (o.group_zh || '其他查询') : (o.group_en || 'Other queries');
      map.set(g, [...(map.get(g) || []), o]);
    });
    return Array.from(map.entries());
  }, [actionOptions, editorActionCode, isZh]);
  useEffect(() => {
    if (!editorOpen || !editorPlatform) { setActionOptions([]); setActionOptionsError(''); setActionOptionsLoading(false); return; }
    let active = true; setActionOptionsLoading(true); setActionOptions([]); setActionOptionsError('');
    void (async () => {
      try {
        const r = await fetch(`/api/textfsm/action-options?platform=${encodeURIComponent(editorPlatform)}`, { headers: authHeaders });
        const p = await readJson(r);
        if (!r.ok || p.success === false) throw new Error(errMsg(p, r.status, isZh, L('加载动作选项失败', 'Failed to load action options')));
        if (active) setActionOptions(Array.isArray(p?.data) ? p.data : []);
      } catch (e) { if (active) { setActionOptions([]); setActionOptionsError(e instanceof Error ? e.message : L('网络错误', 'Network error')); } }
      finally { if (active) setActionOptionsLoading(false); }
    })();
    return () => { active = false; };
  }, [authHeaders, editorOpen, editorPlatform, isZh]);
  const closeEditor = () => { editorReqId.current += 1; invalidateTest(); setEditorOpen(false); };
  const openNewEditor = () => {
    if (!perms.can_create) return;
    editorReqId.current += 1; invalidateTest(); setEditingTemplate(null); setEditingHash(null); setEditingSource(null);
    setEditorVendor('cisco'); setEditorPlatformFamily(''); setEditorVersion(''); setEditorCommand(''); setEditorActionCode('');
    setEditorContent(DEFAULT_TPL); setSampleOutput(''); setDefaultSample(''); setEditorOpen(true);
  };
  const openEditor = async (tpl: Template) => {
    if (!perms.can_edit) return;
    const rid = ++editorReqId.current; invalidateTest();
    try {
      const res = await fetch(`/api/textfsm/templates/${tpl.filename}`, { headers: authHeaders });
      const json = await readJson(res);
      if (!res.ok || json.success === false) throw new Error(errMsg(json, res.status, isZh, L('加载模板失败', 'Failed to load template')));
      if (rid !== editorReqId.current) return;
      const sel = getEditorSelection(tpl.platform, tpl.version || tpl.template_variant);
      setEditingTemplate(tpl); setEditingHash(typeof json?.data?.content_hash === 'string' ? json.data.content_hash : null);
      setEditingSource(json?.data?.source === 'custom' || json?.data?.source === 'builtin' ? json.data.source : tpl.source);
      setEditorVendor(sel.vendor); setEditorPlatformFamily(sel.platformFamily); setEditorVersion(sel.version);
      setEditorCommand(tpl.command); setEditorActionCode(json?.data?.action_code || tpl.action_code || '');
      setEditorContent(json?.data?.content || ''); setSampleOutput(''); setDefaultSample(json?.data?.default_sample || ''); setEditorOpen(true);
    } catch (e) { if (rid === editorReqId.current) showToast('error', e instanceof Error ? e.message : L('加载模板失败', 'Failed to load template')); }
  };
  const genFilename = () => (!editorPlatform || !editorCommand ? '' : `${editorPlatform}_${editorCommand.trim().toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '')}.textfsm`);
  const handleSave = async () => {
    const rid = editorReqId.current;
    if (editingTemplate ? !perms.can_edit : !perms.can_create) { showToast('error', L('没有权限保存模板', 'You do not have permission to save templates')); return; }
    if (!editorContent.trim()) { showToast('error', L('模板内容不能为空', 'Content cannot be empty')); return; }
    const filename = editingTemplate?.filename || genFilename();
    if (!filename) { showToast('error', L('请填写厂商、平台、版本和命令', 'Vendor, platform, version and command required')); return; }
    setSaving(true);
    try {
      const body = editingTemplate
        ? { content: editorContent, action_code: editorActionCode || null, expected_hash: editingHash, expected_source: editingSource || editingTemplate.source }
        : { platform: editorPlatform, platform_family: editorPlatformFamily, version: editorVersion, command: editorCommand, action_code: editorActionCode || null, content: editorContent };
      const res = await fetch(editingTemplate ? `/api/textfsm/templates/${editingTemplate.filename}` : '/api/textfsm/templates', {
        method: editingTemplate ? 'PUT' : 'POST', headers: { ...authHeaders, 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      const json = await readJson(res);
      if (rid !== editorReqId.current) { if (res.ok && json.success) await fetchRef.current(); return; }
      if (res.ok && json.success) { showToast('success', L('模板已保存', 'Template saved')); closeEditor(); await fetchRef.current(); }
      else showToast('error', errMsg(json, res.status, isZh, L('保存失败', 'Save failed')));
    } catch { showToast('error', L('网络错误', 'Network error')); }
    finally { setSaving(false); }
  };
  const handleTest = async () => {
    if (!perms.can_test) return;
    if (!editorContent.trim() || !sampleOutput.trim()) { setTestError(L('请提供模板内容和样本输出', 'Template and sample required')); return; }
    const rid = ++testReqId.current; setTesting(true); setTestError(''); setTestResult(null);
    try {
      const res = await fetch('/api/textfsm/test', {
        method: 'POST',
        headers: { ...authHeaders, 'Content-Type': 'application/json' },
        body: JSON.stringify({ content: editorContent, sample_output: sampleOutput, ...(editorActionCode ? { action_code: editorActionCode } : {}) }),
      });
      const json = await readJson(res);
      if (rid !== testReqId.current) return;
      if (res.ok && json.success) { setTestResult(json.data); if (json.data.count === 0) setTestError(json.message || L('模板未匹配到任何记录', 'No records matched')); }
      else setTestError(errMsg(json, res.status, isZh, L('测试失败', 'Test failed')));
    } catch { if (rid === testReqId.current) setTestError(L('网络错误', 'Network error')); }
    finally { if (rid === testReqId.current) setTesting(false); }
  };
  const handleAiGenerate = async () => {
    if (!perms.can_test) return;
    if (!sampleOutput.trim()) { setTestError(L('请先粘贴真实 CLI 样本输出再生成模板', 'Paste real CLI sample output before generating')); return; }
    const rid = ++testReqId.current; setGenerating(true); setTestError(''); setTestResult(null);
    try {
      const res = await fetch('/api/textfsm/ai-generate', {
        method: 'POST',
        headers: { ...authHeaders, 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sample_output: sampleOutput,
          platform: editorPlatform,
          command: editorCommand,
          action_code: editorActionCode || undefined,
          use_ai: true,
        }),
      });
      const json = await readJson(res);
      if (rid !== testReqId.current) return;
      if (res.ok && json.success && json.data?.content) {
        setEditorContent(json.data.content);
        setTestResult({
          records: Array.isArray(json.data.records) ? json.data.records : [],
          count: Number(json.data.count || 0),
          fields: Array.isArray(json.data.fields) ? json.data.fields : [],
          contract_validation: json.data.contract_validation || null,
          generator_mode: json.data.generator_mode,
        });
        if (json.data.sandbox_error) {
          setTestError(String(json.data.sandbox_error));
        } else if (Number(json.data.count || 0) === 0) {
          setTestError(L('生成模板已填入，但样本暂未匹配到数据行，请微调正则', 'Generated template loaded with 0 matched rows; refine the rules'));
        }
        showToast('success', json.message || L('已生成模板并完成沙箱校验', 'Template generated and sandbox-verified'));
      } else {
        setTestError(errMsg(json, res.status, isZh, L('智能生成失败', 'Auto-generation failed')));
      }
    } catch {
      if (rid === testReqId.current) setTestError(L('网络错误', 'Network error'));
    } finally {
      if (rid === testReqId.current) setGenerating(false);
    }
  };
  const openGapRemediation = async (gap: ParseGapItem) => {
    if (!perms.can_create) return;
    const gapKey = `${gap.platform_code}:${gap.action_code}:${gap.command}`;
    setLoadingGapKey(gapKey);
    let fetchedSample = '';
    try {
      if (gap.latest_sample_run_id && perms.can_test) {
        const res = await fetch(`/api/textfsm/parse-gaps/sample/${encodeURIComponent(gap.latest_sample_run_id)}`, { headers: authHeaders });
        const json = await readJson(res);
        if (res.ok && json.success && typeof json?.data?.sample_output === 'string') {
          fetchedSample = json.data.sample_output;
        }
      }
    } catch {
      /* sample fetch is best-effort */
    } finally {
      setLoadingGapKey(null);
    }
    editorReqId.current += 1;
    invalidateTest();
    const sel = getEditorSelection(String(gap.parser_platform || gap.platform_code || '').toLowerCase());
    setEditingTemplate(null);
    setEditingHash(null);
    setEditingSource(null);
    setEditorVendor(sel.vendor);
    setEditorPlatformFamily(sel.platformFamily);
    setEditorVersion(sel.version);
    setEditorCommand(gap.command || '');
    setEditorActionCode(gap.action_code || '');
    setEditorContent(DEFAULT_TPL);
    setSampleOutput(fetchedSample);
    setDefaultSample('');
    setEditorOpen(true);
  };
  const handleDelete = async (tpl: Template) => {
    if (!perms.can_delete) return;
    try {
      const res = await fetch(`/api/textfsm/templates/${tpl.filename}`, { method: 'DELETE', headers: authHeaders });
      const json = await readJson(res);
      if (res.ok && json.success) { showToast('success', L('模板已删除', 'Template deleted')); setConfirmDelete(null); await fetchRef.current(); }
      else showToast('error', errMsg(json, res.status, isZh, L('删除失败', 'Delete failed')));
    } catch { showToast('error', L('网络错误', 'Network error')); }
  };
  const selCls = 'px-3 py-2 rounded-lg bg-white border border-black/10 text-xs focus:outline-none focus:border-[#2563eb]';
  return (
    <div className="flex-1 flex flex-col overflow-hidden min-h-0">
      <PageHero icon={FileCode} title={L('TextFSM 解析模板', 'TextFSM Parse Templates')} subtitle={L('管理设备 CLI 输出解析模板；内置模板可保存为自定义覆盖', 'Manage CLI output parsing templates; built-ins can be saved as custom overrides')} />
      <div className="flex-1 flex flex-col overflow-hidden px-3 sm:px-6 pt-3 pb-[calc(0.75rem+var(--safe-bottom))] sm:py-5 space-y-3 min-h-0">
        {toast && (
          <div className={`fixed top-20 right-6 z-50 flex items-center gap-2 px-4 py-2.5 rounded-xl shadow-lg border ${toast.type === 'success' ? 'bg-emerald-50 border-emerald-200 text-emerald-800' : 'bg-red-50 border-red-200 text-red-800'}`}>
            {toast.type === 'success' ? <CheckCircle2 size={16} /> : <AlertCircle size={16} />}<span className="text-sm font-medium">{toast.text}</span>
          </div>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setActiveView('templates')}
            aria-pressed={activeView === 'templates'}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-all ${
              activeView === 'templates'
                ? 'bg-cyan-600 text-white shadow-sm'
                : 'bg-white border border-black/10 text-black/60 hover:bg-slate-50'
            }`}
          >
            <FileCode size={13} />
            {L('模板库', 'Templates')}
          </button>
          <button
            type="button"
            onClick={() => setActiveView('gaps')}
            aria-pressed={activeView === 'gaps'}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-all ${
              activeView === 'gaps'
                ? 'bg-amber-500 text-white shadow-sm'
                : 'bg-white border border-black/10 text-black/60 hover:bg-slate-50'
            }`}
          >
            <TrendingUp size={13} />
            {L('解析缺口 Top 榜', 'Parse Gap Top Board')}
          </button>
        </div>
        {activeView === 'templates' ? (
        <>
        <ListToolbar className="py-1" leadingAction={perms.can_create ? <ActionButton icon={Plus} variant="primary" size="md" onClick={openNewEditor}>{L('新建', 'New')}</ActionButton> : null}>
          <div className="relative min-w-0 w-full max-sm:basis-full sm:min-w-[220px] sm:max-w-md flex-1">
            <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-black/30" />
            <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder={L('搜索模板名称或命令...', 'Search filename or command...')} className="w-full pl-9 pr-3 py-2 rounded-lg bg-white border border-black/10 text-xs focus:outline-none focus:border-[#2563eb]" />
          </div>
          <select value={vendorFilter} onChange={(e) => { setVendorFilter(e.target.value); setPlatformFamilyFilter(''); setVersionFilter(''); }} aria-label={L('厂商', 'Vendor')} className={selCls}>
            <option value="">{L('全部厂商', 'All Vendors')}</option>
            {VENDOR_OPTIONS.map((v) => <option key={v.value} value={v.value}>{isZh ? v.label : v.labelEn}</option>)}
          </select>
          <select value={platformFamilyFilter} onChange={(e) => { setPlatformFamilyFilter(e.target.value); setVersionFilter(''); }} aria-label={L('平台', 'Platform')} className={selCls}>
            <option value="">{L('全部平台', 'All Platforms')}</option>
            {availFamilies.map((p) => <option key={p.value} value={p.value}>{isZh ? p.label : p.labelEn}</option>)}
          </select>
          <select value={versionFilter} onChange={(e) => setVersionFilter(e.target.value)} aria-label={L('版本', 'Version')} className={selCls}>
            <option value="">{L('全部版本', 'All Versions')}</option>
            {availVersions.map((v) => <option key={v} value={v}>{isZh ? (VERSION_LABELS[v]?.label || v) : (VERSION_LABELS[v]?.labelEn || v)}</option>)}
          </select>
          <select value={sourceFilter} onChange={(e) => setSourceFilter(e.target.value as '' | 'builtin' | 'custom')} className={selCls}>
            <option value="">{L('全部来源', 'All Sources')}</option><option value="builtin">{L('内置', 'Built-in')}</option><option value="custom">{L('自定义', 'Custom')}</option>
          </select>
          <ActionIconButton icon={RefreshCw} label={L('刷新', 'Refresh')} iconClassName={loading ? 'animate-spin' : undefined} size="md" variant="accent" onClick={() => void fetchTemplates()} />
        </ListToolbar>
        <div className={`${alertPanelClass} flex-1 min-h-0 flex flex-col overflow-hidden`}>
          <div className="flex-1 min-h-0 overflow-y-auto custom-scrollbar">
            {isMobile ? (
              <div className="p-3">
                {loading && <div className="text-center py-10 text-black/30"><Loader2 size={20} className="animate-spin inline-block" /></div>}
                {!loading && listError && <div role="alert" className="text-center py-4 text-sm text-red-600">{listError}</div>}
                {!loading && !listError && templates.length === 0 && <div className="text-center py-10 text-sm text-black/30">{L('没有匹配的模板', 'No templates found')}</div>}
                {!loading && !listError && templates.length > 0 && (
                  <MobileCardList>
                    {templates.map((tpl) => {
                      const m = getMeta(tpl);
                      const hasActions = perms.can_edit || (tpl.source === 'custom' && perms.can_delete);
                      return (
                        <MobileCard
                          key={tpl.filename}
                          title={<span className="font-mono text-xs break-all">{tpl.filename}</span>}
                          subtitle={`${isZh ? m.vendor.label : m.vendor.labelEn} · ${isZh ? m.family.label : m.family.labelEn}`}
                          badge={<span className={`nx-micro-text px-2 py-0.5 rounded-full font-bold ${tpl.source === 'custom' ? 'bg-amber-100 text-amber-700' : 'bg-cyan-100 text-cyan-700'}`}>{tpl.source === 'custom' ? L('自定义', 'Custom') : L('内置', 'Built-in')}</span>}
                          actions={hasActions ? (
                            <ActionIconGroup label={L('模板操作', 'Template actions')}>
                              {perms.can_edit && <ActionIconButton icon={Pencil} label={tpl.source === 'builtin' ? L('编辑并创建自定义覆盖', 'Edit and create a custom override') : L('编辑', 'Edit')} onClick={() => void openEditor(tpl)} />}
                              {tpl.source === 'custom' && perms.can_delete && <ActionIconButton icon={Trash2} label={L('删除', 'Delete')} variant="danger" onClick={() => setConfirmDelete(tpl)} />}
                            </ActionIconGroup>
                          ) : undefined}
                        >
                          <MobileCardField label={L('平台标识', 'Platform')} value={<span className="font-mono">{tpl.platform || '—'}</span>} />
                          <MobileCardField label={L('版本', 'Version')} value={isZh ? m.version.label : m.version.labelEn} />
                          <MobileCardField label={L('命令', 'Command')} value={<span className="font-mono break-all">{tpl.command || '—'}</span>} />
                          <MobileCardField label={L('动作代码', 'Action Code')} value={tpl.action_code ? <span className="inline-flex rounded bg-violet-50 px-1.5 py-0.5 font-mono text-violet-700">{tpl.action_code}</span> : '—'} />
                        </MobileCard>
                      );
                    })}
                  </MobileCardList>
                )}
              </div>
            ) : (
            <DataTable unstyled exportConfig={{ filename: 'textfsm-templates', language: isZh ? 'zh' : 'en', disabled: loading || templates.length === 0, exportData: exportTemplates }} className="nx-data-table table-fixed" style={{ minWidth: 1440 }}>
              <colgroup><col className="w-[26%]" /><col className="w-[7%]" /><col className="w-[9%]" /><col className="w-[10%]" /><col className="w-[7%]" /><col className="w-[16%]" /><col className="w-[11%]" /><col className="w-[6%]" /><col className="w-28" /></colgroup>
              <thead className="sticky top-0 z-10 border-b border-black/5">
                <tr>
                  <th className="text-left px-4 py-2.5">{L('文件名', 'Filename')}</th><th className="text-left px-4 py-2.5">{L('厂商', 'Vendor')}</th>
                  <th className="text-left px-4 py-2.5">{L('平台系列', 'Platform Family')}</th><th className="text-left px-4 py-2.5">{L('平台标识', 'Platform')}</th>
                  <th className="text-left px-4 py-2.5">{L('版本', 'Version')}</th><th className="text-left px-4 py-2.5">{L('命令', 'Command')}</th>
                  <th className="text-left px-4 py-2.5">{L('动作代码', 'Action Code')}</th><th className="text-left px-4 py-2.5">{L('来源', 'Source')}</th>
                  <TableActionHeader className="w-28 px-4 py-2.5 text-right" style={{ textAlign: 'right' }}>{L('操作', 'Actions')}</TableActionHeader>
                </tr>
              </thead>
              <tbody>
                {loading && <tr><td colSpan={9} className="text-center py-10 text-black/30"><Loader2 size={20} className="animate-spin inline-block" /></td></tr>}
                {!loading && listError && <tr><td colSpan={9} role="alert" className="text-center py-4 text-sm text-red-600">{listError}</td></tr>}
                {!loading && !listError && templates.length === 0 && <tr><td colSpan={9} className="text-center py-10 text-black/30">{L('没有匹配的模板', 'No templates found')}</td></tr>}
                {!loading && templates.map((tpl) => {
                  const m = getMeta(tpl);
                  return (
                    <tr key={tpl.filename} className="border-t border-black/[0.03] hover:bg-slate-50/50 transition-colors">
                      <td title={tpl.filename} className="px-4 py-2.5 nx-code-text text-black/70"><span className="block truncate">{tpl.filename}</span></td>
                      <td className="px-4 py-2.5">{isZh ? m.vendor.label : m.vendor.labelEn}</td>
                      <td className="px-4 py-2.5">{isZh ? m.family.label : m.family.labelEn}</td>
                      <td className="px-4 py-2.5 nx-code-text text-black/55">{tpl.platform || '—'}</td>
                      <td className="px-4 py-2.5">{isZh ? m.version.label : m.version.labelEn}</td>
                      <td className="px-4 py-2.5 text-black/60">{tpl.command || '—'}</td>
                      <td className="px-4 py-2.5">{tpl.action_code ? <span className="inline-flex rounded bg-violet-50 px-1.5 py-0.5 nx-code-text text-violet-700">{tpl.action_code}</span> : '—'}</td>
                      <td className="px-4 py-2.5"><span className={`nx-micro-text px-2 py-0.5 rounded-full font-bold ${tpl.source === 'custom' ? 'bg-amber-100 text-amber-700' : 'bg-cyan-100 text-cyan-700'}`}>{tpl.source === 'custom' ? L('自定义', 'Custom') : L('内置', 'Built-in')}</span></td>
                      <TableActionCell className="w-28 whitespace-nowrap px-4 py-2.5 text-right">
                        <ActionIconGroup label={L('模板操作', 'Template actions')} className="w-full">
                          {perms.can_edit && <ActionIconButton icon={Pencil} label={tpl.source === 'builtin' ? L('编辑并创建自定义覆盖', 'Edit and create a custom override') : L('编辑', 'Edit')} onClick={() => void openEditor(tpl)} />}
                          {tpl.source === 'custom' && perms.can_delete && <ActionIconButton icon={Trash2} label={L('删除', 'Delete')} variant="danger" onClick={() => setConfirmDelete(tpl)} />}
                        </ActionIconGroup>
                      </TableActionCell>
                    </tr>
                  );
                })}
              </tbody>
            </DataTable>
            )}
          </div>
          <div className="flex-shrink-0"><Pagination currentPage={page} totalItems={total} itemsPerPage={pageSize} onPageChange={setPage} onItemsPerPageChange={(sz) => { setPageSize(sz); setPage(1); }} language={language} alwaysVisible /></div>
        </div>
        </>
        ) : (
        <div className={`${alertPanelClass} flex-1 min-h-0 flex flex-col overflow-hidden`}>
          <div className="flex items-center justify-between gap-3 border-b border-black/5 px-4 py-3">
            <div>
              <p className="text-xs font-bold text-slate-800">{L('近 30 天高频未解析 / 模板缺口排行', 'Top Unmatched / Failed Parse Gaps (Last 30 Days)')}</p>
              <p className="text-[11px] text-black/45 mt-0.5">{L('按真实执行未命中频次排序，优先补齐高频核心采集动作，无需为冷门命令提前写模板。', 'Ranked by real unmatched runs; remediate high-frequency actions with 1-click sample loading and sandbox contract verification.')}</p>
            </div>
            <ActionIconButton icon={RefreshCw} label={L('刷新缺口榜', 'Refresh gaps')} iconClassName={gapsLoading ? 'animate-spin' : undefined} size="md" variant="accent" onClick={() => void fetchParseGaps()} />
          </div>
          <div className="flex-1 min-h-0 overflow-y-auto custom-scrollbar">
            {isMobile ? (
              <div className="p-3">
                {gapsLoading && <div className="text-center py-10 text-black/30"><Loader2 size={20} className="animate-spin inline-block" /></div>}
                {!gapsLoading && gapsError && <div role="alert" className="text-center py-4 text-sm text-red-600">{gapsError}</div>}
                {!gapsLoading && !gapsError && parseGaps.length === 0 && (
                  <div className="text-center py-10 text-sm text-black/40">{L('近 30 天暂无未解析模板缺口记录', 'No parse gaps recorded in the last 30 days')}</div>
                )}
                {!gapsLoading && !gapsError && parseGaps.length > 0 && (
                  <MobileCardList>
                    {parseGaps.map((gap) => {
                      const key = `${gap.platform_code}:${gap.action_code}:${gap.command}`;
                      return (
                        <MobileCard
                          key={key}
                          title={isZh ? gap.action_name_zh : gap.action_name_en}
                          subtitle={<span className="font-mono">{gap.parser_platform || gap.platform_code} · {gap.action_code}</span>}
                          badge={<span className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-bold text-amber-800">{gap.gap_count}</span>}
                          actions={perms.can_create ? (
                            <button
                              type="button"
                              disabled={loadingGapKey === key}
                              onClick={() => void openGapRemediation(gap)}
                              className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3 py-1.5 text-[11px] font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                            >
                              {loadingGapKey === key ? <Loader2 size={12} className="animate-spin" /> : <Sparkles size={12} />}
                              {L('智能补模板', 'Remediate')}
                            </button>
                          ) : undefined}
                        >
                          <MobileCardField label={L('命令', 'Command')} value={<span className="font-mono break-all">{gap.command || '—'}</span>} />
                          <MobileCardField label={L('受影响设备', 'Devices')} value={gap.affected_device_count} />
                          <MobileCardField label={L('真实样本', 'Sample')} value={gap.has_sample_output ? <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-700">{L('已脱敏就绪', 'Ready')}</span> : <span className="text-slate-400">{L('无样本', 'None')}</span>} />
                          {gap.required_fields.length > 0 && (
                            <MobileCardField label={L('契约必填字段', 'Required Fields')} value={gap.required_fields.join(', ')} />
                          )}
                        </MobileCard>
                      );
                    })}
                  </MobileCardList>
                )}
              </div>
            ) : (
            <table className="nx-data-table w-full text-left text-xs">
              <thead className="sticky top-0 z-10 border-b border-black/5 bg-slate-50/90">
                <tr>
                  <th className="px-4 py-2.5">{L('平台', 'Platform')}</th>
                  <th className="px-4 py-2.5">{L('动作', 'Action')}</th>
                  <th className="px-4 py-2.5">{L('命令', 'Command')}</th>
                  <th className="px-4 py-2.5">{L('缺口次数', 'Gap Runs')}</th>
                  <th className="px-4 py-2.5">{L('受影响设备', 'Devices')}</th>
                  <th className="px-4 py-2.5">{L('契约必填字段', 'Required Fields')}</th>
                  <th className="px-4 py-2.5">{L('真实样本', 'Sample')}</th>
                  <th className="px-4 py-2.5 text-right">{L('操作', 'Action')}</th>
                </tr>
              </thead>
              <tbody>
                {gapsLoading && <tr><td colSpan={8} className="text-center py-10 text-black/30"><Loader2 size={20} className="animate-spin inline-block" /></td></tr>}
                {!gapsLoading && gapsError && <tr><td colSpan={8} role="alert" className="text-center py-4 text-sm text-red-600">{gapsError}</td></tr>}
                {!gapsLoading && !gapsError && parseGaps.length === 0 && (
                  <tr><td colSpan={8} className="text-center py-10 text-black/40">{L('近 30 天暂无未解析模板缺口记录', 'No parse gaps recorded in the last 30 days')}</td></tr>
                )}
                {!gapsLoading && parseGaps.map((gap) => {
                  const key = `${gap.platform_code}:${gap.action_code}:${gap.command}`;
                  return (
                    <tr key={key} className="border-t border-black/[0.04] hover:bg-slate-50/60">
                      <td className="px-4 py-2.5 font-mono text-[11px] text-slate-700">{gap.parser_platform || gap.platform_code}</td>
                      <td className="px-4 py-2.5">
                        <div className="font-semibold text-slate-800">{isZh ? gap.action_name_zh : gap.action_name_en}</div>
                        <div className="font-mono text-[10px] text-violet-700">{gap.action_code}</div>
                      </td>
                      <td className="px-4 py-2.5 font-mono text-[11px] text-slate-600">{gap.command || '—'}</td>
                      <td className="px-4 py-2.5"><span className="rounded-full bg-amber-100 px-2 py-0.5 font-bold text-amber-800">{gap.gap_count}</span></td>
                      <td className="px-4 py-2.5 text-slate-600" title={gap.sample_devices.join(', ')}>{gap.affected_device_count}</td>
                      <td className="px-4 py-2.5">
                        <div className="flex flex-wrap gap-1">
                          {gap.required_fields.map((f) => (
                            <span key={f} className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">{f}</span>
                          ))}
                        </div>
                      </td>
                      <td className="px-4 py-2.5">
                        {gap.has_sample_output
                          ? <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-700">{L('已脱敏就绪', 'Ready')}</span>
                          : <span className="text-[10px] text-slate-400">{L('无样本', 'None')}</span>}
                      </td>
                      <td className="px-4 py-2.5 text-right">
                        {perms.can_create && (
                          <button
                            type="button"
                            disabled={loadingGapKey === key}
                            onClick={() => void openGapRemediation(gap)}
                            className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3 py-1.5 text-[11px] font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                          >
                            {loadingGapKey === key ? <Loader2 size={12} className="animate-spin" /> : <Sparkles size={12} />}
                            {L('智能补模板', 'Remediate')}
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            )}
          </div>
        </div>
        )}
        <CrudModal open={editorOpen} onClose={closeEditor} title={editingTemplate ? `${L('编辑模板', 'Edit Template')} ${editingTemplate.filename}` : L('新建模板', 'New Template')} size="xl" language={language} submitting={saving} submitDisabled={editingTemplate ? !perms.can_edit : !perms.can_create} submitLabel={L('保存模板', 'Save Template')} onSubmit={handleSave}>
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="flex flex-col gap-3 min-h-0">
              {editingTemplate?.source === 'builtin' && <div className="rounded-xl border border-amber-200 bg-amber-50/70 px-3.5 py-2.5 text-[11px] text-amber-800">{L('这是内置模板。保存后会在持久化数据目录创建同名的自定义覆盖，不会修改镜像中的内置版本。', 'This is a built-in template. Saving creates a same-name custom override in persistent data and does not modify the image copy.')}</div>}
              {!editingTemplate && (
                <div className="grid grid-cols-1 gap-3 rounded-xl border border-slate-200/80 bg-slate-50/40 p-3 sm:grid-cols-2 lg:grid-cols-12">
                  <div className="lg:col-span-4"><label className="text-[11px] font-semibold text-black/50 uppercase">{L('厂商', 'Vendor')}</label><select value={editorVendor} onChange={(e) => { setEditorVendor(e.target.value); setEditorPlatformFamily(''); setEditorVersion(''); }} className="mt-1 h-9 w-full rounded-lg border border-black/10 bg-white px-2.5 text-xs">{VENDOR_OPTIONS.map((v) => <option key={v.value} value={v.value}>{isZh ? v.label : v.labelEn}</option>)}</select></div>
                  <div className="lg:col-span-4"><label className="text-[11px] font-semibold text-black/50 uppercase">{L('平台', 'Platform')}</label><select value={editorPlatformFamily} onChange={(e) => { setEditorPlatformFamily(e.target.value); setEditorVersion(getPlatformFamilyOption(e.target.value)?.versions[0] || ''); }} className="mt-1 h-9 w-full rounded-lg border border-black/10 bg-white px-2.5 text-xs"><option value="" disabled>{L('请选择平台', 'Select platform')}</option>{editorFamilies.map((p) => <option key={p.value} value={p.value}>{isZh ? p.label : p.labelEn}</option>)}</select></div>
                  {editorPlatformFamily && <div className="lg:col-span-4"><label className="text-[11px] font-semibold text-black/50 uppercase">{L('版本', 'Version')}</label><select value={editorVersion} onChange={(e) => setEditorVersion(e.target.value)} className="mt-1 h-9 w-full rounded-lg border border-black/10 bg-white px-2.5 text-xs">{editorVersions.map((v) => <option key={v} value={v}>{isZh ? (VERSION_LABELS[v]?.label || v) : (VERSION_LABELS[v]?.labelEn || v)}</option>)}</select></div>}
                  <div className="lg:col-span-5"><label className="text-[11px] font-semibold text-black/50 uppercase">{L('命令', 'Command')}</label><input value={editorCommand} onChange={(e) => setEditorCommand(e.target.value)} placeholder="show processes cpu" className="mt-1 h-9 w-full rounded-lg border border-black/10 bg-white px-2.5 text-xs" /></div>
                </div>
              )}
              <div className="rounded-xl border border-slate-200/80 bg-slate-50/40 p-3">
                <label className="flex items-center gap-1.5 text-[11px] font-semibold text-black/50 uppercase"><span>{L('关联 Action', 'Action')}</span><span className="rounded-full bg-slate-200/70 px-1.5 py-0.5 text-[9px] font-medium normal-case text-black/40">{L('可选', 'Optional')}</span></label>
                <select aria-label={L('关联 Action', 'Action')} value={editorActionCode} disabled={actionOptionsLoading} onChange={(e) => { const c = e.target.value; const sel = actionOptions.find((o) => o.action_code === c); setEditorActionCode(c); if (!editingTemplate && sel?.command) setEditorCommand(sel.command); }} className="mt-1.5 h-9 w-full rounded-lg border border-black/10 bg-white px-2.5 text-xs disabled:bg-slate-50">
                  <option value="">{actionOptionsLoading ? L('加载动作中…', 'Loading actions…') : L('不关联 Action', 'No action')}</option>
                  {editorActionCode && !actionOptions.some((o) => o.action_code === editorActionCode) && <option value={editorActionCode}>{editorActionCode}</option>}
                  {actionGroups.map(([g, opts]) => <optgroup key={g} label={g}>{opts.map((o) => <option key={o.action_code} value={o.action_code}>{isZh ? o.name_zh : o.name_en} · {o.action_code}</option>)}</optgroup>)}
                </select>
                {actionOptionsError && <div role="alert" className="mt-1.5 text-[10px] text-red-600">{actionOptionsError}</div>}
                {editorActionCode && <div className="mt-1.5 flex min-w-0 items-center gap-1.5 text-[10px] text-cyan-700/70"><span className="shrink-0 text-black/35">{L('命令', 'Command')}</span><code className="truncate rounded bg-cyan-50 px-1.5 py-0.5 font-mono text-[10px] text-cyan-800/80">{actionOptions.find((o) => o.action_code === editorActionCode)?.command || L('未配置平台命令', 'No platform command configured')}</code></div>}
              </div>
              {!editingTemplate && genFilename() && <div className="text-[11px] text-black/40">{L('文件名:', 'Filename:')} <span className="font-mono text-black/60">{genFilename()}</span></div>}
              <div className="flex-1 flex flex-col min-h-0">
                <label className="text-[11px] font-semibold text-black/50 uppercase mb-1">{L('模板内容', 'Template Content')}</label>
                <textarea value={editorContent} onChange={(e) => { invalidateTest(); setEditorContent(e.target.value); }} className="flex-1 min-h-[260px] font-mono text-[12px] leading-5 p-3 rounded-lg border border-black/10 bg-white focus:outline-none focus:border-[#2563eb]" spellCheck={false} />
              </div>
            </div>
            <div className="flex flex-col gap-3 min-h-0">
              {defaultSample && (
                <div className="rounded-xl border border-cyan-500/15 bg-[#f0f9ff]/70 p-3 shadow-sm">
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-[10px] font-bold uppercase text-cyan-700">{L('系统内置参考回显样本', 'Builtin Reference Example Output')}</span>
                    <button type="button" onClick={() => { invalidateTest(); setSampleOutput(defaultSample); }} className="rounded bg-cyan-600 px-2 py-0.5 text-[9px] font-bold text-white hover:bg-cyan-700">{L('一键填充到测试框', 'Use Reference')}</button>
                  </div>
                  <pre className="font-mono text-[10px] text-slate-600 bg-white/70 p-2 rounded-lg border border-cyan-200 overflow-x-auto max-h-[85px]">{defaultSample}</pre>
                </div>
              )}
              <div className="flex-1 flex flex-col min-h-0">
                <label className="text-[11px] font-semibold text-black/50 uppercase mb-1">{L('样本输出 (我实际输入的测试样本)', 'Sample Output (My actual test output)')}</label>
                <textarea value={sampleOutput} onChange={(e) => { invalidateTest(); setSampleOutput(e.target.value); }} placeholder={L('粘贴设备真实 CLI 输出...', 'Paste real CLI output from device...')} className="flex-1 min-h-[140px] font-mono text-[11px] leading-5 p-3 rounded-lg border border-black/10 bg-white focus:outline-none focus:border-[#2563eb]" spellCheck={false} />
              </div>
              {perms.can_test && (
                <div className="flex flex-wrap items-center gap-2">
                  <button type="button" onClick={() => void handleTest()} disabled={testing || generating} className="flex-1 flex items-center justify-center gap-1.5 px-4 py-2 rounded-lg bg-slate-100 hover:bg-slate-200 text-xs font-semibold disabled:opacity-50">
                    {testing ? <Loader2 size={13} className="animate-spin" /> : <PlayCircle size={13} />}{L('测试解析', 'Test Parse')}
                  </button>
                  <button type="button" onClick={() => void handleAiGenerate()} disabled={generating || testing} className="flex items-center justify-center gap-1.5 px-4 py-2 rounded-lg bg-indigo-50 hover:bg-indigo-100 border border-indigo-200 text-indigo-700 text-xs font-semibold disabled:opacity-50">
                    {generating ? <Loader2 size={13} className="animate-spin" /> : <Sparkles size={13} />}{L('AI/契约智能生成', 'AI / Contract Generate')}
                  </button>
                </div>
              )}
              <div className="flex-1 flex flex-col min-h-0">
                <label className="text-[11px] font-semibold text-black/50 uppercase mb-1">{L('解析结果', 'Parse Result')}</label>
                <div className="flex-1 min-h-[140px] rounded-lg border border-black/10 bg-slate-50 p-3 overflow-auto">
                  {testError && <div className="text-xs text-red-600 flex items-start gap-2 mb-2"><AlertCircle size={14} className="shrink-0 mt-0.5" /><span>{testError}</span></div>}
                  {testResult?.contract_validation && (
                    <div className={`mb-2 rounded-lg border px-2.5 py-1.5 text-[11px] font-semibold ${testResult.contract_validation.passed ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'border-amber-200 bg-amber-50 text-amber-800'}`}>
                      {testResult.contract_validation.passed ? '✓ ' : '⚠ '}
                      {testResult.contract_validation.message}
                      {testResult.generator_mode && (
                        <span className="ml-2 rounded bg-white/80 px-1.5 py-0.5 text-[10px] font-mono text-slate-600">
                          {testResult.generator_mode === 'ai' ? 'AI' : 'Heuristic'}
                        </span>
                      )}
                    </div>
                  )}
                  {testResult && testResult.count > 0 && (<><div className="text-[11px] text-emerald-600 font-semibold mb-2">✓ {L(`解析出 ${testResult.count} 条记录，字段: ${testResult.fields.join(', ')}`, `Parsed ${testResult.count} record(s), fields: ${testResult.fields.join(', ')}`)}</div><pre className="font-mono text-[11px] text-black/70 whitespace-pre-wrap">{JSON.stringify(testResult.records, null, 2)}</pre></>)}
                  {!testResult && !testError && <div className="text-xs text-black/30 text-center py-6">{L('粘贴样本输出后点击"测试解析"', 'Paste sample output and click "Test Parse"')}</div>}
                </div>
              </div>
            </div>
          </div>
        </CrudModal>
        <CrudModal open={Boolean(confirmDelete && perms.can_delete)} onClose={() => setConfirmDelete(null)} title={L('确认删除', 'Confirm Delete')} size="sm" language={language} submitLabel={L('确认删除', 'Delete')} onSubmit={() => { if (confirmDelete) return handleDelete(confirmDelete); }}>
          <p className="text-sm text-black/60 mb-2">{L('确定删除以下自定义模板？此操作不可恢复。', 'Delete this custom template? This cannot be undone.')}</p>
          <p className="font-mono text-xs bg-slate-50 px-3 py-2 rounded">{confirmDelete?.filename}</p>
        </CrudModal>
      </div>
    </div>
  );
};

export default TextFSMTemplatesTab;

