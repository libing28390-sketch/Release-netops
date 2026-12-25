import React, { useId } from 'react';
import { Eye, EyeOff } from 'lucide-react';
import type { FormSelectOption } from './FormField';

export type LocalizedText = string | { zh: string; en: string };

export type SchemaFieldType =
  | 'text'
  | 'number'
  | 'email'
  | 'password'
  | 'textarea'
  | 'select'
  | 'multiselect'
  | 'switch'
  | 'json'
  | 'custom';

export interface CustomFieldRenderContext<T extends Record<string, unknown>> {
  id: string;
  value: unknown;
  values: T;
  error?: string;
  disabled: boolean;
  language: string;
  onChange: (value: unknown) => void;
}

export interface FieldSpec<T extends Record<string, unknown> = Record<string, unknown>> {
  name: keyof T & string;
  label: LocalizedText;
  type: SchemaFieldType;
  placeholder?: LocalizedText;
  helperText?: LocalizedText;
  required?: boolean;
  disabled?: boolean;
  disabledWhen?: (values: T) => boolean;
  visibleWhen?: (values: T) => boolean;
  options?: FormSelectOption[] | ((values: T) => FormSelectOption[]);
  min?: number;
  max?: number;
  step?: number | 'any';
  minLength?: number;
  maxLength?: number;
  pattern?: RegExp;
  patternMessage?: LocalizedText;
  rows?: number;
  colSpan?: 1 | 2;
  validate?: (value: unknown, values: T) => LocalizedText | null | undefined;
  renderCustom?: (ctx: CustomFieldRenderContext<T>) => React.ReactNode;
}

export interface SchemaFormProps<T extends Record<string, unknown>> {
  fields: readonly FieldSpec<T>[];
  values: T;
  onChange: (next: T) => void;
  errors?: Partial<Record<keyof T & string, string>>;
  language?: string;
  disabled?: boolean;
  columns?: 1 | 2;
  className?: string;
}

export function resolveLocalizedText(text: LocalizedText | undefined, language = 'zh'): string {
  if (!text) return '';
  if (typeof text === 'string') return text;
  return language === 'zh' ? text.zh : text.en;
}

export function validateSchemaForm<T extends Record<string, unknown>>(
  fields: readonly FieldSpec<T>[],
  values: T,
  language = 'zh',
): Partial<Record<keyof T & string, string>> {
  const zh = language === 'zh';
  const errors: Partial<Record<keyof T & string, string>> = {};
  for (const field of fields) {
    if (field.visibleWhen && !field.visibleWhen(values)) continue;
    const raw = values[field.name];
    const label = resolveLocalizedText(field.label, language);
    const isEmpty = raw === undefined || raw === null || (typeof raw === 'string' && raw.trim() === '') || (Array.isArray(raw) && raw.length === 0);
    if (field.required && isEmpty && field.type !== 'switch') {
      errors[field.name] = zh ? `请填写${label}` : `${label} is required`;
      continue;
    }
    if (!isEmpty) {
      if (field.type === 'number') {
        const num = typeof raw === 'number' ? raw : Number(raw);
        if (!Number.isFinite(num)) {
          errors[field.name] = zh ? `${label}必须是有效数字` : `${label} must be a valid number`;
          continue;
        }
        if (field.min !== undefined && num < field.min) {
          errors[field.name] = zh ? `${label}不能小于 ${field.min}` : `${label} must be at least ${field.min}`;
          continue;
        }
        if (field.max !== undefined && num > field.max) {
          errors[field.name] = zh ? `${label}不能大于 ${field.max}` : `${label} must be at most ${field.max}`;
          continue;
        }
      }
      if (typeof raw === 'string') {
        if (field.minLength !== undefined && raw.length < field.minLength) {
          errors[field.name] = zh
            ? `${label}至少需要 ${field.minLength} 个字符`
            : `${label} must be at least ${field.minLength} characters`;
          continue;
        }
        if (field.maxLength !== undefined && raw.length > field.maxLength) {
          errors[field.name] = zh
            ? `${label}不能超过 ${field.maxLength} 个字符`
            : `${label} must be at most ${field.maxLength} characters`;
          continue;
        }
        if (field.pattern && !field.pattern.test(raw)) {
          errors[field.name] = resolveLocalizedText(field.patternMessage, language)
            || (zh ? `${label}格式不正确` : `${label} format is invalid`);
          continue;
        }
        if (field.type === 'json') {
          try {
            JSON.parse(raw);
          } catch {
            errors[field.name] = zh ? `${label}必须是合法 JSON` : `${label} must be valid JSON`;
            continue;
          }
        }
      }
    }
    if (field.validate) {
      const custom = field.validate(raw, values);
      if (custom) {
        errors[field.name] = resolveLocalizedText(custom, language);
      }
    }
  }
  return errors;
}

