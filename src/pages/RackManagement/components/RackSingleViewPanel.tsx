import React, { useState } from 'react';
import { ChevronsUpDown, Crosshair, Download, Layers, List, Maximize2, PanelRightClose, PanelRightOpen, Plus, Zap, ZoomIn, ZoomOut } from 'lucide-react';
import type { RackLayout, RackSummary, RackVM } from '../types';
import RackElevation from './RackElevation';
import { lazyWithRetry } from '../../../utils/lazyWithRetry';
import { useSystem } from '../../../hooks/useSystem';
import { useIsMobile } from '../../../hooks/useIsMobile';
import { MobileCard, MobileCardField, MobileCardList } from '../../../components/ui/MobileCardList';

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
  const isMobile = useIsMobile();
  const [mobileView, setMobileView] = useState<'list' | 'canvas'>('canvas');
  const monitoringAllowed = hasModule('monitoring');
  return (
  <>
    <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-1.5 border-b" style={{ borderColor: 'var(--card-border)' }}>
      <div className="flex min-w-0 flex-wrap items-center gap-1.5">
        {isMobile && (
          <div className="flex shrink-0 items-center rounded-lg p-0.5" role="group" aria-label={zh ? '移动端视图切换' : 'Mobile view toggle'} style={{ background: 'var(--app-hover-bg)' }}>
            <button
              type="button"
              data-testid="rack-single-mobile-list-btn"
              onClick={() => setMobileView('list')}
              className={`inline-flex min-h-[44px] items-center gap-1 rounded-md px-2.5 text-xs font-semibold ${mobileView === 'list' ? 'bg-cyan-600 text-white shadow-sm' : ''}`}
              style={mobileView !== 'list' ? { color: 'var(--muted-text)' } : undefined}
            >
              <List size={14} />{zh ? '列表' : 'List'}
            </button>
            <button
              type="button"
              data-testid="rack-single-mobile-canvas-btn"
              onClick={() => setMobileView('canvas')}
              className={`inline-flex min-h-[44px] items-center gap-1 rounded-md px-2.5 text-xs font-semibold ${mobileView === 'canvas' ? 'bg-cyan-600 text-white shadow-sm' : ''}`}
              style={mobileView !== 'canvas' ? { color: 'var(--muted-text)' } : undefined}
            >
              <Layers size={14} />{zh ? '画布' : 'Canvas'}
            </button>
          </div>
        )}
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
              <button type="button" onClick={onZoomOut} className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-md p-1 hover:bg-cyan-500/15 md:min-h-0 md:min-w-0" style={{ color: 'var(--muted-text)' }} title={zh ? '缩小' : 'Zoom out'} aria-label={zh ? '缩小' : 'Zoom out'}><ZoomOut size={12} /></button>
              <button type="button" onClick={onResetZoom} className="inline-flex min-h-[44px] shrink-0 items-center whitespace-nowrap rounded-md px-1.5 py-0.5 font-mono text-[10.5px] font-medium hover:bg-cyan-500/15 md:min-h-0" style={{ color: 'var(--muted-text)' }}>{Math.round(rackScale * 100)}%</button>
              <button type="button" onClick={onZoomIn} className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-md p-1 hover:bg-cyan-500/15 md:min-h-0 md:min-w-0" style={{ color: 'var(--muted-text)' }} title={zh ? '放大' : 'Zoom in'} aria-label={zh ? '放大' : 'Zoom in'}><ZoomIn size={12} /></button>
              <button type="button" onClick={onFitToScreen} className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-md p-1 hover:bg-cyan-500/15 md:min-h-0 md:min-w-0" style={{ color: 'var(--muted-text)' }} title={zh ? '适应屏幕高度' : 'Fit height'} aria-label={zh ? '适应屏幕高度' : 'Fit height'}><Maximize2 size={12} /></button>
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

    {isMobile && mobileView === 'list' ? (
      <div className="flex-1 min-h-0 overflow-y-auto p-3" data-testid="rack-single-mobile-list">
        {layout.devices.length === 0 ? (
          <div className="py-10 text-center text-xs" style={{ color: 'var(--muted-text)' }}>{zh ? '当前机柜暂无已上架设备' : 'No devices installed in this rack'}</div>
        ) : (
          <MobileCardList>
            {layout.devices.map((dev) => {
              const isUMount = (dev.mount_kind || 'u_mount') === 'u_mount';
              const hU = dev.height_u ?? dev.u_height ?? 1;
              const uLabel = isUMount ? `U${dev.start_u ?? '—'}${hU > 1 && dev.start_u != null ? `–U${dev.start_u + hU - 1}` : ''}` : (dev.mount_kind || '—');
              return (
                <MobileCard
                  key={dev.id}
                  title={dev.name}
                  subtitle={[dev.vendor, dev.model].filter(Boolean).join(' ') || dev.device_role}
                  badge={<span className="rounded bg-cyan-500/15 px-2 py-0.5 font-mono text-[10px] font-semibold text-cyan-700 dark:text-cyan-300">{uLabel}</span>}
                  onClick={() => onDeviceSelect(dev.id)}
                >
                  <MobileCardField label={zh ? '高度' : 'Height'} value={`${hU}U`} />
                  <MobileCardField label={zh ? '安装面' : 'Position'} value={dev.position || 'front'} />
                  <MobileCardField label={zh ? '功率' : 'Power'} value={`${dev.power_watts ?? 0} W`} />
                </MobileCard>
              );
            })}
          </MobileCardList>
        )}
      </div>
    ) : viewMode === '3d' && rackVM ? (
      <div className="flex-1 min-h-0 relative touch-none" style={{ paddingRight: drawerVisible && !isMobile ? 396 : undefined }}>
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
      <div className="flex-1 min-h-0 overflow-auto p-3 touch-pan-x touch-pan-y" ref={rackScrollRef} style={{ paddingRight: drawerVisible && !isMobile ? 396 : undefined }}>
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
