import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Activity,
  BarChart2,
  Clock,
  ExternalLink,
  Layers,
  Maximize2,
  Minimize2,
  Monitor,
  RefreshCw,
  Server,
  ShieldCheck,
  Wifi,
  Globe,
  HardDrive,
  FileSpreadsheet,
} from 'lucide-react';
import PageHero from '../components/PageHero';
import ExportTableModal from '../components/ExportTableModal';
import { GRAFANA_DASHBOARD_NAVIGATION } from '../generated/grafana_dashboard_navigation';

interface GrafanaDashboardPageProps {
  language: 'zh' | 'en';
}

type GrafanaStatus = 'checking' | 'ready' | 'unavailable';
const OUTBOUND_DASHBOARD_VARIABLE_NAMES = ['site', 'vendor', 'role', 'device', 'interface_role', 'interface'] as const;
type OutboundDashboardVariableName = typeof OUTBOUND_DASHBOARD_VARIABLE_NAMES[number];
type OutboundDashboardVariables = Partial<Record<OutboundDashboardVariableName, string[]>>;
const OUTBOUND_FILTER_PROMPTS = {
  device: '请选择设备',
  interface: '请选择接口',
} as const;

function createDefaultOutboundDashboardVariables(): OutboundDashboardVariables {
  return {
    site: ['$__all'],
    vendor: ['$__all'],
    role: ['$__all'],
    device: [OUTBOUND_FILTER_PROMPTS.device],
    interface_role: ['$__all'],
    interface: [OUTBOUND_FILTER_PROMPTS.interface],
  };
}

export function normalizeOutboundDashboardVariables(
  variables: OutboundDashboardVariables,
): OutboundDashboardVariables {
  const defaults = createDefaultOutboundDashboardVariables();
  return Object.fromEntries(
    OUTBOUND_DASHBOARD_VARIABLE_NAMES.map(name => {
      const values = variables[name] ?? defaults[name] ?? [''];
      const placeholder = name === 'device'
        ? OUTBOUND_FILTER_PROMPTS.device
        : name === 'interface'
          ? OUTBOUND_FILTER_PROMPTS.interface
          : null;
      const normalized = placeholder && values.includes(placeholder) && values.some(value => value !== placeholder)
        ? values.filter(value => value !== placeholder)
        : values;
      return [name, normalized];
    }),
  ) as OutboundDashboardVariables;
}

type GrafanaDashboardCategory = {
  id: string;
  labelZh: string;
  labelEn: string;
  dashboardUids: readonly string[];
};

const GRAFANA_DASHBOARD_ICONS = {
  BarChart2,
  Server,
  Wifi,
  Activity,
  Layers,
  Globe,
  HardDrive,
  Monitor,
  ShieldCheck,
} as const;

type GrafanaDashboardIconName = keyof typeof GRAFANA_DASHBOARD_ICONS;

export const GRAFANA_DASHBOARDS = GRAFANA_DASHBOARD_NAVIGATION.dashboards.map(dashboard => ({
  ...dashboard,
  icon: GRAFANA_DASHBOARD_ICONS[dashboard.icon as GrafanaDashboardIconName],
}));

export const GRAFANA_DASHBOARD_CATEGORIES: readonly GrafanaDashboardCategory[] =
  GRAFANA_DASHBOARD_NAVIGATION.categories;

const GRAFANA_DEFAULT_TIME_RANGES: Record<string, string> = Object.fromEntries(
  GRAFANA_DASHBOARDS.map(dashboard => [dashboard.uid, dashboard.defaultTimeRange]),
);

const TIME_RANGES = [
  { value: '15m', labelZh: '最近 15 分钟', labelEn: 'Last 15m' },
  { value: '1h', labelZh: '最近 1 小时', labelEn: 'Last 1h' },
  { value: '6h', labelZh: '最近 6 小时', labelEn: 'Last 6h' },
  { value: '24h', labelZh: '最近 24 小时', labelEn: 'Last 24h' },
  { value: '7d', labelZh: '最近 7 天', labelEn: 'Last 7d' },
];

