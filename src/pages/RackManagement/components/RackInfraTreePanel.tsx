import React from 'react';
import { Building2, ChevronDown, ChevronRight, FolderOpen, PanelLeftClose, Pencil, Plus, Search, Trash2, X } from 'lucide-react';
import { evaluateTreeDropTarget, getDescendantIds, locationTypeLabel, type TreeDragSource, type TreeDropEvaluation, type TreeDropTarget } from '../spatialTree';
import type { Rack, RackSummary } from '../types';
import { MobileBottomSheet } from '../../../components/ui/MobileBottomSheet';
import { useIsMobile } from '../../../hooks/useIsMobile';

export interface SpatialLocationItem {
  id: string;
  site_id: string;
  parent_id?: string | null;
  location_type: string;
  code: string;
  name: string;
  floor_level?: number | null;
  area_sqm?: number | null;
  description?: string;
}

export interface PendingTreeRelocation {
  source: TreeDragSource;
  target: TreeDropTarget;
  evaluation: TreeDropEvaluation;
  subspaceCount: number;
  rackCount: number;
  deviceCount: number;
  sourcePath: string;
  targetPath: string;
}

export interface RackInfraTreePanelProps {
  zh: boolean;
  viewMode: string;
  treeSearch: string;
  onTreeSearchChange: (val: string) => void;
  onCollapse: () => void;
  selectedSiteId: string;
  selectedLocationId: string;
  unassignedOnlySiteId: string;
  selectedRackId: string;
  totalRacksCount: number;
  locations: SpatialLocationItem[];
  locationById: Map<string, SpatialLocationItem>;
  siteNameById: Map<string, string>;
  planByLocationId: Map<string, unknown>;
  racks: RackSummary[];
  unifiedTreeRows: any[];
  collapsedTreeKeys: Set<string>;
  treeDragSource: TreeDragSource | null;
  treeDropHoverKey: string;
  onToggleTreeKey: (key: string) => void;
  onSetDragSource: (src: TreeDragSource | null) => void;
  onSetDropHoverKey: (key: string) => void;
  onRequestRelocation: (req: PendingTreeRelocation) => void;
  onSelectAll: () => void;
  onSelectSite: (siteId: string) => void;
  onSelectUnassigned: (siteId: string) => void;
  onSelectLocation: (siteId: string, locationId: string) => void;
  onSelectRack: (rack: RackSummary, siteId: string) => void;
  onOpenNewRoomModal: (siteId?: string, parentId?: string, locType?: string) => void;
  onOpenNewRackFor: (locationId?: string, siteId?: string) => void;
  onOpenEditLocation: (loc: SpatialLocationItem) => void;
  onRequestDeleteLocation: (loc: SpatialLocationItem) => void;
  onOpenEditRack: (rack: Rack) => void;
  onDeleteRack: (rackId: string) => void;
  formatLocationPath: (loc: SpatialLocationItem) => string;
}

