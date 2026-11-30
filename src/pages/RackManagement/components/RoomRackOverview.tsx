import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Building2, LayoutGrid, Map as MapIcon, Plus, RefreshCw, Server } from 'lucide-react';
import { apiRequest } from '../../../api/http';
import type { RackDevice, RackLayout, RackSummary } from '../types';

export interface OverviewLocationOption {
  id: string;
  site_id: string;
  parent_id?: string | null;
  location_type: string;
  code: string;
  name: string;
}

export interface RoomRackOverviewProps {
  racks: RackSummary[];
  locations: OverviewLocationOption[];
  selectedLocationId: string;
  siteNameById: Map<string, string>;
  zh?: boolean;
  loading?: boolean;
  onOpenRack: (rackId: string) => void;
  onNewRackInLocation: (locationId?: string, siteId?: string) => void;
  onNewRoom: () => void;
  onOpenFloorplan: (locationId?: string) => void;
}

const LOCATION_TYPE_LABELS: Record<string, { zh: string; en: string }> = {
  campus: { zh: '园区', en: 'Campus' },
  building: { zh: '楼宇/车间', en: 'Building' },
  floor: { zh: '楼层', en: 'Floor' },
  server_room: { zh: '机房/设备间', en: 'Room' },
  telecom_closet: { zh: '弱电间', en: 'Closet' },
  workshop_zone: { zh: '车间工区', en: 'Workshop' },
  pillar_station: { zh: '车间立柱', en: 'Pillar' },
  outdoor_cabinet_site: { zh: '户外点位', en: 'Outdoor' },
};

const MOUNT_FORM_BADGE: Record<string, { zh: string; en: string }> = {
  wall_mount: { zh: '壁挂', en: 'Wall' },
  pillar_mount: { zh: '抱柱', en: 'Pillar' },
  outdoor_cabinet: { zh: '户外', en: 'Outdoor' },
};

function statusBarColor(device: RackDevice): string {
  const s = (device.status || '').toLowerCase();
  if (s === 'fault' || s === 'offline' || s === 'error') return '#ef4444';
  if (s === 'planned' || s === 'warning' || s === 'degraded') return '#eab308';
  return '#2d6a76';
}

function mountHeightPx(totalU: number): number {
  const safeU = Math.max(6, Math.min(52, totalU || 42));
  return Math.max(46, Math.min(132, Math.round(safeU * 2.75)));
}

