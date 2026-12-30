/** Detail of a resource check (RC) or activation (ACT): facts, progress, opinions, activity and the allowed next actions. */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowUpRight, CheckCircle2, ClipboardCheck, FileText, Link2, ListChecks, LoaderCircle, PackageCheck, RefreshCw, Rocket, Send, Users } from 'lucide-react';
import { ApiError } from '../../api/http';
import { ActionButton } from '../../components/ui/ActionIconButton';
import { DataTable } from '../../components/DataTable';
import { SelectField, TextField } from '../../components/ui/FormField';
import { StatusBadge } from '../../components/ui/StatusBadge';
import { TicketDialog, TicketFacts } from '../../components/tickets/TicketUI';
import { MobileCard, MobileCardField, MobileCardList } from '../../components/ui/MobileCardList';
import { useIsMobile } from '../../hooks/useIsMobile';
import { BUSINESS_PORTAL_PATH, SALES_PROFILE, formatBandwidth, readBusinessSession } from '../../domain/businessProfile';
import { businessApi, classifyFailure, errorCode, type BusinessRequestDetail, type LoadFailure, type RequestStep } from './api';
import { BUSINESS_DIALOG_CLASS, FailureState, InlineError, LoadingState, Notice, Section, StaleNotice, Timeline } from './components';
import {
  RESOURCE_TYPES, actionLabel, businessTypeLabel, checkStateLabel, checkTone, formatDate, formatDateTime, passLabel,
  reservationStateLabel, reservationTone, resourceTypeLabel, resultFieldLabel, stepLabel, stepStateLabel, stepTone,
  workflowStateLabel, workflowTone,
} from './labels';

type FieldKind = 'text' | 'textarea' | 'number' | 'checkbox' | 'decision' | 'lines';
interface FieldSpec { key: string; kind: FieldKind; required: boolean; helper?: string }

const REASON_REQUIRED = new Set(['return', 'reject', 'withdraw']);

/** Fields the current step needs when it is passed (business rules + template required fields). */
export function passFields(detail: BusinessRequestDetail, step: RequestStep | undefined, zh: boolean): FieldSpec[] {
  if (!step) return [];
  const required = new Set(detail.required_fields || []);
  const specs: FieldSpec[] = [];
  const add = (spec: FieldSpec) => { if (!specs.some((s) => s.key === spec.key)) specs.push(spec); };
  if (step.action_kind === 'check') add({ key: 'conclusion', kind: 'textarea', required: required.has('conclusion') });
  if (detail.business_kind === 'resource_check' && step.action_kind === 'approve') {
    add({ key: 'decision', kind: 'decision', required: true });
    add({ key: 'conditions', kind: 'lines', required: false, helper: zh ? '有条件通过时必填，每行一条。' : 'Required for a conditional approval, one per line.' });
    add({ key: 'valid_days', kind: 'number', required: false, helper: zh ? '默认 30 天，最长 180 天。' : 'Default 30 days, at most 180.' });
  }
  if (step.step_key === 'commercial_review') add({ key: 'contract_confirmed', kind: 'checkbox', required: required.has('contract_confirmed') });
  if (step.step_key === 'engineering_build') add({ key: 'ports', kind: 'textarea', required: required.has('ports') });
  if (step.step_key === 'network_config' && !(detail.change_orders || []).length) {
    add({ key: 'no_device_change', kind: 'checkbox', required: true,
      helper: zh ? '未关联变更单时，只能声明“无设备变更”并填写人工证据。' : 'Without linked change orders, declare no device change and give evidence.' });
    add({ key: 'manual_evidence', kind: 'textarea', required: true });
  }
  if (step.action_kind === 'accept') add({ key: 'test_report_ref', kind: 'text', required: true });
  if (step.action_kind === 'archive') add({ key: 'archive_no', kind: 'text', required: required.has('archive_no') });
  required.forEach((key) => add({ key, kind: 'text', required: true }));
  return specs;
}

export function buildResult(specs: FieldSpec[], values: Record<string, string | boolean>): Record<string, unknown> {
  const result: Record<string, unknown> = {};
  specs.forEach((spec) => {
    // The server treats any non-empty conditions as a conditional decision.
    if (spec.key === 'conditions' && values.decision === 'approved' && !spec.required) return;
    const value = values[spec.key];
    if (spec.kind === 'checkbox') { if (value === true) result[spec.key] = true; return; }
    const text = typeof value === 'string' ? value.trim() : '';
    if (!text) return;
    if (spec.kind === 'number') result[spec.key] = Number(text);
    else if (spec.kind === 'lines') result[spec.key] = text.split('\n').map((line) => line.trim()).filter(Boolean);
    else result[spec.key] = text;
  });
  return result;
}

export function missingFields(specs: FieldSpec[], values: Record<string, string | boolean>): string[] {
  const missing = specs.filter((spec) => spec.required && (spec.kind === 'checkbox' ? values[spec.key] !== true : !String(values[spec.key] ?? '').trim()))
    .map((spec) => spec.key);
  if (values.decision === 'conditional' && !String(values.conditions ?? '').trim() && !missing.includes('conditions')) missing.push('conditions');
  return missing;
}

const resultText = (value: unknown, zh: boolean): string => {
  if (value === true) return zh ? '是' : 'Yes';
  if (value === false) return zh ? '否' : 'No';
  if (Array.isArray(value)) return value.map(String).join('；');
  if (value && typeof value === 'object') return JSON.stringify(value);
  if (value === 'approved') return zh ? '通过' : 'Approved';
  if (value === 'conditional') return zh ? '有条件通过' : 'Conditional';
  return String(value ?? '');
};

