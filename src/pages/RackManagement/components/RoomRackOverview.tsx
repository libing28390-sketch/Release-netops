import React, { useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, ArrowRightLeft, Box, Building2, ChevronDown, ChevronRight, LayoutGrid, List, Map as MapIcon, Plus, RefreshCw, Search, X, Zap } from 'lucide-react';
import { apiRequest } from '../../../api/http';
import { computeMaxContiguousFreeU, isIndustrialRack, isRackAlerting, LOCATION_TYPE_LABELS } from '../spatialTree';
import type { RackDevice, RackLayout, RackSummary } from '../types';
import { formatStackMemberBadge } from '../adapters/rackViewModel';
import { useSystem } from '../../../hooks/useSystem';
import { useIsMobile } from '../../../hooks/useIsMobile';
import { MobileCard, MobileCardField, MobileCardList } from '../../../components/ui/MobileCardList';

export interface OverviewLocationOption { id: string; site_id: string; parent_id?: string | null; location_type: string; code: string; name: string; revision?: number;}

export interface RoomRackOverviewProps {
  racks: RackSummary[];
  locations: OverviewLocationOption[];
  selectedLocationId: string;
  selectedLocationIds?: Set<string> | null;
  selectedSiteId?: string;
  unassignedOnlySiteId?: string;
  siteNameById: Map<string, string>;
  zh?: boolean;
  loading?: boolean;
  serverTotal?: number;
  page?: number;
  pageSize?: number;
  onPageChange?: (nextPage: number) => void;
  onPageSizeChange?: (nextPageSize: number) => void;
  onServerKeywordChange?: (keyword: string) => void;
  onOpenRack: (rackId: string) => void;
  onNewRackInLocation: (locationId?: string, siteId?: string) => void;
  onNewRoom: () => void;
  onOpenFloorplan: (locationId?: string) => void;
  onOpen3DRoom?: (locationId?: string) => void;
  onMoveRackToLocation?: (rack: RackSummary, targetLocationId: string) => Promise<void>;
}

const MOUNT_FORM_BADGE: Record<string, { zh: string; en: string }> = {
  wall_mount: { zh: '壁挂', en: 'Wall' },
  pillar_mount: { zh: '抱柱', en: 'Pillar' },
  outdoor_cabinet: { zh: '户外', en: 'Outdoor' },
};

function statusBarColor(device: RackDevice, index = 0): string {
  const s = (device.status || '').toLowerCase();
  if (s === 'fault' || s === 'offline' || s === 'error') return '#ef4444';
  if (s === 'planned' || s === 'warning' || s === 'degraded') return '#f59e0b';
  return index % 2 === 0 ? '#0284c7' : '#0ea5e9';
}

function mountHeightPx(totalU: number): number {
  const safeU = Math.max(6, Math.min(52, totalU || 42));
  return Math.max(40, Math.min(82, Math.round(safeU * 1.85)));
}

function deviceMatchesQuery(dev: RackDevice, qLower: string): boolean {
  const fields = [
    dev.name,
    dev.model,
    dev.vendor,
    dev.serial_number,
    dev.physical_serial_number,
    dev.physical_hostname,
    dev.network_hostname,
    dev.network_ip,
    dev.network_sn,
    dev.stack_member_sn,
    dev.stack_member_tag,
    dev.stack_member_role,
    dev.stack_member_number != null ? `m${dev.stack_member_number}` : '',
    dev.stack_member_number != null ? `member ${dev.stack_member_number}` : '',
  ];
  return fields.some((val) => val && val.toLowerCase().includes(qLower));
}

// Module-level short TTL cache prevents re-firing layout bursts on tab switches.
const OVERVIEW_LAYOUT_CACHE_TTL_MS = 20_000;
const overviewLayoutCache = new Map<string, { layout: RackLayout; expiresAt: number }>();

