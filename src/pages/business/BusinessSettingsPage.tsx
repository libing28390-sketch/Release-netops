/** Administrator: open the sales entry and publish the resource-check / activation workflows. */
import React, { useCallback, useEffect, useState } from 'react';
import { GitBranch, Power, RefreshCw, Settings2, Users } from 'lucide-react';
import { ApiError } from '../../api/http';
import { DataTable } from '../../components/DataTable';
import { ActionButton } from '../../components/ui/ActionIconButton';
import { SelectField, TextField } from '../../components/ui/FormField';
import { PageHeader } from '../../components/ui/PageHeader';
import { Panel, PanelHeader } from '../../components/ui/Panel';
import { StatusBadge } from '../../components/ui/StatusBadge';
import { TicketDialog } from '../../components/tickets/TicketUI';
import { businessApi, classifyFailure, errorCode, type AssignmentGroup, type BusinessKind, type LoadFailure, type TemplateStepRow, type WorkflowTemplateRow } from './api';
import { FailureState, InlineError, LoadingState, Notice, PageShell } from './components';
import { formatDateTime, resultFieldLabel, stepLabel } from './labels';

interface Props {
  language: string;
  showToast: (message: string, type?: 'success' | 'error' | 'info') => void;
}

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

const BusinessSettingsPage: React.FC<Props> = ({ language, showToast }) => {
  const zh = language === 'zh';
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [templates, setTemplates] = useState<WorkflowTemplateRow[] | null>(null);
  const [groups, setGroups] = useState<AssignmentGroup[]>([]);
  const [failure, setFailure] = useState<LoadFailure | null>(null);
  const [editing, setEditing] = useState<BusinessKind | null>(null);
  const [toggling, setToggling] = useState(false);

  const load = useCallback(async () => {
    try {
      const [settings, tpl, grp] = await Promise.all([businessApi.settings(), businessApi.templates(), businessApi.groups()]);
      setEnabled(settings.enabled);
      setTemplates(tpl.items);
      setGroups(grp.items);
      setFailure(null);
    } catch (error) {
      setFailure(classifyFailure(error));
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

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

  return (
    <PageShell label={zh ? '流程配置' : 'Workflow settings'}>
      <PageHeader
        title={zh ? '业务流程配置' : 'Business workflow settings'}
        description={zh ? '先在工单中心建好责任组并加入成员，再为每个步骤选择责任组并发布流程，最后开放销售入口。' : 'Create groups, publish both workflows, then open the sales entry.'}
        actions={<ActionButton icon={RefreshCw} onClick={() => void load()}>{zh ? '刷新' : 'Refresh'}</ActionButton>}
      />
      {failure && <FailureState failure={failure} zh={zh} onRetry={() => void load()} />}
      {!failure && !templates && <LoadingState zh={zh} />}
      {templates && (
        <>
          <Panel aria-label={zh ? '销售入口' : 'Sales entry'}>
            <PanelHeader title={zh ? '销售入口' : 'Sales entry'}
              description={zh ? '关闭时，销售和业务人员账号只能看到“未开放”提示；管理员仍可配置和测试。' : 'When off, sales accounts see a “not enabled” notice.'}
              actions={(
                <div className="flex items-center gap-3">
                  <StatusBadge tone={enabled ? 'success' : 'neutral'} dot>{enabled ? (zh ? '已开放' : 'Enabled') : (zh ? '未开放' : 'Disabled')}</StatusBadge>
                  <ActionButton icon={Power} variant={enabled ? 'danger' : 'primary'} disabled={toggling || enabled === null || (!enabled && !ready)} onClick={() => void toggle()}>
                    {enabled ? (zh ? '关闭入口' : 'Disable') : (zh ? '开放入口' : 'Enable')}
                  </ActionButton>
                </div>
              )} />
            {!enabled && !ready && <div className="px-4 pb-4"><Notice>{zh ? '两套流程都发布后才能开放销售入口。' : 'Publish both workflows before enabling.'}</Notice></div>}
          </Panel>

          {(['resource_check', 'activation'] as BusinessKind[]).map((kind) => {
            const template = byKind(kind);
            return (
              <Panel key={kind} className="overflow-hidden" aria-label={KIND_LABEL[kind][zh ? 0 : 1]}>
                <PanelHeader
                  title={<span className="inline-flex items-center gap-2"><GitBranch size={15} aria-hidden="true" />{KIND_LABEL[kind][zh ? 0 : 1]}</span>}
                  description={template
                    ? (zh ? `当前版本 v${template.current_version} · ${template.published_by || ''} 发布于 ${formatDateTime(template.published_at)}。重新发布只影响新提交的单据。` : `Version ${template.current_version}. Republishing affects new requests only.`)
                    : (zh ? '尚未发布：销售提交时会提示“流程未发布”。' : 'Not published yet.')}
                  actions={<ActionButton variant={template ? 'default' : 'primary'} icon={Settings2} onClick={() => setEditing(kind)}>{template ? (zh ? '调整并重新发布' : 'Edit & republish') : (zh ? '配置并发布' : 'Configure & publish')}</ActionButton>}
                />
                {template && (
                  <div className="overflow-x-auto">
                    <DataTable unstyled className="nx-data-table min-w-[720px] text-[13px]">
                      <thead className="border-b border-[var(--ui-border)] bg-[var(--ui-surface-muted)]">
                        <tr className="text-xs text-[var(--ui-fg-muted)]">
                          <th className="px-4 py-2.5 text-left font-semibold">{zh ? '顺序' : '#'}</th>
                          <th className="px-4 py-2.5 text-left font-semibold">{zh ? '步骤' : 'Step'}</th>
                          <th className="px-4 py-2.5 text-left font-semibold">{zh ? '责任组' : 'Group'}</th>
                          <th className="px-4 py-2.5 text-left font-semibold">{zh ? '必填项' : 'Required'}</th>
                          <th className="px-4 py-2.5 text-left font-semibold">{zh ? '可退回到' : 'Returns to'}</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--ui-border)]">
                        {template.steps.map((step) => (
                          <tr key={step.step_key}>
                            <td className="px-4 py-2.5 tabular-nums">{step.ordinal}</td>
                            <td className="px-4 py-2.5 font-medium">{stepLabel(step.step_key, zh)}</td>
                            <td className="px-4 py-2.5">{step.group_name || step.group_id} <span className="text-xs text-[var(--ui-fg-muted)]">{zh ? `· ${step.member_count ?? 0} 人` : `· ${step.member_count ?? 0}`}</span></td>
                            <td className="px-4 py-2.5 text-xs">{step.required_fields.length ? step.required_fields.map((f) => resultFieldLabel(f, zh)).join('、') : '—'}</td>
                            <td className="px-4 py-2.5 text-xs">{step.allowed_return_step ? stepLabel(step.allowed_return_step, zh) : (zh ? '申请人' : 'Requester')}</td>
                          </tr>
                        ))}
                      </tbody>
                    </DataTable>
                  </div>
                )}
              </Panel>
            );
          })}
        </>
      )}
      {editing && templates && (
        <PublishDialog kind={editing} current={byKind(editing)} groups={groups} language={language} onClose={() => setEditing(null)}
          onPublished={(version) => { setEditing(null); showToast(zh ? `已发布 v${version}` : `Published v${version}`, 'success'); void load(); }} />
      )}
    </PageShell>
  );
};

const PublishDialog: React.FC<{
  kind: BusinessKind; current: WorkflowTemplateRow | null; groups: AssignmentGroup[]; language: string;
  onClose: () => void; onPublished: (version: number) => void;
}> = ({ kind, current, groups, language, onClose, onPublished }) => {
  const zh = language === 'zh';
  const base = DEFAULT_TEMPLATES[kind];
  const [name, setName] = useState(current?.name || base.name);
  const [steps, setSteps] = useState<StepDraft[]>(() => base.steps.map((step) => {
    const existing = current?.steps.find((s) => s.step_key === step.step_key);
    return { ...step, group_id: existing?.group_id || '', due_minutes: existing?.due_minutes ?? null };
  }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const usable = groups.filter((g) => g.member_count > 0);
  const options = groups.map((g) => ({ value: g.id, label: `${g.name}（${g.member_count} ${zh ? '人' : 'members'}）` }));

  const publish = async () => {
    if (steps.some((s) => !s.group_id)) { setError(zh ? '每个步骤都要选择责任组。' : 'Choose a group for every step.'); return; }
    setBusy(true);
    setError('');
    try {
      const result = await businessApi.publishTemplate({ template_key: base.template_key, name: name.trim() || base.name, business_kind: kind, steps });
      onPublished(result.version);
    } catch (exc) {
      setError(errorCode(exc) === 'TEMPLATE_GROUP'
        ? (zh ? '所选责任组必须属于本租户且至少有一名在职成员。' : 'Each group needs at least one active member.')
        : exc instanceof ApiError ? exc.message : String(exc));
    } finally {
      setBusy(false);
    }
  };

  return (
    <TicketDialog title={zh ? `配置${KIND_LABEL[kind][0]}` : `Configure ${KIND_LABEL[kind][1]}`}
      description={zh ? '步骤顺序固定；为每一步选择负责的责任组。发布后形成新版本，进行中的单据仍按原版本流转。' : 'Steps are fixed; choose the group per step.'}
      onClose={onClose} closeDisabled={busy} language={language} widthClassName="max-w-2xl" bodyClassName="space-y-4"
      actions={<><ActionButton onClick={onClose} disabled={busy}>{zh ? '取消' : 'Cancel'}</ActionButton><ActionButton variant="primary" disabled={busy} onClick={() => void publish()}>{zh ? '发布' : 'Publish'}</ActionButton></>}>
      <TextField label={zh ? '流程名称' : 'Name'} value={name} onChange={setName} disabled={busy} />
      {usable.length === 0 && <Notice>{zh ? '还没有带成员的责任组：请先到“工单管理 → 故障与服务 → 责任组”新建，并把相应人员加入。' : 'Create assignment groups with members first.'}</Notice>}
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
            <TextField label={zh ? '时限（分钟）' : 'Due (min)'} type="number" min={1} value={step.due_minutes ? String(step.due_minutes) : ''} disabled={busy}
              onChange={(value) => setSteps((all) => all.map((s, i) => (i === index ? { ...s, due_minutes: value ? Number(value) : null } : s)))} />
          </li>
        ))}
      </ol>
      <p className="flex items-center gap-1.5 text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]"><Users size={12} aria-hidden="true" />{zh ? '职责分离：同一人不能处理同一单据的多个审核步骤，申请人也不能审核自己的单据。' : 'Separation of duties is enforced by the server.'}</p>
      {error && <InlineError message={error} />}
    </TicketDialog>
  );
};

export default BusinessSettingsPage;
