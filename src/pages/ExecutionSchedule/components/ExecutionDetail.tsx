import React from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { X, Activity, RotateCcw, AlertTriangle, Search, FileText, FileJson, ChevronRight, Loader2, Table2, Copy, Check, Download } from 'lucide-react';
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip as RTooltip, ResponsiveContainer } from 'recharts';
import { DataTable } from '../../../components/DataTable';
import OutputActions from '../../../components/OutputActions';
import { ActionIconButton, ActionIconGroup } from '../../../components/ui/ActionIconButton';
import { TableExportMenu } from '../../../components/ui/TableExportMenu';
import { TableActionCell, TableActionHeader } from '../../../components/ui/TableActionColumn';
import Pagination from '../../../components/Pagination';
import type { UnifiedExecutionLog, InspDetailTab, PlaybookExecutionApproval, ConfigBackupRunDetail, BackupDetailStatus } from '../types';
import type { Device } from '../../../types';
import { splitOutputByCommand, downloadInspJSON } from '../helpers';
import { buildPlaybookMarkdownReport, classifyCommandBlock, parseStructuredInspectionOutput, triggerTextDownload } from '../playbookOutputParser';
import { buildExecutionSnapshotExportData, getExecutionSnapshotCells } from '../executionSnapshotExport';
import { useEscapeClose } from '../../../hooks/useEscapeClose';
import { useIsMobile } from '../../../hooks/useIsMobile';
import { MobileCard, MobileCardField, MobileCardList } from '../../../components/ui/MobileCardList';

type InspectionHealthKind = 'healthy' | 'warning' | 'critical' | 'not_collected' | 'unknown';
interface InspectionSummaryIssue { severity: 'critical' | 'warning'; reason: string; suggestion: string; key: string; }

const stripLinuxHealthRating = (output: string) => output.split(/\r?\n/).filter((l) => !/^\s*(?:综合健康评级|overall health rating)\s*[:：]/i.test(l)).join('\n');
const normalizeInspectionHealth = (value: unknown): InspectionHealthKind => {
  const s = String(value ?? '').trim().toLowerCase().replace(/[\s-]+/g, '_');
  if (['healthy', 'success', 'ok', 'normal', 'passed', 'pass'].includes(s)) return 'healthy';
  if (['warning', 'warn', 'degraded'].includes(s)) return 'warning';
  if (['critical', 'error', 'failed', 'failure', 'unhealthy', 'down', 'offline'].includes(s)) return 'critical';
  if (['not_collected', 'unavailable', 'unchecked'].includes(s)) return 'not_collected';
  return 'unknown';
};
const parseInspectionJson = <T,>(value: unknown, fallback: T): T => {
  if (typeof value !== 'string') return (value as T) ?? fallback;
  try { return JSON.parse(value) as T; } catch { return fallback; }
};
const ISSUE_LABELS: Record<InspectionHealthKind, [string, string]> = {
  healthy: ['运行正常', 'Healthy'], warning: ['需要关注', 'Warning'], critical: ['需要处理', 'Critical'], not_collected: ['未采集', 'Not collected'], unknown: ['状态未知', 'Unknown'],
};
const METRIC_LABELS: Record<InspectionHealthKind, [string, string]> = {
  healthy: ['正常', 'Normal'], warning: ['告警', 'Alert'], critical: ['故障', 'Failure'], not_collected: ['未采集', 'Not collected'], unknown: ['状态未知', 'Unknown'],
};
const CONN_LABELS: Record<InspectionHealthKind, [string, string]> = {
  healthy: ['OK', 'OK'], warning: ['WARN', 'WARN'], critical: ['FAIL', 'FAIL'], not_collected: ['未采集', 'NOT COLLECTED'], unknown: ['未知', 'UNKNOWN'],
};
const CONN_TONE: Record<InspectionHealthKind, string> = { healthy: 'text-emerald-400', warning: 'text-amber-400', critical: 'text-red-400', not_collected: 'text-slate-400', unknown: 'text-slate-400' };
const getInspectionIssueLabel = (s: InspectionHealthKind, zh: boolean) => ISSUE_LABELS[s][zh ? 0 : 1];
const normalizeConnectivity = (value: unknown): InspectionHealthKind => {
  if (value === null || value === undefined || String(value).trim() === '') return 'not_collected';
  if (value === true || value === 1 || String(value).trim() === '1') return 'healthy';
  if (value === false || value === 0 || String(value).trim() === '0') return 'critical';
  return normalizeInspectionHealth(value);
};

const getMetricValueStatus = (key: string, value: unknown, evaluatedStatus: unknown, expectedValue?: unknown, category?: unknown): InspectionHealthKind => {
  const comp = /_(fan|psu)$/i.test(key);
  const raw = value && typeof value === 'object' ? (value as any).value : value;
  const nv = String(raw ?? '').trim().toLowerCase();
  const explicit = normalizeInspectionHealth(evaluatedStatus);
  const hasExplicitUnknown = evaluatedStatus !== null && evaluatedStatus !== undefined && String(evaluatedStatus).trim() !== '' && explicit === 'unknown';
  const missing = raw === null || raw === undefined || ['', 'unknown', 'unavailable', 'not_collected', 'not collected', 'n/a', 'na', 'null', 'none', '--'].includes(nv);
  if ((comp && nv === '3') || explicit === 'not_collected') return 'not_collected';
  if (missing) return hasExplicitUnknown || nv === 'unknown' ? 'unknown' : 'not_collected';
  if (explicit !== 'unknown') return explicit;
  const exp = String(expectedValue ?? '').trim().toLowerCase();
  if (comp && ['0', '1', '2'].includes(nv)) return nv === '2' ? 'critical' : nv === '1' ? 'warning' : (exp && !['ok', 'normal', '0'].includes(exp) ? 'warning' : 'healthy');
  if (comp && ['ok', 'normal', 'up', 'true', 'running', 'operational', 'ready', 'active'].includes(nv)) return 'healthy';
  if (['warning', 'warn', 'degraded'].includes(nv)) return 'warning';
  if (['critical', 'error', 'failed', 'fail', 'failure', 'unhealthy', 'down', 'offline', 'alarm', 'false', '0'].includes(nv)) return comp ? 'critical' : 'warning';
  if (exp && (nv === exp || (String(category ?? '').toLowerCase() === 'compliance' && nv.includes(exp) && !/^(?:un|not|no|non)/.test(nv)))) return 'healthy';
  if (['healthy', 'success', 'ok', 'normal', 'up', 'true', '1', 'running', 'operational', 'ready', 'active'].includes(nv)) return exp ? 'warning' : 'healthy';
  return 'warning';
};

