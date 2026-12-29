import React, { useEffect, useRef, useState } from 'react';
import { Box, Building2, ChevronDown, Columns3, Layers, LayoutGrid, Map as MapIcon, PanelLeftOpen, Plus, RefreshCw, Search, X } from 'lucide-react';
import { buildDcimRackDetailPath, buildDcimRacksPath, buildDcimRoomDetailPath } from '../../../domain/dcimRoutes';
import { formatStackMemberBadge } from '../adapters/rackViewModel';
import type { RackPlacementSearchHit, RackSummary } from '../types';
import type { SpatialLocationItem } from './RackInfraTreePanel';

export interface RackWorkspaceHeaderProps {
  zh: boolean;
  dcimSection?: string;
  viewMode: 'room-overview' | 'building' | 'room-layout' | '2d' | '3d' | 'overview';
  rackReturnViewMode: 'room-overview' | 'overview' | 'room-layout';
  treeCollapsed: boolean;
  selectedSiteId: string;
  selectedLocationId: string;
  unassignedOnlySiteId: string;
  selectedRackId: string;
  selectedRack?: RackSummary;
  initialRoomId?: string;
  siteLabel: string;
  selectedLocationChain: SpatialLocationItem[];
  locationById: Map<string, SpatialLocationItem>;
  placementSearchBoxRef: React.RefObject<HTMLDivElement | null>;
  placementSearchQuery: string;
  placementSearchOpen: boolean;
  placementSearchLoading: boolean;
  placementSearchResults: RackPlacementSearchHit[];
  onExpandTree: () => void;
  onSelectAll: () => void;
  onSelectSite: (siteId: string) => void;
  onSelectUnassigned: (siteId: string) => void;
  onSelectLocation: (loc: SpatialLocationItem) => void;
  onPlacementSearchQueryChange: (q: string) => void;
  onPlacementSearchOpenChange: (open: boolean) => void;
  onClearPlacementSearch: () => void;
  onJumpToPlacement: (rackId: string, placementId?: string | null) => void;
  onSetViewMode: (mode: 'room-overview' | 'building' | 'room-layout' | '2d' | '3d' | 'overview') => void;
  onResetRackPage: () => void;
  onSyncDcimRoomUrl: (mode: 'room-overview' | 'building' | 'room-layout' | 'overview', locationId?: string) => void;
  onNavigateDcim?: (path: string) => void;
  onOpenQuickRoomModal: () => void;
  onOpenNewRoomModal: () => void;
  onOpenNewRack: () => void;
}