const endpointText = (endpoint?: { name?: string; address?: string } | null) => endpoint ? [endpoint.name, endpoint.address].filter(Boolean).join(' · ') : '';

interface Props { requestId: string; language: string; onClose: () => void; onChanged?: () => void; onOpenRequest?: (id: string) => void;}

// Switching between a check and its activation must never carry over a draft or a stale response.
export const RequestDetailDialog: React.FC<Props> = (props) => <RequestDetail key={props.requestId} {...props} />;

const RequestDetail: React.FC<Props> = ({ requestId, language, onClose, onChanged, onOpenRequest }) => {
  const zh = language === 'zh';
  const [detail, setDetail] = useState<BusinessRequestDetail | null>(null);
  const [failure, setFailure] = useState<LoadFailure | null>(null);
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState('');
  const [actionError, setActionError] = useState('');
  const [saving, setSaving] = useState(false);
  const submitting = useRef(false);
  const busy = saving || loading || !!failure;
  const [activeAction, setActiveAction] = useState<string | null>(null);
  const [reason, setReason] = useState('');
  const [values, setValues] = useState<Record<string, string | boolean>>({});
  const loadSeq = useRef(0);
  const loadAbort = useRef<AbortController | null>(null);
  const load = useCallback(async () => {
    const seq = ++loadSeq.current;
    loadAbort.current?.abort();
    const controller = new AbortController();
    loadAbort.current = controller;
    setLoading(true);
    try {
      const next = await businessApi.getRequest(requestId, controller.signal);
      if (seq !== loadSeq.current || controller.signal.aborted) return;
      setDetail(next);
      setFailure(null);
    } catch (error) {
      if (seq !== loadSeq.current || controller.signal.aborted || (error as { name?: string })?.name === 'AbortError') return;
      const kind = classifyFailure(error);
      if (kind !== 'error') setDetail(null);
      setFailure(kind);
    } finally {
      if (seq === loadSeq.current && !controller.signal.aborted) setLoading(false);
    }
  }, [requestId]);
  useEffect(() => {
    void load();
    return () => {
      loadSeq.current += 1;
      loadAbort.current?.abort();
    };
  }, [load]);
  const activeStep = useMemo(() => detail?.steps.find((s) => s.state === 'ready' || s.state === 'in_progress'), [detail]);
  const specs = useMemo(() => (detail ? passFields(detail, activeStep, zh) : []), [detail, activeStep, zh]);
  const describeError = (error: unknown) => {
    const code = errorCode(error);
    if (code === 'VERSION_CONFLICT') return zh ? '工单已被他人更新，请核对最新环节后再办理。' : 'This request changed. Review the latest step before proceeding.';
    if (code === 'CHANGE_ORDER_NOT_FOUND') return zh ? '未找到变更单，请核对编号后重试。' : 'Change order not found. Check the number and retry.';
    if (code === 'SALES_OWNER_INACTIVE') return zh ? '申请销售账号已停用或角色已变更，请联系管理员核对后再归档。' : 'The original sales account is inactive or changed role. Contact an administrator before archiving.';
    if (code === 'RC_REVISION_CHANGED' || code === 'ACTIVATION_EXISTS' || code === 'RC_EXPIRED' || code === 'RESERVATION_INVALID' || code === 'CHANGE_NOT_COMPLETED') {
      return zh ? '核查或变更状态已变化，请核对最新的办理条件。' : 'The check or change status changed. Review the latest requirements.';
    }
    if (code === 'SELF_APPROVAL' || code === 'SEPARATION_OF_DUTIES') return zh ? '职责分离：你已处理过本单的其他步骤，不能再处理此步骤。' : 'Separation of duties prevents you from handling this step.';
    return error instanceof ApiError ? error.message : String((error as Error)?.message || error);
  };
  const resetAction = () => { setActiveAction(null); setReason(''); setValues({}); };
  const run = async <T,>(work: () => Promise<T>, success: string | ((result: T) => string)) => {
    if (busy || submitting.current) return false;
    submitting.current = true;
    setSaving(true);
    setActionError('');
    setNotice('');
    try {
      const result = await work();
      setNotice(typeof success === 'function' ? success(result) : success);
      resetAction();
      onChanged?.();
      await load();
      return true;
    } catch (error) {
      setActionError(describeError(error));
      if (['VERSION_CONFLICT', 'STATE_NOT_ALLOWED', 'RC_REVISION_CHANGED', 'ACTIVATION_EXISTS', 'RC_EXPIRED', 'RESERVATION_INVALID', 'CHANGE_NOT_COMPLETED'].includes(errorCode(error) || '')) {
        resetAction();
        await load();
      }
      return false;
    } finally {
      submitting.current = false;
      setSaving(false);
    }
  };
  const pendingChanges = activeStep?.step_key === 'network_config' ? (detail?.change_orders || []).filter((order) => order.status !== 'completed') : [];
  const invalidReservations = (detail?.reservations || []).filter((r) => r.state === 'expired' || r.state === 'failed');
  const canStart = detail?.can_start_activation && !detail.activation && detail.check_result?.state === 'usable' && !invalidReservations.length && !!detail.approved_revision;
  const submitAction = (event: React.FormEvent) => {
    event.preventDefault();
    if (!detail || busy || !activeAction || !detail.allowed_actions.includes(activeAction)) return;
    if (activeAction === 'pass' && pendingChanges.length) return;
    if (REASON_REQUIRED.has(activeAction) && !reason.trim()) {
      setActionError(zh ? '请填写原因。' : 'A reason is required.');
      return;
    }
    let result: Record<string, unknown> = {};
    if (activeAction === 'pass') {
      const missing = missingFields(specs, values);
      if (missing.length) {
        setActionError((zh ? '请填写：' : 'Required: ') + missing.map((key) => resultFieldLabel(key, zh)).join('、'));
        return;
      }
      result = buildResult(specs, values);
    }
    void run(() => businessApi.act(detail.id, { action: activeAction, expected_version: detail.row_version, reason: reason.trim(), result }),
      zh ? `已${actionLabel(activeAction, zh)}。` : 'Done.');
  };
  const kindLabel = detail?.business_kind === 'activation' ? (zh ? '开通实施' : 'Activation') : (zh ? '资源核查' : 'Resource check');
  const facts = detail ? [
    { label: zh ? '业务类型' : 'Service type', value: businessTypeLabel(detail.details.business_type, zh) },
    { label: zh ? '客户' : 'Customer', value: detail.details.customer_name },
    { label: zh ? 'A 端' : 'A end', value: endpointText(detail.details.endpoint_a) },
    { label: zh ? 'Z 端' : 'Z end', value: endpointText(detail.details.endpoint_z) || (detail.details.business_type === 'internet' ? (zh ? '（互联网专线无 Z 端）' : '(none)') : '') },
    { label: zh ? '带宽（下行 / 上行）' : 'Bandwidth (down / up)', value: `${formatBandwidth(detail.details.bandwidth_down_bps, zh)} / ${formatBandwidth(detail.details.bandwidth_up_bps, zh)}` },
    { label: zh ? '期望开通日期' : 'Expected date', value: formatDate(detail.details.expected_activation_date) },
    { label: zh ? '申请人' : 'Requester', value: detail.requester_username },
    { label: zh ? '创建时间' : 'Created', value: formatDateTime(detail.created_at) },
    ...(detail.business_kind === 'activation' ? [
      { label: zh ? '合同编号' : 'Contract', value: detail.details.contract_ref },
      { label: zh ? '订单编号' : 'Order', value: detail.details.order_ref },
    ] : []),
  ] : [];
  return (
    <TicketDialog
      title={detail ? `${detail.title}` : (zh ? '业务工单详情' : 'Business request')}
      description={detail ? (
        <span className="inline-flex flex-wrap items-center gap-2">
          <span className="font-mono">{detail.request_number}</span>
          <StatusBadge tone={workflowTone(detail.workflow_state)} dot>{workflowStateLabel(detail.workflow_state, zh)}</StatusBadge>
          <span>{kindLabel}</span>
        </span>
      ) : undefined}
      onClose={onClose}
      language={language}
      widthClassName="max-w-6xl"
      className={`h-[min(92dvh,960px)] ${BUSINESS_DIALOG_CLASS}`}
      actions={null}
      bodyClassName="space-y-4"
    >
      {loading && !detail && <LoadingState zh={zh} label={zh ? '正在加载工单详情…' : 'Loading request…'} />}
      {failure && !detail && <FailureState failure={failure} zh={zh} onRetry={() => void load()} />}
      {detail && failure && !loading && <StaleNotice zh={zh} onRetry={() => void load()} />}
      {detail && (
        <div className="grid min-w-0 items-start gap-4 lg:grid-cols-[minmax(0,1.45fr)_minmax(300px,.85fr)]">
          <div className="min-w-0 space-y-4">
            <Section title={zh ? '申请信息' : 'Request'} icon={FileText}>
              <TicketFacts items={facts} />
              {(detail.details.requirements || detail.details.sla_requirement) && (
                <dl className="mt-3 grid gap-x-4 gap-y-2 border-t border-[var(--ui-border)] pt-3 text-[var(--ui-text-body)] sm:grid-cols-[minmax(120px,.35fr)_minmax(0,1fr)]">
                  {detail.details.sla_requirement && <><dt className="text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">{zh ? 'SLA 要求' : 'SLA'}</dt><dd className="whitespace-pre-wrap break-words">{detail.details.sla_requirement}</dd></>}
                  {detail.details.requirements && <><dt className="text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">{zh ? '其他需求' : 'Requirements'}</dt><dd className="whitespace-pre-wrap break-words">{detail.details.requirements}</dd></>}
                </dl>
              )}
            </Section>
            {detail.business_kind === 'resource_check' && (
              <ResourceCheckSections detail={detail} zh={zh} busy={busy}
                onReserve={(item) => run(() => businessApi.reserve(detail.id, [item]), zh ? '已登记预留。' : 'Reservation recorded.')} />
            )}
            {detail.business_kind === 'activation' && (
              <ActivationSections detail={detail} zh={zh} busy={busy}
                onLink={(number) => run(() => businessApi.linkChangeOrder(detail.id, number), zh ? '已关联变更单。' : 'Change order linked.')} />
            )}
            <Section title={zh ? '审批进度与意见' : 'Progress and opinions'} icon={ListChecks}> <StepList steps={detail.steps} zh={zh} /> </Section>
            <Section title={zh ? '处理记录' : 'Activity'} icon={ClipboardCheck}> <Timeline events={detail.timeline || []} zh={zh} /> </Section>
          </div>
          <aside className="order-first min-w-0 space-y-4 lg:order-last" aria-label={zh ? '办理指引' : 'Handoff'}>
            <Section title={zh ? '当前办理' : 'Current step'} icon={Users}
              actions={<ActionButton size="sm" icon={RefreshCw} disabled={saving || loading} iconClassName={loading ? 'animate-spin' : undefined}
                onClick={() => { resetAction(); setActionError(''); setNotice(''); void load(); }}>
                {zh ? '刷新状态' : 'Refresh status'}
              </ActionButton>}>
              <Handoff detail={detail} step={activeStep} zh={zh} pending={pendingChanges.map((order) => order.order_number)}
                invalid={invalidReservations.map((r) => r.resource_id)} disabled={busy} onOpenRequest={onOpenRequest} />
              {notice && <p role="status" className="mb-3 flex items-center gap-1.5 rounded-lg bg-[var(--ui-success-subtle)] px-2.5 py-2 text-[var(--ui-text-caption)] text-[var(--ui-success)]"><CheckCircle2 size={13} aria-hidden="true" />{notice}</p>}
              {detail.allowed_actions.length ? (
                <div className="flex flex-wrap gap-2">
                  {detail.allowed_actions.map((action) => (
                    <ActionButton key={action} type="button" size="sm" className="min-h-[44px] sm:min-h-0" disabled={busy || (action === 'pass' && pendingChanges.length > 0)}
                      aria-pressed={activeAction === action}
                      variant={action === 'pass' ? 'primary' : action === 'reject' || action === 'withdraw' ? 'danger' : 'default'}
                      onClick={() => { setActiveAction(action); setActionError(''); setNotice(''); setReason(''); setValues(action === 'pass' && specs.some((s) => s.key === 'decision') ? { decision: 'approved' } : {}); }}>
                      {action === 'pass' ? passLabel(activeStep?.action_kind, zh) : actionLabel(action, zh)}
                    </ActionButton>
                  ))}
                </div>
              ) : null}
              {!activeAction && activeStep && !detail.allowed_actions.some((a) => a === 'claim' || a === 'pass' || a === 'return' || a === 'reject') && (
                <p className="mt-2.5 rounded-lg bg-[var(--ui-surface-muted)]/70 px-2.5 py-2 text-[11px] leading-4 text-[var(--ui-fg-muted)]">
                  {zh ? '当前步骤待责任组其他成员认领办理（按职责分离规则，申请人不可审核本人提交的单据）。' : 'Awaiting claim by an eligible group member (applicants cannot approve their own requests).'}
                </p>
              )}
              {activeAction && (
                <form onSubmit={submitAction} className="mt-3 space-y-3 border-t border-[var(--ui-border)] pt-3" aria-label={actionLabel(activeAction, zh)}>
                  <h4 className="text-[var(--ui-text-body)] font-semibold text-[var(--ui-fg)]">
                    {activeAction === 'pass' ? passLabel(activeStep?.action_kind, zh) : actionLabel(activeAction, zh)}
                    {activeStep && activeAction !== 'withdraw' && activeAction !== 'resubmit' ? ` · ${stepLabel(activeStep.step_key, zh)}` : ''}
                  </h4>
                  {activeAction === 'pass' && specs.filter((spec) => spec.key !== 'conditions' || spec.required || values.decision === 'conditional').map((spec) => (
                    <ResultField key={spec.key} spec={spec} zh={zh} value={values[spec.key]} disabled={busy}
                      onChange={(value) => setValues((current) => ({ ...current, [spec.key]: value }))} />
                  ))}
                  {activeAction !== 'claim' && (
                    <TextField label={REASON_REQUIRED.has(activeAction) ? (zh ? '原因（必填）' : 'Reason (required)') : (zh ? '处理意见' : 'Comment')}
                      value={reason} onChange={setReason} multiline rows={3} disabled={busy} />
                  )}
                  {activeAction === 'return' && <Notice>{zh ? '退回后由上一处理环节或申请人补充，后续已完成的步骤需要重新办理。' : 'Later steps must be redone after a return.'}</Notice>}
                  {actionError && <InlineError message={actionError} />}
                  <div className="flex justify-end gap-2">
                    <ActionButton onClick={() => { resetAction(); setActionError(''); }} disabled={busy}>{zh ? '返回' : 'Back'}</ActionButton>
                    <ActionButton type="submit" variant={activeAction === 'reject' || activeAction === 'withdraw' ? 'danger' : 'primary'} disabled={busy || (activeAction === 'pass' && pendingChanges.length > 0)} icon={saving ? LoaderCircle : Send} iconClassName={busy ? 'animate-spin' : undefined}>{zh ? '提交' : 'Submit'}</ActionButton>
                  </div>
                </form>
              )}
              {!activeAction && actionError && <div className="mt-3"><InlineError message={actionError} /></div>}
              {canStart && (
                <StartActivation key={detail.approved_revision} zh={zh} busy={busy}
                  onStart={(body) => run(() => businessApi.startActivation(detail.id, { approved_revision: detail.approved_revision!, ...body }),
                    (created) => zh ? `已发起开通 ${created.request_number}。` : `Activation ${created.request_number} started.`)} />
              )}
              {detail.can_confirm_conditions && (
                <ConfirmConditions zh={zh} busy={busy}
                  onConfirm={(note) => run(() => businessApi.confirmConditions(detail.id, note), zh ? '已确认条件满足。' : 'Conditions confirmed.')} />
              )}
            </Section>
          </aside>
        </div>
      )}
    </TicketDialog>
  );
};

