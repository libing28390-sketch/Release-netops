import React, { useCallback, useEffect, useState } from 'react';
import { authHeaders } from '../../api/http';

/* ── API helpers ─────────────────────────────────────────────────────────── */

export class BusinessApiError extends Error {
  status: number;
  code?: string;
  constructor(status: number, message: string, code?: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function call<T>(url: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(url, { ...init, headers: { ...authHeaders(Boolean(init.body)), ...(init.headers || {}) } });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = (body as { detail?: unknown }).detail;
    const info = typeof detail === 'object' && detail ? detail as { code?: string; message?: string } : {};
    throw new BusinessApiError(response.status, info.message || (typeof detail === 'string' ? detail : `HTTP ${response.status}`), info.code);
  }
  return body as T;
}

const newIdempotencyKey = () => (globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`);

/* ── labels ──────────────────────────────────────────────────────────────── */

const STEP_LABELS: Record<string, [string, string]> = {
  network_check: ['网络资源核查', 'Network check'],
  engineering_check: ['工程核查', 'Engineering check'],
  leader_approval: ['领导审核', 'Leader approval'],
  commercial_review: ['商务审核', 'Commercial review'],
  engineering_build: ['工程施工', 'Engineering build'],
  network_config: ['网络配置', 'Network configuration'],
  acceptance: ['测试验收', 'Acceptance'],
  commercial_archive: ['商务归档', 'Commercial archive'],
};
const STATE_LABELS: Record<string, [string, string]> = {
  returned: ['已退回待补充', 'Returned'], completed: ['已完成', 'Completed'], consumed: ['已用于开通', 'Used'],
  rejected: ['未通过', 'Rejected'], terminated: ['已终止', 'Terminated'], cancelled: ['已撤回', 'Withdrawn'],
  blocked: ['阻塞', 'Blocked'],
};
const STEP_STATE: Record<string, [string, string]> = {
  ready: ['待处理', 'Ready'], in_progress: ['处理中', 'In progress'], passed: ['通过', 'Passed'],
  returned: ['退回', 'Returned'], rejected: ['拒绝', 'Rejected'], cancelled: ['已取消', 'Cancelled'],
  invalidated: ['已失效（需重新办理）', 'Invalidated'], queued: ['排队', 'Queued'], skipped: ['跳过', 'Skipped'],
};
const ACTION_LABELS: Record<string, [string, string]> = {
  claim: ['认领', 'Claim'], pass: ['通过', 'Pass'], return: ['退回', 'Return'], reject: ['拒绝', 'Reject'],
  withdraw: ['撤回', 'Withdraw'], resubmit: ['重新提交', 'Resubmit'],
};
const pick = (map: Record<string, [string, string]>, key: string | null | undefined, zh: boolean) =>
  (key && map[key] ? map[key][zh ? 0 : 1] : (key || '—'));

export const workflowStateLabel = (state: string | null | undefined, zh: boolean) =>
  state && STATE_LABELS[state] ? pick(STATE_LABELS, state, zh) : pick(STEP_LABELS, state, zh);

/* ── request detail with step actions ────────────────────────────────────── */

interface StepRow {
  id: string;
  step_key: string;
  attempt: number;
  state: string;
  reason?: string;
  finished_at?: string | null;
}

export interface BusinessRequestDetail {
  id: string;
  request_number: string;
  business_kind: 'resource_check' | 'activation';
  title: string;
  workflow_state: string;
  row_version: number;
  details: Record<string, unknown>;
  steps: StepRow[];
  current_step: string | null;
  allowed_actions: string[];
  required_fields: string[];
}

export const BusinessRequestPanel: React.FC<{
  requestId: string;
  zh: boolean;
  onClose: () => void;
  onChanged?: () => void;
}> = ({ requestId, zh, onClose, onChanged }) => {
  const [detail, setDetail] = useState<BusinessRequestDetail | null>(null);
  const [error, setError] = useState('');
  const [reason, setReason] = useState('');
  const [fields, setFields] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [usable, setUsable] = useState(false);

  const load = useCallback(async (keepMessage = false) => {
    try {
      const body = await call<BusinessRequestDetail>(`/api/business/requests/${encodeURIComponent(requestId)}`);
      setDetail(body);
      if (!keepMessage) setError('');
    } catch (exc) {
      setError(exc instanceof BusinessApiError && exc.status === 404 ? (zh ? '工单不存在或无权查看。' : 'Not found.') : String((exc as Error).message));
    }
  }, [requestId, zh]);

  useEffect(() => { void load(); }, [load]);

  useEffect(() => {
    if (!detail || detail.business_kind !== 'resource_check' || detail.workflow_state !== 'completed') { setUsable(false); return; }
    void call<{ items: { id: string; usable: boolean }[] }>('/api/business/resource-checks?page_size=100')
      .then((body) => setUsable(Boolean(body.items.find((item) => item.id === detail.id)?.usable)))
      .catch(() => setUsable(false));
  }, [detail]);

  const act = async (action: string) => {
    if (!detail) return;
    if ((action === 'return' || action === 'reject' || action === 'withdraw') && !reason.trim()) {
      setError(zh ? '请填写原因。' : 'Reason is required.');
      return;
    }
    setBusy(true);
    try {
      await call(`/api/business/requests/${encodeURIComponent(detail.id)}/actions`, {
        method: 'POST',
        headers: { 'Idempotency-Key': newIdempotencyKey() },
        body: JSON.stringify({ action, expected_version: detail.row_version, reason: reason.trim(), result: fields }),
      });
      setReason('');
      setFields({});
      onChanged?.();
      await load();
    } catch (exc) {
      const e = exc as BusinessApiError;
      setError(e.status === 409 && e.code === 'VERSION_CONFLICT'
        ? (zh ? '工单已被他人更新，已刷新，请重新操作。' : 'Updated by someone else; reloaded.')
        : e.message);
      if (e.status === 409) await load(true);
    } finally {
      setBusy(false);
    }
  };

  const startActivation = async () => {
    if (!detail) return;
    setBusy(true);
    try {
      const revision = detail.steps.filter((s) => s.step_key === detail.steps[0]?.step_key).length || 1;
      const created = await call<{ request_number: string }>(`/api/business/resource-checks/${encodeURIComponent(detail.id)}/activations`, {
        method: 'POST',
        headers: { 'Idempotency-Key': `act-${detail.id}-${revision}` },
        body: JSON.stringify({ approved_revision: revision }),
      });
      setError(zh ? `已发起开通 ${created.request_number}` : `Activation ${created.request_number} started`);
      onChanged?.();
      await load(true);
    } catch (exc) {
      setError((exc as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside role="dialog" aria-label={detail?.request_number || (zh ? '工单详情' : 'Request')}
      className="fixed inset-y-0 right-0 z-50 w-full max-w-lg space-y-3 overflow-y-auto border-l border-[var(--ui-border)] bg-[var(--ui-surface)] p-6 shadow-xl">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="font-mono text-xs text-[var(--ui-fg-muted)]">{detail?.request_number}</p>
          <h2 className="text-lg font-semibold">{detail?.title}</h2>
          {detail && <p className="text-sm">{zh ? '当前：' : 'Now: '}{workflowStateLabel(detail.workflow_state, zh)}</p>}
        </div>
        <button type="button" onClick={onClose} className="text-sm underline">{zh ? '关闭' : 'Close'}</button>
      </div>
      {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
      {detail && (
        <>
          <ol className="space-y-1 text-sm" aria-label={zh ? '进度' : 'Progress'}>
            {detail.steps.map((step) => (
              <li key={step.id} className="flex justify-between gap-2 rounded bg-[var(--ui-surface-muted)] px-2 py-1">
                <span>{pick(STEP_LABELS, step.step_key, zh)}{step.attempt > 1 ? ` #${step.attempt}` : ''}</span>
                <span className="text-xs">{pick(STEP_STATE, step.state, zh)}{step.reason ? ` · ${step.reason}` : ''}</span>
              </li>
            ))}
          </ol>
          {detail.allowed_actions.length > 0 && (
            <div className="space-y-2">
              {detail.allowed_actions.includes('pass') && detail.required_fields.map((field) => (
                <label key={field} className="block text-xs">{field}
                  <input aria-label={field} value={fields[field] || ''} onChange={(e) => setFields({ ...fields, [field]: e.target.value })}
                    className="mt-1 w-full rounded border border-[var(--ui-border)] px-2 py-1 text-sm" />
                </label>
              ))}
              <textarea aria-label={zh ? '意见 / 原因' : 'Comment / reason'} value={reason} maxLength={1000}
                onChange={(e) => setReason(e.target.value)} placeholder={zh ? '意见 / 原因（退回、拒绝、撤回必填）' : 'Comment / reason'}
                className="w-full rounded border border-[var(--ui-border)] px-2 py-1 text-sm" />
              <div className="flex flex-wrap gap-2">
                {detail.allowed_actions.map((action) => (
                  <button key={action} type="button" disabled={busy} onClick={() => void act(action)}
                    className="rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-semibold text-white disabled:opacity-40">
                    {pick(ACTION_LABELS, action, zh)}
                  </button>
                ))}
              </div>
            </div>
          )}
          {usable && (
            <button type="button" disabled={busy} onClick={() => void startActivation()}
              className="rounded border border-[var(--ui-accent)] px-3 py-1.5 text-sm font-semibold text-[var(--ui-accent)]">
              {zh ? '发起开通' : 'Start activation'}
            </button>
          )}
        </>
      )}
    </aside>
  );
};