const buildInspectionSummary = (res: any, analysis: any[], findings: any[], correlatedRisks: any[], metrics: Record<string, any>, zh: boolean) => {
  const candidates: InspectionSummaryIssue[] = [];
  const issueCounts = new Map<string, 'critical' | 'warning'>();
  const norm = (v: unknown) => String(v ?? '').trim().toLowerCase().replace(/[^a-z0-9\u4e00-\u9fff]/g, '');
  const aliasesMatch = (l: string[], r: string[]) => l.some((a) => { const n = norm(a); return n.length >= 2 && r.some((b) => norm(b) === n); });
  const msgMatches = (m: string, aliases: string[]) => { const nm = norm(m); return aliases.some((a) => { const na = norm(a); return na.length >= 2 && nm.includes(na); }); };
  const cfgSources = [res?.metric_config, res?.metric_configs, res?.inspection_items];
  const findCfg = (key: string) => cfgSources.map((s: any) => Array.isArray(s) ? s.find((i: any) => String(i?.check_key || i?.key || i?.id || '') === key) : s && typeof s === 'object' ? s[key] : undefined).find(Boolean);
  const cfgAliases = (c: any) => [c?.check_key, c?.key, c?.id, c?.name, c?.name_zh].filter(Boolean).map(String);
  const connKey = (f: any): string | null => {
    if (String(f?.type || '').trim().toLowerCase() !== 'connectivity_error') return null;
    const d = [f?.message, f?.label, f?.key, f?.check_key, f?.raw_error].filter(Boolean).map(String).join(' ').toLowerCase();
    return /icmp|ping/.test(d) ? 'connectivity:icmp' : /ssh/.test(d) ? 'connectivity:ssh' : null;
  };
  const analysisEntries = analysis.map((item, idx) => ({
    item, metricKey: String(item?.key || item?.check_key || item?.metric || item?.conclusion || `metric-${idx}`),
    aliases: [item?.key, item?.check_key, item?.metric, item?.name, item?.name_zh].filter(Boolean).map(String),
    severity: normalizeInspectionHealth(item?.status),
  }));
  const pushIssue = (issue: InspectionSummaryIssue) => {
    const prev = issueCounts.get(issue.key);
    if (!prev || (prev === 'warning' && issue.severity === 'critical')) issueCounts.set(issue.key, issue.severity);
    candidates.push(issue);
  };
  analysisEntries.forEach(({ item, metricKey, severity }) => {
    if (severity === 'critical' || severity === 'warning') pushIssue({ severity, reason: String(item?.conclusion || item?.metric || ''), suggestion: String(item?.suggestion || ''), key: `metric:${metricKey}` });
  });
  const metricStatusIssues = Object.entries(metrics || {}).flatMap(([statusField, rawStatus]) => {
    if (!/_status$/i.test(statusField)) return [];
    const severity = normalizeInspectionHealth(rawStatus);
    if (severity !== 'critical' && severity !== 'warning') return [];
    const metricKey = statusField.replace(/_evaluation_status$/i, '').replace(/_status$/i, '');
    const config = findCfg(metricKey);
    const metricAliases = [metricKey, metricKey.replace(/_/g, ' '), ...cfgAliases(config)];
    const matched = analysisEntries.find((e) => aliasesMatch(e.aliases, metricAliases));
    const metricName = String(config?.name_zh || config?.name || matched?.item?.metric || metricKey.replace(/_/g, ' '));
    return [{ severity, reason: `${metricName}：${getInspectionIssueLabel(severity, zh)}`, suggestion: '', key: `metric:${matched?.metricKey || metricKey}`, aliases: [...metricAliases, ...(matched?.aliases || [])] }];
  });
  metricStatusIssues.forEach(({ aliases: _a, ...issue }) => pushIssue(issue));
  findings.forEach((f, idx) => {
    const severity = normalizeInspectionHealth(f?.severity);
    if (severity !== 'critical' && severity !== 'warning') return;
    const msg = String(f?.message || f?.label || '');
    const fa = [f?.key, f?.metric_key, f?.check_key, f?.metric, f?.name, f?.name_zh].filter(Boolean).map(String);
    const ma = analysisEntries.find((e) => aliasesMatch(e.aliases, fa) || msgMatches(msg, e.aliases));
    const mm = metricStatusIssues.find((i) => aliasesMatch(i.aliases, fa) || msgMatches(msg, i.aliases));
    pushIssue({ severity, reason: msg, suggestion: String(f?.suggestion || ''), key: connKey(f) || (ma ? `metric:${ma.metricKey}` : mm?.key || `finding:${f?.type || 'issue'}:${msg || idx}`) });
  });
  correlatedRisks.forEach((r, idx) => {
    const severity = normalizeInspectionHealth(r?.severity);
    if (severity === 'critical' || severity === 'warning') pushIssue({ severity, reason: String(r?.description || r?.rule_name || ''), suggestion: String(r?.suggestion || ''), key: `risk:${String(r?.rule_name || r?.description || `risk-${idx}`)}` });
  });
  if (normalizeConnectivity(res?.ping_ok) === 'critical') pushIssue({ severity: 'critical', reason: 'ICMP 连接失败', suggestion: '检查设备供电、网络路径和管理地址。', key: 'connectivity:icmp' });
  if (normalizeConnectivity(res?.ssh_ok) === 'critical') pushIssue({ severity: 'warning', reason: 'SSH 采集未成功', suggestion: '检查 SSH 服务、账号凭据和访问策略。', key: 'connectivity:ssh' });
  const notCollectedKeys = new Set<string>();
  Object.entries(metrics || {}).forEach(([k, v]) => {
    if (/_status$/i.test(k)) { const st = normalizeInspectionHealth(v); if (st === 'not_collected' || st === 'unknown') notCollectedKeys.add(k.replace(/_status$/i, '')); }
    else if (v && typeof v === 'object' && /未采集|not[ _-]?collected|unavailable/i.test(String((v as any).error || ''))) notCollectedKeys.add(k);
  });
  analysis.forEach((item, idx) => { const st = normalizeInspectionHealth(item?.status); if (st === 'not_collected' || st === 'unknown') notCollectedKeys.add(String(item?.key || item?.metric || `unknown-${idx}`)); });
  const primaryIssue = [...candidates].sort((l, r) => ((r.severity === 'critical' ? 2 : 1) - (l.severity === 'critical' ? 2 : 1)) || (Number(Boolean(r.suggestion)) - Number(Boolean(l.suggestion))))[0];
  const rank: Record<InspectionHealthKind, number> = { unknown: 0, not_collected: 0, healthy: 0, warning: 1, critical: 2 };
  const health = ([normalizeInspectionHealth(res?.health_status), ...issueCounts.values()] as InspectionHealthKind[]).reduce<InspectionHealthKind>(
    (cur, nxt) => (cur === 'unknown' && nxt !== 'unknown' ? nxt : rank[nxt] > rank[cur] ? nxt : cur), normalizeInspectionHealth(res?.health_status),
  );
  const isCore = (k: string) => !/_last$|_change_pct$/i.test(k) && /cpu|mem|memory|temp|fan|psu|uptime/i.test(k);
  const coreKeys = new Set<string>(), analyzedKeys = new Set<string>();
  analysis.forEach((item) => { const k = String(item?.key || item?.check_key || ''); if (k && isCore(k)) { analyzedKeys.add(k); coreKeys.add(k); } });
  Object.keys(metrics || {}).forEach((k) => { if (isCore(k) && (!/_status$/i.test(k) || analyzedKeys.has(k) || /^(fan|psu)_status$/i.test(k))) coreKeys.add(k); });
  const prio: Record<InspectionHealthKind, number> = { critical: 0, warning: 1, unknown: 2, not_collected: 2, healthy: 3 };
  const coreMetrics = [...coreKeys].flatMap((key) => {
    const aItem = analysis.find((i) => String(i?.key || i?.check_key || '') === key);
    const cfg = findCfg(key) || {};
    const raw = metrics[key];
    const value = raw === undefined ? aItem?.value : raw && typeof raw === 'object' ? (raw as any).value : raw;
    const unit = String(aItem?.unit || cfg?.unit || (raw && typeof raw === 'object' ? (raw as any).unit : '') || metrics[`${key}_unit`] || res?.metric_units?.[key] || '').trim();
    const isStatus = String(aItem?.parse_type || cfg?.parse_type || '').toLowerCase() === 'status' || unit.toLowerCase() === 'status' || /_(status|state|fan|psu)$/i.test(key);
    const label = String(aItem?.metric || aItem?.name_zh || cfg?.name_zh || cfg?.name || key.replace(/_/g, ' '));
    const evalSt = metrics[`${key}_status`] ?? metrics[`${key}_evaluation_status`] ?? aItem?.status;
    if (isStatus) {
      const status = getMetricValueStatus(key, value, evalSt, aItem?.expected_value || cfg?.expected_value || metrics[`${key}_expected_value`], aItem?.category || cfg?.category);
      return [{ key, label, value: METRIC_LABELS[status][zh ? 0 : 1], status }];
    }
    if (value === null || value === undefined || typeof value === 'object') return [];
    const status = normalizeInspectionHealth(evalSt), rv = String(value);
    const displayVal = !unit ? rv : (unit === '%' || /^°[CF]$/i.test(unit)) ? `${rv}${unit}` : `${rv} ${unit.toLowerCase() === 'count' ? (zh ? '个' : 'count') : unit}`;
    return [{ key, label, value: displayVal, status }];
  }).sort((l, r) => prio[l.status] - prio[r.status]).slice(0, 4).map(({ status: _s, ...m }) => m);
  const bySev = [...issueCounts.values()].reduce((c, s) => { c[s] += 1; return c; }, { critical: 0, warning: 0 });
  return { health, issueCount: issueCounts.size, criticalCount: bySev.critical, warningCount: bySev.warning, notCollectedCount: notCollectedKeys.size, primaryIssue, coreMetrics };
};

const parseInspectionResult = (res: any, zh: boolean) => {
  const arr = (v: unknown) => { const p = parseInspectionJson<unknown>(v, []); return Array.isArray(p) ? p : []; };
  const pm = parseInspectionJson<unknown>(res.metrics_json, {});
  const analysis = arr(res.analysis_json), findings = arr(res.findings_json), correlatedRisks = arr(res.correlated_risks_json);
  const metricsObj = pm && typeof pm === 'object' && !Array.isArray(pm) ? pm as Record<string, any> : {};
  return { analysis, findings, metricsObj, correlatedRisks, summary: buildInspectionSummary(res, analysis, findings, correlatedRisks, metricsObj, zh) };
};

interface InspectionViewProps {
  zh: boolean; inspectionDetail: any; selectedInspDeviceId: string | null; setSelectedInspDeviceId: (id: string | null) => void;
  collapsedCmds: Record<string, boolean>; toggleCmdCollapse: (cmd: string) => void; expandAllCmds: (cmds: string[]) => void; collapseAllCmds: (cmds: string[]) => void;
  inspParseResults: Record<string, { loading: boolean; data: any; error: string }>; inspCopiedKey: string | null;
  inspDetailTab: InspDetailTab; setInspDetailTab: (tab: InspDetailTab) => void;
  inspParseViewMode: Record<string, 'raw' | 'parsed'>; setInspParseViewMode: React.Dispatch<React.SetStateAction<Record<string, 'raw' | 'parsed'>>>;
  trendData: any; trendLoading: boolean; setTrendData: (d: any) => void;
  onParseCmd: (blockKey: string, platform: string, command: string, rawOutput: string) => void;
  onCopyText: (text: string, key: string) => void; onFetchTrend: (deviceId: string, metric: string) => void;
  setCollapsedCmds: React.Dispatch<React.SetStateAction<Record<string, boolean>>>;
  setInspParseResults: React.Dispatch<React.SetStateAction<Record<string, { loading: boolean; data: any; error: string }>>>;
}
interface ExecutionDetailProps extends InspectionViewProps {
  open: boolean; selectedLog: UnifiedExecutionLog | null; logDetailLoading: boolean; onClose: () => void;
  pbDetail: any; pbDevices: any[]; pbApprovals: PlaybookExecutionApproval[]; pbApprovalsLoading: boolean;
  pbApprovalActionId: string; pbApprovalError: string; onPlaybookApproval: (approval: PlaybookExecutionApproval, decision: 'approve' | 'reject') => void;
  selectedPbDevice: any; pbDeviceDetail: any; onSelectPbDevice: (deviceId: string) => void;
  backupRunDetail: ConfigBackupRunDetail | null; backupRunError: string; backupDevicePage: number; backupDeviceStatusFilter: BackupDetailStatus;
  onBackupDevicePageChange: (page: number) => void; onBackupDeviceStatusFilterChange: (status: BackupDetailStatus) => void; onRetryBackupRunDetails: () => void;
  devices: Device[];
}

const ParsedInspectionOutputTable: React.FC<{ data: { fields: string[]; records: Array<Record<string, unknown>> }; filename: string; zh: boolean; onDownloadJson: () => void }> = ({ data, filename, zh, onDownloadJson }) => {
  const tableRef = React.useRef<HTMLTableElement>(null);
  return (
    <div className="space-y-2">
      <div className="flex justify-end gap-1">
        <TableExportMenu tableRef={tableRef} filename={filename} language={zh ? 'zh' : 'en'} disabled={data.records.length === 0} />
        <ActionIconButton icon={FileJson} label={zh ? '下载解析结果 (JSON)' : 'Download parsed as JSON'} variant="accent" onClick={onDownloadJson} disabled={data.records.length === 0} />
      </div>
      <div className="overflow-x-auto custom-scrollbar-dark pb-2">
        <table ref={tableRef} className="nx-terminal-table w-full text-left border-collapse border border-white/10">
          <thead><tr className="bg-white/5 border-b border-white/10">{data.fields.map((f) => <th key={f} scope="col" className="px-3 py-2 text-[10px] font-bold text-cyan-400/80 uppercase tracking-wider border-r border-white/10 last:border-r-0">{f}</th>)}</tr></thead>
          <tbody className="divide-y divide-white/5">{data.records.map((rec, i) => <tr key={i} className="hover:bg-white/[0.03]">{data.fields.map((f) => <td key={f} className="px-3 py-2 text-[10px] text-white/60 whitespace-nowrap border-r border-white/5 last:border-r-0">{String(rec[f] ?? '—')}</td>)}</tr>)}</tbody>
        </table>
      </div>
    </div>
  );
};