/** The API lists attempts, not the remaining template. Only name a team the server actually returned. */
const Handoff: React.FC<{
  detail: BusinessRequestDetail; step?: RequestStep; zh: boolean; pending: string[]; invalid: string[];
  disabled: boolean; onOpenRequest?: Props['onOpenRequest'];
}> = ({ detail, step, zh, pending, invalid, disabled, onOpenRequest }) => {
  const { activation, check_result: check, delivery, requester_username: requester } = detail;
  const linked = activation || detail.source_check;
  const session = readBusinessSession();
  const isSales = session?.role_profile === SALES_PROFILE;
  const approval = [...detail.steps].reverse().find((s) => s.action_kind === 'approve');
  let title = workflowStateLabel(detail.workflow_state, zh);
  let text = '';
  let warning = '';
  if (step) {
    title = stepLabel(step.step_key, zh);
    text = [detail.current_group_name || step.group_name, detail.current_assignee_name || step.assignee_name || stepStateLabel(step.state, zh)].filter(Boolean).join(' · ');
    if (pending.length) {
      warning = (zh ? '变更单尚未完成，暂不能提交：' : 'Complete these change orders before submitting: ') + pending.join('、');
    } else if (step.action_kind === 'accept') {
      text += zh ? '。验收需填写测试报告编号。' : '. A test report reference is required.';
    } else if (step.action_kind === 'archive') {
      text += zh ? '。归档后将生成线路并分配给申请销售。' : '. Archiving publishes the service to the requesting salesperson.';
    }
  } else if (delivery?.service_id) {
    title = zh ? '线路已交付' : 'Service delivered';
    text = [delivery.service_code || delivery.service_id, delivery.service_name].filter(Boolean).join(' · ');
  } else if (activation) {
    title = zh ? '已关联开通单' : 'Activation linked';
    text = workflowStateLabel(activation.workflow_state, zh);
  } else if (detail.workflow_state === 'returned') {
    text = zh ? `待申请人 ${requester} 补充后重新提交。` : `Waiting for ${requester} to resubmit.`;
    warning = [...detail.timeline].reverse().find((event) => event.event_type === 'step_returned')?.summary || '';
  } else if (check?.state === 'conditions_pending') {
    title = zh ? '待确认附加条件' : 'Conditions pending';
    text = zh ? `由${approval?.group_name || '审核组'}核实后方可开通。` : `Confirmation required from ${approval?.group_name || 'the approval group'}.`;
  } else if (check?.state === 'expired') {
    title = zh ? '核查已过期' : 'Check expired';
    warning = zh ? '请重新核查资源，不能用已过期的结论发起开通。' : 'Run a new check before starting activation.';
  } else if (check?.state === 'usable') {
    title = zh ? '核查通过，待开通' : 'Approved, awaiting activation';
    text = zh ? `由申请人 ${requester} 在 ${formatDateTime(check.valid_until)} 前发起。` : `${requester} can start activation before ${formatDateTime(check.valid_until)}.`;
    if (invalid.length) warning = (zh ? '以下预留失败或已过期，请重新核查：' : 'Recheck failed or expired reservations: ') + invalid.join('、');
    else if (detail.can_start_activation && !detail.approved_revision) warning = zh ? '缺少核查版本，请刷新状态。' : 'Missing approved revision. Refresh the status.';
  } else if (detail.business_kind === 'activation' && detail.workflow_state === 'completed') {
    warning = zh ? '未收到交付记录，请刷新核对线路。' : 'No delivery record received. Refresh to verify.';
  }
  return (
    <div className="mb-3 space-y-2 border-b border-[var(--ui-border)] pb-3 [overflow-wrap:anywhere]">
      <p className="text-base font-semibold text-[var(--ui-fg)]">{title}</p>
      {text && <p className="text-[var(--ui-text-body)] leading-5 text-[var(--ui-fg-muted)]">{text}</p>}
      {warning && <Notice>{warning}</Notice>}
      {check?.state === 'conditions_pending' && check.conditions.length > 0 && (
        <ol className="list-decimal space-y-1 pl-5 text-[var(--ui-text-body)]"> {check.conditions.map((condition, i) => <li key={i}>{condition}</li>)} </ol>
      )}
      {linked && (
        <div className="flex flex-wrap items-center gap-2 text-[var(--ui-text-caption)]">
          <span className="text-[var(--ui-fg-muted)]">{activation ? (zh ? '开通单' : 'Activation') : (zh ? '来源核查' : 'Source check')}</span>
          {onOpenRequest ? (
            <button type="button" disabled={disabled} className="inline-flex min-w-0 items-center gap-1 font-mono text-[var(--ui-accent)] hover:underline"
              onClick={() => onOpenRequest(linked.id)}>
              {linked.request_number}<ArrowUpRight size={13} aria-hidden="true" />
            </button>
          ) : <span className="font-mono">{linked.request_number}</span>}
        </div>
      )}
      {delivery?.service_id && isSales && (
        <a href={BUSINESS_PORTAL_PATH} className="inline-flex items-center gap-1 text-[var(--ui-text-body)] font-semibold text-[var(--ui-accent)] hover:underline">
          {zh ? '查看我的线路' : 'View my services'}<ArrowUpRight size={14} aria-hidden="true" />
        </a>
      )}
    </div>
  );
};

