import { useState, useCallback, useEffect, useRef, useMemo } from 'react';
import type { Job, ScheduledTask, Script, ConfigTemplate, SessionUser, Device } from '../types';
import { isAutomationPlatformSupported, normalizeAutomationPlatform } from '../pages/AutomationExecute/helpers';
import type { QuickQueryDeviceProvenance, QuickQueryRunOptions } from '../pages/AutomationExecute/types';
import { authHeaders } from '../api/http';

const QUICK_QUERY_TIMEOUT_MS = 45_000;
const MAX_QUICK_QUERY_CONCURRENCY = 5;

const readStoredArray = <T = any>(key: string): T[] => {
  try {
    const val = JSON.parse(localStorage.getItem(key) || '[]');
    return Array.isArray(val) ? val : [];
  } catch { return []; }
};

const getTokenHeaders = (withJson = false): Record<string, string> => ({
  ...(withJson ? { 'Content-Type': 'application/json' } : {}),
  ...(localStorage.getItem('netops_token') ? { Authorization: `Bearer ${localStorage.getItem('netops_token')}` } : {}),
});

const sanitizeExportName = (value: string, fallback: string) =>
  String(value || fallback).trim().replace(/[<>:"/\\|?*\x00-\x1F]/g, '-').replace(/\s+/g, '-').replace(/-+/g, '-').replace(/^-|-$/g, '') || fallback;

const splitLines = (text: string): string[] => (text || '').split('\n').map((l) => l.trim()).filter(Boolean);

const extractVars = (text: string): string[] =>
  text ? [...new Set([...text.matchAll(/\{\{\s*([\w.-]+)(?:\s*\|\s*[^}]+)?\s*\}\}/g)].map((m) => m[1]))] : [];

const getMissingRequired = (scenario: any, vars: Record<string, string>): string[] =>
  scenario ? (scenario.variables || []).filter((v: any) => v.required && !String(vars[v.key] ?? '').trim()).map((v: any) => v.label || v.key) : [];

const extractStructuredTable = (payload: any) => {
  const category = Array.isArray(payload?.categories) ? payload.categories[0] : null;
  const records: Record<string, any>[] = Array.isArray(category?.records) ? category.records : [];
  const columnSet = new Set<string>();
  records.forEach((item) => { Object.keys(item || {}).forEach((key) => columnSet.add(key)); });
  const deviceResults: QuickQueryDeviceProvenance[] = Array.isArray(payload?.device_results) ? payload.device_results : [];
  return { category, records, columns: Array.from(columnSet.values()), deviceResults };
};

const hashId = (s: string): number => {
  let h = 0;
  for (let i = 0; i < s.length; i++) { h = ((h << 5) - h) + s.charCodeAt(i); h |= 0; }
  return Math.abs(h) || 1;
};

interface UseAutomationProps {
  currentUser: SessionUser;
  isAuthenticated: boolean;
  language: string;
  showToast: (message: string, type?: 'success' | 'error' | 'info') => void;
  navigate: (path: string) => void;
  setSelectedDevice: (device: any) => void;
  devices: any[];
  selectedDevice: any;
  activeTab: string;
  automationPage: string;
}

export const useAutomation = ({
  currentUser, isAuthenticated, language, showToast, navigate,
  setSelectedDevice, devices, selectedDevice, activeTab, automationPage,
}: UseAutomationProps) => {
  const isZh = language === 'zh';
  const [jobs, setJobs] = useState<Job[]>([]);
  const [scheduledTasks, setScheduledTasks] = useState<ScheduledTask[]>([]);
  const [scenarios, setScenarios] = useState<any[]>([]);
  const [platforms, setPlatforms] = useState<Record<string, any>>({});
  const [playbookExecutions, setPlaybookExecutions] = useState<any[]>([]);
  const [scripts, setScripts] = useState<Script[]>([]);
  const [selectedScript, setSelectedScript] = useState<Script | null>(null);
  const [selectedAutomationTemplate, setSelectedAutomationTemplate] = useState<ConfigTemplate | null>(null);
  const [editedScriptContent, setEditedScriptContent] = useState('');
  const [customCommand, setCustomCommand] = useState('');
  const [customCommandVars, setCustomCommandVars] = useState<string[]>([]);
  const [scriptParams, setScriptParams] = useState<Record<string, string>>({});
  const [commandFavorites, setCommandFavorites] = useState<string[]>(() => readStoredArray<string>('cmdFavorites'));
  const [showFavorites, setShowFavorites] = useState(() => readStoredArray('cmdFavorites').length > 0);
  const [commandHistory, setCommandHistory] = useState<string[]>(() => readStoredArray<string>('cmdHistory'));
  const [savedQueries, setSavedQueries] = useState<any[]>(() => readStoredArray('quickQuerySaved'));
  const [saveQuickQueryModalOpen, setSaveQuickQueryModalOpen] = useState(false);
  const [quickQuerySaveLabel, setQuickQuerySaveLabel] = useState('');
  const [scriptVars, setScriptVars] = useState<Record<string, string>>({});
  const [batchMode, setBatchMode] = useState(false);
  const [batchDeviceIds, setBatchDeviceIds] = useState<string[]>([]);
  const [batchDeviceSnapshots, setBatchDeviceSnapshots] = useState<Record<string, Device>>({});
  const [batchResults, setBatchResults] = useState<{ deviceId: string; hostname: string; status: 'pending' | 'running' | 'success' | 'failed'; output?: string }[]>([]);
  const [isBatchRunning, setIsBatchRunning] = useState(false);
  const [dryRun, setDryRun] = useState(false);
  const [quickQueryOutput, setQuickQueryOutput] = useState('');
  const [quickQueryRunning, setQuickQueryRunning] = useState(false);
  const [quickQueryLabel, setQuickQueryLabel] = useState('');
  const [quickQueryStructured, setQuickQueryStructured] = useState<any | null>(null);
  const [quickQueryView, setQuickQueryView] = useState<'terminal' | 'table'>('terminal');
  const [quickQueryMaximized, setQuickQueryMaximized] = useState(false);
  const [quickQueryCommands, setQuickQueryCommands] = useState<string[]>([]);
  const [selectedScenario, setSelectedScenario] = useState<any>(null);
  const [playbookVars, setPlaybookVars] = useState<Record<string, string>>({});
  const [playbookDeviceIds, setPlaybookDeviceIds] = useState<string[]>([]);
  const [playbookPlatform, setPlaybookPlatform] = useState('cisco_ios');
  const [playbookDryRun, setPlaybookDryRun] = useState(true);
  const [playbookConcurrency, setPlaybookConcurrency] = useState(1);
  const [playbookPreview, setPlaybookPreview] = useState<any>(null);
  const [quickPlaybookScenario, setQuickPlaybookScenario] = useState<any>(null);
  const [quickPlaybookVars, setQuickPlaybookVars] = useState<Record<string, string>>({});
  const [quickPlaybookPlatform, setQuickPlaybookPlatform] = useState('cisco_ios');
  const [quickPlaybookDryRun, setQuickPlaybookDryRun] = useState(true);
  const [quickPlaybookConcurrency, setQuickPlaybookConcurrency] = useState(1);
  const [quickPlaybookPreview, setQuickPlaybookPreview] = useState<any>(null);
  const [quickRiskConfirmed, setQuickRiskConfirmed] = useState(false);
  const [isQuickPlaybookRunning, setIsQuickPlaybookRunning] = useState(false);
  const [quickExecutionResult, setQuickExecutionResult] = useState<any>(null);
  const [wsMessages, setWsMessages] = useState<any[]>([]);
  const [deviceStatusMap, setDeviceStatusMap] = useState<Record<string, any>>({});
  const [wsCompleteMsg, setWsCompleteMsg] = useState<any>(null);
  const [activeExecutionId, setActiveExecutionId] = useState<string | null>(null);
  const [executionStatus, setExecutionStatus] = useState('idle');
  const [automationSearch, setAutomationSearch] = useState('');
  const [scenarioSearch, setScenarioSearch] = useState('');
  const [playbookHistoryPageSize, setPlaybookHistoryPageSize] = useState(10);
  const [changeTicket, setChangeTicket] = useState('');
  const [selectedJob, setSelectedJob] = useState<Job | null>(null);
  const [showCustomCommandModal, setShowCustomCommandModal] = useState(false);
  const [showCmdPreviewModal, setShowCmdPreviewModal] = useState(false);
  const [isAutomationTaskRunning, setIsAutomationTaskRunning] = useState(false);
  const [showDiff, setShowDiff] = useState(false);
  const [currentDiff, setCurrentDiff] = useState({ before: '', after: '' });

  const wsRef = useRef<WebSocket | null>(null);
  const quickQueryAbortRef = useRef<AbortController | null>(null);
  const quickQueryRunIdRef = useRef(0);

  const onCustomCommandChange = useCallback((value: string) => {
    setCustomCommand(value);
    const vars = value.match(/{{(.*?)}}/g);
    setCustomCommandVars(vars ? [...new Set(vars.map((v) => v.replace(/{{|}}/g, '')))] : []);
  }, []);
  const handleAutomationSearch = useCallback((value: string) => { setAutomationSearch(value); }, []);
  const handleScenarioSearch = useCallback((value: string) => { setScenarioSearch(value); }, []);
  const applyScriptVars = useCallback((text: string) =>
    text.replace(/\{\{\s*([\w.-]+)(?:\s*\|\s*[^}]+)?\s*\}\}/g, (match, key) => scriptVars[key] ?? match),
  [scriptVars]);

  const formatQuickQueryRawOutput = useCallback((payload: any) => {
    const category = Array.isArray(payload?.categories) ? payload.categories[0] : null;
    if (!category) return isZh ? '没有返回可展示的数据。' : 'No displayable data returned.';
    if (category?.source === 'snmp') {
      if (category.error_code === 'UNSUPPORTED_VENDOR')
        return isZh ? '该厂商或平台尚无经过核实的 SNMP 光模块定义，已跳过采集。' : 'No verified SNMP optical definition exists for this vendor or platform; collection was skipped.';
      if (category.error_code === 'SNMP_CREDENTIALS_MISSING')
        return isZh ? '未配置可用的 SNMP 凭据，无法读取光模块数据。' : 'SNMP credentials are not configured, so optical data could not be read.';
      if (!category.success) {
        const detail = String(category.error || '').trim();
        return isZh ? `SNMP 光模块采集失败${detail ? `：${detail}` : '。'}` : `SNMP optical collection failed${detail ? `: ${detail}` : '.'}`;
      }
      const count = Number(category.count || category.records?.length || 0);
      return count > 0
        ? (isZh ? `SNMP 光模块采集完成，读取到 ${count} 条接口数据。` : `SNMP optical collection completed with ${count} interface records.`)
        : (isZh ? 'SNMP 查询已完成，但设备没有返回可用的光模块诊断数据。' : 'SNMP query completed, but the device returned no usable optical diagnostics.');
    }
    if (category?.error) return `Error: ${category.error}`;
    const rawOutputs = Array.isArray(category?.raw_outputs) ? category.raw_outputs : [];
    if (rawOutputs.length > 0) return rawOutputs.map((item: any) => `[${item.command}]\n${String(item.output || '')}`).join('\n\n').trim();
    return isZh ? '命令已执行，但没有返回原始回显。' : 'Command executed, but no raw output was returned.';
  }, [isZh]);

  const getQuickQueryCommands = useCallback((payload: any, fallbackCommands?: string): string[] => {
    const category = Array.isArray(payload?.categories) ? payload.categories[0] : null;
    const payloadCommands = Array.isArray(category?.commands) ? category.commands.map((c: any) => String(c || '').trim()).filter(Boolean) : [];
    return payloadCommands.length > 0 ? payloadCommands : splitLines(String(fallbackCommands || ''));
  }, []);

  const handleToggleBatchMode = useCallback(() => { setBatchMode((cur) => !cur); setBatchDeviceIds([]); }, []);
  const handleToggleBatchDevice = useCallback((deviceId: string) => {
    setBatchDeviceIds((cur) => (cur.includes(deviceId) ? cur.filter((id) => id !== deviceId) : [...cur, deviceId]));
  }, []);
  const rememberBatchDevice = useCallback((device: Device) => {
    const id = String(device?.id || '').trim();
    if (id) setBatchDeviceSnapshots((cur) => ({ ...cur, [id]: device }));
  }, []);

  const selectedBatchDevices = useMemo(() => {
    const byId = new Map<string, Device>(Object.entries(batchDeviceSnapshots));
    devices.forEach((d) => byId.set(String(d.id), d as Device));
    return batchDeviceIds.map((id) => byId.get(String(id))).filter((d): d is Device => Boolean(d));
  }, [batchDeviceIds, batchDeviceSnapshots, devices]);
  const rememberedBatchDevices = useMemo(() => Object.values(batchDeviceSnapshots), [batchDeviceSnapshots]);

  useEffect(() => {
    if (!batchDeviceIds.length || !devices.length) return;
    const selectedIds = new Set(batchDeviceIds.map(String));
    setBatchDeviceSnapshots((cur) => {
      let changed = false;
      const next = { ...cur };
      devices.forEach((d) => { const id = String(d?.id || ''); if (id && selectedIds.has(id) && next[id] !== d) { next[id] = d as Device; changed = true; } });
      return changed ? next : cur;
    });
  }, [batchDeviceIds, devices]);

  const beginQuickQueryState = useCallback((label: string, commands: string[]) => {
    setQuickQueryLabel(label); setQuickQueryOutput(''); setQuickQueryStructured(null);
    setQuickQueryView('terminal'); setQuickQueryCommands(commands); setQuickQueryRunning(true);
    quickQueryAbortRef.current?.abort();
    const requestId = ++quickQueryRunIdRef.current;
    const controller = new AbortController();
    quickQueryAbortRef.current = controller;
    return { requestId, controller };
  }, []);

  const handleResetQuickQuery = useCallback(() => {
    quickQueryRunIdRef.current += 1;
    quickQueryAbortRef.current?.abort();
    quickQueryAbortRef.current = null;
    setQuickQueryRunning(false); setQuickQueryOutput(''); setQuickQueryLabel('');
    setQuickQueryStructured(null); setQuickQueryView('terminal'); setQuickQueryMaximized(false); setQuickQueryCommands([]);
  }, []);

  const handleSelectAutomationDevice = useCallback((device: Device) => {
    if (selectedDevice?.id !== device.id) handleResetQuickQuery();
    setSelectedDevice(device);
  }, [selectedDevice, setSelectedDevice, handleResetQuickQuery]);

  const handleClearQuickScenario = useCallback(() => {
    setQuickPlaybookScenario(null); setQuickPlaybookPreview(null); setQuickPlaybookVars({}); setQuickRiskConfirmed(false);
  }, []);
  const handleClearSelection = useCallback(() => { setSelectedDevice(null); setBatchDeviceIds([]); setBatchDeviceSnapshots({}); }, [setSelectedDevice]);
  const resetWsState = useCallback(() => { setWsMessages([]); setDeviceStatusMap({}); setWsCompleteMsg(null); }, []);
  const handleResetQuickExecutionState = useCallback(() => {
    resetWsState(); setQuickExecutionResult(null); setIsQuickPlaybookRunning(false);
    setExecutionStatus('idle'); setQuickPlaybookScenario(null);
  }, [resetWsState]);

  const quickQueryTable = useMemo(() => extractStructuredTable(quickQueryStructured), [quickQueryStructured]);
  const getQuickQueryStructuredTable = useCallback((payload: any) => extractStructuredTable(payload), []);

  const handleSelectPlaybookScenario = useCallback((scenario: any) => {
    setSelectedScenario(scenario); setPlaybookVars({}); setPlaybookPreview(null);
    setPlaybookPlatform(scenario.default_platform || scenario.supported_platforms?.[0] || 'cisco_ios');
  }, []);
  const handlePlaybookPlatformChange = useCallback((platform: string) => { setPlaybookPlatform(platform); setPlaybookPreview(null); }, []);
  const handlePlaybookVariableChange = useCallback((key: string, value: string) => { setPlaybookVars((cur) => ({ ...cur, [key]: value })); }, []);
  const handleTogglePlaybookDevice = useCallback((deviceId: string) => {
    setPlaybookDeviceIds((cur) => (cur.includes(deviceId) ? cur.filter((id) => id !== deviceId) : [...cur, deviceId]));
  }, []);

  const filteredScenarios = useMemo(() => {
    const q = scenarioSearch.trim().toLowerCase();
    if (!q) return scenarios;
    return scenarios.filter((sc: any) => {
      const parts: string[] = [sc.id, sc.name, sc.name_zh, sc.description, sc.description_zh, sc.category, sc.risk].filter(Boolean);
      (sc.variables || []).forEach((v: any) => parts.push(v.key || '', v.label || '', v.placeholder || ''));
      Object.values(sc.platform_phases || {}).forEach((phase: any) => {
        ['pre_check', 'execute', 'post_check', 'rollback'].forEach((k) => (phase?.[k] || []).forEach((cmd: string) => parts.push(cmd)));
      });
      return parts.join(' ').toLowerCase().includes(q);
    });
  }, [scenarios, scenarioSearch]);

  const quickTargetDevices = useMemo(() => (batchMode ? selectedBatchDevices : (selectedDevice ? [selectedDevice] : [])), [batchMode, selectedBatchDevices, selectedDevice]);
  const quickDetectedPlatforms = useMemo(() => Array.from(new Set(quickTargetDevices.map((d) => normalizeAutomationPlatform(d.platform)).filter(Boolean))), [quickTargetDevices]);
  const quickHasMixedPlatforms = quickDetectedPlatforms.length > 1;
  const quickDetectedPlatform = quickDetectedPlatforms.length === 1 ? quickDetectedPlatforms[0] : '';
  const quickScenarioSupportsDetectedPlatform = useMemo(
    () => Boolean(quickPlaybookScenario && quickDetectedPlatform && isAutomationPlatformSupported(quickDetectedPlatform, quickPlaybookScenario.supported_platforms || [])),
    [quickPlaybookScenario, quickDetectedPlatform],
  );
  const quickAutoPlatform = quickDetectedPlatform || quickPlaybookScenario?.default_platform || quickPlaybookScenario?.supported_platforms?.[0] || 'cisco_ios';
  const quickPlatformMismatch = Boolean(quickPlaybookScenario && quickDetectedPlatform && !quickScenarioSupportsDetectedPlatform);
  const hasQuickTargets = quickTargetDevices.length > 0;
  const quickMissingRequiredFields = useMemo(() => getMissingRequired(quickPlaybookScenario, quickPlaybookVars), [quickPlaybookScenario, quickPlaybookVars]);

  useEffect(() => {
    if (quickPlaybookScenario && quickPlaybookPlatform !== quickAutoPlatform) setQuickPlaybookPlatform(quickAutoPlatform);
  }, [quickPlaybookScenario, quickAutoPlatform, quickPlaybookPlatform]);

  const loadScenarios = useCallback(async () => {
    try {
      const [scenResp, platResp] = await Promise.all([
        fetch('/api/playbooks/scenarios', { headers: authHeaders() }),
        fetch('/api/playbooks/platforms', { headers: authHeaders() }),
      ]);
      if (scenResp.ok) setScenarios(await scenResp.json());
      if (platResp.ok) setPlatforms(await platResp.json());
    } catch (error) { console.error('Failed to load scenarios:', error); }
  }, []);

  const loadPlaybookHistory = useCallback(async (page = 1, statusFilter = 'all', scenarioFilter = '') => {
    try {
      const params = new URLSearchParams({ page: String(page), page_size: String(playbookHistoryPageSize), status: statusFilter, scenario: scenarioFilter });
      const resp = await fetch(`/api/playbooks?${params}`, { headers: authHeaders() });
      if (resp.ok) {
        const d = await resp.json();
        setPlaybookExecutions((d.items || []).map((e: any) => ({ ...e, _type: 'playbook' })));
        return d.total || 0;
      }
    } catch (error) { console.error('Failed to load playbook history:', error); }
    return 0;
  }, []);

  const loadJobs = useCallback(async () => {
    if (!isAuthenticated || !localStorage.getItem('netops_token')) return;
    try {
      const resp = await fetch('/api/playbooks?page=1&page_size=50&status=all', { headers: authHeaders() });
      if (!resp.ok) return;
      const payload = await resp.json();
      const items: any[] = Array.isArray(payload?.items) ? payload.items : [];
      setJobs(items.map((row) => ({
        id: row.id, device_id: '', task_name: row.scenario_name || (isZh ? '未命名作业' : 'Unnamed Job'),
        status: (row.status || 'pending') as Job['status'], output: '', created_at: row.created_at,
      })));
    } catch (error) { console.error('Failed to load automation jobs:', error); }
  }, [isAuthenticated, isZh]);

  const loadUpcomingTasks = useCallback(async () => {
    try {
      const resp = await fetch('/api/scheduled-jobs/future?time_range=1d', { headers: getTokenHeaders() });
      if (resp.status === 401) { window.dispatchEvent(new Event('netops:auth-expired')); return; }
      if (!resp.ok) return;
      const payload = await resp.json();
      const runs: any[] = Array.isArray(payload?.data) ? payload.data : [];
      setScheduledTasks(runs.map((r) => {
        const runAt: string = r.run_at || r.scheduled_at || '';
        const isCron = r.job_type === 'cron';
        return {
          id: hashId(`${r.job_id || r.id || ''}|${runAt}`), device_id: r.device_scope || '',
          task_name: r.name || (isZh ? '未命名作业' : 'Unnamed Job'),
          schedule_type: isCron ? 'recurring' : 'once', interval: isCron ? 'daily' : undefined,
          scheduled_time: runAt, timezone: 'Local', status: 'active',
        };
      }));
    } catch (error) { console.error('Failed to load upcoming tasks:', error); }
  }, [isZh]);

  const connectPlaybookWs = useCallback((executionId: string, forQuick: boolean) => {
    const wsProtocol = window.location.protocol === 'https:' ? 'wss' : 'ws';
    const wsToken = localStorage.getItem('netops_token') || '';
    const ws = new WebSocket(`${wsProtocol}://${window.location.host}/api/ws/playbook/${executionId}${wsToken ? `?token=${encodeURIComponent(wsToken)}` : ''}`);
    wsRef.current = ws;
    let wsCompleted = false;
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        setWsMessages((prev) => [...prev, msg]);
        if (msg.type === 'device_start') {
          setDeviceStatusMap((prev) => ({ ...prev, [msg.device_id]: { hostname: msg.hostname || String(msg.device_id), status: 'running', phases: {} } }));
        } else if (msg.type === 'complete') {
          wsCompleted = true; setWsCompleteMsg(msg);
          if (forQuick) { setQuickExecutionResult(msg); setIsQuickPlaybookRunning(false); }
          setExecutionStatus(msg.status); ws.close(); loadPlaybookHistory();
        }
      } catch { /* ignore */ }
    };
    const markDisconnected = () => {
      if (wsCompleted) return;
      if (forQuick) {
        setIsQuickPlaybookRunning(false);
        setQuickExecutionResult((prev: any) => prev ?? {
          status: 'disconnected',
          error: isZh ? 'WebSocket 连接中断，请前往执行历史查看最终结果。' : 'WebSocket disconnected. Check execution history for final status.',
        });
      }
      setExecutionStatus('disconnected');
    };
    ws.onerror = markDisconnected;
    ws.onclose = markDisconnected;
  }, [isZh, loadPlaybookHistory]);

  const runPlaybook = useCallback(async (params: {
    scenarioId: string; platform: string; deviceIds: string[]; variables: Record<string, string>;
    dryRun: boolean; concurrency: number; changeTicket?: string;
  }) => {
    resetWsState(); setExecutionStatus('starting');
    try {
      const resp = await fetch('/api/playbooks/execute', {
        method: 'POST', headers: authHeaders(true),
        body: JSON.stringify({
          scenario_id: params.scenarioId, platform: params.platform, device_ids: params.deviceIds,
          variables: params.variables, dry_run: params.dryRun, concurrency: params.concurrency,
          change_ticket: params.changeTicket, author: currentUser.username || 'admin',
          actor_id: currentUser.id, actor_role: currentUser.role || 'Administrator',
        }),
      });
      const data = await resp.json();
      if (!resp.ok) { showToast(`Execution failed: ${data.detail || resp.statusText}`, 'error'); setExecutionStatus('idle'); return null; }
      if (data.status === 'awaiting_approval') {
        const msg = isZh ? '已提交审批，等待审批通过后执行' : 'Submitted for approval; waiting for approval before execution';
        setActiveExecutionId(data.execution_id); setExecutionStatus('awaiting_approval');
        setQuickExecutionResult({ status: 'awaiting_approval', message: msg }); setIsQuickPlaybookRunning(false);
        showToast(msg, 'info'); loadPlaybookHistory();
        return data.execution_id;
      }
      if (data.status === 'failed' || data.execution_start_error) {
        const errMsg = String(data.execution_start_error || data.detail || 'Failed to start execution');
        setActiveExecutionId(data.execution_id || null); setExecutionStatus('failed');
        setQuickExecutionResult({ status: 'failed', error: errMsg }); setIsQuickPlaybookRunning(false);
        showToast(errMsg, 'error'); loadPlaybookHistory();
        return null;
      }
      setActiveExecutionId(data.execution_id); setExecutionStatus('running');
      connectPlaybookWs(data.execution_id, true);
      return data.execution_id;
    } catch {
      showToast('Execution error', 'error'); setIsQuickPlaybookRunning(false); setExecutionStatus('idle');
      return null;
    }
  }, [currentUser, loadPlaybookHistory, showToast, isZh, resetWsState, connectPlaybookWs]);

  const runQuickPlaybook = useCallback(async (dryRunArg: boolean, changeTicketArg?: string) => {
    if (!quickPlaybookScenario) return;
    const deviceIds = batchMode ? batchDeviceIds : (selectedDevice ? [selectedDevice.id] : []);
    if (!deviceIds.length) { showToast(isZh ? '请先选择目标设备' : 'Select target devices first', 'error'); return; }
    setIsQuickPlaybookRunning(true); setQuickExecutionResult(null);
    const ok = await runPlaybook({
      scenarioId: quickPlaybookScenario.id, platform: quickPlaybookPlatform, deviceIds,
      variables: quickPlaybookVars, dryRun: dryRunArg, concurrency: quickPlaybookConcurrency, changeTicket: changeTicketArg,
    });
    if (ok) setQuickRiskConfirmed(false); else setIsQuickPlaybookRunning(false);
  }, [quickPlaybookScenario, batchMode, batchDeviceIds, selectedDevice, quickPlaybookPlatform, quickPlaybookVars, quickPlaybookConcurrency, runPlaybook, showToast, isZh]);

  const openQuickPlaybookModal = useCallback((scenario: any) => {
    setQuickPlaybookScenario(scenario);
    setQuickPlaybookPlatform(scenario.default_platform || scenario.supported_platforms?.[0] || 'cisco_ios');
    setQuickPlaybookVars({}); setQuickPlaybookDryRun(true); setQuickPlaybookConcurrency(1);
    setQuickPlaybookPreview(null); setQuickRiskConfirmed(false); setQuickExecutionResult(null);
  }, []);

  const loadQuickPlaybookPreview = useCallback(async (scenario: any, platform: string, variables: Record<string, string>) => {
    if (!scenario?.id || !platform) { setQuickPlaybookPreview(null); return; }
    try {
      const resp = await fetch('/api/playbooks/preview', { method: 'POST', headers: authHeaders(true), body: JSON.stringify({ scenario_id: scenario.id, platform, variables }) });
      setQuickPlaybookPreview(resp.ok ? await resp.json() : null);
    } catch { setQuickPlaybookPreview(null); }
  }, []);

  useEffect(() => {
    if (!quickPlaybookScenario) return;
    const timer = setTimeout(() => { loadQuickPlaybookPreview(quickPlaybookScenario, quickPlaybookPlatform, quickPlaybookVars); }, 220);
    return () => clearTimeout(timer);
  }, [quickPlaybookScenario, quickPlaybookPlatform, quickPlaybookVars, loadQuickPlaybookPreview]);

  const previewPlaybook = useCallback(async (scenario: any, platform: string, variables: Record<string, string>) => {
    if (!scenario) { showToast(isZh ? '请先选择场景' : 'Please select a scenario first', 'error'); return; }
    try {
      const resp = await fetch('/api/playbooks/preview', { method: 'POST', headers: authHeaders(true), body: JSON.stringify({ scenario_id: scenario.id, platform, variables }) });
      if (resp.ok) { setPlaybookPreview(await resp.json()); showToast(isZh ? '命令预览已生成' : 'Command preview generated', 'success'); }
      else { const err = await resp.json().catch(() => ({ detail: resp.statusText })); showToast(`Preview failed: ${err.detail || 'Unknown error'}`, 'error'); }
    } catch { showToast(isZh ? '预览请求失败，请检查网络连接' : 'Preview request failed. Please check your network.', 'error'); }
  }, [isZh, showToast]);

  useEffect(() => {
    if (activeTab !== 'automation') return;
    loadScenarios();
    if (['execute', 'scenarios', 'playbooks', 'history'].includes(automationPage)) loadPlaybookHistory();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, automationPage]);

  const resetAutomationSubmenuState = useCallback((page: string) => {
    if (page === 'execute') {
      setAutomationSearch(''); setBatchMode(false); setBatchDeviceIds([]); setBatchDeviceSnapshots({});
      setSelectedDevice(null); setQuickPlaybookScenario(null); setQuickPlaybookVars({});
      setQuickPlaybookPlatform('cisco_ios'); setQuickPlaybookDryRun(true); setQuickPlaybookConcurrency(1);
      setQuickPlaybookPreview(null); setQuickRiskConfirmed(false); setQuickExecutionResult(null);
      handleResetQuickQuery(); resetWsState();
    } else if (page === 'playbooks') {
      setSelectedScenario(null); setPlaybookVars({}); setPlaybookDeviceIds([]);
      setPlaybookDryRun(true); setPlaybookConcurrency(1); setPlaybookPreview(null);
    } else if (page === 'scenarios') { setScenarioSearch(''); }
  }, [setSelectedDevice, handleResetQuickQuery, resetWsState]);

  const executePlaybook = useCallback(async (dryRunOverride?: boolean) => {
    if (!selectedScenario) { showToast(isZh ? '请先选择场景' : 'Please select a scenario first', 'error'); return; }
    if (!playbookDeviceIds.length) { showToast(isZh ? '请先选择目标设备' : 'Please select target devices first', 'error'); return; }
    const missing = getMissingRequired(selectedScenario, playbookVars);
    if (missing.length) { showToast(isZh ? `缺少必填字段: ${missing.join(', ')}` : `Missing required fields: ${missing.join(', ')}`, 'error'); return; }
    const effectiveDryRun = dryRunOverride !== undefined ? dryRunOverride : playbookDryRun;
    setPlaybookDryRun(effectiveDryRun); setExecutionStatus('starting'); resetWsState();
    try {
      const resp = await fetch('/api/playbooks/execute', {
        method: 'POST', headers: authHeaders(true),
        body: JSON.stringify({
          scenario_id: selectedScenario.id, platform: playbookPlatform, device_ids: playbookDeviceIds,
          variables: playbookVars, dry_run: effectiveDryRun, concurrency: playbookConcurrency,
          author: currentUser.username || 'admin', actor_id: currentUser.id, actor_role: currentUser.role || 'Administrator',
        }),
      });
      if (!resp.ok) { const errData = await resp.json().catch(() => ({})); showToast(`执行失败: ${errData.detail || resp.statusText}`, 'error'); setExecutionStatus('idle'); return; }
      const { execution_id, status: startStatus, execution_start_error: startErr } = await resp.json();
      setActiveExecutionId(execution_id);
      if (startStatus === 'awaiting_approval') {
        setExecutionStatus('awaiting_approval'); showToast(isZh ? '已提交审批，等待审批通过后执行' : 'Submitted for approval', 'info');
        loadPlaybookHistory(); navigate('/automation/history'); return;
      }
      if (startStatus === 'failed' || startErr) { setExecutionStatus('failed'); showToast(String(startErr || 'Failed to start execution'), 'error'); loadPlaybookHistory(); return; }
      setExecutionStatus('running');
      showToast(effectiveDryRun ? (isZh ? 'Dry-Run 已启动' : 'Dry-Run started') : (isZh ? '执行已启动' : 'Execution started'), 'success');
      connectPlaybookWs(execution_id, false);
      navigate('/automation/history');
    } catch (e: any) { showToast(`Execution error: ${e.message || 'Network error'}`, 'error'); setExecutionStatus('idle'); }
  }, [selectedScenario, playbookDeviceIds, playbookVars, playbookDryRun, playbookPlatform, playbookConcurrency, currentUser, isZh, showToast, navigate, loadPlaybookHistory, resetWsState, connectPlaybookWs]);

  const rollback = useCallback((jobId: string) => { setJobs((prev) => prev.map((j) => (j.id === jobId ? { ...j, status: 'rolled_back' } : j))); }, []);

  const runTask = useCallback(async (taskName: string) => {
    if (!selectedDevice) return false;
    setShowDiff(false); setIsAutomationTaskRunning(true);
    try {
      const isBuiltinOrCustom = taskName === 'VLAN Update' || taskName === 'Compliance Audit' || taskName === 'Custom Command';
      const commandPayload = taskName === 'Compliance Audit' ? 'show version'
        : taskName === 'VLAN Update' ? 'system-view\nvlan 100\ndescription Added by NetOps\nquit\ninterface Vlan-interface100\nip address 10.100.0.1 255.255.255.0\nquit'
          : taskName === 'Custom Command' ? customCommand : undefined;
      const response = await fetch('/api/execute', {
        method: 'POST', headers: getTokenHeaders(true),
        body: JSON.stringify({
          device_id: selectedDevice.id,
          script_id: isBuiltinOrCustom ? undefined : (selectedScript?.id || selectedAutomationTemplate?.id),
          command: isBuiltinOrCustom ? commandPayload : editedScriptContent,
          isConfig: taskName === 'VLAN Update' || Boolean(selectedScript || selectedAutomationTemplate),
          author: currentUser.username || 'admin', actor_id: currentUser.id, actor_role: currentUser.role || 'Administrator',
        }),
      });
      const data = await response.json();
      if (response.ok) {
        showToast(`Task "${taskName}" completed on ${selectedDevice.hostname}`, 'success');
        if (taskName === 'Custom Command') setCustomCommand('');
        loadJobs();
        return true;
      }
      showToast(`Task failed: ${data.error || data.detail || 'Unknown error'}`, 'error');
      return false;
    } catch (error) { showToast(`Execution error: ${error}`, 'error'); return false; }
    finally { setIsAutomationTaskRunning(false); }
  }, [selectedDevice, customCommand, selectedScript, selectedAutomationTemplate, editedScriptContent, currentUser, showToast, loadJobs]);

  const runParsedCustomCommand = useCallback(async (label: string, command: string) => {
    const device = selectedDevice || (batchMode && batchDeviceIds.length === 1 ? selectedBatchDevices[0] || null : null);
    if (!device) { showToast(isZh ? '请先选择一台设备' : 'Select a device first', 'error'); return false; }
    const commandList = splitLines(command);
    const { requestId, controller } = beginQuickQueryState(label, commandList);
    const timeoutId = window.setTimeout(() => controller.abort(), QUICK_QUERY_TIMEOUT_MS);
    try {
      const resp = await fetch(`/api/devices/${device.id}/parsed-command`, {
        method: 'POST', headers: getTokenHeaders(true),
        body: JSON.stringify({ command, name: label, auth_role: 'normal' }), signal: controller.signal,
      });
      if (requestId !== quickQueryRunIdRef.current || controller.signal.aborted) return false;
      const data = await resp.json();
      if (!resp.ok) { showToast(data.detail || data.error || (isZh ? '执行失败' : 'Execution failed'), 'error'); return false; }
      const firstCategory = Array.isArray(data?.categories) ? data.categories[0] : null;
      setQuickQueryCommands((payload) => (payload.length > 0 ? payload : commandList));
      setQuickQueryStructured(data);
      setQuickQueryOutput(formatQuickQueryRawOutput(data));
      setQuickQueryView(Array.isArray(firstCategory?.records) && firstCategory.records.length > 0 ? 'table' : 'terminal');
      return true;
    } catch (error: any) {
      if (requestId !== quickQueryRunIdRef.current) return false;
      if (controller.signal.aborted) {
        showToast(isZh ? '查询超时，已停止等待设备响应' : 'Query timed out while waiting for the device', 'error');
        setQuickQueryOutput(isZh ? '查询超时，设备未在规定时间内返回响应。' : 'Query timed out before the device responded.');
        return false;
      }
      showToast(error?.message || String(error), 'error');
      return false;
    } finally {
      window.clearTimeout(timeoutId);
      if (requestId === quickQueryRunIdRef.current) { quickQueryAbortRef.current = null; setQuickQueryRunning(false); }
    }
  }, [selectedDevice, batchMode, batchDeviceIds, selectedBatchDevices, showToast, isZh, formatQuickQueryRawOutput, beginQuickQueryState]);

  const runBatchTask = useCallback(async (taskName: string) => {
    const targets = selectedBatchDevices;
    if (!targets.length) return false;
    setIsBatchRunning(true);
    setBatchResults(targets.map((d) => ({ deviceId: d.id, hostname: d.hostname, status: 'pending' })));
    let failedCount = 0;
    const commandPayload = taskName === 'Custom Command' ? customCommand : taskName === 'Compliance Audit' ? 'show version' : editedScriptContent;
    for (const device of targets) {
      setBatchResults((prev) => prev.map((r) => (r.deviceId === device.id ? { ...r, status: 'running' } : r)));
      try {
        if (dryRun) {
          await new Promise((r) => setTimeout(r, 500));
          setBatchResults((prev) => prev.map((r) => (r.deviceId === device.id ? { ...r, status: 'success', output: `[DRY-RUN] Would execute on ${device.hostname}:\n${commandPayload}` } : r)));
          continue;
        }
        const resp = await fetch('/api/execute', {
          method: 'POST', headers: getTokenHeaders(true),
          body: JSON.stringify({
            device_id: device.id, command: commandPayload,
            isConfig: taskName === 'Custom Command' ? false : taskName !== 'Compliance Audit',
            change_ticket: changeTicket, task_name: taskName,
            author: currentUser.username || 'admin', actor_id: currentUser.id, actor_role: currentUser.role || 'Administrator',
          }),
        });
        const data = await resp.json();
        if (!resp.ok) failedCount += 1;
        setBatchResults((prev) => prev.map((r) => (r.deviceId === device.id ? { ...r, status: resp.ok ? 'success' : 'failed', output: data.output || data.error } : r)));
      } catch (e) {
        failedCount += 1;
        setBatchResults((prev) => prev.map((r) => (r.deviceId === device.id ? { ...r, status: 'failed', output: String(e) } : r)));
      }
    }
    loadJobs(); setIsBatchRunning(false);
    if (failedCount > 0) { showToast(`Batch task "${taskName}" finished with ${failedCount} failure(s)`, 'error'); return false; }
    showToast(`Batch task "${taskName}" completed on ${targets.length} devices`, 'success');
    return true;
  }, [selectedBatchDevices, customCommand, dryRun, currentUser, showToast, loadJobs, editedScriptContent, changeTicket]);

  const saveFavorite = useCallback((cmd: string) => {
    if (!cmd.trim()) return;
    const updated = commandFavorites.includes(cmd) ? commandFavorites.filter((c) => c !== cmd) : [cmd, ...commandFavorites].slice(0, 20);
    setCommandFavorites(updated); localStorage.setItem('cmdFavorites', JSON.stringify(updated));
  }, [commandFavorites]);
  const isFavorited = useCallback((cmd: string) => commandFavorites.includes(cmd), [commandFavorites]);
  const closeCustomCommandModal = useCallback(() => { setShowCustomCommandModal(false); setShowFavorites(false); setCustomCommand(''); }, []);

  const submitCustomCommand = useCallback(async () => {
    const resolvedCommand = applyScriptVars(customCommand).trim();
    if (!resolvedCommand) { showToast(isZh ? '请先输入命令内容' : 'Enter command content first', 'error'); return; }
    const rawCmd = customCommand.trim();
    setCommandHistory((prev) => { const next = [rawCmd, ...prev.filter((c) => c !== rawCmd)].slice(0, 20); localStorage.setItem('cmdHistory', JSON.stringify(next)); return next; });
    const missingVars = customCommandVars.filter((key) => !String(scriptVars[key] ?? '').trim());
    if (missingVars.length) { showToast(isZh ? `请先填写变量: ${missingVars.join('、')}` : `Fill variable values first: ${missingVars.join(', ')}`, 'error'); return; }
    if (batchMode) {
      if (!batchDeviceIds.length) { showToast(isZh ? '请先选择目标设备' : 'Select target devices first', 'error'); return; }
      if (await runBatchTask('Custom Command')) closeCustomCommandModal();
      return;
    }
    if (!selectedDevice) { showToast(isZh ? '请先选择目标设备' : 'Select a target device first', 'error'); return; }
    if (await runParsedCustomCommand(isZh ? '自定义查询' : 'Custom Query', resolvedCommand)) closeCustomCommandModal();
  }, [applyScriptVars, customCommand, customCommandVars, scriptVars, batchMode, batchDeviceIds, runBatchTask, closeCustomCommandModal, selectedDevice, runParsedCustomCommand, isZh, showToast]);

  const exportQuickQueryTable = useCallback((commands: string[]) => {
    const table = extractStructuredTable(quickQueryStructured);
    if (!table.records.length) { showToast(isZh ? '当前没有可导出的表格记录' : 'No structured records to export', 'error'); return; }
    void import('xlsx').then((XLSX) => {
      const workbook = XLSX.utils.book_new();
      XLSX.utils.book_append_sheet(workbook, XLSX.utils.json_to_sheet(table.records, { header: table.columns }), 'Data');
      const metaRows: Array<{ key: string; value: string }> = [
        { key: isZh ? '查询名称' : 'Query', value: quickQueryLabel },
        { key: isZh ? '设备' : 'Device', value: quickQueryStructured?.device?.hostname || '' },
        { key: isZh ? '平台' : 'Platform', value: quickQueryStructured?.device?.platform || '' },
        { key: isZh ? '采集时间' : 'Collected At', value: quickQueryStructured?.collected_at || '' },
        { key: isZh ? '解析器' : 'Parser', value: table.category?.parser || 'platform-parser' },
        { key: isZh ? '记录数' : 'Records', value: String(table.records.length) },
        { key: isZh ? '实际执行命令' : 'Executed Commands', value: commands.join('\n') },
      ];
      table.deviceResults.forEach((r) => {
        const details = [
          r.platform, r.parser ? `parser=${r.parser}` : '', r.parser_platform ? `parser_platform=${r.parser_platform}` : '',
          r.source ? `source=${r.source}` : '', r.command_source ? `command_source=${r.command_source}` : '',
          r.adapter ? `adapter=${typeof r.adapter === 'string' ? r.adapter : JSON.stringify(r.adapter)}` : '',
          r.template ? `template=${r.template}` : '', r.template_source ? `template_source=${r.template_source}` : '',
          r.commands.length ? `commands=${r.commands.join('; ')}` : '', r.error_code ? `error_code=${r.error_code}` : '',
          `status=${r.parse_status}`, `records=${r.count}`,
        ].filter(Boolean).join(' · ');
        metaRows.push({ key: `${isZh ? '设备来源' : 'Device source'} · ${r.hostname || r.ip_address}`, value: details });
      });
      XLSX.utils.book_append_sheet(workbook, XLSX.utils.json_to_sheet(metaRows), 'Meta');
      const ts = new Date().toISOString().replace(/[-:]/g, '').replace('T', '_').slice(0, 15);
      XLSX.writeFile(workbook, `${sanitizeExportName(quickQueryStructured?.device?.hostname || 'device', 'device')}_${sanitizeExportName(quickQueryLabel || 'quick-query', 'quick-query')}_${ts}.xlsx`);
      showToast(isZh ? '已导出 Excel' : 'Excel exported', 'success');
    }).catch(() => showToast(isZh ? '导出 Excel 失败' : 'Failed to export Excel', 'error'));
  }, [quickQueryStructured, quickQueryLabel, isZh, showToast]);

  const runQuickQuery = useCallback(async (
    label: string, commands: string, operationalCategory?: string, authRole = 'normal', options?: QuickQueryRunOptions,
  ) => {
    const targets = batchMode ? selectedBatchDevices : (selectedDevice ? [selectedDevice] : []);
    if (!targets.length) { showToast(isZh ? '请先选择目标设备' : 'Select target devices first', 'error'); return; }
    const allowedIds = Array.isArray(options?.targetDeviceIds) ? new Set(options.targetDeviceIds.map(String)) : null;
    const skippedById = new Map((options?.skippedDevices || []).map((item) => [String(item.device_id), item]));
    const runTargets = allowedIds ? targets.filter((d) => allowedIds.has(String(d.id))) : targets;
    const skippedTargets = allowedIds
      ? targets.filter((d) => !allowedIds.has(String(d.id))).map((d) => ({ device: d, reason: skippedById.get(String(d.id))?.reason || (isZh ? '该设备不支持此快捷操作' : 'Unsupported on this device') }))
      : [];
    if (!runTargets.length) { showToast(isZh ? '当前所选设备均不支持此操作' : 'None of the selected devices support this action', 'info'); return; }
    const { requestId, controller } = beginQuickQueryState(label, splitLines(commands));
    try {
      const categoryKey = operationalCategory || 'custom_command';
      const results: Array<{ device: Device; ok: boolean; data?: any; error?: string }> = new Array(runTargets.length);
      let cursor = 0;
      const runWorker = async () => {
        while (cursor < runTargets.length) {
          const idx = cursor++;
          const device = runTargets[idx];
          if (controller.signal.aborted) { results[idx] = { device, ok: false, error: 'Aborted' }; continue; }
          const deviceController = new AbortController();
          let timedOut = false;
          const onParentAbort = () => deviceController.abort();
          controller.signal.addEventListener('abort', onParentAbort, { once: true });
          const timer = window.setTimeout(() => { timedOut = true; deviceController.abort(); }, QUICK_QUERY_TIMEOUT_MS);
          try {
            const isCustom = categoryKey === 'custom_command';
            const resp = await fetch(
              isCustom ? `/api/devices/${device.id}/parsed-command` : `/api/devices/${device.id}/operational-data`,
              {
                method: 'POST', headers: getTokenHeaders(true), signal: deviceController.signal,
                body: JSON.stringify(isCustom ? { command: commands, name: label, auth_role: authRole } : { categories: [categoryKey], name: label, auth_role: authRole }),
              },
            );
            if (!resp.ok) {
              const errData = await resp.json().catch(() => ({}));
              const detail = errData.detail || errData.error || resp.statusText;
              results[idx] = { device, ok: false, error: typeof detail === 'string' ? detail : String(detail?.message || JSON.stringify(detail)) };
              continue;
            }
            results[idx] = { device, ok: true, data: await resp.json() };
          } catch (err: any) {
            results[idx] = {
              device, ok: false,
              error: timedOut ? (isZh ? '查询超时，设备未在规定时间内返回响应。' : 'Query timed out before the device responded.') : (err?.message || String(err)),
            };
          } finally { window.clearTimeout(timer); controller.signal.removeEventListener('abort', onParentAbort); }
        }
      };
      await Promise.all(Array.from({ length: Math.min(MAX_QUICK_QUERY_CONCURRENCY, runTargets.length) }, () => runWorker()));
      if (requestId !== quickQueryRunIdRef.current || controller.signal.aborted) return;

      let combinedRecords: any[] = [];
      let combinedOutput = '';
      let backendCmds: string[] = [];
      const backendErrors: Array<{ code?: string; message: string }> = [];
      const deviceResults: QuickQueryDeviceProvenance[] = [];
      let hasDeviceError = false;
      results.forEach((res) => {
        if (!res) return;
        const base = { device_id: String(res.device.id || ''), hostname: String(res.device.hostname || ''), ip_address: String(res.device.ip_address || ''), platform: String(res.device.platform || '') };
        if (!res.ok) {
          combinedOutput += `--- ${res.device.hostname} ---\nError: ${res.error}\n\n`;
          deviceResults.push({ ...base, request_status: 'failed', parse_status: 'request_failed', commands: [], count: 0, error_code: 'REQUEST_FAILED' });
          return;
        }
        const firstCat = Array.isArray(res.data?.categories) ? res.data.categories[0] : null;
        if (firstCat) {
          if (firstCat.parse_status === 'device_error') hasDeviceError = true;
          if (firstCat.error || firstCat.error_code) backendErrors.push({ code: firstCat.error_code ? String(firstCat.error_code) : undefined, message: String(firstCat.error || '') });
          if (Array.isArray(firstCat.commands) && firstCat.commands.length) backendCmds = [...backendCmds, ...firstCat.commands];
          if (Array.isArray(firstCat.records)) combinedRecords = [...combinedRecords, ...firstCat.records.map((rec: any) => ({ ...rec, Hostname: res.device.hostname, 'IP Address': res.device.ip_address }))];
        }
        const categoryRecords = Array.isArray(firstCat?.records) ? firstCat.records : [];
        const firstRawOutput = Array.isArray(firstCat?.raw_outputs) && firstCat.raw_outputs.length
          ? String(firstCat.raw_outputs.map((i: any) => String(i?.output || '')).filter(Boolean).join('\n'))
          : (typeof res.data?.raw_output === 'string' ? res.data.raw_output : undefined);
        deviceResults.push({
          ...base, request_status: firstCat?.success === false || res.data?.success === false ? 'failed' : 'success',
          parser: firstCat?.parser ? String(firstCat.parser) : undefined,
          parser_platform: firstCat?.parser_platform ? String(firstCat.parser_platform) : undefined,
          source: firstCat?.source ? String(firstCat.source) : undefined,
          command_source: firstCat?.command_source ? String(firstCat.command_source) : undefined,
          adapter: firstCat?.adapter,
          template: firstCat?.template ? String(firstCat.template) : undefined,
          template_source: firstCat?.template_source ? String(firstCat.template_source) : undefined,
          template_action_code: firstCat?.template_action_code ? String(firstCat.template_action_code) : undefined,
          parser_selection: firstCat?.parser_selection ? String(firstCat.parser_selection) : undefined,
          parse_status: String(firstCat?.parse_status || 'unreported'),
          commands: Array.isArray(firstCat?.commands) ? firstCat.commands.map(String) : [],
          count: Number(firstCat?.count ?? categoryRecords.length ?? 0),
          error_code: firstCat?.error_code ? String(firstCat.error_code) : undefined,
          raw_output: firstRawOutput || undefined,
        });
        if (res.data) combinedOutput += `--- ${res.device.hostname} ---\n${formatQuickQueryRawOutput(res.data)}\n\n`;
      });
      skippedTargets.forEach(({ device, reason }) => {
        deviceResults.push({
          device_id: String(device.id || ''), hostname: String(device.hostname || ''), ip_address: String(device.ip_address || ''),
          platform: String(device.platform || ''), request_status: 'skipped', skip_reason: reason, parse_status: 'skipped_unsupported', commands: [], count: 0,
        });
        combinedOutput += `--- ${device.hostname} ---\n[${isZh ? '已跳过（不支持）' : 'Skipped (Unsupported)'}] ${reason}\n\n`;
      });
      const executed = deviceResults.filter((item) => item.request_status !== 'skipped');
      const summarizeProvenance = (field: keyof QuickQueryDeviceProvenance): unknown => {
        const values = executed.map((item) => item[field]);
        const present = values.filter((v) => v !== undefined && v !== null && v !== '');
        if (!present.length) return undefined;
        return new Set(present.map((v) => JSON.stringify(v))).size > 1 || values.some((v) => v === undefined || v === null || v === '') ? 'mixed' : present[0];
      };
      const summarizeText = (field: keyof QuickQueryDeviceProvenance): string | undefined => {
        const v = summarizeProvenance(field);
        return v === undefined || v === null ? undefined : (typeof v === 'string' ? v : JSON.stringify(v));
      };
      if (backendCmds.length) setQuickQueryCommands([...new Set(backendCmds)]);
      const mixed = [summarizeText('parser'), summarizeText('parser_platform'), summarizeText('template'), summarizeText('template_source')].includes('mixed');
      setQuickQueryStructured({
        device: { hostname: runTargets.length === 1 && !skippedTargets.length ? runTargets[0].hostname : (isZh ? '多选聚合' : 'Aggregate'), platform: runTargets.length === 1 ? runTargets[0].platform : 'mixed' },
        categories: [{
          name: categoryKey, action_code: options?.actionCode,
          parser: mixed ? 'mixed' : (summarizeText('parser') || (operationalCategory ? 'platform-registry' : 'platform-parser')),
          parser_platform: summarizeText('parser_platform'), count: combinedRecords.length, records: combinedRecords,
          parse_status: summarizeText('parse_status') || 'unreported', source: summarizeText('source'),
          command_source: summarizeText('command_source'), adapter: summarizeProvenance('adapter'),
          template: summarizeText('template'), template_source: summarizeText('template_source'),
          template_action_code: summarizeText('template_action_code'), parser_selection: summarizeText('parser_selection'),
          skipped_count: skippedTargets.length, errors: backendErrors, error_code: backendErrors[0]?.code, error: backendErrors[0]?.message || undefined,
        }],
        device_results: deviceResults,
      });
      setQuickQueryOutput(combinedOutput);
      setQuickQueryView(combinedRecords.length > 0 ? 'table' : 'terminal');
      options?.onComplete?.({ hasDeviceError });
    } catch (e: any) {
      if (requestId !== quickQueryRunIdRef.current) return;
      if (controller.signal.aborted) {
        setQuickQueryOutput(isZh ? '查询超时，设备未在规定时间内返回响应。' : 'Query timed out before the device responded.');
        showToast(isZh ? '查询超时，已停止等待设备响应' : 'Query timed out while waiting for the device', 'error');
        return;
      }
      setQuickQueryOutput(`Error: ${e.message || e}`);
    } finally {
      if (requestId === quickQueryRunIdRef.current) { quickQueryAbortRef.current = null; setQuickQueryRunning(false); }
    }
  }, [selectedDevice, batchMode, selectedBatchDevices, isZh, showToast, formatQuickQueryRawOutput, beginQuickQueryState]);

  const handleRerun = useCallback(async (execution: any) => {
    const applyTargets = (devIds: string[]) => {
      if (devIds.length > 1) { setBatchMode(true); setBatchDeviceIds(devIds); }
      else if (devIds.length === 1) {
        setBatchMode(false);
        const devObj = devices.find((d) => d.id === devIds[0]);
        if (devObj) setSelectedDevice(devObj); else setBatchDeviceIds(devIds);
      } else { setBatchMode(false); }
    };
    try {
      const resp = await fetch(`/api/playbooks/${execution.id}/full`, { headers: authHeaders() });
      if (!resp.ok) throw new Error('Fetch failed');
      const full = await resp.json();
      const devIds = Array.isArray(full.device_ids) ? full.device_ids : [];
      setCustomCommand(''); setSelectedScenario(null); setPlaybookVars({}); setPlaybookDeviceIds([]); setBatchDeviceIds([]);
      if (full.scenario_id === 'custom' || full.scenario_id === 'instant') {
        setCustomCommand((full.phases?.execute?.commands || []).join('\n'));
        applyTargets(devIds);
        if (typeof navigate === 'function') navigate('/automation/execute');
      } else {
        const scenarioObj = scenarios.find((s) => s.id === full.scenario_id || s.name === full.scenario_name);
        if (scenarioObj) {
          handleSelectPlaybookScenario(scenarioObj); setPlaybookVars(full.variables || {}); setPlaybookDeviceIds(devIds);
          applyTargets(devIds);
          if (typeof navigate === 'function') navigate('/automation/execute');
        } else { showToast(isZh ? '未找到对应的场景模板' : 'Scenario template not found', 'error'); }
      }
      showToast(isZh ? '已填入历史执行配置，您可以修改参数或目标设备后重新执行' : 'History config pre-filled. You can modify parameters or devices before rerunning.', 'success');
    } catch (err) {
      console.error('Rerun failed:', err);
      showToast(isZh ? '加载历史记录失败' : 'Failed to load historical record', 'error');
    }
  }, [navigate, isZh, showToast, scenarios, devices, handleSelectPlaybookScenario, setSelectedDevice]);

  const handleSaveQuickQuery = () => {
    const label = quickQuerySaveLabel.trim();
    if (!label) { showToast(isZh ? '请输入查询名称' : 'Please enter a name for the query', 'error'); return; }
    if (!customCommand.trim()) { showToast(isZh ? '命令内容不能为空' : 'Command content cannot be empty', 'error'); return; }
    try {
      const list = readStoredArray('quickQuerySaved');
      if (list.some((item: any) => item.label === label)) {
        showToast(isZh ? '该查询名称已存在，请使用唯一名称' : 'This query name already exists. Please use a unique name.', 'error');
        return;
      }
      list.push({ icon: '⭐', label, labelEn: label, cmds: customCommand.trim() });
      localStorage.setItem('quickQuerySaved', JSON.stringify(list));
      setSavedQueries(list);
      showToast(isZh ? '已成功保存到快捷查询，您可以在自动化页面查看' : 'Saved to Quick Query. You can find it on the Automation page.', 'success');
      setSaveQuickQueryModalOpen(false); setQuickQuerySaveLabel('');
    } catch { showToast(isZh ? '保存失败' : 'Failed to save', 'error'); }
  };

  return {
    jobs, setJobs, scheduledTasks, setScheduledTasks, scenarios, platforms, playbookExecutions,
    selectedScenario, setSelectedScenario, playbookVars, setPlaybookVars, playbookDeviceIds, setPlaybookDeviceIds,
    playbookPlatform, setPlaybookPlatform, playbookDryRun, setPlaybookDryRun, playbookConcurrency, setPlaybookConcurrency,
    playbookPreview, setPlaybookPreview, quickPlaybookScenario, setQuickPlaybookScenario, quickPlaybookVars, setQuickPlaybookVars,
    quickPlaybookPlatform, setQuickPlaybookPlatform, quickPlaybookDryRun, setQuickPlaybookDryRun,
    quickPlaybookConcurrency, setQuickPlaybookConcurrency, scripts, setScripts, selectedScript, setSelectedScript,
    selectedAutomationTemplate, setSelectedAutomationTemplate, editedScriptContent, setEditedScriptContent,
    customCommand, setCustomCommand, onCustomCommandChange, scriptParams, setScriptParams,
    commandFavorites, setCommandFavorites, showFavorites, setShowFavorites, commandHistory, setCommandHistory,
    scriptVars, setScriptVars, batchMode, setBatchMode, batchDeviceIds, setBatchDeviceIds,
    selectedBatchDevices, rememberedBatchDevices, rememberBatchDevice, batchResults, setBatchResults,
    isBatchRunning, setIsBatchRunning, dryRun, setDryRun, quickQueryOutput, setQuickQueryOutput,
    quickQueryRunning, setQuickQueryRunning, quickQueryLabel, setQuickQueryLabel, quickQueryStructured, setQuickQueryStructured,
    quickQueryView, setQuickQueryView, quickQueryMaximized, setQuickQueryMaximized, quickQueryCommands, setQuickQueryCommands,
    changeTicket, setChangeTicket, selectedJob, setSelectedJob, showCustomCommandModal, setShowCustomCommandModal,
    showCmdPreviewModal, setShowCmdPreviewModal, isAutomationTaskRunning, setIsAutomationTaskRunning,
    showDiff, setShowDiff, currentDiff, setCurrentDiff, customCommandVars, applyScriptVars, formatQuickQueryRawOutput,
    getQuickQueryCommands, runTask, runParsedCustomCommand, rollback, runBatchTask, saveFavorite, isFavorited,
    closeCustomCommandModal, submitCustomCommand, handleSelectPlaybookScenario, handlePlaybookPlatformChange,
    handlePlaybookVariableChange, handleTogglePlaybookDevice, sanitizeExportName, getQuickQueryStructuredTable,
    exportQuickQueryTable, runQuickQuery, handleToggleBatchMode, handleToggleBatchDevice, handleResetQuickQuery,
    handleSelectAutomationDevice, handleClearQuickScenario, handleResetQuickExecutionState,
    quickPlaybookPreview, setQuickPlaybookPreview, quickRiskConfirmed, setQuickRiskConfirmed,
    isQuickPlaybookRunning, setIsQuickPlaybookRunning, quickExecutionResult, setQuickExecutionResult,
    wsMessages, setWsMessages, deviceStatusMap, setDeviceStatusMap, wsCompleteMsg, setWsCompleteMsg,
    activeExecutionId, setActiveExecutionId, quickQueryTable, executionStatus, setExecutionStatus,
    quickTargetDevices, quickDetectedPlatforms, quickHasMixedPlatforms, quickDetectedPlatform,
    quickScenarioSupportsDetectedPlatform, quickAutoPlatform, quickPlatformMismatch, hasQuickTargets,
    quickMissingRequiredFields, automationSearch, setAutomationSearch, handleAutomationSearch,
    scenarioSearch, setScenarioSearch, handleScenarioSearch, filteredScenarios,
    loadScenarios, loadPlaybookHistory, loadJobs, loadUpcomingTasks,
    runPlaybook, openQuickPlaybookModal, loadQuickPlaybookPreview, previewPlaybook,
    resetAutomationSubmenuState, executePlaybook, runQuickPlaybook, handleClearSelection,
    playbookHistoryPageSize, setPlaybookHistoryPageSize, extractVars, splitLines,
    saveQuickQueryModalOpen, setSaveQuickQueryModalOpen, quickQuerySaveLabel, setQuickQuerySaveLabel,
    savedQueries, handleSaveQuickQuery, handleRerun,
  };
};
