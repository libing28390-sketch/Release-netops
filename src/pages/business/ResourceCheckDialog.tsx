/** New resource check form (sales). */
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { ArrowRight, Building2, Calendar, CheckCircle2, ChevronDown, Gauge, LoaderCircle, MapPin, Send, SlidersHorizontal } from 'lucide-react';
import { ApiError } from '../../api/http';
import { ActionButton } from '../../components/ui/ActionIconButton';
import { SelectField, TextField } from '../../components/ui/FormField';
import { TicketDialog } from '../../components/tickets/TicketUI';
import { businessApi, errorCode, newIdempotencyKey, type Customer } from './api';
import { BUSINESS_DIALOG_CLASS, InlineError } from './components';
import { BUSINESS_TYPES, businessTypeLabel } from './labels';

const MBPS = 1_000_000;
const BW_PRESETS = [
  { label: '50M', value: '50' },
  { label: '100M', value: '100' },
  { label: '500M', value: '500' },
  { label: '1G', value: '1000' },
  { label: '10G', value: '10000' },
] as const;
const ACCESS_PRESETS_ZH = ['光纤', 'MSTP', 'OTN', 'SD-WAN'] as const;
const ACCESS_PRESETS_EN = ['Fiber', 'MSTP', 'OTN', 'SD-WAN'] as const;
const SLA_PRESETS = ['99.9%', '99.95%', '99.99%'] as const;

function addDaysIso(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() + days);
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

export interface CheckFormState {
  business_type: string;
  customer_name: string;
  a_name: string;
  a_address: string;
  z_name: string;
  z_address: string;
  down: string;
  up: string;
  date: string;
  access_type: string;
  sla: string;
  requirements: string;
}

export const EMPTY_CHECK_FORM: CheckFormState = {
  business_type: 'mpls_l3vpn', customer_name: '', a_name: '', a_address: '', z_name: '', z_address: '',
  down: '100', up: '100', date: '', access_type: '', sla: '', requirements: '',
};

/** Field-level validation; returns messages keyed by field. */
export function validateCheckForm(form: CheckFormState, zh: boolean): Record<string, string> {
  const errors: Record<string, string> = {};
  const need = zh ? '必填' : 'Required';
  if (!form.business_type) errors.business_type = need;
  if (!form.customer_name.trim()) errors.customer_name = need;
  if (!form.a_name.trim()) errors.a_name = need;
  if (form.business_type !== 'internet' && !form.z_name.trim()) errors.z_name = need;
  if (!form.date.trim()) errors.date = need;
  else if (!/^\d{4}-\d{2}-\d{2}$/.test(form.date)) {
    errors.date = zh ? '请按 YYYY-MM-DD 格式填写日期' : 'Use YYYY-MM-DD';
  } else {
    // Match the API's date.fromisoformat: no year zero or silently rolled-over days.
    const date = new Date(form.date + 'T00:00:00Z');
    if (form.date.startsWith('0000-') || !Number.isFinite(date.getTime()) || date.toISOString().slice(0, 10) !== form.date) {
      errors.date = zh ? '请输入有效的日历日期' : 'Enter a valid calendar date';
    }
  }
  for (const key of ['down', 'up'] as const) {
    const bps = Math.round(Number(form[key]) * MBPS);
    if (!form[key].trim()) errors[key] = need;
    else if (!Number.isFinite(bps) || bps <= 0 || bps > 400_000 * MBPS) {
      errors[key] = zh ? '带宽须在 1 bps 至 400,000 Mbps 之间' : 'Use 1 bps to 400,000 Mbps';
    }
  }
  return errors;
}

const chipClass = (active: boolean) => `rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors sm:py-0.5 ${active
  ? 'border-[var(--ui-accent)] bg-[var(--ui-accent-subtle)] text-[var(--ui-accent)]'
  : 'border-[var(--ui-border)] bg-[var(--ui-surface)] text-[var(--ui-fg-muted)] hover:border-[var(--ui-accent)]/50 hover:text-[var(--ui-fg)]'}`;