const ResultField: React.FC<{
  spec: FieldSpec; zh: boolean; value: string | boolean | undefined; disabled: boolean; onChange: (value: string | boolean) => void;
}> = ({ spec, zh, value, disabled, onChange }) => {
  const label = `${resultFieldLabel(spec.key, zh)}${spec.required ? (zh ? '（必填）' : ' *') : ''}`;
  if (spec.kind === 'checkbox') {
    return (
      <div>
        <label className="flex items-center gap-2 text-[var(--ui-text-body)] text-[var(--ui-fg)]">
          <input type="checkbox" checked={value === true} disabled={disabled} onChange={(e) => onChange(e.target.checked)} className="h-4 w-4 accent-[var(--ui-accent)]" />
          {label}
        </label>
        {spec.helper && <p className="mt-1 text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">{spec.helper}</p>}
      </div>
    );
  }
  if (spec.kind === 'decision') {
    return (
      <SelectField label={label} value={String(value || 'approved')} onChange={onChange} language={zh ? 'zh' : 'en'} disabled={disabled}
        options={[{ value: 'approved', label: zh ? '通过' : 'Approved' }, { value: 'conditional', label: zh ? '有条件通过' : 'Conditional' }]} />
    );
  }
  return (
    <TextField label={label} value={typeof value === 'string' ? value : ''} onChange={onChange} disabled={disabled}
      type={spec.kind === 'number' ? 'number' : 'text'} min={spec.kind === 'number' ? 1 : undefined} max={spec.kind === 'number' ? 180 : undefined} step={spec.kind === 'number' ? 1 : undefined}
      multiline={spec.kind === 'textarea' || spec.kind === 'lines'} rows={spec.kind === 'lines' ? 3 : 2} helperText={spec.helper} />
  );
};

