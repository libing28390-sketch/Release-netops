import React from 'react';
import { AlertTriangle, Building2, LayoutGrid, Plus, RefreshCw } from 'lucide-react';
import type { RackSummary } from '../types';
import type { SpatialPlan, SpatialPlanLayout } from '../spatialCoordinates';
import type { RoomBusinessView, RoomCameraPreset, RoomLayerVisibility, RoomThemeMode } from '../Rack3D/DataCenterRoomScene';
import { lazyWithRetry } from '../../../utils/lazyWithRetry';

const RackFleetOverview = lazyWithRetry(() => import('../Rack3D/RackFleetOverview').then((m) => ({ default: m.RackFleetOverview })), );
const SpatialRoom2DEditor = lazyWithRetry(() => import('./SpatialRoom2DEditor').then((m) => ({ default: m.SpatialRoom2DEditor })), );

export interface OverviewFilterState { floor: string; room: string; row: string; health: string;}

export interface RackRoomLayoutPanelProps {
  zh: boolean;
  spatialPlans: SpatialPlan[];
  selectedPlanId: string;
  racks: RackSummary[];
  onSelectPlan: (planId: string) => void;
  onOpen3DOverview: () => void;
  onOpenRack: (rackId: string) => void;
  onLayoutSaved: (saved: SpatialPlanLayout) => void;
  onOpenQuickRoomModal: () => void;
}

export const RackRoomLayoutPanel: React.FC<RackRoomLayoutPanelProps> = React.memo(({
  zh,
  spatialPlans,
  selectedPlanId,
  racks,
  onSelectPlan,
  onOpen3DOverview,
  onOpenRack,
  onLayoutSaved,
  onOpenQuickRoomModal,
}) => (
  <div className="flex flex-1 flex-col min-h-0 overflow-hidden p-3 gap-2.5">
    <div className="flex flex-wrap items-center justify-between gap-2 border-b pb-2" style={{ borderColor: 'var(--card-border)' }}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-bold" style={{ color: 'var(--heading-text)' }}> {zh ? '机房平面图' : 'Room Plan'} </span>
        <select
          aria-label={zh ? '选择机房/空间布局' : 'Select spatial plan'}
          value={selectedPlanId}
          onChange={(e) => onSelectPlan(e.target.value)}
          className="rounded-lg border px-2.5 py-1 text-xs outline-none"
          style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
        >
          <option value="">{zh ? '请选择机房或空间平面…' : 'Select room/space plan…'}</option>
          {spatialPlans.map((sp) => (
            <option key={sp.id} value={sp.id}>
              {sp.name} ({zh ? (sp.plan_kind === 'room' ? '机房平面' : sp.plan_kind === 'floor' ? '楼层平面' : sp.plan_kind === 'campus' ? '园区底图' : sp.plan_kind) : sp.plan_kind} · {sp.width_m}×{sp.depth_m}{zh ? '米' : 'm'})
            </option>
          ))}
        </select>
      </div>
      <button
        type="button"
        onClick={onOpen3DOverview}
        className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1 text-xs font-semibold hover:bg-cyan-500/10"
        style={{ borderColor: 'var(--card-border)', color: 'var(--heading-text)' }}
      >
        <LayoutGrid size={12} className="text-cyan-500" />
        {zh ? '按此布局查看 3D 机房' : 'View in 3D Hall'}
      </button>
    </div>
    {selectedPlanId ? (
      <React.Suspense
        fallback={
          <div className="flex flex-1 items-center justify-center py-16 text-xs" style={{ color: 'var(--muted-text)' }}>
            {zh ? '正在加载 2D 空间平面编辑器...' : 'Loading 2D Spatial Editor...'}
          </div>
        }
      >
        <SpatialRoom2DEditor planId={selectedPlanId} zh={zh} availableRacks={racks} onOpenRack={onOpenRack} onLayoutSaved={onLayoutSaved} className="flex-1 min-h-0" />
      </React.Suspense>
    ) : (
      <div className="flex flex-1 flex-col items-center justify-center gap-3 py-16 text-center">
        <Building2 size={32} className="text-cyan-500/70" />
        <p className="text-sm font-medium" style={{ color: 'var(--heading-text)' }}> {zh ? '尚未创建机房 / 楼层 / 车间或园区平面布局' : 'No room, floor, workshop, or campus spatial plan yet'} </p>
        <button
          type="button"
          onClick={onOpenQuickRoomModal}
          className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-600 px-4 py-2 text-xs font-semibold text-white hover:bg-cyan-500"
        >
          <Plus size={14} /> {zh ? '一键创建机房并进入 2D 布局' : 'Quick Create Room & Open 2D Layout'}
        </button>
      </div>
    )}
  </div>
));

