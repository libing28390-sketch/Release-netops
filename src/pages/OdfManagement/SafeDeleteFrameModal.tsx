import React from 'react';
import { AlertTriangle, Trash2, X } from 'lucide-react';
import { OdfApiError, OdfFrameSummary } from './odfUtils';

export interface SafeDeleteFrameModalProps {
  frame: OdfFrameSummary;
  deleting: boolean;
  deleteError: OdfApiError | Error | null;
  onConfirm: () => Promise<void>;
  onClose: () => void;
  zh: boolean;
}

export const SafeDeleteFrameModal: React.FC<SafeDeleteFrameModalProps> = ({
  frame,
  deleting,
  deleteError,
  onConfirm,
  onClose,
  zh,
}) => {
  const hasDependencies =
    (frame.occupied_cores || 0) > 0 || (frame.reserved_cores || 0) > 0;

  const apiErr = deleteError instanceof OdfApiError ? deleteError : null;
  const details = apiErr?.details;
  const affectedTrays = Array.isArray(details?.affected_trays)
    ? details.affected_trays.map(t =>
        typeof t === 'string'
          ? t
          : `${t.tray_code || `A${String(t.tray_no ?? '').padStart(2, '0')}`}${
              t.active_port_count != null ? ` (${t.active_port_count})` : ''
            }`,
      )
    : [];
  const connectedPorts = Array.isArray(details?.connected_ports)
    ? details.connected_ports.map(p =>
        typeof p === 'string'
          ? p
          : `${p.port_code || `P${p.port_no ?? ''}`}${p.cable_tag ? ` [${p.cable_tag}]` : ''}`,
      )
    : [];
  const reservedPorts = Array.isArray(details?.reserved_ports)
    ? details.reserved_ports.map(p => (typeof p === 'string' ? p : p.port_code || `P${p.port_no ?? ''}`))
    : [];
  const patchCords = Array.isArray(details?.patch_cords) ? details.patch_cords : [];

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4"
      role="dialog"
      aria-modal="true"
      aria-label={zh ? '删除 ODF 配线架确认' : 'Delete ODF Frame Confirmation'}
    >
      <div
        className="w-full max-w-md space-y-3 rounded-2xl border p-5 shadow-2xl"
        style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
      >
        <div className="flex items-start justify-between gap-2">
          <div className="flex items-center gap-2">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-rose-500/15 text-rose-500">
              <AlertTriangle size={16} />
            </div>
            <div>
              <h3 className="text-sm font-bold" style={{ color: 'var(--heading-text)' }}>
                {zh ? '删除 ODF 配线架' : 'Delete ODF Frame'}
              </h3>
              <div className="text-[11px]" style={{ color: 'var(--muted-text)' }}>
                {frame.name} · {frame.site_label}
                {frame.room ? ` / ${frame.room}` : ''}
              </div>
            </div>
          </div>
          <button type="button" onClick={onClose} className="rounded p-1 hover:bg-slate-500/15">
            <X size={15} />
          </button>
        </div>

        {/* Impact Summary */}
        <div
          className="grid grid-cols-3 gap-2 rounded-xl border p-2.5 text-center text-xs"
          style={{ borderColor: 'var(--card-border)', background: 'var(--app-hover-bg)' }}
        >
          <div>
            <div className="text-[10px]" style={{ color: 'var(--muted-text)' }}>
              {zh ? '总容量' : 'Capacity'}
            </div>
            <div className="font-mono font-bold" style={{ color: 'var(--heading-text)' }}>
              {frame.total_cores}F
            </div>
          </div>
          <div>
            <div className="text-[10px]" style={{ color: 'var(--muted-text)' }}>
              {zh ? '已占用芯' : 'Occupied'}
            </div>
            <div className={`font-mono font-bold ${frame.occupied_cores > 0 ? 'text-rose-500' : ''}`}>
              {frame.occupied_cores}
            </div>
          </div>
          <div>
            <div className="text-[10px]" style={{ color: 'var(--muted-text)' }}>
              {zh ? '预留 / 故障' : 'Res / Fault'}
            </div>
            <div className="font-mono font-bold" style={{ color: 'var(--heading-text)' }}>
              {frame.reserved_cores} / {frame.fault_cores}
            </div>
          </div>
        </div>

        {hasDependencies ? (
          <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-800 dark:text-amber-300">
            <div className="font-semibold">
              {zh ? '存在活跃跳纤或预留端子依赖' : 'Active connections or reservations detected'}
            </div>
            <p className="mt-1 text-[11px] opacity-90">
              {zh
                ? `该 ODF 当前存在 ${frame.occupied_cores} 芯已占用、${frame.reserved_cores} 芯预留。为防止误删生产光路，后端将拦截带依赖的删除操作，请先释放或迁移相关端子。`
                : `This ODF has ${frame.occupied_cores} occupied and ${frame.reserved_cores} reserved cores. Backend dependency protection blocks deleting active ODFs until ports are released.`}
            </p>
          </div>
        ) : (
          <p className="text-xs" style={{ color: 'var(--muted-text)' }}>
            {zh
              ? '确认永久删除该 ODF 配线架及其下属熔配盘和空端子吗？此操作不可撤销。'
              : 'Permanently delete this ODF frame and its empty trays/ports? This cannot be undone.'}
          </p>
        )}

        {/* Structured Backend 409 Dependency Error */}
        {deleteError && (
          <div className="space-y-1.5 rounded-xl border border-rose-500/45 bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-300">
            <div className="flex items-center justify-between gap-2 font-semibold">
              <span>
                {apiErr?.status === 409
                  ? zh
                    ? '删除已被依赖保护拦截 (HTTP 409)'
                    : 'Blocked by Dependency Protection (HTTP 409)'
                  : zh
                    ? '删除失败'
                    : 'Delete Failed'}
              </span>
              {apiErr?.code && (
                <span className="rounded bg-rose-500/15 px-1.5 py-0.5 font-mono text-[10px]">
                  {apiErr.code}
                </span>
              )}
            </div>
            <div className="text-[11px]">{deleteError.message}</div>
            {(affectedTrays.length > 0 ||
              connectedPorts.length > 0 ||
              reservedPorts.length > 0 ||
              patchCords.length > 0) && (
              <div className="mt-1.5 space-y-1 border-t border-rose-500/25 pt-1.5 font-mono text-[11px]">
                {affectedTrays.length > 0 && (
                  <div>
                    {zh ? '受影响熔配盘: ' : 'Affected trays: '}
                    {affectedTrays.slice(0, 8).join(', ')}
                    {affectedTrays.length > 8 ? ` (+${affectedTrays.length - 8})` : ''}
                  </div>
                )}
                {connectedPorts.length > 0 && (
                  <div>
                    {zh ? '在用端子: ' : 'Connected ports: '}
                    {connectedPorts.slice(0, 8).join(', ')}
                    {connectedPorts.length > 8 ? ` (+${connectedPorts.length - 8})` : ''}
                  </div>
                )}
                {reservedPorts.length > 0 && (
                  <div>
                    {zh ? '预留端子: ' : 'Reserved ports: '}
                    {reservedPorts.slice(0, 8).join(', ')}
                    {reservedPorts.length > 8 ? ` (+${reservedPorts.length - 8})` : ''}
                  </div>
                )}
                {patchCords.length > 0 && (
                  <div>
                    {zh ? '关联跳纤: ' : 'Patch cords: '}
                    {patchCords.slice(0, 6).join(', ')}
                    {patchCords.length > 6 ? ` (+${patchCords.length - 6})` : ''}
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        <div className="flex justify-end gap-2 pt-1">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border px-3 py-1.5 text-xs"
            style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
          >
            {zh ? '取消' : 'Cancel'}
          </button>
          <button
            type="button"
            disabled={deleting}
            onClick={() => void onConfirm()}
            className="flex items-center gap-1.5 rounded-lg bg-rose-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
          >
            <Trash2 size={12} />
            {deleting ? (zh ? '删除中…' : 'Deleting…') : zh ? '确认删除' : 'Confirm Delete'}
          </button>
        </div>
      </div>
    </div>
  );
};
