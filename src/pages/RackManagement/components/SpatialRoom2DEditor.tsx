import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Archive,
  Cable,
  CheckSquare,
  ClipboardPaste,
  Copy,
  Crosshair,
  Eraser,
  ExternalLink,
  Grid3x3,
  Image as ImageIcon,
  Layers,
  Plus,
  Redo2,
  RefreshCw,
  RotateCw,
  Save,
  Trash2,
  Undo2,
  Upload,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import { ApiError, apiRequest, authHeaders } from '../../../api/http';
import {
  LayoutItemType,
  MountSurface,
  PlanKind,
  SpatialCollision,
  SpatialLayoutItem,
  SpatialPlan,
  SpatialPlanLayout,
  detectSpatialCollisions2D,
  findCollisionFreePosition,
  isSpatialPlanCalibrated,
  snapMetersToGrid,
  spatialItemTo2D,
  spatialItemTo3D,
} from '../spatialCoordinates';
import {
  computeFiberRoute,
  type FiberRoutingMode,
} from '../fiberRouting';

export interface SpatialRackOption {
  id: string;
  name: string;
  site_id?: string;
  location_id?: string | null;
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

interface StoredSpatialDraft {
  items: SpatialLayoutItem[];
  savedAt: string;
}

const MAX_HISTORY = 50;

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
    labelZh: 'ODF光配架',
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
    labelZh: '配电柜',
    labelEn: 'PDU',
  },
  ups: {
    border: 'border-orange-500/80',
    bg: 'bg-orange-500/15',
    badge: 'bg-orange-600 text-white',
    labelZh: 'UPS电源',
    labelEn: 'UPS',
  },
  battery: {
    border: 'border-yellow-500/80',
    bg: 'bg-yellow-500/15',
    badge: 'bg-yellow-600 text-white',
    labelZh: '蓄电池柜',
    labelEn: 'Battery',
  },
  column: {
    border: 'border-slate-500/80',
    bg: 'bg-slate-500/25',
    badge: 'bg-slate-600 text-white',
    labelZh: '承重立柱',
    labelEn: 'Column',
  },
  door: {
    border: 'border-emerald-500/70',
    bg: 'bg-emerald-500/10',
    badge: 'bg-emerald-600 text-white',
    labelZh: '机房门',
    labelEn: 'Door',
  },
  wall: {
    border: 'border-zinc-500/80',
    bg: 'bg-zinc-500/20',
    badge: 'bg-zinc-600 text-white',
    labelZh: '墙体隔断',
    labelEn: 'Wall',
  },
  fire: {
    border: 'border-red-500/80',
    bg: 'bg-red-500/15',
    badge: 'bg-red-600 text-white',
    labelZh: '消防灭火柜',
    labelEn: 'Fire Cabinet',
  },
  console: {
    border: 'border-violet-500/80',
    bg: 'bg-violet-500/15',
    badge: 'bg-violet-600 text-white',
    labelZh: '运维操作台',
    labelEn: 'Console',
  },
  hotspot: {
    border: 'border-rose-500/70',
    bg: 'bg-rose-500/10',
    badge: 'bg-rose-600 text-white',
    labelZh: '区域热点',
    labelEn: 'Hotspot',
  },
  asset: {
    border: 'border-teal-500/80',
    bg: 'bg-teal-500/15',
    badge: 'bg-teal-600 text-white',
    labelZh: '其他设备',
    labelEn: 'Asset',
  },
  fiber_tray: {
    border: 'border-amber-400/90 border-dashed',
    bg: 'bg-amber-400/20',
    badge: 'bg-amber-500 text-slate-950',
    labelZh: '光纤槽道',
    labelEn: 'Fiber Tray',
  },
};

const MOUNT_SURFACES: MountSurface[] = ['floor', 'wall', 'pillar', 'ceiling', 'rack_mounted'];
const GRID_STEPS_M = [0.1, 0.25, 0.5, 1.0];

function planKindLabel(kind: PlanKind | string, zh: boolean): string {
  if (!zh) return String(kind);
  switch (kind) {
    case 'room':
      return '机房平面';
    case 'floor':
      return '楼层平面';
    case 'campus':
      return '园区底图';
    default:
      return String(kind);
  }
}

function draftStorageKey(planId: string): string {
  return `nexora.spatial.draft.${planId}`;
}

function readStoredDraft(planId: string): StoredSpatialDraft | null {
  if (!planId || typeof window === 'undefined') return null;
  try {
    const raw = window.localStorage.getItem(draftStorageKey(planId));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<StoredSpatialDraft>;
    if (!Array.isArray(parsed?.items)) return null;
    return {
      items: parsed.items,
      savedAt: typeof parsed.savedAt === 'string' ? parsed.savedAt : '',
    };
  } catch {
    return null;
  }
}

