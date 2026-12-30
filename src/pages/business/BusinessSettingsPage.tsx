/** Administrator: open the sales entry and publish the resource-check / activation workflows. */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowRight, CheckCircle2, GitBranch, Plus, Power, RefreshCw, Settings2, Sparkles, Trash2, UserPlus, Users, X } from 'lucide-react';
import { ApiError, apiRequest } from '../../api/http';
import { ActionButton, ActionIconButton } from '../../components/ui/ActionIconButton';
import { SelectField, TextField } from '../../components/ui/FormField';
import { PageHeader } from '../../components/ui/PageHeader';
import { Panel, PanelHeader } from '../../components/ui/Panel';
import { StatusBadge } from '../../components/ui/StatusBadge';
import { TicketDialog } from '../../components/tickets/TicketUI';
import { MobileCard, MobileCardField, MobileCardList } from '../../components/ui/MobileCardList';
import { useIsMobile } from '../../hooks/useIsMobile';
import {
  addTicketAssignmentGroupMember,
  createTicketAssignmentGroup,
  deleteTicketAssignmentGroup,
  getTicketAssignmentGroupMembers,
  removeTicketAssignmentGroupMember,
  updateTicketAssignmentGroup,
} from '../Tickets/api';
import type { TicketAssignmentMember } from '../Tickets/types';
import { businessApi, classifyFailure, type AssignmentGroup, type BusinessKind, type LoadFailure, type TemplateStepRow, type WorkflowTemplateRow } from './api';
import { BUSINESS_DIALOG_CLASS, FailureState, InlineError, LoadingState, Notice, PageShell, StaleNotice } from './components';
import { formatDateTime, resultFieldLabel, stepLabel } from './labels';
import { useAdminSubmit, type AdminPageProps } from './adminForms';

type StepDraft = Omit<TemplateStepRow, 'group_name' | 'member_count'>;

/** Default steps (task book §6); administrators only choose the responsible groups. */
export const DEFAULT_TEMPLATES: Record<BusinessKind, { template_key: string; name: string; steps: StepDraft[] }> = {
  resource_check: {
    template_key: 'resource_check', name: '资源核查',
    steps: [
      { step_key: 'network_check', ordinal: 1, action_kind: 'check', group_id: '', required_fields: ['conclusion'], allowed_return_step: null, due_minutes: null },
      { step_key: 'engineering_check', ordinal: 2, action_kind: 'check', group_id: '', required_fields: [], allowed_return_step: 'network_check', due_minutes: null },
      { step_key: 'leader_approval', ordinal: 3, action_kind: 'approve', group_id: '', required_fields: [], allowed_return_step: null, due_minutes: null },
    ],
  },
  activation: {
    template_key: 'activation', name: '开通实施',
    steps: [
      { step_key: 'commercial_review', ordinal: 1, action_kind: 'approve', group_id: '', required_fields: ['contract_confirmed'], allowed_return_step: null, due_minutes: null },
      { step_key: 'engineering_build', ordinal: 2, action_kind: 'execute', group_id: '', required_fields: [], allowed_return_step: null, due_minutes: null },
      { step_key: 'network_config', ordinal: 3, action_kind: 'execute', group_id: '', required_fields: [], allowed_return_step: null, due_minutes: null },
      { step_key: 'acceptance', ordinal: 4, action_kind: 'accept', group_id: '', required_fields: [], allowed_return_step: 'network_config', due_minutes: null },
      { step_key: 'commercial_archive', ordinal: 5, action_kind: 'archive', group_id: '', required_fields: ['archive_no'], allowed_return_step: null, due_minutes: null },
    ],
  },
};

const KIND_LABEL: Record<BusinessKind, [string, string]> = { resource_check: ['资源核查流程', 'Resource check workflow'], activation: ['开通实施流程', 'Activation workflow'] };

