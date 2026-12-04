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

export const QuickRoomCreateModal: React.FC<QuickRoomCreateModalProps> = ({
  open,
  zh,
  sites,
  locations = [],
  defaultSiteId = '',
  onClose,
  onCreated,
}) => {
  const [roomName, setRoomName] = useState('');
  const [siteId, setSiteId] = useState('');
  const [createNewSite, setCreateNewSite] = useState(false);
  const [newSiteName, setNewSiteName] = useState('');
  const [newSiteCity, setNewSiteCity] = useState('');

  const [showHierarchy, setShowHierarchy] = useState(false);
  const [buildingId, setBuildingId] = useState('');
  const [buildingName, setBuildingName] = useState('默认楼栋');
  const [floorId, setFloorId] = useState('');
  const [floorName, setFloorName] = useState('1F');

  const [presetId, setPresetId] = useState<PresetId>('standard');
  const [widthInput, setWidthInput] = useState('16');
  const [depthInput, setDepthInput] = useState('12');
  const [rackCountInput, setRackCountInput] = useState('12');
  const [rackRowsInput, setRackRowsInput] = useState('2');
  const [rackPrefix, setRackPrefix] = useState('R');
  const [rackTotalU, setRackTotalU] = useState(42);
  const [locationType, setLocationType] = useState<'server_room' | 'telecom_closet'>('server_room');

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open) return;
    setRoomName('');
    setError('');
    setSubmitting(false);
    const initialSite = defaultSiteId && sites.some((s) => s.id === defaultSiteId)
      ? defaultSiteId
      : (sites[0]?.id || '');
    setSiteId(initialSite);
    setCreateNewSite(sites.length === 0);
    setNewSiteName('');
    setNewSiteCity('');
    setBuildingId('');
    setBuildingName(zh ? '默认楼栋' : 'Main Building');
    setFloorId('');
    setFloorName('1F');
    setShowHierarchy(false);
    setPresetId('standard');
    setWidthInput('16');
    setDepthInput('12');
    setRackCountInput('12');
    setRackRowsInput('2');
    setRackPrefix('R');
    setRackTotalU(42);
    setLocationType('server_room');
  }, [open, defaultSiteId, sites, zh]);

  const buildingsInSite = useMemo(
    () =>
      locations.filter(
        (l) => !createNewSite && l.site_id === siteId && l.location_type === 'building',
      ),
    [locations, siteId, createNewSite],
  );

  const floorsInBuilding = useMemo(
    () =>
      locations.filter(
        (l) =>
          !createNewSite &&
          l.site_id === siteId &&
          l.location_type === 'floor' &&
          (!buildingId || l.parent_id === buildingId),
      ),
    [locations, siteId, buildingId, createNewSite],
  );

  const applyPreset = (preset: RoomPreset) => {
    setPresetId(preset.id);
    setWidthInput(String(preset.width_m));
    setDepthInput(String(preset.depth_m));
    setRackCountInput(String(preset.rack_count));
    setRackRowsInput(String(preset.rack_rows));
    setRackTotalU(preset.rack_total_u);
    setLocationType(preset.location_type);
  };

  if (!open) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedRoom = roomName.trim();
    if (!trimmedRoom) {
      setError(zh ? '请输入机房名称' : 'Please enter a room name');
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
            building_id: !createNewSite && buildingId ? buildingId : null,
            building_name: !buildingId ? (buildingName.trim() || (zh ? '默认楼栋' : 'Main Building')) : null,
            floor_id: !createNewSite && floorId ? floorId : null,
            floor_name: !floorId ? (floorName.trim() || '1F') : null,
            room_name: trimmedRoom,
            location_type: locationType,
            width_m: widthM,
            depth_m: depthM,
            rack_count: rackCount,
            rack_rows: rackRows,
            rack_prefix: rackPrefix.trim() || 'R',
            rack_total_u: rackTotalU,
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

          {/* 1. Room Name */}
          <div>
            <label className="block text-xs font-semibold mb-1" style={{ color: 'var(--heading-text)' }}>
              {zh ? '机房名称 *' : 'Room Name *'}
            </label>
            <input
              type="text"
              autoFocus
              required
              value={roomName}
              onChange={(e) => setRoomName(e.target.value)}
              placeholder={zh ? '例如：核心机房 A / 3F 汇聚机房' : 'e.g. Core Hall A / 3F MDF'}
              className="w-full rounded-lg border px-3 py-2 text-xs outline-none focus:border-cyan-500"
              style={{
                background: 'var(--input-bg, transparent)',
                borderColor: 'var(--card-border)',
                color: 'var(--heading-text)',
              }}
            />
          </div>

          {/* 2. Site selection or inline quick site */}
          <div>
            <div className="flex items-center justify-between mb-1">
              <label className="text-xs font-semibold" style={{ color: 'var(--heading-text)' }}>
                {zh ? '所属站点 *' : 'Site *'}
              </label>
              {sites.length > 0 && (
                <button
                  type="button"
                  onClick={() => {
                    setCreateNewSite((v) => !v);
                    setBuildingId('');
                    setFloorId('');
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
                  setSiteId(e.target.value);
                  setBuildingId('');
                  setFloorId('');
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

          {/* 3. Building & Floor (collapsible with smart defaults) */}
          <div
            className="rounded-xl border px-3 py-2.5"
            style={{ borderColor: 'var(--card-border)', background: 'var(--table-row-hover, rgba(148,163,184,0.06))' }}
          >
            <button
              type="button"
              onClick={() => setShowHierarchy((v) => !v)}
              className="flex w-full items-center justify-between text-xs font-medium"
              style={{ color: 'var(--heading-text)' }}
            >
              <span className="inline-flex items-center gap-1.5">
                <Building2 size={13} className="text-cyan-500" />
                {zh ? '楼栋与楼层归属' : 'Building & Floor'}
                <span className="text-[11px] font-normal" style={{ color: 'var(--muted-text)' }}>
                  ({buildingId ? (buildingsInSite.find((b) => b.id === buildingId)?.name || buildingName) : buildingName}
                  {' / '}
                  {floorId ? (floorsInBuilding.find((f) => f.id === floorId)?.name || floorName) : floorName})
                </span>
              </span>
              <span className="text-[11px] text-cyan-600 dark:text-cyan-400">
                {showHierarchy ? (zh ? '收起' : 'Hide') : (zh ? '自定义' : 'Customize')}
              </span>
            </button>
            {showHierarchy && (
              <div className="mt-2.5 grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div>
                  <label className="block text-[11px] mb-1" style={{ color: 'var(--muted-text)' }}>
                    {zh ? '楼栋（选已有或自动新建）' : 'Building (existing or auto-create)'}
                  </label>
                  {buildingsInSite.length > 0 && (
                    <select
                      value={buildingId}
                      onChange={(e) => {
                        setBuildingId(e.target.value);
                        setFloorId('');
                      }}
                      className="mb-1.5 w-full rounded-lg border px-2.5 py-1.5 text-xs"
                      style={{
                        background: 'var(--card-bg)',
                        borderColor: 'var(--card-border)',
                        color: 'var(--heading-text)',
                      }}
                    >
                      <option value="">{zh ? '+ 新建楼栋（下方输入名称）' : '+ Auto-create building'}</option>
                      {buildingsInSite.map((b) => (
                        <option key={b.id} value={b.id}>
                          {b.name}
                        </option>
                      ))}
                    </select>
                  )}
                  {!buildingId && (
                    <input
                      type="text"
                      value={buildingName}
                      onChange={(e) => setBuildingName(e.target.value)}
                      placeholder={zh ? '默认楼栋' : 'Main Building'}
                      className="w-full rounded-lg border px-2.5 py-1.5 text-xs"
                      style={{
                        background: 'var(--card-bg)',
                        borderColor: 'var(--card-border)',
                        color: 'var(--heading-text)',
                      }}
                    />
                  )}
                </div>
                <div>
                  <label className="block text-[11px] mb-1" style={{ color: 'var(--muted-text)' }}>
                    {zh ? '楼层（选已有或自动新建）' : 'Floor (existing or auto-create)'}
                  </label>
                  {floorsInBuilding.length > 0 && (
                    <select
                      value={floorId}
                      onChange={(e) => setFloorId(e.target.value)}
                      className="mb-1.5 w-full rounded-lg border px-2.5 py-1.5 text-xs"
                      style={{
                        background: 'var(--card-bg)',
                        borderColor: 'var(--card-border)',
                        color: 'var(--heading-text)',
                      }}
                    >
                      <option value="">{zh ? '+ 新建楼层（下方输入名称）' : '+ Auto-create floor'}</option>
                      {floorsInBuilding.map((f) => (
                        <option key={f.id} value={f.id}>
                          {f.name}
                        </option>
                      ))}
                    </select>
                  )}
                  {!floorId && (
                    <input
                      type="text"
                      value={floorName}
                      onChange={(e) => setFloorName(e.target.value)}
                      placeholder="1F"
                      className="w-full rounded-lg border px-2.5 py-1.5 text-xs"
                      style={{
                        background: 'var(--card-bg)',
                        borderColor: 'var(--card-border)',
                        color: 'var(--heading-text)',
                      }}
                    />
                  )}
                </div>
              </div>
            )}
          </div>

          {/* 4. Room Template Preset */}
          <div>
            <label className="flex items-center gap-1.5 text-xs font-semibold mb-2" style={{ color: 'var(--heading-text)' }}>
              <Layers size={13} className="text-cyan-500" />
              {zh ? '选择初始模板（含 2D 平面与机柜自动排布）' : 'Initial Room Template'}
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

          {/* 5. Custom spec controls when custom selected */}
          {presetId === 'custom' && (
            <div
              className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 rounded-xl border p-3"
              style={{ borderColor: 'var(--card-border)' }}
            >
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
              <label className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                {zh ? '预建机柜数 (0-64)' : 'Initial Racks'}
                <input
                  type="number"
                  min={0}
                  max={64}
                  value={rackCountInput}
                  onChange={(e) => setRackCountInput(e.target.value)}
                  className="mt-1 w-full rounded-lg border px-2 py-1.5 text-xs"
                  style={{ borderColor: 'var(--card-border)', color: 'var(--heading-text)', background: 'transparent' }}
                />
              </label>
              <label className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                {zh ? '排数' : 'Rows'}
                <input
                  type="number"
                  min={1}
                  max={8}
                  value={rackRowsInput}
                  onChange={(e) => setRackRowsInput(e.target.value)}
                  className="mt-1 w-full rounded-lg border px-2 py-1.5 text-xs"
                  style={{ borderColor: 'var(--card-border)', color: 'var(--heading-text)', background: 'transparent' }}
                />
              </label>
              <label className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                {zh ? '编号前缀' : 'Rack Prefix'}
                <input
                  type="text"
                  value={rackPrefix}
                  onChange={(e) => setRackPrefix(e.target.value)}
                  className="mt-1 w-full rounded-lg border px-2 py-1.5 text-xs"
                  style={{ borderColor: 'var(--card-border)', color: 'var(--heading-text)', background: 'transparent' }}
                />
              </label>
              <label className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                {zh ? '机柜 U 数' : 'Rack U'}
                <select
                  value={rackTotalU}
                  onChange={(e) => setRackTotalU(Number(e.target.value))}
                  className="mt-1 w-full rounded-lg border px-2 py-1.5 text-xs"
                  style={{ borderColor: 'var(--card-border)', color: 'var(--heading-text)', background: 'var(--card-bg)' }}
                >
                  {[24, 36, 42, 45, 48].map((u) => (
                    <option key={u} value={u}>{u}U</option>
                  ))}
                </select>
              </label>
            </div>
          )}

          {/* Footer Actions */}
          <div className="flex items-center justify-between pt-2 border-t" style={{ borderColor: 'var(--card-border)' }}>
            <div className="flex items-center gap-1.5 text-[11px]" style={{ color: 'var(--muted-text)' }}>
              <Server size={12} className="text-cyan-500" />
              {zh
                ? `将创建 ${widthInput || 16}×${depthInput || 12}m 机房${Number(rackCountInput) > 0 ? `并自动排布 ${rackCountInput} 台机柜` : ''}`
                : `Creates ${widthInput || 16}×${depthInput || 12}m room${Number(rackCountInput) > 0 ? ` with ${rackCountInput} racks` : ''}`}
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
