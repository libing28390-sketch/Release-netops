import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { RefreshCw, ShieldAlert, ShieldCheck, GitCompare, RotateCcw, Download, ChevronDown, ChevronRight, AlertTriangle, TrendingUp, X } from 'lucide-react';
import PageHero from '../components/PageHero';
import { ActionButton } from '../components/ui/ActionIconButton';
import { apiRequest } from '../api/http';
import { useApiQuery } from '../hooks/useApiQuery';
import { useIsMobile } from '../hooks/useIsMobile';
import { MobileBottomSheet } from '../components/ui/MobileBottomSheet';
import { MobileCard, MobileCardField, MobileCardList } from '../components/ui/MobileCardList';

interface DriftItem {
  device_id: string; hostname: string; ip_address: string; platform: string; device_status: string; drift_status: string;
  added_lines: number; removed_lines: number; changed_lines: number; last_checked: string; baseline_time: string;
  current_time: string; baseline_snapshot_id?: string; current_snapshot_id?: string; diff_mode?: 'normalized' | 'raw';
}
interface DiffBlock { header: string; lines: { type: 'add' | 'remove' | 'context'; content: string }[] }
interface DiffDetail { device_id: string; hostname: string; mode?: 'normalized' | 'raw'; baseline: { id: string; timestamp: string; trigger: string }; current: { id: string; timestamp: string; trigger: string }; added: number; removed: number; changed: number; has_drift: boolean; blocks: DiffBlock[] }
interface ScanResponse { items?: DriftItem[]; total?: number; drifted?: number; compliant?: number; no_baseline?: number; scan_in_progress?: boolean; scan_started?: boolean }
interface ConfigDriftTabProps { language: string; t: (key: string) => string }