export interface Rack3DOverviewPanelProps {
  zh: boolean;
  spatialPlans: SpatialPlan[];
  selectedPlanId: string;
  activeSpatialLayout: SpatialPlanLayout | null;
  activeSpatialLoading: boolean;
  activeSpatialError: string;
  summaryLoading: boolean;
  summaryError: string;
  rackTotal: number;
  room3dScopedRacks: RackSummary[];
  selectedRackId: string;
  roomName?: string;
  focusRackNonce: number;
  overviewKeyword: string;
  overviewFilterDraft: OverviewFilterState;
  overviewFilters: OverviewFilterState;
  businessView: RoomBusinessView;
  cameraPreset: RoomCameraPreset;
  themeMode: RoomThemeMode;
  inspectorOpen: boolean;
  layers?: RoomLayerVisibility;
  onSelectPlan: (planId: string) => void;
  onChangeFilterDraft: (updater: (cur: OverviewFilterState) => OverviewFilterState) => void;
  onApplyFilters: () => void;
  onResetFilters: () => void;
  onRetrySpatial: () => void;
  onReloadSummaries: () => void;
  onSelectRack: (rackId: string) => void;
  onOpenRack: (rackId: string) => void;
  onGoTo2DLayout: () => void;
  onBusinessViewChange: (v: RoomBusinessView) => void;
  onCameraPresetChange: (v: RoomCameraPreset) => void;
  onThemeModeChange: (v: RoomThemeMode) => void;
  onInspectorOpenChange: (v: boolean) => void;
  onLayersChange: (v: RoomLayerVisibility) => void;
}

