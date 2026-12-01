import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowRightLeft,
  Box,
  Building2,
  Map as MapIcon,
  Plus,
  RefreshCw,
  Search,
  Server,
  X,
} from 'lucide-react';
import { apiRequest } from '../../../api/http';
import {
  computeMaxContiguousFreeU,
  isIndustrialRack,
  isRackAlerting,
  LOCATION_TYPE_LABELS,
} from '../spatialTree';
import type { RackDevice, RackLayout, RackSummary } from '../types';

export interface OverviewLocationOption {
  id: string;
  site_id: string;
  parent_id?: string | null;
  location_type: string;
  code: string;
  name: string;
  revision?: number;
}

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
  return Math.max(46, Math.min(132, Math.round(safeU * 2.75)));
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
  ];
  return fields.some((val) => val && val.toLowerCase().includes(qLower));
}

export const RoomRackOverview: React.FC<RoomRackOverviewProps> = ({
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
  pageSize = 200,
  onPageChange,
  onServerKeywordChange,
  onOpenRack,
  onNewRackInLocation,
  onNewRoom,
  onOpenFloorplan,
  onOpen3DRoom,
  onMoveRackToLocation,
}) => {
  const [layoutsByRackId, setLayoutsByRackId] = useState<Record<string, RackLayout>>({});
  const fetchedIdsRef = useRef<Set<string>>(new Set());

  // Item 2: Compact top search & quick filters
  const [quickSearch, setQuickSearch] = useState('');
  const [onlyAlerts, setOnlyAlerts] = useState(false);
  const [hideEmptyRooms, setHideEmptyRooms] = useState(false);
  const [onlyIndustrial, setOnlyIndustrial] = useState(false);

  // Item 05: Propagate search keyword to server-side paged query (debounced) so racks beyond page 1 are always reachable.
  useEffect(() => {
    if (!onServerKeywordChange) return;
    const timer = window.setTimeout(() => {
      onServerKeywordChange(quickSearch.trim());
    }, 260);
    return () => window.clearTimeout(timer);
  }, [onServerKeywordChange, quickSearch]);

  // Item 3 & 4: Hover preview & inline Move Rack to Room state
  const [hoveredRackId, setHoveredRackId] = useState<string | null>(null);
  const [movingRackId, setMovingRackId] = useState<string | null>(null);
  const [moveSavingId, setMoveSavingId] = useState<string | null>(null);
  const [moveError, setMoveError] = useState('');

  // Lazily hydrate device U-slot bands & device lists for miniature rack thumbnails
  useEffect(() => {
    const missing = racks.filter((r) => !fetchedIdsRef.current.has(r.id)).slice(0, 48);
    if (missing.length === 0) return;

    let cancelled = false;
    let completed = false;
    const claimedIds = missing.map((r) => r.id);
    for (const id of claimedIds) {
      fetchedIdsRef.current.add(id);
    }

    const fetchBatch = async () => {
      const chunkSize = 6;
      for (let i = 0; i < missing.length; i += chunkSize) {
        if (cancelled) return;
        const slice = missing.slice(i, i + chunkSize);
        const results = await Promise.all(
          slice.map(async (rack) => {
            try {
              const resp = await apiRequest<{ data?: RackLayout } | RackLayout>(
                `/api/racks/${encodeURIComponent(rack.id)}/layout`,
              );
              const ly =
                resp && typeof resp === 'object' && 'data' in resp && resp.data
                  ? resp.data
                  : (resp as RackLayout);
              return ly && ly.id ? ([rack.id, ly] as const) : null;
            } catch {
              return null;
            }
          }),
        );
        if (cancelled) return;
        setLayoutsByRackId((prev) => {
          const next = { ...prev };
          let changed = false;
          for (const entry of results) {
            if (entry) {
              next[entry[0]] = entry[1];
              changed = true;
            }
          }
          return changed ? next : prev;
        });
      }
      completed = true;
    };

    void fetchBatch();
    return () => {
      cancelled = true;
      if (!completed) {
        for (const id of claimedIds) {
          fetchedIdsRef.current.delete(id);
        }
      }
    };
  }, [racks]);

  const locationById = useMemo(
    () => new Map(locations.map((loc) => [loc.id, loc])),
    [locations],
  );

  const hasActiveFilter =
    quickSearch.trim().length > 0 || onlyAlerts || hideEmptyRooms || onlyIndustrial;

  const resetFilters = () => {
    setQuickSearch('');
    setOnlyAlerts(false);
    setHideEmptyRooms(false);
    setOnlyIndustrial(false);
  };

  // Determine base scope before quick filters (hierarchical site / unassigned / location subtree)
  const { scopeRacks, scopeLocations } = useMemo(() => {
    if (unassignedOnlySiteId) {
      return {
        scopeRacks: racks.filter(
          (r) =>
            (r.site_id || r.datacenter || 'default') === unassignedOnlySiteId &&
            (!r.location_id || !locationById.has(r.location_id)),
        ),
        scopeLocations: [] as OverviewLocationOption[],
      };
    }
    if (selectedLocationIds && selectedLocationIds.size > 0) {
      return {
        scopeRacks: racks.filter((r) => r.location_id && selectedLocationIds.has(r.location_id)),
        scopeLocations: locations.filter((l) => selectedLocationIds.has(l.id)),
      };
    }
    if (selectedLocationId) {
      return {
        scopeRacks: racks.filter((r) => r.location_id === selectedLocationId),
        scopeLocations: locations.filter((l) => l.id === selectedLocationId),
      };
    }
    if (selectedSiteId) {
      return {
        scopeRacks: racks.filter(
          (r) => (r.site_id || r.datacenter || 'default') === selectedSiteId,
        ),
        scopeLocations: locations.filter((l) => l.site_id === selectedSiteId),
      };
    }
    return { scopeRacks: racks, scopeLocations: locations };
  }, [locationById, locations, racks, selectedLocationId, selectedLocationIds, selectedSiteId, unassignedOnlySiteId]);

  // Build grouped rows: Location -> Row/Area -> Racks, applying search & quick filters
  const { groups, matchedDeviceByRackId, visibleRackCount } = useMemo(() => {
    interface RowBucket {
      rowKey: string;
      rowLabel: string;
      racks: RackSummary[];
      usedU: number;
      totalU: number;
      powerW: number;
    }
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
        const siteLabel =
          rack.site_label ||
          (rack.site_id ? siteNameById.get(rack.site_id) : '') ||
          rack.datacenter ||
          '';
        const rackFields = [
          rack.name,
          rack.room_name,
          rack.room,
          rack.floor,
          rack.row_name,
          rack.row,
          loc?.name,
          siteLabel,
        ];
        const rackTextHit = rackFields.some((f) => f && f.toLowerCase().includes(qLower));
        const matchedDev = ly?.devices?.find((dev) => deviceMatchesQuery(dev, qLower));
        if (matchedDev) {
          matchedDevMap.set(
            rack.id,
            matchedDev.start_u != null
              ? `${matchedDev.name} (U${matchedDev.start_u})`
              : matchedDev.name,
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
      const siteLabel =
        rack.site_label ||
        (rack.site_id ? siteNameById.get(rack.site_id) : '') ||
        rack.datacenter ||
        (zh ? '默认站点' : 'Default Site');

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
          typeLabel: locTypeMeta ? (zh ? locTypeMeta.zh : locTypeMeta.en) : zh ? '传统机房' : 'Legacy',
          rows: [],
        };
        groupMap.set(groupKey, grp);
      }

      const rowParts = [rack.floor, rack.room_name || rack.room, rack.row_name || rack.row]
        .map((v) => (v || '').trim())
        .filter((v) => v && v !== '—' && v !== '-');
      const rawRowLabel =
        rowParts.length > 0
          ? rowParts.join(' · ')
          : rack.mount_form && MOUNT_FORM_BADGE[rack.mount_form]
            ? zh
              ? `${MOUNT_FORM_BADGE[rack.mount_form].zh}设备区`
              : `${MOUNT_FORM_BADGE[rack.mount_form].en} Zone`
            : zh
              ? '主设备区'
              : 'Main Row';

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

    return {
      groups: Array.from(groupMap.values()),
      matchedDeviceByRackId: matchedDevMap,
      visibleRackCount: filteredRacks.length,
    };
  }, [
    hideEmptyRooms,
    layoutsByRackId,
    locationById,
    onlyAlerts,
    onlyIndustrial,
    quickSearch,
    scopeLocations,
    scopeRacks,
    siteNameById,
    zh,
  ]);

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
        <div className="text-sm font-semibold" style={{ color: 'var(--heading-text)' }}>
          {zh ? '暂未创建机房或机柜' : 'No rooms or racks yet'}
        </div>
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
      <div
        className="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3 py-2"
        style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)' }}
      >
        <div className="flex flex-wrap items-center gap-2">
          <div
            className="flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs"
            style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' }}
          >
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
              <button
                type="button"
                onClick={() => setQuickSearch('')}
                title={zh ? '清空搜索' : 'Clear search'}
                className="rounded p-0.5 hover:bg-slate-500/15"
              >
                <X size={12} style={{ color: 'var(--muted-text)' }} />
              </button>
            )}
          </div>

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

        <div className="flex items-center gap-2 text-[11px]" style={{ color: 'var(--muted-text)' }}>
          <span>
            {zh ? `显示 ${groups.length} 个空间 · ${visibleRackCount} 个机柜` : `${groups.length} spaces · ${visibleRackCount} racks`}
          </span>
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
          <div className="text-xs font-semibold" style={{ color: 'var(--heading-text)' }}>
            {zh ? '当前筛选条件下没有匹配的机房或机柜' : 'No matching rooms or racks'}
          </div>
          <button
            type="button"
            onClick={resetFilters}
            className="rounded-lg border px-3 py-1.5 text-xs font-semibold hover:border-cyan-500/50 hover:text-cyan-600"
            style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
          >
            {zh ? '重置筛选条件' : 'Reset Filters'}
          </button>
        </div>
      ) : (
        <div
          className="rounded-xl border"
          style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)' }}
        >
          {/* RackTables-inspired header row */}
          <div
            className="grid grid-cols-[180px_112px_minmax(220px,1fr)] rounded-t-xl border-b text-[11px] font-bold tracking-wide"
            style={{
              borderColor: 'var(--card-border)',
              background: 'var(--app-hover-bg)',
              color: 'var(--muted-text)',
            }}
          >
            <div className="border-r px-3 py-2" style={{ borderColor: 'var(--card-border)' }}>
              {zh ? '机房 / 建筑' : 'Location'}
            </div>
            <div className="border-r px-3 py-2" style={{ borderColor: 'var(--card-border)' }}>
              {zh ? '房间 / 区域' : 'Row / Area'}
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
              <span>{zh ? '机柜立面总览（悬停看设备，点击进 U 位编排）' : 'Racks (hover for devices, click to edit U-slots)'}</span>
              <span className="font-normal text-[10px]">
                {zh ? '蓝=在运 · 琥珀=规划/告警 · 红=离线故障' : 'Blue=Active · Amber=Planned · Red=Fault'}
              </span>
            </div>
          </div>

          {/* Grouped Location -> Row -> Racks table body */}
          {groups.map((grp, grpIdx) =>
            grp.rows.map((row, rowIdx) => (
              <div
                key={row.rowKey}
                className="grid grid-cols-[180px_112px_minmax(220px,1fr)] border-b last:border-b-0"
                style={{
                  borderColor: 'var(--card-border)',
                  background: grpIdx % 2 === 1 ? 'rgba(148, 163, 184, 0.04)' : 'transparent',
                }}
              >
                {/* Location cell (shown on first row of group) */}
                <div
                  className={`flex flex-col justify-between border-r px-2.5 ${
                    row.racks.length === 0 ? 'gap-1.5 py-2' : 'gap-2.5 py-3.5'
                  }`}
                  style={{ borderColor: 'var(--card-border)' }}
                >
                  {rowIdx === 0 ? (
                    <>
                      <div className="space-y-1">
                        <div className="flex items-center gap-1.5">
                          <span className="rounded bg-cyan-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-cyan-700 dark:text-cyan-300">
                            {grp.typeLabel}
                          </span>
                        </div>
                        <div className="text-xs font-bold leading-snug text-slate-800 dark:text-slate-100">
                          {grp.locationName}
                        </div>
                        {grp.siteLabel && grp.siteLabel !== grp.locationName && (
                          <div className="text-[10px]" style={{ color: 'var(--muted-text)' }}>
                            {grp.siteLabel}
                          </div>
                        )}
                      </div>
                      <div className="flex flex-wrap gap-1 pt-0.5">
                        <button
                          type="button"
                          onClick={() => onNewRackInLocation(grp.locationId, grp.siteId)}
                          className="inline-flex shrink-0 whitespace-nowrap items-center gap-0.5 rounded border px-1.5 py-1 text-[10px] font-medium hover:border-cyan-500/50 hover:text-cyan-600"
                          style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                        >
                          <Plus size={10} /> {zh ? '加机柜' : 'Rack'}
                        </button>
                        {grp.locationId && (
                          <>
                            <button
                              type="button"
                              onClick={() => onOpenFloorplan(grp.locationId)}
                              className="inline-flex shrink-0 whitespace-nowrap items-center gap-0.5 rounded border px-1.5 py-1 text-[10px] font-medium hover:border-cyan-500/50 hover:text-cyan-600"
                              style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                            >
                              <MapIcon size={10} /> {zh ? '2D平面' : '2D'}
                            </button>
                            {onOpen3DRoom && (
                              <button
                                type="button"
                                onClick={() => onOpen3DRoom(grp.locationId)}
                                className="inline-flex shrink-0 whitespace-nowrap items-center gap-0.5 rounded border px-1.5 py-1 text-[10px] font-medium hover:border-cyan-500/50 hover:text-cyan-600"
                                style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                              >
                                <Box size={10} /> {zh ? '3D机房' : '3D'}
                              </button>
                            )}
                          </>
                        )}
                      </div>
                    </>
                  ) : (
                    <span className="text-[10px]" style={{ color: 'var(--muted-text)' }}>
                      ↳ {grp.locationName}
                    </span>
                  )}
                </div>

                {/* Row / Zone cell */}
                <div
                  className={`flex flex-col justify-start gap-1 border-r px-3 ${
                    row.racks.length === 0 ? 'py-2' : 'py-3.5'
                  }`}
                  style={{ borderColor: 'var(--card-border)' }}
                >
                  <div className="text-xs font-medium text-slate-700 dark:text-slate-200">
                    {row.rowLabel}
                  </div>
                  {row.racks.length > 0 && (
                    <div className="text-[10px] leading-snug" style={{ color: 'var(--muted-text)' }}>
                      {row.racks.length} {zh ? '柜' : 'racks'} · {row.usedU}/{row.totalU}U
                      {row.powerW > 0 ? ` · ${row.powerW}W` : ''}
                    </div>
                  )}
                </div>

                {/* Miniature Rack Elevations cell */}
                <div className={`px-4 ${row.racks.length === 0 ? 'py-2 flex items-center' : 'py-3.5'}`}>
                  {row.racks.length === 0 ? (
                    <div className="flex flex-wrap items-center gap-2.5 text-xs" style={{ color: 'var(--muted-text)' }}>
                      <span>{zh ? '该空间暂无机柜' : 'No racks in this space yet.'}</span>
                      <button
                        type="button"
                        onClick={() => onNewRackInLocation(grp.locationId, grp.siteId)}
                        className="inline-flex shrink-0 whitespace-nowrap items-center gap-1 rounded border border-cyan-500/40 bg-cyan-500/10 px-2.5 py-1 text-[11px] font-medium text-cyan-700 hover:bg-cyan-500/20 dark:text-cyan-300"
                      >
                        <Plus size={11} /> {zh ? '在此新建机柜' : 'Add Rack'}
                      </button>
                    </div>
                  ) : (
                    <div className="flex flex-wrap items-end gap-5">
                      {row.racks.map((rack) => {
                        const totalU = Math.max(1, rack.total_u || 42);
                        const boxHeight = mountHeightPx(totalU);
                        const rackLayout = layoutsByRackId[rack.id];
                        const maxFreeU = computeMaxContiguousFreeU(totalU, rackLayout);
                        const freeU = rack.available_u ?? Math.max(0, totalU - rack.used_u);
                        const uDevices = (rackLayout?.devices || []).filter(
                          (d) => (d.mount_kind || 'u_mount') === 'u_mount' && d.start_u != null,
                        );
                        const sortedPreviewDevices = (rackLayout?.devices || [])
                          .slice()
                          .sort((a, b) => (b.start_u ?? 0) - (a.start_u ?? 0));
                        const mountBadge = rack.mount_form ? MOUNT_FORM_BADGE[rack.mount_form] : undefined;
                        const alerting = isRackAlerting(rack, rackLayout);
                        const isOfflineAlert =
                          (rack.offline_device_count ?? 0) > 0 || rack.health_status === 'offline';
                        const matchedDeviceLabel = matchedDeviceByRackId.get(rack.id);
                        const sameSiteLocations = locations.filter(
                          (l) => !rack.site_id || l.site_id === rack.site_id,
                        );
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
                            onMouseEnter={() => setHoveredRackId(rack.id)}
                            onMouseLeave={() =>
                              setHoveredRackId((prev) => (prev === rack.id ? null : prev))
                            }
                          >
                            {/* Item 3: Hover Device Preview Popover */}
                            {hoveredRackId === rack.id && movingRackId !== rack.id && (
                              <div
                                className={`pointer-events-none absolute left-1/2 z-30 w-56 -translate-x-1/2 rounded-lg border p-2.5 text-left shadow-xl ${
                                  isTopRow ? 'top-full mt-2' : 'bottom-full mb-2'
                                }`}
                                style={{
                                  background: 'var(--card-bg)',
                                  borderColor: 'var(--card-border)',
                                  color: 'var(--body-text)',
                                }}
                              >
                                <div className="flex items-center justify-between gap-2 border-b pb-1" style={{ borderColor: 'var(--card-border)' }}>
                                  <span className="truncate text-[11px] font-bold" style={{ color: 'var(--heading-text)' }}>
                                    {rack.name}
                                  </span>
                                  <span className="shrink-0 font-mono text-[10px]" style={{ color: 'var(--muted-text)' }}>
                                    {rack.used_u}/{totalU}U
                                    {rack.power_used_watts > 0 ? ` · ${rack.power_used_watts}W` : ''}
                                  </span>
                                </div>
                                <div className="mt-1 text-[10px] text-emerald-600 dark:text-emerald-400">
                                  {zh ? `剩余 ${freeU}U` : `${freeU}U free`}
                                  {maxFreeU !== null
                                    ? zh
                                      ? ` · 最大连续 ${maxFreeU}U`
                                      : ` · Max contiguous ${maxFreeU}U`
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
                                    <div className="text-[10px]" style={{ color: 'var(--muted-text)' }}>
                                      {zh ? '暂未上架设备' : 'No devices mounted'}
                                    </div>
                                  ) : (
                                    <>
                                      {sortedPreviewDevices.slice(0, 6).map((dev, idx) => (
                                        <div key={dev.id} className="flex items-center gap-1.5 text-[10px]">
                                          <span
                                            className="h-1.5 w-1.5 shrink-0 rounded-full"
                                            style={{ backgroundColor: statusBarColor(dev, idx) }}
                                          />
                                          <span className="shrink-0 font-mono text-[9px]" style={{ color: 'var(--muted-text)' }}>
                                            {dev.start_u != null ? `U${dev.start_u}` : '0U'}
                                          </span>
                                          <span className="min-w-0 flex-1 truncate font-medium">
                                            {dev.name}
                                          </span>
                                          {dev.network_ip && (
                                            <span className="shrink-0 font-mono text-[9px]" style={{ color: 'var(--muted-text)' }}>
                                              {dev.network_ip}
                                            </span>
                                          )}
                                        </div>
                                      ))}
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
                              className="flex flex-col items-center text-center focus:outline-none"
                            >
                              {/* Outer wrapper allows alert dot outside overflow-hidden chassis */}
                              <div className="relative inline-block">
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
                                    className={`pointer-events-none absolute -right-1 -top-1 z-10 h-2.5 w-2.5 rounded-full ring-2 ring-white dark:ring-slate-900 ${
                                      isOfflineAlert ? 'bg-rose-500' : 'bg-amber-500'
                                    }`}
                                  />
                                )}

                                {/* Rack miniature cabinet elevation */}
                                <div
                                  style={{ height: `${boxHeight}px`, width: '56px' }}
                                  className={`relative overflow-hidden rounded border-2 border-slate-400 dark:border-slate-500 bg-slate-50 dark:bg-slate-900 shadow-sm transition-all group-hover/rack:-translate-y-0.5 group-hover/rack:border-cyan-500 group-hover/rack:shadow-md ring-1 ${healthRing}`}
                                >
                                  {/* Top chassis cap & subtle mounting rails */}
                                  <div className="pointer-events-none absolute inset-x-0 top-0 h-[3px] bg-slate-500 dark:bg-slate-400" />
                                  <div
                                    className="pointer-events-none absolute inset-x-1 bottom-0.5 top-1 opacity-20"
                                    style={{
                                      backgroundImage:
                                        'linear-gradient(to bottom, rgba(100,116,139,0.55) 1px, transparent 1px)',
                                      backgroundSize: `100% ${Math.max(2, boxHeight / Math.min(totalU, 24))}px`,
                                    }}
                                  />

                                  {/* Actual device U bars if hydrated, otherwise proportional summary fill */}
                                  {rackLayout ? (
                                    uDevices.map((dev, devIdx) => {
                                      const startU = Math.max(1, dev.start_u || 1);
                                      const hU = Math.max(1, dev.height_u || dev.u_height || 1);
                                      const bottomPct = ((startU - 1) / totalU) * 100;
                                      const heightPct = Math.max(3.5, (hU / totalU) * 100);
                                      const isHalfLeft = dev.position === 'rear';
                                      return (
                                        <div
                                          key={dev.id}
                                          style={{
                                            bottom: `calc(${bottomPct}% + 1px)`,
                                            height: `calc(${Math.min(100 - bottomPct, heightPct)}% - 1px)`,
                                            backgroundColor: statusBarColor(dev, devIdx),
                                            left: isHalfLeft ? '6px' : '3px',
                                            right: '3px',
                                          }}
                                          className="absolute rounded-[1px] shadow-[inset_0_1px_0_rgba(255,255,255,0.28)]"
                                        />
                                      );
                                    })
                                  ) : rack.used_u > 0 ? (
                                    <div
                                      style={{
                                        height: `${Math.min(100, Math.round((rack.used_u / totalU) * 100))}%`,
                                      }}
                                      className="absolute bottom-1 left-1 right-1 rounded-[1px] bg-sky-600/80"
                                    />
                                  ) : null}

                                  {/* Top right U badge inside hover */}
                                  <span className="pointer-events-none absolute right-0.5 top-1 rounded bg-slate-900/75 px-1 text-[8px] font-mono text-white opacity-0 transition-opacity group-hover/rack:opacity-100">
                                    {totalU}U
                                  </span>
                                </div>
                              </div>

                              {/* Rack name + concise ops meta below */}
                              <span className="mt-1.5 max-w-[92px] break-words text-[11px] font-semibold leading-tight text-slate-800 group-hover/rack:text-cyan-600 dark:text-slate-100 dark:group-hover/rack:text-cyan-400">
                                {rack.name}
                              </span>
                              <span className="mt-0.5 flex items-center gap-1 text-[9px]" style={{ color: 'var(--muted-text)' }}>
                                <Server size={9} className="inline shrink-0" />
                                {rack.used_u}/{totalU}U
                                {mountBadge && (
                                  <span className="rounded bg-amber-500/15 px-1 text-amber-600 dark:text-amber-400">
                                    {zh ? mountBadge.zh : mountBadge.en}
                                  </span>
                                )}
                              </span>
                              {matchedDeviceLabel && (
                                <span className="mt-0.5 max-w-[110px] truncate rounded bg-cyan-500/15 px-1.5 py-0.5 text-[9px] font-medium text-cyan-700 dark:text-cyan-300">
                                  {zh ? '命中' : 'Hit'}: {matchedDeviceLabel}
                                </span>
                              )}
                            </button>

                            {/* Item 4: One-click "移至机房" button & inline same-site selector */}
                            {onMoveRackToLocation && (
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setMoveError('');
                                  setMovingRackId((prev) => (prev === rack.id ? null : rack.id));
                                }}
                                className={`mt-1 inline-flex items-center gap-0.5 rounded border px-1.5 py-0.5 text-[9px] font-medium transition-opacity hover:border-cyan-500/50 hover:text-cyan-600 ${
                                  movingRackId === rack.id
                                    ? 'opacity-100 border-cyan-500/60 text-cyan-600'
                                    : 'opacity-0 group-hover/rack:opacity-100 focus:opacity-100'
                                }`}
                                style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                              >
                                <ArrowRightLeft size={9} /> {zh ? '移至机房' : 'Move'}
                              </button>
                            )}

                            {movingRackId === rack.id && onMoveRackToLocation && (
                              <div
                                onClick={(e) => e.stopPropagation()}
                                className="absolute left-1/2 top-full z-40 mt-1 w-52 -translate-x-1/2 rounded-lg border p-2 text-left shadow-xl"
                                style={{
                                  background: 'var(--card-bg)',
                                  borderColor: 'var(--card-border)',
                                  color: 'var(--body-text)',
                                }}
                              >
                                <div className="mb-1.5 flex items-center justify-between border-b pb-1" style={{ borderColor: 'var(--card-border)' }}>
                                  <span className="text-[10px] font-bold" style={{ color: 'var(--heading-text)' }}>
                                    {zh ? `移动 ${rack.name} 至` : `Move ${rack.name}`}
                                  </span>
                                  <button
                                    type="button"
                                    onClick={() => setMovingRackId(null)}
                                    className="rounded p-0.5 hover:bg-slate-500/15"
                                  >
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
                                    <div className="px-2 py-1 text-[10px]" style={{ color: 'var(--muted-text)' }}>
                                      {zh ? '当前站点暂无其他机房' : 'No other rooms in this site'}
                                    </div>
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
                  )}
                </div>
              </div>
            )),
          )}
        </div>
      )}

      {typeof serverTotal === 'number' && onPageChange && serverTotal > pageSize && (
        <div
          className="flex items-center justify-between rounded-xl border px-3 py-2 text-xs"
          style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)', color: 'var(--muted-text)' }}
        >
          <span>
            {zh
              ? `当前范围共 ${serverTotal} 台机柜 · 第 ${page} / ${Math.max(1, Math.ceil(serverTotal / pageSize))} 页`
              : `${serverTotal} racks in scope · Page ${page} / ${Math.max(1, Math.ceil(serverTotal / pageSize))}`}
          </span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={page <= 1 || loading}
              onClick={() => onPageChange(Math.max(1, page - 1))}
              className="rounded border px-2.5 py-1 text-[11px] font-medium hover:border-cyan-500/50 hover:text-cyan-600 disabled:opacity-40"
              style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
            >
              {zh ? '上一页' : 'Prev'}
            </button>
            <button
              type="button"
              disabled={page * pageSize >= serverTotal || loading}
              onClick={() => onPageChange(page + 1)}
              className="rounded border px-2.5 py-1 text-[11px] font-medium hover:border-cyan-500/50 hover:text-cyan-600 disabled:opacity-40"
              style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
            >
              {zh ? '下一页' : 'Next'}
            </button>
          </div>
        </div>
      )}
    </div>
  );
};

export default RoomRackOverview;
