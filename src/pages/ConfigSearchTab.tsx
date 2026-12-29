import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertCircle, Bookmark, Braces, ChevronDown, ChevronLeft, ChevronRight, Clock3, Download, FileSearch,
  Filter, Hash, History, Loader2, Maximize2, Minimize2, Network, RefreshCw, Save, Search, Server,
  ShieldCheck, SlidersHorizontal, Sparkles, Star, Trash2, WrapText, X,
} from 'lucide-react';
import { useSearchParams } from 'react-router-dom';
import PageHero from '../components/PageHero';
import { ActionButton, ActionIconButton } from '../components/ui/ActionIconButton';
import { MobileBottomSheet } from '../components/ui/MobileBottomSheet';
import { apiRequest, authHeaders } from '../api/http';
import { useApiQuery } from '../hooks/useApiQuery';
import { useIsMobile } from '../hooks/useIsMobile';

type SearchType = 'AUTO' | 'TEXT' | 'EXACT_TEXT' | 'IPV4' | 'IPV6' | 'CIDR' | 'VLAN' | 'ASN' | 'INTERFACE' | 'PROTOCOL' | 'REGEX' | 'STRUCTURED';
type SearchScope = 'LATEST_VALID_RUNNING' | 'LATEST_RUNNING' | 'ALL_LATEST' | 'HISTORY' | 'RUNNING_HISTORY' | 'STARTUP_HISTORY' | 'BASELINE' | 'TIME_RANGE' | 'SPECIFIC_VERSION' | 'TEMPLATES';
interface SearchFilters { vendors: string[]; platforms: string[]; sites: string[]; roles: string[]; device_ids: string[]; config_types: string[]; integrity: string[]; snapshot_ids: string[]; from_time: string; to_time: string }
interface ConfigSearchMatch { line: number; content: string; context: Array<{ line: number; content: string }>; match_reason: string; object_type: string; object_key: string; score: number }
interface ConfigSearchResult { snapshot_id: string; device_id: string; hostname: string; ip_address: string; vendor: string; platform: string; site: string; role: string; snapshot_time: string; trigger: string; integrity_status: string; config_type: string; total_matches: number; matches: ConfigSearchMatch[]; score: number; first_seen: string; last_seen: string; occurrence_count: number }
interface SearchResponse { query: string; interpretation: { search_type: SearchType; normalized_query: string; title: string; description: string; warnings: string[] }; scope: SearchScope; summary: { devices: number; snapshots: number; matches: number; searched_snapshots: number; index_updates: number; objects: number; duration_ms: number; truncated: boolean }; facets: Record<string, Array<{ value: string; count: number }>>; page: number; page_size: number; total: number; total_pages: number; results: ConfigSearchResult[] }
interface SavedSearch { id: string; name?: string; query_text: string; search_type: SearchType; search_scope: SearchScope; filters: SearchFilters; result_count?: number; duration_ms?: number; created_at?: string; is_favorite?: boolean }

const EMPTY_FILTERS: SearchFilters = { vendors: [], platforms: [], sites: [], roles: [], device_ids: [], config_types: [], integrity: [], snapshot_ids: [], from_time: '', to_time: '' };
const QUICK_QUERIES = [
  ['192.168.1.1', '精确 IP'], ['10.0.0.0/24', 'CIDR 关系'], ['VLAN 100', 'VLAN 100'], ['ospf', 'OSPF'],
  ['bgp', 'BGP'], ['interface', '接口'], ['acl', 'ACL'], ['ntp', 'NTP'],
] as const;
const SEARCH_TYPE_OPTIONS: Array<[SearchType, string, string]> = [
  ['AUTO', '自动识别', 'Auto detect'], ['TEXT', '文本包含', 'Text'], ['EXACT_TEXT', '精确文本', 'Exact text'],
  ['IPV4', 'IPv4 地址', 'IPv4'], ['IPV6', 'IPv6 地址', 'IPv6'], ['CIDR', 'CIDR 网段关系', 'CIDR relation'],
  ['VLAN', 'VLAN ID', 'VLAN ID'], ['ASN', 'BGP ASN', 'BGP ASN'], ['INTERFACE', '接口对象', 'Interface'],
  ['PROTOCOL', '协议对象', 'Protocol'], ['REGEX', '安全正则', 'Safe regex'], ['STRUCTURED', '结构化表达式', 'Structured'],
];
const SCOPE_OPTIONS: Array<[SearchScope, string, string]> = [
  ['LATEST_VALID_RUNNING', '最新有效运行配置', 'Latest valid running'], ['LATEST_RUNNING', '最新运行配置', 'Latest running'],
  ['ALL_LATEST', '各设备最新配置', 'All latest snapshots'], ['HISTORY', '全部历史版本', 'All historical snapshots'],
  ['RUNNING_HISTORY', '运行配置历史', 'Running history'], ['STARTUP_HISTORY', '启动配置历史', 'Startup history'],
  ['BASELINE', '已设定基线', 'Designated baselines'], ['TIME_RANGE', '时间范围内快照', 'Snapshots in time range'],
  ['SPECIFIC_VERSION', '指定快照版本', 'Specific snapshot versions'], ['TEMPLATES', '配置模板', 'Configuration templates'],
];
const FACET_LABELS: Record<string, string> = { vendor: '厂商', platform: '平台', site: '站点', role: '角色', object_type: '对象类型', integrity_status: '完整性', config_type: '配置类型' };
const FILTER_TO_FACET: Record<string, keyof SearchFilters> = { vendor: 'vendors', platform: 'platforms', site: 'sites', role: 'roles', integrity_status: 'integrity', config_type: 'config_types' };
const inputCls = 'w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs text-slate-700 outline-none transition focus:border-cyan-400 focus:ring-2 focus:ring-cyan-100';
const escapeRegExp = (v: string) => v.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const fmtTime = (v: string, lang: string) => { if (!v) return '—'; const d = new Date(v); return Number.isNaN(d.getTime()) ? v : d.toLocaleString(lang === 'zh' ? 'zh-CN' : 'en-US'); };