const REFRESH_RATES = [
  { value: 'off', labelZh: '关闭自动刷新', labelEn: 'Off' },
  { value: '10s', labelZh: '10 秒', labelEn: '10s' },
  { value: '30s', labelZh: '30 秒', labelEn: '30s' },
  { value: '1m', labelZh: '1 分钟', labelEn: '1m' },
  { value: '5m', labelZh: '5 分钟', labelEn: '5m' },
];

export const DEFAULT_GRAFANA_REFRESH_RATE = GRAFANA_DASHBOARD_NAVIGATION.defaultRefreshRate;

export function buildGrafanaDashboardUrl(options: {
  selectedDashboard: string;
  theme: 'light' | 'dark';
  timeRangeOverride: string | null;
  refreshRate: string;
  assetId?: string;
  outboundVariables?: OutboundDashboardVariables;
}): string {
  const { selectedDashboard, theme, timeRangeOverride, refreshRate, assetId = '', outboundVariables } = options;
  const params = new URLSearchParams();
  params.set('orgId', '1');
  if (refreshRate !== 'off') {
    params.set('refresh', refreshRate);
  }
  if (timeRangeOverride) {
    params.set('from', `now-${timeRangeOverride}`);
    params.set('to', 'now');
  }
  params.set('theme', theme);
  if (selectedDashboard === 'nexora-network-device' && assetId) {
    params.set('var-asset_id', assetId);
  }
  if (selectedDashboard === 'nexora-network-outbound') {
    const variables = normalizeOutboundDashboardVariables({
      ...createDefaultOutboundDashboardVariables(),
      ...outboundVariables,
    });
    for (const name of OUTBOUND_DASHBOARD_VARIABLE_NAMES) {
      const values = variables[name] ?? [''];
      if (values.length === 0) {
        params.append(`var-${name}`, '');
      } else {
        for (const value of values) params.append(`var-${name}`, value);
      }
    }
  }
  return `/grafana/d/${selectedDashboard}/${selectedDashboard}?${params.toString()}&kiosk`;
}

