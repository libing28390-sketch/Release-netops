import React from 'react';
import { ChevronsUpDown, Crosshair, Download, Layers, Maximize2, PanelRightClose, PanelRightOpen, Plus, Zap, ZoomIn, ZoomOut } from 'lucide-react';
import type { RackLayout, RackSummary, RackVM } from '../types';
import RackElevation from './RackElevation';
import { lazyWithRetry } from '../../../utils/lazyWithRetry';
import { useSystem } from '../../../hooks/useSystem';

const Rack3DContainer = lazyWithRetry(() => import('../Rack3D').then(m => ({ default: m.Rack3DContainer })));

export interface RackSingleViewPanelProps {
  zh: boolean;
  viewMode: '2d' | '3d';
  viewSide: 'front' | 'rear' | 'both';
  selectedRack: RackSummary;
  siteLabelText: string;
  layout: RackLayout;
  rackVM: RackVM | null;
  selectedDeviceId: string | null;
  drawerVisible: boolean;
  rackScale: number;
  collapseEmpty: boolean;
  showDeviceList: boolean;
  isRackFullscreen: boolean;
  rackScrollRef: React.RefObject<HTMLDivElement | null>;
  onSetViewSide: (side: 'front' | 'rear' | 'both') => void;
  onZoomIn: () => void;
  onZoomOut: () => void;
  onResetZoom: () => void;
  onFitToScreen: () => void;
  onScrollToDevices: () => void;
  onToggleCollapseEmpty: () => void;
  onToggleDeviceList: () => void;
  onDownloadRack: () => void;
  onOpenInstallDevice: () => void;
  onOpenInstallDeviceAtU: (u: number) => void;
  onDeviceMove: (deviceId: string, newStartU: number) => Promise<void>;
  onDeviceSelect: (deviceId: string) => void;
  onFallbackTo2D: () => void;
  onToggleFullscreen: () => void;
}