const StepList: React.FC<{ steps: RequestStep[]; zh: boolean }> = ({ steps, zh }) => (
  steps.length ? (
    <ol className="space-y-2">
      {steps.map((step) => {
        const entries = Object.entries(step.result || {}).filter(([, v]) => v !== '' && v !== null && v !== undefined);
        return (
          <li key={step.id} aria-current={step.state === 'ready' || step.state === 'in_progress' ? 'step' : undefined}
            className="rounded-lg border border-[var(--ui-border)] px-3 py-2.5 aria-[current=step]:border-[var(--ui-accent)] aria-[current=step]:bg-[var(--ui-accent-subtle)]">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-[var(--ui-text-body)] font-semibold text-[var(--ui-fg)]">
                {step.ordinal}. {stepLabel(step.step_key, zh)}{step.attempt > 1 ? (zh ? `（第 ${step.attempt} 次）` : ` (attempt ${step.attempt})`) : ''}
              </p>
              <StatusBadge tone={stepTone(step.state)} dot>{stepStateLabel(step.state, zh)}</StatusBadge>
            </div>
            <p className="mt-1 text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">
              {step.group_name || '—'}
              {step.actor_name ? ` · ${zh ? '处理人' : 'by'} ${step.actor_name}` : step.assignee_name ? ` · ${zh ? '认领人' : 'claimed by'} ${step.assignee_name}` : ''}
              {step.finished_at ? ` · ${formatDateTime(step.finished_at)}` : step.activated_at ? ` · ${zh ? '到达' : 'since'} ${formatDateTime(step.activated_at)}` : ''}
            </p>
            {step.reason && <p className="mt-1.5 whitespace-pre-wrap break-words text-[var(--ui-text-body)] text-[var(--ui-fg)]">{zh ? '意见：' : 'Comment: '}{step.reason}</p>}
            {entries.length > 0 && (
              <dl className="mt-1.5 grid gap-x-3 gap-y-1 text-[var(--ui-text-caption)] sm:grid-cols-[minmax(100px,.35fr)_minmax(0,1fr)]">
                {entries.map(([key, value]) => (
                  <React.Fragment key={key}>
                    <dt className="text-[var(--ui-fg-muted)]">{resultFieldLabel(key, zh)}</dt>
                    <dd className="whitespace-pre-wrap break-words text-[var(--ui-fg)]">{resultText(value, zh)}</dd>
                  </React.Fragment>
                ))}
              </dl>
            )}
          </li>
        );
      })}
    </ol>
  ) : <p className="text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">{zh ? '还没有处理步骤。' : 'No steps yet.'}</p>
);

