import { DataTable } from '../components/DataTable';
import React, { useEffect, useState, useCallback, useMemo, useRef } from 'react';
import { authHeaders as sharedAuthHeaders } from '../api/http';
import { createPortal } from 'react-dom';
import { AnimatePresence, motion } from 'motion/react';
import { Activity, Plus, X, Trash2, Pencil, Eye, Save, RotateCcw, Filter, ListFilter, Copy, Check, Database, FileCode, Terminal } from 'lucide-react';
import Pagination from '../components/Pagination';
import { ActionButton, ActionIconButton, ActionIconGroup } from '../components/ui/ActionIconButton';
import PageHero from '../components/PageHero';
import { fetchAllPaginatedItems } from '../utils/pagination';
import { alertPanelClass } from './alertManagementShared';
import { TableActionCell, TableActionHeader } from '../components/ui/TableActionColumn';
import { ColumnSettingsButton, ListSearchInput, ListToolbar } from '../components/ui/TableListControls';
import { FormDialogShell } from '../components/ui/FormLayout';
import { loadVisibleColumnKeys, saveVisibleColumnKeys, type ColumnPreferenceDefinition } from '../components/ui/columnPreferences';
import { buildInspectionItemsExportData, filterInspectionItems, getFriendlyInspectionVendor } from './inspectionItemsExport';
import { useEscapeClose } from '../hooks/useEscapeClose';
import { useIsMobile } from '../hooks/useIsMobile';
import { MobileCard, MobileCardField, MobileCardList } from '../components/ui/MobileCardList';

interface InspectionItem {
  id: string; name: string; name_zh: string; category: string; check_key: string; description: string;
  method: string; command: string; vendor: string; oid: string; created_at: string; updated_at: string;
  script_id?: string | null; warning_threshold?: number | null; critical_threshold?: number | null;
  threshold_direction?: string; unit?: string | null; parse_type?: string; expected_value?: string | null;
  textfsm_template?: string; parse_field?: string; parse_filter?: string; fallback_regex?: string; enabled?: number;
}
interface InspectionItemFacets { all: number; categories: Record<string, number>; methods: Record<string, number>; vendors: Record<string, number>; }
interface InspectionItemSignalContext {
  parse_type?: string; unit?: string | null; threshold_direction?: string;
  method?: string; check_key?: string; category?: string; expected_value?: string | null;
}

const PARSE_TYPE_OPTIONS = ['numeric', 'status', 'count', 'diff'] as const;
const METHOD_OPTIONS = ['SNMP', 'SSH', 'CLI', 'Shell', 'ICMP', 'TCP', 'Agent'] as const;
const VENDORS = [
  'Generic', 'Cisco', 'cisco_ios', 'cisco_nxos', 'cisco_xr', 'cisco_asa', 'cisco_ftd',
  'Huawei', 'huawei_vrp', 'huawei_vrpv8', 'huawei_yunshan', 'H3C', 'h3c_comware', 'h3c_comware_v3',
  'Juniper', 'juniper_junos', 'Arista', 'arista_eos', 'PaloAlto', 'paloalto_panos', 'Fortinet',
  'Checkpoint', 'checkpoint_gaia', 'Hillstone', 'hillstone_stoneos', 'Ruijie', 'ruijie_os', 'ruijie_rgos',
  'ZTE', 'zte_zxros', 'Maipu', 'maipu', 'Linux', 'Windows', 'VMware', 'Dell', 'HP', 'F5',
];
const CATEGORIES = [
  { id: 'Network', en: 'Network Device', zh: '网络设备' }, { id: 'Server', en: 'Server / Host', zh: '服务器/主机' },
  { id: 'Connectivity', en: 'Connectivity', zh: '基础连通性' }, { id: 'Interface', en: 'Interface', zh: '接口统计' },
  { id: 'Health', en: 'Health', zh: '业务健康度' }, { id: 'Compliance', en: 'Compliance', zh: '合规性检查' },
];
const DEFAULT_FORM: Partial<InspectionItem> = {
  name: '', name_zh: '', category: 'Network', check_key: '', description: '', method: 'SNMP', command: '', vendor: '',
  oid: '', script_id: '', parse_type: 'numeric', unit: '', threshold_direction: 'above', expected_value: '',
  warning_threshold: undefined, critical_threshold: undefined,
};
const EMPTY_FACETS: InspectionItemFacets = { all: 0, categories: {}, methods: {}, vendors: {} };

const isStatusInspectionItem = (item: InspectionItemSignalContext) => item.parse_type?.toLowerCase() === 'status';
const isSnmpComponentItem = (item: InspectionItemSignalContext) => item.method?.trim().toUpperCase() === 'SNMP' && /_(fan|psu)$/i.test(item.check_key || '');
const getFriendlyVendor = getFriendlyInspectionVendor;
const getInspectionMethodOptionValue = (m?: string) => { const n = m?.trim().toUpperCase(); return n === 'SHELL' ? 'Shell' : n === 'AGENT' ? 'Agent' : n || ''; };

const getInspectionThresholdUnit = (item: InspectionItemSignalContext, zh: boolean): string => {
  if (isStatusInspectionItem(item)) return zh ? '状态' : 'status';
  if (item.parse_type?.toLowerCase() === 'diff') return '%';
  const unit = item.unit?.trim();
  if (!unit || unit.toLowerCase() === 'status') return zh ? '无单位' : 'unitless';
  return unit.toLowerCase() === 'count' ? (zh ? '个' : 'count') : unit;
};

const formatInspectionThreshold = (item: InspectionItemSignalContext, value: number | null | undefined, zh: boolean, severity?: 'warning' | 'critical'): string => {
  if (item.parse_type?.toLowerCase() === 'info') return zh ? '仅采集展示，不触发告警' : 'Collected for display only; no alert';
  if (value == null) return zh ? '未设置阈值' : 'Threshold not configured';
  if (isStatusInspectionItem(item)) return zh ? '按状态规则判定' : 'Evaluated by status rule';
  const unit = getInspectionThresholdUnit(item, zh);
  const valStr = unit === '%' || unit === '°C' ? `${value}${unit}` : `${value} ${unit}`;
  const cond = item.threshold_direction?.toLowerCase() === 'below' ? (zh ? `低于 ${valStr}` : `below ${valStr}`) : (zh ? `达到或超过 ${valStr}` : `at or above ${valStr}`);
  if (!severity) return cond;
  return zh ? `${cond}时触发${severity === 'warning' ? '告警' : '严重告警'}` : `${severity === 'warning' ? 'A warning' : 'A critical alert'} is triggered when the value is ${cond}`;
};

const getThresholdInputLabel = (item: InspectionItemSignalContext, zh: boolean): string => {
  const unit = getInspectionThresholdUnit(item, zh);
  if (isStatusInspectionItem(item)) return zh ? '状态规则' : 'Status rule';
  if (item.parse_type?.toLowerCase() === 'info') return zh ? '不适用' : 'Not applicable';
  const dir = item.threshold_direction?.toLowerCase() === 'below' ? (zh ? '低于' : 'below') : '≥';
  return unit === (zh ? '无单位' : 'unitless') ? (zh ? `无单位阈值（${dir}）` : `Unitless threshold (${dir})`) : (zh ? `阈值（${dir} ${unit}）` : `Threshold (${dir} ${unit})`);
};

const getRoutingProtocolFromCheckKey = (checkKey?: string | null): 'bgp' | 'ospf' | null => {
  const tokens = String(checkKey || '').toLowerCase().split(/[^a-z0-9]+/);
  if (!tokens.some(t => ['neighbor', 'peer', 'down', 'adjacency'].includes(t))) return null;
  return tokens.includes('bgp') ? 'bgp' : tokens.includes('ospf') ? 'ospf' : null;
};

const getStatusThresholdExplanation = (item: InspectionItemSignalContext, severity: 'warning' | 'critical', zh: boolean): string => {
  const snmpComp = isSnmpComponentItem(item), isComp = item.category?.toLowerCase() === 'compliance' && !snmpComp, exp = item.expected_value?.trim();
  if (exp) {
    if (severity === 'warning') return snmpComp
      ? (zh ? `期望状态“${exp}”按精确值匹配；组件码：0=正常、1=告警、2=严重、3=未知` : `Expected state “${exp}” uses exact matching; codes: 0=normal, 1=warning, 2=critical, 3=unknown`)
      : (zh ? `${isComp ? `设备输出应包含“${exp}”` : `状态值应与“${exp}”完全一致`}；其他非空不匹配值触发告警，缺测/未知不视为正常` : `${isComp ? `Device output should contain “${exp}”` : `The state should exactly match “${exp}”`}; other non-empty mismatches trigger a warning; missing/unknown is not healthy`);
    return snmpComp
      ? (zh ? '状态码 2（故障）或 fail/failed/failure 触发严重告警；0=正常、1=警告、3=未知，未知/缺测不参与判定' : 'State code 2 (failed) or fail/failed/failure triggers a critical alert; 0=normal, 1=warning, 3=unknown; unknown/missing is not evaluated')
      : (zh ? '普通状态不单独触发严重告警；状态不匹配按告警级处理，缺测/未知不参与严重级别判定' : 'Text states do not trigger a separate critical alert; mismatches remain warnings, and missing/unknown is not evaluated at critical level');
  }
  if (snmpComp) return severity === 'warning'
    ? (zh ? '组件状态码：0=正常，1=告警，2=严重，3=未知/未采集；未知状态按异常处理' : 'Component codes: 0=normal, 1=warning, 2=critical, 3=unknown/not collected; unfamiliar states are treated as abnormal')
    : (zh ? '状态码 2 或 fail/failed/failure 触发严重告警；1 或其他异常状态触发告警，3/缺测不参与判定' : 'Code 2 or fail/failed/failure triggers a critical alert; code 1 or other abnormal states trigger a warning, code 3/missing is not evaluated');
  return severity === 'warning'
    ? (zh ? '以下值视为正常：normal、ok、up、true、1、running、operational、ready、active；其他非空异常状态触发告警，缺测/未知不视为正常' : 'Healthy values: normal, ok, up, true, 1, running, operational, ready, active; other non-empty abnormal states trigger a warning; missing/unknown is not healthy')
    : (zh ? '异常状态按告警级处理，不单独升级为严重告警' : 'Abnormal states trigger a warning; they are not escalated to a separate critical alert');
};