const BusinessSettingsPage: React.FC<AdminPageProps> = ({ language, showToast }) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [templates, setTemplates] = useState<WorkflowTemplateRow[] | null>(null);
  const [groups, setGroups] = useState<AssignmentGroup[]>([]);
  const [failure, setFailure] = useState<LoadFailure | null>(null);
  const [editing, setEditing] = useState<BusinessKind | null>(null);
  const [groupManagerOpen, setGroupManagerOpen] = useState(false);
  const [toggling, setToggling] = useState(false);
  const [quickGroupId, setQuickGroupId] = useState('');
  const [quickBusy, setQuickBusy] = useState(false);
  const loadSeq = useRef(0);
  const loadAbort = useRef<AbortController | null>(null);
  const load = useCallback(async () => {
    const seq = ++loadSeq.current;
    loadAbort.current?.abort();
    const controller = new AbortController();
    loadAbort.current = controller;
    try {
      const [settings, tpl, grp] = await Promise.all([
        businessApi.settings(controller.signal),
        businessApi.templates(controller.signal),
        businessApi.groups(controller.signal),
      ]);
      if (seq !== loadSeq.current || controller.signal.aborted) return;
      setEnabled(settings.enabled);
      setTemplates(tpl.items);
      setGroups(grp.items);
      const firstUsable = grp.items.find((g) => g.member_count > 0);
      setQuickGroupId((prev) => (grp.items.some((g) => g.id === prev && g.member_count > 0) ? prev : firstUsable?.id || ''));
      setFailure(null);
    } catch (error) {
      if (seq !== loadSeq.current || controller.signal.aborted || (error as { name?: string })?.name === 'AbortError') return;
      setFailure(classifyFailure(error));
    }
  }, []);
  useEffect(() => {
    void load();
    return () => {
      loadSeq.current += 1;
      loadAbort.current?.abort();
    };
  }, [load]);
  const toggle = async () => {
    if (enabled === null) return;
    setToggling(true);
    try {
      const result = await businessApi.setEnabled(!enabled);
      setEnabled(result.enabled);
      showToast(result.enabled ? (zh ? '已开放销售入口' : 'Sales entry enabled') : (zh ? '已关闭销售入口' : 'Sales entry disabled'), 'success');
    } catch (error) {
      showToast(error instanceof ApiError ? error.message : String(error), 'error');
    } finally {
      setToggling(false);
    }
  };
  const byKind = (kind: BusinessKind) => templates?.find((t) => t.template_key === DEFAULT_TEMPLATES[kind].template_key) || null;
  const ready = (['resource_check', 'activation'] as BusinessKind[]).every((kind) => byKind(kind));
  const usableGroups = groups.filter((g) => g.member_count > 0);
  const completedSteps = (usableGroups.length > 0 ? 1 : 0) + (ready ? 1 : 0) + (enabled ? 1 : 0);

  const quickPublishAndEnable = async () => {
    if (!quickGroupId) return;
    setQuickBusy(true);
    try {
      for (const kind of ['resource_check', 'activation'] as BusinessKind[]) {
        if (!byKind(kind)) {
          const base = DEFAULT_TEMPLATES[kind];
          await businessApi.publishTemplate({
            template_key: base.template_key,
            name: base.name,
            business_kind: kind,
            steps: base.steps.map((s) => ({ ...s, group_id: quickGroupId })),
          });
        }
      }
      if (!enabled) {
        await businessApi.setEnabled(true);
      }
      showToast(zh ? '已一键发布流程并开放销售入口' : 'Workflows published and sales entry enabled', 'success');
    } catch (error) {
      showToast(error instanceof ApiError ? error.message : String(error), 'error');
    } finally {
      await load();
      setQuickBusy(false);
    }
  };

  return (
    <PageShell label={zh ? '流程配置' : 'Workflow settings'}>
      <PageHeader
        title={zh ? '业务流程配置' : 'Business workflow settings'}
        description={zh ? '可视化配置核查与开通流水线；中小团队可直接选择默认责任组一键启用，大型团队可按节点精细分工。' : 'Configure the check and activation pipeline visually, or quick-enable with one default group.'}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <ActionButton icon={Users} onClick={() => setGroupManagerOpen(true)}>{zh ? '管理责任组' : 'Manage groups'}</ActionButton>
            <ActionButton icon={RefreshCw} onClick={() => void load()}>{zh ? '刷新' : 'Refresh'}</ActionButton>
          </div>
        }
      />
      {failure && !templates && <FailureState failure={failure} zh={zh} onRetry={() => void load()} />}
      {failure && templates && <StaleNotice zh={zh} onRetry={() => void load()} />}
      {!failure && !templates && <LoadingState zh={zh} />}
      {templates && (
        <>
          <Panel aria-label={zh ? '启用向导与销售入口' : 'Setup wizard and sales entry'}>
            <PanelHeader
              title={<span className="inline-flex items-center gap-2">
                {zh ? '销售入口与启用进度' : 'Sales entry & setup progress'}
                <StatusBadge tone={enabled ? 'success' : 'neutral'} dot>{enabled ? (zh ? '已开放' : 'Enabled') : (zh ? '未开放' : 'Disabled')}</StatusBadge>
                <StatusBadge tone={completedSteps === 3 ? 'success' : 'accent'}>{zh ? `${completedSteps} / 3 就绪` : `${completedSteps} / 3 ready`}</StatusBadge>
              </span>}
              description={zh ? '关闭时，销售和业务人员账号只能看到“未开放”提示；管理员仍可配置和测试。' : 'When off, sales accounts see a “not enabled” notice.'}
              actions={(
                <ActionButton icon={Power} variant={enabled ? 'danger' : 'primary'} className="disabled:cursor-not-allowed" disabled={toggling || quickBusy || enabled === null || (!enabled && !ready)} onClick={() => void toggle()}>
                  {enabled ? (zh ? '关闭入口' : 'Disable') : (zh ? '开放入口' : 'Enable')}
                </ActionButton>
              )}
            />
            <div className="space-y-3 px-4 pb-4">
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                {[
                  { done: usableGroups.length > 0, label: zh ? '1. 准备带成员的责任组' : '1. Assignment groups ready', sub: usableGroups.length > 0 ? (zh ? `已就绪 ${usableGroups.length} 个可用组` : `${usableGroups.length} usable group(s)`) : (zh ? '点击下方或右上角“管理责任组”直接新建并加人' : 'Create a group with members right here'), action: true },
                  { done: ready, label: zh ? '2. 发布核查与开通流程' : '2. Publish both workflows', sub: ready ? (zh ? '两套流程已发布' : 'Both published') : (zh ? '为节点指定责任组后发布' : 'Assign groups and publish'), action: false },
                  { done: Boolean(enabled), label: zh ? '3. 开放销售入口' : '3. Open sales entry', sub: enabled ? (zh ? '业务人员可正常提交与流转' : 'Live for business users') : (zh ? '两套流程发布后即可开放' : 'Available once published'), action: false },
                ].map((item) => (
                  <div key={item.label} className={`flex items-start justify-between gap-2 rounded-lg border px-3 py-2 text-xs ${item.done ? 'border-[var(--ui-success)]/35 bg-[var(--ui-success-subtle)]/50' : 'border-[var(--ui-border)] bg-[var(--ui-surface-muted)]/40'}`}>
                    <div className="flex min-w-0 items-start gap-2">
                      <CheckCircle2 size={14} className={`mt-0.5 shrink-0 ${item.done ? 'text-[var(--ui-success)]' : 'text-[var(--ui-fg-muted)]'}`} aria-hidden="true" />
                      <div className="min-w-0">
                        <p className="font-semibold text-[var(--ui-fg)]">{item.label}</p>
                        <p className="mt-0.5 text-[var(--ui-fg-muted)]">{item.sub}</p>
                      </div>
                    </div>
                    {item.action && (
                      <button type="button" onClick={() => setGroupManagerOpen(true)} className="shrink-0 rounded-md border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 py-1 text-[11px] font-medium text-[var(--ui-accent)] hover:bg-[var(--ui-accent-subtle)]/50">
                        {usableGroups.length > 0 ? (zh ? '管理' : 'Manage') : (zh ? '新建责任组' : 'Create')}
                      </button>
                    )}
                  </div>
                ))}
              </div>
              {(!ready || !enabled) && usableGroups.length > 0 && (
                <div className="flex flex-wrap items-end gap-3 rounded-lg border border-[var(--ui-accent)]/30 bg-[var(--ui-accent-subtle)]/40 p-3">
                  <div className="w-full min-w-0 sm:min-w-[220px] sm:flex-1">
                    <SelectField
                      label={zh ? '快速启用：选择默认负责组（后续可随时按节点细分）' : 'Quick enable: pick default group (can customize per step later)'}
                      value={quickGroupId}
                      language={zh ? 'zh' : 'en'}
                      disabled={quickBusy}
                      options={usableGroups.map((g) => ({ value: g.id, label: `${g.name}（${g.member_count} ${zh ? '人' : 'members'}）` }))}
                      onChange={setQuickGroupId}
                    />
                  </div>
                  <ActionButton variant="primary" icon={Sparkles} disabled={quickBusy || !quickGroupId} onClick={() => void quickPublishAndEnable()}>
                    {quickBusy ? (zh ? '正在启用…' : 'Enabling…') : (zh ? '一键发布并开放入口' : 'Quick publish & enable')}
                  </ActionButton>
                </div>
              )}
              {!enabled && !ready && (
                <Notice>{zh ? '两套流程都发布后才能开放销售入口。' : 'Publish both workflows before enabling.'}</Notice>
              )}
            </div>
          </Panel>
          {(['resource_check', 'activation'] as BusinessKind[]).map((kind) => {
            const template = byKind(kind);
            const displaySteps = template
              ? template.steps
              : DEFAULT_TEMPLATES[kind].steps.map((s) => ({ ...s, group_name: '', member_count: 0 }));
            return (
              <Panel key={kind} className="overflow-hidden" aria-label={KIND_LABEL[kind][zh ? 0 : 1]}>
                <PanelHeader
                  title={<span className="inline-flex items-center gap-2">
                    <GitBranch size={15} aria-hidden="true" />
                    {KIND_LABEL[kind][zh ? 0 : 1]}
                    <StatusBadge tone={template ? 'success' : 'warning'} dot>{template ? `v${template.current_version}` : (zh ? '未发布' : 'Draft')}</StatusBadge>
                  </span>}
                  description={template
                    ? (zh ? `${template.published_by || ''} 发布于 ${formatDateTime(template.published_at)}。重新发布只影响新提交的单据。` : `Version ${template.current_version}. Republishing affects new requests only.`)
                    : (zh ? '尚未发布：点击右侧按钮为各节点指定责任组，或使用上方“一键发布并开放入口”。' : 'Not published yet. Assign groups per node or use Quick publish above.')}
                  actions={<ActionButton variant={template ? 'default' : 'primary'} icon={Settings2} onClick={() => setEditing(kind)}>{template ? (zh ? '调整并重新发布' : 'Edit & republish') : (zh ? '配置并发布' : 'Configure & publish')}</ActionButton>}
                />
                <div className="px-4 pb-4">
                  {isMobile ? (
                    <MobileCardList>
                      {displaySteps.map((step) => (
                        <MobileCard
                          key={step.step_key}
                          title={`${step.ordinal}. ${stepLabel(step.step_key, zh)}`}
                          badge={template ? (
                            <span className="inline-flex items-center gap-1 rounded bg-[var(--ui-surface-muted)] px-1.5 py-0.5 text-[11px] font-medium text-[var(--ui-fg)]">
                              <Users size={11} aria-hidden="true" />
                              {step.group_name || step.group_id}
                              <span className="text-[var(--ui-fg-muted)]">· {step.member_count ?? 0}{zh ? '人' : ''}</span>
                            </span>
                          ) : (
                            <span className="inline-block rounded bg-[var(--ui-warning-subtle)] px-1.5 py-0.5 text-[11px] text-[var(--ui-warning)]">{zh ? '待指派责任组' : 'Unassigned'}</span>
                          )}
                        >
                          {step.due_minutes ? <MobileCardField label={zh ? '时限' : 'Due'} value={`${step.due_minutes}m`} /> : null}
                          {step.required_fields.length > 0 && (
                            <MobileCardField label={zh ? '必填' : 'Req'} value={step.required_fields.map((f) => resultFieldLabel(f, zh)).join('、')} />
                          )}
                          {step.allowed_return_step && (
                            <MobileCardField label={zh ? '可退回' : 'Returns to'} value={stepLabel(step.allowed_return_step, zh)} />
                          )}
                        </MobileCard>
                      ))}
                    </MobileCardList>
                  ) : (
                  <div className="flex flex-wrap items-stretch gap-2">
                    {displaySteps.map((step, idx) => (
                      <React.Fragment key={step.step_key}>
                        <div className={`min-w-[168px] flex-1 rounded-lg border p-3 text-xs ${template ? 'border-[var(--ui-border)] bg-[var(--ui-surface)]' : 'border-dashed border-[var(--ui-border)] bg-[var(--ui-surface-muted)]/30'}`}>
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-semibold text-[var(--ui-fg)]">{step.ordinal}. {stepLabel(step.step_key, zh)}</span>
                            {step.due_minutes ? <span className="text-[11px] tabular-nums text-[var(--ui-fg-muted)]">{step.due_minutes}m</span> : null}
                          </div>
                          <div className="mt-1.5">
                            {template ? (
                              <span className="inline-flex items-center gap-1 rounded bg-[var(--ui-surface-muted)] px-1.5 py-0.5 text-[11px] font-medium text-[var(--ui-fg)]">
                                <Users size={11} aria-hidden="true" />
                                {step.group_name || step.group_id}
                                <span className="text-[var(--ui-fg-muted)]">· {step.member_count ?? 0}{zh ? '人' : ''}</span>
                              </span>
                            ) : (
                              <span className="inline-block rounded bg-[var(--ui-warning-subtle)] px-1.5 py-0.5 text-[11px] text-[var(--ui-warning)]">{zh ? '待指派责任组' : 'Unassigned'}</span>
                            )}
                          </div>
                          {(step.required_fields.length > 0 || step.allowed_return_step) && (
                            <p className="mt-1.5 text-[11px] leading-4 text-[var(--ui-fg-muted)]">
                              {step.required_fields.length ? `${zh ? '必填：' : 'Req: '}${step.required_fields.map((f) => resultFieldLabel(f, zh)).join('、')}` : ''}
                              {step.required_fields.length > 0 && step.allowed_return_step ? ' · ' : ''}
                              {step.allowed_return_step ? `${zh ? '可退回' : 'Returns to'} ${stepLabel(step.allowed_return_step, zh)}` : ''}
                            </p>
                          )}
                        </div>
                        {idx < displaySteps.length - 1 && (
                          <div className="hidden items-center text-[var(--ui-fg-muted)] md:flex" aria-hidden="true">
                            <ArrowRight size={14} />
                          </div>
                        )}
                      </React.Fragment>
                    ))}
                  </div>
                  )}
                  {template && (
                    <p className="mt-2.5 text-xs text-[var(--ui-fg-muted)]">
                      {zh ? '流转预览：' : 'Flow preview: '}
                      {template.steps.map((s) => `${stepLabel(s.step_key, zh)}（${s.group_name || s.group_id}）`).join(' → ')}
                    </p>
                  )}
                </div>
              </Panel>
            );
          })}
        </>
      )}
      {editing && templates && (
        <PublishDialog kind={editing} current={byKind(editing)} groups={groups} language={language} onClose={() => setEditing(null)}
          onManageGroups={() => setGroupManagerOpen(true)}
          onPublished={(version) => { setEditing(null); showToast(zh ? `已发布 v${version}` : `Published v${version}`, 'success'); void load(); }} />
      )}
      {groupManagerOpen && (
        <BusinessGroupManagerDialog
          groups={groups}
          language={language}
          showToast={showToast}
          onClose={() => setGroupManagerOpen(false)}
          onChanged={() => void load()}
        />
      )}
    </PageShell>
  );
};

