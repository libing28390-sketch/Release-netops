import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Bell,
  ChevronLeft,
  ChevronRight,
  Clock,
  GitBranch,
  HelpCircle,
  Info,
  Loader2,
  Network,
  ShieldAlert,
  ShieldCheck,
  X,
} from 'lucide-react';
import { apiRequest } from '../api/http';
import { pickLang } from '../i18n.tsx';

export type TopologyImpactCategory =
  | 'direct_adjacent'
  | 'potential_impact'
  | 'verified_alternate_path'
  | 'insufficient_evidence';

export interface TopologyImpactHighlight {
  targetIds: string[];
  directAdjacentIds: string[];
  potentialImpactIds: string[];
  alternatePathIds: string[];
  insufficientEvidenceIds: string[];
  affectedEdgeKeys?: string[];
}

export interface TopologyImpactItem {
  device_id: string;
  node_id?: string;
  hostname: string;
  category: TopologyImpactCategory;
  reason_code?: string;
  reason: string;
  evidence_source: string;
  observed_at: string | null;
  stale: boolean;
  open_alert_count?: number;
}

export interface TopologyImpactTarget {
  kind: 'node' | 'edge';
  node_id?: string | null;
  device_id?: string | null;
  hostname?: string | null;
  edge_id?: string | null;
  edge_ids?: string[];
  label?: string | null;
}

export interface TopologyImpactSummary {
  total: number;
  direct_adjacent: number;
  potential_impact: number;
  verified_alternate_path: number;
  insufficient_evidence: number;
}

export interface TopologyImpactScope {
  tenant_id?: string;
  site_id?: string | null;
  partial_scope?: boolean;
  include_stale?: boolean;
  include_alerts?: boolean;
  has_core_anchor?: boolean;
  anchor_count?: number;
}

export interface TopologyImpactAnalysisResult {
  authorized: boolean;
  error?: string | null;
  read_only?: boolean;
  analyzed_at?: string | null;
  analysis_duration_ms?: number;
  target?: TopologyImpactTarget | null;
  scope?: TopologyImpactScope;
  summary: TopologyImpactSummary;
  disclaimers: string[];
  incomplete: boolean;
  truncation_reason?: string | null;
  page: number;
  page_size: number;
  total: number;
  has_more: boolean;
  items: TopologyImpactItem[];
  highlight: TopologyImpactHighlight;
}

export interface TopologyImpactFetchParams {
  target_device_id?: string | null;
  target_node_id?: string | null;
  target_edge_id?: string | null;
  site_id?: string | null;
  include_stale?: boolean;
  page: number;
  page_size: number;
}

export interface TopologyImpactPanelProps {
  open: boolean;
  language?: string;
  /** Controlled result. When omitted and target* props are supplied, the panel queries POST /api/topology/impact-analysis. */
  result?: TopologyImpactAnalysisResult | null;
  targetDeviceId?: string | null;
  targetNodeId?: string | null;
  targetEdgeId?: string | null;
  targetLabel?: string | null;
  siteId?: string | null;
  includeStale?: boolean;
  pageSize?: number;
  loading?: boolean;
  error?: string | null;
  onFetchAnalysis?: (params: TopologyImpactFetchParams, signal?: AbortSignal) => Promise<TopologyImpactAnalysisResult>;
  onPageChange?: (page: number) => void;
  onSelectDevice?: (deviceId: string) => void;
  onHighlightChange?: (highlight: TopologyImpactHighlight | null) => void;
  onClose: () => void;
}

const CATEGORY_ORDER: TopologyImpactCategory[] = [
  'potential_impact',
  'direct_adjacent',
  'verified_alternate_path',
  'insufficient_evidence',
];

const CATEGORY_TONES: Record<
  TopologyImpactCategory,
  { chip: string; activeRing: string; badge: string }
