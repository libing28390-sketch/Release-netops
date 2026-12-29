import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown, ChevronRight, Copy, Mail, Pencil, Plus, Power, PowerOff, RefreshCw, Save, Search, Shield, SlidersHorizontal, Trash2, Webhook } from 'lucide-react';
import TagConditionPicker, { countTagFilterConditions, hasTagFilterConditions, parseTagFilter, serializeTagFilter } from '../components/TagConditionPicker';
import type {
  AlertRuleHistoryItem, AlertRuleListResponse, AlertRuleNotificationGroup,
  AlertRuleScopeCatalog, AlertRuleScopeCatalogOption, AlertRuleScopeDevice, AlertRuleSettings,
} from '../types';
import PageHero from '../components/PageHero';
import { ActionButton, ActionIconButton, ActionIconGroup } from '../components/ui/ActionIconButton';
import { CrudModal } from '../components/ui/CrudModal';
import { MobileCard, MobileCardField, MobileCardList } from '../components/ui/MobileCardList';
import { TableExportMenu, type TableExportData } from '../components/ui/TableExportMenu';
import { VirtualDataTable, type VirtualColumnDef } from '../components/ui/VirtualDataTable';
import Pagination from '../components/Pagination';
import { severityBadgeClass } from '../components/shared';
import { authHeaders } from '../api/http';
import { useIsMobile } from '../hooks/useIsMobile';
import { copyTextWithFallback } from '../utils/clipboard';
import { fetchAllPaginatedItems } from '../utils/pagination';
import { buildAlertRulesExportData, getAlertRulesExportHeaders } from './alertRulesExport';
import {
  ALERT_SEVERITY_OPTIONS, alertInputClass, alertPanelClass, alertPrimaryButtonClass, alertSecondaryButtonClass,
  AlertPageCommonProps, alertRuleScopeSummary, buildEmptyRule, formatTs, metricTypeLabel,
  normalizeAlertRuleNotificationChannels, parseAlertCompositeScope, parseAlertScopeDeviceIds,
  parseAlertScopeIpValues, scopeMatchModeDescription, scopeMatchModeLabel, scopeTargetDescription,
  scopeTypeLabel, serializeAlertCompositeScope, serializeAlertScopeDeviceIds, severityLabel,
  toggleAlertNotificationChannel,
} from './alertManagementShared';

const METRIC_OPTIONS_LIST = [
  { value: 'cpu', zh: 'CPU 利用率', en: 'CPU Usage', cat: 'network', th: 90, sev: 'major' },
  { value: 'memory', zh: '内存利用率', en: 'Memory Usage', cat: 'network', th: 90, sev: 'major' },
  { value: 'interface_util', zh: '接口利用率', en: 'Interface Utilization', cat: 'network', th: 90, sev: 'major' },
  { value: 'interface_down', zh: '接口 DOWN', en: 'Interface Down', cat: 'network', th: null, sev: 'warning' },
  { value: 'interconnect_down', zh: '互联口 DOWN', en: 'Interconnect Down', cat: 'network', th: null, sev: 'major' },
  { value: 'snmp_unreachable', zh: 'SNMP 不可达', en: 'SNMP Unreachable', cat: 'network', th: null, sev: 'major' },
  { value: 'lldp_neighbor_lost', zh: 'LLDP 邻居丢失', en: 'LLDP Neighbor Lost', cat: 'network', th: null, sev: 'major' },
  { value: 'temperature_high', zh: '设备温度过高', en: 'Temperature High', cat: 'network', th: 75, sev: 'major' },
  { value: 'fan_failure', zh: '风扇故障', en: 'Fan Failure', cat: 'network', th: null, sev: 'critical' },
  { value: 'power_supply_failure', zh: '电源故障', en: 'Power Supply Failure', cat: 'network', th: null, sev: 'critical' },
  { value: 'interface_error_rate_high', zh: '接口错误率过高', en: 'Interface Error Rate High', cat: 'network', th: 2, sev: 'major' },
  { value: 'interface_flap', zh: '接口震荡', en: 'Interface Flapping', cat: 'network', th: null, sev: 'major' },
  { value: 'bgp_neighbor_down', zh: 'BGP 邻居 DOWN', en: 'BGP Neighbor Down', cat: 'network', th: null, sev: 'critical' },
  { value: 'ospf_neighbor_down', zh: 'OSPF 邻居异常', en: 'OSPF Neighbor Down', cat: 'network', th: null, sev: 'critical' },
  { value: 'bfd_session_down', zh: 'BFD 会话 DOWN', en: 'BFD Session Down', cat: 'network', th: null, sev: 'critical' },
  { value: 'ping_unreachable', zh: 'Ping 不可达', en: 'Ping Unreachable', cat: 'network', th: null, sev: 'critical' },
  { value: 'host_cpu', zh: '宿主机 CPU', en: 'Host CPU', cat: 'host', th: 75, sev: 'major' },
  { value: 'host_memory', zh: '宿主机内存', en: 'Host Memory', cat: 'host', th: 80, sev: 'major' },
  { value: 'host_disk', zh: '宿主机磁盘', en: 'Host Disk', cat: 'host', th: 80, sev: 'major' },
  { value: 'srv_cpu_load', zh: '服务器负载', en: 'Server CPU Load', cat: 'server', th: 75, sev: 'major' },
  { value: 'srv_cpu_util', zh: '服务器 CPU', en: 'Server CPU Util', cat: 'server', th: 75, sev: 'major' },
  { value: 'srv_iowait', zh: 'IO 等待', en: 'IO Wait', cat: 'server', th: 90, sev: 'major' },
  { value: 'srv_mem_avail', zh: '可用内存', en: 'Mem Available', cat: 'server', th: 80, sev: 'major' },
  { value: 'srv_swap', zh: '交换分区', en: 'Swap Usage', cat: 'server', th: 50, sev: 'major' },
  { value: 'srv_disk_util', zh: '磁盘利用率', en: 'Disk Utilization', cat: 'server', th: 80, sev: 'major' },
  { value: 'srv_disk_inode', zh: 'Inode 利用率', en: 'Inode Utilization', cat: 'server', th: 80, sev: 'major' },
  { value: 'srv_io_latency', zh: '磁盘延迟', en: 'Disk IO Latency', cat: 'server', th: 80, sev: 'major' },
  { value: 'srv_tcp_retrans', zh: 'TCP 重传', en: 'TCP Retransmission', cat: 'server', th: 2, sev: 'major' },
  { value: 'srv_tcp_conns', zh: '并发连接', en: 'TCP Connections', cat: 'server', th: 90, sev: 'major' },
  { value: 'srv_process_health', zh: '进程状态', en: 'Process Health', cat: 'server', th: null, sev: 'critical' },
] as const;

const METRIC_META = new Map<string, (typeof METRIC_OPTIONS_LIST)[number]>(METRIC_OPTIONS_LIST.map((m) => [m.value, m]));

const NOTIFICATION_CHANNEL_OPTIONS = [
  { value: 'feishu' as const, zh: 'Webhook', en: 'Webhook', icon: Webhook, titleZh: '通过已配置的 Webhook 发送告警', titleEn: 'Send alerts through the configured Webhook' },
  { value: 'email' as const, zh: '邮件', en: 'Email', icon: Mail, titleZh: '发送到已启用 SMTP 通道配置的收件目标', titleEn: 'Send to recipients configured on enabled SMTP channels' },
] as const;

const notificationChannelLabel = (channel: string, language: string) => {
  if (channel === 'workspace') return language === 'zh' ? '跟随全局' : 'Follow Global';
  const opt = NOTIFICATION_CHANNEL_OPTIONS.find((i) => i.value === channel);
  return opt ? (language === 'zh' ? opt.zh : opt.en) : channel;
};

const isHostMetric = (m: string) => m.startsWith('host_');
const isServerMetric = (m: string) => m.startsWith('srv_');

type ApprovalMethod = 'email' | 'mfa' | 'feishu';
interface Approver { id: string; username: string; role: string; tenant_id?: string; verification_methods?: string[]; }
type ApprovalStatus = 'idle' | 'sending' | 'sent' | 'verified';
interface TenantChannelInfo { id: string; label: string; configured: boolean; enabled: boolean; }

const APPROVAL_METHOD_LABELS: Record<ApprovalMethod, { zh: string; en: string; hintZh: string; hintEn: string }> = {
  email: {
    zh: '邮件验证码',
    en: 'Email Code',
    hintZh: '验证码将发送至审批人邮箱，5 分钟内有效。',
    hintEn: 'A verification code will be sent to the approver via email. Valid for 5 mins.',
  },
  mfa: {
    zh: 'MFA 动态口令',
    en: 'MFA TOTP',
    hintZh: '发起验证后，请输入审批人 MFA 验证器中的 6 位动态口令。',
    hintEn: 'After starting verification, enter the approver’s 6-digit MFA TOTP code.',
  },
  feishu: {
    zh: '飞书工作台',
    en: 'Feishu',
    hintZh: '验证码将发送至审批人的飞书工作台，5 分钟内有效。',
    hintEn: 'A verification code will be sent to the approver via Feishu. Valid for 5 mins.',
  },
};

function useApprovalFlow(language: string, showToast: AlertPageCommonProps['showToast']) {
  const L = <T,>(zh: T, en: T): T => (language === 'zh' ? zh : en);
  const [approver, setApprover] = useState('');
  const [method, setMethod] = useState<ApprovalMethod>('email');
  const [reason, setReason] = useState('');
  const [token, setToken] = useState('');
  const [code, setCode] = useState('');
  const [status, setStatus] = useState<ApprovalStatus>('idle');
  const [countdown, setCountdown] = useState(0);
  const [error, setError] = useState('');
  useEffect(() => { if (countdown <= 0) return; const t = window.setTimeout(() => setCountdown((c) => c - 1), 1000); return () => window.clearTimeout(t); }, [countdown]);
  const generationRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const reset = () => {
    generationRef.current += 1;
    abortRef.current?.abort();
    abortRef.current = null;
    setApprover(''); setMethod('email'); setReason(''); setToken(''); setCode(''); setStatus('idle'); setCountdown(0); setError('');
  };
  const request = async (payload: {
    approval_type: string;
    config_reason: string;
    device_hostname: string;
    operation_manifest: Record<string, unknown>;
    extra_fields: Record<string, unknown>;
    sentToast: string;
  }) => {
    if (!approver) return;
    const gen = generationRef.current;
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    setStatus('sending'); setError('');
    try {
      const r = await fetch('/api/config-approval/request', {
        method: 'POST',
        headers: authHeaders(true),
        body: JSON.stringify({ approver_username: approver, verification_method: method, command_preview: '', ...payload }),
        signal: ctrl.signal,
      });
      const j = await r.json();
      if (gen !== generationRef.current || ctrl.signal.aborted) return;
      if (r.ok && j.success) {
        setToken(j.approval_token); setStatus('sent'); setCountdown(300);
        showToast(payload.sentToast, 'success');
      } else {
        setStatus('idle'); setError(j.detail || j.message || 'Failed');
      }
    } catch {
      if (gen !== generationRef.current || ctrl.signal.aborted) return;
      setStatus('idle'); setError(L('发送验证码失败', 'Failed to send code'));
    }
  };
  const verify = async (approval_type: string, operation_manifest: Record<string, unknown>, verifiedToast: string) => {
    if (!token || !code) return;
    const gen = generationRef.current;
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      const r = await fetch('/api/config-approval/verify', {
        method: 'POST',
        headers: authHeaders(true),
        body: JSON.stringify({ approval_token: token, code, approval_type, operation_manifest }),
        signal: ctrl.signal,
      });
      const j = await r.json();
      if (gen !== generationRef.current || ctrl.signal.aborted) return;
      if (r.ok && j.success) {
        setStatus('verified'); showToast(verifiedToast, 'success');
      } else {
        setError(j.detail || j.message || 'Invalid code');
      }
    } catch {
      if (gen !== generationRef.current || ctrl.signal.aborted) return;
      setError(L('验证失败', 'Verification failed'));
    }
  };
  return { approver, setApprover, method, setMethod, reason, setReason, token, code, setCode, status, countdown, error, setError, reset, request, verify };
}

