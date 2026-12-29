import React, { useEffect } from 'react';
import { X } from 'lucide-react';
import { useEscapeClose } from '../../hooks/useEscapeClose';

export interface MobileBottomSheetProps {
  open: boolean;
  onClose: () => void;
  title?: React.ReactNode;
  subtitle?: React.ReactNode;
  footer?: React.ReactNode;
  fullScreen?: boolean;
  className?: string;
  closeLabel?: string;
  children: React.ReactNode;
}

/**
 * Reusable mobile-first bottom sheet (renders as a bottom drawer on <768px and
 * centered dialog on >=768px, or full-height panel when `fullScreen` is true).
 * Locks body scroll while open and supports Escape / backdrop click dismissal.
 */
export const MobileBottomSheet: React.FC<MobileBottomSheetProps> = ({
  open,
  onClose,
  title,
  subtitle,
  footer,
  fullScreen = false,
  className = '',
  closeLabel = '关闭',
  children,
}) => {
  const titleId = React.useId();
  useEscapeClose(open, onClose);

  useEffect(() => {
    if (!open || typeof document === 'undefined') return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, [open]);

  if (!open) return null;

  return (
    <div
      data-testid="mobile-bottom-sheet-backdrop"
      className={`fixed inset-0 z-[120] flex justify-center bg-slate-950/55 backdrop-blur-[2px] ${
        fullScreen ? 'items-stretch p-0' : 'items-end p-0 md:items-center md:p-4'
      }`}
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={title ? titleId : undefined}
        className={`flex w-full flex-col overflow-hidden border shadow-2xl ${
          fullScreen
            ? 'h-[100dvh] max-w-none rounded-none border-transparent pt-[env(safe-area-inset-top,0px)]'
            : 'max-h-[90dvh] rounded-t-2xl md:max-w-lg md:rounded-2xl'
        } ${className}`.trim()}
        style={{
          background: 'var(--card-bg, #ffffff)',
          borderColor: fullScreen ? 'transparent' : 'var(--card-border, rgba(15, 23, 42, 0.12))',
          color: 'var(--heading-text, #0f172a)',
          paddingBottom: footer ? undefined : 'env(safe-area-inset-bottom, 0px)',
        }}
      >
        {!fullScreen && (
          <div aria-hidden="true" className="flex shrink-0 justify-center pt-2.5 pb-1 md:hidden">
            <span className="h-1 w-10 rounded-full bg-slate-300 dark:bg-slate-600" />
          </div>
        )}
        <header
          className="flex shrink-0 items-start justify-between gap-2 border-b px-4 py-2.5"
          style={{ borderColor: 'var(--card-border, rgba(15, 23, 42, 0.12))' }}
        >
          <div className="min-w-0 flex-1 py-1">
            {title && (
              <h2
                id={titleId}
                className="break-words text-sm font-semibold leading-snug"
                style={{ color: 'var(--heading-text, #0f172a)' }}
              >
                {title}
              </h2>
            )}
            {subtitle && (
              <p
                className="mt-0.5 break-words text-xs"
                style={{ color: 'var(--muted-text, #64748b)' }}
              >
                {subtitle}
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label={closeLabel}
            className="flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-xl transition-colors hover:bg-black/5 dark:hover:bg-white/10"
            style={{ color: 'var(--muted-text, #64748b)' }}
          >
            <X size={18} />
          </button>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-3">
          {children}
        </div>
        {footer && (
          <footer
            className="shrink-0 border-t px-4 py-3"
            style={{
              borderColor: 'var(--card-border, rgba(15, 23, 42, 0.12))',
              paddingBottom: 'calc(0.75rem + env(safe-area-inset-bottom, 0px))',
            }}
          >
            {footer}
          </footer>
        )}
      </div>
    </div>
  );
};

export default MobileBottomSheet;
