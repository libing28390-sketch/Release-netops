/** Display labels and badge tones for business operations (single source for every page). */
import type { StatusTone } from '../../components/ui/StatusBadge';

type Pair = [string, string];
const pick = (map: Record<string, Pair>, key: string | null | undefined, zh: boolean, fallback?: string) =>
  key && map[key] ? map[key][zh ? 0 : 1] : (fallback ?? (key || '—'));

export const STEP_LABELS: Record<string, Pair> = {
  network_check: ['网络资源核查', 'Network check'],
  engineering_check: ['工程核查', 'Engineering check'],
  leader_approval: ['领导审核', 'Leader approval'],
  commercial_review: ['商务审核', 'Commercial review'],
  engineering_build: ['工程施工', 'Engineering build'],
  network_config: ['网络配置', 'Network configuration'],
  acceptance: ['测试验收', 'Acceptance'],
  commercial_archive: ['商务归档', 'Commercial archive'],
};

const STATE_LABELS: Record<string, Pair> = {
  returned: ['已退回待补充', 'Returned'],
  completed: ['已完成', 'Completed'],
  consumed: ['已用于开通', 'Used for activation'],
  rejected: ['未通过', 'Rejected'],
  terminated: ['已终止', 'Terminated'],
  cancelled: ['已撤回', 'Withdrawn'],
  blocked: ['阻塞', 'Blocked'],
};

const STEP_STATE_LABELS: Record<string, Pair> = {
  ready: ['待认领', 'Waiting'],
  in_progress: ['处理中', 'In progress'],
  passed: ['已通过', 'Passed'],
  returned: ['已退回', 'Returned'],
  rejected: ['已拒绝', 'Rejected'],
  cancelled: ['已取消', 'Cancelled'],
  invalidated: ['已失效', 'Invalidated'],
  queued: ['排队', 'Queued'],
  skipped: ['跳过', 'Skipped'],
};

export const ACTION_LABELS: Record<string, Pair> = {
  claim: ['认领', 'Claim'],
  pass: ['通过', 'Pass'],
  return: ['退回', 'Return'],
  reject: ['拒绝', 'Reject'],
  withdraw: ['撤回', 'Withdraw'],
  resubmit: ['重新提交', 'Resubmit'],
};

/** "Pass" reads differently per step kind. */
export const passLabel = (actionKind: string | undefined, zh: boolean) => {
  const map: Record<string, Pair> = {
    check: ['提交核查结论', 'Submit check'],
    approve: ['审核通过', 'Approve'],
    execute: ['完成并提交', 'Mark done'],
    accept: ['验收通过', 'Accept'],
    archive: ['归档', 'Archive'],
    publish: ['发布', 'Publish'],
  };
  return pick(map, actionKind || '', zh, zh ? '通过' : 'Pass');
};

export const BUSINESS_TYPES: Record<string, Pair> = {
  mpls_l3vpn: ['MPLS L3VPN', 'MPLS L3VPN'],
  l2vpn: ['L2VPN', 'L2VPN'],
  internet: ['互联网专线', 'Internet access'],
  cloud_private: ['云专线', 'Cloud private line'],
  sdwan: ['SD-WAN', 'SD-WAN'],
  other: ['其他', 'Other'],
};

export const SERVICE_TYPES: Record<string, Pair> = {
  l3vpn: ['MPLS L3VPN', 'MPLS L3VPN'],
  l2vpn: ['L2VPN', 'L2VPN'],
  sdwan_overlay: ['SD-WAN', 'SD-WAN'],
  ipsec_vpn: ['IPsec VPN', 'IPsec VPN'],
  cloud_private: ['云专线', 'Cloud private line'],
  other: ['其他', 'Other'],
  unknown: ['未分类', 'Unclassified'],
};

const CHECK_STATE_LABELS: Record<string, Pair> = {
  usable: ['有效，可发起开通', 'Valid'],
  conditions_pending: ['有条件通过，待确认条件', 'Conditions pending'],
  expired: ['已过期', 'Expired'],
  consumed: ['已用于开通', 'Used'],
  superseded: ['已被新结论替代', 'Superseded'],
  not_approved: ['尚未审核通过', 'Not approved'],
};

const RESERVATION_STATES: Record<string, Pair> = {
  pending: ['预留中', 'Reserving'],
  held: ['已预留', 'Held'],
  pending_confirmation: ['待人工确认', 'Needs confirmation'],
  allocated: ['已分配', 'Allocated'],
  released: ['已释放', 'Released'],
  expired: ['已过期', 'Expired'],
  failed: ['预留失败', 'Failed'],
};

export const RESOURCE_TYPES: Record<string, Pair> = {
  ip_address: ['IP 地址（子网ID/地址）', 'IP address (subnet/address)'],
  pe_port: ['PE 端口', 'PE port'],
  odf_port: ['ODF 端口', 'ODF port'],
  vlan: ['VLAN', 'VLAN'],
  bandwidth: ['带宽资源', 'Bandwidth'],
  other: ['其他', 'Other'],
};