const getStatusExpectedValueHint = (item: InspectionItemSignalContext, zh: boolean): string => isSnmpComponentItem(item)
  ? (zh ? '用于所有状态型指标。风扇/电源按组件状态精确匹配：0 正常、1 警告、2 失败、3 未知；失败仍为严重，未知/缺测不参与判定。' : 'Applies to all status metrics. Fan/PSU values use exact component-state matching: 0 ok, 1 warning, 2 failed, 3 unknown; failed remains critical and unknown/missing is not evaluated.')
  : item.category?.toLowerCase() === 'compliance'
    ? (zh ? '普通文本状态按期望文本包含匹配；缺测/未知不参与判定。' : 'Text statuses use expected-text containment matching; missing/unknown is not evaluated.')
    : (zh ? '普通文本状态按精确匹配；不匹配时告警，缺测/未知不参与判定。' : 'Text statuses use exact matching; mismatches warn and missing/unknown is not evaluated.');

type InspectionItemColumnKey = 'nameZh' | 'name' | 'category' | 'vendor' | 'checkKey' | 'method' | 'parseType' | 'unit' | 'script' | 'oid' | 'description' | 'actions';
const COL_STORAGE_KEY = 'netops:inspection-items:columns:v2';
const LEGACY_COL_STORAGE_KEY = 'netops:inspection-items:columns:v1';
const LEGACY_DEFAULT_COL_SETS: readonly (readonly string[])[] = [
  ['nameZh', 'name', 'category', 'vendor', 'checkKey', 'method', 'script', 'oid', 'warningThreshold', 'criticalThreshold', 'description', 'actions'],
  ['nameZh', 'name', 'category', 'vendor', 'checkKey', 'method', 'parseType', 'unit', 'script', 'oid', 'warningThreshold', 'criticalThreshold', 'description', 'actions'],
];

const loadInspectionItemColumnKeys = (defs: readonly ColumnPreferenceDefinition<InspectionItemColumnKey>[]): InspectionItemColumnKey[] => {
  const defaults = defs.filter(c => c.defaultVisible || c.required).map(c => c.key);
  if (typeof window === 'undefined') return loadVisibleColumnKeys(COL_STORAGE_KEY, defs);
  try {
    const storage = window.localStorage;
    if (storage.getItem(COL_STORAGE_KEY) !== null || storage.getItem(LEGACY_COL_STORAGE_KEY) === null) return loadVisibleColumnKeys(COL_STORAGE_KEY, defs, storage);
    const legacy = loadVisibleColumnKeys(LEGACY_COL_STORAGE_KEY, defs, storage);
    const isLegacyDefault = LEGACY_DEFAULT_COL_SETS.some(set => {
      const valid = new Set(set.filter((k): k is InspectionItemColumnKey => defs.some(c => c.key === k)));
      return legacy.length === valid.size && legacy.every(k => valid.has(k));
    });
    return isLegacyDefault ? defaults : legacy;
  } catch { return loadVisibleColumnKeys(COL_STORAGE_KEY, defs); }
};

interface InspectionItemsTabProps { t: (key: string) => string; language: string; showToast: (msg: string, type?: 'success' | 'error' | 'info') => void; }
interface InspectionItemDetailsDialogProps {
  item: InspectionItem | null; language: string; scripts: Array<{ id: string; name?: string; content?: string }>;
  copiedId: string | null; onCopy: (text: string, id: string) => void; onClose: () => void; onEdit: (item: InspectionItem) => void;
}

const INPUT_CLS = 'w-full px-3.5 py-2 rounded-xl border border-black/[0.08] text-sm focus:outline-none bg-white shadow-sm';
const FIELD_LBL_CLS = 'text-[10px] font-bold uppercase tracking-widest text-black/35 block mb-1.5';
const INLINE_INPUT_CLS = 'w-full px-2 py-1 rounded border border-blue-200 text-xs text-[var(--ui-fg)] focus:outline-none bg-white';

const statusErrorToast = (status: number, zh: boolean, action: ['create' | 'edit' | 'delete', string, string]) =>
  status === 401 ? (zh ? '登录状态已失效，请重新登录。' : 'Your session has expired. Please sign in again.')
    : status === 403 ? (zh ? `你没有${action[0] === 'create' ? '创建' : action[0] === 'edit' ? '编辑' : '删除'}巡检指标的权限。` : `You do not have permission to ${action[0]} inspection items.`)
      : (zh ? action[1] : action[2]);

