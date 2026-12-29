import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { authHeaders as sharedAuthHeaders } from '../../api/http';
import { useNavigate, useLocation } from 'react-router-dom';
import { ClipboardList, CheckCircle2, AlertTriangle, X, Zap, XCircle, Trash2 } from 'lucide-react';
import { AnimatePresence } from 'motion/react';
import PageHero from '../../components/PageHero';
import type { User as UserOption, SessionUser, ConfigTemplate } from '../../types';
import type { ChangeOrder as IChangeOrder, ScenarioTemplate, Summary, PlatformMeta, ResultReviewAction } from './types';
import { ChangeOrderList } from './components/ChangeOrderList';
import { ChangeOrderDetail } from './components/ChangeOrderDetail';
import type { ControlSheetUploadResult } from './components/ControlSheetPanel';
import { ChangeOrderEditor } from './components/ChangeOrderEditor';
import { TerminalExecution } from './components/TerminalExecution';
import { useEscapeClose } from '../../hooks/useEscapeClose';
import { TicketDialog, ticketInputClass } from '../../components/tickets/TicketUI';
import { TicketReviewerDialog } from '../../components/tickets/TicketReviewerDialog';
import { ActionButton } from '../../components/ui/ActionIconButton';
import ToastNotification from '../../components/ToastNotification';
import { PasswordInputField } from '../../components/ui/PasswordInputField';
import {
  STATUS_META, PRIORITY_META, RISK_META, ORDER_TYPE_META, EMPTY_FORM, DEFAULT_PAGE_SIZE,
  toConfigTemplateScenarioId, fromConfigTemplateScenarioId, isConfigTemplateScenarioId,
} from './constants';
import {
  clampChangeOrderPage, localDateTimeInputToIso, getFinalApproverCandidates, getInitialReviewerCandidates,
  formatChangeOrderApiMessage, getMissingChangeOrderControlSheetFields, isCommandTemplateSnapshot, fmtDate,
  inferVariableMeta, scenarioTemplateVariables, resolveChangeTemplateId, buildLocalTemplatePreview,
  canCurrentUserImplement, getAssignedImplementer, getResultReviewer, getResultReviewActions,
  getVerificationReadiness, getBusinessConfirmer, buildChangeOrderRollbackFields, getImplementerConflictRole,
  resolveChangeOrderRollbackPlan, getChangeOrderExecutionAuthRole, hasOrderExecutionRequestBeenSent,
  isChangeOrderRequester, isChangeOrderInitialReviewer, isChangeOrderFinalApprover,
} from './helpers';
import { synchronizeControlSheetMirrors } from './controlSheetSync';
import type { AssignmentRequest, ChangeOrderMutationResult, VerificationRequest } from './components/ChangeOrderWorkflowPanels';

const FEATURE_CONTROL_SHEET = true;
type ChangeOrderRequestError = 'permission' | 'load';
type ViewTab = 'all' | 'group_todo' | 'my_todo' | 'my_focus' | 'my_participated' | 'my_drafts';

const TOAST_ZH_MAP: Record<string, string> = {
  'Requester cannot review/approve own change order': '申请人不能审核或审批自己的变更工单',
  'Only Administrator can finalize approval for change orders': '只有管理员角色的用户才能执行最终审批',
  'Only Administrator can reject in final review stage': '只有管理员角色的用户才能在终审阶段驳回工单',
  'Only the assigned initial reviewer can process this change order': '只有被指定的初审人才能处理此工单的初审',
  'Only users in the initial review group can process this change order': '只有初审组成员或管理员才能处理此工单的初审',
  'Initial reviewer must be an Administrator': '初审人必须是管理员',
  'Selected user is not in the initial review group': '所选初审人不在初审组，请检查用户的工单职责组配置',
  'Only the assigned final approver can process this change order': '只有被指定的终审人才能处理此工单的终审',
  'Only users in the final approval group can process this change order': '只有终审组成员或管理员才能处理此工单的终审',
  'Selected user is not in the final approval group': '所选终审人不在终审组，请检查用户的工单职责组配置',
  'Change order not found': '未找到变更工单',
  Forbidden: '拒绝访问',
};

const VIEW_META: Record<ViewTab, [string, string, string, string]> = {
  all: ['全部变更单', 'All change orders', '查看所有变更工单的生命周期', 'Browse the full change order lifecycle'],
  my_todo: ['个人待办', 'My Todo', '需要你处理的变更工单', 'Change orders awaiting your action'],
  group_todo: ['组内待办', 'Group Todo', '你所在职责组的待办事项', 'Pending items for your duty groups'],
  my_participated: ['我参与的', 'My Participated', '曾参与审批或执行的工单', 'Orders you have reviewed or executed'],
  my_focus: ['我的关注', 'My Focus', '你标记关注的重要工单', 'Orders you have bookmarked'],
  my_drafts: ['草稿箱', 'Drafts', '尚未提交的工单草稿', 'Pending change order drafts'],
};

const executionRequestKey = (order: IChangeOrder): string => {
  const d = order.result_detail || {};
  return `${order.id}:${String(d.execution_token_id || d.approval_snapshot_hash || '')}:${String(d.approval_snapshot_version || '')}`;
};

const extractControlSheetForm = (order: IChangeOrder) => {
  const cs = order.control_sheet || {};
  return {
    change_time_start: cs.change_time?.start || '',
    change_time_end: cs.change_time?.end || '',
    implementer_id: cs.implementer?.id || '',
    implementer_username: cs.implementer?.username || '',
    co_reviewer_id: cs.co_reviewer?.id || '',
    co_reviewer_username: cs.co_reviewer?.username || '',
    business_confirmer_id: cs.business_confirmer?.id || cs.business_verifier?.id || cs.business_confirmer_id || cs.business_verifier_id || '',
    business_confirmer_username: cs.business_confirmer?.username || cs.business_verifier?.username || cs.business_confirmer_username || cs.business_verifier_username || '',
    device_ips: Array.isArray(cs.device_ips) ? cs.device_ips.join('\n') : (cs.device_ips || ''),
    pre_check: cs.pre_check || '',
    execution: cs.execution || '',
    post_verify: cs.post_verify || '',
    business_verify: cs.business_verify || '',
    rollback_plan: cs.rollback_plan || '',
  };
};

const groupUsersBySearch = (users: UserOption[], query: string, zh: boolean): Record<string, UserOption[]> => {
  const q = query.toLowerCase();
  const map: Record<string, UserOption[]> = {};
  users.forEach((u) => {
    const match = !q || u.username.toLowerCase().includes(q) || Boolean(u.display_name?.toLowerCase().includes(q))
      || Boolean(u.phone?.includes(query)) || Boolean(u.role?.toLowerCase().includes(q));
    if (!match) return;
    const g = u.group_name || (zh ? '无组别' : 'No Group');
    (map[g] ||= []).push(u);
  });
  return map;
};

const triggerBlobDownload = (blob: Blob, filename: string) => {
  const url = URL.createObjectURL(blob);
  const link = Object.assign(document.createElement('a'), { href: url, download: filename });
  link.style.display = 'none';
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
};

const sameCheck = (cmds: string[]) => ({ pre_check: cmds, post_check: cmds });

const getDefaultPrePostCheck = (platformKey: string, category?: string, name?: string): { pre_check: string[]; post_check: string[] } => {
  const plat = (platformKey || '').toLowerCase();
  const cat = (category || '').toLowerCase();
  const nm = (name || '').toLowerCase();
  const isRoute = cat === 'routing' || /bgp|ospf|route/.test(nm);
  const isSec = cat === 'security' || /acl|ssh|aaa|tacacs/.test(nm);
  const isSwitch = cat === 'switching' || nm.includes('vlan');
  const isMgmt = cat === 'management' || /snmp|ntp/.test(nm);
  if (plat.includes('cisco') || plat.includes('arista')) {
    const isArista = plat.includes('arista');
    if (isRoute) return sameCheck(nm.includes('bgp') ? ['show ip bgp summary', 'show ip route'] : nm.includes('ospf') ? ['show ip ospf neighbor', 'show ip route'] : ['show ip route']);
    if (isSec) {
      if (isArista) return sameCheck(['show ip access-lists']);
      if (nm.includes('acl')) return sameCheck(['show ip access-lists']);
      if (/ssh|aaa|tacacs/.test(nm)) return { pre_check: ['show run | include ssh', 'show run | include aaa'], post_check: ['show ssh', 'show run | include ssh'] };
      return sameCheck(['show running-config']);
    }
    if (isSwitch) return sameCheck(isArista ? ['show vlan'] : ['show vlan brief', 'show interfaces status']);
    if (isMgmt) return sameCheck([nm.includes('snmp') ? 'show snmp' : 'show ntp status']);
    return { pre_check: ['show version', 'show running-config | include interface'], post_check: ['show running-config | include interface', 'show interfaces status'] };
  }
  if (plat.includes('huawei') || plat.includes('h3c')) {
    if (isRoute) return sameCheck(nm.includes('bgp') ? ['display bgp peer', 'display ip routing-table'] : nm.includes('ospf') ? ['display ospf peer brief', 'display ip routing-table'] : ['display ip routing-table']);
    if (isSec) return sameCheck([nm.includes('acl') ? 'display acl all' : /ssh|aaa|tacacs/.test(nm) ? 'display local-user' : 'display current-configuration']);
    if (isSwitch) return sameCheck(['display vlan']);
    if (isMgmt) return sameCheck([nm.includes('snmp') ? 'display snmp-agent sys-info' : 'display ntp-service status']);
    return { pre_check: ['display version', 'display current-configuration | include interface'], post_check: ['display current-configuration | include interface', 'display interface'] };
  }
  if (plat.includes('juniper')) {
    if (isRoute) return sameCheck(nm.includes('bgp') ? ['show bgp summary', 'show route'] : nm.includes('ospf') ? ['show ospf neighbor', 'show route'] : ['show route']);
    if (isSec) return sameCheck([/acl|filter/.test(nm) ? 'show firewall' : 'show system services']);
    if (isSwitch) return sameCheck(['show vlans']);
    if (isMgmt) return sameCheck([nm.includes('snmp') ? 'show snmp mib' : 'show ntp status']);
    return { pre_check: ['show version', 'show configuration | display set | grep interface'], post_check: ['show configuration | display set | grep interface', 'show interfaces'] };
  }
  return { pre_check: [], post_check: [] };
};