const ConfigDriftTab: React.FC<ConfigDriftTabProps> = ({ language }) => {
  const zh = language === 'zh';
  const L = <T,>(a: T, b: T): T => (zh ? a : b);
  const isMobile = useIsMobile();
  const [searchParams] = useSearchParams();
  const siteId = searchParams.get('site_id') || 'all';
  const scanQuery = useApiQuery<ScanResponse>(`/api/config-drift/scan?site_id=${encodeURIComponent(siteId)}`, { staleTimeMs: 30_000 });
  const items = scanQuery.data?.items || [];
  const summary = { total: scanQuery.data?.total || 0, drifted: scanQuery.data?.drifted || 0, compliant: scanQuery.data?.compliant || 0, no_baseline: scanQuery.data?.no_baseline || 0 };
  const scanInProgress = Boolean(scanQuery.data?.scan_in_progress);
  const [forceScanning, setForceScanning] = useState(false);
  const [actionError, setActionError] = useState('');
  const [selectedDevice, setSelectedDevice] = useState<DriftItem | null>(null);
  const [diff, setDiff] = useState<DiffDetail | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);
  const [diffError, setDiffError] = useState('');
  const [rollbackPreview, setRollbackPreview] = useState<string[] | null>(null);
  const [selectedLines, setSelectedLines] = useState<Set<number>>(new Set());
  const [expandedBlocks, setExpandedBlocks] = useState<Set<number>>(new Set());
  const [filterStatus, setFilterStatus] = useState('all');
  const diffAbortRef = useRef<AbortController | null>(null);
  const diffSeqRef = useRef(0);
  const rollbackAbortRef = useRef<AbortController | null>(null);
  const rollbackSeqRef = useRef(0);
  const scanAbortRef = useRef<AbortController | null>(null);
  useEffect(() => () => {
    diffAbortRef.current?.abort();
    rollbackAbortRef.current?.abort();
    scanAbortRef.current?.abort();
  }, []);
  useEffect(() => {
    if (!scanInProgress) return;
    const timer = window.setInterval(() => {
      void scanQuery.refetch();
    }, 2000);
    return () => window.clearInterval(timer);
  }, [scanInProgress, scanQuery.refetch]);
  const handleForceScan = useCallback(async () => {
    scanAbortRef.current?.abort();
    const ctrl = new AbortController();
    scanAbortRef.current = ctrl;
    setForceScanning(true);
    setActionError('');
    try {
      const data = await apiRequest<ScanResponse>(
        `/api/config-drift/scan?force=true&site_id=${encodeURIComponent(siteId)}`,
        { signal: ctrl.signal },
      );
      if (ctrl.signal.aborted) return;
      scanQuery.mutate(data);
    } catch (e) {
      if (ctrl.signal.aborted) return;
      setActionError(e instanceof Error ? e.message : L('触发全量扫描失败', 'Failed to start drift scan'));
    } finally {
      if (!ctrl.signal.aborted) setForceScanning(false);
    }
  }, [siteId, scanQuery.mutate, zh]);
  const removeLineIndices = useMemo(() => {
    if (!diff) return [] as Array<Array<number | null>>;
    let idx = 0;
    return diff.blocks.map((block) =>
      block.lines.map((line) => (line.type === 'remove' ? ++idx : null)),
    );
  }, [diff]);
  const loadDiff = async (item: DriftItem) => {
    diffAbortRef.current?.abort();
    rollbackAbortRef.current?.abort();
    const seq = ++diffSeqRef.current;
    rollbackSeqRef.current += 1;
    setSelectedDevice(item); setDiff(null); setDiffError(''); setRollbackPreview(null); setSelectedLines(new Set()); setExpandedBlocks(new Set());
    if (item.drift_status !== 'drifted') {
      setDiffLoading(false);
      return;
    }
    const ctrl = new AbortController();
    diffAbortRef.current = ctrl;
    setDiffLoading(true);
    try {
      const p = new URLSearchParams({ ...(item.baseline_snapshot_id ? { baseline_id: item.baseline_snapshot_id } : {}), ...(item.current_snapshot_id ? { current_id: item.current_snapshot_id } : {}) });
      const data = await apiRequest<DiffDetail>(`/api/config-drift/device/${item.device_id}/diff?${p}`, { signal: ctrl.signal });
      if (ctrl.signal.aborted || seq !== diffSeqRef.current) return;
      setDiff(data); setExpandedBlocks(new Set(data.blocks.map((_, i) => i)));
    } catch (e) {
      if (ctrl.signal.aborted || seq !== diffSeqRef.current) return;
      setDiffError(e instanceof Error ? e.message : L('差异加载失败', 'Failed to load diff'));
    } finally {
      if (seq === diffSeqRef.current) setDiffLoading(false);
    }
  };
  const previewRollback = async (mode: 'full' | 'selective') => {
    const baselineId = selectedDevice?.baseline_snapshot_id || diff?.baseline?.id;
    if (!selectedDevice || !baselineId) return;
    rollbackAbortRef.current?.abort();
    const ctrl = new AbortController();
    rollbackAbortRef.current = ctrl;
    const seq = ++rollbackSeqRef.current;
    try {
      const data = await apiRequest<{ commands?: string[] }>('/api/config-drift/rollback-preview', {
        method: 'POST',
        signal: ctrl.signal,
        body: JSON.stringify({
          device_id: selectedDevice.device_id,
          snapshot_id: baselineId,
          mode: diff?.mode || selectedDevice.diff_mode || 'normalized',
          selected_lines: mode === 'selective' ? Array.from(selectedLines).sort((a, b) => a - b) : [],
        }),
      });
      if (ctrl.signal.aborted || seq !== rollbackSeqRef.current) return;
      setRollbackPreview(data.commands || []);
    } catch (e) {
      if (ctrl.signal.aborted || seq !== rollbackSeqRef.current) return;
      setDiffError(e instanceof Error ? e.message : L('回滚预览失败', 'Rollback preview failed'));
    }
  };
  const handleExport = async () => {
    if (!items.length) return;
    setActionError('');
    try {
      const XLSX = await import('xlsx');
      const ws = XLSX.utils.json_to_sheet(items.map((i) => ({
        Hostname: i.hostname, IP: i.ip_address, Platform: i.platform, Status: i.drift_status,
        'Added Lines': i.added_lines, 'Removed Lines': i.removed_lines, 'Changed Lines': i.changed_lines,
        'Last Checked': i.last_checked ? new Date(i.last_checked).toLocaleString() : '',
        'Baseline Time': i.baseline_time ? new Date(i.baseline_time).toLocaleString() : '',
      })));
      const wb = XLSX.utils.book_new(); XLSX.utils.book_append_sheet(wb, ws, 'Config Drift');
      XLSX.writeFile(wb, `config_drift_report_${new Date().toISOString().replace(/[-:]/g, '').replace('T', '_').slice(0, 15)}.xlsx`);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : L('导出报告失败', 'Failed to export report'));
    }
  };
  const filtered = filterStatus === 'all' ? items : items.filter((i) => i.drift_status === filterStatus);
  const statusMap: Record<string, string> = zh ? { drifted: '已漂移', compliant: '一致', no_baseline: '无基线', error: '错误' } : { drifted: 'Drifted', compliant: 'Compliant', no_baseline: 'No Baseline', error: 'Error' };
  const diffDetailBody = !selectedDevice ? (
    <div className="flex flex-col items-center justify-center h-[500px]"><GitCompare size={40} className="text-black/10 mb-3" /><p className="text-sm text-black/30">{L('选择设备查看漂移详情', 'Select a device to view drift details')}</p></div>
  ) : diffLoading ? (
    <div className="flex items-center justify-center h-[260px] md:h-[500px]"><RefreshCw size={24} className="animate-spin text-[#00bceb]" /></div>
  ) : diffError ? (
    <div className="flex flex-col items-center justify-center h-[260px] md:h-[500px] text-rose-600 text-sm gap-2 px-4 text-center"><AlertTriangle size={28} /><p>{diffError}</p></div>
  ) : selectedDevice.drift_status !== 'drifted' ? (
    <div className="flex flex-col items-center justify-center h-[260px] md:h-[500px] px-4 text-center">
      {selectedDevice.drift_status === 'compliant' ? (<><ShieldCheck size={40} className="text-emerald-400 mb-3" /><p className="text-sm text-emerald-600 font-semibold">{L('配置一致，无漂移', 'Configuration is compliant')}</p></>) : (<><AlertTriangle size={40} className="text-black/10 mb-3" /><p className="text-sm text-black/30">{L('该设备只有一个快照，无法对比', 'Only one snapshot exists, cannot compare')}</p></>)}
    </div>
  ) : diff ? (
    <div className="flex flex-col h-full">
      <div className="px-3 py-2.5 sm:px-4 sm:py-3 border-b border-black/5 bg-black/[0.02] flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold text-[#00172D]">{diff.hostname}</p>
          <p className="text-[11px] text-black/40">{L('基线', 'Baseline')}: {new Date(diff.baseline.timestamp).toLocaleString()} → {L('当前', 'Current')}: {new Date(diff.current.timestamp).toLocaleString()}</p>
        </div>
        <div className="flex items-center gap-3 text-xs monitoring-data shrink-0"><span className="text-emerald-600">+{diff.added}</span><span className="text-red-500">-{diff.removed}</span></div>
      </div>
      <div className="flex-1 overflow-y-auto max-h-[440px] md:max-h-[440px]">
        {diff.blocks.map((block, bi) => (
          <div key={bi} className="border-b border-black/5">
            <button onClick={() => setExpandedBlocks((p) => { const n = new Set(p); n.has(bi) ? n.delete(bi) : n.add(bi); return n; })} className="w-full text-left px-3 py-2 sm:px-4 bg-blue-50/50 text-xs font-mono text-blue-700 flex items-center gap-2 hover:bg-blue-50">
              {expandedBlocks.has(bi) ? <ChevronDown size={12} /> : <ChevronRight size={12} />}<span className="truncate">{block.header}</span>
            </button>
            {expandedBlocks.has(bi) && (
              <div className="font-mono text-xs leading-6">
                {block.lines.map((line, li) => {
                  const removeIdx = removeLineIndices[bi]?.[li] ?? null;
                  return (
                    <div key={li} className={`px-3 sm:px-4 flex items-start gap-1 ${line.type === 'add' ? 'bg-emerald-50 text-emerald-800' : line.type === 'remove' ? 'bg-red-50 text-red-800' : 'text-black/50'}`}>
                      {removeIdx !== null && <input type="checkbox" checked={selectedLines.has(removeIdx)} onChange={() => setSelectedLines((p) => { const n = new Set(p); n.has(removeIdx) ? n.delete(removeIdx) : n.add(removeIdx); return n; })} className="mt-1.5 shrink-0 accent-[#00bceb]" />}
                      <span className="w-5 shrink-0 text-right text-black/20 select-none">{line.type === 'add' ? '+' : line.type === 'remove' ? '-' : ' '}</span>
                      <span className="flex-1 whitespace-pre-wrap break-all">{line.content}</span>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        ))}
      </div>
      {!isMobile && (
        <div className="px-4 py-3 border-t border-black/5 bg-black/[0.02] flex flex-wrap items-center gap-3">
          <button onClick={() => void previewRollback('selective')} disabled={selectedLines.size === 0} className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-orange-500 text-white text-xs font-semibold hover:bg-orange-600 disabled:opacity-40"><RotateCcw size={12} />{L(`选择性回滚 (${selectedLines.size})`, `Selective Rollback (${selectedLines.size})`)}</button>
          <button onClick={() => void previewRollback('full')} className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-black/10 text-black/60 text-xs font-medium hover:border-[#00bceb]/30 hover:text-[#00bceb]"><RotateCcw size={12} />{L('完整回滚预览', 'Full Rollback Preview')}</button>
        </div>
      )}
      {rollbackPreview && (
        <div className="px-3 py-3 sm:px-4 border-t border-black/5 bg-amber-50/50 max-h-[200px] overflow-y-auto">
          <p className="text-xs font-semibold text-amber-700 mb-2">{L(`回滚命令预览 (${rollbackPreview.length} 行)`, `Rollback Preview (${rollbackPreview.length} lines)`)}</p>
          <pre className="font-mono text-[11px] text-amber-900 whitespace-pre-wrap break-all">{rollbackPreview.join('\n')}</pre>
        </div>
      )}
    </div>
  ) : null;
  return (
    <div className="flex flex-col h-full overflow-hidden">
      <PageHero
        icon={TrendingUp}
        title={L('配置漂移检测', 'Configuration Drift')}
        subtitle={L('对比设备当前配置与基线快照，发现未授权变更', 'Compare current configs against baselines to detect unauthorized changes')}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <ActionButton icon={Download} variant="accent" size="md" onClick={() => void handleExport()} title={L('导出报告', 'Export')}>{L('导出', 'Export')}</ActionButton>
            <ActionButton icon={RefreshCw} variant="primary" size="md" onClick={() => void handleForceScan()} disabled={scanQuery.isFetching || forceScanning || scanInProgress} iconClassName={scanQuery.isFetching || forceScanning || scanInProgress ? 'animate-spin' : undefined}>{scanInProgress ? L('扫描中...', 'Scanning...') : L('扫描全部设备', 'Scan All Devices')}</ActionButton>
          </div>
        }
      />
      <div className="flex-1 overflow-auto px-3 py-3 sm:px-6 sm:py-5 space-y-4 sm:space-y-5">
        {actionError && (
          <div role="alert" className="flex items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-xs text-rose-700">
            <AlertTriangle size={14} /><span className="flex-1">{actionError}</span>
            <button type="button" onClick={() => setActionError('')} aria-label={L('关闭错误提示', 'Dismiss error')}><X size={14} /></button>
          </div>
        )}
        {scanQuery.error && (
          <div role="alert" className="flex items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-xs text-rose-700">
            <AlertTriangle size={14} /><span className="flex-1">{scanQuery.error.message}</span>
            <button type="button" onClick={() => void scanQuery.refetch()} className="font-bold underline">{L('重试', 'Retry')}</button>
          </div>
        )}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          {[
            { label: L('设备总数', 'Total'), value: summary.total, color: 'text-[#00172D]', border: '' },
            { label: L('已漂移', 'Drifted'), value: summary.drifted, color: summary.drifted > 0 ? 'text-red-600' : 'text-emerald-600', border: summary.drifted > 0 ? 'border-l-[3px] border-l-red-500' : '' },
            { label: L('一致', 'Compliant'), value: summary.compliant, color: 'text-emerald-600', border: '' },
            { label: L('无基线', 'No Baseline'), value: summary.no_baseline, color: summary.no_baseline > 0 ? 'text-orange-500' : 'text-black/40', border: summary.no_baseline > 0 ? 'border-l-[3px] border-l-orange-400' : '' },
          ].map((c) => (
            <div key={c.label} className={`bg-white px-4 py-3.5 sm:px-5 sm:py-4 rounded-2xl shadow-sm border border-black/5 ${c.border}`}>
              <p className="text-[11px] font-bold uppercase tracking-wider text-black/30 mb-1">{c.label}</p>
              <p className={`text-2xl font-bold monitoring-data ${c.color}`}>{c.value}</p>
            </div>
          ))}
        </div>
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          <div className="lg:col-span-5 bg-white rounded-2xl border border-black/5 shadow-sm overflow-hidden">
            <div className="px-4 py-3 border-b border-black/5 bg-black/[0.02] flex flex-wrap items-center justify-between gap-2">
              <span className="text-sm font-semibold text-[#00172D]">{L('设备列表', 'Devices')}</span>
              <select value={filterStatus} onChange={(e) => setFilterStatus(e.target.value)} className="min-h-[36px] text-xs bg-white border border-black/10 rounded-lg px-2 py-1 outline-none sm:min-h-0">
                <option value="all">{L('全部', 'All')}</option>
                <option value="drifted">{L('已漂移', 'Drifted')}</option>
                <option value="compliant">{L('一致', 'Compliant')}</option>
                <option value="no_baseline">{L('无基线', 'No Baseline')}</option>
              </select>
            </div>
            {isMobile ? (
              <div className="p-2.5">
                {filtered.length === 0 ? (
                  <div className="py-12 text-center text-sm text-black/30">{scanQuery.isFetching ? L('扫描中...', 'Scanning...') : L('暂无数据，请点击扫描', 'No data. Click scan to start.')}</div>
                ) : (
                  <MobileCardList>
                    {filtered.map((item) => (
                      <MobileCard
                        key={item.device_id}
                        onClick={() => void loadDiff(item)}
                        title={item.hostname || item.device_id}
                        subtitle={`${item.ip_address} · ${item.platform}`}
                        badge={
                          <span className={`inline-flex text-[10px] font-bold uppercase px-2 py-0.5 rounded-full ${item.drift_status === 'drifted' ? 'bg-red-100 text-red-700' : item.drift_status === 'compliant' ? 'bg-emerald-100 text-emerald-700' : 'bg-black/5 text-black/40'}`}>
                            {statusMap[item.drift_status] || item.drift_status}
                          </span>
                        }
                      >
                        {item.drift_status === 'drifted' && (
                          <MobileCardField
                            label={L('变更行数', 'Diff lines')}
                            value={<span className="monitoring-data"><span className="text-emerald-600">+{item.added_lines}</span> <span className="text-red-500">-{item.removed_lines}</span></span>}
                          />
                        )}
                      </MobileCard>
                    ))}
                  </MobileCardList>
                )}
              </div>
            ) : (
              <div className="max-h-[600px] overflow-y-auto divide-y divide-black/5">
                {filtered.length === 0 ? (
                  <div className="py-12 text-center text-sm text-black/30">{scanQuery.isFetching ? L('扫描中...', 'Scanning...') : L('暂无数据，请点击扫描', 'No data. Click scan to start.')}</div>
                ) : filtered.map((item) => (
                  <button key={item.device_id} onClick={() => void loadDiff(item)} className={`w-full text-left px-4 py-3 hover:bg-black/[0.02] ${selectedDevice?.device_id === item.device_id ? 'bg-[#00bceb]/5 border-l-[3px] border-l-[#00bceb]' : ''}`}>
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2">
                        {item.drift_status === 'drifted' ? <ShieldAlert size={16} className="text-red-500" /> : item.drift_status === 'compliant' ? <ShieldCheck size={16} className="text-emerald-500" /> : <AlertTriangle size={16} className="text-black/30" />}
                        <div><p className="text-sm font-semibold text-[#00172D]">{item.hostname || item.device_id}</p><p className="text-[11px] text-black/40">{item.ip_address} · {item.platform}</p></div>
                      </div>
                      <div className="text-right">
                        <span className={`text-[10px] font-bold uppercase px-2 py-0.5 rounded-full ${item.drift_status === 'drifted' ? 'bg-red-100 text-red-700' : item.drift_status === 'compliant' ? 'bg-emerald-100 text-emerald-700' : 'bg-black/5 text-black/40'}`}>{statusMap[item.drift_status] || item.drift_status}</span>
                        {item.drift_status === 'drifted' && <p className="text-[10px] text-black/40 mt-1 monitoring-data">+{item.added_lines} -{item.removed_lines}</p>}
                      </div>
                    </div>
                  </button>
                ))}
              </div>
            )}
          </div>
          {!isMobile && (
            <div className="lg:col-span-7 bg-white rounded-2xl border border-black/5 shadow-sm overflow-hidden">
              {diffDetailBody}
            </div>
          )}
        </div>
      </div>
      {isMobile && (
        <MobileBottomSheet
          open={Boolean(selectedDevice)}
          onClose={() => setSelectedDevice(null)}
          title={selectedDevice?.hostname || selectedDevice?.device_id || L('漂移详情', 'Drift Details')}
          subtitle={selectedDevice ? `${selectedDevice.ip_address} · ${selectedDevice.platform}` : undefined}
          fullScreen
          closeLabel={L('关闭', 'Close')}
          footer={
            selectedDevice?.drift_status === 'drifted' && diff ? (
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => void previewRollback('selective')}
                  disabled={selectedLines.size === 0}
                  className="inline-flex min-h-[40px] flex-1 items-center justify-center gap-1.5 rounded-xl bg-orange-500 px-3 text-xs font-semibold text-white disabled:opacity-40"
                >
                  <RotateCcw size={13} />{L(`选择性回滚 (${selectedLines.size})`, `Selective (${selectedLines.size})`)}
                </button>
                <button
                  type="button"
                  onClick={() => void previewRollback('full')}
                  className="inline-flex min-h-[40px] flex-1 items-center justify-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-700"
                >
                  <RotateCcw size={13} />{L('完整回滚预览', 'Full Preview')}
                </button>
              </div>
            ) : undefined
          }
        >
          {diffDetailBody}
        </MobileBottomSheet>
      )}
    </div>
  );
};

export default ConfigDriftTab;

