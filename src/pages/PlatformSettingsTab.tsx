import React, { startTransition, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertCircle, AlertTriangle, BookOpen, Check, CheckCircle2, ChevronDown, ChevronLeft, ChevronRight,
  ClipboardList, Code2, Copy, Download, FileCode2, FileCog, FileJson, Filter, History, Import,
  Layers, Loader2, Maximize2, Minimize2, Pencil, Plus, RefreshCw, Save, Search, ShieldAlert,
  ShieldCheck, Sparkles, Star, Trash2, Upload, WandSparkles, WrapText, X,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { PasswordInputField } from '../components/ui/PasswordInputField';
import type { ConfigTemplate, Device } from '../types';
import PageHero from '../components/PageHero';
import { ActionButton, ActionIconButton } from '../components/ui/ActionIconButton';
import { apiRequest, authHeaders } from '../api/http';
import { VENDOR_PLATFORMS } from './AssetManagement/constants';
import { useEscapeClose } from '../hooks/useEscapeClose';
import { useIsMobile } from '../hooks/useIsMobile';

type ConfigWorkspaceView = 'source' | 'rendered' | 'checks';
type TemplateType = 'Jinja2' | 'YAML';
type ToastTone = 'success' | 'error' | 'warning' | 'info';
type PreviewTab = 'preview' | 'source' | 'json' | 'checks' | 'versions';
type RenderState = 'idle' | 'rendering' | 'success' | 'warning' | 'error';

interface GlobalVarItem { id?: string; key: string; value: string; }
interface TemplateVariable {
  name: string; label: string; description?: string; type: string; required: boolean;
  default_value?: unknown; example_value?: unknown; placeholder?: string;
  validation_rules?: Record<string, unknown>; options?: Array<string | { value: string; label?: string }>;
  sort_order?: number; group_name?: string; is_secret?: boolean; is_advanced?: boolean; allow_multiline?: boolean;
}
interface TemplateVersion {
  id: string; version: string; change_summary?: string; checksum?: string;
  status?: string; created_by?: string; created_at?: string; published_at?: string;
}
interface TemplateDetail extends ConfigTemplate {
  variable_schema: TemplateVariable[]; example_values: Record<string, unknown>;
  quality: { score: number; checks: Record<string, boolean> }; is_favorite: boolean;
  variable_count: number; versions: TemplateVersion[];
  version: { version: string; source: string; rollback_source?: string; variable_schema: TemplateVariable[]; example_values: Record<string, unknown>; };
  compatibility?: Array<Record<string, unknown>>;
}
interface TemplateEditorForm {
  name: string; vendor: string; platform: string; category: string; description: string;
  software_version: string; usage_notes: string; risk_notes: string; content: string;
  rollback: string; example_values: string; variable_schema: TemplateVariable[];
}
interface RenderIssue { field?: string; code?: string; line?: number; message: string; }
interface RenderResult {
  success: boolean; render_status: string; rendered_output: string; rendered_rollback?: string;
  line_count: number; command_count: number; used_variables: string[]; defaulted_variables: string[];
  warnings: RenderIssue[]; errors: RenderIssue[]; risk_level: string;
  risk_items: Array<{ line: number; command: string; message: string }>;
  source_map: Array<{ output_line: number; variable: string; value: string; source: string }>;
  quality_score?: number; parameter_validation?: { sources?: Record<string, string>; normalized_values?: Record<string, unknown> };
}
interface ParameterProfile {
  id: string; template_version: string; name: string; description?: string;
  values: Record<string, unknown>; value_sources: Record<string, string>;
  scope: string; is_default: boolean; created_by?: string; updated_at?: string;
}

interface PlatformSettingsTabProps {
  t: (key: string) => string; language: string; sectionHeaderRowClass: string;
  configTemplates: ConfigTemplate[]; configVariableKeys: string[]; configMissingVariables: string[];
  configScopedDevices: Device[]; configScopedOnlineCount: number; configReadinessScore: number;
  configValidationIssues: string[]; configValidationWarnings: string[]; configWorkspaceView: ConfigWorkspaceView;
  selectedTemplateId: string; selectedConfigTemplate: ConfigTemplate | null; globalVars: GlobalVarItem[];
  editorContent: string; configRenderedPreview: string; configScopePlatform: string; configScopeRole: string;
  configScopeSite: string; configPlatformOptions: string[]; configRoleOptions: string[]; configSiteOptions: string[];
  extractVars: (text: string) => string[]; getPlatformLabel: (platform: string) => string;
  onImportVars: (event: React.ChangeEvent<HTMLInputElement>) => void; onCreateTemplate: () => void;
  onSelectTemplateIdChange: (templateId: string) => void; onAddVar: () => void; onDeleteVar: (id: string) => void;
  onSelectedTemplateNameChange: (value: string) => void; onSelectedTemplateVendorChange: (value: string) => void;
  onSelectedTemplateTypeChange: (value: TemplateType) => void; onDiscardChanges: () => void;
  onConfigWorkspaceViewChange: (view: ConfigWorkspaceView) => void; onValidate: () => void;
  onSaveTemplate: () => void; onCreateScenarioDraft: () => void; onSendToAutomation: () => void;
  onEditorContentChange: (value: string) => void; onConfigScopePlatformChange: (value: string) => void;
  onConfigScopeRoleChange: (value: string) => void; onConfigScopeSiteChange: (value: string) => void;
  showToast: (message: string, tone: ToastTone) => void;
}

const EMPTY_FORM: TemplateEditorForm = {
  name: '', vendor: 'Cisco', platform: 'cisco_iosxe', category: 'interface', description: '', software_version: '',
  usage_notes: '', risk_notes: '', content: '', rollback: '', example_values: '{}', variable_schema: [],
};
const VENDOR_STYLE: Record<string, { chip: string; gradient: string; label: string }> = {
  Cisco: { chip: 'bg-sky-50 text-sky-700 ring-sky-100', gradient: 'from-sky-500 to-cyan-500', label: 'Cisco' }, Huawei: { chip: 'bg-rose-50 text-rose-700 ring-rose-100', gradient: 'from-rose-500 to-red-600', label: 'Huawei' },
  H3C: { chip: 'bg-amber-50 text-amber-700 ring-amber-100', gradient: 'from-amber-500 to-orange-500', label: 'H3C' }, Juniper: { chip: 'bg-emerald-50 text-emerald-700 ring-emerald-100', gradient: 'from-emerald-500 to-teal-600', label: 'Juniper' },
  Arista: { chip: 'bg-orange-50 text-orange-700 ring-orange-100', gradient: 'from-orange-500 to-amber-500', label: 'Arista' }, Ruijie: { chip: 'bg-violet-50 text-violet-700 ring-violet-100', gradient: 'from-violet-500 to-fuchsia-500', label: 'Ruijie' },
  ZTE: { chip: 'bg-indigo-50 text-indigo-700 ring-indigo-100', gradient: 'from-indigo-500 to-blue-600', label: 'ZTE' }, Maipu: { chip: 'bg-teal-50 text-teal-700 ring-teal-100', gradient: 'from-teal-500 to-emerald-500', label: 'Maipu' },
  DPtech: { chip: 'bg-orange-50 text-orange-700 ring-orange-100', gradient: 'from-orange-500 to-red-500', label: 'DPtech' }, Custom: { chip: 'bg-slate-100 text-slate-600 ring-slate-200', gradient: 'from-slate-500 to-slate-700', label: 'Custom' },
};
const PARAMETER_TYPE_LABELS: Record<string, [string, string]> = {
  string: ['文本', 'Text'], text: ['单行文本', 'Single-line text'], integer: ['整数', 'Integer'], vlan_id: ['VLAN 编号', 'VLAN ID'],
  ipv4_address: ['IPv4 地址', 'IPv4 address'], ipv4_netmask: ['IPv4 子网掩码', 'IPv4 netmask'], ipv4_wildcard_mask: ['IPv4 通配符掩码', 'IPv4 wildcard mask'],
  ipv4_network: ['IPv4 网段', 'IPv4 network'], ipv6_address: ['IPv6 地址', 'IPv6 address'], ipv6_network: ['IPv6 网段', 'IPv6 network'],
  interface: ['接口名称', 'Interface name'], asn: ['BGP ASN', 'BGP ASN'], ospf_area: ['OSPF 区域 ID', 'OSPF area ID'],
  vlan_list: ['VLAN 列表', 'VLAN list'], hostname: ['主机名', 'Hostname'], mac_address: ['MAC 地址', 'MAC address'],
  boolean: ['开关', 'Boolean'], list: ['列表', 'List'], password: ['敏感值', 'Secret'],
};
const SOURCE_LABELS: Record<string, [string, string]> = {
  user: ['用户填写', 'User input'], template_default: ['模板默认值', 'Template default'], example: ['示例值', 'Example'],
  profile: ['参数方案', 'Parameter profile'], system: ['系统计算', 'System'], device: ['设备上下文', 'Device context'],
};
const toOpts = (pairs: Array<[string, string]>) => pairs.map(([value, label]) => ({ value, label }));
const CONFIG_VENDOR_PLATFORM_OPTIONS: Record<string, Array<{ value: string; label: string }>> = {
  ...VENDOR_PLATFORMS,
  Cisco: toOpts([['cisco_ios', 'Cisco IOS'], ['cisco_iosxe', 'Cisco IOS XE'], ['cisco_xe', 'Cisco IOS-XE'], ['cisco_nxos', 'Cisco NX-OS'], ['cisco_iosxr', 'Cisco IOS-XR'], ['cisco_asa', 'Cisco ASA']]),
  Huawei: toOpts([['huawei_vrp', 'Huawei VRP'], ['huawei_vrpv8', 'Huawei VRP8'], ['huawei_yunshan', 'Huawei YunShan OS'], ['huawei_smartax', 'Huawei SmartAX'], ['huawei_usg', 'Huawei USG']]),
  H3C: toOpts([['h3c_comware_v3', 'H3C Comware V3'], ['h3c_comware', 'H3C Comware']]),
  Ruijie: toOpts([['ruijie_rgos', 'Ruijie RGOS'], ['ruijie_os', 'Ruijie OS (alias)']]),
  ZTE: toOpts([['zte_zxros', 'ZTE ZXROS']]), Maipu: toOpts([['maipu', 'Maipu MyPowerOS'], ['maipu_mypower', 'Maipu MyPower (alias)']]),
  DPtech: toOpts([['dptech_ios', 'DPTech IOS'], ['dptech_conplat', 'DPTech Conplat'], ['dptech_conplat_fw', 'DPTech Conplat FW']]),
  Custom: toOpts([['custom', 'Custom platform']]),
};
const CONFIG_VENDOR_OPTIONS = Object.keys(CONFIG_VENDOR_PLATFORM_OPTIONS);
const CONFIG_PLATFORM_LABEL_MAP: Record<string, string> = Object.fromEntries(
  Object.values(CONFIG_VENDOR_PLATFORM_OPTIONS).flat().map((opt) => [opt.value, opt.label]),
);
const formatPlatformName = (platform: string, fallback?: (p: string) => string) => {
  const key = String(platform || '').trim();
  if (!key) return '';
  return CONFIG_PLATFORM_LABEL_MAP[key] || fallback?.(key) || key;
};
const RISK_LABELS: Record<string, [string, string]> = { none: ['无风险', 'None'], low: ['低风险', 'Low'], medium: ['中风险', 'Medium'], high: ['高风险', 'High'], critical: ['严重风险', 'Critical'] };

const PREVIEW_TABS: Array<{ id: PreviewTab; zh: string; en: string; icon: React.ReactNode }> = [
  { id: 'preview', zh: '命令预览', en: 'Preview', icon: <FileCode2 size={13} /> },
  { id: 'source', zh: '模板源码', en: 'Source', icon: <Code2 size={13} /> },
  { id: 'json', zh: '参数 JSON', en: 'Parameters', icon: <FileJson size={13} /> },
  { id: 'checks', zh: '校验结果', en: 'Validation', icon: <ShieldCheck size={13} /> },
  { id: 'versions', zh: '版本差异', en: 'Version diff', icon: <History size={13} /> },
];

const CATEGORIES = ['vlan', 'interface', 'routing', 'ospf', 'bgp', 'acl', 'qos', 'snmp', 'ntp', 'aaa', 'security', 'system', 'other'];
type FilterSelectOption = string | { value: string; label: string };
const FilterSelect: React.FC<{ value: string; onChange: (v: string) => void; allLabel: string; options: FilterSelectOption[]; cls?: string }> = ({ value, onChange, allLabel, options, cls = filterSelectClass }) => (
  <select value={value} onChange={(e) => onChange(e.target.value)} className={cls}>
    <option value="all">{allLabel}</option>
    {options.map((o) => {
      const optValue = typeof o === 'string' ? o : o.value;
      const optLabel = typeof o === 'string' ? o : o.label;
      return <option key={optValue} value={optValue}>{optLabel}</option>;
    })}
  </select>
);
const renderVarOpts = (options?: Array<string | { value: string; label?: string }>) => (options || []).map((opt) => {
  const v = typeof opt === 'string' ? opt : opt.value;
  return <option key={v} value={v}>{typeof opt === 'string' ? opt : (opt.label || opt.value)}</option>;
});
const fieldClass = 'w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs text-slate-700 outline-none transition focus:border-cyan-400 focus:ring-2 focus:ring-cyan-100';
const filterSelectClass = 'min-w-0 rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-[10px] text-slate-600';

const biLabel = (map: Record<string, [string, string]>, key: string, zh: boolean) => map[key]?.[zh ? 0 : 1] || key;
const hasParameterValue = (value: unknown) => value !== undefined && value !== null && value !== '';

const isSensitiveVariable = (item: TemplateVariable) => {
  if (item.is_secret || item.type === 'password') return true;
  const normalized = item.name.toLowerCase().replace(/[.\-]+/g, '_');
  if (['public_key', 'key_id', 'key_name', 'key_type'].includes(normalized) || normalized.startsWith('public_key_')) return false;
  const tokens = new Set(normalized.split('_').filter(Boolean));
  return ['password', 'passwd', 'secret', 'community', 'token', 'credential', 'private', 'shared'].some((tok) => tokens.has(tok))
    || normalized === 'key' || normalized.endsWith('_key');
};

const stripSensitiveParameters = (params: Record<string, unknown>, vars: TemplateVariable[]) => {
  const sensitiveNames = new Set(vars.filter(isSensitiveVariable).map((item) => item.name));
  return Object.fromEntries(
    Object.entries(params).filter(([name]) => !sensitiveNames.has(name) && !isSensitiveVariable({ name, label: name, type: 'string', required: false })),
  );
};

const parseJson = <T,>(value: string | undefined, fallback: T): T => { if (!value) return fallback; try { return JSON.parse(value) as T; } catch { return fallback; } };

const formatModelPattern = (pattern: unknown) => {
  const raw = String(pattern || '').trim();
  if (!raw) return '';
  return raw.replace(/\\s[*?]?/g, ' ').replace(/\\([.*+?^${}()|[\]\\])/g, '$1') .replace(/\\d(?:\{\d+,?\d*\}|\+)/g, '数字').replace(/\(\?:/g, '').replace(/[()?$^]/g, '')
    .replace(/\|/g, ' / ').replace(/\s+/g, ' ').trim() || raw;
};

const formatLastUsed = (value: string | null | undefined, zh: boolean) => {
  if (!value) return zh ? '从未使用' : 'Never used';
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? (zh ? '时间格式错误' : 'Invalid time') : parsed.toLocaleString(zh ? 'zh-CN' : 'en-US');
};

const safeFileName = (value: string) => value.replace(/[^\w\u4e00-\u9fa5-]+/g, '_').slice(0, 80) || 'config';
const draftKey = (id: string) => `nexora.config-template-draft.${id}`;
const saveDraft = (id: string | undefined, data: { parameters: Record<string, unknown>; source: string }) => { if (id) try { localStorage.setItem(draftKey(id), JSON.stringify(data)); } catch { /* best effort */ } };
const clearDraft = (id: string | undefined) => { if (id) try { localStorage.removeItem(draftKey(id)); } catch { /* best effort */ } };
const readDraft = (id: string): { parameters?: Record<string, unknown>; source?: string } | null => { try { const r = localStorage.getItem(draftKey(id)); return r ? JSON.parse(r) : null; } catch { return null; } };

const downloadText = (content: string, filename: string, type = 'text/plain;charset=utf-8') => {
  const url = URL.createObjectURL(new Blob([content], { type }));
  const a = Object.assign(document.createElement('a'), { href: url, download: filename });
  document.body.appendChild(a); a.click(); a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
};
const copyText = async (content: string) => {
  if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(content); return; }
  const ta = Object.assign(document.createElement('textarea'), { value: content });
  ta.setAttribute('readonly', ''); ta.style.cssText = 'position:fixed;opacity:0';
  document.body.appendChild(ta); ta.focus(); ta.select();
  const ok = document.execCommand('copy'); ta.remove();
  if (!ok) throw new Error('Clipboard is unavailable');
};

interface TemplateLibraryCardProps {
  template: ConfigTemplate; selected: boolean; zh: boolean;
  onSelect: (id: string) => void; onFavorite: (t: ConfigTemplate) => void;
  onEdit: (t: ConfigTemplate) => void; onArchive: (t: ConfigTemplate) => void; onCopy: (t: ConfigTemplate) => void;
}

const TemplateLibraryCard = React.memo<TemplateLibraryCardProps>(({ template, selected, zh, onSelect, onFavorite, onEdit, onArchive, onCopy }) => {
  const brand = VENDOR_STYLE[template.vendor || 'Custom'] || VENDOR_STYLE.Custom, official = Boolean(template.is_official || template.source_type === 'official');
  const variableCount = parseJson<TemplateVariable[]>(template.variable_schema_json, []).length;
  return (
    <div className={`group relative rounded-xl border transition ${selected ? 'border-cyan-300 bg-cyan-50/50 shadow-sm ring-1 ring-cyan-100' : 'border-slate-200 bg-white hover:border-cyan-200'}`} style={{ contentVisibility: 'auto', containIntrinsicSize: '0 124px' }}>
      <button type="button" onClick={() => onSelect(template.id)} className="w-full p-3 pr-9 text-left">
        <div className="flex items-center gap-1.5">
          <span className={`rounded px-1.5 py-0.5 text-[9px] font-black ring-1 ${brand.chip}`}>{template.vendor || 'Custom'}</span>
          {template.platform_family && <span className="max-w-28 truncate rounded bg-slate-100 px-1.5 py-0.5 text-[9px] font-bold text-slate-500" title={template.platform_family}>{formatPlatformName(template.platform_family)}</span>}
          <span className={`rounded px-1.5 py-0.5 text-[9px] font-bold ${official ? 'bg-blue-50 text-blue-700' : 'bg-violet-50 text-violet-700'}`}>{official ? (zh ? '官方' : 'Official') : (zh ? '自定义' : 'Custom')}</span>
        </div>
        <p className="mt-2 truncate text-[13px] font-black text-slate-800">{template.name}</p>
        <p className="mt-1 line-clamp-2 min-h-8 text-[10px] leading-4 text-slate-500">{template.description || (zh ? '暂无模板说明' : 'No description')}</p>
        <div className="mt-2 flex flex-wrap items-center gap-1 text-[9px] text-slate-400"><span>{variableCount || '—'} {zh ? '变量' : 'vars'}</span><span>· v{template.current_version || '1.0'}</span><span>· {template.risk_level || 'low'}</span><span>· {formatLastUsed(template.lastUsed, zh)}</span></div>
      </button>
      <button type="button" onClick={() => void onFavorite(template)} className={`absolute right-2 top-2 rounded-lg p-1.5 transition ${template.is_favorite ? 'text-amber-500' : 'text-slate-300 opacity-0 hover:text-amber-500 group-hover:opacity-100'}`} title={zh ? '收藏模板' : 'Favorite'}><Star size={13} fill={template.is_favorite ? 'currentColor' : 'none'} /></button>
      {!official && <><ActionIconButton icon={Pencil} label={zh ? '编辑自定义模板' : 'Edit custom template'} onClick={() => onEdit(template)} className="absolute right-9 top-2 opacity-0 group-hover:opacity-100" /><ActionIconButton icon={Trash2} label={zh ? '归档模板' : 'Archive template'} variant="danger" onClick={() => void onArchive(template)} className="absolute bottom-2 right-2 opacity-0 group-hover:opacity-100" /></>}
      <ActionIconButton icon={Copy} label={zh ? '复制为自定义模板' : 'Copy as custom template'} variant="accent" onClick={() => void onCopy(template)} className="absolute bottom-2 right-9 opacity-0 group-hover:opacity-100" />
    </div>
  );
});
TemplateLibraryCard.displayName = 'TemplateLibraryCard';

const PlatformSettingsTab: React.FC<PlatformSettingsTabProps> = ({t, language, configTemplates, selectedTemplateId, onSelectTemplateIdChange, getPlatformLabel, showToast,}) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const [mobilePane, setMobilePane] = useState<'library' | 'params' | 'preview'>('library');
  const L = useCallback((a: string, b: string) => (zh ? a : b), [zh]);
  const toastErr = useCallback((error: unknown, fallbackZh: string, fallbackEn: string) => {
    showToast(error instanceof Error ? error.message : L(fallbackZh, fallbackEn), 'error');
  }, [L, showToast]);
  const navigate = useNavigate();
  const importRef = useRef<HTMLInputElement>(null);
  const previewScrollRef = useRef<HTMLDivElement>(null);
  const [templates, setTemplates] = useState<ConfigTemplate[]>(configTemplates);
  const [templatesTotal, setTemplatesTotal] = useState<number>(configTemplates.length);
  const [detail, setDetail] = useState<TemplateDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [keyword, setKeyword] = useState('');
  const [vendorFilter, setVendorFilter] = useState('all');
  const [platformFilter, setPlatformFilter] = useState('all');
  const [categoryFilter, setCategoryFilter] = useState('all');
  const [sourceFilter, setSourceFilter] = useState('all');
  const [statusFilter, setStatusFilter] = useState('all');
  const [sortBy, setSortBy] = useState<'name' | 'updated' | 'usage' | 'quality'>('updated');
  const [advancedFiltersOpen, setAdvancedFiltersOpen] = useState(false);
  const [leftCollapsed, setLeftCollapsed] = useState(false);
  const [leftWidth, setLeftWidth] = useState(326);
  const [parameterWidth, setParameterWidth] = useState(400);
  const [previewTab, setPreviewTab] = useState<PreviewTab>('preview');
  const [parameters, setParameters] = useState<Record<string, unknown>>({});
  const [parameterSources, setParameterSources] = useState<Record<string, string>>({});
  const [groupCollapsed, setGroupCollapsed] = useState<Record<string, boolean>>({});
  const [renderState, setRenderState] = useState<RenderState>('idle');
  const [renderResult, setRenderResult] = useState<RenderResult | null>(null);
  const [lastSuccessfulResult, setLastSuccessfulResult] = useState<RenderResult | null>(null);
  const [sourceContent, setSourceContent] = useState('');
  const [sourceDirty, setSourceDirty] = useState(false);
  const [wrapPreview, setWrapPreview] = useState(false);
  const [fullscreen, setFullscreen] = useState(false);
  const [previewSearch, setPreviewSearch] = useState('');
  const [profiles, setProfiles] = useState<ParameterProfile[]>([]);
  const [selectedProfileId, setSelectedProfileId] = useState('');
  const [profileName, setProfileName] = useState('');
  const [savingProfile, setSavingProfile] = useState(false);
  const [profileExpanded, setProfileExpanded] = useState(false);
  const [sourceSaving, setSourceSaving] = useState(false);
  const [taskCreating, setTaskCreating] = useState(false);
  const [versionFrom, setVersionFrom] = useState('');
  const [versionTo, setVersionTo] = useState('');
  const [versionDiff, setVersionDiff] = useState<string[]>([]);
  const [versionDiffLoading, setVersionDiffLoading] = useState(false);
  const [showCreate, setShowCreate] = useState(false);
  useEscapeClose(showCreate, () => setShowCreate(false));
  const [editingTemplateId, setEditingTemplateId] = useState<string | null>(null);
  const [createForm, setCreateForm] = useState<TemplateEditorForm>(EMPTY_FORM);
  const [creatingTemplate, setCreatingTemplate] = useState(false);
  const [reviewAcknowledged, setReviewAcknowledged] = useState(false);
  const [revealedSecrets, setRevealedSecrets] = useState<Record<string, boolean>>({});
  const parameterDrafts = useRef<Record<string, Record<string, unknown>>>({});
  const previousTemplateIdRef = useRef(selectedTemplateId);
  const activeTemplateIdRef = useRef(selectedTemplateId);
  const loadRequestRef = useRef(0);
  const loadingTemplateIdRef = useRef('');
  const templateLoadAbortRef = useRef<AbortController | null>(null);
  const renderAbortRef = useRef<AbortController | null>(null);
  const renderSeqRef = useRef(0);
  const templateCacheRef = useRef<Map<string, { detail: TemplateDetail; profiles: ParameterProfile[] }>>(new Map());
  const detailRef = useRef<TemplateDetail | null>(null);
  const sourceContentRef = useRef('');
  detailRef.current = detail;
  sourceContentRef.current = sourceContent;
  useEffect(() => { setTemplates(configTemplates); setTemplatesTotal((cur) => Math.max(cur, configTemplates.length)); }, [configTemplates]);
  const refreshTemplates = useCallback(async () => {
    try {
      const pageSize = 200;
      const first = await apiRequest<{ items: ConfigTemplate[]; total?: number }>(`/api/config-templates?page=1&page_size=${pageSize}&sort=updated`);
      const allItems = [...(first.items || [])];
      const total = typeof first.total === 'number' ? first.total : allItems.length;
      let page = 2;
      while (allItems.length < total && page <= 10) {
        const next = await apiRequest<{ items: ConfigTemplate[]; total?: number }>(`/api/config-templates?page=${page}&page_size=${pageSize}&sort=updated`);
        const batch = next.items || [];
        if (!batch.length) break;
        allItems.push(...batch);
        page += 1;
      }
      setTemplates(allItems);
      setTemplatesTotal(Math.max(total, allItems.length));
      return allItems;
    } catch { return templates; }
  }, [templates]);
  const applyLoadedTemplate = useCallback((templateId: string, templateDetail: TemplateDetail, templateProfiles: ParameterProfile[]) => {
    if (activeTemplateIdRef.current !== templateId) return;
    const isOfficial = Boolean(templateDetail.is_official || templateDetail.source_type === 'official');
    const storedDraft = readDraft(templateId);
    const draft = parameterDrafts.current[templateId] || storedDraft?.parameters;
    const versions = templateDetail.versions || [];
    renderAbortRef.current?.abort();
    renderAbortRef.current = null;
    renderSeqRef.current += 1;
    startTransition(() => {
      setDetail(templateDetail);
      setProfiles(templateProfiles);
      const restoredSource = !isOfficial && storedDraft?.source ? storedDraft.source : '';
      setSourceContent(restoredSource || templateDetail.version?.source || templateDetail.content || '');
      setSourceDirty(Boolean(restoredSource));
      setParameters(draft || {});
      setParameterSources(draft ? Object.fromEntries(Object.keys(draft).map((name) => [name, 'user'])) : {});
      setSelectedProfileId(''); setProfileName('');
      setRenderResult(null); setLastSuccessfulResult(null); setRenderState('idle');
      setPreviewTab('preview'); setPreviewSearch(''); setGroupCollapsed({});
      setReviewAcknowledged(false); setRevealedSecrets({}); setProfileExpanded(false);
      setVersionTo(templateDetail.current_version || versions[0]?.version || '1.0');
      setVersionFrom(versions[1]?.version || versions[0]?.version || '1.0');
    });
  }, []);
  const loadTemplate = useCallback(async (templateId: string, force = false) => {
    if (!templateId || templateId.startsWith('draft-') || loadingTemplateIdRef.current === templateId) return;
    const cached = force ? undefined : templateCacheRef.current.get(templateId);
    if (cached) {
      templateLoadAbortRef.current?.abort();
      templateLoadAbortRef.current = null;
      loadingTemplateIdRef.current = '';
      loadRequestRef.current += 1;
      applyLoadedTemplate(templateId, cached.detail, cached.profiles);
      setDetailLoading(false);
      return;
    }
    templateLoadAbortRef.current?.abort();
    const ac = new AbortController();
    templateLoadAbortRef.current = ac;
    loadingTemplateIdRef.current = templateId;
    const reqId = ++loadRequestRef.current;
    setDetailLoading(true);
    const enc = encodeURIComponent(templateId);
    const profilesPromise = apiRequest<ParameterProfile[]>(`/api/config-templates/${enc}/parameter-profiles`, { signal: ac.signal }).catch(() => [] as ParameterProfile[]);
    try {
      const templateDetail = await apiRequest<TemplateDetail>(`/api/config-templates/${enc}`, { signal: ac.signal });
      if (reqId !== loadRequestRef.current || activeTemplateIdRef.current !== templateId) return;
      templateCacheRef.current.set(templateId, { detail: templateDetail, profiles: [] });
      applyLoadedTemplate(templateId, templateDetail, []);
      void profilesPromise.then((list) => {
        templateCacheRef.current.set(templateId, { detail: templateDetail, profiles: list || [] });
        if (activeTemplateIdRef.current === templateId) setProfiles(list || []);
      });
    } catch (error) {
      if (reqId !== loadRequestRef.current || activeTemplateIdRef.current !== templateId) return;
      if (error && typeof error === 'object' && 'name' in error && error.name === 'AbortError') return;
      toastErr(error, '模板详情加载失败', 'Failed to load template details');
    } finally {
      if (reqId === loadRequestRef.current) {
        if (templateLoadAbortRef.current === ac) templateLoadAbortRef.current = null;
        loadingTemplateIdRef.current = '';
        setDetailLoading(false);
      }
    }
  }, [applyLoadedTemplate, toastErr]);
  useEffect(() => () => { templateLoadAbortRef.current?.abort(); renderAbortRef.current?.abort(); }, []);
  useEffect(() => {
    activeTemplateIdRef.current = selectedTemplateId;
    if (previousTemplateIdRef.current && previousTemplateIdRef.current !== selectedTemplateId) {
      setReviewAcknowledged(false); setRevealedSecrets({}); setProfileExpanded(false);
    }
    previousTemplateIdRef.current = selectedTemplateId;
  }, [selectedTemplateId]);
  useEffect(() => {
    if (!selectedTemplateId) {
      if (templates.length > 0) onSelectTemplateIdChange(templates[0].id);
      return;
    }
    if (detail?.id !== selectedTemplateId) void loadTemplate(selectedTemplateId);
  }, [detail?.id, loadTemplate, onSelectTemplateIdChange, selectedTemplateId, templates]);
  const schema = detail?.variable_schema || detail?.version?.variable_schema || [];
  const effectiveParameterValue = useCallback((item: TemplateVariable) => {
    if (hasParameterValue(parameters[item.name])) return parameters[item.name];
    return hasParameterValue(item.default_value) ? item.default_value : '';
  }, [parameters]);
  const groupedSchema = useMemo(() => {
    const groups = new Map<string, TemplateVariable[]>();
    schema.slice().sort((a, b) => (a.sort_order || 0) - (b.sort_order || 0)).forEach((item) => {
      const g = item.group_name || L('基础参数', 'Basic');
      groups.set(g, [...(groups.get(g) || []), item]);
    });
    return Array.from(groups.entries());
  }, [L, schema]);
  const requiredVariables = useMemo(() => schema.filter((i) => i.required), [schema]);
  const completedRequired = useMemo(() => requiredVariables.filter((i) => hasParameterValue(effectiveParameterValue(i))).length, [effectiveParameterValue, requiredVariables]);
  const filledParameterCount = useMemo(() => schema.filter((i) => hasParameterValue(effectiveParameterValue(i))).length, [effectiveParameterValue, schema]);
  const availableDefaultCount = useMemo(() => schema.filter((i) => !hasParameterValue(parameters[i.name]) && hasParameterValue(i.default_value)).length, [parameters, schema]);
  const fieldErrors = useMemo(() => {
    const map = new Map<string, string>();
    renderResult?.errors.forEach((issue) => { if (issue.field) map.set(issue.field, issue.message); });
    return map;
  }, [renderResult]);
  useEffect(() => {
    const groupsWithErrors = new Set<string>();
    schema.forEach((item) => { if (fieldErrors.has(item.name)) groupsWithErrors.add(item.group_name || L('基础参数', 'Basic')); });
    if (groupsWithErrors.size > 0) {
      setGroupCollapsed((cur) => { const next = { ...cur }; groupsWithErrors.forEach((g) => { next[g] = false; }); return next; });
    }
  }, [L, fieldErrors, schema]);
  const runRender = useCallback(async (showFeedback = false) => {
    if (!detail?.id || detail.id !== activeTemplateIdRef.current) return;
    const templateId = detail.id;
    renderAbortRef.current?.abort();
    const controller = new AbortController();
    renderAbortRef.current = controller;
    const seq = ++renderSeqRef.current;
    setRenderState('rendering');
    try {
      const result = await apiRequest<RenderResult>(`/api/config-templates/${encodeURIComponent(templateId)}/render`, {
        method: 'POST',
        signal: controller.signal,
        body: JSON.stringify({
          version: detail.current_version || detail.version?.version || '',
          parameters, parameter_profile_id: selectedProfileId,
          options: { strict: true, trim_blank_lines: true, include_source_map: true },
        }),
      });
      if (seq !== renderSeqRef.current || activeTemplateIdRef.current !== templateId) return;
      setRenderResult(result);
      if (result.success) {
        setLastSuccessfulResult(result);
        setRenderState(result.warnings.length > 0 ? 'warning' : 'success');
        if (showFeedback) showToast(L('模板渲染成功', 'Template rendered'), 'success');
      } else {
        setRenderState('error');
        if (showFeedback) showToast(L('参数或模板校验未通过', 'Validation failed'), 'warning');
      }
    } catch (error) {
      if (seq !== renderSeqRef.current || activeTemplateIdRef.current !== templateId) return;
      if (error && typeof error === 'object' && 'name' in error && error.name === 'AbortError') return;
      const errMessage = error instanceof Error ? error.message : L('渲染失败', 'Render failed');
      setRenderResult({
        success: false,
        render_status: 'error',
        rendered_output: '',
        line_count: 0,
        command_count: 0,
        used_variables: [],
        defaulted_variables: [],
        warnings: [],
        errors: [{ code: 'render_failed', message: errMessage }],
        risk_level: 'none',
        risk_items: [],
        source_map: [],
      });
      setRenderState('error');
      if (showFeedback) toastErr(error, '渲染失败', 'Render failed');
    } finally {
      if (renderAbortRef.current === controller) renderAbortRef.current = null;
    }
  }, [L, detail, parameters, selectedProfileId, showToast, toastErr]);
  useEffect(() => {
    if (!detail?.id) return undefined;
    const timer = window.setTimeout(() => void runRender(false), 400);
    return () => window.clearTimeout(timer);
  }, [detail?.id, parameters, runRender]);
  useEffect(() => { setReviewAcknowledged(false); }, [detail?.current_version, detail?.id, parameters]);
  const filteredTemplates = useMemo(() => {
    const normalized = keyword.trim().toLowerCase();
    return templates.filter((tpl) => {
      if (normalized) {
        const hay = [tpl.id, tpl.code, tpl.name, tpl.description, tpl.vendor, tpl.platform_family, formatPlatformName(tpl.platform_family || '', getPlatformLabel), tpl.category, tpl.content, ...parseJson<string[]>(tpl.tags_json, [])].join(' ').toLowerCase();
        if (!hay.includes(normalized)) return false;
      }
      if (vendorFilter !== 'all' && (tpl.vendor || 'Custom') !== vendorFilter) return false;
      if (platformFilter !== 'all' && (tpl.platform_family || '') !== platformFilter) return false;
      if (categoryFilter !== 'all' && (tpl.category || '') !== categoryFilter) return false;
      if (sourceFilter !== 'all' && (tpl.source_type || 'custom') !== sourceFilter) return false;
      if (statusFilter !== 'all' && (tpl.status || 'draft') !== statusFilter) return false;
      return true;
    }).sort((a, b) => sortBy === 'name' ? a.name.localeCompare(b.name, zh ? 'zh-CN' : 'en')
      : sortBy === 'usage' ? (b.use_count || 0) - (a.use_count || 0)
      : sortBy === 'quality' ? (b.quality_score || 0) - (a.quality_score || 0)
      : String(b.updated_at || '').localeCompare(String(a.updated_at || '')));
  }, [categoryFilter, keyword, platformFilter, sortBy, sourceFilter, statusFilter, templates, vendorFilter, zh]);
  const distinct = useCallback((key: keyof ConfigTemplate) => Array.from(new Set(templates.map((i) => String(i[key] || '')).filter(Boolean))).sort(), [templates]);
  const vendorOptions = useMemo(() => Array.from(new Set([...CONFIG_VENDOR_OPTIONS, ...templates.map((i) => String(i.vendor || '')).filter(Boolean)])).sort(), [templates]);
  const platformOptions = useMemo(() => {
    const codes = Array.from(new Set(
      templates
        .filter((i) => vendorFilter === 'all' || String(i.vendor || '') === vendorFilter)
        .map((i) => String(i.platform_family || '').trim())
        .filter(Boolean),
    ));
    return codes
      .map((value) => ({ value, label: formatPlatformName(value, getPlatformLabel) }))
      .sort((a, b) => a.label.localeCompare(b.label, 'en'));
  }, [getPlatformLabel, templates, vendorFilter]);
  useEffect(() => { if (platformFilter !== 'all' && !platformOptions.some((o) => o.value === platformFilter)) setPlatformFilter('all'); }, [platformFilter, platformOptions]);
  const activeFilterCount = [vendorFilter, platformFilter, categoryFilter, sourceFilter, statusFilter].filter((v) => v !== 'all').length;
  const clearFilters = useCallback(() => {
    setVendorFilter('all'); setPlatformFilter('all'); setCategoryFilter('all');
    setSourceFilter('all'); setStatusFilter('all'); setSortBy('updated');
  }, []);
  const selectTemplate = useCallback((id: string) => {
    if (id === activeTemplateIdRef.current) return;
    activeTemplateIdRef.current = id;
    onSelectTemplateIdChange(id);
  }, [onSelectTemplateIdChange]);
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement || event.target instanceof HTMLSelectElement) return;
      if (!['ArrowUp', 'ArrowDown'].includes(event.key) || filteredTemplates.length === 0) return;
      event.preventDefault();
      const cur = filteredTemplates.findIndex((i) => i.id === selectedTemplateId);
      const next = event.key === 'ArrowDown' ? Math.min(filteredTemplates.length - 1, cur + 1) : Math.max(0, cur <= 0 ? 0 : cur - 1);
      selectTemplate(filteredTemplates[next].id);
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [filteredTemplates, selectTemplate, selectedTemplateId]);
  const isOfficialDetail = Boolean(detail && (detail.is_official || detail.source_type === 'official'));
  const updateParameter = useCallback((name: string, value: unknown, source = 'user') => {
    setParameters((cur) => {
      const next = { ...cur, [name]: value };
      if (detail?.id) {
        parameterDrafts.current[detail.id] = next;
        saveDraft(detail.id, {
          parameters: stripSensitiveParameters(next, schema),
          source: isOfficialDetail ? '' : sourceContent,
        });
      }
      return next;
    });
    setParameterSources((cur) => ({ ...cur, [name]: source }));
  }, [detail?.id, isOfficialDetail, schema, sourceContent]);
  const loadExamples = useCallback(() => {
    if (!detail) return;
    const next: Record<string, unknown> = { ...detail.example_values };
    schema.forEach((item) => { if (next[item.name] === undefined && item.example_value !== undefined && item.example_value !== null) next[item.name] = item.example_value; });
    setParameters(next);
    setParameterSources(Object.fromEntries(Object.keys(next).map((n) => [n, 'example'])));
    if (detail.id) parameterDrafts.current[detail.id] = next;
  }, [detail, schema]);
  const applyTemplateDefaults = useCallback(() => {
    if (!detail) return;
    const defaults = Object.fromEntries(schema.filter((i) => hasParameterValue(i.default_value)).map((i) => [i.name, i.default_value]));
    const next = { ...defaults, ...parameters };
    setParameters(next);
    setParameterSources((cur) => ({ ...Object.fromEntries(Object.keys(defaults).map((n) => [n, 'template_default'])), ...cur }));
    if (detail.id) parameterDrafts.current[detail.id] = next;
    const count = Object.keys(defaults).length;
    showToast(L(`已应用 ${count} 个模板默认值`, `Applied ${count} template defaults`), 'success');
  }, [L, detail, parameters, schema, showToast]);
  const resetParameters = useCallback(() => {
    setParameters({}); setParameterSources({}); setSelectedProfileId('');
    if (detail?.id) { parameterDrafts.current[detail.id] = {}; clearDraft(detail.id); }
  }, [detail?.id]);
  const loadProfile = useCallback((profileId: string) => {
    setSelectedProfileId(profileId);
    const profile = profiles.find((i) => i.id === profileId);
    if (!profile) return;
    const allowed = new Set(schema.map((i) => i.name));
    const vals = Object.fromEntries(Object.entries(profile.values || {}).filter(([k, v]) => allowed.has(k) && v !== '***'));
    setParameters(vals);
    setParameterSources(Object.fromEntries(Object.keys(vals).map((n) => [n, 'profile'])));
    if (detail?.id) parameterDrafts.current[detail.id] = vals;
    const missing = requiredVariables.filter((i) => !hasParameterValue(vals[i.name])).length;
    if (profile.template_version !== detail?.current_version || missing > 0) {
      showToast(L(`参数方案部分兼容，仍需补充 ${missing} 个必填参数`, `Profile is partially compatible; ${missing} required values remain`), 'warning');
    }
  }, [L, detail?.current_version, detail?.id, profiles, requiredVariables, schema, showToast]);
  const saveProfile = useCallback(async () => {
    if (!detail?.id || !profileName.trim()) return;
    setSavingProfile(true);
    try {
      const enc = encodeURIComponent(detail.id);
      await apiRequest(`/api/config-templates/${enc}/parameter-profiles`, {
        method: 'POST',
        body: JSON.stringify({ name: profileName.trim(), description: '', version: detail.current_version || '1.0', values: parameters, value_sources: parameterSources, scope: 'private', is_default: false }),
      });
      setProfiles(await apiRequest<ParameterProfile[]>(`/api/config-templates/${enc}/parameter-profiles`));
      setProfileName('');
      showToast(L('参数方案已保存', 'Parameter profile saved'), 'success');
    } catch (error) { toastErr(error, '参数方案保存失败', 'Failed to save profile'); }
    finally { setSavingProfile(false); }
  }, [L, detail, parameterSources, parameters, profileName, showToast, toastErr]);
  const deleteProfile = useCallback(async () => {
    if (!detail?.id || !selectedProfileId) return;
    try {
      await apiRequest(`/api/config-templates/${encodeURIComponent(detail.id)}/parameter-profiles/${encodeURIComponent(selectedProfileId)}`, { method: 'DELETE' });
      setProfiles((items) => items.filter((i) => i.id !== selectedProfileId));
      setSelectedProfileId('');
      showToast(L('参数方案已删除', 'Profile deleted'), 'success');
    } catch (error) { toastErr(error, '删除失败', 'Delete failed'); }
  }, [L, detail?.id, selectedProfileId, showToast, toastErr]);
  const toggleFavorite = useCallback(async (template: ConfigTemplate) => {
    const favorite = !(template as TemplateDetail).is_favorite;
    try {
      await apiRequest(`/api/config-templates/${encodeURIComponent(template.id)}/favorite?favorite=${favorite}`, { method: 'PUT' });
      setTemplates((items) => items.map((i) => i.id === template.id ? { ...i, is_favorite: favorite } as ConfigTemplate : i));
      setDetail((cur) => cur?.id === template.id ? { ...cur, is_favorite: favorite } : cur);
      const cached = templateCacheRef.current.get(template.id);
      if (cached) templateCacheRef.current.set(template.id, { ...cached, detail: { ...cached.detail, is_favorite: favorite } });
    } catch (error) { toastErr(error, '收藏操作失败', 'Favorite action failed'); }
  }, [toastErr]);
  const resetEditorForm = useCallback(() => setCreateForm({
    ...EMPTY_FORM,
    content: L('! 自定义配置模板\n! 使用 {{ description | default("example") }} 定义带默认值的参数\n', '! Custom configuration template\n! Use {{ description | default("example") }} for a parameter with a default\n'),
  }), [L]);
  const openTemplateEditor = useCallback((template?: ConfigTemplate | TemplateDetail) => {
    const sel = template as TemplateDetail | undefined;
    const varSchema = sel?.variable_schema || parseJson<TemplateVariable[]>(sel?.variable_schema_json, []);
    const examples = sel?.example_values || parseJson<Record<string, unknown>>(sel?.example_values_json, {});
    const source = sel?.id === detailRef.current?.id ? sourceContentRef.current : (sel?.version?.source || sel?.content || '');
    setEditingTemplateId(sel?.id || null);
    setCreateForm({
      name: sel?.name || '', vendor: sel?.vendor || 'Cisco', platform: sel?.platform_family || 'cisco_iosxe',
      category: sel?.category || 'interface', description: sel?.description || '', software_version: sel?.software_version || '',
      usage_notes: sel?.usage_notes || '', risk_notes: sel?.risk_notes || '',
      content: source || L('! 请在此输入配置命令\n', '! Enter configuration commands here\n'),
      rollback: sel?.rollback || sel?.version?.rollback_source || '',
      example_values: JSON.stringify(examples, null, 2), variable_schema: varSchema,
    });
    setShowCreate(true);
  }, [L]);
  const updateEditorVariable = useCallback((index: number, patch: Partial<TemplateVariable>) => {
    setCreateForm((cur) => ({ ...cur, variable_schema: cur.variable_schema.map((item, idx) => idx === index ? { ...item, ...patch } : item) }));
  }, []);
  const saveTemplateEditor = useCallback(async () => {
    if (!createForm.name.trim() || !createForm.content.trim()) return;
    let exampleValues: Record<string, unknown>;
    try {
      const parsed = JSON.parse(createForm.example_values || '{}');
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('Example values must be a JSON object');
      exampleValues = parsed as Record<string, unknown>;
    } catch (error) { toastErr(error, '示例值 JSON 格式错误', 'Example values must be valid JSON'); return; }
    setCreatingTemplate(true);
    try {
      const payload = {
        name: createForm.name.trim(), type: 'Jinja2', category: createForm.category, vendor: createForm.vendor,
        platform_family: createForm.platform, software_version: createForm.software_version,
        description: createForm.description, usage_notes: createForm.usage_notes, risk_notes: createForm.risk_notes,
        content: createForm.content, rollback: createForm.rollback,
        variable_schema: createForm.variable_schema, example_values: exampleValues,
      };
      const result = await apiRequest<{ id?: string; success: boolean }>(
        editingTemplateId ? `/api/config-templates/${encodeURIComponent(editingTemplateId)}` : '/api/config-templates',
        { method: editingTemplateId ? 'PUT' : 'POST', body: JSON.stringify(payload) },
      );
      const items = await refreshTemplates();
      const targetId = result.id || editingTemplateId || '';
      if (targetId) templateCacheRef.current.delete(targetId);
      setShowCreate(false); setEditingTemplateId(null);
      if (targetId && items.some((i) => i.id === targetId)) { selectTemplate(targetId); await loadTemplate(targetId, true); }
      showToast(editingTemplateId ? L('自定义模板已更新，字段和示例已同步', 'Custom template updated') : L('自定义模板已创建，字段和示例已生成', 'Custom template created'), 'success');
    } catch (error) { toastErr(error, '模板保存失败', 'Failed to save template'); }
    finally { setCreatingTemplate(false); }
  }, [L, createForm, editingTemplateId, loadTemplate, refreshTemplates, selectTemplate, showToast, toastErr]);
  const deleteTemplate = useCallback(async (template: ConfigTemplate) => {
    if (template.is_official || template.source_type === 'official') {
      showToast(L('内置模板不可删除，请先复制为自定义模板', 'Official templates are read-only; copy one first'), 'warning');
      return;
    }
    if (!window.confirm(L(`确定归档自定义模板“${template.name}”吗？归档后不会再出现在模板库中。`, `Archive custom template "${template.name}"? It will be hidden from the library.`))) return;
    try {
      await apiRequest(`/api/config-templates/${encodeURIComponent(template.id)}`, { method: 'DELETE' });
      templateCacheRef.current.delete(template.id);
      const items = await refreshTemplates();
      if (activeTemplateIdRef.current === template.id) { setDetail(null); if (items[0]) selectTemplate(items[0].id); }
      showToast(L('模板已归档', 'Template archived'), 'success');
    } catch (error) { toastErr(error, '模板删除失败', 'Failed to archive template'); }
  }, [L, refreshTemplates, selectTemplate, showToast, toastErr]);
  const copyTemplate = useCallback(async (template: ConfigTemplate) => {
    try {
      const result = await apiRequest<{ id: string }>(`/api/config-templates/${encodeURIComponent(template.id)}/copy`, { method: 'POST' });
      const items = await refreshTemplates();
      const copied = items.find((i) => i.id === result.id);
      if (copied) { selectTemplate(copied.id); await loadTemplate(copied.id); }
      showToast(L(`已复制“${template.name}”，现在可以编辑自定义副本`, `Copied “${template.name}” as an editable custom template`), 'success');
    } catch (error) { toastErr(error, '复制模板失败', 'Failed to copy template'); }
  }, [L, loadTemplate, refreshTemplates, selectTemplate, showToast, toastErr]);
  const saveSource = useCallback(async () => {
    if (!detail?.id || detail.is_official || detail.source_type === 'official' || !sourceContent.trim()) return;
    setSourceSaving(true);
    try {
      await apiRequest(`/api/config-templates/${encodeURIComponent(detail.id)}`, {
        method: 'PUT', body: JSON.stringify({ ...detail, content: sourceContent, lastUsed: detail.lastUsed }),
      });
      setSourceDirty(false); clearDraft(detail.id);
      await refreshTemplates();
      templateCacheRef.current.delete(detail.id);
      await loadTemplate(detail.id, true);
      showToast(L('模板源码已保存，审核状态已重置为草稿', 'Template saved and review status reset to draft'), 'success');
    } catch (error) { toastErr(error, '模板保存失败', 'Failed to save template'); }
    finally { setSourceSaving(false); }
  }, [L, detail, loadTemplate, refreshTemplates, showToast, sourceContent, toastErr]);
  const importTemplate = useCallback(async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    try {
      const raw = JSON.parse(await file.text());
      const result = await apiRequest<{ id: string }>('/api/config-templates/import', {
        method: 'POST',
        body: JSON.stringify({ template: raw.template || raw, version: raw.template?.version || raw.version || {}, expected_checksum: raw.checksum || '' }),
      });
      await refreshTemplates();
      selectTemplate(result.id);
      showToast(L('模板导入成功并已按自定义草稿处理', 'Template imported as a custom draft'), 'success');
    } catch (error) { toastErr(error, '模板导入失败', 'Failed to import template'); }
  }, [L, refreshTemplates, selectTemplate, showToast, toastErr]);
  const exportTemplate = useCallback(async () => {
    if (!detail?.id) return;
    try {
      const res = await fetch(`/api/config-templates/${encodeURIComponent(detail.id)}/export`, { headers: authHeaders() });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      downloadText(await res.text(), `${safeFileName(detail.name)}.template.json`, 'application/json;charset=utf-8');
    } catch (error) { toastErr(error, '模板导出失败', 'Failed to export template'); }
  }, [detail, toastErr]);
  const createTaskDraft = useCallback(async () => {
    if (!detail?.id || !lastSuccessfulResult?.success) return;
    setTaskCreating(true);
    try {
      const result = await apiRequest<{ redirect_path: string; message: string }>('/api/automation/tasks/from-template', {
        method: 'POST',
        body: JSON.stringify({
          template_id: detail.id, version: detail.current_version || '1.0', parameters,
          parameter_profile_id: selectedProfileId, options: { strict: true, trim_blank_lines: true, include_source_map: true }, device_ids: [],
        }),
      });
      showToast(result.message || L('任务草稿已创建', 'Task draft created'), 'success');
      navigate(result.redirect_path);
    } catch (error) { toastErr(error, '任务草稿创建失败', 'Failed to create task draft'); }
    finally { setTaskCreating(false); }
  }, [L, detail, lastSuccessfulResult?.success, navigate, parameters, selectedProfileId, showToast, toastErr]);
  const loadVersionDiff = useCallback(async () => {
    if (!detail?.id || !versionFrom || !versionTo) return;
    setVersionDiffLoading(true);
    try {
      const result = await apiRequest<{ diff: string[] }>(
        `/api/config-templates/${encodeURIComponent(detail.id)}/versions/diff?from_version=${encodeURIComponent(versionFrom)}&to_version=${encodeURIComponent(versionTo)}`,
      );
      setVersionDiff(result.diff || []);
    } catch (error) { toastErr(error, '版本差异加载失败', 'Failed to load version diff'); }
    finally { setVersionDiffLoading(false); }
  }, [detail?.id, toastErr, versionFrom, versionTo]);
  useEffect(() => { if (previewTab === 'versions' && versionFrom && versionTo) void loadVersionDiff(); }, [loadVersionDiff, previewTab, versionFrom, versionTo]);
  const startResize = useCallback((target: 'left' | 'parameters', event: React.MouseEvent) => {
    event.preventDefault();
    const startX = event.clientX;
    const initial = target === 'left' ? leftWidth : parameterWidth;
    const move = (e: MouseEvent) => {
      const next = initial + e.clientX - startX;
      if (target === 'left') setLeftWidth(Math.max(260, Math.min(430, next)));
      else setParameterWidth(Math.max(340, Math.min(520, next)));
    };
    const stop = () => { window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', stop); };
    window.addEventListener('mousemove', move);
    window.addEventListener('mouseup', stop);
  }, [leftWidth, parameterWidth]);
  const visibleRender = renderResult?.success ? renderResult : lastSuccessfulResult;
  const safePreviewOutput = useMemo(() => {
    let output = visibleRender?.rendered_output || '';
    schema.filter(isSensitiveVariable).map((i) => String(effectiveParameterValue(i) || '')).filter((v) => v.length >= 3)
      .sort((a, b) => b.length - a.length).forEach((v) => { output = output.split(v).join('••••••••'); });
    return output;
  }, [effectiveParameterValue, schema, visibleRender?.rendered_output]);
  const safeParameterValues = useMemo(() => {
    const sensitive = new Set(schema.filter(isSensitiveVariable).map((i) => i.name));
    return Object.fromEntries(Object.entries(parameters).map(([n, v]) => [n, sensitive.has(n) && hasParameterValue(v) ? '***' : v]));
  }, [parameters, schema]);
  const effectiveParameterSources = useMemo(() => ({ ...(renderResult?.parameter_validation?.sources || {}), ...parameterSources }), [parameterSources, renderResult?.parameter_validation?.sources]);
  const warningCount = renderResult?.warnings.length || 0;
  const errorCount = renderResult?.errors.length || 0;
  const highRisk = ['high', 'critical'].includes(visibleRender?.risk_level || 'none');
  const requiresReviewAcknowledgement = warningCount > 0 || highRisk;
  const canCreateTask = Boolean(renderResult?.success && !taskCreating && errorCount === 0 && (!requiresReviewAcknowledgement || reviewAcknowledged));
  const taskBlockedReason = !renderResult?.success ? L('请先完成参数并生成有效配置', 'Complete parameters and generate a valid configuration')
    : errorCount > 0 ? L(`仍有 ${errorCount} 个错误需要处理`, `${errorCount} errors still need attention`)
    : requiresReviewAcknowledgement && !reviewAcknowledged ? L('请先确认警告或高风险命令', 'Acknowledge warnings or high-risk commands first') : '';
  const sensitiveVarNames = useMemo(() => new Set(schema.filter(isSensitiveVariable).map((i) => i.name)), [schema]);
  const previewLines = useMemo(() => { const l = safePreviewOutput.split('\n').map((content, idx) => ({ content, number: idx + 1 })); const q = previewSearch.trim().toLowerCase(); return q ? l.filter((x) => x.content.toLowerCase().includes(q)) : l; }, [previewSearch, safePreviewOutput]);
  const renderPreviewContent = useCallback((line: string, lineNumber: number) => {
    const maps = visibleRender?.source_map.filter((i) => i.output_line === lineNumber && i.value) || [];
    if (maps.length === 0) return line;
    const values = maps.slice().sort((a, b) => b.value.length - a.value.length);
    const pattern = new RegExp(`(${values.map((i) => i.value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`, 'g');
    return line.split(pattern).map((part, idx) => {
      const src = values.find((i) => i.value === part);
      if (!src) return <React.Fragment key={`${lineNumber}-${idx}`}>{part}</React.Fragment>;
      const isSecret = sensitiveVarNames.has(src.variable) || isSensitiveVariable({ name: src.variable, label: src.variable, type: 'string', required: false });
      const tooltipVal = isSecret ? '••••••••' : src.value;
      return (
        <span key={`${lineNumber}-${idx}`} title={`${L('变量', 'Variable')}: ${src.variable}\n${L('来源', 'Source')}: ${SOURCE_LABELS[src.source]?.[0] || src.source}\n${L('当前值', 'Value')}: ${tooltipVal}`} className="rounded bg-cyan-400/20 px-0.5 text-cyan-200 underline decoration-cyan-500/40 decoration-dotted underline-offset-2">{isSecret ? '••••••••' : part}</span>
      );
    });
  }, [L, sensitiveVarNames, visibleRender?.source_map]);
  const renderVariableInput = (item: TemplateVariable) => {
    const value = effectiveParameterValue(item);
    const commonProps = {
      value: String(value),
      onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) => updateParameter(item.name, e.target.value),
      className: `${fieldClass} ${fieldErrors.has(item.name) ? 'border-rose-400 ring-2 ring-rose-100' : ''}`,
      placeholder: item.placeholder || (item.example_value !== undefined ? String(item.example_value) : ''),
    };
    if (isSensitiveVariable(item) || item.type === 'password') {
      return <PasswordInputField id={`template-secret-${item.name}`} value={commonProps.value} onChange={commonProps.onChange as React.ChangeEventHandler<HTMLInputElement>} placeholder={commonProps.placeholder} className={commonProps.className} autoComplete="new-password" visible={Boolean(revealedSecrets[item.name])} onVisibilityChange={(visible) => setRevealedSecrets((cur) => ({ ...cur, [item.name]: visible }))} showPasswordLabel={L('显示敏感值', 'Show secret')} hidePasswordLabel={L('隐藏敏感值', 'Hide secret')} />;
    }
    if (item.type === 'boolean') {
      const on = value === true || value === 'true';
      return <button type="button" onClick={() => updateParameter(item.name, !on)} className={`relative h-6 w-11 rounded-full transition ${on ? 'bg-cyan-600' : 'bg-slate-300'}`}><span className={`absolute top-1 h-4 w-4 rounded-full bg-white shadow transition ${on ? 'left-6' : 'left-1'}`} /></button>;
    }
    if (item.type === 'select') return <select {...commonProps}><option value="">{L('请选择', 'Select')}</option>{renderVarOpts(item.options)}</select>;
    if (item.type === 'multi_select') {
      const sel = Array.isArray(parameters[item.name]) ? parameters[item.name] as unknown[] : String(value).split(',').filter(Boolean);
      return <select multiple value={sel.map(String)} onChange={(e) => updateParameter(item.name, Array.from(e.target.selectedOptions).map((o) => o.value))} className={`${fieldClass} min-h-24`}>{renderVarOpts(item.options)}</select>;
    }
    if (item.type === 'text' && item.allow_multiline === false) return <input {...commonProps} type="text" autoComplete="off" />;
    if (['text', 'list', 'object', 'command_block'].includes(item.type)) return <textarea {...commonProps} rows={item.type === 'text' ? 3 : 2} />;
    return <input {...commonProps} type={['integer', 'vlan_id'].includes(item.type) ? 'number' : 'text'} min={item.type === 'vlan_id' ? 1 : undefined} max={item.type === 'vlan_id' ? 4094 : undefined} />;
  };
  const renderStatusText: Record<RenderState, [string, string]> = {
    rendering: ['参数已变化，正在实时渲染…', 'Rendering parameter changes…'], success: ['渲染成功', 'Rendered successfully'],
    warning: ['渲染成功，但存在警告', 'Rendered with warnings'], error: ['渲染失败，已保留上一次成功结果', 'Render failed; previous result retained'], idle: ['等待参数输入', 'Waiting for parameters'],
  };
  const patchForm = (patch: Partial<TemplateEditorForm>) => setCreateForm((cur) => ({ ...cur, ...patch }));
  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden bg-slate-50">
      <PageHero icon={FileCog} title={L('配置模板中心', 'Configuration Template Center')} actions={(
        <>
          <input ref={importRef} type="file" accept=".json" className="hidden" onChange={(e) => void importTemplate(e)} />
          <button type="button" onClick={() => importRef.current?.click()} className="inline-flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-bold text-slate-600 shadow-sm hover:border-cyan-300 hover:text-cyan-700"><Import size={14} /> {L('导入模板', 'Import')}</button>
          <button type="button" onClick={() => { resetEditorForm(); setEditingTemplateId(null); setShowCreate(true); }} className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-cyan-600 to-blue-600 px-4 py-2 text-xs font-black text-white shadow-lg shadow-cyan-200"><Plus size={14} /> {L('新建模板', 'New template')}</button>
        </>
      )} />
      {isMobile && (
        <div className="shrink-0 px-3 pt-2">
          <div role="tablist" aria-label={L('模板工作区视图', 'Template workspace view')} className="grid grid-cols-3 gap-1 rounded-xl border border-slate-200 bg-white p-1 shadow-sm">
            {([
              ['library', L('模板库', 'Library')],
              ['params', L('参数', 'Params')],
              ['preview', L('预览', 'Preview')],
            ] as const).map(([key, label]) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={mobilePane === key}
                onClick={() => setMobilePane(key)}
                className={`min-h-[40px] rounded-lg text-xs font-bold transition ${mobilePane === key ? 'bg-cyan-600 text-white shadow-sm' : 'text-slate-600 hover:bg-slate-50'}`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
      )}
      <div className="flex min-h-0 flex-1 overflow-hidden p-3 pt-2 sm:p-5 sm:pt-4">
        <aside className={`${isMobile && mobilePane !== 'library' ? 'hidden ' : ''}relative flex min-h-0 shrink-0 flex-col overflow-hidden ${isMobile ? 'w-full rounded-2xl' : 'rounded-l-2xl'} border border-slate-200 bg-white shadow-sm transition-all ${!isMobile && leftCollapsed ? 'w-12' : ''}`} style={isMobile || leftCollapsed ? undefined : { width: leftWidth }}>
          {!isMobile && leftCollapsed ? (
            <button type="button" onClick={() => setLeftCollapsed(false)} className="flex h-full flex-col items-center gap-3 py-4 text-slate-400 hover:text-cyan-700"><ChevronRight size={16} /><Layers size={16} /><span className="vertical-text text-[10px] font-bold">{L('模板库', 'Templates')}</span></button>
          ) : (
            <>
              <div className="shrink-0 border-b border-slate-100 p-3">
                <div className="flex items-center gap-2"><Layers size={14} className="text-cyan-600" /><h2 className="flex-1 text-xs font-black text-slate-800">{L('模板库', 'Template library')}</h2><span className="rounded-full bg-slate-100 px-2 py-0.5 text-[9px] font-bold text-slate-500">{filteredTemplates.length}</span><button type="button" onClick={() => setLeftCollapsed(true)} className="rounded-lg p-1 text-slate-400 hover:bg-slate-100"><ChevronLeft size={13} /></button></div>
                <div className="relative mt-3"><Search size={13} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" /><input value={keyword} onChange={(e) => setKeyword(e.target.value)} placeholder={L('名称、描述、厂商、平台、命令…', 'Name, vendor, platform, commands…')} className={`${fieldClass} pl-9`} /></div>
                <div className="mt-2 grid grid-cols-2 gap-1.5">
                  <FilterSelect value={vendorFilter} onChange={setVendorFilter} allLabel={L('全部厂商', 'All vendors')} options={vendorOptions} cls="min-w-0 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-2 text-[10px] font-semibold text-slate-600 outline-none focus:border-cyan-300" />
                  <FilterSelect value={platformFilter} onChange={setPlatformFilter} allLabel={L('全部平台', 'All platforms')} options={platformOptions} cls="min-w-0 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-2 text-[10px] font-semibold text-slate-600 outline-none focus:border-cyan-300" />
                </div>
                <div className="mt-2 flex items-center gap-2">
                  <button type="button" onClick={() => setAdvancedFiltersOpen((v) => !v)} className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[10px] font-bold ${advancedFiltersOpen || activeFilterCount > 0 ? 'border-cyan-200 bg-cyan-50 text-cyan-700' : 'border-slate-200 text-slate-500'}`}><Filter size={11} />{L('高级筛选', 'More filters')}{activeFilterCount > 0 && <span className="rounded-full bg-cyan-600 px-1.5 text-[8px] text-white">{activeFilterCount}</span>}</button>
                  {(activeFilterCount > 0 || sortBy !== 'updated') && <button type="button" onClick={clearFilters} className="text-[10px] font-bold text-slate-400 hover:text-rose-600">{L('清空', 'Clear')}</button>}
                  <span className="ml-auto text-[10px] text-slate-400">
                    {filteredTemplates.length}/{templates.length}
                    {templatesTotal > templates.length ? ` (${L('共', 'of')} ${templatesTotal})` : ''}
                  </span>
                </div>
                {advancedFiltersOpen && (
                  <div className="mt-2 grid grid-cols-2 gap-1.5 rounded-xl border border-slate-100 bg-slate-50/70 p-2">
                    <FilterSelect value={categoryFilter} onChange={setCategoryFilter} allLabel={L('全部场景', 'All scenarios')} options={distinct('category')} />
                    <FilterSelect value={sourceFilter} onChange={setSourceFilter} allLabel={L('全部来源', 'All sources')} options={['official', 'custom', 'team', 'mine']} />
                    <FilterSelect value={statusFilter} onChange={setStatusFilter} allLabel={L('全部状态', 'All statuses')} options={['published', 'draft', 'review', 'archived']} />
                    <select value={sortBy} onChange={(e) => setSortBy(e.target.value as typeof sortBy)} className={filterSelectClass}><option value="updated">{L('最近更新', 'Recently updated')}</option><option value="name">{L('名称', 'Name')}</option><option value="usage">{L('使用次数', 'Usage')}</option><option value="quality">{L('质量', 'Quality')}</option></select>
                  </div>
                )}
              </div>
              <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-2.5">
                {filteredTemplates.length === 0 ? <div className="py-12 text-center"><Filter size={24} className="mx-auto text-slate-200" /><p className="mt-2 text-[10px] text-slate-400">{L('没有匹配模板', 'No matching templates')}</p></div> : filteredTemplates.map((tpl) => <TemplateLibraryCard key={tpl.id} template={tpl} selected={tpl.id === selectedTemplateId} zh={zh} onSelect={(id) => { selectTemplate(id); if (isMobile) setMobilePane('params'); }} onFavorite={toggleFavorite} onEdit={openTemplateEditor} onArchive={deleteTemplate} onCopy={copyTemplate} />)}
              </div>
            </>
          )}
          {!isMobile && !leftCollapsed && <div onMouseDown={(e) => startResize('left', e)} className="absolute bottom-0 right-0 top-0 z-10 w-1 cursor-col-resize hover:bg-cyan-300" />}
        </aside>
        <section className={`${isMobile && mobilePane !== 'params' ? 'hidden ' : ''}relative flex min-h-0 shrink-0 flex-col overflow-hidden ${isMobile ? 'w-full rounded-2xl border' : 'border-y'} border-slate-200 bg-white`} style={isMobile ? undefined : { width: parameterWidth }}>
          <div className="shrink-0 border-b border-slate-100 p-3">
            <div className="flex items-start gap-3">
              <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br text-xs font-black text-white ${VENDOR_STYLE[detail?.vendor || 'Custom']?.gradient || VENDOR_STYLE.Custom.gradient}`}>{(detail?.vendor || 'NA').slice(0, 2).toUpperCase()}</span>
              <div className="min-w-0 flex-1">
                <h2 className="truncate text-sm font-black text-slate-800">{detail?.name || L('请选择模板', 'Select a template')}</h2>
                <p className="mt-0.5 text-[10px] text-slate-400">
                  v{detail?.current_version || '—'} · {L('必填', 'Req')} {completedRequired}/{requiredVariables.length} · {L('已填', 'Filled')} {filledParameterCount}/{schema.length}
                </p>
              </div>
              {detailLoading && <Loader2 size={14} className="animate-spin text-cyan-600" />}
            </div>
            {detail && (
              <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
                <button type="button" onClick={loadExamples} className="rounded-lg border border-slate-200 px-2 py-1 text-[10px] font-bold text-slate-600 hover:border-cyan-200 hover:text-cyan-700"><Sparkles size={11} className="mr-1 inline" />{L('加载示例', 'Example')}</button>
                {availableDefaultCount > 0 && <button type="button" onClick={applyTemplateDefaults} className="rounded-lg border border-emerald-200 bg-emerald-50 px-2 py-1 text-[10px] font-bold text-emerald-700 hover:bg-emerald-100"><Check size={11} className="mr-1 inline" />{L(`默认值 (${availableDefaultCount})`, `Defaults (${availableDefaultCount})`)}</button>}
                <button type="button" onClick={resetParameters} className="rounded-lg border border-slate-200 px-2 py-1 text-[10px] font-bold text-slate-600 hover:border-cyan-200 hover:text-cyan-700"><RefreshCw size={11} className="mr-1 inline" />{L('重置', 'Reset')}</button>
                {!isOfficialDetail ? (
                  <ActionButton type="button" icon={Pencil} variant="accent" onClick={() => openTemplateEditor(detail)}>{L('编辑', 'Edit')}</ActionButton>
                ) : (
                  <ActionButton type="button" icon={Copy} variant="accent" onClick={() => void copyTemplate(detail)}>{L('复制为自定义', 'Copy')}</ActionButton>
                )}
              </div>
            )}
          </div>
          {detail ? (
            <>
              <div className="shrink-0 border-b border-slate-100 bg-slate-50 p-3">
                <button type="button" onClick={() => setProfileExpanded((v) => !v)} className="flex w-full items-center gap-2 text-left"><ChevronDown size={12} className={`text-slate-400 transition ${profileExpanded ? '' : '-rotate-90'}`} /><span className="text-[10px] font-black text-slate-600">{L('参数方案', 'Parameter profile')}</span><span className="ml-auto max-w-48 truncate text-[10px] text-slate-400">{profiles.find((p) => p.id === selectedProfileId)?.name || L('可选：保存并复用一组参数', 'Optional: save and reuse values')}</span></button>
                {profileExpanded && (
                  <div className="mt-2 space-y-1.5">
                    <div className="flex gap-1.5"><select value={selectedProfileId} onChange={(e) => loadProfile(e.target.value)} className={`${fieldClass} min-w-0 flex-1`}><option value="">{L('未使用参数方案', 'No profile')}</option>{profiles.map((p) => <option key={p.id} value={p.id}>{p.name} · v{p.template_version}</option>)}</select><ActionIconButton icon={Trash2} label={L('删除参数方案', 'Delete profile')} variant="danger" disabled={!selectedProfileId} onClick={() => void deleteProfile()} /></div>
                    <div className="flex gap-1.5"><input value={profileName} onChange={(e) => setProfileName(e.target.value)} placeholder={L('输入方案名称后保存当前参数', 'Profile name')} className={`${fieldClass} min-w-0 flex-1`} /><button type="button" disabled={!profileName.trim() || savingProfile} onClick={() => void saveProfile()} className="inline-flex items-center gap-1 rounded-xl bg-cyan-600 px-3 text-[10px] font-bold text-white disabled:opacity-40">{savingProfile ? <Loader2 size={11} className="animate-spin" /> : <Save size={11} />} {L('保存', 'Save')}</button></div>
                    <p className="text-[9px] leading-4 text-slate-400">{L('敏感参数不会保存明文，加载方案后需要重新输入。', 'Secret values are never stored in plain text and must be re-entered.')}</p>
                  </div>
                )}
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto p-3">
                {(detail.compatibility || []).length > 0 && (
                  <div className="mb-3 rounded-xl border border-cyan-100 bg-cyan-50/50 px-3 py-2">
                    <div className="flex flex-wrap items-center gap-1.5 text-[9px] text-slate-600">
                      <Layers size={11} className="text-cyan-700" />
                      {(detail.compatibility || []).map((item, idx) => (
                        <React.Fragment key={`${String(item.platform || '')}-${idx}`}>
                          <span className="rounded bg-white px-1.5 py-0.5 font-bold text-cyan-700">{String(item.vendor || detail.vendor || '')}</span>
                          <code className="rounded bg-white px-1.5 py-0.5 text-slate-500">{String(item.platform || detail.platform_family || '')}</code>
                          {item.model_pattern && <span className="truncate rounded bg-white px-1.5 py-0.5">{formatModelPattern(item.model_pattern)}</span>}
                        </React.Fragment>
                      ))}
                    </div>
                  </div>
                )}
                {groupedSchema.length === 0 ? <div className="rounded-xl border border-dashed border-slate-200 p-6 text-center"><FileJson size={24} className="mx-auto text-slate-200" /><p className="mt-2 text-[10px] text-slate-400">{L('当前模板没有参数', 'This template has no parameters')}</p></div> : groupedSchema.map(([group, items]) => {
                  const collapsed = groupCollapsed[group], grpErrors = items.filter((i) => fieldErrors.has(i.name)).length;
                  return (
                    <div key={group} className="mb-3 overflow-hidden rounded-xl border border-slate-200">
                      <button type="button" onClick={() => setGroupCollapsed((cur) => ({ ...cur, [group]: !collapsed }))} className="flex w-full items-center gap-2 bg-slate-50 px-3 py-2 text-left"><ChevronDown size={12} className={`text-slate-400 transition ${collapsed ? '-rotate-90' : ''}`} /><span className="flex-1 text-[10px] font-black text-slate-700">{group}</span>{grpErrors > 0 && <span className="rounded-full bg-rose-100 px-1.5 py-0.5 text-[8px] font-bold text-rose-700">{grpErrors}</span>}<span className="text-[8px] text-slate-400">{items.length}</span></button>
                      {!collapsed && <div className="space-y-3 p-3">{items.map((item) => {
                        const source = effectiveParameterSources[item.name] || (hasParameterValue(item.default_value) ? 'template_default' : '');
                        return (
                          <label key={item.name} className="block">
                            <div className="mb-1.5 flex items-center gap-2"><span className="text-[11px] font-bold text-slate-700">{item.label || item.name}</span>{item.required ? <span className="text-[9px] font-black text-rose-500">*</span> : <span className="text-[8px] text-slate-400">{L('可选', 'optional')}</span>}<code className="ml-auto text-[9px] text-slate-400">{biLabel(PARAMETER_TYPE_LABELS, item.type, zh)}</code></div>
                            {renderVariableInput(item)}
                            <div className="mt-1 flex items-start gap-2"><p className={`flex-1 text-[10px] leading-4 ${fieldErrors.has(item.name) ? 'text-rose-600' : 'text-slate-400'}`}>{fieldErrors.get(item.name) || item.description || item.placeholder || ''}</p>{source && <span className="shrink-0 rounded bg-cyan-50 px-1.5 py-0.5 text-[9px] font-bold text-cyan-700">{biLabel(SOURCE_LABELS, source, zh)}</span>}</div>
                          </label>
                        );
                      })}</div>}
                    </div>
                  );
                })}
                {(detail.usage_notes || detail.risk_notes || detail.official_reference) && (
                  <div className="space-y-2 rounded-xl border border-blue-100 bg-blue-50/40 p-3">
                    <p className="flex items-center gap-1.5 text-[10px] font-black text-blue-800"><BookOpen size={12} /> {L('模板说明', 'Template guidance')}</p>
                    {detail.usage_notes && <p className="text-[9px] leading-4 text-slate-600">{detail.usage_notes}</p>}
                    {detail.risk_notes && <p className="text-[9px] leading-4 text-amber-700"><ShieldAlert size={10} className="mr-1 inline" />{detail.risk_notes}</p>}
                    {detail.official_reference && <a href={detail.official_reference} target="_blank" rel="noreferrer" className="block truncate text-[9px] font-bold text-blue-700 underline">{L('查看厂商官方参考', 'Official vendor reference')}</a>}
                  </div>
                )}
              </div>
            </>
          ) : <div className="flex flex-1 items-center justify-center p-6 text-center text-xs text-slate-400">{L('请从左侧选择一个配置模板', 'Select a template from the left')}</div>}
          {!isMobile && <div onMouseDown={(e) => startResize('parameters', e)} className="absolute bottom-0 right-0 top-0 z-10 w-1 cursor-col-resize hover:bg-cyan-300" />}
        </section>
        <section className={`${isMobile && mobilePane !== 'preview' ? 'hidden ' : ''}${fullscreen ? 'fixed inset-0 z-50 rounded-none shadow-2xl sm:inset-4 sm:rounded-2xl' : `${isMobile ? 'w-full rounded-2xl' : 'lg:min-w-[520px] rounded-r-2xl'} flex-1`} flex min-h-0 min-w-0 flex-col overflow-hidden border border-slate-200 bg-white shadow-sm`}>
          <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-slate-100 px-3 py-2">
            <div className="flex rounded-lg bg-slate-100 p-1">
              {PREVIEW_TABS.map((tab) => (
                <button type="button" key={tab.id} onClick={() => setPreviewTab(tab.id)} className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-[9px] font-bold transition ${previewTab === tab.id ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500 hover:text-slate-800'}`}>
                  {tab.icon}{zh ? tab.zh : tab.en}
                  {tab.id === 'checks' && renderResult && (renderResult.errors.length + renderResult.warnings.length > 0) && <span className="rounded-full bg-amber-100 px-1 text-[8px] text-amber-700">{renderResult.errors.length + renderResult.warnings.length}</span>}
                </button>
              ))}
            </div>
            <div className="ml-auto flex items-center gap-1.5">
              {previewTab === 'preview' && (
                <>
                  <div className="relative hidden xl:block">
                    <Search size={11} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400" />
                    <input type="search" value={previewSearch} onChange={(e) => setPreviewSearch(e.target.value)} placeholder={L('搜索命令', 'Search output')} className="w-32 rounded-lg border border-slate-200 py-1.5 pl-7 pr-2 text-[9px] outline-none focus:border-cyan-300" />
                  </div>
                  <button type="button" onClick={() => setWrapPreview((v) => !v)} className={`rounded-lg border p-1.5 ${wrapPreview ? 'border-cyan-200 bg-cyan-50 text-cyan-700' : 'border-slate-200 text-slate-500'}`} title={L('自动换行', 'Wrap')}><WrapText size={12} /></button>
                  <ActionIconButton icon={Copy} label={L('复制全部', 'Copy all')} disabled={!safePreviewOutput} onClick={() => { void copyText(safePreviewOutput).then(() => showToast(t('copied'), 'success')).catch(() => showToast(L('复制失败，请手动选择文本复制', 'Copy failed; select the text manually'), 'error')); }} />
                  <ActionIconButton icon={Download} label={L('下载 TXT 配置', 'Download TXT')} disabled={!safePreviewOutput} onClick={() => { downloadText(safePreviewOutput, `${safeFileName(detail?.name || 'config')}.txt`); showToast(L('已下载 TXT 配置', 'TXT configuration downloaded'), 'success'); }} />
                  <button type="button" disabled={!safePreviewOutput} onClick={() => { downloadText(safePreviewOutput, `${safeFileName(detail?.name || 'config')}.cfg`); showToast(L('已下载 CFG 配置', 'CFG configuration downloaded'), 'success'); }} className="rounded-lg border border-slate-200 px-2 py-1 text-[8px] font-bold text-slate-500 disabled:opacity-30" aria-label={L('下载 CFG 配置', 'Download CFG')}>CFG</button>
                </>
              )}
              <ActionIconButton icon={fullscreen ? Minimize2 : Maximize2} label={fullscreen ? L('退出全屏', 'Exit fullscreen') : L('全屏预览', 'Fullscreen preview')} onClick={() => setFullscreen((v) => !v)} />
            </div>
          </div>
          <div className={`flex shrink-0 items-center gap-3 border-b px-4 py-2 ${errorCount > 0 ? 'border-rose-100 bg-rose-50/60' : warningCount > 0 ? 'border-amber-100 bg-amber-50/60' : 'border-slate-100 bg-slate-50'}`}>
            {renderState === 'rendering' ? <Loader2 size={13} className="animate-spin text-cyan-600" /> : renderState === 'success' ? <CheckCircle2 size={13} className="text-emerald-600" /> : renderState === 'warning' ? <AlertTriangle size={13} className="text-amber-600" /> : renderState === 'error' ? <AlertCircle size={13} className="text-rose-600" /> : <Code2 size={13} className="text-slate-400" />}
            <button type="button" onClick={() => (errorCount > 0 || warningCount > 0) && setPreviewTab('checks')} className={`text-left text-[10px] font-bold ${errorCount > 0 ? 'text-rose-700' : warningCount > 0 ? 'text-amber-700' : 'text-slate-600'}`}>
              {renderStatusText[renderState][zh ? 0 : 1]}
              {(errorCount > 0 || warningCount > 0) && <span className="ml-1 font-normal underline decoration-dotted">{L('查看详情', 'View details')}</span>}
            </button>
            {visibleRender && <span className="text-[9px] text-slate-400">{visibleRender.line_count} {L('行', 'lines')} · {visibleRender.used_variables.length} {L('个参数', 'variables')} · {visibleRender.defaulted_variables.length} {L('个默认值', 'defaults')}</span>}
            <span className={`ml-auto rounded-full px-2 py-0.5 text-[8px] font-black uppercase ${visibleRender?.risk_level === 'critical' ? 'bg-rose-100 text-rose-700' : visibleRender?.risk_level === 'high' ? 'bg-orange-100 text-orange-700' : 'bg-emerald-100 text-emerald-700'}`}>
              {L('风险', 'Risk')} {biLabel(RISK_LABELS, visibleRender?.risk_level || 'none', zh)}
            </span>
          </div>
          <div className="min-h-0 flex-1 overflow-hidden">
            {previewTab === 'preview' && (
              <div ref={previewScrollRef} className="h-full overflow-auto bg-[#0b1220] py-3 font-mono text-[11px] leading-5 text-slate-300">
                {!detail ? <EmptyState icon={Layers} title={L('请从左侧选择一个配置模板', 'Select a template')} />
                  : !safePreviewOutput ? <EmptyState icon={WandSparkles} title={requiredVariables.length > completedRequired ? L(`请先完成 ${requiredVariables.length - completedRequired} 个必填参数`, `Complete ${requiredVariables.length - completedRequired} required parameters`) : L('模板尚未生成命令，请检查条件表达式', 'No commands generated')} />
                  : previewLines.map((line) => <div key={line.number} className="flex min-w-max px-3 hover:bg-white/[0.035]"><span className="w-12 shrink-0 select-none pr-3 text-right text-slate-600">{line.number}</span><code className={`${wrapPreview ? 'whitespace-pre-wrap break-all' : 'whitespace-pre'} min-w-0 flex-1 pr-4`}>{renderPreviewContent(line.content, line.number)}</code></div>)}
              </div>
            )}
            {previewTab === 'source' && (
              <div className="flex h-full min-h-0 flex-col">
                <div className={`flex shrink-0 items-center gap-2 border-b border-slate-100 px-3 py-2 text-[10px] ${isOfficialDetail ? 'bg-slate-50 text-slate-600' : 'bg-amber-50 text-amber-800'}`}>
                  <AlertTriangle size={11} className={isOfficialDetail ? 'text-slate-400' : ''} />
                  <span className="flex-1">
                    {isOfficialDetail
                      ? L('官方内置模板源码为只读，如需修改请先复制为自定义模板。', 'Official template source is read-only. Copy as a custom template to edit.')
                      : L('修改源码保存后将重新校验。', 'Saving source updates the custom template and re-validates.')}
                  </span>
                  <button type="button" onClick={() => void exportTemplate()} className="rounded-lg border border-slate-200 bg-white px-2 py-1 font-bold text-slate-700"><Upload size={10} className="mr-1 inline" />{L('导出', 'Export')}</button>
                  {!isOfficialDetail && (
                    <button type="button" disabled={!sourceDirty || sourceSaving} onClick={() => void saveSource()} className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-2 py-1 font-bold text-white disabled:opacity-30">{sourceSaving ? <Loader2 size={10} className="animate-spin" /> : <Save size={10} />}{L('保存源码', 'Save')}</button>
                  )}
                </div>
                <textarea
                  value={sourceContent}
                  readOnly={isOfficialDetail}
                  onChange={(e) => {
                    if (isOfficialDetail) return;
                    const v = e.target.value;
                    setSourceContent(v);
                    setSourceDirty(true);
                    saveDraft(detail?.id, { parameters: stripSensitiveParameters(parameters, schema), source: v });
                  }}
                  spellCheck={false}
                  className={`min-h-0 flex-1 resize-none bg-[#0b1220] p-5 font-mono text-xs leading-6 text-slate-300 outline-none ${isOfficialDetail ? 'cursor-default opacity-90' : ''}`}
                />
              </div>
            )}
            {previewTab === 'json' && <div className="h-full overflow-auto bg-[#0b1220] p-5"><pre className="whitespace-pre-wrap font-mono text-xs leading-6 text-cyan-100">{JSON.stringify({ template_id: detail?.id || null, template_version: detail?.current_version || null, parameter_profile_id: selectedProfileId || null, parameters: safeParameterValues, parameter_sources: effectiveParameterSources }, null, 2)}</pre></div>}
            {previewTab === 'checks' && (
              <div className="h-full space-y-3 overflow-y-auto bg-slate-50 p-4">
                <ValidationSection title={L('阻断错误', 'Blocking errors')} items={renderResult?.errors || []} tone="error" empty={L('没有阻断错误', 'No blocking errors')} />
                <ValidationSection title={L('警告与提示', 'Warnings and advisories')} items={renderResult?.warnings || []} tone="warning" empty={L('没有额外警告', 'No warnings')} />
                {visibleRender && visibleRender.risk_items.length > 0 && <ValidationSection title={L('高风险命令', 'Risky commands')} items={visibleRender.risk_items.map((i) => ({ ...i, message: `${L('第', 'Line')} ${i.line}: ${i.message} — ${i.command}` }))} tone="error" empty="" />}
              </div>
            )}
            {previewTab === 'versions' && (
              <div className="flex h-full min-h-0 flex-col">
                <div className="flex shrink-0 items-center gap-2 border-b border-slate-100 p-3">
                  <select value={versionFrom} onChange={(e) => setVersionFrom(e.target.value)} className={`${fieldClass} max-w-40`}>{(detail?.versions || []).map((v) => <option key={v.version} value={v.version}>A · v{v.version}</option>)}</select>
                  <ChevronRight size={14} className="text-slate-400" />
                  <select value={versionTo} onChange={(e) => setVersionTo(e.target.value)} className={`${fieldClass} max-w-40`}>{(detail?.versions || []).map((v) => <option key={v.version} value={v.version}>B · v{v.version}</option>)}</select>
                  <button type="button" onClick={() => void loadVersionDiff()} className="rounded-xl bg-slate-900 px-3 py-2 text-[9px] font-bold text-white">{L('刷新差异', 'Refresh diff')}</button>
                </div>
                <div className="min-h-0 flex-1 overflow-auto bg-[#0b1220] p-4 font-mono text-[10px] leading-5">
                  {versionDiffLoading ? <Loader2 size={20} className="mx-auto mt-16 animate-spin text-cyan-500" /> : !versionDiff.length ? <p className="mt-16 text-center text-slate-500">{L('两个版本没有源码差异，或当前只有一个版本。', 'No source differences, or only one version exists.')}</p> : versionDiff.map((line, idx) => <div key={`${idx}-${line}`} className={`whitespace-pre px-2 ${line.startsWith('+') && !line.startsWith('+++') ? 'bg-emerald-500/10 text-emerald-300' : line.startsWith('-') && !line.startsWith('---') ? 'bg-rose-500/10 text-rose-300' : line.startsWith('@@') ? 'text-cyan-400' : 'text-slate-400'}`}>{line}</div>)}
                </div>
              </div>
            )}
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-3 border-t border-slate-100 bg-white px-4 py-2.5">
            <div className="min-w-0 flex-1">
              {requiresReviewAcknowledgement ? (
                <label className="flex cursor-pointer items-center gap-2 text-[11px] text-slate-600">
                  <input type="checkbox" checked={reviewAcknowledged} onChange={(e) => setReviewAcknowledged(e.target.checked)} className="accent-cyan-600" />
                  <span>{L(`确认 ${warningCount > 0 ? `${warningCount} 条警告` : '高风险命令'}`, `Acknowledge ${warningCount > 0 ? `${warningCount} warning(s)` : 'high-risk commands'}`)}</span>
                </label>
              ) : !canCreateTask && taskBlockedReason ? (
                <p className="truncate text-[11px] text-amber-700">{taskBlockedReason}</p>
              ) : (
                <p className="truncate text-[11px] text-slate-500">{L('参数校验通过，可直接创建自动化任务', 'Ready to create an automation task')}</p>
              )}
            </div>
            <button type="button" disabled={!canCreateTask} title={taskBlockedReason || undefined} onClick={() => void createTaskDraft()} className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-cyan-600 to-blue-600 px-4 py-2 text-xs font-black text-white shadow-lg shadow-cyan-200 disabled:cursor-not-allowed disabled:opacity-40">{taskCreating ? <Loader2 size={14} className="animate-spin" /> : <ClipboardList size={14} />}{L('创建任务', 'Create task')}</button>
          </div>
        </section>
      </div>
      {showCreate && (
        <div className="fixed inset-0 z-[80] flex items-end justify-center bg-slate-950/35 p-0 backdrop-blur-sm sm:items-center sm:p-4">
          <div className="flex max-h-[92dvh] w-full max-w-full flex-col overflow-hidden rounded-t-2xl border border-white/40 bg-white shadow-2xl sm:max-w-5xl sm:rounded-2xl">
            <div className="flex shrink-0 items-center gap-3 border-b border-slate-100 p-4 sm:p-5">
              <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-cyan-50 text-cyan-700">{editingTemplateId ? <Pencil size={17} /> : <Plus size={18} />}</span>
              <div className="min-w-0 flex-1"><h3 className="text-sm font-black text-slate-800">{editingTemplateId ? L('编辑自定义模板', 'Edit custom template') : L('新建自定义模板', 'New custom template')}</h3><p className="text-[10px] text-slate-400">{L('保存后自动解析字段、生成示例上下文并执行 Jinja2 语法校验；内置模板不可直接修改。', 'Saving infers fields, builds the example context, and validates Jinja2 syntax; built-in templates stay read-only.')}</p></div>
              <button type="button" onClick={() => setShowCreate(false)} className="flex min-h-[40px] min-w-[40px] items-center justify-center rounded-lg p-2 text-slate-400 hover:bg-slate-100 sm:min-h-0 sm:min-w-0"><X size={15} /></button>
            </div>
            <div className="min-h-0 overflow-y-auto p-4 sm:p-5">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <EditorField label={`${L('模板名称', 'Name')} *`} span2><input value={createForm.name} onChange={(e) => patchForm({ name: e.target.value })} className={fieldClass} autoFocus /></EditorField>
                <EditorField label={L('厂商', 'Vendor')}><select value={createForm.vendor} onChange={(e) => patchForm({ vendor: e.target.value, platform: CONFIG_VENDOR_PLATFORM_OPTIONS[e.target.value]?.[0]?.value || 'custom' })} className={fieldClass}>{CONFIG_VENDOR_OPTIONS.map((v) => <option key={v}>{v}</option>)}</select></EditorField>
                <EditorField label={L('平台/系统', 'Platform')}><select value={createForm.platform} onChange={(e) => patchForm({ platform: e.target.value })} className={fieldClass}>{(CONFIG_VENDOR_PLATFORM_OPTIONS[createForm.vendor] || CONFIG_VENDOR_PLATFORM_OPTIONS.Custom).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select></EditorField>
                <EditorField label={L('配置场景', 'Scenario')}><select value={createForm.category} onChange={(e) => patchForm({ category: e.target.value })} className={fieldClass}>{CATEGORIES.map((v) => <option key={v}>{v}</option>)}</select></EditorField>
                <EditorField label={L('软件版本范围', 'Software version')}><input value={createForm.software_version} onChange={(e) => patchForm({ software_version: e.target.value })} placeholder="例如 V300R019 / 17.x" className={fieldClass} /></EditorField>
                <EditorField label={L('模板说明', 'Description')} span2><textarea value={createForm.description} onChange={(e) => patchForm({ description: e.target.value })} rows={2} className={fieldClass} /></EditorField>
                <EditorField label={L('使用说明', 'Usage notes')}><textarea value={createForm.usage_notes} onChange={(e) => patchForm({ usage_notes: e.target.value })} rows={3} className={fieldClass} placeholder="说明进入模式、前置条件和适用型号" /></EditorField>
                <EditorField label={L('风险说明', 'Risk notes')}><textarea value={createForm.risk_notes} onChange={(e) => patchForm({ risk_notes: e.target.value })} rows={3} className={fieldClass} placeholder="说明可能影响业务的命令和回滚要求" /></EditorField>
              </div>
              <div className="mt-4 grid gap-3 lg:grid-cols-2">
                <EditorField label={`${L('Jinja2 配置源', 'Jinja2 source')} *`}><textarea value={createForm.content} onChange={(e) => patchForm({ content: e.target.value })} rows={12} spellCheck={false} className="w-full resize-y rounded-xl border border-slate-200 bg-[#0b1220] px-3 py-2 font-mono text-[11px] leading-5 text-cyan-100 outline-none focus:border-cyan-400" /></EditorField>
                <EditorField label={L('回滚源（可选）', 'Rollback source (optional)')}><textarea value={createForm.rollback} onChange={(e) => patchForm({ rollback: e.target.value })} rows={12} spellCheck={false} className="w-full resize-y rounded-xl border border-slate-200 bg-[#0b1220] px-3 py-2 font-mono text-[11px] leading-5 text-rose-100 outline-none focus:border-cyan-400" /></EditorField>
              </div>
              <div className="mt-3 rounded-xl border border-cyan-100 bg-cyan-50 p-3 text-[10px] leading-5 text-cyan-800">
                <p className="font-black">{L('格式要求', 'Format rules')}</p>
                <p>{L('参数使用小写蛇形命名，例如 ', 'Use lower snake_case parameter names, for example ')}<code className="rounded bg-white px-1">{'{{ vlan_id | default(100) }}'}</code>{L('。字段会从源代码自动识别；示例值必须是 JSON 对象，供预览和校验使用。危险命令请填写回滚源。', '. Fields are inferred from source; example values must be a JSON object for preview and validation. Add rollback for risky commands.')}</p>
              </div>
              <div className="mt-4 grid gap-3 lg:grid-cols-[1fr_1.2fr]">
                <EditorField label={L('示例值 JSON', 'Example values JSON')}>
                  <textarea value={createForm.example_values} onChange={(e) => patchForm({ example_values: e.target.value })} rows={8} spellCheck={false} className="w-full rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 font-mono text-[11px] leading-5 text-slate-700 outline-none focus:border-cyan-400" placeholder={'{\n  "vlan_id": 100\n}'} />
                </EditorField>
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
                  <div className="flex items-center gap-2">
                    <span className="flex-1 text-[10px] font-black text-slate-600">{L('字段定义（可选）', 'Field definitions (optional)')}</span>
                    <button type="button" onClick={() => patchForm({ variable_schema: [...createForm.variable_schema, { name: `variable_${createForm.variable_schema.length + 1}`, label: '', type: 'string', required: false, description: '', example_value: '' }] })} className="inline-flex items-center gap-1 rounded-lg border border-cyan-200 bg-white px-2 py-1 text-[9px] font-bold text-cyan-700"><Plus size={11} />{L('添加字段', 'Add field')}</button>
                  </div>
                  <p className="mt-1 text-[9px] leading-4 text-slate-400">{L('只保留源代码实际使用的字段；标签、类型、必填和示例会覆盖自动推断。', 'Only source-used fields are kept; label, type, required, and example override inference.')}</p>
      <div className="mt-2 max-h-72 space-y-2 overflow-y-auto">
                    {!createForm.variable_schema.length ? <p className="rounded-lg border border-dashed border-slate-200 px-3 py-5 text-center text-[10px] text-slate-400">{L('保存时将根据 Jinja2 源码自动生成字段', 'Fields will be inferred from Jinja2 source when saved')}</p> : createForm.variable_schema.map((item, idx) => (
                      <div key={`${item.name}-${idx}`} className="grid grid-cols-2 gap-1.5 rounded-lg border border-slate-200 bg-white p-2 sm:grid-cols-12">
                        <input value={item.name} onChange={(e) => updateEditorVariable(idx, { name: e.target.value })} className="rounded-lg border border-slate-200 px-2 py-1.5 text-[10px] sm:col-span-3" placeholder="name" />
                        <input value={item.label || ''} onChange={(e) => updateEditorVariable(idx, { label: e.target.value })} className="rounded-lg border border-slate-200 px-2 py-1.5 text-[10px] sm:col-span-3" placeholder={L('显示名称', 'Label')} />
                        <select value={item.type || 'string'} onChange={(e) => updateEditorVariable(idx, { type: e.target.value })} className="rounded-lg border border-slate-200 px-2 py-1.5 text-[10px] sm:col-span-3"><option value="string">{L('文本', 'Text')}</option><option value="integer">{L('整数', 'Integer')}</option><option value="ipv4_address">IPv4</option><option value="ipv4_netmask">{L('子网掩码', 'Netmask')}</option><option value="vlan_id">VLAN ID</option><option value="interface">{L('接口', 'Interface')}</option><option value="password">{L('敏感值', 'Secret')}</option></select>
                        <div className="flex items-center gap-1 sm:col-span-3">
                          <label className="flex flex-1 items-center justify-center gap-1 rounded-lg border border-slate-200 px-1 py-1.5 text-[9px] text-slate-500"><input type="checkbox" checked={Boolean(item.required)} onChange={(e) => updateEditorVariable(idx, { required: e.target.checked })} />{L('必填', 'Req.')}</label>
                          <button type="button" onClick={() => patchForm({ variable_schema: createForm.variable_schema.filter((_, i) => i !== idx) })} className="flex min-h-[32px] min-w-[32px] items-center justify-center rounded-lg border border-rose-100 text-rose-500 hover:bg-rose-50"><Trash2 size={11} className="mx-auto" /></button>
                        </div>
                        <input value={item.example_value == null ? '' : String(item.example_value)} onChange={(e) => updateEditorVariable(idx, { example_value: e.target.value })} className="col-span-2 rounded-lg border border-slate-200 px-2 py-1.5 text-[10px] sm:col-span-4" placeholder={L('示例值', 'Example')} />
                        <input value={item.description || ''} onChange={(e) => updateEditorVariable(idx, { description: e.target.value })} className="col-span-2 rounded-lg border border-slate-200 px-2 py-1.5 text-[10px] sm:col-span-8" placeholder={L('字段说明和格式要求', 'Description and format requirements')} />
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            </div>
            <div className="flex shrink-0 flex-wrap justify-end gap-2 border-t border-slate-100 bg-white px-4 pt-4 pb-[calc(1rem+var(--safe-bottom))] sm:pb-4">
              <button type="button" onClick={() => setShowCreate(false)} className="min-h-[40px] rounded-xl border border-slate-200 px-4 py-2 text-xs font-bold text-slate-600 sm:min-h-0">{L('取消', 'Cancel')}</button>
              <button type="button" disabled={!createForm.name.trim() || !createForm.content.trim() || creatingTemplate} onClick={() => void saveTemplateEditor()} className="inline-flex min-h-[40px] items-center gap-2 rounded-xl bg-cyan-600 px-4 py-2 text-xs font-black text-white disabled:opacity-40 sm:min-h-0">{creatingTemplate ? <Loader2 size={13} className="animate-spin" /> : <Check size={13} />}{editingTemplateId ? L('保存模板', 'Save template') : L('创建草稿', 'Create draft')}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

const EditorField: React.FC<{ label: string; span2?: boolean; children: React.ReactNode }> = ({ label, span2, children }) => (
  <label className={`${span2 ? 'sm:col-span-2 ' : ''}space-y-1.5`}><span className="text-[10px] font-bold text-slate-500">{label}</span>{children}</label>
);
const EmptyState: React.FC<{ icon: React.ComponentType<{ size?: number }>; title: string }> = ({ icon: Icon, title }) => (
  <div className="flex h-full min-h-64 flex-col items-center justify-center text-center"><span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-white/5 text-slate-600"><Icon size={24} /></span><p className="mt-3 text-xs font-bold text-slate-500">{title}</p></div>
);
const ValidationSection: React.FC<{ title: string; items: RenderIssue[]; tone: 'error' | 'warning'; empty: string }> = ({ title, items, tone, empty }) => (
  <section className="overflow-hidden rounded-xl border border-slate-200 bg-white">
    <div className="flex items-center gap-2 border-b border-slate-100 px-4 py-3">
      {tone === 'error' ? <AlertCircle size={14} className="text-rose-600" /> : <AlertTriangle size={14} className="text-amber-600" />}
      <h3 className="flex-1 text-xs font-black text-slate-700">{title}</h3>
      <span className={`rounded-full px-2 py-0.5 text-[9px] font-bold ${tone === 'error' ? 'bg-rose-50 text-rose-700' : 'bg-amber-50 text-amber-700'}`}>{items.length}</span>
    </div>
    <div className="space-y-2 p-4">
      {!items.length ? <p className="flex items-center gap-2 text-[10px] text-emerald-700"><CheckCircle2 size={12} />{empty}</p> : items.map((item, idx) => <div key={`${item.code}-${idx}`} className={`rounded-lg px-3 py-2 text-[10px] leading-5 ${tone === 'error' ? 'bg-rose-50 text-rose-700' : 'bg-amber-50 text-amber-800'}`}>{item.line ? `L${item.line} · ` : ''}{item.message}</div>)}
    </div>
  </section>
);

export default PlatformSettingsTab;