const InspectionItemDetailsDialog: React.FC<InspectionItemDetailsDialogProps> = ({ item, language, scripts, copiedId, onCopy, onClose, onEdit }) => {
  const zh = language === 'zh';
  const focusReturnRef = useRef<HTMLElement | null>(null);
  const isOpen = Boolean(item);
  useEscapeClose(isOpen, onClose);
  useEffect(() => {
    if (!isOpen) return;
    const active = document.activeElement;
    focusReturnRef.current = active instanceof HTMLElement && active !== document.body ? active : null;
    const frame = window.requestAnimationFrame(() => document.querySelector<HTMLElement>('.inspection-item-detail-dialog button:not([disabled])')?.focus());
    const trap = (e: KeyboardEvent) => {
      if (e.key !== 'Tab') return;
      const dialog = document.querySelector<HTMLElement>('.inspection-item-detail-dialog');
      if (!dialog) return;
      const els = Array.from(dialog.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), a[href], select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'));
      if (!els.length) { e.preventDefault(); return; }
      if (e.shiftKey && document.activeElement === els[0]) { e.preventDefault(); els[els.length - 1].focus(); }
      else if (!e.shiftKey && document.activeElement === els[els.length - 1]) { e.preventDefault(); els[0].focus(); }
    };
    document.addEventListener('keydown', trap);
    return () => {
      window.cancelAnimationFrame(frame); document.removeEventListener('keydown', trap);
      if (focusReturnRef.current?.isConnected) focusReturnRef.current.focus();
      focusReturnRef.current = null;
    };
  }, [isOpen]);
  if (!item) return null;
  const isStatusMetric = isStatusInspectionItem(item);
  const cat = CATEGORIES.find(c => c.id.toLowerCase() === item.category?.toLowerCase());
  const script = item.script_id ? scripts.find(s => s.id === item.script_id) : undefined;
  const scriptName = script?.name?.replace(/（精细化）|\(精细化\)/g, '').trim();
  const sourceCode = item.script_id
    ? (script?.content || (zh ? '# 脚本内容加载中…' : '# Script content loading...'))
    : (item.command || (item.method?.toUpperCase() === 'SNMP' ? (zh ? '# SNMP 指标，无 CLI 指令' : '# SNMP-only metric — no CLI command') : (zh ? '# 未配置采集指令' : '# No command defined')));
  const warningRule = isStatusMetric ? getStatusThresholdExplanation(item, 'warning', zh) : formatInspectionThreshold(item, item.warning_threshold, zh, 'warning');
  const criticalRule = isStatusMetric ? getStatusThresholdExplanation(item, 'critical', zh) : formatInspectionThreshold(item, item.critical_threshold, zh, 'critical');
  const metadata = [
    { label: zh ? '分类' : 'Category', value: cat ? (zh ? cat.zh : cat.en) : item.category || '—' },
    { label: zh ? '厂商 / 平台' : 'Vendor / Platform', value: getFriendlyVendor(item.vendor) || '—' },
    { label: zh ? '检查 Key' : 'Check Key', value: item.check_key || '—', mono: true },
    { label: zh ? '采集方式' : 'Method', value: item.method?.toUpperCase() || '—' },
    { label: zh ? '解析类型' : 'Parse type', value: item.parse_type || 'numeric' },
    { label: zh ? '单位' : 'Unit', value: getInspectionThresholdUnit(item, zh) },
    ...(scriptName ? [{ label: zh ? '绑定脚本' : 'Bound script', value: scriptName }] : []),
    ...(item.expected_value ? [{ label: zh ? '期望状态值' : 'Expected state', value: item.expected_value }] : []),
  ];
  const cmdKey = `${item.id}-cmd`, oidKey = `${item.id}-oid`;
  return createPortal(
    <div className="fixed inset-0 z-[100] flex items-center justify-center bg-slate-950/45 p-3 backdrop-blur-[2px] sm:p-5" onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}>
      <FormDialogShell
        title={item.name_zh || item.name || (zh ? '巡检指标详情' : 'Inspection metric details')}
        description={item.name_zh && item.name ? item.name : (zh ? '巡检指标详情' : 'Inspection metric details')}
        onClose={onClose} language={zh ? 'zh' : 'en'} widthClassName="max-w-4xl"
        className="inspection-item-detail-dialog w-full sm:max-h-[calc(100vh-2.5rem)]" bodyClassName="space-y-5"
        actions={(
          <div className="flex justify-end gap-2 px-5 pt-3 pb-[calc(0.75rem+var(--safe-bottom))] sm:py-3">
            <button type="button" onClick={onClose} className="inline-flex min-h-9 items-center rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 text-sm font-medium text-[var(--ui-fg)] hover:bg-[var(--ui-surface-muted)]">{zh ? '关闭' : 'Close'}</button>
            <button type="button" onClick={() => onEdit(item)} className="inline-flex min-h-9 items-center gap-1.5 rounded-lg bg-blue-600 px-3 text-sm font-semibold text-white hover:bg-blue-700"><Pencil size={14} />{zh ? '编辑指标' : 'Edit metric'}</button>
          </div>
        )}
      >
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 xl:grid-cols-3">
          {metadata.map(f => (
            <div key={f.label} className="min-w-0 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2.5">
              <p className="text-[11px] text-[var(--ui-fg-muted)]">{f.label}</p>
              <p className={`mt-1 break-words text-sm font-medium text-[var(--ui-fg)] ${'mono' in f && f.mono ? 'font-mono' : ''}`}>{f.value}</p>
            </div>
          ))}
        </div>
        <section className="space-y-2.5">
          <h3 className="text-sm font-semibold text-[var(--ui-fg)]">{zh ? '告警与严重告警规则' : 'Warning and critical rules'}</h3>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {([
              [zh ? '告警触发条件' : 'Warning condition', warningRule, 'border-amber-200 bg-amber-50/60 dark:border-amber-900/60 dark:bg-amber-950/20', 'text-amber-800 dark:text-amber-300'],
              [zh ? '严重告警条件' : 'Critical condition', criticalRule, 'border-rose-200 bg-rose-50/50 dark:border-rose-900/50 dark:bg-rose-950/15', 'text-rose-800 dark:text-rose-300'],
            ] as const).map(([lbl, text, boxCls, titleCls]) => (
              <div key={lbl} className={`rounded-lg border px-3.5 py-3 ${boxCls}`}>
                <p className={`text-xs font-semibold ${titleCls}`}>{lbl}</p>
                <p className="mt-1.5 whitespace-pre-wrap break-words text-sm leading-relaxed text-[var(--ui-fg)]">{text}</p>
              </div>
            ))}
          </div>
        </section>
        <section className="space-y-2">
          <h3 className="text-sm font-semibold text-[var(--ui-fg)]">{zh ? '指标说明' : 'Description'}</h3>
          <p className="whitespace-pre-wrap break-words rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3.5 py-3 text-sm leading-relaxed text-[var(--ui-fg)]">{item.description || (zh ? '暂无指标说明。' : 'No description provided.')}</p>
        </section>
        <section className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold text-[var(--ui-fg)]">{item.script_id ? (zh ? '采集脚本' : 'Collection script') : (zh ? '采集指令' : 'Collection command')}</h3>
            <div className="flex items-center gap-2">
              {item.oid && (
                <button type="button" onClick={() => onCopy(item.oid, oidKey)} className="inline-flex min-h-8 items-center gap-1.5 rounded-md border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 text-xs font-mono text-[var(--ui-fg)] hover:bg-[var(--ui-surface-muted)]">
                  {copiedId === oidKey ? <Check size={13} /> : <Copy size={13} />}OID: {item.oid}
                </button>
              )}
              <span className="rounded-md bg-slate-100 px-2 py-1 text-xs font-semibold text-slate-700 dark:bg-slate-800 dark:text-slate-200">{item.method?.toUpperCase() || '—'}</span>
            </div>
          </div>
          <div className="relative max-h-64 overflow-auto rounded-lg border border-slate-800 bg-[#00172d] p-3.5 pr-20">
            <code className="block whitespace-pre-wrap break-all font-mono text-xs leading-relaxed text-cyan-200">{sourceCode}</code>
            <button type="button" onClick={() => onCopy(sourceCode, cmdKey)} className="absolute right-2 top-2 inline-flex min-h-8 items-center gap-1.5 rounded-md border border-white/15 bg-white/10 px-2 text-xs text-white hover:bg-white/15">
              {copiedId === cmdKey ? <Check size={13} /> : <Copy size={13} />}{copiedId === cmdKey ? (zh ? '已复制' : 'Copied') : (zh ? '复制' : 'Copy')}
            </button>
          </div>
        </section>
        <div className="flex flex-wrap gap-x-6 gap-y-1 border-t border-[var(--ui-border)] pt-3 text-[11px] text-[var(--ui-fg-muted)]">
          <span>{zh ? '更新时间' : 'Updated'}：{item.updated_at || '—'}</span>
          <span className="font-mono">{zh ? '指标 ID' : 'Metric ID'}：{item.id}</span>
        </div>
      </FormDialogShell>
    </div>,
    document.body,
  );
};

