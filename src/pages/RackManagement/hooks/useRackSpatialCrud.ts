import { useMemo, useState } from 'react';
import { apiRequest } from '../../../api/http';
import { API } from '../constants';
import { deleteJson, fetchJson, postJson, putJson } from '../helpers';
import { getDescendantIds, getEligibleParentLocations, getLocationHierarchyRule, resolveNewRackScope, validateLocationHierarchy } from '../spatialTree';
import type { SpatialPlan } from '../spatialCoordinates';
import type { Rack, RackLayout, RackSummary, RackType } from '../types';
import type { PendingTreeRelocation, SpatialLocationItem } from '../components/RackInfraTreePanel';
import type { RackFormState, RoomFormState, SiteRefOption } from '../components/RackActionModals';

export interface SpatialLocationOption extends SpatialLocationItem { revision?: number;}

const DEFAULT_ROOM_FORM: RoomFormState = { site_id: '', parent_id: '', location_type: 'server_room', code: '', name: '', plan_kind: 'room', width_m: 16, depth_m: 12, };

const DEFAULT_RACK_FORM: RackFormState = {
  name: '',
  site_id: '',
  location_id: '',
  rack_type_id: '',
  datacenter: '',
  floor: '',
  room: '',
  row: '',
  total_u: 42,
  width_mm: 600,
  depth_mm: 1000,
  max_weight_kg: 0,
  power_capacity_watts: 0,
  mount_form: 'floor_standing',
  ip_rating: '',
  allow_front_rear_mount: true,
  cooling_zone: '',
  placement_strategy: 'bottom_first',
  description: '',
};

function inferDefaultChildLocationType(parentLoc?: SpatialLocationOption | null): string {
  if (!parentLoc || parentLoc.location_type === 'campus') return 'building';
  if (parentLoc.location_type === 'building') return 'floor';
  return 'server_room';
}

function formatLocationDeleteError(err: any, zh: boolean): string {
  const raw = err?.message || String(err || '');
  if (!zh) return raw;
  if (/installed device\(s\) remain/i.test(raw)) return '该空间下的机柜内仍有已上架设备，请先下架设备后再删除。';
  if (/child locations still exist/i.test(raw)) return '该节点下仍有下级空间节点，请先移除或删除子节点后再试。';
  if (/racks are assigned to it/i.test(raw)) return '该机房内仍有已绑定的机柜，请先通过「移至机房」迁出后再删除。';
  if (/2d floorplan still has layout items|referenced by floorplan items/i.test(raw)) return '该机房的 2D 平面图仍包含图元，请先清空平面图布局后再删除。';
  return raw;
}

