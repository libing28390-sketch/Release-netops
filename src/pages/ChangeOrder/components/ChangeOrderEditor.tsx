import { DataTable } from '../../../components/DataTable';
import React, { useState, useEffect, useMemo, useRef } from 'react';
import { X, XCircle, Plus, Search, RefreshCw, CheckCircle2, Shield, ChevronDown, Save, AlertTriangle, ClipboardCheck } from 'lucide-react';
import { motion } from 'motion/react';
import DateTimePicker from '../../../components/DateTimePicker';
import type { User as UserOption, SessionUser } from '../../../types';
import type { ChangeOrder, ScenarioTemplate, PlatformMeta, ScenarioPhasePreview } from '../types';
import { ORDER_TYPE_META, PRIORITY_META, RISK_META } from '../constants';
import { getControlSheetMirrorConflicts } from '../controlSheetSync';
import {
  riskLabel, variableLabel, getVariableHelpText, scenarioTemplateVariables, resolveChangeTemplateId,
  buildLocalTemplatePreview, getImplementerConflictRole, parseRollbackCommands,
  serializeRollbackCommands, getMissingChangeOrderControlSheetFields,
} from '../helpers';
import { TableActionCell, TableActionHeader } from '../../../components/ui/TableActionColumn';
import { ActionButton, ActionIconButton } from '../../../components/ui/ActionIconButton';
import { FormActionBar, FormSection } from '../../../components/ui/FormLayout';
import { SelectField, TextField } from '../../../components/ui/FormField';

interface Props {
  language: string;
  currentUser: SessionUser;
  users: UserOption[];
  platforms: Record<string, PlatformMeta>;
  editingOrder: ChangeOrder | null;
  form: any;
  setForm: React.Dispatch<React.SetStateAction<any>>;
  saving: boolean;
  handleSave: () => void;
  handleSaveDraft: () => void;
  closeEditor: (forceClose?: boolean) => void;
  commandMode: 'manual' | 'template';
  setCommandMode: (mode: 'manual' | 'template') => void;
  selectedScenarioId: string;
  setSelectedScenarioId: React.Dispatch<React.SetStateAction<string>>;
  selectedScenarioPlatform: string;
  setSelectedScenarioPlatform: React.Dispatch<React.SetStateAction<string>>;
  templateVariables: Record<string, string>;
  setTemplateVariables: React.Dispatch<React.SetStateAction<Record<string, string>>>;
  scenarioOptions: ScenarioTemplate[];
  findMatchingPlatform: (devicePlatform: string, platforms: string[] | Record<string, any>) => string | undefined;
  toConfigTemplateScenarioId: (id: string) => string;
  fromConfigTemplateScenarioId: (id: string) => string;
  isConfigTemplateScenarioId: (id: string) => boolean;
  showToast: (msg: string, type?: 'success' | 'error') => void;
  authHeaders: (withJson?: boolean) => Record<string, string>;
}

const FEATURE_CONTROL_SHEET = true;
const MAX_SCHEDULE_SPAN_MS = 14 * 24 * 60 * 60 * 1000;
const SELECT_CLS = 'w-full px-3 py-2.5 text-sm border border-black/10 rounded-xl outline-none focus:border-[#00bceb]/40 bg-white text-black';
const getScenarioPlatforms = (s: ScenarioTemplate | null) =>
  s ? (s.supported_platforms?.length ? s.supported_platforms : Object.keys(s.platform_phases || {})) : [];