export const RoomRackOverview: React.FC<RoomRackOverviewProps> = ({
  racks,
  locations,
  selectedLocationId,
  siteNameById,
  zh = true,
  loading = false,
  onOpenRack,
  onNewRackInLocation,
  onNewRoom,
  onOpenFloorplan,
}) => {
  const [layoutsByRackId, setLayoutsByRackId] = useState<Record<string, RackLayout>>({});
  const fetchedIdsRef = useRef<Set<string>>(new Set());

  // Lazily hydrate device U-slot bands for miniature rack thumbnails
  useEffect(() => {
    const missing = racks.filter((r) => !fetchedIdsRef.current.has(r.id)).slice(0, 48);
    if (missing.length === 0) return;

    let cancelled = false;
    for (const r of missing) {
      fetchedIdsRef.current.add(r.id);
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
              const ly = resp && typeof resp === 'object' && 'data' in resp && resp.data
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
    };

    void fetchBatch();
    return () => {
      cancelled = true;
    };
  }, [racks]);

  const locationById = useMemo(
    () => new Map(locations.map((loc) => [loc.id, loc])),
    [locations],
  );

  // Build grouped rows matching RackTables overview: Location -> Row/Area -> Racks
  const groups = useMemo(() => {
    interface RowBucket {
      rowKey: string;
      rowLabel: string;
      racks: RackSummary[];
    }
    interface LocationGroup {
      key: string;
      locationId?: string;
      siteId?: string;
      locationName: string;
      siteLabel: string;
      typeLabel: string;
      rows: RowBucket[];
    }

    const groupMap = new Map<string, LocationGroup>();

    const visibleRacks = selectedLocationId
      ? racks.filter((r) => r.location_id === selectedLocationId)
      : racks;

    for (const rack of visibleRacks) {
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
            ? (parentLoc ? `${parentLoc.name} · ${loc.name}` : loc.name)
            : siteLabel,
          siteLabel,
          typeLabel: locTypeMeta ? (zh ? locTypeMeta.zh : locTypeMeta.en) : (zh ? '传统机房' : 'Legacy'),
          rows: [],
        };
        groupMap.set(groupKey, grp);
      }

      const rowParts = [rack.floor, rack.room_name || rack.room, rack.row_name || rack.row]
        .map((v) => (v || '').trim())
        .filter((v) => v && v !== '—' && v !== '-');
      const rowLabel =
        rowParts.length > 0
          ? rowParts.join(' · ')
          : rack.mount_form && MOUNT_FORM_BADGE[rack.mount_form]
            ? (zh ? `${MOUNT_FORM_BADGE[rack.mount_form].zh}设备区` : `${MOUNT_FORM_BADGE[rack.mount_form].en} Zone`)
            : (zh ? '主设备区' : 'Main Row');

      let rowBucket = grp.rows.find((rb) => rb.rowLabel === rowLabel);
      if (!rowBucket) {
        rowBucket = { rowKey: `${groupKey}:${rowLabel}`, rowLabel, racks: [] };
        grp.rows.push(rowBucket);
      }
      rowBucket.racks.push(rack);
    }

    // Ensure created spatial locations (even empty ones) remain visible and actionable!
    const targetLocations = selectedLocationId
      ? locations.filter((l) => l.id === selectedLocationId)
      : locations;
    for (const loc of targetLocations) {
      const groupKey = `loc:${loc.id}`;
      if (groupMap.has(groupKey)) continue;
      const parentLoc = loc.parent_id ? locationById.get(loc.parent_id) : undefined;
      const locTypeMeta = LOCATION_TYPE_LABELS[loc.location_type];
      const siteLabel = siteNameById.get(loc.site_id) || loc.site_id;
      groupMap.set(groupKey, {
        key: groupKey,
        locationId: loc.id,
        siteId: loc.site_id,
        locationName: parentLoc ? `${parentLoc.name} · ${loc.name}` : loc.name,
        siteLabel,
        typeLabel: locTypeMeta ? (zh ? locTypeMeta.zh : locTypeMeta.en) : loc.location_type,
        rows: [
          {
            rowKey: `${groupKey}:empty`,
            rowLabel: zh ? '暂无机柜' : 'Empty Room',
            racks: [],
          },
        ],
      });
    }

    return Array.from(groupMap.values());
  }, [locationById, locations, racks, selectedLocationId, siteNameById, zh]);

  if (loading && racks.length === 0) {
    return (
      <div className="flex flex-1 items-center justify-center py-16 text-xs" style={{ color: 'var(--muted-text)' }}>
        <RefreshCw size={15} className="mr-2 animate-spin" />
        {zh ? '正在加载机房立面总览…' : 'Loading room elevation overview…'}
      </div>
    );
  }

  if (groups.length === 0) {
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
    <div className="flex flex-1 flex-col min-h-0 overflow-auto p-3">
      <div
        className="overflow-hidden rounded-xl border"
        style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)' }}
      >
        {/* RackTables-inspired header row */}
        <div
          className="grid grid-cols-[190px_160px_1fr] border-b text-[11px] font-bold uppercase tracking-wide"
          style={{
            borderColor: 'var(--card-border)',
            background: 'var(--app-hover-bg)',
            color: 'var(--muted-text)',
          }}
        >
          <div className="border-r px-3 py-2" style={{ borderColor: 'var(--card-border)' }}>
            {zh ? '机房 / 建筑 (Location)' : 'Location'}
          </div>
          <div className="border-r px-3 py-2" style={{ borderColor: 'var(--card-border)' }}>
            {zh ? '区域 / 排 (Row)' : 'Row / Area'}
          </div>
          <div className="flex items-center justify-between px-3 py-2">
            <span>{zh ? '机柜立面总览（点击机柜进入 U 位编辑）' : 'Racks (click to open U-slot layout)'}</span>
            <span className="font-normal normal-case text-[10px]">
              {zh ? '机柜高度按 U 数比例显示 · 色块为已上架设备' : 'Proportional by U · Bars indicate mounted devices'}
            </span>
          </div>
        </div>

        {/* Grouped Location -> Row -> Racks table body */}
        {groups.map((grp, grpIdx) =>
          grp.rows.map((row, rowIdx) => (
            <div
              key={row.rowKey}
              className="grid grid-cols-[190px_160px_1fr] border-b last:border-b-0"
              style={{
                borderColor: 'var(--card-border)',
                background: grpIdx % 2 === 1 ? 'rgba(148, 163, 184, 0.04)' : 'transparent',
              }}
            >
              {/* Location cell (shown on first row of group) */}
              <div
                className="flex flex-col justify-between gap-2 border-r px-3 py-3"
                style={{ borderColor: 'var(--card-border)' }}
              >
                {rowIdx === 0 ? (
                  <>
                    <div className="space-y-1">
                      <div className="flex items-center gap-1.5">
                        <span className="rounded bg-cyan-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-cyan-600 dark:text-cyan-400">
                          {grp.typeLabel}
                        </span>
                      </div>
                      <div className="text-xs font-bold leading-snug text-blue-600 dark:text-blue-400">
                        {grp.locationName}
                      </div>
                      {grp.siteLabel && grp.siteLabel !== grp.locationName && (
                        <div className="text-[10px]" style={{ color: 'var(--muted-text)' }}>
                          {grp.siteLabel}
                        </div>
                      )}
                    </div>
                    <div className="flex flex-wrap gap-1 pt-1">
                      <button
                        type="button"
                        onClick={() => onNewRackInLocation(grp.locationId, grp.siteId)}
                        className="inline-flex items-center gap-0.5 rounded border px-1.5 py-0.5 text-[10px] font-medium hover:border-cyan-500/50 hover:text-cyan-600"
                        style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                      >
                        <Plus size={10} /> {zh ? '加机柜' : 'Rack'}
                      </button>
                      {grp.locationId && (
                        <button
                          type="button"
                          onClick={() => onOpenFloorplan(grp.locationId)}
                          className="inline-flex items-center gap-0.5 rounded border px-1.5 py-0.5 text-[10px] font-medium hover:border-cyan-500/50 hover:text-cyan-600"
                          style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
                        >
                          <MapIcon size={10} /> {zh ? '2D平面' : 'Floorplan'}
                        </button>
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
                className="flex items-start border-r px-3 py-3 text-xs font-medium text-blue-600 dark:text-blue-400"
                style={{ borderColor: 'var(--card-border)' }}
              >
                {row.rowLabel}
              </div>

              {/* Miniature Rack Elevations cell */}
              <div className="px-4 py-3">
                {row.racks.length === 0 ? (
                  <div className="flex items-center gap-3 py-2 text-xs" style={{ color: 'var(--muted-text)' }}>
                    <span>{zh ? '该机房尚未添加机柜，' : 'No racks in this room yet.'}</span>
                    <button
                      type="button"
                      onClick={() => onNewRackInLocation(grp.locationId, grp.siteId)}
                      className="inline-flex items-center gap-1 rounded-md bg-cyan-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-cyan-700"
                    >
                      <Plus size={11} /> {zh ? '在此机房新建机柜' : 'Add Rack Here'}
                    </button>
                  </div>
                ) : (
                  <div className="flex flex-wrap items-end gap-5">
                    {row.racks.map((rack) => {
                      const totalU = Math.max(1, rack.total_u || 42);
                      const boxHeight = mountHeightPx(totalU);
                      const rackLayout = layoutsByRackId[rack.id];
                      const uDevices = (rackLayout?.devices || []).filter(
                        (d) => (d.mount_kind || 'u_mount') === 'u_mount' && d.start_u != null,
                      );
                      const mountBadge = rack.mount_form ? MOUNT_FORM_BADGE[rack.mount_form] : undefined;
                      const healthColor =
                        rack.health_status === 'offline'
                          ? 'ring-rose-500/60'
                          : rack.health_status === 'partial'
                            ? 'ring-amber-500/50'
                            : 'ring-slate-900/20';

                      return (
                        <button
                          key={rack.id}
                          type="button"
                          onClick={() => onOpenRack(rack.id)}
                          title={`${rack.name} · ${rack.used_u}/${rack.total_u}U (${rack.device_count} ${zh ? '台设备' : 'devices'})`}
                          className="group flex flex-col items-center text-center focus:outline-none"
                        >
                          {/* Rack miniature cabinet elevation */}
                          <div
                            style={{ height: `${boxHeight}px`, width: '54px' }}
                            className={`relative overflow-hidden rounded-sm border-2 border-slate-700 dark:border-slate-500 bg-[#86afb4] dark:bg-slate-800 shadow-sm transition-transform group-hover:-translate-y-0.5 group-hover:border-cyan-500 group-hover:shadow-md ring-1 ${healthColor}`}
                          >
                            {/* Faint horizontal U tick lines */}
                            <div
                              className="pointer-events-none absolute inset-0 opacity-20"
                              style={{
                                backgroundImage: 'linear-gradient(to bottom, rgba(15,23,42,0.45) 1px, transparent 1px)',
                                backgroundSize: `100% ${Math.max(2, boxHeight / Math.min(totalU, 24))}px`,
                              }}
                            />

                            {/* Actual device U bars if hydrated, otherwise proportional summary fill */}
                            {rackLayout ? (
                              uDevices.map((dev) => {
                                const startU = Math.max(1, dev.start_u || 1);
                                const hU = Math.max(1, dev.height_u || dev.u_height || 1);
                                const bottomPct = ((startU - 1) / totalU) * 100;
                                const heightPct = Math.max(3, (hU / totalU) * 100);
                                const isHalfLeft = dev.position === 'rear';
                                return (
                                  <div
                                    key={dev.id}
                                    style={{
                                      bottom: `${bottomPct}%`,
                                      height: `${Math.min(100 - bottomPct, heightPct)}%`,
                                      backgroundColor: statusBarColor(dev),
                                      left: isHalfLeft ? '4px' : '2px',
                                      right: '2px',
                                    }}
                                    className="absolute rounded-[1px] border border-slate-900/30"
                                  />
                                );
                              })
                            ) : rack.used_u > 0 ? (
                              <div
                                style={{
                                  height: `${Math.min(100, Math.round((rack.used_u / totalU) * 100))}%`,
                                }}
                                className="absolute bottom-0.5 left-0.5 right-0.5 rounded-[1px] bg-[#3b6e78]/85"
                              />
                            ) : null}

                            {/* Top right U badge inside tooltip hover */}
                            <span className="pointer-events-none absolute right-0.5 top-0.5 rounded bg-slate-950/65 px-1 text-[8px] font-mono text-white opacity-0 transition-opacity group-hover:opacity-100">
                              {totalU}U
                            </span>
                          </div>

                          {/* Rack name + concise ops meta below */}
                          <span className="mt-1.5 max-w-[92px] break-words text-[11px] font-semibold leading-tight text-blue-600 group-hover:text-cyan-600 dark:text-blue-400">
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
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            </div>
          )),
        )}
      </div>
    </div>
  );
};

export default RoomRackOverview;
