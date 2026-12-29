import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle, Building2, Cable, ChevronDown, ChevronRight, Layers, LayoutGrid, MapPin,
  MoreVertical, PanelLeftClose, PanelLeftOpen, Pencil, Plus, RefreshCw, Search, Trash2, X,
} from 'lucide-react';
import { ODF_STYLES, OdfFrameSummary, OdfSiteOption, OdfTraySummary, buildOdfResourceTree, getDisplaySiteName, isMultimodeFiber, sortOdfTraysForRackView } from './odfUtils';
import { MobileBottomSheet } from '../../components/ui/MobileBottomSheet';
import { useIsMobile } from '../../hooks/useIsMobile';

export type OdfWorkspaceView = 'frame-overview' | 'tray-matrix' | 'ledger' | 'trace';

export interface OdfResourceTreeProps {
  sites: OdfSiteOption[];
  frames: OdfFrameSummary[];
  selectedFrameId: string;
  selectedFrameDetail: OdfFrameSummary | null;
  activeView: OdfWorkspaceView;
  selectedTrayNo: number | null;
  siteFilter: string;
  onSiteFilterChange: (siteId: string) => void;
  searchQuery: string;
  onSearchQueryChange: (q: string) => void;
  collapsed: boolean;
  onToggleCollapse: () => void;
  loading?: boolean;
  detailLoading?: boolean;
  onSelectFrame: (frameId: string) => void;
  onSelectOverview: () => void;
  onSelectTray: (trayNo: number) => void;
  onEditTray?: (tray: OdfTraySummary) => void;
  onEditFrame?: (frame: OdfFrameSummary) => void;
  onDeleteFrame?: (frame: OdfFrameSummary) => void;
  onCreateFrame?: () => void;
  hideFrameFooter?: boolean;
  zh: boolean;
}

