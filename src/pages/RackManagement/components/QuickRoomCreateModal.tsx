import React, { useEffect, useMemo, useState } from 'react';
import { Building2, Check, Layers, Plus, Server, Sparkles, X } from 'lucide-react';
import { apiRequest } from '../../../api/http';

export interface QuickRoomSiteOption {
  id: string;
  site_name?: string;
  site_code?: string;
}

export interface QuickRoomLocationOption {
  id: string;
  site_id: string;
  parent_id?: string | null;
  location_type: string;
  name: string;
}

export interface QuickRoomCreatedResult {
  site: { id: string; site_name?: string; site_code?: string };
  building: { id: string; name: string };
  floor: { id: string; name: string };
  room: { id: string; name: string; site_id: string; plan?: { id: string } };
  plan: { id: string; width_m: number; depth_m: number };
  racks: Array<{ id: string; name: string }>;
  created_site?: boolean;
}

export interface QuickRoomCreateModalProps {
  open: boolean;
  zh: boolean;
  sites: QuickRoomSiteOption[];
  locations?: QuickRoomLocationOption[];
  defaultSiteId?: string;
  onClose: () => void;
  onCreated: (result: QuickRoomCreatedResult) => void;
}

type PresetId = 'standard' | 'closet' | 'empty' | 'custom';

interface RoomPreset {
  id: PresetId;
  titleZh: string;
  titleEn: string;
  descZh: string;
  descEn: string;
  width_m: number;
  depth_m: number;
  rack_count: number;
  rack_rows: number;
  rack_total_u: number;
  location_type: 'server_room' | 'telecom_closet';
}

const ROOM_PRESETS: readonly RoomPreset[] = [
  {
    id: 'standard',
    titleZh: '标准双排机房',
    titleEn: 'Standard Dual-Row Hall',
    descZh: '16×12m · 自动生成 2 排 12 台 42U 机柜并排布冷通道',
    descEn: '16×12m · Auto-generates 2 rows × 6 (12) 42U racks',
    width_m: 16,
    depth_m: 12,
    rack_count: 12,
    rack_rows: 2,
    rack_total_u: 42,
    location_type: 'server_room',
  },
  {
    id: 'closet',
    titleZh: '小型弱电间',
    titleEn: 'Small Telecom Closet',
    descZh: '6×5m · 自动生成 2 台 42U 机柜',
    descEn: '6×5m · Auto-generates 2 × 42U racks',
    width_m: 6,
    depth_m: 5,
    rack_count: 2,
    rack_rows: 1,
    rack_total_u: 42,
    location_type: 'telecom_closet',
  },
  {
    id: 'empty',
    titleZh: '空白机房',
    titleEn: 'Empty Server Room',
    descZh: '16×12m · 仅创建机房与 2D 平面，稍后手动摆放',
    descEn: '16×12m · Empty 2D floorplan ready for manual layout',
    width_m: 16,
    depth_m: 12,
    rack_count: 0,
    rack_rows: 1,
    rack_total_u: 42,
    location_type: 'server_room',
  },
  {
    id: 'custom',
    titleZh: '自定义规格',
    titleEn: 'Custom Spec',
    descZh: '自由设置长宽尺寸、机柜数量、排数与编号前缀',
    descEn: 'Customize dimensions, rack count, rows, and prefix',
    width_m: 20,
    depth_m: 14,
    rack_count: 8,
    rack_rows: 2,
    rack_total_u: 42,
    location_type: 'server_room',
  },
];

const parseFloorNumber = (name: string): { num: number | null; style: 'F' | 'prefixF' | '楼' | '层' } => {
  const s = name.trim();
  const mSuffixF = s.match(/^(-?\d+)\s*[Ff]$/);
  if (mSuffixF) return { num: Number(mSuffixF[1]), style: 'F' };
  const mPrefixF = s.match(/^[FfLl]\s*(-?\d+)$/);
  if (mPrefixF) return { num: Number(mPrefixF[1]), style: 'prefixF' };
  const mZhLou = s.match(/^(-?\d+)\s*楼$/);
  if (mZhLou) return { num: Number(mZhLou[1]), style: '楼' };
  const mZhCeng = s.match(/^(-?\d+)\s*层$/);
  if (mZhCeng) return { num: Number(mZhCeng[1]), style: '层' };
  const mBasement = s.match(/^[Bb]\s*(\d+)$/);
  if (mBasement) return { num: -Number(mBasement[1]), style: 'F' };
  const mAny = s.match(/(\d+)/);
  if (mAny) return { num: Number(mAny[1]), style: 'F' };
  return { num: null, style: 'F' };
};

const computeNextFloorName = (existingNames: string[]): string => {
  let maxPositive = 0;
  let detectedStyle: 'F' | 'prefixF' | '楼' | '层' = 'F';
  for (const name of existingNames) {
    const parsed = parseFloorNumber(name);
    if (parsed.num !== null && parsed.num > maxPositive) {
      maxPositive = parsed.num;
      detectedStyle = parsed.style;
    }
  }
  const nextNum = maxPositive + 1;
  if (detectedStyle === '楼') return `${nextNum}楼`;
  if (detectedStyle === '层') return `${nextNum}层`;
  if (detectedStyle === 'prefixF') return `F${nextNum}`;
  return `${nextNum}F`;
};

interface CustomRackGroupDraft {
  id: string;
  prefix: string;
  rowLabel: string;
  count: number;
  totalU: number;
  widthMm: number;
  depthMm: number;
  powerKw: number;
}

const DEFAULT_CUSTOM_RACK_GROUPS: CustomRackGroupDraft[] = [
  { id: 'grp-1', prefix: 'NET', rowLabel: 'A', count: 4, totalU: 42, widthMm: 600, depthMm: 1000, powerKw: 5 },
  { id: 'grp-2', prefix: 'SRV', rowLabel: 'B', count: 4, totalU: 47, widthMm: 800, depthMm: 1200, powerKw: 10 },
];