export const ChangeOrderEditor: React.FC<Props> = ({
  language, currentUser, users, platforms, editingOrder, form, setForm, saving,
  handleSave, handleSaveDraft, closeEditor, commandMode, setCommandMode,
  selectedScenarioId, setSelectedScenarioId, selectedScenarioPlatform, setSelectedScenarioPlatform,
  templateVariables, setTemplateVariables, scenarioOptions, findMatchingPlatform,
  fromConfigTemplateScenarioId, isConfigTemplateScenarioId, showToast, authHeaders,
}) => {
  const zh = language === 'zh';
  const implementerId = String(form.control_sheet?.implementer_id || '').trim();
  const missingControlSheetFields = useMemo(() => getMissingChangeOrderControlSheetFields(form.control_sheet), [form.control_sheet]);
  const assignmentIds = {
    co_reviewer: String(form.control_sheet?.co_reviewer_id || '').trim(),
    business_confirmer: String(form.control_sheet?.business_confirmer_id || '').trim(),
    initial_reviewer: String(form.assigned_initial_reviewer_id || '').trim(),
    final_approver: String(form.assigned_final_approver_id || '').trim(),
  };
  const excludedImplementerIds = new Set(Object.values(assignmentIds).filter(Boolean));
  const assignmentConflict = getImplementerConflictRole(implementerId, assignmentIds);
  const [mirrorConfirmationChecked, setMirrorConfirmationChecked] = useState(false);
  const mirrorPrimaryValues = useMemo(() => ({
    scheduledStart: String(form.scheduled_start || ''),
    scheduledEnd: String(form.scheduled_end || ''),
    targetIps: (form.target_devices || []).map((d: any) => String(d.ip_address || '')).filter(Boolean),
    rollbackPlan: String(form.rollback_plan || ''),
  }), [form.scheduled_start, form.scheduled_end, form.target_devices, form.rollback_plan]);
  const mirrorConflicts = useMemo(() => getControlSheetMirrorConflicts(form.control_sheet, mirrorPrimaryValues), [form.control_sheet, mirrorPrimaryValues]);
  const hasUnconfirmedMirrorConflicts = FEATURE_CONTROL_SHEET && mirrorConflicts.length > 0 && !mirrorConfirmationChecked;
  const controlSheetMirrorFingerprint = JSON.stringify([
    form.control_sheet?.change_time_start, form.control_sheet?.change_time_end,
    form.control_sheet?.device_ips, form.control_sheet?.rollback_plan,
  ]);
  useEffect(() => { setMirrorConfirmationChecked(false); }, [mirrorPrimaryValues, controlSheetMirrorFingerprint]);

  const [commandInput, setCommandInput] = useState('');
  const [rollbackCommandInput, setRollbackCommandInput] = useState('');
  const [deviceKeyword, setDeviceKeyword] = useState('');
  const [deviceOptions, setDeviceOptions] = useState<any[]>([]);
  const [deviceLoading, setDeviceLoading] = useState(false);
  const [showDevicePicker, setShowDevicePicker] = useState(false);
  const [selectedInventoryDevices, setSelectedInventoryDevices] = useState<any[]>([]);
  const [showControlSheet, setShowControlSheet] = useState(false);
  const [scenarioSearch, setScenarioSearch] = useState('');
  const [isDropdownOpen, setIsDropdownOpen] = useState(false);
  const [templatePreview, setTemplatePreview] = useState<ScenarioPhasePreview | null>(null);
  const [templatePreviewLoading, setTemplatePreviewLoading] = useState(false);
  const [templatePreviewError, setTemplatePreviewError] = useState('');
  const [precheckErrors, setPrecheckErrors] = useState<string[]>([]);
  const [precheckSuccess, setPrecheckSuccess] = useState(false);
  const [precheckLoading, setPrecheckLoading] = useState(false);
  const dropdownRef = useRef<HTMLDivElement>(null);
  const previewAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    const onOutside = (e: MouseEvent) => { if (dropdownRef.current && !dropdownRef.current.contains(e.target as Node)) setIsDropdownOpen(false); };
    document.addEventListener('mousedown', onOutside);
    return () => document.removeEventListener('mousedown', onOutside);
  }, []);

  const devicePlatforms = useMemo(
    () => [...new Set((form.target_devices || []).map((d: any) => d.platform).filter(Boolean))] as string[],
    [form.target_devices],
  );
  const selectedScenario = useMemo(() => scenarioOptions.find((i) => i.id === selectedScenarioId) || null, [scenarioOptions, selectedScenarioId]);
  const selectedScenarioPlatforms = useMemo(() => {
    const all = getScenarioPlatforms(selectedScenario);
    if (!devicePlatforms.length) return all;
    const filtered = all.filter((p) => devicePlatforms.some((dp) => findMatchingPlatform(dp, [p])));
    return filtered.length > 0 ? filtered : all;
  }, [selectedScenario, devicePlatforms, findMatchingPlatform]);
  const selectedScenarioVariables = useMemo(
    () => scenarioTemplateVariables(selectedScenario, () => platforms[selectedScenarioPlatform]?.vendor),
    [selectedScenario, selectedScenarioPlatform, platforms],
  );
  const resolvedTemplateId = useMemo(
    () => resolveChangeTemplateId(selectedScenarioId, selectedScenario, () => platforms[selectedScenarioPlatform]?.vendor, isConfigTemplateScenarioId, fromConfigTemplateScenarioId),
    [selectedScenarioId, selectedScenario, selectedScenarioPlatform, platforms, isConfigTemplateScenarioId, fromConfigTemplateScenarioId],
  );
  const filteredScenarioOptions = useMemo(() => {
    const q = scenarioSearch.trim().toLowerCase();
    const byPlatform = devicePlatforms.length
      ? scenarioOptions.filter((i) => devicePlatforms.every((dp) => Boolean(findMatchingPlatform(dp, i.supported_platforms || []))))
      : scenarioOptions;
    if (!q) return byPlatform;
    return byPlatform.filter((i) => i.name.toLowerCase().includes(q) || (i.name_zh && i.name_zh.toLowerCase().includes(q)) || (i.category && i.category.toLowerCase().includes(q)));
  }, [scenarioOptions, scenarioSearch, devicePlatforms, findMatchingPlatform]);
  const templateMissingRequired = useMemo(
    () => selectedScenarioVariables.filter((i) => i.required && !String(templateVariables[i.key] ?? '').trim()).map((i) => variableLabel(i, language)),
    [selectedScenarioVariables, templateVariables, language],
  );

  useEffect(() => {
    if (commandMode !== 'template') return;
    if (!selectedScenario) { setTemplatePreview(null); setTemplatePreviewError(''); return; }
    setSelectedScenarioPlatform((cur) => (cur && selectedScenarioPlatforms.includes(cur) ? cur : (selectedScenario.default_platform || selectedScenarioPlatforms[0] || '')));
    setTemplateVariables((cur) => {
      const next: Record<string, string> = {};
      selectedScenarioVariables.forEach((i) => { next[i.key] = String(cur[i.key] ?? ''); });
      return next;
    });
  }, [commandMode, selectedScenario, selectedScenarioPlatforms, selectedScenarioVariables, setSelectedScenarioPlatform, setTemplateVariables]);

  useEffect(() => {
    if (commandMode !== 'template' || !selectedScenario) return;
    if (selectedScenarioPlatforms.length === 1 && selectedScenarioPlatform !== selectedScenarioPlatforms[0]) setSelectedScenarioPlatform(selectedScenarioPlatforms[0]);
    else if (devicePlatforms.length > 0 && !selectedScenarioPlatform) {
      const matched = selectedScenarioPlatforms.find((p) => devicePlatforms.some((dp) => findMatchingPlatform(dp, [p])));
      if (matched) setSelectedScenarioPlatform(matched);
    } else if (!selectedScenarioPlatform) {
      const def = selectedScenario.default_platform || selectedScenarioPlatforms[0];
      if (def) setSelectedScenarioPlatform(def);
    }
  }, [selectedScenarioId, commandMode, selectedScenario, selectedScenarioPlatform, selectedScenarioPlatforms, devicePlatforms, findMatchingPlatform, setSelectedScenarioPlatform]);

  useEffect(() => {
    if (commandMode !== 'template' || selectedScenarioId || !devicePlatforms.length) return;
    const matched = scenarioOptions.find((s) => getScenarioPlatforms(s).some((p) => findMatchingPlatform(devicePlatforms[0], [p])));
    if (!matched) return;
    setSelectedScenarioId(matched.id);
    const mp = findMatchingPlatform(devicePlatforms[0], getScenarioPlatforms(matched));
    if (mp) setSelectedScenarioPlatform(mp);
  }, [commandMode, selectedScenarioId, devicePlatforms, scenarioOptions, setSelectedScenarioId, setSelectedScenarioPlatform, findMatchingPlatform]);

  const effectivePreview = useMemo(() => {
    if (templatePreviewError) return null;
    if (templatePreview) return templatePreview;
    return buildLocalTemplatePreview(selectedScenario, selectedScenarioPlatform || selectedScenarioPlatforms[0] || '', templateVariables);
  }, [templatePreview, templatePreviewError, selectedScenarioPlatform, selectedScenarioPlatforms, selectedScenario, templateVariables]);

  const postValidate = async (scenarioId: string, platform: string, signal?: AbortSignal) => {
    const resp = await fetch('/api/change-orders/validate', {
      method: 'POST', headers: authHeaders(true), signal,
      body: JSON.stringify({ scenario_id: scenarioId, source_kind: selectedScenario?.source_kind || 'scenario', platform, variables: templateVariables, target_devices: form.target_devices }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(String(data.detail || resp.statusText || 'Validation request failed'));
    return data;
  };

  const fetchTemplatePreview = async () => {
    previewAbortRef.current?.abort();
    const effPlatform = selectedScenarioPlatform || selectedScenarioPlatforms[0] || '';
    if (commandMode !== 'template' || !selectedScenarioId || !effPlatform) { setTemplatePreview(null); return; }
    const controller = new AbortController();
    previewAbortRef.current = controller;
    setTemplatePreviewLoading(true); setTemplatePreviewError('');
    try {
      const targetVendor = platforms[effPlatform]?.vendor;
      let resolvedId = selectedScenarioId;
      if (isConfigTemplateScenarioId(selectedScenarioId)) {
        const baseId = fromConfigTemplateScenarioId(selectedScenarioId);
        const tpl = selectedScenario?.templates?.find((t) => t.vendor === targetVendor)
          || selectedScenario?.templates?.find((t) => t.vendor?.toLowerCase() === targetVendor?.toLowerCase())
          || selectedScenario?.templates?.[0];
        resolvedId = tpl ? tpl.id : baseId;
      }
      const data = await postValidate(resolvedId, effPlatform, controller.signal);
      if (controller.signal.aborted) return;
      if (!data.success) throw new Error(data.detail || data.message || 'Preview failed');
      if (data.valid) {
        setTemplatePreview({
          pre_check: Array.isArray(data.preview?.pre_check) ? data.preview.pre_check : [],
          execute: Array.isArray(data.preview?.execute) ? data.preview.execute : [],
          post_check: Array.isArray(data.preview?.post_check) ? data.preview.post_check : [],
          rollback: Array.isArray(data.preview?.rollback) ? data.preview.rollback : [],
        });
        setTemplatePreviewError('');
      } else {
        setTemplatePreview(null);
        setTemplatePreviewError(data.errors?.join(' \n ') || (zh ? '模板参数校验未通过' : 'Template validation failed'));
      }
    } catch (error) {
      if (controller.signal.aborted) return;
      setTemplatePreview(null);
      setTemplatePreviewError(error instanceof Error ? error.message : (zh ? '模板预览失败' : 'Template preview failed'));
    } finally {
      if (previewAbortRef.current === controller) {
        previewAbortRef.current = null;
        setTemplatePreviewLoading(false);
      }
    }
  };

  useEffect(() => {
    if (commandMode !== 'template' || !selectedScenarioId) {
      previewAbortRef.current?.abort();
      setTemplatePreview(null); setTemplatePreviewError('');
      return;
    }
    const timer = setTimeout(() => { void fetchTemplatePreview(); }, 300);
    return () => {
      clearTimeout(timer);
      previewAbortRef.current?.abort();
    };
  }, [commandMode, selectedScenarioId, selectedScenarioPlatform, templateVariables]);
  useEffect(() => { setPrecheckErrors([]); setPrecheckSuccess(false); }, [selectedScenarioId, selectedScenarioPlatform, templateVariables]);

  const runPrecheck = async () => {
    const effPlatform = selectedScenarioPlatform || selectedScenarioPlatforms[0] || '';
    if (!selectedScenarioId) { showToast(zh ? '请先选择配置模板' : 'Please select a config template', 'error'); return; }
    if (!effPlatform) { showToast(zh ? '无法确定目标平台' : 'Cannot determine target platform', 'error'); return; }
    setPrecheckLoading(true); setPrecheckErrors([]); setPrecheckSuccess(false);
    try {
      const data = await postValidate(resolvedTemplateId, effPlatform);
      if (data.success && data.valid) {
        setPrecheckSuccess(true);
        if (data.preview) setTemplatePreview(data.preview);
        showToast(zh ? '预检查通过，参数格式正确' : 'Precheck passed, parameters are valid');
      } else if (data.success) {
        setPrecheckErrors(data.errors || []);
        showToast(zh ? '预检查失败，请核对参数' : 'Precheck failed, please verify parameters', 'error');
      } else {
        setPrecheckErrors([data.detail || data.message || 'Validation failed']);
        showToast(zh ? '预检查失败' : 'Precheck failed', 'error');
      }
    } catch (e: any) {
      setPrecheckErrors([e.message || 'Validation request failed']);
      showToast(zh ? '请求预检查失败' : 'Precheck request failed', 'error');
    } finally { setPrecheckLoading(false); }
  };

  useEffect(() => {
    if (!showDevicePicker) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      setDeviceLoading(true);
      try {
        const params = new URLSearchParams({
          mode: 'light',
          page: '1',
          page_size: '12',
          include_counts: 'false',
        });
        if (deviceKeyword.trim()) params.set('search', deviceKeyword.trim());
        const res = await fetch(`/api/devices?${params}`, { headers: authHeaders(), signal: controller.signal });
        if (!res.ok) throw new Error('Failed to load devices');
        const data = await res.json();
        if (controller.signal.aborted) return;
        const rows = Array.isArray(data)
          ? data
          : (Array.isArray(data?.items) ? data.items : (Array.isArray(data?.data) ? data.data : []));
        setDeviceOptions(rows.map((d: any) => ({
          id: String(d.id || ''), hostname: String(d.hostname || ''), ip_address: String(d.ip_address || ''),
          platform: String(d.platform || ''), asset_tag: String(d.asset_tag || ''),
        })).filter((d: any) => d.hostname || d.ip_address).slice(0, 12));
      } catch {
        if (!controller.signal.aborted) setDeviceOptions([]);
      } finally {
        if (!controller.signal.aborted) setDeviceLoading(false);
      }
    }, 250);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [deviceKeyword, showDevicePicker]);

  const confirmSelectedDevice = () => {
    if (!selectedInventoryDevices.length) return;
    setForm((f: any) => {
      const nextList = [...f.target_devices];
      selectedInventoryDevices.forEach((dev) => {
        const next = { hostname: dev.hostname || '', ip_address: dev.ip_address || '', platform: dev.platform || '' };
        if (!nextList.some((x: any) => (x.ip_address && next.ip_address && x.ip_address === next.ip_address) || (x.hostname && next.hostname && x.hostname === next.hostname))) nextList.push(next);
      });
      return { ...f, target_devices: nextList };
    });
    const firstDev = selectedInventoryDevices[0];
    if (commandMode === 'template' && selectedScenario && firstDev?.platform) {
      const mp = findMatchingPlatform(firstDev.platform, getScenarioPlatforms(selectedScenario));
      if (mp) setSelectedScenarioPlatform(mp);
    }
    setSelectedInventoryDevices([]); setShowDevicePicker(false); setDeviceKeyword(''); setDeviceOptions([]);
  };

  const handleScheduleChange = (field: 'scheduled_start' | 'scheduled_end', v: string) => {
    const start = field === 'scheduled_start' ? v : form.scheduled_start;
    const end = field === 'scheduled_end' ? v : form.scheduled_end;
    if (v && start && end) {
      if (start >= end) showToast(field === 'scheduled_start' ? (zh ? '计划开始时间必须早于结束时间' : 'Start time must be earlier than end time') : (zh ? '计划结束时间必须晚于开始时间' : 'End time must be later than start time'), 'error');
      else if (new Date(end.replace(' ', 'T')).getTime() - new Date(start.replace(' ', 'T')).getTime() > MAX_SCHEDULE_SPAN_MS) showToast(zh ? '计划周期不能超过 2 周' : 'Duration cannot exceed 2 weeks', 'error');
    }
    setForm((f: any) => ({ ...f, [field]: v }));
  };

  const addCommand = () => { if (!commandInput.trim()) return; setForm((f: any) => ({ ...f, commands: [...f.commands, commandInput.trim()] })); setCommandInput(''); };
  const addRollbackCommand = () => {
    const next = rollbackCommandInput.trim();
    if (!next) return;
    setForm((f: any) => ({ ...f, rollback_plan: serializeRollbackCommands([...parseRollbackCommands(f.rollback_plan), next]) }));
    setRollbackCommandInput('');
  };
  const removeRollbackCommand = (idx: number) => setForm((f: any) => ({ ...f, rollback_plan: serializeRollbackCommands(parseRollbackCommands(f.rollback_plan).filter((_, i) => i !== idx)) }));
  const assignTemplateVariable = (key: string, value: string) => setTemplateVariables((cur) => ({ ...cur, [key]: value }));
  const platformLabel = (k: string) => {
    if (!k) return zh ? '未指定平台' : 'Unknown platform';
    const meta = platforms[k] || {};
    const base = meta.name || k;
    return [meta.icon, meta.vendor ? `${meta.vendor} · ${base}` : base].filter(Boolean).join(' ');
  };
  const updateControlSheet = (patch: Record<string, string>) => setForm((f: any) => ({ ...f, control_sheet: { ...f.control_sheet, ...patch } }));
  const rollbackCommands = parseRollbackCommands(form.rollback_plan);
  const allPickerSelected = deviceOptions.length > 0 && deviceOptions.every((dev) => selectedInventoryDevices.some((d) => d.id === dev.id));

  const renderCommandEditor = (opts: {
    id: string; label: string; value: string; setValue: (v: string) => void; onAdd: () => void;
    placeholder: string; addLabel: string; items: string[]; itemCls: string; onRemove: (i: number) => void;
    removeLabel?: (i: number) => string; removeTitle?: string; emptyText?: string;
  }) => (
    <div>
      <label htmlFor={opts.id} className="block text-xs font-semibold text-black/50 mb-1.5">{opts.label} <span className="text-rose-500">*</span></label>
      <div className="flex gap-2">
        <input id={opts.id} value={opts.value} onChange={(e) => opts.setValue(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); opts.onAdd(); } }} placeholder={opts.placeholder}
          className="min-w-0 flex-1 px-3 py-2 text-sm font-mono border border-black/10 rounded-xl outline-none focus:border-[#00bceb]/40 bg-white text-black" />
        <button type="button" aria-label={opts.addLabel} title={opts.addLabel} onClick={opts.onAdd} className="inline-flex min-h-[40px] min-w-[40px] shrink-0 items-center justify-center rounded-xl bg-[#00bceb]/10 px-3 py-2 text-sm font-medium text-[#00bceb] transition-all hover:bg-[#00bceb]/18 sm:min-h-0 sm:min-w-0"><Plus size={15} /></button>
      </div>
      {opts.items.length > 0 ? (
        <div className={`mt-2 bg-slate-900 rounded-xl p-3 font-mono text-xs leading-relaxed max-h-28 overflow-y-auto ${opts.itemCls}`}>
          {opts.items.map((cmd, i) => (
            <div key={`${i}-${cmd}`} className="flex items-center group">
              <span className="text-slate-500 select-none mr-2 w-4 text-right">{i + 1}</span>
              <span className="flex-1 break-all">{cmd}</span>
              <button type="button" aria-label={opts.removeLabel?.(i)} title={opts.removeTitle || (zh ? '移除命令' : 'Remove command')} onClick={() => opts.onRemove(i)} className="opacity-0 group-hover:opacity-100 text-slate-500 hover:text-rose-400 ml-2 transition-opacity"><X size={11} /></button>
            </div>
          ))}
        </div>
      ) : opts.emptyText && <p className="mt-2 text-[11px] text-black/40">{opts.emptyText}</p>}
    </div>
  );

  return (
    <motion.div key="change-order-editor-modal" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 10 }} className="order-first w-full mb-6">
      <motion.div initial={{ scale: 0.98, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} exit={{ scale: 0.98, opacity: 0 }} transition={{ type: 'spring', stiffness: 380, damping: 30 }}
        className="overflow-hidden rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] shadow-sm">
        <div className="flex items-center justify-between gap-3 border-b border-[var(--ui-border)] px-4 py-3 sm:px-5">
          <div className="min-w-0">
            <p className="text-[13px] font-semibold text-[var(--ui-fg)]">{zh ? '申请内容' : 'Request details'}</p>
            <p className="mt-0.5 text-[11px] text-[var(--ui-fg-muted)]">{zh ? '补全变更范围、实施方案和必填控制表。' : 'Set the scope, implementation plan, and required control sheet.'}</p>
          </div>
          <button type="button" aria-label={zh ? '关闭编辑器' : 'Close editor'} title={zh ? '关闭编辑器' : 'Close editor'} onClick={() => closeEditor()} className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-[var(--ui-fg-muted)] transition-colors hover:bg-[var(--ui-surface-muted)] hover:text-[var(--ui-fg)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)]"><X size={18} /></button>
        </div>
        <div className="space-y-4 bg-[var(--ui-canvas)] p-3 sm:p-4">
          {FEATURE_CONTROL_SHEET && mirrorConflicts.length > 0 && (
            <div role="alert" className="rounded-2xl border border-amber-500/25 bg-amber-500/[0.06] p-4">
              <div className="flex items-start gap-2.5">
                <AlertTriangle size={16} className="mt-0.5 shrink-0 text-amber-600" />
                <div className="min-w-0 flex-1">
                  <p className="text-xs font-semibold text-amber-900">{zh ? '控制表中的旧镜像值与工单正文不同' : 'Saved control sheet values differ from the order'}</p>
                  <p className="mt-1 text-[11px] text-amber-900/75">{zh ? '请核对差异并确认保存时以工单正文为准。' : 'Review the differences and confirm that the order remains the source of truth when saving.'}</p>
                  <div className="mt-3 space-y-2">
                    {mirrorConflicts.map((c) => {
                      const label = c.field === 'change_time' ? (zh ? '变更时间窗口' : 'Change window') : c.field === 'device_ips' ? (zh ? '涉及设备 IP' : 'Device IPs') : (zh ? '回退方案' : 'Rollback plan');
                      return (
                        <div key={c.field} className="grid gap-1 rounded-xl bg-white/70 px-3 py-2 sm:grid-cols-[120px_1fr_1fr] sm:gap-3">
                          <span className="text-[11px] font-semibold text-amber-950">{label}</span>
                          <span className="min-w-0 break-words text-[11px] text-amber-950/75"><span className="font-medium">{zh ? '控制表' : 'Control sheet'}: </span>{c.existingValue || '—'}</span>
                          <span className="min-w-0 break-words text-[11px] text-amber-950/75"><span className="font-medium">{zh ? '工单正文' : 'Order'}: </span>{c.primaryValue || '—'}</span>
                        </div>
                      );
                    })}
                  </div>
                  <label className="mt-3 inline-flex cursor-pointer items-start gap-2 text-xs font-medium text-amber-950">
                    <input type="checkbox" checked={mirrorConfirmationChecked} onChange={(e) => setMirrorConfirmationChecked(e.target.checked)} className="mt-0.5 h-4 w-4 rounded border-amber-700/30 text-amber-700 focus:ring-amber-600" />
                    <span>{zh ? '保存将以工单正文信息为准' : 'Save using the order body as the source of truth'}</span>
                  </label>
                </div>
              </div>
            </div>
          )}

          <FormSection title={zh ? '基本信息与范围' : 'Basics and scope'} description={zh ? '定义变更内容、时间窗口和目标设备。' : 'Set the change details, schedule, and target devices.'} className="rounded-xl" contentClassName="space-y-4">
            <TextField label={zh ? '工单标题 *' : 'Title *'} value={form.title} onChange={(value) => setForm((c: any) => ({ ...c, title: value }))} placeholder={zh ? '例如：核心交换机 VLAN 调整' : 'e.g. Core switch VLAN adjustment'} />
            <TextField label={zh ? '变更说明' : 'Change description'} value={form.description} onChange={(value) => setForm((c: any) => ({ ...c, description: value }))} placeholder={zh ? '描述变更内容和影响范围。' : 'Describe the change and its impact.'} multiline rows={3} />
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              {([
                ['order_type', zh ? '变更类型 *' : 'Change type *', ORDER_TYPE_META],
                ['priority', zh ? '优先级 *' : 'Priority *', PRIORITY_META],
                ['risk_level', zh ? '风险等级 *' : 'Risk level *', RISK_META],
              ] as const).map(([field, label, meta]) => (
                <SelectField key={field} label={label} language={zh ? 'zh' : 'en'} value={form[field]}
                  onChange={(value) => setForm((c: any) => ({ ...c, [field]: value, ...(field === 'order_type' && value !== 'emergency' ? { emergency_reason: '', emergency_review_owner_id: '', emergency_review_due_at: '' } : {}) }))}
                  options={Object.entries(meta).map(([k, m]) => ({ value: k, label: m.label[zh ? 'zh' : 'en'] }))} />
              ))}
            </div>
            {form.order_type === 'emergency' && (
              <section className="rounded-xl border border-amber-200 bg-amber-50/70 p-4" aria-label={zh ? '紧急变更复核信息' : 'Emergency change review'}>
                <div className="mb-3 flex items-start gap-2">
                  <AlertTriangle size={15} className="mt-0.5 shrink-0 text-amber-700" />
                  <div>
                    <h3 className="text-xs font-bold text-amber-900">{zh ? '紧急原因与事后复核' : 'Emergency reason and post-review'}</h3>
                    <p className="mt-1 text-[11px] leading-relaxed text-amber-800">{zh ? '紧急类型仍执行现有初审、终审和实施前验证。实施后由独立复核人登记结论。' : 'Emergency orders keep the existing review and pre-execution checks. An independent reviewer records the post-implementation outcome.'}</p>
                  </div>
                </div>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <label className="text-[11px] font-semibold text-amber-950 sm:col-span-2">{zh ? '紧急原因' : 'Emergency reason'} <span className="text-rose-600">*</span>
                    <textarea value={form.emergency_reason || ''} onChange={(e) => setForm((c: any) => ({ ...c, emergency_reason: e.target.value }))} maxLength={2000} rows={2} placeholder={zh ? '说明必须立即处理的故障或风险' : 'Explain the outage or risk requiring immediate action'} className="mt-1 w-full rounded-lg border border-amber-200 bg-white px-3 py-2 text-xs font-normal text-slate-800 outline-none focus:border-amber-400" />
                  </label>
                  <label className="text-[11px] font-semibold text-amber-950">{zh ? '事后复核人' : 'Post-review owner'} <span className="text-rose-600">*</span>
                    <select value={form.emergency_review_owner_id || ''} onChange={(e) => setForm((c: any) => ({ ...c, emergency_review_owner_id: e.target.value }))} className="mt-1 w-full rounded-lg border border-amber-200 bg-white px-3 py-2 text-xs font-normal text-slate-800 outline-none focus:border-amber-400">
                      <option value="">{zh ? '请选择独立复核人' : 'Select an independent reviewer'}</option>
                      {users.filter((p) => p.id !== currentUser.id && p.id !== form.control_sheet?.implementer_id).map((p) => <option key={p.id} value={p.id}>{p.username}</option>)}
                    </select>
                  </label>
                  <DateTimePicker label={zh ? '事后复核期限' : 'Post-review due'} value={form.emergency_review_due_at || ''} onChange={(v) => setForm((c: any) => ({ ...c, emergency_review_due_at: v }))} language={language} required />
                </div>
              </section>
            )}
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <DateTimePicker label={zh ? '计划开始时间' : 'Scheduled Start'} value={form.scheduled_start} onChange={(v) => handleScheduleChange('scheduled_start', v)} language={language} required />
              <DateTimePicker label={zh ? '计划结束时间' : 'Scheduled End'} value={form.scheduled_end} onChange={(v) => handleScheduleChange('scheduled_end', v)} language={language} required />
            </div>
            <div className="mt-4">
              <div className="flex flex-wrap items-center justify-between gap-3 mb-2">
                <label className="block text-xs font-semibold text-black/50">{zh ? '目标设备' : 'Target Devices'} <span className="text-rose-500">*</span></label>
                <button type="button" onClick={() => setShowDevicePicker(true)} className="min-h-9 rounded-lg bg-[var(--ui-accent)] px-3 py-1.5 text-[13px] font-semibold text-white transition-colors hover:bg-[var(--ui-accent-hover)]">{zh ? '从设备库选择' : 'Pick from inventory'}</button>
              </div>
              {form.target_devices.length > 0 && (
                <div className="mt-2 overflow-x-auto rounded-3xl border border-black/10 bg-slate-50">
                  <DataTable unstyled exportConfig={{ filename: 'change-order-target-devices', language: zh ? 'zh' : 'en', disabled: form.target_devices.length === 0 }} className="nx-data-table nx-data-table--compact text-left text-[13px]">
                    <thead><tr className="text-[12px] text-[var(--ui-fg-muted)]"><th className="px-3 py-2.5">{zh ? '管理地址' : 'Management address'}</th><th className="px-3 py-2.5">{zh ? '设备' : 'Device'}</th><th className="px-3 py-2.5">{zh ? '登录用户' : 'Login user'}</th><TableActionHeader className="px-3 py-2.5">{zh ? '操作' : 'Actions'}</TableActionHeader></tr></thead>
                    <tbody>
                      {form.target_devices.map((dev: any, i: number) => (
                        <tr key={i} className="border-t border-black/10">
                          <td className="px-3 py-2.5 font-mono text-[var(--ui-fg)]">{dev.ip_address || '—'}</td>
                          <td className="px-3 py-2.5 text-[var(--ui-fg)]">{dev.hostname || '—'}</td>
                          <td className="px-3 py-2.5 text-[var(--ui-fg-muted)]">{dev.username || currentUser.username || '—'}</td>
                          <TableActionCell className="px-3 py-2.5"><ActionIconButton icon={X} label={zh ? '移除目标设备' : 'Remove target device'} variant="danger" onClick={() => setForm((f: any) => ({ ...f, target_devices: f.target_devices.filter((_: any, j: number) => j !== i) }))} /></TableActionCell>
                        </tr>
                      ))}
                    </tbody>
                  </DataTable>
                </div>
              )}
            </div>
            {showDevicePicker && (
              <div className="mt-4 rounded-2xl border border-black/10 bg-white p-3.5 shadow-sm sm:rounded-3xl sm:p-5">
                <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
                  <div>
                    <p className="text-sm font-semibold text-black/75">{zh ? '选择目标设备' : 'Select target devices'}</p>
                    <p className="text-[11px] text-black/40 mt-1">{zh ? '搜索设备库（支持主机名/IP/管理IP/资产标签），选择设备后点击确认添加。' : 'Search inventory by hostname, IP, management IP or asset tag. Select a device and confirm to add.'}</p>
                  </div>
                  <button type="button" title={zh ? '关闭设备选择器' : 'Close device picker'} onClick={() => { setShowDevicePicker(false); setDeviceKeyword(''); }} className="text-black/50 hover:text-black"><X size={18} /></button>
                </div>
                <input type="search" title={zh ? '搜索设备清单' : 'Search inventory devices'} value={deviceKeyword} onChange={(e) => setDeviceKeyword(e.target.value)} placeholder={zh ? '搜索主机名 / IP / 管理IP / 资产标签' : 'Search hostname / IP / management IP / asset tag'} className="w-full px-3 py-2 text-sm border border-black/10 rounded-xl outline-none focus:border-[#00bceb]/40 bg-white text-black" />
                <div className="flex justify-between items-center mt-3">
                  <p className="text-xs font-semibold text-black/50">{zh ? '搜索结果' : 'Search Results'}</p>
                  {deviceOptions.length > 0 && (
                    <button type="button" className="text-xs font-semibold text-[#00bceb] hover:text-[#0096bd] transition-colors" onClick={() => {
                      const ids = deviceOptions.map((d) => d.id);
                      setSelectedInventoryDevices(allPickerSelected
                        ? selectedInventoryDevices.filter((d) => !ids.includes(d.id))
                        : [...selectedInventoryDevices, ...deviceOptions.filter((dev) => !selectedInventoryDevices.some((d) => d.id === dev.id))]);
                    }}>{allPickerSelected ? (zh ? '取消全选当前结果' : 'Deselect All Current') : (zh ? '全选当前结果' : 'Select All Current')}</button>
                  )}
                </div>
                <div className="mt-2 grid gap-4 xl:grid-cols-[1fr_250px]">
                  <div className="max-h-72 overflow-y-auto border border-black/10 rounded-3xl bg-slate-50">
                    {deviceLoading ? <div className="px-3 py-3 text-sm text-black/50">{zh ? '搜索中...' : 'Searching...'}</div>
                      : deviceOptions.length === 0 ? <div className="px-3 py-3 text-sm text-black/40">{zh ? '未找到匹配设备，请修改关键词或直接输入目标设备。' : 'No devices found, change search term or add manually.'}</div>
                        : deviceOptions.map((dev) => {
                          const isChecked = selectedInventoryDevices.some((d) => d.id === dev.id);
                          return (
                            <button key={`${dev.id}-${dev.ip_address}`} type="button" onClick={() => setSelectedInventoryDevices(isChecked ? selectedInventoryDevices.filter((d) => d.id !== dev.id) : [...selectedInventoryDevices, dev])}
                              className={`w-full px-4 py-3 text-left text-sm text-black/80 hover:bg-[#00bceb]/8 border-b last:border-b-0 border-black/10 transition-all ${isChecked ? 'bg-[#00bceb]/15' : ''}`}>
                              <div className="flex items-center gap-3 min-w-0">
                                <input type="checkbox" checked={isChecked} readOnly className="w-4 h-4 rounded text-[#06b6d4] focus:ring-[#06b6d4] border-black/20 shrink-0" />
                                <div className="min-w-0"><div className="truncate font-semibold text-sm text-black/85">{dev.hostname || (zh ? '未命名设备' : 'Unnamed')}</div><div className="truncate text-[11px] text-black/45 mt-0.5">{dev.asset_tag ? `${dev.asset_tag} · ` : ''}{dev.ip_address || '—'}</div></div>
                              </div>
                            </button>
                          );
                        })}
                  </div>
                  <div className="rounded-2xl border border-black/10 bg-slate-50 p-3 flex flex-col justify-between sm:rounded-3xl sm:p-4">
                    <div>
                      <p className="text-xs font-semibold text-black/50 mb-2">{zh ? '已勾选设备' : 'Selected devices'}</p>
                      {selectedInventoryDevices.length > 0 ? (
                        <div className="space-y-2 max-h-52 overflow-y-auto pr-1">
                          {selectedInventoryDevices.map((dev) => (
                            <div key={dev.id} className="flex justify-between items-center gap-2 rounded-xl border border-black/5 bg-white p-2.5">
                              <div className="min-w-0"><div className="truncate font-medium text-xs text-black/80">{dev.hostname || (zh ? '未命名' : 'Unnamed')}</div><div className="truncate text-[10px] text-black/40 mt-0.5">{dev.ip_address || '—'}</div></div>
                              <button type="button" onClick={(e) => { e.stopPropagation(); setSelectedInventoryDevices(selectedInventoryDevices.filter((d) => d.id !== dev.id)); }} className="p-1 hover:bg-black/5 rounded-lg transition-colors text-black/30 hover:text-rose-500"><X size={14} /></button>
                            </div>
                          ))}
                        </div>
                      ) : <div className="rounded-2xl border border-dashed border-black/10 bg-white/70 p-4 text-[11px] text-black/45">{zh ? '请勾选左侧列表中的一个或多个设备以确认添加到工单。' : 'Check one or more devices to add to the order.'}</div>}
                    </div>
                    {selectedInventoryDevices.length > 0 && (
                      <button type="button" onClick={confirmSelectedDevice} className="mt-3 w-full rounded-xl bg-[#06b6d4] px-3 py-2 text-sm font-semibold text-white hover:bg-[#0891b2] transition-all shadow-md shadow-[#06b6d4]/20">
                        {zh ? `确认添加 (${selectedInventoryDevices.length})` : `Add Selected (${selectedInventoryDevices.length})`}
                      </button>
                    )}
                  </div>
                </div>
              </div>
            )}
          </FormSection>

          <FormSection title={zh ? '机器命令与回退' : 'Machine commands and rollback'} description={zh ? '选择手工命令或模板生成命令；同时准备可执行的回退命令。' : 'Enter commands manually or generate them from a template, and prepare rollback commands.'} className="rounded-xl" contentClassName="space-y-4">
            <div className="rounded-2xl border border-black/8 bg-black/[0.015] p-3 sm:p-4">
              <div className="flex flex-wrap items-center justify-between gap-3 mb-3">
                <div><p className="text-xs font-semibold text-black/65">{zh ? '机器命令' : 'Machine Commands'}</p><p className="mt-1 text-[11px] text-black/40">{zh ? '填写需要在目标设备执行的命令。' : 'Commands to run on the target devices.'}</p></div>
                <div className="inline-flex rounded-xl bg-white p-1 ring-1 ring-black/8">
                  {([['manual', zh ? '手工命令' : 'Manual'], ['template', zh ? '模板场景' : 'Template']] as const).map(([mode, label]) => (
                    <button key={mode} type="button" onClick={() => setCommandMode(mode)} className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-all ${commandMode === mode ? 'bg-[#00bceb] text-white shadow-sm' : 'text-black/55 hover:bg-black/[0.04]'}`}>{label}</button>
                  ))}
                </div>
              </div>
              {commandMode === 'template' ? (
                <div className="space-y-4">
                  <div className="grid grid-cols-1 gap-4">
                    <div>
                      <label className="block text-xs font-semibold text-black/50 mb-1.5">{zh ? '变更模板场景' : 'Scenario Template'}</label>
                      <div ref={dropdownRef} className="relative w-full">
                        <div className="w-full px-3 py-2.5 text-sm border border-black/10 rounded-xl outline-none focus:border-[#00bceb]/40 bg-white flex items-center justify-between cursor-pointer select-none"
                          onClick={() => { setIsDropdownOpen(!isDropdownOpen); if (!isDropdownOpen) setScenarioSearch(''); }}>
                          <span className="text-black/85 truncate">{selectedScenario ? `${selectedScenario.icon ? `${selectedScenario.icon} ` : ''}${zh ? (selectedScenario.name_zh || selectedScenario.name) : selectedScenario.name}` : (zh ? '请选择一个配置模板' : 'Select a config template')}</span>
                          <ChevronDown className="w-4 h-4 text-black/45 shrink-0 transition-transform duration-200" style={{ transform: isDropdownOpen ? 'rotate(180deg)' : 'none' }} />
                        </div>
                        {isDropdownOpen && (
                          <div className="absolute z-50 w-full mt-1 bg-white border border-black/10 rounded-xl shadow-lg max-h-60 overflow-hidden flex flex-col">
                            <div className="p-2 border-b border-black/5 flex items-center gap-2 bg-black/[0.01]">
                              <Search className="w-3.5 h-3.5 text-black/40 shrink-0" />
                              <input type="text" value={scenarioSearch} onChange={(e) => setScenarioSearch(e.target.value)} placeholder={zh ? '搜索模板场景...' : 'Search templates...'} className="w-full text-xs outline-none bg-transparent py-1 border-none focus:ring-0 text-black/80" onClick={(e) => e.stopPropagation()} autoFocus />
                              {scenarioSearch && <button type="button" onClick={(e) => { e.stopPropagation(); setScenarioSearch(''); }} aria-label={zh ? '清空搜索' : 'Clear search'} className="search-clear-button"><X className="w-3.5 h-3.5" /></button>}
                            </div>
                            <div className="overflow-y-auto flex-1 max-h-48 py-1">
                              {filteredScenarioOptions.length > 0 ? filteredScenarioOptions.map((s) => (
                                <div key={s.id} onClick={() => { setSelectedScenarioId(s.id); setIsDropdownOpen(false); setScenarioSearch(''); }}
                                  className={`px-3 py-2 text-xs flex items-center justify-between cursor-pointer select-none transition-colors ${s.id === selectedScenarioId ? 'bg-[#00bceb]/10 text-[#00bceb] font-semibold' : 'text-black/80 hover:bg-black/[0.03]'}`}>
                                  <div className="truncate flex items-center gap-1.5">
                                    <span className="shrink-0">{s.icon || '📄'}</span>
                                    <div className="truncate"><span className="block truncate">{zh ? (s.name_zh || s.name) : s.name}</span>{s.category && <span className="block text-[10px] text-black/40 font-normal truncate mt-0.5">{s.category}</span>}</div>
                                  </div>
                                  {s.id === selectedScenarioId && <CheckCircle2 className="w-3.5 h-3.5 text-[#00bceb] shrink-0" />}
                                </div>
                              )) : <div className="px-3 py-4 text-xs text-black/40 text-center select-none">{zh ? '无匹配的模板场景' : 'No templates match'}</div>}
                            </div>
                          </div>
                        )}
                      </div>
                    </div>
                    {selectedScenario && selectedScenarioPlatforms.length > 1 && (
                      <div>
                        <label className="block text-xs font-semibold text-black/50 mb-1.5">{zh ? '适配平台' : 'Target Platform'}</label>
                        <div className="flex flex-wrap gap-2">
                          {selectedScenarioPlatforms.map((p) => (
                            <button key={p} type="button" onClick={() => setSelectedScenarioPlatform(p)} className={`px-3 py-1.5 rounded-xl text-xs font-medium transition-all ${selectedScenarioPlatform === p ? 'bg-[#00bceb] text-white shadow-sm' : 'bg-white text-black/55 ring-1 ring-black/8 hover:bg-black/[0.02]'}`}>{platformLabel(p)}</button>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                  {selectedScenario && (
                    <>
                      <div className="rounded-2xl border border-[#00bceb]/15 bg-[#00bceb]/[0.04] px-4 py-4">
                        <div className="flex items-start justify-between gap-3">
                          <div><p className="text-sm font-semibold text-black/80">{zh ? (selectedScenario.name_zh || selectedScenario.name) : selectedScenario.name}</p><p className="mt-1 text-xs text-black/45">{zh ? (selectedScenario.description_zh || selectedScenario.description || '') : (selectedScenario.description || '')}</p></div>
                          <span className={`shrink-0 rounded-full px-2.5 py-1 text-[10px] font-semibold ${RISK_META[selectedScenario.risk || form.risk_level]?.color || 'text-slate-600'} bg-white ring-1 ring-black/8`}>{riskLabel(selectedScenario.risk || form.risk_level, language)}</span>
                        </div>
                      </div>
                      {selectedScenarioVariables.length > 0 ? (
                        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                          {selectedScenarioVariables.map((v) => {
                            const hint = v.platform_hints?.[selectedScenarioPlatform] || v.placeholder || '';
                            const helpText = getVariableHelpText(v.key, selectedScenarioPlatform, zh);
                            const vLabel = variableLabel(v, language);
                            return (
                              <div key={v.key} className={v.type === 'textarea' ? 'sm:col-span-2' : ''}>
                                <label className="block text-xs font-semibold text-black/50 mb-1.5">{vLabel}{v.required && <span className="text-rose-500 ml-1">*</span>}</label>
                                {v.type === 'textarea'
                                  ? <textarea title={vLabel} value={templateVariables[v.key] || ''} onChange={(e) => assignTemplateVariable(v.key, e.target.value)} placeholder={hint} rows={3} className={`${SELECT_CLS} resize-none font-mono text-xs`} />
                                  : v.type === 'select'
                                    ? <select title={vLabel} value={templateVariables[v.key] || ''} onChange={(e) => assignTemplateVariable(v.key, e.target.value)} className={SELECT_CLS}><option value="">{zh ? '请选择' : 'Select'}</option>{(v.options || []).map((o) => <option key={o} value={o}>{o}</option>)}</select>
                                    : <input type={v.type === 'number' ? 'number' : 'text'} title={vLabel} value={templateVariables[v.key] || ''} onChange={(e) => assignTemplateVariable(v.key, e.target.value)} placeholder={hint} className={SELECT_CLS} />}
                                {helpText && <p className="mt-1 text-[11px] text-black/40 font-medium leading-normal">{helpText}</p>}
                              </div>
                            );
                          })}
                        </div>
                      ) : selectedScenario.source_kind === 'config_template' && (
                        <div className="px-4 py-3 bg-blue-50/50 border border-blue-100 rounded-xl text-xs text-blue-600 flex items-start gap-2">
                          <AlertTriangle className="w-3.5 h-3.5 mt-0.5" />
                          <div><p className="font-medium mb-1">{zh ? '未检测到变量' : 'No variables detected'}</p><p className="opacity-80 leading-relaxed">{zh ? '该模板目前为静态配置。如需添加交互入参，请在模板中使用 {{ 变量名 }} 语法。' : 'This template is currently static. Use {{ variable_name }} syntax in the template to add dynamic parameters.'}</p></div>
                        </div>
                      )}
                    </>
                  )}
                  {templateMissingRequired.length > 0 && (
                    <motion.div initial={{ opacity: 0, y: -10 }} animate={{ opacity: 1, y: 0 }} className="flex items-start gap-3 rounded-lg border border-[var(--ui-warning)]/30 bg-[var(--ui-warning-subtle)] p-3 text-[13px] text-[var(--ui-warning)]">
                      <AlertTriangle size={14} className="mt-0.5 shrink-0" />
                      <div className="flex-1 space-y-1.5">
                        <p className="font-semibold leading-none">{zh ? '待补充必填变量' : 'Missing Required Variables'}</p>
                        <p className="mt-1 leading-5 text-[12px]">{zh ? '请在上方表单中填写以下必填变量的值，否则无法进行下一步操作：' : 'Please fill in values for the following required variables above to proceed:'}</p>
                        <div className="flex flex-wrap gap-1.5 pt-1">{templateMissingRequired.map((name, i) => <span key={i} className="inline-flex items-center rounded-md border border-[var(--ui-warning)]/30 px-2 py-0.5 font-mono text-[11px] font-medium">{name}</span>)}</div>
                      </div>
                    </motion.div>
                  )}
                  {templatePreviewError && (
                    <motion.div initial={{ opacity: 0, y: -10 }} animate={{ opacity: 1, y: 0 }} className="flex items-start gap-3 rounded-lg border border-[var(--ui-danger)]/30 bg-[var(--ui-danger-subtle)] p-3 text-[13px] text-[var(--ui-danger)]">
                      <XCircle size={14} className="mt-0.5 shrink-0" />
                      <div className="flex-1 space-y-1.5"><p className="font-semibold leading-none">{zh ? '模板渲染失败' : 'Template Rendering Failed'}</p><pre className="mt-2 whitespace-pre-wrap break-all rounded-md border border-[var(--ui-danger)]/30 bg-[var(--ui-surface)] p-2.5 font-mono text-[12px] leading-5">{templatePreviewError}</pre></div>
                    </motion.div>
                  )}
                  <div className="flex items-center gap-3">
                    <button type="button" onClick={runPrecheck} disabled={precheckLoading || !selectedScenarioId} className="inline-flex min-h-9 items-center gap-1.5 rounded-lg bg-[var(--ui-accent)] px-3.5 text-[13px] font-semibold text-white transition-colors hover:bg-[var(--ui-accent-hover)] disabled:cursor-not-allowed disabled:opacity-50">
                      {precheckLoading ? <RefreshCw size={12} className="animate-spin" /> : <Shield size={12} />}{zh ? '执行预检查' : 'Run Pre-check'}
                    </button>
                  </div>
                  {precheckErrors.length > 0 && (
                    <motion.div initial={{ opacity: 0, y: -10 }} animate={{ opacity: 1, y: 0 }} className="space-y-2.5 rounded-lg border border-[var(--ui-danger)]/30 bg-[var(--ui-danger-subtle)] p-3 text-[13px] text-[var(--ui-danger)]">
                      <div className="flex items-start gap-3"><XCircle size={14} className="shrink-0" /><div className="flex-1 pt-0.5"><p className="font-semibold leading-none">{zh ? '参数校验或模板错误' : 'Parameter Validation or Template Errors'}</p><p className="mt-1 text-[12px] leading-5">{zh ? '预检查未通过，请检查并修正以下问题：' : 'Pre-check failed. Please check and correct the following issues:'}</p></div></div>
                      <ul className="space-y-1.5 pl-9">{precheckErrors.map((err, i) => <li key={i} className="flex items-start gap-2 font-mono text-[12px] leading-5"><span className="w-1.5 h-1.5 rounded-full bg-rose-500/40 shrink-0 mt-1.5" /><span className="break-all">{err}</span></li>)}</ul>
                    </motion.div>
                  )}
                  {precheckSuccess && (
                    <motion.div initial={{ opacity: 0, scale: 0.98 }} animate={{ opacity: 1, scale: 1 }} className="flex items-start gap-3 rounded-lg border border-[var(--ui-success)]/30 bg-[var(--ui-success-subtle)] p-3 text-[13px] text-[var(--ui-success)]">
                      <CheckCircle2 size={14} className="mt-0.5 shrink-0" />
                      <div className="flex-1 space-y-1"><p className="font-semibold leading-none">{zh ? '预检查成功' : 'Pre-check Successful'}</p><p className="mt-1 leading-5 text-[12px]">{zh ? '所有参数校验均已通过，且已成功生成对应的可执行命令。' : 'All parameters have passed validation, and execution commands were generated successfully.'}</p></div>
                    </motion.div>
                  )}
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    {([['pre_check', zh ? '实施前检查' : 'Pre-check'], ['execute', zh ? '执行命令' : 'Execute'], ['post_check', zh ? '实施后检查' : 'Post-check'], ['rollback', zh ? '回退命令' : 'Rollback']] as Array<[keyof ScenarioPhasePreview, string]>).map(([key, title]) => {
                      const cmds = effectivePreview?.[key] || [];
                      return (
                        <div key={key} className="rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] p-3">
                          <div className="flex items-center justify-between gap-2 mb-2"><p className="text-[12px] font-semibold text-[var(--ui-fg-muted)]">{title}</p>{templatePreviewLoading && key === 'execute' && <RefreshCw size={13} className="animate-spin text-[var(--ui-fg-muted)]" />}</div>
                          <div className="max-h-40 overflow-y-auto whitespace-pre-wrap break-all rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface-muted)] p-3 font-mono text-[12px] leading-5 text-[var(--ui-fg)]">
                            {cmds.length > 0 ? cmds.map((cmd, idx) => <div key={`${key}-${idx}`}>{idx + 1}. {cmd}</div>) : <div className="text-[var(--ui-fg-subtle)]">{zh ? '暂无内容' : 'No commands'}</div>}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              ) : (
                <div className="space-y-4">
                  {renderCommandEditor({
                    id: 'change-order-execute-command', label: zh ? '添加执行命令' : 'Add execution command',
                    value: commandInput, setValue: setCommandInput, onAdd: addCommand,
                    placeholder: zh ? '输入命令后按 Enter 添加' : 'Type command and press Enter',
                    addLabel: zh ? '添加执行命令' : 'Add execution command', items: form.commands, itemCls: 'text-emerald-400',
                    onRemove: (i) => setForm((f: any) => ({ ...f, commands: f.commands.filter((_: any, j: number) => j !== i) })),
                  })}
                  {renderCommandEditor({
                    id: 'change-order-rollback-command', label: zh ? '添加回退命令' : 'Add rollback command',
                    value: rollbackCommandInput, setValue: setRollbackCommandInput, onAdd: addRollbackCommand,
                    placeholder: zh ? '输入回退命令后按 Enter 添加' : 'Type a rollback command and press Enter',
                    addLabel: zh ? '添加回退命令' : 'Add rollback command', items: rollbackCommands, itemCls: 'text-rose-300',
                    onRemove: removeRollbackCommand,
                    removeLabel: (i) => (zh ? `移除第 ${i + 1} 条回退命令` : `Remove rollback command ${i + 1}`),
                    removeTitle: zh ? '移除回退命令' : 'Remove rollback command',
                    emptyText: zh ? '尚未添加回退命令' : 'No rollback commands added yet',
                  })}
                </div>
              )}
            </div>
          </FormSection>

          {FEATURE_CONTROL_SHEET && (
            <FormSection title={zh ? '变更控制表' : 'Change control sheet'} description={zh ? '正式提交前请补全这些必填项；草稿可先保存。' : 'Complete these required fields before submission; you can save a draft first.'} className="rounded-xl" contentClassName="space-y-3">
              <button type="button" aria-expanded={showControlSheet} onClick={() => setShowControlSheet((v) => !v)}
                className="flex min-h-10 w-full flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface-muted)] px-3 py-2 text-left text-[12px] font-medium text-[var(--ui-fg)] hover:bg-[var(--ui-surface-emphasis)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)] sm:min-h-9 sm:flex-nowrap sm:gap-3 sm:py-0">
                <div className="flex min-w-0 items-center gap-2"><ClipboardCheck size={15} className="shrink-0 text-[var(--ui-fg-muted)]" /><span>{showControlSheet ? (zh ? '收起控制表字段' : 'Hide control sheet fields') : (zh ? '填写控制表字段' : 'Edit control sheet fields')}</span></div>
                <span className="flex shrink-0 items-center gap-2 text-[11px] text-[var(--ui-fg-muted)]">
                  <span className={`rounded-full border px-2 py-0.5 ${missingControlSheetFields.length ? 'border-[var(--ui-warning)]/35 bg-[var(--ui-warning-subtle)] text-[var(--ui-warning)]' : 'border-[var(--ui-success)]/35 bg-[var(--ui-success-subtle)] text-[var(--ui-success)]'}`}>
                    {missingControlSheetFields.length ? (zh ? `必填 · 待补全 ${missingControlSheetFields.length} 项` : `Required · ${missingControlSheetFields.length} remaining`) : (zh ? '必填 · 已完成' : 'Required · Complete')}
                  </span>
                  <ChevronDown size={14} className={`transition-transform ${showControlSheet ? 'rotate-180' : ''}`} />
                </span>
              </button>
              {showControlSheet && (
                <div className="space-y-4 border-t border-[var(--ui-border)] pt-4">
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                    <div>
                      <label className="block text-xs font-semibold text-black/50 mb-1.5">{zh ? '实施人' : 'Implementer'} <span className="text-rose-500">*</span></label>
                      <select title={zh ? '选择实施人' : 'Select implementer'} value={form.control_sheet.implementer_id} className={SELECT_CLS} onChange={(e) => {
                        const nextId = e.target.value;
                        const u = users.find((x) => String(x.id) === nextId);
                        const clearCo = Boolean(nextId && nextId === assignmentIds.co_reviewer);
                        const clearBiz = Boolean(nextId && nextId === assignmentIds.business_confirmer);
                        updateControlSheet({
                          implementer_id: nextId, implementer_username: u?.username || '',
                          ...(clearCo ? { co_reviewer_id: '', co_reviewer_username: '' } : {}),
                          ...(clearBiz ? { business_confirmer_id: '', business_confirmer_username: '' } : {}),
                        });
                        if (clearCo || clearBiz) showToast(zh ? '实施人与审核/业务确认角色不能由同一人承担，冲突选择已清除。' : 'The implementer must be separate from reviewers and the business confirmer. Conflicting selections were cleared.', 'error');
                      }}>
                        <option value="">{zh ? '请选择实施人' : 'Select implementer'}</option>
                        {users.filter((u) => u.role !== 'Viewer').map((u) => {
                          const cid = String(u.id);
                          const conflict = excludedImplementerIds.has(cid) && cid !== implementerId;
                          return <option key={u.id} value={cid} disabled={conflict}>{u.username}{u.group_name ? ` · ${u.group_name}` : ''}{conflict ? (zh ? '（已分配审核/确认角色）' : ' (assigned to a review/confirmation role)') : ''}</option>;
                        })}
                      </select>
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-black/50 mb-1.5">{zh ? '复核人（可选）' : 'Reviewer (optional)'}</label>
                      <select title={zh ? '选择复核人' : 'Select reviewer'} value={form.control_sheet.co_reviewer_id} className={SELECT_CLS} onChange={(e) => {
                        const u = users.find((x) => String(x.id) === e.target.value);
                        updateControlSheet({ co_reviewer_id: e.target.value, co_reviewer_username: u?.username || '' });
                      }}>
                        <option value="">{zh ? '不指定复核人' : 'No reviewer'}</option>
                        {users.filter((u) => (!u.status || String(u.status).toLowerCase() === 'active') && (!implementerId || String(u.id) !== implementerId)).map((u) => <option key={u.id} value={String(u.id)}>{u.username}{u.group_name ? ` · ${u.group_name}` : ''}</option>)}
                      </select>
                      <p className="mt-1 text-[11px] text-[var(--ui-fg-muted)]">{zh ? '实施完成后审核结果；正常关单，异常转原初审人。' : 'Reviews completed work; accept to close, or escalate abnormal results to the initial reviewer.'}</p>
                      {assignmentConflict === 'co_reviewer' && <p role="alert" className="mt-1 text-[10px] text-rose-700">{zh ? '复核人不能与实施人相同，请重新选择。' : 'The reviewer must differ from the implementer.'}</p>}
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-black/50 mb-1.5">{zh ? '业务确认人' : 'Business Confirmer'}</label>
                      <select title={zh ? '选择业务确认人' : 'Select business confirmer'} value={form.control_sheet.business_confirmer_id} className={SELECT_CLS} onChange={(e) => {
                        const u = users.find((x) => String(x.id) === e.target.value);
                        updateControlSheet({ business_confirmer_id: e.target.value, business_confirmer_username: u?.username || '' });
                      }}>
                        <option value="">{zh ? '默认由申请人确认' : 'Requester confirms by default'}</option>
                        {users.filter((u) => !implementerId || String(u.id) !== implementerId).map((u) => <option key={u.id} value={String(u.id)}>{u.username}{u.group_name ? ` · ${u.group_name}` : ''}</option>)}
                      </select>
                      <p className={`mt-1 text-[10px] ${assignmentConflict === 'business_confirmer' ? 'text-rose-700' : 'text-black/40'}`} role={assignmentConflict === 'business_confirmer' ? 'alert' : undefined}>
                        {assignmentConflict === 'business_confirmer' ? (zh ? '业务确认人不能与实施人相同，请重新选择。' : 'The business confirmer must differ from the implementer.') : (zh ? '业务验证可由申请人或此指定人员提交。' : 'Business verification may be submitted by the requester or this person.')}
                      </p>
                    </div>
                  </div>
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                    {([
                      ['pre_check', zh ? '变更前检查 *' : 'Pre-change checks *', zh ? '描述变更前需要执行的检查步骤。' : 'Describe the checks to perform before the change.'],
                      ['execution', zh ? '人工实施步骤说明 *' : 'Manual implementation steps *', zh ? '描述具体的实施操作步骤。' : 'Describe the implementation steps.', zh ? '描述需要人工执行的操作步骤。' : 'Describe steps that must be performed manually.'],
                      ['post_verify', zh ? '变更后技术验证 *' : 'Technical verification *', zh ? '描述变更后的技术验证方法和预期结果。' : 'Describe post-change technical checks and expected results.'],
                      ['business_verify', zh ? '业务验证 *' : 'Business verification *', zh ? '描述业务层面的验证方法和预期结果。' : 'Describe business-level verification and expected results.'],
                    ] as const).map(([key, label, placeholder, helperText]) => (
                      <TextField key={key} label={label} helperText={helperText} value={form.control_sheet[key]} placeholder={placeholder} multiline rows={3} onChange={(value) => updateControlSheet({ [key]: value })} />
                    ))}
                  </div>
                </div>
              )}
            </FormSection>
          )}
        </div>
        <FormActionBar sticky className="!justify-between gap-2 !px-3 !pb-[calc(0.75rem+var(--safe-bottom))] sm:!px-5">
          <p className="text-[11px] leading-4 text-[var(--ui-fg-muted)]">{zh ? '草稿不进入审核；正式提交按现有审核流程处理。' : 'Drafts do not start review; submission follows the existing approval flow.'}</p>
          <div className="flex w-full flex-wrap justify-end gap-2 sm:w-auto">
            <ActionButton size="sm" onClick={() => closeEditor()}>{zh ? '取消' : 'Cancel'}</ActionButton>
            <ActionButton size="sm" icon={Save} onClick={handleSaveDraft} disabled={saving || !form.title.trim() || hasUnconfirmedMirrorConflicts} title={hasUnconfirmedMirrorConflicts ? (zh ? '请先确认将以工单正文为准' : 'Confirm the order as the source of truth before saving') : undefined}>{zh ? '保存草稿' : 'Save draft'}</ActionButton>
            <ActionButton size="sm" variant="primary" icon={saving ? RefreshCw : CheckCircle2} iconClassName={saving ? 'animate-spin' : undefined}
              onClick={() => { setShowControlSheet(true); handleSave(); }}
              disabled={saving || !form.title.trim() || hasUnconfirmedMirrorConflicts || (commandMode === 'template' && !selectedScenarioId)}
              title={hasUnconfirmedMirrorConflicts ? (zh ? '请先确认将以工单正文为准' : 'Confirm the order as the source of truth before submitting') : commandMode === 'template' && !selectedScenarioId ? (zh ? '请先选择场景并填写必填变量' : 'Select a scenario and fill in all required variables') : undefined}>
              {editingOrder ? (zh ? '提交' : 'Submit') : (zh ? '创建工单' : 'Create order')}
            </ActionButton>
          </div>
        </FormActionBar>
      </motion.div>
    </motion.div>
  );
};