const inputBaseClass = 'mt-1 min-h-[var(--ui-control-height,36px)] w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-[var(--ui-text-body,13px)] text-[var(--ui-fg)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)] disabled:cursor-not-allowed disabled:opacity-65';

const PasswordInput: React.FC<{
  id: string;
  value: string;
  placeholder?: string;
  disabled?: boolean;
  hasError?: boolean;
  describedBy?: string;
  language: string;
  onChange: (value: string) => void;
}> = ({ id, value, placeholder, disabled, hasError, describedBy, language, onChange }) => {
  const [visible, setVisible] = React.useState(false);
  return (
    <div className="relative mt-1">
      <input
        id={id}
        type={visible ? 'text' : 'password'}
        value={value}
        placeholder={placeholder}
        disabled={disabled}
        aria-invalid={hasError || undefined}
        aria-describedby={describedBy}
        onChange={(e) => onChange(e.target.value)}
        className={`${inputBaseClass} mt-0 pr-9 ${hasError ? 'border-red-500 focus-visible:ring-red-500' : ''}`}
      />
      <button
        type="button"
        tabIndex={-1}
        disabled={disabled}
        onClick={() => setVisible((v) => !v)}
        aria-label={visible ? (language === 'zh' ? '隐藏密码' : 'Hide password') : (language === 'zh' ? '显示密码' : 'Show password')}
        className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--ui-fg-muted)] hover:text-[var(--ui-fg)]"
      >
        {visible ? <EyeOff size={15} /> : <Eye size={15} />}
      </button>
    </div>
  );
};

/**
 * Declarative schema-driven form renderer supporting text, number, select, multiselect,
 * textarea, switch, password, json, and custom fields with conditional visibility & validation.
 */