const PublishDialog: React.FC<{
  kind: BusinessKind; current: WorkflowTemplateRow | null; groups: AssignmentGroup[]; language: string;
  onClose: () => void; onManageGroups: () => void; onPublished: (version: number) => void;
}> = ({ kind, current, groups, language, onClose, onManageGroups, onPublished }) => {
  const zh = language === 'zh';
  const base = DEFAULT_TEMPLATES[kind];
  const [name, setName] = useState(current?.name || base.name);
  const [batchGroupId, setBatchGroupId] = useState('');
  const [steps, setSteps] = useState<StepDraft[]>(() => base.steps.map((step) => {
    const existing = current?.steps.find((s) => s.step_key === step.step_key);
    return { ...step, group_id: existing?.group_id || '', due_minutes: existing?.due_minutes ?? null };
  }));
  const usable = groups.filter((g) => g.member_count > 0);
  const usableOptions = usable.map((g) => ({ value: g.id, label: `${g.name}（${g.member_count} ${zh ? '人' : 'members'}）` }));
  const options = groups.map((g) => ({ value: g.id, label: `${g.name}（${g.member_count} ${zh ? '人' : 'members'}）` }));
  const invalidDue = steps.some((s) => s.due_minutes !== null && (!Number.isInteger(s.due_minutes) || s.due_minutes < 1 || s.due_minutes > 525600));
  const { busy, error, submit: publish } = useAdminSubmit(
    steps.some((s) => !s.group_id)
      ? (zh ? '每个步骤都要选择责任组。' : 'Choose a group for every step.')
      : invalidDue
        ? (zh ? '时限必须为 1 至 525600 之间的整数分钟。' : 'Due minutes must be an integer between 1 and 525600.')
        : false,
    async () => {
      const result = await businessApi.publishTemplate({ template_key: base.template_key, name: name.trim() || base.name, business_kind: kind, steps });
      onPublished(result.version);
    },
    (code) => code === 'TEMPLATE_GROUP'
      ? (zh ? '所选责任组必须属于本租户且至少有一名在职成员。' : 'Each group needs at least one active member.')
      : undefined,
  );
  return (
    <TicketDialog title={zh ? `配置${KIND_LABEL[kind][0]}` : `Configure ${KIND_LABEL[kind][1]}`}
      description={zh ? '步骤顺序固定；可一键批量指派给同一组，再按需微调单个步骤。发布后形成新版本，进行中的单据仍按原版本流转。' : 'Steps are fixed; batch-assign one group or customize each step.'}
      onClose={onClose} closeDisabled={busy} language={language} widthClassName="max-w-2xl" className={BUSINESS_DIALOG_CLASS} bodyClassName="space-y-4"
      actions={<><ActionButton onClick={onClose} disabled={busy}>{zh ? '取消' : 'Cancel'}</ActionButton><ActionButton variant="primary" disabled={busy} onClick={() => void publish()}>{zh ? '发布' : 'Publish'}</ActionButton></>}>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <TextField label={zh ? '流程名称' : 'Name'} value={name} onChange={setName} disabled={busy} />
        {usable.length > 0 && (
          <SelectField
            label={zh ? '一键应用到全部步骤' : 'Apply one group to all steps'}
            value={batchGroupId}
            language={zh ? 'zh' : 'en'}
            disabled={busy}
            placeholder={zh ? '选择后自动填充下方全部节点' : 'Fill all steps below'}
            options={usableOptions}
            onChange={(value) => {
              setBatchGroupId(value);
              if (value) setSteps((all) => all.map((s) => ({ ...s, group_id: value })));
            }}
          />
        )}
      </div>
      {usable.length === 0 && (
        <Notice>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>{zh ? '还没有带成员的责任组：可直接在当前业务模块内新建责任组并添加处理人员。' : 'No group with active members yet. Create one and add members right here.'}</span>
            <ActionButton size="sm" icon={Users} onClick={onManageGroups}>{zh ? '新建 / 管理责任组' : 'Manage groups'}</ActionButton>
          </div>
        </Notice>
      )}
      <ol className="space-y-3">
        {steps.map((step, index) => (
          <li key={step.step_key} className="grid grid-cols-1 gap-3 rounded-lg border border-[var(--ui-border)] p-3 md:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)_120px]">
            <div>
              <p className="text-[var(--ui-text-body)] font-semibold">{step.ordinal}. {stepLabel(step.step_key, zh)}</p>
              <p className="mt-0.5 text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">
                {step.required_fields.length ? `${zh ? '必填：' : 'Required: '}${step.required_fields.map((f) => resultFieldLabel(f, zh)).join('、')}` : ''}
                {step.allowed_return_step ? ` ${zh ? '可退回到' : 'returns to'} ${stepLabel(step.allowed_return_step, zh)}` : ''}
              </p>
            </div>
            <SelectField label={zh ? '责任组' : 'Group'} value={step.group_id} language={zh ? 'zh' : 'en'} disabled={busy} options={options}
              placeholder={zh ? '选择责任组' : 'Select group'}
              onChange={(value) => setSteps((all) => all.map((s, i) => (i === index ? { ...s, group_id: value } : s)))} />
            <TextField label={zh ? '时限（分钟）' : 'Due (min)'} type="number" min={1} max={525600} step={1} value={step.due_minutes != null ? String(step.due_minutes) : ''} disabled={busy}
              onChange={(value) => setSteps((all) => all.map((s, i) => (i === index ? { ...s, due_minutes: value.trim() === '' ? null : Number(value) } : s)))} />
          </li>
        ))}
      </ol>
      <p className="flex items-center gap-1.5 text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]"><Users size={12} aria-hidden="true" />{zh ? '职责分离：同一人不能处理同一单据的多个审核步骤，申请人也不能审核自己的单据。' : 'Separation of duties is enforced by the server.'}</p>
      {error && <InlineError message={error} />}
    </TicketDialog>
  );
};