const buildScenarioOptions = (
  configTemplates: ConfigTemplate[],
  scenarios: ScenarioTemplate[],
  platforms: Record<string, PlatformMeta>,
  zh: boolean,
): ScenarioTemplate[] => {
  const groups: Record<string, ConfigTemplate[]> = {};
  (configTemplates || []).forEach((tpl) => { if (tpl?.id && tpl.name) (groups[tpl.name.trim()] ||= []).push(tpl); });
  const fallbackPlatforms = ['cisco_ios', 'huawei_vrp', 'h3c_comware', 'linux'];
  const allPlatformKeys = Object.keys(platforms);
  const configTemplateItems = Object.entries(groups).map(([name, tpls]) => {
    const allPlatforms: string[] = [];
    const phases: Record<string, Partial<any>> = {};
    const variablesMap = new Map<string, any>();
    tpls.forEach((tpl) => {
      const matched = Object.entries(platforms).filter(([, m]) => !tpl.vendor || (m as PlatformMeta)?.vendor === tpl.vendor).map(([k]) => k);
      const supported = matched.length > 0 ? matched : (allPlatformKeys.length > 0 ? allPlatformKeys : fallbackPlatforms);
      supported.forEach((pk) => {
        if (!allPlatforms.includes(pk)) allPlatforms.push(pk);
        const { pre_check, post_check } = getDefaultPrePostCheck(pk, tpl.category, tpl.name);
        phases[pk] = { pre_check, execute: tpl.content ? [tpl.content] : [], post_check, rollback: tpl.rollback ? [tpl.rollback] : [] };
      });
      [...new Set([...(tpl.content || '').matchAll(/\{\{\s*([\w.-]+)(?:\s*\|\s*[^}]+)?\s*\}\}/g)].map((m) => m[1]))].forEach((key) => {
        if (!variablesMap.has(key)) variablesMap.set(key, { key, label: key, label_zh: key, ...inferVariableMeta(key) });
      });
    });
    const first = tpls[0];
    return {
      id: toConfigTemplateScenarioId(first.id), source_kind: 'config_template' as const, source_template_id: first.id,
      name, name_zh: name, description: first.category || '', description_zh: first.category || '',
      category: first.category, icon: '📄', risk: 'medium', supported_platforms: allPlatforms,
      default_platform: allPlatforms[0] || '', variables: Array.from(variablesMap.values()), platform_phases: phases, templates: tpls,
    } as ScenarioTemplate;
  });
  return [...(scenarios || []), ...configTemplateItems].sort((a, b) => (zh ? (a.name_zh || a.name) : a.name).localeCompare(zh ? (b.name_zh || b.name) : b.name));
};

const isStatusCompatibleWithView = (status: string, view: ViewTab): boolean => {
  if (!status) return true;
  if (view === 'my_drafts') return false;
  if (view === 'group_todo') return status === 'initial_review' || status === 'final_review';
  if (view === 'my_todo') return !['completed', 'rolled_back', 'cancelled'].includes(status);
  return true;
};

interface Props {
  language: string;
  t: (key: string) => string;
  users: UserOption[];
  scenarios: ScenarioTemplate[];
  configTemplates: ConfigTemplate[];
  platforms: Record<string, PlatformMeta>;
  currentUser: SessionUser;
  initialView?: ViewTab | 'create';
  findMatchingPlatform: (devicePlatform: string, platforms: string[] | Record<string, any>) => string | undefined;
}