const ResourceCheckSections: React.FC<{
  detail: BusinessRequestDetail; zh: boolean; busy: boolean;
  onReserve: (item: { resource_type: string; resource_id: string; quantity: number }) => Promise<boolean>;
}> = ({ detail, zh, busy, onReserve }) => {
  const isMobile = useIsMobile();
  const [type, setType] = useState('pe_port');
  const [resourceId, setResourceId] = useState('');
  const result = detail.check_result;
  const reservations = detail.reservations || [];
  return (
    <>
      <Section title={zh ? '核查结论' : 'Check result'} icon={PackageCheck}>
        {result ? (
          <div className="space-y-2">
            <TicketFacts items={[
              { label: zh ? '结论状态' : 'State', value: <StatusBadge tone={checkTone(result.state)} dot>{checkStateLabel(result.state, zh)}</StatusBadge> },
              { label: zh ? '审核结论' : 'Decision', value: result.decision === 'conditional' ? (zh ? '有条件通过' : 'Conditional') : (zh ? '通过' : 'Approved') },
              { label: zh ? '有效期至' : 'Valid until', value: formatDateTime(result.valid_until) },
              { label: zh ? '审核人' : 'Approved by', value: result.approved_by },
              { label: zh ? '版本' : 'Revision', value: `#${result.revision}` },
              ...(result.conditions_confirmed_by ? [{ label: zh ? '条件确认人' : 'Conditions confirmed by', value: result.conditions_confirmed_by }] : []),
            ]} />
            {result.conditions.length > 0 && (
              <ul className="list-disc space-y-0.5 pl-5 text-[var(--ui-text-body)]"> {result.conditions.map((condition) => <li key={condition}>{condition}</li>)} </ul>
            )}
          </div>
        ) : <p className="text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">{zh ? '领导审核通过后生成核查结论（含有效期）。' : 'The result is created when the leader approves.'}</p>}
      </Section>
      <Section title={zh ? '资源预留' : 'Reservations'} icon={Link2}>
        {reservations.length ? (
          isMobile ? (
            <MobileCardList>
              {reservations.map((r) => (
                <MobileCard
                  key={r.id}
                  title={<span className="break-all font-mono text-xs">{r.resource_id}{r.quantity > 1 ? ` ×${r.quantity}` : ''}</span>}
                  subtitle={resourceTypeLabel(r.resource_type, zh)}
                  badge={<StatusBadge tone={reservationTone(r.state)}>{reservationStateLabel(r.state, zh)}</StatusBadge>}
                >
                  <MobileCardField label={zh ? '方式' : 'Mode'} value={r.mode === 'automatic' ? (zh ? '自动预留' : 'Automatic') : (zh ? '人工登记' : 'Manual')} />
                  <MobileCardField label={zh ? '保留至' : 'Until'} value={formatDateTime(r.expires_at)} />
                  {r.failure_reason && (
                    <MobileCardField label={zh ? '失败原因' : 'Failure'} value={<span className="text-[var(--ui-danger)]">{r.failure_reason}</span>} />
                  )}
                </MobileCard>
              ))}
            </MobileCardList>
          ) : (
          <div className="overflow-x-auto">
            <DataTable density="compact" className="min-w-[520px] text-[13px]">
              <thead><tr>
                <th scope="col">{zh ? '资源类型' : 'Type'}</th><th scope="col">{zh ? '资源标识' : 'Resource'}</th>
                <th scope="col">{zh ? '方式' : 'Mode'}</th><th scope="col">{zh ? '状态' : 'State'}</th><th scope="col">{zh ? '保留至' : 'Until'}</th>
              </tr></thead>
              <tbody>
                {reservations.map((r) => (
                  <tr key={r.id}>
                    <td>{resourceTypeLabel(r.resource_type, zh)}</td>
                    <td className="font-mono text-xs">{r.resource_id}{r.quantity > 1 ? ` ×${r.quantity}` : ''}</td>
                    <td>{r.mode === 'automatic' ? (zh ? '自动预留' : 'Automatic') : (zh ? '人工登记' : 'Manual')}</td>
                    <td><StatusBadge tone={reservationTone(r.state)}>{reservationStateLabel(r.state, zh)}</StatusBadge>{r.failure_reason ? <span className="ml-1 text-xs text-[var(--ui-danger)]">{r.failure_reason}</span> : null}</td>
                    <td className="whitespace-nowrap text-xs">{formatDateTime(r.expires_at)}</td>
                  </tr>
                ))}
              </tbody>
            </DataTable>
          </div>
          )
        ) : <p className="text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">{zh ? '尚未登记预留资源。' : 'No reservations yet.'}</p>}
        {detail.can_reserve && (
          <form className="mt-3 flex flex-wrap items-end gap-2 border-t border-[var(--ui-border)] pt-3"
            onSubmit={async (event) => { event.preventDefault(); if (resourceId.trim() && await onReserve({ resource_type: type, resource_id: resourceId.trim(), quantity: 1 })) setResourceId(''); }}>
            <SelectField className="w-full sm:w-auto sm:min-w-[160px]" label={zh ? '资源类型' : 'Type'} value={type} onChange={setType} language={zh ? 'zh' : 'en'} disabled={busy}
              options={Object.keys(RESOURCE_TYPES).map((key) => ({ value: key, label: resourceTypeLabel(key, zh) }))} />
            <TextField className="w-full min-w-0 sm:min-w-[200px] sm:flex-1" label={zh ? '资源标识' : 'Resource'} value={resourceId} onChange={setResourceId} disabled={busy}
              placeholder={type === 'ip_address' ? (zh ? '子网ID/IP，例如 sub-1/10.0.0.8' : 'subnet/address') : (zh ? '例如 PE1 Gi0/0/2' : 'e.g. PE1 Gi0/0/2')} />
            <ActionButton type="submit" className="min-h-[44px] sm:min-h-0" disabled={busy || !resourceId.trim()}>{zh ? '登记预留' : 'Reserve'}</ActionButton>
            <p className="w-full text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">{zh ? 'IP 地址会在 IPAM 中自动预留；其他资源只做登记，状态显示“待人工确认”，不代表已锁定。' : 'IP addresses reserve in IPAM; other types are recorded for manual confirmation only.'}</p>
          </form>
        )}
      </Section>
    </>
  );
};