const ConfigSearchTab: React.FC<{ t: (key: string) => string; language?: string }> = ({ t, language = 'zh' }) => {
  const zh = language === 'zh';
  const L = <T,>(a: T, b: T): T => (zh ? a : b);
  const isMobile = useIsMobile();
  const [searchParams, setSearchParams] = useSearchParams();
  const [query, setQuery] = useState(searchParams.get('q') || '');
  const [searchType, setSearchType] = useState<SearchType>((searchParams.get('type') as SearchType) || 'AUTO');
  const [scope, setScope] = useState<SearchScope>((searchParams.get('scope') as SearchScope) || 'LATEST_VALID_RUNNING');
  const [filters, setFilters] = useState<SearchFilters>(EMPTY_FILTERS);
  const [contextLines, setContextLines] = useState(2);
  const [response, setResponse] = useState<SearchResponse | null>(null);
  const summaryRef = React.useRef<HTMLElement>(null);
  useEffect(() => {
    if (isMobile && response) summaryRef.current?.scrollIntoView({ block: 'start' });
  }, [isMobile, response]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [showFilters, setShowFilters] = useState(false);
  const [showLibrary, setShowLibrary] = useState(false);
  const [suggestions, setSuggestions] = useState<Array<{ value: string; category: string }>>([]);
  const [showSuggestions, setShowSuggestions] = useState(false);
  const [expandedResults, setExpandedResults] = useState<Set<string>>(new Set());
  const [isResultsFullscreen, setIsResultsFullscreen] = useState(false);
  const [wrapLines, setWrapLines] = useState(false);
  const [saveName, setSaveName] = useState('');
  const [saving, setSaving] = useState(false);
  const [exporting, setExporting] = useState('');
  const searchAbortRef = useRef<AbortController | null>(null);
  const searchSeqRef = useRef(0);
  const didAutoSearchRef = useRef(false);
  useEffect(() => () => {
    searchAbortRef.current?.abort();
  }, []);
  const savedQuery = useApiQuery<SavedSearch[]>('/api/configs/search/saved', { staleTimeMs: 30_000 });
  const recentQuery = useApiQuery<SavedSearch[]>('/api/configs/search/recent?limit=20', { staleTimeMs: 15_000 });
  const savedSearches = savedQuery.data || [];
  const recentSearches = recentQuery.data || [];
  const reloadLibrary = useCallback(() => { void savedQuery.refetch(); void recentQuery.refetch(); }, [savedQuery, recentQuery]);
  const activeFilterCount = useMemo(() => Object.values(filters).reduce((n, v) => n + (Array.isArray(v) ? v.length : (v ? 1 : 0)), 0), [filters]);
  const requestBody = useCallback((page = 1) => ({ query: query.trim(), search_type: searchType, scope, filters, page, page_size: 20, context_lines: contextLines }), [contextLines, filters, query, scope, searchType]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape' && isResultsFullscreen) setIsResultsFullscreen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [isResultsFullscreen]);
  useEffect(() => {
    if (!query.trim()) { setSuggestions([]); return; }
    const ctrl = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const d = await apiRequest<{ items: Array<{ value: string; category: string }> }>(`/api/configs/search/suggestions?q=${encodeURIComponent(query.trim())}&limit=12`, { signal: ctrl.signal });
        setSuggestions(d.items || []);
      } catch { if (!ctrl.signal.aborted) setSuggestions([]); }
    }, 250);
    return () => { window.clearTimeout(timer); ctrl.abort(); };
  }, [query]);
  const runSearch = useCallback(async (page = 1, override?: Partial<{ query: string; searchType: SearchType; scope: SearchScope; filters: SearchFilters }>) => {
    const nextQuery = (override?.query ?? query).trim();
    if (!nextQuery) { setError(L('请输入要查找的配置内容。', 'Enter configuration content to search.')); return; }
    searchAbortRef.current?.abort();
    const ctrl = new AbortController();
    searchAbortRef.current = ctrl;
    const seq = ++searchSeqRef.current;
    const body = { ...requestBody(page), query: nextQuery, search_type: override?.searchType ?? searchType, scope: override?.scope ?? scope, filters: override?.filters ?? filters };
    setLoading(true); setError(''); setShowSuggestions(false);
    try {
      const data = await apiRequest<SearchResponse>('/api/configs/search/query', { method: 'POST', body: JSON.stringify(body), signal: ctrl.signal });
      if (ctrl.signal.aborted || seq !== searchSeqRef.current) return;
      setResponse(data); setSearchParams({ q: nextQuery, type: body.search_type, scope: body.scope }, { replace: true });
      setExpandedResults(new Set(data.results.slice(0, 1).map((i) => i.snapshot_id)));
      if (override?.query !== undefined) setQuery(override.query);
      if (override?.searchType) setSearchType(override.searchType);
      if (override?.scope) setScope(override.scope);
      if (override?.filters) setFilters(override.filters);
      reloadLibrary();
    } catch (e) {
      if (ctrl.signal.aborted || seq !== searchSeqRef.current) return;
      setResponse(null);
      setError(e instanceof Error ? e.message : L('搜索请求失败。', 'Search failed.'));
    } finally {
      if (seq === searchSeqRef.current) setLoading(false);
    }
  }, [filters, query, reloadLibrary, requestBody, scope, searchType, setSearchParams, zh]);
  useEffect(() => {
    if (didAutoSearchRef.current) return;
    const initialQ = (searchParams.get('q') || '').trim();
    if (!initialQ) return;
    didAutoSearchRef.current = true;
    void runSearch(1, {
      query: initialQ,
      searchType: (searchParams.get('type') as SearchType) || 'AUTO',
      scope: (searchParams.get('scope') as SearchScope) || 'LATEST_VALID_RUNNING',
    });
  }, [runSearch, searchParams]);
  const applySavedSearch = (item: SavedSearch) => {
    const nextFilters = item.filters || EMPTY_FILTERS;
    setQuery(item.query_text); setSearchType(item.search_type || 'AUTO'); setScope(item.search_scope || 'LATEST_VALID_RUNNING'); setFilters(nextFilters); setShowLibrary(false);
    void runSearch(1, { query: item.query_text, searchType: item.search_type || 'AUTO', scope: item.search_scope || 'LATEST_VALID_RUNNING', filters: nextFilters });
  };
  const saveCurrentSearch = async () => {
    if (!saveName.trim() || !query.trim()) return;
    setSaving(true);
    try {
      await apiRequest('/api/configs/search/saved', { method: 'POST', body: JSON.stringify({ name: saveName.trim(), query: query.trim(), search_type: searchType, scope, filters, is_favorite: false }) });
      setSaveName(''); reloadLibrary();
    } catch (e) { setError(e instanceof Error ? e.message : L('保存失败。', 'Save failed.')); }
    finally { setSaving(false); }
  };
  const exportResults = async (format: 'csv' | 'xlsx' | 'json' | 'markdown') => {
    if (!query.trim()) return;
    setExporting(format);
    try {
      const res = await fetch(`/api/configs/search/export?format=${format}`, { method: 'POST', headers: authHeaders(true), body: JSON.stringify(requestBody(1)) });
      if (!res.ok) { const p = await res.json().catch(() => ({})); throw new Error(p.detail || `HTTP ${res.status}`); }
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement('a'); a.href = url; a.download = `config-search-${new Date().toISOString().slice(0, 10)}.${format === 'markdown' ? 'md' : format}`;
      document.body.appendChild(a); a.click(); a.remove(); URL.revokeObjectURL(url);
    } catch (e) { setError(e instanceof Error ? e.message : L('导出失败。', 'Export failed.')); }
    finally { setExporting(''); }
  };
  const toggleFacet = (facet: string, value: string) => {
    const key = FILTER_TO_FACET[facet]; if (!key) return;
    const list = filters[key];
    if (!Array.isArray(list)) return;
    const nextFilters: SearchFilters = {
      ...filters,
      [key]: list.includes(value) ? list.filter((i) => i !== value) : [...list, value],
    };
    setFilters(nextFilters);
    if (query.trim()) {
      void runSearch(1, { filters: nextFilters });
    }
  };
  const highlightSpec = useMemo(() => {
    const needle = response?.interpretation.normalized_query || query.trim();
    if (!needle || searchType === 'REGEX' || needle.length > 120) return null;
    return {
      lower: needle.toLocaleLowerCase(),
      regex: new RegExp(`(${escapeRegExp(needle)})`, 'gi'),
    };
  }, [query, response?.interpretation.normalized_query, searchType]);
  const renderHighlighted = useCallback((content: string) => {
    if (!highlightSpec) return content;
    return content.split(highlightSpec.regex).map((part, i) =>
      part.toLocaleLowerCase() === highlightSpec.lower ? <mark key={`${i}-${part}`} className="rounded bg-cyan-300/30 px-0.5 text-cyan-100">{part}</mark> : <React.Fragment key={`${i}-${part}`}>{part}</React.Fragment>,
    );
  }, [highlightSpec]);
  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden bg-slate-50">
      <PageHero
        icon={Search}
        title={t('configSearchTab')}
        subtitle={L('面向最新与历史配置的对象级检索、定位、审计与导出工作台', 'Object-aware search, traceability, audit, and export across configuration snapshots')}
        actions={
          <button type="button" onClick={() => setShowLibrary((v) => !v)} className="inline-flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-bold text-slate-600 shadow-sm hover:border-cyan-300 hover:text-cyan-700">
            <Bookmark size={14} />{L('搜索库', 'Search library')}{savedSearches.length > 0 && <span className="rounded-full bg-cyan-50 px-1.5 py-0.5 text-[9px] text-cyan-700">{savedSearches.length}</span>}
          </button>
        }
      />
      <div className="relative flex min-h-0 flex-1 flex-col gap-3 sm:gap-4 overflow-hidden max-md:overflow-y-auto px-3 py-3 sm:px-5 sm:py-4">
        <section className="shrink-0 rounded-2xl border border-slate-200 bg-white p-3 sm:p-4 shadow-sm">
          <div className="flex flex-col gap-2.5 sm:gap-3 xl:flex-row">
            <div className="relative min-w-0 flex-1">
              <Search className="absolute left-3.5 top-1/2 -translate-y-1/2 text-slate-400" size={16} />
              <input autoFocus={!isMobile} value={query} onChange={(e) => { setQuery(e.target.value); setShowSuggestions(true); }} onFocus={() => setShowSuggestions(true)}
                onKeyDown={(e) => { if (e.key === 'Enter') void runSearch(1); if (e.key === 'Escape') setShowSuggestions(false); }}
                placeholder={L('输入 IP、CIDR、VLAN、ASN、接口、协议、文本或安全正则…', 'IP, CIDR, VLAN, ASN, interface, protocol, text, or safe regex…')}
                className="h-11 w-full rounded-xl border border-slate-200 bg-slate-50 pl-10 pr-10 text-sm font-medium text-slate-800 outline-none focus:border-cyan-400 focus:bg-white focus:ring-4 focus:ring-cyan-50" />
              {query && <button type="button" onClick={() => { setQuery(''); setResponse(null); setError(''); }} className="absolute right-3 top-1/2 -translate-y-1/2 rounded-md p-1 text-slate-400 hover:bg-slate-200" aria-label={L('清空搜索', 'Clear search')}><X size={14} /></button>}
              {showSuggestions && suggestions.length > 0 && (
                <div className="absolute left-0 right-0 top-12 z-30 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-2xl">
                  {suggestions.map((item) => (
                    <button type="button" key={`${item.category}-${item.value}`} onMouseDown={(e) => e.preventDefault()} onClick={() => { setQuery(item.value); setShowSuggestions(false); void runSearch(1, { query: item.value }); }} className="flex w-full items-center gap-3 border-b border-slate-100 px-3.5 py-2 text-left last:border-0 hover:bg-cyan-50">
                      <Search size={13} className="text-cyan-600" /><span className="min-w-0 flex-1 truncate font-mono text-xs text-slate-700">{item.value}</span><span className="text-[10px] text-slate-400">{item.category}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
            <select value={searchType} onChange={(e) => setSearchType(e.target.value as SearchType)} className="h-11 w-full rounded-xl border border-slate-200 bg-white px-3 text-xs font-bold text-slate-700 outline-none focus:border-cyan-400 sm:w-auto sm:min-w-[160px]" aria-label={L('搜索类型', 'Search type')}>
              {SEARCH_TYPE_OPTIONS.map(([v, z, en]) => <option key={v} value={v}>{zh ? z : en}</option>)}
            </select>
            <select value={scope} onChange={(e) => setScope(e.target.value as SearchScope)} className="h-11 w-full rounded-xl border border-slate-200 bg-white px-3 text-xs font-bold text-slate-700 outline-none focus:border-cyan-400 sm:w-auto sm:min-w-[190px]" aria-label={L('搜索作用域', 'Search scope')}>
              {SCOPE_OPTIONS.map(([v, z, en]) => <option key={v} value={v}>{zh ? z : en}</option>)}
            </select>
            <button type="button" onClick={() => void runSearch(1)} disabled={loading || !query.trim()} className="inline-flex h-11 shrink-0 items-center justify-center gap-2 rounded-xl bg-cyan-700 px-5 text-sm font-bold text-white hover:bg-cyan-800 disabled:opacity-50">
              <Search size={14} />{L('搜索', 'Search')}
            </button>
            <button type="button" onClick={() => setShowFilters((v) => !v)} className={`relative inline-flex h-11 items-center justify-center gap-2 rounded-xl border px-4 text-xs font-bold ${showFilters || activeFilterCount > 0 ? 'border-cyan-300 bg-cyan-50 text-cyan-700' : 'border-slate-200 bg-white text-slate-600 hover:border-cyan-300'}`}>
              <Filter size={14} />{L('筛选', 'Filters')}{activeFilterCount > 0 && <span className="rounded-full bg-cyan-600 px-1.5 py-0.5 text-[9px] text-white">{activeFilterCount}</span>}
            </button>
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">{L('快速示例', 'Quick examples')}</span>
            {QUICK_QUERIES.map(([val, lbl]) => (
              <button type="button" key={val} onClick={() => { setQuery(val); setSearchType('AUTO'); void runSearch(1, { query: val, searchType: 'AUTO' }); }} className="rounded-lg border border-slate-100 bg-slate-50 px-2.5 py-1 text-[10px] font-semibold text-slate-500 hover:border-cyan-200 hover:bg-cyan-50 hover:text-cyan-700">{lbl}</button>
            ))}
            <span className="w-full text-[10px] text-slate-400 sm:ml-auto sm:w-auto">{L('默认仅检索最新、完整性有效的 running-config', 'Default: latest valid running-config only')}</span>
          </div>
          {showFilters && (
            <div className="mt-4 grid grid-cols-1 gap-3 rounded-xl border border-cyan-100 bg-cyan-50/40 p-4 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-6">
              {([['vendors', L('厂商（逗号分隔）', 'Vendors')], ['platforms', L('平台（逗号分隔）', 'Platforms')], ['sites', L('站点（逗号分隔）', 'Sites')], ['roles', L('角色（逗号分隔）', 'Roles')]] as Array<[keyof SearchFilters, string]>).map(([k, lbl]) => (
                <label key={k} className="space-y-1.5"><span className="text-[10px] font-bold text-slate-500">{lbl}</span><input value={(filters[k] as string[]).join(', ')} onChange={(e) => setFilters((c) => ({ ...c, [k]: e.target.value.split(',').map((i) => i.trim()).filter(Boolean) }))} className={inputCls} placeholder={k === 'vendors' ? 'Cisco, Huawei' : ''} /></label>
              ))}
              <label className="space-y-1.5"><span className="text-[10px] font-bold text-slate-500">{L('完整性', 'Integrity')}</span><select value={filters.integrity[0] || ''} onChange={(e) => setFilters((c) => ({ ...c, integrity: e.target.value ? [e.target.value] : [] }))} className={inputCls}><option value="">{L('全部', 'All')}</option><option value="verified">{L('已验证', 'Verified')}</option><option value="unknown">{L('未知', 'Unknown')}</option><option value="invalid">{L('无效', 'Invalid')}</option></select></label>
              <label className="space-y-1.5"><span className="text-[10px] font-bold text-slate-500">{L('上下文行数', 'Context lines')}</span><select value={contextLines} onChange={(e) => setContextLines(Number(e.target.value))} className={inputCls}>{[0, 1, 2, 3, 5, 8].map((v) => <option key={v} value={v}>{v}</option>)}</select></label>
              <label className="space-y-1.5"><span className="text-[10px] font-bold text-slate-500">{L('开始时间', 'From')}</span><input type="datetime-local" value={filters.from_time} onChange={(e) => setFilters((c) => ({ ...c, from_time: e.target.value }))} className={inputCls} /></label>
              <label className="space-y-1.5"><span className="text-[10px] font-bold text-slate-500">{L('结束时间', 'To')}</span><input type="datetime-local" value={filters.to_time} onChange={(e) => setFilters((c) => ({ ...c, to_time: e.target.value }))} className={inputCls} /></label>
              <div className="flex items-end gap-2 sm:col-span-2">
                <button type="button" onClick={() => setFilters(EMPTY_FILTERS)} className="h-9 rounded-lg border border-slate-200 bg-white px-3 text-[10px] font-bold text-slate-500 hover:text-rose-600">{L('重置筛选', 'Reset')}</button>
                <button type="button" onClick={() => void runSearch(1)} className="h-9 rounded-lg bg-slate-900 px-4 text-[10px] font-bold text-white">{L('应用筛选', 'Apply')}</button>
              </div>
            </div>
          )}
        </section>
        {error && (
          <div className="flex shrink-0 items-center gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-700">
            <AlertCircle size={16} className="shrink-0" /><span className="flex-1">{error}</span>
            <button type="button" onClick={() => void runSearch(response?.page || 1)} className="inline-flex items-center gap-1 font-bold hover:underline"><RefreshCw size={12} /> {L('重试', 'Retry')}</button>
            <button type="button" onClick={() => setError('')}><X size={14} /></button>
          </div>
        )}
        {loading ? (
          <div className="flex min-h-0 flex-1 max-md:flex-none max-md:py-5 items-center justify-center rounded-2xl border border-slate-200 bg-white text-center">
            <div><Loader2 size={30} className="mx-auto animate-spin text-cyan-600" /><p className="mt-3 text-sm font-bold text-slate-700">{L('正在解析配置对象并计算相关度…', 'Parsing objects and ranking matches…')}</p><p className="mt-1 text-xs text-slate-400">{L('历史作用域可能需要读取更多快照', 'Historical scope may scan more snapshots')}</p></div>
          </div>
        ) : response ? (
          <>
            <section ref={summaryRef} className="grid shrink-0 grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-6">
              {[
                { icon: Server, label: L('命中设备', 'Devices'), value: response.summary.devices, tone: 'text-cyan-700 bg-cyan-50' },
                { icon: FileSearch, label: L('命中快照', 'Snapshots'), value: response.summary.snapshots, tone: 'text-blue-700 bg-blue-50' },
                { icon: Braces, label: L('配置对象', 'Objects'), value: response.summary.objects, tone: 'text-indigo-700 bg-indigo-50' },
                { icon: Hash, label: L('命中行', 'Matches'), value: response.summary.matches, tone: 'text-violet-700 bg-violet-50' },
                { icon: Clock3, label: L('耗时', 'Duration'), value: `${response.summary.duration_ms} ms`, tone: 'text-amber-700 bg-amber-50' },
                { icon: Network, label: L('扫描快照', 'Scanned'), value: response.summary.searched_snapshots, tone: 'text-emerald-700 bg-emerald-50' },
              ].map((m) => (
                <div key={m.label} className="rounded-xl border border-slate-200 bg-white px-3 py-2.5 shadow-sm flex items-center gap-2">
                  <span className={`flex h-7 w-7 items-center justify-center rounded-lg ${m.tone}`}><m.icon size={13} /></span>
                  <div className="min-w-0"><p className="text-[9px] font-bold uppercase tracking-wider text-slate-400">{m.label}</p><p className="truncate text-sm font-black text-slate-800">{m.value}</p></div>
                </div>
              ))}
            </section>
            <div className={`flex min-h-0 gap-4 overflow-hidden ${isResultsFullscreen ? 'fixed inset-0 z-50 rounded-none bg-slate-50 pt-[env(safe-area-inset-top,0px)] pb-[env(safe-area-inset-bottom,0px)] sm:inset-3 sm:rounded-2xl sm:p-3 sm:shadow-2xl sm:ring-1 sm:ring-slate-200' : 'flex-1 max-md:flex-none max-md:h-[70dvh]'}`}>
              <aside className="hidden w-56 shrink-0 overflow-y-auto rounded-2xl border border-slate-200 bg-white p-3 shadow-sm lg:block">
                <div className="mb-3 flex items-center gap-2 border-b border-slate-100 pb-2"><SlidersHorizontal size={14} className="text-cyan-600" /><h3 className="text-xs font-black text-slate-700">{L('结果分面', 'Result facets')}</h3></div>
                <div className="space-y-4">
                  {Object.entries(response.facets).map(([facet, values]) => (
                    <div key={facet}>
                      <p className="mb-1.5 text-[9px] font-bold uppercase tracking-wider text-slate-400">{FACET_LABELS[facet] || facet}</p>
                      <div className="space-y-0.5">
                        {values.slice(0, 8).map((item) => {
                          const fk = FILTER_TO_FACET[facet];
                          const sel = fk && Array.isArray(filters[fk]) && (filters[fk] as string[]).includes(item.value);
                          return (
                            <button type="button" key={item.value} onClick={() => toggleFacet(facet, item.value)} disabled={!fk} className={`flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[10px] ${sel ? 'bg-cyan-50 font-bold text-cyan-700' : 'text-slate-600 hover:bg-slate-50 disabled:cursor-default'}`}>
                              <span className="min-w-0 flex-1 truncate">{item.value}</span><span className="rounded bg-slate-100 px-1.5 py-0.5 text-[9px] text-slate-500">{item.count}</span>
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  ))}
                </div>
              </aside>
              <main className="flex min-w-0 flex-1 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
                <div className="flex shrink-0 flex-wrap items-center gap-3 border-b border-slate-100 bg-gradient-to-r from-slate-50 to-white px-4 py-3">
                  <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-cyan-50 text-cyan-700"><Sparkles size={15} /></span>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <p className="text-xs font-black text-slate-800">{response.interpretation.title}</p>
                      <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[9px] font-bold text-emerald-700">{SCOPE_OPTIONS.find(([v]) => v === response.scope)?.[zh ? 1 : 2]}</span>
                      <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[9px] font-bold text-slate-600">{zh ? `类型：${response.interpretation.search_type}` : response.interpretation.search_type}</span>
                      {response.summary.truncated && <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[9px] font-bold text-amber-700">{L('已达到扫描上限', 'Scan limit reached')}</span>}
                    </div>
                    <p className="mt-0.5 truncate text-[10px] text-slate-500">{response.interpretation.description}</p>
                  </div>
                  <div className="flex flex-wrap items-center gap-1">
                    <ActionIconButton icon={isResultsFullscreen ? Minimize2 : Maximize2} label={isResultsFullscreen ? L('退出沉浸查看', 'Exit focus view') : L('沉浸查看结果', 'Focus results')} variant={isResultsFullscreen ? 'accent' : 'default'} size="sm" aria-pressed={isResultsFullscreen} onClick={() => setIsResultsFullscreen((v) => !v)} />
                    <button type="button" onClick={() => setWrapLines((v) => !v)} className={`rounded-lg border p-2 ${wrapLines ? 'border-cyan-200 bg-cyan-50 text-cyan-700' : 'border-slate-200 text-slate-500 hover:text-slate-800'}`} title={L('切换自动换行', 'Toggle line wrapping')}><WrapText size={13} /></button>
                    {(['csv', 'xlsx', 'json', 'markdown'] as const).map((fmt) => (
                      <ActionButton type="button" key={fmt} icon={exporting === fmt ? Loader2 : Download} iconClassName={exporting === fmt ? 'animate-spin' : undefined} variant="default" size="sm" onClick={() => void exportResults(fmt)} disabled={Boolean(exporting)} className="!h-8 !px-2 !text-[9px] uppercase">{fmt === 'markdown' ? 'MD' : fmt.toUpperCase()}</ActionButton>
                    ))}
                  </div>
                </div>
                {response.interpretation.warnings.length > 0 && <div className="shrink-0 border-b border-amber-100 bg-amber-50 px-4 py-2 text-[10px] text-amber-800">{response.interpretation.warnings.join('；')}</div>}
                <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-2.5 sm:p-4">
                  {response.results.length === 0 ? (
                    <div className="flex h-full min-h-[260px] flex-col items-center justify-center text-center">
                      <span className="flex h-16 w-16 items-center justify-center rounded-2xl bg-slate-50 text-slate-300"><FileSearch size={30} /></span>
                      <p className="mt-4 text-sm font-black text-slate-700">{L('没有找到匹配配置', 'No configuration matched')}</p>
                      <p className="mt-1 max-w-lg text-xs leading-5 text-slate-400">{L('请检查检索类型、作用域和筛选条件。纯数字存在歧义，必要时可手工切换为 VLAN、ASN 或精确文本。', 'Review the type, scope, and filters. Bare numbers are ambiguous; choose VLAN, ASN, or exact text when needed.')}</p>
                    </div>
                  ) : response.results.map((res) => {
                    const expanded = expandedResults.has(res.snapshot_id);
                    const matches = expanded ? res.matches : res.matches.slice(0, 3);
                    return (
                      <article key={res.snapshot_id} className="overflow-hidden rounded-xl border border-slate-200 bg-white transition hover:border-cyan-200 hover:shadow-md">
                        <button type="button" onClick={() => setExpandedResults((c) => (c.has(res.snapshot_id) ? new Set() : new Set([res.snapshot_id])))} className="flex w-full flex-wrap items-center gap-2.5 bg-slate-50/70 px-3 py-2.5 text-left sm:flex-nowrap sm:gap-3 sm:px-4 sm:py-3">
                          <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${res.integrity_status === 'verified' ? 'bg-emerald-50 text-emerald-600' : 'bg-amber-50 text-amber-600'}`}><Server size={15} /></span>
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <h3 className="text-xs font-black text-slate-800">{res.hostname}</h3><code className="text-[10px] text-slate-400">{res.ip_address}</code>
                              {([['vendor', res.vendor], ['platform', res.platform], ['site', res.site], ['role', res.role]] as const).filter(([, v]) => Boolean(v)).map(([k, v]) => <span key={k} className="rounded bg-white px-1.5 py-0.5 text-[9px] font-semibold text-slate-500 ring-1 ring-slate-200">{v}</span>)}
                            </div>
                            <p className="mt-1 text-[10px] text-slate-400">{fmtTime(res.snapshot_time, language)} · {res.config_type} · {res.integrity_status}{scope === 'HISTORY' && ` · ${L('首次/末次', 'first/last')} ${fmtTime(res.first_seen, language)} / ${fmtTime(res.last_seen, language)}`}</p>
                          </div>
                          <div className="text-right"><p className="text-sm font-black text-cyan-700">{res.total_matches}</p><p className="text-[9px] text-slate-400">{L('命中行', 'matches')}</p></div>
                          <ChevronDown size={15} className={`text-slate-400 transition ${expanded ? 'rotate-180' : ''}`} />
                        </button>
                        <div className={`bg-[#0b1220] font-mono text-[11px] leading-5 text-slate-300 ${expanded ? 'max-h-[min(60vh,560px)] overflow-y-auto' : ''}`}>
                          {matches.map((m, mi) => (
                            <div key={`${m.line}-${mi}`} className="border-b border-white/5 last:border-0">
                              <div className="flex items-center gap-2 bg-white/[0.025] px-3 py-1 text-[9px] text-slate-500"><span className="shrink-0 rounded bg-cyan-500/10 px-1.5 text-cyan-300">{m.object_type}</span>{m.object_key && <span className="max-w-[160px] truncate sm:max-w-[360px]">{m.object_key}</span>}<span className="ml-auto shrink-0 text-cyan-400">{m.match_reason}</span></div>
                              {(m.context?.length ? m.context : [{ line: m.line, content: m.content }]).map((l) => (
                                <div key={`${m.line}-${l.line}`} className={`flex px-2 py-0.5 sm:px-3 ${l.line === m.line ? 'bg-cyan-400/10' : ''}`}>
                                  <span className="w-9 shrink-0 select-none pr-2 text-right text-slate-600 sm:w-12 sm:pr-3">{l.line}</span>
                                  <code className={`${wrapLines ? 'whitespace-pre-wrap break-all' : 'whitespace-pre'} min-w-0 flex-1 overflow-x-auto`}>{l.line === m.line ? renderHighlighted(l.content) : l.content}</code>
                                </div>
                              ))}
                            </div>
                          ))}
                          {!expanded && res.matches.length > 3 && <button type="button" onClick={() => setExpandedResults(new Set([res.snapshot_id]))} className="w-full px-4 py-2 text-left text-[10px] font-bold text-cyan-400 hover:bg-white/5">+ {L(`展开其余 ${res.matches.length - 3} 处命中`, `Show ${res.matches.length - 3} more matches`)}</button>}
                        </div>
                      </article>
                    );
                  })}
                </div>
                {response.total_pages > 1 && (
                  <div className="flex shrink-0 items-center justify-between border-t border-slate-100 px-4 py-2.5">
                    <span className="text-[10px] text-slate-400">{L(`共 ${response.total} 个快照结果`, `${response.total} snapshot results`)}</span>
                    <div className="flex items-center gap-2">
                      <button type="button" disabled={response.page <= 1 || loading} onClick={() => void runSearch(response.page - 1)} className="rounded-lg border border-slate-200 p-1.5 text-slate-500 disabled:opacity-30"><ChevronLeft size={13} /></button>
                      <span className="text-[10px] font-bold text-slate-600">{response.page} / {response.total_pages}</span>
                      <button type="button" disabled={response.page >= response.total_pages || loading} onClick={() => void runSearch(response.page + 1)} className="rounded-lg border border-slate-200 p-1.5 text-slate-500 disabled:opacity-30"><ChevronRight size={13} /></button>
                    </div>
                  </div>
                )}
              </main>
            </div>
          </>
        ) : (
          <div className="flex min-h-0 flex-1 max-md:flex-none max-md:py-5 items-center justify-center rounded-2xl border border-dashed border-slate-300 bg-white/70">
            <div className="max-w-2xl px-8 max-md:px-4 text-center">
              <span className="mx-auto flex h-20 w-20 items-center justify-center rounded-3xl bg-gradient-to-br from-cyan-50 to-blue-50 text-cyan-600 ring-1 ring-cyan-100"><Search size={34} strokeWidth={1.5} /></span>
              <h2 className="mt-5 text-lg font-black text-slate-800">{L('从“字符串搜索”升级为配置对象检索', 'Search configuration objects, not just strings')}</h2>
              <p className="mt-2 text-sm leading-6 text-slate-500">{L('系统会自动区分 IP、CIDR、VLAN、ASN、接口和协议，识别华为 VRP、H3C Comware 与 Cisco IOS 常见配置块，并默认遮蔽口令、密钥和 SNMP 团体字。', 'The workspace classifies IP, CIDR, VLAN, ASN, interface, and protocol queries, understands common vendor blocks, and redacts secrets by default.')}</p>
              <div className="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-3">
                {[
                  { icon: Sparkles, title: L('自动解释', 'Interpretation'), text: L('显示系统如何理解输入', 'See how input is understood') },
                  { icon: ShieldCheck, title: L('安全展示', 'Safe output'), text: L('敏感配置默认脱敏', 'Secrets redacted by default') },
                  { icon: History, title: L('历史追溯', 'History'), text: L('定位首次与末次出现', 'Trace first and last occurrence') },
                ].map((c) => (
                  <div key={c.title} className="rounded-xl border border-slate-200 bg-white p-3 text-left"><c.icon size={16} className="text-cyan-600" /><p className="mt-2 text-xs font-black text-slate-700">{c.title}</p><p className="mt-1 text-[10px] text-slate-400">{c.text}</p></div>
                ))}
              </div>
            </div>
          </div>
        )}
        {showLibrary && (isMobile ? (
          <MobileBottomSheet
            open={showLibrary}
            onClose={() => setShowLibrary(false)}
            title={L('个人搜索库', 'Personal search library')}
            subtitle={L('保存条件并回看最近检索', 'Saved conditions and recent searches')}
            closeLabel={L('关闭', 'Close')}
          >
            <div className="mb-3 flex gap-2 border-b border-slate-100 pb-3">
              <input value={saveName} onChange={(e) => setSaveName(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') void saveCurrentSearch(); }} placeholder={L('为当前条件命名…', 'Name current search…')} className={inputCls} />
              <button type="button" onClick={() => void saveCurrentSearch()} disabled={saving || !saveName.trim() || !query.trim()} className="inline-flex min-h-[38px] shrink-0 items-center gap-1 rounded-xl bg-slate-900 px-3 text-xs font-bold text-white disabled:opacity-40">{saving ? <Loader2 size={12} className="animate-spin" /> : <Save size={12} />}{L('保存', 'Save')}</button>
            </div>
            <p className="mb-2 flex items-center gap-2 text-[10px] font-black uppercase tracking-wider text-slate-400"><Star size={12} /> {L('已保存', 'Saved')}</p>
            <div className="space-y-2">
              {savedSearches.length === 0 ? <p className="rounded-xl border border-dashed border-slate-200 py-5 text-center text-[10px] text-slate-400">{L('尚未保存搜索条件', 'No saved searches')}</p> : savedSearches.map((item) => (
                <div key={item.id} className="flex items-center gap-2 rounded-xl border border-slate-200 p-2.5">
                  <button type="button" onClick={() => applySavedSearch(item)} className="min-w-0 flex-1 text-left"><p className="truncate text-xs font-black text-slate-700">{item.name || item.query_text}</p><p className="mt-0.5 truncate font-mono text-[10px] text-slate-400">{item.query_text} · {item.search_type}</p></button>
                  <ActionIconButton icon={Trash2} label={L('删除已保存搜索', 'Delete saved search')} size="sm" variant="danger" onClick={async () => { try { await apiRequest(`/api/configs/search/saved/${encodeURIComponent(item.id)}`, { method: 'DELETE' }); reloadLibrary(); } catch (e) { setError(e instanceof Error ? e.message : L('删除失败。', 'Delete failed.')); } }} />
                </div>
              ))}
            </div>
            <p className="mb-2 mt-5 flex items-center gap-2 text-[10px] font-black uppercase tracking-wider text-slate-400"><Clock3 size={12} /> {L('最近搜索', 'Recent')}</p>
            <div className="space-y-1">
              {recentSearches.map((item) => (
                <button type="button" key={item.id} onClick={() => applySavedSearch(item)} className="flex w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left hover:bg-slate-50">
                  <History size={12} className="shrink-0 text-slate-300" />
                  <div className="min-w-0 flex-1"><p className="truncate font-mono text-xs text-slate-600">{item.query_text}</p><p className="text-[10px] text-slate-400">{item.search_type} · {item.result_count || 0} {L('条结果', 'results')} · {item.duration_ms || 0} ms</p></div>
                </button>
              ))}
            </div>
          </MobileBottomSheet>
        ) : (
          <aside className="absolute bottom-4 right-5 top-4 z-40 flex w-[390px] max-w-[calc(100%-2.5rem)] flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl">
            <div className="flex items-center gap-3 border-b border-slate-100 px-4 py-3">
              <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-cyan-50 text-cyan-700"><Bookmark size={16} /></span>
              <div className="flex-1"><h3 className="text-sm font-black text-slate-800">{L('个人搜索库', 'Personal search library')}</h3><p className="text-[10px] text-slate-400">{L('保存条件并回看最近检索', 'Saved conditions and recent searches')}</p></div>
              <button type="button" onClick={() => setShowLibrary(false)} className="rounded-lg p-2 text-slate-400 hover:bg-slate-100"><X size={15} /></button>
            </div>
            <div className="border-b border-slate-100 bg-slate-50 p-3 flex gap-2">
              <input value={saveName} onChange={(e) => setSaveName(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') void saveCurrentSearch(); }} placeholder={L('为当前条件命名…', 'Name current search…')} className={inputCls} />
              <button type="button" onClick={() => void saveCurrentSearch()} disabled={saving || !saveName.trim() || !query.trim()} className="inline-flex shrink-0 items-center gap-1 rounded-xl bg-slate-900 px-3 text-[10px] font-bold text-white disabled:opacity-40">{saving ? <Loader2 size={12} className="animate-spin" /> : <Save size={12} />}{L('保存', 'Save')}</button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto p-3">
              <p className="mb-2 flex items-center gap-2 text-[10px] font-black uppercase tracking-wider text-slate-400"><Star size={12} /> {L('已保存', 'Saved')}</p>
              <div className="space-y-2">
                {savedSearches.length === 0 ? <p className="rounded-xl border border-dashed border-slate-200 py-5 text-center text-[10px] text-slate-400">{L('尚未保存搜索条件', 'No saved searches')}</p> : savedSearches.map((item) => (
                  <div key={item.id} className="group flex items-center gap-2 rounded-xl border border-slate-200 p-2.5 hover:border-cyan-200 hover:bg-cyan-50/30">
                    <button type="button" onClick={() => applySavedSearch(item)} className="min-w-0 flex-1 text-left"><p className="truncate text-xs font-black text-slate-700">{item.name || item.query_text}</p><p className="mt-0.5 truncate font-mono text-[9px] text-slate-400">{item.query_text} · {item.search_type}</p></button>
                    <ActionIconButton icon={Trash2} label={L('删除已保存搜索', 'Delete saved search')} size="xs" variant="danger" onClick={async () => { try { await apiRequest(`/api/configs/search/saved/${encodeURIComponent(item.id)}`, { method: 'DELETE' }); reloadLibrary(); } catch (e) { setError(e instanceof Error ? e.message : L('删除失败。', 'Delete failed.')); } }} className="opacity-0 group-hover:opacity-100" />
                  </div>
                ))}
              </div>
              <p className="mb-2 mt-5 flex items-center gap-2 text-[10px] font-black uppercase tracking-wider text-slate-400"><Clock3 size={12} /> {L('最近搜索', 'Recent')}</p>
              <div className="space-y-1">
                {recentSearches.map((item) => (
                  <button type="button" key={item.id} onClick={() => applySavedSearch(item)} className="flex w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left hover:bg-slate-50">
                    <History size={12} className="shrink-0 text-slate-300" />
                    <div className="min-w-0 flex-1"><p className="truncate font-mono text-[10px] text-slate-600">{item.query_text}</p><p className="text-[9px] text-slate-400">{item.search_type} · {item.result_count || 0} {L('条结果', 'results')} · {item.duration_ms || 0} ms</p></div>
                  </button>
                ))}
              </div>
            </div>
          </aside>
        ))}
      </div>
    </div>
  );
};

export default ConfigSearchTab;