const ApprovalPanel: React.FC<{
  flow: ReturnType<typeof useApprovalFlow>;
  approvers: Approver[];
  language: string;
  tone: 'cyan' | 'rose';
  reasonLabel: string;
  reasonPlaceholder: string;
  verifiedText: string;
  onRequest: () => void;
  onVerify: () => void;
}> = ({ flow, approvers, language, tone, reasonLabel, reasonPlaceholder, verifiedText, onRequest, onVerify }) => {
  const L = <T,>(zh: T, en: T): T => (language === 'zh' ? zh : en);
  const selectedApprover = approvers.find((u) => u.username === flow.approver);
  const availableMethods: ApprovalMethod[] = useMemo(() => {
    const raw = selectedApprover?.verification_methods;
    const valid = (Array.isArray(raw) ? raw : []).filter(
      (m): m is ApprovalMethod => m === 'email' || m === 'mfa' || m === 'feishu',
    );
    return valid.length > 0 ? valid : ['email', 'mfa', 'feishu'];
  }, [selectedApprover]);
  useEffect(() => {
    if (selectedApprover && !availableMethods.includes(flow.method)) {
      flow.setMethod(availableMethods[0]);
    }
  }, [selectedApprover, availableMethods, flow]);
  const canSend = Boolean(flow.approver && flow.reason.trim() && !(flow.status === 'sent' && flow.countdown > 0));
  const btnCls = canSend
    ? (tone === 'rose' ? 'bg-rose-600 text-white hover:bg-rose-700 shadow-sm' : 'bg-[#164e63] text-white hover:bg-cyan-800 shadow-sm')
    : 'bg-black/5 text-black/35 cursor-not-allowed';
  if (flow.status === 'verified') {
    return (
      <div className="px-4 py-3 bg-emerald-50 border border-emerald-100 rounded-xl text-emerald-800 text-xs font-semibold flex items-center gap-2">
        <Check size={14} className="text-emerald-600" />{verifiedText}
      </div>
    );
  }
  const activeMethodMeta = APPROVAL_METHOD_LABELS[flow.method] || APPROVAL_METHOD_LABELS.email;
  return (
    <div className="space-y-3 text-xs">
      <div className={`grid grid-cols-1 gap-3 ${tone === 'cyan' ? 'md:grid-cols-2' : ''}`}>
        <label className="block text-slate-600">
          <span className="font-bold text-slate-700 block mb-1">{reasonLabel}</span>
          <input value={flow.reason} onChange={(e) => flow.setReason(e.target.value)} placeholder={reasonPlaceholder} className="w-full rounded-xl border border-black/10 bg-white px-3 py-2 outline-none focus:border-cyan-500" />
        </label>
        <label className="block text-slate-600">
          <span className="font-bold text-slate-700 block mb-1">{L('选择授权审批人', 'Select Approver')}</span>
          <div className="flex flex-wrap items-center gap-2">
            <select value={flow.approver} onChange={(e) => flow.setApprover(e.target.value)} disabled={flow.status === 'sent' || flow.status === 'sending'} className="min-w-0 flex-1 rounded-xl border border-black/10 bg-white px-3 py-2 outline-none disabled:bg-slate-50">
              <option value="">{L('选择审批人...', 'Select approver...')}</option>
              {approvers.map((u) => <option key={u.id} value={u.username}>{u.username}</option>)}
            </select>
            <button type="button" onClick={onRequest} disabled={!canSend || flow.status === 'sending'} className={`px-3.5 py-2 rounded-xl font-semibold whitespace-nowrap flex items-center gap-1.5 ${btnCls}`}>
              {flow.status === 'sending' ? <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                : flow.status === 'sent' && flow.countdown > 0 ? `${Math.floor(flow.countdown / 60)}:${String(flow.countdown % 60).padStart(2, '0')}`
                : flow.method === 'mfa' ? L('发起验证', 'Start MFA') : L('发送验证码', 'Send Code')}
            </button>
          </div>
        </label>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[11px] font-semibold text-slate-500">{L('验证方式', 'Verification Method')}</span>
        <div className="inline-flex flex-wrap items-center gap-1.5" role="radiogroup" aria-label={L('审批验证方式', 'Approval verification method')}>
          {availableMethods.map((m) => {
            const active = flow.method === m;
            return (
              <button
                key={m}
                type="button"
                role="radio"
                aria-checked={active}
                disabled={flow.status === 'sent' || flow.status === 'sending'}
                onClick={() => flow.setMethod(m)}
                className={`rounded-lg border px-2.5 py-1 text-[11px] font-semibold transition-colors disabled:opacity-60 ${active ? 'border-cyan-500 bg-cyan-50 text-cyan-800' : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'}`}
              >
                {L(APPROVAL_METHOD_LABELS[m].zh, APPROVAL_METHOD_LABELS[m].en)}
              </button>
            );
          })}
        </div>
      </div>
      {flow.status === 'sent' && (
        <div className="space-y-1.5 pt-2 border-t border-slate-100">
          <label className="text-[11px] text-slate-500 block">{flow.method === 'mfa' ? L('输入审批人的 6 位 MFA 动态口令', 'Enter approver’s 6-digit MFA code') : L('输入审批人收到的 6 位工单验证码', 'Enter 6-digit code sent to approver')}</label>
          <div className="flex items-center gap-2">
            <input value={flow.code} onChange={(e) => { flow.setCode(e.target.value.replace(/\D/g, '').slice(0, 6)); flow.setError(''); }} placeholder="000000" maxLength={6} className="w-32 tracking-[0.3em] text-center font-mono rounded-xl border border-black/10 py-2 text-sm outline-none focus:border-cyan-500" />
            <button type="button" onClick={onVerify} disabled={flow.code.length !== 6} className={`px-4 py-2 rounded-xl font-bold ${flow.code.length === 6 ? 'bg-emerald-600 text-white hover:bg-emerald-700' : 'bg-black/5 text-black/35 cursor-not-allowed'}`}>
              {L('验证', 'Verify')}
            </button>
          </div>
        </div>
      )}
      {flow.error && <p className="text-rose-600 text-xs flex items-center gap-1"><span>⚠️</span>{flow.error}</p>}
      <p className="text-[10px] text-slate-400">{L(activeMethodMeta.hintZh, activeMethodMeta.hintEn)}</p>
    </div>
  );
};

const ScopeCatalogCombobox: React.FC<{
  ariaLabel: string; language: string; onChange: (v: string) => void;
  options: AlertRuleScopeCatalogOption[]; placeholder: string; value: string; wrapperClassName?: string;
}> = ({ ariaLabel, language, onChange, options, placeholder, value, wrapperClassName = 'mt-1.5' }) => {
  const listboxId = useId();
  const rootRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const optionRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const isZh = language === 'zh';
  const matching = useMemo(() => {
    const q = value.trim().toLocaleLowerCase();
    const list = q ? options.filter((o) => o.value.toLocaleLowerCase().includes(q)) : options;
    return { items: list.slice(0, 8), total: list.length };
  }, [options, value]);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => { if (!rootRef.current?.contains(e.target as Node)) { setOpen(false); setActiveIndex(-1); } };
    document.addEventListener('pointerdown', onDown);
    return () => document.removeEventListener('pointerdown', onDown);
  }, [open]);
  useEffect(() => { if (activeIndex >= 0) optionRefs.current[activeIndex]?.scrollIntoView({ block: 'nearest' }); }, [activeIndex]);
  const selectOption = (opt: AlertRuleScopeCatalogOption) => { onChange(opt.value); setOpen(false); setActiveIndex(-1); inputRef.current?.focus(); };
  return (
    <div ref={rootRef} className={`relative ${wrapperClassName}`}>
      <input
        ref={inputRef} type="text" role="combobox" aria-label={ariaLabel} aria-autocomplete="list"
        aria-expanded={open} aria-controls={listboxId}
        aria-activedescendant={open && activeIndex >= 0 ? `${listboxId}-option-${activeIndex}` : undefined}
        value={value} placeholder={placeholder}
        onFocus={() => setOpen(true)}
        onChange={(e) => { onChange(e.target.value); setOpen(true); setActiveIndex(-1); }}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown') { e.preventDefault(); setOpen(true); setActiveIndex((c) => Math.min(c + 1, matching.items.length - 1)); }
          else if (e.key === 'ArrowUp') { e.preventDefault(); setOpen(true); setActiveIndex((c) => (c < 0 ? matching.items.length - 1 : Math.max(0, c - 1))); }
          else if (e.key === 'Enter' && open && activeIndex >= 0 && matching.items[activeIndex]) { e.preventDefault(); selectOption(matching.items[activeIndex]); }
          else if (e.key === 'Escape' && open) { e.preventDefault(); e.stopPropagation(); setOpen(false); setActiveIndex(-1); }
        }}
        className={`${alertInputClass} rounded-xl py-2.5 pl-3.5 pr-10 text-sm transition focus:border-cyan-500/60`}
      />
      <ChevronDown size={15} aria-hidden="true" className={`pointer-events-none absolute right-3.5 top-1/2 -translate-y-1/2 text-slate-400 transition-transform ${open ? 'rotate-180' : ''}`} />
      {open && (
        <div id={listboxId} role="listbox" aria-label={ariaLabel} className="absolute left-0 right-0 top-full z-[70] mt-1.5 overflow-hidden rounded-xl border border-slate-200/90 bg-white shadow-[0_16px_40px_rgba(15,23,42,0.16)] dark:border-white/10 dark:bg-slate-900">
          <div className="flex items-center justify-between gap-3 border-b border-slate-100 px-3.5 py-2 dark:border-white/10">
            <span className="text-[11px] font-semibold text-slate-500">{isZh ? 'CMDB 候选' : 'CMDB options'}</span>
            <span className="text-[10px] text-slate-400">{matching.total > 8 ? (isZh ? `显示 8 / ${matching.total} 项` : `Showing 8 of ${matching.total}`) : (isZh ? `${matching.total} 项` : `${matching.total} options`)}</span>
          </div>
          {matching.items.length > 0 ? (
            <div className="max-h-56 overflow-y-auto p-1.5">
              {matching.items.map((opt, idx) => {
                const selected = opt.value.trim().toLocaleLowerCase() === value.trim().toLocaleLowerCase();
                return (
                  <button
                    key={opt.value} ref={(el) => { optionRefs.current[idx] = el; }} id={`${listboxId}-option-${idx}`}
                    type="button" role="option" aria-selected={selected} tabIndex={-1}
                    onMouseEnter={() => setActiveIndex(idx)} onMouseDown={(e) => e.preventDefault()} onClick={() => selectOption(opt)}
                    className={`flex w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-left transition ${activeIndex === idx || selected ? 'bg-cyan-50 text-cyan-900 dark:bg-cyan-500/10 dark:text-cyan-100' : 'text-slate-700 hover:bg-slate-50 dark:text-slate-200'}`}
                  >
                    <span className="min-w-0 truncate text-sm font-medium">{opt.value}</span>
                    <span className="inline-flex shrink-0 items-center gap-1.5">
                      <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[10px] font-medium tabular-nums text-slate-500">{isZh ? `${opt.count} 台` : `${opt.count} devices`}</span>
                      {selected && <Check size={14} aria-hidden="true" className="text-cyan-700" />}
                    </span>
                  </button>
                );
              })}
            </div>
          ) : (
            <div className="px-4 py-4 text-center text-xs text-slate-500">
              <p className="font-medium text-slate-600">{isZh ? '没有匹配的目录选项' : 'No matching catalog options'}</p>
              <p className="mt-1 text-[11px] text-slate-400">{isZh ? '仍可直接使用输入值作为筛选条件。' : 'You can still use this text as a filter.'}</p>
            </div>
          )}
        </div>
      )}
    </div>
  );
};