export const OdfResourceTree: React.FC<OdfResourceTreeProps> = ({
  sites, frames, selectedFrameId, selectedFrameDetail, activeView, selectedTrayNo,
  siteFilter, onSiteFilterChange, searchQuery, onSearchQueryChange, collapsed, onToggleCollapse,
  loading = false, detailLoading = false, onSelectFrame, onSelectOverview, onSelectTray,
  onEditTray, onEditFrame, onDeleteFrame, onCreateFrame, hideFrameFooter = false, zh,
}) => {
  const isMobile = useIsMobile();
  const [siteExpandedOverrides, setSiteExpandedOverrides] = useState<Record<string, boolean>>({});
  const [roomExpandedOverrides, setRoomExpandedOverrides] = useState<Record<string, boolean>>({});
  const [traysExpanded, setTraysExpanded] = useState(false);
  const [openMenuFrameId, setOpenMenuFrameId] = useState<string | null>(null);
  const trayItemRefs = useRef<Map<number, HTMLButtonElement | null>>(new Map());
  const treeNodes = useMemo( () => buildOdfResourceTree(sites, frames, searchQuery, siteFilter), [sites, frames, searchQuery, siteFilter], );
  const totalRoomsCount = useMemo(() => treeNodes.reduce((sum, s) => sum + s.rooms.length, 0), [treeNodes]);
  const defaultExpandAll = searchQuery.trim().length > 0 || (frames.length <= 6 && totalRoomsCount <= 2);
  const selectedSiteId = useMemo(
    () => treeNodes.find(s => s.rooms.some(r => r.frames.some(f => f.id === selectedFrameId)))?.siteId || treeNodes[0]?.siteId || '',
    [treeNodes, selectedFrameId],
  );
  const selectedRoomKey = useMemo(
    () => treeNodes.flatMap(s => s.rooms).find(r => r.frames.some(f => f.id === selectedFrameId))?.roomKey || treeNodes[0]?.rooms[0]?.roomKey || '',
    [treeNodes, selectedFrameId],
  );
  const isSiteCollapsed = (siteId: string) => (
    siteId in siteExpandedOverrides ? !siteExpandedOverrides[siteId] : (!defaultExpandAll && siteId !== selectedSiteId)
  );
  const isRoomCollapsed = (roomKey: string) => (
    roomKey in roomExpandedOverrides ? !roomExpandedOverrides[roomKey] : (!defaultExpandAll && roomKey !== selectedRoomKey)
  );
  const activeFrameSummary = useMemo(
    () => (selectedFrameDetail?.id === selectedFrameId ? selectedFrameDetail : frames.find(f => f.id === selectedFrameId)) || null,
    [selectedFrameDetail, selectedFrameId, frames],
  );
  const sortedTrays = useMemo(
    () => (selectedFrameDetail?.id === selectedFrameId ? sortOdfTraysForRackView(selectedFrameDetail.trays) : []),
    [selectedFrameDetail, selectedFrameId],
  );
  useEffect(() => {
    if (!openMenuFrameId) return;
    const close = () => setOpenMenuFrameId(null);
    const onKeyDown = (e: KeyboardEvent) => { if (e.key === 'Escape') close(); };
    document.addEventListener('click', close);
    document.addEventListener('keydown', onKeyDown);
    return () => { document.removeEventListener('click', close); document.removeEventListener('keydown', onKeyDown); };
  }, [openMenuFrameId]);
  useEffect(() => {
    if (collapsed || !traysExpanded || activeView !== 'tray-matrix' || selectedTrayNo == null) return;
    const el = trayItemRefs.current.get(selectedTrayNo);
    if (el && typeof el.scrollIntoView === 'function') el.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }, [collapsed, traysExpanded, activeView, selectedTrayNo, selectedFrameId]);
  if (collapsed) {
    return (
      <aside
        aria-label={zh ? 'ODF 资源树（已收起）' : 'ODF Resource Tree (Collapsed)'}
        className="flex h-full w-11 shrink-0 flex-col items-center gap-3 overflow-hidden rounded-xl border py-2.5 md:w-10"
        style={ODF_STYLES.card}
      >
        <button
          type="button"
          onClick={onToggleCollapse}
          className="flex min-h-[44px] min-w-[44px] items-center justify-center rounded-lg border transition-colors hover:bg-slate-500/10 md:min-h-0 md:min-w-0 md:p-1.5"
          style={ODF_STYLES.borderedBody}
          title={zh ? '展开资源树' : 'Expand resource tree'}
          aria-label={zh ? '展开资源树' : 'Expand resource tree'}
        >
          <PanelLeftOpen size={15} />
        </button>
        <span
          className="rounded-md bg-cyan-500/12 px-1.5 py-0.5 font-mono text-[11px] font-bold text-cyan-600 dark:text-cyan-400"
          title={zh ? `${frames.length} 台 ODF` : `${frames.length} ODF frames`}
        >
          {frames.length}
        </span>
        <div className="mt-1 select-none text-[10px] font-medium tracking-widest [writing-mode:vertical-rl]" style={ODF_STYLES.muted}> {zh ? '资源导航' : 'TREE'} </div>
      </aside>
    );
  }
  const treeHeaderControls = (
      <div className="shrink-0 space-y-2 border-b p-2.5" style={ODF_STYLES.border}>
        <div className="flex items-center justify-between gap-1">
          <div className="flex min-w-0 items-center gap-1.5">
            <Cable size={13} className="shrink-0 text-cyan-600 dark:text-cyan-400" />
            <span className="truncate text-xs font-bold" style={ODF_STYLES.heading}>{zh ? '资源导航' : 'ODF Tree'}</span>
            <span className="rounded bg-slate-500/10 px-1.5 py-0.5 font-mono text-[10px] font-semibold" style={ODF_STYLES.muted}> {frames.length} </span>
          </div>
          {!isMobile && (
          <button
            type="button"
            onClick={onToggleCollapse}
            className="rounded p-1 transition-colors hover:bg-slate-500/15"
            style={ODF_STYLES.muted}
            title={zh ? '收起资源树' : 'Collapse resource tree'}
            aria-label={zh ? '收起资源树' : 'Collapse resource tree'}
          >
            <PanelLeftClose size={14} />
          </button>
          )}
        </div>
        <select
          aria-label={zh ? '按站点筛选' : 'Filter by site'}
          value={siteFilter}
          onChange={e => onSiteFilterChange(e.target.value)}
          className="w-full rounded-lg border px-2 py-1.5 text-xs outline-none focus:border-cyan-500"
          style={ODF_STYLES.input}
        >
          <option value="">{zh ? '全部站点' : 'All Sites'}</option>
          {sites.map(site => ( <option key={site.id} value={site.id}>{getDisplaySiteName(site) || site.id}</option> ))}
        </select>
        <div className="flex items-center gap-1.5 rounded-lg border px-2 py-1" style={ODF_STYLES.inputShell}>
          <Search size={12} className="shrink-0 text-slate-400" />
          <input
            value={searchQuery}
            onChange={e => onSearchQueryChange(e.target.value)}
            placeholder={zh ? '搜索 ODF / 机房 / 型号…' : 'Search ODF / room…'}
            aria-label={zh ? '搜索 ODF' : 'Search ODF frames'}
            className="min-w-0 flex-1 bg-transparent text-xs outline-none"
            style={ODF_STYLES.body}
          />
          {searchQuery && (
            <button
              type="button"
              onClick={() => onSearchQueryChange('')}
              className="rounded p-0.5 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
              aria-label={zh ? '清空搜索' : 'Clear search'}
            >
              <X size={11} />
            </button>
          )}
        </div>
      </div>
  );
  const treeScrollBody = (
      <>
      <div className="min-h-0 flex-1 overflow-y-auto p-2">
        {loading ? (
          <div className="flex items-center justify-center gap-1.5 py-10 text-xs" style={ODF_STYLES.muted}>
            <RefreshCw size={13} className="animate-spin text-cyan-500" />
            <span>{zh ? '加载中…' : 'Loading…'}</span>
          </div>
        ) : treeNodes.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-2 px-2 py-8 text-center">
            <Cable size={24} className="text-slate-400" />
            <div className="text-xs font-medium" style={ODF_STYLES.heading}>
              {frames.length === 0 ? (zh ? '暂无 ODF 配线架' : 'No ODF frames yet') : (zh ? '无匹配 ODF' : 'No matching ODF')}
            </div>
            {frames.length === 0 && onCreateFrame && (
              <button
                type="button"
                onClick={onCreateFrame}
                className="mt-1 inline-flex items-center gap-1 rounded-lg bg-cyan-600 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-cyan-700"
              >
                <Plus size={12} />{zh ? '新建 ODF' : 'Create ODF'}
              </button>
            )}
          </div>
        ) : (
          <div className="space-y-1.5">
            {treeNodes.map(siteNode => {
              const siteCollapsed = isSiteCollapsed(siteNode.siteId);
              const siteDisplay = siteNode.siteName || (zh ? '未分配站点' : 'Unassigned Site');
              return (
                <div key={siteNode.siteId} className="space-y-0.5">
                  <button
                    type="button"
                    onClick={() => setSiteExpandedOverrides(p => ({ ...p, [siteNode.siteId]: siteCollapsed }))}
                    className="flex w-full items-center gap-1.5 rounded-lg px-1.5 py-1 text-left transition-colors hover:bg-slate-500/10"
                    aria-expanded={!siteCollapsed}
                  >
                    {siteCollapsed ? <ChevronRight size={12} className="shrink-0 text-slate-400" /> : <ChevronDown size={12} className="shrink-0 text-slate-400" />}
                    <MapPin size={12} className="shrink-0 text-cyan-600 dark:text-cyan-400" />
                    <span className="min-w-0 flex-1 truncate text-[11px] font-bold" style={ODF_STYLES.heading} title={siteDisplay}> {siteDisplay} </span>
                    <span className="shrink-0 font-mono text-[10px]" style={ODF_STYLES.muted}>{siteNode.frameCount}</span>
                  </button>
                  {!siteCollapsed && (
                    <div className="ml-2.5 space-y-1 border-l pl-1.5" style={ODF_STYLES.border}>
                      {siteNode.rooms.map(roomNode => {
                        const roomCollapsed = isRoomCollapsed(roomNode.roomKey);
                        const roomDisplay = roomNode.roomName || (zh ? '未分配机房' : 'Unassigned Room');
                        return (
                          <div key={roomNode.roomKey} className="space-y-0.5">
                            <button
                              type="button"
                              onClick={() => setRoomExpandedOverrides(p => ({ ...p, [roomNode.roomKey]: roomCollapsed }))}
                              className="flex w-full items-center gap-1 rounded-md px-1.5 py-0.5 text-left transition-colors hover:bg-slate-500/10"
                              aria-expanded={!roomCollapsed}
                            >
                              {roomCollapsed ? <ChevronRight size={11} className="shrink-0 text-slate-400" /> : <ChevronDown size={11} className="shrink-0 text-slate-400" />}
                              <Building2 size={11} className="shrink-0 text-slate-400" />
                              <span className="min-w-0 flex-1 truncate text-[11px] font-medium" style={ODF_STYLES.muted} title={roomDisplay}> {roomDisplay} </span>
                            </button>
                            {!roomCollapsed && (
                              <div className="ml-2 space-y-1">
                                {roomNode.frames.map(frame => {
                                  const isSelected = frame.id === selectedFrameId;
                                  const menuOpen = openMenuFrameId === frame.id;
                                  return (
                                    <div key={frame.id} className="space-y-1">
                                      <div
                                        onClick={() => onSelectFrame(frame.id)}
                                        role="button"
                                        tabIndex={0}
                                        onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelectFrame(frame.id); } }}
                                        aria-current={isSelected ? 'true' : undefined}
                                        className={`group relative flex cursor-pointer items-center justify-between gap-1 rounded-lg border px-2 py-1.5 transition-all ${
                                          isSelected ? 'border-cyan-500/70 bg-cyan-500/10 shadow-xs' : 'border-transparent hover:border-slate-400/30 hover:bg-slate-500/5'
                                        }`}
                                      >
                                        <div className="min-w-0 flex-1">
                                          <div className="flex items-center gap-1.5">
                                            <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${isSelected ? 'bg-cyan-500' : 'bg-slate-400/70'}`} />
                                            <span className="truncate text-xs font-semibold" style={ODF_STYLES.heading} title={frame.name}>{frame.name}</span>
                                          </div>
                                          <div className="mt-0.5 flex items-center gap-1.5 pl-3 font-mono text-[10px]">
                                            <span className="text-blue-600 dark:text-blue-400">{frame.occupied_cores}/{frame.total_cores}</span>
                                            {frame.fault_cores > 0 && (
                                              <span className="inline-flex items-center gap-0.5 rounded bg-rose-500/15 px-1 text-[9px] font-semibold text-rose-600 dark:text-rose-300">
                                                <AlertTriangle size={8} />{frame.fault_cores}
                                              </span>
                                            )}
                                          </div>
                                        </div>
                                        {(onEditFrame || onDeleteFrame) && (
                                          <div className="relative shrink-0">
                                            <button
                                              type="button"
                                              onClick={e => { e.stopPropagation(); setOpenMenuFrameId(prev => (prev === frame.id ? null : frame.id)); }}
                                              className="rounded p-1 opacity-60 transition-opacity hover:bg-slate-500/15 hover:opacity-100 group-hover:opacity-100"
                                              style={ODF_STYLES.muted}
                                              aria-label={zh ? `更多操作 ${frame.name}` : `More actions for ${frame.name}`}
                                              aria-haspopup="menu"
                                              aria-expanded={menuOpen}
                                            >
                                              <MoreVertical size={12} />
                                            </button>
                                            {menuOpen && (
                                              <div
                                                role="menu"
                                                onClick={e => e.stopPropagation()}
                                                className="absolute right-0 top-6 z-30 w-28 rounded-lg border py-1 text-xs shadow-lg"
                                                style={ODF_STYLES.card}
                                              >
                                                {onEditFrame && (
                                                  <button
                                                    type="button"
                                                    role="menuitem"
                                                    onClick={() => { setOpenMenuFrameId(null); onEditFrame(frame); }}
                                                    className="flex w-full items-center gap-1.5 px-2.5 py-1.5 text-left hover:bg-slate-500/10"
                                                    style={ODF_STYLES.body}
                                                  >
                                                    <Pencil size={11} />{zh ? '编辑配线架' : 'Edit Frame'}
                                                  </button>
                                                )}
                                                {onDeleteFrame && (
                                                  <button
                                                    type="button"
                                                    role="menuitem"
                                                    onClick={() => { setOpenMenuFrameId(null); onDeleteFrame(frame); }}
                                                    className="flex w-full items-center gap-1.5 px-2.5 py-1.5 text-left text-rose-600 hover:bg-rose-500/10 dark:text-rose-400"
                                                  >
                                                    <Trash2 size={11} />{zh ? '删除配线架' : 'Delete Frame'}
                                                  </button>
                                                )}
                                              </div>
                                            )}
                                          </div>
                                        )}
                                      </div>
                                      {isSelected && (
                                        <div className="ml-2.5 space-y-1 border-l pl-2 pt-0.5" style={ODF_STYLES.border}>
                                          <button
                                            type="button"
                                            onClick={onSelectOverview}
                                            className={`flex w-full items-center gap-1.5 rounded-md px-2 py-1 text-left text-[11px] font-medium transition-colors ${
                                              activeView === 'frame-overview' ? 'bg-cyan-600 text-white shadow-xs' : 'hover:bg-slate-500/10'
                                            }`}
                                            style={activeView !== 'frame-overview' ? ODF_STYLES.body : undefined}
                                          >
                                            <LayoutGrid size={11} className="shrink-0" />
                                            <span className="truncate">{zh ? '整架总览' : 'Frame Overview'}</span>
                                          </button>
                                          <div>
                                            <button
                                              type="button"
                                              onClick={() => setTraysExpanded(v => !v)}
                                              className="flex w-full items-center justify-between gap-1 rounded-md px-1.5 py-1 text-[10px] font-semibold transition-colors hover:bg-slate-500/10"
                                              style={ODF_STYLES.muted}
                                              aria-expanded={traysExpanded}
                                            >
                                              <span className="flex items-center gap-1">
                                                {traysExpanded ? <ChevronDown size={11} /> : <ChevronRight size={11} />}
                                                <Layers size={10} />{zh ? '熔配盘列表' : 'Splice Trays'}
                                              </span>
                                              <span className="font-mono">{detailLoading ? '…' : sortedTrays.length}</span>
                                            </button>
                                            {traysExpanded && (
                                              <div className="mt-0.5 max-h-64 space-y-0.5 overflow-y-auto pr-0.5">
                                                {detailLoading && sortedTrays.length === 0 ? (
                                                  <div className="px-2 py-1.5 text-[10px]" style={ODF_STYLES.muted}>{zh ? '加载盘位…' : 'Loading trays…'}</div>
                                                ) : sortedTrays.length === 0 ? (
                                                  <div className="px-2 py-1.5 text-[10px]" style={ODF_STYLES.muted}>{zh ? '暂无熔配盘' : 'No trays'}</div>
                                                ) : (
                                                  sortedTrays.map(tray => {
                                                    const isTrayActive = activeView === 'tray-matrix' && selectedTrayNo === tray.tray_no;
                                                    return (
                                                      <div key={tray.id} className="group/tray flex items-center gap-0.5">
                                                        <button
                                                          ref={el => { trayItemRefs.current.set(tray.tray_no, el); }}
                                                          type="button"
                                                          data-tree-tray-no={tray.tray_no}
                                                          onClick={() => onSelectTray(tray.tray_no)}
                                                          className={`flex min-w-0 flex-1 items-center justify-between gap-1 rounded-md px-2 py-1 text-left transition-colors ${
                                                            isTrayActive ? 'bg-cyan-500/15 text-cyan-700 ring-1 ring-cyan-500/40 dark:text-cyan-300' : 'hover:bg-slate-500/10'
                                                          }`}
                                                          title={`${tray.tray_code}${tray.label ? ` · ${tray.label}` : ''} (${tray.occupied_count}/${tray.port_count})`}
                                                        >
                                                          <span className="flex min-w-0 items-center gap-1">
                                                            <span className="font-mono text-[11px] font-bold" style={isTrayActive ? undefined : ODF_STYLES.heading}>
                                                              {tray.tray_code}
                                                            </span>
                                                            <span className={`rounded px-1 py-px text-[9px] font-semibold ${
                                                              isMultimodeFiber(tray.fiber_mode) ? 'bg-teal-500/15 text-teal-700 dark:text-teal-300' : 'bg-blue-500/12 text-blue-700 dark:text-blue-300'
                                                            }`}>
                                                              {tray.fiber_mode}
                                                            </span>
                                                          </span>
                                                          <span className="flex shrink-0 items-center gap-1 font-mono text-[10px]">
                                                            <span style={ODF_STYLES.muted}>{tray.occupied_count}/{tray.port_count}</span>
                                                            {tray.fault_count > 0 && (
                                                              <span
                                                                className="inline-flex items-center gap-0.5 rounded bg-rose-500/15 px-1 text-[9px] font-semibold text-rose-600 dark:text-rose-300"
                                                                title={zh ? `${tray.fault_count} 个故障端子` : `${tray.fault_count} fault port(s)`}
                                                              >
                                                                <AlertTriangle size={8} />{tray.fault_count}
                                                              </span>
                                                            )}
                                                          </span>
                                                        </button>
                                                        {onEditTray && (
                                                          <button
                                                            type="button"
                                                            onClick={e => { e.stopPropagation(); onEditTray(tray); }}
                                                            className="shrink-0 rounded p-1 opacity-0 transition-opacity hover:bg-slate-500/15 group-hover/tray:opacity-80 focus:opacity-100"
                                                            style={ODF_STYLES.muted}
                                                            title={zh ? `编辑 ${tray.tray_code}` : `Edit ${tray.tray_code}`}
                                                            aria-label={zh ? `编辑 ${tray.tray_code}` : `Edit ${tray.tray_code}`}
                                                          >
                                                            <Pencil size={10} />
                                                          </button>
                                                        )}
                                                      </div>
                                                    );
                                                  })
                                                )}
                                              </div>
                                            )}
                                          </div>
                                        </div>
                                      )}
                                    </div>
                                  );
                                })}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
      {activeFrameSummary && !hideFrameFooter && (
        <div className="shrink-0 border-t px-2.5 py-2 text-[10px]" style={ODF_STYLES.hoverMuted}>
          <div className="truncate font-mono font-medium" title={activeFrameSummary.model || activeFrameSummary.name}>
            {[
              activeFrameSummary.model || activeFrameSummary.vendor || activeFrameSummary.name,
              `${activeFrameSummary.trays?.length || activeFrameSummary.tray_count || 0} ${zh ? '盘' : 'T'}`,
              `${activeFrameSummary.total_cores || 0} ${zh ? '芯' : 'F'}`,
            ].filter(Boolean).join(' · ')}
          </div>
        </div>
      )}
    </>
  );
  if (isMobile) {
    return (
      <MobileBottomSheet
        open={!collapsed}
        onClose={onToggleCollapse}
        title={zh ? `ODF 资源导航 (${frames.length})` : `ODF Tree (${frames.length})`}
        closeLabel={zh ? '收起资源树' : 'Collapse resource tree'}
      >
        <div className="flex flex-col gap-2" aria-label={zh ? 'ODF 资源导航树' : 'ODF Resource Tree'}>
          {treeHeaderControls}
          {treeScrollBody}
        </div>
      </MobileBottomSheet>
    );
  }
  return (
    <aside aria-label={zh ? 'ODF 资源导航树' : 'ODF Resource Tree'} className="flex h-full w-56 shrink-0 flex-col overflow-hidden rounded-xl border xl:w-60" style={ODF_STYLES.card} >
      {treeHeaderControls}
      {treeScrollBody}
    </aside>
  );
};