/* ── resource check form ─────────────────────────────────────────────────── */

const MBPS = 1_000_000;

export const ResourceCheckForm: React.FC<{ zh: boolean; onCreated: () => void; onCancel: () => void }> = ({ zh, onCreated, onCancel }) => {
  const [form, setForm] = useState({
    business_type: 'mpls_l3vpn', customer_name: '', a: '', z: '', down: '100', up: '100', date: '', requirements: '',
  });
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [key] = useState(newIdempotencyKey);
  const singleSite = form.business_type === 'internet';

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    const down = Math.round(Number(form.down) * MBPS);
    const up = Math.round(Number(form.up) * MBPS);
    if (!form.customer_name.trim() || !form.a.trim() || (!singleSite && !form.z.trim()) || !form.date || !(down > 0) || !(up > 0)) {
      setError(zh ? '请完整填写客户、端点、带宽和期望开通日期。' : 'Fill in customer, endpoints, bandwidth and date.');
      return;
    }
    setBusy(true);
    try {
      await call('/api/business/resource-checks', {
        method: 'POST',
        headers: { 'Idempotency-Key': key },
        body: JSON.stringify({
          business_type: form.business_type, customer_name: form.customer_name.trim(),
          endpoint_a: { name: form.a.trim() }, endpoint_z: singleSite ? null : { name: form.z.trim() },
          bandwidth_down_bps: down, bandwidth_up_bps: up, expected_activation_date: form.date,
          requirements: form.requirements.trim(),
        }),
      });
      onCreated();
    } catch (exc) {
      setError((exc as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const input = (label: string, keyName: keyof typeof form, type = 'text') => (
    <label className="block text-sm">{label}
      <input aria-label={label} type={type} value={form[keyName]} onChange={(e) => setForm({ ...form, [keyName]: e.target.value })}
        className="mt-1 w-full rounded border border-[var(--ui-border)] px-2 py-1.5" />
    </label>
  );

  return (
    <form onSubmit={(e) => void submit(e)} className="grid max-w-2xl grid-cols-2 gap-3 rounded-xl border border-[var(--ui-border)] p-4"
      aria-label={zh ? '新建资源核查' : 'New resource check'}>
      <label className="block text-sm">{zh ? '业务类型' : 'Service type'}
        <select aria-label={zh ? '业务类型' : 'Service type'} value={form.business_type}
          onChange={(e) => setForm({ ...form, business_type: e.target.value })} className="mt-1 w-full rounded border px-2 py-1.5">
          <option value="mpls_l3vpn">MPLS L3VPN</option><option value="l2vpn">L2VPN</option>
          <option value="internet">{zh ? '互联网专线' : 'Internet'}</option><option value="cloud_private">{zh ? '云专线' : 'Cloud'}</option>
          <option value="sdwan">SD-WAN</option><option value="other">{zh ? '其他' : 'Other'}</option>
        </select>
      </label>
      {input(zh ? '客户名称' : 'Customer', 'customer_name')}
      {input(zh ? 'A 端' : 'A end', 'a')}
      {!singleSite && input(zh ? 'Z 端' : 'Z end', 'z')}
      {input(zh ? '下行带宽（Mbps）' : 'Down (Mbps)', 'down', 'number')}
      {input(zh ? '上行带宽（Mbps）' : 'Up (Mbps)', 'up', 'number')}
      {input(zh ? '期望开通日期' : 'Expected date', 'date', 'date')}
      {input(zh ? '其他需求' : 'Requirements', 'requirements')}
      {error && <p role="alert" className="col-span-2 text-sm text-red-600">{error}</p>}
      <div className="col-span-2 flex justify-end gap-2">
        <button type="button" onClick={onCancel} className="rounded border px-3 py-1.5 text-sm">{zh ? '取消' : 'Cancel'}</button>
        <button type="submit" disabled={busy} className="rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-semibold text-white disabled:opacity-40">
          {zh ? '提交核查' : 'Submit'}
        </button>
      </div>
    </form>
  );
};

/* ── workbench: my pending steps and my requests ─────────────────────────── */

interface WorkItem {
  id: string;
  request_number: string;
  title: string;
  business_kind: string;
  workflow_state: string;
  step_key?: string;
}

export const BusinessWorkbench: React.FC<{ zh: boolean; allowCreate: boolean }> = ({ zh, allowCreate }) => {
  const [data, setData] = useState<{ pending: WorkItem[]; mine: WorkItem[] } | null>(null);
  const [error, setError] = useState('');
  const [open, setOpen] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const load = useCallback(async () => {
    try {
      setData(await call('/api/business/workbench'));
      setError('');
    } catch (exc) {
      const e = exc as BusinessApiError;
      setError(e.code === 'BUSINESS_OPS_DISABLED' ? (zh ? '业务运营功能尚未开放。' : 'Not enabled yet.') : e.message);
    }
  }, [zh]);

  useEffect(() => { void load(); }, [load]);

  const table = (title: string, rows: WorkItem[], empty: string) => (
    <section className="space-y-2">
      <h2 className="font-semibold">{title}</h2>
      {rows.length === 0 ? <p className="text-sm text-[var(--ui-fg-muted)]">{empty}</p> : (
        <ul className="divide-y divide-[var(--ui-border)] rounded-xl border border-[var(--ui-border)]">
          {rows.map((row) => (
            <li key={`${title}-${row.id}`}>
              <button type="button" onClick={() => setOpen(row.id)} className="flex w-full justify-between gap-3 px-4 py-2 text-left text-sm hover:bg-[var(--ui-surface-muted)]">
                <span><span className="font-mono text-xs">{row.request_number}</span> {row.title}</span>
                <span className="text-xs">{workflowStateLabel(row.step_key || row.workflow_state, zh)}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );

  return (
    <div className="space-y-5">
      {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
      {allowCreate && (creating
        ? <ResourceCheckForm zh={zh} onCancel={() => setCreating(false)} onCreated={() => { setCreating(false); void load(); }} />
        : <button type="button" onClick={() => setCreating(true)} className="rounded bg-[var(--ui-accent)] px-3 py-1.5 text-sm font-semibold text-white">
            {zh ? '新建资源核查' : 'New resource check'}
          </button>)}
      {data && table(zh ? '待我处理' : 'Waiting for me', data.pending, zh ? '没有待处理的步骤。' : 'Nothing to do.')}
      {data && table(zh ? '我发起的' : 'My requests', data.mine, zh ? '还没有发起过核查或开通。' : 'No requests yet.')}
      {open && <BusinessRequestPanel requestId={open} zh={zh} onClose={() => setOpen(null)} onChanged={() => void load()} />}
    </div>
  );
};