export function useRackSpatialCrud(deps: {
  zh: boolean;
  locations: SpatialLocationOption[];
  locationById: Map<string, SpatialLocationOption>;
  siteOptions: SiteRefOption[];
  rackTypes: RackType[];
  racks: RackSummary[];
  selectedSiteId: string;
  selectedLocationId: string;
  unassignedOnlySiteId: string;
  selectedRackId: string;
  setSelectedSiteId: (id: string) => void;
  setSelectedLocationId: (id: string) => void;
  setSelectedPlanId: (id: string) => void;
  setUnassignedOnlySiteId: (id: string) => void;
  setSelectedRackId: (id: string) => void;
  setViewMode: (m: any) => void;
  selectRoomLocation: (id: string) => void;
  syncDcimRoomUrl: (mode: any, locId?: string) => void;
  loadSpatialCatalog: () => Promise<any>;
  reloadSummaries: () => Promise<any> | void;
  loadStats: () => Promise<any> | void;
  loadLayout: (id: string, force?: boolean) => Promise<any>;
  invalidateLayout: (id: string) => void;
  refresh: () => void;
  setError: (msg: string) => void;
}) {
  const [showRoomModal, setShowRoomModal] = useState(false);
  const [roomForm, setRoomForm] = useState<RoomFormState>(DEFAULT_ROOM_FORM);
  const [roomFormError, setRoomFormError] = useState('');
  const [roomSaving, setRoomSaving] = useState(false);
  const [editingLocation, setEditingLocation] = useState<SpatialLocationOption | null>(null);
  const editingDisallowedParentIds = useMemo(
    () => (editingLocation ? getDescendantIds(deps.locations, editingLocation.id) : new Set<string>()),
    [deps.locations, editingLocation],
  );
  const [confirmDeleteLocation, setConfirmDeleteLocation] = useState<SpatialLocationOption | null>(null);
  const [deleteLocationError, setDeleteLocationError] = useState('');
  const [deletingLocation, setDeletingLocation] = useState(false);
  const [pendingRelocation, setPendingRelocation] = useState<PendingTreeRelocation | null>(null);
  const [relocating, setRelocating] = useState(false);
  const [relocationError, setRelocationError] = useState('');
  const [showRackModal, setShowRackModal] = useState(false);
  const [editingRack, setEditingRack] = useState<Rack | null>(null);
  const [rackForm, setRackForm] = useState<RackFormState>(DEFAULT_RACK_FORM);
  const [rackFormError, setRackFormError] = useState('');
  const [blockedDeleteRack, setBlockedDeleteRack] = useState<{ rackName: string; deviceCount: number } | null>(null);
  const [confirmDeleteRack, setConfirmDeleteRack] = useState<{ rackId: string; rackName: string } | null>(null);
  const applyRackTypeToForm = (rackTypeId: string) => {
    const rt = deps.rackTypes.find(t => t.id === rackTypeId);
    setRackForm(prev => ({
      ...prev,
      rack_type_id: rackTypeId,
      ...(rt ? {
        total_u: rt.total_u,
        width_mm: rt.width_mm || 600,
        depth_mm: rt.depth_mm || 1000,
        max_weight_kg: rt.max_weight_kg ?? prev.max_weight_kg,
        power_capacity_watts: rt.power_capacity_watts ?? prev.power_capacity_watts,
        allow_front_rear_mount: !(rt.allow_front_rear_mount === false || rt.allow_front_rear_mount === 0),
      } : {}),
    }));
  };
  const openNewRoomModal = (presetSiteId?: string | React.MouseEvent, presetParentId?: string, presetLocationType?: string) => {
    const resolvedSiteId = typeof presetSiteId === 'string' && presetSiteId ? presetSiteId : (deps.selectedSiteId || deps.siteOptions[0]?.id || '');
    const resolvedParentId = typeof presetParentId === 'string'
      ? presetParentId
      : (deps.selectedLocationId && (!resolvedSiteId || deps.locationById.get(deps.selectedLocationId)?.site_id === resolvedSiteId) ? deps.selectedLocationId : '');
    const resolvedType = presetLocationType || inferDefaultChildLocationType(resolvedParentId ? deps.locationById.get(resolvedParentId) : null);
    const rule = getLocationHierarchyRule(resolvedType);
    const eligible = getEligibleParentLocations(deps.locations, resolvedSiteId, resolvedType);
    const effectiveParentId = resolvedParentId && eligible.some(p => p.id === resolvedParentId)
      ? resolvedParentId
      : (rule.requireParent && eligible.length > 0 ? eligible[0].id : '');
    setEditingLocation(null);
    setRoomForm({
      ...DEFAULT_ROOM_FORM,
      site_id: resolvedSiteId,
      parent_id: effectiveParentId,
      location_type: resolvedType,
      plan_kind: rule.planKind,
      width_m: resolvedType === 'building' ? 40 : 16,
      depth_m: resolvedType === 'building' ? 30 : 12,
    });
    setRoomFormError('');
    setShowRoomModal(true);
  };
  const openEditRoomModal = (loc: SpatialLocationOption) => {
    setEditingLocation(loc);
    setRoomForm({ ...DEFAULT_ROOM_FORM, site_id: loc.site_id, parent_id: loc.parent_id || '', location_type: loc.location_type || 'server_room', name: loc.name, });
    setRoomFormError('');
    setShowRoomModal(true);
  };
  const confirmDeleteLocationAction = async () => {
    if (!confirmDeleteLocation || deletingLocation) return;
    const targetId = confirmDeleteLocation.id;
    setDeletingLocation(true);
    setDeleteLocationError('');
    try {
      await apiRequest(`${API}/locations/${encodeURIComponent(targetId)}?cascade_empty=true`, { method: 'DELETE' });
      if (deps.selectedLocationId === targetId) deps.selectRoomLocation('');
      setConfirmDeleteLocation(null);
      await Promise.all([deps.loadSpatialCatalog(), deps.reloadSummaries(), deps.loadStats()]);
    } catch (e: any) {
      setDeleteLocationError(formatLocationDeleteError(e, deps.zh));
    } finally {
      setDeletingLocation(false);
    }
  };
  const saveRoomOrLocation = async () => {
    if (roomSaving) return;
    const siteId = editingLocation?.site_id || roomForm.site_id || deps.siteOptions[0]?.id || '';
    const cleanName = roomForm.name.trim();
    if (!siteId || !cleanName) {
      setRoomFormError(deps.zh ? '请选择站点并输入机房/空间名称' : 'Select site and enter room/space name');
      return;
    }
    const check = validateLocationHierarchy({
      locationType: roomForm.location_type,
      parentId: roomForm.parent_id,
      siteId,
      locations: deps.locations,
      isEditing: Boolean(editingLocation),
      disallowedIds: editingDisallowedParentIds,
      zh: deps.zh,
    });
    if (!check.valid) {
      setRoomFormError(check.error);
      return;
    }
    const canonicalPlanKind = getLocationHierarchyRule(roomForm.location_type).planKind;
    setRoomSaving(true);
    setRoomFormError('');
    try {
      if (editingLocation) {
        const nextParentId = roomForm.parent_id || null;
        await apiRequest(`${API}/locations/${encodeURIComponent(editingLocation.id)}`, {
          method: 'PUT',
          body: JSON.stringify({
            name: cleanName,
            location_type: roomForm.location_type,
            parent_id: nextParentId,
            move_parent: nextParentId !== (editingLocation.parent_id || null),
            ...(editingLocation.revision != null ? { expected_revision: editingLocation.revision } : {}),
          }),
        });
        setShowRoomModal(false);
        setEditingLocation(null);
        await Promise.all([deps.loadSpatialCatalog(), deps.reloadSummaries(), deps.loadStats()]);
        return;
      }
      const locResp = await apiRequest<{ data: SpatialLocationOption & { plan?: SpatialPlan } }>(`${API}/locations`, {
        method: 'POST',
        body: JSON.stringify({
          site_id: siteId,
          location_type: roomForm.location_type,
          name: cleanName,
          parent_id: roomForm.parent_id || null,
          initial_plan: {plan_kind: canonicalPlanKind, name: cleanName, width_m: Number(roomForm.width_m) || 16, depth_m: Number(roomForm.depth_m) || 12,},
        }),
      });
      const createdLoc = locResp.data;
      await deps.loadSpatialCatalog();
      deps.setSelectedSiteId(siteId);
      deps.setUnassignedOnlySiteId('');
      deps.setSelectedLocationId(createdLoc.id);
      if (createdLoc.plan?.id) deps.setSelectedPlanId(createdLoc.plan.id);
      setShowRoomModal(false);
      if (roomForm.location_type !== 'building' && roomForm.location_type !== 'floor') {
        deps.setViewMode('room-layout');
        deps.syncDcimRoomUrl('room-layout', createdLoc.id);
      }
    } catch (e: any) {
      setRoomFormError(e?.message || String(e));
    } finally {
      setRoomSaving(false);
    }
  };
  const confirmRelocationAction = async () => {
    if (!pendingRelocation || relocating) return;
    const { source, evaluation } = pendingRelocation;
    setRelocating(true);
    setRelocationError('');
    try {
      if (source.kind === 'rack') {
        await apiRequest(`${API}/racks/${encodeURIComponent(source.id)}`, {
          method: 'PUT',
          body: JSON.stringify({ site_id: evaluation.targetSiteId, location_id: evaluation.targetParentId }),
        });
        deps.setSelectedSiteId(evaluation.targetSiteId);
        deps.setUnassignedOnlySiteId('');
        if (evaluation.targetParentId) deps.selectRoomLocation(evaluation.targetParentId);
      } else {
        const currentLoc = deps.locationById.get(source.id);
        await apiRequest(`${API}/locations/${encodeURIComponent(source.id)}/move`, {
          method: 'POST',
          body: JSON.stringify({
            new_parent_id: evaluation.targetParentId,
            new_site_id: evaluation.targetSiteId,
            ...(currentLoc?.revision != null ? { expected_revision: currentLoc.revision } : {}),
          }),
        });
        deps.setSelectedSiteId(evaluation.targetSiteId);
        deps.setUnassignedOnlySiteId('');
        deps.selectRoomLocation(source.id);
      }
      setPendingRelocation(null);
      await Promise.all([deps.loadSpatialCatalog(), deps.reloadSummaries(), deps.loadStats()]);
    } catch (e: any) {
      setRelocationError(e?.message || String(e));
    } finally {
      setRelocating(false);
    }
  };
  const openNewRackFor = (presetLocationId?: string, presetSiteId?: string) => {
    const resolved = resolveNewRackScope({
      presetLocationId: typeof presetLocationId === 'string' ? presetLocationId : undefined,
      presetSiteId: typeof presetSiteId === 'string' ? presetSiteId : undefined,
      selectedSiteId: deps.selectedSiteId,
      selectedLocationId: deps.selectedLocationId,
      unassignedOnlySiteId: deps.unassignedOnlySiteId,
      locations: deps.locations,
      fallbackSiteId: deps.siteOptions[0]?.id || '',
    });
    setEditingRack(null);
    setRackForm({ ...DEFAULT_RACK_FORM, site_id: resolved.siteId, location_id: resolved.locationId, room: resolved.locationName });
    setRackFormError('');
    setShowRackModal(true);
  };
  const openEditRack = (rack: Rack) => {
    setEditingRack(rack);
    setRackForm({
      ...DEFAULT_RACK_FORM,
      name: rack.name,
      site_id: rack.site_id || '',
      location_id: String((rack as any).location_id || ''),
      mount_form: String((rack as any).mount_form || 'floor_standing'),
      ip_rating: String((rack as any).ip_rating || ''),
      floor: rack.floor || '',
      room: rack.room,
      row: rack.row,
      rack_type_id: rack.rack_type_id || '',
      total_u: rack.total_u,
      width_mm: rack.width_mm || 600,
      depth_mm: rack.depth_mm || 1000,
      max_weight_kg: rack.max_weight_kg || 0,
      description: rack.description,
      power_capacity_watts: (rack as any).power_capacity_watts ?? 0,
      allow_front_rear_mount: !(rack.allow_front_rear_mount === false || rack.allow_front_rear_mount === 0),
      placement_strategy: rack.placement_strategy || 'bottom_first',
    });
    setRackFormError('');
    setShowRackModal(true);
  };
  const saveRack = async () => {
    setRackFormError('');
    const payload: Record<string, any> = {
      ...rackForm,
      total_u: parseInt(String(rackForm.total_u)) || 42,
      power_capacity_watts: parseInt(String(rackForm.power_capacity_watts)) || 0,
      width_mm: parseInt(String(rackForm.width_mm)) || 600,
      depth_mm: parseInt(String(rackForm.depth_mm)) || 1000,
      max_weight_kg: parseInt(String(rackForm.max_weight_kg)) || 0,
      allow_front_rear_mount: !!rackForm.allow_front_rear_mount,
    };
    if (!payload.location_id && !editingRack) delete payload.location_id;
    try {
      if (editingRack) await putJson(`${API}/racks/${editingRack.id}`, payload);
      else {
        const created = await postJson<Rack>(`${API}/racks`, payload);
        deps.setSelectedRackId(created.id);
      }
      setShowRackModal(false);
      deps.refresh();
    } catch (e: any) {
      setRackFormError(e.message);
    }
  };
  const handleDeleteRack = async (rackId: string) => {
    deps.setError('');
    try {
      const lay = await fetchJson<RackLayout>(`${API}/racks/${rackId}/layout`);
      const rack = deps.racks.find(r => r.id === rackId);
      if (lay.devices.length > 0) setBlockedDeleteRack({ rackName: rack?.name || '', deviceCount: lay.devices.length });
      else setConfirmDeleteRack({ rackId, rackName: rack?.name || '' });
    } catch (e: any) {
      deps.setError(e.message);
    }
  };
  const confirmDeleteRackAction = async () => {
    if (!confirmDeleteRack) return;
    const { rackId } = confirmDeleteRack;
    setConfirmDeleteRack(null);
    deps.setError('');
    try {
      await deleteJson(`${API}/racks/${rackId}`);
      if (deps.selectedRackId === rackId) {
        deps.setSelectedRackId('');
        await deps.loadLayout('');
      }
      deps.invalidateLayout(rackId);
      await Promise.all([deps.reloadSummaries(), deps.loadSpatialCatalog(), deps.loadStats()]);
    } catch (e: any) {
      deps.setError(e.message);
    }
  };
  return {
    showRoomModal, setShowRoomModal, roomForm, setRoomForm, roomFormError, setRoomFormError, roomSaving,
    editingLocation, setEditingLocation, editingDisallowedParentIds, confirmDeleteLocation, setConfirmDeleteLocation,
    deleteLocationError, setDeleteLocationError, deletingLocation,
    pendingRelocation, setPendingRelocation, relocating, relocationError, setRelocationError,
    showRackModal, setShowRackModal, editingRack, rackForm, setRackForm, rackFormError,
    blockedDeleteRack, setBlockedDeleteRack, confirmDeleteRack, setConfirmDeleteRack,
    applyRackTypeToForm, openNewRoomModal, openEditRoomModal, confirmDeleteLocationAction,
    saveRoomOrLocation, confirmRelocationAction, openNewRackFor, openNewRack: () => openNewRackFor(),
    openEditRack, saveRack, handleDeleteRack, confirmDeleteRackAction,
  };
}