export function SchemaForm<T extends Record<string, unknown>>({
  fields,
  values,
  onChange,
  errors = {},
  language = 'zh',
  disabled = false,
  columns = 2,
  className = '',
}: SchemaFormProps<T>) {
  const formId = useId();
  const zh = language === 'zh';
  const setFieldValue = (name: keyof T & string, value: unknown) => { onChange({ ...values, [name]: value }); };
  return (
    <div className={`grid grid-cols-1 gap-4 ${columns === 2 ? 'md:grid-cols-2' : ''} ${className}`.trim()}>
      {fields.map((field) => {
        if (field.visibleWhen && !field.visibleWhen(values)) return null;
        const fieldId = `${formId}-${field.name}`;
        const helperId = `${fieldId}-help`;
        const errorId = `${fieldId}-err`;
        const label = resolveLocalizedText(field.label, language);
        const placeholder = resolveLocalizedText(field.placeholder, language);
        const helperText = resolveLocalizedText(field.helperText, language);
        const fieldError = errors[field.name];
        const isDisabled = disabled || Boolean(field.disabled) || Boolean(field.disabledWhen?.(values));
        const rawValue = values[field.name];
        const describedBy = [fieldError ? errorId : null, helperText ? helperId : null].filter(Boolean).join(' ') || undefined;
        const spanClass = field.colSpan === 2 || field.type === 'textarea' || field.type === 'json' ? (columns === 2 ? 'md:col-span-2' : '') : '';
        const errBorder = fieldError ? 'border-red-500 focus-visible:ring-red-500' : '';
        if (field.type === 'switch') {
          const checked = Boolean(rawValue);
          return (
            <div key={field.name} className={`flex items-start justify-between gap-3 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface-muted)]/40 px-3 py-2.5 ${spanClass}`}>
              <div className="min-w-0">
                <label htmlFor={fieldId} className="block text-[var(--ui-text-label,12px)] font-medium text-[var(--ui-fg)]"> {label} </label>
                {helperText && (
                  <p id={helperId} className="mt-0.5 text-[var(--ui-text-caption,11px)] text-[var(--ui-fg-muted)]"> {helperText} </p>
                )}
              </div>
              <input
                id={fieldId}
                type="checkbox"
                role="switch"
                checked={checked}
                disabled={isDisabled}
                aria-describedby={describedBy}
                onChange={(e) => setFieldValue(field.name, e.target.checked)}
                className="mt-0.5 h-4 w-4 shrink-0 cursor-pointer accent-[var(--ui-accent)]"
              />
            </div>
          );
        }
        const resolvedOptions = typeof field.options === 'function' ? field.options(values) : (field.options ?? []);
        return (
          <div key={field.name} className={`text-[var(--ui-text-label,12px)] font-medium text-[var(--ui-fg-muted)] ${spanClass}`}>
            <label htmlFor={fieldId} className="inline-flex items-center gap-1">
              <span>{label}</span>
              {field.required && <span className="text-red-500" aria-hidden="true">*</span>}
            </label>
            {field.type === 'custom' && field.renderCustom ? (
              <div className="mt-1">
                {field.renderCustom({ id: fieldId, value: rawValue, values, error: fieldError, disabled: isDisabled, language, onChange: (v) => setFieldValue(field.name, v), })}
              </div>
            ) : field.type === 'select' ? (
              <select
                id={fieldId}
                value={rawValue == null ? '' : String(rawValue)}
                disabled={isDisabled}
                aria-invalid={Boolean(fieldError) || undefined}
                aria-describedby={describedBy}
                onChange={(e) => setFieldValue(field.name, e.target.value)}
                className={`${inputBaseClass} ${errBorder}`}
              >
                <option value="">{placeholder || (zh ? '请选择' : 'Select')}</option>
                {resolvedOptions.map((opt) => ( <option key={opt.value} value={opt.value}>{opt.label}</option> ))}
              </select>
            ) : field.type === 'multiselect' ? (
              <div
                id={fieldId}
                role="group"
                aria-label={label}
                className={`mt-1 flex max-h-36 flex-wrap gap-1.5 overflow-y-auto rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] p-2 ${errBorder}`}
              >
                {resolvedOptions.map((opt) => {
                  const selectedArr = Array.isArray(rawValue) ? rawValue.map(String) : [];
                  const active = selectedArr.includes(opt.value);
                  return (
                    <button
                      key={opt.value}
                      type="button"
                      disabled={isDisabled}
                      aria-pressed={active}
                      onClick={() => {
                        const next = active ? selectedArr.filter((v) => v !== opt.value) : [...selectedArr, opt.value];
                        setFieldValue(field.name, next);
                      }}
                      className={`rounded-md border px-2.5 py-1 text-xs font-medium transition-colors ${
                        active
                          ? 'border-[var(--ui-accent)] bg-[var(--ui-accent)] text-white'
                          : 'border-[var(--ui-border)] bg-[var(--ui-surface-muted)] text-[var(--ui-fg)] hover:border-[var(--ui-accent)]'
                      }`}
                    >
                      {opt.label}
                    </button>
                  );
                })}
                {resolvedOptions.length === 0 && (
                  <span className="text-xs text-[var(--ui-fg-muted)]">{zh ? '暂无可选项' : 'No options'}</span>
                )}
              </div>
            ) : field.type === 'textarea' || field.type === 'json' ? (
              <textarea
                id={fieldId}
                rows={field.rows ?? (field.type === 'json' ? 5 : 3)}
                value={rawValue == null ? '' : (typeof rawValue === 'string' ? rawValue : JSON.stringify(rawValue, null, 2))}
                placeholder={placeholder}
                disabled={isDisabled}
                aria-invalid={Boolean(fieldError) || undefined}
                aria-describedby={describedBy}
                onChange={(e) => setFieldValue(field.name, e.target.value)}
                className={`${inputBaseClass} ${field.type === 'json' ? 'font-mono text-xs' : ''} ${errBorder}`}
              />
            ) : field.type === 'password' ? (
              <PasswordInput
                id={fieldId}
                value={rawValue == null ? '' : String(rawValue)}
                placeholder={placeholder}
                disabled={isDisabled}
                hasError={Boolean(fieldError)}
                describedBy={describedBy}
                language={language}
                onChange={(v) => setFieldValue(field.name, v)}
              />
            ) : (
              <input
                id={fieldId}
                type={field.type}
                min={field.min}
                max={field.max}
                step={field.step}
                value={rawValue == null ? '' : String(rawValue)}
                placeholder={placeholder}
                disabled={isDisabled}
                aria-invalid={Boolean(fieldError) || undefined}
                aria-describedby={describedBy}
                onChange={(e) => {
                  const val = e.target.value;
                  if (field.type === 'number') {
                    setFieldValue(field.name, val === '' ? '' : Number(val));
                  } else {
                    setFieldValue(field.name, val);
                  }
                }}
                className={`${inputBaseClass} ${errBorder}`}
              />
            )}
            {fieldError && (
              <p id={errorId} role="alert" className="mt-1 text-[var(--ui-text-caption,11px)] font-normal text-red-600"> {fieldError} </p>
            )}
            {helperText && (
              <p id={helperId} className="mt-1 text-[var(--ui-text-caption,11px)] font-normal text-[var(--ui-fg-muted)]"> {helperText} </p>
            )}
          </div>
        );
      })}
    </div>
  );
}

export default SchemaForm;

