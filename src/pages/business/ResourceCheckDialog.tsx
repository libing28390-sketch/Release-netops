/** New resource check form (sales). */
import React, { useEffect, useMemo, useState } from 'react';
import { LoaderCircle, Send } from 'lucide-react';
import { ApiError } from '../../api/http';
import { ActionButton } from '../../components/ui/ActionIconButton';
import { SelectField, TextField } from '../../components/ui/FormField';
import { FormSection } from '../../components/ui/FormLayout';
import { TicketDialog } from '../../components/tickets/TicketUI';
import { businessApi, errorCode, newIdempotencyKey, type Customer } from './api';
import { InlineError } from './components';
import { BUSINESS_TYPES, businessTypeLabel } from './labels';

const MBPS = 1_000_000;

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
  if (!form.customer_name.trim()) errors.customer_name = need;
  if (!form.a_name.trim()) errors.a_name = need;
  if (form.business_type !== 'internet' && !form.z_name.trim()) errors.z_name = need;
  const down = Number(form.down);
  const up = Number(form.up);
  if (!(down > 0)) errors.down = zh ? '请输入大于 0 的带宽' : 'Must be greater than 0';
  if (!(up > 0)) errors.up = zh ? '请输入大于 0 的带宽' : 'Must be greater than 0';
  if (!/^\d{4}-\d{2}-\d{2}$/.test(form.date)) errors.date = need;
  return errors;
}

export const ResourceCheckDialog: React.FC<{ language: string; onClose: () => void; onCreated: (id: string, number: string) => void }> = ({ language, onClose, onCreated }) => {
  const zh = language === 'zh';
  const [form, setForm] = useState<CheckFormState>(EMPTY_CHECK_FORM);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [idempotencyKey] = useState(newIdempotencyKey);
  const singleSite = form.business_type === 'internet';

  useEffect(() => {
    businessApi.customers({ page_size: 100 }).then((body) => setCustomers(body.items)).catch(() => setCustomers([]));
  }, []);

  const customerId = useMemo(
    () => customers.find((c) => c.name === form.customer_name.trim())?.id ?? null,
    [customers, form.customer_name],
  );
  const set = (key: keyof CheckFormState) => (value: string) => setForm((current) => ({ ...current, [key]: value }));

  const submit = async () => {
    const found = validateCheckForm(form, zh);
    setErrors(found);
    if (Object.keys(found).length) {
      setError(zh ? '请补全标记为必填的内容。' : 'Complete the required fields.');
      return;
    }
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
      setBusy(false);
    }
  };

  const helper = (key: string) => errors[key];

  return (
    <TicketDialog
      title={zh ? '新建资源核查' : 'New resource check'}
      description={zh ? '提交后依次由网络资源组、工程组核查，领导审核通过后可发起开通。' : 'Network and engineering check it, then a leader approves.'}
      onClose={onClose}
      closeDisabled={busy}
      language={language}
      widthClassName="max-w-3xl"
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
      <FormSection title={zh ? '客户与业务' : 'Customer and service'} contentClassName="grid grid-cols-1 gap-4 md:grid-cols-2">
        <SelectField label={zh ? '业务类型' : 'Service type'} value={form.business_type} onChange={set('business_type')} language={zh ? 'zh' : 'en'}
          options={Object.keys(BUSINESS_TYPES).map((key) => ({ value: key, label: businessTypeLabel(key, zh) }))} disabled={busy} />
        <TextField label={zh ? '客户名称（必填）' : 'Customer (required)'} value={form.customer_name} onChange={set('customer_name')} disabled={busy}
          suggestions={customers.map((c) => c.name)}
          helperText={helper('customer_name') || (customerId ? (zh ? '已关联客户档案' : 'Linked to a customer record') : undefined)} />
        <TextField label={zh ? '接入方式' : 'Access type'} value={form.access_type} onChange={set('access_type')} disabled={busy} placeholder={zh ? '例如：光纤 / MSTP' : 'e.g. fiber'} />
        <TextField label={zh ? '期望开通日期（必填）' : 'Expected date (required)'} value={form.date} onChange={set('date')} disabled={busy}
          placeholder="2026-12-28" helperText={helper('date') || (zh ? '格式：年-月-日' : 'YYYY-MM-DD')} />
      </FormSection>
      <FormSection title={zh ? '端点' : 'Endpoints'} contentClassName="grid grid-cols-1 gap-4 md:grid-cols-2">
        <TextField label={zh ? 'A 端名称（必填）' : 'A end (required)'} value={form.a_name} onChange={set('a_name')} disabled={busy} helperText={helper('a_name')} />
        <TextField label={zh ? 'A 端地址' : 'A end address'} value={form.a_address} onChange={set('a_address')} disabled={busy} />
        {!singleSite && <TextField label={zh ? 'Z 端名称（必填）' : 'Z end (required)'} value={form.z_name} onChange={set('z_name')} disabled={busy} helperText={helper('z_name')} />}
        {!singleSite && <TextField label={zh ? 'Z 端地址' : 'Z end address'} value={form.z_address} onChange={set('z_address')} disabled={busy} />}
      </FormSection>
      <FormSection title={zh ? '带宽与要求' : 'Bandwidth and requirements'} contentClassName="grid grid-cols-1 gap-4 md:grid-cols-2">
        <TextField label={zh ? '下行带宽 Mbps（必填）' : 'Down Mbps (required)'} type="number" min={1} value={form.down} onChange={set('down')} disabled={busy} helperText={helper('down')} />
        <TextField label={zh ? '上行带宽 Mbps（必填）' : 'Up Mbps (required)'} type="number" min={1} value={form.up} onChange={set('up')} disabled={busy} helperText={helper('up')} />
        <TextField className="md:col-span-2" label={zh ? 'SLA 要求' : 'SLA'} value={form.sla} onChange={set('sla')} disabled={busy} />
        <TextField className="md:col-span-2" label={zh ? '其他需求' : 'Requirements'} value={form.requirements} onChange={set('requirements')} multiline rows={3} disabled={busy} />
      </FormSection>
      {error && <InlineError message={error} />}
    </TicketDialog>
  );
};

export default ResourceCheckDialog;