export const Rack3DOverviewPanel: React.FC<Rack3DOverviewPanelProps> = React.memo(({
  zh,
  spatialPlans,
  selectedPlanId,
  activeSpatialLayout,
  activeSpatialLoading,
  activeSpatialError,
  summaryLoading,
  summaryError,
  rackTotal,
  room3dScopedRacks,
  selectedRackId,
  roomName,
  focusRackNonce,
  overviewKeyword,
  overviewFilterDraft,
  overviewFilters,
  businessView,
  cameraPreset,
  themeMode,
  inspectorOpen,
  layers,
  onSelectPlan,
  onChangeFilterDraft,
  onApplyFilters,
  onResetFilters,
  onRetrySpatial,
  onReloadSummaries,
  onSelectRack,
  onOpenRack,
  onGoTo2DLayout,
  onBusinessViewChange,
  onCameraPresetChange,
  onThemeModeChange,
  onInspectorOpenChange,
  onLayersChange,
}) => {
  const syncedLayout = selectedPlanId && activeSpatialLayout?.plan?.id === selectedPlanId ? activeSpatialLayout : null;
  const hasActiveFilters = Boolean( overviewFilters.floor || overviewFilters.room || overviewFilters.row || overviewFilters.health || overviewKeyword.trim(), );
  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2.5" style={{ borderColor: 'var(--card-border)' }}>
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-sm font-bold" style={{ color: 'var(--heading-text)' }}> {zh ? '3D 机房总览' : '3D Data Center Hall'} </h3>
          <select
            aria-label={zh ? '选择 3D 机房场景' : 'Select 3D room plan'}
            value={selectedPlanId}
            onChange={(e) => onSelectPlan(e.target.value)}
            className="rounded-lg border px-2 py-1 text-[11px] font-medium outline-none"
            style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
          >
            <option value="">{zh ? '全部机柜（自动排布总览）' : 'All Racks (Auto Layout)'}</option>
            {spatialPlans.map((sp) => (
              <option key={sp.id} value={sp.id}>
                {zh ? `自定义机房：${sp.name} (${sp.width_m}×${sp.depth_m}米)` : `Room: ${sp.name} (${sp.width_m}x${sp.depth_m}m)`}
              </option>
            ))}
          </select>
          <span
            className={`rounded-full border px-2 py-1 text-[10px] font-semibold ${
              selectedPlanId && activeSpatialError
                ? 'border-rose-500/35 bg-rose-500/10 text-rose-500'
                : syncedLayout
                  ? 'border-cyan-500/35 bg-cyan-500/10 text-cyan-500'
                  : 'border-amber-500/30 bg-amber-500/10 text-amber-600'
            }`}
          >
            {selectedPlanId
              ? activeSpatialLoading
                ? (zh ? '正在加载 2D 布局…' : 'Loading 2D plan…')
                : activeSpatialError
                  ? (zh ? '2D 布局加载失败' : '2D plan load failed')
                  : syncedLayout
                    ? (zh
                      ? `同步自 2D 布局: ${syncedLayout.plan.name} (${syncedLayout.items.length} 图元)`
                      : `Synced from 2D: ${syncedLayout.plan.name} (${syncedLayout.items.length} items)`)
                    : (zh ? '等待布局同步…' : 'Waiting for layout…')
              : (zh ? '自动排布 · 只读巡检' : 'Auto layout · read-only inspection')}
          </span>
        </div>
        <div className="flex flex-wrap items-center justify-end gap-1.5">
          {(['floor', 'room', 'row'] as const).map((field) => (
            <input
              key={field}
              value={overviewFilterDraft[field]}
              onChange={(event) => onChangeFilterDraft((current) => ({ ...current, [field]: event.target.value }))}
              placeholder={field === 'floor' ? (zh ? '楼层' : 'Floor') : field === 'room' ? (zh ? '机房' : 'Room') : (zh ? '行/列' : 'Row')}
              className="w-20 rounded-lg border px-2 py-1 text-[10px] outline-none"
              style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
            />
          ))}
          <select
            value={overviewFilterDraft.health}
            onChange={(event) => onChangeFilterDraft((current) => ({ ...current, health: event.target.value }))}
            className="rounded-lg border px-2 py-1 text-[10px] outline-none"
            style={{ background: 'var(--app-hover-bg)', borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
          >
            <option value="">{zh ? '全部健康状态' : 'All health'}</option>
            <option value="healthy">{zh ? '健康' : 'Healthy'}</option>
            <option value="offline">{zh ? '离线' : 'Offline'}</option>
            <option value="partial">{zh ? '部分监控' : 'Partial'}</option>
            <option value="unknown">{zh ? '未知' : 'Unknown'}</option>
            <option value="empty">{zh ? '空机柜' : 'Empty'}</option>
          </select>
          <button type="button" onClick={onApplyFilters} className="rounded-lg bg-cyan-600 px-2.5 py-1 text-[10px] font-semibold text-white hover:bg-cyan-700" >
            {zh ? '应用' : 'Apply'}
          </button>
          <button
            type="button"
            onClick={onResetFilters}
            className="rounded-lg border px-2.5 py-1 text-[10px]"
            style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
          >
            {zh ? '重置' : 'Reset'}
          </button>
          <span className="text-[10px]" style={{ color: 'var(--muted-text)' }}>
            {selectedPlanId && activeSpatialLayout?.plan
              ? (zh
                ? `${activeSpatialLayout.items.filter((i) => i.item_type === 'rack').length} 个机柜`
                : `${activeSpatialLayout.items.filter((i) => i.item_type === 'rack').length} racks`)
              : `${rackTotal} ${zh ? '个结果' : 'results'}`}
          </span>
        </div>
      </div>
      <div className="min-h-[460px] flex-1">
        {summaryLoading || (selectedPlanId && activeSpatialLoading) ? (
          <div className="flex h-full items-center justify-center gap-2 text-xs" style={{ color: 'var(--muted-text)' }}>
            <RefreshCw size={14} className="animate-spin" />
            {selectedPlanId && activeSpatialLoading
              ? (zh ? '正在加载当前机房 3D 布局…' : 'Loading selected 3D hall layout…')
              : (zh ? '正在加载机房总览…' : 'Loading data center hall…')}
          </div>
        ) : selectedPlanId && activeSpatialError ? (
          <div className="flex h-full flex-col items-center justify-center gap-2.5 text-xs text-rose-500">
            <AlertTriangle size={20} />
            <span>{zh ? `当前机房 3D 布局加载失败：${activeSpatialError}` : `Failed to load 3D layout: ${activeSpatialError}`}</span>
            <button type="button" onClick={onRetrySpatial} className="rounded border border-rose-500/40 px-3 py-1 text-xs font-medium hover:bg-rose-500/10" >
              {zh ? '重试加载' : 'Retry'}
            </button>
          </div>
        ) : summaryError ? (
          <div className="flex h-full flex-col items-center justify-center gap-2 text-xs text-amber-600">
            <AlertTriangle size={18} />
            <span>{zh ? '机房机柜摘要加载失败' : 'Data center rack summaries failed to load'}</span>
            <button type="button" onClick={onReloadSummaries} className="rounded border border-amber-500/40 px-2 py-1">{zh ? '重试' : 'Retry'}</button>
          </div>
        ) : (
          <React.Suspense
            fallback={
              <div className="flex h-full items-center justify-center gap-2 text-xs" style={{ color: 'var(--muted-text)' }}>
                <RefreshCw size={14} className="animate-spin" /> {zh ? '正在加载 3D 引擎…' : 'Loading 3D engine…'}
              </div>
            }
          >
            <RackFleetOverview
              racks={room3dScopedRacks}
              selectedRackId={selectedRackId}
              onSelectRack={onSelectRack}
              onOpenRack={onOpenRack}
              onGoTo2DLayout={onGoTo2DLayout}
              spatialLayout={syncedLayout}
              roomName={roomName}
              focusRackNonce={focusRackNonce}
              hasActiveFilters={hasActiveFilters}
              businessView={businessView}
              onBusinessViewChange={onBusinessViewChange}
              cameraPreset={cameraPreset}
              onCameraPresetChange={onCameraPresetChange}
              themeMode={themeMode}
              onThemeModeChange={onThemeModeChange}
              inspectorOpen={inspectorOpen}
              onInspectorOpenChange={onInspectorOpenChange}
              layers={layers}
              onLayersChange={onLayersChange}
              zh={zh}
            />
          </React.Suspense>
        )}
      </div>
    </>
  );
});

