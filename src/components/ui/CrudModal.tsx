import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AlertCircle, Loader2 } from 'lucide-react';
import { FormDialogShell } from './FormLayout';
import { useEscapeClose } from '../../hooks/useEscapeClose';
import { useFocusTrap } from '../../hooks/useFocusTrap';
import { primaryActionBtnClass, secondaryActionBtnClass } from '../shared';

export type CrudModalSize = 'sm' | 'md' | 'lg' | 'xl' | 'drawer';

const SIZE_CLASSES: Record<CrudModalSize, string> = {
  sm: 'max-w-md',
  md: 'max-w-xl',
  lg: 'max-w-3xl',
  xl: 'max-w-5xl',
  drawer: 'max-w-2xl h-full max-h-none rounded-none sm:rounded-l-2xl',
};

export interface CrudModalProps {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: React.ReactNode;
  language?: string;
  size?: CrudModalSize;
  /** Prompt user before discarding unsaved edits on close/Escape/backdrop click. */
  isDirty?: boolean;
  confirmDiscardMessage?: string;
  submitting?: boolean;
  submitLabel?: string;
  cancelLabel?: string;
  submitDisabled?: boolean;
  /** Hide default submit button (e.g. for read-only detail dialogs). */
  hideSubmit?: boolean;
  /** Inline fail-closed error banner displayed above body content. */
  error?: string | Error | null;
  onSubmit?: () => void | Promise<void>;
  footerExtra?: React.ReactNode;
  bodyClassName?: string;
  children: React.ReactNode;
}

/**
 * Accessible CRUD modal / slide-over drawer shell built on `FormDialogShell`,
 * `useEscapeClose`, and `useFocusTrap` with dirty-state guard, submit spinner,
 * and inline error banner.
 */
export const CrudModal: React.FC<CrudModalProps> = ({
  open,
  onClose,
  title,
  description,
  language = 'zh',
  size = 'lg',
  isDirty = false,
  confirmDiscardMessage,
  submitting = false,
  submitLabel,
  cancelLabel,
  submitDisabled = false,
  hideSubmit = false,
  error = null,
  onSubmit,
  footerExtra,
  bodyClassName = '',
  children,
}) => {
  const zh = language === 'zh';
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [confirmingDiscard, setConfirmingDiscard] = useState(false);
  useEffect(() => { if (!open) setConfirmingDiscard(false); }, [open]);
  const requestClose = useCallback(() => {
    if (submitting) return;
    if (isDirty && !confirmingDiscard) {
      setConfirmingDiscard(true);
      return;
    }
    setConfirmingDiscard(false);
    onClose();
  }, [confirmingDiscard, isDirty, onClose, submitting]);
  useEscapeClose(open, requestClose);
  useFocusTrap(containerRef, open);
  if (!open) return null;
  const errorMessage = error instanceof Error ? error.message : (typeof error === 'string' ? error : null);
  const isDrawer = size === 'drawer';
  const handleFormSubmit = (event: React.FormEvent) => { event.preventDefault(); if (submitting || submitDisabled || !onSubmit) return; void onSubmit(); };
  const actions = (
    <div className="flex w-full flex-wrap items-center justify-between gap-2">
      <div className="flex items-center gap-2">{footerExtra}</div>
      <div className="flex items-center gap-2">
        <button type="button" disabled={submitting} onClick={requestClose} className={secondaryActionBtnClass} > {cancelLabel || (zh ? '取消' : 'Cancel')} </button>
        {!hideSubmit && onSubmit && (
          <button type="submit" disabled={submitting || submitDisabled} className={primaryActionBtnClass} >
            {submitting && <Loader2 size={14} className="animate-spin" aria-hidden="true" />}
            <span>{submitLabel || (zh ? '保存' : 'Save')}</span>
          </button>
        )}
      </div>
    </div>
  );
  return (
    <div
      className={`fixed inset-0 z-[100] flex bg-slate-950/55 backdrop-blur-[2px] ${
        isDrawer ? 'items-stretch justify-end' : 'items-center justify-center p-2 sm:p-4'
      }`}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) requestClose();
      }}
    >
      <div
        ref={containerRef}
        tabIndex={-1}
        className={`flex w-full outline-none ${isDrawer ? 'h-full justify-end' : 'justify-center'}`}
      >
        <form
          onSubmit={handleFormSubmit}
          noValidate
          className={`flex w-full ${isDrawer ? 'h-full justify-end' : 'justify-center'}`}
        >
          <FormDialogShell
            title={title}
            description={description}
            onClose={requestClose}
            closeDisabled={submitting}
            language={language}
            widthClassName={`${SIZE_CLASSES[size]}${isDrawer ? '' : ' !max-h-[min(92dvh,900px)]'}`}
            bodyClassName={bodyClassName}
            actions={actions}
          >
            {confirmingDiscard && (
              <div
                role="alert"
                className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900 dark:border-amber-700/60 dark:bg-amber-950/40 dark:text-amber-200"
              >
                <span> {confirmDiscardMessage || (zh ? '存在未保存的修改，确定要放弃并关闭吗？' : 'You have unsaved changes. Discard and close?')} </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setConfirmingDiscard(false)}
                    className="rounded border border-amber-400/60 px-2.5 py-1 font-medium hover:bg-amber-100 dark:hover:bg-amber-900/50"
                  >
                    {zh ? '继续编辑' : 'Keep editing'}
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setConfirmingDiscard(false);
                      onClose();
                    }}
                    className="rounded bg-amber-600 px-2.5 py-1 font-medium text-white hover:bg-amber-700"
                  >
                    {zh ? '放弃修改' : 'Discard'}
                  </button>
                </div>
              </div>
            )}
            {errorMessage && (
              <div
                role="alert"
                className="mb-4 flex items-start gap-2 rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-red-700 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-300"
              >
                <AlertCircle size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
                <span className="min-w-0 break-words">{errorMessage}</span>
              </div>
            )}
            {children}
          </FormDialogShell>
        </form>
      </div>
    </div>
  );
};

export default CrudModal;