const AlertRulesTab: React.FC<AlertPageCommonProps> = ({ language, currentUsername, currentRole, showToast }) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const L = <T,>(z: T, e: T): T => (zh ? z : e);
  const isAdmin = String(currentRole || '').trim().toLowerCase() === 'administrator';
  const [tenantChannels, setTenantChannels] = useState<TenantChannelInfo[]>([]);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [alertRules, setAlertRules] = useState<AlertRuleSettings[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [search, setSearch] = useState('');
  const [draftSearch, setDraftSearch] = useState('');
  const listRequest = useRef<AbortController | null>(null);
  useEffect(() => {
    if (draftSearch === search) return;
    const timer = window.setTimeout(() => { setPage(1); setSearch(draftSearch); }, 250);
    return () => window.clearTimeout(timer);
  }, [draftSearch, search]);
  useEffect(() => () => listRequest.current?.abort(), []);
  const [enabledFilter, setEnabledFilter] = useState('all');
  const [metricFilter, setMetricFilter] = useState('all');
  const [categoryFilter, setCategoryFilter] = useState<'all' | 'network' | 'host' | 'server'>('all');
  const [categoryCounts, setCategoryCounts] = useState<Record<string, number>>({ all: 0, network: 0, host: 0, server: 0 });
  const [supportedMetricTypes, setSupportedMetricTypes] = useState<Set<string> | null>(null);
  const [rulesLoadError, setRulesLoadError] = useState<'forbidden' | 'error' | null>(null);
  const [selectedIds, setSelectedIds] = useState<(string | number)[]>([]);
  const [scopeCatalog, setScopeCatalog] = useState<AlertRuleScopeCatalog | null>(null);
  const [scopeCatalogLoading, setScopeCatalogLoading] = useState(false);
  const [scopeCatalogError, setScopeCatalogError] = useState<'forbidden' | 'error' | null>(null);
  const [scopeDeviceSearchQuery, setScopeDeviceSearchQuery] = useState('');
  const [scopeDeviceCandidates, setScopeDeviceCandidates] = useState<AlertRuleScopeDevice[]>([]);
  const [selectedScopeDevices, setSelectedScopeDevices] = useState<AlertRuleScopeDevice[]>([]);
  const [scopeDevicePickerOpen, setScopeDevicePickerOpen] = useState(false);
  const [pendingScopeDeviceIds, setPendingScopeDeviceIds] = useState<string[]>([]);
  const [scopeDeviceSearchStatus, setScopeDeviceSearchStatus] = useState<'idle' | 'loading' | 'ready' | 'empty' | 'error' | 'forbidden'>('idle');
  const [scopeDeviceSearchTotal, setScopeDeviceSearchTotal] = useState(0);
  const [missingScopeDeviceIds, setMissingScopeDeviceIds] = useState<string[]>([]);
  const scopeDeviceSearchAbortRef = useRef<AbortController | null>(null);
  const [notificationGroups, setNotificationGroups] = useState<AlertRuleNotificationGroup[]>([]);
  const [notificationGroupsLoading, setNotificationGroupsLoading] = useState(false);
  const [notificationGroupsError, setNotificationGroupsError] = useState<'forbidden' | 'error' | null>(null);
  const [ruleDraft, setRuleDraft] = useState<AlertRuleSettings | null>(null);
  const [editingRuleId, setEditingRuleId] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [ruleHistory, setRuleHistory] = useState<AlertRuleHistoryItem[]>([]);
  const [historyExpanded, setHistoryExpanded] = useState(false);
  const [approvers, setApprovers] = useState<Approver[]>([]);
  const saveApproval = useApprovalFlow(language, showToast);
  const deleteApproval = useApprovalFlow(language, showToast);
  const [deleteApprovalOpen, setDeleteApprovalOpen] = useState(false);
  const [deleteTargetIds, setDeleteTargetIds] = useState<string[]>([]);
  const [deleteTargetNames, setDeleteTargetNames] = useState('');
  useEffect(() => () => scopeDeviceSearchAbortRef.current?.abort(), []);
  const copyField = (text: string, id: string) => {
    void copyTextWithFallback(text).then((ok) => {
      if (ok) { setCopiedId(id); window.setTimeout(() => setCopiedId(null), 2000); showToast(L('已成功复制到剪贴板', 'Copied to clipboard successfully'), 'success'); }
      else showToast(L('复制失败', 'Failed to copy'), 'error');
    });
  };
  const buildRuleApprovalPayload = () => {
    if (!ruleDraft) return {};
    const hostMetric = isHostMetric(ruleDraft.metric_type);
    const { tenant_id: _tenantId, ...rest } = ruleDraft as AlertRuleSettings & { tenant_id?: string };
    const draftChannels = ruleDraft.notification_channels || [];
    const resolvedChannels = hostMetric
      ? ['workspace']
      : draftChannels.includes('workspace')
        ? ['workspace']
        : draftChannels.filter((c) => c === 'feishu' || c === 'email');
    return {
      ...rest,
      notification_channels: resolvedChannels,
      notification_group_names: hostMetric ? [] : (ruleDraft.notification_group_names || []),
      scope_type: hostMetric ? 'global' : ruleDraft.scope_type,
      scope_match_mode: hostMetric ? 'exact' : ruleDraft.scope_match_mode,
      scope_value: hostMetric ? '' : ruleDraft.scope_value,
      created_by: ruleDraft.created_by || currentUsername,
      updated_by: currentUsername,
    };
  };
  const buildRuleManifest = () => ({ operation: editingRuleId ? 'UPDATE' : 'CREATE', rule_id: editingRuleId || '', rule: buildRuleApprovalPayload() });
  const buildDeleteManifest = () => ({ operation: 'DELETE', rule_ids: [...deleteTargetIds] });
  const loadNotificationGroups = async () => {
    setNotificationGroupsLoading(true); setNotificationGroupsError(null);
    try {
      const resp = await fetch('/api/alerts/rules/notification-groups', { headers: authHeaders() });
      if (resp.status === 403) { setNotificationGroupsError('forbidden'); setNotificationGroups([]); return; }
      if (!resp.ok) throw new Error('Failed');
      const data = await resp.json();
      setNotificationGroups(Array.isArray(data.items) ? data.items : []);
    } catch { setNotificationGroupsError('error'); }
    finally { setNotificationGroupsLoading(false); }
  };
  const loadScopeCatalog = async () => {
    setScopeCatalogLoading(true); setScopeCatalogError(null);
    try {
      const resp = await fetch('/api/alerts/rules/scope-catalog', { headers: authHeaders() });
      if (resp.status === 403) { setScopeCatalogError('forbidden'); setScopeCatalog(null); return; }
      if (!resp.ok) throw new Error('Failed');
      const d = await resp.json();
      setScopeCatalog({
        sites: Array.isArray(d.sites) ? d.sites : [], roles: Array.isArray(d.roles) ? d.roles : [],
        categories: Array.isArray(d.categories) ? d.categories : [], platforms: Array.isArray(d.platforms) ? d.platforms : [],
      });
    } catch { setScopeCatalogError('error'); }
    finally { setScopeCatalogLoading(false); }
  };
  const loadAlertRules = async () => {
    listRequest.current?.abort();
    const controller = new AbortController();
    listRequest.current = controller;
    setLoading(true); setRulesLoadError(null);
    try {
      const params = new URLSearchParams({ page: String(page), page_size: String(pageSize), search, enabled: enabledFilter, category: categoryFilter });
      if (metricFilter !== 'all') params.set('metric_type', metricFilter);
      const resp = await fetch(`/api/alerts/rules?${params.toString()}`, { headers: authHeaders(), signal: controller.signal });
      if (controller.signal.aborted) return;
      if (resp.status === 403) { setRulesLoadError('forbidden'); throw new Error('Forbidden'); }
      if (!resp.ok) throw new Error('Failed');
      const data: AlertRuleListResponse & { category_counts?: Record<string, number> } = await resp.json();
      if (controller.signal.aborted) return;
      if (!Array.isArray(data.items)) throw new Error('Invalid list');
      const items = data.items;
      if (page > 1 && !items.length && Number(data.total) <= (page - 1) * pageSize) {
        setPage(Math.max(1, Math.ceil(Number(data.total) / pageSize)));
        return;
      }
      setAlertRules(items);
      setTotal(data.total && data.total > 0 ? data.total : items.length);
      if (data.category_counts) setCategoryCounts(data.category_counts);
      if (Array.isArray(data.supported_metric_types)) setSupportedMetricTypes(new Set(data.supported_metric_types));
      setSelectedIds([]);
      if (editingRuleId && !items.some((i) => i.id === editingRuleId)) { setEditingRuleId(null); setRuleDraft(null); }
    } catch {
      if (controller.signal.aborted) return;
      setAlertRules([]); setTotal(0); setSelectedIds([]); setCategoryCounts({});
      setRulesLoadError((c) => c || 'error');
      showToast(L('加载告警规则失败', 'Failed to load alert rules'), 'error');
    } finally { if (!controller.signal.aborted) setLoading(false); }
  };
  useEffect(() => { void loadAlertRules(); }, [page, pageSize, search, enabledFilter, metricFilter, categoryFilter]);
  useEffect(() => {
    void loadNotificationGroups();
    void loadScopeCatalog();
    fetch('/api/config-approval/approvers', { headers: authHeaders() }) .then((r) => (r.ok ? r.json() : []))
      .then((j) => { const list = Array.isArray(j) ? j : (Array.isArray(j?.data) ? j.data : []); setApprovers(list); })
      .catch(() => {});
    fetch('/api/alerts/notification-channels', { headers: authHeaders() }) .then((r) => (r.ok ? r.json() : null))
      .then((j) => { if (Array.isArray(j?.channels)) setTenantChannels(j.channels); })
      .catch(() => {});
  }, []);
  const fetchHistory = useCallback(async (ruleId: string) => {
    try {
      const r = await fetch(`/api/alerts/rules/history?rule_id=${encodeURIComponent(ruleId)}`, { headers: authHeaders() });
      if (r.ok) { const d = await r.json(); setRuleHistory(Array.isArray(d) ? d : d.items || []); }
    } catch { /* silent */ }
  }, []);
  useEffect(() => { if (editingRuleId) void fetchHistory(editingRuleId); }, [editingRuleId, fetchHistory]);
  const resetScopeDeviceLookup = () => {
    scopeDeviceSearchAbortRef.current?.abort(); scopeDeviceSearchAbortRef.current = null;
    setScopeDeviceSearchQuery(''); setScopeDeviceCandidates([]); setSelectedScopeDevices([]);
    setScopeDevicePickerOpen(false); setPendingScopeDeviceIds([]); setScopeDeviceSearchStatus('idle');
    setScopeDeviceSearchTotal(0); setMissingScopeDeviceIds([]);
  };
  const searchScopeDevices = async (rawQuery = scopeDeviceSearchQuery) => {
    const q = rawQuery.trim();
    if (!q) { setScopeDeviceCandidates([]); setScopeDeviceSearchTotal(0); setScopeDeviceSearchStatus('idle'); setScopeDevicePickerOpen(false); return; }
    scopeDeviceSearchAbortRef.current?.abort();
    const ctrl = new AbortController(); scopeDeviceSearchAbortRef.current = ctrl;
    setScopeDeviceSearchStatus('loading'); setScopeDeviceCandidates([]); setScopeDeviceSearchTotal(0);
    try {
      const resp = await fetch(`/api/alerts/rules/scope-catalog?${new URLSearchParams({ search: q }).toString()}`, { headers: authHeaders(), signal: ctrl.signal });
      if (ctrl.signal.aborted) return;
      if (resp.status === 403) { setScopeDeviceSearchStatus('forbidden'); return; }
      if (!resp.ok) throw new Error('Failed');
      const data: AlertRuleScopeCatalog = await resp.json();
      const devs = Array.isArray(data.devices) ? data.devices : [];
      setScopeDeviceCandidates(devs);
      setScopeDeviceSearchTotal(Number(data.device_total || devs.length));
      setScopeDeviceSearchStatus(devs.length ? 'ready' : 'empty');
      if (devs.length) { setPendingScopeDeviceIds(parseAlertScopeDeviceIds(ruleDraft?.scope_value || '[]')); setScopeDevicePickerOpen(true); }
    } catch { if (!ctrl.signal.aborted) setScopeDeviceSearchStatus('error'); }
  };
  const loadScopeDeviceSelection = async (deviceIds: string[]) => {
    if (!deviceIds.length) { setSelectedScopeDevices([]); setMissingScopeDeviceIds([]); return; }
    scopeDeviceSearchAbortRef.current?.abort();
    const ctrl = new AbortController(); scopeDeviceSearchAbortRef.current = ctrl;
    setScopeDeviceSearchStatus('loading');
    try {
      const resp = await fetch(`/api/alerts/rules/scope-catalog?${new URLSearchParams({ device_ids: deviceIds.join(',') }).toString()}`, { headers: authHeaders(), signal: ctrl.signal });
      if (ctrl.signal.aborted) return;
      if (!resp.ok) throw new Error(resp.status === 403 ? 'forbidden' : 'error');
      const data: AlertRuleScopeCatalog = await resp.json();
      const devs = Array.isArray(data.devices) ? data.devices : [];
      const found = new Set(devs.map((d) => d.id));
      setSelectedScopeDevices(devs);
      setMissingScopeDeviceIds(Array.isArray(data.missing_device_ids) ? data.missing_device_ids : deviceIds.filter((id) => !found.has(id)));
      setScopeDeviceSearchStatus('idle');
    } catch (e) {
      if (ctrl.signal.aborted) return;
      setSelectedScopeDevices([]); setMissingScopeDeviceIds(deviceIds);
      setScopeDeviceSearchStatus(e instanceof Error && e.message === 'forbidden' ? 'forbidden' : 'error');
    }
  };
  const confirmScopeDeviceSelection = () => {
    const nextIds = Array.from(new Set(pendingScopeDeviceIds));
    if (scopeDeviceSearchQuery.trim() && scopeDeviceSearchTotal > scopeDeviceCandidates.length) {
      showToast(L('匹配设备超过当前显示数量，请缩小搜索范围后再确认', 'More devices matched than are shown. Refine the search before confirming.'), 'error'); return;
    }
    if (nextIds.length > 200) { showToast(L('单条规则最多选择 200 台执行机器', 'A rule can target at most 200 execution machines'), 'error'); return; }
    const known = new Map([...selectedScopeDevices, ...scopeDeviceCandidates].map((d) => [d.id, d]));
    setSelectedScopeDevices(nextIds.flatMap((id) => (known.get(id) ? [known.get(id)!] : [])));
    setMissingScopeDeviceIds(nextIds.filter((id) => !known.has(id)));
    setRuleDraft((cur) => (cur ? { ...cur, scope_value: serializeAlertScopeDeviceIds(nextIds) } : cur));
    setScopeDevicePickerOpen(false); setPendingScopeDeviceIds([]);
  };
  const openEditor = (rule: AlertRuleSettings | null, clone = false) => {
    resetScopeDeviceLookup(); saveApproval.reset(); setHistoryExpanded(false); setRuleHistory([]);
    if (!rule) { setEditingRuleId(null); setRuleDraft(buildEmptyRule(currentUsername)); return; }
    const host = isHostMetric(rule.metric_type);
    const next: AlertRuleSettings = {
      ...rule,
      ...(clone ? { id: undefined, name: `${rule.name} (${L('副本', 'Copy')})`, created_by: currentUsername, updated_by: currentUsername, created_at: undefined, updated_at: undefined } : {}),
      notification_channels: normalizeAlertRuleNotificationChannels(rule.notification_channels, host),
      notification_group_names: host ? [] : (rule.notification_group_names || []),
      ...(clone && host ? { scope_type: 'global', scope_match_mode: 'exact', scope_value: '', notification_channels: ['workspace'] } : {}),
    };
    setEditingRuleId(clone ? null : (rule.id || null));
    setRuleDraft(next);
    if (next.scope_type === 'devices') void loadScopeDeviceSelection(parseAlertScopeDeviceIds(next.scope_value || '[]'));
  };
  const closeEditor = () => { resetScopeDeviceLookup(); setEditingRuleId(null); setRuleDraft(null); setRuleHistory([]); setHistoryExpanded(false); saveApproval.reset(); };
  const openDeleteModal = (ids: string[], names: string) => { setDeleteTargetIds(ids); setDeleteTargetNames(names); deleteApproval.reset(); setDeleteApprovalOpen(true); };
  const originalRule = useMemo(() => {
    const item = alertRules.find((c) => c.id === editingRuleId);
    return item ? { ...item, notification_group_names: item.notification_group_names || [] } : null;
  }, [alertRules, editingRuleId]);
  const isDirty = useMemo(() => {
    if (!ruleDraft) return false;
    return JSON.stringify(ruleDraft) !== JSON.stringify(editingRuleId ? originalRule : buildEmptyRule(currentUsername));
  }, [currentUsername, editingRuleId, originalRule, ruleDraft]);
  const updateRuleField = <K extends keyof AlertRuleSettings>(key: K, value: AlertRuleSettings[K]) => {
    if (key === 'scope_type' || (key === 'metric_type' && isHostMetric(String(value)))) resetScopeDeviceLookup();
    setRuleDraft((prev) => {
      if (!prev) return prev;
      const next = { ...prev, [key]: value } as AlertRuleSettings;
      if (key === 'metric_type') {
        const meta = METRIC_META.get(String(value));
        next.threshold = meta ? meta.th : 90;
        next.severity = (meta?.sev || 'major') as AlertRuleSettings['severity'];
        if (isHostMetric(String(value))) {
          next.scope_type = 'global'; next.scope_value = ''; next.scope_match_mode = 'exact';
          next.notification_channels = ['workspace']; next.notification_group_names = [];
        } else if (!next.notification_channels || next.notification_channels.length === 0) {
          next.notification_channels = ['workspace'];
        }
      }
      if (key === 'scope_type') { next.scope_value = ''; next.scope_match_mode = 'exact'; }
      return next;
    });
  };
  const handleSave = async () => {
    if (!ruleDraft) return;
    const host = isHostMetric(ruleDraft.metric_type);
    const isFollowGlobal = (ruleDraft.notification_channels || []).includes('workspace');
    if (!host && !isFollowGlobal && (ruleDraft.notification_channels || []).filter((c) => c === 'feishu' || c === 'email').length === 0) {
      showToast(L('请至少选择一种通知方式：Webhook 或邮件，或切换为跟随全局', 'Select at least one notification method or switch to Follow Global'), 'error'); return;
    }
    if (!host) {
      if (ruleDraft.scope_type === 'devices' && scopeDeviceSearchStatus === 'loading') {
        showToast(L('请等待 CMDB 设备确认完成', 'Wait for the CMDB device lookup to finish'), 'error'); return;
      }
      const hasScope = ruleDraft.scope_type === 'global'
        || (ruleDraft.scope_type === 'composite' ? Object.values(parseAlertCompositeScope(ruleDraft.scope_value)).some((v) => String(v || '').trim())
          : ruleDraft.scope_type === 'tag' ? hasTagFilterConditions(parseTagFilter(ruleDraft.scope_value))
          : ruleDraft.scope_type === 'devices' ? (parseAlertScopeDeviceIds(ruleDraft.scope_value).length > 0 && missingScopeDeviceIds.length === 0 && selectedScopeDevices.length === parseAlertScopeDeviceIds(ruleDraft.scope_value).length)
          : ruleDraft.scope_type === 'ip' ? parseAlertScopeIpValues(ruleDraft.scope_value).length > 0
          : Boolean(ruleDraft.scope_value.trim()));
      if (!hasScope) { showToast(L('请从 CMDB 搜索并确认至少一台执行机器', 'Search CMDB and confirm at least one execution machine'), 'error'); return; }
    }
    if (!isAdmin && saveApproval.status !== 'verified') { showToast(L('请先完成审批验证', 'Please complete approval verification first'), 'error'); return; }
    setSaving(true);
    try {
      const requestBody = isAdmin
        ? buildRuleApprovalPayload()
        : { ...buildRuleApprovalPayload(), operation_manifest: buildRuleManifest(), approval_token: saveApproval.token, approval_code: saveApproval.code };
      const resp = await fetch(editingRuleId ? `/api/alerts/rules/${editingRuleId}` : '/api/alerts/rules', {
        method: editingRuleId ? 'PUT' : 'POST',
        headers: authHeaders(true),
        body: JSON.stringify(requestBody),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || 'Failed to save alert rule');
      showToast(L('告警规则已保存', 'Alert rule saved'), 'success');
      closeEditor(); setPage(1); await loadAlertRules();
    } catch (e: any) { showToast(e?.message || L('保存告警规则失败', 'Failed to save alert rule'), 'error'); }
    finally { setSaving(false); }
  };
  const executeDelete = async () => {
    if (!deleteTargetIds.length || (!isAdmin && deleteApproval.status !== 'verified')) {
      showToast(L('请先完成删除验证', 'Please complete deletion verification'), 'error'); return;
    }
    setSaving(true);
    try {
      const deleteParams = new URLSearchParams({ actor_username: currentUsername });
      if (!isAdmin) {
        deleteParams.set('approval_token', deleteApproval.token);
        deleteParams.set('approval_code', deleteApproval.code);
      }
      const resp = deleteTargetIds.length > 1
        ? await fetch('/api/alerts/rules/batch-delete', {
            method: 'POST', headers: authHeaders(true),
            body: JSON.stringify(isAdmin
              ? { rule_ids: deleteTargetIds, actor_username: currentUsername }
              : { rule_ids: deleteTargetIds, actor_username: currentUsername, approval_token: deleteApproval.token, approval_code: deleteApproval.code, operation_manifest: buildDeleteManifest() }),
          })
        : await fetch(`/api/alerts/rules/${deleteTargetIds[0]}?${deleteParams.toString()}`, {
            method: 'DELETE', headers: authHeaders(true),
            body: JSON.stringify(isAdmin ? {} : { operation_manifest: buildDeleteManifest() }),
          });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || 'Failed to delete');
      showToast(L('告警规则已成功删除', 'Alert rule(s) deleted successfully'), 'success');
      setDeleteApprovalOpen(false); closeEditor(); setSelectedIds([]); await loadAlertRules();
    } catch (e: any) { showToast(e?.message || L('删除告警规则失败', 'Failed to delete alert rule(s)'), 'error'); }
    finally { setSaving(false); }
  };
  const exportAllAlertRules = async (): Promise<TableExportData> => {
    const params = new URLSearchParams({ search, enabled: enabledFilter, category: categoryFilter });
    if (metricFilter !== 'all') params.set('metric_type', metricFilter);
    const items = await fetchAllPaginatedItems<AlertRuleSettings>('/api/alerts/rules', params, 100);
    return buildAlertRulesExportData(items, language, (c) => notificationChannelLabel(c, language));
  };
  const alertRuleHeaders = getAlertRulesExportHeaders(language);
  const metricSupportedForCreate = (m: string) => !isServerMetric(m) && (supportedMetricTypes === null || supportedMetricTypes.has(m) || (isHostMetric(m) && supportedMetricTypes.has('host_*')));
  const draftIsHostMetric = Boolean(ruleDraft && isHostMetric(ruleDraft.metric_type));
  const scopeDevicePickerDevices = Array.from(new Map([...selectedScopeDevices, ...scopeDeviceCandidates].map((d) => [d.id, d])).values());
  const columns = useMemo<VirtualColumnDef<AlertRuleSettings>[]>(() => [
    {
      key: 'name', header: alertRuleHeaders[0], minWidth: 180,
      renderCell: (rule) => (
        <div className="group/copy-name flex items-center gap-1.5">
          <p className="text-sm font-semibold text-[var(--ui-fg)]">{rule.name}</p>
          <ActionIconButton icon={copiedId === `${rule.id}-name` ? Check : Copy} label={L('复制名称', 'Copy Name')} size="xs" variant={copiedId === `${rule.id}-name` ? 'success' : 'accent'} onClick={(e) => { e.stopPropagation(); copyField(rule.name, `${rule.id}-name`); }} className={`opacity-0 group-hover/copy-name:opacity-100 ${copiedId === `${rule.id}-name` ? 'opacity-100' : ''}`} />
        </div>
      ),
    },
    { key: 'metric', header: alertRuleHeaders[1], renderCell: (r) => metricTypeLabel(r.metric_type, language) },
    { key: 'scopeVal', header: alertRuleHeaders[5], minWidth: 150, renderCell: (r) => <span className="break-words text-xs leading-4 text-[var(--ui-fg-muted)]">{alertRuleScopeSummary(r.scope_type, r.scope_value || '', r.scope_match_mode || 'exact', language)}</span> },
    {
      key: 'threshold', header: alertRuleHeaders[6],
      renderCell: (r) => r.threshold != null ? <span className="font-mono">&gt;&nbsp;{r.threshold}%</span> : <span className="inline-flex rounded-full bg-[var(--ui-surface-muted)] px-2 py-0.5 text-[10px] font-semibold uppercase text-[var(--ui-fg-muted)]">{L('状态型', 'State')}</span>,
    },
    { key: 'severity', header: alertRuleHeaders[8], renderCell: (r) => <span className={`inline-flex rounded-full px-2.5 py-0.5 text-[11px] font-bold uppercase ${severityBadgeClass(r.severity)}`}>{severityLabel(r.severity, language)}</span> },
    {
      key: 'channels', header: alertRuleHeaders[9],
      renderCell: (r) => (
        <div className="flex max-w-[180px] flex-wrap gap-1">
          {isHostMetric(r.metric_type)
            ? <span className="inline-flex items-center rounded-md border border-[var(--ui-border)] bg-[var(--ui-surface-muted)] px-2 py-0.5 text-[10px] font-medium text-[var(--ui-fg-muted)]">{L('仅健康状态', 'Health only')}</span>
            : normalizeAlertRuleNotificationChannels(r.notification_channels).map((ch) => (
              <span key={ch} className={`inline-flex items-center rounded-md border px-1.5 py-0.5 text-[10px] font-semibold ${ch === 'workspace' ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : ch === 'feishu' ? 'border-cyan-100 bg-cyan-50 text-cyan-800' : 'border-[var(--ui-border)] bg-[var(--ui-surface-muted)] text-[var(--ui-fg-muted)]'}`}>{notificationChannelLabel(ch, language)}</span>
            ))}
        </div>
      ),
    },
    {
      key: 'enabled', header: alertRuleHeaders[11],
      renderCell: (r) => (
        <button
          title={r.enabled ? L('点击停用', 'Click to disable') : L('点击启用', 'Click to enable')}
          disabled={!r.id || saving}
          onClick={() => {
            if (!r.id) return;
            if ((r.rule_supported === false || isServerMetric(r.metric_type)) && !r.enabled) {
              showToast(L('该历史规则未接入告警执行器，只能保持停用或删除。', 'This historical rule has no executor and can only remain disabled or be deleted.'), 'info'); return;
            }
            showToast(L('规则状态变更需要审批，已为您打开规则编辑器。', 'Rule state changes require approval. The editor is open.'), 'info');
            openEditor({ ...r, enabled: !r.enabled });
          }}
          className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full transition-colors disabled:opacity-50 ${r.enabled ? 'bg-cyan-500' : 'bg-slate-300'}`}
        >
          <span className="inline-block h-4 w-4 rounded-full bg-white shadow-sm transition-transform" style={{ transform: r.enabled ? 'translateX(22px)' : 'translateX(3px)' }} />
        </button>
      ),
    },
    {
      key: 'action', header: L('操作', 'Action'), isAction: true, align: 'right', width: 112,
      headerClassName: 'sticky right-0 z-[2] bg-slate-50 dark:bg-slate-800 shadow-[-1px_0_0_rgba(148,163,184,0.2)]',
      className: 'sticky right-0 z-[1] bg-white dark:bg-slate-900 shadow-[-1px_0_0_rgba(148,163,184,0.2)]',
      renderCell: (r) => (
        <ActionIconGroup label={L('告警规则操作', 'Alert rule actions')}>
          {!isServerMetric(r.metric_type) && r.rule_supported !== false && <ActionIconButton icon={Pencil} label={L('编辑', 'Edit')} size="sm" onClick={() => openEditor(r)} />}
          {!isServerMetric(r.metric_type) && r.rule_supported !== false && <ActionIconButton icon={Copy} label={L('复制规则', 'Clone rule')} size="sm" variant="accent" onClick={() => openEditor(r, true)} />}
          <ActionIconButton icon={Trash2} label={L('删除', 'Delete')} size="sm" variant="danger" onClick={() => r.id && openDeleteModal([r.id], r.name)} />
        </ActionIconGroup>
      ),
    },
  ], [alertRuleHeaders, copiedId, language, saving, zh]);
  const errorText = rulesLoadError === 'forbidden'
    ? L('当前账号没有查看告警规则的权限。', 'You do not have permission to view alert rules.')
    : rulesLoadError === 'error' ? L('告警规则加载失败。', 'Failed to load alert rules.') : null;
  return (
    <>
      <div className="flex-1 flex flex-col overflow-hidden min-h-0">
        <PageHero
          icon={SlidersHorizontal}
          eyebrow={L('告警中心', 'Alerts')}
          title={L('告警规则', 'Alert Rules')}
          actions={
            <button onClick={() => openEditor(null)} className={alertPrimaryButtonClass}><Plus size={14} />{L('新增规则', 'New Rule')}</button>
          }
        />
        <div className="flex-1 flex flex-col overflow-hidden px-3 py-3 sm:px-6 sm:py-5 min-h-0">
          <div className={`${alertPanelClass} flex-1 min-h-0 flex flex-col overflow-hidden`}>
            <div className="flex min-w-0 flex-wrap items-center gap-2 border-b border-[var(--ui-border)] px-3 py-3 sm:px-4">
              <label className="alert-management-search relative min-w-0 w-full flex-1 sm:min-w-[200px] sm:max-w-[260px]">
                <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[var(--ui-fg-muted)]" />
                <input type="search" value={draftSearch} onChange={(e) => setDraftSearch(e.target.value)} placeholder={L('搜索规则名称、类型、范围', 'Search rule name, metric, scope')} className={`${alertInputClass} h-9 rounded-lg py-0 pl-9 pr-3 text-xs`} />
              </label>
              <div className="flex min-w-0 flex-wrap items-center gap-1">
                {([
                  { value: 'all', zh: '全部规则', en: 'All Rules' },
                  { value: 'network', zh: '网络设备', en: 'Network Device' },
                  { value: 'host', zh: '宿主机', en: 'Host' },
                  { value: 'server', zh: '服务器', en: 'Server' },
                ] as const).map((opt) => (
                  <button key={opt.value} type="button" aria-pressed={categoryFilter === opt.value} onClick={() => { setPage(1); setMetricFilter('all'); setCategoryFilter(opt.value); }} className={`h-9 shrink-0 whitespace-nowrap rounded-lg border px-2.5 text-xs font-semibold transition-colors ${categoryFilter === opt.value ? 'border-cyan-700 bg-cyan-700 text-white shadow-sm' : 'border-[var(--ui-border)] bg-[var(--ui-surface)] text-[var(--ui-fg-muted)] hover:bg-[var(--ui-surface-muted)]'}`}>
                    {L(opt.zh, opt.en)}
                    <span className={`ml-1.5 rounded px-1 py-0.5 text-[10px] ${categoryFilter === opt.value ? 'bg-white/20' : 'bg-[var(--ui-surface-muted)]'}`}>{categoryCounts[opt.value] || 0}</span>
                  </button>
                ))}
              </div>
              <select title={L('按监控类型筛选', 'Filter by metric type')} value={metricFilter} onChange={(e) => { setPage(1); setMetricFilter(e.target.value); }} className="h-9 min-w-0 flex-1 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 text-xs text-[var(--ui-fg)] outline-none sm:flex-none">
                <option value="all">{L('全部类型', 'All Metrics')}</option>
                {(['network', 'host', 'server'] as const).filter((c) => categoryFilter === 'all' || categoryFilter === c).map((cat) => (
                  <optgroup key={cat} label={cat === 'network' ? L('网络设备', 'Network Device') : cat === 'host' ? L('宿主机', 'Host') : L('服务器', 'Server')}>
                    {METRIC_OPTIONS_LIST.filter((m) => m.cat === cat).map((m) => <option key={m.value} value={m.value}>{L(m.zh, m.en)}</option>)}
                  </optgroup>
                ))}
              </select>
              <select title={L('按启用状态筛选规则', 'Filter rules by enabled state')} value={enabledFilter} onChange={(e) => { setPage(1); setEnabledFilter(e.target.value); }} className="h-9 min-w-0 flex-1 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 text-xs text-[var(--ui-fg)] outline-none sm:flex-none">
                <option value="all">{L('全部状态', 'All Status')}</option>
                <option value="enabled">{L('已启用', 'Enabled')}</option>
                <option value="disabled">{L('已停用', 'Disabled')}</option>
              </select>
              <div className="ml-auto flex shrink-0 items-center gap-1.5">
                <TableExportMenu filename="alert-rules" language={zh ? 'zh' : 'en'} disabled={loading || rulesLoadError !== null || alertRules.length === 0} exportData={exportAllAlertRules} className="shrink-0" buttonSize="sm" buttonClassName="h-9 w-9 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)]" />
                <ActionIconButton icon={RefreshCw} label={L('刷新告警规则', 'Refresh alert rules')} size="sm" iconClassName={loading ? 'animate-spin' : ''} className="h-9 w-9 shrink-0 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)]" onClick={() => void loadAlertRules()} />
              </div>
            </div>
            {isMobile ? (
              <div className="flex flex-1 min-h-0 flex-col">
                <div className="flex-1 min-h-0 overflow-y-auto px-3 py-3">
                  {loading && alertRules.length === 0 ? (
                    <div className="px-4 py-12 text-center text-sm text-[var(--ui-fg-muted)]">{L('正在加载规则...', 'Loading rules...')}</div>
                  ) : errorText ? (
                    <div role="alert" className="flex flex-col items-center gap-2 px-4 py-10 text-center text-sm text-rose-700">
                      <span className="font-semibold">{errorText}</span>
                      {rulesLoadError === 'error' && <button type="button" onClick={() => void loadAlertRules()} className="min-h-10 rounded-lg border border-rose-300 px-3 py-1.5 text-xs font-semibold hover:bg-rose-50">{L('重试', 'Retry')}</button>}
                    </div>
                  ) : alertRules.length > 0 ? (
                    <MobileCardList>
                      {alertRules.map((r, i) => (
                        <MobileCard
                          key={r.id || `rule-${i}`}
                          title={r.name}
                          subtitle={metricTypeLabel(r.metric_type, language)}
                          badge={<span className={`inline-flex whitespace-nowrap rounded-full px-2.5 py-0.5 text-[11px] font-bold uppercase ${severityBadgeClass(r.severity)}`}>{severityLabel(r.severity, language)}</span>}
                          actions={
                            <>
                              {!isServerMetric(r.metric_type) && r.rule_supported !== false && (
                                <button type="button" onClick={() => openEditor(r)} className="inline-flex min-h-10 flex-1 items-center justify-center gap-1.5 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 text-xs font-semibold text-[var(--ui-fg)]">
                                  <Pencil size={14} />{L('编辑', 'Edit')}
                                </button>
                              )}
                              {!isServerMetric(r.metric_type) && r.rule_supported !== false && (
                                <button type="button" onClick={() => openEditor(r, true)} className="inline-flex min-h-10 flex-1 items-center justify-center gap-1.5 rounded-lg border border-cyan-200 bg-cyan-50 px-3 text-xs font-semibold text-cyan-800">
                                  <Copy size={14} />{L('复制', 'Clone')}
                                </button>
                              )}
                              <button type="button" onClick={() => r.id && openDeleteModal([r.id], r.name)} className="inline-flex min-h-10 items-center justify-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-3 text-xs font-semibold text-rose-700">
                                <Trash2 size={14} />{L('删除', 'Delete')}
                              </button>
                            </>
                          }
                        >
                          <MobileCardField label={alertRuleHeaders[5]} value={alertRuleScopeSummary(r.scope_type, r.scope_value || '', r.scope_match_mode || 'exact', language)} />
                          <MobileCardField
                            label={alertRuleHeaders[6]}
                            value={r.threshold != null ? <span className="font-mono">&gt;&nbsp;{r.threshold}%</span> : L('状态型', 'State')}
                          />
                          <MobileCardField
                            label={alertRuleHeaders[9]}
                            value={isHostMetric(r.metric_type) ? L('仅健康状态', 'Health only') : normalizeAlertRuleNotificationChannels(r.notification_channels).map((ch) => notificationChannelLabel(ch, language)).join(' / ')}
                          />
                          <MobileCardField
                            label={alertRuleHeaders[11]}
                            value={
                              <button
                                type="button"
                                disabled={!r.id || saving}
                                onClick={() => {
                                  if (!r.id) return;
                                  if ((r.rule_supported === false || isServerMetric(r.metric_type)) && !r.enabled) {
                                    showToast(L('该历史规则未接入告警执行器，只能保持停用或删除。', 'This historical rule has no executor and can only remain disabled or be deleted.'), 'info'); return;
                                  }
                                  showToast(L('规则状态变更需要审批，已为您打开规则编辑器。', 'Rule state changes require approval. The editor is open.'), 'info');
                                  openEditor({ ...r, enabled: !r.enabled });
                                }}
                                className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${r.enabled ? 'bg-cyan-50 text-cyan-800 border border-cyan-200' : 'bg-slate-100 text-slate-600 border border-slate-200'}`}
                              >
                                {r.enabled ? L('已启用', 'Enabled') : L('已停用', 'Disabled')}
                              </button>
                            }
                          />
                        </MobileCard>
                      ))}
                    </MobileCardList>
                  ) : (
                    <div className="px-4 py-12 text-center text-sm text-[var(--ui-fg-muted)]">{L('当前没有规则。', 'No rules found.')}</div>
                  )}
                </div>
                <div className="shrink-0 border-t border-[var(--ui-border)] px-3 pt-2.5 pb-[calc(0.625rem+var(--safe-bottom))]">
                  <Pagination currentPage={page} totalItems={total} itemsPerPage={pageSize} onItemsPerPageChange={(v) => { setPage(1); setPageSize(v); }} onPageChange={setPage} language={language} alwaysVisible compactWhenSinglePage />
                </div>
              </div>
            ) : (
            <div className="flex-1 min-h-0 overflow-y-auto px-2 pb-2">
              <VirtualDataTable
                rows={alertRules}
                columns={columns}
                getRowKey={(r, i) => r.id || `rule-${i}`}
                language={language}
                loading={loading}
                error={errorText}
                onRetry={rulesLoadError === 'error' ? () => void loadAlertRules() : undefined}
                emptyTitle={L('当前没有规则。', 'No rules found.')}
                selectable
                selectedKeys={selectedIds}
                onSelectionChange={setSelectedIds}
                bulkActions={(selectedRows, clearSelection) => (
                  <div className="flex flex-wrap items-center gap-2">
                    <button onClick={() => showToast(L('批量启停暂不支持；请逐条打开规则并完成审批。', 'Bulk enable/disable is unavailable. Open each rule and approve the change individually.'), 'info')} className={`${alertSecondaryButtonClass} !h-8 !text-xs`}><Power size={13} />{L('批量启用', 'Enable')}</button>
                    <button onClick={() => showToast(L('批量启停暂不支持；请逐条打开规则并完成审批。', 'Bulk enable/disable is unavailable. Open each rule and approve the change individually.'), 'info')} className={`${alertSecondaryButtonClass} !h-8 !text-xs`}><PowerOff size={13} />{L('批量停用', 'Disable')}</button>
                    <ActionButton icon={Trash2} variant="danger" size="sm" onClick={() => {
                      const ids = selectedRows.map((r) => r.id).filter(Boolean) as string[];
                      if (ids.length) openDeleteModal(ids, selectedRows.map((r) => r.name).join(', '));
                    }}>{L('批量删除', 'Delete')}</ActionButton>
                    <button onClick={clearSelection} className="text-xs text-[var(--ui-fg-muted)] hover:text-[var(--ui-fg)]">{L('取消选择', 'Clear')}</button>
                  </div>
                )}
                pagination={{ currentPage: page, totalItems: total, itemsPerPage: pageSize, onItemsPerPageChange: (v) => { setPage(1); setPageSize(v); }, onPageChange: setPage }}
              />
            </div>
            )}
          </div>
        </div>
      </div>
      {/* Rule Editor Modal */}
      <CrudModal
        open={Boolean(ruleDraft)}
        onClose={closeEditor}
        title={ruleDraft?.name || L('未命名规则', 'Untitled Rule')}
        description={editingRuleId ? L('编辑规则', 'Edit Rule') : L('新增规则', 'New Rule')}
        language={language}
        size="lg"
        submitting={saving}
        submitLabel={saving ? L('保存中...', 'Saving...') : L('保存', 'Save')}
        submitDisabled={!isDirty || (!isAdmin && saveApproval.status !== 'verified')}
        onSubmit={handleSave}
        footerExtra={ruleDraft ? (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-black/45">{isDirty ? L('你有未保存的改动。', 'You have unsaved changes.') : L('当前没有未保存改动。', 'No unsaved changes.')}</span>
            <button type="button" disabled={!isDirty} onClick={() => setRuleDraft(editingRuleId && originalRule ? { ...originalRule } : buildEmptyRule(currentUsername))} className={alertSecondaryButtonClass}>{L('重置', 'Reset')}</button>
            {editingRuleId && <ActionButton icon={Trash2} variant="danger" size="md" onClick={() => openDeleteModal([editingRuleId], ruleDraft.name)}>{L('删除', 'Delete')}</ActionButton>}
          </div>
        ) : undefined}
      >
        {ruleDraft && (
          <div className="space-y-5">
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <label className="text-sm text-black/65">
                <span>{L('规则名称', 'Rule Name')}</span>
                <input value={ruleDraft.name} onChange={(e) => updateRuleField('name', e.target.value)} className={`${alertInputClass} mt-2 rounded-xl px-3 py-2`} />
              </label>
              <label className="text-sm text-black/65">
                <span>{L('监控类型', 'Metric Type')}</span>
                <select value={ruleDraft.metric_type} onChange={(e) => updateRuleField('metric_type', e.target.value as AlertRuleSettings['metric_type'])} disabled={Boolean(editingRuleId)} className="mt-2 w-full rounded-xl border border-black/10 px-3 py-2 text-[var(--ui-fg)] outline-none disabled:bg-slate-100 disabled:text-slate-400">
                  {(['network', 'host'] as const).map((cat) => (
                    <optgroup key={cat} label={cat === 'network' ? L('网络设备', 'Network Device') : L('宿主机', 'Host')}>
                      {METRIC_OPTIONS_LIST.filter((m) => m.cat === cat && metricSupportedForCreate(m.value)).map((m) => <option key={m.value} value={m.value}>{L(m.zh, m.en)}</option>)}
                    </optgroup>
                  ))}
                  {editingRuleId && isServerMetric(ruleDraft.metric_type) && (
                    <optgroup label={L('历史服务器规则（未接入）', 'Historical server rule (unsupported)')}>
                      <option value={ruleDraft.metric_type}>{metricTypeLabel(ruleDraft.metric_type, language)}（历史记录）</option>
                    </optgroup>
                  )}
                </select>
                {editingRuleId && <p className="mt-1 text-[11px] text-amber-600 font-medium">{L('提示：监控类型在编辑时不可更改。若需更换，请先取消并使用“复制规则”功能克隆。', 'Note: Metric type cannot be changed on edit. To change it, clone this rule instead.')}</p>}
              </label>
            </div>
            <div className="rounded-2xl border border-slate-200 bg-slate-50/55 px-4 py-3 space-y-3">
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                <label className="text-sm text-black/65">
                  <span>{L('执行机器', 'Execution machines')}</span>
                  <select value={ruleDraft.scope_type} onChange={(e) => updateRuleField('scope_type', e.target.value as AlertRuleSettings['scope_type'])} disabled={draftIsHostMetric} className="mt-1.5 w-full rounded-xl border border-black/10 px-3 py-2 text-[var(--ui-fg)] outline-none disabled:bg-black/[0.03]">
                    <option value="global">{L('全部设备', 'All devices')}</option>
                    {!draftIsHostMetric && (
                      <>
                        {(['devices', 'site', 'role', 'composite', 'tag'] as const).map((st) => <option key={st} value={st}>{scopeTypeLabel(st, language)}</option>)}
                        <option value="interface">{L('接口名（跨设备）', 'Interface name (all devices)')}</option>
                        {ruleDraft.scope_type === 'ip' && <option value="ip">{L('指定 IP（历史规则）', 'Specific IPs (legacy)')}</option>}
                        {ruleDraft.scope_type === 'device' && <option value="device">{L('设备标识（旧规则）', 'Device identifier (legacy)')}</option>}
                      </>
                    )}
                  </select>
                </label>
                <label className="text-sm text-black/65">
                  <span>{L('匹配方式', 'Match mode')}</span>
                  <select value={ruleDraft.scope_match_mode} onChange={(e) => updateRuleField('scope_match_mode', e.target.value as AlertRuleSettings['scope_match_mode'])} disabled={draftIsHostMetric || ['global', 'devices', 'ip', 'tag'].includes(ruleDraft.scope_type)} className="mt-1.5 w-full rounded-xl border border-black/10 px-3 py-2 text-[var(--ui-fg)] outline-none disabled:bg-black/[0.03]">
                    <option value="exact">{L('精确匹配', 'Exact match')}</option>
                    <option value="contains">{L('模糊匹配（包含）', 'Fuzzy match (contains)')}</option>
                    {ruleDraft.scope_match_mode === 'prefix' && <option value="prefix">{scopeMatchModeLabel('prefix', language)} · {L('旧规则', 'legacy')}</option>}
                    {ruleDraft.scope_match_mode === 'glob' && <option value="glob">{scopeMatchModeLabel('glob', language)} · {L('旧规则', 'legacy')}</option>}
                  </select>
                </label>
              </div>
              {!draftIsHostMetric && !['global', 'devices', 'ip', 'tag'].includes(ruleDraft.scope_type) && <p className="text-[10px] leading-4 text-slate-500">{scopeMatchModeDescription(ruleDraft.scope_match_mode, language)}</p>}
              {ruleDraft.scope_type === 'devices' && (
                <div className="space-y-2.5">
                  <label className="block text-xs font-medium text-slate-600">
                    <span>{L('搜索 CMDB 设备', 'Search CMDB devices')}</span>
                    <input type="search" value={scopeDeviceSearchQuery} onChange={(e) => setScopeDeviceSearchQuery(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); void searchScopeDevices(); } }} className={`${alertInputClass} mt-1.5 rounded-xl px-3 py-2`} placeholder={L('设备名称、管理 IP、序列号或资产标签，按回车查询', 'Name, management IP, serial number, or asset tag; press Enter')} aria-label={L('搜索 CMDB 设备', 'Search CMDB devices')} />
                  </label>
                  {selectedScopeDevices.length > 0 && (
                    <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-200 bg-emerald-50/70 px-3 py-2">
                      <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-emerald-900">
                        <Check size={13} className="text-emerald-600" />
                        {L(`已确认 ${selectedScopeDevices.length} 台执行机器`, `${selectedScopeDevices.length} confirmed machines`)}
                        {missingScopeDeviceIds.length > 0 && <span className="font-normal text-amber-700">{L(`· ${missingScopeDeviceIds.length} 台待处理`, `· ${missingScopeDeviceIds.length} unavailable`)}</span>}
                      </span>
                      <button type="button" onClick={() => { setPendingScopeDeviceIds(parseAlertScopeDeviceIds(ruleDraft.scope_value || '[]')); setScopeDevicePickerOpen(true); }} className="rounded-lg border border-emerald-200 bg-white px-2.5 py-1 text-[10px] font-semibold text-emerald-800 hover:bg-emerald-100">{L('查看或调整', 'Review or adjust')}</button>
                    </div>
                  )}
                  {missingScopeDeviceIds.length > 0 && (
                    <div className="flex items-center justify-between gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-[10px] text-amber-800">
                      <span>{L(`${missingScopeDeviceIds.length} 台已选设备已不在 CMDB 中。`, `${missingScopeDeviceIds.length} selected device(s) are no longer in the CMDB.`)}</span>
                      <button type="button" onClick={() => { setRuleDraft((c) => (c ? { ...c, scope_value: serializeAlertScopeDeviceIds(selectedScopeDevices.map((d) => d.id)) } : c)); setMissingScopeDeviceIds([]); }} className="font-semibold underline">{L('移除失效设备', 'Remove unavailable devices')}</button>
                    </div>
                  )}
                  {scopeDeviceSearchStatus === 'loading' && <p className="flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 py-2 text-[11px] text-slate-500"><RefreshCw size={13} className="animate-spin" />{L('正在查询或确认 CMDB 设备…', 'Searching or resolving CMDB devices…')}</p>}
                  {scopeDeviceSearchStatus === 'forbidden' && <p className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-[11px] text-rose-700">{L('当前账号无权读取这些 CMDB 设备。', 'You cannot read these CMDB devices.')}</p>}
                  {scopeDeviceSearchStatus === 'error' && <div className="flex items-center justify-between rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-[11px] text-rose-700"><span>{L('CMDB 查询失败，请重试。', 'CMDB search failed. Please retry.')}</span><button type="button" onClick={() => void searchScopeDevices()} className="font-semibold underline">{L('重试', 'Retry')}</button></div>}
                  {scopeDeviceSearchStatus === 'empty' && <p className="rounded-xl border border-dashed border-slate-200 bg-white px-3 py-2 text-[11px] text-slate-500">{L('CMDB 中没有匹配设备，请检查名称或 IP。', 'No CMDB devices match this search. Check the name or IP.')}</p>}
                  {scopeDeviceSearchStatus === 'ready' && (
                    <div className="flex items-center justify-between gap-3 rounded-xl border border-cyan-100 bg-white px-3.5 py-2.5 shadow-sm">
                      <p className="text-xs font-semibold text-slate-800">{L(`匹配到 ${scopeDeviceSearchTotal} 台设备`, `${scopeDeviceSearchTotal} matching devices`)}</p>
                      <button type="button" onClick={() => { setPendingScopeDeviceIds(parseAlertScopeDeviceIds(ruleDraft.scope_value || '[]')); setScopeDevicePickerOpen(true); }} className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-200 bg-cyan-50 px-3 py-1.5 text-[11px] font-semibold text-cyan-800 hover:bg-cyan-100"><Search size={13} />{L(`查看结果 · ${scopeDeviceCandidates.length}`, `Review · ${scopeDeviceCandidates.length}`)}</button>
                    </div>
                  )}
                </div>
              )}
              {ruleDraft.scope_type === 'site' && <ScopeCatalogCombobox ariaLabel={L('筛选站点', 'Filter by site')} language={language} options={scopeCatalog?.sites || []} placeholder={L('选择或输入站点', 'Select or enter a site')} value={ruleDraft.scope_value} onChange={(v) => updateRuleField('scope_value', v)} />}
              {ruleDraft.scope_type === 'role' && <ScopeCatalogCombobox ariaLabel={L('筛选设备角色', 'Filter by device role')} language={language} options={scopeCatalog?.roles || []} placeholder={L('选择或输入设备角色', 'Select or enter a device role')} value={ruleDraft.scope_value} onChange={(v) => updateRuleField('scope_value', v)} />}
              {ruleDraft.scope_type === 'device' && <input value={ruleDraft.scope_value} onChange={(e) => updateRuleField('scope_value', e.target.value)} className={`${alertInputClass} rounded-xl px-3 py-2`} placeholder={L('设备 ID、主机名或 IP', 'Device ID, hostname, or IP')} />}
              {ruleDraft.scope_type === 'interface' && <input value={ruleDraft.scope_value} onChange={(e) => updateRuleField('scope_value', e.target.value)} className={`${alertInputClass} rounded-xl px-3 py-2`} placeholder={L('接口名称，如 GigabitEthernet0/0/1', 'Interface name, e.g. GigabitEthernet0/0/1')} />}
              {ruleDraft.scope_type === 'ip' && <textarea value={ruleDraft.scope_value} onChange={(e) => updateRuleField('scope_value', e.target.value)} rows={2} className={`${alertInputClass} rounded-xl px-3 py-2 font-mono`} placeholder={L('输入设备管理 IP，多个地址用逗号或换行分隔', 'Management IPs separated by commas or new lines')} />}
              {ruleDraft.scope_type === 'composite' && (() => {
                const filters = parseAlertCompositeScope(ruleDraft.scope_value);
                const updateComp = (k: 'site' | 'role' | 'category' | 'platform' | 'interface', v: string) =>
                  setRuleDraft((p) => (p ? { ...p, scope_value: serializeAlertCompositeScope({ ...parseAlertCompositeScope(p.scope_value), [k]: v }) } : p));
                return (
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {([
                      { key: 'site' as const, label: L('站点', 'Site'), options: scopeCatalog?.sites || [] },
                      { key: 'role' as const, label: L('设备角色', 'Role'), options: scopeCatalog?.roles || [] },
                      { key: 'category' as const, label: L('设备类型', 'Type'), options: scopeCatalog?.categories || [] },
                      { key: 'platform' as const, label: L('平台', 'Platform'), options: scopeCatalog?.platforms || [] },
                      { key: 'interface' as const, label: L('接口名（可选）', 'Interface (optional)'), options: null },
                    ]).map((f) => (
                      <label key={f.key} className="text-xs text-slate-600">
                        <span>{f.label}</span>
                        {f.options
                          ? <ScopeCatalogCombobox ariaLabel={f.label} language={language} options={f.options} placeholder={f.label} value={filters[f.key] || ''} onChange={(v) => updateComp(f.key, v)} wrapperClassName="mt-1" />
                          : <input value={filters[f.key] || ''} onChange={(e) => updateComp(f.key, e.target.value)} className={`${alertInputClass} mt-1 rounded-xl px-3 py-2`} />}
                      </label>
                    ))}
                  </div>
                );
              })()}
              {ruleDraft.scope_type === 'tag' && (
                <div className="rounded-xl border border-slate-200 bg-white p-3">
                  <TagConditionPicker value={parseTagFilter(ruleDraft.scope_value)} onChange={(v) => updateRuleField('scope_value', serializeTagFilter(v))} language={language} />
                  {hasTagFilterConditions(parseTagFilter(ruleDraft.scope_value)) && <p className="mt-2 text-[10px] text-slate-500">{countTagFilterConditions(parseTagFilter(ruleDraft.scope_value))} {L('项标签条件', 'tag conditions')}</p>}
                </div>
              )}
              <p className="text-[11px] leading-5 text-slate-600">
                {ruleDraft.scope_type === 'global'
                  ? (draftIsHostMetric ? L('宿主机指标由平台资源监控，范围固定为全局。', 'Host metrics use platform resource monitoring and always match globally.') : L('匹配所有支持该指标的设备。', 'Matches all devices that support the metric.'))
                  : scopeTargetDescription(ruleDraft.scope_type, language)}
              </p>
              {!draftIsHostMetric && scopeCatalogLoading && <p className="text-[10px] text-slate-400">{L('正在读取资产选项…', 'Loading asset options…')}</p>}
              {!draftIsHostMetric && scopeCatalogError && (
                <p className="text-[10px] text-amber-700">
                  {scopeCatalogError === 'forbidden' ? L('当前账号无权读取资产选项，可手动输入范围值。', 'You cannot read asset options; enter a scope value manually.') : L('资产选项加载失败，可手动输入，或重试。', 'Asset options failed to load; enter a value or retry.')}
                  {scopeCatalogError === 'error' && <button type="button" onClick={() => void loadScopeCatalog()} className="ml-1 font-semibold underline">{L('重试', 'Retry')}</button>}
                </p>
              )}
            </div>
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <label className="text-sm text-black/65">
                <span>{L('告警级别', 'Severity')}</span>
                <select value={ruleDraft.severity} onChange={(e) => updateRuleField('severity', e.target.value as AlertRuleSettings['severity'])} className="mt-2 w-full rounded-xl border border-black/10 px-3 py-2 text-[var(--ui-fg)] outline-none">
                  {ALERT_SEVERITY_OPTIONS.map((s) => <option key={s} value={s}>{severityLabel(s, language)}</option>)}
                </select>
              </label>
              {METRIC_META.get(ruleDraft.metric_type)?.th === null ? (
                <div className="text-sm text-black/65">
                  <span>{L('触发条件', 'Trigger Mode')}</span>
                  <div className="mt-2 flex h-[42px] items-center rounded-xl border border-slate-200 bg-slate-50 px-3 text-xs font-medium text-slate-600">
                    {L('状态型规则（异常即触发，无需阈值）', 'State-based rule (triggers on state fault, no threshold)')}
                  </div>
                </div>
              ) : (
                <label className="text-sm text-black/65">
                  <span>{L('阈值', 'Threshold')}</span>
                  <input type="number" min="0" value={ruleDraft.threshold ?? ''} onChange={(e) => updateRuleField('threshold', e.target.value === '' ? null : Number(e.target.value))} className={`${alertInputClass} mt-2 rounded-xl px-3 py-2`} />
                </label>
              )}
            </div>
            <details className="rounded-2xl border border-black/[0.06] bg-white px-4 py-3">
              <summary className="flex cursor-pointer list-none items-center gap-2 text-sm font-semibold text-[var(--ui-fg)]"><ChevronRight size={14} />{L('高级：触发与重复控制', 'Advanced: trigger and repeat controls')}</summary>
              <div className="mt-3 grid grid-cols-1 gap-4 md:grid-cols-2">
                <label className="text-sm text-black/65">
                  <span>{L('持续时间(秒)', 'Duration (sec)')}</span>
                  <input type="number" min="0" max="3600" value={ruleDraft.for_duration_seconds} onChange={(e) => updateRuleField('for_duration_seconds', Number(e.target.value))} className={`${alertInputClass} mt-2 rounded-xl px-3 py-2`} placeholder={L('0=立即触发', '0=immediate')} />
                </label>
                <label className="text-sm text-black/65">
                  <span>{L('重复通知抑制窗口(秒)', 'Repeat suppression window (sec)')}</span>
                  <input type="number" min="0" max="86400" value={ruleDraft.notification_repeat_window_seconds} onChange={(e) => updateRuleField('notification_repeat_window_seconds', Number(e.target.value))} className={`${alertInputClass} mt-2 rounded-xl px-3 py-2`} />
                </label>
              </div>
            </details>
            {draftIsHostMetric ? (
              <div className="rounded-xl border border-slate-200 bg-slate-50 px-3 py-3 text-xs leading-5 text-slate-600">{L('宿主机 CPU、内存和磁盘规则只用于计算平台健康状态，不会通过 Webhook、邮件或通知组发送告警。', 'Host CPU, memory, and disk rules only calculate platform health status. They do not send alerts through Webhook, email, or notification groups.')}</div>
            ) : (() => {
              const isFollowGlobal = (ruleDraft.notification_channels || []).includes('workspace');
              const enabledGlobalChannels = tenantChannels.filter((c) => c.id !== 'workspace' && c.enabled);
              const channelStatusMap = new Map(tenantChannels.map((c) => [c.id, c]));
              return (
                <fieldset className="rounded-2xl border border-slate-200 bg-slate-50/70 px-4 py-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <legend className="text-sm font-semibold text-slate-800">{L('通知规则', 'Notification rules')}</legend>
                    <div className="inline-flex rounded-lg border border-slate-200 bg-white p-0.5 text-[11px] font-semibold">
                      <button
                        type="button"
                        onClick={() => updateRuleField('notification_channels', ['workspace'])}
                        className={`rounded-md px-2.5 py-1 transition-colors ${isFollowGlobal ? 'bg-cyan-700 text-white shadow-sm' : 'text-slate-600 hover:text-slate-900'}`}
                      >
                        {L('跟随租户全局（默认）', 'Follow Global (Default)')}
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          const defaultCustom = enabledGlobalChannels
                            .map((c) => c.id)
                            .filter((id): id is 'feishu' | 'email' => id === 'feishu' || id === 'email');
                          updateRuleField('notification_channels', defaultCustom.length > 0 ? defaultCustom : ['feishu']);
                        }}
                        className={`rounded-md px-2.5 py-1 transition-colors ${!isFollowGlobal ? 'bg-cyan-700 text-white shadow-sm' : 'text-slate-600 hover:text-slate-900'}`}
                      >
                        {L('自定义渠道', 'Custom Channels')}
                      </button>
                    </div>
                  </div>
                  {isFollowGlobal ? (
                    <div className="mt-2.5 flex flex-wrap items-center gap-2 rounded-xl border border-emerald-200/80 bg-emerald-50/60 px-3 py-2.5 text-xs text-emerald-900">
                      <span className="font-semibold">{L('当前生效全局渠道：', 'Active tenant channels:')}</span>
                      {enabledGlobalChannels.length > 0 ? enabledGlobalChannels.map((c) => (
                        <span key={c.id} className="inline-flex items-center rounded-md border border-emerald-200 bg-white px-2 py-0.5 text-[11px] font-semibold text-emerald-800">{c.label}</span>
                      )) : (
                        <span className="text-amber-700">{L('尚未启用全局通知渠道（请前往通知设置配置飞书或邮件）', 'No global channels enabled yet (configure Feishu or Email in notification settings)')}</span>
                      )}
                    </div>
                  ) : (
                    <div className="mt-2.5 grid gap-2 sm:grid-cols-2" role="group" aria-label={L('告警通知规则', 'Alert notification rules')}>
                      {NOTIFICATION_CHANNEL_OPTIONS.map((opt) => {
                        const selected = (ruleDraft.notification_channels || []).filter((c) => c !== 'workspace').includes(opt.value);
                        const chInfo = channelStatusMap.get(opt.value);
                        const isConfigured = chInfo ? chInfo.enabled : true;
                        const Icon = opt.icon;
                        return (
                          <label key={opt.value} title={L(opt.titleZh, opt.titleEn)} className={`flex cursor-pointer items-start gap-2.5 rounded-xl border px-3 py-2.5 transition-colors ${selected ? 'border-cyan-300 bg-cyan-50/80 text-cyan-900' : 'border-slate-200 bg-white text-slate-600'} ${!isConfigured ? 'opacity-70' : ''}`}>
                            <input type="checkbox" checked={selected} onChange={() => setRuleDraft((p) => (p ? { ...p, notification_channels: toggleAlertNotificationChannel(p.notification_channels, opt.value) } : p))} aria-label={L(opt.zh, opt.en)} className="mt-0.5 h-4 w-4 shrink-0 accent-cyan-700" />
                            <Icon size={15} aria-hidden="true" className="mt-0.5 shrink-0" />
                            <span className="min-w-0 flex-1">
                              <span className="flex items-center gap-1.5 text-xs font-semibold">
                                <span>{L(opt.zh, opt.en)}</span>
                                {chInfo && (
                                  <span className={`rounded px-1.5 py-0.2 text-[10px] font-medium ${chInfo.enabled ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-100 text-slate-500'}`}>
                                    {chInfo.enabled ? L('已启用', 'Enabled') : L('未配置', 'Not configured')}
                                  </span>
                                )}
                              </span>
                              <span className="mt-0.5 block text-[10px] leading-4 text-slate-500">{L(opt.titleZh, opt.titleEn)}</span>
                            </span>
                          </label>
                        );
                      })}
                    </div>
                  )}
                  {(notificationGroupsLoading || notificationGroupsError || notificationGroups.length > 0) && (
                    <div className="mt-3 border-t border-slate-200 pt-3">
                      <div className="flex items-center justify-between">
                        <p className="text-xs font-semibold text-slate-800">{L('通知组', 'Notification groups')}</p>
                        {notificationGroupsLoading && <RefreshCw size={14} className="animate-spin text-cyan-600" />}
                      </div>
                      {notificationGroupsError ? (
                        <div className="mt-2 rounded-lg border border-rose-100 bg-rose-50 px-3 py-2 text-[11px] text-rose-700">
                          <p>{notificationGroupsError === 'forbidden' ? L('当前账号没有读取通知组目录的权限。', 'You do not have permission to read notification groups.') : L('通知组目录加载失败。', 'Failed to load notification groups.')}</p>
                          {notificationGroupsError === 'error' && <button type="button" onClick={() => void loadNotificationGroups()} className="mt-1 font-semibold underline">{L('重试', 'Retry')}</button>}
                        </div>
                      ) : (
                        <div className="mt-2 grid max-h-40 gap-2 overflow-y-auto sm:grid-cols-2">
                          {notificationGroups.map((g) => {
                            const sel = (ruleDraft.notification_group_names || []).includes(g.name);
                            return (
                              <label key={g.name} className={`flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 ${sel ? 'border-violet-300 bg-violet-50 text-violet-900' : 'border-slate-200 bg-white text-slate-600'}`}>
                                <input type="checkbox" checked={sel} onChange={() => setRuleDraft((p) => { if (!p) return p; const s = new Set(p.notification_group_names || []); if (s.has(g.name)) s.delete(g.name); else s.add(g.name); return { ...p, notification_group_names: Array.from(s) }; })} className="h-4 w-4 accent-violet-700" />
                                <span className="min-w-0 flex-1 truncate text-xs font-semibold">{g.name}</span>
                                <span className="text-[10px] text-slate-500">{g.member_count}</span>
                              </label>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  )}
                </fieldset>
              );
            })()}
            <label className="flex cursor-pointer items-center justify-between rounded-2xl border border-slate-200/80 bg-[#f7f8fb] px-4 py-3 text-sm text-slate-700">
              <span className="font-medium">{L('启用此规则', 'Enable this rule')}</span>
              <input type="checkbox" checked={ruleDraft.enabled} onChange={(e) => updateRuleField('enabled', e.target.checked)} className="h-4 w-4 accent-cyan-700" />
            </label>
            {isAdmin ? (
              <div className="flex items-center gap-2 rounded-2xl border border-emerald-200/80 bg-emerald-50/60 px-4 py-3 text-xs font-medium text-emerald-800">
                <Shield size={14} className="shrink-0 text-emerald-600" />
                <span>{L('管理员身份免审批：保存后立即生效，并自动记入操作审计日志。', 'Administrator privilege: approval bypassed; changes take effect immediately and are audit-logged.')}</span>
              </div>
            ) : (
              <div className="rounded-2xl border border-black/5 overflow-hidden">
                <div className="bg-slate-50 px-4 py-3 border-b border-black/5 flex items-center justify-between">
                  <span className="text-xs font-bold text-[var(--ui-fg)] flex items-center gap-1.5"><Shield size={14} className="text-cyan-600" />{L('变更审批授权', 'Approval Authorization')}</span>
                  <span className="text-xs text-amber-700 font-semibold bg-amber-50 px-2.5 py-0.5 rounded-lg border border-amber-200">{L('运维员变更需审批', 'Operator Approval Required')}</span>
                </div>
                <div className="p-4 bg-white">
                  <ApprovalPanel
                    flow={saveApproval} approvers={approvers} language={language} tone="cyan"
                    reasonLabel={L('变更原因说明', 'Reason for Change')}
                    reasonPlaceholder={L('输入为什么启用/停用/修改此规则...', 'Enter reason for this change...')}
                    verifiedText={L('审批验证已通过，随时可保存生效', 'Approval verified. You can save changes now.')}
                    onRequest={() => void saveApproval.request({
                      approval_type: 'alert_rule',
                      config_reason: saveApproval.reason || L(`修改告警规则: ${ruleDraft.name}`, `Update alert rule: ${ruleDraft.name}`),
                      device_hostname: ruleDraft.scope_value || L('全局范围', 'Global'),
                      operation_manifest: buildRuleManifest(),
                      extra_fields: {
                        action_type: L('告警规则变更', 'Alert Rule Change'),
                        schedule_desc: L(`${ruleDraft.metric_type} (${ruleDraft.severity}) 阈值: ${ruleDraft.threshold ?? '状态型'}`, `${ruleDraft.metric_type} (${ruleDraft.severity}) threshold: ${ruleDraft.threshold ?? 'state'}`),
                        operation: editingRuleId ? 'UPDATE' : 'CREATE',
                      },
                      sentToast: L('验证码已发送至审批人', 'Code sent to approver'),
                    })}
                    onVerify={() => void saveApproval.verify('alert_rule', buildRuleManifest(), L('审批验证通过', 'Approval verified'))}
                  />
                </div>
              </div>
            )}
            {editingRuleId && ruleHistory.length > 0 && (
              <div className="rounded-2xl border border-black/[0.06] bg-black/[0.015]">
                <button type="button" onClick={() => setHistoryExpanded((v) => !v)} className="flex w-full items-center gap-2 px-4 py-3 text-left text-sm font-medium text-black/55">
                  {historyExpanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                  {L(`变更历史 (${ruleHistory.length})`, `Change history (${ruleHistory.length})`)}
                </button>
                {historyExpanded && (
                  <div className="max-h-48 overflow-y-auto border-t border-black/5 px-4 py-2">
                    {ruleHistory.map((h) => (
                      <div key={h.id} className="flex items-start gap-3 border-b border-black/[0.03] py-2 last:border-0 text-xs">
                        <span className="shrink-0 text-black/35">{formatTs(h.created_at)}</span>
                        <span className="text-black/50">{h.changed_by || 'system'}</span>
                        <span className="flex-1 truncate text-black/60">{h.snapshot?.name ? `${h.snapshot.name} — ${h.snapshot.severity} / ${h.snapshot.threshold ?? 'state'}` : L('快照', 'snapshot')}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </CrudModal>
      {/* Scope Device Picker Modal */}
      <CrudModal
        open={scopeDevicePickerOpen}
        onClose={() => { setScopeDevicePickerOpen(false); setPendingScopeDeviceIds([]); }}
        title={L('确认执行机器', 'Confirm execution machines')}
        description={scopeDeviceSearchQuery
          ? L(`搜索“${scopeDeviceSearchQuery}” · 命中 ${scopeDeviceSearchTotal} 台 · 列表 ${scopeDevicePickerDevices.length} 台`, `Search “${scopeDeviceSearchQuery}” · ${scopeDeviceSearchTotal} matches · ${scopeDevicePickerDevices.length} listed`)
          : L(`已确认 ${selectedScopeDevices.length} 台 · 可在此调整执行机器`, `${selectedScopeDevices.length} confirmed · review execution machines here`)}
        language={language}
        size="lg"
        submitLabel={L(`确认选择 · ${pendingScopeDeviceIds.length} 台`, `Confirm · ${pendingScopeDeviceIds.length}`)}
        submitDisabled={Boolean(scopeDeviceSearchQuery.trim() && scopeDeviceSearchTotal > scopeDeviceCandidates.length)}
        onSubmit={confirmScopeDeviceSelection}
        footerExtra={
          <button
            type="button"
            onClick={() => {
              const candIds = scopeDeviceCandidates.map((d) => d.id);
              const allSel = candIds.length > 0 && candIds.every((id) => pendingScopeDeviceIds.includes(id));
              if (allSel) { setPendingScopeDeviceIds((c) => c.filter((id) => !candIds.includes(id))); return; }
              const next = Array.from(new Set([...pendingScopeDeviceIds, ...candIds]));
              if (next.length > 200) { showToast(L('单条规则最多选择 200 台执行机器', 'A rule can target at most 200 execution machines'), 'error'); return; }
              setPendingScopeDeviceIds(next);
            }}
            className="text-xs font-semibold text-cyan-700 hover:text-cyan-900"
          >
            {scopeDeviceCandidates.length > 0 && scopeDeviceCandidates.every((d) => pendingScopeDeviceIds.includes(d.id)) ? L('取消选择当前结果', 'Clear current results') : L('选择当前结果', 'Select current results')}
          </button>
        }
      >
        <div className="space-y-2">
          {scopeDeviceSearchTotal > scopeDeviceCandidates.length && (
            <p className="text-xs text-amber-700">{L('结果较多，仅显示前 50 台；请缩小搜索词后再确认。', 'Only the first 50 results are shown; refine the query to confirm a narrower set.')}</p>
          )}
          <div className="max-h-[55vh] overflow-y-auto rounded-xl border border-slate-200 dark:border-white/10">
            {scopeDevicePickerDevices.map((d) => {
              const checked = pendingScopeDeviceIds.includes(d.id);
              const ip = d.management_ip || d.ip_address || L('无管理 IP', 'No management IP');
              const meta = [d.site, d.role, d.platform, d.serial_number && `SN ${d.serial_number}`, d.asset_tag && `${L('资产', 'Asset')} ${d.asset_tag}`].filter(Boolean).join(' · ');
              return (
                <label key={d.id} className={`grid cursor-pointer grid-cols-[auto_minmax(0,1fr)] items-start gap-3 border-b border-slate-100 px-3.5 py-2 last:border-b-0 ${checked ? 'bg-cyan-50/70' : 'hover:bg-slate-50'}`}>
                  <input type="checkbox" checked={checked} onChange={() => {
                    if (!checked && pendingScopeDeviceIds.length >= 200) { showToast(L('单条规则最多选择 200 台执行机器', 'A rule can target at most 200 execution machines'), 'error'); return; }
                    setPendingScopeDeviceIds((c) => (checked ? c.filter((id) => id !== d.id) : [...c, d.id]));
                  }} className="mt-0.5 h-3.5 w-3.5 accent-cyan-700" />
                  <span className="min-w-0">
                    <span className="flex flex-wrap items-center gap-x-2 text-xs">
                      <span className="truncate font-semibold text-slate-800">{d.hostname || d.id}</span>
                      <span className="font-mono text-[10px] text-cyan-800">{ip}</span>
                    </span>
                    {meta && <span className="mt-0.5 block truncate text-[10px] text-slate-500">{meta}</span>}
                  </span>
                </label>
              );
            })}
          </div>
        </div>
      </CrudModal>
      {/* Delete Approval Modal */}
      <CrudModal
        open={deleteApprovalOpen}
        onClose={() => { deleteApproval.reset(); setDeleteApprovalOpen(false); }}
        title={L('删除安全校验与工单授权', 'Delete Security Verification')}
        language={language}
        size="sm"
        submitting={saving}
        submitLabel={L('确认安全删除', 'Secure Delete')}
        submitDisabled={!isAdmin && deleteApproval.status !== 'verified'}
        onSubmit={executeDelete}
      >
        <div className="space-y-4 text-xs text-slate-600">
          <div className="bg-slate-50 p-3 rounded-xl border border-slate-100 space-y-1">
            <span className="text-[10px] text-slate-400 font-semibold">{L('即将永久删除规则', 'Target Rule(s) to Delete')}</span>
            <div className="font-bold text-slate-800 text-sm truncate">{deleteTargetNames}</div>
          </div>
          {isAdmin ? (
            <div className="flex items-center gap-2 rounded-xl border border-emerald-200/80 bg-emerald-50/60 px-3 py-2.5 text-xs font-medium text-emerald-800">
              <Shield size={14} className="shrink-0 text-emerald-600" />
              <span>{L('管理员身份免审批，确认后将永久删除并记入操作审计。', 'Administrator privilege: approval bypassed; deletion will be audit-logged.')}</span>
            </div>
          ) : (
            <ApprovalPanel
              flow={deleteApproval} approvers={approvers} language={language} tone="rose"
              reasonLabel={L('删除原因说明', 'Deletion Reason')}
              reasonPlaceholder={L('输入删除原因...', 'Enter reason...')}
              verifiedText={L('删除已获得安全授权，可执行永久删除。', 'Deletion authorized. Safe to execute deletion.')}
              onRequest={() => void deleteApproval.request({
                approval_type: 'alert_rule_delete',
                config_reason: deleteApproval.reason || L(`删除告警规则: ${deleteTargetNames}`, `Delete alert rules: ${deleteTargetNames}`),
                device_hostname: '',
                operation_manifest: buildDeleteManifest(),
                extra_fields: { action_type: L('告警规则删除', 'Alert Rule Deletion'), operation: 'DELETE' },
                sentToast: L('删除验证码已发至审批人', 'Delete code sent to approver'),
              })}
              onVerify={() => void deleteApproval.verify('alert_rule_delete', buildDeleteManifest(), L('删除审批验证通过', 'Delete approval verified'))}
            />
          )}
        </div>
      </CrudModal>
    </>
  );
};

export default AlertRulesTab;