const ChangeOrderComponent: React.FC<Props> = ({language, scenarios, configTemplates, platforms, currentUser, initialView, findMatchingPlatform,}) => {
  const zh = language === 'zh';
  const L = useCallback((a: string, b: string) => (zh ? a : b), [zh]);
  const isCreateView = initialView === 'create';
  const navigate = useNavigate();
  const location = useLocation();
  const queryParams = useMemo(() => new URLSearchParams(location.search), [location.search]);
  const incidentIdFromQuery = queryParams.get('incident_id') || '';
  const incidentTicketIdFromQuery = queryParams.get('incident_ticket_id') || '';
  const orderIdFromQuery = queryParams.get('order_id') || '';
  const [orders, setOrders] = useState<IChangeOrder[]>([]);
  const [assignmentUsers, setAssignmentUsers] = useState<UserOption[]>([]);
  const [total, setTotal] = useState(0);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [loading, setLoading] = useState(false);
  const [listError, setListError] = useState<ChangeOrderRequestError | null>(null);
  const orderListRequestSequence = useRef(0);
  const orderListRequestController = useRef<AbortController | null>(null);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [priorityFilter, setPriorityFilter] = useState('');
  const [requesterFilter, setRequesterFilter] = useState('');
  const [assigneeFilter, setAssigneeFilter] = useState('');
  const [bookmarkFilter, setBookmarkFilter] = useState(false);
  const [showAdvancedSearch, setShowAdvancedSearch] = useState(false);
  const [orderTypeFilter, setOrderTypeFilter] = useState('');
  const [createdFrom, setCreatedFrom] = useState('');
  const [createdTo, setCreatedTo] = useState('');
  const [completedFrom, setCompletedFrom] = useState('');
  const [completedTo, setCompletedTo] = useState('');
  const [scheduledFrom, setScheduledFrom] = useState('');
  const [scheduledTo, setScheduledTo] = useState('');
  const [viewTab, setViewTab] = useState<ViewTab>(initialView && initialView !== 'create' ? initialView : 'all');
  const [myTodoSubTab, setMyTodoSubTab] = useState<'review' | 'implement' | 'modify'>('review');
  const [bookmarkedIds, setBookmarkedIds] = useState<Set<string>>(new Set());
  const [selectedOrder, setSelectedOrder] = useState<IChangeOrder | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<ChangeOrderRequestError | null>(null);
  const detailRequestSequence = useRef(0);
  const detailInFlightOrderIdRef = useRef<string | null>(null);
  const locationRef = useRef({ pathname: location.pathname, search: location.search });
  locationRef.current = { pathname: location.pathname, search: location.search };
  const syncOrderIdQuery = useCallback((orderId: string | null) => {
    const { pathname, search: currentSearch } = locationRef.current;
    const next = new URLSearchParams(currentSearch);
    const existing = next.get('order_id');
    if (orderId) {
      if (existing === orderId) return;
      next.set('order_id', orderId);
    } else {
      if (!existing) return;
      next.delete('order_id');
    }
    const nextSearch = next.toString();
    navigate({ pathname, search: nextSearch ? `?${nextSearch}` : '' }, { replace: true });
  }, [navigate]);
  const [timeline, setTimeline] = useState<any[]>([]);
  const [timelineLoading, setTimelineLoading] = useState(false);
  const timelineRequestSequence = useRef(0);
  const closeDetail = useCallback(() => {
    detailRequestSequence.current += 1;
    detailInFlightOrderIdRef.current = null;
    timelineRequestSequence.current += 1;
    setDetailLoading(false); setDetailError(null); setTimelineLoading(false);
    setSelectedOrder(null); setTimeline([]);
    syncOrderIdQuery(null);
  }, [syncOrderIdQuery]);
  const [actionPrompt, setActionPrompt] = useState<{ title: string; placeholder: string; value: string; required: boolean; sensitive?: boolean; onConfirm: (val: string) => void } | null>(null);
  const [executeModal, setExecuteModal] = useState<{ order: IChangeOrder; phase: 'confirm' | 'running' | 'done'; output: string; error: string; success: boolean; requestSent?: boolean } | null>(null);
  const [sentExecutionRequestKeys, setSentExecutionRequestKeys] = useState<Set<string>>(() => new Set());
  const [finalApproverPrompt, setFinalApproverPrompt] = useState<{ onConfirm: (id: string) => void } | null>(null);
  const [finalApproverSearch, setFinalApproverSearch] = useState('');
  const [tempSelectedFinalApprover, setTempSelectedFinalApprover] = useState('');
  const [initialApproverPrompt, setInitialApproverPrompt] = useState<{ onConfirm: (id: string) => void } | null>(null);
  const [initialApproverSearch, setInitialApproverSearch] = useState('');
  const [tempSelectedInitialApprover, setTempSelectedInitialApprover] = useState('');
  const [showCreateModal, setShowCreateModal] = useState(initialView === 'create');
  const [editingOrder, setEditingOrder] = useState<IChangeOrder | null>(null);
  const [form, setForm] = useState(() => ({ ...EMPTY_FORM }));
  const [saving, setSaving] = useState(false);
  const [commandMode, setCommandMode] = useState<'manual' | 'template'>('manual');
  const [selectedScenarioId, setSelectedScenarioId] = useState('');
  const [selectedScenarioPlatform, setSelectedScenarioPlatform] = useState('');
  const [templateVariables, setTemplateVariables] = useState<Record<string, string>>({});
  const [toast, setToast] = useState<{ msg: string; type: 'success' | 'error' } | null>(null);
  const toastTimerRef = useRef<number | null>(null);
  const prevInitialViewRef = useRef<ViewTab | 'create' | undefined>(initialView);
  const assignmentUsersLoadedForRef = useRef<string | null>(null);
  useEffect(() => {
    if (!search) {
      setDebouncedSearch('');
      return;
    }
    const timer = window.setTimeout(() => setDebouncedSearch(search), 300);
    return () => window.clearTimeout(timer);
  }, [search]);
  useEffect(() => {
    const viewChanged = prevInitialViewRef.current !== initialView;
    prevInitialViewRef.current = initialView;
    if (initialView && initialView !== 'create') {
      if (viewChanged) {
        setPage(1);
        setStatusFilter((current) => (isStatusCompatibleWithView(current, initialView) ? current : ''));
        closeDetail();
      }
      setViewTab(initialView);
    }
    if (initialView !== 'create') setShowCreateModal(false);
  }, [closeDetail, initialView]);
  useEffect(() => () => {
    if (toastTimerRef.current !== null) {
      window.clearTimeout(toastTimerRef.current);
      toastTimerRef.current = null;
    }
  }, []);
  const showToast = useCallback((msg: unknown, type: 'success' | 'error' = 'success') => {
    const safe = formatChangeOrderApiMessage(msg, language, L('操作失败，请稍后重试。', 'Request failed. Please try again.'));
    setToast({ msg: zh ? (TOAST_ZH_MAP[safe] || safe) : safe, type });
    if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => {
      toastTimerRef.current = null;
      setToast(null);
    }, type === 'error' ? 5000 : 3000);
  }, [L, language, zh]);
  const authHeaders = useCallback((withJson = false) => sharedAuthHeaders(withJson) as Record<string, string>, []);
  const resetTemplateComposer = useCallback(() => { setCommandMode('manual'); setSelectedScenarioId(''); setSelectedScenarioPlatform(''); setTemplateVariables({}); }, []);
  const editorVisible = isCreateView || showCreateModal;
  const needAssignmentUsers = showAdvancedSearch || editorVisible || Boolean(selectedOrder) || Boolean(initialApproverPrompt) || Boolean(finalApproverPrompt);
  useEffect(() => {
    const userIdKey = String(currentUser.id || '');
    if (assignmentUsersLoadedForRef.current !== null && assignmentUsersLoadedForRef.current !== userIdKey) {
      assignmentUsersLoadedForRef.current = null;
      setAssignmentUsers([]);
    }
    if (!needAssignmentUsers || assignmentUsersLoadedForRef.current === userIdKey) return;
    let active = true;
    let completed = false;
    assignmentUsersLoadedForRef.current = userIdKey;
    void (async () => {
      try {
        const res = await fetch('/api/change-orders/assignment-options', { headers: authHeaders() });
        if (!res.ok) return;
        const payload = await res.json();
        if (active && Array.isArray(payload?.data)) {
          setAssignmentUsers(payload.data);
          completed = true;
        }
      } catch {
        if (active) setAssignmentUsers([]);
      } finally {
        if (!completed && assignmentUsersLoadedForRef.current === userIdKey) assignmentUsersLoadedForRef.current = null;
      }
    })();
    return () => {
      active = false;
      if (!completed && assignmentUsersLoadedForRef.current === userIdKey) assignmentUsersLoadedForRef.current = null;
    };
  }, [authHeaders, currentUser.id, needAssignmentUsers]);
  const isDirty = useMemo(() => {
    if (!editorVisible) return false;
    if (editingOrder) {
      const bc = getBusinessConfirmer(editingOrder);
      return form.title !== editingOrder.title || form.description !== (editingOrder.description || '')
        || form.priority !== editingOrder.priority || form.order_type !== editingOrder.order_type
        || form.risk_level !== editingOrder.risk_level || form.target_devices.length !== (editingOrder.target_devices?.length || 0)
        || form.commands.length !== (editingOrder.commands?.length || 0) || form.rollback_plan !== (editingOrder.rollback_plan || '')
        || form.control_sheet.business_confirmer_id !== (bc.id || '') || form.control_sheet.business_confirmer_username !== (bc.username || '');
    }
    return form.title.trim() !== '' || form.description.trim() !== '' || Boolean(form.control_sheet.business_confirmer_id)
      || form.target_devices.length > 0 || form.commands.length > 0;
  }, [editorVisible, form, editingOrder]);
  useEffect(() => {
    const onUnload = (e: BeforeUnloadEvent) => { if (isDirty) { e.preventDefault(); e.returnValue = ''; } };
    window.addEventListener('beforeunload', onUnload);
    return () => window.removeEventListener('beforeunload', onUnload);
  }, [isDirty]);
  const resetEditorState = useCallback(() => { setEditingOrder(null); setForm({ ...EMPTY_FORM }); resetTemplateComposer(); }, [resetTemplateComposer]);
  const closeEditor = useCallback((forceClose = false) => {
    if (!forceClose && isDirty && !window.confirm(L('确认不保存吗？', 'Confirm not to save?'))) return;
    resetEditorState(); setShowCreateModal(false);
    if (isCreateView) navigate('/change-orders/all');
  }, [L, isCreateView, isDirty, navigate, resetEditorState]);
  const closeFinalApproverPrompt = useCallback(() => { setFinalApproverPrompt(null); setFinalApproverSearch(''); setTempSelectedFinalApprover(''); }, []);
  const closeInitialApproverPrompt = useCallback(() => { setInitialApproverPrompt(null); setInitialApproverSearch(''); setTempSelectedInitialApprover(''); }, []);
  useEscapeClose(editorVisible && !saving && !actionPrompt && !finalApproverPrompt && !initialApproverPrompt && !executeModal, () => closeEditor());
  useEffect(() => {
    const stateObj = location.state as any;
    if (!stateObj?.scenarioId) return;
    setSelectedScenarioId(stateObj.scenarioId);
    setCommandMode('template');
    if (stateObj.platform) setSelectedScenarioPlatform(stateObj.platform);
    if (stateObj.variables) setTemplateVariables(stateObj.variables);
    if (stateObj.targetDevices) setForm((f) => ({ ...f, target_devices: stateObj.targetDevices }));
    setShowCreateModal(true);
    window.history.replaceState({}, document.title);
  }, [location.state]);
  useEffect(() => {
    if (!isCreateView || !incidentIdFromQuery || editingOrder) return;
    let cancelled = false;
    void (async () => {
      try {
        const token = localStorage.getItem('netops_token');
        const headers = token ? { Authorization: `Bearer ${token}` } : {};
        const enc = encodeURIComponent(incidentIdFromQuery);
        const [detailRes, impactRes] = await Promise.all([
          fetch(`/api/monitoring/incidents/${enc}`, { headers }),
          fetch(`/api/monitoring/incidents/${enc}/impact`, { headers }),
        ]);
        if (cancelled || !detailRes.ok) return;
        const detail = await detailRes.json();
        const impact = impactRes.ok ? await impactRes.json() : null;
        const targetDevices = (Array.isArray(impact?.nodes) ? impact.nodes : []) .filter((n: any) => n?.impact_scope === 'affected')
          .map((n: any) => ({ hostname: n.hostname || n.id || '', ip_address: n.ip_address || '' }))
          .filter((d: any) => d.hostname || d.ip_address);
        setForm((cur) => ({
          ...cur, incident_id: incidentIdFromQuery,
          title: cur.title || `[${detail.incident_key || incidentIdFromQuery}] ${detail.title || 'Monitoring incident'}`,
          description: cur.description || detail.summary || '',
          target_devices: cur.target_devices.length > 0 ? cur.target_devices : targetDevices.length > 0 ? targetDevices
            : detail.ip_address || detail.hostname ? [{ hostname: detail.hostname || '', ip_address: detail.ip_address || '' }] : cur.target_devices,
        }));
      } catch { setForm((cur) => ({ ...cur, incident_id: incidentIdFromQuery })); }
    })();
    return () => { cancelled = true; };
  }, [editingOrder, incidentIdFromQuery, isCreateView]);
  const scenarioOptions = useMemo(() => {
    if (!editorVisible) return [];
    return buildScenarioOptions(configTemplates, scenarios, platforms, zh);
  }, [editorVisible, configTemplates, scenarios, platforms, zh]);
  const selectedScenario = useMemo(() => scenarioOptions.find((i) => i.id === selectedScenarioId) || null, [scenarioOptions, selectedScenarioId]);
  const selectedScenarioPlatforms = useMemo(() => {
    if (!selectedScenario) return [] as string[];
    const all = selectedScenario.supported_platforms?.length ? selectedScenario.supported_platforms : Object.keys(selectedScenario.platform_phases || {});
    const devPlats = [...new Set(form.target_devices.map((d: any) => d.platform).filter(Boolean))];
    if (devPlats.length > 0) {
      const filtered = all.filter((p) => devPlats.some((dp) => findMatchingPlatform(dp || '', [p])));
      if (filtered.length > 0) return filtered;
    }
    return all;
  }, [selectedScenario, form.target_devices, findMatchingPlatform]);
  const selectedScenarioVariables = useMemo(() => scenarioTemplateVariables(selectedScenario, () => platforms[selectedScenarioPlatform]?.vendor), [selectedScenario, selectedScenarioPlatform, platforms]);
  const resolvedTemplateId = useMemo(() => resolveChangeTemplateId(selectedScenarioId, selectedScenario, () => platforms[selectedScenarioPlatform]?.vendor, isConfigTemplateScenarioId, fromConfigTemplateScenarioId), [selectedScenarioId, selectedScenario, selectedScenarioPlatform, platforms]);
  const templateMissingRequired = useMemo(() => selectedScenarioVariables.filter((i) => i.required && !String(templateVariables[i.key] ?? '').trim()).map((i) => (zh ? i.label_zh || i.label || i.key : i.label || i.key)), [selectedScenarioVariables, templateVariables, zh]);
  const effectivePreview = useMemo(() => buildLocalTemplatePreview(selectedScenario, selectedScenarioPlatform || selectedScenarioPlatforms[0] || '', templateVariables), [selectedScenarioPlatform, selectedScenarioPlatforms, selectedScenario, templateVariables]);
  const fetchOrders = useCallback(async () => {
    orderListRequestController.current?.abort();
    const controller = new AbortController();
    orderListRequestController.current = controller;
    const reqSeq = ++orderListRequestSequence.current;
    let requestError: ChangeOrderRequestError = 'load';
    setLoading(true); setListError(null);
    try {
      const params = new URLSearchParams({ page: String(page), page_size: String(pageSize), mode: 'summary' });
      const strParams: Array<[string, string]> = [
        ['search', debouncedSearch], ['status', statusFilter], ['priority', priorityFilter],
        ['requester', requesterFilter], ['assignee', assigneeFilter], ['order_type', orderTypeFilter],
      ];
      strParams.forEach(([k, v]) => { if (v) params.set(k, v); });
      const dateParams: Array<[string, string]> = [
        ['created_from', createdFrom], ['created_to', createdTo], ['completed_from', completedFrom],
        ['completed_to', completedTo],
      ];
      dateParams.forEach(([k, v]) => { if (v) params.set(k, localDateTimeInputToIso(v)); });
      if (scheduledFrom) params.set('scheduled_from', scheduledFrom);
      if (scheduledTo) params.set('scheduled_to', scheduledTo);
      if (bookmarkFilter && currentUser.id) params.set('bookmarked', String(currentUser.id));
      if (viewTab === 'my_todo' && currentUser.username) params.set('my_todo', currentUser.username);
      else if (viewTab === 'group_todo') {
        params.set('group_todo', Array.isArray(currentUser.change_groups) && currentUser.change_groups.length > 0 ? currentUser.change_groups.join(',') : '__none__');
      }
      else if (viewTab === 'my_focus' && currentUser.id) params.set('bookmarked', String(currentUser.id));
      else if (viewTab === 'my_participated' && currentUser.username) params.set('my_participated', currentUser.username);
      else if (viewTab === 'my_drafts' && currentUser.username) params.set('my_drafts', currentUser.username);
      const resp = await fetch(`/api/change-orders?${params}`, { headers: authHeaders(), signal: controller.signal });
      if (!resp.ok) { if (resp.status === 401 || resp.status === 403) requestError = 'permission'; throw new Error('Failed to load change orders'); }
      const data = await resp.json();
      if (reqSeq !== orderListRequestSequence.current) return;
      if (data.success) { setOrders(data.data); setTotal(data.total); } else setListError(requestError);
    } catch {
      if (controller.signal.aborted || reqSeq !== orderListRequestSequence.current) return;
      setListError(requestError);
      if (requestError === 'permission') { setOrders([]); setTotal(0); setBookmarkedIds(new Set()); }
      showToast(L('加载失败', 'Load failed'), 'error');
    } finally {
      if (reqSeq === orderListRequestSequence.current) { orderListRequestController.current = null; setLoading(false); }
    }
  }, [L, page, pageSize, debouncedSearch, statusFilter, priorityFilter, requesterFilter, assigneeFilter, bookmarkFilter, orderTypeFilter, createdFrom, createdTo, completedFrom, completedTo, scheduledFrom, scheduledTo, viewTab, currentUser.id, currentUser.username, currentUser.change_groups, showToast, authHeaders]);
  useEffect(() => { const safe = clampChangeOrderPage(page, total, pageSize); if (safe !== page) setPage(safe); }, [page, pageSize, total]);
  const fetchBookmarks = useCallback(async () => {
    try { const d = await (await fetch('/api/change-orders-bookmarks', { headers: authHeaders() })).json(); if (d.success) setBookmarkedIds(new Set(d.data)); } catch { /* ignore */ }
  }, [authHeaders]);
  const fetchSummary = useCallback(async () => {
    try { const d = await (await fetch('/api/change-orders/summary', { headers: authHeaders() })).json(); if (d.success) setSummary(d.data); } catch { /* ignore */ }
  }, [authHeaders]);
  const fetchTimeline = useCallback(async (orderId: string) => {
    const reqSeq = ++timelineRequestSequence.current;
    setTimelineLoading(true);
    try {
      const resp = await fetch(`/api/change-orders/${orderId}/timeline`, { headers: authHeaders() });
      if (!resp.ok) throw new Error('Failed to load change order timeline');
      const data = await resp.json();
      if (reqSeq === timelineRequestSequence.current) setTimeline(data.success && Array.isArray(data.data) ? data.data : []);
    } catch { if (reqSeq === timelineRequestSequence.current) setTimeline([]); }
    finally { if (reqSeq === timelineRequestSequence.current) setTimelineLoading(false); }
  }, [authHeaders]);
  useEffect(() => () => { detailRequestSequence.current += 1; timelineRequestSequence.current += 1; }, []);
  useEffect(() => { void fetchOrders(); return () => { orderListRequestSequence.current += 1; orderListRequestController.current?.abort(); }; }, [fetchOrders]);
  useEffect(() => { void fetchSummary(); }, [fetchSummary]);
  useEffect(() => { void fetchBookmarks(); }, [fetchBookmarks]);
  const refreshAfterMutation = (orderId: string, order: IChangeOrder, badge = true) => {
    setSelectedOrder(order);
    void fetchTimeline(orderId);
    if (badge) window.dispatchEvent(new CustomEvent('refresh-todo-badge'));
    void fetchOrders();
    void fetchSummary();
  };
  const postOrderMutation = async (
    url: string, body: unknown, orderId: string,
    errZh: string, errEn: string, reqErrZh: string, reqErrEn: string,
    extractOrder: (data: any) => IChangeOrder | undefined = (d) => d?.data, badge = true,
  ): Promise<ChangeOrderMutationResult> => {
    try {
      const resp = await fetch(url, { method: 'POST', headers: authHeaders(true), body: JSON.stringify(body) });
      const data = await resp.json();
      const order = extractOrder(data);
      if (!resp.ok || !data?.success || !order) {
        return { success: false, message: formatChangeOrderApiMessage(data?.detail ?? data?.message, language, L(errZh, errEn)) };
      }
      refreshAfterMutation(orderId, order, badge);
      return { success: true, order };
    } catch (error) {
      return { success: false, message: formatChangeOrderApiMessage(error, language, L(reqErrZh, reqErrEn)) };
    }
  };
  const saveOrder = async (closeAfterSave = true, asDraft = false, explicitInitialReviewerId?: string) => {
    const fail = (a: string, b: string) => { showToast(L(a, b), 'error'); return; };
    const effectivePlatform = selectedScenarioPlatform || selectedScenarioPlatforms[0] || '';
    const reviewerIdToUse = explicitInitialReviewerId || form.assigned_initial_reviewer_id;
    let validatedRollbackCommands: unknown;
    let resolvedRollbackPlan = commandMode === 'template'
      ? resolveChangeOrderRollbackPlan(form.rollback_plan, effectivePreview?.rollback)
      : String(form.rollback_plan || '').trim();
    if (!form.title.trim()) return fail('请输入工单标题', 'Title is required');
    if (!asDraft) {
      const conflict = getImplementerConflictRole(form.control_sheet?.implementer_id, {
        co_reviewer: form.control_sheet?.co_reviewer_id, business_confirmer: form.control_sheet?.business_confirmer_id,
        initial_reviewer: reviewerIdToUse, final_approver: form.assigned_final_approver_id,
      });
      if (conflict) {
        const labels = { co_reviewer: L('复核人', 'reviewer'), business_confirmer: L('业务确认人', 'business confirmer'), initial_reviewer: L('初审人', 'initial reviewer'), final_approver: L('终审人', 'final approver') };
        return fail(`实施人不能与${labels[conflict]}相同，请重新选择。`, `The implementer must differ from the ${labels[conflict]}.`);
      }
      if (form.order_type === 'emergency') {
        if (!String(form.emergency_reason || '').trim()) return fail('请填写紧急原因', 'Emergency reason is required');
        if (!String(form.emergency_review_owner_id || '').trim()) return fail('请选择事后复核人', 'Select a post-review owner');
        if (form.emergency_review_owner_id === currentUser.id || form.emergency_review_owner_id === form.control_sheet?.implementer_id) return fail('事后复核人必须与申请人、实施人分离', 'The post-review owner must differ from the requester and implementer');
        const reviewDue = new Date(String(form.emergency_review_due_at || '').replace(' ', 'T'));
        if (!form.emergency_review_due_at || Number.isNaN(reviewDue.getTime()) || reviewDue.getTime() <= Date.now()) return fail('事后复核期限必须晚于当前时间', 'Post-review due time must be in the future');
      }
      if (!form.scheduled_start) return fail('请选择计划开始时间', 'Scheduled start time is required');
      if (!form.scheduled_end) return fail('请选择计划结束时间', 'Scheduled end time is required');
      if (form.scheduled_start >= form.scheduled_end) return fail('计划结束时间必须晚于开始时间', 'End time must be after start time');
      if (new Date(form.scheduled_end.replace(' ', 'T')).getTime() - new Date(form.scheduled_start.replace(' ', 'T')).getTime() > 14 * 86400_000) return fail('计划周期不能超过 2 周', 'Duration cannot exceed 2 weeks');
      if (!form.target_devices?.length) return fail('请选择目标设备', 'Add at least one target device');
      if (commandMode === 'manual' && form.commands.length === 0) return fail('请至少添加一条执行命令', 'Add at least one command');
      if (commandMode === 'template') {
        if (!selectedScenarioId) return fail('请先选择场景并填写必填变量', 'Please select a scenario and fill in all required variables');
        if (!effectivePlatform) return fail('无法确定目标平台', 'Cannot determine target platform');
        if (templateMissingRequired.length > 0) return fail(`请先填写必填变量：${templateMissingRequired.join('、')}`, `Fill required variables: ${templateMissingRequired.join(', ')}`);
        setSaving(true);
        try {
          const checkResp = await fetch('/api/change-orders/validate', {
            method: 'POST', headers: authHeaders(true),
            body: JSON.stringify({ scenario_id: resolvedTemplateId, source_kind: selectedScenario?.source_kind || 'scenario', platform: effectivePlatform, variables: templateVariables, target_devices: form.target_devices }),
          });
          const checkData = await checkResp.json();
          if (!checkData.success || !checkData.valid) { setSaving(false); return fail('参数校验失败，请检查并核对参数输入', 'Validation failed, please check your parameters'); }
          if (Array.isArray(checkData.preview?.rollback)) validatedRollbackCommands = checkData.preview.rollback;
          resolvedRollbackPlan = buildChangeOrderRollbackFields(form.rollback_plan, effectivePreview?.rollback, validatedRollbackCommands).rollback_plan;
          setSaving(false);
        } catch { setSaving(false); return fail('预检查失败', 'Precheck failed'); }
      }
      if (!resolvedRollbackPlan) return fail('请输入回退方案，或在模板中配置回退命令。', 'Enter a rollback plan or configure rollback commands in the template.');
      const missingCs = getMissingChangeOrderControlSheetFields(form.control_sheet);
      if (missingCs.length > 0) {
        const fl: Record<string, string> = { implementer_id: L('实施人', 'Implementer'), co_reviewer_id: L('复核人', 'Reviewer'), pre_check: L('变更前检查', 'Pre-check'), execution: L('人工实施步骤', 'Manual implementation steps'), post_verify: L('变更后验证', 'Post-change verification'), business_verify: L('业务验证', 'Business verification') };
        return fail(`请完善变更控制表：${missingCs.map((f) => fl[f]).join('、')}`, `Complete the change control sheet: ${missingCs.map((f) => fl[f]).join(', ')}`);
      }
      if (!reviewerIdToUse) { setInitialApproverPrompt({ onConfirm: (id: string) => void saveOrder(closeAfterSave, asDraft, id) }); return; }
    }
    setSaving(true);
    try {
      const payload: any = {
        ...form, authorization_exempt: form.authorization_exempt ?? false,
        assigned_initial_reviewer_id: reviewerIdToUse || '', status: asDraft ? 'draft' : 'initial_review',
        command_template: {}, commands: form.commands, rollback_plan: resolvedRollbackPlan,
      };
      if (!editingOrder && incidentTicketIdFromQuery) payload.incident_ticket_id = incidentTicketIdFromQuery;
      if (commandMode === 'template' && selectedScenarioId && effectivePlatform) {
        payload.command_template = { scenario_id: resolvedTemplateId, source_kind: selectedScenario?.source_kind || 'scenario', platform: effectivePlatform, variables: templateVariables };
        if (effectivePreview?.execute?.length) payload.commands = effectivePreview.execute;
      }
      if (FEATURE_CONTROL_SHEET) {
        const cs = form.control_sheet;
        const synced = synchronizeControlSheetMirrors(cs, {
          scheduledStart: payload.scheduled_start || '', scheduledEnd: payload.scheduled_end || '',
          targetIps: (payload.target_devices || []).map((d: { ip_address?: string }) => d.ip_address || ''), rollbackPlan: payload.rollback_plan || '',
        });
        payload.control_sheet = {
          change_time: { start: synced.change_time_start || '', end: synced.change_time_end || '' },
          implementer: { id: cs.implementer_id || '', username: cs.implementer_username || '' },
          co_reviewer: { id: cs.co_reviewer_id || '', username: cs.co_reviewer_username || '' },
          business_confirmer: { id: cs.business_confirmer_id || '', username: cs.business_confirmer_username || '' },
          device_ips: synced.device_ips ? synced.device_ips.split(/[\n,]+/).map((s: string) => s.trim()).filter(Boolean) : [],
          pre_check: cs.pre_check || '', execution: cs.execution || '', post_verify: cs.post_verify || '',
          business_verify: cs.business_verify || '', rollback_plan: synced.rollback_plan || '',
        };
      }
      const rb = buildChangeOrderRollbackFields(form.rollback_plan, effectivePreview?.rollback, validatedRollbackCommands, payload.control_sheet || {});
      payload.rollback_plan = rb.rollback_plan;
      if (FEATURE_CONTROL_SHEET) payload.control_sheet = rb.control_sheet;
      const resp = await fetch(editingOrder ? `/api/change-orders/${editingOrder.id}` : '/api/change-orders', {
        method: editingOrder ? 'PUT' : 'POST', headers: authHeaders(true), body: JSON.stringify(payload),
      });
      const data = await resp.json();
      if (data.success) {
        showToast(asDraft ? L('草稿已保存', 'Draft saved') : (data.message || (editingOrder ? L('工单已提交', 'Order submitted') : L('工单已创建', 'Order created'))));
        if (editingOrder === null && data.data) setEditingOrder(data.data);
        if (closeAfterSave && !asDraft) closeEditor(true);
        window.dispatchEvent(new CustomEvent('refresh-todo-badge'));
        void fetchOrders(); void fetchSummary();
        if (asDraft) {
          if (!isCreateView) closeEditor(true); else { setShowCreateModal(false); resetEditorState(); }
          navigate('/change-orders/drafts');
        }
      } else {
        showToast(formatChangeOrderApiMessage(data.detail ?? data.message, language, L('保存失败', 'Save failed')), 'error');
      }
    } catch { showToast(L('保存失败', 'Save failed'), 'error'); }
    finally { setSaving(false); }
  };
  const handleTransition = async (orderId: string, status: string, extra?: Record<string, unknown>) => {
    try {
      const resp = await fetch(`/api/change-orders/${orderId}/transition`, { method: 'POST', headers: authHeaders(true), body: JSON.stringify({ status, ...extra }) });
      const data = await resp.json();
      if (data.success) {
        showToast(data.message || L('状态已更新', 'Status updated'));
        if (selectedOrder?.id === orderId) { setSelectedOrder(data.data); void fetchTimeline(orderId); }
        window.dispatchEvent(new CustomEvent('refresh-todo-badge'));
        void fetchOrders(); void fetchSummary();
      } else showToast(formatChangeOrderApiMessage(data.detail ?? data.message, language, L('操作失败', 'Action failed')), 'error');
    } catch { showToast(L('操作失败', 'Failed'), 'error'); }
  };
  const handleAssignment = (orderId: string, req: AssignmentRequest) =>
    postOrderMutation(`/api/change-orders/${orderId}/assignment`, req, orderId, '责任分配失败', 'Assignment failed', '责任分配请求失败', 'Assignment request failed');
  const handleVerification = (orderId: string, req: VerificationRequest) =>
    postOrderMutation(`/api/change-orders/${orderId}/verification`, req, orderId, '验证结果提交失败', 'Verification submission failed', '验证结果请求失败', 'Verification request failed');
  const handleEmergencyReview = (orderId: string, outcome: 'accepted' | 'follow_up_required', note: string) =>
    postOrderMutation(`/api/change-orders/${encodeURIComponent(orderId)}/emergency-review`, { outcome, note }, orderId, '事后复核未能保存', 'Post-review could not be saved', '事后复核请求失败', 'Post-review request failed', (d) => d?.order, false);
  const handleResultReview = async (orderId: string, action: ResultReviewAction, reviewSummary: string) => {
    const res = await postOrderMutation(`/api/change-orders/${encodeURIComponent(orderId)}/result-review`, { action, summary: reviewSummary }, orderId, '实施复核提交失败', 'Result review failed', '实施复核请求失败', 'Result review request failed');
    if (res.success) showToast(L('实施复核结果已提交', 'Result review submitted'), 'success');
    else showToast('message' in res ? res.message : L('实施复核提交失败', 'Result review failed'), 'error');
  };
  const runOrderCommands = async () => {
    if (!executeModal) return;
    const { order } = executeModal;
    const commands = (order.commands || []).join('\n').trim();
    const targetDevices = order.target_devices || [];
    const failExec = (error: string) => setExecuteModal((prev) => prev && ({ ...prev, phase: 'done', success: false, error }));
    if (!commands) { failExec(L('工单中没有可下发的命令', 'No commands to execute')); return; }
    if (targetDevices.length === 0) { failExec(L('工单未关联目标设备', 'No target devices linked to this order')); return; }
    setExecuteModal({ ...executeModal, phase: 'running', output: '', error: '', success: false, requestSent: false });
    try {
      const invResp = await fetch('/api/devices?mode=light', { headers: authHeaders() });
      if (!invResp.ok) { failExec(L('无法获取设备清单以解析目标设备', 'Failed to load device inventory to resolve target devices')); return; }
      const invData = await invResp.json();
      const inventory: Array<{ id: string; hostname?: string; ip_address?: string }> = Array.isArray(invData) ? invData : (invData?.data || []);
      const resolved: Array<{ id: string; hostname: string; ip_address: string }> = [];
      const unresolved: string[] = [];
      targetDevices.forEach((td: any) => {
        const match = inventory.find((d) => (td.ip_address && d.ip_address === td.ip_address) || (td.hostname && d.hostname === td.hostname));
        if (match?.id) resolved.push({ id: match.id, hostname: td.hostname || match.hostname || '', ip_address: td.ip_address || match.ip_address || '' });
        else unresolved.push(td.hostname || td.ip_address || 'unknown');
      });
      if (resolved.length === 0) {
        failExec(L(`工单中的目标设备未在资产库中找到匹配项：${unresolved.join(', ')}。请确认这些设备已添加到设备清单。`, `Target devices not found in inventory: ${unresolved.join(', ')}. Please add them first.`));
        return;
      }
      setSentExecutionRequestKeys((prev) => new Set(prev).add(executionRequestKey(order)));
      setExecuteModal((prev) => prev && ({ ...prev, requestSent: true }));
      const resp = await fetch('/api/execute', {
        method: 'POST', headers: authHeaders(true),
        body: JSON.stringify({
          device_ids: resolved.map((r) => r.id), command: commands, isConfig: true,
          change_ticket: order.order_number, task_name: `ChangeOrder ${order.order_number}: ${order.title}`,
          auth_role: getChangeOrderExecutionAuthRole(currentUser),
        }),
      });
      const data = await resp.json();
      if (!resp.ok) { failExec(formatChangeOrderApiMessage(data.detail ?? data.message, language, L('执行失败', 'Execution failed'))); return; }
      let combined = data.results
        ? Object.entries(data.results as Record<string, any>).map(([devId, res]) => {
            const dev = resolved.find((r) => r.id === devId);
            return `\n────── ${dev ? `${dev.hostname || devId} (${dev.ip_address || ''})` : devId} ──────\n${res.output || ''}\n`;
          }).join('')
        : (data.output ? String(data.output) : '');
      if (unresolved.length) combined += `\n\n[${L('已跳过资产库中不存在的设备', 'Skipped devices not found in inventory')}]: ${unresolved.join(', ')}`;
      const resultEntries = Object.entries((data.results || {}) as Record<string, any>);
      const hasError = /Error:/i.test(combined) || data.status !== 'completed' || resultEntries.length === 0
        || resultEntries.some(([, r]) => String(r?.status || '').toLowerCase() !== 'success');
      setExecuteModal((prev) => prev && ({
        ...prev, phase: 'done', success: !hasError, output: combined.trim(),
        error: hasError ? L('部分命令执行返回错误，请检查输出', 'Some commands returned errors, please review the output') : '',
      }));
    } catch (err: unknown) {
      failExec(formatChangeOrderApiMessage(err, language, L('请求失败', 'Request failed')));
    }
  };
  const handleDelete = async (orderId: string) => {
    if (!confirm(L('确定删除此工单？', 'Delete this change order?'))) return;
    try {
      const data = await (await fetch(`/api/change-orders/${orderId}`, { method: 'DELETE', headers: authHeaders() })).json();
      if (data.success) {
        showToast(data.message || L('已删除', 'Deleted'));
        if (selectedOrder?.id === orderId) closeDetail();
        window.dispatchEvent(new CustomEvent('refresh-todo-badge'));
        void fetchOrders(); void fetchSummary();
      } else showToast(formatChangeOrderApiMessage(data.detail ?? data.message, language, L('删除失败', 'Delete failed')), 'error');
    } catch { showToast(L('删除失败', 'Delete failed'), 'error'); }
  };
  const handleToggleBookmark = async (orderId: string) => {
    try {
      const data = await (await fetch(`/api/change-orders/${orderId}/bookmark`, { method: 'POST', headers: authHeaders() })).json();
      if (data.success) {
        setBookmarkedIds((prev) => { const next = new Set(prev); data.data.bookmarked ? next.add(orderId) : next.delete(orderId); return next; });
        window.dispatchEvent(new CustomEvent('refresh-todo-badge'));
        if (viewTab === 'my_focus' || bookmarkFilter) void fetchOrders();
        showToast(data.data.bookmarked ? L('已收藏', 'Bookmarked') : L('已取消收藏', 'Unbookmarked'));
      }
    } catch { showToast(L('操作失败', 'Failed'), 'error'); }
  };
  const handleCopyOrder = (order: IChangeOrder) => {
    setEditingOrder(null); closeDetail();
    setForm({
      title: `${order.title} (${L('副本', 'Copy')})`, incident_id: order.incident_id || '', description: order.description,
      order_type: order.order_type, emergency_reason: '', emergency_review_owner_id: '', emergency_review_due_at: '',
      priority: order.priority, target_devices: order.target_devices || [], commands: order.commands || [],
      rollback_plan: order.rollback_plan, risk_level: order.risk_level, scheduled_start: order.scheduled_start,
      scheduled_end: order.scheduled_end, assigned_initial_reviewer_id: '', assigned_initial_reviewer_username: '',
      assigned_final_approver_id: '', assigned_final_approver_username: '',
      authorization_exempt: order.authorization_exempt ?? false, control_sheet: extractControlSheetForm(order),
    });
    setCommandMode('manual'); setShowCreateModal(true);
    showToast(L('工单内容已复制，请修改后提交', 'Order copied, edit and submit'));
  };
  const handleSaveAsTemplate = async (order: IChangeOrder) => {
    const name = prompt(L('请输入模板名称', 'Template name:'), order.title);
    if (!name) return;
    const description = prompt(L('模板描述（可选）', 'Description (optional):'), '') || '';
    try {
      const data = await (await fetch('/api/change-order-templates', { method: 'POST', headers: authHeaders(true), body: JSON.stringify({ order_id: order.id, name, description }) })).json();
      if (data.success) showToast(data.message || L('模板已保存', 'Template saved'));
      else showToast(formatChangeOrderApiMessage(data.detail ?? data.message, language, L('保存失败', 'Save failed')), 'error');
    } catch { showToast(L('保存失败', 'Save failed'), 'error'); }
  };
  const handleExportOrder = (order: IChangeOrder) => {
    const cs = order.control_sheet || {};
    const atts = order.control_sheet_attachments || [];
    const metaLabel = (m: Record<string, { label: { zh: string; en: string } }>, k: string) => zh ? m[k]?.label?.zh : m[k]?.label?.en;
    const rows: (string[] | string)[] = [
      [L('字段', 'Field'), L('值', 'Value')], [L('工单号', 'Order Number'), order.order_number],
      [L('标题', 'Title'), order.title], [L('描述', 'Description'), order.description || ''],
      [L('类型', 'Type'), metaLabel(ORDER_TYPE_META, order.order_type) || ''], [L('优先级', 'Priority'), metaLabel(PRIORITY_META, order.priority) || ''],
      [L('风险等级', 'Risk Level'), metaLabel(RISK_META, order.risk_level) || ''], [L('状态', 'Status'), metaLabel(STATUS_META, order.status) || ''],
      [L('申请人', 'Requester'), order.requester_username || ''], [L('初审人', 'Initial Reviewer'), order.initial_reviewer_username || ''],
      [L('终审人', 'Final Approver'), order.final_approver_username || order.approver_username || ''],
      [L('创建时间', 'Created At'), fmtDate(order.created_at)],
      [L('计划开始', 'Scheduled Start'), order.scheduled_start ? fmtDate(order.scheduled_start) : ''],
      [L('计划结束', 'Scheduled End'), order.scheduled_end ? fmtDate(order.scheduled_end) : ''],
      [L('实际开始', 'Actual Start'), order.actual_start ? fmtDate(order.actual_start) : ''],
      [L('实际结束', 'Actual End'), order.actual_end ? fmtDate(order.actual_end) : ''],
      [L('执行结果', 'Result Summary'), order.result_summary || ''], [L('驳回原因', 'Rejection Reason'), order.rejected_reason || ''],
    ];
    if (FEATURE_CONTROL_SHEET) {
      rows.push(
        ['', ''], [L('=== 变更控制表 ===', '=== Control Sheet ==='), ''],
        [L('变更时间窗口（开始）', 'Change Time Start'), cs.change_time?.start ? fmtDate(cs.change_time.start) : ''],
        [L('变更时间窗口（结束）', 'Change Time End'), cs.change_time?.end ? fmtDate(cs.change_time.end) : ''],
        [L('实施人', 'Implementer'), cs.implementer?.username || ''], [L('复核人', 'Reviewer'), cs.co_reviewer?.username || ''],
        [L('目标设备IP', 'Target Device IPs'), Array.isArray(cs.device_ips) ? cs.device_ips.join(', ') : (cs.device_ips || '')],
        [L('实施前检查', 'Pre-Check'), cs.pre_check || ''], [L('执行步骤', 'Execution Steps'), cs.execution || ''],
        [L('实施后验证', 'Post-Verify'), cs.post_verify || ''], [L('业务验证', 'Business Verify'), cs.business_verify || ''],
        [L('回退方案', 'Rollback Plan'), cs.rollback_plan || ''],
      );
      if (atts.length > 0) {
        rows.push(
          ['', ''],
          [L('=== 控制表附件 ===', '=== Control Sheet Attachments ==='), ''],
          [L('文件名', 'Filename'), L('大小', 'Size'), L('上传人', 'Uploaded By'), L('上传时间', 'Uploaded At')],
        );
        atts.forEach((a) => rows.push([
          a.filename || a.file_name || '',
          `${a.size_bytes ?? a.file_size ?? 0} B`,
          a.uploaded_by_username || '',
          fmtDate(a.uploaded_at || a.created_at || ''),
        ]));
      }
    }
    const csv = '\ufeff' + rows.map((r) => Array.isArray(r) ? r.map((c) => `"${String(c).replace(/"/g, '""')}"`).join(',') : r).join('\n');
    triggerBlobDownload(new Blob([csv], { type: 'text/csv;charset=utf-8;' }), `${order.order_number}_${new Date().toISOString().slice(0, 10)}.csv`);
    showToast(L('导出成功', 'Exported successfully'));
  };
  const fetchFullOrder = useCallback(async (orderId: string): Promise<IChangeOrder | null> => {
    try {
      const resp = await fetch(`/api/change-orders/${encodeURIComponent(orderId)}`, { headers: authHeaders() });
      if (!resp.ok) return null;
      const data = await resp.json();
      return data?.success && data?.data ? (data.data as IChangeOrder) : null;
    } catch { return null; }
  }, [authHeaders]);
  const handleCopyFromList = (order: IChangeOrder) => {
    if (selectedOrder?.id === order.id && !detailLoading && !detailError) {
      handleCopyOrder(selectedOrder);
      return;
    }
    void (async () => {
      const fullOrder = await fetchFullOrder(order.id);
      if (!fullOrder) {
        showToast(L('加载工单详情失败', 'Failed to load order details'), 'error');
        return;
      }
      handleCopyOrder(fullOrder);
    })();
  };
  const openDetail = async (order: IChangeOrder) => {
    const reqSeq = ++detailRequestSequence.current;
    detailInFlightOrderIdRef.current = order.id;
    timelineRequestSequence.current += 1;
    setDetailLoading(true); setDetailError(null); setTimelineLoading(false); setSelectedOrder(order); setTimeline([]);
    syncOrderIdQuery(order.id);
    let requestError: ChangeOrderRequestError = 'load';
    let loaded = false;
    try {
      const resp = await fetch(`/api/change-orders/${order.id}`, { headers: authHeaders() });
      if (!resp.ok) { if (resp.status === 401 || resp.status === 403) requestError = 'permission'; throw new Error('Failed to load change order details'); }
      const data = await resp.json();
      if (reqSeq !== detailRequestSequence.current) return;
      if (data.success) { setSelectedOrder(data.data); loaded = true; } else setDetailError(requestError);
    } catch { if (reqSeq === detailRequestSequence.current) setDetailError(requestError); }
    finally {
      if (reqSeq === detailRequestSequence.current) {
        detailInFlightOrderIdRef.current = null;
        setDetailLoading(false);
        if (loaded) void fetchTimeline(order.id);
      }
    }
  };
  const handleControlSheetUpload = async (orderId: string, file: File): Promise<ControlSheetUploadResult> => {
    const requiresReview = selectedOrder?.id === orderId && ['final_review', 'approved', 'implementing'].includes(selectedOrder.status);
    try {
      const fd = new FormData(); fd.append('file', file);
      const res = await fetch(`/api/change-orders/${encodeURIComponent(orderId)}/control-sheet`, { method: 'POST', headers: authHeaders(), body: fd });
      const payload = await res.json();
      if (!res.ok || !payload?.success) return { success: false, message: formatChangeOrderApiMessage(payload?.detail ?? payload?.message, language, L('附件上传失败', 'Attachment upload failed')) };
      const target = selectedOrder?.id === orderId ? selectedOrder : orders.find((o) => o.id === orderId);
      await Promise.all([target ? openDetail(target) : Promise.resolve(), fetchOrders(), fetchSummary()]);
      return { success: true, requiresReview };
    } catch (error) {
      return { success: false, message: formatChangeOrderApiMessage(error, language, L('附件上传请求失败', 'Attachment upload request failed')) };
    }
  };
  const handleControlSheetDownload = async (orderId: string, attachmentId: string, filename: string) => {
    try {
      const res = await fetch(`/api/change-orders/${encodeURIComponent(orderId)}/attachments/${encodeURIComponent(attachmentId)}`, { headers: authHeaders() });
      if (!res.ok) {
        let p: any = {};
        try { p = await res.json(); } catch { /* fallback */ }
        showToast(formatChangeOrderApiMessage(p?.detail ?? p?.message, language, L('附件下载失败', 'Attachment download failed')), 'error');
        return;
      }
      triggerBlobDownload(await res.blob(), filename);
    } catch (error) {
      showToast(formatChangeOrderApiMessage(error, language, L('附件下载请求失败', 'Attachment download request failed')), 'error');
    }
  };
  useEffect(() => {
    if (!orderIdFromQuery || isCreateView) return;
    if (selectedOrder?.id === orderIdFromQuery || detailInFlightOrderIdRef.current === orderIdFromQuery) return;
    let cancelled = false;
    detailInFlightOrderIdRef.current = orderIdFromQuery;
    void (async () => {
      try {
        const data = await (await fetch(`/api/change-orders/${encodeURIComponent(orderIdFromQuery)}`, { headers: authHeaders() })).json();
        if (!cancelled && data.success && data.data) { setSelectedOrder(data.data); void fetchTimeline(data.data.id); }
      } catch { /* ignore */ }
      finally {
        if (detailInFlightOrderIdRef.current === orderIdFromQuery) detailInFlightOrderIdRef.current = null;
      }
    })();
    return () => {
      cancelled = true;
      if (detailInFlightOrderIdRef.current === orderIdFromQuery) detailInFlightOrderIdRef.current = null;
    };
  }, [authHeaders, fetchTimeline, isCreateView, orderIdFromQuery, selectedOrder?.id]);
  const applyOrderToEditor = (order: IChangeOrder) => {
    const snap = isCommandTemplateSnapshot(order.command_template) ? order.command_template : null;
    closeDetail(); setEditingOrder(order);
    setForm({
      title: order.title, incident_id: order.incident_id || '', description: order.description, order_type: order.order_type,
      emergency_reason: order.emergency_reason || '', emergency_review_owner_id: order.emergency_review_owner_id || '',
      emergency_review_due_at: order.emergency_review_due_at || '', priority: order.priority, risk_level: order.risk_level,
      rollback_plan: order.rollback_plan, scheduled_start: order.scheduled_start, scheduled_end: order.scheduled_end,
      assigned_initial_reviewer_id: order.assigned_initial_reviewer_id || '', assigned_initial_reviewer_username: order.assigned_initial_reviewer_username || '',
      assigned_final_approver_id: order.assigned_final_approver_id || '', assigned_final_approver_username: order.assigned_final_approver_username || '',
      authorization_exempt: order.authorization_exempt ?? false, target_devices: order.target_devices || [],
      commands: order.commands || [], control_sheet: extractControlSheetForm(order),
    });
    if (snap) {
      const availableOptions = scenarioOptions.length > 0 ? scenarioOptions : buildScenarioOptions(configTemplates, scenarios, platforms, zh);
      setCommandMode('template');
      const snapId = String(snap.scenario_id || '');
      const asCfgId = toConfigTemplateScenarioId(snapId);
      const matchCfg = availableOptions.find((i) => i.id === asCfgId || i.templates?.some((tpl) => toConfigTemplateScenarioId(tpl.id) === asCfgId));
      const preferredId = availableOptions.some((i) => i.id === snapId) ? snapId
        : matchCfg ? matchCfg.id
        : availableOptions.find((i) => (snap.scenario_name && i.name === snap.scenario_name) || (snap.scenario_name_zh && i.name_zh === snap.scenario_name_zh))?.id || '';
      setSelectedScenarioId(preferredId);
      setSelectedScenarioPlatform(String(snap.platform || ''));
      setTemplateVariables(Object.fromEntries(Object.entries(snap.variables || {}).map(([k, v]) => [k, String(v ?? '')])));
    } else resetTemplateComposer();
    setShowCreateModal(true);
  };
  const openEdit = (order: IChangeOrder) => {
    if (selectedOrder?.id === order.id && !detailLoading && !detailError) {
      applyOrderToEditor(selectedOrder);
      return;
    }
    void (async () => {
      const fullOrder = await fetchFullOrder(order.id);
      if (!fullOrder) {
        showToast(L('加载工单详情失败', 'Failed to load order details'), 'error');
        return;
      }
      applyOrderToEditor(fullOrder);
    })();
  };
  const initialReviewerOptions = useMemo(() => getInitialReviewerCandidates(assignmentUsers, String(currentUser.id || ''), String(form.control_sheet?.implementer_id || '')), [assignmentUsers, currentUser.id, form.control_sheet?.implementer_id]);
  const groupedInitialReviewers = useMemo(() => groupUsersBySearch(initialReviewerOptions, initialApproverSearch, zh), [initialReviewerOptions, initialApproverSearch, zh]);
  const finalApproverOptions = useMemo(() => getFinalApproverCandidates(assignmentUsers, String(currentUser.id || ''), String(selectedOrder?.requester_id || ''), selectedOrder ? String(getAssignedImplementer(selectedOrder).id || '') : ''), [assignmentUsers, currentUser.id, selectedOrder?.requester_id, selectedOrder?.control_sheet]);
  const groupedFinalApprovers = useMemo(() => groupUsersBySearch(finalApproverOptions, finalApproverSearch, zh), [finalApproverOptions, finalApproverSearch, zh]);
  const [vZh, vEn, dZh, dEn] = VIEW_META[viewTab];
  const heroTitle = editorVisible ? (editingOrder ? L('编辑变更工单', 'Edit change order') : L('新建变更工单', 'New change order')) : L(vZh, vEn);
  const heroSubtitle = editorVisible ? L('填写变更范围、机器命令和验证要求，提交后进入审核。', 'Define the scope, commands and verification requirements before review.') : L(dZh, dEn);
  const advancedFilterCount = [requesterFilter, assigneeFilter, bookmarkFilter, orderTypeFilter, createdFrom, createdTo, completedFrom, completedTo, scheduledFrom, scheduledTo].filter(Boolean).length;
  const getTransitionActions = (order: IChangeOrder) => {
    const actions: { label: string; status: string; variant: string; icon: React.ComponentType<any>; disabled?: boolean; disabledReason?: string }[] = [];
    const isRequester = isChangeOrderRequester(order, currentUser);
    const isAdmin = currentUser.role === 'Administrator';
    const canImplement = canCurrentUserImplement(order, currentUser);
    const execSent = sentExecutionRequestKeys.has(executionRequestKey(order)) || hasOrderExecutionRequestBeenSent(order);
    if (order.status === 'draft' && isRequester) actions.push({ label: L('提交初审', 'Submit Review'), status: 'initial_review', variant: 'primary', icon: Zap });
    else if (order.status === 'initial_review' && !isRequester && (isChangeOrderInitialReviewer(order, currentUser) || (isAdmin && !order.assigned_initial_reviewer_id))) {
      actions.push({ label: L('初审通过', 'Pass Initial Review'), status: 'final_review', variant: 'success', icon: CheckCircle2 }, { label: L('驳回', 'Reject'), status: 'rejected', variant: 'danger', icon: XCircle });
    } else if (order.status === 'final_review' && !isRequester && (isChangeOrderFinalApprover(order, currentUser) || (isAdmin && !order.assigned_final_approver_id))) {
      actions.push({ label: L('审批通过', 'Approve'), status: 'approved', variant: 'success', icon: CheckCircle2 }, { label: L('驳回到初审', 'Reject to Initial'), status: 'initial_review', variant: 'danger', icon: XCircle }, { label: L('彻底驳回', 'Reject Completely'), status: 'rejected', variant: 'danger', icon: XCircle });
    } else if (order.status === 'approved' && canImplement) {
      actions.push({ label: L('进入实施', 'Start Implementing'), status: 'implementing', variant: 'primary', icon: Zap });
    } else if ((order.status === 'implementing' || order.status === 'executing') && canImplement) {
      const readiness = getVerificationReadiness(order);
      const blockedReason = readiness.missingKinds.length > 0 ? L(`完成前需${readiness.missingKinds.map((k) => k === 'technical' ? '技术验证' : '业务验证').join('、')}通过`, `Complete after ${readiness.missingKinds.join(' and ')} verification passes`) : undefined;
      actions.push(execSent
        ? { label: L('已请求执行', 'Request sent'), status: 'execute_commands', variant: 'muted', icon: CheckCircle2, disabled: true, disabledReason: L('授权已使用；先核实设备实际状态，需再次执行时重新申请审批', 'Authorization used. Verify the actual device state first; request a new approval before executing again.') }
        : { label: L('下发命令', 'Push Commands'), status: 'execute_commands', variant: 'primary', icon: Zap });
      if (!getResultReviewer(order).id && !getResultReviewer(order).username) actions.push({ label: L('标记完成', 'Complete'), status: 'completed', variant: 'success', icon: CheckCircle2, disabled: !readiness.canComplete, disabledReason: blockedReason });
      actions.push({ label: L('标记失败', 'Failed'), status: 'failed', variant: 'danger', icon: XCircle }, { label: L('发起回退', 'Start Rollback'), status: 'rollback_in_progress', variant: 'muted', icon: AlertTriangle });
    } else if (order.status === 'failed' && canImplement) {
      actions.push({ label: L('发起回退', 'Rollback'), status: 'rollback_in_progress', variant: 'muted', icon: AlertTriangle });
    } else if (order.status === 'rollback_in_progress' && canImplement) {
      actions.push({ label: L('回退完成', 'Rollback Completed'), status: 'rolled_back', variant: 'success', icon: CheckCircle2 }, { label: L('回退失败', 'Rollback Failed'), status: 'failed', variant: 'danger', icon: XCircle });
    }
    getResultReviewActions(order, currentUser, language).forEach((a) => actions.push({ label: a.label, status: `result_review_${a.action}`, variant: ['fail', 'reject'].includes(a.action) ? 'danger' : 'primary', icon: CheckCircle2, disabled: a.disabled, disabledReason: a.disabledReason }));
    if (!['completed', 'cancelled', 'rolled_back', 'implementation_review', 'implementation_result_review'].includes(order.status)) {
      if (isRequester) actions.push({ label: L('废除', 'Discard'), status: 'cancelled', variant: 'danger', icon: Trash2 });
      else if (isAdmin) actions.push({ label: L('取消', 'Cancel'), status: 'cancelled', variant: 'muted', icon: X });
    }
    return actions;
  };
  return (
    <div className="h-full flex flex-col overflow-hidden">
      {!selectedOrder && <PageHero compact icon={ClipboardList} title={heroTitle} subtitle={heroSubtitle} />}
      <div className="flex flex-col gap-3 flex-1 min-h-0 overflow-x-hidden overflow-y-auto custom-scrollbar px-3 pt-3 pb-[calc(0.75rem+var(--safe-bottom))] sm:px-5 sm:py-4">
        <AnimatePresence>{toast && <ToastNotification toast={{ message: toast.msg, type: toast.type }} onClose={() => setToast(null)} />}</AnimatePresence>
        <div className="shrink-0">
        {editorVisible ? (
          <ChangeOrderEditor
            language={language} currentUser={currentUser} users={assignmentUsers} platforms={platforms} editingOrder={editingOrder}
            form={form} setForm={setForm} saving={saving} handleSave={() => void saveOrder(true, false)} handleSaveDraft={() => void saveOrder(true, true)} closeEditor={closeEditor}
            commandMode={commandMode} setCommandMode={setCommandMode} selectedScenarioId={selectedScenarioId} setSelectedScenarioId={setSelectedScenarioId}
            selectedScenarioPlatform={selectedScenarioPlatform} setSelectedScenarioPlatform={setSelectedScenarioPlatform}
            templateVariables={templateVariables} setTemplateVariables={setTemplateVariables} scenarioOptions={scenarioOptions}
            findMatchingPlatform={findMatchingPlatform} toConfigTemplateScenarioId={toConfigTemplateScenarioId}
            fromConfigTemplateScenarioId={fromConfigTemplateScenarioId} isConfigTemplateScenarioId={isConfigTemplateScenarioId}
            showToast={showToast} authHeaders={authHeaders}
          />
        ) : selectedOrder ? (
          <ChangeOrderDetail
            language={language} selectedOrder={selectedOrder} onCloseDetail={closeDetail} detailLoading={detailLoading} detailError={detailError}
            retryDetail={() => { if (selectedOrder) void openDetail(selectedOrder); }} currentUser={currentUser} users={assignmentUsers}
            timeline={timeline} timelineLoading={timelineLoading} setTimeline={setTimeline} bookmarkedIds={bookmarkedIds}
            handleToggleBookmark={handleToggleBookmark} handleCopyOrder={handleCopyOrder} handleSaveAsTemplate={handleSaveAsTemplate}
            handleExportOrder={handleExportOrder} openEdit={openEdit} getTransitionActions={getTransitionActions}
            handleTransition={handleTransition} handleAssignment={handleAssignment} handleVerification={handleVerification}
            handleResultReview={handleResultReview} handleEmergencyReview={handleEmergencyReview}
            handleControlSheetUpload={handleControlSheetUpload} handleControlSheetDownload={handleControlSheetDownload}
            setExecuteModal={setExecuteModal} setActionPrompt={setActionPrompt} setFinalApproverPrompt={setFinalApproverPrompt}
            FEATURE_CONTROL_SHEET={FEATURE_CONTROL_SHEET} platforms={platforms}
          />
        ) : (
          <ChangeOrderList
            language={language} orders={orders} total={total} summary={summary} loading={loading} loadError={listError}
            page={page} pageSize={pageSize} setPage={setPage} setPageSize={setPageSize} search={search} setSearch={setSearch}
            statusFilter={statusFilter} setStatusFilter={setStatusFilter} priorityFilter={priorityFilter} setPriorityFilter={setPriorityFilter}
            requesterFilter={requesterFilter} setRequesterFilter={setRequesterFilter} assigneeFilter={assigneeFilter} setAssigneeFilter={setAssigneeFilter}
            bookmarkFilter={bookmarkFilter} setBookmarkFilter={setBookmarkFilter} showAdvancedSearch={showAdvancedSearch} setShowAdvancedSearch={setShowAdvancedSearch}
            orderTypeFilter={orderTypeFilter} setOrderTypeFilter={setOrderTypeFilter} createdFrom={createdFrom} setCreatedFrom={setCreatedFrom}
            createdTo={createdTo} setCreatedTo={setCreatedTo} completedFrom={completedFrom} setCompletedFrom={setCompletedFrom}
            completedTo={completedTo} setCompletedTo={setCompletedTo} scheduledFrom={scheduledFrom} setScheduledFrom={setScheduledFrom}
            scheduledTo={scheduledTo} setScheduledTo={setScheduledTo} viewTab={viewTab} myTodoSubTab={myTodoSubTab}
            FEATURE_TODO_SUBTABS={false} DEFAULT_PAGE_SIZE={DEFAULT_PAGE_SIZE} setMyTodoSubTab={setMyTodoSubTab}
            bookmarkedIds={bookmarkedIds} openDetail={openDetail} openEdit={openEdit} onCopyOrder={handleCopyFromList} handleDelete={handleDelete}
            fetchOrders={fetchOrders} fetchSummary={fetchSummary} fetchBookmarks={fetchBookmarks}
            users={assignmentUsers} currentUser={currentUser} advancedFilterCount={advancedFilterCount}
          />
        )}
        </div>
      </div>
      {executeModal && <TerminalExecution language={language} executeModal={executeModal} setExecuteModal={setExecuteModal} runOrderCommands={runOrderCommands} />}
      {actionPrompt && (
        <TicketDialog title={actionPrompt.title} language={language} onClose={() => setActionPrompt(null)} widthClassName="max-w-md" initialFocusSelector={actionPrompt.sensitive ? '#change-order-sensitive-response' : 'textarea'} actions={<>
          <ActionButton onClick={() => setActionPrompt(null)}>{L('取消', 'Cancel')}</ActionButton>
          <ActionButton variant="primary" disabled={actionPrompt.required && !actionPrompt.value.trim()} onClick={() => { actionPrompt.onConfirm(actionPrompt.value.trim()); setActionPrompt(null); }}>{L('确认提交', 'Confirm')}</ActionButton>
        </>}>
          {actionPrompt.sensitive ? (
            <PasswordInputField id="change-order-sensitive-response" inputMode="numeric" autoComplete="one-time-code" showPasswordLabel={L('显示验证码', 'Show verification code')} hidePasswordLabel={L('隐藏验证码', 'Hide verification code')} aria-label={actionPrompt.placeholder || L('敏感验证码', 'Sensitive verification code')} value={actionPrompt.value} onChange={(e) => setActionPrompt({ ...actionPrompt, value: e.target.value.replace(/\D/g, '').slice(0, 8) })} placeholder={actionPrompt.placeholder} maxLength={8} className="tracking-[0.25em]" />
          ) : <textarea rows={4} aria-label={actionPrompt.title} value={actionPrompt.value} onChange={(e) => setActionPrompt({ ...actionPrompt, value: e.target.value })} placeholder={actionPrompt.placeholder} className={`${ticketInputClass} resize-y`} />}
        </TicketDialog>
      )}
      {finalApproverPrompt && <TicketReviewerDialog title={L('请指定终审人', 'Select Final Approver')} language={language} search={finalApproverSearch} onSearchChange={setFinalApproverSearch} groups={groupedFinalApprovers} selectedId={tempSelectedFinalApprover} onSelect={setTempSelectedFinalApprover} onClose={closeFinalApproverPrompt} emptyMessage={L('没有可选终审人，请在用户管理中将管理员加入“终审组”。', 'No eligible final approvers. Add an administrator to the final-approver group in User Management.')} onConfirm={() => {
        if (!finalApproverOptions.some((u) => String(u.id) === tempSelectedFinalApprover)) {
          showToast(L('所选终审人已不在终审组，请重新选择。', 'The selected user is no longer in the final-approver group. Select another user.'), 'error');
          setTempSelectedFinalApprover(''); return;
        }
        finalApproverPrompt.onConfirm(tempSelectedFinalApprover); closeFinalApproverPrompt();
      }} />}
      {initialApproverPrompt && <TicketReviewerDialog title={L('请指定初审人', 'Select Initial Reviewer')} language={language} search={initialApproverSearch} onSearchChange={setInitialApproverSearch} groups={groupedInitialReviewers} selectedId={tempSelectedInitialApprover} onSelect={setTempSelectedInitialApprover} onClose={closeInitialApproverPrompt} emptyMessage={L('没有可选初审人，请在用户管理中将管理员加入“初审组”。', 'No eligible initial reviewers. Add an administrator to the initial-review group in User Management.')} onConfirm={() => {
        initialApproverPrompt.onConfirm(tempSelectedInitialApprover); closeInitialApproverPrompt();
      }} />}
    </div>
  );
};

export default ChangeOrderComponent;