export const RackInfraTreePanel: React.FC<RackInfraTreePanelProps> = React.memo(({
  zh, viewMode, treeSearch, onTreeSearchChange, onCollapse,
  selectedSiteId, selectedLocationId, unassignedOnlySiteId, selectedRackId,
  totalRacksCount, locations, locationById, siteNameById, planByLocationId, racks,
  unifiedTreeRows, collapsedTreeKeys, treeDragSource, treeDropHoverKey,
  onToggleTreeKey, onSetDragSource, onSetDropHoverKey, onRequestRelocation,
  onSelectAll, onSelectSite, onSelectUnassigned, onSelectLocation, onSelectRack,
  onOpenNewRoomModal, onOpenNewRackFor, onOpenEditLocation, onRequestDeleteLocation,
  onOpenEditRack, onDeleteRack, formatLocationPath,
}) => {
  const isMobile = useIsMobile();
  const isRackScope = viewMode === '2d' || viewMode === '3d';
  const allSelected = !selectedSiteId && !selectedLocationId && !unassignedOnlySiteId && !isRackScope;
  const treeContent = (
    <>
      <div className="p-2.5 space-y-2 border-b" style={{ borderColor: 'var(--card-border)' }}>
        <div className="flex items-center justify-between gap-1">
          <span className="text-xs font-bold" style={{ color: 'var(--heading-text)' }}> {zh ? '物理资源树' : 'Infrastructure Tree'} </span>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => onOpenNewRoomModal()}
              title={zh ? '按当前选中层级新增楼栋 / 楼层 / 机房' : 'Add building, floor, or room'}
              className="inline-flex min-h-[36px] items-center gap-0.5 rounded-md bg-blue-600/15 px-2 py-0.5 text-[11px] font-semibold text-blue-600 hover:bg-blue-600/25 dark:text-blue-400 md:min-h-0 md:px-1.5"
            >
              <Plus size={11} /> {zh ? '空间' : 'Space'}
            </button>
            {!isMobile && (
            <button type="button" onClick={onCollapse} title={zh ? '收起资源树' : 'Collapse tree'} className="rounded p-1 hover:bg-slate-500/15" style={{ color: 'var(--muted-text)' }}>
              <PanelLeftClose size={13} />
            </button>
            )}
          </div>
        </div>
        <div className="flex items-center gap-1.5 rounded-lg border px-2 py-1" style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)' }}>
          <Search size={12} style={{ color: 'var(--muted-text)' }} />
          <input
            value={treeSearch}
            onChange={e => onTreeSearchChange(e.target.value)}
            placeholder={zh ? '过滤站点 / 机房 / 机柜…' : 'Filter site, room, rack…'}
            className="min-w-0 flex-1 bg-transparent text-[11px] outline-none"
            style={{ color: 'var(--body-text)' }}
          />
          {treeSearch && (
            <button type="button" onClick={() => onTreeSearchChange('')} title={zh ? '清空' : 'Clear'} className="rounded p-0.5 hover:bg-slate-500/15">
              <X size={11} style={{ color: 'var(--muted-text)' }} />
            </button>
          )}
        </div>
      </div>
      <div className="flex-1 overflow-auto p-1.5 space-y-0.5">
        <button
          type="button"
          onClick={onSelectAll}
          className={`w-full rounded-lg px-2.5 py-1.5 text-left transition-all ${allSelected ? 'ring-1 ring-cyan-500/60' : 'hover:bg-slate-500/5'}`}
          style={{ background: allSelected ? 'var(--app-hover-bg)' : 'transparent', color: 'var(--body-text)' }}
        >
          <div className="flex items-center justify-between text-xs font-semibold">
            <span>{zh ? '全部资源' : 'All Resources'}</span>
            <span className="rounded-full bg-cyan-500/15 px-1.5 py-0.5 text-[10px] text-cyan-600 dark:text-cyan-400"> {totalRacksCount} {zh ? '柜' : ''} </span>
          </div>
        </button>
        {unifiedTreeRows.map((row) => {
          const isSelected =
            (row.kind === 'site' && !isRackScope && selectedSiteId === row.siteId && !selectedLocationId && !unassignedOnlySiteId) ||
            (row.kind === 'unassigned' && !isRackScope && unassignedOnlySiteId === row.siteId) ||
            (row.kind === 'location' && !isRackScope && selectedLocationId === row.loc?.id) ||
            (row.kind === 'rack' && (isRackScope || viewMode === 'overview') && selectedRackId === row.rack?.id);
          const isCollapsed = !treeSearch.trim() && collapsedTreeKeys.has(row.key);
          const isDraggable = row.kind === 'location' || row.kind === 'rack';
          const dropTarget: TreeDropTarget | null =
            row.kind === 'site' && row.site
              ? { kind: 'site', siteId: row.siteId, name: row.site.site_name || row.site.site_code || row.siteId }
              : row.kind === 'location' && row.loc
                ? { kind: 'location', siteId: row.siteId, locationId: row.loc.id, locationType: row.loc.location_type, name: row.loc.name }
                : null;
          const dropEval = treeDragSource && dropTarget ? evaluateTreeDropTarget(treeDragSource, dropTarget, locations) : null;
          const isDropHover = treeDropHoverKey === row.key && Boolean(dropEval);
          const isValidDropHover = isDropHover && Boolean(dropEval?.allowed);
          const isInvalidDropHover = isDropHover && !dropEval?.allowed;
          return (
            <div
              key={row.key}
              draggable={isDraggable}
              onDragStart={(e) => {
                if (!isDraggable) return;
                const src: TreeDragSource = row.kind === 'rack' && row.rack
                  ? { kind: 'rack', id: row.rack.id, siteId: row.rack.site_id || row.siteId, locationId: row.rack.location_id || null, name: row.rack.name }
                  : { kind: 'location', id: row.loc!.id, siteId: row.loc!.site_id, locationType: row.loc!.location_type, parentId: row.loc!.parent_id || null, name: row.loc!.name };
                e.dataTransfer.effectAllowed = 'move';
                e.dataTransfer.setData('text/plain', `${src.kind}:${src.id}`);
                onSetDragSource(src);
                onSetDropHoverKey('');
              }}
              onDragEnd={() => { onSetDragSource(null); onSetDropHoverKey(''); }}
              onDragOver={(e) => {
                if (!treeDragSource || !dropEval) return;
                if (dropEval.allowed) { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; }
                if (treeDropHoverKey !== row.key) onSetDropHoverKey(row.key);
              }}
              onDragLeave={() => { if (treeDropHoverKey === row.key) onSetDropHoverKey(''); }}
              onDrop={(e) => {
                e.preventDefault();
                onSetDropHoverKey('');
                if (!treeDragSource || !dropTarget || !dropEval?.allowed) { onSetDragSource(null); return; }
                const srcSiteName = siteNameById.get(treeDragSource.siteId) || treeDragSource.siteId;
                const dstSiteName = siteNameById.get(dropTarget.siteId) || dropTarget.siteId;
                let sourcePath = srcSiteName, subspaceCount = 0, rackCount = 0, deviceCount = 0;
                if (treeDragSource.kind === 'rack') {
                  const rk = racks.find(r => r.id === treeDragSource.id);
                  const srcLoc = treeDragSource.locationId ? locationById.get(treeDragSource.locationId) : undefined;
                  sourcePath = srcLoc ? `${srcSiteName} / ${formatLocationPath(srcLoc)} / ${treeDragSource.name}` : `${srcSiteName} / ${treeDragSource.name}`;
                  rackCount = 1;
                  deviceCount = Number(rk?.device_count || 0);
                } else {
                  const srcLoc = locationById.get(treeDragSource.id);
                  sourcePath = srcLoc ? `${srcSiteName} / ${formatLocationPath(srcLoc)}` : `${srcSiteName} / ${treeDragSource.name}`;
                  const descSet = getDescendantIds(locations, treeDragSource.id);
                  subspaceCount = Math.max(0, descSet.size - 1);
                  const affected = racks.filter(r => r.location_id && descSet.has(r.location_id));
                  rackCount = affected.length;
                  deviceCount = affected.reduce((acc, r) => acc + Number(r.device_count || 0), 0);
                }
                const targetLoc = dropTarget.locationId ? locationById.get(dropTarget.locationId) : undefined;
                onRequestRelocation({
                  source: treeDragSource, target: dropTarget, evaluation: dropEval,
                  subspaceCount, rackCount, deviceCount, sourcePath,
                  targetPath: targetLoc ? `${dstSiteName} / ${formatLocationPath(targetLoc)}` : dstSiteName,
                });
                onSetDragSource(null);
              }}
              style={{
                paddingLeft: `${8 + row.depth * 14}px`,
                background: isValidDropHover ? 'rgba(16,185,129,0.14)' : isInvalidDropHover ? 'rgba(244,63,94,0.08)' : isSelected ? 'var(--app-hover-bg)' : 'transparent',
                color: 'var(--body-text)',
              }}
              className={`group relative my-0.5 w-full rounded-lg pr-1.5 py-1.5 transition-all ${isDraggable ? 'cursor-grab active:cursor-grabbing' : ''} ${
                isValidDropHover ? 'ring-2 ring-emerald-500' : isInvalidDropHover ? 'ring-1 ring-rose-400/70' : isSelected ? 'ring-1 ring-cyan-500/60' : 'hover:bg-slate-500/5'
              }`}
            >
              {isValidDropHover && (
                <span className="pointer-events-none absolute right-1.5 top-1/2 -translate-y-1/2 z-10 rounded bg-emerald-600 px-1.5 py-0.5 text-[9.5px] font-semibold text-white shadow-sm">
                  {dropEval?.isCrossSite ? (zh ? '跨站搬迁至此' : 'Relocate here') : (zh ? '移至此下' : 'Move here')}
                </span>
              )}
              <div className="flex items-center gap-1">
                {row.hasChildren ? (
                  <button type="button" onClick={(e) => { e.stopPropagation(); onToggleTreeKey(row.key); }} title={isCollapsed ? (zh ? '展开' : 'Expand') : (zh ? '折叠' : 'Collapse')} className="flex h-4 w-4 shrink-0 items-center justify-center rounded hover:bg-slate-500/15">
                    {isCollapsed ? <ChevronRight size={12} /> : <ChevronDown size={12} />}
                  </button>
                ) : <span className="inline-block h-4 w-4 shrink-0" />}
                {row.kind === 'site' && row.site && (
                  <>
                    <button type="button" onClick={() => onSelectSite(row.siteId)} className="min-w-0 flex-1 text-left focus:outline-none">
                      <div className="flex items-center justify-between gap-1">
                        <span className="flex min-w-0 items-center gap-1 text-xs font-bold">
                          <Building2 size={12} className="shrink-0 text-cyan-600 dark:text-cyan-400" />
                          <span className="truncate">{row.site.site_name || row.site.site_code}</span>
                        </span>
                        <span className="shrink-0 text-[10px] font-mono group-hover:hidden" style={{ color: 'var(--muted-text)' }}>{row.rackCount} {zh ? '柜' : ''}</span>
                      </div>
                    </button>
                    <button type="button" onClick={(e) => { e.stopPropagation(); onOpenNewRoomModal(row.siteId, '', 'building'); }} title={zh ? '在此站点新增楼栋' : 'New building in site'} className="hidden shrink-0 rounded p-1 group-hover:inline-flex hover:bg-slate-500/15 hover:text-cyan-600">
                      <Plus size={11} />
                    </button>
                  </>
                )}
                {row.kind === 'unassigned' && (
                  <button type="button" onClick={() => onSelectUnassigned(row.siteId)} className="min-w-0 flex-1 text-left focus:outline-none">
                    <div className="flex items-center justify-between gap-1">
                      <span className="flex min-w-0 items-center gap-1 text-[11px] font-medium text-amber-700 dark:text-amber-300">
                        <FolderOpen size={11} className="shrink-0" />
                        <span className="truncate">{zh ? '未归属机柜' : 'Unassigned'}</span>
                      </span>
                      <span className="shrink-0 text-[10px] font-mono text-amber-600 dark:text-amber-400">{row.rackCount} {zh ? '柜' : ''}</span>
                    </div>
                  </button>
                )}
                {row.kind === 'location' && row.loc && (
                  <>
                    <button type="button" onClick={() => onSelectLocation(row.siteId, row.loc!.id)} className="min-w-0 flex-1 text-left focus:outline-none">
                      <div className="flex items-center justify-between gap-1">
                        <span className="truncate text-xs font-semibold">{row.loc.name}</span>
                        <span className="shrink-0 text-[10px] font-mono group-hover:hidden" style={{ color: 'var(--muted-text)' }}>{row.rackCount} {zh ? '柜' : ''}</span>
                      </div>
                      <div className="mt-0.5 flex flex-wrap items-center gap-1 text-[9.5px]">
                        <span className="rounded bg-slate-500/10 px-1" style={{ color: 'var(--muted-text)' }}>{locationTypeLabel(row.loc.location_type, zh)}</span>
                        {planByLocationId.has(row.loc.id) && <span className="rounded bg-emerald-500/15 px-1 font-semibold text-emerald-600 dark:text-emerald-400">2D</span>}
                      </div>
                    </button>
                    <div className="hidden shrink-0 items-center gap-0.5 group-hover:flex group-focus-within:flex">
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          if (row.loc!.location_type === 'building') onOpenNewRoomModal(row.loc!.site_id, row.loc!.id, 'floor');
                          else if (row.loc!.location_type === 'floor') onOpenNewRoomModal(row.loc!.site_id, row.loc!.id, 'server_room');
                          else onOpenNewRackFor(row.loc!.id, row.loc!.site_id);
                        }}
                        title={zh ? `在 ${row.loc.name} 新增下级` : `Add child in ${row.loc.name}`}
                        className="rounded p-0.5 hover:bg-slate-500/15 hover:text-cyan-600"
                      >
                        <Plus size={11} />
                      </button>
                      <button type="button" onClick={(e) => { e.stopPropagation(); onOpenEditLocation(row.loc!); }} aria-label={zh ? `编辑 ${row.loc.name}` : `Edit ${row.loc.name}`} className="rounded p-0.5 hover:bg-slate-500/15 hover:text-cyan-600">
                        <Pencil size={11} />
                      </button>
                      <button type="button" onClick={(e) => { e.stopPropagation(); onRequestDeleteLocation(row.loc!); }} aria-label={zh ? `删除 ${row.loc.name}` : `Delete ${row.loc.name}`} className="rounded p-0.5 hover:bg-rose-500/15 hover:text-rose-600">
                        <Trash2 size={11} />
                      </button>
                    </div>
                  </>
                )}
                {row.kind === 'rack' && row.rack && (
                  <>
                    <button type="button" onClick={() => onSelectRack(row.rack!, row.siteId)} className="min-w-0 flex-1 text-left focus:outline-none">
                      <div className="flex items-center justify-between gap-1">
                        <span className="flex min-w-0 items-center gap-1.5 text-[11px] font-medium">
                          <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                            row.rack.health_status === 'offline' || (row.rack.offline_device_count ?? 0) > 0 ? 'bg-rose-500'
                              : row.rack.health_status === 'partial' ? 'bg-amber-500'
                                : row.rack.used_u > 0 ? 'bg-sky-500' : 'bg-slate-400'
                          }`} />
                          <span className="truncate">{row.rack.name}</span>
                        </span>
                        <span className="shrink-0 font-mono text-[9.5px] group-hover:hidden" style={{ color: 'var(--muted-text)' }}>{row.rack.used_u}/{row.rack.total_u}</span>
                      </div>
                    </button>
                    <div className="hidden shrink-0 items-center gap-0.5 group-hover:flex group-focus-within:flex">
                      <button type="button" onClick={(e) => { e.stopPropagation(); onOpenEditRack(row.rack!); }} aria-label={zh ? `编辑 ${row.rack.name}` : `Edit ${row.rack.name}`} className="rounded p-0.5 hover:bg-slate-500/15 hover:text-cyan-600">
                        <Pencil size={10.5} />
                      </button>
                      <button type="button" onClick={(e) => { e.stopPropagation(); onDeleteRack(row.rack!.id); }} aria-label={zh ? `删除 ${row.rack.name}` : `Delete ${row.rack.name}`} className="rounded p-0.5 hover:bg-rose-500/15 hover:text-rose-600">
                        <Trash2 size={10.5} />
                      </button>
                    </div>
                  </>
                )}
              </div>
            </div>
          );
        })}
        {unifiedTreeRows.length === 0 && (
          <p className="px-2 py-4 text-center text-[11px]" style={{ color: 'var(--muted-text)' }}>
            {treeSearch ? (zh ? '无匹配站点、机房或机柜' : 'No matching tree items') : (zh ? '暂无站点与空间数据' : 'No sites or rooms yet')}
          </p>
        )}
      </div>
      <div className="flex items-center justify-between border-t px-2.5 py-1.5 text-[10px]" style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}>
        <span>{zh ? `${locations.length} 空间 · ${totalRacksCount} 机柜` : `${locations.length} spaces · ${totalRacksCount} racks`}</span>
      </div>
    </>
  );
  if (isMobile) {
    return (
      <MobileBottomSheet
        open
        onClose={onCollapse}
        title={zh ? '物理资源树' : 'Infrastructure Tree'}
        subtitle={zh ? `${locations.length} 空间 · ${totalRacksCount} 机柜` : `${locations.length} spaces · ${totalRacksCount} racks`}
        closeLabel={zh ? '收起资源树' : 'Collapse tree'}
      >
        <div className="-mx-4 -my-3 flex flex-col" data-testid="rack-infra-tree-mobile-sheet">
          {treeContent}
        </div>
      </MobileBottomSheet>
    );
  }
  return (
    <div
      className={`${viewMode === '3d' ? 'hidden md:flex' : 'flex'} w-64 flex-shrink-0 rounded-xl overflow-hidden flex-col`}
      style={{ background: 'var(--card-bg)', border: '1px solid var(--card-border)' }}
    >
      {treeContent}
    </div>
  );
});

export default RackInfraTreePanel;