export const RackSingleViewPanel: React.FC<RackSingleViewPanelProps> = React.memo(({
  zh, viewMode, viewSide, layout, rackVM,
  selectedDeviceId, drawerVisible, rackScale, collapseEmpty, showDeviceList,
  isRackFullscreen, rackScrollRef,
  onSetViewSide, onZoomIn, onZoomOut, onResetZoom, onFitToScreen, onScrollToDevices,
  onToggleCollapseEmpty, onToggleDeviceList, onDownloadRack, onOpenInstallDevice,
  onOpenInstallDeviceAtU, onDeviceMove, onDeviceSelect, onFallbackTo2D, onToggleFullscreen,
}) => {
  const { hasModule } = useSystem();
  const monitoringAllowed = hasModule('monitoring');
  return (
  <>
    <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-1.5 border-b" style={{ borderColor: 'var(--card-border)' }}>
      <div className="flex min-w-0 flex-wrap items-center gap-1.5">
        {viewMode === '2d' ? (
          <>
            <div className="flex shrink-0 items-center rounded-lg p-0.5" style={{ background: 'var(--app-hover-bg)' }}>
              {([['front', zh ? '前面板' : 'Front'], ['rear', zh ? '后面板' : 'Rear'], ['both', zh ? '双面' : 'Dual']] as const).map(([id, lbl]) => (
                <button key={id} type="button" onClick={() => onSetViewSide(id)} className={`shrink-0 whitespace-nowrap px-2.5 py-1 rounded-md text-[11px] font-semibold transition-all ${viewSide === id ? 'bg-cyan-600 text-white shadow-sm' : ''}`} style={viewSide !== id ? { color: 'var(--muted-text)' } : {}}>
                  {lbl}
                </button>
              ))}
            </div>
            <div className="flex shrink-0 items-center gap-0.5 rounded-lg p-0.5" style={{ background: 'var(--app-hover-bg)' }}>
              <button type="button" onClick={onZoomOut} className="shrink-0 p-1 rounded-md hover:bg-cyan-500/15" style={{ color: 'var(--muted-text)' }} title={zh ? '缩小' : 'Zoom out'} aria-label={zh ? '缩小' : 'Zoom out'}><ZoomOut size={12} /></button>
              <button type="button" onClick={onResetZoom} className="shrink-0 whitespace-nowrap px-1.5 py-0.5 rounded-md text-[10.5px] font-mono font-medium hover:bg-cyan-500/15" style={{ color: 'var(--muted-text)' }}>{Math.round(rackScale * 100)}%</button>
              <button type="button" onClick={onZoomIn} className="shrink-0 p-1 rounded-md hover:bg-cyan-500/15" style={{ color: 'var(--muted-text)' }} title={zh ? '放大' : 'Zoom in'} aria-label={zh ? '放大' : 'Zoom in'}><ZoomIn size={12} /></button>
              <button type="button" onClick={onFitToScreen} className="shrink-0 p-1 rounded-md hover:bg-cyan-500/15" style={{ color: 'var(--muted-text)' }} title={zh ? '适应屏幕高度' : 'Fit height'} aria-label={zh ? '适应屏幕高度' : 'Fit height'}><Maximize2 size={12} /></button>
              <button type="button" onClick={onScrollToDevices} className="flex shrink-0 whitespace-nowrap items-center gap-1 px-1.5 py-0.5 rounded-md text-[10.5px] font-medium text-cyan-600 hover:bg-cyan-500/15" title={zh ? '定位设备' : 'Locate'}>
                <Crosshair size={11} /><span className="hidden xl:inline">{zh ? '定位设备' : 'Locate'}</span>
              </button>
            </div>
          </>
        ) : (
          <div className="flex flex-wrap items-center gap-2 text-[11px] font-medium">
            <span className="shrink-0 whitespace-nowrap" style={{ color: 'var(--muted-text)' }}>
              {layout.total_used} / {layout.total_u} ({layout.available_u} {zh ? '可用' : 'free'})
            </span>
            {monitoringAllowed && (layout as any).power_capacity_watts > 0 && (
              <span className={`shrink-0 whitespace-nowrap flex items-center gap-1 ${((layout as any).power_utilization_pct ?? 0) > 80 ? 'text-red-500' : ((layout as any).power_utilization_pct ?? 0) > 60 ? 'text-amber-500' : 'text-emerald-500'}`}>
                <Zap size={11} />{(layout as any).power_used_watts ?? 0} / {(layout as any).power_capacity_watts} W
                {(layout as any).power_utilization_pct != null && <span className="text-[10px]">({(layout as any).power_utilization_pct}%)</span>}
              </span>
            )}
          </div>
        )}
      </div>
      <div className="flex max-w-full flex-wrap items-center gap-1.5">
        {viewMode === '2d' && (
          <>
            <button
              type="button"
              onClick={onToggleCollapseEmpty}
              title={collapseEmpty ? (zh ? '展开空 U 位' : 'Expand empty U') : (zh ? '折叠空 U 位' : 'Collapse empty U')}
              aria-label={collapseEmpty ? (zh ? '展开空 U 位' : 'Expand empty U') : (zh ? '折叠空 U 位' : 'Collapse empty U')}
              className={`inline-flex shrink-0 whitespace-nowrap items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-medium transition-colors ${collapseEmpty ? 'border-cyan-500/40 bg-cyan-600/15 text-cyan-600' : 'hover:border-cyan-500/40 hover:text-cyan-600'}`}
              style={!collapseEmpty ? { borderColor: 'var(--card-border)', background: 'var(--card-bg)', color: 'var(--muted-text)' } : {}}
            >
              {collapseEmpty ? <ChevronsUpDown size={12} /> : <Layers size={12} />}
              <span className="hidden xl:inline">{collapseEmpty ? (zh ? '展开空 U 位' : 'Expand empty U') : (zh ? '折叠空 U 位' : 'Collapse empty U')}</span>
            </button>
            <button
              type="button"
              onClick={onDownloadRack}
              title={zh ? '导出机柜图' : 'Export PNG'}
              aria-label={zh ? '导出机柜图' : 'Export PNG'}
              className="inline-flex shrink-0 whitespace-nowrap items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-medium transition-colors hover:border-cyan-500/40 hover:text-cyan-600"
              style={{ borderColor: 'var(--card-border)', background: 'var(--card-bg)', color: 'var(--body-text)' }}
            >
              <Download size={12} />
              <span className="hidden xl:inline">{zh ? '导出机柜图' : 'Export PNG'}</span>
            </button>
          </>
        )}
        <button
          type="button"
          onClick={onToggleDeviceList}
          title={zh ? '设备清单' : 'Devices'}
          className={`inline-flex shrink-0 whitespace-nowrap items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-medium transition-colors ${showDeviceList ? 'border-cyan-500/40 bg-cyan-600/15 text-cyan-600' : 'hover:border-cyan-500/40 hover:text-cyan-600'}`}
          style={!showDeviceList ? { borderColor: 'var(--card-border)', background: 'var(--card-bg)', color: 'var(--muted-text)' } : {}}
        >
          {showDeviceList ? <PanelRightOpen size={12} /> : <PanelRightClose size={12} />}
          <span>{zh ? '设备清单' : 'Devices'}</span>
          <span className="font-mono text-[10px] opacity-80">({layout.devices.length})</span>
        </button>
        {viewMode === '2d' && (
          <button
            type="button"
            onClick={onOpenInstallDevice}
            title={zh ? '设备上架' : 'Mount device'}
            className="inline-flex shrink-0 whitespace-nowrap items-center gap-1 rounded-lg bg-cyan-600 px-2.5 py-1 text-[11px] font-semibold text-white transition-colors hover:bg-cyan-700"
          >
            <Plus size={12} />
            <span className="hidden xl:inline">{zh ? '设备上架' : 'Mount'}</span>
            <span className="xl:hidden">{zh ? '上架' : 'Mount'}</span>
          </button>
        )}
      </div>
    </div>

    {viewMode === '3d' && rackVM ? (
      <div className="flex-1 min-h-0 relative" style={{ paddingRight: drawerVisible ? 396 : undefined }}>
        <React.Suspense fallback={<div className="flex items-center justify-center h-full text-xs" style={{ color: 'var(--muted-text)' }}>{zh ? '正在加载 3D 引擎...' : 'Loading 3D Engine...'}</div>}>
          <Rack3DContainer
            rackVM={rackVM}
            selectedDeviceId={selectedDeviceId}
            onSelectDevice={onDeviceSelect}
            onFallbackTo2D={onFallbackTo2D}
            isFullscreen={isRackFullscreen}
            onToggleFullscreen={onToggleFullscreen}
            zh={zh}
          />
        </React.Suspense>
      </div>
    ) : (
      <div className="flex-1 min-h-0 overflow-auto p-3" ref={rackScrollRef} style={{ paddingRight: drawerVisible ? 396 : undefined }}>
        <div style={{ transform: `scale(${rackScale})`, transformOrigin: 'top center' }}>
          {viewSide === 'both' ? (
            <div className="mx-auto flex w-full max-w-[960px] flex-wrap items-start justify-center gap-6">
              {(['front', 'rear'] as const).map(side => (
                <div key={side} className="min-w-0 flex-1 basis-[340px] max-w-[456px]">
                  <RackElevation
                    layout={layout}
                    viewSide={side}
                    selectedDeviceId={selectedDeviceId}
                    zh={zh}
                    collapseEmpty={collapseEmpty}
                    rackScale={rackScale}
                    scrollContainerRef={rackScrollRef}
                    onDeviceMove={onDeviceMove}
                    onDeviceSelect={onDeviceSelect}
                    onEmptySlotClick={onOpenInstallDeviceAtU}
                  />
                </div>
              ))}
            </div>
          ) : (
            <RackElevation
              layout={layout}
              viewSide={viewSide}
              selectedDeviceId={selectedDeviceId}
              zh={zh}
              collapseEmpty={collapseEmpty}
              rackScale={rackScale}
              scrollContainerRef={rackScrollRef}
              onDeviceMove={onDeviceMove}
              onDeviceSelect={onDeviceSelect}
              onEmptySlotClick={onOpenInstallDeviceAtU}
            />
          )}
        </div>
      </div>
    )}
  </>
  );
});

export default RackSingleViewPanel;