export const RackWorkspaceHeader: React.FC<RackWorkspaceHeaderProps> = React.memo(({
  zh, dcimSection, viewMode, rackReturnViewMode, treeCollapsed,
  selectedSiteId, selectedLocationId, unassignedOnlySiteId, selectedRackId, selectedRack, initialRoomId,
  siteLabel, selectedLocationChain, locationById,
  placementSearchBoxRef, placementSearchQuery, placementSearchOpen, placementSearchLoading, placementSearchResults,
  onExpandTree, onSelectAll, onSelectSite, onSelectUnassigned, onSelectLocation,
  onPlacementSearchQueryChange, onPlacementSearchOpenChange, onClearPlacementSearch, onJumpToPlacement,
  onSetViewMode, onResetRackPage, onSyncDcimRoomUrl, onNavigateDcim,
  onOpenQuickRoomModal, onOpenNewRoomModal, onOpenNewRack,
}) => {
  const isRackView = viewMode === '2d' || viewMode === '3d';
  const effSiteId = selectedSiteId || selectedRack?.site_id || '';
  const [roomMenuOpen, setRoomMenuOpen] = useState(false);
  const roomMenuRef = useRef<HTMLDivElement>(null);
  const linkedRoomId = selectedRack?.location_id || initialRoomId || '';
  useEffect(() => {
    if (!roomMenuOpen) return;
    const handlePointerDown = (e: MouseEvent) => {
      if (roomMenuRef.current && !roomMenuRef.current.contains(e.target as Node)) {
        setRoomMenuOpen(false);
      }
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setRoomMenuOpen(false);
    };
    document.addEventListener('mousedown', handlePointerDown);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handlePointerDown);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [roomMenuOpen]);
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-b px-3 py-1.5" style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' }}>
      <div className={`flex min-w-0 items-center gap-1 text-xs ${isRackView ? 'flex-nowrap overflow-hidden' : 'flex-wrap'}`}>
        {treeCollapsed && (
          <button type="button" onClick={onExpandTree} title={zh ? '展开物理资源树' : 'Expand tree'} className="mr-1 inline-flex min-h-[44px] shrink-0 whitespace-nowrap items-center gap-1 rounded-md border px-2.5 py-1 text-[11px] font-medium hover:border-cyan-500/50 hover:text-cyan-600 md:min-h-0 md:px-2" style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)', color: 'var(--body-text)' }}>
            <PanelLeftOpen size={12} /> {zh ? '目录树' : 'Tree'}
          </button>
        )}
        <button type="button" onClick={onSelectAll} className="shrink-0 whitespace-nowrap rounded px-1.5 py-0.5 font-semibold hover:bg-slate-500/10" style={{ color: 'var(--heading-text)' }}>
          {zh ? '全部资源' : 'All'}
        </button>
        {effSiteId && (
          <>
            <span className="shrink-0" style={{ color: 'var(--muted-text)' }}>/</span>
            <button type="button" onClick={() => onSelectSite(effSiteId)} title={siteLabel} className={`rounded px-1.5 py-0.5 font-medium hover:bg-slate-500/10 whitespace-nowrap ${isRackView ? 'min-w-0 max-w-[110px] truncate' : 'shrink-0'}`} style={{ color: 'var(--body-text)' }}>
              {siteLabel}
            </button>
          </>
        )}
        {(unassignedOnlySiteId || (isRackView && selectedRack && !selectedRack.location_id)) && (
          <>
            <span className="shrink-0" style={{ color: 'var(--muted-text)' }}>/</span>
            <button type="button" onClick={() => onSelectUnassigned(unassignedOnlySiteId || selectedRack?.site_id || selectedSiteId)} className="shrink-0 whitespace-nowrap rounded px-1.5 py-0.5 font-medium text-amber-700 hover:bg-amber-500/10 dark:text-amber-300">
              {zh ? '未归属机柜' : 'Unassigned'}
            </button>
          </>
        )}
        {selectedLocationChain.map((loc) => (
          <React.Fragment key={loc.id}>
            <span className="shrink-0" style={{ color: 'var(--muted-text)' }}>/</span>
            <button type="button" onClick={() => onSelectLocation(loc)} title={loc.name} className={`rounded px-1.5 py-0.5 font-medium hover:bg-slate-500/10 whitespace-nowrap ${isRackView ? 'min-w-0 max-w-[100px] truncate' : 'shrink-0'}`} style={{ color: 'var(--body-text)' }}>
              {loc.name}
            </button>
          </React.Fragment>
        ))}
        {isRackView && selectedRack && (
          <>
            <span className="shrink-0" style={{ color: 'var(--muted-text)' }}>/</span>
            <span title={selectedRack.name} className="shrink-0 max-w-[180px] truncate rounded bg-cyan-500/15 px-1.5 py-0.5 font-bold text-cyan-700 dark:text-cyan-300">{selectedRack.name}</span>
          </>
        )}
      </div>
      <div className="flex max-w-full flex-wrap items-center gap-1.5">
        <div ref={placementSearchBoxRef} className="relative min-w-0">
          <div className="flex items-center gap-1.5 rounded-lg border px-2 py-1 text-[11px]" style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}>
            <Search size={12} className="shrink-0" style={{ color: 'var(--muted-text)' }} />
            <input
              type="text"
              aria-label={zh ? '全局搜索已上架设备或堆叠成员' : 'Search rack placements and stack members'}
              value={placementSearchQuery}
              onFocus={() => onPlacementSearchOpenChange(true)}
              onChange={e => { onPlacementSearchQueryChange(e.target.value); onPlacementSearchOpenChange(true); }}
              placeholder={isRackView ? (zh ? '搜设备 / IP / SN…' : 'Search device / IP…') : (zh ? '全局搜 IP / 主机 / SN / 成员…' : 'Search IP / host / SN / member…')}
              className={`min-w-0 bg-transparent text-[11px] outline-none ${isRackView ? 'w-28 sm:w-36 xl:w-44' : 'w-40 sm:w-52'}`}
              style={{ color: 'var(--body-text)' }}
            />
            {placementSearchQuery && (
              <button type="button" onClick={onClearPlacementSearch} aria-label={zh ? '清空全局搜索' : 'Clear global search'} className="rounded p-0.5 hover:bg-slate-500/15">
                <X size={11} style={{ color: 'var(--muted-text)' }} />
              </button>
            )}
          </div>
          {placementSearchOpen && placementSearchQuery.trim().length > 0 && (
            <div role="listbox" aria-label={zh ? '机柜上架位置搜索结果' : 'Rack placement search results'} className="absolute right-0 top-full z-50 mt-1 max-h-72 w-80 overflow-y-auto rounded-xl border shadow-2xl" style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}>
              {placementSearchLoading ? (
                <div className="flex items-center justify-center gap-1.5 p-3 text-[11px]" style={{ color: 'var(--muted-text)' }}><RefreshCw size={11} className="animate-spin" />{zh ? '正在跨机柜检索…' : 'Searching…'}</div>
              ) : placementSearchResults.length === 0 ? (
                <div className="p-3 text-center text-[11px]" style={{ color: 'var(--muted-text)' }}>{zh ? '未找到匹配的已上架设备或堆叠成员' : 'No matching mounted devices'}</div>
              ) : (
                <div className="divide-y" style={{ borderColor: 'var(--card-border)' }}>
                  {placementSearchResults.map(hit => {
                    const hitBadge = formatStackMemberBadge(hit.stack_member_number, hit.stack_member_role);
                    const hitSn = hit.stack_member_sn || hit.serial_number;
                    const hitPlacementId = hit.placement_id || hit.id;
                    return (
                      <button key={hitPlacementId} type="button" onClick={() => { onPlacementSearchOpenChange(false); onJumpToPlacement(hit.rack_id, hitPlacementId); }} className="flex w-full flex-col gap-0.5 px-3 py-2 text-left transition-colors hover:bg-cyan-500/10">
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex min-w-0 items-center gap-1.5">
                            <span className="truncate text-[11px] font-semibold" style={{ color: 'var(--heading-text)' }}>{hit.name}</span>
                            {hitBadge && <span className="shrink-0 rounded bg-indigo-500/15 px-1 font-mono text-[9px] font-bold text-indigo-600 dark:text-indigo-300">{hitBadge}</span>}
                          </div>
                          <span className="shrink-0 rounded bg-cyan-500/15 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-cyan-700 dark:text-cyan-300">
                            {hit.rack_name}{hit.start_u != null ? ` · U${hit.start_u}` : ''}
                          </span>
                        </div>
                        <div className="flex items-center justify-between gap-2 font-mono text-[9.5px]" style={{ color: 'var(--muted-text)' }}>
                          <span className="truncate">{hit.network_ip ? `IP: ${hit.network_ip}` : (hit.network_hostname || '—')}</span>
                          <span className="truncate">{hitSn ? `SN: ${hitSn}` : ''}</span>
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </div>
        {isRackView ? (
          <>
            <div className="flex shrink-0 items-center rounded-lg p-0.5" style={{ background: 'var(--card-bg)', border: '1px solid var(--card-border)' }}>
              {([
                { id: '2d', label: zh ? '2D 编排' : '2D', title: zh ? 'U位编排 (2D)' : 'Rack 2D', icon: Columns3 },
                { id: '3d', label: zh ? '3D 视图' : '3D', title: zh ? '单机柜 3D' : 'Rack 3D', icon: Box },
              ] as const).map(({ id, label, title, icon: Icon }) => (
                <button
                  key={id}
                  type="button"
                  title={title}
                  onClick={() => {
                    onSetViewMode(id);
                    if (dcimSection === 'racks' && selectedRackId && onNavigateDcim) {
                      onNavigateDcim(buildDcimRackDetailPath(selectedRackId, id === '3d' ? 'scene' : 'elevation', { ...(selectedSiteId ? { siteId: selectedSiteId } : {}), ...(selectedLocationId ? { roomId: selectedLocationId } : {}) }));
                    }
                  }}
                  className={`flex shrink-0 whitespace-nowrap items-center gap-1 rounded-md px-2 py-1 text-[11px] font-semibold transition-all ${viewMode === id ? 'bg-cyan-600 text-white shadow-sm' : ''}`}
                  style={viewMode !== id ? { color: 'var(--muted-text)' } : {}}
                >
                  <Icon size={12} />{label}
                </button>
              ))}
            </div>
            {dcimSection === 'racks' && onNavigateDcim ? (
              <>
                <button
                  type="button"
                  title={zh ? '返回机柜目录' : 'Back to Rack Directory'}
                  onClick={() => onNavigateDcim(buildDcimRacksPath(selectedSiteId ? { siteId: selectedSiteId } : undefined))}
                  className="inline-flex shrink-0 whitespace-nowrap items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-medium hover:border-cyan-500/50 hover:text-cyan-600"
                  style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                >
                  {zh ? '返回目录' : 'Directory'}
                </button>
                {linkedRoomId && (
                  <div ref={roomMenuRef} className="relative shrink-0">
                    <button
                      type="button"
                      aria-haspopup="menu"
                      aria-expanded={roomMenuOpen}
                      onClick={() => setRoomMenuOpen(v => !v)}
                      className="inline-flex shrink-0 whitespace-nowrap items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-medium hover:border-cyan-500/50 hover:text-cyan-600"
                      style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                    >
                      <LayoutGrid size={12} />
                      {zh ? '机房' : 'Room'}
                      <ChevronDown size={11} className={`transition-transform ${roomMenuOpen ? 'rotate-180' : ''}`} />
                    </button>
                    {roomMenuOpen && (
                      <div role="menu" className="absolute right-0 top-full z-50 mt-1 min-w-[116px] rounded-lg border p-1 shadow-xl" style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}>
                        <button
                          type="button"
                          role="menuitem"
                          onClick={() => {
                            setRoomMenuOpen(false);
                            onNavigateDcim(buildDcimRoomDetailPath(linkedRoomId, 'layout', selectedSiteId ? { siteId: selectedSiteId } : undefined));
                          }}
                          className="flex w-full whitespace-nowrap items-center gap-1.5 rounded-md px-2.5 py-1.5 text-left text-[11px] font-medium hover:bg-cyan-500/10 hover:text-cyan-600"
                          style={{ color: 'var(--body-text)' }}
                        >
                          <MapIcon size={12} />{zh ? '机房 2D' : 'Room 2D'}
                        </button>
                        <button
                          type="button"
                          role="menuitem"
                          onClick={() => {
                            setRoomMenuOpen(false);
                            onNavigateDcim(buildDcimRoomDetailPath(linkedRoomId, 'scene', selectedSiteId ? { siteId: selectedSiteId } : undefined));
                          }}
                          className="flex w-full whitespace-nowrap items-center gap-1.5 rounded-md px-2.5 py-1.5 text-left text-[11px] font-medium hover:bg-cyan-500/10 hover:text-cyan-600"
                          style={{ color: 'var(--body-text)' }}
                        >
                          <LayoutGrid size={12} />{zh ? '机房 3D' : 'Room 3D'}
                        </button>
                      </div>
                    )}
                  </div>
                )}
              </>
            ) : (
              <button type="button" onClick={() => onSetViewMode(rackReturnViewMode)} className="inline-flex shrink-0 whitespace-nowrap items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-medium hover:border-cyan-500/50 hover:text-cyan-600" style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}>
                {zh ? '返回机房' : 'Back to Room'}
              </button>
            )}
          </>
        ) : (
          <>
            <div className="flex items-center rounded-lg p-0.5 shrink-0" style={{ background: 'var(--card-bg)', border: '1px solid var(--card-border)' }}>
              {([
                { id: 'room-overview', label: zh ? '总览' : 'List', icon: Building2 },
                { id: 'building', label: zh ? '楼栋' : 'Bldg', icon: Layers },
                { id: 'room-layout', label: '2D', icon: MapIcon },
                { id: 'overview', label: '3D', icon: LayoutGrid },
              ] as const).map(({ id, label, icon: Icon }) => (
                <button
                  key={id}
                  type="button"
                  onClick={() => {
                    const selLoc = selectedLocationId ? locationById.get(selectedLocationId) : null;
                    if (id === 'overview' && selLoc && (selLoc.location_type === 'building' || selLoc.location_type === 'floor')) {
                      onSetViewMode('building');
                      onSyncDcimRoomUrl('building', selLoc.id);
                      return;
                    }
                    if (id === 'overview') onResetRackPage();
                    onSetViewMode(id);
                    onSyncDcimRoomUrl(id);
                  }}
                  className={`flex items-center gap-1 whitespace-nowrap rounded-md px-2 py-1 text-[11px] font-semibold transition-all ${viewMode === id ? 'bg-cyan-600 text-white shadow-sm' : ''}`}
                  style={viewMode !== id ? { color: 'var(--muted-text)' } : {}}
                >
                  <Icon size={12} />{label}
                </button>
              ))}
            </div>
            <button type="button" onClick={onOpenQuickRoomModal} className="inline-flex shrink-0 items-center gap-1 rounded-md bg-cyan-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-cyan-500">
              <Plus size={12} />{zh ? '新建机房' : 'New Room'}
            </button>
            <button type="button" onClick={onOpenNewRoomModal} className="inline-flex shrink-0 items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-medium hover:border-cyan-500/50 hover:text-cyan-600" style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}>
              <Plus size={11} />{zh ? '空间' : 'Space'}
            </button>
            <button type="button" onClick={onOpenNewRack} className="inline-flex shrink-0 items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-medium hover:border-cyan-500/50 hover:text-cyan-600" style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}>
              <Plus size={11} />{zh ? '机柜' : 'Rack'}
            </button>
          </>
        )}
      </div>
    </div>
  );
});

export default RackWorkspaceHeader;