export const RoomRackOverview: React.FC<RoomRackOverviewProps> = React.memo(({
  racks,
  locations,
  selectedLocationId,
  selectedLocationIds,
  selectedSiteId,
  unassignedOnlySiteId,
  siteNameById,
  zh = true,
  loading = false,
  serverTotal,
  page = 1,
  pageSize = 48,
  onPageChange,
  onPageSizeChange,
  onServerKeywordChange,
  onOpenRack,
  onNewRackInLocation,
  onNewRoom,
  onOpenFloorplan,
  onOpen3DRoom,
  onMoveRackToLocation,
}) => {
  const { hasModule } = useSystem();
  const isMobile = useIsMobile();
  const monitoringAllowed = hasModule('monitoring');
  const [layoutsByRackId, setLayoutsByRackId] = useState<Record<string, RackLayout>>({});
  const fetchedIdsRef = useRef<Set<string>>(new Set());
  // Item 2: Compact top search & quick filters
  const [quickSearch, setQuickSearch] = useState('');
  const [onlyAlerts, setOnlyAlerts] = useState(false);
  const [hideEmptyRooms, setHideEmptyRooms] = useState(false);
  const [onlyIndustrial, setOnlyIndustrial] = useState(false);
  const [displayMode, setDisplayMode] = useState<'elevation' | 'table'>('elevation');
  const [expandedRows, setExpandedRows] = useState<Record<string, boolean>>({});
  const [roomExpandedOverrides, setRoomExpandedOverrides] = useState<Record<string, boolean>>({});
  const ROW_PREVIEW_LIMIT = 24;
  const DEFAULT_EXPANDED_ROOMS = 3;
  const BATCH_LAYOUT_CHUNK_SIZE = 50;
  // Item 05: Propagate search keyword to server-side paged query (debounced) so racks beyond page 1 are always reachable.
  useEffect(() => {
    if (!onServerKeywordChange) return;
    const timer = window.setTimeout(() => { onServerKeywordChange(quickSearch.trim()); }, 260);
    return () => window.clearTimeout(timer);
  }, [onServerKeywordChange, quickSearch]);
  // Item 3 & 4: Hover preview & inline Move Rack to Room state
  const [hoveredRackId, setHoveredRackId] = useState<string | null>(null);
  const [popoverAlign, setPopoverAlign] = useState<'left' | 'center' | 'right'>('left');
  const [movingRackId, setMovingRackId] = useState<string | null>(null);
  const [moveSavingId, setMoveSavingId] = useState<string | null>(null);
  const [moveError, setMoveError] = useState('');
  const updatePopoverAlign = (cardEl: HTMLElement | null) => {
    if (!cardEl) return;
    const container = cardEl.closest('.overflow-auto') as HTMLElement | null;
    if (!container) {
      setPopoverAlign('left');
      return;
    }
    const cardRect = cardEl.getBoundingClientRect();
    const contRect = container.getBoundingClientRect();
    const leftSpace = cardRect.left - contRect.left;
    const rightSpace = contRect.right - cardRect.right;
    if (leftSpace < 80) {
      setPopoverAlign('left');
    } else if (rightSpace < 80) {
      setPopoverAlign('right');
    } else {
      setPopoverAlign('center');
    }
  };
  const popoverAlignClass = popoverAlign === 'left' ? 'left-0' : popoverAlign === 'right' ? 'right-0' : 'left-1/2 -translate-x-1/2';
  // Hydrate lightweight U-slot bands for miniature rack thumbnails in bounded chunks
  // (backend /api/racks/layouts/batch caps each request at 100 IDs).
  useEffect(() => {
    const now = Date.now();
    const cachedHits: Record<string, RackLayout> = {};
    const missing: RackSummary[] = [];
    for (const r of racks) {
      const hit = overviewLayoutCache.get(r.id);
      if (hit && hit.expiresAt > now) {
        cachedHits[r.id] = hit.layout;
        fetchedIdsRef.current.add(r.id);
      } else if (!fetchedIdsRef.current.has(r.id)) {
        missing.push(r);
      }
    }
    if (Object.keys(cachedHits).length > 0) {
      setLayoutsByRackId((prev) => {
        let changed = false;
        const next = { ...prev };
        for (const [id, ly] of Object.entries(cachedHits)) {
          if (next[id] !== ly) {
            next[id] = ly;
            changed = true;
          }
        }
        return changed ? next : prev;
      });
    }
    if (missing.length === 0) return;
    const controller = new AbortController();
    const completedIds = new Set<string>();
    const claimedIds = missing.map((r) => r.id);
    for (const id of claimedIds) {
      fetchedIdsRef.current.add(id);
    }
    const fetchChunks = async () => {
      for (let i = 0; i < claimedIds.length; i += BATCH_LAYOUT_CHUNK_SIZE) {
        if (controller.signal.aborted) return;
        const chunkIds = claimedIds.slice(i, i + BATCH_LAYOUT_CHUNK_SIZE);
        try {
          const resp = await apiRequest<{ data?: Record<string, RackLayout> } | Record<string, RackLayout>>(
            '/api/racks/layouts/batch',
            {method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ rack_ids: chunkIds, include_ports: false }), signal: controller.signal,},
          );
          if (controller.signal.aborted) return;
          const map = resp && typeof resp === 'object' && 'data' in resp && resp.data ? (resp.data as Record<string, RackLayout>) : (resp as Record<string, RackLayout>);
          if (map && typeof map === 'object') {
            const expiresAt = Date.now() + OVERVIEW_LAYOUT_CACHE_TTL_MS;
            setLayoutsByRackId((prev) => {
              const next = { ...prev };
              let changed = false;
              for (const [rid, ly] of Object.entries(map)) {
                if (ly && ly.id) {
                  overviewLayoutCache.set(rid, { layout: ly, expiresAt });
                  next[rid] = ly;
                  changed = true;
                }
              }
              return changed ? next : prev;
            });
            for (const id of chunkIds) {
              completedIds.add(id);
            }
          }
        } catch (err: any) {
          if (controller.signal.aborted || err?.name === 'AbortError') return;
          // Fallback silently: cards still render summary U-usage without blocking UI.
        }
      }
    };
    void fetchChunks();
    return () => {
      controller.abort();
      for (const id of claimedIds) {
        if (!completedIds.has(id)) {
          fetchedIdsRef.current.delete(id);
        }
      }
    };
  }, [racks]);
  const locationById = useMemo( () => new Map(locations.map((loc) => [loc.id, loc])), [locations], );
  const hasActiveFilter = quickSearch.trim().length > 0 || onlyAlerts || hideEmptyRooms || onlyIndustrial;
  const resetFilters = () => { setQuickSearch(''); setOnlyAlerts(false); setHideEmptyRooms(false); setOnlyIndustrial(false); };
  // Determine base scope before quick filters (hierarchical site / unassigned / location subtree)
  const { scopeRacks, scopeLocations } = useMemo(() => {
    if (unassignedOnlySiteId) {
      return {
        scopeRacks: racks.filter( (r) => (r.site_id || r.datacenter || 'default') === unassignedOnlySiteId && (!r.location_id || !locationById.has(r.location_id)),),
        scopeLocations: [] as OverviewLocationOption[],
      };
    }
    if (selectedLocationIds && selectedLocationIds.size > 0) {
      return { scopeRacks: racks.filter((r) => r.location_id && selectedLocationIds.has(r.location_id)), scopeLocations: locations.filter((l) => selectedLocationIds.has(l.id)), };
    }
    if (selectedLocationId) {
      return { scopeRacks: racks.filter((r) => r.location_id === selectedLocationId), scopeLocations: locations.filter((l) => l.id === selectedLocationId), };
    }
    if (selectedSiteId) {
      return {
        scopeRacks: racks.filter( (r) => (r.site_id || r.datacenter || 'default') === selectedSiteId,),
        scopeLocations: locations.filter((l) => l.site_id === selectedSiteId),
      };
    }
    return { scopeRacks: racks, scopeLocations: locations };
  }, [locationById, locations, racks, selectedLocationId, selectedLocationIds, selectedSiteId, unassignedOnlySiteId]);
  // Build grouped rows: Location -> Row/Area -> Racks, applying search & quick filters
  const { groups, matchedDeviceByRackId, visibleRackCount } = useMemo(() => {
    interface RowBucket { rowKey: string; rowLabel: string; racks: RackSummary[]; usedU: number; totalU: number; powerW: number;}
    interface LocationGroup {
      key: string;
      locationId?: string;
      siteId?: string;
      locationName: string;
      ownLocName?: string;
      siteLabel: string;
      typeLabel: string;
      rows: RowBucket[];
    }
    const qLower = quickSearch.trim().toLowerCase();
    const matchedDevMap = new Map<string, string>();
    const groupMap = new Map<string, LocationGroup>();
    const filteredRacks = scopeRacks.filter((rack) => {
      const loc = rack.location_id ? locationById.get(rack.location_id) : undefined;
      const ly = layoutsByRackId[rack.id];
      if (onlyAlerts && !isRackAlerting(rack, ly)) return false;
      if (onlyIndustrial && !isIndustrialRack(rack, loc)) return false;
      if (qLower) {
        const siteLabel = rack.site_label || (rack.site_id ? siteNameById.get(rack.site_id) : '') || rack.datacenter || '';
        const rackFields = [ rack.name, rack.room_name, rack.room, rack.floor, rack.row_name, rack.row, loc?.name, siteLabel, ];
        const rackTextHit = rackFields.some((f) => f && f.toLowerCase().includes(qLower));
        const matchedDev = ly?.devices?.find((dev) => deviceMatchesQuery(dev, qLower));
        if (matchedDev) {
          const stackBadge = formatStackMemberBadge(matchedDev.stack_member_number, matchedDev.stack_member_role);
          const badgeSuffix = stackBadge ? ` [${stackBadge}]` : '';
          matchedDevMap.set(
            rack.id,
            matchedDev.start_u != null
              ? `${matchedDev.name}${badgeSuffix} (U${matchedDev.start_u})`
              : `${matchedDev.name}${badgeSuffix}`,
          );
        }
        if (!rackTextHit && !matchedDev) return false;
      }
      return true;
    });
    for (const rack of filteredRacks) {
      const loc = rack.location_id ? locationById.get(rack.location_id) : undefined;
      const parentLoc = loc?.parent_id ? locationById.get(loc.parent_id) : undefined;
      const groupKey = loc ? `loc:${loc.id}` : `site:${rack.site_id || rack.datacenter || 'default'}`;
      const locTypeMeta = loc ? LOCATION_TYPE_LABELS[loc.location_type] : undefined;
      const siteLabel = rack.site_label || (rack.site_id ? siteNameById.get(rack.site_id) : '') || rack.datacenter || (zh ? '默认站点' : 'Default Site');
      let grp = groupMap.get(groupKey);
      if (!grp) {
        grp = {
          key: groupKey,
          locationId: loc?.id,
          siteId: loc?.site_id || rack.site_id,
          locationName: loc
            ? parentLoc
              ? `${parentLoc.name} · ${loc.name}`
              : loc.name
            : siteLabel,
          ownLocName: loc?.name,
          siteLabel,
          typeLabel: locTypeMeta ? (zh ? locTypeMeta.zh : locTypeMeta.en) : zh ? '未分配机房' : 'Unassigned',
          rows: [],
        };
        groupMap.set(groupKey, grp);
      }
      const rowParts = [rack.floor, rack.room_name || rack.room, rack.row_name || rack.row] .map((v) => (v || '').trim()) .filter((v) => v && v !== '—' && v !== '-');
      const rawRowLabel =
        rowParts.length > 0
          ? rowParts.join(' · ')
          : rack.mount_form && MOUNT_FORM_BADGE[rack.mount_form]
            ? zh
              ? `${MOUNT_FORM_BADGE[rack.mount_form].zh}设备区`
              : `${MOUNT_FORM_BADGE[rack.mount_form].en} Zone`
            : zh
              ? '默认区域'
              : 'Default Area';
      // Item 4: Deduplicate when rowLabel just repeats the room/location name
      const isDuplicateRoomName =
        rawRowLabel === grp.locationName ||
        (grp.ownLocName && rawRowLabel === grp.ownLocName) ||
        (grp.ownLocName && rawRowLabel === `${grp.siteLabel} · ${grp.ownLocName}`);
      const rowLabel = isDuplicateRoomName ? (zh ? '默认排' : 'Default Row') : rawRowLabel;
      let rowBucket = grp.rows.find((rb) => rb.rowLabel === rowLabel);
      if (!rowBucket) {
        rowBucket = {
          rowKey: `${groupKey}:${rowLabel}`,
          rowLabel,
          racks: [],
          usedU: 0,
          totalU: 0,
          powerW: 0,
        };
        grp.rows.push(rowBucket);
      }
      rowBucket.racks.push(rack);
      rowBucket.usedU += rack.used_u || 0;
      rowBucket.totalU += rack.total_u || 42;
      rowBucket.powerW += rack.power_used_watts || 0;
    }
    // Include empty created spatial locations unless filtered out
    const allowEmptyRooms = !hideEmptyRooms && !onlyAlerts && !onlyIndustrial;
    if (allowEmptyRooms) {
      for (const loc of scopeLocations) {
        const groupKey = `loc:${loc.id}`;
        if (groupMap.has(groupKey)) continue;
        const parentLoc = loc.parent_id ? locationById.get(loc.parent_id) : undefined;
        const locTypeMeta = LOCATION_TYPE_LABELS[loc.location_type];
        const siteLabel = siteNameById.get(loc.site_id) || loc.site_id;
        const displayName = parentLoc ? `${parentLoc.name} · ${loc.name}` : loc.name;
        if (
          qLower &&
          !displayName.toLowerCase().includes(qLower) &&
          !siteLabel.toLowerCase().includes(qLower)
        ) {
          continue;
        }
        groupMap.set(groupKey, {
          key: groupKey,
          locationId: loc.id,
          siteId: loc.site_id,
          locationName: displayName,
          ownLocName: loc.name,
          siteLabel,
          typeLabel: locTypeMeta ? (zh ? locTypeMeta.zh : locTypeMeta.en) : loc.location_type,
          rows: [
            {
              rowKey: `${groupKey}:empty`,
              rowLabel: zh ? '暂无机柜' : 'Empty Room',
              racks: [],
              usedU: 0,
              totalU: 0,
              powerW: 0,
            },
          ],
        });
      }
    }
    return { groups: Array.from(groupMap.values()), matchedDeviceByRackId: matchedDevMap, visibleRackCount: filteredRacks.length, };
  }, [hideEmptyRooms, layoutsByRackId, locationById, onlyAlerts, onlyIndustrial, quickSearch, scopeLocations, scopeRacks, siteNameById, zh,]);
  const nonEmptyGroupIndexByKey = useMemo(() => {
    const map = new Map<string, number>();
    let idx = 0;
    for (const grp of groups) {
      const count = grp.rows.reduce((sum, r) => sum + r.racks.length, 0);
      if (count > 0) {
        map.set(grp.key, idx);
        idx += 1;
      }
    }
    return map;
  }, [groups]);
  const nonEmptyGroupKeys = useMemo(() => Array.from(nonEmptyGroupIndexByKey.keys()), [nonEmptyGroupIndexByKey]);
  const isGroupExpanded = (groupKey: string): boolean => {
    if (groupKey in roomExpandedOverrides) return roomExpandedOverrides[groupKey];
    if (hasActiveFilter) return true;
    const idx = nonEmptyGroupIndexByKey.get(groupKey);
    return idx != null ? idx < DEFAULT_EXPANDED_ROOMS : false;
  };
  const allNonEmptyExpanded = nonEmptyGroupKeys.length > 0 && nonEmptyGroupKeys.every((key) => isGroupExpanded(key));
  const toggleAllRooms = () => {
    const nextExpanded = !allNonEmptyExpanded;
    setRoomExpandedOverrides((prev) => {
      const next = { ...prev };
      for (const key of nonEmptyGroupKeys) {
        next[key] = nextExpanded;
      }
      return next;
    });
  };
  const handleConfirmMove = async (rack: RackSummary, targetLocationId: string) => {
    if (!onMoveRackToLocation || moveSavingId) return;
    setMoveSavingId(rack.id);
    setMoveError('');
    try {
      await onMoveRackToLocation(rack, targetLocationId);
      setMovingRackId(null);
    } catch (e: any) {
      setMoveError(e?.message || (zh ? '移动机柜失败' : 'Failed to move rack'));
    } finally {
      setMoveSavingId(null);
    }
  };
  if (loading && racks.length === 0) {
    return (
      <div className="flex flex-1 items-center justify-center py-16 text-xs" style={{ color: 'var(--muted-text)' }}>
        <RefreshCw size={15} className="mr-2 animate-spin" />
        {zh ? '正在加载机房立面总览…' : 'Loading room elevation overview…'}
      </div>
    );
  }
  if (scopeRacks.length === 0 && scopeLocations.length === 0) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-3 py-16 text-center">
        <Building2 size={34} className="text-cyan-500/70" />
        <div className="text-sm font-semibold" style={{ color: 'var(--heading-text)' }}> {zh ? '暂未创建机房或机柜' : 'No rooms or racks yet'} </div>
        <p className="max-w-md text-xs" style={{ color: 'var(--muted-text)' }}>
          {zh
            ? '点击“新增机房”建立设备间/车间/园区，或直接“新增机柜”，即可在此按机房与楼层排布查看全部机柜立面缩略图。'
            : 'Create a room or rack to inspect proportional elevation thumbnails grouped by location and row.'}
        </p>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onNewRoom}
            className="inline-flex items-center gap-1 rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-700"
          >
            <Plus size={13} /> {zh ? '新增机房' : 'New Room'}
          </button>
          <button
            type="button"
            onClick={() => onNewRackInLocation()}
            className="inline-flex items-center gap-1 rounded-lg border px-3 py-1.5 text-xs font-semibold"
            style={{ borderColor: 'var(--card-border)', color: 'var(--heading-text)' }}
          >
            <Plus size={13} /> {zh ? '新增机柜' : 'New Rack'}
          </button>
        </div>
      </div>
    );
  }
  return (
    <div className="flex flex-1 flex-col gap-2.5 min-h-0 overflow-auto p-3">
      {/* Item 2: Compact Fast Search & Quick Filters Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3 py-2" style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)' }} >
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs" style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' }} >
            <Search size={13} style={{ color: 'var(--muted-text)' }} />
            <input
              type="text"
              value={quickSearch}
              onChange={(e) => setQuickSearch(e.target.value)}
              placeholder={zh ? '搜机柜 / 设备名 / IP / SN / 机房…' : 'Search rack, device, IP, SN, room…'}
              className="w-48 bg-transparent text-xs outline-none sm:w-60"
              style={{ color: 'var(--body-text)' }}
            />
            {quickSearch && (
              <button type="button" onClick={() => setQuickSearch('')} title={zh ? '清空搜索' : 'Clear search'} className="rounded p-0.5 hover:bg-slate-500/15" >
                <X size={12} style={{ color: 'var(--muted-text)' }} />
              </button>
            )}
          </div>
          {monitoringAllowed && (
            <button
              type="button"
              onClick={() => setOnlyAlerts((v) => !v)}
              className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors ${
                onlyAlerts
                  ? 'border-rose-500/50 bg-rose-500/15 text-rose-600 dark:text-rose-300'
                  : 'hover:border-slate-400/60'
              }`}
              style={!onlyAlerts ? { borderColor: 'var(--card-border)', color: 'var(--body-text)' } : undefined}
            >
              <span className="h-1.5 w-1.5 rounded-full bg-rose-500" />
              {zh ? '仅看告警/离线' : 'Alerts Only'}
            </button>
          )}
          <button
            type="button"
            onClick={() => setHideEmptyRooms((v) => !v)}
            className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors ${
              hideEmptyRooms
                ? 'border-cyan-500/50 bg-cyan-500/15 text-cyan-700 dark:text-cyan-300'
                : 'hover:border-slate-400/60'
            }`}
            style={!hideEmptyRooms ? { borderColor: 'var(--card-border)', color: 'var(--body-text)' } : undefined}
          >
            {zh ? '隐藏空机房' : 'Hide Empty'}
          </button>
          <button
            type="button"
            onClick={() => setOnlyIndustrial((v) => !v)}
            className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors ${
              onlyIndustrial
                ? 'border-amber-500/50 bg-amber-500/15 text-amber-700 dark:text-amber-300'
                : 'hover:border-slate-400/60'
            }`}
            style={!onlyIndustrial ? { borderColor: 'var(--card-border)', color: 'var(--body-text)' } : undefined}
          >
            {zh ? '仅看车间/抱柱柜' : 'Workshop / Pillar'}
          </button>
        </div>
        <div className="flex flex-wrap items-center gap-2.5 text-[11px]" style={{ color: 'var(--muted-text)' }}>
          <div className="hidden xl:flex items-center gap-2 text-[10px]">
            {monitoringAllowed ? (
              <>
                <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-emerald-500" />{zh ? '正常' : 'OK'}</span>
                <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-amber-500" />{zh ? '告警' : 'Warn'}</span>
                <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-rose-500" />{zh ? '离线' : 'Down'}</span>
              </>
            ) : (
              <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-slate-400" />{zh ? '未监控' : 'Unmonitored'}</span>
            )}
            <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-slate-300" />{zh ? '空柜' : 'Empty'}</span>
          </div>
          {displayMode === 'elevation' && nonEmptyGroupKeys.length > 1 && (
            <button
              type="button"
              onClick={toggleAllRooms}
              className="inline-flex shrink-0 whitespace-nowrap items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-medium hover:border-blue-500/50 hover:text-blue-600"
              style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
            >
              {allNonEmptyExpanded ? <ChevronRight size={12} /> : <ChevronDown size={12} />}
              {allNonEmptyExpanded ? (zh ? '全部收起' : 'Collapse all') : (zh ? '全部展开' : 'Expand all')}
            </button>
          )}
          <div className="inline-flex overflow-hidden rounded-lg border" style={{ borderColor: 'var(--card-border)' }} >
            <button
              type="button"
              onClick={() => setDisplayMode('elevation')}
              className={`inline-flex items-center gap-1 px-2 py-1 text-[11px] font-medium transition-colors ${
                displayMode === 'elevation'
                  ? 'bg-blue-600 text-white'
                  : 'hover:bg-slate-500/10'
              }`}
              style={displayMode !== 'elevation' ? { color: 'var(--body-text)' } : undefined}
            >
              <LayoutGrid size={12} />
              {zh ? '立面卡片' : 'Elevation'}
            </button>
            <button
              type="button"
              onClick={() => setDisplayMode('table')}
              className={`inline-flex items-center gap-1 px-2 py-1 text-[11px] font-medium transition-colors ${
                displayMode === 'table'
                  ? 'bg-blue-600 text-white'
                  : 'hover:bg-slate-500/10'
              }`}
              style={displayMode !== 'table' ? { color: 'var(--body-text)' } : undefined}
            >
              <List size={12} />
              {zh ? '紧凑列表' : 'Table'}
            </button>
          </div>
          {hasActiveFilter && (
            <button
              type="button"
              onClick={resetFilters}
              className="rounded border px-2 py-0.5 text-[10px] font-medium hover:border-cyan-500/50 hover:text-cyan-600"
              style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
            >
              {zh ? '重置筛选' : 'Reset'}
            </button>
          )}
        </div>
      </div>
      {groups.length === 0 ? (
        <div
          className="flex flex-1 flex-col items-center justify-center gap-2.5 rounded-xl border py-14 text-center"
          style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)' }}
        >
          <Search size={28} className="text-slate-400" />
          <div className="text-xs font-semibold" style={{ color: 'var(--heading-text)' }}> {zh ? '当前筛选条件下没有匹配的机房或机柜' : 'No matching rooms or racks'} </div>
          <button
            type="button"
            onClick={resetFilters}
            className="rounded-lg border px-3 py-1.5 text-xs font-semibold hover:border-cyan-500/50 hover:text-cyan-600"
            style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
          >
            {zh ? '重置筛选条件' : 'Reset Filters'}
          </button>
        </div>
      ) : displayMode === 'table' && isMobile ? (
        <div data-testid="room-rack-overview-mobile-list">
          <MobileCardList>
            {groups.flatMap((grp) =>
              grp.rows.flatMap((row) =>
                row.racks.map((rack) => {
                  const totalU = Math.max(1, rack.total_u || 42);
                  const pct = rack.u_utilization_pct != null && Number.isFinite(rack.u_utilization_pct)
                    ? Math.min(100, Number(rack.u_utilization_pct.toFixed(1)))
                    : Math.min(100, Math.round((rack.used_u / totalU) * 1000) / 10);
                  const isOffline = (rack.offline_device_count ?? 0) > 0 || rack.health_status === 'offline';
                  const isWarn = isRackAlerting(rack, layoutsByRackId[rack.id]) && !isOffline;
                  const statusText = !monitoringAllowed
                    ? (rack.device_count > 0 ? (zh ? '已上架' : 'Mounted') : (zh ? '空柜' : 'Empty'))
                    : isOffline ? (zh ? '离线/故障' : 'Offline') : isWarn ? (zh ? '告警' : 'Warn') : rack.device_count > 0 ? (zh ? '正常' : 'Healthy') : (zh ? '空柜' : 'Empty');
                  return (
                    <MobileCard
                      key={`mob-${rack.id}`}
                      title={rack.name}
                      subtitle={`${grp.locationName}${row.rowLabel ? ` · ${row.rowLabel}` : ''}`}
                      badge={<span className="rounded-full bg-slate-500/10 px-2 py-0.5 text-[10px] font-semibold">{statusText}</span>}
                      onClick={() => onOpenRack(rack.id)}
                      actions={
                        <button type="button" onClick={() => onOpenRack(rack.id)} className="min-h-[44px] w-full rounded-lg border border-blue-500/35 bg-blue-500/10 px-3 text-xs font-semibold text-blue-600 dark:text-blue-300">
                          {zh ? 'U位编排' : 'Edit U'}
                        </button>
                      }
                    >
                      <MobileCardField label={zh ? 'U位占用' : 'U Usage'} value={`${rack.used_u}/${totalU} (${pct}%)`} />
                      <MobileCardField label={zh ? '设备' : 'Devices'} value={rack.device_count} />
                      <MobileCardField label={zh ? '功耗' : 'Power'} value={monitoringAllowed && rack.power_used_watts > 0 ? `${(rack.power_used_watts / 1000).toFixed(2)} kW` : '—'} />
                    </MobileCard>
                  );
                }),
              ),
            )}
          </MobileCardList>
        </div>
      ) : displayMode === 'table' ? (
        <div className="overflow-x-auto rounded-xl border" style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)' }} >
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b text-[11px] font-semibold" style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)', color: 'var(--muted-text)', }} >
                <th className="px-3 py-2">{zh ? '机柜名称' : 'Rack'}</th>
                <th className="px-3 py-2">{zh ? '所属空间 / 机房' : 'Room / Space'}</th>
                <th className="px-3 py-2">{zh ? '列 / 区域' : 'Row / Area'}</th>
                <th className="px-3 py-2">{zh ? '形态' : 'Form'}</th>
                <th className="px-3 py-2">{zh ? 'U位占用' : 'U Usage'}</th>
                <th className="px-3 py-2">{zh ? '设备' : 'Devices'}</th>
                <th className="px-3 py-2">{zh ? '功耗' : 'Power'}</th>
                <th className="px-3 py-2">{zh ? '状态' : 'Health'}</th>
                <th className="px-3 py-2 text-right">{zh ? '操作' : 'Action'}</th>
              </tr>
            </thead>
            <tbody className="divide-y" style={{ borderColor: 'var(--card-border)' }}>
              {groups.flatMap((grp) =>
                grp.rows.flatMap((row) =>
                  row.racks.map((rack) => {
                    const totalU = Math.max(1, rack.total_u || 42);
                    const pct = rack.u_utilization_pct != null && Number.isFinite(rack.u_utilization_pct)
                      ? Math.min(100, Number(rack.u_utilization_pct.toFixed(1)))
                      : Math.min(100, Math.round((rack.used_u / totalU) * 1000) / 10);
                    const mountBadge = rack.mount_form ? MOUNT_FORM_BADGE[rack.mount_form] : undefined;
                    const isOffline = (rack.offline_device_count ?? 0) > 0 || rack.health_status === 'offline';
                    const isWarn = isRackAlerting(rack, layoutsByRackId[rack.id]) && !isOffline;
                    return (
                      <tr
                        key={`tbl-${rack.id}`}
                        onClick={() => onOpenRack(rack.id)}
                        className="cursor-pointer transition-colors hover:bg-blue-500/5"
                      >
                        <td className="px-3 py-2 font-semibold" style={{ color: 'var(--heading-text)' }}> {rack.name} </td>
                        <td className="px-3 py-2" style={{ color: 'var(--body-text)' }}>
                          {grp.locationName}
                          {grp.siteLabel ? (
                            <span className="ml-1.5 text-[10px]" style={{ color: 'var(--muted-text)' }}> ({grp.siteLabel}) </span>
                          ) : null}
                        </td>
                        <td className="px-3 py-2" style={{ color: 'var(--muted-text)' }}> {row.rowLabel} </td>
                        <td className="px-3 py-2">
                          <span className="rounded bg-slate-500/10 px-1.5 py-0.5 text-[10px] font-medium" style={{ color: 'var(--body-text)' }}>
                            {mountBadge ? (zh ? mountBadge.zh : mountBadge.en) : (zh ? '落地' : 'Floor')}
                            {rack.ip_rating ? ` · ${rack.ip_rating}` : ''}
                          </span>
                        </td>
                        <td className="px-3 py-2">
                          <div className="flex items-center gap-2">
                            <div className="h-1.5 w-20 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
                              <div
                                className={`h-full rounded-full ${
                                  pct >= 90 ? 'bg-rose-500' : pct >= 75 ? 'bg-amber-500' : 'bg-blue-600'
                                }`}
                                style={{ width: `${pct}%` }}
                              />
                            </div>
                            <span className="font-mono text-[11px]" style={{ color: 'var(--body-text)' }}> {rack.used_u}/{totalU} ({pct}%) </span>
                          </div>
                        </td>
                        <td className="px-3 py-2 font-mono text-[11px]" style={{ color: 'var(--body-text)' }}> {rack.device_count} </td>
                        <td className="px-3 py-2 font-mono text-[11px]" style={{ color: 'var(--muted-text)' }}>
                          {monitoringAllowed && rack.power_used_watts > 0 ? `${(rack.power_used_watts / 1000).toFixed(2)} kW` : '—'}
                        </td>
                        <td className="px-3 py-2">
                          <span
                            className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                              !monitoringAllowed
                                ? 'bg-slate-500/10 text-slate-500'
                                : isOffline
                                  ? 'bg-rose-500/15 text-rose-600 dark:text-rose-300'
                                  : isWarn
                                    ? 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
                                    : rack.device_count > 0
                                      ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                                      : 'bg-slate-500/10 text-slate-500'
                            }`}
                          >
                            <span
                              className={`h-1.5 w-1.5 rounded-full ${
                                !monitoringAllowed
                                  ? 'bg-slate-400'
                                  : isOffline
                                    ? 'bg-rose-500'
                                    : isWarn
                                      ? 'bg-amber-500'
                                      : rack.device_count > 0
                                        ? 'bg-emerald-500'
                                        : 'bg-slate-400'
                              }`}
                            />
                            {!monitoringAllowed
                              ? (rack.device_count > 0 ? (zh ? '已上架' : 'Mounted') : (zh ? '空柜' : 'Empty'))
                              : isOffline
                                ? (zh ? '离线/故障' : 'Offline')
                                : isWarn
                                  ? (zh ? '告警' : 'Warn')
                                  : rack.device_count > 0
                                    ? (zh ? '正常' : 'Healthy')
                                    : (zh ? '空柜' : 'Empty')}
                          </span>
                        </td>
                        <td className="px-3 py-2 text-right">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              onOpenRack(rack.id);
                            }}
                            className="rounded border border-blue-500/35 bg-blue-500/10 px-2 py-0.5 text-[11px] font-medium text-blue-600 hover:bg-blue-500/20 dark:text-blue-300"
                          >
                            {zh ? 'U位编排' : 'Edit U'}
                          </button>
                        </td>
                      </tr>
                    );
                  }),
                ),
              )}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="flex flex-col gap-2.5">
          {groups.map((grp, grpIdx) => {
            const grpRacksCount = grp.rows.reduce((sum, r) => sum + r.racks.length, 0);
            const grpUsedU = grp.rows.reduce((sum, r) => sum + r.usedU, 0);
            const grpTotalU = grp.rows.reduce((sum, r) => sum + r.totalU, 0);
            const grpPowerW = grp.rows.reduce((sum, r) => sum + r.powerW, 0);
            const hasMultipleRows = grp.rows.length > 1;
            const isExpanded = grpRacksCount > 0 && isGroupExpanded(grp.key);
            return (
              <div
                key={grp.key}
                className={`rounded-xl border border-l-[3px] transition-shadow ${
                  grpRacksCount > 0 ? 'border-l-blue-500 shadow-[0_1px_2px_rgba(15,23,42,0.04)]' : 'border-l-slate-300 dark:border-l-slate-700'
                }`}
                style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)' }}
              >
                {/* Clean single-row collapsible room header */}
                <div
                  className={`flex flex-wrap items-center justify-between gap-2 px-3.5 py-2 ${
                    isExpanded ? 'border-b rounded-t-xl' : 'rounded-xl'
                  }`}
                  style={{borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)',}}
                >
                  {grpRacksCount > 0 ? (
                    <button
                      type="button"
                      aria-expanded={isExpanded}
                      onClick={() =>
                        setRoomExpandedOverrides((prev) => ({
                          ...prev,
                          [grp.key]: !isExpanded,
                        }))
                      }
                      className="flex min-w-0 flex-1 flex-wrap items-center gap-2 text-left focus:outline-none"
                    >
                      {isExpanded ? (
                        <ChevronDown size={14} className="shrink-0" style={{ color: 'var(--muted-text)' }} />
                      ) : (
                        <ChevronRight size={14} className="shrink-0" style={{ color: 'var(--muted-text)' }} />
                      )}
                      <span className="rounded bg-blue-500/12 px-1.5 py-0.5 text-[10px] font-semibold text-blue-700 dark:text-blue-300"> {grp.typeLabel} </span>
                      <span className="text-xs font-bold text-slate-800 dark:text-slate-100"> {grp.locationName} </span>
                      {grp.siteLabel && grp.siteLabel !== grp.locationName && (
                        <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}> {grp.siteLabel} </span>
                      )}
                      <span className="text-[11px] font-mono" style={{ color: 'var(--muted-text)' }}>
                        {`· ${grpRacksCount}${zh ? '柜' : ' racks'} · ${grpUsedU}/${grpTotalU}${monitoringAllowed && grpPowerW > 0 ? ` · ${(grpPowerW / 1000).toFixed(1)}kW` : ''}`}
                      </span>
                    </button>
                  ) : (
                    <div className="flex flex-wrap items-center gap-2 min-w-0">
                      <span className="rounded bg-blue-500/12 px-1.5 py-0.5 text-[10px] font-semibold text-blue-700 dark:text-blue-300"> {grp.typeLabel} </span>
                      <span className="text-xs font-bold text-slate-800 dark:text-slate-100"> {grp.locationName} </span>
                      {grp.siteLabel && grp.siteLabel !== grp.locationName && (
                        <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}> {grp.siteLabel} </span>
                      )}
                      <span className="text-[11px] font-mono" style={{ color: 'var(--muted-text)' }}>
                        {`· ${zh ? '暂无机柜' : 'Empty'}`}
                      </span>
                    </div>
                  )}
                  <div className="flex items-center gap-1.5 shrink-0">
                    {grp.locationId && (
                      <>
                        <button
                          type="button"
                          onClick={() => onOpenFloorplan(grp.locationId)}
                          className="inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-medium hover:border-blue-500/50 hover:text-blue-600"
                          style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                        >
                          <MapIcon size={11} /> {zh ? '2D' : '2D'}
                        </button>
                        {onOpen3DRoom && (
                          <button
                            type="button"
                            onClick={() => onOpen3DRoom(grp.locationId)}
                            className="inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-medium hover:border-blue-500/50 hover:text-blue-600"
                            style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                          >
                            <Box size={11} /> {zh ? '3D' : '3D'}
                          </button>
                        )}
                      </>
                    )}
                    <button
                      type="button"
                      onClick={() => onNewRackInLocation(grp.locationId, grp.siteId)}
                      className="inline-flex items-center gap-0.5 rounded-md border border-blue-500/35 bg-blue-500/10 px-2 py-0.5 text-[11px] font-medium text-blue-600 hover:bg-blue-500/20 dark:text-blue-300"
                    >
                      <Plus size={11} /> {zh ? '机柜' : 'Rack'}
                    </button>
                  </div>
                </div>
                {/* Full-width rack elevation area (omitted when empty or collapsed!) */}
                {isExpanded && (
                  <div className="divide-y px-3.5" style={{ borderColor: 'var(--card-border)' }}>
                    {grp.rows.map((row, rowIdx) => (
                      <div key={row.rowKey} className="py-3">
                        {hasMultipleRows && (
                          <div className="mb-2 flex items-center gap-2 text-[11px] font-semibold text-slate-600 dark:text-slate-300">
                            <span>{row.rowLabel}</span>
                            <span className="font-mono text-[10px] font-normal" style={{ color: 'var(--muted-text)' }}>
                              {row.racks.length}{zh ? '柜' : ''} · {row.usedU}/{row.totalU}
                            </span>
                          </div>
                        )}
                        <div className="space-y-2">
                          <div className="flex flex-wrap items-stretch gap-2">
                            {(expandedRows[`${grp.key}:${row.rowLabel}`]
                              ? row.racks
                              : row.racks.slice(0, ROW_PREVIEW_LIMIT)
                            ).map((rack) => {
                        const totalU = Math.max(1, rack.total_u || 42);
                        const boxHeight = mountHeightPx(totalU);
                        const rackLayout = layoutsByRackId[rack.id];
                        const maxFreeU = computeMaxContiguousFreeU(totalU, rackLayout);
                        const freeU = rack.available_u ?? Math.max(0, totalU - rack.used_u);
                        const uDevices = (rackLayout?.devices || []).filter( (d) => (d.mount_kind || 'u_mount') === 'u_mount' && d.start_u != null, );
                        const sortedPreviewDevices = (rackLayout?.devices || []) .slice() .sort((a, b) => (b.start_u ?? 0) - (a.start_u ?? 0));
                        const mountBadge = rack.mount_form ? MOUNT_FORM_BADGE[rack.mount_form] : undefined;
                        const alerting = monitoringAllowed && isRackAlerting(rack, rackLayout);
                        const isOfflineAlert = monitoringAllowed && ((rack.offline_device_count ?? 0) > 0 || rack.health_status === 'offline');
                        const matchedDeviceLabel = matchedDeviceByRackId.get(rack.id);
                        const sameSiteLocations = locations.filter( (l) => !rack.site_id || l.site_id === rack.site_id, );
                        const isTopRow = grpIdx === 0 && rowIdx === 0;
                        const healthRing = matchedDeviceLabel
                          ? 'ring-2 ring-cyan-500'
                          : isOfflineAlert
                            ? 'ring-rose-500/60'
                            : alerting
                              ? 'ring-amber-500/50'
                              : 'ring-slate-900/10';
                        return (
                          <div
                            key={rack.id}
                            className="group/rack relative flex flex-col items-center text-center"
                            onMouseEnter={(e) => {
                              updatePopoverAlign(e.currentTarget);
                              setHoveredRackId(rack.id);
                            }}
                            onMouseLeave={() =>
                              setHoveredRackId((prev) => (prev === rack.id ? null : prev))
                            }
                          >
                            {/* Item 3: Hover Device Preview Popover (boundary-aware alignment) */}
                            {hoveredRackId === rack.id && movingRackId !== rack.id && (
                              <div
                                className={`pointer-events-none absolute z-30 w-56 rounded-lg border p-2.5 text-left shadow-xl ${popoverAlignClass} ${
                                  isTopRow ? 'top-full mt-2' : 'bottom-full mb-2'
                                }`}
                                style={{background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)',}}
                              >
                                <div className="flex items-center justify-between gap-2 border-b pb-1" style={{ borderColor: 'var(--card-border)' }}>
                                  <span className="truncate text-[11px] font-bold" style={{ color: 'var(--heading-text)' }}> {rack.name} </span>
                                  <span className="shrink-0 font-mono text-[10px]" style={{ color: 'var(--muted-text)' }}>
                                    {rack.used_u}/{totalU}
                                    {monitoringAllowed && rack.power_used_watts > 0 ? ` · ${rack.power_used_watts}W` : ''}
                                  </span>
                                </div>
                                <div className="mt-1 text-[10px] text-emerald-600 dark:text-emerald-400">
                                  {zh ? `剩余 ${freeU}` : `${freeU} free`}
                                  {maxFreeU !== null
                                    ? zh
                                      ? ` · 最大连续 ${maxFreeU}`
                                      : ` · Max contiguous ${maxFreeU}`
                                    : ''}
                                </div>
                                <div className="mt-1.5 space-y-1">
                                  {!rackLayout ? (
                                    <div className="text-[10px]" style={{ color: 'var(--muted-text)' }}>
                                      {rack.device_count > 0
                                        ? zh
                                          ? `${rack.device_count} 台设备（加载详情中…）`
                                          : `${rack.device_count} devices (loading…)`
                                        : zh
                                          ? '暂未上架设备'
                                          : 'No devices mounted'}
                                    </div>
                                  ) : sortedPreviewDevices.length === 0 ? (
                                    <div className="text-[10px]" style={{ color: 'var(--muted-text)' }}> {zh ? '暂未上架设备' : 'No devices mounted'} </div>
                                  ) : (
                                    <>
                                      {sortedPreviewDevices.slice(0, 6).map((dev, idx) => {
                                        const stackBadge = formatStackMemberBadge(dev.stack_member_number, dev.stack_member_role);
                                        const memberSn = dev.stack_member_sn || dev.serial_number;
                                        return (
                                          <div
                                            key={dev.id}
                                            className="flex flex-col gap-0.5 text-[10px]"
                                            title={[dev.name, stackBadge, memberSn ? `SN:${memberSn}` : '', dev.network_ip ? `IP:${dev.network_ip}` : ''].filter(Boolean).join(' · ')}
                                          >
                                            <div className="flex items-center gap-1.5">
                                              <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ backgroundColor: statusBarColor(dev, idx) }} />
                                              <span className="shrink-0 font-mono text-[9px]" style={{ color: 'var(--muted-text)' }}>
                                                {dev.start_u != null ? `U${dev.start_u}` : '0U'}
                                              </span>
                                              <span className="min-w-0 flex-1 truncate font-medium"> {dev.name} </span>
                                              {stackBadge && (
                                                <span className="shrink-0 rounded bg-indigo-500/15 px-1 font-mono text-[8.5px] font-bold text-indigo-600 dark:text-indigo-300">
                                                  {stackBadge}
                                                </span>
                                              )}
                                              {dev.network_ip && !stackBadge && (
                                                <span className="shrink-0 font-mono text-[9px]" style={{ color: 'var(--muted-text)' }}> {dev.network_ip} </span>
                                              )}
                                            </div>
                                            {stackBadge && (memberSn || dev.network_ip) && (
                                              <div className="flex items-center justify-between gap-1 pl-3 font-mono text-[8.5px]" style={{ color: 'var(--muted-text)' }}>
                                                <span className="truncate">{memberSn ? `SN:${memberSn}` : ''}</span>
                                                <span className="shrink-0">{dev.network_ip || ''}</span>
                                              </div>
                                            )}
                                          </div>
                                        );
                                      })}
                                      {sortedPreviewDevices.length > 6 && (
                                        <div className="pt-0.5 text-[9px]" style={{ color: 'var(--muted-text)' }}>
                                          {zh
                                            ? `+${sortedPreviewDevices.length - 6} 台更多设备`
                                            : `+${sortedPreviewDevices.length - 6} more`}
                                        </div>
                                      )}
                                    </>
                                  )}
                                </div>
                              </div>
                            )}
                            <button
                              type="button"
                              onClick={() => onOpenRack(rack.id)}
                              className={`flex h-full w-[86px] flex-col items-center justify-between rounded-lg border bg-white px-2 py-2 text-center shadow-[0_1px_2px_rgba(15,23,42,0.04)] transition-all hover:-translate-y-0.5 hover:border-blue-500/70 hover:shadow-md focus:outline-none dark:bg-slate-900/90 ${
                                matchedDeviceLabel
                                  ? 'border-cyan-500 ring-2 ring-cyan-500/40'
                                  : isOfflineAlert
                                    ? 'border-rose-500 ring-2 ring-rose-500/40 bg-rose-50/40 dark:bg-rose-950/20'
                                    : alerting
                                      ? 'border-amber-400 ring-1 ring-amber-400/50 bg-amber-50/30 dark:bg-amber-950/15'
                                      : rack.device_count === 0
                                        ? 'border-slate-200/80 opacity-65 hover:opacity-100 dark:border-slate-800'
                                        : 'border-slate-200/90 dark:border-slate-700/80'
                              }`}
                            >
                              {/* Compact high-density DCIM elevation */}
                              <div className="relative inline-flex flex-col items-center">
                                {alerting && (
                                  <span
                                    title={
                                      isOfflineAlert
                                        ? zh
                                          ? `${rack.offline_device_count || 1} 台设备离线/故障`
                                          : 'Offline/Fault device'
                                        : zh
                                          ? '存在告警或规划中设备'
                                          : 'Warning / Partial'
                                    }
                                    className={`pointer-events-none absolute -right-2.5 -top-1.5 z-10 inline-flex items-center gap-0.5 rounded-full px-1 py-0.5 text-[8px] font-bold text-white shadow ring-2 ring-white dark:ring-slate-900 ${
                                      isOfflineAlert ? 'bg-rose-500 animate-pulse' : 'bg-amber-500'
                                    }`}
                                  >
                                    <AlertTriangle size={8} />
                                    {rack.offline_device_count ? rack.offline_device_count : '!'}
                                  </span>
                                )}
                                {/* Brushed titanium-silver 42U cabinet chassis */}
                                <div
                                  style={{ height: `${boxHeight}px`, width: '48px' }}
                                  className={`relative overflow-hidden rounded-[4px] border border-slate-300 bg-gradient-to-b from-slate-50 via-slate-100/90 to-slate-200/75 shadow-[inset_0_1px_2px_rgba(255,255,255,0.9)] transition-colors group-hover/rack:border-blue-400 dark:border-slate-600 dark:from-slate-800 dark:via-slate-800 dark:to-slate-900 ring-1 ${healthRing}`}
                                >
                                  {/* Top crown status LED strip */}
                                  <div
                                    className={`pointer-events-none absolute inset-x-0 top-0 h-[3px] ${
                                      !monitoringAllowed
                                        ? 'bg-slate-300 dark:bg-slate-600'
                                        : isOfflineAlert
                                          ? 'bg-rose-500'
                                          : alerting
                                            ? 'bg-amber-400'
                                            : rack.device_count > 0
                                              ? 'bg-emerald-500'
                                              : 'bg-slate-300 dark:bg-slate-600'
                                    }`}
                                  />
                                  {/* Left & right titanium EIA-310 mounting rails */}
                                  <div className="pointer-events-none absolute bottom-0 left-0 top-[3px] w-[3px] bg-slate-300/80 dark:bg-slate-700/85" />
                                  <div className="pointer-events-none absolute bottom-0 right-0 top-[3px] w-[3px] bg-slate-300/80 dark:bg-slate-700/85" />
                                  {/* Airy U-bay guide lines */}
                                  <div
                                    className="pointer-events-none absolute bottom-0.5 left-[4px] right-[4px] top-1 opacity-55"
                                    style={{
                                      backgroundImage:
                                        'linear-gradient(to bottom, rgba(148,163,184,0.32) 1px, transparent 1px)',
                                      backgroundSize: `100% ${Math.max(3, boxHeight / Math.min(totalU, 21))}px`,
                                    }}
                                  />
                                  {/* Hydrated real device front-panel slices in refined cobalt/indigo tones */}
                                  {rackLayout ? (
                                    uDevices.map((dev, devIdx) => {
                                      const startU = Math.max(1, dev.start_u || 1);
                                      const hU = Math.max(1, dev.height_u || dev.u_height || 1);
                                      const bottomPct = ((startU - 1) / totalU) * 100;
                                      const heightPct = Math.max(4, (hU / totalU) * 100);
                                      const isRear = dev.position === 'rear';
                                      const statusColor = statusBarColor(dev, devIdx);
                                      const ledDotColor = statusColor === '#ef4444' ? '#fecdd3' : statusColor === '#f59e0b' ? '#fef08a' : '#6ee7b7';
                                      const plateBg =
                                        statusColor === '#ef4444'
                                          ? 'linear-gradient(180deg, #f43f5e 0%, #e11d48 100%)'
                                          : statusColor === '#f59e0b'
                                            ? 'linear-gradient(180deg, #f59e0b 0%, #d97706 100%)'
                                            : devIdx % 2 === 0
                                              ? 'linear-gradient(180deg, #3b82f6 0%, #2563eb 100%)'
                                              : 'linear-gradient(180deg, #60a5fa 0%, #3b82f6 100%)';
                                      return (
                                        <div
                                          key={dev.id}
                                          style={{
                                            bottom: `calc(${bottomPct}% + 1px)`,
                                            height: `calc(${Math.min(100 - bottomPct, heightPct)}% - 1.5px)`,
                                            background: plateBg,
                                            left: isRear ? '8px' : '4px',
                                            right: '4px',
                                          }}
                                          className="absolute flex items-center justify-between rounded-[1.5px] px-[2.5px] shadow-[inset_0_1px_0_rgba(255,255,255,0.35)]"
                                        >
                                          <span className="h-[2.5px] w-[2.5px] shrink-0 rounded-full" style={{ backgroundColor: ledDotColor }} />
                                          <span className="h-[1.5px] w-[42%] rounded-full bg-white/45" />
                                        </div>
                                      );
                                    })
                                  ) : rack.used_u > 0 ? (
                                    <div
                                      style={{
                                        height: `${Math.min(100, Math.round((rack.used_u / totalU) * 100))}%`,
                                      }}
                                      className="absolute bottom-1 left-[4px] right-[4px] rounded-[2px] bg-gradient-to-t from-blue-600/90 to-sky-400/85"
                                    />
                                  ) : null}
                                  {/* Top right U badge on hover */}
                                  <span className="pointer-events-none absolute right-0.5 top-1 rounded bg-slate-800/80 px-1 text-[8px] font-mono text-white opacity-0 transition-opacity group-hover/rack:opacity-100">
                                    {totalU}
                                  </span>
                                </div>
                                {/* Subtle titanium leveling feet */}
                                <div className="flex w-[36px] justify-between">
                                  <span className="h-[2.5px] w-[6px] rounded-b bg-slate-400/80 dark:bg-slate-500" />
                                  <span className="h-[2.5px] w-[6px] rounded-b bg-slate-400/80 dark:bg-slate-500" />
                                </div>
                              </div>
                              {/* Compact iconized rack footer: Name + U bar + Power */}
                              <div className="mt-1.5 w-full space-y-0.5">
                                <div className="flex items-center justify-center gap-0.5">
                                  <span className="truncate text-[10.5px] font-bold leading-tight text-slate-800 group-hover/rack:text-blue-600 dark:text-slate-100 dark:group-hover/rack:text-blue-400">
                                    {rack.name}
                                  </span>
                                  {mountBadge && (
                                    <span className="shrink-0 rounded bg-amber-500/15 px-1 text-[8px] font-semibold text-amber-700 dark:text-amber-300">
                                      {zh ? mountBadge.zh : mountBadge.en}
                                    </span>
                                  )}
                                </div>
                                <div className="flex items-center justify-between text-[8.5px] font-mono" style={{ color: 'var(--muted-text)' }}>
                                  <span>{rack.used_u}/{totalU}</span>
                                  <span>{rack.u_utilization_pct != null && Number.isFinite(rack.u_utilization_pct) ? Number(rack.u_utilization_pct.toFixed(1)) : Math.min(100, Math.round((rack.used_u / totalU) * 1000) / 10)}%</span>
                                </div>
                                <div className="h-[2.5px] w-full overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
                                  <div
                                    className={`h-full rounded-full ${
                                      rack.used_u / totalU >= 0.9
                                        ? 'bg-rose-500'
                                        : rack.used_u / totalU >= 0.75
                                          ? 'bg-amber-500'
                                          : rack.used_u > 0
                                            ? 'bg-blue-600'
                                            : 'bg-transparent'
                                    }`}
                                    style={{ width: `${Math.min(100, Math.round((rack.used_u / totalU) * 100))}%` }}
                                  />
                                </div>
                                <div className="flex h-[13px] items-center justify-center gap-0.5 text-[8.5px] font-mono leading-[13px]">
                                  {rack.power_used_watts > 0 ? (
                                    <span className="inline-flex items-center gap-0.5 font-medium text-slate-600 dark:text-slate-300">
                                      <Zap size={8} className="text-amber-500" />
                                      {(rack.power_used_watts / 1000).toFixed(1)}kW
                                    </span>
                                  ) : (
                                    <span className="text-slate-300 dark:text-slate-600">—</span>
                                  )}
                                </div>
                              </div>
                              {matchedDeviceLabel && (
                                <span className="mt-1 max-w-full truncate rounded bg-cyan-500/15 px-1.5 py-0.5 text-[9px] font-medium text-cyan-700 dark:text-cyan-300">
                                  {zh ? '命中' : 'Hit'}: {matchedDeviceLabel}
                                </span>
                              )}
                            </button>
                            {/* Item 4: Floating top-right "移至机房" micro-button on hover (zero dead space below card!) */}
                            {onMoveRackToLocation && (
                              <button
                                type="button"
                                title={zh ? '移至其他机房' : 'Move to another room'}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  updatePopoverAlign(e.currentTarget.closest('.group\\/rack') as HTMLElement | null);
                                  setMoveError('');
                                  setMovingRackId((prev) => (prev === rack.id ? null : rack.id));
                                }}
                                className={`absolute right-1.5 top-1.5 z-10 inline-flex h-5 w-5 items-center justify-center rounded-md border bg-white/95 shadow-sm transition-opacity hover:border-blue-500/60 hover:text-blue-600 dark:bg-slate-900/95 ${
                                  movingRackId === rack.id
                                    ? 'opacity-100 border-blue-500/60 text-blue-600'
                                    : 'opacity-0 group-hover/rack:opacity-100 focus:opacity-100'
                                }`}
                                style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
                              >
                                <ArrowRightLeft size={10} />
                              </button>
                            )}
                            {movingRackId === rack.id && onMoveRackToLocation && (
                              <div
                                onClick={(e) => e.stopPropagation()}
                                className={`absolute top-full z-40 mt-1 w-52 rounded-lg border p-2 text-left shadow-xl ${popoverAlignClass}`}
                                style={{background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)',}}
                              >
                                <div className="mb-1.5 flex items-center justify-between border-b pb-1" style={{ borderColor: 'var(--card-border)' }}>
                                  <span className="text-[10px] font-bold" style={{ color: 'var(--heading-text)' }}>
                                    {zh ? `移动 ${rack.name} 至` : `Move ${rack.name}`}
                                  </span>
                                  <button type="button" onClick={() => setMovingRackId(null)} className="rounded p-0.5 hover:bg-slate-500/15" >
                                    <X size={11} style={{ color: 'var(--muted-text)' }} />
                                  </button>
                                </div>
                                <div className="max-h-40 space-y-0.5 overflow-auto">
                                  {sameSiteLocations.map((loc) => {
                                    const isCurrent = rack.location_id === loc.id;
                                    const busy = moveSavingId === rack.id;
                                    return (
                                      <button
                                        key={loc.id}
                                        type="button"
                                        disabled={busy || isCurrent}
                                        onClick={() => void handleConfirmMove(rack, loc.id)}
                                        className={`flex w-full items-center justify-between rounded px-2 py-1 text-left text-[11px] transition-colors ${
                                          isCurrent
                                            ? 'bg-cyan-500/15 font-semibold text-cyan-700 dark:text-cyan-300'
                                            : 'hover:bg-slate-500/10'
                                        }`}
                                      >
                                        <span className="truncate">{loc.name}</span>
                                        {isCurrent && (
                                          <span className="shrink-0 text-[9px]">{zh ? '当前' : 'Current'}</span>
                                        )}
                                      </button>
                                    );
                                  })}
                                  {rack.location_id && (
                                    <button
                                      type="button"
                                      disabled={moveSavingId === rack.id}
                                      onClick={() => void handleConfirmMove(rack, '')}
                                      className="mt-1 flex w-full items-center rounded border-t px-2 py-1 text-left text-[10px] hover:bg-slate-500/10"
                                      style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
                                    >
                                      {zh ? '移回传统机房（取消空间绑定）' : 'Unbind from spatial room'}
                                    </button>
                                  )}
                                  {sameSiteLocations.length === 0 && (
                                    <div className="px-2 py-1 text-[10px]" style={{ color: 'var(--muted-text)' }}> {zh ? '当前站点暂无其他机房' : 'No other rooms in this site'} </div>
                                  )}
                                </div>
                                {moveError && (
                                  <p className="mt-1 text-[10px] text-rose-500">{moveError}</p>
                                )}
                              </div>
                            )}
                          </div>
                        );
                      })}
                      </div>
                      {row.racks.length > ROW_PREVIEW_LIMIT && (
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedRows((prev) => ({
                              ...prev,
                              [`${grp.key}:${row.rowLabel}`]: !prev[`${grp.key}:${row.rowLabel}`],
                            }))
                          }
                          className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11px] font-medium hover:border-blue-500/50 hover:text-blue-600"
                          style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                        >
                          {expandedRows[`${grp.key}:${row.rowLabel}`]
                            ? (zh ? `收起（仅显示前 ${ROW_PREVIEW_LIMIT} 柜）` : `Collapse to ${ROW_PREVIEW_LIMIT}`)
                            : (zh ? `展开其余 ${row.racks.length - ROW_PREVIEW_LIMIT} 柜（共 ${row.racks.length} 柜）` : `Show ${row.racks.length - ROW_PREVIEW_LIMIT} more (${row.racks.length} total)`)}
                        </button>
                      )}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
      {typeof serverTotal === 'number' && onPageChange && (serverTotal > pageSize || page > 1) && (
        <div
          className="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3 py-2 text-xs"
          style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)', color: 'var(--muted-text)' }}
        >
          <span>
            {zh
              ? `当前范围共 ${serverTotal} 台机柜 · 第 ${page} / ${Math.max(1, Math.ceil(serverTotal / pageSize))} 页`
              : `${serverTotal} racks in scope · Page ${page} / ${Math.max(1, Math.ceil(serverTotal / pageSize))}`}
          </span>
          <div className="flex items-center gap-2">
            {onPageSizeChange && (
              <label className="inline-flex items-center gap-1 text-[11px]">
                <span>{zh ? '每页' : 'Per page'}</span>
                <select
                  value={pageSize}
                  onChange={(e) => onPageSizeChange(Number(e.target.value) || 48)}
                  className="rounded border bg-transparent px-1.5 py-0.5 text-[11px]"
                  style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                >
                  {[24, 48, 100, 200].map((sz) => ( <option key={sz} value={sz}> {sz} {zh ? '柜' : ''} </option> ))}
                </select>
              </label>
            )}
            <button
              type="button"
              disabled={page <= 1 || loading}
              onClick={() => onPageChange(Math.max(1, page - 1))}
              className="rounded border px-2.5 py-1 text-[11px] font-medium hover:border-blue-500/50 hover:text-blue-600 disabled:opacity-40"
              style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
            >
              {zh ? '上一页' : 'Prev'}
            </button>
            <button
              type="button"
              disabled={page * pageSize >= serverTotal || loading}
              onClick={() => onPageChange(page + 1)}
              className="rounded border px-2.5 py-1 text-[11px] font-medium hover:border-blue-500/50 hover:text-blue-600 disabled:opacity-40"
              style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
            >
              {zh ? '下一页' : 'Next'}
            </button>
          </div>
        </div>
      )}
    </div>
  );
});

export default RoomRackOverview;

