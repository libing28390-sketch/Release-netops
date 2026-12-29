import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import {
  AlertTriangle, ArrowLeftRight, Boxes, CheckCircle2, ChevronLeft, ChevronRight, Clock, Database,
  Download, FileCheck2, FolderTree, GitBranch, Link2, Loader2, Maximize2, Minimize2,
  PanelRightClose, PanelRightOpen, RotateCcw, Search, Server, ShieldAlert, Tag, X, Zap,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { ActionButton } from '../components/ui/ActionIconButton';
import { TableExportMenu } from '../components/ui/TableExportMenu';
import type { DiffLine } from '../types';
import Pagination from '../components/Pagination';
import { apiRequest, authHeaders, buildQueryString } from '../api/http';
import { useApiQuery } from '../hooks/useApiQuery';
import { useIsMobile } from '../hooks/useIsMobile';
import { useSystem } from '../hooks/useSystem';
import { MobileBottomSheet } from '../components/ui/MobileBottomSheet';
import { MobileCard, MobileCardField, MobileCardList } from '../components/ui/MobileCardList';
import { fetchAllPaginatedItems } from '../utils/pagination';

interface DiffSnapshot {
  id: string; device_id?: string; hostname: string; ip_address?: string; timestamp: string;
  trigger?: string; content?: string; size?: number; vendor?: string; is_baseline?: number | boolean;
  integrity_status?: string; validation_status?: string; validation_message?: string; config_type?: string;
  collection_source?: string; collection_task_id?: string; change_ticket_id?: string; line_count?: number;
}
interface DiffRenderEntry { line: DiffLine; originalIndex: number }
interface FullSideBySideRow { originalIndex: number; rowType: 'context' | 'add' | 'remove'; leftLine: number | null; rightLine: number | null; leftContent: string; rightContent: string }
interface DiffChangeBlock { startChangeIdx: number; endChangeIdx: number; label: string }
interface BackupDevice { id: string; hostname: string; ip_address: string; platform: string; status: string; backup_count: number; latest_backup: string; site_id?: string; site_name?: string; site_code?: string; asset_type?: string; device_category?: string; device_role?: string }
interface DeviceScopeTreeNode { id: string; kind: 'root' | 'site' | 'type' | 'category' | 'role'; label: string; count: number; branch: { site_id?: string; asset_type?: string; device_category?: string; device_role?: string }; children: DeviceScopeTreeNode[] }
interface StructuredObjectChange { id: string; object_type: string; object_name: string; module: string; change_type: 'added' | 'deleted' | 'modified'; before_lines: string[]; after_lines: string[]; field_changes: Array<{ field: string; before: unknown; after: unknown }>; risk_level: string; risk_reason: string; potential_impact: string; requires_secondary_approval: boolean; requires_mfa: boolean }
interface StructuredRisk { rule_id: string; severity: string; message: string; potential_impact: string; object_type: string; object_name: string; requires_secondary_approval: boolean; requires_mfa: boolean }
interface StructuredAnalysis {
  device: BackupDevice & { vendor?: string; role?: string; site?: string };
  snapshot_a: DiffSnapshot; snapshot_b: DiffSnapshot; direction: string; direction_reversed: boolean;
  validation: { a: { status: string; valid_for_auto_compare: boolean; issues: Array<{ message: string }> }; b: { status: string; valid_for_auto_compare: boolean; issues: Array<{ message: string }> } };
  summary: { added_lines: number; removed_lines: number; changed_objects: number; affected_modules: number; high_risk_changes: number; module_counts: Record<string, number>; object_counts: Record<string, number>; risk_counts: Record<string, number> };
  objects: StructuredObjectChange[]; risks: StructuredRisk[];
  compliance: { compliant_count: number; noncompliant_count: number; compliance_rate: number; findings: Array<{ rule_id: string; name: string; status: string; severity: string; observed_count: number; expected_count: number; remediation: string }> };
  source_correlation: { correlations: Array<{ source_type: string; source_id: string; label: string; status: string; actor: string; timestamp: string }>; out_of_band_suspected: boolean; message: string };
  running_startup_sync: boolean | null; requires_secondary_approval: boolean; requires_mfa: boolean; cache: { hit: boolean; key: string };
}
interface RollbackPlan { mode: string; plan_id: string; line_count: number; executable: boolean; requires_change_order: boolean; requires_mfa: boolean; requires_pre_restore_backup: boolean; requires_rollback_timer: boolean; blockers: string[]; warning?: string }

interface ConfigDiffViewTabProps {
  t: (key: string) => string; language: string; activeDiffLines: DiffLine[]; activeChangeLineIndexes: number[];
  diffFocusChangeIdx: number; diffOnlyChanges: boolean; diffShowFullBoth: boolean; diffMode: 'normalized' | 'raw';
  renderedDiffLines: DiffRenderEntry[]; fullSideBySideRows: FullSideBySideRow[]; diffChangeBlocks: DiffChangeBlock[];
  filteredDiffChangeBlocks: DiffChangeBlock[]; diffBlockQuery: string;
  diffLineRefs: React.MutableRefObject<Record<number, HTMLDivElement | null>>;
  configDiffLeft: DiffSnapshot | null; configDiffRight: DiffSnapshot | null;
  onReset: () => void; onSelectSnapshotPair: (leftId: string, rightId: string) => Promise<void> | void;
  onJumpToDiff: (direction: 'prev' | 'next') => void; onToggleOnlyChanges: () => void; onToggleFullBoth: () => void;
  onDiffModeChange: (mode: 'normalized' | 'raw') => void; onDiffBlockQueryChange: (value: string) => void;
  onToggleQuickKeyword: (keyword: string) => void; onFocusDiffChangeAt: (changeIdx: number) => void;
  preSelectedDeviceId?: string;
}

const parseIsoDate = (ts?: string | null): Date | null => {
  if (!ts) return null;
  let s = String(ts).trim();
  if (!s) return null;
  if (s.includes('T') && !s.endsWith('Z') && !/[+-]\d{2}:?\d{2}$/.test(s)) s += 'Z';
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? null : d;
};
const formatSize = (size?: number) => (!size ? '' : size >= 1048576 ? `${(size / 1048576).toFixed(1)} MB` : size >= 1024 ? `${(size / 1024).toFixed(1)} KB` : `${size} B`);
const FONT_CONFIG = { xs: { cls: 'text-[11px] leading-5', h: 24 }, sm: { cls: 'text-[13px] leading-6', h: 28 }, base: { cls: 'text-[14px] leading-7', h: 32 } } as const;
const isValidRunningSnapshot = (s: DiffSnapshot): boolean =>
  !['invalid', 'corrupt'].includes(String(s.integrity_status || '').toLowerCase())
  && !['invalid', 'empty', 'command_error', 'permission_denied', 'connection_interrupted'].includes(String(s.validation_status || '').toLowerCase())
  && (s.config_type || 'running') === 'running';

const ConfigDiffViewTab: React.FC<ConfigDiffViewTabProps> = ({
  language, activeChangeLineIndexes, diffFocusChangeIdx, diffOnlyChanges, diffShowFullBoth, diffMode,
  renderedDiffLines, fullSideBySideRows, diffChangeBlocks, filteredDiffChangeBlocks, diffBlockQuery, diffLineRefs,
  configDiffLeft, configDiffRight, onReset, onSelectSnapshotPair, onJumpToDiff, onToggleOnlyChanges, onToggleFullBoth,
  onDiffModeChange, onDiffBlockQueryChange, onToggleQuickKeyword, onFocusDiffChangeAt, preSelectedDeviceId,
}) => {
  const zh = language === 'zh';
  const L = <T,>(a: T, b: T): T => (zh ? a : b);
  const isMobile = useIsMobile();
  const navigate = useNavigate();
  const { hasModule } = useSystem();
  const automationAllowed = hasModule('automation');
  const safeFocusIdx = activeChangeLineIndexes.length === 0 ? 0 : Math.min(diffFocusChangeIdx, activeChangeLineIndexes.length - 1);
  const focusedLineIndex = activeChangeLineIndexes[safeFocusIdx];
  const [deviceSearch, setDeviceSearch] = useState('');
  const [deviceSearchDraft, setDeviceSearchDraft] = useState('');
  const [devPage, setDevPage] = useState(1);
  const [devPageSize, setDevPageSize] = useState(10);
  const [selectedDevice, setSelectedDevice] = useState<BackupDevice | null>(null);
  const [expandedDeviceTree, setExpandedDeviceTree] = useState<Set<string>>(() => new Set(['root']));
  const [deviceTreeCollapsed, setDeviceTreeCollapsed] = useState(false);
  const [mobileAssetSheetOpen, setMobileAssetSheetOpen] = useState(false);
  const [mobileDiffLayout, setMobileDiffLayout] = useState<'unified' | 'split'>('unified');
  const [deviceBranch, setDeviceBranch] = useState<DeviceScopeTreeNode['branch']>({});
  const [snapshots, setSnapshots] = useState<DiffSnapshot[]>([]);
  const [snapshotsLoading, setSnapshotsLoading] = useState(false);
  const [pickLeft, setPickLeft] = useState<string | null>(null);
  const [pickRight, setPickRight] = useState<string | null>(null);
  const [baselineSaving, setBaselineSaving] = useState('');
  const [analysis, setAnalysis] = useState<StructuredAnalysis | null>(null);
  const [analysisLoading, setAnalysisLoading] = useState(false);
  const [analysisError, setAnalysisError] = useState('');
  const [analysisView, setAnalysisView] = useState<'text' | 'objects' | 'risks'>('objects');
  const [objectFilter, setObjectFilter] = useState('all');
  const [riskFilter, setRiskFilter] = useState('all');
  const [exporting, setExporting] = useState('');
  const [confirming, setConfirming] = useState(false);
  const [confirmNotice, setConfirmNotice] = useState('');
  const [rollbackPlan, setRollbackPlan] = useState<RollbackPlan | null>(null);
  const [rollbackLoading, setRollbackLoading] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [changeMapVisible, setChangeMapVisible] = useState(true);
  const [fontSize, setFontSize] = useState<'xs' | 'sm' | 'base'>('xs');
  const [wrapLines, setWrapLines] = useState(false);
  const snapshotsAbortRef = useRef<AbortController | null>(null);
  const snapshotsSeqRef = useRef(0);
  const analysisAbortRef = useRef<AbortController | null>(null);
  const analysisSeqRef = useRef(0);
  const confirmTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => {
    snapshotsAbortRef.current?.abort();
    analysisAbortRef.current?.abort();
    if (confirmTimerRef.current) clearTimeout(confirmTimerRef.current);
  }, []);

  const devicesUrl = useMemo(() => `/api/configs/devices-with-backups${buildQueryString({
    page: devPage, page_size: devPageSize, search: deviceSearch.trim() || undefined, ...deviceBranch,
  })}`, [devPage, devPageSize, deviceSearch, deviceBranch]);
  const devicesQuery = useApiQuery<{ items?: BackupDevice[]; total?: number; tree?: DeviceScopeTreeNode[] }>( devicesUrl, { keepPreviousData: true, staleTimeMs: 15_000 }, );
  const devices = devicesQuery.data?.items || [];
  const devicesTotal = devicesQuery.data?.total || 0;
  const deviceScopeTree = devicesQuery.data?.tree || [];
  const devicesLoading = devicesQuery.isFetching && devices.length === 0;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape' && isFullscreen) setIsFullscreen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [isFullscreen]);
  const loadSnapshots = useCallback(async (deviceId: string, autoCompare = false) => {
    snapshotsAbortRef.current?.abort();
    const ctrl = new AbortController();
    snapshotsAbortRef.current = ctrl;
    const seq = ++snapshotsSeqRef.current;
    setSnapshotsLoading(true);
    try {
      const data = await apiRequest<DiffSnapshot[]>(
        `/api/configs/devices/${encodeURIComponent(deviceId)}/snapshots`,
        { signal: ctrl.signal },
      );
      if (ctrl.signal.aborted || seq !== snapshotsSeqRef.current) return;
      const sorted = data.sort((a, b) => b.timestamp.localeCompare(a.timestamp));
      setSnapshots(sorted);
      const valid = sorted.filter(isValidRunningSnapshot);
      if (valid.length >= 2) {
        setPickLeft(valid[1].id); setPickRight(valid[0].id);
        if (autoCompare) await onSelectSnapshotPair(valid[1].id, valid[0].id);
      } else if (valid.length === 1) {
        setPickRight(valid[0].id);
      }
    } catch (err) {
      if (ctrl.signal.aborted || seq !== snapshotsSeqRef.current) return;
      setAnalysisError(err instanceof Error ? err.message : L('快照加载失败', 'Failed to load snapshots'));
    } finally {
      if (seq === snapshotsSeqRef.current) setSnapshotsLoading(false);
    }
  }, [onSelectSnapshotPair, zh]);
  const validRunningSnapshots = useMemo(() => snapshots.filter(isValidRunningSnapshot), [snapshots]);
  const handleSelectDevice = useCallback((dev: BackupDevice, autoCompare = false) => {
    setSelectedDevice(dev); setPickLeft(null); setPickRight(null); setAnalysis(null); setAnalysisError(''); setConfirmNotice(''); setRollbackPlan(null);
    onReset(); void loadSnapshots(dev.id, autoCompare);
  }, [loadSnapshots, onReset]);
  useEffect(() => {
    if (preSelectedDeviceId && devices.length > 0 && !selectedDevice) {
      const found = devices.find((d) => d.id === preSelectedDeviceId);
      if (found) handleSelectDevice(found);
    }
  }, [preSelectedDeviceId, devices, selectedDevice, handleSelectDevice]);
  const handleBackToDevices = () => {
    snapshotsAbortRef.current?.abort();
    analysisAbortRef.current?.abort();
    snapshotsSeqRef.current += 1;
    analysisSeqRef.current += 1;
    setSelectedDevice(null); setSnapshots([]); setPickLeft(null); setPickRight(null); setAnalysis(null); setAnalysisError(''); setConfirmNotice(''); setRollbackPlan(null); onReset();
  };
  const handlePickSnapshot = (side: 'left' | 'right', snapId: string) => {
    if (side === 'left') { setPickLeft(snapId); if (pickRight === snapId) setPickRight(null); }
    else { setPickRight(snapId); if (pickLeft === snapId) setPickLeft(null); }
  };
  const handleSmartPick = (snapId: string) => {
    if (!pickLeft) setPickLeft(snapId);
    else if (pickLeft === snapId) setPickLeft(null);
    else if (!pickRight) setPickRight(snapId);
    else if (pickRight === snapId) setPickRight(null);
    else setPickRight(snapId);
  };
  const analysisDeviceId = selectedDevice?.id || configDiffLeft?.device_id || configDiffRight?.device_id || '';
  const handleSetBaseline = async (snapshotId: string) => {
    if (!analysisDeviceId) return;
    if (!automationAllowed) {
      setAnalysisError(L('设置配置基线需要自动化模块授权', 'Setting a config baseline requires the Automation module'));
      return;
    }
    setBaselineSaving(snapshotId);
    setAnalysisError('');
    try {
      await apiRequest(`/api/config-drift/device/${encodeURIComponent(analysisDeviceId)}/baseline`, {
        method: 'PUT', body: JSON.stringify({ snapshot_id: snapshotId, description: L('从配置对比页面设为基准', 'Designated from config comparison') }),
      });
      setPickLeft(snapshotId);
      if (selectedDevice?.id === analysisDeviceId) {
        await loadSnapshots(analysisDeviceId);
      }
    } catch (err) {
      setAnalysisError(err instanceof Error ? err.message : L('设置配置基线失败', 'Failed to set config baseline'));
    } finally { setBaselineSaving(''); }
  };
  const loadStructuredAnalysis = useCallback(async (forceRefresh = false) => {
    if (!analysisDeviceId || !configDiffLeft?.id || !configDiffRight?.id) return;
    analysisAbortRef.current?.abort();
    const ctrl = new AbortController();
    analysisAbortRef.current = ctrl;
    const seq = ++analysisSeqRef.current;
    setAnalysisLoading(true); setAnalysisError('');
    try {
      const result = await apiRequest<StructuredAnalysis>('/api/config-diff/analysis', {
        method: 'POST',
        signal: ctrl.signal,
        body: JSON.stringify({ device_id: analysisDeviceId, snapshot_a_id: configDiffLeft.id, snapshot_b_id: configDiffRight.id, mode: diffMode, force_refresh: forceRefresh }),
      });
      if (ctrl.signal.aborted || seq !== analysisSeqRef.current) return;
      setAnalysis(result); setRollbackPlan(null);
    } catch (err) {
      if (ctrl.signal.aborted || seq !== analysisSeqRef.current) return;
      setAnalysis(null); setAnalysisError(err instanceof Error ? err.message : L('结构化差异分析失败', 'Structured analysis failed'));
    } finally {
      if (seq === analysisSeqRef.current) setAnalysisLoading(false);
    }
  }, [analysisDeviceId, configDiffLeft?.id, configDiffRight?.id, diffMode, zh]);
  useEffect(() => {
    setConfirmNotice('');
    if (configDiffLeft && configDiffRight) void loadStructuredAnalysis(false);
    else {
      analysisAbortRef.current?.abort();
      analysisSeqRef.current += 1;
      setAnalysis(null);
      setAnalysisError('');
    }
  }, [configDiffLeft, configDiffRight, loadStructuredAnalysis]);
  const exportAnalysis = useCallback(async (format: 'markdown' | 'html' | 'json') => {
    if (!analysisDeviceId || !configDiffLeft?.id || !configDiffRight?.id) return;
    setExporting(format);
    try {
      const res = await fetch(`/api/config-diff/export?format=${format}`, {
        method: 'POST', headers: authHeaders(true),
        body: JSON.stringify({ device_id: analysisDeviceId, snapshot_a_id: configDiffLeft.id, snapshot_b_id: configDiffRight.id, mode: diffMode }),
      });
      if (!res.ok) { const p = await res.json().catch(() => ({})); throw new Error(p.detail || `HTTP ${res.status}`); }
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement('a'); a.href = url; a.download = `config-diff-${new Date().toISOString().slice(0, 10)}.${format === 'markdown' ? 'md' : format}`;
      document.body.appendChild(a); a.click(); a.remove(); URL.revokeObjectURL(url);
    } catch (err) { setAnalysisError(err instanceof Error ? err.message : L('差异报告导出失败', 'Failed to export report')); }
    finally { setExporting(''); }
  }, [analysisDeviceId, configDiffLeft?.id, configDiffRight?.id, diffMode, zh]);
  const confirmAnalysis = useCallback(async () => {
    if (!analysisDeviceId || !configDiffLeft?.id || !configDiffRight?.id) return;
    setConfirming(true);
    setAnalysisError('');
    try {
      await apiRequest('/api/config-diff/confirm', {
        method: 'POST', body: JSON.stringify({ device_id: analysisDeviceId, snapshot_a_id: configDiffLeft.id, snapshot_b_id: configDiffRight.id, status: 'confirmed', note: L('在配置差异分析页面确认', 'Confirmed in configuration diff analysis') }),
      });
      setConfirmNotice(L('差异分析结果已确认并记录审计日志', 'Diff analysis confirmed and recorded'));
      if (confirmTimerRef.current) clearTimeout(confirmTimerRef.current);
      confirmTimerRef.current = setTimeout(() => setConfirmNotice(''), 4000);
    } catch (err) { setAnalysisError(err instanceof Error ? err.message : L('确认失败', 'Confirmation failed')); }
    finally { setConfirming(false); }
  }, [analysisDeviceId, configDiffLeft?.id, configDiffRight?.id, zh]);
  const prepareRollback = useCallback(async () => {
    if (!analysisDeviceId || !configDiffLeft?.id) return;
    if (!automationAllowed) {
      setAnalysisError(L('生成回滚预案/执行恢复需要自动化模块授权，基础配置仅支持查看差异', 'Rollback planning requires the Automation module; basic config is diff-view only'));
      return;
    }
    setRollbackLoading(true);
    try {
      setRollbackPlan(await apiRequest<RollbackPlan>('/api/config-drift/rollback-preview', {
        method: 'POST', body: JSON.stringify({ device_id: analysisDeviceId, snapshot_id: configDiffLeft.id, selected_lines: [] }),
      }));
    } catch (err) { setAnalysisError(err instanceof Error ? err.message : L('回滚方案预检失败', 'Rollback preflight failed')); }
    finally { setRollbackLoading(false); }
  }, [analysisDeviceId, automationAllowed, configDiffLeft?.id, zh]);
  const filteredObjects = useMemo(() => (analysis?.objects || []).filter((i) => objectFilter === 'all' || i.object_type === objectFilter), [analysis?.objects, objectFilter]);
  const filteredRisks = useMemo(() => (analysis?.risks || []).filter((i) => riskFilter === 'all' || i.severity === riskFilter), [analysis?.risks, riskFilter]);
  const formatTime = (ts: string) => { const d = parseIsoDate(ts); return d ? d.toLocaleString(zh ? 'zh-CN' : 'en-US', { hour12: false }) : (ts || '--'); };
  const timeSince = (ts: string) => {
    const d = parseIsoDate(ts); if (!d) return '';
    const hours = Math.floor((Date.now() - d.getTime()) / 3600000);
    if (hours < 1) return L('刚刚', 'Just now');
    if (hours < 24) return `${hours}h${L('前', ' ago')}`;
    const days = Math.floor(hours / 24);
    return days < 30 ? `${days}${L('天前', 'd ago')}` : `${Math.floor(days / 30)}${L('月前', 'mo ago')}`;
  };
  const exportBackupDevices = useCallback(async () => {
    const params = new URLSearchParams();
    if (deviceSearch.trim()) params.set('search', deviceSearch.trim());
    Object.entries(deviceBranch).forEach(([k, v]) => { if (v) params.set(k, v); });
    const allDevices = await fetchAllPaginatedItems<BackupDevice>('/api/configs/devices-with-backups', params);
    return {
      headers: [L('设备名称', 'Device Name'), 'IP', L('平台', 'Platform'), L('状态', 'Status'), L('快照数', 'Snapshots'), L('最后备份', 'Last Backup')],
      rows: allDevices.map((d) => [d.hostname || '--', d.ip_address || '--', d.platform || '--', d.status === 'online' ? L('在线', 'Online') : L('离线', 'Offline'), d.backup_count, timeSince(d.latest_backup) || '--']),
    };
  }, [deviceSearch, deviceBranch, zh]);
  // ── 100x Virtualized Diff Viewport (@tanstack/react-virtual) ──
  const effectiveShowSplit = isMobile ? mobileDiffLayout === 'split' : diffShowFullBoth;
  const unifiedDiffEntries = useMemo<DiffRenderEntry[]>(() => {
    if (renderedDiffLines.length > 0) return renderedDiffLines;
    return fullSideBySideRows.map((row) => ({
      originalIndex: row.originalIndex,
      line: {
        type: row.rowType,
        content: row.rowType === 'remove' ? row.leftContent : row.rightContent,
        lineA: row.leftLine ?? undefined,
        lineB: row.rightLine ?? undefined,
      },
    }));
  }, [renderedDiffLines, fullSideBySideRows]);
  const diffScrollRef = useRef<HTMLDivElement | null>(null);
  const diffRowCount = effectiveShowSplit ? fullSideBySideRows.length : unifiedDiffEntries.length;
  const diffVirtualizer = useVirtualizer({ count: diffRowCount, getScrollElement: () => diffScrollRef.current, estimateSize: () => FONT_CONFIG[fontSize].h, overscan: 20, });
  useEffect(() => {
    diffVirtualizer.measure?.();
  }, [fontSize, wrapLines, diffVirtualizer]);
  useEffect(() => {
    if (analysisView !== 'text' || focusedLineIndex === undefined) return;
    const targetIdx = effectiveShowSplit
      ? fullSideBySideRows.findIndex((r) => r.originalIndex === focusedLineIndex)
      : unifiedDiffEntries.findIndex((r) => r.originalIndex === focusedLineIndex);
    if (targetIdx >= 0) diffVirtualizer.scrollToIndex(targetIdx, { align: 'center' });
  }, [analysisView, focusedLineIndex, effectiveShowSplit, fullSideBySideRows, unifiedDiffEntries, diffVirtualizer]);
  const showDiffViewer = Boolean(configDiffLeft && configDiffRight);
  const scopeLabels: Record<string, string> = {
    network_device: L('网络设备', 'Network devices'), server: L('服务器', 'Servers'), other: L('其他资产', 'Other assets'),
    router: L('路由器', 'Routers'), switch: L('交换机', 'Switches'), firewall: L('防火墙', 'Firewalls'),
    load_balancer: L('负载均衡', 'Load balancers'), unassigned: L('未分配', 'Unassigned'),
  };
  const renderDeviceScopeNode = (node: DeviceScopeTreeNode, depth = 0): React.ReactNode => {
    const expanded = expandedDeviceTree.has(node.id);
    const selected = JSON.stringify(deviceBranch) === JSON.stringify(node.branch || {});
    const Icon = node.kind === 'root' ? Database : node.kind === 'site' ? FolderTree : node.kind === 'type' ? Server : node.kind === 'category' ? Boxes : Tag;
    return (
      <div key={node.id}>
        <div className={`group flex items-center gap-1.5 rounded-lg px-2 py-2 text-xs ${selected ? 'bg-cyan-50 text-cyan-800' : 'text-slate-600 hover:bg-slate-50'}`} style={{ paddingLeft: `${8 + depth * 13}px` }}>
          {node.children.length > 0 ? (
            <button type="button" onClick={() => setExpandedDeviceTree((c) => { const n = new Set(c); n.has(node.id) ? n.delete(node.id) : n.add(node.id); return n; })} className="shrink-0 text-slate-400" aria-label={expanded ? 'Collapse' : 'Expand'}>
              <ChevronRight size={14} className={expanded ? 'rotate-90 transition-transform' : 'transition-transform'} />
            </button>
          ) : <span className="w-[14px]" />}
          <button type="button" onClick={() => { setDeviceBranch(node.branch || {}); setDevPage(1); if (isMobile) setMobileAssetSheetOpen(false); }} className="flex min-w-0 flex-1 items-center gap-2 text-left">
            <Icon size={14} className={node.kind === 'site' ? 'text-cyan-600' : node.kind === 'type' ? 'text-indigo-500' : 'text-slate-400'} />
            <span className="truncate">{node.kind === 'root' ? L('全部资产', 'All assets') : (scopeLabels[node.label] || node.label)}</span>
            <span className="ml-auto rounded-full bg-slate-100 px-1.5 py-0.5 text-[10px] tabular-nums text-slate-500">{node.count}</span>
          </button>
        </div>
        {expanded && node.children.map((child) => renderDeviceScopeNode(child, depth + 1))}
      </div>
    );
  };
  return (
    <div className="h-full flex flex-col overflow-hidden">
      <div className="flex-1 overflow-hidden p-1.5 sm:p-2.5 flex flex-col">
        <div className="flex-1 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs flex flex-col">
          {analysisError && (
            <div role="alert" className="flex shrink-0 items-center gap-2 border-b border-rose-100 bg-rose-50 px-3 py-1.5 font-sans text-[11px] text-rose-700">
              <AlertTriangle size={13} className="shrink-0" /><span className="flex-1">{analysisError}</span>
              {showDiffViewer && <button type="button" onClick={() => void loadStructuredAnalysis(true)} className="font-bold underline">{L('重试', 'Retry')}</button>}
              <button type="button" onClick={() => setAnalysisError('')} aria-label={L('关闭错误提示', 'Dismiss error')}><X size={12} /></button>
            </div>
          )}
          {confirmNotice && (
            <div role="status" className="flex shrink-0 items-center gap-2 border-b border-emerald-100 bg-emerald-50 px-3 py-1.5 font-sans text-[11px] text-emerald-700">
              <CheckCircle2 size={13} className="shrink-0" /><span className="flex-1">{confirmNotice}</span>
              <button type="button" onClick={() => setConfirmNotice('')} aria-label={L('关闭提示', 'Dismiss notice')}><X size={12} /></button>
            </div>
          )}
          {!showDiffViewer && (
            <div className="flex-1 overflow-auto">
              {!selectedDevice ? (
                <div className="flex flex-col h-full bg-[#f7fbfc]">
                  <div className="flex min-h-11 flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-white px-3 py-2 text-xs shrink-0 md:h-11 md:flex-nowrap md:gap-3 md:px-4 md:py-0">
                    <div className="flex items-center gap-2 min-w-0">
                      <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-cyan-50 text-cyan-700"><Server size={14} /></div>
                      <span className="truncate font-sans text-xs font-black text-[#123b50]">{L('选择审计设备', 'Select Device')}</span>
                      <span className="shrink-0 rounded-full bg-cyan-50 px-2 py-0.5 font-sans text-[10px] font-bold text-cyan-700 tabular-nums">{devicesTotal} {L('台设备', 'devices')}</span>
                    </div>
                    <div className="flex w-full items-center gap-2 md:w-auto">
                      {isMobile && (
                        <button
                          type="button"
                          onClick={() => setMobileAssetSheetOpen(true)}
                          className="inline-flex min-h-[36px] shrink-0 items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 text-[11px] font-bold text-slate-700 hover:bg-cyan-50 hover:text-cyan-700"
                          aria-label={L('打开资产分类', 'Open asset tree')}
                        >
                          <FolderTree size={13} className="text-cyan-600" />
                          <span>{L('分类', 'Tree')}</span>
                        </button>
                      )}
                      <div className="relative min-w-0 flex-1 md:w-72 md:flex-none">
                        <Search size={13} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400" />
                        <input type="text" value={deviceSearchDraft} onChange={(e) => setDeviceSearchDraft(e.target.value)}
                          onKeyDown={(e) => { if (e.key === 'Enter') { setDevPage(1); setDeviceSearch(deviceSearchDraft.trim()); } }}
                          placeholder={L('搜索主机名或 IP (回车)', 'Search hostname / IP (Enter)')}
                          className="min-h-[36px] w-full rounded-lg border border-slate-200 bg-slate-50 py-1 pl-8 pr-7 text-xs text-[#123b50] outline-none placeholder:text-slate-400 focus:border-cyan-300 focus:bg-white md:min-h-0" />
                        {deviceSearchDraft && (
                          <button onClick={() => { setDeviceSearchDraft(''); setDeviceSearch(''); setDevPage(1); }} aria-label={L('清空搜索', 'Clear search')} className="search-clear-button absolute right-2 top-1/2 -translate-y-1/2"><X size={12} /></button>
                        )}
                      </div>
                      <div className="hidden h-4 w-px bg-slate-200 md:block" />
                      <div className="inline-flex shrink-0 rounded-lg border border-slate-200 bg-slate-50 p-0.5 text-[9px]">
                        {(['normalized', 'raw'] as const).map((mode) => (
                          <button key={mode} type="button" onClick={() => onDiffModeChange(mode)} className={`rounded px-1.5 py-1 font-bold transition-colors md:py-0.5 ${diffMode === mode ? 'bg-[#123b50] text-white shadow-xs' : 'text-slate-500 hover:text-[#123b50]'}`}>
                            {mode === 'normalized' ? L('标准化', 'Norm') : L('原始', 'Raw')}
                          </button>
                        ))}
                      </div>
                    </div>
                  </div>
                  <div className="flex-1 min-h-0 overflow-hidden p-2 sm:p-2.5 flex gap-3">
                    {!isMobile && (
                      <aside className={`rounded-xl border border-slate-200 bg-white shadow-xs flex flex-col shrink-0 overflow-hidden transition-all ${deviceTreeCollapsed ? 'w-12' : 'w-64'}`}>
                        <div className="flex h-9 items-center justify-between border-b border-slate-100 px-3 shrink-0">
                          {!deviceTreeCollapsed && <span className="font-sans text-[11px] font-bold text-slate-700">{L('资产分类', 'Asset Tree')}</span>}
                          <button type="button" onClick={() => setDeviceTreeCollapsed((c) => !c)} className="rounded p-1 text-slate-400 hover:bg-cyan-50 hover:text-cyan-700 ml-auto" title={deviceTreeCollapsed ? L('展开资产树', 'Expand') : L('折叠资产树', 'Collapse')}>
                            {deviceTreeCollapsed ? <FolderTree size={14} /> : <ChevronRight size={14} className="rotate-180" />}
                          </button>
                        </div>
                        {!deviceTreeCollapsed && (
                          <div className="flex-1 overflow-y-auto p-1.5">
                            {deviceScopeTree.length ? deviceScopeTree.map((n) => renderDeviceScopeNode(n)) : <p className="py-8 text-center text-[10px] text-slate-400">{L('暂无分类', 'No categories')}</p>}
                          </div>
                        )}
                      </aside>
                    )}
                    {isMobile && (
                      <MobileBottomSheet
                        open={mobileAssetSheetOpen}
                        onClose={() => setMobileAssetSheetOpen(false)}
                        title={L('资产分类', 'Asset Tree')}
                        closeLabel={L('关闭', 'Close')}
                      >
                        {deviceScopeTree.length ? deviceScopeTree.map((n) => renderDeviceScopeNode(n)) : <p className="py-8 text-center text-xs text-slate-400">{L('暂无分类', 'No categories')}</p>}
                      </MobileBottomSheet>
                    )}
                    <div className="flex-1 min-h-0 flex flex-col rounded-xl border border-slate-200 bg-white shadow-xs overflow-hidden">
                      {!isMobile && (
                        <div className="grid grid-cols-[minmax(150px,1.4fr)_minmax(100px,.8fr)_minmax(120px,1fr)_80px_70px_120px_110px] items-center gap-x-3 px-4 py-2 bg-slate-50/90 text-[10px] font-bold uppercase tracking-wider text-slate-400 border-b border-slate-100 shrink-0">
                          <span>{L('设备名称', 'Device Name')}</span><span>IP</span><span>{L('平台', 'Platform')}</span><span>{L('状态', 'Status')}</span><span>{L('快照数', 'Snapshots')}</span><span>{L('最近备份', 'Last backup')}</span>
                          <span className="flex items-center justify-end gap-2">
                            <TableExportMenu filename="config-diff-device-backups" language={zh ? 'zh' : 'en'} disabled={devicesLoading || devices.length === 0} exportData={exportBackupDevices} />
                            <span>{L('操作', 'Actions')}</span>
                          </span>
                        </div>
                      )}
                      {isMobile && (
                        <div className="flex items-center justify-between border-b border-slate-100 bg-slate-50/90 px-3 py-2 text-[10px] font-bold uppercase tracking-wider text-slate-400 shrink-0">
                          <span>{L('设备列表', 'Devices')}</span>
                          <TableExportMenu filename="config-diff-device-backups" language={zh ? 'zh' : 'en'} disabled={devicesLoading || devices.length === 0} exportData={exportBackupDevices} />
                        </div>
                      )}
                      <div className="flex-1 overflow-y-auto">
                        {devicesQuery.error && (
                          <div role="alert" className="m-3 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                            <AlertTriangle size={14} /><span className="flex-1">{devicesQuery.error.message}</span>
                            <button type="button" onClick={() => void devicesQuery.refetch()} className="font-bold underline">{L('重试', 'Retry')}</button>
                          </div>
                        )}
                        {devicesLoading ? (
                          <div className="py-20 text-center text-xs text-slate-400 flex items-center justify-center gap-2"><RotateCcw size={14} className="animate-spin text-cyan-500" />{L('正在加载设备资产...', 'Loading devices...')}</div>
                        ) : devices.length === 0 ? (
                          <div className="py-20 text-center text-slate-400"><Database size={24} className="mx-auto mb-2 text-slate-300" /><p className="text-xs font-bold text-slate-600">{deviceSearch ? L('没有匹配的设备', 'No matching devices') : L('暂无配置备份', 'No config backups')}</p></div>
                        ) : isMobile ? (
                          <div className="p-2.5">
                            <MobileCardList>
                              {devices.map((dev) => {
                                const online = dev.status === 'online';
                                return (
                                  <MobileCard
                                    key={dev.id}
                                    onClick={() => handleSelectDevice(dev, false)}
                                    title={dev.hostname}
                                    subtitle={<span className="font-mono">{dev.ip_address || '--'}</span>}
                                    badge={
                                      <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-bold ${online ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'}`}>
                                        <span className={`h-1.5 w-1.5 rounded-full ${online ? 'bg-emerald-500' : 'bg-amber-400'}`} />
                                        {online ? L('在线', 'Online') : L('离线', 'Offline')}
                                      </span>
                                    }
                                    actions={
                                      <>
                                        {dev.backup_count >= 2 && (
                                          <button
                                            type="button"
                                            onClick={() => handleSelectDevice(dev, true)}
                                            className="inline-flex min-h-[36px] items-center gap-1 rounded-lg border border-cyan-200 bg-cyan-50 px-3 text-xs font-bold text-cyan-700"
                                          >
                                            <Zap size={12} />{L('对比最新', 'Compare')}
                                          </button>
                                        )}
                                        <button
                                          type="button"
                                          onClick={() => handleSelectDevice(dev, false)}
                                          className="inline-flex min-h-[36px] items-center gap-1 rounded-lg bg-[#123b50] px-3 text-xs font-bold text-white"
                                        >
                                          {L('选择快照', 'Snapshots')}<ChevronRight size={13} />
                                        </button>
                                      </>
                                    }
                                  >
                                    <MobileCardField label={L('平台', 'Platform')} value={dev.platform || '--'} />
                                    <MobileCardField label={L('快照数', 'Snapshots')} value={dev.backup_count} />
                                    <MobileCardField label={L('最近备份', 'Last backup')} value={timeSince(dev.latest_backup) || '--'} />
                                  </MobileCard>
                                );
                              })}
                            </MobileCardList>
                          </div>
                        ) : devices.map((dev) => {
                          const online = dev.status === 'online';
                          return (
                            <div key={dev.id} onClick={() => handleSelectDevice(dev, false)} className="group w-full text-left grid grid-cols-[minmax(150px,1.4fr)_minmax(100px,.8fr)_minmax(120px,1fr)_80px_70px_120px_110px] items-center gap-x-3 px-4 py-2.5 border-b border-slate-100 last:border-b-0 hover:bg-cyan-50/40 transition-colors cursor-pointer">
                              <div className="flex items-center gap-2.5 min-w-0">
                                <div className={`flex h-7 w-7 items-center justify-center rounded-lg ${online ? 'bg-emerald-50 text-emerald-600' : 'bg-amber-50 text-amber-600'} shrink-0`}><Server size={13} /></div>
                                <div className="flex items-center gap-1.5 min-w-0"><span className="truncate text-xs font-bold text-[#123b50]">{dev.hostname}</span><span className={`h-1.5 w-1.5 rounded-full ${online ? 'bg-emerald-500' : 'bg-amber-400'}`} /></div>
                              </div>
                              <span className="truncate font-mono text-[10px] text-slate-500">{dev.ip_address || '--'}</span>
                              <span className="truncate rounded bg-slate-50 px-2 py-0.5 text-[10px] font-semibold text-slate-600 max-w-[130px]">{dev.platform || '--'}</span>
                              <span className={`text-[10px] font-semibold ${online ? 'text-emerald-600' : 'text-amber-600'}`}>{online ? L('在线', 'Online') : L('离线', 'Offline')}</span>
                              <span className="inline-flex w-fit items-center gap-1 rounded-full bg-cyan-50 px-2 py-0.5 text-[10px] font-bold text-cyan-700 tabular-nums"><Database size={10} />{dev.backup_count}</span>
                              <span className="text-[10px] text-slate-600 font-semibold whitespace-nowrap">{timeSince(dev.latest_backup) || '--'}</span>
                              <div className="flex items-center justify-end gap-1.5">
                                {dev.backup_count >= 2 && (
                                  <button type="button" onClick={(e) => { e.stopPropagation(); handleSelectDevice(dev, true); }} className="inline-flex items-center gap-0.5 rounded-md border border-cyan-200 bg-cyan-50 px-2 py-0.5 text-[9px] font-bold text-cyan-700 hover:bg-cyan-100" title={L('一键直接对比最近两次快照', 'Directly compare latest 2')}>
                                    <Zap size={10} />{L('对比最新', 'Compare')}
                                  </button>
                                )}
                                <ChevronRight size={14} className="text-slate-300 group-hover:translate-x-0.5 group-hover:text-cyan-600 transition-all" />
                              </div>
                            </div>
                          );
                        })}
                      </div>
                      {devicesTotal > 0 && (
                        <div className="border-t border-slate-100 bg-white px-3 py-2 shrink-0">
                          <Pagination currentPage={devPage} totalItems={devicesTotal} itemsPerPage={devPageSize} onPageChange={setDevPage} onItemsPerPageChange={(v) => { setDevPage(1); setDevPageSize(v); }} language={language} alwaysVisible itemLabel={L('台设备', 'devices')} />
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              ) : (
                <div className="flex flex-col h-full bg-[#f7fbfc]">
                  <div className="flex min-h-10 flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-white px-3 py-2 text-xs shrink-0 md:h-10 md:flex-nowrap md:px-4 md:py-0">
                    <div className="flex items-center gap-2 min-w-0">
                      <button onClick={handleBackToDevices} className="inline-flex min-h-[34px] items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-bold text-slate-700 hover:bg-slate-100 shrink-0 md:min-h-0"><ChevronLeft size={13} /> {L('返回设备', 'Devices')}</button>
                      <div className="h-3.5 w-px bg-slate-200 shrink-0" />
                      <span className="text-xs font-bold text-[#123b50] truncate">{selectedDevice.hostname}</span>
                      <span className="text-[10px] font-mono text-slate-400 hidden sm:inline">{selectedDevice.ip_address}</span>
                      <span className="text-[9px] font-semibold text-slate-500 rounded bg-slate-100 px-1.5 py-0.5 hidden md:inline">{selectedDevice.platform || ''}</span>
                      <span className="shrink-0 rounded-full bg-cyan-50 px-2 py-0.2 text-[9px] font-bold text-cyan-700">{snapshots.length} {L('份快照', 'snapshots')}</span>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 shrink-0 md:gap-2">
                      <button type="button" onClick={async () => {
                        const r = snapshots.find((s) => (s.config_type || 'running') === 'running');
                        const st = snapshots.find((s) => s.config_type === 'startup');
                        if (r && st) { setPickLeft(st.id); setPickRight(r.id); await onSelectSnapshotPair(st.id, r.id); }
                        else setAnalysisError(L('该设备暂无启动配置快照，请在备份策略中开启“启动配置采集”后执行备份。', 'No startup config snapshot found.'));
                      }} className="inline-flex items-center gap-1 rounded-lg border border-cyan-200 bg-cyan-50 px-2.5 py-1 text-[10px] font-bold text-cyan-700 hover:bg-cyan-100"><ArrowLeftRight size={11} />{L('启动 vs 运行', 'Startup vs Running')}</button>
                      {validRunningSnapshots.length >= 2 && (
                        <button onClick={() => { setPickLeft(validRunningSnapshots[1].id); setPickRight(validRunningSnapshots[0].id); void onSelectSnapshotPair(validRunningSnapshots[1].id, validRunningSnapshots[0].id); }} className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[10px] font-bold text-slate-700 hover:bg-slate-50"><Zap size={11} className="text-amber-500" />{L('最新两次', 'Latest 2')}</button>
                      )}
                      <button disabled={!pickLeft || !pickRight} onClick={() => { if (pickLeft && pickRight) void onSelectSnapshotPair(pickLeft, pickRight); }} className="inline-flex items-center gap-1 rounded-lg bg-[#123b50] px-3.5 py-1 text-[11px] font-bold text-white shadow-xs hover:bg-[#0b2d3e] disabled:opacity-30 disabled:cursor-not-allowed"><ArrowLeftRight size={12} />{L('开始对比 (A vs B)', 'Start Diff (A vs B)')}</button>
                    </div>
                  </div>
                  {snapshotsLoading ? (
                    <div className="flex-1 flex items-center justify-center text-xs text-slate-400 gap-2"><RotateCcw size={14} className="animate-spin text-cyan-500" /> {L('正在加载快照...', 'Loading snapshots...')}</div>
                  ) : snapshots.length < 2 ? (
                    <div className="flex-1 flex items-center justify-center text-center px-5">
                      <div>
                        {snapshots.length === 0 ? <Clock size={24} className="mx-auto mb-2 text-slate-300" /> : <ArrowLeftRight size={24} className="mx-auto mb-2 text-amber-500" />}
                        <p className="text-xs font-bold text-slate-700">{snapshots.length === 0 ? L('该设备暂无配置备份', 'No backups yet') : L('需要至少 2 份备份才能对比', 'Need ≥ 2 Backups')}</p>
                        {snapshots.length === 1 && <p className="mt-1 text-[11px] text-slate-400">{L('当前仅有 1 份快照，请在备份中心再次备份。', 'Only 1 snapshot exists.')}</p>}
                      </div>
                    </div>
                  ) : (
                    <div className="flex-1 flex flex-col min-h-0">
                      {(() => {
                        const snapA = pickLeft ? snapshots.find((s) => s.id === pickLeft) : null;
                        const snapB = pickRight ? snapshots.find((s) => s.id === pickRight) : null;
                        return (
                          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-gradient-to-r from-cyan-50/50 via-white to-sky-50/50 px-3 py-2 text-xs shrink-0 md:flex-nowrap md:gap-3 md:px-4">
                            <div className="flex flex-wrap items-center gap-2 flex-1 min-w-0">
                              {([['A', snapA, 'bg-cyan-600', 'border-cyan-300 bg-cyan-50/80', () => setPickLeft(null), L('选择基准快照 A', 'Select Baseline A')],
                                ['B', snapB, 'bg-[#123b50]', 'border-sky-300 bg-sky-50/80', () => setPickRight(null), L('选择对比快照 B', 'Select Compare B')]] as const).map(([label, snap, badge, activeCls, clear, empty], i) => (
                                <React.Fragment key={label}>
                                  {i === 1 && <ArrowLeftRight size={13} className="text-slate-400 shrink-0" />}
                                  <div className={`flex items-center gap-2 rounded-lg border px-2.5 py-1 text-xs ${snap ? `${activeCls} text-[#123b50]` : 'border-dashed border-slate-300 bg-slate-50 text-slate-400'}`}>
                                    <span className={`flex h-5 w-5 items-center justify-center rounded ${badge} text-[10px] font-bold text-white`}>{label}</span>
                                    {snap ? (<><span className="font-semibold text-xs truncate">{formatTime(snap.timestamp)}</span><span className="text-[10px] text-slate-400">({snap.config_type === 'startup' ? L('启动', 'startup') : L('运行', 'running')})</span><button type="button" onClick={clear} className="text-slate-400 hover:text-red-500"><X size={12} /></button></>) : <span className="text-[11px] text-slate-400">{empty}</span>}
                                  </div>
                                </React.Fragment>
                              ))}
                            </div>
                            <span className="text-[10px] text-slate-400 hidden md:inline">{L('提示: 点击快照行自动分配 A → B，或点击行内 A / B 按钮指定', 'Click row to assign A then B')}</span>
                          </div>
                        );
                      })()}
                      <div className="flex-1 overflow-y-auto px-4 py-2.5 space-y-1">
                        {snapshots.map((snap, idx) => {
                          const isLeft = pickLeft === snap.id; const isRight = pickRight === snap.id; const isPicked = isLeft || isRight;
                          return (
                            <div key={snap.id} onClick={() => handleSmartPick(snap.id)} className={`group relative flex flex-wrap items-center gap-2 pl-7 pr-3 py-2 rounded-lg cursor-pointer transition-all md:flex-nowrap md:gap-2.5 md:pl-8 ${isPicked ? (isLeft ? 'bg-[#ecfeff] ring-1 ring-[#06b6d4]/20' : 'bg-[#f0f9ff] ring-1 ring-[#164e63]/15') : 'hover:bg-black/[0.02]'}`}>
                              <div className={`absolute left-2.5 top-1/2 -translate-y-1/2 h-2 w-2 rounded-full ring-2 ring-white ${isPicked ? (isLeft ? 'bg-[#06b6d4]' : 'bg-[#164e63]') : idx === 0 ? 'bg-emerald-400' : 'bg-black/12'}`} />
                              <div className="flex items-center gap-1 shrink-0 md:gap-0.5">
                                <button onClick={(e) => { e.stopPropagation(); handlePickSnapshot('left', snap.id); }} className={`h-8 w-8 rounded text-[10px] font-bold border md:h-6 md:w-6 md:text-[9px] ${isLeft ? 'bg-[#06b6d4] border-[#06b6d4] text-white' : 'border-black/8 text-black/20 hover:border-[#06b6d4]/40 hover:text-[#06b6d4]'}`}>A</button>
                                <button onClick={(e) => { e.stopPropagation(); handlePickSnapshot('right', snap.id); }} className={`h-8 w-8 rounded text-[10px] font-bold border md:h-6 md:w-6 md:text-[9px] ${isRight ? 'bg-[#164e63] border-[#164e63] text-white' : 'border-black/8 text-black/20 hover:border-[#164e63]/40 hover:text-[#164e63]'}`}>B</button>
                              </div>
                              <span className="text-[12px] font-semibold text-[#164e63] tabular-nums">{formatTime(snap.timestamp)}</span>
                              <span className="text-[10px] text-black/20">{timeSince(snap.timestamp)}</span>
                              <span className={`rounded px-1.5 py-px text-[8px] font-bold border ${snap.config_type === 'startup' ? 'bg-blue-50 text-blue-600 border-blue-100' : 'bg-emerald-50 text-emerald-600 border-emerald-100'}`}>{snap.config_type === 'startup' ? L('启动配置', 'Startup') : L('运行配置', 'Running')}</span>
                              {idx === 0 && <span className="rounded bg-emerald-50 px-1 py-px text-[8px] font-bold text-emerald-600">{L('最新', 'NEW')}</span>}
                              {Boolean(snap.is_baseline) ? <span className="rounded bg-cyan-50 px-1.5 py-px text-[8px] font-bold text-cyan-700">{L('正式基线', 'BASELINE')}</span> : automationAllowed ? (
                                <button type="button" disabled={baselineSaving === snap.id} onClick={(e) => { e.stopPropagation(); void handleSetBaseline(snap.id); }} className="ml-auto hidden rounded border border-black/8 px-1.5 py-0.5 text-[9px] text-black/25 hover:border-cyan-300 hover:text-cyan-700 group-hover:inline-flex disabled:opacity-40">{baselineSaving === snap.id ? '...' : L('设为基线', 'Set baseline')}</button>
                              ) : null}
                              <span className={`hidden sm:inline-flex rounded-full px-1.5 py-px text-[8px] font-bold uppercase ${snap.trigger === 'manual' ? 'bg-cyan-50 text-cyan-600' : snap.trigger === 'scheduled' ? 'bg-violet-50 text-violet-600' : 'bg-amber-50 text-amber-600'}`}>{snap.trigger || 'manual'}</span>
                              {snap.vendor && <span className="hidden sm:inline text-[10px] text-black/25">{snap.vendor}</span>}
                              {snap.size != null && snap.size > 0 && <span className="hidden sm:inline text-[10px] font-mono text-black/20">{formatSize(snap.size)}</span>}
                              {isPicked && <span className={`shrink-0 text-[9px] font-bold ${isLeft ? 'text-[#06b6d4]' : 'text-[#164e63]'}`}>{isLeft ? L('基准', 'A') : L('对比', 'B')}</span>}
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
          {showDiffViewer && configDiffLeft && configDiffRight && (
            <div className={`flex-1 min-h-0 flex flex-col font-mono bg-[#f7fbfc] ${isFullscreen ? 'fixed inset-0 z-50 bg-white' : ''}`}>
              <div className="flex min-h-10 flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-white px-3 py-1.5 text-xs shrink-0 md:h-10 md:flex-nowrap md:py-0">
                <div className="flex min-w-0 items-center gap-2">
                  <button type="button" onClick={onReset} className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-bold text-slate-600 hover:bg-slate-100 shrink-0"><ChevronLeft size={13} />{L('重选', 'Re-select')}</button>
                  <div className="h-3.5 w-px bg-slate-200 shrink-0" />
                  <span className="truncate font-sans text-xs font-black text-[#123b50]">{analysis?.device.hostname || configDiffRight.hostname}</span>
                  {analysis?.device.ip_address && <code className="hidden sm:inline text-[10px] text-slate-400 font-mono">{analysis.device.ip_address}</code>}
                  {analysis?.device.platform && <span className="hidden md:inline rounded bg-slate-100 px-1.5 py-0.5 text-[9px] font-bold text-slate-600">{analysis.device.platform}</span>}
                  <span className={`rounded-full px-1.5 py-0.2 text-[8px] font-bold ${analysis?.device.status === 'online' ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-500'}`}>{analysis?.device.status || '—'}</span>
                  <div className="hidden xl:flex items-center gap-1 font-sans text-[10px] text-slate-400 ml-2">
                    <span>{L('对比:', 'Diff:')}</span>
                    <span className="text-slate-600 font-bold">A ({formatTime(configDiffLeft.timestamp)})</span>
                    <ArrowLeftRight size={10} className="text-slate-300 mx-0.5" />
                    <span className="text-slate-600 font-bold">B ({formatTime(configDiffRight.timestamp)})</span>
                    {analysis?.direction_reversed && <span className="font-bold text-amber-600 ml-1">({L('反向', 'reversed')})</span>}
                  </div>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  {analysisLoading && <span className="inline-flex items-center gap-1 text-[9px] text-cyan-700 mr-1"><Loader2 size={11} className="animate-spin" />{L('解析中', 'Parsing')}</span>}
                  <button type="button" onClick={() => void onSelectSnapshotPair(configDiffRight.id, configDiffLeft.id)} className="rounded-lg border border-slate-200 p-1 text-slate-500 hover:border-cyan-300 hover:text-cyan-700" title={L('交换 A/B 对比方向', 'Swap A/B')}><ArrowLeftRight size={12} /></button>
                  <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5">
                    {(['normalized', 'raw'] as const).map((mode) => (
                      <button key={mode} type="button" onClick={() => onDiffModeChange(mode)} className={`rounded px-1.5 py-0.5 text-[9px] font-bold ${diffMode === mode ? 'bg-[#123b50] text-white shadow-xs' : 'text-slate-500 hover:text-[#123b50]'}`}>{mode === 'normalized' ? L('标准化', 'Norm') : L('原始', 'Raw')}</button>
                    ))}
                  </div>
                  {(['markdown', 'html', 'json'] as const).map((fmt) => (
                    <ActionButton key={fmt} type="button" icon={exporting === fmt ? Loader2 : Download} iconClassName={exporting === fmt ? 'animate-spin' : undefined} variant="default" size="sm" disabled={Boolean(exporting)} onClick={() => void exportAnalysis(fmt)} className="hidden !h-7 !px-2 !text-[9px] uppercase sm:inline-flex">{fmt === 'markdown' ? 'MD' : fmt}</ActionButton>
                  ))}
                  <button type="button" disabled={confirming} onClick={() => void confirmAnalysis()} className="inline-flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50 px-2 py-1 text-[9px] font-bold text-emerald-700 disabled:opacity-40">{confirming ? <Loader2 size={10} className="animate-spin" /> : <CheckCircle2 size={10} />}{confirmNotice ? L('已确认', 'Confirmed') : L('确认', 'Confirm')}</button>
                  <button type="button" onClick={() => setIsFullscreen((p) => !p)} className={`rounded-lg border p-1 ${isFullscreen ? 'bg-[#123b50] border-[#123b50] text-white' : 'border-slate-200 text-slate-600 hover:border-cyan-400 hover:text-cyan-700'}`} title={isFullscreen ? L('退出全屏 (Esc)', 'Exit Fullscreen (Esc)') : L('全屏沉浸对比', 'Fullscreen')}>{isFullscreen ? <Minimize2 size={13} /> : <Maximize2 size={13} />}</button>
                </div>
              </div>
              <div className="flex min-h-9 flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-slate-50/90 px-3 py-1 text-xs shrink-0 md:h-9 md:flex-nowrap md:py-0">
                <div className="flex items-center gap-2 overflow-x-auto py-0.5">
                  <div className="inline-flex rounded-lg border border-slate-200 bg-white p-0.5 shrink-0">
                    {([['text', L('统一 Diff', 'Unified diff'), GitBranch], ['objects', L('对象视图', 'Object view'), Boxes], ['risks', L('风险与合规', 'Risk & compliance'), ShieldAlert]] as const).map(([v, label, Icon]) => (
                      <button type="button" key={v} onClick={() => setAnalysisView(v)} className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[9px] font-bold ${analysisView === v ? 'bg-[#123b50] text-white shadow-xs' : 'text-slate-500 hover:text-slate-800'}`}>
                        <Icon size={10} />{label}
                        {v === 'objects' && analysis && <span className="opacity-75 tabular-nums">({analysis.objects.length})</span>}
                        {v === 'risks' && analysis && <span className="opacity-75 tabular-nums">({analysis.risks.length})</span>}
                      </button>
                    ))}
                  </div>
                  {analysisView === 'text' && (
                    <div className="flex items-center gap-1 shrink-0">
                      {activeChangeLineIndexes.length > 0 && <span className="rounded bg-slate-200/80 px-1.5 py-0.5 text-[9px] font-bold text-slate-600 tabular-nums">{safeFocusIdx + 1}/{activeChangeLineIndexes.length}</span>}
                      <button onClick={() => onJumpToDiff('prev')} disabled={activeChangeLineIndexes.length === 0} className="rounded border border-slate-200 bg-white p-1 text-slate-500 hover:border-cyan-300 disabled:opacity-30"><ChevronLeft size={10} /></button>
                      <button onClick={() => onJumpToDiff('next')} disabled={activeChangeLineIndexes.length === 0} className="rounded border border-slate-200 bg-white p-1 text-slate-500 hover:border-cyan-300 disabled:opacity-30"><ChevronRight size={10} /></button>
                      <button onClick={onToggleOnlyChanges} className={`rounded border px-1.5 py-0.5 text-[9px] font-bold ${diffOnlyChanges ? 'border-cyan-300 bg-cyan-50 text-cyan-700' : 'border-slate-200 bg-white text-slate-500'}`}>{L('仅变更', 'Only diff')}</button>
                      {isMobile ? (
                        <button
                          type="button"
                          data-testid="diff-layout-toggle"
                          aria-pressed={mobileDiffLayout === 'split'}
                          onClick={() => setMobileDiffLayout((prev) => (prev === 'unified' ? 'split' : 'unified'))}
                          className={`rounded border px-2 py-1 text-[10px] font-bold ${mobileDiffLayout === 'split' ? 'border-cyan-300 bg-cyan-50 text-cyan-700' : 'border-slate-200 bg-white text-slate-600'}`}
                        >
                          {mobileDiffLayout === 'unified' ? L('切换左右并排', 'Split view') : L('切换统一单栏', 'Unified view')}
                        </button>
                      ) : (
                        <button onClick={onToggleFullBoth} className={`rounded border px-1.5 py-0.5 text-[9px] font-bold ${diffShowFullBoth ? 'border-cyan-300 bg-cyan-50 text-cyan-700' : 'border-slate-200 bg-white text-slate-500'}`}>{L('左右并排', 'Side-by-side')}</button>
                      )}
                      <button onClick={() => setWrapLines((w) => !w)} className={`rounded border px-1.5 py-0.5 text-[9px] font-bold ${wrapLines ? 'border-cyan-300 bg-cyan-50 text-cyan-700' : 'border-slate-200 bg-white text-slate-500'}`}>{L('换行', 'Wrap')}</button>
                      <div className="inline-flex rounded border border-slate-200 bg-white p-0.5 text-[9px]">
                        {([['xs', 'A-'], ['sm', 'A'], ['base', 'A+']] as const).map(([sz, lbl]) => (
                          <button key={sz} onClick={() => setFontSize(sz)} className={`px-1 py-0.5 rounded font-bold ${fontSize === sz ? 'bg-[#123b50] text-white' : 'text-slate-500'}`}>{lbl}</button>
                        ))}
                      </div>
                      <button onClick={() => setChangeMapVisible((v) => !v)} className={`hidden xl:inline-flex items-center gap-0.5 rounded border px-1.5 py-0.5 text-[9px] font-bold ${changeMapVisible ? 'border-cyan-300 bg-cyan-50 text-cyan-700' : 'border-slate-200 bg-white text-slate-500'}`}>
                        {changeMapVisible ? <PanelRightClose size={10} /> : <PanelRightOpen size={10} />}{L('目录', 'Map')}
                      </button>
                    </div>
                  )}
                  {analysisView === 'objects' && (
                    <div className="flex items-center gap-1 shrink-0">
                      <button type="button" onClick={() => setObjectFilter('all')} className={`rounded-full px-2 py-0.5 font-sans text-[8px] font-bold ${objectFilter === 'all' ? 'bg-[#123b50] text-white' : 'border border-slate-200 bg-white text-slate-500'}`}>{L('全部', 'All')} {analysis?.objects.length || 0}</button>
                      {Object.entries(analysis?.summary.object_counts || {}).map(([name, count]) => (
                        <button type="button" key={name} onClick={() => setObjectFilter(name)} className={`rounded-full px-2 py-0.5 font-sans text-[8px] font-bold ${objectFilter === name ? 'bg-cyan-600 text-white' : 'border border-slate-200 bg-white text-slate-500 hover:border-cyan-200 hover:text-cyan-700'}`}>{name} {count}</button>
                      ))}
                    </div>
                  )}
                  {analysisView === 'risks' && (
                    <div className="flex items-center gap-1 shrink-0">
                      {['all', 'critical', 'high', 'medium', 'low'].map((lvl) => (
                        <button type="button" key={lvl} onClick={() => setRiskFilter(lvl)} className={`rounded-full px-2 py-0.5 font-sans text-[8px] font-bold ${riskFilter === lvl ? 'bg-[#123b50] text-white' : 'border border-slate-200 bg-white text-slate-500'}`}>{lvl === 'all' ? L('全部', 'All') : lvl}</button>
                      ))}
                    </div>
                  )}
                </div>
                {analysis && (
                  <div className="hidden md:flex items-center gap-1 text-[9px] shrink-0 font-sans">
                    <span className="rounded bg-emerald-50 text-emerald-700 font-bold px-1.5 py-0.5 border border-emerald-100">+{analysis.summary.added_lines}</span>
                    <span className="rounded bg-rose-50 text-rose-700 font-bold px-1.5 py-0.5 border border-rose-100">-{analysis.summary.removed_lines}</span>
                    <span className="rounded bg-cyan-50 text-cyan-700 font-bold px-1.5 py-0.5 border border-cyan-100">{analysis.summary.changed_objects} {L('对象', 'objs')}</span>
                    {analysis.summary.high_risk_changes > 0 && <span className="rounded bg-orange-50 text-orange-700 font-bold px-1.5 py-0.5 border border-orange-100">{analysis.summary.high_risk_changes} {L('高风险', 'risks')}</span>}
                    <span className="rounded bg-violet-50 text-violet-700 font-bold px-1.5 py-0.5 border border-violet-100">{analysis.compliance.compliance_rate}% {L('合规', 'comp')}</span>
                    {analysis.source_correlation.out_of_band_suspected && <span className="rounded bg-rose-100 text-rose-800 font-black px-1.5 py-0.5">! {L('带外', 'OOB')}</span>}
                  </div>
                )}
              </div>
              <div className="flex-1 min-h-0 overflow-hidden p-2 sm:p-2.5">
                {analysisView === 'objects' ? (
                  <div className="flex h-full min-h-0 flex-col overflow-auto rounded-xl border border-slate-200 bg-white shadow-xs p-3">
                    {filteredObjects.length > 0 ? (
                      <div className="grid gap-3 xl:grid-cols-2">
                        {filteredObjects.map((item) => (
                          <article key={item.id} className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
                            <div className="flex items-start gap-3 border-b border-slate-100 bg-slate-50/60 px-4 py-2.5">
                              <span className={`mt-0.5 rounded-md px-1.5 py-0.5 font-sans text-[8px] font-black uppercase ${item.change_type === 'added' ? 'bg-emerald-50 text-emerald-700 border border-emerald-200/60' : item.change_type === 'deleted' ? 'bg-rose-50 text-rose-700 border border-rose-200/60' : 'bg-amber-50 text-amber-700 border border-amber-200/60'}`}>
                                {item.change_type === 'added' ? L('新增', 'Added') : item.change_type === 'deleted' ? L('删除', 'Deleted') : L('修改', 'Modified')}
                              </span>
                              <div className="min-w-0 flex-1"><div className="truncate font-sans text-xs font-black text-[#123b50]">{item.object_name}</div><div className="mt-0.5 font-sans text-[9px] text-slate-400">{item.object_type} · {item.module}</div></div>
                              <span className={`rounded-full px-2 py-0.5 font-sans text-[8px] font-black ${item.risk_level === 'critical' || item.risk_level === 'high' ? 'bg-rose-50 text-rose-700' : item.risk_level === 'medium' ? 'bg-amber-50 text-amber-700' : 'bg-slate-100 text-slate-500'}`}>{item.risk_level || 'low'}</span>
                            </div>
                            <div className="space-y-2.5 px-4 py-2.5">
                              {item.field_changes.length > 0 && (
                                <div className="overflow-hidden rounded-lg border border-slate-100">
                                  {item.field_changes.map((f, i) => (
                                    <div key={`${f.field}-${i}`} className="grid grid-cols-1 items-start gap-1 border-b border-slate-100 px-3 py-1.5 font-sans text-[9px] last:border-b-0 sm:grid-cols-[100px_1fr_18px_1fr] sm:gap-2">
                                      <span className="font-bold text-slate-500">{f.field}</span><code className="break-all text-rose-600">{String(f.before ?? '--')}</code>
                                      <ArrowLeftRight size={10} className="hidden text-slate-300 sm:mt-0.5 sm:block" /><code className="break-all text-emerald-600">{String(f.after ?? '--')}</code>
                                    </div>
                                  ))}
                                </div>
                              )}
                              <div className="grid gap-2 md:grid-cols-2">
                                <div className="rounded-lg bg-rose-50/70 p-2"><div className="font-sans text-[8px] font-black uppercase text-rose-500">{L('变更前', 'Before')}</div><pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-all font-mono text-[9px] leading-4 text-rose-800">{item.before_lines.join('\n') || '--'}</pre></div>
                                <div className="rounded-lg bg-emerald-50/70 p-2"><div className="font-sans text-[8px] font-black uppercase text-emerald-500">{L('变更后', 'After')}</div><pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap break-all font-mono text-[9px] leading-4 text-emerald-800">{item.after_lines.join('\n') || '--'}</pre></div>
                              </div>
                              {(item.risk_reason || item.potential_impact) && (
                                <div className="rounded-lg border border-amber-100 bg-amber-50/70 px-3 py-1.5 font-sans text-[9px] leading-4 text-amber-800"><span className="font-black">{item.risk_reason || L('风险提示', 'Risk')}</span>{item.potential_impact && <span> · {item.potential_impact}</span>}</div>
                              )}
                            </div>
                          </article>
                        ))}
                      </div>
                    ) : (
                      <div className="flex h-full flex-col items-center justify-center text-slate-400"><Boxes size={28} className="mb-2 text-slate-300" /><p className="font-sans text-xs font-bold">{analysisLoading ? L('正在解析配置对象…', 'Parsing configuration objects…') : L('当前筛选下没有结构化变更对象', 'No structured changes match this filter')}</p></div>
                    )}
                  </div>
                ) : analysisView === 'risks' ? (
                  <div className="grid h-full min-h-0 gap-3 overflow-auto xl:grid-cols-[1.15fr_0.85fr]">
                    <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs flex flex-col min-h-0">
                      <div className="flex items-center gap-2 border-b border-slate-100 bg-slate-50/70 px-3 py-2 shrink-0"><ShieldAlert size={13} className="text-rose-600" /><span className="font-sans text-[10px] font-black uppercase tracking-wider text-[#123b50]">{L('变更风险清单', 'Change risks')}</span></div>
                      <div className="flex-1 space-y-2 overflow-auto p-3">
                        {filteredRisks.map((risk, idx) => (
                          <div key={`${risk.rule_id}-${risk.object_name}-${idx}`} className={`rounded-xl border p-2.5 ${risk.severity === 'critical' || risk.severity === 'high' ? 'border-rose-200 bg-rose-50/60' : risk.severity === 'medium' ? 'border-amber-200 bg-amber-50/60' : 'border-slate-200 bg-slate-50'}`}>
                            <div className="flex items-start gap-2">
                              <span className="rounded-md bg-white px-1.5 py-0.5 font-sans text-[8px] font-black uppercase text-slate-600 shadow-xs">{risk.severity}</span>
                              <div className="min-w-0 flex-1"><div className="font-sans text-[10px] font-black text-[#123b50]">{risk.message}</div><div className="mt-0.5 font-sans text-[9px] text-slate-500">{risk.object_type} · {risk.object_name}</div>{risk.potential_impact && <p className="mt-1 font-sans text-[9px] leading-4 text-slate-600">{risk.potential_impact}</p>}</div>
                              {(risk.requires_mfa || risk.requires_secondary_approval) && (
                                <div className="flex flex-col items-end gap-0.5">{risk.requires_mfa && <span className="rounded bg-amber-100 px-1.5 py-0.2 font-sans text-[7px] font-black text-amber-700">MFA</span>}{risk.requires_secondary_approval && <span className="rounded bg-violet-100 px-1.5 py-0.2 font-sans text-[7px] font-black text-violet-700">{L('复核', 'Review')}</span>}</div>
                              )}
                            </div>
                          </div>
                        ))}
                        {filteredRisks.length === 0 && <p className="py-12 text-center font-sans text-xs font-bold text-slate-400">{L('未发现匹配风险', 'No matching risks found')}</p>}
                      </div>
                    </section>
                    <div className="space-y-3 overflow-auto">
                      <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
                        <div className="flex items-center justify-between border-b border-slate-100 px-3 py-2"><span className="inline-flex items-center gap-1.5 font-sans text-[10px] font-black text-[#123b50]"><FileCheck2 size={12} className="text-violet-600" />{L('合规检查', 'Compliance checks')}</span><span className="font-sans text-xs font-black text-violet-700">{analysis?.compliance.compliance_rate ?? 0}%</span></div>
                        <div className="space-y-1.5 p-2.5">
                          {(analysis?.compliance.findings || []).map((f) => (
                            <div key={f.rule_id} className={`rounded-lg border px-2.5 py-1.5 ${f.status === 'compliant' ? 'border-emerald-100 bg-emerald-50/50' : 'border-rose-100 bg-rose-50/50'}`}>
                              <div className="flex items-center gap-2 font-sans text-[9px]">{f.status === 'compliant' ? <CheckCircle2 size={11} className="text-emerald-600" /> : <AlertTriangle size={11} className="text-rose-600" />}<span className="flex-1 font-black text-slate-700">{f.name}</span><span className="text-slate-400">{f.observed_count}/{f.expected_count}</span></div>
                              {f.status !== 'compliant' && f.remediation && <p className="mt-1 pl-5 font-sans text-[8px] leading-4 text-rose-700">{f.remediation}</p>}
                            </div>
                          ))}
                        </div>
                      </section>
                      <section className="rounded-xl border border-slate-200 bg-white p-3 shadow-xs">
                        <div className="font-sans text-[10px] font-black text-[#123b50]">{L('变更来源关联', 'Change source correlation')}</div>
                        <p className={`mt-1.5 rounded-lg px-2.5 py-1.5 font-sans text-[9px] leading-4 ${analysis?.source_correlation.out_of_band_suspected ? 'bg-rose-50 text-rose-700' : 'bg-emerald-50 text-emerald-700'}`}>{analysis?.source_correlation.message || L('暂无关联结果', 'No correlation result')}</p>
                        <div className="mt-1.5 space-y-1">
                          {(analysis?.source_correlation.correlations || []).map((s) => (
                            <div key={`${s.source_type}-${s.source_id}`} className="flex items-center gap-2 rounded-lg border border-slate-100 px-2.5 py-1.5 font-sans text-[8px] text-slate-500"><Link2 size={10} className="text-cyan-600" /><span className="rounded bg-slate-100 px-1.5 py-0.5 font-bold">{s.source_type}</span><span className="min-w-0 flex-1 truncate font-bold text-slate-700">{s.label}</span><span>{s.actor}</span></div>
                          ))}
                        </div>
                      </section>
                    </div>
                  </div>
                ) : (
                  <div className={`flex h-full min-h-0 gap-3 overflow-hidden ${FONT_CONFIG[fontSize].cls}`}>
                    <div ref={diffScrollRef} data-testid={effectiveShowSplit ? 'diff-split-viewport' : 'diff-unified-viewport'} className="flex-1 overflow-auto rounded-xl border border-slate-200 bg-white shadow-xs">
                      {effectiveShowSplit && (
                        <div data-testid="diff-split-header" className="sticky top-0 z-10 min-w-[960px] grid grid-cols-2 border-b border-slate-200 bg-slate-50 text-[10px] uppercase tracking-wider text-slate-500 font-bold">
                          <div className="px-4 py-1.5 border-r border-slate-200 bg-rose-50/40 text-rose-700">{L('左侧基准配置 (A)', 'Left Baseline Config (A)')}</div>
                          <div className="px-4 py-1.5 bg-emerald-50/40 text-emerald-700">{L('右侧目标配置 (B)', 'Right Target Config (B)')}</div>
                        </div>
                      )}
                      <div style={{ height: diffVirtualizer.getTotalSize(), position: 'relative', minWidth: effectiveShowSplit ? 960 : undefined }}>
                        {diffVirtualizer.getVirtualItems().map((vRow) => {
                          if (effectiveShowSplit) {
                            const row = fullSideBySideRows[vRow.index];
                            if (!row) return null;
                            const isFocused = focusedLineIndex !== undefined && row.originalIndex === focusedLineIndex;
                            return (
                              <div key={row.originalIndex} data-index={vRow.index}
                                ref={(el) => { diffLineRefs.current[row.originalIndex] = el; if (el && wrapLines) diffVirtualizer.measureElement(el); }}
                                style={{ position: 'absolute', top: 0, left: 0, width: '100%', transform: `translateY(${vRow.start}px)` }}
                                className={`grid grid-cols-2 ${isFocused ? 'ring-2 ring-cyan-400 bg-cyan-50/80' : ''}`}>
                                <div className={`flex items-start px-3 py-[2px] border-r border-slate-100 ${row.rowType === 'remove' ? 'bg-red-50/90 text-red-800' : ''}`}>
                                  <span className="w-9 text-right text-slate-300 pr-2.5 select-none shrink-0 font-mono">{row.leftLine || ''}</span>
                                  <span className="w-3.5 select-none shrink-0 text-red-500 font-bold">{row.rowType === 'remove' ? '−' : ' '}</span>
                                  <span className={`${row.rowType === 'remove' ? 'text-red-800 font-semibold' : 'text-slate-700'} ${wrapLines ? 'whitespace-pre-wrap break-all' : 'whitespace-pre'}`}>{row.leftContent}</span>
                                </div>
                                <div className={`flex items-start px-3 py-[2px] ${row.rowType === 'add' ? 'bg-emerald-50/90 text-emerald-800' : ''}`}>
                                  <span className="w-9 text-right text-slate-300 pr-2.5 select-none shrink-0 font-mono">{row.rightLine || ''}</span>
                                  <span className="w-3.5 select-none shrink-0 text-emerald-500 font-bold">{row.rowType === 'add' ? '+' : ' '}</span>
                                  <span className={`${row.rowType === 'add' ? 'text-emerald-800 font-semibold' : 'text-slate-700'} ${wrapLines ? 'whitespace-pre-wrap break-all' : 'whitespace-pre'}`}>{row.rightContent}</span>
                                </div>
                              </div>
                            );
                          }
                          const entry = unifiedDiffEntries[vRow.index];
                          if (!entry) return null;
                          const { line, originalIndex } = entry;
                          const isFocused = focusedLineIndex !== undefined && originalIndex === focusedLineIndex;
                          return (
                            <div key={originalIndex} data-index={vRow.index} data-testid="diff-unified-line"
                              ref={(el) => { diffLineRefs.current[originalIndex] = el; if (el && wrapLines) diffVirtualizer.measureElement(el); }}
                              style={{ position: 'absolute', top: 0, left: 0, width: '100%', transform: `translateY(${vRow.start}px)` }}
                              className={`flex items-start px-2 py-[2px] md:px-3 ${line.type === 'add' ? 'bg-emerald-50/90' : line.type === 'remove' ? 'bg-red-50/90' : ''} ${isFocused ? 'ring-2 ring-cyan-400 bg-cyan-50/80' : ''}`}>
                              <span className="w-7 text-right text-slate-300 pr-1.5 select-none shrink-0 font-mono md:w-9 md:pr-2">{line.lineA || ''}</span>
                              <span className="w-7 text-right text-slate-300 pr-1.5 select-none shrink-0 font-mono md:w-9 md:pr-2">{line.lineB || ''}</span>
                              <span className={`w-3.5 select-none shrink-0 font-bold ${line.type === 'add' ? 'text-emerald-600' : line.type === 'remove' ? 'text-red-600' : 'text-slate-300'}`}>{line.type === 'add' ? '+' : line.type === 'remove' ? '−' : ' '}</span>
                              <span className={`min-w-0 flex-1 ${line.type === 'add' ? 'text-emerald-800 font-semibold' : line.type === 'remove' ? 'text-red-800 font-semibold' : 'text-slate-700'} ${wrapLines ? 'whitespace-pre-wrap break-all' : 'whitespace-pre'}`}>{line.content}</span>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                    {diffChangeBlocks.length > 0 && changeMapVisible && (
                      <aside className="hidden xl:block w-60 rounded-xl border border-slate-200 bg-white overflow-auto shadow-xs shrink-0">
                        <div className="px-3 py-2 border-b border-slate-100">
                          <div className="flex items-center justify-between"><div className="text-[10px] uppercase tracking-wider text-slate-500 font-bold">{L('变更目录', 'Change Map')}</div><button onClick={() => setChangeMapVisible(false)} className="text-slate-400 hover:text-slate-600"><PanelRightClose size={11} /></button></div>
                          <input type="search" value={diffBlockQuery} onChange={(e) => onDiffBlockQueryChange(e.target.value)} placeholder={L('过滤: interface / route', 'Filter: interface / route')} className="mt-1.5 w-full px-2 py-1 rounded-lg border border-slate-200 bg-slate-50 text-[10px] text-slate-700 outline-none focus:border-cyan-300 focus:bg-white" />
                          <div className="mt-1.5 flex flex-wrap gap-1">
                            {['interface', 'route', 'acl', 'bgp', 'ospf', 'vlan'].map((kw) => (
                              <button key={kw} onClick={() => onToggleQuickKeyword(kw)} className={`px-1 py-0.5 rounded text-[8px] border ${diffBlockQuery.toLowerCase() === kw ? 'border-cyan-300 text-cyan-700 bg-cyan-50' : 'border-slate-200 text-slate-500 hover:text-[#123b50]'}`}>{kw}</button>
                            ))}
                          </div>
                        </div>
                        <div className="p-1.5 space-y-1">
                          {filteredDiffChangeBlocks.map((block, idx) => {
                            const isActive = diffFocusChangeIdx >= block.startChangeIdx && diffFocusChangeIdx <= block.endChangeIdx;
                            return (
                              <button key={`${block.startChangeIdx}-${block.endChangeIdx}`} onClick={() => onFocusDiffChangeAt(block.startChangeIdx)} className={`w-full text-left px-2 py-1.5 rounded-lg border ${isActive ? 'border-cyan-300 bg-cyan-50 text-cyan-800' : 'border-slate-200 text-slate-500 hover:bg-slate-50'}`} title={block.label}>
                                <div className="flex items-center justify-between gap-1"><span className="text-[9px] font-bold">#{idx + 1}</span><span className="text-[9px] font-mono text-slate-400">{block.startChangeIdx + 1}-{block.endChangeIdx + 1}</span></div>
                                <div className="mt-0.5 text-[9px] leading-3.5 truncate">{block.label}</div>
                              </button>
                            );
                          })}
                          {filteredDiffChangeBlocks.length === 0 && <p className="px-2 py-2 text-[9px] text-slate-400">{L('没有匹配的变更块', 'No matching change block')}</p>}
                        </div>
                      </aside>
                    )}
                  </div>
                )}
              </div>
              <div className="flex min-h-10 shrink-0 flex-wrap items-center gap-2 border-t border-slate-200 bg-white px-3 pt-2 pb-[calc(0.5rem+var(--safe-bottom))] text-xs md:h-10 md:py-0">
                <div className="mr-auto font-sans text-[9px] text-slate-400 truncate">{L('任何回滚都只生成受控恢复方案，不会从差异页直接下发设备。', 'Rollback actions only create a governed recovery plan.')}</div>
                <button type="button" onClick={() => void handleSetBaseline(configDiffRight.id)} disabled={!automationAllowed || baselineSaving === configDiffRight.id} title={!automationAllowed ? L('需要自动化模块授权', 'Requires Automation module') : undefined} className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 font-sans text-[9px] font-bold text-slate-600 hover:border-cyan-200 hover:text-cyan-700 disabled:opacity-50">{baselineSaving === configDiffRight.id ? <Loader2 size={10} className="animate-spin" /> : <Database size={10} />}{L('设 B 为基准', 'Set B as baseline')}</button>
                <button type="button" onClick={() => void prepareRollback()} disabled={!automationAllowed || rollbackLoading} title={!automationAllowed ? L('回滚预案/恢复需要自动化模块授权，当前仅支持查看差异', 'Rollback planning requires Automation module; diff view only') : undefined} className="inline-flex items-center gap-1 rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-1 font-sans text-[9px] font-bold text-amber-700 disabled:opacity-50">{rollbackLoading ? <Loader2 size={10} className="animate-spin" /> : <RotateCcw size={10} />}{L('生成回滚预案', 'Prepare rollback')}</button>
                <button type="button" onClick={() => navigate(`/change-orders?device_id=${encodeURIComponent(analysisDeviceId)}&snapshot_a=${encodeURIComponent(configDiffLeft.id)}&snapshot_b=${encodeURIComponent(configDiffRight.id)}`)} className="inline-flex items-center gap-1 rounded-lg bg-[#123b50] px-2.5 py-1 font-sans text-[9px] font-bold text-white hover:bg-[#0b2d3e]"><Zap size={10} />{L('创建工单', 'Create order')}</button>
              </div>
              {rollbackPlan && (
                <div className="shrink-0 border-t border-amber-100 bg-amber-50/80 px-3 py-2 flex flex-wrap items-start gap-2">
                  <ShieldAlert size={13} className="mt-0.5 text-amber-700" />
                  <div className="min-w-0 flex-1">
                    <div className="font-sans text-[9px] font-black text-amber-900">{L('受控回滚预案已生成', 'Governed rollback plan prepared')} · {rollbackPlan.plan_id}</div>
                    <p className="mt-0.5 font-sans text-[8px] leading-3.5 text-amber-800">{rollbackPlan.warning || L(`目标 ${rollbackPlan.line_count} 行配置；必须经过工单、MFA 和回滚计时器。`, `${rollbackPlan.line_count} target lines; change order required.`)}</p>
                    {rollbackPlan.blockers.length > 0 && <p className="mt-0.5 font-sans text-[8px] font-bold text-rose-700">{L('阻断项：', 'Blockers: ')}{rollbackPlan.blockers.join('；')}</p>}
                  </div>
                  <button type="button" onClick={() => setRollbackPlan(null)} className="text-amber-700"><X size={12} /></button>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

export default ConfigDiffViewTab;

