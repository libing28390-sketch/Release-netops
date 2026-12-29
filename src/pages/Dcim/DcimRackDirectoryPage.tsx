import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, Box, Building2, Columns3, Download, FileText, HardDrive, LayoutGrid, List, MapPin, Pencil, Plus, RefreshCw, Search, Server, Trash2, Upload, Zap } from 'lucide-react';
import PageHero from '../../components/PageHero';
import Pagination from '../../components/Pagination';
import { ActionButton } from '../../components/ui/ActionIconButton';
import { apiRequest } from '../../api/http';
import { API } from '../RackManagement/constants';
import { fetchJson } from '../RackManagement/helpers';
import { useRackReadModel } from '../RackManagement/hooks/useRackReadModel';
import type { RackSummary, RackSummaryPage, RackType } from '../RackManagement/types';
import { buildDcimRackDetailPath, buildDcimRacksPath, buildDcimRoomDetailPath, buildDcimRoomsPath, type DcimParsedSubView } from '../../domain/dcimRoutes';
import { downloadRackImportTemplate, exportRacksWorkbook, parseAndPreviewRackImport, requestRackImport, type RackImportPayload } from '../RackManagement/rackWorkbookIO';
import type { RackImportPreviewRow } from '../RackManagement/components/RackImportPreviewDialog';

import { QuickRoomCreateModal } from '../RackManagement/components/QuickRoomCreateModal';
import { RackFormModal } from './RackFormModal';
import { CrudModal } from '../../components/ui/CrudModal';
import { MobileCard, MobileCardField, MobileCardList } from '../../components/ui/MobileCardList';
import { useIsMobile } from '../../hooks/useIsMobile';
import { lazyWithRetry } from '../../utils/lazyWithRetry';

const FruPreview = lazyWithRetry(() => import('./FruPreview'));
const RackImportPreviewDialog = lazyWithRetry(() => import('../RackManagement/components/RackImportPreviewDialog'));

// Lazy-loaded ONLY when drilling into a specific rack (/dcim/racks/:rackId/*) so directory view
// never eagerly loads WebGL / Three.js / single-rack 3D models (T34).
const RackManagementTab = lazyWithRetry(() => import('../RackManagement').then((m) => ({ default: m.RackManagementTab })), );

interface SiteOption { id: string; site_code: string; site_name: string;}

interface SpatialLocationOption { id: string; site_id: string; parent_id?: string | null; location_type: string; code: string; name: string;}

export interface DcimRackDirectoryPageProps {
  language: string;
  t: (key: string) => string;
  initialSubView?: 'directory' | 'rack-detail' | 'rack-elevation' | 'rack-scene';
  initialRackId?: string;
  initialSiteId?: string;
  initialRoomId?: string;
  onNavigateDcim?: (path: string) => void;
}

function navigatePath(path: string, onNavigateDcim?: (path: string) => void) {
  if (onNavigateDcim) {
    onNavigateDcim(path);
    return;
  }
  try {
    window.history.pushState({}, '', path);
    window.dispatchEvent(new PopStateEvent('popstate'));
  } catch {
    window.location.assign(path);
  }
}

function formatWattsShort(watts: number): string {
  if (watts >= 1000) return `${(watts / 1000).toFixed(1)} kW`;
  return `${Math.round(watts)} W`;
}

function getPowerSummary(rack: RackSummary, zh: boolean): { primary: string; secondary: string | null; isUnsetRated: boolean } {
  const ratedWatts = Number(rack.power_capacity_watts || rack.power_capacity_w || 0);
  const usedWatts = Number(rack.power_used_watts || 0);
  const hasRated = Number.isFinite(ratedWatts) && ratedWatts > 0;
  const hasUsed = Number.isFinite(usedWatts) && usedWatts > 0;
  if (hasRated) {
    return {
      primary: formatWattsShort(ratedWatts),
      secondary: hasUsed ? (zh ? `已用 ${formatWattsShort(usedWatts)}` : `Used ${formatWattsShort(usedWatts)}`) : null,
      isUnsetRated: false,
    };
  }
  if (hasUsed) {
    return {
      primary: zh ? `汇总 ${formatWattsShort(usedWatts)}` : `Est. ${formatWattsShort(usedWatts)}`,
      secondary: zh ? '未设额定' : 'Rated unset',
      isUnsetRated: true,
    };
  }
  return {
    primary: zh ? '未设额定' : 'Unset',
    secondary: null,
    isUnsetRated: true,
  };
}

function formatUtilPct(pct: number | null | undefined, totalU: number): string {
  if (totalU <= 0 || pct == null || !Number.isFinite(pct)) return '—';
  return `${pct.toFixed(1)}%`;
}