export const RESULT_FIELD_LABELS: Record<string, Pair> = {
  conclusion: ['核查结论', 'Conclusion'],
  archive_no: ['归档编号', 'Archive number'],
  contract_confirmed: ['合同已确认', 'Contract confirmed'],
  test_report_ref: ['测试报告编号', 'Test report reference'],
  ports: ['端口 / 施工记录', 'Ports / build record'],
  build_record: ['施工记录', 'Build record'],
  manual_evidence: ['人工证据说明', 'Manual evidence'],
  no_device_change: ['无设备变更', 'No device change'],
  decision: ['审核结论', 'Decision'],
  conditions: ['附加条件', 'Conditions'],
  valid_days: ['有效期（天）', 'Valid days'],
};

const EVENT_LABELS: Record<string, Pair> = {
  submitted: ['提交申请', 'Submitted'],
  step_claimed: ['认领', 'Claimed'],
  step_passed: ['通过', 'Passed'],
  step_returned: ['退回', 'Returned'],
  step_rejected: ['拒绝', 'Rejected'],
  withdrawn: ['撤回', 'Withdrawn'],
  resubmitted: ['重新提交', 'Resubmitted'],
  activation_started: ['发起开通', 'Activation started'],
  change_order_linked: ['关联变更单', 'Change order linked'],
  conditions_met: ['条件已确认', 'Conditions met'],
};

export const stepLabel = (key: string | null | undefined, zh: boolean) => pick(STEP_LABELS, key, zh);
export const stepStateLabel = (state: string | null | undefined, zh: boolean) => pick(STEP_STATE_LABELS, state, zh);
export const actionLabel = (action: string, zh: boolean) => pick(ACTION_LABELS, action, zh);
export const businessTypeLabel = (type: string | null | undefined, zh: boolean) => pick(BUSINESS_TYPES, type, zh);
export const serviceTypeLabel = (type: string | null | undefined, zh: boolean) => pick(SERVICE_TYPES, type || 'unknown', zh);
export const checkStateLabel = (state: string | null | undefined, zh: boolean) => pick(CHECK_STATE_LABELS, state, zh);
export const reservationStateLabel = (state: string, zh: boolean) => pick(RESERVATION_STATES, state, zh);
export const resourceTypeLabel = (type: string, zh: boolean) => pick(RESOURCE_TYPES, type, zh);
export const resultFieldLabel = (field: string, zh: boolean) => pick(RESULT_FIELD_LABELS, field, zh);
export const eventLabel = (type: string, zh: boolean) => pick(EVENT_LABELS, type, zh);

/** Request state: closed states get their own label, otherwise "at step X". */
export const workflowStateLabel = (state: string | null | undefined, zh: boolean) => {
  if (state && STATE_LABELS[state]) return pick(STATE_LABELS, state, zh);
  if (state && STEP_LABELS[state]) return zh ? `${STEP_LABELS[state][0]}中` : `At ${STEP_LABELS[state][1]}`;
  return state || '—';
};

export const workflowTone = (state: string | null | undefined): StatusTone => {
  switch (state) {
    case 'completed':
    case 'consumed':
      return 'success';
    case 'rejected':
    case 'terminated':
      return 'danger';
    case 'returned':
    case 'blocked':
      return 'warning';
    case 'cancelled':
      return 'neutral';
    default:
      return 'accent';
  }
};

export const stepTone = (state: string): StatusTone => {
  if (state === 'passed') return 'success';
  if (state === 'rejected') return 'danger';
  if (state === 'returned' || state === 'invalidated') return 'warning';
  if (state === 'ready' || state === 'in_progress') return 'accent';
  return 'neutral';
};

export const checkTone = (state: string | null | undefined): StatusTone => {
  if (state === 'usable') return 'success';
  if (state === 'conditions_pending') return 'warning';
  if (state === 'expired') return 'danger';
  return 'neutral';
};

export const monitoringTone = (status: string | undefined): StatusTone => {
  if (status === 'normal') return 'success';
  if (status === 'degraded' || status === 'stale') return 'warning';
  if (status === 'down') return 'danger';
  return 'neutral';
};

export const reservationTone = (state: string): StatusTone => {
  if (state === 'held' || state === 'allocated') return 'success';
  if (state === 'pending_confirmation' || state === 'pending') return 'warning';
  if (state === 'failed' || state === 'expired') return 'danger';
  return 'neutral';
};

export const CLOSED_STATES = new Set(['completed', 'consumed', 'rejected', 'terminated', 'cancelled']);

export const formatDateTime = (value?: string | null) => {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString('zh-CN', { hour12: false, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
};

export const formatDate = (value?: string | null) => {
  if (!value) return '—';
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(value).trim());
  if (match) {
    const date = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
    return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString('zh-CN');
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleDateString('zh-CN');
};

export const fmtNumber = (value: number | null | undefined, unit: string) =>
  typeof value === 'number' && Number.isFinite(value) ? `${Math.round(value * 10) / 10}${unit}` : '—';