function writeStoredDraft(planId: string, draft: StoredSpatialDraft | null): void {
  if (!planId || typeof window === 'undefined') return;
  try {
    if (!draft) {
      window.localStorage.removeItem(draftStorageKey(planId));
    } else {
      window.localStorage.setItem(draftStorageKey(planId), JSON.stringify(draft));
    }
  } catch {
    // Ignore storage quota errors cleanly.
  }
}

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
      return zh ? '地面安装' : 'Floor';
    case 'wall':
      return zh ? '挂墙安装' : 'Wall';
    case 'pillar':
      return zh ? '抱柱安装' : 'Pillar';
    case 'ceiling':
      return zh ? '吊顶安装' : 'Ceiling';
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
  const [past, setPast] = useState<SpatialLayoutItem[][]>([]);
  const [future, setFuture] = useState<SpatialLayoutItem[][]>([]);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [uploadingBg, setUploadingBg] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [conflictBanner, setConflictBanner] = useState<string | null>(null);
  const [statusNotice, setStatusNotice] = useState<string | null>(null);
  const [pendingDraft, setPendingDraft] = useState<StoredSpatialDraft | null>(null);

  const [pxPerMeter, setPxPerMeter] = useState(64);
  const [gridM, setGridM] = useState(0.25);
  const [snapEnabled, setSnapEnabled] = useState(true);
  const [allowCollisionSave, setAllowCollisionSave] = useState(true);

  const [bgPreviewUrl, setBgPreviewUrl] = useState<string | null>(null);
  const [bgMetersPerPxInput, setBgMetersPerPxInput] = useState('');
  const [newItemType, setNewItemType] = useState<LayoutItemType>('rack');
  const [marqueeRect, setMarqueeRect] = useState<{ x: number; y: number; w: number; h: number } | null>(null);
  const [clipboardCount, setClipboardCount] = useState(0);

  // L2 Fiber Optic Length & Route Calculator state (supports multiple simultaneous routes!)
  const [fiberCalcOpen, setFiberCalcOpen] = useState(false);
  const [fiberSourceId, setFiberSourceId] = useState('');
  const [fiberTargetId, setFiberTargetId] = useState('');
  const [fiberSourceU, setFiberSourceU] = useState<number>(21);
  const [fiberTargetU, setFiberTargetU] = useState<number>(21);
  const [fiberOdfId, setFiberOdfId] = useState<string>('');
  const [fiberMode, setFiberMode] = useState<FiberRoutingMode>('overhead');
  const [savedFiberRoutes, setSavedFiberRoutes] = useState<
    Array<{
      id: string;
      sourceItemId: string;
      targetItemId: string;
      sourceU: number;
      targetU: number;
      odfItemId: string;
      routingMode: FiberRoutingMode;
      color: string;
    }>
  >([]);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const bgObjectUrlRef = useRef<string | null>(null);
  const canvasSurfaceRef = useRef<HTMLDivElement | null>(null);
  const itemsRef = useRef<SpatialLayoutItem[]>(items);
  itemsRef.current = items;
  const clipboardRef = useRef<SpatialLayoutItem[]>([]);
  const pasteStepRef = useRef(0);

  const dragStateRef = useRef<{
    anchorId: string;
    startClientX: number;
    startClientY: number;
    anchorStartXM: number;
    anchorStartYM: number;
    startPositions: Record<string, { x_m: number; y_m: number }>;
    snapshot: SpatialLayoutItem[];
    moved: boolean;
  } | null>(null);

  const marqueeRef = useRef<{
    startX: number;
    startY: number;
    additive: boolean;
  } | null>(null);

  const commitHistory = useCallback((nextItems: SpatialLayoutItem[], snapshot?: SpatialLayoutItem[]) => {
    const prevSnap = snapshot ?? itemsRef.current;
    setPast((prev) => [...prev.slice(-(MAX_HISTORY - 1)), prevSnap]);
    setFuture([]);
    setItems(nextItems);
    setDirty(true);
    setStatusNotice(null);
  }, []);

  const handleUndo = useCallback(() => {
    setPast((prevPast) => {
      if (prevPast.length === 0) return prevPast;
      const target = prevPast[prevPast.length - 1];
      setFuture((prevFuture) => [itemsRef.current, ...prevFuture.slice(0, MAX_HISTORY - 1)]);
      setItems(target);
      setSelectedIds((cur) => cur.filter((id) => target.some((it) => it.id === id)));
      setDirty(true);
      setStatusNotice(zh ? '已回撤上一步操作' : 'Undone');
      return prevPast.slice(0, -1);
    });
  }, [zh]);

  const handleRedo = useCallback(() => {
    setFuture((prevFuture) => {
      if (prevFuture.length === 0) return prevFuture;
      const target = prevFuture[0];
      setPast((prevPast) => [...prevPast.slice(-(MAX_HISTORY - 1)), itemsRef.current]);
      setItems(target);
      setSelectedIds((cur) => cur.filter((id) => target.some((it) => it.id === id)));
      setDirty(true);
      setStatusNotice(zh ? '已重做（前进）一步操作' : 'Redone');
      return prevFuture.slice(1);
    });
  }, [zh]);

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

  const loadSeqRef = useRef(0);
  const loadAbortRef = useRef<AbortController | null>(null);
  const [planRacks, setPlanRacks] = useState<SpatialRackOption[]>([]);

  const loadLayout = useCallback(async () => {
    const targetPlanId = planId;
    const reqSeq = ++loadSeqRef.current;
    loadAbortRef.current?.abort();
    const controller = new AbortController();
    loadAbortRef.current = controller;

    // Item 01: Immediately detach stale plan state so switching A -> B can never save A's items/revision to B.
    setLayout(null);
    setItems([]);
    itemsRef.current = [];
    setSelectedIds([]);
    setPast([]);
    setFuture([]);
    setDirty(false);
    setPendingDraft(null);
    setStatusNotice(null);
    setError(null);
    setConflictBanner(null);
    setPlanRacks([]);
    revokeBgUrl();

    if (!targetPlanId) {
      setLoading(false);
      return;
    }

    setLoading(true);
    try {
      const raw = await apiRequest<unknown>(
        `/api/spatial/plans/${encodeURIComponent(targetPlanId)}/layout`,
        { signal: controller.signal },
      );
      if (controller.signal.aborted || reqSeq !== loadSeqRef.current) return;
      const normalized = normalizeLayoutResponse(raw);
      if (normalized.plan?.id !== targetPlanId) return;
      setLayout(normalized);
      setItems(normalized.items);
      itemsRef.current = normalized.items;
      setPast([]);
      setFuture([]);
      setDirty(false);
      setBgMetersPerPxInput(
        normalized.plan?.meters_per_px != null ? String(normalized.plan.meters_per_px) : '',
      );
      setSelectedIds(normalized.items[0]?.id ? [normalized.items[0].id] : []);
      setPendingDraft(readStoredDraft(targetPlanId));
      void loadBackgroundPreview(normalized.plan);
    } catch (err: any) {
      if (controller.signal.aborted || reqSeq !== loadSeqRef.current || err?.name === 'AbortError') return;
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (!controller.signal.aborted && reqSeq === loadSeqRef.current) {
        setLoading(false);
      }
    }
  }, [planId, loadBackgroundPreview, revokeBgUrl]);

  useEffect(() => {
    void loadLayout();
    return () => {
      loadSeqRef.current += 1;
      loadAbortRef.current?.abort();
      revokeBgUrl();
    };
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

  const selectedIdSet = useMemo(() => new Set(selectedIds), [selectedIds]);
  const primarySelectedId = selectedIds.length > 0 ? selectedIds[selectedIds.length - 1] : null;

  const selectedItem = useMemo(
    () => (primarySelectedId ? items.find((item) => item.id === primarySelectedId) ?? null : null),
    [items, primarySelectedId],
  );

  const selected3DPose = useMemo(() => {
    if (!selectedItem) return null;
    try {
      return spatialItemTo3D(selectedItem);
    } catch {
      return null;
    }
  }, [selectedItem]);

  const plan = layout?.plan && layout.plan.id === planId ? layout.plan : undefined;
  const isPlanReady = Boolean(plan && plan.id === planId && !loading);

  // Item 05 & 08: Load direct racks for the active plan's location from server so large inventories (>200) never miss racks.
  useEffect(() => {
    if (!plan?.location_id) {
      setPlanRacks([]);
      return;
    }
    const controller = new AbortController();
    const locId = plan.location_id;
    apiRequest<{ data?: { items?: SpatialRackOption[] } }>(
      `/api/racks/summary?location_id=${encodeURIComponent(locId)}&direct_only=true&page=1&page_size=500`,
      { signal: controller.signal },
    )
      .then((resp) => {
        if (controller.signal.aborted) return;
        const rows = resp?.data?.items || [];
        setPlanRacks(rows);
      })
      .catch(() => {
        // Fallback cleanly to availableRacks prop if offline/mocked in tests
      });
    return () => controller.abort();
  }, [plan?.location_id]);

  const siteRacks = useMemo(
    () =>
      availableRacks.filter(
        (r) => !plan?.site_id || !r.site_id || r.site_id === plan.site_id,
      ),
    [availableRacks, plan?.site_id],
  );
  // Item 08: Authoritative placement strictly binds racks belonging directly to this plan's location.
  const directRoomRacks = useMemo(() => {
    if (!plan?.location_id) return siteRacks;
    const byId = new Map<string, SpatialRackOption>();
    for (const r of planRacks) {
      if (r.location_id === plan.location_id) byId.set(r.id, r);
    }
    for (const r of siteRacks) {
      if (r.location_id === plan.location_id && !byId.has(r.id)) {
        byId.set(r.id, r);
      }
    }
    return Array.from(byId.values());
  }, [plan?.location_id, planRacks, siteRacks]);
  const calibrated = useMemo(
    () => (plan ? isSpatialPlanCalibrated({ ...plan, calibrated: layout?.calibrated }) : false),
    [plan, layout?.calibrated],
  );
  const unplacedRoomRacks = useMemo(() => {
    if (!plan?.location_id) return [] as SpatialRackOption[];
    const placedIds = new Set(items.filter((i) => i.rack_id).map((i) => i.rack_id!));
    return directRoomRacks.filter((r) => !placedIds.has(r.id));
  }, [directRoomRacks, items, plan?.location_id]);

  const updateItemFields = useCallback(
    (itemId: string, patch: Partial<SpatialLayoutItem>) => {
      const next = itemsRef.current.map((item) =>
        item.id === itemId ? { ...item, ...patch } : item,
      );
      commitHistory(next);
    },
    [commitHistory],
  );

  const dragRafRef = useRef<number | null>(null);
  const pendingDragDeltaRef = useRef<{ dx: number; dy: number } | null>(null);
  const [resizeOpen, setResizeOpen] = useState(false);
  const [resizeWidthInput, setResizeWidthInput] = useState('');
  const [resizeDepthInput, setResizeDepthInput] = useState('');
  const [resizeSaving, setResizeSaving] = useState(false);

  const handleSavePlanDimensions = useCallback(async () => {
    if (!plan || !plan.id) return;
    const nextW = Number(resizeWidthInput);
    const nextD = Number(resizeDepthInput);
    if (!Number.isFinite(nextW) || nextW <= 0 || !Number.isFinite(nextD) || nextD <= 0) {
      setError(zh ? '请输入有效的机房宽度与纵深（大于 0 米）' : 'Enter valid positive width and depth (m)');
      return;
    }
    setResizeSaving(true);
    setError(null);
    try {
      const resp = await apiRequest<{ data?: SpatialPlan } | SpatialPlan>(
        `/api/spatial/plans/${encodeURIComponent(plan.id)}`,
        {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ width_m: nextW, depth_m: nextD }),
        },
      );
      const updatedPlan =
        resp && typeof resp === 'object' && 'data' in resp && resp.data
          ? (resp.data as SpatialPlan)
          : (resp as SpatialPlan);
      if (updatedPlan && updatedPlan.id === plan.id) {
        setLayout((prev) => (prev ? { ...prev, plan: updatedPlan, revision: updatedPlan.revision } : prev));
        setResizeOpen(false);
        setStatusNotice(zh ? `已更新机房尺寸为 ${updatedPlan.width_m}×${updatedPlan.depth_m} 米` : `Updated room size to ${updatedPlan.width_m}×${updatedPlan.depth_m}m`);
      }
    } catch (err: any) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setResizeSaving(false);
    }
  }, [plan, resizeDepthInput, resizeWidthInput, zh]);

  const handleCanvasPointerMove = useCallback(
    (e: React.PointerEvent<HTMLDivElement>) => {
      const drag = dragStateRef.current;
      if (drag) {
        const dxM = (e.clientX - drag.startClientX) / pxPerMeter;
        const dyM = (e.clientY - drag.startClientY) / pxPerMeter;
        const nextAnchorX = snapEnabled
          ? snapMetersToGrid(drag.anchorStartXM + dxM, gridM)
          : Number((drag.anchorStartXM + dxM).toFixed(3));
        const nextAnchorY = snapEnabled
          ? snapMetersToGrid(drag.anchorStartYM + dyM, gridM)
          : Number((drag.anchorStartYM + dyM).toFixed(3));
        const appliedDx = nextAnchorX - drag.anchorStartXM;
        const appliedDy = nextAnchorY - drag.anchorStartYM;
        if (Math.abs(appliedDx) > 1e-6 || Math.abs(appliedDy) > 1e-6) {
          drag.moved = true;
        }
        pendingDragDeltaRef.current = { dx: appliedDx, dy: appliedDy };
        if (dragRafRef.current === null) {
          dragRafRef.current = window.requestAnimationFrame(() => {
            dragRafRef.current = null;
            const activeDrag = dragStateRef.current;
            const delta = pendingDragDeltaRef.current;
            if (!activeDrag || !delta) return;
            setItems((prev) =>
              prev.map((item) => {
                const orig = activeDrag.startPositions[item.id];
                if (!orig) return item;
                return {
                  ...item,
                  x_m: Number((orig.x_m + delta.dx).toFixed(3)),
                  y_m: Number((orig.y_m + delta.dy).toFixed(3)),
                };
              }),
            );
          });
        }
        return;
      }

      const mq = marqueeRef.current;
      if (mq && canvasSurfaceRef.current) {
        const rect = canvasSurfaceRef.current.getBoundingClientRect();
        const curX = Math.max(0, Math.min(rect.width, e.clientX - rect.left));
        const curY = Math.max(0, Math.min(rect.height, e.clientY - rect.top));
        setMarqueeRect({
          x: Math.min(mq.startX, curX),
          y: Math.min(mq.startY, curY),
          w: Math.abs(curX - mq.startX),
          h: Math.abs(curY - mq.startY),
        });
      }
    },
    [gridM, pxPerMeter, snapEnabled],
  );

  const handleCanvasPointerUp = useCallback(() => {
    if (dragRafRef.current !== null) {
      window.cancelAnimationFrame(dragRafRef.current);
      dragRafRef.current = null;
    }
    const drag = dragStateRef.current;
    if (drag) {
      const delta = pendingDragDeltaRef.current;
      pendingDragDeltaRef.current = null;
      if (delta) {
        setItems((prev) =>
          prev.map((item) => {
            const orig = drag.startPositions[item.id];
            if (!orig) return item;
            return {
              ...item,
              x_m: Number((orig.x_m + delta.dx).toFixed(3)),
              y_m: Number((orig.y_m + delta.dy).toFixed(3)),
            };
          }),
        );
      }
      dragStateRef.current = null;
      if (drag.moved) {
        setPast((prev) => [...prev.slice(-(MAX_HISTORY - 1)), drag.snapshot]);
        setFuture([]);
        setDirty(true);
        setStatusNotice(null);
      }
    }

    const mq = marqueeRef.current;
    if (mq) {
      marqueeRef.current = null;
      if (marqueeRect && (marqueeRect.w > 6 || marqueeRect.h > 6)) {
        const hits: string[] = [];
        for (const item of itemsRef.current) {
          const pose = spatialItemTo2D(
            item,
            pxPerMeter,
            plan?.origin_x_m ?? 0,
            plan?.origin_y_m ?? 0,
          );
          const itemW = Math.max(36, pose.width_px);
          const itemH = Math.max(32, pose.depth_px);
          const intersects =
            pose.left_px < marqueeRect.x + marqueeRect.w &&
            pose.left_px + itemW > marqueeRect.x &&
            pose.top_px < marqueeRect.y + marqueeRect.h &&
            pose.top_px + itemH > marqueeRect.y;
          if (intersects) hits.push(item.id);
        }
        setSelectedIds((prev) => (mq.additive ? Array.from(new Set([...prev, ...hits])) : hits));
      } else if (!mq.additive) {
        setSelectedIds([]);
      }
      setMarqueeRect(null);
    }
  }, [marqueeRect, plan?.origin_x_m, plan?.origin_y_m, pxPerMeter]);

  const handleSaveLayout = useCallback(async () => {
    if (!plan || plan.id !== planId || loading) return;
    const targetPlanId = plan.id;
    const targetRevision = plan.revision;
    const reqSeq = loadSeqRef.current;
    setSaving(true);
    setError(null);
    setConflictBanner(null);
    setStatusNotice(null);
    try {
      const raw = await apiRequest<unknown>(
        `/api/spatial/plans/${encodeURIComponent(targetPlanId)}/layout`,
        {
          method: 'PUT',
          body: JSON.stringify({
            expected_revision: targetRevision,
            allow_collisions: allowCollisionSave,
            items: items.map(toSaveItemPayload),
          }),
        },
      );
      if (reqSeq !== loadSeqRef.current) return;
      const saved = normalizeLayoutResponse(raw);
      if (saved.plan?.id !== targetPlanId) return;
      setLayout(saved);
      setItems(saved.items);
      itemsRef.current = saved.items;
      setDirty(false);
      writeStoredDraft(targetPlanId, null);
      setPendingDraft(null);
      setStatusNotice(
        zh
          ? `已保存布局（修订 v${saved.plan.revision}）`
          : `Layout saved (revision v${saved.plan.revision})`,
      );
      onLayoutSaved?.(saved);
    } catch (err) {
      if (reqSeq !== loadSeqRef.current) return;
      if (err instanceof ApiError && err.status === 409) {
        setConflictBanner(
          zh
            ? `保存冲突（HTTP 409）：${err.message}。请先刷新最新布局后再编辑。`
            : `Revision conflict (HTTP 409): ${err.message}. Reload latest layout and re-apply your edits.`,
        );
      } else {
        setError(err instanceof Error ? err.message : String(err));
      }
    } finally {
      if (reqSeq === loadSeqRef.current) {
        setSaving(false);
      }
    }
  }, [allowCollisionSave, items, loading, onLayoutSaved, plan, planId, zh]);

  const handleStageDraft = useCallback(() => {
    if (!planId) return;
    const savedAt = new Date().toLocaleTimeString(zh ? 'zh-CN' : 'en-US', { hour12: false });
    const draft: StoredSpatialDraft = { items: itemsRef.current, savedAt };
    writeStoredDraft(planId, draft);
    setPendingDraft(null);
    setStatusNotice(
      zh
        ? `已暂存本地草稿（${itemsRef.current.length} 个图元 · ${savedAt}）`
        : `Draft staged locally (${itemsRef.current.length} items at ${savedAt})`,
    );
  }, [planId, zh]);

  const handleRestoreDraft = useCallback(() => {
    if (!pendingDraft) return;
    commitHistory(pendingDraft.items);
    setSelectedIds(pendingDraft.items[0]?.id ? [pendingDraft.items[0].id] : []);
    setPendingDraft(null);
    setStatusNotice(
      zh
        ? `已恢复暂存草稿（${pendingDraft.items.length} 个图元，点击“保存布局”将提交到服务端）`
        : `Restored draft (${pendingDraft.items.length} items)`,
    );
  }, [commitHistory, pendingDraft, zh]);

  const handleDiscardDraft = useCallback(() => {
    writeStoredDraft(planId, null);
    setPendingDraft(null);
    setStatusNotice(zh ? '已丢弃本地暂存草稿' : 'Local draft discarded');
  }, [planId, zh]);

  const handleUploadBackground = useCallback(
    async (file: File) => {
      if (!planId) return;
      setUploadingBg(true);
      setError(null);
      setStatusNotice(null);
      try {
        const form = new FormData();
        form.append('file', file);
        const metersPerPx = Number(bgMetersPerPxInput);
        if (Number.isFinite(metersPerPx) && metersPerPx > 0) {
          form.append('meters_per_px', String(metersPerPx));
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
    const defaultsByType: Partial<
      Record<LayoutItemType, { w: number; d: number; h: number; z: number; surface: MountSurface }>
    > = {
      rack: { w: 0.6, d: 1.2, h: 2.0, z: 0, surface: 'floor' },
      odf: { w: 0.6, d: 0.8, h: 2.0, z: 0, surface: 'floor' },
      crac: { w: 1.2, d: 0.9, h: 2.1, z: 0, surface: 'floor' },
      pdu: { w: 0.8, d: 0.8, h: 1.9, z: 0, surface: 'floor' },
      ups: { w: 0.8, d: 1.0, h: 1.8, z: 0, surface: 'floor' },
      battery: { w: 0.8, d: 0.8, h: 1.8, z: 0, surface: 'floor' },
      column: { w: 0.5, d: 0.5, h: 3.0, z: 0, surface: 'floor' },
      door: { w: 1.0, d: 0.2, h: 2.2, z: 0, surface: 'wall' },
      wall: { w: 2.0, d: 0.2, h: 3.0, z: 0, surface: 'floor' },
      fire: { w: 0.8, d: 0.6, h: 1.9, z: 0, surface: 'floor' },
      console: { w: 1.4, d: 0.8, h: 1.2, z: 0, surface: 'floor' },
      hotspot: { w: 0.5, d: 0.5, h: 0.4, z: 2.2, surface: 'ceiling' },
      asset: { w: 0.5, d: 0.5, h: 0.5, z: 0, surface: 'floor' },
      fiber_tray: { w: 4.0, d: 0.3, h: 0.12, z: 2.4, surface: 'ceiling' },
    };
    const dims = defaultsByType[itemType] ?? { w: 0.6, d: 0.8, h: 1.8, z: 0, surface: 'floor' as MountSurface };
    const unboundRack = itemType === 'rack'
      ? directRoomRacks.find((r) => !itemsRef.current.some((existing) => existing.rack_id === r.id))
      : undefined;
    const mountSurface: MountSurface =
      unboundRack?.mount_form === 'wall_mount'
        ? 'wall'
        : unboundRack?.mount_form === 'pillar_mount'
          ? 'pillar'
          : dims.surface;
    const placed = findCollisionFreePosition(
      plan,
      itemsRef.current,
      {
        item_type: itemType,
        width_m: dims.w,
        depth_m: dims.d,
        height_m: dims.h,
        z_m: dims.z,
        rotation_deg: 0,
        mount_surface: mountSurface,
      },
      gridM,
    );
    const typeLabel = zh
      ? (ITEM_TYPE_STYLES[itemType]?.labelZh || itemType)
      : (ITEM_TYPE_STYLES[itemType]?.labelEn || itemType.toUpperCase());
    const newItem: SpatialLayoutItem = {
      id,
      plan_id: plan?.id,
      item_type: itemType,
      label: unboundRack ? unboundRack.name : `${typeLabel}-${itemsRef.current.length + 1}`,
      rack_id: unboundRack ? unboundRack.id : null,
      x_m: placed.x_m,
      y_m: placed.y_m,
      z_m: dims.z,
      width_m: dims.w,
      depth_m: dims.d,
      height_m: dims.h,
      rotation_deg: 0,
      mount_surface: mountSurface,
      is_authoritative: unboundRack ? 1 : 0,
    };
    commitHistory([...itemsRef.current, newItem]);
    setSelectedIds([id]);
    if (!placed.foundFreeSlot) {
      setStatusNotice(
        zh
          ? '当前机房平面已接近排满，新图元已放入中心位置，请手动拖动或扩大机房尺寸。'
          : 'Floor plan is full; placed at center — please drag manually or expand room bounds.',
      );
    }
  }, [commitHistory, directRoomRacks, gridM, plan, zh]);

  const fiberEndpointItems = useMemo(
    () => items.filter((i) => i.item_type === 'rack' || i.item_type === 'odf'),
    [items],
  );
  const fiberOdfItems = useMemo(
    () => items.filter((i) => i.item_type === 'odf'),
    [items],
  );

  const FIBER_ROUTE_PALETTE = ['#2563eb', '#059669', '#7c3aed', '#0891b2', '#d97706', '#e11d48'];

  // Reset fiber calculator selections & load per-plan saved fiber routes when switching rooms
  useEffect(() => {
    setFiberSourceId('');
    setFiberTargetId('');
    setFiberOdfId('');
    if (!planId || typeof window === 'undefined') {
      setSavedFiberRoutes([]);
      return;
    }
    try {
      const raw = window.localStorage.getItem(`nexora.spatial.fiberRoutes.${planId}`);
      const parsed = raw ? JSON.parse(raw) : [];
      setSavedFiberRoutes(Array.isArray(parsed) ? parsed : []);
    } catch {
      setSavedFiberRoutes([]);
    }
  }, [planId]);

  useEffect(() => {
    if (!planId || typeof window === 'undefined') return;
    try {
      if (savedFiberRoutes.length === 0) {
        window.localStorage.removeItem(`nexora.spatial.fiberRoutes.${planId}`);
      } else {
        window.localStorage.setItem(
          `nexora.spatial.fiberRoutes.${planId}`,
          JSON.stringify(savedFiberRoutes),
        );
      }
    } catch {
      // Ignore storage quota errors
    }
  }, [planId, savedFiberRoutes]);

  // Clear deleted endpoints cleanly if user removes an item from the 2D canvas
  useEffect(() => {
    if (fiberSourceId && !items.some((i) => i.id === fiberSourceId)) setFiberSourceId('');
    if (fiberTargetId && !items.some((i) => i.id === fiberTargetId)) setFiberTargetId('');
    if (fiberOdfId && !items.some((i) => i.id === fiberOdfId)) setFiberOdfId('');
  }, [items, fiberSourceId, fiberTargetId, fiberOdfId]);

  const fiberRouteResult = useMemo(() => {
    if (!fiberCalcOpen || !plan || !fiberSourceId || !fiberTargetId || fiberSourceId === fiberTargetId) {
      return null;
    }
    return computeFiberRoute(plan, items, {
      sourceItemId: fiberSourceId,
      targetItemId: fiberTargetId,
      sourceU: fiberSourceU,
      targetU: fiberTargetU,
      odfItemId: fiberOdfId || null,
      routingMode: fiberMode,
    });
  }, [fiberCalcOpen, plan, items, fiberSourceId, fiberTargetId, fiberSourceU, fiberTargetU, fiberOdfId, fiberMode]);

  // Recompute all pinned fiber routes live whenever racks or trays move
  const computedSavedRoutes = useMemo(() => {
    if (!plan || savedFiberRoutes.length === 0) return [];
    const out: Array<{
      spec: (typeof savedFiberRoutes)[number];
      result: NonNullable<ReturnType<typeof computeFiberRoute>>;
    }> = [];
    for (const spec of savedFiberRoutes) {
      const res = computeFiberRoute(plan, items, {
        sourceItemId: spec.sourceItemId,
        targetItemId: spec.targetItemId,
        sourceU: spec.sourceU,
        targetU: spec.targetU,
        odfItemId: spec.odfItemId || null,
        routingMode: spec.routingMode,
      });
      if (res) {
        out.push({ spec, result: res });
      }
    }
    return out;
  }, [plan, items, savedFiberRoutes]);

  // Aggregate standard SKU BOM across all pinned routes
  const savedFiberBom = useMemo(() => {
    const counts = new Map<number, number>();
    let totalSkuM = 0;
    for (const { result } of computedSavedRoutes) {
      for (const hop of result.hops) {
        counts.set(hop.recommendedSkuM, (counts.get(hop.recommendedSkuM) || 0) + 1);
        totalSkuM += hop.recommendedSkuM;
      }
    }
    const breakdown = Array.from(counts.entries())
      .sort((a, b) => a[0] - b[0])
      .map(([sku, qty]) => `${sku}m×${qty}`)
      .join('、');
    return { totalSkuM, breakdown };
  }, [computedSavedRoutes]);

  const handleAddFiberRoute = useCallback(() => {
    if (!fiberSourceId || !fiberTargetId || fiberSourceId === fiberTargetId || !fiberRouteResult) return;
    setSavedFiberRoutes((prev) => {
      const nextColor = FIBER_ROUTE_PALETTE[prev.length % FIBER_ROUTE_PALETTE.length];
      return [
        ...prev,
        {
          id: `fr-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
          sourceItemId: fiberSourceId,
          targetItemId: fiberTargetId,
          sourceU: fiberSourceU,
          targetU: fiberTargetU,
          odfItemId: fiberOdfId,
          routingMode: fiberMode,
          color: nextColor,
        },
      ];
    });
  }, [fiberSourceId, fiberTargetId, fiberSourceU, fiberTargetU, fiberOdfId, fiberMode, fiberRouteResult]);

  const handleAddItem = useCallback(() => {
    addItemOfType(newItemType);
  }, [addItemOfType, newItemType]);

  const placeNextUnplacedRack = useCallback(() => {
    const target = unplacedRoomRacks[0];
    if (!target) return;
    const id = `item-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
    const mountSurface: MountSurface =
      target.mount_form === 'wall_mount'
        ? 'wall'
        : target.mount_form === 'pillar_mount'
          ? 'pillar'
          : 'floor';
    const placed = findCollisionFreePosition(
      plan,
      itemsRef.current,
      {
        item_type: 'rack',
        width_m: 0.6,
        depth_m: 1.0,
        height_m: 2.1,
        z_m: 0,
        rotation_deg: 0,
        mount_surface: mountSurface,
      },
      gridM,
    );
    const newItem: SpatialLayoutItem = {
      id,
      plan_id: plan?.id,
      item_type: 'rack',
      label: target.name,
      rack_id: target.id,
      x_m: placed.x_m,
      y_m: placed.y_m,
      z_m: 0,
      width_m: 0.6,
      depth_m: 1.0,
      height_m: 2.1,
      rotation_deg: 0,
      mount_surface: mountSurface,
      is_authoritative: 1,
    };
    commitHistory([...itemsRef.current, newItem]);
    setSelectedIds([id]);
    setStatusNotice(
      placed.foundFreeSlot
        ? (zh
            ? `已自动避让并放置机柜 ${target.name}，点击“保存布局”即可同步到 3D`
            : `Auto-placed rack ${target.name} without collision. Click Save Layout to sync 3D.`)
        : (zh
            ? `机房平面已接近排满，机柜 ${target.name} 已放入中心位置，请手动调整`
            : `Floor plan is full; rack ${target.name} placed at center.`),
    );
  }, [commitHistory, gridM, plan, unplacedRoomRacks, zh]);

  const handleDeleteSelected = useCallback(() => {
    if (selectedIds.length === 0) return;
    const delSet = new Set(selectedIds);
    const next = itemsRef.current.filter((item) => !delSet.has(item.id));
    commitHistory(next);
    setSelectedIds([]);
    setStatusNotice(
      zh
        ? `已删除选中的 ${delSet.size} 个图元（可点击“回撤”恢复）`
        : `Deleted ${delSet.size} selected item(s)`,
    );
  }, [commitHistory, selectedIds, zh]);

  const handleClearCanvas = useCallback(() => {
    if (itemsRef.current.length === 0) return;
    const prevCount = itemsRef.current.length;
    commitHistory([]);
    setSelectedIds([]);
    setStatusNotice(
      zh
        ? `已清空画布上全部 ${prevCount} 个图元（可点击“回撤”恢复）`
        : `Cleared ${prevCount} item(s) (click Undo to restore)`,
    );
  }, [commitHistory, zh]);

  const handleSelectAll = useCallback(() => {
    setSelectedIds(itemsRef.current.map((item) => item.id));
  }, []);

  const handleCopySelected = useCallback(() => {
    if (selectedIds.length === 0) return;
    const selectedSet = new Set(selectedIds);
    const copied = itemsRef.current
      .filter((item) => selectedSet.has(item.id))
      .map((item) => ({ ...item }));
    if (copied.length === 0) return;
    clipboardRef.current = copied;
    pasteStepRef.current = 0;
    setClipboardCount(copied.length);
    setStatusNotice(
      zh
        ? `已复制 ${copied.length} 个图元（按 Ctrl+V 或点“粘贴”放置）`
        : `Copied ${copied.length} item(s) — press Ctrl+V or click Paste`,
    );
  }, [selectedIds, zh]);

  const handlePasteClipboard = useCallback(() => {
    const source = clipboardRef.current;
    if (source.length === 0) return;
    pasteStepRef.current += 1;
    const step = pasteStepRef.current;
    const rawShiftX = 0.8 * step;
    const rawShiftY = 0.4 * step;
    const shiftX = snapEnabled ? snapMetersToGrid(rawShiftX, gridM) : Number(rawShiftX.toFixed(3));
    const shiftY = snapEnabled ? snapMetersToGrid(rawShiftY, gridM) : Number(rawShiftY.toFixed(3));
    const existingLabels = new Set(itemsRef.current.map((it) => it.label));
    const stampedBase = Date.now();

    const pasted: SpatialLayoutItem[] = source.map((orig, idx) => {
      const copyTag = zh ? '副本' : 'copy';
      const baseLabel = orig.label.replace(/(?:-副本\d*|-copy\d*)$/i, '');
      let candidate = `${baseLabel}-${copyTag}`;
      let counter = 2;
      while (existingLabels.has(candidate)) {
        candidate = `${baseLabel}-${copyTag}${counter}`;
        counter += 1;
      }
      existingLabels.add(candidate);
      return {
        ...orig,
        id: `item-${stampedBase}-${idx}-${Math.random().toString(36).slice(2, 6)}`,
        label: candidate,
        rack_id: null,
        is_authoritative: 0,
        x_m: Number((orig.x_m + shiftX).toFixed(3)),
        y_m: Number((orig.y_m + shiftY).toFixed(3)),
      };
    });

    commitHistory([...itemsRef.current, ...pasted]);
    setSelectedIds(pasted.map((it) => it.id));
    setStatusNotice(
      zh
        ? `已粘贴 ${pasted.length} 个图元（机柜副本已自动解除原机柜绑定，避免冲突）`
        : `Pasted ${pasted.length} item(s)`,
    );
  }, [commitHistory, gridM, snapEnabled, zh]);

  // Keyboard shortcuts (Ctrl+C/V, Ctrl+Z/Y, Ctrl+A, Delete/Backspace)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target?.isContentEditable) {
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'c') {
        if (selectedIds.length > 0) {
          e.preventDefault();
          handleCopySelected();
        }
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'v') {
        if (clipboardRef.current.length > 0) {
          e.preventDefault();
          handlePasteClipboard();
        }
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
        e.preventDefault();
        if (e.shiftKey) {
          handleRedo();
        } else {
          handleUndo();
        }
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'y') {
        e.preventDefault();
        handleRedo();
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a') {
        e.preventDefault();
        handleSelectAll();
        return;
      }
      if ((e.key === 'Delete' || e.key === 'Backspace') && selectedIds.length > 0) {
        e.preventDefault();
        handleDeleteSelected();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    handleCopySelected,
    handleDeleteSelected,
    handlePasteClipboard,
    handleRedo,
    handleSelectAll,
    handleUndo,
    selectedIds.length,
  ]);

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
    <div className={`flex flex-col gap-2.5 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-950 p-3.5 ${className}`}>
      {/* Toolbar (sticky above canvas scroll) */}
      <div className="flex flex-col gap-2 border-b border-slate-200 dark:border-slate-800 pb-2.5 shrink-0">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Layers className="h-4 w-4 text-cyan-500" />
            <div>
              <div className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                {plan?.name || (zh ? '空间 2D 平面编辑器' : 'Spatial 2D Room Editor')}
              </div>
              <div className="text-xs text-slate-500 dark:text-slate-400">
                {plan
                  ? (zh
                    ? `${plan.width_m.toFixed(1)}米 × ${plan.depth_m.toFixed(1)}米 · 修订 v${plan.revision} · ${planKindLabel(plan.plan_kind, true)} · 共 ${items.length} 个图元`
                    : `${plan.width_m.toFixed(1)}m × ${plan.depth_m.toFixed(1)}m · rev v${plan.revision} · ${plan.plan_kind} · ${items.length} items`)
                  : planId}
              </div>
            </div>
            {dirty && (
              <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] font-medium text-amber-600 dark:text-amber-400">
                {zh ? '未保存更改' : 'Unsaved'}
              </span>
            )}
            {selectedIds.length > 1 && (
              <span className="rounded-full bg-cyan-500/15 px-2 py-0.5 text-[11px] font-semibold text-cyan-600 dark:text-cyan-300">
                {zh ? `已选中 ${selectedIds.length} 项` : `${selectedIds.length} selected`}
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {/* Undo / Redo */}
            <div className="flex items-center rounded-lg border border-slate-200 dark:border-slate-700">
              <button
                type="button"
                disabled={past.length === 0}
                onClick={handleUndo}
                title={zh ? '回撤上一步 (Ctrl+Z)' : 'Undo (Ctrl+Z)'}
                className="inline-flex items-center gap-1 px-2 py-1 text-xs font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-35"
              >
                <Undo2 className="h-3.5 w-3.5" />
                <span>{zh ? '回撤' : 'Undo'}</span>
              </button>
              <button
                type="button"
                disabled={future.length === 0}
                onClick={handleRedo}
                title={zh ? '前进一步 (Ctrl+Y)' : 'Redo (Ctrl+Y)'}
                className="inline-flex items-center gap-1 border-l border-slate-200 dark:border-slate-700 px-2 py-1 text-xs font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-35"
              >
                <Redo2 className="h-3.5 w-3.5" />
                <span>{zh ? '前进' : 'Redo'}</span>
              </button>
            </div>

            {/* Copy / Paste */}
            <div className="flex items-center rounded-lg border border-slate-200 dark:border-slate-700">
              <button
                type="button"
                disabled={selectedIds.length === 0}
                onClick={handleCopySelected}
                title={zh ? '复制选中图元 (Ctrl+C)' : 'Copy Selected (Ctrl+C)'}
                className="inline-flex items-center gap-1 px-2 py-1 text-xs font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-35"
              >
                <Copy className="h-3.5 w-3.5" />
                <span>{zh ? '复制' : 'Copy'}</span>
              </button>
              <button
                type="button"
                disabled={clipboardCount === 0}
                onClick={handlePasteClipboard}
                title={zh ? '粘贴已复制图元 (Ctrl+V)' : 'Paste (Ctrl+V)'}
                className="inline-flex items-center gap-1 border-l border-slate-200 dark:border-slate-700 px-2 py-1 text-xs font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-35"
              >
                <ClipboardPaste className="h-3.5 w-3.5" />
                <span>{zh ? `粘贴${clipboardCount > 0 ? `(${clipboardCount})` : ''}` : 'Paste'}</span>
              </button>
            </div>

            {/* Batch operations: Select all, Delete selected, Clear canvas */}
            <button
              type="button"
              disabled={items.length === 0}
              onClick={handleSelectAll}
              title={zh ? '全选画布图元 (Ctrl+A)' : 'Select All (Ctrl+A)'}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 dark:border-slate-700 px-2 py-1 text-xs font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-35"
            >
              <CheckSquare className="h-3.5 w-3.5 text-cyan-500" />
              <span>{zh ? '全选' : 'Select All'}</span>
            </button>
            <button
              type="button"
              disabled={selectedIds.length === 0}
              onClick={handleDeleteSelected}
              title={zh ? '删除选中图元 (Delete，不删数据库机柜实体)' : 'Delete Selected (Delete)'}
              className="inline-flex items-center gap-1 rounded-lg border border-rose-500/35 bg-rose-500/10 px-2 py-1 text-xs font-medium text-rose-600 dark:text-rose-300 hover:bg-rose-500/20 disabled:opacity-35"
            >
              <Trash2 className="h-3.5 w-3.5" />
              <span>{zh ? `删除选中${selectedIds.length > 0 ? `(${selectedIds.length})` : ''}` : `Delete(${selectedIds.length})`}</span>
            </button>
            <button
              type="button"
              disabled={items.length === 0}
              onClick={handleClearCanvas}
              title={zh ? '清空画布所有图元（支持点击回撤恢复）' : 'Clear Canvas (undoable)'}
              className="inline-flex items-center gap-1 rounded-lg border border-amber-500/35 bg-amber-500/10 px-2 py-1 text-xs font-medium text-amber-700 dark:text-amber-300 hover:bg-amber-500/20 disabled:opacity-35"
            >
              <Eraser className="h-3.5 w-3.5" />
              <span>{zh ? '清空' : 'Clear'}</span>
            </button>

            {/* Room Dimensions Editor */}
            {plan && (
              <div className="relative">
                <button
                  type="button"
                  disabled={!isPlanReady}
                  onClick={() => {
                    setResizeWidthInput(String(plan.width_m));
                    setResizeDepthInput(String(plan.depth_m));
                    setResizeOpen((v) => !v);
                  }}
                  title={zh ? '修改机房平面宽×深尺寸' : 'Resize room plan dimensions'}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 dark:border-slate-700 px-2 py-1 text-xs font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-40"
                >
                  <span>{plan.width_m}×{plan.depth_m}m</span>
                </button>
                {resizeOpen && (
                  <div className="absolute right-0 top-full z-40 mt-1 w-60 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 p-3 shadow-xl">
                    <div className="mb-2 text-xs font-semibold text-slate-800 dark:text-slate-100">
                      {zh ? '调整机房平面尺寸 (米)' : 'Resize Plan (m)'}
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <label className="text-[11px] text-slate-500">
                        {zh ? '宽 (m)' : 'Width (m)'}
                        <input
                          type="number"
                          min={1}
                          step="0.5"
                          value={resizeWidthInput}
                          onChange={(e) => setResizeWidthInput(e.target.value)}
                          className="mt-0.5 w-full rounded border border-slate-300 dark:border-slate-600 bg-transparent px-2 py-1 text-xs text-slate-900 dark:text-white"
                        />
                      </label>
                      <label className="text-[11px] text-slate-500">
                        {zh ? '深 (m)' : 'Depth (m)'}
                        <input
                          type="number"
                          min={1}
                          step="0.5"
                          value={resizeDepthInput}
                          onChange={(e) => setResizeDepthInput(e.target.value)}
                          className="mt-0.5 w-full rounded border border-slate-300 dark:border-slate-600 bg-transparent px-2 py-1 text-xs text-slate-900 dark:text-white"
                        />
                      </label>
                    </div>
                    <div className="mt-2.5 flex justify-end gap-1.5">
                      <button
                        type="button"
                        onClick={() => setResizeOpen(false)}
                        className="rounded border border-slate-200 dark:border-slate-700 px-2 py-1 text-[11px] text-slate-600 dark:text-slate-300"
                      >
                        {zh ? '取消' : 'Cancel'}
                      </button>
                      <button
                        type="button"
                        disabled={resizeSaving}
                        onClick={() => void handleSavePlanDimensions()}
                        className="rounded bg-cyan-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
                      >
                        {resizeSaving ? (zh ? '保存中…' : 'Saving…') : (zh ? '应用尺寸' : 'Apply')}
                      </button>
                    </div>
                  </div>
                )}
              </div>
            )}

            {/* Local Draft Stage, Reload, Save */}
            <button
              type="button"
              disabled={!isPlanReady}
              onClick={handleStageDraft}
              title={zh ? '暂存当前草稿到浏览器本地，不立即写入服务器' : 'Stage draft locally'}
              className="inline-flex items-center gap-1 rounded-lg border border-indigo-500/35 bg-indigo-500/10 px-2.5 py-1 text-xs font-medium text-indigo-600 dark:text-indigo-300 hover:bg-indigo-500/20 disabled:opacity-40"
            >
              <Archive className="h-3.5 w-3.5" />
              <span>{zh ? '暂存' : 'Stage'}</span>
            </button>
            <button
              type="button"
              onClick={() => void loadLayout()}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 dark:border-slate-700 px-2 py-1 text-xs font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              {zh ? '刷新' : 'Reload'}
            </button>
            <button
              type="button"
              disabled={saving || !isPlanReady}
              onClick={() => void handleSaveLayout()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-600 px-3 py-1 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
            >
              <Save className="h-3.5 w-3.5" />
              {saving ? (zh ? '保存中…' : 'Saving…') : (zh ? '保存布局' : 'Save Layout')}
            </button>
          </div>
        </div>

        {/* Second row: Quick Add + Snap + Zoom + Background upload */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1">
            {([
              ['rack', zh ? '+机柜' : '+Rack'],
              ['odf', zh ? '+ODF' : '+ODF'],
              ['fiber_tray', zh ? '+光纤槽道' : '+Fiber Tray'],
              ['crac', zh ? '+空调' : '+CRAC'],
              ['pdu', zh ? '+电柜' : '+PDU'],
              ['column', zh ? '+立柱' : '+Column'],
            ] as const).map(([quickType, quickLabel]) => (
              <button
                key={quickType}
                type="button"
                onClick={() => addItemOfType(quickType)}
                className={`inline-flex items-center gap-0.5 rounded-lg border px-2 py-1 text-[11px] font-medium ${
                  quickType === 'fiber_tray'
                    ? 'border-amber-500/45 bg-amber-500/15 text-amber-700 dark:text-amber-300 hover:bg-amber-500/25'
                    : 'border-cyan-500/35 bg-cyan-500/10 text-cyan-600 dark:text-cyan-300 hover:bg-cyan-500/20'
                }`}
              >
                {quickLabel}
              </button>
            ))}
            <button
              type="button"
              onClick={() => {
                setFiberCalcOpen((prev) => {
                  const next = !prev;
                  if (next && (!fiberSourceId || !fiberTargetId) && fiberEndpointItems.length >= 2) {
                    setFiberSourceId((cur) => cur || fiberEndpointItems[0].id);
                    setFiberTargetId((cur) => cur || fiberEndpointItems[1].id);
                  }
                  return next;
                });
              }}
              className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-[11px] font-semibold transition-colors ${
                fiberCalcOpen
                  ? 'border-blue-600 bg-blue-600 text-white shadow-sm'
                  : 'border-blue-500/40 bg-blue-500/10 text-blue-700 dark:text-blue-300 hover:bg-blue-500/20'
              }`}
            >
              <Cable className="h-3.5 w-3.5" />
              <span>{zh ? '光纤长度测算 (L2)' : 'Fiber Calc (L2)'}</span>
            </button>
            {unplacedRoomRacks.length > 0 && (
              <button
                type="button"
                onClick={placeNextUnplacedRack}
                title={
                  zh
                    ? `一键放入本机房尚未在平面图摆放的机柜（下一台：${unplacedRoomRacks[0]?.name}）`
                    : `Place next unplaced rack (${unplacedRoomRacks[0]?.name})`
                }
                className="inline-flex items-center gap-1 rounded-lg border border-amber-500/45 bg-amber-500/15 px-2.5 py-1 text-[11px] font-semibold text-amber-700 dark:text-amber-300 hover:bg-amber-500/25"
              >
                <Plus className="h-3 w-3" />
                {zh ? `待摆放机柜 (${unplacedRoomRacks.length})` : `Place Rack (${unplacedRoomRacks.length})`}
              </button>
            )}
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
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 dark:border-slate-700 px-2 py-1 text-xs font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
            >
              <Plus className="h-3.5 w-3.5" />
              {zh ? '添加' : 'Add'}
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <label className="flex items-center gap-1 rounded-lg border border-slate-200 dark:border-slate-700 px-2 py-1 text-xs text-slate-700 dark:text-slate-300">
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
                  {zh ? `${step} 米` : `${step}m`}
                </option>
              ))}
            </select>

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
                {zh ? `${pxPerMeter} 像素/米` : `${pxPerMeter}px/m`}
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
          </div>
        </div>
      </div>

      {/* Banners: Local Draft Recovery, 409 Conflict, Background Uncalibrated, Collisions, Error, Notice */}
      {pendingDraft && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-indigo-500/40 bg-indigo-500/10 px-3 py-1.5 text-xs text-indigo-700 dark:text-indigo-300 shrink-0"
        >
          <span>
            {zh
              ? `检测到本地暂存草稿（${pendingDraft.items.length} 个图元 · 暂存于 ${pendingDraft.savedAt || '此前'}）`
              : `Local draft found (${pendingDraft.items.length} items staged at ${pendingDraft.savedAt || 'earlier'})`}
          </span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={handleRestoreDraft}
              className="rounded bg-indigo-600 px-2.5 py-0.5 text-[11px] font-semibold text-white hover:bg-indigo-500"
            >
              {zh ? '恢复暂存' : 'Restore Draft'}
            </button>
            <button
              type="button"
              onClick={handleDiscardDraft}
              className="rounded border border-indigo-500/40 px-2 py-0.5 text-[11px] hover:bg-indigo-500/15"
            >
              {zh ? '丢弃暂存' : 'Discard'}
            </button>
          </div>
        </div>
      )}

      {conflictBanner && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-1.5 text-xs text-red-700 dark:text-red-300 shrink-0"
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

      {plan && Boolean(plan.background_storage_key) && !calibrated && (
        <div
          role="status"
          className="flex items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs text-amber-800 dark:text-amber-300 shrink-0"
        >
          <Crosshair className="h-4 w-4 shrink-0 text-amber-500" />
          <span>
            {zh
              ? '底图未设比例尺：请填写“比例尺(米/像素)”后重新上传底图，以校准物理尺寸。'
              : 'Uncalibrated floorplan: set meters_per_px to align the uploaded background.'}
          </span>
        </div>
      )}

      {liveCollisions.length > 0 && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs text-rose-700 dark:text-rose-300 shrink-0"
        >
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 shrink-0 text-rose-500" />
            <span>
              {zh
                ? `检测到 ${liveCollisions.length} 处空间重叠：`
                : `${liveCollisions.length} spatial collision(s) detected: `}
              {liveCollisions
                .slice(0, 3)
                .map(
                  (c) =>
                    `${c.item_a_label || c.item_a_id} ↔ ${c.item_b_label || c.item_b_id}`,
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
            {zh ? '允许带重叠草稿保存' : 'Allow saving with collisions'}
          </label>
        </div>
      )}

      {error && (
        <div className="rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-1.5 text-xs text-red-700 dark:text-red-300 shrink-0">
          {error}
        </div>
      )}

      {statusNotice && (
        <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-1.5 text-xs text-emerald-700 dark:text-emerald-300 shrink-0">
          {statusNotice}
        </div>
      )}

      {/* L2 Fiber Optic Route & Length Calculator Bar */}
      {fiberCalcOpen && (
        <div className="rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50/95 dark:bg-slate-900/90 px-3 py-2.5 text-xs shrink-0 space-y-2 shadow-sm">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 font-semibold text-slate-800 dark:text-slate-100">
              <Cable className="h-3.5 w-3.5 text-blue-600 dark:text-blue-400" />
              {zh ? 'L2 光纤长度测算' : 'L2 Fiber Length Calculator'}
            </span>
            <select
              value={fiberSourceId}
              onChange={(e) => {
                const next = e.target.value;
                setFiberSourceId(next);
                if (next && next === fiberOdfId) setFiberOdfId('');
              }}
              className="rounded-md border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-950 px-2 py-1 text-xs text-slate-800 dark:text-slate-100"
            >
              <option value="">{zh ? '选择起点机柜 A' : 'Source Rack A'}</option>
              {fiberEndpointItems.map((it) => (
                <option key={it.id} value={it.id} disabled={it.id === fiberTargetId}>
                  {it.label} ({it.x_m.toFixed(1)}, {it.y_m.toFixed(1)}m)
                </option>
              ))}
            </select>
            <label className="inline-flex items-center gap-1 text-[11px] text-slate-600 dark:text-slate-300">
              <span>U:</span>
              <input
                type="number"
                min={1}
                max={48}
                value={fiberSourceU}
                onChange={(e) => setFiberSourceU(Math.max(1, Math.min(48, Number(e.target.value) || 21)))}
                className="w-12 rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-950 px-1.5 py-0.5 text-xs text-slate-800 dark:text-slate-100"
              />
            </label>
            <button
              type="button"
              title={zh ? '互换起点与终点' : 'Swap source and target'}
              onClick={() => {
                setFiberSourceId(fiberTargetId);
                setFiberTargetId(fiberSourceId);
                setFiberSourceU(fiberTargetU);
                setFiberTargetU(fiberSourceU);
              }}
              className="rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-950 px-1.5 py-0.5 text-[11px] text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800"
            >
              ⇄
            </button>
            <select
              value={fiberTargetId}
              onChange={(e) => {
                const next = e.target.value;
                setFiberTargetId(next);
                if (next && next === fiberOdfId) setFiberOdfId('');
              }}
              className="rounded-md border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-950 px-2 py-1 text-xs text-slate-800 dark:text-slate-100"
            >
              <option value="">{zh ? '选择终点机柜 B' : 'Target Rack B'}</option>
              {fiberEndpointItems.map((it) => (
                <option key={it.id} value={it.id} disabled={it.id === fiberSourceId}>
                  {it.label} ({it.x_m.toFixed(1)}, {it.y_m.toFixed(1)}m)
                </option>
              ))}
            </select>
            <label className="inline-flex items-center gap-1 text-[11px] text-slate-600 dark:text-slate-300">
              <span>U:</span>
              <input
                type="number"
                min={1}
                max={48}
                value={fiberTargetU}
                onChange={(e) => setFiberTargetU(Math.max(1, Math.min(48, Number(e.target.value) || 21)))}
                className="w-12 rounded border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-950 px-1.5 py-0.5 text-xs text-slate-800 dark:text-slate-100"
              />
            </label>
            {fiberOdfItems.length > 0 && (
              <select
                value={fiberOdfId}
                onChange={(e) => setFiberOdfId(e.target.value)}
                className="rounded-md border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-950 px-2 py-1 text-xs text-slate-800 dark:text-slate-100"
              >
                <option value="">{zh ? '直连（不经 ODF）' : 'Direct (No ODF)'}</option>
                {fiberOdfItems
                  .filter((it) => it.id !== fiberSourceId && it.id !== fiberTargetId)
                  .map((it) => (
                    <option key={it.id} value={it.id}>
                      {zh ? `经由 ${it.label}` : `Via ${it.label}`}
                    </option>
                  ))}
              </select>
            )}
            <div className="inline-flex rounded-md border border-slate-300 dark:border-slate-700 overflow-hidden">
              <button
                type="button"
                onClick={() => setFiberMode('overhead')}
                className={`px-2.5 py-1 text-[11px] font-medium transition-colors ${
                  fiberMode === 'overhead'
                    ? 'bg-blue-600 text-white'
                    : 'bg-white dark:bg-slate-950 text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800'
                }`}
              >
                {zh ? '上走线 (2.4m)' : 'Overhead'}
              </button>
              <button
                type="button"
                onClick={() => setFiberMode('underfloor')}
                className={`px-2.5 py-1 text-[11px] font-medium transition-colors ${
                  fiberMode === 'underfloor'
                    ? 'bg-blue-600 text-white'
                    : 'bg-white dark:bg-slate-950 text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800'
                }`}
              >
                {zh ? '下走线 (-0.4m)' : 'Underfloor'}
              </button>
            </div>
            <button
              type="button"
              disabled={!fiberRouteResult}
              onClick={handleAddFiberRoute}
              className="inline-flex items-center gap-1 rounded-md bg-blue-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-blue-700 disabled:opacity-40"
            >
              <Plus className="h-3.5 w-3.5" />
              {zh ? '添加走线' : 'Add Route'}
            </button>
          </div>

          {fiberRouteResult ? (
            <div className="rounded-lg border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-950/80 px-3 py-2 space-y-1.5">
              <div className="flex flex-wrap items-center justify-between gap-2 pb-1 border-b border-slate-100 dark:border-slate-800/80">
                <span className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-medium ${
                  fiberRouteResult.resolution === 'tray_graph'
                    ? 'bg-blue-50 dark:bg-blue-950/60 text-blue-700 dark:text-blue-300 border border-blue-200 dark:border-blue-800'
                    : 'bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 border border-indigo-200 dark:border-indigo-800'
                }`}>
                  {fiberRouteResult.resolution === 'tray_graph'
                    ? (zh ? `沿光纤槽道图最短路（${fiberRouteResult.traySegmentCount} 段槽道）` : `Tray Graph (${fiberRouteResult.traySegmentCount} segments)`)
                    : (zh ? '未绘制连通光纤槽道 · 按正交路径估算' : 'Orthogonal Fallback (No connected tray)')}
                </span>
                <span className="text-[11px] font-semibold text-slate-700 dark:text-slate-200">
                  {zh ? '总精确长度 ' : 'Total '}
                  <span className="font-mono text-slate-900 dark:text-white">{fiberRouteResult.totalExactLengthM.toFixed(2)}m</span>
                  {' · '}
                  <span className="text-blue-700 dark:text-blue-300">
                    {fiberRouteResult.hops.length > 1
                      ? (zh ? `共 ${fiberRouteResult.hops.length} 段领料合计 ${fiberRouteResult.totalRecommendedSkuM}m` : `${fiberRouteResult.hops.length} cords · ${fiberRouteResult.totalRecommendedSkuM}m`)
                      : (zh ? `建议领料 ${fiberRouteResult.totalRecommendedSkuM}m` : `Order ${fiberRouteResult.totalRecommendedSkuM}m`)}
                  </span>
                </span>
              </div>
              <div className="flex flex-col gap-1">
                {fiberRouteResult.hops.map((hop, idx) => (
                  <div
                    key={`${hop.fromItemId}-${hop.toItemId}-${idx}`}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-slate-50/80 dark:bg-slate-900/60 px-2.5 py-1 border-l-2 border-blue-500"
                  >
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-slate-600 dark:text-slate-300">
                      <span className="font-semibold text-slate-900 dark:text-slate-100">
                        {hop.fromLabel} → {hop.toLabel}
                      </span>
                      <span>
                        {zh
                          ? `垂直 ${hop.verticalSourceM}+${hop.verticalTargetM}m · 水平 ${hop.horizontalWithMarginM}m · 柜内/盘留 ${(hop.inRackDressingM + hop.serviceLoopSlackM).toFixed(1)}m`
                          : `V ${hop.verticalSourceM}+${hop.verticalTargetM}m · H ${hop.horizontalWithMarginM}m · Slack ${(hop.inRackDressingM + hop.serviceLoopSlackM).toFixed(1)}m`}
                      </span>
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      <span className="font-mono text-[11px] text-slate-700 dark:text-slate-200">
                        {hop.exactLengthM.toFixed(2)}m
                      </span>
                      <span className="rounded-md bg-blue-600 px-2 py-0.5 text-[11px] font-semibold text-white">
                        {zh ? `建议领料 ${hop.recommendedSkuM}m` : `Order ${hop.recommendedSkuM}m`}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ) : (
            <div className="text-[11px] text-slate-500 dark:text-slate-400">
              {zh
                ? '请在平面图中放置至少 2 个机柜（或 ODF）并选择起点与终点；点击“+ 添加走线”可叠加规划多条光纤路径。'
                : 'Place at least 2 racks/ODFs, select source & target, and click Add Route to plan multiple fibers.'}
            </div>
          )}

          {/* Pinned Multi-Fiber Route List & Aggregated SKU BOM */}
          {computedSavedRoutes.length > 0 && (
            <div className="rounded-lg border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-950/80 px-3 py-2 space-y-1.5">
              <div className="flex flex-wrap items-center justify-between gap-2 pb-1 border-b border-slate-100 dark:border-slate-800/80">
                <span className="text-[11px] font-semibold text-slate-700 dark:text-slate-200">
                  {zh
                    ? `已规划多条光纤（${computedSavedRoutes.length} 条）· 领料汇总：${savedFiberBom.breakdown}（共 ${savedFiberBom.totalSkuM}m）`
                    : `Planned Routes (${computedSavedRoutes.length}) · BOM: ${savedFiberBom.breakdown} (${savedFiberBom.totalSkuM}m)`}
                </span>
                <button
                  type="button"
                  onClick={() => setSavedFiberRoutes([])}
                  className="text-[11px] font-medium text-rose-600 hover:text-rose-700 dark:text-rose-400"
                >
                  {zh ? '清空清单' : 'Clear All'}
                </button>
              </div>
              <div className="flex flex-col gap-1 max-h-28 overflow-y-auto pr-1">
                {computedSavedRoutes.map(({ spec, result }, idx) => (
                  <div
                    key={spec.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-slate-50/80 dark:bg-slate-900/60 px-2.5 py-1 text-[11px]"
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <span
                        className="h-2.5 w-2.5 shrink-0 rounded-full"
                        style={{ backgroundColor: spec.color }}
                      />
                      <span className="font-semibold text-slate-800 dark:text-slate-100 truncate">
                        #{idx + 1} {result.hops[0]?.fromLabel}(U{spec.sourceU}) →{' '}
                        {result.hops.length > 1
                          ? `${result.hops[0]?.toLabel} → ${result.hops[1]?.toLabel}(U${spec.targetU})`
                          : `${result.hops[0]?.toLabel}(U${spec.targetU})`}
                      </span>
                      <span className="text-[10px] text-slate-500">
                        {spec.routingMode === 'underfloor' ? (zh ? '下走线' : 'Underfloor') : (zh ? '上走线' : 'Overhead')}
                      </span>
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      <span className="font-mono text-slate-700 dark:text-slate-200">
                        {result.totalExactLengthM.toFixed(1)}m
                      </span>
                      <span
                        className="rounded px-1.5 py-0.5 text-[10px] font-semibold text-white"
                        style={{ backgroundColor: spec.color }}
                      >
                        {result.hops.map((h) => `${h.recommendedSkuM}m`).join(' + ')}
                      </span>
                      <button
                        type="button"
                        title={zh ? '移除该条走线' : 'Remove route'}
                        onClick={() =>
                          setSavedFiberRoutes((prev) => prev.filter((r) => r.id !== spec.id))
                        }
                        className="rounded px-1 text-slate-400 hover:bg-rose-500/10 hover:text-rose-600"
                      >
                        ×
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Main Split: 2D Canvas + Property Inspector */}
      <div className="grid flex-1 min-h-0 grid-cols-1 gap-3 lg:grid-cols-[minmax(0,1fr)_280px]">
        {/* Interactive 2D Metric Canvas */}
        <div className="relative min-h-[420px] overflow-auto rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-100 dark:bg-slate-900 p-4">
          <div
            ref={canvasSurfaceRef}
            onPointerDown={(e) => {
              if (e.button !== 0 || !canvasSurfaceRef.current) return;
              const rect = canvasSurfaceRef.current.getBoundingClientRect();
              const startX = Math.max(0, e.clientX - rect.left);
              const startY = Math.max(0, e.clientY - rect.top);
              marqueeRef.current = {
                startX,
                startY,
                additive: e.ctrlKey || e.metaKey || e.shiftKey,
              };
              setMarqueeRect({ x: startX, y: startY, w: 0, h: 0 });
            }}
            onPointerMove={handleCanvasPointerMove}
            onPointerUp={handleCanvasPointerUp}
            onPointerLeave={handleCanvasPointerUp}
            style={{
              width: `${roomWidthPx}px`,
              height: `${roomDepthPx}px`,
              backgroundImage: `linear-gradient(to right, rgba(148,163,184,0.22) 1px, transparent 1px), linear-gradient(to bottom, rgba(148,163,184,0.22) 1px, transparent 1px)`,
              backgroundSize: `${gridStepPx}px ${gridStepPx}px`,
            }}
            className="relative select-none rounded-lg border-2 border-slate-400/60 dark:border-slate-600 bg-white dark:bg-slate-950 shadow-inner"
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

            {/* Origin & hint */}
            <div className="pointer-events-none absolute left-1.5 top-1 flex items-center gap-2 text-[10px] text-slate-400">
              <span className="font-mono">
                ({(plan?.origin_x_m ?? 0).toFixed(1)}m, {(plan?.origin_y_m ?? 0).toFixed(1)}m)
              </span>
              <span>
                {zh ? '空白处拖拽框选 · Ctrl+点击多选 · 选中图元可整体拖动 · 双击机柜进U位图' : 'Drag empty area to box-select · Ctrl+Click multi-select · Double-click rack to open'}
              </span>
            </div>

            {/* L2 Fiber Optic Route Polylines (renders ALL pinned routes + live preview simultaneously, z-[5] below labels) */}
            {(computedSavedRoutes.length > 0 || (fiberCalcOpen && fiberRouteResult)) && (() => {
              const allRoutesToDraw: Array<{
                key: string;
                color: string;
                isPreview: boolean;
                offsetIdx: number;
                hops: NonNullable<ReturnType<typeof computeFiberRoute>>['hops'];
              }> = computedSavedRoutes.map((entry, idx) => ({
                key: entry.spec.id,
                color: entry.spec.color,
                isPreview: false,
                offsetIdx: idx,
                hops: entry.result.hops,
              }));

              // Add live preview route if calculator is open and it's not an exact duplicate of an already pinned route
              if (fiberCalcOpen && fiberRouteResult) {
                const alreadyPinned = savedFiberRoutes.some(
                  (r) =>
                    r.sourceItemId === fiberSourceId &&
                    r.targetItemId === fiberTargetId &&
                    r.odfItemId === fiberOdfId &&
                    r.routingMode === fiberMode,
                );
                if (!alreadyPinned) {
                  allRoutesToDraw.push({
                    key: '__preview__',
                    color: fiberRouteResult.resolution === 'tray_graph' ? '#2563eb' : '#6366f1',
                    isPreview: true,
                    offsetIdx: allRoutesToDraw.length,
                    hops: fiberRouteResult.hops,
                  });
                }
              }

              const originX = plan?.origin_x_m ?? 0;
              const originY = plan?.origin_y_m ?? 0;

              return (
                <>
                  <svg
                    width={roomWidthPx}
                    height={roomDepthPx}
                    className="pointer-events-none absolute inset-0 z-[5]"
                  >
                    {allRoutesToDraw.map((route) => {
                      const parallelShift = ((route.offsetIdx % 5) - Math.min(2, Math.floor(allRoutesToDraw.length / 2))) * 4;
                      return route.hops.map((hop, hopIdx) => {
                        const pts = hop.path2D.map((p) => ({
                          x: (p.x_m - originX) * pxPerMeter + parallelShift,
                          y: (p.y_m - originY) * pxPerMeter + parallelShift,
                        }));
                        const pointsAttr = pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ');
                        const isTray = hop.resolution === 'tray_graph';
                        return (
                          <g key={`fiber-line-${route.key}-${hopIdx}`}>
                            <polyline
                              points={pointsAttr}
                              fill="none"
                              stroke="#ffffff"
                              strokeWidth={route.isPreview ? 4.5 : 5}
                              strokeLinecap="round"
                              strokeLinejoin="round"
                              opacity={route.isPreview ? 0.65 : 0.85}
                            />
                            <polyline
                              points={pointsAttr}
                              fill="none"
                              stroke={route.color}
                              strokeWidth={route.isPreview ? 2.25 : 2.85}
                              strokeLinecap="round"
                              strokeLinejoin="round"
                              strokeDasharray={isTray && !route.isPreview ? undefined : '7 5'}
                              opacity={route.isPreview ? 0.78 : 0.95}
                            />
                          </g>
                        );
                      });
                    })}
                  </svg>

                  {/* Floating Length Pills placed at each hop's longest open segment midpoint (z-30) */}
                  <svg
                    width={roomWidthPx}
                    height={roomDepthPx}
                    className="pointer-events-none absolute inset-0 z-30"
                  >
                    {allRoutesToDraw.map((route) => {
                      const parallelShift = ((route.offsetIdx % 5) - Math.min(2, Math.floor(allRoutesToDraw.length / 2))) * 4;
                      return route.hops.map((hop, hopIdx) => {
                        const pts = hop.path2D.map((p) => ({
                          x: (p.x_m - originX) * pxPerMeter + parallelShift,
                          y: (p.y_m - originY) * pxPerMeter + parallelShift,
                        }));
                        let labelX = pts[0]?.x ?? 48;
                        let labelY = pts[0]?.y ?? 20;
                        let bestLen = -1;
                        for (let i = 1; i < pts.length; i++) {
                          const a = pts[i - 1];
                          const b = pts[i];
                          const segLen = Math.hypot(b.x - a.x, b.y - a.y);
                          if (segLen > bestLen) {
                            bestLen = segLen;
                            const mx = (a.x + b.x) / 2;
                            const my = (a.y + b.y) / 2;
                            const isMostlyHorizontal = Math.abs(b.x - a.x) >= Math.abs(b.y - a.y);
                            const stagger = (route.offsetIdx % 3) * 20;
                            labelX = isMostlyHorizontal ? mx : mx + 52;
                            labelY = isMostlyHorizontal ? my - 16 - stagger : my + stagger;
                          }
                        }
                        labelX = Math.max(48, Math.min(roomWidthPx - 48, labelX));
                        labelY = Math.max(16, Math.min(roomDepthPx - 14, labelY));

                        const pillText = `${hop.exactLengthM.toFixed(1)}m · 领${hop.recommendedSkuM}m`;
                        const pillW = Math.max(84, pillText.length * 6.8 + 14);
                        return (
                          <g
                            key={`fiber-pill-${route.key}-${hopIdx}`}
                            transform={`translate(${labelX.toFixed(1)}, ${labelY.toFixed(1)})`}
                          >
                            <rect
                              x={-pillW / 2}
                              y={-10}
                              width={pillW}
                              height={20}
                              rx={10}
                              fill="#ffffff"
                              stroke={route.color}
                              strokeWidth={1.35}
                              opacity={0.96}
                            />
                            <text
                              x={0}
                              y={3.5}
                              textAnchor="middle"
                              fill="#1e293b"
                              fontSize={10}
                              fontWeight="600"
                            >
                              {pillText}
                            </text>
                          </g>
                        );
                      });
                    })}
                  </svg>
                </>
              );
            })()}

            {/* Marquee Selection Box */}
            {marqueeRect && marqueeRect.w > 3 && marqueeRect.h > 3 && (
              <div
                style={{
                  left: `${marqueeRect.x}px`,
                  top: `${marqueeRect.y}px`,
                  width: `${marqueeRect.w}px`,
                  height: `${marqueeRect.h}px`,
                }}
                className="pointer-events-none absolute z-30 rounded border border-dashed border-cyan-500 bg-cyan-500/15"
              />
            )}

            {/* Layout Items */}
            {items.map((item) => {
              const pose = spatialItemTo2D(
                item,
                pxPerMeter,
                plan?.origin_x_m ?? 0,
                plan?.origin_y_m ?? 0,
              );
              const style = ITEM_TYPE_STYLES[item.item_type] || ITEM_TYPE_STYLES.rack;
              const isSelected = selectedIdSet.has(item.id);
              const isColliding = collidingIds.has(item.id);
              const isElevated = item.mount_surface !== 'floor' || item.z_m !== 0;
              const isFiberEndpoint =
                fiberCalcOpen &&
                (item.id === fiberSourceId || item.id === fiberTargetId || item.id === fiberOdfId);

              return (
                <div
                  key={item.id}
                  role="button"
                  tabIndex={0}
                  title={`${item.label} (${zh ? style.labelZh : style.labelEn})${item.rack_id ? (zh ? ' · 双击进入机柜 U 位图' : ' · Double-click to open rack') : ''}`}
                  onClick={(e) => {
                    e.stopPropagation();
                    if (e.ctrlKey || e.metaKey || e.shiftKey) {
                      setSelectedIds((prev) =>
                        prev.includes(item.id)
                          ? prev.filter((id) => id !== item.id)
                          : [...prev, item.id],
                      );
                    } else {
                      setSelectedIds([item.id]);
                    }
                  }}
                  onDoubleClick={(e) => {
                    e.stopPropagation();
                    if (item.rack_id && onOpenRack) {
                      onOpenRack(item.rack_id);
                    }
                  }}
                  onPointerDown={(e) => {
                    e.stopPropagation();
                    if (e.button !== 0) return;
                    const additive = e.ctrlKey || e.metaKey || e.shiftKey;
                    const activeSet =
                      !additive && selectedIdSet.has(item.id)
                        ? Array.from(selectedIdSet)
                        : additive
                          ? Array.from(new Set([...selectedIds, item.id]))
                          : [item.id];
                    if (!additive && !selectedIdSet.has(item.id)) {
                      setSelectedIds([item.id]);
                    }
                    const startPositions: Record<string, { x_m: number; y_m: number }> = {};
                    for (const it of itemsRef.current) {
                      if (activeSet.includes(it.id)) {
                        startPositions[it.id] = { x_m: it.x_m, y_m: it.y_m };
                      }
                    }
                    dragStateRef.current = {
                      anchorId: item.id,
                      startClientX: e.clientX,
                      startClientY: e.clientY,
                      anchorStartXM: item.x_m,
                      anchorStartYM: item.y_m,
                      startPositions,
                      snapshot: itemsRef.current,
                      moved: false,
                    };
                  }}
                  style={{
                    left: `${pose.left_px}px`,
                    top: `${pose.top_px}px`,
                    width: `${Math.max(36, pose.width_px)}px`,
                    height: `${Math.max(32, pose.depth_px)}px`,
                    transform: `rotate(${pose.rotation_deg}deg)`,
                  }}
                  className={`group absolute flex flex-col items-center justify-center rounded border-2 px-1 text-center cursor-grab active:cursor-grabbing transition-shadow ${
                    isColliding
                      ? 'border-red-500 bg-red-500/20 ring-2 ring-red-500/60'
                      : `${style.border} ${style.bg}`
                  } ${
                    isSelected
                      ? 'ring-2 ring-cyan-400 shadow-lg z-20'
                      : isFiberEndpoint
                        ? 'ring-2 ring-blue-500/80 shadow-md z-10'
                        : 'z-10'
                  }`}
                >
                  <span className="max-w-none whitespace-nowrap rounded bg-white/90 dark:bg-slate-900/90 px-1 text-[11px] font-semibold leading-tight text-slate-900 dark:text-slate-100 shadow-sm">
                    {item.label}
                  </span>
                  {isElevated && (
                    <span
                      title={`${mountSurfaceLabel(item.mount_surface, zh)} · z=${item.z_m}m`}
                      className="mt-0.5 whitespace-nowrap rounded bg-amber-500/90 px-1 py-0 text-[9px] font-mono font-semibold text-slate-950"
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
        <aside className="flex flex-col gap-3 overflow-y-auto rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-900/70 p-3.5">
          <div className="flex items-center justify-between border-b border-slate-200 dark:border-slate-800 pb-2">
            <span className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">
              {selectedIds.length > 1
                ? (zh ? `批量选中 (${selectedIds.length} 项)` : `Batch (${selectedIds.length} items)`)
                : (zh ? '对象属性' : 'Item Inspector')}
            </span>
            {plan?.background_storage_key && (
              <span className="inline-flex items-center gap-1 text-[11px] text-emerald-600 dark:text-emerald-400">
                <ImageIcon className="h-3 w-3" />
                {zh ? '已加载底图' : 'BG ready'}
              </span>
            )}
          </div>

          {selectedIds.length > 1 ? (
            <div className="space-y-3 text-xs">
              <div className="rounded-lg border border-cyan-500/30 bg-cyan-500/10 p-3 text-cyan-800 dark:text-cyan-200">
                {zh
                  ? `当前共选中 ${selectedIds.length} 个对象，可直接按住任意选中对象整体拖动位置，或批量删除。`
                  : `${selectedIds.length} items selected. Drag any selected item to move all together, or delete as a batch.`}
              </div>
              <button
                type="button"
                onClick={handleDeleteSelected}
                className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-rose-600 px-3 py-2 text-xs font-semibold text-white hover:bg-rose-500"
              >
                <Trash2 className="h-3.5 w-3.5" />
                {zh ? `批量删除这 ${selectedIds.length} 个对象` : `Delete ${selectedIds.length} Selected`}
              </button>
              <button
                type="button"
                onClick={() => setSelectedIds([])}
                className="w-full rounded-lg border border-slate-200 dark:border-slate-700 px-3 py-1.5 text-xs hover:bg-slate-100 dark:hover:bg-slate-800"
              >
                {zh ? '取消多选' : 'Clear Selection'}
              </button>
            </div>
          ) : !selectedItem ? (
            <div className="py-8 text-center text-xs text-slate-500 space-y-1.5">
              <p>{zh ? '点击画布上的图元编辑属性，或按住空白处拖拽框选多个对象。' : 'Click an item to edit, or drag on empty canvas to box-select.'}</p>
              <p className="text-[11px] text-slate-400">
                {zh ? '快捷键：Ctrl+Z 回撤 · Ctrl+Y 前进 · Delete 删除 · Ctrl+A 全选' : 'Shortcuts: Ctrl+Z Undo · Ctrl+Y Redo · Delete · Ctrl+A'}
              </p>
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
                      {zh ? '进入U位图' : 'Open Rack'}
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={handleDeleteSelected}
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

              {selectedItem.item_type === 'rack' && (
                <label className="block">
                  <span className="mb-1 block text-[11px] text-slate-500">
                    {zh ? '绑定本空间直属机柜实体（双击画布直接跳转）' : 'Bound Direct-Location Rack (double-click to open)'}
                  </span>
                  <select
                    value={selectedItem.rack_id || ''}
                    onChange={(e) => {
                      const nextId = e.target.value || null;
                      const matched = directRoomRacks.find((r) => r.id === nextId);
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
                    <option value="">
                      {directRoomRacks.length === 0
                        ? (zh ? '当前空间暂无直属机柜（请先在此空间新建或移入机柜）' : 'No direct racks in this location yet')
                        : (zh ? '未绑定机柜占位' : 'Unbound placeholder')}
                    </option>
                    {selectedItem.rack_id && !directRoomRacks.some((r) => r.id === selectedItem.rack_id) && (
                      <option value={selectedItem.rack_id} disabled>
                        {zh
                          ? `${selectedItem.label || selectedItem.rack_id}（不属于当前空间，请解绑）`
                          : `${selectedItem.label || selectedItem.rack_id} (outside this location)`}
                      </option>
                    )}
                    {directRoomRacks.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.name}{r.rack_code ? ` (${r.rack_code})` : ''}
                      </option>
                    ))}
                  </select>
                </label>
              )}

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
                      title={zh ? '顺时针旋转 90°' : '+90°'}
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

              <details className="rounded-lg border border-slate-200 dark:border-slate-800 bg-white/60 dark:bg-slate-950/60 p-2.5">
                <summary className="cursor-pointer select-none text-[11px] font-semibold text-slate-600 dark:text-slate-300">
                  {zh ? '高级空间坐标与物理尺寸 (米)' : 'Advanced Metric Coordinates & Size'}
                </summary>
                <div className="mt-2.5 space-y-2.5">
                  <div className="grid grid-cols-3 gap-2">
                    {(
                      [
                        ['x_m', 'X (米)'],
                        ['y_m', 'Y (米)'],
                        ['z_m', 'Z (米)'],
                        ['width_m', zh ? '宽 (米)' : 'Width (m)'],
                        ['depth_m', zh ? '深 (米)' : 'Depth (m)'],
                        ['height_m', zh ? '高 (米)' : 'Height (m)'],
                      ] as const
                    ).map(([field, label]) => (
                      <label key={field} className="block">
                        <span className="mb-1 block text-[10px] text-slate-500">{label}</span>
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
                          className="w-full rounded border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-1.5 py-1 text-[11px] font-mono"
                        />
                      </label>
                    ))}
                  </div>

                  {selected3DPose && (
                    <div className="rounded border border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-900 p-2 text-[10px] font-mono text-slate-600 dark:text-slate-400">
                      <div className="mb-0.5 font-sans font-semibold text-slate-700 dark:text-slate-300">
                        {zh ? '3D 世界坐标映射' : '3D World Pose'}
                      </div>
                      <div>
                        {zh ? '坐标' : 'pos'}: [{selected3DPose.x.toFixed(2)}, {selected3DPose.y.toFixed(2)},{' '}
                        {selected3DPose.z.toFixed(2)}] 米
                      </div>
                      <div>{zh ? '偏航角' : 'rotY'}: {selected3DPose.rotation_y_rad.toFixed(4)} rad</div>
                    </div>
                  )}
                </div>
              </details>
            </div>
          )}

          {/* Floorplan Background Image & Scale Calibration (always accessible at bottom of inspector) */}
          <details className="mt-auto rounded-lg border border-slate-200 dark:border-slate-800 bg-white/60 dark:bg-slate-950/60 p-2.5">
            <summary className="cursor-pointer select-none text-[11px] font-semibold text-slate-600 dark:text-slate-300">
              {zh ? '园区 / 楼层底图上传与比例尺校准' : 'Background Floorplan & Scale'}
            </summary>
            <div className="mt-2.5 space-y-2 text-xs">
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
              <label className="block">
                <span className="mb-1 block text-[10px] text-slate-500">
                  {zh ? '比例尺（米 / 像素，可选）' : 'Scale (meters/px, optional)'}
                </span>
                <input
                  type="number"
                  step="0.001"
                  min="0.0001"
                  value={bgMetersPerPxInput}
                  onChange={(e) => setBgMetersPerPxInput(e.target.value)}
                  placeholder="0.02"
                  className="w-full rounded border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2 py-1 text-xs font-mono"
                />
              </label>
              <button
                type="button"
                disabled={uploadingBg}
                onClick={() => fileInputRef.current?.click()}
                className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-1.5 text-xs font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-50"
              >
                <Upload className="h-3.5 w-3.5" />
                {uploadingBg ? (zh ? '上传中…' : 'Uploading…') : (zh ? '上传 PNG/WebP 底图' : 'Upload Floorplan')}
              </button>
            </div>
          </details>
        </aside>
      </div>
    </div>
  );
};

export default SpatialRoom2DEditor;