function resolveSystemTheme(): 'light' | 'dark' {
  const dataTheme = document.documentElement.getAttribute('data-theme');
  if (dataTheme === 'dark' || dataTheme === 'light') return dataTheme;
  const saved = localStorage.getItem('netops_theme_mode');
  if (saved === 'dark' || saved === 'light') return saved;
  if (document.documentElement.classList.contains('dark')) return 'dark';
  return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

const GRAFANA_HEALTH_CACHE_TTL_MS = 60_000;
let grafanaReadyCache: { token: string; verifiedAt: number } | null = null;

function hasWarmGrafanaHealthCache(): boolean {
  const token = localStorage.getItem('netops_token') || '';
  return Boolean(
    token
    && grafanaReadyCache
    && grafanaReadyCache.token === token
    && Date.now() - grafanaReadyCache.verifiedAt < GRAFANA_HEALTH_CACHE_TTL_MS
  );
}

const GrafanaDashboardPage: React.FC<GrafanaDashboardPageProps> = ({ language }) => {
  const zh = language === 'zh';
  const navigate = useNavigate();
  const containerRef = useRef<HTMLDivElement>(null);
  const categoryTabRefs = useRef<Array<HTMLButtonElement | null>>([]);

  const [dashboardContext] = useState(() => {
    const query = new URLSearchParams(window.location.search);
    const assetId = (query.get('asset_id') || query.get('var-asset_id') || '').trim();
    const requestedDashboard = query.get('dashboard');
    const validDashboard = GRAFANA_DASHBOARDS.some(item => item.uid === requestedDashboard);
    return {
      assetId,
      dashboard: validDashboard
        ? requestedDashboard!
        : assetId
          ? 'nexora-network-device'
          : GRAFANA_DASHBOARDS[0].uid,
    };
  });
  const [selectedDashboard, setSelectedDashboard] = useState(dashboardContext.dashboard);
  const selectedCategory = GRAFANA_DASHBOARD_CATEGORIES.find(category =>
    category.dashboardUids.includes(selectedDashboard),
  ) || GRAFANA_DASHBOARD_CATEGORIES[0];
  const categoryDashboards = GRAFANA_DASHBOARDS.filter(dashboard =>
    selectedCategory.dashboardUids.includes(dashboard.uid),
  );
  const [frameKey, setFrameKey] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const [status, setStatus] = useState<GrafanaStatus>(() => (hasWarmGrafanaHealthCache() ? 'ready' : 'checking'));
  const [theme, setTheme] = useState<'light' | 'dark'>(() => resolveSystemTheme());
  const [timeRangeOverride, setTimeRangeOverride] = useState<string | null>(null);
  const dashboardDefaultTimeRange = GRAFANA_DEFAULT_TIME_RANGES[selectedDashboard] || '6h';
  const [refreshRate, setRefreshRate] = useState<string>(DEFAULT_GRAFANA_REFRESH_RATE);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [isExportModalOpen, setIsExportModalOpen] = useState(false);
  const [outboundVariablesRevision, setOutboundVariablesRevision] = useState(0);
  const grafanaFrameRef = useRef<HTMLIFrameElement | null>(null);
  const outboundDashboardVariablesRef = useRef<OutboundDashboardVariables | null>(
    dashboardContext.dashboard === 'nexora-network-outbound'
      ? createDefaultOutboundDashboardVariables()
      : null,
  );

  const captureOutboundDashboardVariables = useCallback(() => {
    if (selectedDashboard !== 'nexora-network-outbound') return;
    try {
      const location = grafanaFrameRef.current?.contentWindow?.location;
      if (!location || !location.pathname.includes('/grafana/d/nexora-network-outbound/')) return;
      const search = new URLSearchParams(location.search);
      if (!OUTBOUND_DASHBOARD_VARIABLE_NAMES.some(name => search.has(`var-${name}`))) return;

      const defaults = createDefaultOutboundDashboardVariables();
      const currentVariables = Object.fromEntries(
        OUTBOUND_DASHBOARD_VARIABLE_NAMES.map(name => [
          name,
          search.getAll(`var-${name}`).length > 0
            ? search.getAll(`var-${name}`)
            : (defaults[name] ?? ['']),
        ]),
      ) as OutboundDashboardVariables;
      const normalizedVariables = normalizeOutboundDashboardVariables(currentVariables);
      const previousVariables = outboundDashboardVariablesRef.current ?? defaults;
      const variablesChanged = JSON.stringify(previousVariables) !== JSON.stringify(normalizedVariables);
      outboundDashboardVariablesRef.current = normalizedVariables;
      if (variablesChanged) setOutboundVariablesRevision(revision => revision + 1);
    } catch {
      // Keep the explicit device/interface prompts if Grafana is not same-origin.
    }
  }, [selectedDashboard]);

  const selectDashboard = (dashboardUid: string) => {
    if (selectedDashboard === dashboardUid) return;
    outboundDashboardVariablesRef.current = dashboardUid === 'nexora-network-outbound'
      ? createDefaultOutboundDashboardVariables()
      : null;
    setSelectedDashboard(dashboardUid);
    setLoaded(false);
  };

  useEffect(() => {
    if (selectedDashboard !== 'nexora-network-outbound') return undefined;
    captureOutboundDashboardVariables();
    const interval = window.setInterval(captureOutboundDashboardVariables, 400);
    return () => window.clearInterval(interval);
  }, [selectedDashboard, captureOutboundDashboardVariables]);

  // Sync theme with Nexora's top-level data-theme attribute
  useEffect(() => {
    const observer = new MutationObserver(() => {
      const current = resolveSystemTheme();
      captureOutboundDashboardVariables();
      setTheme(prev => (prev !== current ? current : prev));
    });
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme', 'class'],
    });
    return () => observer.disconnect();
  }, [captureOutboundDashboardVariables]);

  // Fullscreen change listener
  useEffect(() => {
    const handleFullscreenChange = () => {
      setIsFullscreen(Boolean(document.fullscreenElement));
    };
    document.addEventListener('fullscreenchange', handleFullscreenChange);
    return () => document.removeEventListener('fullscreenchange', handleFullscreenChange);
  }, []);

  const toggleFullscreen = async () => {
    if (!containerRef.current) return;
    try {
      if (!document.fullscreenElement) {
        await containerRef.current.requestFullscreen();
      } else {
        await document.exitFullscreen();
      }
    } catch {
      // Ignore fullscreen API denial
    }
  };

  const checkGrafana = useCallback(async (options?: { silent?: boolean; forceReload?: boolean }) => {
    const silent = Boolean(options?.silent);
    const forceReload = Boolean(options?.forceReload);
    if (!silent) {
      setStatus('checking');
      setLoaded(false);
    }
    try {
      const token = localStorage.getItem('netops_token');
      if (!token) throw new Error('Nexora session is missing');

      const probeHealth = async () => {
        const response = await fetch('/grafana/api/health?_=' + Date.now(), {
          headers: { Accept: 'application/json' },
          credentials: 'same-origin',
          cache: 'no-store',
        });
        const contentType = response.headers.get('content-type') || '';
        const payload = (await response.json().catch(() => null)) as {
          database?: string;
          version?: string;
        } | null;
        return {
          ok:
            response.ok
            && contentType.toLowerCase().includes('json')
            && Boolean(payload && (payload.database === 'ok' || payload.version)),
          status: response.status,
        };
      };

      const ensureBridge = async () => {
        const bridgeResponse = await fetch('/api/grafana/session', {
          method: 'POST',
          headers: { Authorization: `Bearer ${token}` },
          credentials: 'same-origin',
          cache: 'no-store',
        });
        if (!bridgeResponse.ok) throw new Error('Grafana session bridge failed');
      };

      // If the Grafana session cookie is already bridged (e.g. via useAuth on login),
      // probe health directly in 1 RTT and only fall back to bridging on failure.
      let health = await probeHealth();
      if (!health.ok) {
        await ensureBridge();
        health = await probeHealth();
      }
      if (!health.ok) {
        throw new Error('Grafana health check failed');
      }

      grafanaReadyCache = { token, verifiedAt: Date.now() };
      setStatus('ready');
      if (forceReload) {
        setFrameKey(value => value + 1);
      }
    } catch {
      grafanaReadyCache = null;
      setStatus('unavailable');
    }
  }, []);

  useEffect(() => {
    const warm = hasWarmGrafanaHealthCache();
    void checkGrafana({ silent: warm, forceReload: false });
  }, [checkGrafana]);

  const dashboardUrl = useMemo(
    () => buildGrafanaDashboardUrl({
      selectedDashboard,
      theme,
      timeRangeOverride,
      refreshRate,
      assetId: dashboardContext.assetId,
      outboundVariables: selectedDashboard === 'nexora-network-outbound'
        ? outboundDashboardVariablesRef.current ?? createDefaultOutboundDashboardVariables()
        : undefined,
    }),
    [selectedDashboard, theme, timeRangeOverride, refreshRate, dashboardContext.assetId, outboundVariablesRevision],
  );

  const selectCategory = (category: GrafanaDashboardCategory) => {
    const firstDashboard = GRAFANA_DASHBOARDS.find(dashboard =>
      category.dashboardUids.includes(dashboard.uid),
    );
    if (firstDashboard && firstDashboard.uid !== selectedDashboard) {
      selectDashboard(firstDashboard.uid);
    }
  };

  const handleCategoryKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>, index: number) => {
    let nextIndex: number | null = null;
    if (event.key === 'ArrowRight') nextIndex = (index + 1) % GRAFANA_DASHBOARD_CATEGORIES.length;
    if (event.key === 'ArrowLeft') nextIndex = (index - 1 + GRAFANA_DASHBOARD_CATEGORIES.length) % GRAFANA_DASHBOARD_CATEGORIES.length;
    if (event.key === 'Home') nextIndex = 0;
    if (event.key === 'End') nextIndex = GRAFANA_DASHBOARD_CATEGORIES.length - 1;
    if (nextIndex === null) return;

    event.preventDefault();
    categoryTabRefs.current[nextIndex]?.focus();
    selectCategory(GRAFANA_DASHBOARD_CATEGORIES[nextIndex]);
  };

  const statusText =
    status === 'checking'
      ? zh
        ? '正在检查 Grafana 服务…'
        : 'Checking Grafana…'
      : status === 'ready'
        ? zh
          ? 'Grafana 已连接'
          : 'Grafana connected'
        : zh
          ? 'Grafana 尚未部署或当前不可用'
          : 'Grafana is not deployed or unavailable';

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden bg-slate-50 dark:bg-zinc-950">
      <PageHero
        icon={BarChart2}
        title={zh ? '监控大盘' : 'Monitoring dashboards'}
        subtitle={
          zh
            ? 'Grafana 全局趋势、设备详情、无线专网与采集健康视图（纯净内嵌模式）'
            : 'Grafana global trends, device details, wireless AP/clients and telemetry health'
        }
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {selectedDashboard.includes('outbound') && (
              <button
                type="button"
                onClick={() => navigate('/monitor/outbound')}
                className="inline-flex items-center gap-1.5 rounded-xl border border-blue-200 dark:border-blue-900/60 bg-blue-50 dark:bg-blue-950/40 px-3 py-2 text-xs font-semibold text-blue-700 dark:text-blue-300 shadow-sm hover:bg-blue-100 dark:hover:bg-blue-900/50 cursor-pointer transition-colors"
                title={zh ? '配置与管理出口探针、目标与期望公网 IP' : 'Manage outbound probes and target overrides'}
              >
                <Globe size={14} className="text-blue-600 dark:text-blue-400" />
                <span>{zh ? '探针配置管理' : 'Probes Config'}</span>
              </button>
            )}
            {(selectedDashboard.includes('linux') || selectedDashboard.includes('windows') || selectedDashboard.includes('server')) && (
              <button
                type="button"
                onClick={() => navigate('/monitor/servers')}
                className="inline-flex items-center gap-1.5 rounded-xl border border-purple-200 dark:border-purple-900/60 bg-purple-50 dark:bg-purple-950/40 px-3 py-2 text-xs font-semibold text-purple-700 dark:text-purple-300 shadow-sm hover:bg-purple-100 dark:hover:bg-purple-900/50 cursor-pointer transition-colors"
                title={zh ? '查看服务器本地进程清单、磁盘明细与网络连接' : 'View server processes and disk status'}
              >
                <HardDrive size={14} className="text-purple-600 dark:text-purple-400" />
                <span>{zh ? '进程与系统明细' : 'Processes Detail'}</span>
              </button>
            )}
            {selectedDashboard === 'nexora-monitoring-health' && (
              <button
                type="button"
                onClick={() => navigate('/monitor/collection-health')}
                className="inline-flex items-center gap-1.5 rounded-xl border border-amber-200 dark:border-amber-900/60 bg-amber-50 dark:bg-amber-950/40 px-3 py-2 text-xs font-semibold text-amber-700 dark:text-amber-300 shadow-sm hover:bg-amber-100 dark:hover:bg-amber-900/50 cursor-pointer transition-colors"
                title={zh ? '查看采集计划健康诊断与超时测试' : 'Collection diagnostics and tests'}
              >
                <Activity size={14} className="text-amber-600 dark:text-amber-400" />
                <span>{zh ? '采集调度与诊断' : 'Collection Diagnostics'}</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => setIsExportModalOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-600/30 bg-emerald-50 dark:bg-emerald-950/40 px-3 py-2 text-xs font-bold text-emerald-700 dark:text-emerald-300 shadow-sm hover:bg-emerald-100 dark:hover:bg-emerald-900/50 cursor-pointer transition-colors"
              title={zh ? '导出包含多工作表的专业 Excel / CSV 报表' : 'Export multi-sheet Excel / CSV reports'}
            >
              <FileSpreadsheet size={14} className="text-emerald-600 dark:text-emerald-400" />
              <span>{zh ? '导出监控报表 (Excel/CSV)' : 'Export Reports'}</span>
            </button>
            <button
              type="button"
              onClick={() => {
                captureOutboundDashboardVariables();
                void checkGrafana({ forceReload: true });
              }}
              disabled={status === 'checking'}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 px-3 py-2 text-xs font-semibold text-slate-700 dark:text-zinc-200 shadow-sm hover:border-cyan-300 disabled:cursor-wait disabled:opacity-60 cursor-pointer"
            >
              <RefreshCw size={14} className={status === 'checking' ? 'animate-spin' : ''} />
              {zh ? '检查并刷新' : 'Check & refresh'}
            </button>
            {status === 'ready' && (
              <a
                href={`/grafana/d/${selectedDashboard}/${selectedDashboard}?orgId=1`}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 rounded-xl bg-cyan-600 px-3 py-2 text-xs font-bold text-white shadow-sm hover:bg-cyan-700 cursor-pointer"
              >
                <ExternalLink size={14} />
                {zh ? '在新窗口打开' : 'Open in New Tab'}
              </a>
            )}
          </div>
        }
      />

      <div className="flex min-h-0 flex-1 flex-col p-2 md:p-3">
        <div className="flex min-h-0 flex-1 flex-col gap-2">
          {/* Dashboard category tabs and compact dashboard selector */}
          {status === 'ready' && (
            <div className="rounded-xl border border-slate-200/80 dark:border-zinc-800/80 bg-white/95 dark:bg-zinc-900/95 p-2 shadow-2xs backdrop-blur">
              <div
                role="tablist"
                aria-label={zh ? '监控大盘类别' : 'Dashboard categories'}
                aria-orientation="horizontal"
                className="flex flex-wrap items-center gap-1"
              >
                {GRAFANA_DASHBOARD_CATEGORIES.map((category, index) => {
                  const isSelected = selectedCategory.id === category.id;
                  return (
                    <button
                      key={category.id}
                      ref={element => { categoryTabRefs.current[index] = element; }}
                      id={`grafana-category-${category.id}`}
                      type="button"
                      role="tab"
                      aria-selected={isSelected}
                      aria-controls="grafana-dashboard-panel"
                      tabIndex={isSelected ? 0 : -1}
                      onClick={() => selectCategory(category)}
                      onKeyDown={event => handleCategoryKeyDown(event, index)}
                      className={`inline-flex items-center rounded-lg px-3 py-1.5 text-xs font-semibold transition-all cursor-pointer ${
                        isSelected
                          ? 'bg-cyan-50 dark:bg-cyan-950/50 text-cyan-700 dark:text-cyan-300 border border-cyan-200 dark:border-cyan-800/60 shadow-2xs'
                          : 'text-slate-600 dark:text-zinc-400 hover:text-slate-900 dark:hover:text-zinc-100 hover:bg-slate-100/70 dark:hover:bg-zinc-800/60 border border-transparent'
                      }`}
                    >
                      {zh ? category.labelZh : category.labelEn}
                    </button>
                  );
                })}
              </div>

              <div
                id="grafana-dashboard-panel"
                role="tabpanel"
                aria-labelledby={`grafana-category-${selectedCategory.id}`}
                className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-slate-100 dark:border-zinc-800 pt-2"
              >
                <label htmlFor="grafana-dashboard-select" className="shrink-0 text-[11px] font-semibold text-slate-500 dark:text-zinc-400">
                  {zh ? '监控大盘' : 'Dashboard'}
                </label>
                <select
                  id="grafana-dashboard-select"
                  aria-label={zh ? '选择监控大盘' : 'Select dashboard'}
                  value={selectedDashboard}
                  onChange={event => {
                    selectDashboard(event.target.value);
                  }}
                  className="max-w-full rounded-lg border border-slate-200 dark:border-zinc-700 bg-white dark:bg-zinc-800 px-2.5 py-1.5 text-xs font-semibold text-slate-700 dark:text-zinc-200 outline-none hover:border-cyan-300 cursor-pointer"
                >
                  {categoryDashboards.map(dashboard => (
                    <option key={dashboard.uid} value={dashboard.uid}>{zh ? dashboard.titleZh : dashboard.titleEn}</option>
                  ))}
                </select>
                <p className="min-w-0 flex-1 text-[11px] text-slate-500 dark:text-zinc-400">
                  {zh
                    ? GRAFANA_DASHBOARDS.find(dashboard => dashboard.uid === selectedDashboard)?.descZh
                    : GRAFANA_DASHBOARDS.find(dashboard => dashboard.uid === selectedDashboard)?.descEn}
                </p>
              </div>
            </div>
          )}

          {/* Top Control & Status Toolbar */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200/80 dark:border-zinc-800/80 bg-white/95 dark:bg-zinc-900/95 px-3 py-2 shadow-2xs backdrop-blur">
            <div className="flex flex-wrap items-center gap-2">
              <div
                className={`inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-[11px] font-medium ${
                  status === 'ready'
                    ? 'border border-emerald-200/60 bg-emerald-50 dark:border-emerald-950/60 dark:bg-emerald-950/40 text-emerald-800 dark:text-emerald-300'
                    : 'border border-amber-200/60 bg-amber-50 dark:border-amber-950/60 dark:bg-amber-950/40 text-amber-800 dark:text-amber-300'
                }`}
              >
                <ShieldCheck
                  size={14}
                  className={status === 'ready' ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400'}
                />
                <span>{statusText}</span>
              </div>

            </div>

            {status === 'ready' && (
              <div className="flex flex-wrap items-center gap-1.5">
                {/* Time Range Selector */}
                <div className="flex items-center gap-1 text-xs text-slate-500 dark:text-zinc-400">
                  <Clock size={13} />
                  <select
                    value={timeRangeOverride || 'dashboard-default'}
                    onChange={e => {
                      captureOutboundDashboardVariables();
                      setTimeRangeOverride(e.target.value === 'dashboard-default' ? null : e.target.value);
                    }}
                    className="rounded-lg border border-slate-200 dark:border-zinc-700 bg-white dark:bg-zinc-800 px-2 py-1 text-[11px] font-semibold text-slate-700 dark:text-zinc-200 outline-none hover:border-cyan-300 cursor-pointer"
                  >
                    <option value="dashboard-default">
                      {zh ? `大盘默认（最近 ${dashboardDefaultTimeRange}）` : `Dashboard default (last ${dashboardDefaultTimeRange})`}
                    </option>
                    {TIME_RANGES.map(item => (
                      <option key={item.value} value={item.value}>
                        {zh ? item.labelZh : item.labelEn}
                      </option>
                    ))}
                  </select>
                </div>

                {/* Refresh Rate Selector */}
                <select
                  value={refreshRate}
                  onChange={e => {
                    captureOutboundDashboardVariables();
                    setRefreshRate(e.target.value);
                  }}
                  className="rounded-lg border border-slate-200 dark:border-zinc-700 bg-white dark:bg-zinc-800 px-2 py-1 text-[11px] font-semibold text-slate-700 dark:text-zinc-200 outline-none hover:border-cyan-300 cursor-pointer"
                >
                  {REFRESH_RATES.map(item => (
                    <option key={item.value} value={item.value}>
                      {zh ? `刷新: ${item.labelZh}` : `Refresh: ${item.labelEn}`}
                    </option>
                  ))}
                </select>

                {/* Fullscreen Button */}
                <button
                  type="button"
                  onClick={() => void toggleFullscreen()}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 dark:border-zinc-700 bg-white dark:bg-zinc-800 px-2.5 py-1 text-[11px] font-semibold text-slate-700 dark:text-zinc-200 shadow-2xs hover:border-cyan-300 cursor-pointer"
                  title={zh ? '沉浸式全屏展示' : 'Toggle Fullscreen'}
                >
                  {isFullscreen ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
                  <span>{isFullscreen ? (zh ? '退出全屏' : 'Exit') : zh ? '全屏大盘' : 'Fullscreen'}</span>
                </button>
              </div>
            )}
          </div>

          {/* Embedded Grafana iframe Container */}
          {status === 'ready' && (
            <div
              ref={containerRef}
              className="relative flex flex-1 min-h-[560px] md:min-h-[calc(100vh-260px)] overflow-hidden rounded-xl border border-slate-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 shadow-sm"
            >
              <iframe
                ref={grafanaFrameRef}
                key={`${frameKey}-${theme}`}
                title={zh ? 'Grafana 监控大盘' : 'Grafana monitoring dashboard'}
                src={dashboardUrl}
                onLoad={() => {
                  setLoaded(true);
                  captureOutboundDashboardVariables();
                }}
                className="h-full w-full flex-1 border-0"
                allow="fullscreen"
              />
              {!loaded && (
                <div className="pointer-events-none absolute inset-0 flex items-center justify-center bg-white/85 dark:bg-zinc-900/85 text-sm text-slate-500 dark:text-zinc-400 backdrop-blur-xs">
                  <RefreshCw size={16} className="mr-2 animate-spin text-cyan-600" />
                  {zh ? '正在加载 Grafana 大盘…' : 'Loading Grafana dashboard…'}
                </div>
              )}
            </div>
          )}

          {status !== 'ready' && (
            <section className="flex min-h-[420px] flex-1 items-center justify-center rounded-2xl border border-slate-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-6 shadow-sm">
              <div className="max-w-xl text-center">
                <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-slate-100 dark:bg-zinc-800 text-slate-500 dark:text-zinc-400">
                  <BarChart2 size={27} />
                </div>
                <h2 className="mt-4 text-lg font-bold text-slate-900 dark:text-zinc-100">
                  {status === 'checking'
                    ? zh
                      ? '正在连接 Grafana'
                      : 'Connecting to Grafana'
                    : zh
                      ? 'Grafana 大盘暂不可用'
                      : 'Grafana dashboard unavailable'}
                </h2>
                <p className="mt-2 text-sm leading-6 text-slate-500 dark:text-zinc-400">
                  {status === 'checking'
                    ? zh
                      ? '正在确认反向代理返回的是 Grafana 服务，而不是 Nexora 的 SPA 页面。'
                      : 'Verifying that the proxy returns Grafana rather than the Nexora SPA fallback.'
                    : zh
                      ? '当前页面不会嵌套错误的 Nexora 页面。部署并启动 Grafana 后点击“检查并刷新”即可加载大盘。'
                      : 'The page will not embed the Nexora SPA fallback. Deploy Grafana, then click “Check & refresh”.'}
                </p>
                {status === 'unavailable' && (
                  <div className="mt-4 rounded-xl border border-slate-200 dark:border-zinc-800 bg-slate-50 dark:bg-zinc-800/50 p-3 text-left text-xs leading-5 text-slate-600 dark:text-zinc-300">
                    <p className="font-semibold text-slate-800 dark:text-zinc-100">
                      {zh ? '部署提示' : 'Deployment note'}
                    </p>
                    <p className="mt-1">
                      {zh
                        ? 'Docker Compose 需要同时运行 grafana、victoriametrics 和 nginx；Grafana 数据源会自动指向 VictoriaMetrics。'
                        : 'Docker Compose should run grafana, victoriametrics, and nginx together; the datasource points to VictoriaMetrics automatically.'}
                    </p>
                  </div>
                )}
                <button
                  type="button"
                  onClick={() => void checkGrafana({ forceReload: true })}
                  disabled={status === 'checking'}
                  className="mt-5 inline-flex items-center gap-2 rounded-xl bg-cyan-600 px-4 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-cyan-700 disabled:opacity-60"
                >
                  <RefreshCw size={14} className={status === 'checking' ? 'animate-spin' : ''} />
                  {zh ? '重新检查' : 'Check again'}
                </button>
              </div>
            </section>
          )}
        </div>
      </div>

      <ExportTableModal
        isOpen={isExportModalOpen}
        onClose={() => setIsExportModalOpen(false)}
        language={language}
        currentDashboardUid={selectedDashboard}
      />
    </div>
  );
};

export default GrafanaDashboardPage;
