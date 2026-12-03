import React, { useRef, type RefObject } from 'react';
import { AlertTriangle, Building2, LoaderCircle, X } from 'lucide-react';
import { useEscapeClose } from '../../../hooks/useEscapeClose';
import { useFocusTrap } from '../../../hooks/useFocusTrap';

export interface RackImportPreviewRow {
  row: number;
  name: string;
  site_name: string;
  location_path: string;
  created_spaces: string[];
}

interface RackImportPreviewDialogProps {
  isOpen: boolean;
  rows: RackImportPreviewRow[];
  language: 'zh' | 'en';
  saving: boolean;
  error?: string;
  returnFocusRef?: RefObject<HTMLElement | null>;
  onClose: () => void;
  onConfirm: () => void;
}

export const RackImportPreviewDialog: React.FC<RackImportPreviewDialogProps> = ({
  isOpen,
  rows,
  language,
  saving,
  error = '',
  returnFocusRef,
  onClose,
  onConfirm,
}) => {
  const zh = language === 'zh';
  const dialogRef = useRef<HTMLDivElement>(null);
  const close = () => {
    if (!saving) onClose();
  };
  useEscapeClose(isOpen && !saving, close);
  useFocusTrap(dialogRef, isOpen, '[data-rack-import-cancel]', returnFocusRef);

  if (!isOpen) return null;
  const targetFor = (row: RackImportPreviewRow) =>
    row.location_path || (zh ? '未分配机房（沿用无空间导入）' : 'Unassigned (no location)');

  return (
    <div
      className="fixed inset-0 z-[70] flex items-center justify-center bg-slate-950/55 p-3 backdrop-blur-sm sm:p-5"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) close();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="rack-import-preview-title"
        aria-describedby="rack-import-preview-description"
        tabIndex={-1}
        className="flex max-h-[min(88vh,900px)] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border shadow-2xl outline-none"
        style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="flex items-start gap-3 border-b p-4 sm:p-5" style={{ borderColor: 'var(--card-border)' }}>
          <div className="rounded-xl bg-cyan-500/15 p-2.5 text-cyan-700 dark:text-cyan-300" aria-hidden="true">
            <Building2 size={20} />
          </div>
          <div className="min-w-0 flex-1">
            <h2 id="rack-import-preview-title" className="text-base font-semibold" style={{ color: 'var(--heading-text)' }}>
              {zh ? '确认机柜与空间导入' : 'Confirm Rack and Space Import'}
            </h2>
            <p id="rack-import-preview-description" className="mt-1 text-xs leading-relaxed" style={{ color: 'var(--muted-text)' }}>
              {zh
                ? '这是服务器校验后的预览，尚未写入数据。确认后，机柜和缺失空间会在同一事务中创建。'
                : 'This is the server-validated preview; nothing has been written. After confirmation, racks and missing spaces are created in one transaction.'}
            </p>
          </div>
          <button
            type="button"
            aria-label={zh ? '关闭导入预览' : 'Close import preview'}
            disabled={saving}
            onClick={close}
            className="rounded-lg p-2 transition-colors hover:bg-slate-500/10 disabled:opacity-40"
            style={{ color: 'var(--muted-text)' }}
          >
            <X size={17} />
          </button>
        </div>

        <div className="min-h-0 flex-1 space-y-3 overflow-auto p-4 sm:p-5">
          {error && (
            <div role="alert" className="flex items-start gap-2 rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2.5 text-xs text-red-700 dark:text-red-300">
              <AlertTriangle size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
              <span>{error}</span>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-2 text-xs" style={{ color: 'var(--muted-text)' }}>
            <span className="font-semibold" style={{ color: 'var(--heading-text)' }}>
              {zh ? `共 ${rows.length} 个机柜` : `${rows.length} racks`}
            </span>
          </div>

          {rows.some((row) => !row.location_path) && (
            <p className="text-[11px] leading-relaxed sm:hidden" style={{ color: 'var(--muted-text)' }}>
              {zh ? '未分配机柜沿用无空间导入流程。' : 'Unassigned racks use the legacy no-location flow.'}
            </p>
          )}
          <p className="text-[11px] leading-relaxed sm:hidden" style={{ color: 'var(--muted-text)' }}>
            {zh ? '可左右滑动查看完整层级路径和新建空间。' : 'Swipe horizontally to inspect full paths and spaces to create.'}
          </p>
          <div className="overflow-x-auto rounded-xl border" style={{ borderColor: 'var(--card-border)' }}>
            <table className="min-w-[760px] w-full border-collapse text-left text-xs">
              <caption className="sr-only">
                {zh ? '逐行显示机柜目标位置和将创建的新空间' : 'Rack target locations and new spaces by workbook row'}
              </caption>
              <thead style={{ background: 'var(--app-hover-bg)', color: 'var(--muted-text)' }}>
                <tr>
                  <th scope="col" className="px-3 py-2.5 font-semibold">{zh ? 'Excel 行' : 'Excel row'}</th>
                  <th scope="col" className="px-3 py-2.5 font-semibold">{zh ? '机柜' : 'Rack'}</th>
                  <th scope="col" className="px-3 py-2.5 font-semibold">{zh ? '站点' : 'Site'}</th>
                  <th scope="col" className="px-3 py-2.5 font-semibold">{zh ? '目标层级路径' : 'Target hierarchy'}</th>
                  <th scope="col" className="px-3 py-2.5 font-semibold">{zh ? '本次新建空间' : 'Spaces to create'}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={`${row.row}-${row.name}`} className="border-t align-top" style={{ borderColor: 'var(--card-border)' }}>
                    <th scope="row" className="whitespace-nowrap px-3 py-3 font-mono font-medium" style={{ color: 'var(--muted-text)' }}>
                      {row.row}
                    </th>
                    <td className="min-w-36 px-3 py-3 font-semibold" style={{ color: 'var(--heading-text)' }}>{row.name}</td>
                    <td className="min-w-32 px-3 py-3" style={{ color: 'var(--body-text)' }}>{row.site_name || '—'}</td>
                    <td className="min-w-56 px-3 py-3 leading-relaxed break-words" style={{ color: 'var(--body-text)' }}>
                      {targetFor(row)}
                    </td>
                    <td className="min-w-56 px-3 py-3 leading-relaxed" style={{ color: 'var(--body-text)' }}>
                      {row.created_spaces.length > 0 ? (
                        <ul className="list-disc space-y-1 pl-4">
                          {row.created_spaces.map((path) => <li key={path} className="break-words">{path}</li>)}
                        </ul>
                      ) : row.location_path ? (
                        <span style={{ color: 'var(--muted-text)' }}>{zh ? '复用已有空间，无需新建' : 'Existing spaces reused; none created'}</span>
                      ) : (
                        <span style={{ color: 'var(--muted-text)' }}>{zh ? '无空间创建' : 'No spaces created'}</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="flex flex-col-reverse gap-2 border-t p-4 sm:flex-row sm:justify-end sm:p-5" style={{ borderColor: 'var(--card-border)' }}>
          <button
            data-rack-import-cancel="true"
            type="button"
            disabled={saving}
            onClick={close}
            className="rounded-lg border px-4 py-2 text-sm font-medium transition-colors hover:bg-slate-500/10 disabled:opacity-50"
            style={{ borderColor: 'var(--card-border)', color: 'var(--body-text)' }}
          >
            {zh ? '取消' : 'Cancel'}
          </button>
          <button
            type="button"
            disabled={saving || rows.length === 0}
            onClick={onConfirm}
            className="inline-flex items-center justify-center gap-2 rounded-lg bg-cyan-700 px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-cyan-800 disabled:cursor-wait disabled:opacity-60 dark:bg-cyan-600 dark:hover:bg-cyan-500"
          >
            {saving && <LoaderCircle size={15} className="animate-spin" aria-hidden="true" />}
            {saving
              ? (zh ? '正在导入…' : 'Importing…')
              : (zh ? `确认导入 ${rows.length} 个机柜` : `Import ${rows.length} racks`)}
          </button>
        </div>
      </div>
    </div>
  );
};

export default RackImportPreviewDialog;
