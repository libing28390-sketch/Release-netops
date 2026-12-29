import React from 'react';

export interface MobileCardListProps {
  children: React.ReactNode;
  className?: string;
}

/** Lightweight vertical card container for mobile list views (auto light/dark via CSS vars). */
export const MobileCardList: React.FC<MobileCardListProps> = ({ children, className = '' }) => (
  <div className={`flex flex-col gap-2.5 ${className}`.trim()}>{children}</div>
);

export interface MobileCardProps {
  title?: React.ReactNode;
  subtitle?: React.ReactNode;
  badge?: React.ReactNode;
  actions?: React.ReactNode;
  onClick?: () => void;
  className?: string;
  children?: React.ReactNode;
}

export const MobileCard: React.FC<MobileCardProps> = ({
  title,
  subtitle,
  badge,
  actions,
  onClick,
  className = '',
  children,
}) => {
  const interactiveProps = onClick
    ? {
        role: 'button' as const,
        tabIndex: 0,
        onClick,
        onKeyDown: (event: React.KeyboardEvent<HTMLElement>) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            onClick();
          }
        },
      }
    : {};

  return (
    <article
      {...interactiveProps}
      className={`rounded-xl border p-3.5 transition-colors ${
        onClick ? 'cursor-pointer active:opacity-90' : ''
      } ${className}`.trim()}
      style={{
        background: 'var(--card-bg, #ffffff)',
        borderColor: 'var(--card-border, rgba(15, 23, 42, 0.12))',
        color: 'var(--heading-text, #0f172a)',
      }}
    >
      {(title || subtitle || badge) && (
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0 flex-1">
            {title && (
              <div
                className="break-words text-sm font-semibold leading-snug"
                style={{ color: 'var(--heading-text, #0f172a)' }}
              >
                {title}
              </div>
            )}
            {subtitle && (
              <div
                className="mt-0.5 break-words text-xs"
                style={{ color: 'var(--muted-text, #64748b)' }}
              >
                {subtitle}
              </div>
            )}
          </div>
          {badge && <div className="shrink-0">{badge}</div>}
        </div>
      )}
      {children && (
        <div className={`${title || subtitle || badge ? 'mt-2.5' : ''} space-y-1.5`}>{children}</div>
      )}
      {actions && (
        <div
          className="mt-3 flex flex-wrap items-center justify-end gap-2 border-t pt-2.5"
          style={{ borderColor: 'var(--card-border, rgba(15, 23, 42, 0.08))' }}
          onClick={(event) => event.stopPropagation()}
        >
          {actions}
        </div>
      )}
    </article>
  );
};

export interface MobileCardFieldProps {
  label: React.ReactNode;
  value: React.ReactNode;
  className?: string;
}

export const MobileCardField: React.FC<MobileCardFieldProps> = ({ label, value, className = '' }) => (
  <div className={`flex items-baseline justify-between gap-3 text-xs ${className}`.trim()}>
    <span className="shrink-0" style={{ color: 'var(--muted-text, #64748b)' }}>
      {label}
    </span>
    <span
      className="min-w-0 break-words text-right font-medium"
      style={{ color: 'var(--heading-text, #0f172a)' }}
    >
      {value}
    </span>
  </div>
);