export const QuickRoomCreateModal: React.FC<QuickRoomCreateModalProps> = ({
  open,
  zh,
  sites,
  locations = [],
  defaultSiteId = '',
  onClose,
  onCreated,
}) => {
  const [attachToFloor, setAttachToFloor] = useState(false);
  const [roomsByFloor, setRoomsByFloor] = useState<Record<string, string[]>>({});
  const [siteId, setSiteId] = useState('');
  const [createNewSite, setCreateNewSite] = useState(false);
  const [newSiteName, setNewSiteName] = useState('');
  const [newSiteCity, setNewSiteCity] = useState('');

  const [createNewBuilding, setCreateNewBuilding] = useState(false);
  const [buildingId, setBuildingId] = useState('');
  const [buildingName, setBuildingName] = useState('默认楼栋');
  const [floorId, setFloorId] = useState('');
  const [floorName, setFloorName] = useState('1F');
  const [pendingFloorNames, setPendingFloorNames] = useState<string[]>([]);
  const [applyToAllNewFloors, setApplyToAllNewFloors] = useState(true);
  const [customFloorInput, setCustomFloorInput] = useState('');
  const [showCustomFloorInput, setShowCustomFloorInput] = useState(false);

  const [presetId, setPresetId] = useState<PresetId>('standard');
  const [widthInput, setWidthInput] = useState('16');
  const [depthInput, setDepthInput] = useState('12');
  const [rackCountInput, setRackCountInput] = useState('12');
  const [rackRowsInput, setRackRowsInput] = useState('2');
  const [rackPrefix, setRackPrefix] = useState('R');
  const [rackTotalU, setRackTotalU] = useState(42);
  const [customRackGroups, setCustomRackGroups] = useState<CustomRackGroupDraft[]>(DEFAULT_CUSTOM_RACK_GROUPS);
  const [locationType, setLocationType] = useState<'server_room' | 'telecom_closet'>('server_room');

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open) return;
    setAttachToFloor(false);
    setRoomsByFloor({});
    setError('');
    setSubmitting(false);
    const initialSite = defaultSiteId && sites.some((s) => s.id === defaultSiteId)
      ? defaultSiteId
      : (sites[0]?.id || '');
    setSiteId(initialSite);
    setCreateNewSite(sites.length === 0);
    setNewSiteName('');
    setNewSiteCity('');
    const initialBuildings = sites.length > 0
      ? locations.filter((l) => l.site_id === initialSite && l.location_type === 'building')
      : [];
    const firstBuildingId = initialBuildings[0]?.id || '';
    setCreateNewBuilding(!firstBuildingId);
    setBuildingId(firstBuildingId);
    setBuildingName(zh ? '默认楼栋' : 'Main Building');
    const initialFloors = firstBuildingId
      ? locations.filter(
          (l) => l.site_id === initialSite && l.location_type === 'floor' && l.parent_id === firstBuildingId,
        )
      : [];
    if (initialFloors.length > 0) {
      setFloorId(initialFloors[0].id);
      setFloorName(initialFloors[0].name);
      setPendingFloorNames([]);
    } else {
      setFloorId('');
      setFloorName('1F');
      setPendingFloorNames(['1F']);
    }
    setCustomFloorInput('');
    setShowCustomFloorInput(false);
    setApplyToAllNewFloors(true);
    setPresetId('standard');
    setWidthInput('16');
    setDepthInput('12');
    setRackCountInput('12');
    setRackRowsInput('2');
    setRackPrefix('R');
    setRackTotalU(42);
    setCustomRackGroups(DEFAULT_CUSTOM_RACK_GROUPS.map((g, i) => ({ ...g, id: `grp-${i + 1}` })));
    setLocationType('server_room');
  }, [open, defaultSiteId, sites, zh]);

  const buildingsInSite = useMemo(
    () =>
      locations.filter(
        (l) => !createNewSite && l.site_id === siteId && l.location_type === 'building',
      ),
    [locations, siteId, createNewSite],
  );

  const floorsInBuilding = useMemo(() => {
    const list = locations.filter(
      (l) =>
        !createNewSite &&
        !createNewBuilding &&
        l.site_id === siteId &&
        l.location_type === 'floor' &&
        Boolean(buildingId) &&
        l.parent_id === buildingId,
    );
    return [...list].sort((a, b) => {
      const pa = parseFloorNumber(a.name).num ?? 9999;
      const pb = parseFloorNumber(b.name).num ?? 9999;
      if (pa !== pb) return pa - pb;
      return a.name.localeCompare(b.name);
    });
  }, [locations, siteId, buildingId, createNewSite, createNewBuilding]);

  const allFloorNamesForNext = useMemo(
    () => [...floorsInBuilding.map((f) => f.name), ...pendingFloorNames],
    [floorsInBuilding, pendingFloorNames],
  );

  const nextAutoFloorName = useMemo(
    () => computeNextFloorName(allFloorNamesForNext),
    [allFloorNamesForNext],
  );

  const handleAddAutoFloor = () => {
    const candidate = nextAutoFloorName;
    setPendingFloorNames((prev) =>
      prev.some((n) => n.toLowerCase() === candidate.toLowerCase()) ? prev : [...prev, candidate],
    );
    setFloorId('');
    setFloorName(candidate);
  };

  const handleAddCustomFloor = () => {
    const trimmed = customFloorInput.trim();
    if (!trimmed) return;
    const existing = floorsInBuilding.find((f) => f.name.toLowerCase() === trimmed.toLowerCase());
    if (existing) {
      setFloorId(existing.id);
      setFloorName(existing.name);
    } else {
      setPendingFloorNames((prev) =>
        prev.some((n) => n.toLowerCase() === trimmed.toLowerCase()) ? prev : [...prev, trimmed],
      );
      setFloorId('');
      setFloorName(trimmed);
    }
    setCustomFloorInput('');
    setShowCustomFloorInput(false);
  };

  const handleRemovePendingFloor = (nameToRemove: string) => {
    setPendingFloorNames((prev) => {
      const next = prev.filter((n) => n !== nameToRemove);
      if (!floorId && floorName === nameToRemove) {
        if (next.length > 0) {
          setFloorName(next[next.length - 1]);
        } else if (floorsInBuilding.length > 0) {
          setFloorId(floorsInBuilding[0].id);
          setFloorName(floorsInBuilding[0].name);
        } else {
          setFloorName('1F');
        }
      }
      return next;
    });
  };

  const syncBuildingSelection = (nextSiteId: string, nextBuildingId: string, forceNewBuilding: boolean) => {
    setCreateNewBuilding(forceNewBuilding);
    setBuildingId(forceNewBuilding ? '' : nextBuildingId);
    if (forceNewBuilding || !nextBuildingId) {
      setFloorId('');
      setFloorName('1F');
      setPendingFloorNames(['1F']);
      return;
    }
    const floors = locations.filter(
      (l) => l.site_id === nextSiteId && l.location_type === 'floor' && l.parent_id === nextBuildingId,
    );
    if (floors.length > 0) {
      setFloorId(floors[0].id);
      setFloorName(floors[0].name);
      setPendingFloorNames([]);
    } else {
      setFloorId('');
      setFloorName('1F');
      setPendingFloorNames(['1F']);
    }
  };

  const applyPreset = (preset: RoomPreset) => {
    setPresetId(preset.id);
    setWidthInput(String(preset.width_m));
    setDepthInput(String(preset.depth_m));
    setRackCountInput(String(preset.rack_count));
    setRackRowsInput(String(preset.rack_rows));
    setRackTotalU(preset.rack_total_u);
    setLocationType(preset.location_type);
  };

  const customTotalRacks = useMemo(
    () => customRackGroups.reduce((sum, g) => sum + Math.max(0, Math.floor(Number(g.count) || 0)), 0),
    [customRackGroups],
  );

  const customTotalPowerKw = useMemo(
    () =>
      customRackGroups.reduce(
        (sum, g) => sum + Math.max(0, Math.floor(Number(g.count) || 0)) * Math.max(0, Number(g.powerKw) || 0),
        0,
      ),
    [customRackGroups],
  );

  const addCustomRackGroup = (template?: Partial<Omit<CustomRackGroupDraft, 'id'>>) => {
    setCustomRackGroups((prev) => {
      if (prev.length >= 12) return prev;
      const nextRow = String.fromCharCode(65 + (prev.length % 26));
      return [
        ...prev,
        {
          id: `grp-${Date.now()}-${prev.length}`,
          prefix: template?.prefix ?? 'R',
          rowLabel: template?.rowLabel ?? nextRow,
          count: template?.count ?? 4,
          totalU: template?.totalU ?? 42,
          widthMm: template?.widthMm ?? 600,
          depthMm: template?.depthMm ?? 1000,
          powerKw: template?.powerKw ?? 5,
        },
      ];
    });
  };

  const updateCustomRackGroup = (id: string, patch: Partial<CustomRackGroupDraft>) => {
    setCustomRackGroups((prev) => prev.map((g) => (g.id === id ? { ...g, ...patch } : g)));
  };

  const removeCustomRackGroup = (id: string) => {
    setCustomRackGroups((prev) => prev.filter((g) => g.id !== id));
  };

  const selectedFloorLabel = useMemo(() => {
    if (floorId) {
      return floorsInBuilding.find((f) => f.id === floorId)?.name || floorName || '1F';
    }
    return floorName || '1F';
  }, [floorId, floorsInBuilding, floorName]);

  const activeTargetFloorNames = useMemo(() => {
    if (pendingFloorNames.length > 1 && applyToAllNewFloors) {
      return pendingFloorNames;
    }
    return [selectedFloorLabel];
  }, [pendingFloorNames, applyToAllNewFloors, selectedFloorLabel]);

  const getRoomsForFloor = (flName: string): string[] => {
    if (Object.prototype.hasOwnProperty.call(roomsByFloor, flName)) {
      return roomsByFloor[flName];
    }
    return [`${flName}-${zh ? '机房A' : 'Room-A'}`];
  };

  const updateRoomNameInFloor = (flName: string, idx: number, nextValue: string) => {
    setRoomsByFloor((prev) => {
      const current = Object.prototype.hasOwnProperty.call(prev, flName)
        ? [...prev[flName]]
        : [`${flName}-${zh ? '机房A' : 'Room-A'}`];
      current[idx] = nextValue;
      return { ...prev, [flName]: current };
    });
  };

  const addRoomToFloor = (flName: string) => {
    setRoomsByFloor((prev) => {
      const current = Object.prototype.hasOwnProperty.call(prev, flName)
        ? [...prev[flName]]
        : [`${flName}-${zh ? '机房A' : 'Room-A'}`];
      if (current.length >= 16) return prev;
      const suffix = String.fromCharCode(65 + (current.length % 26));
      current.push(`${flName}-${zh ? `机房${suffix}` : `Room-${suffix}`}`);
      return { ...prev, [flName]: current };
    });
  };

  const removeRoomFromFloor = (flName: string, idx: number) => {
    setRoomsByFloor((prev) => {
      const current = Object.prototype.hasOwnProperty.call(prev, flName)
        ? [...prev[flName]]
        : [`${flName}-${zh ? '机房A' : 'Room-A'}`];
      current.splice(idx, 1);
      return { ...prev, [flName]: current };
    });
  };

  const totalConfiguredRooms = useMemo(() => {
    if (attachToFloor) return activeTargetFloorNames.length;
    return activeTargetFloorNames.reduce(
      (sum, fl) => sum + getRoomsForFloor(fl).filter((n) => n.trim().length > 0).length,
      0,
    );
  }, [attachToFloor, activeTargetFloorNames, roomsByFloor, zh]);

  if (!open) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const floorRoomSpecs = activeTargetFloorNames.map((fl) => ({
      floor_name: fl,
      room_names: getRoomsForFloor(fl)
        .map((n) => n.trim())
        .filter((n) => n.length > 0),
    }));
    const allRoomNames = floorRoomSpecs.flatMap((s) => s.room_names);
    if (!attachToFloor && allRoomNames.length === 0) {
      setError(zh ? '请至少填写一个机房名称' : 'Please enter at least one room name');
      return;
    }
    if (createNewSite && !newSiteName.trim()) {
      setError(zh ? '请输入新站点名称' : 'Please enter a new site name');
      return;
    }
    if (!createNewSite && !siteId) {
      setError(zh ? '请选择所属站点，或点击“快速新建站点”' : 'Select a site or create a new one');
      return;
    }
    const widthM = Number(widthInput);
    const depthM = Number(depthInput);
    const rackCount = Math.max(0, Math.min(64, Math.floor(Number(rackCountInput) || 0)));
    const rackRows = Math.max(1, Math.min(8, Math.floor(Number(rackRowsInput) || 1)));
    if (!Number.isFinite(widthM) || widthM <= 0 || !Number.isFinite(depthM) || depthM <= 0) {
      setError(zh ? '请输入大于 0 的机房宽×深尺寸（米）' : 'Enter valid positive room width and depth');
      return;
    }

    setSubmitting(true);
    setError('');
    try {
      const resp = await apiRequest<{ data?: QuickRoomCreatedResult } | QuickRoomCreatedResult>(
        '/api/locations/quick-room',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            site_id: createNewSite ? null : siteId,
            new_site_name: createNewSite ? newSiteName.trim() : null,
            new_site_city: createNewSite ? newSiteCity.trim() : '',
            building_id: !createNewSite && !createNewBuilding && buildingId ? buildingId : null,
            building_name:
              createNewSite || createNewBuilding || !buildingId
                ? (buildingName.trim() || (zh ? '默认楼栋' : 'Main Building'))
                : null,
            floor_id: !createNewSite && !createNewBuilding && floorId ? floorId : null,
            floor_name: !floorId ? (floorName.trim() || '1F') : null,
            extra_floor_names: pendingFloorNames.filter(
              (n) => floorId || n.trim().toLowerCase() !== (floorName.trim() || '1F').toLowerCase(),
            ),
            floor_rooms: attachToFloor ? [] : floorRoomSpecs,
            apply_to_all_new_floors: pendingFloorNames.length > 1 && applyToAllNewFloors,
            attach_to_floor: attachToFloor,
            room_name: attachToFloor ? '' : (allRoomNames[0] || ''),
            location_type: locationType,
            width_m: widthM,
            depth_m: depthM,
            rack_count: presetId === 'custom' ? 0 : rackCount,
            rack_rows: rackRows,
            rack_prefix: rackPrefix.trim() || 'R',
            rack_total_u: rackTotalU,
            custom_racks:
              presetId === 'custom'
                ? customRackGroups
                    .filter((g) => Math.floor(Number(g.count) || 0) > 0)
                    .map((g) => ({
                      prefix: g.prefix.trim() || 'R',
                      row_label: g.rowLabel.trim() || undefined,
                      count: Math.max(1, Math.min(64, Math.floor(Number(g.count) || 1))),
                      total_u: Math.max(6, Math.min(60, Math.floor(Number(g.totalU) || 42))),
                      width_mm: Math.max(300, Math.min(1600, Math.floor(Number(g.widthMm) || 600))),
                      depth_mm: Math.max(400, Math.min(1600, Math.floor(Number(g.depthMm) || 1000))),
                      power_capacity_watts:
                        Number(g.powerKw) > 0 ? Math.round(Number(g.powerKw) * 1000) : null,
                    }))
                : [],
          }),
        },
      );
      const data =
        resp && typeof resp === 'object' && 'data' in resp && resp.data
          ? (resp.data as QuickRoomCreatedResult)
          : (resp as QuickRoomCreatedResult);
      onCreated(data);
      onClose();
    } catch (err: any) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4 backdrop-blur-xs"
      onClick={(e) => {
        if (e.target === e.currentTarget && !submitting) onClose();
      }}
    >
      <div
        className="w-full max-w-xl rounded-2xl border shadow-2xl overflow-hidden"
        style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
      >
        <div
          className="flex items-center justify-between border-b px-5 py-3.5"
          style={{ borderColor: 'var(--card-border)' }}
        >
          <div className="flex items-center gap-2">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-cyan-500/15 text-cyan-600 dark:text-cyan-400">
              <Sparkles size={16} />
            </div>
            <div>
              <h3 className="text-sm font-bold" style={{ color: 'var(--heading-text)' }}>
                {zh ? '一键新建机房' : 'Quick Create Server Room'}
              </h3>
              <p className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                {zh
                  ? '单步完成站点归属、楼栋/楼层自动补齐、2D 平面初始化与可选机柜排布'
                  : 'Single-step site, building/floor auto-setup, 2D floorplan & optional rack layout'}
              </p>
            </div>
          </div>
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            className="rounded-lg p-1.5 hover:bg-black/5 dark:hover:bg-white/10"
            style={{ color: 'var(--muted-text)' }}
          >
            <X size={16} />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="max-h-[78vh] overflow-y-auto px-5 py-4 space-y-4">
          {error && (
            <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-600 dark:text-rose-300">
              {error}
            </div>
          )}

          {/* Live Top-Down Hierarchy Path Preview */}
          <div
            className="flex flex-wrap items-center gap-1.5 rounded-xl border px-3 py-2 text-[11px]"
            style={{ borderColor: 'var(--card-border)', background: 'var(--table-row-hover, rgba(148,163,184,0.06))' }}
          >
            <span className="font-semibold" style={{ color: 'var(--muted-text)' }}>
              {zh ? '层级关系：' : 'Hierarchy:'}
            </span>
            <span className="rounded bg-cyan-500/10 px-1.5 py-0.5 font-medium text-cyan-700 dark:text-cyan-300">
              {createNewSite
                ? (newSiteName.trim() || (zh ? '新站点' : 'New Site'))
                : (sites.find((s) => s.id === siteId)?.site_name || sites.find((s) => s.id === siteId)?.site_code || (zh ? '站点' : 'Site'))}
            </span>
            <span style={{ color: 'var(--muted-text)' }}>›</span>
            <span className="rounded bg-slate-500/10 px-1.5 py-0.5 font-medium" style={{ color: 'var(--heading-text)' }}>
              {!createNewSite && !createNewBuilding && buildingId
                ? (buildingsInSite.find((b) => b.id === buildingId)?.name || buildingName)
                : (buildingName.trim() || (zh ? '默认楼栋' : 'Main Building'))}
            </span>
            <span style={{ color: 'var(--muted-text)' }}>›</span>
            <span className="rounded bg-slate-500/10 px-1.5 py-0.5 font-medium" style={{ color: 'var(--heading-text)' }}>
              {pendingFloorNames.length > 1 && applyToAllNewFloors
                ? pendingFloorNames.join(' / ')
                : (floorId ? (floorsInBuilding.find((f) => f.id === floorId)?.name || floorName) : (floorName || '1F'))}
            </span>
            {!attachToFloor && (
              <>
                <span style={{ color: 'var(--muted-text)' }}>›</span>
                <span className="rounded bg-blue-500/10 px-1.5 py-0.5 font-medium text-blue-700 dark:text-blue-300">
                  {totalConfiguredRooms > 1
                    ? (zh ? `共 ${totalConfiguredRooms} 个机房` : `${totalConfiguredRooms} rooms`)
                    : (activeTargetFloorNames.flatMap((fl) => getRoomsForFloor(fl)).find((n) => n.trim()) || (zh ? '待填机房名' : 'Room Name'))}
                </span>
              </>
            )}
          </div>

          {/* 1. Site selection or inline quick site (Largest scope) */}
          <div>
            <div className="flex items-center justify-between mb-1">
              <label className="text-xs font-semibold" style={{ color: 'var(--heading-text)' }}>
                {zh ? '1. 所属站点 *' : '1. Site *'}
              </label>
              {sites.length > 0 && (
                <button
                  type="button"
                  onClick={() => {
                    const nextCreateSite = !createNewSite;
                    setCreateNewSite(nextCreateSite);
                    if (nextCreateSite) {
                      syncBuildingSelection('', '', true);
                    } else {
                      const blds = locations.filter((l) => l.site_id === siteId && l.location_type === 'building');
                      syncBuildingSelection(siteId, blds[0]?.id || '', blds.length === 0);
                    }
                  }}
                  className="inline-flex items-center gap-1 text-[11px] font-medium text-cyan-600 dark:text-cyan-400 hover:underline"
                >
                  <Plus size={12} />
                  {createNewSite
                    ? (zh ? '改选已有站点' : 'Select Existing Site')
                    : (zh ? '快速新建站点' : 'Quick New Site')}
                </button>
              )}
            </div>
            {createNewSite ? (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <input
                  type="text"
                  required
                  value={newSiteName}
                  onChange={(e) => setNewSiteName(e.target.value)}
                  placeholder={zh ? '新站点名称（如：北京亦庄园区）' : 'New site name'}
                  className="rounded-lg border px-3 py-2 text-xs outline-none focus:border-cyan-500"
                  style={{
                    background: 'var(--input-bg, transparent)',
                    borderColor: 'var(--card-border)',
                    color: 'var(--heading-text)',
                  }}
                />
                <input
                  type="text"
                  value={newSiteCity}
                  onChange={(e) => setNewSiteCity(e.target.value)}
                  placeholder={zh ? '城市（可选，用于地图定位，如：北京）' : 'City (optional, for map)'}
                  className="rounded-lg border px-3 py-2 text-xs outline-none focus:border-cyan-500"
                  style={{
                    background: 'var(--input-bg, transparent)',
                    borderColor: 'var(--card-border)',
                    color: 'var(--heading-text)',
                  }}
                />
              </div>
            ) : (
              <select
                value={siteId}
                onChange={(e) => {
                  const nextSite = e.target.value;
                  setSiteId(nextSite);
                  const blds = locations.filter((l) => l.site_id === nextSite && l.location_type === 'building');
                  syncBuildingSelection(nextSite, blds[0]?.id || '', blds.length === 0);
                }}
                className="w-full rounded-lg border px-3 py-2 text-xs outline-none focus:border-cyan-500"
                style={{
                  background: 'var(--card-bg)',
                  borderColor: 'var(--card-border)',
                  color: 'var(--heading-text)',
                }}
              >
                {sites.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.site_name || s.site_code || s.id}
                  </option>
                ))}
              </select>
            )}
          </div>

          {/* 3. Building & Auto-Increment Floor Picker (always visible) */}
          <div
            className="rounded-xl border px-3.5 py-3 space-y-2.5"
            style={{ borderColor: 'var(--card-border)', background: 'var(--table-row-hover, rgba(148,163,184,0.06))' }}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="inline-flex items-center gap-1.5 text-xs font-semibold" style={{ color: 'var(--heading-text)' }}>
                <Building2 size={13} className="text-cyan-500" />
                {zh ? '2. 楼栋与楼层（楼栋包含楼层）' : '2. Building & Floors'}
              </div>
              {!createNewSite && buildingsInSite.length > 0 && (
                <button
                  type="button"
                  onClick={() => {
                    if (createNewBuilding) {
                      syncBuildingSelection(siteId, buildingsInSite[0]?.id || '', false);
                    } else {
                      syncBuildingSelection(siteId, '', true);
                    }
                  }}
                  className="inline-flex items-center gap-1 text-[11px] font-medium text-cyan-600 dark:text-cyan-400 hover:underline"
                >
                  <Plus size={12} />
                  {createNewBuilding
                    ? (zh ? '改选已有楼栋' : 'Select Existing Building')
                    : (zh ? '新建楼栋' : 'New Building')}
                </button>
              )}
            </div>

            {/* Building selector or input */}
            <div>
              {!createNewSite && !createNewBuilding && buildingsInSite.length > 0 ? (
                <select
                  value={buildingId}
                  onChange={(e) => syncBuildingSelection(siteId, e.target.value, false)}
                  className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none focus:border-cyan-500"
                  style={{
                    background: 'var(--card-bg)',
                    borderColor: 'var(--card-border)',
                    color: 'var(--heading-text)',
                  }}
                >
                  {buildingsInSite.map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.name}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  type="text"
                  value={buildingName}
                  onChange={(e) => setBuildingName(e.target.value)}
                  placeholder={zh ? '输入楼栋名称（如：A栋数据中心）' : 'Building name (e.g. Bldg A)'}
                  className="w-full rounded-lg border px-2.5 py-1.5 text-xs outline-none focus:border-cyan-500"
                  style={{
                    background: 'var(--card-bg)',
                    borderColor: 'var(--card-border)',
                    color: 'var(--heading-text)',
                  }}
                />
              )}
            </div>

            {/* Floor pill chips + auto-increment button */}
            <div>
              <div className="flex items-center justify-between mb-1.5">
                <span className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '选择所在楼层（可连续点击“+”自动递增添加新楼层）' : 'Select floor or click + to auto-increment floors'}
                </span>
                <button
                  type="button"
                  onClick={() => setShowCustomFloorInput((v) => !v)}
                  className="text-[11px] text-cyan-600 dark:text-cyan-400 hover:underline"
                >
                  {showCustomFloorInput ? (zh ? '取消自定义' : 'Cancel') : (zh ? '自定义层名' : 'Custom')}
                </button>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {floorsInBuilding.map((f) => {
                  const active = floorId === f.id;
                  return (
                    <button
                      key={f.id}
                      type="button"
                      onClick={() => {
                        setFloorId(f.id);
                        setFloorName(f.name);
                      }}
                      className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-semibold transition-colors ${
                        active
                          ? 'border-cyan-500 bg-cyan-500 text-white shadow-xs'
                          : 'hover:border-cyan-500/50'
                      }`}
                      style={active ? undefined : { background: 'var(--card-bg)', borderColor: 'var(--card-border)', color: 'var(--heading-text)' }}
                    >
                      {f.name}
                    </button>
                  );
                })}
                {pendingFloorNames.map((pfName) => {
                  const active = !floorId && floorName === pfName;
                  return (
                    <span
                      key={`pending-${pfName}`}
                      className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-semibold transition-colors ${
                        active
                          ? 'border-cyan-500 bg-cyan-500 text-white shadow-xs'
                          : 'border-dashed border-cyan-500/60 bg-cyan-500/10 text-cyan-700 dark:text-cyan-300'
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => {
                          setFloorId('');
                          setFloorName(pfName);
                        }}
                        className="inline-flex items-center gap-1"
                      >
                        <span>{pfName}</span>
                        <span className={`rounded px-1 text-[9px] ${active ? 'bg-white/20 text-white' : 'bg-cyan-500/20'}`}>
                          {zh ? '新' : 'New'}
                        </span>
                      </button>
                      {(pendingFloorNames.length > 1 || floorsInBuilding.length > 0) && (
                        <button
                          type="button"
                          onClick={() => handleRemovePendingFloor(pfName)}
                          className={`ml-0.5 rounded p-0.5 ${active ? 'hover:bg-white/20' : 'hover:bg-cyan-500/20'}`}
                          title={zh ? '移除该待建楼层' : 'Remove pending floor'}
                        >
                          <X size={10} />
                        </button>
                      )}
                    </span>
                  );
                })}
                <button
                  type="button"
                  onClick={handleAddAutoFloor}
                  className="inline-flex items-center gap-1 rounded-lg border border-dashed border-cyan-500/70 bg-cyan-500/10 px-2.5 py-1 text-xs font-semibold text-cyan-700 dark:text-cyan-300 hover:bg-cyan-500/20 transition-colors"
                  title={zh ? `自动递增并添加楼层 ${nextAutoFloorName}` : `Auto-increment and add ${nextAutoFloorName}`}
                >
                  <Plus size={12} />
                  {zh ? `添加 ${nextAutoFloorName}` : `Add ${nextAutoFloorName}`}
                </button>
              </div>
              {showCustomFloorInput && (
                <div className="mt-2 flex items-center gap-1.5">
                  <input
                    type="text"
                    value={customFloorInput}
                    onChange={(e) => setCustomFloorInput(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        e.preventDefault();
                        handleAddCustomFloor();
                      }
                    }}
                    placeholder={zh ? '输入自定义楼层（如 B1 / 夹层 / 5F）' : 'Custom floor name (e.g. B1 / 5F)'}
                    className="flex-1 rounded-lg border px-2.5 py-1 text-xs outline-none focus:border-cyan-500"
                    style={{
                      background: 'var(--card-bg)',
                      borderColor: 'var(--card-border)',
                      color: 'var(--heading-text)',
                    }}
                  />
                  <button
                    type="button"
                    onClick={handleAddCustomFloor}
                    className="rounded-lg bg-cyan-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-cyan-700"
                  >
                    {zh ? '确定添加' : 'Add'}
                  </button>
                </div>
              )}
              {pendingFloorNames.length > 1 && (
                <label className="mt-2 flex items-center gap-2 rounded-lg border border-cyan-500/30 bg-cyan-500/5 px-2.5 py-1.5 text-[11px] cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={applyToAllNewFloors}
                    onChange={(e) => setApplyToAllNewFloors(e.target.checked)}
                    className="h-3.5 w-3.5 accent-cyan-600"
                  />
                  <span className="text-cyan-700 dark:text-cyan-300">
                    {applyToAllNewFloors
                      ? (zh
                          ? `为全部 ${pendingFloorNames.length} 个新楼层（${pendingFloorNames.join('、')}）均按下方模板生成机房与机柜`
                          : `Generate room & racks on all ${pendingFloorNames.length} new floors (${pendingFloorNames.join(', ')})`)
                      : (zh
                          ? `仅在当前选中的 ${floorName} 生成机房与机柜，其余新楼层保持为空`
                          : `Only generate room & racks on ${floorName}; keep other new floors empty`)}
                  </span>
                </label>
              )}
            </div>
          </div>

          {/* 3. Room Scope & Name (Inside the selected floor) */}
          <div className="space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <label className="text-xs font-semibold" style={{ color: 'var(--heading-text)' }}>
                {zh ? '3. 机房设置（位于所选楼层内）' : '3. Room Setup (Inside Floor)'}
              </label>
              <div className="inline-flex rounded-lg border p-0.5 text-[11px]" style={{ borderColor: 'var(--card-border)' }}>
                <button
                  type="button"
                  onClick={() => setAttachToFloor(false)}
                  className={`rounded-md px-2 py-0.5 font-medium transition-colors ${
                    !attachToFloor ? 'bg-cyan-600 text-white' : ''
                  }`}
                  style={attachToFloor ? { color: 'var(--muted-text)' } : undefined}
                >
                  {zh ? '楼层下建独立机房' : 'Room under Floor'}
                </button>
                <button
                  type="button"
                  onClick={() => setAttachToFloor(true)}
                  className={`rounded-md px-2 py-0.5 font-medium transition-colors ${
                    attachToFloor ? 'bg-cyan-600 text-white' : ''
                  }`}
                  style={!attachToFloor ? { color: 'var(--muted-text)' } : undefined}
                >
                  {zh ? '整层即机房（少一层）' : 'Floor as Room'}
                </button>
              </div>
            </div>
            {!attachToFloor ? (
              <div
                className="space-y-2 rounded-xl border p-2.5"
                style={{ borderColor: 'var(--card-border)', background: 'var(--table-row-hover, rgba(148,163,184,0.04))' }}
              >
                {activeTargetFloorNames.map((fl) => {
                  const flRooms = getRoomsForFloor(fl);
                  return (
                    <div key={`fl-rooms-${fl}`} className="flex flex-col gap-1.5 sm:flex-row sm:items-start">
                      <span className="inline-flex h-7 w-12 shrink-0 items-center justify-center rounded-md bg-slate-500/15 text-[11px] font-bold" style={{ color: 'var(--heading-text)' }}>
                        {fl}
                      </span>
                      <div className="flex flex-1 flex-wrap items-center gap-1.5">
                        {flRooms.map((rName, rIdx) => (
                          <div
                            key={`rm-${fl}-${rIdx}`}
                            className="inline-flex items-center gap-1 rounded-lg border px-2 py-1"
                            style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
                          >
                            <input
                              type="text"
                              value={rName}
                              onChange={(e) => updateRoomNameInFloor(fl, rIdx, e.target.value)}
                              placeholder={zh ? '机房名' : 'Room'}
                              className="w-28 bg-transparent text-xs outline-none"
                              style={{ color: 'var(--heading-text)' }}
                            />
                            {(flRooms.length > 1 || activeTargetFloorNames.length > 1) && (
                              <button
                                type="button"
                                onClick={() => removeRoomFromFloor(fl, rIdx)}
                                className="rounded p-0.5 text-slate-400 hover:bg-rose-500/10 hover:text-rose-500"
                                title={zh ? '移除该机房' : 'Remove room'}
                              >
                                <X size={11} />
                              </button>
                            )}
                          </div>
                        ))}
                        <button
                          type="button"
                          onClick={() => addRoomToFloor(fl)}
                          className="inline-flex items-center gap-1 rounded-lg border border-dashed border-cyan-500/60 bg-cyan-500/10 px-2 py-1 text-[11px] font-medium text-cyan-700 dark:text-cyan-300 hover:bg-cyan-500/20"
                        >
                          <Plus size={11} />
                          {zh ? '加机房' : 'Add Room'}
                        </button>
                      </div>
                    </div>
                  );
                })}
                <p className="text-[10px]" style={{ color: 'var(--muted-text)' }}>
                  {zh
                    ? '支持同层添加多个机房（点击右侧“+ 加机房”），也可删除某层机房使其保留为空楼层。'
                    : 'Add multiple rooms per floor with "+ Add Room", or remove all rooms on a floor to leave it empty.'}
                </p>
              </div>
            ) : (
              <div className="rounded-lg border border-cyan-500/30 bg-cyan-500/5 px-3 py-2 text-[11px]" style={{ color: 'var(--body-text)' }}>
                {zh
                  ? `整层直接作为机房：在所选楼层下直接生成 2D 平面与机柜，不再多嵌套一层子机房。`
                  : `Floor acts directly as the room: 2D floorplan and racks are created directly under the floor.`}
              </div>
            )}
          </div>

          {/* 4. Room Template Preset */}
          <div>
            <label className="flex items-center gap-1.5 text-xs font-semibold mb-2" style={{ color: 'var(--heading-text)' }}>
              <Layers size={13} className="text-cyan-500" />
              {zh ? '4. 选择初始模板（含 2D 平面与机柜自动排布）' : '4. Initial Room Template'}
            </label>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {ROOM_PRESETS.map((preset) => {
                const active = presetId === preset.id;
                return (
                  <button
                    key={preset.id}
                    type="button"
                    onClick={() => applyPreset(preset)}
                    className={`rounded-xl border p-2.5 text-left transition-colors ${
                      active
                        ? 'border-cyan-500 bg-cyan-500/10'
                        : 'hover:border-cyan-500/40'
                    }`}
                    style={active ? undefined : { borderColor: 'var(--card-border)' }}
                  >
                    <div className="flex items-center justify-between text-xs font-semibold" style={{ color: 'var(--heading-text)' }}>
                      <span>{zh ? preset.titleZh : preset.titleEn}</span>
                      {active && <Check size={14} className="text-cyan-500" />}
                    </div>
                    <p className="mt-0.5 text-[11px] leading-snug" style={{ color: 'var(--muted-text)' }}>
                      {zh ? preset.descZh : preset.descEn}
                    </p>
                  </button>
                );
              })}
            </div>
          </div>

          {/* 5. Custom spec & multi-group custom racks editor when custom selected */}
          {presetId === 'custom' && (
            <div
              className="space-y-3 rounded-xl border p-3"
              style={{ borderColor: 'var(--card-border)' }}
            >
              <div className="grid grid-cols-2 gap-2.5">
                <label className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '机房宽 (米)' : 'Width (m)'}
                  <input
                    type="number"
                    min={2}
                    step="0.5"
                    value={widthInput}
                    onChange={(e) => setWidthInput(e.target.value)}
                    className="mt-1 w-full rounded-lg border px-2 py-1.5 text-xs"
                    style={{ borderColor: 'var(--card-border)', color: 'var(--heading-text)', background: 'transparent' }}
                  />
                </label>
                <label className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                  {zh ? '机房深 (米)' : 'Depth (m)'}
                  <input
                    type="number"
                    min={2}
                    step="0.5"
                    value={depthInput}
                    onChange={(e) => setDepthInput(e.target.value)}
                    className="mt-1 w-full rounded-lg border px-2 py-1.5 text-xs"
                    style={{ borderColor: 'var(--card-border)', color: 'var(--heading-text)', background: 'transparent' }}
                  />
                </label>
              </div>

              <div>
                <div className="flex flex-wrap items-center justify-between gap-1.5 mb-2">
                  <span className="text-[11px] font-semibold" style={{ color: 'var(--heading-text)' }}>
                    {zh
                      ? `自定义机柜分组（共 ${customTotalRacks} 台 / 上限 64 台${customTotalPowerKw > 0 ? ` · ${customTotalPowerKw.toFixed(1)} kW` : ''}）`
                      : `Custom Rack Groups (${customTotalRacks}/64 racks${customTotalPowerKw > 0 ? ` · ${customTotalPowerKw.toFixed(1)} kW` : ''})`}
                  </span>
                  <div className="flex flex-wrap items-center gap-1">
                    <button
                      type="button"
                      onClick={() => addCustomRackGroup({ prefix: 'NET', count: 4, totalU: 42, widthMm: 600, depthMm: 1000, powerKw: 5 })}
                      className="rounded border border-cyan-500/50 bg-cyan-500/10 px-1.5 py-0.5 text-[10px] font-medium text-cyan-700 dark:text-cyan-300 hover:bg-cyan-500/20"
                    >
                      {zh ? '+ 网络柜' : '+ Network'}
                    </button>
                    <button
                      type="button"
                      onClick={() => addCustomRackGroup({ prefix: 'SRV', count: 4, totalU: 47, widthMm: 800, depthMm: 1200, powerKw: 10 })}
                      className="rounded border border-cyan-500/50 bg-cyan-500/10 px-1.5 py-0.5 text-[10px] font-medium text-cyan-700 dark:text-cyan-300 hover:bg-cyan-500/20"
                    >
                      {zh ? '+ 高密服务器柜' : '+ Server'}
                    </button>
                    <button
                      type="button"
                      onClick={() => addCustomRackGroup({ prefix: 'ODF', count: 2, totalU: 42, widthMm: 800, depthMm: 800, powerKw: 1 })}
                      className="rounded border border-cyan-500/50 bg-cyan-500/10 px-1.5 py-0.5 text-[10px] font-medium text-cyan-700 dark:text-cyan-300 hover:bg-cyan-500/20"
                    >
                      {zh ? '+ 配线柜' : '+ ODF'}
                    </button>
                  </div>
                </div>

                <div className="space-y-1.5 max-h-[180px] overflow-y-auto pr-0.5">
                  {customRackGroups.map((grp) => (
                    <div
                      key={grp.id}
                      className="grid grid-cols-[62px_40px_48px_60px_1fr_56px_24px] items-center gap-1.5 rounded-lg border px-2 py-1.5"
                      style={{ borderColor: 'var(--card-border)', background: 'var(--table-row-hover, rgba(148,163,184,0.05))' }}
                    >
                      <input
                        type="text"
                        value={grp.prefix}
                        onChange={(e) => updateCustomRackGroup(grp.id, { prefix: e.target.value })}
                        placeholder="前缀"
                        title={zh ? '机柜编号前缀' : 'Prefix'}
                        className="rounded border px-1.5 py-1 text-[11px] font-mono"
                        style={{ borderColor: 'var(--card-border)', color: 'var(--heading-text)', background: 'var(--card-bg)' }}
                      />
                      <input
                        type="text"
                        value={grp.rowLabel}
                        onChange={(e) => updateCustomRackGroup(grp.id, { rowLabel: e.target.value.slice(0, 4) })}
                        placeholder="排"
                        title={zh ? '机柜排号（如 A / B）' : 'Row label'}
                        className="rounded border px-1.5 py-1 text-[11px] text-center font-mono"
                        style={{ borderColor: 'var(--card-border)', color: 'var(--heading-text)', background: 'var(--card-bg)' }}
                      />
                      <input
                        type="number"
                        min={1}
                        max={64}
                        value={grp.count}
                        onChange={(e) => updateCustomRackGroup(grp.id, { count: Number(e.target.value) })}
                        title={zh ? '台数' : 'Count'}
                        className="rounded border px-1 py-1 text-[11px] text-center font-mono"
                        style={{ borderColor: 'var(--card-border)', color: 'var(--heading-text)', background: 'var(--card-bg)' }}
                      />
                      <select
                        value={grp.totalU}
                        onChange={(e) => updateCustomRackGroup(grp.id, { totalU: Number(e.target.value) })}
                        title={zh ? 'U 数' : 'Height U'}
                        className="rounded border px-1 py-1 text-[11px]"
                        style={{ borderColor: 'var(--card-border)', color: 'var(--heading-text)', background: 'var(--card-bg)' }}
                      >
                        {[12, 24, 36, 42, 45, 47, 48].map((u) => (
                          <option key={u} value={u}>{u}U</option>
                        ))}
                      </select>
                      <select
                        value={`${grp.widthMm}x${grp.depthMm}`}
                        onChange={(e) => {
                          const [w, d] = e.target.value.split('x').map(Number);
                          updateCustomRackGroup(grp.id, { widthMm: w, depthMm: d });
                        }}
                        title={zh ? '宽×深 (mm)' : 'W×D (mm)'}
                        className="rounded border px-1 py-1 text-[11px]"
                        style={{ borderColor: 'var(--card-border)', color: 'var(--heading-text)', background: 'var(--card-bg)' }}
                      >
                        <option value="600x800">600×800mm</option>
                        <option value="600x1000">600×1000mm</option>
                        <option value="600x1200">600×1200mm</option>
                        <option value="800x800">800×800mm</option>
                        <option value="800x1000">800×1000mm</option>
                        <option value="800x1200">800×1200mm</option>
                      </select>
                      <input
                        type="number"
                        min={0}
                        max={100}
                        step="0.5"
                        value={grp.powerKw}
                        onChange={(e) => updateCustomRackGroup(grp.id, { powerKw: Number(e.target.value) })}
                        title={zh ? '单柜额定功率 (kW)' : 'Rated kW'}
                        className="rounded border px-1 py-1 text-[11px] text-center font-mono"
                        style={{ borderColor: 'var(--card-border)', color: 'var(--heading-text)', background: 'var(--card-bg)' }}
                      />
                      <button
                        type="button"
                        onClick={() => removeCustomRackGroup(grp.id)}
                        className="flex items-center justify-center rounded p-1 text-slate-400 hover:bg-rose-500/10 hover:text-rose-500"
                        title={zh ? '删除该机柜组' : 'Remove group'}
                      >
                        <X size={12} />
                      </button>
                    </div>
                  ))}
                  {customRackGroups.length === 0 && (
                    <div className="rounded-lg border border-dashed py-3 text-center text-[11px]" style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}>
                      {zh ? '当前为空白机房（0 台机柜），可点击上方快捷按钮添加自定义机柜组' : 'No custom racks yet — use quick buttons above to add groups'}
                    </div>
                  )}
                </div>
                <div className="mt-1 flex items-center justify-between text-[10px]" style={{ color: 'var(--muted-text)' }}>
                  <span>{zh ? '列含义：前缀 · 排 · 数量 · U数 · 宽×深 · 功率(kW)' : 'Columns: Prefix · Row · Qty · U · W×D · kW'}</span>
                  <button
                    type="button"
                    onClick={() => addCustomRackGroup()}
                    className="inline-flex items-center gap-0.5 text-cyan-600 dark:text-cyan-400 hover:underline"
                  >
                    <Plus size={10} />
                    {zh ? '新增空白组' : 'Add Group'}
                  </button>
                </div>
              </div>
            </div>
          )}

          {/* Footer Actions */}
          <div className="flex items-center justify-between pt-2 border-t" style={{ borderColor: 'var(--card-border)' }}>
            <div className="flex items-center gap-1.5 text-[11px]" style={{ color: 'var(--muted-text)' }}>
              <Server size={12} className="text-cyan-500" />
              {(() => {
                const roomCountTotal = Math.max(1, totalConfiguredRooms);
                const perRoomRacks =
                  presetId === 'custom' ? Math.min(64, customTotalRacks) : Number(rackCountInput) || 0;
                const totalRacks = perRoomRacks * roomCountTotal;
                return zh
                  ? `将创建 ${activeTargetFloorNames.length} 个楼层 · ${totalConfiguredRooms} 个机房${totalRacks > 0 ? `，共排布 ${totalRacks} 台机柜` : ''}`
                  : `Creates ${activeTargetFloorNames.length} floor(s) · ${totalConfiguredRooms} room(s)${totalRacks > 0 ? ` (${totalRacks} racks total)` : ''}`;
              })()}
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={submitting}
                onClick={onClose}
                className="rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-black/5 dark:hover:bg-white/10"
                style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
              >
                {zh ? '取消' : 'Cancel'}
              </button>
              <button
                type="submit"
                disabled={submitting}
                className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
              >
                <Sparkles size={13} />
                {submitting
                  ? (zh ? '创建中…' : 'Creating…')
                  : (zh ? '立即创建机房' : 'Create Room Now')}
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
};

export default QuickRoomCreateModal;
