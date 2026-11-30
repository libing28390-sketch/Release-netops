import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Crosshair,
  ExternalLink,
  Grid3x3,
  Image as ImageIcon,
  Layers,
  Plus,
  RefreshCw,
  RotateCw,
  Save,
  Trash2,
  Upload,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import { ApiError, apiRequest, authHeaders } from '../../../api/http';
import {
  LayoutItemType,
  MountSurface,
  SpatialCollision,
  SpatialLayoutItem,
  SpatialPlan,
  SpatialPlanLayout,
  detectSpatialCollisions2D,
  isSpatialPlanCalibrated,
  snapMetersToGrid,
  spatialItemTo2D,
  spatialItemTo3D,
} from '../spatialCoordinates';

export interface SpatialRackOption {
  id: string;
  name: string;
  rack_code?: string;
  mount_form?: string;
}

export interface SpatialRoom2DEditorProps {
  planId: string;
  zh?: boolean;
  availableRacks?: SpatialRackOption[];
  onOpenRack?: (rackId: string) => void;
  onLayoutSaved?: (layout: SpatialPlanLayout) => void;
  className?: string;
}

const ITEM_TYPE_STYLES: Record<
  LayoutItemType,
  { border: string; bg: string; badge: string; labelZh: string; labelEn: string }
> = {
  rack: {
    border: 'border-cyan-500/80',
    bg: 'bg-cyan-500/15',
    badge: 'bg-cyan-600 text-white',
    labelZh: '机柜',
    labelEn: 'Rack',
  },
  odf: {
    border: 'border-indigo-500/80',
    bg: 'bg-indigo-500/15',
    badge: 'bg-indigo-600 text-white',
    labelZh: 'ODF',
    labelEn: 'ODF',
  },
  crac: {
    border: 'border-sky-500/80',
    bg: 'bg-sky-500/15',
    badge: 'bg-sky-600 text-white',
    labelZh: '精密空调',
    labelEn: 'CRAC',
  },
  pdu: {
    border: 'border-amber-500/80',
    bg: 'bg-amber-500/15',
    badge: 'bg-amber-600 text-white',
    labelZh: 'PDU',
    labelEn: 'PDU',
  },
  ups: {
    border: 'border-orange-500/80',
    bg: 'bg-orange-500/15',
    badge: 'bg-orange-600 text-white',
    labelZh: 'UPS',
    labelEn: 'UPS',
  },
  column: {
    border: 'border-slate-500/80',
    bg: 'bg-slate-500/25',
    badge: 'bg-slate-600 text-white',
    labelZh: '承重柱',
    labelEn: 'Column',
  },
  door: {
    border: 'border-emerald-500/70',
    bg: 'bg-emerald-500/10',
    badge: 'bg-emerald-600 text-white',
    labelZh: '门',
    labelEn: 'Door',
  },
  wall: {
    border: 'border-zinc-500/80',
    bg: 'bg-zinc-500/20',
    badge: 'bg-zinc-600 text-white',
    labelZh: '墙体',
    labelEn: 'Wall',
  },
  hotspot: {
    border: 'border-rose-500/70',
    bg: 'bg-rose-500/10',
    badge: 'bg-rose-600 text-white',
    labelZh: '热点标记',
    labelEn: 'Hotspot',
  },
  asset: {
    border: 'border-teal-500/80',
    bg: 'bg-teal-500/15',
    badge: 'bg-teal-600 text-white',
    labelZh: '资产',
    labelEn: 'Asset',
  },
};

const MOUNT_SURFACES: MountSurface[] = ['floor', 'wall', 'pillar', 'ceiling', 'rack_mounted'];
const GRID_STEPS_M = [0.1, 0.25, 0.5, 1.0];

function unwrapApiData<T>(payload: unknown): T {
  if (
    payload &&
    typeof payload === 'object' &&
    'data' in payload &&
    (payload as { data?: unknown }).data !== undefined &&
    !('plan' in payload)
  ) {
    return (payload as { data: T }).data;
  }
  return payload as T;
}

function normalizeLayoutResponse(raw: unknown): SpatialPlanLayout {
  const data = unwrapApiData<Partial<SpatialPlanLayout>>(raw) || {};
  const plan = data.plan as SpatialPlan;
  const items = Array.isArray(data.items) ? data.items : [];
  const calibrated =
    typeof data.calibrated === 'boolean' ? data.calibrated : isSpatialPlanCalibrated(plan);
  const collisions = Array.isArray(data.collisions)
    ? data.collisions
    : detectSpatialCollisions2D(items);
  return { plan, items, calibrated, collisions };
}