interface ActiveUserOption {
  id: string;
  username: string;
  display_name?: string;
  status?: string;
  role?: string;
}

const memberUserId = (member: TicketAssignmentMember): string => String(member.user_id || member.id || '');

const BusinessGroupManagerDialog: React.FC<{
  groups: AssignmentGroup[];
  language: string;
  showToast: (message: string, type?: string) => void;
  onClose: () => void;
  onChanged: () => void;
}> = ({ groups, language, showToast, onClose, onChanged }) => {
  const zh = language === 'zh';
  const [selectedId, setSelectedId] = useState<string>(() => groups[0]?.id || '');
  const [name, setName] = useState<string>(() => groups[0]?.name || '');
  const [description, setDescription] = useState<string>(() => groups[0]?.description || '');
  const [members, setMembers] = useState<TicketAssignmentMember[]>([]);
  const [membersLoading, setMembersLoading] = useState(false);
  const [users, setUsers] = useState<ActiveUserOption[]>([]);
  const [usersError, setUsersError] = useState('');
  const [usersAttempt, setUsersAttempt] = useState(0);
  const [addUserId, setAddUserId] = useState('');
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    setUsersError('');
    void apiRequest<ActiveUserOption[]>('/api/users', { signal: controller.signal })
      .then((list) => {
        if (!active || controller.signal.aborted) return;
        setUsers(Array.isArray(list) ? list : []);
      })
      .catch((err: unknown) => {
        if (!active || controller.signal.aborted || (err as { name?: string })?.name === 'AbortError') return;
        setUsers([]);
        setUsersError(err instanceof Error ? err.message : (zh ? '用户列表加载失败' : 'Failed to load users'));
      });
    return () => { active = false; controller.abort(); };
  }, [usersAttempt, zh]);

  useEffect(() => {
    if (!selectedId) {
      setMembers([]);
      setMembersLoading(false);
      return;
    }
    let active = true;
    setMembersLoading(true);
    setError('');
    void getTicketAssignmentGroupMembers(selectedId)
      .then((list) => { if (active) setMembers(list); })
      .catch((err: unknown) => {
        if (active) {
          setMembers([]);
          setError(err instanceof Error ? err.message : (zh ? '加载成员失败' : 'Failed to load members'));
        }
      })
      .finally(() => { if (active) setMembersLoading(false); });
    return () => { active = false; };
  }, [selectedId, zh]);

  const selectGroup = (group: AssignmentGroup) => {
    setSelectedId(group.id);
    setName(group.name);
    setDescription(group.description || '');
    setAddUserId('');
    setError('');
  };

  const startNew = () => {
    setSelectedId('');
    setName('');
    setDescription('');
    setMembers([]);
    setAddUserId('');
    setError('');
  };

  const saveGroup = async () => {
    if (busy || busyRef.current) return;
    const trimmed = name.trim();
    if (!trimmed) {
      setError(zh ? '请填写责任组名称。' : 'Group name is required.');
      return;
    }
    busyRef.current = true;
    setBusy(true);
    setError('');
    try {
      if (selectedId) {
        await updateTicketAssignmentGroup(selectedId, { name: trimmed, description: description.trim() });
      } else {
        const created = await createTicketAssignmentGroup({ name: trimmed, description: description.trim() });
        setSelectedId(created.id);
      }
      onChanged();
      showToast(zh ? '责任组已保存' : 'Group saved', 'success');
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };

  const deleteGroup = async () => {
    if (!selectedId || busy || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError('');
    try {
      await deleteTicketAssignmentGroup(selectedId);
      const next = groups.find((g) => g.id !== selectedId);
      if (next) selectGroup(next);
      else startNew();
      onChanged();
      showToast(zh ? '责任组已删除' : 'Group deleted', 'success');
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };

  const addMember = async () => {
    const targetGroupId = selectedId;
    if (!targetGroupId || !addUserId || busy || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError('');
    try {
      await addTicketAssignmentGroupMember(targetGroupId, addUserId);
      setAddUserId('');
      const nextMembers = await getTicketAssignmentGroupMembers(targetGroupId);
      if (selectedId === targetGroupId) setMembers(nextMembers);
      onChanged();
      showToast(zh ? '成员已添加' : 'Member added', 'success');
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };

  const removeMember = async (userId: string) => {
    const targetGroupId = selectedId;
    if (!targetGroupId || !userId || busy || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError('');
    try {
      await removeTicketAssignmentGroupMember(targetGroupId, userId);
      const nextMembers = await getTicketAssignmentGroupMembers(targetGroupId);
      if (selectedId === targetGroupId) setMembers(nextMembers);
      onChanged();
      showToast(zh ? '成员已移除' : 'Member removed', 'success');
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };

  const candidateUsers = useMemo(() => {
    const memberIds = new Set(members.map(memberUserId));
    return users.filter((u) => (!u.status || u.status.toLowerCase() === 'active') && !memberIds.has(u.id));
  }, [members, users]);

  return (
    <TicketDialog
      title={zh ? '业务责任组管理' : 'Business assignment groups'}
      description={zh ? '在此直接维护业务流程各节点所需的责任组与处理人员，无需跳转到其他模块。' : 'Manage workflow assignment groups and members directly inside Business Operations.'}
      onClose={onClose}
      closeDisabled={busy}
      language={language}
      widthClassName="max-w-3xl"
      className={BUSINESS_DIALOG_CLASS}
      bodyClassName="space-y-4"
      actions={<ActionButton onClick={onClose} disabled={busy}>{zh ? '完成' : 'Done'}</ActionButton>}
    >
      <div className="grid grid-cols-1 gap-4 md:grid-cols-[220px_minmax(0,1fr)]">
        <div className="space-y-2 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface-muted)]/30 p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-semibold text-[var(--ui-fg)]">{zh ? `责任组 (${groups.length})` : `Groups (${groups.length})`}</span>
            <ActionButton size="sm" icon={Plus} className="min-h-[44px] md:min-h-0" disabled={busy} onClick={startNew}>{zh ? '新建' : 'New'}</ActionButton>
          </div>
          {groups.length === 0 ? (
            <p className="py-6 text-center text-xs text-[var(--ui-fg-muted)]">{zh ? '暂无责任组，点击“新建”创建' : 'No groups yet'}</p>
          ) : (
            <ul className="flex max-h-72 gap-1.5 overflow-x-auto pb-1 md:block md:space-y-1 md:overflow-x-visible md:overflow-y-auto md:pb-0">
              {groups.map((g) => (
                <li key={g.id} className="shrink-0 md:shrink">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => selectGroup(g)}
                    className={`flex min-h-[44px] items-center justify-between gap-2 whitespace-nowrap rounded-md px-3 py-2 text-left text-xs transition md:min-h-0 md:w-full md:px-2.5 ${
                      selectedId === g.id
                        ? 'bg-[var(--ui-accent-subtle)] font-semibold text-[var(--ui-accent)]'
                        : 'text-[var(--ui-fg)] hover:bg-[var(--ui-surface)]'
                    }`}
                  >
                    <span className="truncate">{g.name}</span>
                    <span className="shrink-0 rounded bg-[var(--ui-surface)] px-1.5 py-0.5 text-[11px] tabular-nums text-[var(--ui-fg-muted)]">
                      {g.member_count}{zh ? '人' : ''}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className="space-y-4 rounded-lg border border-[var(--ui-border)] p-4">
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h4 className="text-xs font-semibold text-[var(--ui-fg)]">
                {selectedId ? (zh ? '编辑责任组信息' : 'Edit group') : (zh ? '新建责任组' : 'New group')}
              </h4>
              {selectedId && (
                <ActionButton size="sm" variant="danger" icon={Trash2} disabled={busy} onClick={() => void deleteGroup()}>
                  {zh ? '删除' : 'Delete'}
                </ActionButton>
              )}
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <TextField
                label={zh ? '责任组名称' : 'Group name'}
                value={name}
                placeholder={zh ? '例如：网络勘察组 / 工程施工组' : 'e.g. Network Provisioning'}
                disabled={busy}
                onChange={setName}
              />
              <TextField
                label={zh ? '职责说明（选填）' : 'Description (optional)'}
                value={description}
                placeholder={zh ? '负责专线资源评估与配置' : 'Optional description'}
                disabled={busy}
                onChange={setDescription}
              />
            </div>
            <div className="flex justify-end">
              <ActionButton variant="primary" size="sm" disabled={busy || !name.trim()} onClick={() => void saveGroup()}>
                {selectedId ? (zh ? '保存修改' : 'Save changes') : (zh ? '创建责任组' : 'Create group')}
              </ActionButton>
            </div>
          </div>
          {selectedId ? (
            <div className="space-y-3 border-t border-[var(--ui-border)] pt-3">
              <div className="flex items-center justify-between">
                <h4 className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--ui-fg)]">
                  <UserPlus size={13} aria-hidden="true" />
                  {zh ? `组成员（${members.length}）` : `Members (${members.length})`}
                </h4>
              </div>
              <div className="flex flex-col items-stretch gap-2 sm:flex-row sm:items-end">
                <div className="min-w-0 flex-1">
                  <SelectField
                    label={zh ? '选择人员加入该组' : 'Add active user'}
                    value={addUserId}
                    language={zh ? 'zh' : 'en'}
                    disabled={busy}
                    placeholder={zh ? '请选择在职账号' : 'Select active user'}
                    options={candidateUsers.map((u) => ({ value: u.id, label: u.display_name && u.display_name !== u.username ? `${u.display_name} (${u.username})` : u.username }))}
                    onChange={setAddUserId}
                  />
                </div>
                <ActionButton variant="primary" icon={Plus} className="min-h-[44px] sm:min-h-0" disabled={busy || !addUserId} onClick={() => void addMember()}>
                  {zh ? '添加' : 'Add'}
                </ActionButton>
              </div>
              {usersError && (
                <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[var(--ui-danger)] bg-[var(--ui-danger-subtle)] px-3 py-2 text-xs text-[var(--ui-danger)]">
                  <span>{zh ? `可选人员加载失败：${usersError}` : `Failed to load users: ${usersError}`}</span>
                  <ActionButton size="sm" onClick={() => setUsersAttempt((v) => v + 1)}>{zh ? '重试' : 'Retry'}</ActionButton>
                </div>
              )}
              {membersLoading ? (
                <p className="py-4 text-center text-xs text-[var(--ui-fg-muted)]">{zh ? '正在加载成员…' : 'Loading members…'}</p>
              ) : members.length === 0 ? (
                <p className="rounded-md bg-[var(--ui-warning-subtle)]/60 px-3 py-2 text-xs text-[var(--ui-warning)]">
                  {zh ? '该组暂无成员；请至少添加 1 名处理人员，发布流程时才能选用。' : 'Add at least one active member before assigning this group to a workflow.'}
                </p>
              ) : (
                <ul className="max-h-48 divide-y divide-[var(--ui-border)] overflow-y-auto rounded-md border border-[var(--ui-border)]">
                  {members.map((m, idx) => {
                    const uid = memberUserId(m);
                    return (
                      <li key={uid || m.username || idx} className="flex items-center justify-between gap-2 px-3 py-2 text-xs">
                        <span className="truncate font-medium text-[var(--ui-fg)]">
                          {m.display_name || m.username}
                          {m.display_name && m.display_name !== m.username && (
                            <span className="ml-1.5 font-normal text-[var(--ui-fg-muted)]">{m.username}</span>
                          )}
                        </span>
                        <ActionIconButton
                          icon={X}
                          variant="danger"
                          disabled={busy || !uid}
                          label={`${zh ? '移除成员' : 'Remove'} ${m.username}`}
                          onClick={() => void removeMember(uid)}
                        />
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
          ) : (
            <p className="border-t border-[var(--ui-border)] pt-3 text-xs text-[var(--ui-fg-muted)]">
              {zh ? '先填写名称并点击“创建责任组”，即可继续为该组添加处理人员。' : 'Create the group first, then add members here.'}
            </p>
          )}
          {error && <InlineError message={error} />}
        </div>
      </div>
    </TicketDialog>
  );
};

export default BusinessSettingsPage;