const InspectionItemsTab: React.FC<InspectionItemsTabProps> = ({ language, showToast }) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const itemColumnDefinitions = useMemo<readonly ColumnPreferenceDefinition<InspectionItemColumnKey>[]>(() => [
    { key: 'nameZh', defaultVisible: true }, { key: 'name', defaultVisible: false }, { key: 'category', defaultVisible: true },
    { key: 'vendor', defaultVisible: true }, { key: 'checkKey', defaultVisible: true }, { key: 'method', defaultVisible: true },
    { key: 'parseType', defaultVisible: false }, { key: 'unit', defaultVisible: false }, { key: 'script', defaultVisible: false },
    { key: 'oid', defaultVisible: false }, { key: 'description', defaultVisible: false },
    { key: 'actions', defaultVisible: true, required: true, isAction: true },
  ], []);
  const itemColumnOptions = useMemo(() => [
    { key: 'nameZh', label: zh ? '中文名称' : 'Chinese Name' }, { key: 'name', label: zh ? '英文名称' : 'English Name' },
    { key: 'category', label: zh ? '分类' : 'Category' }, { key: 'vendor', label: zh ? '厂商' : 'Vendor' },
    { key: 'checkKey', label: zh ? '检查 Key' : 'Check Key' }, { key: 'method', label: zh ? '采集方式' : 'Method' },
    { key: 'parseType', label: zh ? '解析类型' : 'Parse type' }, { key: 'unit', label: zh ? '单位' : 'Unit' },
    { key: 'script', label: zh ? '绑定脚本' : 'Bound Script' }, { key: 'oid', label: 'OID' },
    { key: 'description', label: zh ? '描述' : 'Description' },
    { key: 'actions', label: zh ? '操作' : 'Actions', required: true, isAction: true },
  ], [zh]);

  const [items, setItems] = useState<InspectionItem[]>([]);
  const [facets, setFacets] = useState<InspectionItemFacets>(EMPTY_FACETS);
  const [loading, setLoading] = useState(true);
  const [showAdd, setShowAdd] = useState(false);
  const [loadError, setLoadError] = useState<'auth' | 'permission' | 'request' | ''>('');
  const [editingId, setEditingId] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [form, setForm] = useState<Partial<InspectionItem>>(DEFAULT_FORM);
  const [currentPage, setCurrentPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [totalItems, setTotalItems] = useState(0);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [detailItemId, setDetailItemId] = useState<string | null>(null);
  const [categoryFilter, setCategoryFilter] = useState('All');
  const [methodFilter, setMethodFilter] = useState('All');
  const [vendorFilter, setVendorFilter] = useState('All');
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [scripts, setScripts] = useState<any[]>([]);
  const itemsReqSeqRef = useRef(0);
  const activeItemsReqRef = useRef<AbortController | null>(null);
  const [visibleItemColumnKeys, setVisibleItemColumnKeys] = useState<InspectionItemColumnKey[]>(() => loadInspectionItemColumnKeys(itemColumnDefinitions));
  const visibleItemColumnSet = useMemo(() => new Set(visibleItemColumnKeys), [visibleItemColumnKeys]);
  const authHeaders = useMemo(() => sharedAuthHeaders(true), []);

  const copyToClipboard = (text: string, id: string) => {
    try {
      if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text);
      else {
        const ta = Object.assign(document.createElement('textarea'), { value: text });
        Object.assign(ta.style, { position: 'fixed', left: '-9999px', top: '0' });
        document.body.appendChild(ta); ta.focus(); ta.select(); document.execCommand('copy'); document.body.removeChild(ta);
      }
      setCopiedId(id); setTimeout(() => setCopiedId(null), 2000);
      showToast(zh ? '已成功复制到剪贴板' : 'Copied to clipboard successfully', 'success');
    } catch { showToast(zh ? '复制失败' : 'Failed to copy', 'error'); }
  };

  const fetchItems = useCallback(async () => {
    activeItemsReqRef.current?.abort();
    const controller = new AbortController();
    activeItemsReqRef.current = controller;
    const seq = ++itemsReqSeqRef.current;
    setLoading(true); setLoadError('');
    try {
      const params = new URLSearchParams({
        q: searchQuery.trim(), category: categoryFilter === 'All' ? '' : categoryFilter,
        method: methodFilter === 'All' ? '' : methodFilter, vendor: vendorFilter === 'All' ? '' : vendorFilter,
        page: String(currentPage), page_size: String(pageSize),
      });
      const r = await fetch(`/api/inspections/items/all?${params}`, { headers: authHeaders, signal: controller.signal });
      if (controller.signal.aborted || seq !== itemsReqSeqRef.current) return;
      if (!r.ok) {
        setItems([]); setTotalItems(0); setFacets(EMPTY_FACETS);
        setLoadError(r.status === 401 ? 'auth' : r.status === 403 ? 'permission' : 'request'); return;
      }
      const data = (await r.json()).data || {};
      if (controller.signal.aborted || seq !== itemsReqSeqRef.current) return;
      if (Array.isArray(data)) {
        const inc = (acc: Record<string, number>, k: string) => { if (k) acc[k] = (acc[k] || 0) + 1; return acc; };
        setItems(data); setTotalItems(data.length);
        setFacets({
          all: data.length,
          categories: data.reduce<Record<string, number>>((a, i) => inc(a, i.category), {}),
          methods: data.reduce<Record<string, number>>((a, i) => inc(a, (i.method || '').toUpperCase()), {}),
          vendors: data.reduce<Record<string, number>>((a, i) => inc(a, String(i.vendor || '').trim()), {}),
        });
      } else {
        setItems(Array.isArray(data.items) ? data.items : []); setTotalItems(Number(data.total || 0));
        const f = data.facets || {};
        setFacets({ all: Number(f.all || 0), categories: f.categories || {}, methods: f.methods || {}, vendors: f.vendors || {} });
      }
    } catch {
      if (controller.signal.aborted || seq !== itemsReqSeqRef.current) return;
      setItems([]); setTotalItems(0); setFacets(EMPTY_FACETS); setLoadError('request');
    } finally {
      if (seq === itemsReqSeqRef.current) { setLoading(false); if (activeItemsReqRef.current === controller) activeItemsReqRef.current = null; }
    }
  }, [authHeaders, searchQuery, categoryFilter, methodFilter, vendorFilter, currentPage, pageSize]);

  const fetchScripts = useCallback(async () => {
    try {
      const r = await fetch('/api/scripts?page=1&page_size=100', { headers: authHeaders });
      if (r.ok) { const j = await r.json(), d = j?.data || j; setScripts(Array.isArray(d) ? d : (d?.items || [])); }
    } catch { /* ignore */ }
  }, [authHeaders]);

  useEffect(() => {
    fetchItems(); fetchScripts();
    return () => { itemsReqSeqRef.current += 1; activeItemsReqRef.current?.abort(); activeItemsReqRef.current = null; };
  }, [fetchItems, fetchScripts]);
  useEffect(() => { saveVisibleColumnKeys(COL_STORAGE_KEY, itemColumnDefinitions, visibleItemColumnKeys); }, [itemColumnDefinitions, visibleItemColumnKeys]);

  const mutateItem = async (url: string, method: 'POST' | 'PUT' | 'DELETE', body: unknown, okMsg: string, errMeta: ['create' | 'edit' | 'delete', string, string], onOk: () => void) => {
    try {
      const r = await fetch(url, { method, headers: authHeaders, ...(body !== undefined ? { body: JSON.stringify(body) } : {}) });
      if (r.ok) { showToast(okMsg, 'success'); onOk(); fetchItems(); }
      else showToast(statusErrorToast(r.status, zh, errMeta), 'error');
    } catch { showToast(zh ? errMeta[1] : errMeta[2], 'error'); }
  };
  const handleAdd = () => {
    if (!form.name || !form.name_zh || !form.check_key) { showToast(zh ? '请填写完整信息' : 'Please fill all fields', 'error'); return; }
    void mutateItem('/api/inspections/items', 'POST', form, zh ? '指标创建成功' : 'Item created', ['create', '创建失败', 'Failed to create'], () => { setShowAdd(false); setForm(DEFAULT_FORM); });
  };
  const handleUpdate = (id: string, updates: Partial<InspectionItem>) =>
    void mutateItem(`/api/inspections/items/${id}`, 'PUT', updates, zh ? '更新成功' : 'Updated', ['edit', '更新失败', 'Failed to update'], () => { setEditingId(null); setExpandedId(null); });
  const handleDelete = (id: string) => {
    if (!window.confirm(zh ? '确认删除该指标吗？' : 'Confirm delete?')) return;
    void mutateItem(`/api/inspections/items/${id}`, 'DELETE', undefined, zh ? '指标已删除' : 'Deleted', ['delete', '删除失败', 'Failed to delete'], () => {});
  };

  const itemFilters = useMemo(() => ({ category: categoryFilter, method: methodFilter, vendor: vendorFilter === 'All' ? 'All' : getFriendlyVendor(vendorFilter), search: searchQuery }), [categoryFilter, methodFilter, vendorFilter, searchQuery]);
  const filteredItems = useMemo(() => filterInspectionItems(items, itemFilters), [items, itemFilters]);
  const exportData = useCallback(async () => {
    const params = new URLSearchParams({
      q: searchQuery.trim(), category: categoryFilter === 'All' ? '' : categoryFilter,
      method: methodFilter === 'All' ? '' : methodFilter, vendor: vendorFilter === 'All' ? '' : vendorFilter,
    });
    const exportItems = filterInspectionItems(await fetchAllPaginatedItems<InspectionItem>('/api/inspections/items/all', params, 100), itemFilters);
    const base = buildInspectionItemsExportData(exportItems, scripts, language);
    return {
      ...base,
      rows: base.rows.map((row, idx) => {
        const item = exportItems[idx];
        if (!item) return row;
        const w = isStatusInspectionItem(item) ? getStatusThresholdExplanation(item, 'warning', zh) : formatInspectionThreshold(item, item.warning_threshold, zh, 'warning');
        const c = isStatusInspectionItem(item) ? getStatusThresholdExplanation(item, 'critical', zh) : formatInspectionThreshold(item, item.critical_threshold, zh, 'critical');
        return [...row.slice(0, 8), w, c, ...row.slice(10)];
      }),
    };
  }, [searchQuery, categoryFilter, methodFilter, vendorFilter, itemFilters, scripts, language, zh]);

  const availableVendors = useMemo(() => Object.entries(facets.vendors).filter(([, c]) => Number(c) > 0).map(([v]) => ({ value: v, label: getFriendlyVendor(v) })).sort((a, b) => a.label.localeCompare(b.label) || a.value.localeCompare(b.value)), [facets.vendors]);
  const availableMethods = useMemo(() => Object.keys(facets.methods).filter(m => facets.methods[m] > 0).sort(), [facets.methods]);
  const categoryCounts = useMemo(() => {
    const counts: Record<string, number> = { All: facets.all };
    CATEGORIES.forEach(c => { counts[c.id] = Number(Object.entries(facets.categories).find(([k]) => k.toLowerCase() === c.id.toLowerCase())?.[1] || 0); });
    return counts;
  }, [facets]);
  const methodCounts = facets.methods;
  const summaryCount = (v: number) => loading ? '…' : loadError ? '—' : v;
  const otherMethods = Object.entries(methodCounts).filter(([m]) => !['SNMP', 'CLI', 'SSH', 'SHELL'].includes(m.toUpperCase()));
  const otherMethodDetails = otherMethods.filter(([, c]) => Number(c) > 0).map(([m, c]) => `${m} ${c}`).join(' · ');
  const summaryCards = [
    { icon: Activity, label: zh ? '当前结果总数' : 'Current result total', value: totalItems },
    { icon: Database, label: zh ? 'SNMP 指标' : 'SNMP metrics', value: Number(methodCounts.SNMP || 0) },
    { icon: Terminal, label: zh ? 'CLI / SSH 指标' : 'CLI / SSH metrics', value: Number(methodCounts.CLI || 0) + Number(methodCounts.SSH || 0) },
    { icon: FileCode, label: zh ? 'SHELL 指标' : 'SHELL metrics', value: Number(methodCounts.SHELL || 0) },
    { icon: Activity, label: zh ? '其他采集方式' : 'Other methods', value: otherMethods.reduce((s, [, c]) => s + Number(c || 0), 0), detail: otherMethodDetails },
  ];

  useEffect(() => { setMethodFilter('All'); setVendorFilter('All'); }, [categoryFilter]);
  useEffect(() => { setCurrentPage(1); }, [searchQuery, categoryFilter, methodFilter, vendorFilter]);

  const setParseType = (parseType: string, clearInfo: boolean) => setForm(cur => ({
    ...cur, parse_type: parseType,
    unit: parseType === 'status' ? 'status' : cur.unit === 'status' ? '' : cur.unit,
    warning_threshold: parseType === 'status' || (clearInfo && parseType === 'info') ? undefined : cur.warning_threshold,
    critical_threshold: parseType === 'status' || (clearInfo && parseType === 'info') ? undefined : cur.critical_threshold,
  }));
  const colHidden = (k: InspectionItemColumnKey) => !editingId && !visibleItemColumnSet.has(k);

  return (
    <div className="nx-page-shell flex-1 flex flex-col overflow-hidden min-h-0">
      <PageHero icon={ListFilter} title={zh ? '巡检指标项管理' : 'Inspection Items Management'} subtitle={zh ? '定义与维护自动化巡检的核心监控指标' : 'Define and manage core metrics for automated inspection'} />
      <div className="flex-1 flex flex-col overflow-hidden max-md:overflow-y-auto px-3 py-3 sm:px-6 sm:py-5 space-y-4 min-h-0">
        <div className="grid flex-shrink-0 grid-cols-2 gap-x-6 gap-y-3 border-b border-slate-200/70 px-1 pb-3 md:grid-cols-3 xl:grid-cols-5">
          {summaryCards.map(({ icon: Icon, label, value, detail }) => (
            <div key={label} className="flex min-w-0 items-center gap-2.5">
              <Icon size={16} className="shrink-0 text-blue-600" />
              {detail ? (
                <div className="min-w-0">
                  <p className="truncate text-xs text-slate-500">{label}</p>
                  <p className="truncate text-[10px] text-slate-400" title={detail}>{detail}</p>
                </div>
              ) : (
                <p className="truncate text-xs text-slate-500">{label}</p>
              )}
              <span className="ml-auto text-base font-semibold tabular-nums text-slate-800">{summaryCount(value)}</span>
            </div>
          ))}
          <p className="col-span-full text-[10px] leading-relaxed text-slate-400">
            {zh ? '当前结果总数按全部筛选条件统计；采集方式数量来自服务端全量统计，保留关键词、分类和平台筛选，但不受当前采集方式筛选限制。' : 'Current results use all active filters. Method counts come from server-side facets, retain search, category, and platform filters, and ignore the selected method filter.'}
          </p>
        </div>

        <div className={`${alertPanelClass} flex-1 min-h-0 max-md:min-h-[38rem] flex flex-col overflow-hidden`}>
          <div className="border-b border-slate-200/70 bg-white px-3 sm:px-5 pt-2">
            <div className="flex items-center gap-1 overflow-x-auto no-scrollbar" role="tablist" aria-label={zh ? '指标分类' : 'Metric category'}>
              {[{ id: 'All', zh: '全部指标', en: 'All Metrics' }, ...CATEGORIES].map(cat => {
                const active = categoryFilter === cat.id;
                return (
                  <button key={cat.id} type="button" role="tab" aria-selected={active} onClick={() => setCategoryFilter(cat.id)}
                    className={`whitespace-nowrap border-b-2 px-3 py-2 text-xs transition-colors ${active ? 'border-blue-600 font-semibold text-blue-700' : 'border-transparent font-medium text-slate-500 hover:bg-slate-50 hover:text-slate-800'}`}>
                    {zh ? cat.zh : cat.en}
                    <span className={`ml-1.5 text-[10px] font-normal tabular-nums ${active ? 'text-blue-600' : 'text-slate-400'}`}>{categoryCounts[cat.id] || 0}</span>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="border-b border-slate-200/70 bg-white px-3 sm:px-5 py-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <div className="mr-1 flex items-center gap-1.5"><Filter className="h-3.5 w-3.5 text-slate-400" /><span className="text-xs font-medium text-slate-500">{zh ? '采集方式' : 'Method'}</span></div>
              <button type="button" onClick={() => setMethodFilter('All')} className={`rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors ${methodFilter === 'All' ? 'bg-blue-50 text-blue-700' : 'text-slate-500 hover:bg-slate-50 hover:text-slate-700'}`}>{zh ? '全部' : 'All'}</button>
              {availableMethods.map(m => (
                <button key={m} type="button" onClick={() => setMethodFilter(methodFilter === m ? 'All' : m)} className={`rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors ${methodFilter === m ? 'bg-blue-50 text-blue-700' : 'text-slate-500 hover:bg-slate-50 hover:text-slate-700'}`}>
                  {m}<span className={`ml-1 text-[10px] font-normal tabular-nums ${methodFilter === m ? 'text-blue-600' : 'text-slate-400'}`}>{methodCounts[m] || 0}</span>
                </button>
              ))}
              <div className="ml-2 flex items-center gap-1.5"><span className="text-xs font-medium text-slate-500">{zh ? '适用平台' : 'Platform'}</span></div>
              <select value={vendorFilter} aria-label={zh ? '适用平台' : 'Platform'} onChange={e => setVendorFilter(e.target.value)} className="rounded-md border border-slate-200 bg-white px-2.5 py-1 text-xs text-slate-700 outline-none transition-colors focus:border-blue-500">
                <option value="All">{zh ? '全部平台' : 'All Platforms'}</option>
                {availableVendors.map(v => <option key={v.value} value={v.value}>{v.label}</option>)}
              </select>
              {(searchQuery || categoryFilter !== 'All' || methodFilter !== 'All' || vendorFilter !== 'All') && (
                <button onClick={() => { setSearchQuery(''); setCategoryFilter('All'); setMethodFilter('All'); setVendorFilter('All'); }} className="ml-auto inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-slate-500 transition-colors hover:bg-slate-50 hover:text-blue-700" title={zh ? '清除全部筛选' : 'Clear all filters'}>
                  <X className="w-3 h-3" />{zh ? '清除筛选' : 'Clear'}<span className="ml-1 text-[10px] tabular-nums text-slate-400">{filteredItems.length}/{items.length}</span>
                </button>
              )}
            </div>
          </div>

          <ListToolbar className="shrink-0 border-b border-black/5 bg-white px-4 py-3" leadingAction={
            <button type="button" onClick={() => setShowAdd(!showAdd)} className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-4 py-2.5 text-xs font-bold text-white shadow-sm transition hover:bg-blue-700 active:scale-[0.98]">
              <Plus className="h-4 w-4" />{zh ? '新建' : 'New'}
            </button>
          }>
            <div className="flex w-full flex-wrap items-center justify-end gap-2">
              <ListSearchInput language={language} value={searchQuery} onChange={e => setSearchQuery(e.target.value)} onClear={() => setSearchQuery('')} placeholder={zh ? '搜索指标...' : 'Search items...'} className="w-full sm:w-48 lg:w-64" />
              <ColumnSettingsButton columns={itemColumnOptions} visibleKeys={visibleItemColumnKeys} defaultVisibleKeys={itemColumnDefinitions.filter(c => c.defaultVisible || c.required).map(c => c.key)} onApply={keys => setVisibleItemColumnKeys(keys as InspectionItemColumnKey[])} language={language} />
            </div>
          </ListToolbar>

          <AnimatePresence>
            {showAdd && (
              <motion.div initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: 'auto' }} exit={{ opacity: 0, height: 0 }} className="overflow-hidden bg-black/5 border-b border-black/5">
                <div className="p-6 space-y-4">
                  <div className="flex items-center justify-between">
                    <h4 className="text-sm font-bold text-blue-700 flex items-center gap-2"><Plus className="w-4 h-4 text-blue-600" />{zh ? '配置新指标' : 'Configure New Item'}</h4>
                    <button onClick={() => setShowAdd(false)} className="p-1 rounded-lg text-black/30 hover:bg-black/10 transition-all"><X className="w-4 h-4" /></button>
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
                    <div><label className={FIELD_LBL_CLS}>{zh ? '英文名称' : 'Name (EN)'}</label><input type="text" value={form.name} aria-label={zh ? '英文名称' : 'Name (EN)'} onChange={e => setForm({ ...form, name: e.target.value })} className={INPUT_CLS} /></div>
                    <div><label className={FIELD_LBL_CLS}>{zh ? '中文名称' : 'Name (ZH)'}</label><input type="text" value={form.name_zh} aria-label={zh ? '中文名称' : 'Name (ZH)'} onChange={e => setForm({ ...form, name_zh: e.target.value })} className={INPUT_CLS} /></div>
                    <div><label className={FIELD_LBL_CLS}>{zh ? '分类' : 'Category'}</label><select value={form.category} onChange={e => setForm({ ...form, category: e.target.value })} className={INPUT_CLS}>{CATEGORIES.map(c => <option key={c.id} value={c.id}>{zh ? c.zh : c.en}</option>)}</select></div>
                    <div><label className={FIELD_LBL_CLS}>{zh ? '检查 Key' : 'Check Key'}</label><input type="text" value={form.check_key} aria-label={zh ? '检查 Key' : 'Check Key'} onChange={e => setForm({ ...form, check_key: e.target.value })} className={INPUT_CLS} /></div>
                    <div><label className={FIELD_LBL_CLS}>{zh ? '采集方式' : 'Method'}</label><select value={form.method} onChange={e => setForm({ ...form, method: e.target.value })} className={INPUT_CLS}>{METHOD_OPTIONS.map(m => <option key={m} value={m}>{m === 'CLI' ? 'CLI (网络设备)' : m === 'Shell' ? 'Shell (服务器)' : m}</option>)}</select></div>
                    <div><label className={FIELD_LBL_CLS}>{zh ? '适用平台' : 'Platform'}</label><select value={form.vendor} onChange={e => setForm({ ...form, vendor: e.target.value })} className={INPUT_CLS}><option value="">{zh ? '请选择适用平台' : 'Select Platform'}</option>{VENDORS.map(v => <option key={v} value={v}>{v}</option>)}</select></div>
                    <div><label className={FIELD_LBL_CLS}>{zh ? '解析类型' : 'Parse type'}</label><select value={form.parse_type || 'numeric'} aria-label={zh ? '解析类型' : 'Parse type'} onChange={e => setParseType(e.target.value, true)} className={INPUT_CLS}>{PARSE_TYPE_OPTIONS.map(pt => <option key={pt} value={pt}>{pt}</option>)}</select></div>
                    <div><label className={FIELD_LBL_CLS}>{zh ? '单位' : 'Unit'}</label><input type="text" value={form.parse_type === 'status' ? 'status' : form.unit === 'status' ? '' : form.unit || ''} aria-label={zh ? '单位' : 'Unit'} disabled={form.parse_type === 'status'} onChange={e => setForm(c => ({ ...c, unit: e.target.value }))} className={`${INPUT_CLS} disabled:bg-slate-100 disabled:text-slate-500`} placeholder={zh ? '可填写任意单位，如 %、°C、个连接' : 'Any unit, e.g. %, °C, connections'} /></div>
                    {form.parse_type !== 'status' && form.parse_type !== 'info' && (
                      <div><label className={FIELD_LBL_CLS}>{zh ? '阈值方向' : 'Threshold direction'}</label><select aria-label={zh ? '阈值方向' : 'Threshold direction'} value={form.threshold_direction || 'above'} onChange={e => setForm(c => ({ ...c, threshold_direction: e.target.value }))} className={INPUT_CLS}><option value="above">{zh ? '达到或超过（≥）' : 'At or above (≥)'}</option><option value="below">{zh ? '低于（<）' : 'Below (<)'}</option></select></div>
                    )}
                    {form.method === 'SNMP' && (getRoutingProtocolFromCheckKey(form.check_key) ? (
                      <div><label className={FIELD_LBL_CLS}>{zh ? 'SNMP 邻居表' : 'SNMP neighbor table'}</label><div className="rounded-xl border border-cyan-100 bg-cyan-50/70 px-3.5 py-2 text-xs text-cyan-800">{zh ? '按 BGP/OSPF 标准 MIB 自动采集，无需填写单个 OID' : 'Uses the BGP/OSPF standard MIB table; no scalar OID is needed'}</div></div>
                    ) : (
                      <div><label className={FIELD_LBL_CLS}>OID</label><input type="text" value={form.oid || ''} onChange={e => setForm({ ...form, oid: e.target.value })} className={INPUT_CLS} placeholder={zh ? '请输入 OID' : '1.3.6.1...'} /></div>
                    ))}
                    {isStatusInspectionItem(form) ? (
                      <>
                        <div className="rounded-xl border border-amber-200 bg-amber-50/70 px-3.5 py-3 text-xs text-amber-900"><p className="font-semibold">{zh ? '状态判定' : 'Status evaluation'}</p><p className="mt-1 leading-relaxed">{getStatusThresholdExplanation(form, 'warning', zh)}</p></div>
                        <div className="rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-3 text-xs text-slate-700"><p className="font-semibold">{zh ? '异常等级' : 'Severity'}</p><p className="mt-1 leading-relaxed">{getStatusThresholdExplanation(form, 'critical', zh)}</p></div>
                        <div className="lg:col-span-2">
                          <label className={FIELD_LBL_CLS}>{zh ? '期望状态值（可选）' : 'Expected status value (optional)'}</label>
                          <input type="text" aria-label={zh ? '期望状态值' : 'Expected status value'} value={form.expected_value || ''} onChange={e => setForm({ ...form, expected_value: e.target.value })} className={INPUT_CLS} placeholder={zh ? '例如 ok、up、running 或设备状态文本' : 'For example: ok, up, running, or a device status string'} />
                          <p className="mt-1 text-[11px] leading-relaxed text-slate-500">{getStatusExpectedValueHint(form, zh)}</p>
                        </div>
                      </>
                    ) : form.parse_type === 'info' ? (
                      <div className="lg:col-span-2 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-3 text-xs text-slate-600">{zh ? '此类指标仅采集和展示，不会触发阈值告警。' : 'This metric is collected for display only and does not trigger threshold alerts.'}</div>
                    ) : (
                      <>
                        <div><label className={FIELD_LBL_CLS}>{zh ? `警告${getThresholdInputLabel(form, zh)}` : `Warning ${getThresholdInputLabel(form, zh)}`}</label><input type="number" value={form.warning_threshold ?? ''} onChange={e => setForm({ ...form, warning_threshold: e.target.value ? parseFloat(e.target.value) : undefined })} className={INPUT_CLS} placeholder="80" /></div>
                        <div><label className={FIELD_LBL_CLS}>{zh ? `严重${getThresholdInputLabel(form, zh)}` : `Critical ${getThresholdInputLabel(form, zh)}`}</label><input type="number" value={form.critical_threshold ?? ''} onChange={e => setForm({ ...form, critical_threshold: e.target.value ? parseFloat(e.target.value) : undefined })} className={INPUT_CLS} placeholder="95" /></div>
                      </>
                    )}
                    <div className="lg:col-span-2"><label className={FIELD_LBL_CLS}>{zh ? '采集指令' : 'Command'}</label><input type="text" value={form.command} onChange={e => setForm({ ...form, command: e.target.value })} className={INPUT_CLS} /></div>
                  </div>
                  <div className="flex justify-end gap-2 pt-2">
                    <button onClick={() => setShowAdd(false)} className="px-4 py-2 text-xs font-semibold text-black/40 hover:text-black transition-colors">{zh ? '取消' : 'Cancel'}</button>
                    <button onClick={handleAdd} className="px-6 py-2 rounded-xl bg-blue-600 text-white text-xs font-bold shadow-lg shadow-blue-600/20 hover:bg-blue-700 transition-all">{zh ? '保存' : 'Save'}</button>
                  </div>
                </div>
              </motion.div>
            )}
          </AnimatePresence>

          <div className="flex-1 min-h-0 overflow-y-auto custom-scrollbar border-b border-black/5">
            {loading ? (
              <div className="flex-1 flex flex-col items-center justify-center p-12 text-black/20 italic h-64"><div className="flex flex-col items-center gap-2"><RotateCcw className="w-5 h-5 animate-spin" /><span>{zh ? '获取中...' : 'Loading...'}</span></div></div>
            ) : loadError ? (
              <div role="alert" className="flex h-64 flex-col items-center justify-center gap-3 p-12 text-center text-sm text-rose-700">
                <span>{loadError === 'auth' ? (zh ? '登录状态已失效，请重新登录。' : 'Your session has expired. Please sign in again.') : loadError === 'permission' ? (zh ? '你没有查看巡检指标的权限。' : 'You do not have permission to view inspection items.') : (zh ? '巡检指标加载失败，请重试。' : 'Failed to load inspection items. Please try again.')}</span>
                <button type="button" onClick={() => void fetchItems()} className="rounded-lg border border-rose-200 bg-white px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-50">{zh ? '重试' : 'Retry'}</button>
              </div>
            ) : !filteredItems.length ? (
              <div className="flex-1 flex flex-col items-center justify-center p-12 text-black/20 italic h-64">{zh ? '暂无匹配的指标项' : 'No items found'}</div>
            ) : isMobile && !editingId ? (
              <div className="p-3">
                <MobileCardList>
                  {filteredItems.map(item => {
                    const catLabel = zh ? (CATEGORIES.find(c => c.id === item.category)?.zh || item.category) : item.category || '—';
                    return (
                      <MobileCard
                        key={item.id}
                        title={item.name_zh || item.name || '—'}
                        subtitle={<span className="font-mono text-[11px]">{item.check_key || '—'}</span>}
                        badge={<span className="px-2 py-0.5 rounded-full text-[11px] font-bold uppercase bg-blue-50 text-blue-700">{catLabel}</span>}
                        onClick={() => setDetailItemId(item.id)}
                        actions={(
                          <>
                            <ActionIconButton icon={Eye} label={zh ? '查看指标详情' : 'View metric details'} className="min-h-9 min-w-9" onClick={e => { e.stopPropagation(); setDetailItemId(item.id); }} />
                            <ActionIconButton icon={Pencil} label={zh ? '编辑指标' : 'Edit Metric'} className="min-h-9 min-w-9" onClick={e => { e.stopPropagation(); setExpandedId(item.id); setEditingId(item.id); setForm({ ...item, threshold_direction: item.threshold_direction || 'above' }); }} />
                            <ActionIconButton icon={Trash2} label={zh ? '删除指标' : 'Delete Metric'} variant="danger" className="min-h-9 min-w-9" onClick={e => { e.stopPropagation(); handleDelete(item.id); }} />
                          </>
                        )}
                      >
                        <MobileCardField label={zh ? '厂商 / 平台' : 'Vendor'} value={getFriendlyVendor(item.vendor) || '—'} />
                        <MobileCardField label={zh ? '采集方式' : 'Method'} value={item.method?.toUpperCase() || '—'} />
                        <MobileCardField label={zh ? '解析 / 单位' : 'Parse / Unit'} value={`${item.parse_type || 'numeric'} · ${getInspectionThresholdUnit(item, zh)}`} />
                      </MobileCard>
                    );
                  })}
                </MobileCardList>
              </div>
            ) : (
              <DataTable unstyled exportConfig={{ filename: 'inspection-items', disabled: Boolean(editingId), exportData }} className="nx-data-table text-left">
                <thead className="sticky top-0 z-10">
                  <tr className="border-y border-black/5 bg-[#f8fafc] text-[10px] font-bold uppercase tracking-widest text-black/40">
                    {([
                      ['nameZh', zh ? '中文名称' : 'Chinese Name'], ['name', zh ? '英文名称' : 'English Name'],
                      ['category', zh ? '分类' : 'Category'], ['vendor', zh ? '厂商' : 'Vendor'],
                      ['checkKey', zh ? '检查 Key' : 'Check Key'], ['method', zh ? '采集方式' : 'Method'],
                      ['parseType', zh ? '解析类型' : 'Parse type'], ['unit', zh ? '单位' : 'Unit'],
                      ['script', zh ? '绑定脚本' : 'Bound Script'], ['oid', 'OID'], ['description', zh ? '描述' : 'Description'],
                    ] as const).map(([key, label]) => <th key={key} hidden={colHidden(key)} className="px-6 py-4">{label}</th>)}
                    <TableActionHeader className="px-6 py-4 text-right">{zh ? '操作' : 'Actions'}</TableActionHeader>
                  </tr>
                </thead>
                <tbody className="divide-y divide-black/[0.04]">
                  {filteredItems.map(item => {
                    const isEditing = editingId === item.id, isExpanded = expandedId === item.id;
                    const isStatusMetric = isStatusInspectionItem(item), isInfoMetric = item.parse_type?.toLowerCase() === 'info';
                    const selCat = CATEGORIES.find(c => c.id.toLowerCase() === String(form.category || '').trim().toLowerCase())?.id || form.category || '';
                    const boundScriptName = item.script_id ? (scripts.find(s => s.id === item.script_id)?.name || '').replace(/（精细化）|\(精细化\)/g, '').trim() : '';
                    const codeText = item.script_id ? (scripts.find(s => s.id === item.script_id)?.content || '# Script content loading...') : (item.command || (item.method?.toUpperCase() === 'SNMP' ? '# SNMP-only metric — no CLI command' : '# No command defined'));
                    const cmdKey = `${item.id}-cmd`, oidKey = `${item.id}-oid`;
                    return (
                      <React.Fragment key={item.id}>
                        <tr className={`hover:bg-black/[0.01] transition-colors group ${isExpanded ? 'bg-blue-50/30' : ''}`}>
                          <td hidden={colHidden('nameZh')} className="px-6 py-4">
                            {isEditing ? <input type="text" value={form.name_zh || ''} onChange={e => setForm({ ...form, name_zh: e.target.value })} className={INLINE_INPUT_CLS} placeholder="Name (ZH)" onClick={e => e.stopPropagation()} /> : <span className="font-bold text-blue-700">{item.name_zh || '—'}</span>}
                          </td>
                          <td hidden={colHidden('name')} className="px-6 py-4">
                            {isEditing ? <input type="text" value={form.name || ''} onChange={e => setForm({ ...form, name: e.target.value })} className={INLINE_INPUT_CLS} placeholder="Name (EN)" onClick={e => e.stopPropagation()} /> : <span className="text-xs text-[var(--ui-fg-muted)] font-mono">{item.name || '—'}</span>}
                          </td>
                          <td hidden={colHidden('category')} className="px-6 py-4">
                            {isEditing ? <select value={selCat} onChange={e => setForm({ ...form, category: e.target.value })} onClick={e => e.stopPropagation()} className={INLINE_INPUT_CLS}>{CATEGORIES.map(c => <option key={c.id} value={c.id}>{c.id}</option>)}</select>
                              : <span className="px-2 py-0.5 rounded-full text-[11px] font-bold uppercase bg-blue-50 text-blue-700 w-fit">{zh ? (CATEGORIES.find(c => c.id === item.category)?.zh || item.category) : item.category || '—'}</span>}
                          </td>
                          <td hidden={colHidden('vendor')} className="px-6 py-4">
                            {isEditing ? <select value={form.vendor || ''} onChange={e => setForm({ ...form, vendor: e.target.value })} onClick={e => e.stopPropagation()} className={INLINE_INPUT_CLS}><option value="">{zh ? '选择厂商' : 'Vendor'}</option>{VENDORS.map(v => <option key={v} value={v}>{v}</option>)}</select>
                              : <span className="text-xs text-[var(--ui-fg)] font-semibold">{item.vendor || '—'}</span>}
                          </td>
                          <td hidden={colHidden('checkKey')} className="px-6 py-4 font-mono text-[11px] text-black/50 tracking-tight">
                            {isEditing ? <input type="text" value={form.check_key || ''} onChange={e => setForm({ ...form, check_key: e.target.value })} className={INLINE_INPUT_CLS} onClick={e => e.stopPropagation()} /> : item.check_key || '—'}
                          </td>
                          <td hidden={colHidden('method')} className="px-6 py-4">
                            {isEditing ? <select value={getInspectionMethodOptionValue(form.method)} onChange={e => setForm({ ...form, method: e.target.value })} onClick={e => e.stopPropagation()} className={INLINE_INPUT_CLS}>{METHOD_OPTIONS.map(m => <option key={m} value={m}>{m}</option>)}</select>
                              : <span className="text-xs font-bold uppercase text-[var(--ui-fg)]">{item.method?.toUpperCase() || '—'}</span>}
                          </td>
                          <td hidden={colHidden('parseType')} className="px-6 py-4">
                            {isEditing ? <select value={form.parse_type || 'numeric'} onChange={e => setParseType(e.target.value, false)} onClick={e => e.stopPropagation()} className={INLINE_INPUT_CLS}>{PARSE_TYPE_OPTIONS.map(pt => <option key={pt} value={pt}>{pt}</option>)}</select>
                              : <span className="text-xs font-medium text-[var(--ui-fg)]">{item.parse_type || 'numeric'}</span>}
                          </td>
                          <td hidden={colHidden('unit')} className="px-6 py-4">
                            {isEditing && form.parse_type !== 'status' ? <input type="text" value={form.unit === 'status' ? '' : form.unit || ''} aria-label={zh ? '单位' : 'Unit'} onChange={e => setForm(c => ({ ...c, unit: e.target.value }))} onClick={e => e.stopPropagation()} className={INLINE_INPUT_CLS} placeholder={zh ? '任意单位' : 'Any unit'} />
                              : <span className="text-xs text-[var(--ui-fg-muted)]">{getInspectionThresholdUnit(item, zh)}</span>}
                          </td>
                          <td hidden={colHidden('script')} className="px-6 py-4 text-xs text-[var(--ui-fg-muted)]">{boundScriptName || '—'}</td>
                          <td hidden={colHidden('oid')} className="px-6 py-4 font-mono text-xs text-[var(--ui-fg-muted)]">
                            {isEditing && form.method === 'SNMP' && getRoutingProtocolFromCheckKey(form.check_key) ? <span className="text-xs font-medium text-blue-700">{zh ? '标准邻居 MIB' : 'Standard neighbor MIB'}</span>
                              : isEditing && form.method === 'SNMP' ? <input type="text" value={form.oid || ''} onChange={e => setForm({ ...form, oid: e.target.value })} onClick={e => e.stopPropagation()} className={INLINE_INPUT_CLS} placeholder="OID" />
                                : item.oid || '—'}
                          </td>
                          <td hidden={colHidden('description')} className="px-6 py-4 text-xs text-black/60 italic">
                            {isEditing ? (
                              <div className="space-y-2" onClick={e => e.stopPropagation()}>
                                <textarea value={form.description || ''} onChange={e => setForm({ ...form, description: e.target.value })} className={INLINE_INPUT_CLS} rows={1} placeholder={zh ? '指标描述' : 'Description'} />
                                <textarea value={form.command || ''} onChange={e => setForm({ ...form, command: e.target.value })} className={`${INLINE_INPUT_CLS} font-mono`} rows={2} placeholder={zh ? '采集指令' : 'Command'} />
                              </div>
                            ) : <div className="line-clamp-2 max-w-[320px] break-all text-xs text-[var(--ui-fg-muted)] font-medium leading-relaxed" title={item.description}>{item.description || (zh ? '暂无指标业务描述' : 'No description')}</div>}
                          </td>
                          <TableActionCell className="px-6 py-4 text-right whitespace-nowrap">
                            <ActionIconGroup label={zh ? '指标操作' : 'Metric actions'}>
                              {isEditing ? (
                                <>
                                  <ActionIconButton icon={Save} label={zh ? '保存' : 'Save'} variant="success" onClick={e => { e.stopPropagation(); handleUpdate(item.id, form); }} />
                                  <ActionIconButton icon={X} label={zh ? '取消' : 'Cancel'} onClick={e => { e.stopPropagation(); setEditingId(null); setExpandedId(null); }} />
                                </>
                              ) : (
                                <>
                                  <ActionIconButton icon={Eye} label={zh ? '查看指标详情' : 'View metric details'} onClick={e => { e.stopPropagation(); setDetailItemId(item.id); }} />
                                  <ActionIconButton icon={Pencil} label={zh ? '编辑指标' : 'Edit Metric'} onClick={e => { e.stopPropagation(); setExpandedId(item.id); setEditingId(item.id); setForm({ ...item, threshold_direction: item.threshold_direction || 'above' }); }} />
                                  <ActionIconButton icon={Trash2} label={zh ? '删除指标' : 'Delete Metric'} variant="danger" onClick={e => { e.stopPropagation(); handleDelete(item.id); }} />
                                </>
                              )}
                            </ActionIconGroup>
                          </TableActionCell>
                        </tr>
                        <AnimatePresence>
                          {isExpanded && (
                            <tr>
                              <td colSpan={visibleItemColumnKeys.length} className="px-6 py-0 border-none">
                                <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1 }} exit={{ height: 0, opacity: 0 }} className="overflow-hidden">
                                  <div className="py-4 px-8 bg-black/[0.01] rounded-xl mb-4 mt-1 border border-black/[0.03] grid grid-cols-1 md:grid-cols-2 gap-8 relative">
                                    <div className="absolute top-4 left-4 w-1 h-12 bg-cyan-500/20 rounded-full" />
                                    <div className="space-y-4">
                                      <div><h4 className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ui-fg-muted)] mb-2">{zh ? '详细描述' : 'DETAILED DESCRIPTION'}</h4><p className="whitespace-normal break-all text-sm text-[var(--ui-fg)] leading-relaxed font-medium">{item.description || '-'}</p></div>
                                      <div>
                                        <h4 className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ui-fg-muted)] mb-2">{zh ? '阈值与状态规则' : 'THRESHOLDS & STATUS RULES'}</h4>
                                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                                          <div className="space-y-2">
                                            <p className="mb-1 text-[10px] font-semibold text-amber-700 dark:text-amber-300">{zh ? '告警规则' : 'Warning rule'}</p>
                                            {isStatusMetric ? (
                                              <>
                                                <p className="whitespace-normal break-words text-xs leading-relaxed text-[var(--ui-fg)]">{getStatusThresholdExplanation(isEditing ? form : item, 'warning', zh)}</p>
                                                {isEditing && (
                                                  <label className="block space-y-1">
                                                    <span className="block text-[10px] font-semibold text-slate-500">{zh ? '期望状态值（可选）' : 'Expected status value (optional)'}</span>
                                                    <input type="text" aria-label={zh ? '期望状态值' : 'Expected status value'} value={form.expected_value || ''} onChange={e => setForm(c => ({ ...c, expected_value: e.target.value }))} className={INLINE_INPUT_CLS} placeholder={zh ? '如 ok、up 或设备状态' : 'e.g. ok, up, or device state'} />
                                                    <span className="block text-[10px] leading-relaxed text-slate-500">{getStatusExpectedValueHint(form, zh)}</span>
                                                  </label>
                                                )}
                                              </>
                                            ) : !isInfoMetric && isEditing ? (
                                              <div className="space-y-2">
                                                <div className="flex items-center gap-2">
                                                  <span className="text-[10px] font-semibold text-slate-500">{zh ? '告警阈值' : 'Warning threshold'}</span>
                                                  <input type="number" aria-label={zh ? '告警阈值' : 'Warning threshold'} value={form.warning_threshold ?? ''} onChange={e => setForm(c => ({ ...c, warning_threshold: e.target.value ? parseFloat(e.target.value) : undefined }))} className="w-28 rounded border border-blue-200 bg-white px-2 py-1.5 text-xs text-[var(--ui-fg)] focus:outline-none" placeholder={zh ? '未设置' : 'Not set'} />
                                                  <span className="shrink-0 text-[10px] text-slate-500">{getInspectionThresholdUnit(form, zh)}</span>
                                                </div>
                                                <label className="flex items-center gap-2 text-[10px] text-slate-500">
                                                  <span>{zh ? '比较方式' : 'Comparison'}</span>
                                                  <select aria-label={zh ? '阈值比较方式' : 'Threshold comparison'} value={form.threshold_direction || 'above'} onChange={e => setForm(c => ({ ...c, threshold_direction: e.target.value }))} className="rounded border border-blue-200 bg-white px-2 py-1.5 text-xs text-[var(--ui-fg)] focus:outline-none">
                                                    <option value="above">{zh ? '达到或超过（≥）' : 'At or above (≥)'}</option><option value="below">{zh ? '低于（<）' : 'Below (<)'}</option>
                                                  </select>
                                                </label>
                                              </div>
                                            ) : <p className="whitespace-normal break-words text-xs leading-relaxed text-[var(--ui-fg)]">{formatInspectionThreshold(item, item.warning_threshold, zh, 'warning')}</p>}
                                          </div>
                                          <div className="space-y-2">
                                            <p className="mb-1 text-[10px] font-semibold text-slate-600 dark:text-slate-300">{zh ? '严重规则' : 'Critical rule'}</p>
                                            {isStatusMetric ? <p className="whitespace-normal break-words text-xs leading-relaxed text-[var(--ui-fg)]">{getStatusThresholdExplanation(isEditing ? form : item, 'critical', zh)}</p>
                                              : !isInfoMetric && isEditing ? (
                                                <div className="flex items-center gap-2">
                                                  <span className="text-[10px] font-semibold text-slate-500">{zh ? '严重阈值' : 'Critical threshold'}</span>
                                                  <input type="number" aria-label={zh ? '严重阈值' : 'Critical threshold'} value={form.critical_threshold ?? ''} onChange={e => setForm(c => ({ ...c, critical_threshold: e.target.value ? parseFloat(e.target.value) : undefined }))} className="w-28 rounded border border-blue-200 bg-white px-2 py-1.5 text-xs text-[var(--ui-fg)] focus:outline-none" placeholder={zh ? '未设置' : 'Not set'} />
                                                  <span className="shrink-0 text-[10px] text-slate-500">{getInspectionThresholdUnit(form, zh)}</span>
                                                </div>
                                              ) : <p className="whitespace-normal break-words text-xs leading-relaxed text-[var(--ui-fg)]">{formatInspectionThreshold(item, item.critical_threshold, zh, 'critical')}</p>}
                                          </div>
                                        </div>
                                      </div>
                                      <div className="flex gap-8">
                                        <div><h4 className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ui-fg-muted)] mb-1.5">{zh ? '更新时间' : 'UPDATED AT'}</h4><p className="text-xs font-mono text-[var(--ui-fg-muted)]">{item.updated_at}</p></div>
                                        <div><h4 className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ui-fg-muted)] mb-1.5">{zh ? '指标 ID' : 'METRIC ID'}</h4><p className="text-xs font-mono text-[var(--ui-fg-muted)] uppercase">{item.id}</p></div>
                                      </div>
                                    </div>
                                    <div className="bg-white/40 backdrop-blur-sm p-5 rounded-2xl border border-black/[0.03] space-y-4 shadow-sm">
                                      <div className="flex items-center justify-between">
                                        <h4 className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ui-fg-muted)]">{item.script_id ? (zh ? '自动化采集脚本源代码' : 'AUTOMATED SCRIPT SOURCE') : (zh ? '数据采集与指令' : 'ACQUISITION & COMMAND')}</h4>
                                        <div className="flex gap-2">
                                          {item.oid && <ActionButton icon={copiedId === oidKey ? Check : Copy} variant={copiedId === oidKey ? 'success' : 'accent'} type="button" onClick={e => { e.stopPropagation(); copyToClipboard(item.oid, oidKey); }} title={zh ? '点击复制 OID' : 'Click to copy OID'}>{copiedId === oidKey ? <span>{zh ? '已复制' : 'Copied'}</span> : <span className="font-mono tracking-tight">OID: {item.oid}</span>}</ActionButton>}
                                          <span className="px-2.5 py-1 rounded-lg bg-cyan-600 text-white text-[11px] font-bold shadow-sm">{item.method}</span>
                                        </div>
                                      </div>
                                      <div className="bg-[#00172d] p-4 rounded-xl border border-white/5 relative overflow-hidden shadow-inner">
                                        <div className="absolute top-0 right-0 w-24 h-24 bg-cyan-500/5 rounded-full -translate-y-1/2 translate-x-1/2 blur-2xl" />
                                        <div className="relative">
                                          <code className="text-[11px] text-cyan-300 font-mono whitespace-pre-wrap break-all relative z-10 block pr-24 leading-relaxed">{codeText}</code>
                                          <ActionButton icon={copiedId === cmdKey ? Check : Copy} variant={copiedId === cmdKey ? 'success' : 'accent'} type="button" onClick={e => { e.stopPropagation(); copyToClipboard(codeText, cmdKey); }} title={zh ? '复制代码' : 'Copy code'} className="absolute right-0 top-0 z-20">
                                            <span>{copiedId === cmdKey ? (zh ? '已复制' : 'Copied') : (zh ? '复制' : 'Copy')}</span>
                                          </ActionButton>
                                        </div>
                                      </div>
                                    </div>
                                  </div>
                                </motion.div>
                              </td>
                            </tr>
                          )}
                        </AnimatePresence>
                      </React.Fragment>
                    );
                  })}
                </tbody>
              </DataTable>
            )}
          </div>
          <Pagination currentPage={currentPage} totalItems={totalItems} itemsPerPage={pageSize} onPageChange={setCurrentPage} onItemsPerPageChange={s => { setPageSize(s); setCurrentPage(1); }} language={language} alwaysVisible />
        </div>
        <InspectionItemDetailsDialog item={detailItemId ? items.find(c => c.id === detailItemId) || null : null} language={language} scripts={scripts} copiedId={copiedId} onCopy={copyToClipboard} onClose={() => setDetailItemId(null)} onEdit={item => { setDetailItemId(null); setExpandedId(item.id); setEditingId(item.id); setForm({ ...item, threshold_direction: item.threshold_direction || 'above' }); }} />
      </div>
    </div>
  );
};

export default InspectionItemsTab;