const ActivationSections: React.FC<{
  detail: BusinessRequestDetail; zh: boolean; busy: boolean; onLink: (orderNumber: string) => Promise<boolean>;
}> = ({ detail, zh, busy, onLink }) => {
  const [orderNumber, setOrderNumber] = useState('');
  const orders = detail.change_orders || [];
  return (
    <Section title={zh ? '关联信息' : 'Links'} icon={Link2}>
      <TicketFacts items={[
        { label: zh ? '来源资源核查' : 'Source check', value: detail.source_check?.request_number || '—' },
        { label: zh ? '交付业务' : 'Delivered service', value: detail.delivery ? `${detail.delivery.service_code || detail.delivery.service_id}${detail.delivery.service_name ? ` · ${detail.delivery.service_name}` : ''}` : (zh ? '暂无交付记录' : 'No delivery record') },
      ]} />
      <h4 className="mb-1.5 mt-3 border-t border-[var(--ui-border)] pt-3 text-[var(--ui-text-caption)] font-semibold text-[var(--ui-fg-muted)]">{zh ? '关联变更单' : 'Change orders'}</h4>
      {orders.length ? (
        <ul className="divide-y divide-[var(--ui-border)]">
          {orders.map((order) => (
            <li key={order.id} className="flex min-w-0 items-center justify-between gap-3 py-2 text-[var(--ui-text-body)]">
              <span className="min-w-0 break-words font-semibold">{order.order_number}{order.title ? ` · ${order.title}` : ''}</span>
              <StatusBadge tone={order.status === 'completed' ? 'success' : 'warning'}>{order.status === 'completed' ? (zh ? '已完成' : 'Completed') : order.status}</StatusBadge>
            </li>
          ))}
        </ul>
      ) : <p className="text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">{zh ? '暂无关联变更单。' : 'No linked change orders.'}</p>}
      {detail.can_link_change_order && (
        <form className="mt-3 flex flex-wrap items-end gap-2" onSubmit={async (event) => { event.preventDefault(); if (orderNumber.trim() && await onLink(orderNumber.trim())) setOrderNumber(''); }}>
          <TextField className="w-full min-w-0 sm:min-w-[220px] sm:flex-1" label={zh ? '变更单编号' : 'Change order number'} value={orderNumber} onChange={setOrderNumber} disabled={busy} placeholder="BG20261210001" />
          <ActionButton type="submit" icon={Link2} className="min-h-[44px] sm:min-h-0" disabled={busy || !orderNumber.trim()}>{zh ? '关联' : 'Link'}</ActionButton>
          <p className="flex w-full items-start gap-1.5 text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]"><ArrowUpRight size={12} className="mt-0.5 shrink-0" aria-hidden="true" />{zh ? '设备配置仍走变更管理审批；网络配置步骤只有在关联的变更单全部完成后才能提交。' : 'Device changes still go through change approval; the step can pass only after linked orders are completed.'}</p>
        </form>
      )}
    </Section>
  );
};

