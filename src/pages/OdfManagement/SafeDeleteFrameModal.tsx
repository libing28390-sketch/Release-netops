import React, { useEffect } from 'react';
import { AlertTriangle, Trash2, X } from 'lucide-react';
import { getDisplaySiteName, ODF_STYLES, OdfApiError, OdfFrameSummary } from './odfUtils';

export interface SafeDeleteFrameModalProps {
  frame: OdfFrameSummary;
  deleting: boolean;
  deleteError: OdfApiError | Error | null;
  onConfirm: () => Promise<void>;
  onClose: () => void;
  zh: boolean;
}

export const SafeDeleteFrameModal: React.FC<SafeDeleteFrameModalProps> = ({frame, deleting, deleteError, onConfirm, onClose, zh,}) => {
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => { if (e.key === 'Escape' && !deleting) onClose(); };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [deleting, onClose]);
  const hasDependencies = (frame.occupied_cores || 0) > 0 || (frame.reserved_cores || 0) > 0;
  const apiErr = deleteError instanceof OdfApiError ? deleteError : null;
  const details = apiErr?.details;
  const affectedTrays = Array.isArray(details?.affected_trays)
    ? details.affected_trays.map(t =>
        typeof t === 'string'
          ? t
          : `${t.tray_code || `A${String(t.tray_no ?? '').padStart(2, '0')}`}${t.active_port_count != null ? ` (${t.active_port_count})` : ''}`,
      )
    : [];
  const connectedPorts = Array.isArray(details?.connected_ports)
    ? details.connected_ports.map(p =>
        typeof p === 'string' ? p : `${p.port_code || `P${p.port_no ?? ''}`}${p.cable_tag ? ` [${p.cable_tag}]` : ''}`,
      )
    : [];
  const inboundRefs = Array.isArray(details?.inbound_references)
    ? details.inbound_references.map(r =>
        typeof r === 'string' ? r : `${r.source_frame_name || r.source_frame_id || 'ODF'} ${r.source_port_code || ''} → ${r.target_port_code || ''}`.trim(),
      )
    : [];
  const faultWithConnCount = Number(details?.fault_with_connection_count || 0);
  const patchCords = Array.isArray(details?.patch_cords) ? details.patch_cords : [];
  const depSections: Array<[string, string[], number]> = [
    [zh ? '受影响熔配盘: ' : 'Affected trays: ', affectedTrays, 8],
    [zh ? '在用/预留端子: ' : 'Active/reserved ports: ', connectedPorts, 8],
    [zh ? '外部互联引用: ' : 'Inbound references: ', inboundRefs, 8],
    [zh ? '含连接故障芯: ' : 'Faulted active cores: ', faultWithConnCount > 0 ? [String(faultWithConnCount)] : [], 1],
    [zh ? '关联跳纤: ' : 'Patch cords: ', patchCords, 6],
  ];
  const hasDepDetails = depSections.some(([, items]) => items.length > 0);
  const summaryCells: Array<[string, React.ReactNode, string?]> = [
    [zh ? '总容量' : 'Capacity', `${frame.total_cores}F`],
    [zh ? '已占用芯' : 'Occupied', frame.occupied_cores, frame.occupied_cores > 0 ? 'text-rose-500' : undefined],
    [zh ? '预留 / 故障' : 'Res / Fault', `${frame.reserved_cores} / ${frame.fault_cores}`],
  ];
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4"
      role="dialog"
      aria-modal="true"
      aria-label={zh ? '删除 ODF 配线架确认' : 'Delete ODF Frame Confirmation'}
    >
      <div className="flex max-h-[92dvh] w-full max-w-md flex-col overflow-hidden rounded-2xl border shadow-2xl" style={ODF_STYLES.card}>
        <div className="flex-1 space-y-3 overflow-y-auto p-5">
        <div className="flex items-start justify-between gap-2">
          <div className="flex items-center gap-2">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-rose-500/15 text-rose-500"> <AlertTriangle size={16} /> </div>
            <div>
              <h3 className="text-sm font-bold" style={ODF_STYLES.heading}> {zh ? '删除 ODF 配线架' : 'Delete ODF Frame'} </h3>
              <div className="text-[11px]" style={ODF_STYLES.muted}>
                {frame.name} · {getDisplaySiteName(frame)}{frame.room ? ` / ${frame.room}` : ''}
              </div>
            </div>
          </div>
          <button type="button" disabled={deleting} onClick={onClose} aria-label={zh ? '关闭删除确认' : 'Close delete confirmation'} className="rounded p-1 hover:bg-slate-500/15 disabled:opacity-40"> <X size={15} /> </button>
        </div>
        <div className="grid grid-cols-1 gap-2 rounded-xl border p-2.5 text-center text-xs sm:grid-cols-3" style={ODF_STYLES.hover}>
          {summaryCells.map(([label, val, cls]) => (
            <div key={label}>
              <div className="text-[10px]" style={ODF_STYLES.muted}>{label}</div>
              <div className={`font-mono font-bold ${cls || ''}`} style={cls ? undefined : ODF_STYLES.heading}>
                {val}
              </div>
            </div>
          ))}
        </div>
        {hasDependencies ? (
          <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-800 dark:text-amber-300">
            <div className="font-semibold"> {zh ? '存在活跃跳纤或预留端子依赖' : 'Active connections or reservations detected'} </div>
            <p className="mt-1 text-[11px] opacity-90">
              {zh
                ? `该 ODF 当前存在 ${frame.occupied_cores} 芯已占用、${frame.reserved_cores} 芯预留。为防止误删生产光路，后端将拦截带依赖的删除操作，请先释放或迁移相关端子。`
                : `This ODF has ${frame.occupied_cores} occupied and ${frame.reserved_cores} reserved cores. Backend dependency protection blocks deleting active ODFs until ports are released.`}
            </p>
          </div>
        ) : (
          <p className="text-xs" style={ODF_STYLES.muted}>
            {zh
              ? '确认永久删除该 ODF 配线架及其下属熔配盘和空端子吗？此操作不可撤销。'
              : 'Permanently delete this ODF frame and its empty trays/ports? This cannot be undone.'}
          </p>
        )}
        {deleteError && (
          <div className="space-y-1.5 rounded-xl border border-rose-500/45 bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-300">
            <div className="flex items-center justify-between gap-2 font-semibold">
              <span> {apiErr?.status === 409 ? (zh ? '删除已被依赖保护拦截 (HTTP 409)' : 'Blocked by Dependency Protection (HTTP 409)') : (zh ? '删除失败' : 'Delete Failed')} </span>
              {apiErr?.code && (
                <span className="rounded bg-rose-500/15 px-1.5 py-0.5 font-mono text-[10px]">{apiErr.code}</span>
              )}
            </div>
            <div className="text-[11px]">{deleteError.message}</div>
            {hasDepDetails && (
              <div className="mt-1.5 space-y-1 border-t border-rose-500/25 pt-1.5 font-mono text-[11px]">
                {depSections.map(([label, items, max]) =>
                  items.length > 0 ? (
                    <div key={label}>
                      {label}{items.slice(0, max).join(', ')}{items.length > max ? ` (+${items.length - max})` : ''}
                    </div>
                  ) : null,
                )}
              </div>
            )}
          </div>
        )}
        </div>
        <div className="flex shrink-0 justify-end gap-2 border-t px-5 pt-3 pb-[calc(0.75rem+env(safe-area-inset-bottom,0px))]" style={ODF_STYLES.border}>
          <button type="button" onClick={onClose} className="min-h-[44px] rounded-lg border px-3 py-1.5 text-xs sm:min-h-0" style={ODF_STYLES.borderedMuted}> {zh ? '取消' : 'Cancel'} </button>
          <button
            type="button"
            disabled={deleting}
            onClick={() => void onConfirm()}
            className="flex min-h-[44px] items-center gap-1.5 rounded-lg bg-rose-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50 sm:min-h-0"
          >
            <Trash2 size={12} />
            {deleting ? (zh ? '删除中…' : 'Deleting…') : (zh ? '确认删除' : 'Confirm Delete')}
          </button>
        </div>
      </div>
    </div>
  );
};