> = {
  potential_impact: {
    chip: 'border-amber-200 bg-amber-50/80 text-amber-800 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-300',
    activeRing: 'ring-2 ring-amber-500/70',
    badge: 'bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-300',
  },
  direct_adjacent: {
    chip: 'border-sky-200 bg-sky-50/80 text-sky-800 dark:border-sky-900/60 dark:bg-sky-950/30 dark:text-sky-300',
    activeRing: 'ring-2 ring-sky-500/70',
    badge: 'bg-sky-100 text-sky-800 dark:bg-sky-950/60 dark:text-sky-300',
  },
  verified_alternate_path: {
    chip: 'border-emerald-200 bg-emerald-50/80 text-emerald-800 dark:border-emerald-900/60 dark:bg-emerald-950/30 dark:text-emerald-300',
    activeRing: 'ring-2 ring-emerald-500/70',
    badge: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300',
  },
  insufficient_evidence: {
    chip: 'border-slate-200 bg-slate-100/80 text-slate-700 dark:border-zinc-700 dark:bg-zinc-800/70 dark:text-zinc-300',
    activeRing: 'ring-2 ring-slate-500/70 dark:ring-zinc-400/70',
    badge: 'bg-slate-200/80 text-slate-700 dark:bg-zinc-800 dark:text-zinc-300',
  },
};

function defaultFetchImpact(
  params: TopologyImpactFetchParams,
  signal?: AbortSignal,
): Promise<TopologyImpactAnalysisResult> {
  return apiRequest<TopologyImpactAnalysisResult>('/api/topology/impact-analysis', {
    method: 'POST',
    signal,
    body: JSON.stringify({
      target_device_id: params.target_device_id || undefined,
      target_node_id: params.target_node_id || undefined,
      target_edge_id: params.target_edge_id || undefined,
      site_id: params.site_id || undefined,
      include_stale: Boolean(params.include_stale),
      page: params.page,
      page_size: params.page_size,
    }),
  });
}

function formatObservedAt(value: string | null | undefined, lang: string): string {
  if (!value) return pickLang(lang, '时间未知', 'Unknown time');
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return String(value);
  return parsed.toISOString().replace('T', ' ').slice(0, 19) + 'Z';
}

