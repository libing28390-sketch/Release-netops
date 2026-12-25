import { useCallback, useEffect, useRef, useState } from 'react';
import { normalizeAssetApiRow } from '../../../components/AssetReadonlyDetail';
import { API } from '../constants';
import { authHeaders, deleteJson, patchJson } from '../helpers';
import type { RackDevice, RackLayout, RackPlacementSearchHit, RackSummary, StackMemberItem } from '../types';

export interface SiteLite { id: string; site_code: string; site_name: string;}

export interface ConfirmRemoveDeviceState { deviceId: string; deviceName: string; isStackMember?: boolean; stackBadge?: string | null;}

export interface ConfirmMoveDeviceState { deviceId: string; deviceName: string; oldU: number; newU: number; uHeight: number;}

export function useRackPlacementOps(deps: {
  zh: boolean;
  selectedSiteId: string;
  selectedRackId: string;
  selectedRack?: RackSummary;
  layout: RackLayout | null;
  sites: SiteLite[];
  siteLabel: (rack?: Pick<RackSummary, 'site_id' | 'site_code' | 'site_name' | 'datacenter'>) => string;
  drawerVisible: boolean;
  selectedDeviceId: string | null;
  setSelectedDeviceId: (id: string | null) => void;
  setDrawerVisible: (v: boolean) => void;
  invalidateLayout: (rackId?: string) => void;
  loadLayout: (rackId: string, force?: boolean) => Promise<any>;
  reloadSummaries: () => Promise<any> | void;
  loadStats: () => Promise<any> | void;
  jumpToRackPlacement: (rackId: string, placementId?: string | null) => void;
  setError: (msg: string) => void;
}) {
  const {
    zh,
    selectedSiteId,
    selectedRackId,
    selectedRack,
    layout,
    sites,
    siteLabel,
    drawerVisible,
    selectedDeviceId,
    setSelectedDeviceId,
    setDrawerVisible,
    invalidateLayout,
    loadLayout,
    reloadSummaries,
    loadStats,
    jumpToRackPlacement,
    setError,
  } = deps;
  const [placementSearchQuery, setPlacementSearchQuery] = useState('');
  const [placementSearchResults, setPlacementSearchResults] = useState<RackPlacementSearchHit[]>([]);
  const [placementSearchLoading, setPlacementSearchLoading] = useState(false);
  const [placementSearchOpen, setPlacementSearchOpen] = useState(false);
  const placementSearchAbortRef = useRef<AbortController | null>(null);
  const placementSearchBoxRef = useRef<HTMLDivElement | null>(null);
  const [drawerAssetDetail, setDrawerAssetDetail] = useState<ReturnType<typeof normalizeAssetApiRow> | null>(null);
  const [drawerAssetLoading, setDrawerAssetLoading] = useState(false);
  const [drawerStackMembers, setDrawerStackMembers] = useState<StackMemberItem[]>([]);
  const [drawerStackMembersLoading, setDrawerStackMembersLoading] = useState(false);
  const [showRelocatePanel, setShowRelocatePanel] = useState(false);
  const [relocateForm, setRelocateForm] = useState({ rack_id: '', start_u: 1, position: 'front' });
  const [relocateSaving, setRelocateSaving] = useState(false);
  const [relocateError, setRelocateError] = useState('');
  const [confirmRemoveDevice, setConfirmRemoveDevice] = useState<ConfirmRemoveDeviceState | null>(null);
  const [confirmMoveDevice, setConfirmMoveDevice] = useState<ConfirmMoveDeviceState | null>(null);
  // Reset drawer detail state on rack change
  useEffect(() => {
    setSelectedDeviceId(null);
    setDrawerVisible(false);
    setDrawerAssetDetail(null);
    setDrawerStackMembers([]);
    setShowRelocatePanel(false);
    setRelocateError('');
  }, [selectedRackId, setSelectedDeviceId, setDrawerVisible]);
  // Global placement search (/api/racks/placements/search) across all racks & stack members
  useEffect(() => {
    const q = placementSearchQuery.trim();
    if (!q) {
      placementSearchAbortRef.current?.abort();
      setPlacementSearchResults([]);
      setPlacementSearchLoading(false);
      return;
    }
    setPlacementSearchLoading(true);
    const timer = window.setTimeout(() => {
      placementSearchAbortRef.current?.abort();
      const controller = new AbortController();
      placementSearchAbortRef.current = controller;
      const params = new URLSearchParams({ q });
      if (selectedSiteId) params.set('site_id', selectedSiteId);
      fetch(`${API}/racks/placements/search?${params.toString()}`, {headers: authHeaders(), signal: controller.signal,})
        .then(async (res) => {
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          return res.json();
        })
        .then((payload) => {
          if (controller.signal.aborted) return;
          const rawList = Array.isArray(payload) ? payload : Array.isArray(payload?.data) ? payload.data : Array.isArray(payload?.items) ? payload.items : [];
          setPlacementSearchResults(rawList as RackPlacementSearchHit[]);
        })
        .catch((err) => {
          if (controller.signal.aborted || err?.name === 'AbortError') return;
          setPlacementSearchResults([]);
        })
        .finally(() => {
          if (!controller.signal.aborted) setPlacementSearchLoading(false);
        });
    }, 220);
    return () => window.clearTimeout(timer);
  }, [placementSearchQuery, selectedSiteId]);
  useEffect(() => () => { placementSearchAbortRef.current?.abort(); }, []);
  useEffect(() => {
    const handleOutsideClick = (e: MouseEvent) => {
      if (placementSearchBoxRef.current && !placementSearchBoxRef.current.contains(e.target as Node)) {
        setPlacementSearchOpen(false);
      }
    };
    document.addEventListener('mousedown', handleOutsideClick);
    return () => document.removeEventListener('mousedown', handleOutsideClick);
  }, []);
  // Load drawer asset details + peer stack members when drawer opens
  useEffect(() => {
    if (!drawerVisible || !selectedDeviceId || !layout) {
      setDrawerAssetDetail(null);
      setDrawerAssetLoading(false);
      setDrawerStackMembers([]);
      setDrawerStackMembersLoading(false);
      setShowRelocatePanel(false);
      setRelocateError('');
      return;
    }
    const device = layout.devices.find((d) => d.id === selectedDeviceId);
    setShowRelocatePanel(false);
    setRelocateError('');
    if (device) {
      setRelocateForm({ rack_id: device.rack_id || selectedRackId || '', start_u: device.start_u ?? 1, position: device.position || 'front', });
    }
    if (!device?.asset_id) {
      setDrawerAssetDetail(null);
      setDrawerAssetLoading(false);
      setDrawerStackMembers([]);
      setDrawerStackMembersLoading(false);
      return;
    }
    let cancelled = false;
    setDrawerAssetLoading(true);
    setDrawerStackMembersLoading(true);
    (async () => {
      try {
        const [assetRes, membersRes] = await Promise.all([
          fetch(`${API}/assets/${encodeURIComponent(device.asset_id)}`, { headers: authHeaders() }),
          fetch(`${API}/assets/${encodeURIComponent(device.asset_id)}/stack-members`, { headers: authHeaders() }).catch(() => null),
        ]);
        if (!assetRes.ok) throw new Error('asset fetch failed');
        const row = await assetRes.json();
        const normalized = normalizeAssetApiRow(row as Record<string, unknown>);
        if (!normalized.site_name) {
          const matchedSite = normalized.site_id ? sites.find((item) => item.id === normalized.site_id || item.site_code === normalized.site_id) : undefined;
          if (matchedSite) {
            normalized.site_name = matchedSite.site_name || matchedSite.site_code;
            if (!normalized.site_code && matchedSite.site_code) normalized.site_code = matchedSite.site_code;
          } else if (selectedRack) {
            const fallbackLabel = siteLabel(selectedRack);
            if (fallbackLabel) normalized.site_name = fallbackLabel;
          }
        }
        if (!cancelled) setDrawerAssetDetail(normalized);
        if (membersRes && membersRes.ok) {
          const mJson = await membersRes.json().catch(() => ({}));
          const mItems: StackMemberItem[] = Array.isArray(mJson)
            ? mJson
            : Array.isArray(mJson?.items)
              ? mJson.items
              : Array.isArray(mJson?.data?.items)
                ? mJson.data.items
                : Array.isArray(mJson?.data)
                  ? mJson.data
                  : [];
          if (!cancelled) setDrawerStackMembers(mItems);
        } else if (!cancelled) {
          setDrawerStackMembers([]);
        }
      } catch {
        if (!cancelled) {
          setDrawerAssetDetail(null);
          setDrawerStackMembers([]);
        }
      } finally {
        if (!cancelled) {
          setDrawerAssetLoading(false);
          setDrawerStackMembersLoading(false);
        }
      }
    })();
    return () => { cancelled = true; };
  }, [drawerVisible, selectedDeviceId, layout]);
  const handleSaveDeviceRelocation = async (device: RackDevice) => {
    if (relocateSaving) return;
    const targetRackId = relocateForm.rack_id || selectedRackId;
    if (!targetRackId) {
      setRelocateError(zh ? '请选择目标机柜' : 'Please select a target rack');
      return;
    }
    const isUMount = (device.mount_kind || 'u_mount') === 'u_mount';
    const nextStartU = Math.max(1, parseInt(String(relocateForm.start_u), 10) || 1);
    setRelocateSaving(true);
    setRelocateError('');
    try {
      await patchJson(`${API}/rack-placements/${encodeURIComponent(device.id)}`, {
        rack_id: targetRackId,
        start_u: isUMount ? nextStartU : null,
        position: relocateForm.position || device.position || 'front',
        ...(device.stack_member_id ? { stack_member_id: device.stack_member_id } : {}),
      });
      setShowRelocatePanel(false);
      invalidateLayout(selectedRackId);
      if (targetRackId !== selectedRackId) {
        invalidateLayout(targetRackId);
        reloadSummaries();
        loadStats();
        jumpToRackPlacement(targetRackId, device.id);
      } else {
        await loadLayout(selectedRackId, true);
        reloadSummaries();
        loadStats();
      }
    } catch (e: any) {
      setRelocateError(e?.message || (zh ? '位置调整失败，原机柜位置已保留' : 'Relocation failed; original placement preserved'));
    } finally {
      setRelocateSaving(false);
    }
  };
  const handleRemoveDevice = async (
    deviceId: string,
    deviceName: string,
    options?: { isStackMember?: boolean; stackBadge?: string | null },
  ) => {
    setConfirmRemoveDevice({ deviceId, deviceName, isStackMember: options?.isStackMember, stackBadge: options?.stackBadge, });
  };
  const confirmRemoveDeviceAction = async () => {
    if (!confirmRemoveDevice) return;
    const { deviceId } = confirmRemoveDevice;
    setConfirmRemoveDevice(null);
    setError('');
    try {
      await deleteJson(`${API}/rack-placements/${deviceId}`);
      if (selectedDeviceId === deviceId) {
        setSelectedDeviceId(null);
        setDrawerVisible(false);
        setDrawerAssetDetail(null);
        setDrawerAssetLoading(false);
      }
      invalidateLayout(selectedRackId);
      await loadLayout(selectedRackId, true);
      reloadSummaries();
      loadStats();
    } catch (e: any) {
      setError(e.message);
    }
  };
  const handleDeviceMove = useCallback(async (deviceId: string, newStartU: number) => {
    const dev = layout?.devices.find((d) => d.id === deviceId);
    if (!dev || dev.start_u === newStartU) return;
    setConfirmMoveDevice({ deviceId, deviceName: dev.name || deviceId, oldU: dev.start_u, newU: newStartU, uHeight: dev.u_height || 1, });
  }, [layout]);
  const confirmMoveDeviceAction = useCallback(async () => {
    if (!confirmMoveDevice) return;
    const { deviceId, newU } = confirmMoveDevice;
    try {
      await patchJson(`${API}/rack-placements/${deviceId}`, { start_u: newU });
      invalidateLayout(selectedRackId);
      await loadLayout(selectedRackId, true);
      reloadSummaries();
    } catch (e: any) {
      setError(e.message);
      await loadLayout(selectedRackId, true);
    }
    setConfirmMoveDevice(null);
  }, [confirmMoveDevice, selectedRackId, loadLayout, invalidateLayout, reloadSummaries, setError]);
  return {
    placementSearchQuery,
    setPlacementSearchQuery,
    placementSearchResults,
    setPlacementSearchResults,
    placementSearchLoading,
    placementSearchOpen,
    setPlacementSearchOpen,
    placementSearchBoxRef,
    drawerAssetDetail,
    setDrawerAssetDetail,
    drawerAssetLoading,
    setDrawerAssetLoading,
    drawerStackMembers,
    drawerStackMembersLoading,
    showRelocatePanel,
    setShowRelocatePanel,
    relocateForm,
    setRelocateForm,
    relocateSaving,
    relocateError,
    setRelocateError,
    confirmRemoveDevice,
    setConfirmRemoveDevice,
    confirmMoveDevice,
    setConfirmMoveDevice,
    handleSaveDeviceRelocation,
    handleRemoveDevice,
    confirmRemoveDeviceAction,
    handleDeviceMove,
    confirmMoveDeviceAction,
  };
}