export const DcimRackDirectoryPage: React.FC<DcimRackDirectoryPageProps> = ({
  language,
  t,
  initialSubView = 'directory',
  initialRackId = '',
  initialSiteId = '',
  initialRoomId = '',
  onNavigateDcim,
}) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  // If a specific rackId route is active (/dcim/racks/:rackId, /elevation, /scene),
  // delegate to existing RackManagementTab in single-rack DCIM mode.
  const isSingleRackRoute = Boolean(initialRackId && initialSubView !== 'directory');
  const [sites, setSites] = useState<SiteOption[]>([]);
  const [locations, setLocations] = useState<SpatialLocationOption[]>([]);
  const [rackTypes, setRackTypes] = useState<RackType[]>([]);
  const rackTypesLoadedRef = useRef(false);
  const importInputRef = useRef<HTMLInputElement>(null);
  const importButtonRef = useRef<HTMLButtonElement>(null);
  const [importStage, setImportStage] = useState<'reading' | 'previewing' | 'importing' | null>(null);
  const [importPending, setImportPending] = useState<{ racks: RackImportPayload[]; rows: RackImportPreviewRow[] } | null>(null);
  const [importError, setImportError] = useState('');
  const [ioNotice, setIoNotice] = useState<{ tone: 'ok' | 'err'; text: string } | null>(null);
  const [exporting, setExporting] = useState(false);
  const [showQuickRoomModal, setShowQuickRoomModal] = useState(false);
  const [showRackFormModal, setShowRackFormModal] = useState(false);
  const [showParts, setShowParts] = useState(false);
  const [editingRack, setEditingRack] = useState<RackSummary | null>(null);
  const [deletingRack, setDeletingRack] = useState<RackSummary | null>(null);
  const [deleteSaving, setDeleteSaving] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  const [siteFilter, setSiteFilter] = useState(initialSiteId);
  const [roomFilter, setRoomFilter] = useState(initialRoomId);
  const [placementFilter, setPlacementFilter] = useState<'all' | 'located' | 'unlocated'>('all');
  const [keywordInput, setKeywordInput] = useState('');
  const [keyword, setKeyword] = useState('');
  const [viewMode, setViewMode] = useState<'table' | 'cards'>('table');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  useEffect(() => { setSiteFilter(initialSiteId); setPage(1); }, [initialSiteId]);
  useEffect(() => { setRoomFilter(initialRoomId); setPage(1); }, [initialRoomId]);
  // Debounce search input
  useEffect(() => { const timer = window.setTimeout(() => { setKeyword(keywordInput.trim()); setPage(1); }, 240); return () => window.clearTimeout(timer); }, [keywordInput]);
  // Load sites and spatial rooms only when in directory mode
  useEffect(() => {
    if (isSingleRackRoute) return;
    let active = true;
    Promise.all([
      fetchJson<SiteOption[]>(`${API}/cmdb/sites`).catch(() => [] as SiteOption[]),
      apiRequest<{ data?: SpatialLocationOption[] } | SpatialLocationOption[]>(`${API}/locations`)
        .then((resp) => (Array.isArray(resp) ? resp : resp?.data || []))
        .catch(() => [] as SpatialLocationOption[]),
    ]).then(([siteRows, locRows]) => {
      if (!active) return;
      setSites(Array.isArray(siteRows) ? siteRows : []);
      setLocations(Array.isArray(locRows) ? locRows : []);
    });
    return () => { active = false; };
  }, [isSingleRackRoute]);
  const {racks, total, summaryLoading, summaryError, reloadSummaries,} = useRackReadModel({
    page,
    pageSize,
    keyword,
    siteId: siteFilter,
    locationId: placementFilter === 'unlocated' ? '' : roomFilter,
    unassignedOnly: placementFilter === 'unlocated',
  });
  const locationById = useMemo(() => { const map = new Map<string, SpatialLocationOption>(); for (const loc of locations) map.set(loc.id, loc); return map; }, [locations]);
  const siteNameById = useMemo(() => { const map = new Map<string, string>(); for (const s of sites) map.set(s.id, s.site_name); return map; }, [sites]);
  const siteById = useMemo(() => { const map = new Map<string, SiteOption>(); for (const s of sites) map.set(s.id, s); return map; }, [sites]);
  const loadRackTypes = useCallback(async (): Promise<RackType[]> => {
    const list = await fetchJson<RackType[]>(`${API}/rack-types`);
    const safeList = Array.isArray(list) ? list : [];
    setRackTypes(safeList);
    rackTypesLoadedRef.current = true;
    return safeList;
  }, []);
  const openCreateRackModal = useCallback(() => {
    if (!rackTypesLoadedRef.current) {
      void loadRackTypes().catch(() => {});
    }
    setEditingRack(null);
    setShowRackFormModal(true);
  }, [loadRackTypes]);
  const openEditRackModal = useCallback((rack: RackSummary) => {
    if (!rackTypesLoadedRef.current) {
      void loadRackTypes().catch(() => {});
    }
    setEditingRack(rack);
    setShowRackFormModal(true);
  }, [loadRackTypes]);
  const openDeleteRackModal = useCallback((rack: RackSummary) => {
    setDeleteError('');
    setDeletingRack(rack);
  }, []);
  const confirmDeleteRack = useCallback(async () => {
    if (!deletingRack || deleteSaving) return;
    setDeleteError('');
    setDeleteSaving(true);
    try {
      await apiRequest(`${API}/racks/${encodeURIComponent(deletingRack.id)}`, { method: 'DELETE' });
      const deletedName = deletingRack.name;
      setDeletingRack(null);
      setIoNotice({ tone: 'ok', text: zh ? `已删除机柜「${deletedName}」。` : `Deleted rack "${deletedName}".` });
      reloadSummaries();
    } catch (err: any) {
      const msg = err?.detail?.message || err?.detail || err?.message || (zh ? '删除机柜失败。' : 'Failed to delete rack.');
      setDeleteError(typeof msg === 'string' ? msg : JSON.stringify(msg));
    } finally {
      setDeleteSaving(false);
    }
  }, [deletingRack, deleteSaving, zh, reloadSummaries]);
  const handleDownloadTemplate = useCallback(async () => {
    setIoNotice(null);
    try {
      const effectiveRackTypes = rackTypesLoadedRef.current ? rackTypes : await loadRackTypes().catch(() => rackTypes);
      await downloadRackImportTemplate({
        zh,
        locations,
        locationById,
        siteOptions: sites,
        siteById,
        rackTypes: effectiveRackTypes,
      });
    } catch (err: any) {
      setIoNotice({ tone: 'err', text: zh ? `下载导入模板失败：${err?.message || '未知错误'}` : `Template download failed: ${err?.message || 'unknown error'}` });
    }
  }, [zh, locations, locationById, sites, siteById, rackTypes, loadRackTypes]);
  const handleImportFile = useCallback(async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file || importStage) return;
    setIoNotice(null);
    setImportError('');
    setImportStage('reading');
    try {
      const pending = await parseAndPreviewRackImport({
        file,
        zh,
        rackTypes,
        rackTypesLoaded: rackTypesLoadedRef.current,
        loadRackTypes,
        onPreviewStage: () => setImportStage('previewing'),
      });
      setImportPending(pending);
    } catch (err: any) {
      setIoNotice({ tone: 'err', text: zh ? `导入预览失败：${err?.message || '请求失败'}` : `Import preview failed: ${err?.message || 'request failed'}` });
    } finally {
      setImportStage(null);
    }
  }, [importStage, zh, rackTypes, loadRackTypes]);
  const confirmRackImport = useCallback(async () => {
    if (!importPending || importStage) return;
    setImportError('');
    setImportStage('importing');
    try {
      const result = await requestRackImport(false, importPending.racks, zh);
      const count = Array.isArray(result.data) ? result.data.length : importPending.racks.length;
      setImportPending(null);
      setIoNotice({ tone: 'ok', text: zh ? `导入完成：成功导入 ${count} 台机柜。` : `Import complete: ${count} racks imported.` });
      reloadSummaries();
    } catch (err: any) {
      setImportError(err?.message || (zh ? '导入失败，请重试。' : 'Import failed. Try again.'));
    } finally {
      setImportStage(null);
    }
  }, [importPending, importStage, zh, reloadSummaries]);
  const handleExportRacks = useCallback(async () => {
    if (exporting) return;
    setIoNotice(null);
    setExporting(true);
    try {
      const effectiveRackTypes = rackTypesLoadedRef.current ? rackTypes : await loadRackTypes().catch(() => rackTypes);
      const allItems: RackSummary[] = [];
      let curPage = 1;
      const exportPageSize = 500;
      while (true) {
        const qs = new URLSearchParams({
          page: String(curPage),
          page_size: String(exportPageSize),
        });
        if (keyword) qs.set('keyword', keyword);
        if (siteFilter) qs.set('site_id', siteFilter);
        if (placementFilter === 'unlocated') qs.set('unassigned_only', 'true');
        else if (roomFilter) qs.set('location_id', roomFilter);
        const pageResp = await fetchJson<RackSummaryPage>(`${API}/racks/summary?${qs.toString()}`);
        const batch = Array.isArray(pageResp?.items) ? pageResp.items : [];
        allItems.push(...batch);
        if (allItems.length >= Number(pageResp?.total ?? batch.length) || batch.length < exportPageSize) break;
        curPage += 1;
      }
      const filtered = placementFilter === 'located' ? allItems.filter((r) => Boolean(r.location_id)) : allItems;
      if (filtered.length === 0) {
        setIoNotice({ tone: 'err', text: zh ? '当前筛选条件下没有可导出的机柜。' : 'No racks match the current filters to export.' });
        return;
      }
      const count = await exportRacksWorkbook({ zh, racks: filtered, locationById, siteById, rackTypes: effectiveRackTypes });
      setIoNotice({ tone: 'ok', text: zh ? `已导出 ${count} 台机柜清单 (.xlsx)。` : `Exported ${count} racks (.xlsx).` });
    } catch (err: any) {
      setIoNotice({ tone: 'err', text: zh ? `导出机柜失败：${err?.message || '请求失败'}` : `Rack export failed: ${err?.message || 'request failed'}` });
    } finally {
      setExporting(false);
    }
  }, [exporting, rackTypes, loadRackTypes, keyword, siteFilter, placementFilter, roomFilter, zh, locationById, siteById]);
  const roomOptions = useMemo(() => {
    return locations.filter((loc) => {
      if (siteFilter && loc.site_id !== siteFilter) return false;
      return loc.location_type === 'server_room' || loc.location_type === 'room' || loc.location_type === 'cage';
    });
  }, [locations, siteFilter]);
  const displayedRacks = useMemo(() => { if (placementFilter === 'located') { return racks.filter((r) => Boolean(r.location_id)); } return racks; }, [racks, placementFilter]);
  const handleSiteChange = useCallback(
    (nextSiteId: string) => {
      setSiteFilter(nextSiteId);
      setRoomFilter('');
      setPage(1);
      navigatePath( buildDcimRacksPath(nextSiteId ? { siteId: nextSiteId } : undefined), onNavigateDcim,);
    },
    [onNavigateDcim],
  );
  const handleRoomChange = useCallback(
    (nextRoomId: string) => {
      setRoomFilter(nextRoomId);
      setPage(1);
      navigatePath( buildDcimRacksPath({ ...(siteFilter ? { siteId: siteFilter } : {}), ...(nextRoomId ? { roomId: nextRoomId } : {}), }), onNavigateDcim,);
    },
    [onNavigateDcim, siteFilter],
  );
  const openRackElevation = useCallback(
    (rack: RackSummary) => {
      navigatePath(
        buildDcimRackDetailPath(rack.id, 'elevation', { ...(rack.site_id ? { siteId: rack.site_id } : {}), ...(rack.location_id ? { roomId: rack.location_id } : {}), }),
        onNavigateDcim,
      );
    },
    [onNavigateDcim],
  );
  const openRackScene = useCallback(
    (rack: RackSummary) => {
      navigatePath(
        buildDcimRackDetailPath(rack.id, 'scene', { ...(rack.site_id ? { siteId: rack.site_id } : {}), ...(rack.location_id ? { roomId: rack.location_id } : {}), }),
        onNavigateDcim,
      );
    },
    [onNavigateDcim],
  );
  if (isSingleRackRoute) {
    const subRoute: {subView: DcimParsedSubView; rackId: string; siteId?: string; roomId?: string;} = {subView: initialSubView, rackId: initialRackId, ...(initialSiteId ? { siteId: initialSiteId } : {}), ...(initialRoomId ? { roomId: initialRoomId } : {}),};
    return (
      <React.Suspense
        fallback={
          <div className="flex h-[420px] items-center justify-center text-xs" style={{ color: 'var(--muted-text)' }}> {zh ? '正在加载机柜视图...' : 'Loading rack workspace...'} </div>
        }
      >
        <RackManagementTab language={language} t={t} dcimSection="racks" initialSubRoute={subRoute} onNavigateDcim={onNavigateDcim} />
      </React.Suspense>
    );
  }
  return (
    <div className="flex flex-col gap-4 p-4 md:p-5">
      <input
        ref={importInputRef}
        type="file"
        accept=".xlsx,.xls,.csv"
        className="hidden"
        disabled={Boolean(importStage || importPending)}
        onChange={handleImportFile}
      />
      <PageHero
        icon={HardDrive}
        title={zh ? '机柜目录与管理' : 'Rack Directory & Management'}
        subtitle={
          zh
            ? '跨站点、跨机房统一检索所有机柜（含空柜与待定位机柜），按需进入 2D 正反面板或单柜 3D'
            : 'Cross-site rack directory including empty and unlocated racks, with on-demand 2D elevation and single-rack 3D'
        }
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <ActionButton variant="default" size="sm" onClick={() => setShowParts(true)}>
              <Box size={13} /> {zh ? '部件预览' : 'Parts preview'}
            </ActionButton>
            <ActionButton variant="default" size="sm" onClick={() => void handleDownloadTemplate()}>
              <FileText size={13} />
              {zh ? '下载模板' : 'Template'}
            </ActionButton>
            <ActionButton
              ref={importButtonRef}
              variant="default"
              size="sm"
              disabled={Boolean(importStage || importPending)}
              onClick={() => importInputRef.current?.click()}
            >
              <Upload size={13} />
              {importStage === 'reading'
                ? (zh ? '读取中…' : 'Reading…')
                : importStage === 'previewing'
                  ? (zh ? '校验中…' : 'Validating…')
                  : (zh ? '导入机柜' : 'Import')}
            </ActionButton>
            <ActionButton variant="default" size="sm" disabled={exporting} onClick={() => void handleExportRacks()}>
              <Download size={13} />
              {exporting ? (zh ? '导出中…' : 'Exporting…') : (zh ? '导出机柜' : 'Export')}
            </ActionButton>
            <ActionButton variant="primary" size="sm" onClick={openCreateRackModal}>
              <Plus size={13} />
              {zh ? '新建机柜' : 'New Rack'}
            </ActionButton>
            <ActionButton variant="default" size="sm" onClick={() => setShowQuickRoomModal(true)} > <Plus size={13} /> {zh ? '一键建机房' : 'New Room'} </ActionButton>
            <ActionButton variant="default" size="sm" onClick={() => navigatePath(buildDcimRoomsPath(siteFilter ? { siteId: siteFilter } : undefined), onNavigateDcim)} >
              <Building2 size={13} />
              {zh ? '进入机房空间' : 'Open Rooms'}
            </ActionButton>
            <ActionButton variant="default" size="sm" onClick={reloadSummaries} disabled={summaryLoading} >
              <RefreshCw size={13} className={summaryLoading ? 'animate-spin' : ''} />
              {zh ? '刷新' : 'Refresh'}
            </ActionButton>
          </div>
        }
      />
      {ioNotice && (
        <div
          role={ioNotice.tone === 'err' ? 'alert' : 'status'}
          className={`flex items-center justify-between gap-2 rounded-xl border px-4 py-2.5 text-xs ${
            ioNotice.tone === 'err'
              ? 'border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300'
              : 'border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
          }`}
        >
          <span className="flex items-center gap-2">
            {ioNotice.tone === 'err' && <AlertTriangle size={14} className="shrink-0" />}
            {ioNotice.text}
          </span>
          <button type="button" onClick={() => setIoNotice(null)} className="shrink-0 text-[11px] font-medium opacity-75 hover:opacity-100">
            {zh ? '关闭' : 'Dismiss'}
          </button>
        </div>
      )}
      {/* Filter Bar */}
      <div
        className="flex flex-wrap items-center justify-between gap-2.5 rounded-xl border p-3 shadow-sm"
        style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
      >
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5" style={{ background: 'var(--input-bg, transparent)', borderColor: 'var(--card-border)' }} >
            <Search size={13} style={{ color: 'var(--muted-text)' }} />
            <input
              type="text"
              value={keywordInput}
              onChange={(e) => setKeywordInput(e.target.value)}
              placeholder={zh ? '搜索机柜名称 / 编号 / 机房...' : 'Search rack name / code / room...'}
              className="w-48 bg-transparent text-xs outline-none md:w-56"
              style={{ color: 'var(--body-text)' }}
            />
          </div>
          <select
            aria-label={zh ? '站点筛选' : 'Site filter'}
            value={siteFilter}
            onChange={(e) => handleSiteChange(e.target.value)}
            className="rounded-lg border px-2.5 py-1.5 text-xs outline-none"
            style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
          >
            <option value="">{zh ? '全部站点' : 'All Sites'}</option>
            {sites.map((s) => ( <option key={s.id} value={s.id}> {s.site_name} </option> ))}
          </select>
          <select
            aria-label={zh ? '机房筛选' : 'Room filter'}
            value={roomFilter}
            onChange={(e) => handleRoomChange(e.target.value)}
            disabled={placementFilter === 'unlocated'}
            className="rounded-lg border px-2.5 py-1.5 text-xs outline-none disabled:opacity-50"
            style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
          >
            <option value="">{zh ? '全部机房' : 'All Rooms'}</option>
            {roomOptions.map((loc) => ( <option key={loc.id} value={loc.id}> {loc.name} </option> ))}
          </select>
          <div className="flex items-center rounded-lg border p-0.5 text-[11px]" style={{ borderColor: 'var(--card-border)' }}>
            {([
              { id: 'all', label: zh ? '全部' : 'All' },
              { id: 'located', label: zh ? '已定位' : 'Located' },
              { id: 'unlocated', label: zh ? '待定位' : 'Unlocated' },
            ] as const).map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => {
                  setPlacementFilter(opt.id);
                  if (opt.id === 'unlocated') setRoomFilter('');
                  setPage(1);
                }}
                className={`rounded-md px-2.5 py-1 font-medium transition-colors ${
                  placementFilter === opt.id ? 'bg-cyan-600 text-white' : ''
                }`}
                style={placementFilter !== opt.id ? { color: 'var(--muted-text)' } : undefined}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>
        <div className="flex items-center gap-1 rounded-lg border p-0.5" style={{ borderColor: 'var(--card-border)' }}>
          <button
            type="button"
            title={zh ? '表格视图' : 'Table view'}
            onClick={() => setViewMode('table')}
            className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium ${
              viewMode === 'table' ? 'bg-cyan-600 text-white' : ''
            }`}
            style={viewMode !== 'table' ? { color: 'var(--muted-text)' } : undefined}
          >
            <List size={13} />
            {zh ? '列表' : 'Table'}
          </button>
          <button
            type="button"
            title={zh ? '卡片视图' : 'Card view'}
            onClick={() => setViewMode('cards')}
            className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium ${
              viewMode === 'cards' ? 'bg-cyan-600 text-white' : ''
            }`}
            style={viewMode !== 'cards' ? { color: 'var(--muted-text)' } : undefined}
          >
            <LayoutGrid size={13} />
            {zh ? '卡片' : 'Cards'}
          </button>
        </div>
      </div>
      {summaryError && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-2.5 text-xs text-rose-600 dark:text-rose-300"> {summaryError} </div>
      )}
      {/* Table or Card View */}
      <div className="overflow-hidden rounded-xl border shadow-sm" style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }} >
        {summaryLoading && displayedRacks.length === 0 ? (
          <div className="py-16 text-center text-xs" style={{ color: 'var(--muted-text)' }}> {zh ? '正在加载机柜目录...' : 'Loading racks...'} </div>
        ) : displayedRacks.length === 0 ? (
          <div className="py-16 text-center text-xs" style={{ color: 'var(--muted-text)' }}> {zh ? '当前筛选条件下没有匹配的机柜' : 'No racks match the current filters'} </div>
        ) : viewMode === 'table' && isMobile ? (
          <div className="p-3" data-testid="dcim-racks-mobile-list">
            <MobileCardList>
              {displayedRacks.map((rack) => {
                const isLocated = Boolean(rack.location_id);
                const locObj = rack.location_id ? locationById.get(rack.location_id) : undefined;
                const siteText = (rack.site_id && siteNameById.get(rack.site_id)) || rack.site_name || rack.site_label || '—';
                const roomText = locObj?.name || rack.room_name || rack.room || (zh ? '未分配机房' : 'Unassigned');
                const power = getPowerSummary(rack, zh);
                return (
                  <MobileCard
                    key={rack.id}
                    title={rack.name}
                    subtitle={`${siteText} · ${roomText}${rack.row ? ` · ${rack.row}` : ''}`}
                    badge={
                      <span
                        className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                          isLocated
                            ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                            : 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
                        }`}
                      >
                        {isLocated ? (zh ? '已定位' : 'Located') : zh ? '待定位' : 'Unlocated'}
                      </span>
                    }
                    actions={
                      <>
                        <button
                          type="button"
                          onClick={() => openRackElevation(rack)}
                          className="inline-flex min-h-[44px] flex-1 items-center justify-center gap-1 rounded-lg bg-cyan-600 px-2.5 text-xs font-semibold text-white hover:bg-cyan-700"
                        >
                          <Columns3 size={13} />
                          {zh ? '2D 面板' : '2D Panel'}
                        </button>
                        <button
                          type="button"
                          onClick={() => openRackScene(rack)}
                          className="inline-flex min-h-[44px] flex-1 items-center justify-center gap-1 rounded-lg border px-2.5 text-xs font-semibold"
                          style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                        >
                          <Box size={13} />
                          {zh ? '3D' : '3D'}
                        </button>
                        <button
                          type="button"
                          onClick={() => openEditRackModal(rack)}
                          aria-label={zh ? `编辑机柜 ${rack.name}` : `Edit rack ${rack.name}`}
                          className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-lg border"
                          style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
                        >
                          <Pencil size={14} />
                        </button>
                        <button
                          type="button"
                          onClick={() => openDeleteRackModal(rack)}
                          aria-label={zh ? `删除机柜 ${rack.name}` : `Delete rack ${rack.name}`}
                          className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-lg border"
                          style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
                        >
                          <Trash2 size={14} />
                        </button>
                      </>
                    }
                  >
                    <MobileCardField label={zh ? '设备数' : 'Devices'} value={rack.device_count ?? 0} />
                    <MobileCardField label={zh ? 'U位 (总/已用/剩)' : 'U (Total/Used/Free)'} value={`${rack.total_u} / ${rack.used_u} / ${rack.available_u} (${formatUtilPct(rack.u_utilization_pct, rack.total_u)})`} />
                    <MobileCardField label={zh ? '额定功耗 / 规格' : 'Power / Spec'} value={`${power.primary} · ${rack.width_mm || 600}×${rack.depth_mm || 1000}mm`} />
                  </MobileCard>
                );
              })}
            </MobileCardList>
          </div>
        ) : viewMode === 'table' ? (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[920px] border-collapse text-left text-xs">
              <thead>
                <tr className="border-b text-[11px] font-semibold" style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}>
                  <th className="px-4 py-3">{zh ? '机柜名称 / 编号' : 'Rack Name / Code'}</th>
                  <th className="px-3 py-3">{zh ? '站点 / 机房' : 'Site / Room'}</th>
                  <th className="px-3 py-3 text-right">{zh ? '设备数' : 'Devices'}</th>
                  <th className="px-3 py-3 text-right">{zh ? '总U / 已用 / 剩余' : 'Total / Used / Free U'}</th>
                  <th className="px-3 py-3 text-right">{zh ? '占用率' : 'Utilization'}</th>
                  <th className="px-3 py-3">{zh ? '空间定位状态' : 'Location Status'}</th>
                  <th className="px-3 py-3">{zh ? '额定功耗 / 规格' : 'Rated Power / Spec'}</th>
                  <th className="px-4 py-3 text-right">{zh ? '操作' : 'Actions'}</th>
                </tr>
              </thead>
              <tbody>
                {displayedRacks.map((rack) => {
                  const isLocated = Boolean(rack.location_id);
                  const locObj = rack.location_id ? locationById.get(rack.location_id) : undefined;
                  const siteText = (rack.site_id && siteNameById.get(rack.site_id)) || rack.site_name || rack.site_label || '—';
                  const roomText = locObj?.name || rack.room_name || rack.room || '';
                  const isEmpty = (rack.device_count || 0) === 0;
                  return (
                    <tr key={rack.id} className="border-b transition-colors hover:bg-slate-500/5" style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }} >
                      <td className="px-4 py-2.5">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold" style={{ color: 'var(--heading-text)' }}> {rack.name} </span>
                          {isEmpty && (
                            <span className="rounded bg-slate-500/15 px-1.5 py-0.5 text-[10px] font-medium" style={{ color: 'var(--muted-text)' }}> {zh ? '空柜' : 'Empty'} </span>
                          )}
                        </div>
                        {rack.rack_code && rack.rack_code !== rack.name && (
                          <div className="text-[11px]" style={{ color: 'var(--muted-text)' }}> {rack.rack_code} </div>
                        )}
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="font-medium">{siteText}</div>
                        <div className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                          {roomText || (zh ? '未分配机房' : 'Unassigned room')}
                          {rack.row ? ` · ${rack.row}` : ''}
                        </div>
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono">{rack.device_count ?? 0}</td>
                      <td className="px-3 py-2.5 text-right font-mono whitespace-nowrap"> {rack.total_u} / {rack.used_u} / {rack.available_u} </td>
                      <td className="px-3 py-2.5 text-right font-mono"> {formatUtilPct(rack.u_utilization_pct, rack.total_u)} </td>
                      <td className="px-3 py-2.5">
                        {isLocated ? (
                          <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium text-emerald-700 dark:text-emerald-300">
                            <MapPin size={11} />
                            {zh ? '已定位' : 'Located'}
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] font-medium text-amber-700 dark:text-amber-300">
                            <MapPin size={11} />
                            {zh ? '待定位' : 'Unlocated'}
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-2.5">
                        {(() => {
                          const power = getPowerSummary(rack, zh);
                          return (
                            <>
                              <div className="flex items-center gap-1 whitespace-nowrap">
                                <Zap size={11} className={power.isUnsetRated ? 'text-slate-400' : 'text-amber-500'} />
                                <span className={power.isUnsetRated ? 'font-medium' : 'font-semibold'} style={{ color: 'var(--heading-text)' }}>{power.primary}</span>
                                {power.secondary && (
                                  <span className="rounded bg-slate-500/10 px-1 py-0.5 text-[9.5px]" style={{ color: 'var(--muted-text)' }}>
                                    {power.secondary}
                                  </span>
                                )}
                              </div>
                              <div className="text-[11px]" style={{ color: 'var(--muted-text)' }}> {rack.width_mm || 600}×{rack.depth_mm || 1000}mm </div>
                            </>
                          );
                        })()}
                      </td>
                      <td className="px-4 py-2.5 text-right">
                        <div className="inline-flex items-center gap-1">
                          <button
                            type="button"
                            onClick={() => openRackElevation(rack)}
                            className="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-semibold hover:border-cyan-500 hover:text-cyan-600"
                            style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                          >
                            <Columns3 size={12} />
                            {zh ? '2D 正反面板' : '2D Elevation'}
                          </button>
                          <button
                            type="button"
                            onClick={() => openRackScene(rack)}
                            className="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-semibold hover:border-indigo-500 hover:text-indigo-600"
                            style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                          >
                            <Box size={12} />
                            {zh ? '单柜 3D' : '3D Rack'}
                          </button>
                          {rack.location_id && (
                            <button
                              type="button"
                              onClick={() =>
                                navigatePath( buildDcimRoomDetailPath( rack.location_id!, 'layout', rack.site_id ? { siteId: rack.site_id } : undefined, ), onNavigateDcim,)
                              }
                              className="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-medium hover:border-cyan-500 hover:text-cyan-600"
                              style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
                              title={zh ? '查看所属机房 2D 平面图' : 'Open room 2D layout'}
                            >
                              <Building2 size={12} />
                              {zh ? '机房' : 'Room'}
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => openEditRackModal(rack)}
                            className="inline-flex items-center rounded-md border p-1 hover:border-cyan-500 hover:text-cyan-600"
                            style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
                            title={zh ? '编辑机柜' : 'Edit rack'}
                            aria-label={zh ? `编辑机柜 ${rack.name}` : `Edit rack ${rack.name}`}
                          >
                            <Pencil size={12} />
                          </button>
                          <button
                            type="button"
                            onClick={() => openDeleteRackModal(rack)}
                            className="inline-flex items-center rounded-md border p-1 hover:border-rose-500 hover:text-rose-600"
                            style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
                            title={zh ? '删除机柜' : 'Delete rack'}
                            aria-label={zh ? `删除机柜 ${rack.name}` : `Delete rack ${rack.name}`}
                          >
                            <Trash2 size={12} />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-3 p-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {displayedRacks.map((rack) => {
              const isLocated = Boolean(rack.location_id);
              const locObj = rack.location_id ? locationById.get(rack.location_id) : undefined;
              const siteText = (rack.site_id && siteNameById.get(rack.site_id)) || rack.site_name || rack.site_label || '—';
              const roomText = locObj?.name || rack.room_name || rack.room || (zh ? '未分配机房' : 'Unassigned');
              const utilPct = rack.u_utilization_pct ?? 0;
              return (
                <div
                  key={rack.id}
                  className="flex flex-col justify-between rounded-xl border p-3.5 transition-colors hover:border-cyan-500/60"
                  style={{ borderColor: 'var(--card-border)' }}
                >
                  <div>
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="truncate text-sm font-bold" style={{ color: 'var(--heading-text)' }}> {rack.name} </div>
                        <div className="mt-0.5 truncate text-[11px]" style={{ color: 'var(--muted-text)' }}> {siteText} · {roomText} </div>
                      </div>
                      <span
                        className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                          isLocated
                            ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                            : 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
                        }`}
                      >
                        {isLocated ? (zh ? '已定位' : 'Located') : zh ? '待定位' : 'Unlocated'}
                      </span>
                    </div>
                    <div className="mt-3 grid grid-cols-2 gap-2 text-[11px]">
                      <div className="rounded-lg bg-slate-500/5 px-2.5 py-1.5">
                        <div style={{ color: 'var(--muted-text)' }}>{zh ? '设备数' : 'Devices'}</div>
                        <div className="mt-0.5 flex items-center gap-1 font-semibold" style={{ color: 'var(--heading-text)' }}>
                          <Server size={11} />
                          {rack.device_count ?? 0}
                        </div>
                      </div>
                      <div className="rounded-lg bg-slate-500/5 px-2.5 py-1.5">
                        <div style={{ color: 'var(--muted-text)' }}>{zh ? '功耗' : 'Power'}</div>
                        {(() => {
                          const power = getPowerSummary(rack, zh);
                          return (
                            <div className="mt-0.5 flex flex-wrap items-center gap-1 font-semibold" style={{ color: 'var(--heading-text)' }}>
                              <span>{power.primary}</span>
                              {power.secondary && <span className="text-[9.5px] font-normal" style={{ color: 'var(--muted-text)' }}>{power.secondary}</span>}
                            </div>
                          );
                        })()}
                      </div>
                    </div>
                    <div className="mt-3">
                      <div className="flex items-center justify-between text-[11px]">
                        <span style={{ color: 'var(--muted-text)' }}>
                          {rack.used_u} / {rack.total_u} ({zh ? `剩 ${rack.available_u}` : `${rack.available_u} free`})
                        </span>
                        <span className="font-mono font-semibold" style={{ color: 'var(--heading-text)' }}> {formatUtilPct(rack.u_utilization_pct, rack.total_u)} </span>
                      </div>
                      <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-slate-500/15">
                        <div
                          className="h-full rounded-full bg-cyan-500"
                          style={{ width: `${Math.max(0, Math.min(100, utilPct))}%` }}
                        />
                      </div>
                    </div>
                  </div>
                  <div className="mt-3 flex items-center gap-1.5 border-t pt-2.5" style={{ borderColor: 'var(--card-border)' }}>
                    <button
                      type="button"
                      onClick={() => openRackElevation(rack)}
                      className="flex flex-1 items-center justify-center gap-1 rounded-md bg-cyan-600 px-2 py-1.5 text-[11px] font-semibold text-white hover:bg-cyan-700"
                    >
                      <Columns3 size={12} />
                      {zh ? '2D 面板' : '2D Panel'}
                    </button>
                    <button
                      type="button"
                      onClick={() => openRackScene(rack)}
                      className="flex flex-1 items-center justify-center gap-1 rounded-md border px-2 py-1.5 text-[11px] font-semibold hover:border-indigo-500 hover:text-indigo-600"
                      style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                    >
                      <Box size={12} />
                      {zh ? '单柜 3D' : '3D Rack'}
                    </button>
                    <button
                      type="button"
                      onClick={() => openEditRackModal(rack)}
                      className="inline-flex items-center justify-center rounded-md border p-1.5 hover:border-cyan-500 hover:text-cyan-600"
                      style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
                      title={zh ? '编辑机柜' : 'Edit rack'}
                      aria-label={zh ? `编辑机柜 ${rack.name}` : `Edit rack ${rack.name}`}
                    >
                      <Pencil size={12} />
                    </button>
                    <button
                      type="button"
                      onClick={() => openDeleteRackModal(rack)}
                      className="inline-flex items-center justify-center rounded-md border p-1.5 hover:border-rose-500 hover:text-rose-600"
                      style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
                      title={zh ? '删除机柜' : 'Delete rack'}
                      aria-label={zh ? `删除机柜 ${rack.name}` : `Delete rack ${rack.name}`}
                    >
                      <Trash2 size={12} />
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
        <Pagination
          currentPage={page}
          totalItems={placementFilter === 'located' ? displayedRacks.length : total}
          itemsPerPage={pageSize}
          onPageChange={setPage}
          onItemsPerPageChange={(size) => {
            setPageSize(size);
            setPage(1);
          }}
          language={language}
          itemLabel={zh ? '台机柜' : 'racks'}
          pageUnitLabel={zh ? '台/页' : 'per page'}
        />
      </div>
      <QuickRoomCreateModal
        open={showQuickRoomModal}
        zh={zh}
        sites={sites}
        locations={locations}
        defaultSiteId={siteFilter}
        onClose={() => setShowQuickRoomModal(false)}
        onCreated={(res) => {
          reloadSummaries();
          if (res?.room?.id) {
            navigatePath( buildDcimRoomDetailPath(res.room.id, 'layout', res.site?.id ? { siteId: res.site.id } : undefined), onNavigateDcim,);
          }
        }}
      />
      {showParts && (
        <CrudModal open size="xl" language={language} onClose={() => setShowParts(false)} hideSubmit
          title={zh ? '3D 部件预览' : '3D parts preview'} cancelLabel={zh ? '关闭' : 'Close'}
          description={zh ? '通用模型草稿，实物尺寸待核验。预览不会修改机柜装配。' : 'Draft models with unverified dimensions. Preview does not change rack assignments.'}>
          <React.Suspense fallback={zh ? '加载部件库…' : 'Loading parts…'}>
            <FruPreview zh={zh} />
          </React.Suspense>
        </CrudModal>
      )}
      <RackFormModal
        open={showRackFormModal}
        zh={zh}
        editingRack={editingRack}
        sites={sites}
        locations={locations}
        rackTypes={rackTypes}
        defaultSiteId={siteFilter}
        defaultRoomId={roomFilter}
        onClose={() => setShowRackFormModal(false)}
        onSaved={(message) => {
          setIoNotice({ tone: 'ok', text: message });
          reloadSummaries();
        }}
      />
      {deletingRack && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4"
          role="dialog"
          aria-modal="true"
          aria-label={zh ? '确认删除机柜' : 'Confirm Delete Rack'}
          onClick={() => { if (!deleteSaving) { setDeletingRack(null); setDeleteError(''); } }}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="max-h-[92dvh] w-full max-w-md space-y-3 overflow-y-auto rounded-2xl border p-5 pb-[calc(1.25rem+env(safe-area-inset-bottom,0px))] shadow-2xl"
            style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
          >
            <h3 className="text-base font-bold" style={{ color: 'var(--heading-text)' }}>
              {zh ? '确认删除机柜' : 'Confirm Delete Rack'}
            </h3>
            <p className="text-xs leading-5" style={{ color: 'var(--body-text)' }}>
              {zh
                ? `即将删除机柜「${deletingRack.name}」。若柜内仍挂载设备，后端将拒绝删除并保留现有资产。此操作不可撤销。`
                : `You are about to delete rack "${deletingRack.name}". Deletion is blocked if devices remain installed. This cannot be undone.`}
            </p>
            {(deletingRack.device_count || 0) > 0 && (
              <div className="flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-300">
                <AlertTriangle size={14} className="mt-0.5 shrink-0" />
                <span>
                  {zh
                    ? `检测到该机柜当前仍有 ${deletingRack.device_count} 台已上架设备，请先下架设备后再删除。`
                    : `${deletingRack.device_count} installed device(s) detected. Remove them before deleting this rack.`}
                </span>
              </div>
            )}
            {deleteError && (
              <div role="alert" className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-600 dark:text-rose-300">
                {deleteError}
              </div>
            )}
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                disabled={deleteSaving}
                onClick={() => { setDeletingRack(null); setDeleteError(''); }}
                className="rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-slate-500/10"
                style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
              >
                {zh ? '取消' : 'Cancel'}
              </button>
              <button
                type="button"
                disabled={deleteSaving}
                onClick={() => void confirmDeleteRack()}
                className="rounded-lg bg-rose-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
              >
                {deleteSaving ? (zh ? '删除中…' : 'Deleting…') : (zh ? '确认删除' : 'Delete')}
              </button>
            </div>
          </div>
        </div>
      )}
      {importPending && (
        <React.Suspense fallback={null}>
          <RackImportPreviewDialog
            isOpen
            rows={importPending.rows}
            language={zh ? 'zh' : 'en'}
            saving={importStage === 'importing'}
            error={importError}
            returnFocusRef={importButtonRef}
            onClose={() => { if (importStage !== 'importing') { setImportPending(null); setImportError(''); } }}
            onConfirm={() => void confirmRackImport()}
          />
        </React.Suspense>
      )}
    </div>
  );
};

export default DcimRackDirectoryPage;