export const ResourceCheckDialog: React.FC<{ language: string; onClose: () => void; onCreated: (id: string, number: string) => void }> = ({ language, onClose, onCreated }) => {
  const zh = language === 'zh';
  const [form, setForm] = useState<CheckFormState>(EMPTY_CHECK_FORM);
  const [attempts, setAttempts] = useState(0);
  const fields = useRef<HTMLDivElement>(null);
  const nativeDateRef = useRef<HTMLInputElement>(null);
  const errors = useMemo(() => attempts ? validateCheckForm(form, zh) : {}, [attempts, form, zh]);
  const invalidCount = Object.keys(errors).length;
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const submittingRef = useRef(false);
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [customerTotal, setCustomerTotal] = useState<number | null>(null);
  const [customerLookupFailed, setCustomerLookupFailed] = useState(false);
  const [showOptional, setShowOptional] = useState(false);
  const [idempotencyKey, setIdempotencyKey] = useState(newIdempotencyKey);
  const attemptedSubmitRef = useRef(false);
  const optionalFilledCount = [form.access_type, form.sla, form.requirements].filter((v) => v.trim()).length;
  const singleSite = form.business_type === 'internet';
  useEffect(() => {
    const controller = new AbortController();
    businessApi.customers({ page_size: 100 }, controller.signal)
      .then((body) => {
        if (controller.signal.aborted) return;
        setCustomers(body.items);
        setCustomerTotal(typeof body.total === 'number' ? body.total : body.items.length);
      })
      .catch((exc) => {
        if (controller.signal.aborted || (exc as { name?: string })?.name === 'AbortError') return;
        setCustomerLookupFailed(true);
      });
    return () => controller.abort();
  }, []);
  const customerId = useMemo( () => customers.find((c) => c.name === form.customer_name.trim())?.id ?? null, [customers, form.customer_name], );
  const set = (key: keyof CheckFormState) => (value: string) => {
    if (attemptedSubmitRef.current) {
      attemptedSubmitRef.current = false;
      setIdempotencyKey(newIdempotencyKey());
    }
    setForm((current) => ({ ...current, [key]: value }));
  };
  // The shared controls associate helper text but don't expose input refs.
  useLayoutEffect(() => {
    const invalid = fields.current?.querySelectorAll<HTMLElement>('.check-field-invalid');
    invalid?.forEach(control => control.setAttribute('aria-invalid', 'true'));
    return () => invalid?.forEach(control => control.removeAttribute('aria-invalid'));
  }, [errors]);
  useLayoutEffect(() => { if (attempts) fields.current?.querySelector<HTMLElement>('.check-field-invalid')?.focus(); }, [attempts]);
  const openCalendar = () => {
    const el = nativeDateRef.current;
    if (!el) return;
    try {
      if (typeof el.showPicker === 'function') el.showPicker();
      else el.click();
    } catch {
      el.click();
    }
  };
  const submit = async () => {
    if (submittingRef.current || busy) return;
    const found = validateCheckForm(form, zh);
    if (Object.keys(found).length) {
      setError('');
      setAttempts(count => count + 1);
      return;
    }
    attemptedSubmitRef.current = true;
    submittingRef.current = true;
    setBusy(true);
    setError('');
    try {
      const created = await businessApi.createCheck({
        business_type: form.business_type,
        customer_id: customerId,
        customer_name: form.customer_name.trim(),
        endpoint_a: { name: form.a_name.trim(), address: form.a_address.trim() },
        endpoint_z: singleSite ? null : { name: form.z_name.trim(), address: form.z_address.trim() },
        bandwidth_down_bps: Math.round(Number(form.down) * MBPS),
        bandwidth_up_bps: Math.round(Number(form.up) * MBPS),
        expected_activation_date: form.date,
        access_type: form.access_type.trim(),
        sla_requirement: form.sla.trim(),
        requirements: form.requirements.trim(),
      }, idempotencyKey);
      onCreated(created.id, created.request_number);
    } catch (exc) {
      const code = errorCode(exc);
      setError(code === 'BUSINESS_OPS_DISABLED'
        ? (zh ? '销售入口尚未开放，请联系管理员。' : 'Business operations are not enabled.')
        : code === 'TEMPLATE_NOT_FOUND' || (exc instanceof ApiError && exc.status === 404)
          ? (zh ? '管理员还没有发布“资源核查”流程，暂时不能提交。' : 'The resource check workflow is not published yet.')
          : exc instanceof ApiError ? exc.message : String(exc));
    } finally {
      submittingRef.current = false;
      setBusy(false);
    }
  };
  const validation = (key: keyof CheckFormState, hint?: React.ReactNode) => errors[key] ? {
    controlClassName: 'check-field-invalid border-danger!',
    helperText: <span className="text-danger">{errors[key]}</span>,
  } : { helperText: hint };
  const datePresets = [
    { label: zh ? '+7 天' : '+7d', value: addDaysIso(7) },
    { label: zh ? '+14 天' : '+14d', value: addDaysIso(14) },
    { label: zh ? '+30 天' : '+30d', value: addDaysIso(30) },
  ];
  const accessPresets = zh ? ACCESS_PRESETS_ZH : ACCESS_PRESETS_EN;

  return (
    <TicketDialog
      title={zh ? '发起专线勘察评估' : 'New resource check'}
      description={zh ? '填好客户、端点、带宽和期望开通日期即可提交；技术团队评估通过后可直接转入开通交付。' : 'Specify customer, endpoints, bandwidth and target date. Start activation once approved.'}
      onClose={onClose}
      closeDisabled={busy}
      language={language}
      widthClassName="max-w-3xl"
      className={BUSINESS_DIALOG_CLASS}
      bodyClassName="space-y-4"
      actions={(
        <>
          <ActionButton onClick={onClose} disabled={busy}>{zh ? '取消' : 'Cancel'}</ActionButton>
          <ActionButton variant="primary" icon={busy ? LoaderCircle : Send} iconClassName={busy ? 'animate-spin' : undefined} disabled={busy} onClick={() => void submit()}>
            {zh ? '提交核查' : 'Submit'}
          </ActionButton>
        </>
      )}
    >
      {invalidCount > 0 && <InlineError message={zh ? `请检查下方 ${invalidCount} 个标记项。` : `Review the highlighted fields (${invalidCount}).`} />}
      <div ref={fields} className="space-y-4">
        <section className="rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface-muted)]/25 p-4">
          <div className="mb-3 flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="flex h-6 w-6 items-center justify-center rounded-lg bg-[var(--ui-accent-subtle)] text-[var(--ui-accent)]">
                <Building2 size={14} aria-hidden="true" />
              </span>
              <h3 className="text-xs font-semibold tracking-wide text-[var(--ui-fg)]">{zh ? '1. 客户与交付时间' : '1. Customer & target date'}</h3>
            </div>
            <span className="text-[11px] text-[var(--ui-fg-muted)]">{zh ? '带 * 为必填项' : '* Required'}</span>
          </div>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <SelectField label={zh ? '业务类型 *' : 'Service type (required)'} {...validation('business_type')} value={form.business_type} onChange={set('business_type')} language={zh ? 'zh' : 'en'}
              options={Object.keys(BUSINESS_TYPES).map((key) => ({ value: key, label: businessTypeLabel(key, zh) }))} disabled={busy} />
            <div>
              <TextField label={zh ? '客户名称 *' : 'Customer (required)'} value={form.customer_name} onChange={set('customer_name')} disabled={busy}
                placeholder={zh ? '输入或点击下方已有客户' : 'Enter or pick a customer below'}
                suggestions={customers.map((c) => c.name)}
                {...validation('customer_name', customerId ? (
                  <span className="inline-flex items-center gap-1 text-[var(--ui-success)]"><CheckCircle2 size={12} aria-hidden="true" />{zh ? '已关联客户档案' : 'Linked to customer record'}</span>
                ) : customerLookupFailed ? (zh ? '客户档案加载失败，可手动填写名称。' : 'Customer lookup unavailable. Enter a name manually.') : undefined)} />
              {customers.length > 0 && (
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {customers.slice(0, 6).map((c) => (
                    <button key={c.id} type="button" disabled={busy} onClick={() => set('customer_name')(c.name)} className={chipClass(form.customer_name.trim() === c.name)}>
                      {c.name}
                    </button>
                  ))}
                </div>
              )}
              {customerTotal !== null && customerTotal > customers.length && (
                <p className="mt-1 text-[11px] text-[var(--ui-fg-muted)]">
                  {zh
                    ? `仅预加载前 ${customers.length} 位客户（共 ${customerTotal} 位），其他客户可直接输入名称。`
                    : `Loaded first ${customers.length} of ${customerTotal} customers; enter any other name directly.`}
                </p>
              )}
            </div>
            <div className="sm:col-span-2">
              <div className="relative flex items-start gap-1.5">
                <div className="min-w-0 flex-1">
                  <TextField label={zh ? '期望开通日期 *' : 'Expected date (required)'} value={form.date} onChange={set('date')} disabled={busy}
                    placeholder="YYYY-MM-DD" {...validation('date')} />
                </div>
                <div className="relative pt-[22px]">
                  <input
                    ref={nativeDateRef}
                    type="date"
                    tabIndex={-1}
                    aria-hidden="true"
                    value={/^\d{4}-\d{2}-\d{2}$/.test(form.date) ? form.date : ''}
                    onChange={(e) => { if (e.target.value) set('date')(e.target.value); }}
                    className="pointer-events-none absolute inset-0 h-9 w-9 opacity-0"
                  />
                  <button
                    type="button"
                    disabled={busy}
                    title={zh ? '打开日历选择日期' : 'Open calendar'}
                    aria-label={zh ? '选择日期' : 'Pick date'}
                    onClick={openCalendar}
                    className="flex h-[44px] w-[44px] items-center justify-center rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] text-[var(--ui-fg-muted)] transition-colors hover:border-[var(--ui-accent)] hover:text-[var(--ui-accent)] sm:h-[38px] sm:w-[38px]"
                  >
                    <Calendar size={15} aria-hidden="true" />
                  </button>
                </div>
              </div>
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                {datePresets.map((p) => (
                  <button key={p.label} type="button" disabled={busy} onClick={() => set('date')(p.value)} className={chipClass(form.date === p.value)}>
                    {p.label}
                  </button>
                ))}
              </div>
            </div>
          </div>
        </section>

        <section className="rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface-muted)]/25 p-4">
          <div className="mb-3 flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="flex h-6 w-6 items-center justify-center rounded-lg bg-sky-500/10 text-sky-600">
                <MapPin size={14} aria-hidden="true" />
              </span>
              <h3 className="text-xs font-semibold tracking-wide text-[var(--ui-fg)]">{zh ? '2. 专线端点位置' : '2. Circuit endpoints'}</h3>
            </div>
            <span className="rounded-full bg-[var(--ui-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--ui-fg-muted)] border border-[var(--ui-border)]">
              {singleSite ? (zh ? '单端互联网接入' : 'Single-site internet') : (zh ? '点到点 A 端 ↔ Z 端' : 'Point-to-point A ↔ Z')}
            </span>
          </div>
          <div className={`grid grid-cols-1 gap-3 ${singleSite ? '' : 'md:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] md:items-center'}`}>
            <div className="space-y-3 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] p-3">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-sky-600">{singleSite ? (zh ? '接入站点' : 'Access site') : (zh ? 'A 端（起端）' : 'A End')}</p>
              <TextField label={zh ? 'A 端名称 *' : 'A end (required)'} value={form.a_name} onChange={set('a_name')} disabled={busy} placeholder={zh ? '例如：北京总部机房' : 'e.g. HQ DC'} {...validation('a_name')} />
              <TextField label={zh ? 'A 端地址（选填）' : 'A end address (optional)'} value={form.a_address} onChange={set('a_address')} disabled={busy} placeholder={zh ? '详细机房/楼宇地址，可留空' : 'Optional street address'} />
            </div>
            {!singleSite && (
              <div className="hidden h-8 w-8 items-center justify-center rounded-full border border-[var(--ui-border)] bg-[var(--ui-surface)] text-[var(--ui-fg-muted)] md:flex" aria-hidden="true">
                <ArrowRight size={14} />
              </div>
            )}
            {!singleSite && (
              <div className="space-y-3 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] p-3">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-indigo-600">{zh ? 'Z 端（止端）' : 'Z End'}</p>
                <TextField label={zh ? 'Z 端名称 *' : 'Z end (required)'} value={form.z_name} onChange={set('z_name')} disabled={busy} placeholder={zh ? '例如：上海浦东分部' : 'e.g. Branch DC'} {...validation('z_name')} />
                <TextField label={zh ? 'Z 端地址（选填）' : 'Z end address (optional)'} value={form.z_address} onChange={set('z_address')} disabled={busy} placeholder={zh ? '详细机房/楼宇地址，可留空' : 'Optional street address'} />
              </div>
            )}
          </div>
        </section>

        <section className="rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface-muted)]/25 p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="flex h-6 w-6 items-center justify-center rounded-lg bg-emerald-500/10 text-emerald-600">
                <Gauge size={14} aria-hidden="true" />
              </span>
              <h3 className="text-xs font-semibold tracking-wide text-[var(--ui-fg)]">{zh ? '3. 带宽规格' : '3. Bandwidth'}</h3>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] text-[var(--ui-fg-muted)]">{zh ? '常用对称带宽：' : 'Presets:'}</span>
              {BW_PRESETS.map((p) => (
                <button key={p.label} type="button" disabled={busy}
                  onClick={() => setForm((cur) => ({ ...cur, down: p.value, up: p.value }))}
                  className={chipClass(form.down === p.value && form.up === p.value)}>
                  {p.label}
                </button>
              ))}
            </div>
          </div>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <TextField label={zh ? '下行带宽 Mbps *' : 'Down Mbps (required)'} type="number" min={0} max={400000} step="any" value={form.down} onChange={set('down')} disabled={busy} {...validation('down')} />
            <TextField label={zh ? '上行带宽 Mbps *' : 'Up Mbps (required)'} type="number" min={0} max={400000} step="any" value={form.up} onChange={set('up')} disabled={busy} {...validation('up')} />
          </div>
        </section>

        <section className="rounded-xl border border-dashed border-[var(--ui-border)] bg-[var(--ui-surface)]">
          <button
            type="button"
            onClick={() => setShowOptional((v) => !v)}
            className="flex w-full items-center justify-between gap-2 px-4 py-3 text-left text-xs font-medium text-[var(--ui-fg-muted)] hover:text-[var(--ui-fg)]"
          >
            <span className="inline-flex items-center gap-2">
              <SlidersHorizontal size={14} aria-hidden="true" />
              <span>{zh ? '补充技术要求（选填：接入方式 / SLA / 备注）' : 'Optional technical details (Access / SLA / Notes)'}</span>
              {optionalFilledCount > 0 && (
                <span className="rounded-full bg-[var(--ui-accent-subtle)] px-2 py-0.5 text-[11px] font-semibold text-[var(--ui-accent)]">
                  {zh ? `已填 ${optionalFilledCount} 项` : `${optionalFilledCount} filled`}
                </span>
              )}
            </span>
            <ChevronDown size={14} className={`transition-transform ${showOptional ? 'rotate-180' : ''}`} aria-hidden="true" />
          </button>
          {showOptional && (
            <div className="grid grid-cols-1 gap-4 border-t border-[var(--ui-border)] p-4 sm:grid-cols-2">
              <div>
                <TextField label={zh ? '接入方式（选填）' : 'Access type (optional)'} value={form.access_type} onChange={set('access_type')} disabled={busy} placeholder={zh ? '例如：光纤 / MSTP' : 'e.g. Fiber'} />
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {accessPresets.map((preset) => (
                    <button key={preset} type="button" disabled={busy} onClick={() => set('access_type')(preset)} className={chipClass(form.access_type === preset)}>
                      {preset}
                    </button>
                  ))}
                </div>
              </div>
              <div>
                <TextField label={zh ? 'SLA 要求（选填）' : 'SLA (optional)'} value={form.sla} onChange={set('sla')} disabled={busy} placeholder={zh ? '例如：99.99%，时延 < 30ms' : 'e.g. 99.99%'} />
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {SLA_PRESETS.map((sla) => (
                    <button key={sla} type="button" disabled={busy} onClick={() => set('sla')(sla)} className={chipClass(form.sla === sla)}>
                      SLA {sla}
                    </button>
                  ))}
                </div>
              </div>
              <TextField className="sm:col-span-2" label={zh ? '其他需求（选填）' : 'Requirements (optional)'} value={form.requirements} onChange={set('requirements')} multiline rows={3} disabled={busy}
                placeholder={zh ? '如：双路由保护、BGP 对接、静态公网 IP 段需求等' : 'Dual-path protection, BGP peering, static IP block, etc.'} />
            </div>
          )}
        </section>
      </div>
      {error && <InlineError message={error} />}
    </TicketDialog>
  );
};

export default ResourceCheckDialog;