const StartActivation: React.FC<{ zh: boolean; busy: boolean; onStart: (body: { contract_ref: string; order_ref: string }) => void }> = ({ zh, busy, onStart }) => {
  const [open, setOpen] = useState(false);
  const [contract, setContract] = useState('');
  const [order, setOrder] = useState('');
  return (
    <div className="mt-3 border-t border-[var(--ui-border)] pt-3">
      {!open ? (
        <ActionButton variant="primary" icon={Rocket} onClick={() => setOpen(true)} disabled={busy}>{zh ? '发起开通实施' : 'Start activation'}</ActionButton>
      ) : (
        <form className="space-y-3" onSubmit={(event) => { event.preventDefault(); onStart({ contract_ref: contract.trim(), order_ref: order.trim() }); }}>
          <p className="text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">{zh ? '开通单沿用核查已批准的客户、端点和带宽，不能修改。' : 'The activation keeps the approved customer, endpoints and bandwidth.'}</p>
          <TextField label={zh ? '合同编号' : 'Contract reference'} value={contract} onChange={setContract} disabled={busy} />
          <TextField label={zh ? '订单编号' : 'Order reference'} value={order} onChange={setOrder} disabled={busy} />
          <div className="flex justify-end gap-2">
            <ActionButton onClick={() => setOpen(false)} disabled={busy}>{zh ? '取消' : 'Cancel'}</ActionButton>
            <ActionButton type="submit" variant="primary" disabled={busy}>{zh ? '确认发起' : 'Start'}</ActionButton>
          </div>
        </form>
      )}
    </div>
  );
};

const ConfirmConditions: React.FC<{ zh: boolean; busy: boolean; onConfirm: (note: string) => void }> = ({ zh, busy, onConfirm }) => {
  const [note, setNote] = useState('');
  return (
    <form className="mt-3 space-y-2 border-t border-[var(--ui-border)] pt-3" onSubmit={(event) => { event.preventDefault(); if (note.trim()) onConfirm(note.trim()); }}>
      <TextField label={zh ? '条件满足说明（必填）' : 'How the conditions were met'} value={note} onChange={setNote} multiline rows={2} disabled={busy} />
      <div className="flex justify-end"><ActionButton type="submit" variant="primary" disabled={busy || !note.trim()}>{zh ? '确认条件已满足' : 'Confirm conditions'}</ActionButton></div>
    </form>
  );
};

export default RequestDetailDialog;