const TopologyImpactPanel: React.FC<TopologyImpactPanelProps> = ({
  open,
  language = 'zh',
  result: controlledResult,
  targetDeviceId,
  targetNodeId,
  targetEdgeId,
  targetLabel,
  siteId,
  includeStale = false,
  pageSize = 50,
  loading: controlledLoading,
  error: controlledError,
  onFetchAnalysis,
  onPageChange,
  onSelectDevice,
  onHighlightChange,
  onClose,
}) => {
  const L = <T,>(zh: T, en: T): T => pickLang(language, zh, en);
  const isControlled = controlledResult !== undefined;

  const [internalPage, setInternalPage] = useState(1);
  const [internalResult, setInternalResult] = useState<TopologyImpactAnalysisResult | null>(null);
  const [internalLoading, setInternalLoading] = useState(false);
  const [internalError, setInternalError] = useState<string | null>(null);
  const [activeCategory, setActiveCategory] = useState<TopologyImpactCategory | 'all'>('all');

  const onHighlightChangeRef = useRef(onHighlightChange);
  onHighlightChangeRef.current = onHighlightChange;

  const onFetchRef = useRef(onFetchAnalysis);
  onFetchRef.current = onFetchAnalysis;

  const hasTarget = Boolean(targetDeviceId || targetNodeId || targetEdgeId);

  // Reset pagination & category filter when target or scope changes.
  useEffect(() => {
    setInternalPage(1);
    setActiveCategory('all');
  }, [targetDeviceId, targetNodeId, targetEdgeId, siteId, includeStale, open]);

  // Self-fetch mode when `result` prop is omitted.
  useEffect(() => {
    if (isControlled || !open || !hasTarget) {
      if (!open && !isControlled) {
        setInternalResult(null);
        setInternalError(null);
        setInternalLoading(false);
      }
      return;
    }

    const controller = new AbortController();
    let cancelled = false;
    setInternalLoading(true);
    setInternalError(null);

    const fetcher = onFetchRef.current || defaultFetchImpact;
    fetcher(
      {
        target_device_id: targetDeviceId || null,
        target_node_id: targetNodeId || null,
        target_edge_id: targetEdgeId || null,
        site_id: siteId || null,
        include_stale: includeStale,
        page: internalPage,
        page_size: pageSize,
      },
      controller.signal,
    )
      .then((data) => {
        if (cancelled || controller.signal.aborted) return;
        setInternalResult(data);
        setInternalLoading(false);
      })
      .catch((err: unknown) => {
        if (cancelled || controller.signal.aborted) return;
        const msg = err instanceof Error ? err.message : String(err || 'Impact analysis failed');
        setInternalError(msg);
        setInternalResult(null);
        setInternalLoading(false);
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [
    isControlled,
    open,
    hasTarget,
    targetDeviceId,
    targetNodeId,
    targetEdgeId,
    siteId,
    includeStale,
    internalPage,
    pageSize,
  ]);

  const activeResult = isControlled ? (controlledResult ?? null) : internalResult;
  const isLoading = Boolean(controlledLoading ?? internalLoading);
  const errorMessage = controlledError ?? internalError;

  // Emit highlight to TopologyGraph when active, and clear cleanly on close/unmount/unauthorized.
  useEffect(() => {
    const emit = onHighlightChangeRef.current;
    if (!emit) return;
    if (open && activeResult && activeResult.authorized && activeResult.highlight) {
      emit(activeResult.highlight);
    } else {
      emit(null);
    }
  }, [open, activeResult]);

  useEffect(() => {
    return () => {
      onHighlightChangeRef.current?.(null);
    };
  }, []);

  const categoryLabels: Record<TopologyImpactCategory, string> = useMemo(
    () => ({
      potential_impact: L('潜在影响', 'Potential impact'),
      direct_adjacent: L('直接相邻', 'Direct adjacent'),
      verified_alternate_path: L('已验证替代路径', 'Verified alternate path'),
      insufficient_evidence: L('证据不足', 'Insufficient evidence'),
    }),
    [language],
  );

  const disclaimerMessages = useMemo(() => {
    const codes = activeResult?.disclaimers || ['physical_dependency_only'];
    const map: Record<string, string> = {
      physical_dependency_only: L(
        '仅基于当前已观测拓扑关系分析物理依赖，不代表已确认的业务实际中断（需独立可达性证据）。',
        'Physical dependency analysis only — does not confirm actual business outage without independent reachability evidence.',
      ),
      partial_scope_boundary: L(
        '当前处于部分权限范围视图，范围外链路不可见，不可据此推断全网单点故障。',
        'Partial authorization scope: out-of-scope links are hidden; global single point of failure cannot be inferred.',
      ),
      missing_core_anchor: L(
        '当前视图缺少核心/边界锚点，无法判断上下游方向，相关设备已标为证据不足。',
        'No core or boundary anchor detected; upstream/downstream direction cannot be determined.',
      ),
      stale_evidence_present: L(
        '分析涉及过期/陈旧拓扑证据，依赖过期链路的路径不可视为已验证冗余。',
        'Stale or expired topology evidence is present; paths relying on stale links are not verified redundancy.',
      ),
      forwarding_state_unverified: L(
        '包含堆叠、MLAG、STP 或路由关系，未结合实时转发表与阻塞状态验证。',
        'Involves stack, MLAG, STP, or routing relations without live forwarding/blocking state verification.',
      ),
    };
    const out: string[] = [];
    for (const code of codes) {
      if (code === 'analysis_timeout_incomplete') continue;
      if (map[code] && !out.includes(map[code])) out.push(map[code]);
    }
    if (out.length === 0) out.push(map.physical_dependency_only);
    return out;
  }, [activeResult?.disclaimers, language]);

  const visibleItems = useMemo(() => {
    const raw = activeResult?.items || [];
    if (activeCategory === 'all') return raw;
    return raw.filter((item) => item.category === activeCategory);
  }, [activeResult?.items, activeCategory]);

  if (!open) return null;

  const currentPage = activeResult?.page ?? internalPage;
  const activePageSize = activeResult?.page_size ?? pageSize;
  const totalCount = activeResult?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(totalCount / Math.max(1, activePageSize)));
  const resolvedTargetLabel =
    activeResult?.target?.label ||
    activeResult?.target?.hostname ||
    targetLabel ||
    targetDeviceId ||
    targetNodeId ||
    targetEdgeId ||
    L('未选择目标', 'No target selected');

  const handlePageMove = (nextPage: number) => {
    const clamped = Math.max(1, Math.min(nextPage, totalPages));
    if (clamped === currentPage) return;
    if (onPageChange) {
      onPageChange(clamped);
    } else {
      setInternalPage(clamped);
    }
  };

  const handleClose = () => {
    onHighlightChangeRef.current?.(null);
    onClose();
  };

  const renderCategoryIcon = (category: TopologyImpactCategory) => {
    switch (category) {
      case 'potential_impact':
        return <AlertTriangle size={12} />;
      case 'direct_adjacent':
        return <Network size={12} />;
      case 'verified_alternate_path':
        return <ShieldCheck size={12} />;
      default:
        return <HelpCircle size={12} />;
    }
  };

  return (
    <aside
      role="region"
      aria-label={L('故障可能影响范围分析面板', 'Failure impact scope analysis panel')}
      data-testid="topology-impact-panel"
      className="flex h-full max-h-[80vh] w-full max-w-md flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white text-slate-800 shadow-xl dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-100"
    >
      {/* Header */}
      <div className="flex items-start justify-between gap-2 border-b border-slate-200 px-4 py-3 dark:border-zinc-800">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <GitBranch size={15} className="shrink-0 text-amber-600 dark:text-amber-400" />
            <h3 className="truncate text-sm font-bold text-slate-900 dark:text-zinc-100">
              {L('故障可能影响范围', 'Possible Failure Impact')}
            </h3>
            <span className="shrink-0 rounded-full border border-slate-200 bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-600 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-300">
              {L('只读', 'Read-only')}
            </span>
          </div>
          <div className="mt-1 truncate text-xs text-slate-500 dark:text-zinc-400">
            <span>{L('模拟失效目标：', 'Simulated target: ')}</span>
            <span className="font-semibold text-slate-800 dark:text-zinc-200" data-testid="impact-target-label">
              {resolvedTargetLabel}
            </span>
          </div>
        </div>
        <button
          type="button"
          onClick={handleClose}
          aria-label={L('退出影响分析并恢复原图', 'Exit impact analysis and restore view')}
          data-testid="impact-close-btn"
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-slate-200 text-slate-500 transition-colors hover:bg-slate-100 hover:text-slate-900 dark:border-zinc-700 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100"
        >
          <X size={14} />
        </button>
      </div>

      {/* Disclaimer Banner */}
      <div
        data-testid="impact-disclaimer-banner"
        className="border-b border-amber-200/80 bg-amber-50/70 px-4 py-2.5 text-[11px] leading-relaxed text-amber-900 dark:border-amber-900/50 dark:bg-amber-950/30 dark:text-amber-200"
      >
        <div className="flex items-start gap-2">
          <Info size={14} className="mt-0.5 shrink-0 text-amber-600 dark:text-amber-400" />
          <ul className="space-y-1">
            {disclaimerMessages.map((msg, idx) => (
              <li key={idx}>{msg}</li>
            ))}
          </ul>
        </div>
      </div>

      {/* Timeout / Incomplete Banner */}
      {activeResult?.incomplete && (
        <div
          role="status"
          data-testid="impact-incomplete-banner"
          className="flex items-center gap-2 border-b border-rose-200 bg-rose-50 px-4 py-2 text-xs font-medium text-rose-800 dark:border-rose-900/60 dark:bg-rose-950/40 dark:text-rose-200"
        >
          <Clock size={14} className="shrink-0" />
          <span>
            {activeResult.truncation_reason === 'timeout'
              ? L(
                  '分析已触发超时保护，当前结果不完整，请缩小站点范围或重试。',
                  'Analysis reached timeout limit; results are incomplete. Narrow site scope or retry.',
                )
              : L('分析结果不完整，请谨慎参考。', 'Analysis results are incomplete.')}
          </span>
        </div>
      )}

      {/* Body */}
      <div className="flex-1 overflow-y-auto px-4 py-3">
        {isLoading ? (
          <div className="flex flex-col items-center justify-center gap-2 py-10 text-xs text-slate-500 dark:text-zinc-400">
            <Loader2 size={20} className="animate-spin text-sky-600 dark:text-sky-400" />
            <span>{L('正在基于当前授权拓扑执行只读遍历...', 'Running read-only traversal on authorized topology...')}</span>
          </div>
        ) : errorMessage ? (
          <div
            role="alert"
            data-testid="impact-error-banner"
            className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs text-rose-800 dark:border-rose-900/60 dark:bg-rose-950/30 dark:text-rose-200"
          >
            <div className="flex items-center gap-1.5 font-semibold">
              <ShieldAlert size={14} />
              <span>{L('影响分析请求失败', 'Impact analysis failed')}</span>
            </div>
            <p className="mt-1 opacity-90">{errorMessage}</p>
          </div>
        ) : !activeResult ? (
          <div className="py-10 text-center text-xs text-slate-500 dark:text-zinc-400">
            {L('请在拓扑图中选择设备或链路发起只读影响分析。', 'Select a device or link to run read-only impact analysis.')}
          </div>
        ) : !activeResult.authorized ? (
          <div
            role="alert"
            data-testid="impact-unauthorized-banner"
            className="rounded-xl border border-rose-200 bg-rose-50 p-3.5 text-xs text-rose-800 dark:border-rose-900/60 dark:bg-rose-950/30 dark:text-rose-200"
          >
            <div className="flex items-center gap-1.5 font-semibold">
              <ShieldAlert size={14} />
              <span>{L('目标不在当前授权范围内', 'Target is outside authorized scope')}</span>
            </div>
            <p className="mt-1 opacity-90">
              {L(
                '权限校验已拒绝该查询，未返回任何受限设备信息。',
                'Authorization failed closed; no hidden device details or counts are disclosed.',
              )}
            </p>
          </div>
        ) : (
          <>
            {/* Category Summary Grid */}
            <div className="grid grid-cols-2 gap-2" data-testid="impact-summary-grid">
              {CATEGORY_ORDER.map((cat) => {
                const count = activeResult.summary[cat] ?? 0;
                const isSelected = activeCategory === cat;
                const tone = CATEGORY_TONES[cat];
                return (
                  <button
                    key={cat}
                    type="button"
                    data-testid={`impact-summary-${cat}`}
                    onClick={() => setActiveCategory((prev) => (prev === cat ? 'all' : cat))}
                    className={`flex flex-col items-start rounded-xl border px-2.5 py-2 text-left transition-all ${tone.chip} ${isSelected ? tone.activeRing : ''}`}
                  >
                    <span className="flex items-center gap-1 text-[11px] font-semibold">
                      {renderCategoryIcon(cat)}
                      <span>{categoryLabels[cat]}</span>
                    </span>
                    <span className="mt-1 text-lg font-extrabold tabular-nums">{count}</span>
                  </button>
                );
              })}
            </div>

            {activeCategory !== 'all' && (
              <div className="mt-2 flex items-center justify-between text-[11px] text-slate-500 dark:text-zinc-400">
                <span>
                  {L('当前筛选：', 'Filtered: ')}
                  <strong className="text-slate-700 dark:text-zinc-200">{categoryLabels[activeCategory]}</strong>
                </span>
                <button
                  type="button"
                  onClick={() => setActiveCategory('all')}
                  className="font-semibold text-sky-600 hover:underline dark:text-sky-400"
                >
                  {L('显示全部', 'Show all')}
                </button>
              </div>
            )}

            {/* Item List */}
            <div className="mt-3 space-y-2" data-testid="impact-item-list">
              {visibleItems.length === 0 ? (
                <div className="rounded-xl border border-dashed border-slate-200 px-3 py-6 text-center text-xs text-slate-500 dark:border-zinc-700 dark:text-zinc-400">
                  {L('当前页无匹配项', 'No matching devices on this page')}
                </div>
              ) : (
                visibleItems.map((item) => {
                  const tone = CATEGORY_TONES[item.category] || CATEGORY_TONES.insufficient_evidence;
                  const showAlertBadge = typeof item.open_alert_count === 'number';
                  return (
                    <div
                      key={item.device_id}
                      data-testid={`impact-item-${item.device_id}`}
                      className="rounded-xl border border-slate-200/90 bg-slate-50/70 p-2.5 text-xs dark:border-zinc-800 dark:bg-zinc-800/50"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0 flex-1">
                          {onSelectDevice ? (
                            <button
                              type="button"
                              onClick={() => onSelectDevice(item.device_id)}
                              className="max-w-full truncate text-left font-bold text-slate-900 hover:text-sky-600 hover:underline dark:text-zinc-100 dark:hover:text-sky-400"
                            >
                              {item.hostname}
                            </button>
                          ) : (
                            <div className="truncate font-bold text-slate-900 dark:text-zinc-100">{item.hostname}</div>
                          )}
                          <div className="truncate font-mono text-[10px] text-slate-400 dark:text-zinc-500">
                            {item.device_id}
                          </div>
                        </div>
                        <span
                          className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-bold ${tone.badge}`}
                        >
                          {renderCategoryIcon(item.category)}
                          <span>{categoryLabels[item.category]}</span>
                        </span>
                      </div>

                      <p className="mt-1.5 text-[11px] leading-snug text-slate-700 dark:text-zinc-300">
                        {item.reason}
                      </p>

                      <div className="mt-2 flex flex-wrap items-center gap-2 text-[10px] text-slate-500 dark:text-zinc-400">
                        <span>
                          {L('来源：', 'Source: ')}
                          <strong className="font-semibold text-slate-700 dark:text-zinc-200">
                            {item.evidence_source || 'topology'}
                          </strong>
                        </span>
                        <span>·</span>
                        <span className="tabular-nums">{formatObservedAt(item.observed_at, language)}</span>
                        {item.stale && (
                          <span className="rounded bg-amber-100 px-1.5 py-0.5 font-semibold text-amber-800 dark:bg-amber-950/60 dark:text-amber-300">
                            {L('证据过期', 'Stale')}
                          </span>
                        )}
                        {showAlertBadge && (
                          <span
                            data-testid={`impact-alert-badge-${item.device_id}`}
                            className="inline-flex items-center gap-1 rounded bg-rose-100 px-1.5 py-0.5 font-semibold text-rose-800 dark:bg-rose-950/60 dark:text-rose-300"
                          >
                            <Bell size={10} />
                            <span>
                              {L('告警', 'Alerts')}: {item.open_alert_count}
                            </span>
                          </span>
                        )}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </>
        )}
      </div>

      {/* Footer: Pagination + Exit */}
      <div className="flex items-center justify-between gap-2 border-t border-slate-200 bg-slate-50/70 px-4 py-2.5 text-xs dark:border-zinc-800 dark:bg-zinc-950/40">
        {activeResult && activeResult.authorized ? (
          <div className="flex items-center gap-2 text-[11px] text-slate-600 dark:text-zinc-400">
            <span className="tabular-nums" data-testid="impact-pagination-info">
              {L(`共 ${totalCount} 台 · 第 ${currentPage}/${totalPages} 页`, `${totalCount} total · Page ${currentPage}/${totalPages}`)}
            </span>
            <div className="flex items-center gap-1">
              <button
                type="button"
                disabled={currentPage <= 1 || isLoading}
                onClick={() => handlePageMove(currentPage - 1)}
                aria-label={L('上一页', 'Previous page')}
                data-testid="impact-prev-page"
                className="inline-flex h-6 w-6 items-center justify-center rounded border border-slate-200 bg-white text-slate-600 disabled:opacity-40 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-300"
              >
                <ChevronLeft size={13} />
              </button>
              <button
                type="button"
                disabled={!activeResult.has_more && currentPage >= totalPages || isLoading}
                onClick={() => handlePageMove(currentPage + 1)}
                aria-label={L('下一页', 'Next page')}
                data-testid="impact-next-page"
                className="inline-flex h-6 w-6 items-center justify-center rounded border border-slate-200 bg-white text-slate-600 disabled:opacity-40 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-300"
              >
                <ChevronRight size={13} />
              </button>
            </div>
          </div>
        ) : (
          <span className="text-[11px] text-slate-500 dark:text-zinc-400">
            {L('不影响原始拓扑数据', 'Original topology is unchanged')}
          </span>
        )}
        <button
          type="button"
          onClick={handleClose}
          data-testid="impact-exit-btn"
          className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 transition-colors hover:bg-slate-100 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-200 dark:hover:bg-zinc-700"
        >
          {L('退出分析', 'Exit')}
        </button>
      </div>
    </aside>
  );
};

export default TopologyImpactPanel;