const ExecutionDetail: React.FC<ExecutionDetailProps> = (props) => {
  const { zh, open, selectedLog, logDetailLoading, onClose, pbDetail, pbDevices, pbApprovals, pbApprovalsLoading, pbApprovalActionId, pbApprovalError, onPlaybookApproval, selectedPbDevice, pbDeviceDetail, onSelectPbDevice, backupRunDetail, backupRunError, backupDevicePage, backupDeviceStatusFilter, onBackupDevicePageChange, onBackupDeviceStatusFilterChange, onRetryBackupRunDetails, devices, collapsedCmds, toggleCmdCollapse, setCollapsedCmds } = props;
  useEscapeClose(open, onClose);
  if (!selectedLog) return null;
  const selDev = devices.find((d) => d.id === String(selectedPbDevice || ''));
  const isLinuxOutput = selectedLog.source === 'playbook' && (/linux|ubuntu|debian|centos|redhat|rhel|rocky|alma|suse|server/.test(`${selDev?.asset_type || ''} ${selDev?.platform || ''}`.toLowerCase()) || selectedLog.name.toLowerCase().includes('linux'));
  let authReason = '';
  if (selectedLog.source === 'playbook' && selectedLog.status === 'denied') {
    const phases = parseInspectionJson<any>(pbDetail?.phases_json, null);
    authReason = String(phases?.authorization?.reason || '');
  }
  const approvalMismatch = authReason.trim().toLowerCase() === 'scheduled job content changed after approval';
  const authReasonText = approvalMismatch
    ? (zh ? '执行时发现作业内容摘要与审批记录不一致，任务已拦截。请检查作业配置，并重新申请审批后再运行。' : 'The execution snapshot does not match its approved record, so this run was blocked. Review the job and request approval again before rerunning it.')
    : authReason || (zh ? '执行时未通过作业授权校验。' : 'The scheduled job did not pass its authorization check.');
  const isDeniedNotice = selectedLog.status === 'denied' && selectedLog.source !== 'inspection' && selectedLog.source !== 'config_backup';

  return (
    <AnimatePresence>
      {open && (
        <div className="fixed inset-0 z-[100] flex items-center justify-center p-0 sm:p-6 lg:p-8">
          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose} className="absolute inset-0 bg-black/50 backdrop-blur-sm" />
          <motion.div initial={{ opacity: 0, scale: 0.95, y: 20 }} animate={{ opacity: 1, scale: 1, y: 0 }} exit={{ opacity: 0, scale: 0.95, y: 20 }} className={`relative bg-white shadow-2xl w-full ${isDeniedNotice ? 'max-w-xl h-auto max-h-[92dvh] rounded-2xl mx-2 sm:mx-0' : 'max-w-6xl h-[100dvh] rounded-none sm:h-[90dvh] sm:rounded-[2rem] pb-[env(safe-area-inset-bottom,0px)]'} overflow-hidden flex flex-col z-10 border border-black/10`}>
            <div className="px-4 py-3 sm:px-6 sm:py-4 border-b border-black/5 flex items-center justify-between gap-2 bg-black/[0.015] flex-shrink-0">
              <div className="flex items-center gap-3">
                <div className="w-10 h-10 rounded-xl bg-indigo-50 flex items-center justify-center text-indigo-600 border border-indigo-100"><Activity size={18} /></div>
                <div><h3 className="text-base font-bold text-blue-900">{selectedLog.name}</h3><p className="text-[10px] text-black/30 font-mono mt-0.5">{zh ? '编号：' : 'ID: '}{selectedLog.id}</p></div>
              </div>
              <button onClick={onClose} className="p-2 rounded-xl text-black/20 hover:bg-black/5 hover:text-black/40 transition-all"><X size={20} /></button>
            </div>
            {selectedLog.source === 'playbook' && selectedLog.status === 'awaiting_approval' && (
              <div className="shrink-0 border-b border-violet-100 bg-violet-50/60 px-6 py-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="text-xs font-semibold text-violet-900">{zh ? '执行审批门' : 'Execution approval gates'}</div>
                  {pbApprovalsLoading && <Loader2 size={14} className="animate-spin text-violet-500" />}
                </div>
                {pbApprovalError && <div className="mt-2 rounded-lg bg-rose-50 px-2.5 py-2 text-[10px] text-rose-700">{pbApprovalError}</div>}
                <div className="mt-2 space-y-2">
                  {pbApprovals.map((a) => (
                    <div key={a.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-violet-100 bg-white px-3 py-2 text-[10px]">
                      <div className="min-w-0"><div className="font-semibold text-slate-800">{a.title || a.id}</div><div className="mt-0.5 text-slate-500">{a.message || (zh ? '审批通过前不会启动设备任务。' : 'Device tasks remain paused until approval.')}</div></div>
                      {a.status === 'PENDING' ? (
                        <div className="flex shrink-0 gap-1.5">
                          <button type="button" onClick={() => onPlaybookApproval(a, 'approve')} disabled={pbApprovalActionId === a.id} className="rounded-lg bg-emerald-600 px-2.5 py-1.5 font-semibold text-white disabled:opacity-50">{pbApprovalActionId === a.id ? '...' : (zh ? '批准' : 'Approve')}</button>
                          <button type="button" onClick={() => onPlaybookApproval(a, 'reject')} disabled={pbApprovalActionId === a.id} className="rounded-lg border border-rose-200 bg-white px-2.5 py-1.5 font-semibold text-rose-700 disabled:opacity-50">{zh ? '拒绝' : 'Reject'}</button>
                        </div>
                      ) : <span className={`rounded-full px-2 py-1 font-semibold ${a.status === 'APPROVED' ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700'}`}>{a.status}</span>}
                    </div>
                  ))}
                  {!pbApprovalsLoading && pbApprovals.length === 0 && <div className="text-[10px] text-violet-700/70">{zh ? '未找到审批记录。' : 'No approval records found.'}</div>}
                </div>
              </div>
            )}
            <div className={`${isDeniedNotice ? 'flex-none' : 'flex-1'} overflow-hidden relative`}>
              {logDetailLoading ? (
                <div className="h-full flex flex-col items-center justify-center text-black/20 gap-3"><RotateCcw size={32} className="animate-spin opacity-20" /><span className="text-xs font-bold">{zh ? '加载详情中...' : 'Loading details...'}</span></div>
              ) : selectedLog.source === 'inspection' ? (
                <InspectionView {...props} />
              ) : selectedLog.source === 'config_backup' ? (
                <ConfigBackupRunView zh={zh} selectedLog={selectedLog} detail={backupRunDetail} error={backupRunError} loading={logDetailLoading} page={backupDevicePage} statusFilter={backupDeviceStatusFilter} onPageChange={onBackupDevicePageChange} onStatusFilterChange={onBackupDeviceStatusFilterChange} onRetry={onRetryBackupRunDetails} />
              ) : selectedLog.status === 'denied' ? (
                <div className={`flex items-center justify-center bg-slate-50 px-6 ${isDeniedNotice ? 'py-5 sm:py-6' : 'h-full'}`}>
                  {approvalMismatch ? (
                    <section className="w-full rounded-2xl border border-amber-200 bg-white p-5 shadow-sm sm:p-6" role="status" aria-labelledby="approval-mismatch-title">
                      <div className="flex items-center gap-3">
                        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-amber-50 text-amber-700"><AlertTriangle size={19} aria-hidden="true" /></div>
                        <div className="min-w-0 flex-1"><h3 id="approval-mismatch-title" className="text-base font-semibold text-slate-900">{zh ? '权限校验未通过，作业未执行' : 'Authorization check failed; job not run'}</h3></div>
                      </div>
                    </section>
                  ) : (
                    <div className="max-w-2xl rounded-2xl border border-rose-200 bg-white p-6 shadow-sm" role="status">
                      <div className="flex items-center gap-2 text-sm font-bold text-rose-700"><AlertTriangle size={18} />{zh ? '作业未执行：权限校验拒绝' : 'Job not run: authorization denied'}</div>
                      <p className="mt-3 break-words text-xs leading-6 text-slate-600">{authReasonText}</p>
                    </div>
                  )}
                </div>
              ) : (
                <PlaybookView zh={zh} isLinuxOutput={isLinuxOutput} taskName={selectedLog.name || ''} startedAt={selectedLog.started_at || ''} pbDevices={pbDevices} selectedPbDevice={selectedPbDevice} pbDeviceDetail={pbDeviceDetail} onSelectPbDevice={onSelectPbDevice} devices={devices} collapsedCmds={collapsedCmds} toggleCmdCollapse={toggleCmdCollapse} setCollapsedCmds={setCollapsedCmds} />
              )}
            </div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  );
};

export const InspectionView: React.FC<InspectionViewProps> = ({
  zh, inspectionDetail, selectedInspDeviceId, setSelectedInspDeviceId, collapsedCmds, toggleCmdCollapse, expandAllCmds, collapseAllCmds,
  inspParseResults, inspCopiedKey, inspDetailTab, setInspDetailTab, inspParseViewMode, setInspParseViewMode,
  trendData, trendLoading, setTrendData, onParseCmd, onCopyText, onFetchTrend, setCollapsedCmds, setInspParseResults,
}) => {
  const summaryByDevice = React.useMemo(() => {
    const map = new Map<string, ReturnType<typeof buildInspectionSummary>>();
    (inspectionDetail?.results || []).forEach((r: any) => map.set(String(r.device_id), parseInspectionResult(r, zh).summary));
    return map;
  }, [inspectionDetail?.results, zh]);

  return (
    <div className="flex flex-col md:flex-row h-full min-h-0">
      <div className="w-full md:w-4/12 max-h-[40%] shrink-0 border-b border-black/5 md:max-h-none md:border-b-0 md:border-r flex flex-col md:h-full bg-slate-50/50">
        <div className="p-4 border-b border-black/5 bg-white flex items-center justify-between">
          <span className="text-xs font-bold text-black/50">{zh ? '设备巡检结果' : 'Inspection Results'}</span>
          <span className="text-[10px] font-bold text-black/20 uppercase tracking-widest tabular-nums">{inspectionDetail?.results?.length || 0} {zh ? '台设备' : 'Devices'}</span>
        </div>
        <div className="flex-1 overflow-auto p-2 space-y-1 custom-scrollbar">
          {(inspectionDetail?.results || []).map((res: any) => {
            const sel = selectedInspDeviceId === res.device_id;
            const hk = summaryByDevice.get(String(res.device_id))?.health ?? normalizeInspectionHealth(res.health_status);
            const tone = hk === 'healthy' ? (sel ? 'bg-emerald-400/20 text-emerald-300' : 'bg-emerald-50 text-emerald-600')
              : hk === 'warning' ? (sel ? 'bg-amber-400/20 text-amber-300' : 'bg-amber-50 text-amber-600')
              : hk === 'critical' ? (sel ? 'bg-red-400/20 text-red-300' : 'bg-red-50 text-red-600')
              : (sel ? 'bg-white/10 text-white/60' : 'bg-slate-100 text-slate-500');
            return (
              <div key={res.id} onClick={() => { setSelectedInspDeviceId(res.device_id); setCollapsedCmds({}); setInspParseResults({}); }} className={`flex items-center justify-between p-3 rounded-xl border cursor-pointer transition-all ${sel ? 'bg-blue-700 text-white border-transparent shadow-md' : 'bg-white border-black/5 hover:border-black/10 hover:shadow-sm'}`}>
                <div className="min-w-0">
                  <p className={`text-xs font-bold truncate ${sel ? 'text-white' : 'text-blue-900'}`}>{res.hostname}</p>
                  <p className={`text-[9px] font-mono mt-0.5 ${sel ? 'text-white/60' : 'text-black/30'}`}>{res.ip_address}</p>
                </div>
                <span className={`text-[11px] font-bold px-1.5 py-0.5 rounded ${tone}`}>{getInspectionIssueLabel(hk, zh)}</span>
              </div>
            );
          })}
        </div>
      </div>
      <div className="flex-1 flex flex-col bg-[#1E1E1E] overflow-hidden">
        {selectedInspDeviceId ? (() => {
          const res = inspectionDetail.results.find((r: any) => r.device_id === selectedInspDeviceId);
          if (!res) return null;
          const resultData = parseInspectionResult(res, zh);
          const pr = parseInspectionJson<unknown>(res.raw_outputs_json, {});
          const rawOutputs = pr && typeof pr === 'object' && !Array.isArray(pr) ? pr as Record<string, string> : {};
          const { analysis, findings, metricsObj, correlatedRisks } = resultData;
          const summary = summaryByDevice.get(String(res.device_id)) || resultData.summary;
          const pingStatus = normalizeConnectivity(res.ping_ok), sshStatus = normalizeConnectivity(res.ssh_ok);
          const complianceItems = analysis.filter((a: any) => a.category === 'compliance' || (a.key && String(a.key).includes('compliance')));
          const summaryTone = summary.health === 'critical' ? 'border-red-400/25 bg-red-500/10 text-red-200' : summary.health === 'warning' ? 'border-amber-400/25 bg-amber-500/10 text-amber-100' : summary.health === 'healthy' ? 'border-emerald-400/25 bg-emerald-500/10 text-emerald-100' : 'border-slate-400/20 bg-slate-500/10 text-slate-200';
          return (
            <>
              <div className="p-4 border-b border-white/10 bg-black/20 flex items-center justify-between">
                <div className="flex flex-col gap-1">
                  <span className="text-xs text-white/80 font-bold block">{res.hostname} ({res.ip_address})</span>
                  <div className="flex items-center gap-2">
                    <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded bg-white/5 ${CONN_TONE[pingStatus]}`}>Ping: {CONN_LABELS[pingStatus][zh ? 0 : 1]}</span>
                    <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded bg-white/5 ${CONN_TONE[sshStatus]}`}>SSH: {CONN_LABELS[sshStatus][zh ? 0 : 1]}</span>
                    {res.ssh_error && <span className="text-[10px] text-red-400/70 truncate max-w-[200px]" title={res.ssh_error}>{res.ssh_error}</span>}
                  </div>
                </div>
              </div>
              <div className="flex-1 overflow-auto custom-scrollbar-dark p-6 space-y-5 select-text">
                <section aria-label={zh ? '巡检结果摘要' : 'Inspection summary'} className={`rounded-2xl border p-4 sm:p-5 ${summaryTone}`}>
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <p className="text-[10px] font-bold uppercase tracking-widest opacity-60">{zh ? '巡检结论' : 'Inspection result'}</p>
                      <div className="mt-1 flex flex-wrap items-center gap-2">
                        <h4 className="text-base font-bold">{getInspectionIssueLabel(summary.health, zh)}</h4>
                        {res.health_score != null && <span className="text-xs opacity-70">{zh ? `评分 ${res.health_score}` : `Score ${res.health_score}`}</span>}
                      </div>
                    </div>
                    <div className="rounded-xl border border-white/10 bg-black/10 px-3 py-2 text-right">
                      <p className="text-[10px] opacity-60">{zh ? '异常项' : 'Issues'}</p>
                      <p className="mt-0.5 text-lg font-bold tabular-nums">{summary.issueCount}</p>
                      <p className="text-[10px] opacity-60">{zh ? `严重 ${summary.criticalCount} · 警告 ${summary.warningCount}` : `Critical ${summary.criticalCount} · Warnings ${summary.warningCount}`}</p>
                    </div>
                  </div>
                  {summary.primaryIssue ? (
                    <div className="mt-4 rounded-xl border border-white/10 bg-black/10 p-3">
                      <p className="text-[10px] font-bold uppercase tracking-widest opacity-60">{zh ? '优先处理' : 'Priority'}</p>
                      <p className="mt-1 text-sm font-semibold">{summary.primaryIssue.reason || (zh ? '发现需要关注的异常' : 'An issue needs attention')}</p>
                      {summary.primaryIssue.suggestion && <p className="mt-1 text-xs leading-relaxed opacity-75">{zh ? '建议：' : 'Next: '}{summary.primaryIssue.suggestion}</p>}
                    </div>
                  ) : (
                    <p className="mt-3 text-xs opacity-70">{summary.health === 'healthy' ? (zh ? '未发现需要处理的异常。' : 'No issues need attention.') : (zh ? '当前没有足够信息生成异常结论。' : 'There is not enough information for an issue summary.')}</p>
                  )}
                  {summary.notCollectedCount > 0 && <p className="mt-3 text-[11px] opacity-70">{zh ? `${summary.notCollectedCount} 项指标未采集或状态未知，不计为严重故障。` : `${summary.notCollectedCount} metrics were not collected or have unknown status; they are not counted as critical.`}</p>}
                  {summary.coreMetrics.length > 0 && (
                    <div className="mt-4 border-t border-white/10 pt-3">
                      <p className="text-[10px] font-bold uppercase tracking-widest opacity-60">{zh ? '核心指标' : 'Key metrics'}</p>
                      <div className="mt-2 flex flex-wrap gap-2">{summary.coreMetrics.map((m) => <div key={m.key} className="min-w-[110px] rounded-lg border border-white/10 bg-black/10 px-3 py-2"><p className="text-[10px] opacity-60">{m.label}</p><p className="mt-0.5 text-xs font-mono font-semibold">{m.value}</p></div>)}</div>
                    </div>
                  )}
                </section>
                <details className="group rounded-2xl border border-white/10 bg-black/10">
                  <summary className="flex cursor-pointer list-none flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs font-bold text-white/70 marker:hidden">
                    <span>{zh ? '技术详情' : 'Technical details'}</span>
                    <span className="text-[10px] font-normal text-white/35">{zh ? '完整分析、快照、合规项与原始命令' : 'Full analysis, snapshots, compliance and raw commands'}</span>
                    <ChevronRight size={14} className="shrink-0 text-white/40 transition-transform group-open:rotate-90" />
                  </summary>
                  <div className="p-4 pt-1 space-y-6">
                    <div className="flex items-center gap-1 border-b border-white/10 px-2 overflow-x-auto">
                      {([['analysis', '指标分析', 'Analysis'], ['snapshot', '指标快照', 'Snapshot'], ['compliance', '合规检查', 'Compliance'], ['raw', '原始输出', 'Raw Output']] as [InspDetailTab, string, string][]).map(([k, z, e]) => (
                        <button key={k} onClick={() => { setInspDetailTab(k); setTrendData(null); }} className={`shrink-0 whitespace-nowrap min-h-9 sm:min-h-0 px-3 py-1.5 text-[11px] font-bold uppercase tracking-wider transition-colors ${inspDetailTab === k ? 'text-cyan-400 border-b-2 border-cyan-400' : 'text-white/40 hover:text-white/70'}`}>{zh ? z : e}</button>
                      ))}
                    </div>
                    {inspDetailTab === 'analysis' && <AnalysisTab zh={zh} analysis={analysis} correlatedRisks={correlatedRisks} trendData={trendData} trendLoading={trendLoading} setTrendData={setTrendData} onFetchTrend={onFetchTrend} deviceId={res.device_id} />}
                    {inspDetailTab === 'snapshot' && <SnapshotTab zh={zh} metricsObj={metricsObj} />}
                    {inspDetailTab === 'compliance' && <ComplianceTab zh={zh} complianceItems={complianceItems} />}
                    {inspDetailTab === 'raw' && <RawOutputTab zh={zh} res={res} rawOutputs={rawOutputs} analysis={analysis} findings={findings} collapsedCmds={collapsedCmds} toggleCmdCollapse={toggleCmdCollapse} expandAllCmds={expandAllCmds} collapseAllCmds={collapseAllCmds} inspParseResults={inspParseResults} inspCopiedKey={inspCopiedKey} inspParseViewMode={inspParseViewMode} setInspParseViewMode={setInspParseViewMode} onParseCmd={onParseCmd} onCopyText={onCopyText} />}
                  </div>
                </details>
              </div>
            </>
          );
        })() : (
          <div className="flex-1 flex flex-col items-center justify-center text-white/20 gap-3"><Search size={48} strokeWidth={1} className="opacity-10" /><span className="text-sm">{zh ? '请选择左侧设备查看详情' : 'Select a device to see details'}</span></div>
        )}
      </div>
    </div>
  );
};

const AnalysisTab: React.FC<{ zh: boolean; analysis: any[]; correlatedRisks: any[]; trendData: any; trendLoading: boolean; setTrendData: (d: any) => void; onFetchTrend: (deviceId: string, metric: string) => void; deviceId: string }> = ({ zh, analysis, correlatedRisks, trendData, trendLoading, setTrendData, onFetchTrend, deviceId }) => {
  const isMobile = useIsMobile();
  return (
  <div className="space-y-4">
    {correlatedRisks.length > 0 && (
      <div className="space-y-2">
        <h4 className="text-[11px] font-bold text-red-400 uppercase tracking-widest flex items-center gap-2"><AlertTriangle size={12} /> {zh ? '关联风险预警' : 'Correlated Risk Alerts'}</h4>
        {correlatedRisks.map((risk, i) => (
          <div key={i} className={`p-3 rounded-lg border ${risk.severity === 'critical' ? 'bg-red-500/10 border-red-500/30' : 'bg-amber-500/10 border-amber-500/30'}`}>
            <div className="flex items-start justify-between gap-2">
              <div className="flex-1">
                <div className="text-xs font-bold text-white/90 mb-1">⚠️ {risk.rule_name}</div>
                <div className="text-[11px] text-white/60 leading-relaxed">{risk.description}</div>
                {risk.suggestion && <div className="text-[11px] text-cyan-400/70 mt-1.5">💡 {risk.suggestion}</div>}
              </div>
              <span className={`text-[11px] font-bold px-1.5 py-0.5 rounded shrink-0 ${risk.severity === 'critical' ? 'bg-red-500/30 text-red-300' : 'bg-amber-500/30 text-amber-300'}`}>{risk.severity?.toUpperCase()}</span>
            </div>
          </div>
        ))}
      </div>
    )}
    {trendData && (
      <div className="rounded-lg border border-cyan-500/20 bg-black/30 p-4">
        <div className="flex items-center justify-between mb-3"><span className="text-[11px] font-bold text-cyan-400">{zh ? '趋势：' : 'Trend: '}{trendData.metric}</span><button onClick={() => setTrendData(null)} className="text-[10px] text-white/30 hover:text-white/60">✕</button></div>
        {trendLoading ? <div className="text-center py-6 text-white/30 text-xs">{zh ? '加载中...' : 'Loading...'}</div>
          : trendData.series.length > 0 ? (
            <ResponsiveContainer width="100%" height={200}>
              <LineChart data={trendData.series}><CartesianGrid stroke="#334155" strokeDasharray="3 3" /><XAxis dataKey="ts" stroke="#64748b" fontSize={10} tickFormatter={(v) => String(v).slice(5, 16)} /><YAxis stroke="#64748b" fontSize={10} /><RTooltip contentStyle={{ background: '#1e293b', border: '1px solid #334155', fontSize: 11 }} /><Line type="monotone" dataKey="value" stroke="#2563eb" strokeWidth={2} dot={false} /></LineChart>
            </ResponsiveContainer>
          ) : <div className="text-center py-6 text-white/30 text-xs italic">{zh ? '暂无历史数据，首次巡检后将自动记录' : 'No history yet — data appears after future runs'}</div>}
      </div>
    )}
    {analysis.length > 0 ? (
      isMobile ? (
        <div className="space-y-2.5">
          {analysis.map((a, i) => {
            const st = normalizeInspectionHealth(a.status);
            return (
              <div key={i} className={`rounded-xl border border-white/10 p-3 space-y-1.5 text-[11px] ${st === 'critical' ? 'bg-red-500/15' : st === 'warning' ? 'bg-amber-500/15' : 'bg-white/5'}`}>
                <div className="flex items-start justify-between gap-2">
                  <span className="font-bold text-white/90 break-words">{a.metric}</span>
                  <span className={`shrink-0 text-[11px] font-bold px-1.5 py-0.5 rounded ${st === 'critical' ? 'bg-red-500/30 text-red-300' : st === 'warning' ? 'bg-amber-500/30 text-amber-300' : st === 'healthy' ? 'bg-emerald-500/30 text-emerald-300' : 'bg-slate-500/30 text-slate-300'}`}>{getInspectionIssueLabel(st, zh)}</span>
                </div>
                <div className="flex items-baseline justify-between gap-2"><span className="text-white/45">{zh ? '当前值' : 'Value'}</span><span className="font-mono text-white/85">{String(a.value ?? '—')}</span></div>
                {a.conclusion && <div className="text-white/65 leading-relaxed">{a.conclusion}</div>}
                {a.suggestion && <div className="text-cyan-300/80 leading-relaxed">{a.suggestion}</div>}
                {typeof a.value === 'number' && a.key && (
                  <div className="pt-1 flex justify-end">
                    <ActionIconButton icon={Activity} label={zh ? '查看趋势' : 'View trend'} variant="accent" className="min-h-9 min-w-9" onClick={() => onFetchTrend(deviceId, a.key)} />
                  </div>
                )}
              </div>
            );
          })}
        </div>
      ) : (
      <DataTable unstyled exportConfig={{ filename: 'execution-analysis-results' }} className="nx-data-table nx-data-table--compact text-[11px]">
        <thead><tr className="text-white/50 border-b border-white/10">
          {([['指标', 'Metric'], ['当前值', 'Value'], ['状态', 'Status'], ['诊断结论', 'Conclusion'], ['建议', 'Suggestion']] as const).map(([z, e]) => <th key={e} className="text-left py-2 px-2 font-bold uppercase tracking-wider">{zh ? z : e}</th>)}
          <TableActionHeader className="text-right py-2 px-2 font-bold uppercase tracking-wider">{zh ? '操作' : 'Actions'}</TableActionHeader>
        </tr></thead>
        <tbody>
          {analysis.map((a, i) => {
            const st = normalizeInspectionHealth(a.status);
            return (
              <tr key={i} className={`${st === 'critical' ? 'bg-red-500/10' : st === 'warning' ? 'bg-amber-500/10' : ''} border-b border-white/5`}>
                <td className="py-2 px-2 text-white/90 font-bold">{a.metric}</td>
                <td className="py-2 px-2 text-white/70 font-mono">{String(a.value ?? '—')}</td>
                <td className="py-2 px-2"><span className={`text-[11px] font-bold px-1.5 py-0.5 rounded ${st === 'critical' ? 'bg-red-500/30 text-red-300' : st === 'warning' ? 'bg-amber-500/30 text-amber-300' : st === 'healthy' ? 'bg-emerald-500/30 text-emerald-300' : 'bg-slate-500/30 text-slate-300'}`}>{getInspectionIssueLabel(st, zh)}</span></td>
                <td className="py-2 px-2 text-white/50">{a.conclusion}</td>
                <td className="py-2 px-2 text-white/50">{a.suggestion}</td>
                <TableActionCell className="py-2 px-2 text-right whitespace-nowrap">
                  {typeof a.value === 'number' && a.key && <ActionIconGroup label={zh ? '指标操作' : 'Metric actions'}><ActionIconButton icon={Activity} label={zh ? '查看趋势' : 'View trend'} variant="accent" onClick={() => onFetchTrend(deviceId, a.key)} /></ActionIconGroup>}
                </TableActionCell>
              </tr>
            );
          })}
        </tbody>
      </DataTable>
      )
    ) : <div className="text-white/30 text-center py-6 text-xs italic">{zh ? '暂无分析结果' : 'No analysis available'}</div>}
  </div>
  );
};

const SnapshotTab: React.FC<{ zh: boolean; metricsObj: Record<string, any> }> = ({ zh, metricsObj }) => {
  const isMobile = useIsMobile();
  return (
  <div className="space-y-2">
    {Object.keys(metricsObj).length === 0 ? <div className="text-white/30 text-center py-6 text-xs italic">{zh ? '暂无指标数据' : 'No metrics'}</div> : isMobile ? (
      <div className="space-y-2">
        {Object.entries(metricsObj).map(([key, val]) => {
          const { value, error, isError } = getExecutionSnapshotCells(key, val);
          return (
            <div key={key} className="rounded-xl border border-white/10 bg-white/5 p-3 space-y-1 text-[11px]">
              <div className={`font-mono break-all ${isError ? 'text-red-400' : 'text-white/85'}`}>{key}</div>
              <div className="font-mono text-white/70 break-words">{value || '—'}</div>
              {error && <div className="text-red-400 text-[10px]">⚠ {error}</div>}
            </div>
          );
        })}
      </div>
    ) : (
      <DataTable unstyled exportConfig={{ filename: 'execution-collected-metrics', exportData: buildExecutionSnapshotExportData(metricsObj, zh ? 'zh' : 'en') }} className="nx-data-table nx-data-table--compact text-[11px]">
        <thead><tr className="text-white/50 border-b border-white/10">{([['指标键', 'Metric Key'], ['值', 'Value'], ['错误', 'Error']] as const).map(([z, e]) => <th key={e} className="text-left py-2 px-2 font-bold uppercase tracking-wider">{zh ? z : e}</th>)}</tr></thead>
        <tbody>
          {Object.entries(metricsObj).map(([key, val]) => {
            const { value, error, isError } = getExecutionSnapshotCells(key, val);
            return <tr key={key} className="border-b border-white/5"><td className={`py-2 px-2 font-mono ${isError ? 'text-red-400' : 'text-white/80'}`}>{key}</td><td className="py-2 px-2 text-white/70 font-mono">{value || '—'}</td><td className="py-2 px-2 text-red-400 text-[10px]">{error ? `⚠ ${error}` : '—'}</td></tr>;
          })}
        </tbody>
      </DataTable>
    )}
  </div>
  );
};

const ComplianceTab: React.FC<{ zh: boolean; complianceItems: any[] }> = ({ zh, complianceItems }) => {
  const isMobile = useIsMobile();
  return (
  <div className="space-y-2">
    {complianceItems.length === 0 ? <div className="text-white/30 text-center py-6 text-xs italic">{zh ? '暂无合规检查项' : 'No compliance checks defined'}</div> : isMobile ? (
      <div className="space-y-2">
        {complianceItems.map((c, i) => {
          const st = normalizeInspectionHealth(c.status);
          const [cls, txt] = st === 'healthy' ? ['text-emerald-400', `✓ ${zh ? '通过' : 'Pass'}`] : st === 'critical' ? ['text-red-400', `✗ ${zh ? '失败' : 'Fail'}`] : st === 'warning' ? ['text-amber-400', `! ${zh ? '警告' : 'Warning'}`] : ['text-slate-400', `— ${getInspectionIssueLabel(st, zh)}`];
          return (
            <div key={i} className="rounded-xl border border-white/10 bg-white/5 p-3 space-y-1 text-[11px]">
              <div className="flex items-start justify-between gap-2">
                <span className="font-bold text-white/90 break-words">{c.metric}</span>
                <span className={`shrink-0 ${cls} text-[10px] font-bold`}>{txt}</span>
              </div>
              <div className="font-mono text-white/70 break-words">{String(c.value ?? '—')}</div>
              {c.conclusion && <div className="text-white/55 leading-relaxed">{c.conclusion}</div>}
            </div>
          );
        })}
      </div>
    ) : (
      <DataTable unstyled exportConfig={{ filename: 'execution-compliance-results' }} className="nx-data-table nx-data-table--compact text-[11px]">
        <thead><tr className="text-white/50 border-b border-white/10">{([['合规项', 'Item'], ['当前值', 'Value'], ['状态', 'Status'], ['说明', 'Description']] as const).map(([z, e]) => <th key={e} className="text-left py-2 px-2 font-bold uppercase tracking-wider">{zh ? z : e}</th>)}</tr></thead>
        <tbody>
          {complianceItems.map((c, i) => {
            const st = normalizeInspectionHealth(c.status);
            const [cls, txt] = st === 'healthy' ? ['text-emerald-400', `✓ ${zh ? '通过' : 'Pass'}`] : st === 'critical' ? ['text-red-400', `✗ ${zh ? '失败' : 'Fail'}`] : st === 'warning' ? ['text-amber-400', `! ${zh ? '警告' : 'Warning'}`] : ['text-slate-400', `— ${getInspectionIssueLabel(st, zh)}`];
            return <tr key={i} className="border-b border-white/5"><td className="py-2 px-2 text-white/90 font-bold">{c.metric}</td><td className="py-2 px-2 text-white/70 font-mono">{String(c.value ?? '—')}</td><td className="py-2 px-2"><span className={`inline-flex items-center gap-1 ${cls} text-[10px] font-bold`}>{txt}</span></td><td className="py-2 px-2 text-white/50">{c.conclusion}</td></tr>;
          })}
        </tbody>
      </DataTable>
    )}
  </div>
  );
};

const RawOutputTab: React.FC<{
  zh: boolean; res: any; rawOutputs: Record<string, string>; analysis: any[]; findings: any[];
  collapsedCmds: Record<string, boolean>; toggleCmdCollapse: (cmd: string) => void; expandAllCmds: (cmds: string[]) => void; collapseAllCmds: (cmds: string[]) => void;
  inspParseResults: Record<string, { loading: boolean; data: any; error: string }>; inspCopiedKey: string | null;
  inspParseViewMode: Record<string, 'raw' | 'parsed'>; setInspParseViewMode: React.Dispatch<React.SetStateAction<Record<string, 'raw' | 'parsed'>>>;
  onParseCmd: (blockKey: string, platform: string, command: string, rawOutput: string) => void; onCopyText: (text: string, key: string) => void;
}> = ({ zh, res, rawOutputs, analysis, findings, collapsedCmds, toggleCmdCollapse, expandAllCmds, collapseAllCmds, inspParseResults, inspCopiedKey, inspParseViewMode, setInspParseViewMode, onParseCmd, onCopyText }) => {
  const rawKeys = Object.keys(rawOutputs);
  return (
    <>
      {findings.length > 0 && (
        <div className="space-y-3">
          <h4 className="text-[11px] font-bold text-white/40 uppercase tracking-widest flex items-center gap-2"><AlertTriangle size={12} className="text-amber-500" /> {zh ? '异常发现' : 'Diagnostic Findings'}</h4>
          <div className="space-y-2">{findings.map((f, i) => <div key={i} className={`p-3 rounded-lg border flex items-start gap-3 ${f.severity === 'critical' ? 'bg-red-500/10 border-red-500/20 text-red-400' : 'bg-amber-500/10 border-amber-500/20 text-amber-400'}`}><div className="mt-1 w-1.5 h-1.5 rounded-full bg-current" /><span className="text-xs font-medium leading-relaxed">{f.message}</span></div>)}</div>
        </div>
      )}
      {analysis.length > 0 && (
        <div className="space-y-3">
          <h4 className="text-[11px] font-bold text-white/40 uppercase tracking-widest flex items-center gap-2"><Activity size={12} className="text-cyan-500" /> {zh ? '智能分析' : 'Smart Analysis'}</h4>
          <div className="grid grid-cols-1 gap-3">
            {analysis.map((a, i) => {
              const st = normalizeInspectionHealth(a.status);
              const tone = st === 'healthy' ? 'text-emerald-400 bg-emerald-400/10' : st === 'warning' ? 'text-amber-400 bg-amber-400/10' : st === 'critical' ? 'text-red-400 bg-red-400/10' : 'text-slate-300 bg-slate-400/10';
              return (
                <div key={i} className="p-3 rounded-lg bg-white/5 border border-white/10 hover:bg-white/[0.08] transition-colors">
                  <div className="flex items-center justify-between mb-2"><span className="text-[11px] font-bold text-white/80">{a.metric}</span><span className={`text-[10px] font-bold px-1.5 py-0.5 rounded ${tone}`}>{getInspectionIssueLabel(st, zh)}</span></div>
                  <div className="text-xs text-white/50 leading-relaxed">{a.conclusion}</div>
                  {a.value !== undefined && <div className="mt-2 text-[10px] font-mono text-white/30 italic">Value: {String(a.value)}</div>}
                </div>
              );
            })}
          </div>
        </div>
      )}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <h4 className="text-[11px] font-bold text-white/40 uppercase tracking-widest flex items-center gap-2"><FileText size={12} className="text-indigo-400" /> {zh ? '命令执行记录' : 'Command Execution Blocks'}</h4>
          {rawKeys.length > 1 && (
            <div className="flex items-center gap-3">
              <button onClick={() => expandAllCmds(rawKeys)} className="text-[10px] font-bold text-cyan-400/50 hover:text-cyan-400 transition-colors">{zh ? '全部展开' : 'Expand All'}</button>
              <div className="w-px h-2 bg-white/10" />
              <button onClick={() => collapseAllCmds(rawKeys)} className="text-[10px] font-bold text-white/20 hover:text-white/40 transition-colors">{zh ? '全部折叠' : 'Collapse All'}</button>
            </div>
          )}
        </div>
        <div className="space-y-3">
          {rawKeys.length > 0 ? Object.entries(rawOutputs).map(([cmd, output], i) => {
            const outputStr = String(output);
            const isError = outputStr.startsWith('__ERROR__') || outputStr.includes('% Invalid input') || outputStr.includes('error');
            const isCollapsed = collapsedCmds[cmd] ?? (!isError && rawKeys.length > 3);
            const blockKey = `${res.device_id}::${cmd}`, parseState = inspParseResults[blockKey], isCopied = inspCopiedKey === blockKey;
            const safeCmd = cmd.replace(/[^a-z0-9_]/gi, '_').slice(0, 40);
            const triggerParse = () => { if (!parseState || (!parseState.data && !parseState.loading)) onParseCmd(blockKey, res.platform || 'cisco_ios', cmd, outputStr); };
            return (
              <div key={i} className={`rounded-lg overflow-hidden border transition-all ${isError ? 'border-red-500/30 bg-red-500/5' : 'border-white/5 bg-black/20'}`}>
                <div onClick={() => toggleCmdCollapse(cmd)} className="px-4 py-2 bg-white/5 flex items-center justify-between cursor-pointer hover:bg-white/[0.08]">
                  <div className="flex items-center gap-2 min-w-0">
                    <ChevronRight size={14} className={`text-white/20 transition-transform shrink-0 ${isCollapsed ? '' : 'rotate-90'}`} />
                    <span className={`text-[11px] font-mono font-bold truncate ${isError ? 'text-red-400' : 'text-cyan-400/80'}`}>&gt; {cmd}</span>
                  </div>
                  {!isCollapsed ? (
                    <div className="flex items-center gap-1 shrink-0 ml-3" onClick={(e) => e.stopPropagation()}>
                      <div className="flex items-center gap-0.5 p-0.5 rounded-md bg-white/5 border border-white/10 mr-1">
                        <button onClick={() => setInspParseViewMode((p) => ({ ...p, [blockKey]: 'raw' }))} className={`flex items-center gap-1 px-2 py-0.5 rounded text-[9px] font-bold transition-all ${(!inspParseViewMode[blockKey] || inspParseViewMode[blockKey] === 'raw') ? 'bg-white/10 text-white' : 'text-white/30 hover:text-white/60'}`}>Raw</button>
                        <button onClick={() => { if (!parseState || (!parseState.data && !parseState.loading)) triggerParse(); else setInspParseViewMode((p) => ({ ...p, [blockKey]: 'parsed' })); }} className={`flex items-center gap-1 px-2 py-0.5 rounded text-[9px] font-bold transition-all ${inspParseViewMode[blockKey] === 'parsed' ? 'bg-white/10 text-cyan-400' : 'text-white/30 hover:text-white/60'}`}>{parseState?.loading ? <Loader2 size={9} className="animate-spin" /> : 'Parsed'}</button>
                      </div>
                      <ActionIconButton icon={isCopied ? Check : Copy} label={zh ? '复制' : 'Copy'} variant={isCopied ? 'success' : 'accent'} onClick={() => onCopyText(outputStr, blockKey)} />
                      <ActionIconButton icon={Download} label={zh ? '下载原始文本 (.txt)' : 'Download raw .txt'} variant="accent" onClick={() => triggerTextDownload(outputStr, `${res.hostname}_${safeCmd}.txt`, 'text/plain')} />
                      <button onClick={triggerParse} disabled={parseState?.loading} className={`flex items-center gap-1 px-2 py-1 rounded border text-[9px] font-mono transition-all ${parseState?.data ? 'bg-cyan-900/40 border-cyan-500/40 text-cyan-300' : parseState?.error ? 'bg-amber-900/20 border-amber-500/30 text-amber-400/60' : 'bg-white/5 border-white/10 text-white/30 hover:text-cyan-400 hover:border-cyan-500/40'}`} title={parseState?.error || (zh ? '用 TextFSM 解析' : 'Parse with TextFSM')}>
                        {parseState?.loading ? <Loader2 size={11} className="animate-spin" /> : <Table2 size={11} />}<span>{parseState?.data ? (zh ? '已解析' : 'Parsed') : (zh ? '解析' : 'Parse')}</span>
                      </button>
                    </div>
                  ) : <span className="text-[10px] text-white/20 font-mono italic truncate max-w-[300px]">{outputStr.substring(0, 60).replace(/\n/g, ' ')}...</span>}
                </div>
                {!isCollapsed && (
                  <div className={`p-4 font-mono text-[11px] ${inspParseViewMode[blockKey] === 'parsed' ? '' : 'whitespace-pre-wrap'} leading-relaxed ${isError ? 'text-red-300/80' : 'text-white/60'}`}>
                    {inspParseViewMode[blockKey] === 'parsed' ? (
                      parseState?.loading ? <div className="flex items-center gap-2 py-4 text-cyan-400/50"><Loader2 size={16} className="animate-spin" /><span>{zh ? '正在解析中...' : 'Parsing...'}</span></div>
                        : parseState?.error ? <div className="py-4 text-amber-500/80 italic">⚠ {parseState.error}</div>
                        : parseState?.data?.records?.length > 0 ? <ParsedInspectionOutputTable data={parseState.data} filename={`${res.hostname}_${safeCmd}_parsed`} zh={zh} onDownloadJson={() => downloadInspJSON(parseState.data.records, `${res.hostname}_${safeCmd}_parsed`)} />
                        : <div className="py-4 text-white/20 italic">{zh ? '未解析或解析无结果' : 'Not parsed or no results'}</div>
                    ) : outputStr}
                  </div>
                )}
              </div>
            );
          }) : <div className="text-white/20 text-center py-10 italic text-[11px]">{res.ssh_ok ? (zh ? '无命令回显' : 'No output returned') : (zh ? '连接未建立' : 'Connection failed')}</div>}
        </div>
      </div>
    </>
  );
};

const ConfigBackupRunView: React.FC<{
  zh: boolean; selectedLog: UnifiedExecutionLog; detail: ConfigBackupRunDetail | null; error: string; loading: boolean;
  page: number; statusFilter: BackupDetailStatus; onPageChange: (page: number) => void; onStatusFilterChange: (status: BackupDetailStatus) => void; onRetry: () => void;
}> = ({ zh, selectedLog, detail, error, loading, page, statusFilter, onPageChange, onStatusFilterChange, onRetry }) => {
  const isMobile = useIsMobile();
  const counts = [
    { label: zh ? '設備總數' : 'Total', value: selectedLog.total_devices, tone: 'text-slate-700' },
    { label: zh ? '成功' : 'Success', value: selectedLog.success_count, tone: 'text-emerald-600' },
    { label: zh ? '失败' : 'Failed', value: selectedLog.failed_count, tone: 'text-rose-600' },
    { label: zh ? '部分完成' : 'Partial', value: selectedLog.partial_count || 0, tone: 'text-amber-600' },
    { label: zh ? '跳过' : 'Skipped', value: selectedLog.skipped_count || 0, tone: 'text-slate-500' },
  ];
  const filters: Array<[BackupDetailStatus, string, string]> = [['all', '全部', 'All'], ['success', '成功', 'Success'], ['failed', '失败', 'Failed'], ['unknown', '未知', 'Unknown'], ['skipped', '跳过', 'Skipped']];
  const statusMeta = (s: string): [string, string] => {
    const n = s.toLowerCase();
    if (['success', 'completed'].includes(n)) return [zh ? '成功' : 'Success', 'bg-emerald-50 text-emerald-700'];
    if (['failed', 'error', 'unreachable'].includes(n)) return [zh ? '失败' : 'Failed', 'bg-rose-50 text-rose-700'];
    if (n === 'skipped') return [zh ? '跳过' : 'Skipped', 'bg-slate-100 text-slate-600'];
    if (['unknown', 'pending'].includes(n)) return [zh ? '未知' : 'Unknown', 'bg-amber-50 text-amber-700'];
    return [s || (zh ? '未知' : 'Unknown'), 'bg-amber-50 text-amber-700'];
  };
  return (
    <div className="flex h-full min-h-0 flex-col bg-slate-50/50">
      <div className="shrink-0 border-b border-black/5 bg-white px-5 py-4">
        <div className="flex flex-wrap gap-2">{counts.map((c) => <div key={c.label} className="min-w-[90px] rounded-xl border border-black/5 bg-slate-50 px-3 py-2"><div className="text-[10px] font-medium text-black/40">{c.label}</div><div className={`mt-0.5 text-sm font-bold tabular-nums ${c.tone}`}>{c.value}</div></div>)}</div>
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
          <span className="text-[10px] text-black/35">{zh ? '只读批次结果；设备配置内容不会显示在此处。' : 'Read-only batch outcomes. Device configuration content is not shown here.'}</span>
          <div className="flex flex-wrap items-center gap-1 rounded-xl bg-black/[0.04] p-1">
            {filters.map(([k, z, e]) => <button key={k} type="button" onClick={() => onStatusFilterChange(k)} disabled={loading} className={`rounded-lg px-2.5 py-1.5 text-[10px] font-semibold transition-colors disabled:opacity-50 ${statusFilter === k ? 'bg-white text-cyan-800 shadow-sm' : 'text-black/45 hover:text-black/70'}`}>{zh ? z : e}</button>)}
          </div>
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-auto p-4">
        {error ? (
          <div role="alert" className="flex min-h-40 flex-col items-center justify-center gap-2 rounded-2xl border border-rose-100 bg-rose-50 px-5 py-8 text-center text-rose-700">
            <AlertTriangle size={20} /><p className="text-xs font-semibold">{error}</p>
            <button type="button" onClick={onRetry} className="mt-1 rounded-lg border border-rose-200 bg-white px-3 py-1.5 text-[10px] font-semibold text-rose-700 hover:bg-rose-100">{zh ? '重试' : 'Retry'}</button>
          </div>
        ) : loading ? (
          <div className="flex min-h-40 items-center justify-center gap-2 text-xs text-black/35"><RotateCcw size={16} className="animate-spin" />{zh ? '正在加载设备结果…' : 'Loading device results…'}</div>
        ) : !detail?.devices.length ? (
          <div className="flex min-h-40 items-center justify-center rounded-2xl border border-dashed border-black/10 text-xs text-black/35">{detail?.total === 0 && statusFilter === 'all' ? (zh ? '该批次没有设备结果' : 'This batch has no device results') : (zh ? '此筛选条件下没有设备结果' : 'No device results match this filter')}</div>
        ) : isMobile ? (
          <MobileCardList>
            {detail.devices.map((d, i) => {
              const [lbl, tone] = statusMeta(d.status), low = d.status.toLowerCase();
              return (
                <MobileCard
                  key={d.device_id || d.ip_address || `${d.hostname || 'device'}-${i}`}
                  title={d.hostname || d.device_id || '--'}
                  subtitle={<span className="font-mono">{d.ip_address || '--'}</span>}
                  badge={<span className={`inline-flex rounded-full px-2.5 py-1 text-[11px] font-bold ${tone}`}>{lbl}</span>}
                >
                  {['failed', 'error', 'unreachable', 'unknown', 'skipped'].includes(low) && (
                    <MobileCardField label={zh ? '原因' : 'Reason'} value={d.reason || '--'} />
                  )}
                  {['failed', 'error', 'unreachable'].includes(low) && d.detail && (
                    <MobileCardField label={zh ? '详细说明' : 'Details'} value={d.detail} />
                  )}
                  <MobileCardField label={zh ? '耗时' : 'Duration'} value={<span className="font-mono">{d.duration_ms == null ? '--' : `${d.duration_ms} ms`}</span>} />
                </MobileCard>
              );
            })}
          </MobileCardList>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-black/5 bg-white">
            <table className="w-full min-w-[820px] border-collapse text-left">
              <thead><tr className="border-b border-black/5 bg-slate-50 text-[10px] font-bold uppercase tracking-wide text-black/40">
                <th className="px-3 py-3">{zh ? '设备' : 'Device'}</th><th className="px-3 py-3">IP</th><th className="px-3 py-3">{zh ? '状态' : 'Status'}</th>
                <th className="px-3 py-3">{zh ? '原因' : 'Reason'}</th><th className="px-3 py-3">{zh ? '详细说明' : 'Details'}</th><th className="px-3 py-3 text-right">{zh ? '耗时' : 'Duration'}</th>
              </tr></thead>
              <tbody className="divide-y divide-black/[0.04]">
                {detail.devices.map((d, i) => {
                  const [lbl, tone] = statusMeta(d.status), low = d.status.toLowerCase();
                  return (
                    <tr key={d.device_id || d.ip_address || `${d.hostname || 'device'}-${i}`} className="align-top hover:bg-slate-50/60">
                      <td className="max-w-[220px] px-3 py-3 text-xs font-semibold text-blue-900">{d.hostname || d.device_id || '--'}</td>
                      <td className="whitespace-nowrap px-3 py-3 font-mono text-[11px] text-black/55">{d.ip_address || '--'}</td>
                      <td className="whitespace-nowrap px-3 py-3"><span className={`inline-flex rounded-full px-2.5 py-1 text-[11px] font-bold ${tone}`}>{lbl}</span></td>
                      <td className="max-w-[240px] break-words px-3 py-3 text-[11px] text-black/65">{['failed', 'error', 'unreachable', 'unknown', 'skipped'].includes(low) ? (d.reason || '--') : '—'}</td>
                      <td className="max-w-[360px] break-words px-3 py-3 text-[11px] leading-relaxed text-black/50">{['failed', 'error', 'unreachable'].includes(low) ? (d.detail || '--') : '—'}</td>
                      <td className="whitespace-nowrap px-3 py-3 text-right font-mono text-[10px] text-black/40">{d.duration_ms == null ? '--' : `${d.duration_ms} ms`}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
      {!!detail && detail.total > detail.page_size && <div className="shrink-0 border-t border-black/5 bg-white px-4 py-2"><Pagination currentPage={page} totalItems={detail.total} itemsPerPage={detail.page_size} onPageChange={onPageChange} language={zh ? 'zh' : 'en'} /></div>}
    </div>
  );
};

const PlaybookView: React.FC<{
  zh: boolean; isLinuxOutput: boolean; taskName: string; startedAt: string; pbDevices: any[]; selectedPbDevice: any; pbDeviceDetail: any;
  onSelectPbDevice: (deviceId: string) => void; devices: Device[]; collapsedCmds: Record<string, boolean>; toggleCmdCollapse: (cmd: string) => void;
  setCollapsedCmds: React.Dispatch<React.SetStateAction<Record<string, boolean>>>;
}> = ({ zh, isLinuxOutput, taskName, startedAt, pbDevices, selectedPbDevice, pbDeviceDetail, onSelectPbDevice, devices, collapsedCmds, toggleCmdCollapse, setCollapsedCmds }) => {
  const [viewMode, setViewMode] = React.useState<'structured' | 'raw'>('structured');
  const sortedDevices = React.useMemo(() => {
    const rank = (s: string) => { const l = String(s || '').toLowerCase(); return ['failed', 'error', 'denied'].includes(l) ? 0 : ['partial', 'partial_failure'].includes(l) ? 1 : l === 'running' ? 2 : 3; };
    return [...pbDevices].sort((a, b) => rank(a.status) - rank(b.status));
  }, [pbDevices]);
  const deviceStats = React.useMemo(() => {
    let ok = 0, abnormal = 0;
    for (const d of pbDevices) { const s = String(d.status || '').toLowerCase(); if (s === 'success' || s === 'completed') ok += 1; else if (s !== 'running') abnormal += 1; }
    return { total: pbDevices.length, ok, abnormal };
  }, [pbDevices]);
  const currentPbDevice = React.useMemo(() => pbDevices.find((d: any) => d.device_id === selectedPbDevice) || null, [pbDevices, selectedPbDevice]);
  const { allBlocks, combinedRawOutput, parsedSummary } = React.useMemo(() => {
    if (!pbDeviceDetail?.phases) return { allBlocks: [] as { phase: string; command: string; output: string }[], combinedRawOutput: '', parsedSummary: parseStructuredInspectionOutput('') };
    const collected: { phase: string; command: string; output: string }[] = [], rawParts: string[] = [];
    Object.entries(pbDeviceDetail.phases).forEach(([phase, pdata]: any) => {
      const pd = pdata || {}, outStr = typeof pd.output === 'string' ? pd.output : JSON.stringify(pd.output || '');
      rawParts.push(outStr);
      splitOutputByCommand(outStr, pd.commands || []).forEach((blk) => collected.push({ phase, command: blk.command || 'system', output: blk.output || '' }));
    });
    const combined = rawParts.join('\n');
    return { allBlocks: collected, combinedRawOutput: combined, parsedSummary: parseStructuredInspectionOutput(combined) };
  }, [pbDeviceDetail]);
  const setAllPbCollapsed = (collapsed: boolean) => {
    const next = { ...collapsedCmds };
    Object.entries(pbDeviceDetail?.phases || {}).forEach(([ph, pdata]: any) => {
      const pd = pdata || {}, outStr = typeof pd.output === 'string' ? pd.output : JSON.stringify(pd.output || '');
      splitOutputByCommand(outStr, pd.commands || []).forEach((_, bi) => { next[`pb_${selectedPbDevice}_${ph}_${bi}`] = collapsed; });
    });
    setCollapsedCmds(next);
  };
  const safeName = `${taskName || 'inspection'}_${currentPbDevice?.hostname || 'device'}`.replace(/[^\w\u4e00-\u9fff-]+/g, '_');
  const handleExportMd = () => {
    if (!currentPbDevice) return;
    const dev = devices.find((d) => d.id === selectedPbDevice);
    triggerTextDownload(buildPlaybookMarkdownReport({ taskName, hostname: currentPbDevice.hostname || dev?.hostname || 'device', ipAddress: currentPbDevice.ip_address || dev?.ip_address || '', platform: dev?.platform || '', status: currentPbDevice.status || 'unknown', startedAt, summary: parsedSummary, blocks: allBlocks.map((b) => ({ command: b.command, output: b.output })), zh }), `${safeName}.md`, 'text/markdown;charset=utf-8');
  };
  const stMap: Record<string, [string, string, string]> = {
    success: ['bg-emerald-500', '正常', 'Pass'], completed: ['bg-emerald-500', '正常', 'Pass'], failed: ['bg-red-500', '异常', 'Fail'], error: ['bg-red-500', '异常', 'Fail'],
    partial: ['bg-amber-500', '部分异常', 'Partial'], partial_failure: ['bg-amber-500', '部分异常', 'Partial'], running: ['bg-cyan-500 animate-pulse', '运行中', 'Live'],
  };
  const selDev = devices.find((d) => d.id === selectedPbDevice);

  return (
    <div className="flex flex-col md:flex-row h-full min-h-0">
      <div className="w-full md:w-4/12 max-h-[38%] shrink-0 border-b border-black/5 md:max-h-none md:border-b-0 md:border-r flex flex-col md:h-full bg-slate-50/50">
        <div className="p-4 border-b border-black/5 bg-white flex items-center justify-between gap-2">
          <span className="text-xs font-bold text-black/60">{zh ? '执行设备情况' : 'Device Execution'}</span>
          <div className="flex items-center gap-2 text-[10px] font-semibold">
            <span className="text-slate-500">{zh ? `共 ${deviceStats.total}` : `${deviceStats.total}`}</span>
            <span className="text-emerald-600">{zh ? `正常 ${deviceStats.ok}` : `OK ${deviceStats.ok}`}</span>
            {deviceStats.abnormal > 0 && <span className="text-rose-600">{zh ? `异常 ${deviceStats.abnormal}` : `Fail ${deviceStats.abnormal}`}</span>}
          </div>
        </div>
        <div className="flex-1 overflow-auto p-2 space-y-1">
          {sortedDevices.map((dev) => {
            const [cls, z, e] = stMap[dev.status || ''] || ['bg-slate-400', dev.status || '未知', dev.status || 'Unknown'];
            const sel = selectedPbDevice === dev.device_id;
            return (
              <div key={dev.device_id} onClick={() => onSelectPbDevice(dev.device_id)} className={`flex items-center justify-between p-3 rounded-xl border cursor-pointer transition-all ${sel ? 'bg-blue-700 text-white border-transparent shadow-md' : 'bg-white border-black/5 hover:border-black/10 hover:shadow-sm'}`}>
                <div className="min-w-0"><p className={`text-xs font-bold truncate ${sel ? 'text-white' : 'text-blue-900'}`}>{dev.hostname}</p><p className={`text-[10px] font-mono mt-0.5 ${sel ? 'text-white/60' : 'text-black/30'}`}>{dev.ip_address}</p></div>
                <span className={`text-[9px] font-bold text-white px-2 py-0.5 rounded-md ${cls}`}>{zh ? z : e}</span>
              </div>
            );
          })}
        </div>
      </div>
      <div className={`flex-1 flex flex-col overflow-hidden ${isLinuxOutput ? 'bg-white' : 'bg-[#1E1E1E]'}`}>
        <div className={`p-4 border-b flex flex-wrap items-center justify-between gap-3 ${isLinuxOutput ? 'border-black/10 bg-slate-50' : 'border-white/10 bg-black/20'}`}>
          <div>
            <span className={`text-xs font-bold block ${isLinuxOutput ? 'text-black' : 'text-white/80'}`}>{selectedPbDevice ? (currentPbDevice?.hostname || '') : (zh ? '请选择设备查看命令输出' : 'Select a device to view command outputs')}</span>
            {selectedPbDevice && selDev && (
              <div className="flex items-center gap-3 mt-1.5">
                {([['PLAT', selDev.platform], ['ROLE', selDev.role], ['SITE', selDev.site], ['MOD', selDev.model]] as const).map(([k, v]) => (
                  <span key={k} className={`text-[10px] font-mono px-1.5 py-0.5 rounded uppercase tracking-tighter ${isLinuxOutput ? 'text-black/55 bg-black/5' : 'text-white/40 bg-white/5'}`}>{k}: {v || '-'}</span>
                ))}
              </div>
            )}
          </div>
          {selectedPbDevice && pbDeviceDetail?.phases && (
            <div className="flex flex-wrap items-center gap-2">
              {parsedSummary.hasStructuredData && (
                <div className={`inline-flex rounded-lg p-0.5 border ${isLinuxOutput ? 'bg-slate-200/70 border-slate-200' : 'bg-white/5 border-white/10'}`}>
                  {([['structured', '结构化摘要', 'Structured'], ['raw', '原始回显', 'Raw']] as const).map(([m, z, e]) => (
                    <button key={m} type="button" onClick={() => setViewMode(m)} className={`px-2 py-1 rounded-md text-[10px] font-bold transition-all cursor-pointer ${viewMode === m ? (isLinuxOutput ? 'bg-white text-blue-700 shadow-xs' : 'bg-cyan-500/20 text-cyan-300') : (isLinuxOutput ? 'text-slate-500 hover:text-slate-800' : 'text-white/40 hover:text-white/70')}`}>{zh ? z : e}</button>
                  ))}
                </div>
              )}
              <button type="button" onClick={handleExportMd} className={`inline-flex items-center gap-1 px-2 py-1 rounded-md text-[10px] font-bold border transition-colors cursor-pointer ${isLinuxOutput ? 'border-blue-200 bg-blue-50 text-blue-700 hover:bg-blue-100' : 'border-cyan-500/30 bg-cyan-500/10 text-cyan-300 hover:bg-cyan-500/20'}`}><Download size={11} />{zh ? '导出报告' : 'Report .md'}</button>
              <button type="button" onClick={() => currentPbDevice && triggerTextDownload(combinedRawOutput, `${safeName}.txt`, 'text/plain;charset=utf-8')} className={`inline-flex items-center gap-1 px-2 py-1 rounded-md text-[10px] font-bold border transition-colors cursor-pointer ${isLinuxOutput ? 'border-slate-200 bg-white text-slate-600 hover:bg-slate-100' : 'border-white/10 bg-white/5 text-white/60 hover:bg-white/10'}`}><FileText size={11} />{zh ? '原始日志' : 'Raw .txt'}</button>
              <div className={`w-px h-3 ${isLinuxOutput ? 'bg-black/10' : 'bg-white/10'}`} />
              <button onClick={() => setAllPbCollapsed(false)} className={`text-[10px] font-bold transition-colors cursor-pointer ${isLinuxOutput ? 'text-black/55 hover:text-black' : 'text-cyan-400/60 hover:text-cyan-400'}`}>{zh ? '全部展开' : 'Expand All'}</button>
              <button onClick={() => setAllPbCollapsed(true)} className={`text-[10px] font-bold transition-colors cursor-pointer ${isLinuxOutput ? 'text-black/45 hover:text-black' : 'text-white/30 hover:text-white/60'}`}>{zh ? '全部折叠' : 'Collapse All'}</button>
            </div>
          )}
        </div>
        <div className={`flex-1 p-6 font-mono text-xs overflow-auto whitespace-pre-wrap select-text relative ${isLinuxOutput ? 'bg-white text-black' : 'bg-[#1E1E1E] text-[#d4d4d4]'}`}>
          {viewMode === 'structured' && parsedSummary.hasStructuredData && (
            <div className={`mb-5 rounded-xl border p-4 font-sans ${isLinuxOutput ? 'border-slate-200 bg-slate-50/80' : 'border-white/10 bg-white/[0.04]'}`}>
              <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
                <div className="flex items-center gap-2">
                  <span className={`text-xs font-bold ${isLinuxOutput ? 'text-slate-800' : 'text-white/90'}`}>{zh ? '结构化巡检摘要' : 'Structured Inspection Summary'}</span>
                  <span className={`text-[10px] font-bold px-2 py-0.5 rounded-full ${parsedSummary.overallStatus === 'FAIL' ? 'bg-rose-500/15 text-rose-500 border border-rose-500/30' : parsedSummary.overallStatus === 'WARN' ? 'bg-amber-500/15 text-amber-500 border border-amber-500/30' : 'bg-emerald-500/15 text-emerald-500 border border-emerald-500/30'}`}>
                    {parsedSummary.overallStatus === 'FAIL' ? (zh ? '异常 FAIL' : 'FAIL') : parsedSummary.overallStatus === 'WARN' ? (zh ? '警告 WARN' : 'WARN') : (zh ? '正常 PASS' : 'PASS')}
                  </span>
                </div>
                {parsedSummary.hostMeta.length > 0 && <div className="flex flex-wrap items-center gap-2 text-[10px]">{parsedSummary.hostMeta.map((hm, i) => <span key={i} className={`px-2 py-0.5 rounded-md ${isLinuxOutput ? 'bg-white border border-slate-200 text-slate-600' : 'bg-white/5 text-white/60'}`}><span className="opacity-65 mr-1">{zh ? hm.labelZh : hm.labelEn}:</span><span className="font-semibold">{hm.value}</span></span>)}</div>}
              </div>
              {parsedSummary.findings.length > 0 && (
                <div className="mb-3 space-y-1.5">
                  {parsedSummary.findings.map((f, i) => (
                    <div key={i} className={`flex items-center gap-2 px-3 py-1.5 rounded-lg text-[11px] font-medium ${f.severity === 'FAIL' ? (isLinuxOutput ? 'bg-rose-50 text-rose-700 border border-rose-200' : 'bg-rose-500/15 text-rose-300 border border-rose-500/30') : f.severity === 'WARN' ? (isLinuxOutput ? 'bg-amber-50 text-amber-700 border border-amber-200' : 'bg-amber-500/15 text-amber-300 border border-amber-500/30') : (isLinuxOutput ? 'bg-emerald-50 text-emerald-700 border border-emerald-200' : 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30')}`}>
                      <span className="font-bold">[{f.severity}]</span><span>{f.text}</span>
                    </div>
                  ))}
                </div>
              )}
              {parsedSummary.metrics.length > 0 && (
                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2">
                  {parsedSummary.metrics.map((m) => {
                    const tone = m.tone === 'fail' ? (isLinuxOutput ? 'border-rose-200 bg-rose-50/70 text-rose-700' : 'border-rose-500/30 bg-rose-500/10 text-rose-300') : m.tone === 'warn' ? (isLinuxOutput ? 'border-amber-200 bg-amber-50/70 text-amber-700' : 'border-amber-500/30 bg-amber-500/10 text-amber-300') : m.tone === 'ok' ? (isLinuxOutput ? 'border-emerald-200/80 bg-white text-slate-800' : 'border-emerald-500/20 bg-black/20 text-white/90') : (isLinuxOutput ? 'border-slate-200 bg-white text-slate-700' : 'border-white/10 bg-black/20 text-white/70');
                    return <div key={m.key} className={`rounded-lg border px-3 py-2 ${tone}`}><div className={`text-[10px] truncate ${isLinuxOutput ? 'text-slate-500' : 'text-white/45'}`}>{zh ? m.labelZh : m.labelEn}</div><div className="text-sm font-bold font-mono mt-0.5">{m.value}{m.unit || ''}</div></div>;
                  })}
                </div>
              )}
            </div>
          )}
          {pbDeviceDetail?.phases ? Object.entries(pbDeviceDetail.phases).map(([phase, pdata]: any) => {
            const pd = pdata || {}, outStr = typeof pd.output === 'string' ? pd.output : JSON.stringify(pd.output || '');
            const blocks = splitOutputByCommand(outStr, pd.commands || []);
            return (
              <div key={phase} className="mb-6 group/phase">
                <div className="flex items-center gap-2 mb-3"><div className={`h-px flex-1 ${isLinuxOutput ? 'bg-black/10' : 'bg-white/5'}`} /><span className={`text-[10px] font-black uppercase tracking-[0.2em] ${isLinuxOutput ? 'text-black/50' : 'text-[#a170e8]'}`}># PHASE: {phase.toUpperCase()}</span><div className={`h-px flex-1 ${isLinuxOutput ? 'bg-black/10' : 'bg-white/5'}`} /></div>
                <div className="space-y-3">
                  {blocks.map((blk, bi) => {
                    const rawOut = blk.output || '', bOut = isLinuxOutput ? stripLinuxHealthRating(rawOut) : rawOut;
                    const sev = classifyCommandBlock(blk.command || '', rawOut), bErr = sev === 'fail', bWarn = sev === 'warn';
                    const bKey = `pb_${selectedPbDevice}_${phase}_${bi}`, isCollapsed = collapsedCmds[bKey] ?? false;
                    return (
                      <div key={bi} className={`rounded-lg overflow-hidden border transition-all ${isLinuxOutput ? (bErr ? 'border-rose-200 bg-white' : bWarn ? 'border-amber-200 bg-white' : 'border-black/10 bg-white') : (bErr ? 'border-red-500/35 bg-red-500/5' : bWarn ? 'border-amber-500/35 bg-amber-500/5' : 'border-white/5 bg-black/20')}`}>
                        <div onClick={() => toggleCmdCollapse(bKey)} className={`px-4 py-2 flex items-center justify-between cursor-pointer select-none ${isLinuxOutput ? 'bg-slate-50 hover:bg-slate-100' : 'bg-white/5 hover:bg-white/[0.08]'}`}>
                          <div className="flex items-center gap-2 min-w-0">
                            <ChevronRight size={14} className={`shrink-0 transition-transform duration-200 ${isLinuxOutput ? 'text-black/35' : 'text-white/20'} ${isCollapsed ? '' : 'rotate-90'}`} />
                            <span className={`text-[11px] font-mono font-bold truncate ${isLinuxOutput ? 'text-black/75' : bErr ? 'text-red-400' : bWarn ? 'text-amber-300' : 'text-cyan-400/80'}`}>&gt; {blk.command || 'system'}</span>
                            <span className={`text-[9px] font-bold px-1.5 py-0.5 rounded shrink-0 ${bErr ? 'bg-rose-500/15 text-rose-500' : bWarn ? 'bg-amber-500/15 text-amber-500' : 'bg-emerald-500/15 text-emerald-500'}`}>{bErr ? (zh ? '异常' : 'FAIL') : bWarn ? (zh ? '警告' : 'WARN') : (zh ? '正常' : 'OK')}</span>
                          </div>
                          <div className="flex items-center gap-2 shrink-0 ml-3" onClick={(e) => e.stopPropagation()}>
                            {isCollapsed && <span className={`text-[10px] font-mono italic truncate max-w-[250px] hidden sm:inline ${isLinuxOutput ? 'text-black/45' : 'text-white/30'}`}>{bOut.substring(0, 60).replace(/\n/g, ' ')}...</span>}
                            <OutputActions text={bOut} filename={`${selDev?.hostname || 'device'}_${phase}_cmd${bi}`} theme={isLinuxOutput ? 'light' : 'dark'} zh={zh} iconOnly={true} />
                          </div>
                        </div>
                        {!isCollapsed && <div className={`p-4 font-mono text-xs whitespace-pre-wrap leading-relaxed ${isLinuxOutput ? 'text-black' : bErr ? 'text-red-300/80' : 'text-[#d4d4d4]'}`}>{bOut || (pd.status === 'success' ? (zh ? '命令执行成功，但无回显' : 'Success, no output') : '—')}</div>}
                      </div>
                    );
                  })}
                </div>
              </div>
            );
          }) : <div className={`text-center py-24 select-none ${isLinuxOutput ? 'text-black/35' : 'text-white/20'}`}>{zh ? '无命令输出' : 'No command output'}</div>}
        </div>
      </div>
    </div>
  );
};

export default ExecutionDetail;