function toSaveItemPayload(item: SpatialLayoutItem) {
  return {
    id: item.id,
    item_type: item.item_type,
    label: item.label,
    rack_id: item.rack_id ?? null,
    asset_id: item.asset_id ?? null,
    odf_frame_id: item.odf_frame_id ?? null,
    anchor_location_id: item.anchor_location_id ?? null,
    x_m: item.x_m,
    y_m: item.y_m,
    z_m: item.z_m,
    width_m: item.width_m,
    depth_m: item.depth_m,
    height_m: item.height_m,
    rotation_deg: item.rotation_deg,
    mount_surface: item.mount_surface,
    is_authoritative: item.is_authoritative ? 1 : 0,
    metadata_json: item.metadata_json ?? null,
  };
}

function mountSurfaceLabel(surface: MountSurface, zh: boolean): string {
  switch (surface) {
    case 'floor':
      return zh ? '地面' : 'Floor';
    case 'wall':
      return zh ? '挂墙' : 'Wall';
    case 'pillar':
      return zh ? '抱柱' : 'Pillar';
    case 'ceiling':
      return zh ? '吊顶' : 'Ceiling';
    case 'rack_mounted':
      return zh ? '机架附挂' : 'Rack-mounted';
  }
}

export const SpatialRoom2DEditor: React.FC<SpatialRoom2DEditorProps> = ({
  planId,
  zh = true,
  availableRacks = [],
  onOpenRack,
  onLayoutSaved,
  className = '',
}) => {
  const [layout, setLayout] = useState<SpatialPlanLayout | null>(null);
  const [items, setItems] = useState<SpatialLayoutItem[]>([]);
  const [selectedItemId, setSelectedItemId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [uploadingBg, setUploadingBg] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [conflictBanner, setConflictBanner] = useState<string | null>(null);
  const [statusNotice, setStatusNotice] = useState<string | null>(null);

  const [pxPerMeter, setPxPerMeter] = useState(48);
  const [gridM, setGridM] = useState(0.25);
  const [snapEnabled, setSnapEnabled] = useState(true);
  const [allowCollisionSave, setAllowCollisionSave] = useState(true);

  const [bgPreviewUrl, setBgPreviewUrl] = useState<string | null>(null);
  const [bgMetersPerPxInput, setBgMetersPerPxInput] = useState('');
  const [newItemType, setNewItemType] = useState<LayoutItemType>('rack');

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const bgObjectUrlRef = useRef<string | null>(null);
  const dragStateRef = useRef<{
    itemId: string;
    startClientX: number;
    startClientY: number;
    startXM: number;
    startYM: number;
  } | null>(null);

  const revokeBgUrl = useCallback(() => {
    if (bgObjectUrlRef.current) {
      URL.revokeObjectURL(bgObjectUrlRef.current);
      bgObjectUrlRef.current = null;
    }
  }, []);

  const loadBackgroundPreview = useCallback(
    async (plan: SpatialPlan | undefined) => {
      revokeBgUrl();
      if (!plan || !plan.background_storage_key) {
        setBgPreviewUrl(null);
        return;
      }
      try {
        const url = `/api/spatial/plans/${encodeURIComponent(planId)}/background?rev=${plan.calibration_revision}`;
        const response = await fetch(url, {
          headers: authHeaders(),
          credentials: 'same-origin',
        });
        if (!response.ok) {
          setBgPreviewUrl(null);
          return;
        }
        const blob = await response.blob();
        if (blob.size === 0) {
          setBgPreviewUrl(null);
          return;
        }
        const objectUrl = URL.createObjectURL(blob);
        bgObjectUrlRef.current = objectUrl;
        setBgPreviewUrl(objectUrl);
      } catch {
        setBgPreviewUrl(null);
      }
    },
    [planId, revokeBgUrl],
  );

  const loadLayout = useCallback(async () => {
    if (!planId) return;
    setLoading(true);
    setError(null);
    setConflictBanner(null);
    try {
      const raw = await apiRequest<unknown>(
        `/api/spatial/plans/${encodeURIComponent(planId)}/layout`,
      );
      const normalized = normalizeLayoutResponse(raw);
      setLayout(normalized);
      setItems(normalized.items);
      setDirty(false);
      setBgMetersPerPxInput(
        normalized.plan?.meters_per_px != null ? String(normalized.plan.meters_per_px) : '',
      );
      setSelectedItemId((prev) =>
        prev && normalized.items.some((item) => item.id === prev)
          ? prev
          : (normalized.items[0]?.id ?? null),
      );
      void loadBackgroundPreview(normalized.plan);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [planId, loadBackgroundPreview]);

  useEffect(() => {
    void loadLayout();
    return () => revokeBgUrl();
  }, [loadLayout, revokeBgUrl]);

  const liveCollisions: SpatialCollision[] = useMemo(
    () => detectSpatialCollisions2D(items),
    [items],
  );

  const collidingIds = useMemo(() => {
    const ids = new Set<string>();
    for (const c of liveCollisions) {
      ids.add(c.item_a_id);
      ids.add(c.item_b_id);
    }
    return ids;
  }, [liveCollisions]);

  const selectedItem = useMemo(
    () => items.find((item) => item.id === selectedItemId) ?? null,
    [items, selectedItemId],
  );

  const selected3DPose = useMemo(() => {
    if (!selectedItem) return null;
    try {
      return spatialItemTo3D(selectedItem);
    } catch {
      return null;
    }
  }, [selectedItem]);

  const plan = layout?.plan;
  const calibrated = useMemo(
    () => (plan ? isSpatialPlanCalibrated({ ...plan, calibrated: layout?.calibrated }) : false),
    [plan, layout?.calibrated],
  );

  const updateItemFields = useCallback(
    (itemId: string, patch: Partial<SpatialLayoutItem>) => {
      setItems((prev) =>
        prev.map((item) => (item.id === itemId ? { ...item, ...patch } : item)),
      );
      setDirty(true);
      setStatusNotice(null);
    },
    [],
  );

  const handleCanvasPointerMove = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => {
      const drag = dragStateRef.current;
      if (!drag) return;
      const dxM = (e.clientX - drag.startClientX) / pxPerMeter;
      const dyM = (e.clientY - drag.startClientY) / pxPerMeter;
      const rawX = drag.startXM + dxM;
      const rawY = drag.startYM + dyM;
      const nextX = snapEnabled ? snapMetersToGrid(rawX, gridM) : Number(rawX.toFixed(3));
      const nextY = snapEnabled ? snapMetersToGrid(rawY, gridM) : Number(rawY.toFixed(3));
      updateItemFields(drag.itemId, { x_m: nextX, y_m: nextY });
    },
    [gridM, pxPerMeter, snapEnabled, updateItemFields],
  );

  const handleCanvasPointerUp = useCallback(() => {
    dragStateRef.current = null;
  }, []);

  const handleSaveLayout = useCallback(async () => {
    if (!plan) return;
    setSaving(true);
    setError(null);
    setConflictBanner(null);
    setStatusNotice(null);
    try {
      const raw = await apiRequest<unknown>(
        `/api/spatial/plans/${encodeURIComponent(planId)}/layout`,
        {
          method: 'PUT',
          body: JSON.stringify({
            expected_revision: plan.revision,
            allow_collisions: allowCollisionSave,
            items: items.map(toSaveItemPayload),
          }),
        },
      );
      const saved = normalizeLayoutResponse(raw);
      setLayout(saved);
      setItems(saved.items);
      setDirty(false);
      setStatusNotice(
        zh
          ? `已保存布局（修订号 v${saved.plan.revision}）`
          : `Layout saved (revision v${saved.plan.revision})`,
      );
      onLayoutSaved?.(saved);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setConflictBanner(
          zh
            ? `保存冲突 (409${err.code ? ` · ${err.code}` : ''})：${err.message}。请重新加载最新布局后重试。`
            : `Save conflict (409${err.code ? ` · ${err.code}` : ''}): ${err.message}. Reload the latest layout before saving.`,
        );
      } else {
        setError(err instanceof Error ? err.message : String(err));
      }
    } finally {
      setSaving(false);
    }
  }, [allowCollisionSave, items, onLayoutSaved, plan, planId, zh]);

  const handleUploadBackground = useCallback(
    async (file: File) => {
      setUploadingBg(true);
      setError(null);
      setStatusNotice(null);
      try {
        const form = new FormData();
        form.append('file', file, file.name);
        const parsedScale = Number(bgMetersPerPxInput);
        if (bgMetersPerPxInput.trim() !== '' && Number.isFinite(parsedScale) && parsedScale > 0) {
          form.append('meters_per_px', String(parsedScale));
        }
        await apiRequest<unknown>(
          `/api/spatial/plans/${encodeURIComponent(planId)}/background`,
          { method: 'POST', body: form },
        );
        await loadLayout();
        setStatusNotice(zh ? '平面底图已上传并更新。' : 'Background floorplan uploaded.');
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      } finally {
        setUploadingBg(false);
      }
    },
    [bgMetersPerPxInput, loadLayout, planId, zh],
  );

  const addItemOfType = useCallback((itemType: LayoutItemType) => {
    const id = `item-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
    const offset = (items.length % 5) * 0.8;
    const centerX = plan ? snapMetersToGrid(Math.max(0.5, plan.width_m / 2 - 1.5 + offset), gridM) : 2;
    const centerY = plan ? snapMetersToGrid(Math.max(0.5, plan.depth_m / 2), gridM) : 2;
    const defaultsByType: Partial<
      Record<LayoutItemType, { w: number; d: number; h: number; z: number; surface: MountSurface }>
    > = {
      rack: { w: 0.6, d: 1.2, h: 2.0, z: 0, surface: 'floor' },
      odf: { w: 0.6, d: 0.8, h: 2.0, z: 0, surface: 'floor' },
      crac: { w: 1.2, d: 0.9, h: 2.1, z: 0, surface: 'floor' },
      pdu: { w: 0.8, d: 0.8, h: 1.9, z: 0, surface: 'floor' },
      ups: { w: 0.8, d: 1.0, h: 1.8, z: 0, surface: 'floor' },
      column: { w: 0.5, d: 0.5, h: 3.0, z: 0, surface: 'floor' },
      door: { w: 1.0, d: 0.2, h: 2.2, z: 0, surface: 'wall' },
      wall: { w: 2.0, d: 0.2, h: 3.0, z: 0, surface: 'floor' },
      hotspot: { w: 0.5, d: 0.5, h: 0.4, z: 2.2, surface: 'ceiling' },
      asset: { w: 0.5, d: 0.5, h: 0.5, z: 0, surface: 'floor' },
    };
    const dims = defaultsByType[itemType] ?? { w: 0.6, d: 0.8, h: 1.8, z: 0, surface: 'floor' as MountSurface };
    const unboundRack = itemType === 'rack'
      ? availableRacks.find((r) => !items.some((existing) => existing.rack_id === r.id))
      : undefined;
    const newItem: SpatialLayoutItem = {
      id,
      plan_id: plan?.id,
      item_type: itemType,
      label: unboundRack ? unboundRack.name : `${itemType.toUpperCase()}-${items.length + 1}`,
      rack_id: unboundRack ? unboundRack.id : null,
      x_m: centerX,
      y_m: centerY,
      z_m: dims.z,
      width_m: dims.w,
      depth_m: dims.d,
      height_m: dims.h,
      rotation_deg: 0,
      mount_surface:
        unboundRack?.mount_form === 'wall_mount'
          ? 'wall'
          : unboundRack?.mount_form === 'pillar_mount'
            ? 'pillar'
            : dims.surface,
      is_authoritative: unboundRack ? 1 : 0,
    };
    setItems((prev) => [...prev, newItem]);
    setSelectedItemId(id);
    setDirty(true);
  }, [availableRacks, gridM, items, plan]);

  const handleAddItem = useCallback(() => {
    addItemOfType(newItemType);
  }, [addItemOfType, newItemType]);

  const handleRemoveSelected = useCallback(() => {
    if (!selectedItemId) return;
    setItems((prev) => prev.filter((item) => item.id !== selectedItemId));
    setSelectedItemId(null);
    setDirty(true);
  }, [selectedItemId]);

  const roomWidthPx = Math.max(240, (plan?.width_m ?? 12) * pxPerMeter);
  const roomDepthPx = Math.max(200, (plan?.depth_m ?? 10) * pxPerMeter);
  const gridStepPx = Math.max(4, gridM * pxPerMeter);

  const bgOverlaySize = useMemo(() => {
    if (!plan || !plan.background_width_px || !plan.background_height_px || !plan.meters_per_px) {
      return { width: roomWidthPx, height: roomDepthPx };
    }
    return {
      width: plan.background_width_px * plan.meters_per_px * pxPerMeter,
      height: plan.background_height_px * plan.meters_per_px * pxPerMeter,
    };
  }, [plan, pxPerMeter, roomDepthPx, roomWidthPx]);

  if (loading && !layout) {
    return (
      <div className={`rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 p-6 text-sm text-slate-500 ${className}`}>
        {zh ? '正在加载 2D 空间平面布局…' : 'Loading 2D spatial room layout…'}
      </div>
    );
  }

  return (
    <div className={`flex flex-col gap-3 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-950 p-4 ${className}`}>
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 dark:border-slate-800 pb-3">
        <div className="flex items-center gap-2">
          <Layers className="h-4 w-4 text-cyan-500" />
          <div>
            <div className="text-sm font-semibold text-slate-900 dark:text-slate-100">
              {plan?.name || (zh ? '空间 2D 平面编辑器' : 'Spatial 2D Room Editor')}
            </div>
            <div className="text-xs text-slate-500 dark:text-slate-400">
              {plan
                ? `${plan.width_m.toFixed(1)}m × ${plan.depth_m.toFixed(1)}m · rev v${plan.revision} · ${plan.plan_kind}`
                : planId}
            </div>
          </div>
          {dirty && (
            <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] font-medium text-amber-600 dark:text-amber-400">
              {zh ? '未保存更改' : 'Unsaved'}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Grid snap controls */}
          <label className="flex items-center gap-1.5 rounded-lg border border-slate-200 dark:border-slate-700 px-2 py-1 text-xs text-slate-700 dark:text-slate-300">
            <input
              type="checkbox"
              checked={snapEnabled}
              onChange={(e) => setSnapEnabled(e.target.checked)}
              className="rounded border-slate-300"
            />
            <Grid3x3 className="h-3.5 w-3.5 text-cyan-500" />
            <span>{zh ? '网格吸附' : 'Snap'}</span>
          </label>
          <select
            aria-label={zh ? '网格步长(米)' : 'Grid step (m)'}
            value={gridM}
            onChange={(e) => setGridM(Number(e.target.value))}
            className="rounded-lg border border-slate-200 dark:border-slate-700 bg-transparent px-2 py-1 text-xs text-slate-700 dark:text-slate-200"
          >
            {GRID_STEPS_M.map((step) => (
              <option key={step} value={step}>
                {step}m
              </option>
            ))}
          </select>

          {/* Zoom */}
          <div className="flex items-center rounded-lg border border-slate-200 dark:border-slate-700">
            <button
              type="button"
              onClick={() => setPxPerMeter((z) => Math.max(16, z - 8))}
              className="px-2 py-1 text-xs hover:bg-slate-100 dark:hover:bg-slate-800"
              title={zh ? '缩小' : 'Zoom out'}
            >
              <ZoomOut className="h-3.5 w-3.5" />
            </button>
            <span className="px-2 text-xs font-mono text-slate-600 dark:text-slate-300">
              {pxPerMeter}px/m
            </span>
            <button
              type="button"
              onClick={() => setPxPerMeter((z) => Math.min(120, z + 8))}
              className="px-2 py-1 text-xs hover:bg-slate-100 dark:hover:bg-slate-800"
              title={zh ? '放大' : 'Zoom in'}
            >
              <ZoomIn className="h-3.5 w-3.5" />
            </button>
          </div>

          {/* Add item */}
          <div className="flex flex-wrap items-center gap-1">
            {([
              ['rack', zh ? '+机柜' : '+Rack'],
              ['crac', zh ? '+空调' : '+CRAC'],
              ['pdu', zh ? '+电柜' : '+PDU'],
              ['column', zh ? '+立柱' : '+Column'],
            ] as const).map(([quickType, quickLabel]) => (
              <button
                key={quickType}
                type="button"
                onClick={() => addItemOfType(quickType)}
                className="inline-flex items-center gap-0.5 rounded-lg border border-cyan-500/35 bg-cyan-500/10 px-2 py-1 text-[11px] font-medium text-cyan-600 dark:text-cyan-300 hover:bg-cyan-500/20"
              >
                {quickLabel}
              </button>
            ))}
            <select
              aria-label={zh ? '新增对象类型' : 'New item type'}
              value={newItemType}
              onChange={(e) => setNewItemType(e.target.value as LayoutItemType)}
              className="rounded-lg border border-slate-200 dark:border-slate-700 bg-transparent px-2 py-1 text-xs text-slate-700 dark:text-slate-200"
            >
              {(Object.keys(ITEM_TYPE_STYLES) as LayoutItemType[]).map((t) => (
                <option key={t} value={t}>
                  {zh ? ITEM_TYPE_STYLES[t].labelZh : ITEM_TYPE_STYLES[t].labelEn}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={handleAddItem}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 dark:border-slate-700 px-2.5 py-1 text-xs font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
            >
              <Plus className="h-3.5 w-3.5" />
              {zh ? '添加' : 'Add'}
            </button>
          </div>

          {/* Background upload */}
          <input
            ref={fileInputRef}
            type="file"
            accept="image/png,image/webp"
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) void handleUploadBackground(file);
              e.target.value = '';
            }}
          />
          <input
            type="number"
            step="0.001"
            min="0.0001"
            value={bgMetersPerPxInput}
            onChange={(e) => setBgMetersPerPxInput(e.target.value)}
            placeholder="m/px"
            title={zh ? '底图比例尺 (米/像素)' : 'Background scale (meters/px)'}
            className="w-20 rounded-lg border border-slate-200 dark:border-slate-700 bg-transparent px-2 py-1 text-xs text-slate-700 dark:text-slate-200"
          />
          <button
            type="button"
            disabled={uploadingBg}
            onClick={() => fileInputRef.current?.click()}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 dark:border-slate-700 px-2.5 py-1 text-xs font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50"
          >
            <Upload className="h-3.5 w-3.5" />
            {uploadingBg ? (zh ? '上传中…' : 'Uploading…') : (zh ? '底图(PNG/WebP)' : 'Floorplan')}
          </button>

          <button
            type="button"
            onClick={() => void loadLayout()}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 dark:border-slate-700 px-2.5 py-1 text-xs font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            {zh ? '刷新' : 'Reload'}
          </button>

          <button
            type="button"
            disabled={saving || !plan}
            onClick={() => void handleSaveLayout()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-600 px-3 py-1 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
          >
            <Save className="h-3.5 w-3.5" />
            {saving ? (zh ? '保存中…' : 'Saving…') : (zh ? '保存布局' : 'Save Layout')}
          </button>
        </div>
      </div>

      {/* Banners: 409 Conflict, Uncalibrated Warning, Collisions, Error, Notice */}
      {conflictBanner && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-700 dark:text-red-300"
        >
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 shrink-0 text-red-500" />
            <span>{conflictBanner}</span>
          </div>
          <button
            type="button"
            onClick={() => void loadLayout()}
            className="rounded-md bg-red-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-red-500"
          >
            {zh ? '重新加载最新布局' : 'Reload Latest Layout'}
          </button>
        </div>
      )}

      {plan && !calibrated && (
        <div
          role="status"
          className="flex items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-800 dark:text-amber-300"
        >
          <Crosshair className="h-4 w-4 shrink-0 text-amber-500" />
          <span>
            {zh
              ? '未校准警告：当前平面尚未设置米/像素比例尺（meters_per_px 为空），底图与真实物理尺寸可能存在偏差。'
              : 'Uncalibrated warning: this spatial plan has no meters_per_px scale yet; background image alignment is uncalibrated.'}
          </span>
        </div>
      )}

      {liveCollisions.length > 0 && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300"
        >
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 shrink-0 text-rose-500" />
            <span>
              {zh
                ? `检测到 ${liveCollisions.length} 处空间碰撞：`
                : `${liveCollisions.length} spatial collision(s) detected: `}
              {liveCollisions
                .slice(0, 3)
                .map(
                  (c) =>
                    `${c.item_a_label || c.item_a_id} ↔ ${c.item_b_label || c.item_b_id} (Z ${c.z_a_range[0].toFixed(1)}-${c.z_a_range[1].toFixed(1)}m / ${c.z_b_range[0].toFixed(1)}-${c.z_b_range[1].toFixed(1)}m)`,
                )
                .join('；')}
            </span>
          </div>
          <label className="flex items-center gap-1.5 text-[11px]">
            <input
              type="checkbox"
              checked={allowCollisionSave}
              onChange={(e) => setAllowCollisionSave(e.target.checked)}
            />
            {zh ? '允许带碰撞草稿保存' : 'Allow saving with collisions'}
          </label>
        </div>
      )}

      {error && (
        <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-700 dark:text-red-300">
          {error}
        </div>
      )}

      {statusNotice && (
        <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-700 dark:text-emerald-300">
          {statusNotice}
        </div>
      )}

      {/* Main Split: 2D Canvas + Property Inspector */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[1fr_320px]">
        {/* Interactive 2D Metric Canvas */}
        <div className="relative overflow-auto rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-100 dark:bg-slate-900 p-4">
          <div
            onPointerMove={handleCanvasPointerMove}
            onPointerUp={handleCanvasPointerUp}
            onPointerLeave={handleCanvasPointerUp}
            style={{
              width: `${roomWidthPx}px`,
              height: `${roomDepthPx}px`,
              backgroundImage: `linear-gradient(to right, rgba(148,163,184,0.22) 1px, transparent 1px), linear-gradient(to bottom, rgba(148,163,184,0.22) 1px, transparent 1px)`,
              backgroundSize: `${gridStepPx}px ${gridStepPx}px`,
            }}
            className="relative select-none rounded-lg border-2 border-slate-400/60 dark:border-slate-600 bg-white dark:bg-slate-950 shadow-inner overflow-hidden"
          >
            {/* Optional calibrated background floorplan */}
            {bgPreviewUrl && (
              <img
                src={bgPreviewUrl}
                alt={plan?.name || 'Spatial background'}
                draggable={false}
                style={{
                  width: `${bgOverlaySize.width}px`,
                  height: `${bgOverlaySize.height}px`,
                  transform: `rotate(${plan?.rotation_deg ?? 0}deg)`,
                  transformOrigin: 'top left',
                }}
                className="pointer-events-none absolute left-0 top-0 opacity-45 object-fill"
              />
            )}

            {/* Origin marker */}
            <div className="pointer-events-none absolute left-1.5 top-1 text-[10px] font-mono text-slate-400">
              ({(plan?.origin_x_m ?? 0).toFixed(1)}m, {(plan?.origin_y_m ?? 0).toFixed(1)}m)
            </div>

            {/* Layout Items */}
            {items.map((item) => {
              const pose = spatialItemTo2D(
                item,
                pxPerMeter,
                plan?.origin_x_m ?? 0,
                plan?.origin_y_m ?? 0,
              );
              const style = ITEM_TYPE_STYLES[item.item_type] || ITEM_TYPE_STYLES.rack;
              const isSelected = item.id === selectedItemId;
              const isColliding = collidingIds.has(item.id);
              const isElevated = item.mount_surface !== 'floor' || item.z_m !== 0;

              return (
                <div
                  key={item.id}
                  role="button"
                  tabIndex={0}
                  onClick={(e) => {
                    e.stopPropagation();
                    setSelectedItemId(item.id);
                  }}
                  onDoubleClick={(e) => {
                    e.stopPropagation();
                    if (item.rack_id && onOpenRack) {
                      onOpenRack(item.rack_id);
                    }
                  }}
                  onPointerDown={(e) => {
                    e.stopPropagation();
                    setSelectedItemId(item.id);
                    dragStateRef.current = {
                      itemId: item.id,
                      startClientX: e.clientX,
                      startClientY: e.clientY,
                      startXM: item.x_m,
                      startYM: item.y_m,
                    };
                  }}
                  style={{
                    left: `${pose.left_px}px`,
                    top: `${pose.top_px}px`,
                    width: `${Math.max(20, pose.width_px)}px`,
                    height: `${Math.max(20, pose.depth_px)}px`,
                    transform: `rotate(${pose.rotation_deg}deg)`,
                  }}
                  className={`absolute flex flex-col items-center justify-center rounded border-2 px-1 text-center cursor-grab active:cursor-grabbing transition-shadow ${
                    isColliding
                      ? 'border-red-500 bg-red-500/20 ring-2 ring-red-500/60'
                      : `${style.border} ${style.bg}`
                  } ${isSelected ? 'ring-2 ring-cyan-400 shadow-lg z-20' : 'z-10'}`}
                >
                  <span className="truncate max-w-full text-[10px] font-semibold text-slate-900 dark:text-slate-100">
                    {item.label}
                  </span>
                  {isElevated && (
                    <span
                      title={`${mountSurfaceLabel(item.mount_surface, zh)} · z=${item.z_m}m`}
                      className="mt-0.5 rounded bg-amber-500/90 px-1 py-0 text-[9px] font-mono font-semibold text-slate-950"
                    >
                      z={item.z_m.toFixed(1)}m · {mountSurfaceLabel(item.mount_surface, zh)}
                    </span>
                  )}
                </div>
              );
            })}
          </div>
        </div>

        {/* Item Property Inspector */}
        <aside className="flex flex-col gap-3 rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-900/70 p-3.5">
          <div className="flex items-center justify-between border-b border-slate-200 dark:border-slate-800 pb-2">
            <span className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">
              {zh ? '对象属性检查器' : 'Item Inspector'}
            </span>
            {plan?.background_storage_key && (
              <span className="inline-flex items-center gap-1 text-[11px] text-emerald-600 dark:text-emerald-400">
                <ImageIcon className="h-3 w-3" />
                {zh ? '已加载底图' : 'BG ready'}
              </span>
            )}
          </div>

          {!selectedItem ? (
            <div className="py-8 text-center text-xs text-slate-500">
              {zh ? '请在左侧画布选择一个机柜或设施对象。' : 'Select an item on the 2D canvas to inspect or edit.'}
            </div>
          ) : (
            <div className="space-y-3 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className={`rounded px-2 py-0.5 text-[11px] font-semibold ${ITEM_TYPE_STYLES[selectedItem.item_type].badge}`}>
                  {zh
                    ? ITEM_TYPE_STYLES[selectedItem.item_type].labelZh
                    : ITEM_TYPE_STYLES[selectedItem.item_type].labelEn}
                </span>
                <div className="flex items-center gap-1">
                  {selectedItem.rack_id && onOpenRack && (
                    <button
                      type="button"
                      onClick={() => onOpenRack(selectedItem.rack_id!)}
                      className="inline-flex items-center gap-1 rounded-md bg-cyan-600/15 px-2 py-1 text-[11px] font-medium text-cyan-600 dark:text-cyan-400 hover:bg-cyan-600/25"
                    >
                      <ExternalLink className="h-3 w-3" />
                      {zh ? '打开机柜' : 'Open Rack'}
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={handleRemoveSelected}
                    className="inline-flex items-center gap-1 rounded-md bg-red-500/10 px-2 py-1 text-[11px] font-medium text-red-600 dark:text-red-400 hover:bg-red-500/20"
                    title={zh ? '从平面布局移除（不删除机柜实体）' : 'Remove from layout (non-destructive)'}
                  >
                    <Trash2 className="h-3 w-3" />
                  </button>
                </div>
              </div>

              <label className="block">
                <span className="mb-1 block text-[11px] text-slate-500">{zh ? '名称标签' : 'Label'}</span>
                <input
                  type="text"
                  value={selectedItem.label}
                  onChange={(e) => updateItemFields(selectedItem.id, { label: e.target.value })}
                  className="w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-1.5 text-xs"
                />
              </label>

              {selectedItem.item_type === 'rack' && availableRacks.length > 0 && (
                <label className="block">
                  <span className="mb-1 block text-[11px] text-slate-500">
                    {zh ? '绑定机柜实体（双击画布图元可直接跳转）' : 'Bound Rack Entity (double-click canvas to open)'}
                  </span>
                  <select
                    value={selectedItem.rack_id || ''}
                    onChange={(e) => {
                      const nextId = e.target.value || null;
                      const matched = availableRacks.find((r) => r.id === nextId);
                      const nextSurface: MountSurface =
                        matched?.mount_form === 'wall_mount'
                          ? 'wall'
                          : matched?.mount_form === 'pillar_mount'
                            ? 'pillar'
                            : selectedItem.mount_surface;
                      updateItemFields(selectedItem.id, {
                        rack_id: nextId,
                        is_authoritative: nextId ? 1 : 0,
                        mount_surface: nextSurface,
                        ...(matched ? { label: matched.name } : {}),
                      });
                    }}
                    className="w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-1.5 text-xs"
                  >
                    <option value="">{zh ? '未绑定机柜' : 'Unbound placeholder'}</option>
                    {availableRacks.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.name}{r.rack_code ? ` (${r.rack_code})` : ''}
                      </option>
                    ))}
                  </select>
                </label>
              )}

              <div className="grid grid-cols-3 gap-2">
                {(
                  [
                    ['x_m', 'X (m)'],
                    ['y_m', 'Y (m)'],
                    ['z_m', 'Z (m)'],
                    ['width_m', zh ? '宽 (m)' : 'Width (m)'],
                    ['depth_m', zh ? '深 (m)' : 'Depth (m)'],
                    ['height_m', zh ? '高 (m)' : 'Height (m)'],
                  ] as const
                ).map(([field, label]) => (
                  <label key={field} className="block">
                    <span className="mb-1 block text-[11px] text-slate-500">{label}</span>
                    <input
                      type="number"
                      step={field.startsWith('width') || field.startsWith('depth') || field.startsWith('height') ? '0.05' : String(gridM)}
                      min={field === 'width_m' || field === 'depth_m' || field === 'height_m' ? '0.05' : undefined}
                      value={selectedItem[field]}
                      onChange={(e) => {
                        const val = Number(e.target.value);
                        if (!Number.isFinite(val)) return;
                        if (
                          (field === 'width_m' || field === 'depth_m' || field === 'height_m') &&
                          val <= 0
                        ) {
                          return;
                        }
                        updateItemFields(selectedItem.id, { [field]: val });
                      }}
                      className="w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2 py-1 text-xs font-mono"
                    />
                  </label>
                ))}
              </div>

              <div className="grid grid-cols-2 gap-2">
                <label className="block">
                  <span className="mb-1 block text-[11px] text-slate-500">
                    {zh ? '旋转角度 (°)' : 'Rotation (°)'}
                  </span>
                  <div className="flex items-center gap-1">
                    <input
                      type="number"
                      step="15"
                      value={selectedItem.rotation_deg}
                      onChange={(e) => {
                        const val = Number(e.target.value);
                        if (Number.isFinite(val)) {
                          updateItemFields(selectedItem.id, { rotation_deg: val });
                        }
                      }}
                      className="w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2 py-1 text-xs font-mono"
                    />
                    <button
                      type="button"
                      onClick={() =>
                        updateItemFields(selectedItem.id, {
                          rotation_deg: (selectedItem.rotation_deg + 90) % 360,
                        })
                      }
                      className="rounded-lg border border-slate-200 dark:border-slate-700 p-1.5 hover:bg-slate-200/60 dark:hover:bg-slate-800"
                      title="+90°"
                    >
                      <RotateCw className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </label>

                <label className="block">
                  <span className="mb-1 block text-[11px] text-slate-500">
                    {zh ? '安装面' : 'Mount surface'}
                  </span>
                  <select
                    value={selectedItem.mount_surface}
                    onChange={(e) =>
                      updateItemFields(selectedItem.id, {
                        mount_surface: e.target.value as MountSurface,
                      })
                    }
                    className="w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2 py-1 text-xs"
                  >
                    {MOUNT_SURFACES.map((surface) => (
                      <option key={surface} value={surface}>
                        {mountSurfaceLabel(surface, zh)}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              {selected3DPose && (
                <div className="rounded-lg border border-slate-200 dark:border-slate-800 bg-white/80 dark:bg-slate-950/80 p-2 text-[11px] font-mono text-slate-600 dark:text-slate-400">
                  <div className="mb-0.5 font-sans font-semibold text-slate-700 dark:text-slate-300">
                    {zh ? '3D 世界坐标映射' : '3D World Pose'}
                  </div>
                  <div>
                    pos: [{selected3DPose.x.toFixed(2)}, {selected3DPose.y.toFixed(2)},{' '}
                    {selected3DPose.z.toFixed(2)}]m
                  </div>
                  <div>rotY: {selected3DPose.rotation_y_rad.toFixed(4)} rad</div>
                </div>
              )}
            </div>
          )}
        </aside>
      </div>
    </div>
  );
};

export default SpatialRoom2DEditor;
