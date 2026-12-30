/**
 * Business operations API client (resource checks, activations, ownership,
 * customers, workflow templates).  Every call goes through the shared
 * apiRequest so auth, request ids and error contracts match the rest of the app.
 */
import { ApiError, apiRequest, createClientRequestId } from '../../api/http';

export type BusinessKind = 'resource_check' | 'activation';
export type RequestScope = 'all' | 'mine' | 'todo';

export interface Paged<T> { items: T[]; total: number; page: number; page_size: number;}

export interface BusinessRequestRow {
  id: string;
  request_number: string;
  title: string;
  business_kind: BusinessKind;
  workflow_state: string;
  status: string;
  row_version: number;
  requester_username: string;
  created_at: string;
  updated_at: string;
  customer_name: string;
  business_type?: string | null;
  bandwidth_down_bps?: number | null;
  expected_activation_date?: string | null;
  current_step?: string | null;
  current_step_state?: string | null;
  current_step_since?: string | null;
  current_group_name?: string | null;
  assignee_name?: string | null;
  decision?: string | null;
  validity?: string | null;
  valid_until?: string | null;
  check_state?: string | null;
  source_check_id?: string | null;
  source_check_number?: string | null;
}

export interface RequestStep {
  id: string;
  step_key: string;
  ordinal: number;
  action_kind: string;
  attempt: number;
  state: string;
  group_id: string;
  group_name: string;
  actor_name: string;
  assignee_name: string;
  activated_at?: string | null;
  finished_at?: string | null;
  reason?: string;
  result: Record<string, unknown>;
}

export interface TimelineEvent { id: string; event_type: string; actor_username: string; summary: string; created_at: string; details: Record<string, unknown>;}

export interface Endpoint { name: string; site_id?: string | null; address?: string;}

export interface Reservation {
  id: string;
  resource_type: string;
  resource_id: string;
  quantity: number;
  mode: 'automatic' | 'manual';
  state: string;
  expires_at?: string | null;
  failure_reason?: string | null;
}

export interface BusinessRequestDetail {
  id: string;
  request_number: string;
  business_kind: BusinessKind;
  title: string;
  status: string;
  workflow_state: string;
  row_version: number;
  requester_username: string;
  created_at?: string | null;
  updated_at?: string | null;
  details: {
    business_type?: string;
    customer_name?: string;
    endpoint_a?: Endpoint | null;
    endpoint_z?: Endpoint | null;
    bandwidth_down_bps?: number;
    bandwidth_up_bps?: number;
    expected_activation_date?: string;
    access_type?: string;
    sla_requirement?: string;
    requirements?: string;
    contract_ref?: string;
    order_ref?: string;
    [key: string]: unknown;
  };
  steps: RequestStep[];
  current_step: string | null;
  current_group_name: string;
  current_assignee_name: string;
  allowed_actions: string[];
  required_fields: string[];
  timeline: TimelineEvent[];
  // resource check
  check_result?: {
    revision: number;
    decision: string;
    validity: string;
    valid_until: string;
    conditions: string[];
    approved_by: string;
    approved_at: string;
    state: string;
    conditions_confirmed_by?: string | null;
  } | null;
  activation?: { id: string; request_number: string; workflow_state: string } | null;
  can_start_activation?: boolean;
  approved_revision?: number | null;
  can_confirm_conditions?: boolean;
  can_reserve?: boolean;
  reservations?: Reservation[];
  // activation
  source_check?: { id: string; request_number: string } | null;
  change_orders?: { id: string; order_number: string; title: string; status: string }[];
  delivery?: { service_id: string; service_code?: string; service_name?: string; created_at?: string } | null;
  can_link_change_order?: boolean;
}

export interface WorkbenchSummary { pending_for_me: number; open_checks: number; open_activations: number; my_services: number | null; abnormal_services: number | null;}

export interface ResourceCheckInput {
  business_type: string;
  customer_id?: string | null;
  customer_name: string;
  endpoint_a: Endpoint;
  endpoint_z: Endpoint | null;
  bandwidth_down_bps: number;
  bandwidth_up_bps: number;
  expected_activation_date: string;
  access_type?: string;
  sla_requirement?: string;
  requirements?: string;
}

export interface Customer { id: string; customer_code: string; name: string; status: 'active' | 'inactive'; contact_name?: string; contact_phone?: string;}

export interface ServiceOwnerRow {
  id: string;
  service_code: string;
  name: string;
  service_type: string;
  status: string;
  customer_id?: string | null;
  customer_name?: string | null;
  assignment_id?: string | null;
  sales_user_id?: string | null;
  sales_name?: string | null;
  sales_status?: string | null;
  assigned_at?: string | null;
}

export interface SalesOption { id: string; display_name: string;}

export interface AssignmentHistoryRow {
  id: string;
  sales_user_id: string;
  sales_name?: string;
  assigned_by: string;
  assigned_at: string;
  revoked_at?: string | null;
  revoked_by?: string | null;
  reason?: string;
  revoke_reason?: string;
}

export interface EvidenceSourceRow {
  id: string;
  source_kind: 'line_probe' | 'nqa';
  source_ref: string;
  path_scope: string;
  direction: string;
  freshness_window_sec: number;
  enabled: boolean;
  approved_by: string;
  approved_at: string;
  watermark?: string | null;
  current: boolean;
}

export interface TemplateStepRow {
  step_key: string;
  ordinal: number;
  action_kind: string;
  group_id: string;
  group_name?: string | null;
  required_fields: string[];
  allowed_return_step?: string | null;
  due_minutes?: number | null;
  member_count?: number;
}

export interface WorkflowTemplateRow {
  id: string;
  template_key: string;
  name: string;
  business_kind: BusinessKind;
  current_version: number;
  published_by?: string;
  published_at?: string;
  steps: TemplateStepRow[];
}

export interface AssignmentGroup { id: string; name: string; description?: string; member_count: number;}

export interface MyServiceEndpoint { endpoint_key: string; name: string; site_name?: string | null;}

export interface MyServiceItem {
  id: string;
  service_code: string;
  name: string;
  service_type: string;
  status: string;
  delivery_status?: string;
  customer_name?: string | null;
  contracted_down_bps?: number | null;
  contracted_up_bps?: number | null;
  updated_at?: string;
  monitoring_status?: string;
  last_sample_at?: string | null;
  latest_rtt_ms?: number | null;
  latest_loss_percent?: number | null;
  utilization_percent?: number | null;
  endpoints?: MyServiceEndpoint[];
}

export interface QualityPoint { observed_at: string; path_scope: string; status: string; valid: boolean; rtt_ms: number | null; loss_percent: number | null;}

/** Error code from either the platform error contract or a FastAPI detail object. */
export function errorCode(error: unknown): string | undefined {
  if (!(error instanceof ApiError)) return undefined;
  if (error.code) return error.code;
  const detail = error.detail as { code?: unknown } | null | undefined;
  return detail && typeof detail === 'object' && typeof detail.code === 'string' ? detail.code : undefined;
}

export type LoadFailure = 'forbidden' | 'disabled' | 'not_found' | 'error';

export function classifyFailure(error: unknown): LoadFailure {
  if (errorCode(error) === 'BUSINESS_OPS_DISABLED') return 'disabled';
  if (error instanceof ApiError && (error.status === 401 || error.status === 403)) return 'forbidden';
  if (error instanceof ApiError && error.status === 404) return 'not_found';
  return 'error';
}

export const newIdempotencyKey = () => createClientRequestId('biz');

const qs = (params: Record<string, string | number | undefined | null>) => {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => { if (value !== undefined && value !== null && value !== '') search.set(key, String(value)); });
  const text = search.toString();
  return text ? `?${text}` : '';
};

export interface ServiceChangeRow {
  id: string;
  service_id: string;
  change_type: 'activation' | 'upgrade' | 'downgrade' | 'relocate' | 'suspend' | 'resume' | 'retire' | 'other';
  before_down_bps: number | null;
  before_up_bps: number | null;
  after_down_bps: number | null;
  after_up_bps: number | null;
  effective_date: string;
  reason: string;
  ticket_ref: string;
  actor_username: string;
  created_at: string;
}

const json = (method: string, body: unknown, headers: Record<string, string> = {}): RequestInit => ({ method, headers, body: JSON.stringify(body), });

export const businessApi = {
  listRequests: (params: { kind?: BusinessKind | ''; scope?: RequestScope; state?: string; search?: string; page?: number; page_size?: number }, signal?: AbortSignal) =>
    apiRequest<Paged<BusinessRequestRow>>(`/api/business/requests${qs(params)}`, { signal }),
  getRequest: (id: string, signal?: AbortSignal) => apiRequest<BusinessRequestDetail>(`/api/business/requests/${encodeURIComponent(id)}`, { signal }),
  act: (id: string, body: { action: string; expected_version: number; reason?: string; result?: Record<string, unknown> }, idempotencyKey?: string) =>
    apiRequest(`/api/business/requests/${encodeURIComponent(id)}/actions`, json('POST', body, { 'Idempotency-Key': idempotencyKey || newIdempotencyKey() })),
  createCheck: (body: ResourceCheckInput, idempotencyKey: string) =>
    apiRequest<{ id: string; request_number: string }>('/api/business/resource-checks', json('POST', body, { 'Idempotency-Key': idempotencyKey })),
  reserve: (id: string, items: { resource_type: string; resource_id: string; quantity?: number }[]) =>
    apiRequest<{ items: Reservation[] }>(`/api/business/resource-checks/${encodeURIComponent(id)}/reservations`, json('POST', { items })),
  confirmConditions: (id: string, note: string) =>
    apiRequest(`/api/business/resource-checks/${encodeURIComponent(id)}/conditions-met`, json('POST', { note })),
  startActivation: (id: string, body: { approved_revision: number; contract_ref?: string; order_ref?: string }, idempotencyKey?: string) =>
    apiRequest<{ id: string; request_number: string }>(`/api/business/resource-checks/${encodeURIComponent(id)}/activations`,
      json('POST', body, { 'Idempotency-Key': idempotencyKey || newIdempotencyKey() })),
  linkChangeOrder: (id: string, orderNumber: string) =>
    apiRequest(`/api/business/activations/${encodeURIComponent(id)}/change-orders`, json('POST', { order_number: orderNumber })),
  workbenchSummary: (signal?: AbortSignal) => apiRequest<WorkbenchSummary>('/api/business/workbench/summary', { signal }),
  // sales
  myServices: (params: { search?: string; page?: number; page_size?: number }, signal?: AbortSignal) =>
    apiRequest<Paged<MyServiceItem>>(`/api/business/my-services${qs(params)}`, { signal }),
  myServiceQuality: (id: string, range: string, signal?: AbortSignal) =>
    apiRequest<{ points: QualityPoint[] }>(`/api/business/my-services/${encodeURIComponent(id)}/quality${qs({ range })}`, { signal }),
  myServiceChanges: (id: string, signal?: AbortSignal) =>
    apiRequest<{ items: ServiceChangeRow[] }>(`/api/business/my-services/${encodeURIComponent(id)}/changes`, { signal }),
  // administrators
  settings: (signal?: AbortSignal) => apiRequest<{ enabled: boolean }>('/api/business/settings', { signal }),
  setEnabled: (enabled: boolean) => apiRequest<{ enabled: boolean }>('/api/business/settings', json('PUT', { enabled })),
  customers: (params: { search?: string; page?: number; page_size?: number }, signal?: AbortSignal) =>
    apiRequest<Paged<Customer>>(`/api/business/customers${qs(params)}`, { signal }),
  createCustomer: (body: { customer_code: string; name: string; contact_name?: string; contact_phone?: string }) =>
    apiRequest<Customer>('/api/business/customers', json('POST', body)),
  updateCustomer: (id: string, body: { name: string; contact_name: string; contact_phone: string; status: 'active' | 'inactive' }) =>
    apiRequest<Customer>(`/api/business/customers/${encodeURIComponent(id)}`, json('PUT', body)),
  services: (params: { search?: string; owner?: string; page?: number; page_size?: number }, signal?: AbortSignal) =>
    apiRequest<Paged<ServiceOwnerRow>>(`/api/business/services${qs(params)}`, { signal }),
  salesOptions: (signal?: AbortSignal) => apiRequest<{ items: SalesOption[] }>('/api/business/sales-options', { signal }),
  assign: (serviceId: string, body: { sales_user_id: string | null; expected_assignment_id: string | null; reason: string }) =>
    apiRequest(`/api/business/services/${encodeURIComponent(serviceId)}/sales-assignment`, json('PUT', body)),
  assignmentHistory: (serviceId: string, signal?: AbortSignal) =>
    apiRequest<{ items: AssignmentHistoryRow[] }>(`/api/business/services/${encodeURIComponent(serviceId)}/sales-assignment-history`, { signal }),
  evidenceSources: (serviceId: string, signal?: AbortSignal) =>
    apiRequest<{ items: EvidenceSourceRow[] }>(`/api/business/services/${encodeURIComponent(serviceId)}/evidence-sources`, { signal }),
  addEvidenceSource: (serviceId: string, body: { source_kind: string; source_ref: string; path_scope: string; direction: string; freshness_window_sec: number }) =>
    apiRequest(`/api/business/services/${encodeURIComponent(serviceId)}/evidence-sources`, json('POST', body)),
  serviceChanges: (serviceId: string, signal?: AbortSignal) =>
    apiRequest<{ items: ServiceChangeRow[] }>(`/api/business/services/${encodeURIComponent(serviceId)}/changes`, { signal }),
  addServiceChange: (serviceId: string, body: { change_type: string; after_down_bps?: number | null; after_up_bps?: number | null; effective_date?: string; reason: string; ticket_ref?: string }) =>
    apiRequest<ServiceChangeRow>(`/api/business/services/${encodeURIComponent(serviceId)}/changes`, json('POST', body)),
  templates: (signal?: AbortSignal) => apiRequest<{ items: WorkflowTemplateRow[] }>('/api/business/workflow-templates', { signal }),
  groups: (signal?: AbortSignal) => apiRequest<{ items: AssignmentGroup[] }>('/api/business/assignment-groups', { signal }),
  publishTemplate: (body: { template_key: string; name: string; business_kind: BusinessKind; steps: Omit<TemplateStepRow, 'group_name' | 'member_count'>[] }) =>
    apiRequest<{ version: number }>('/api/business/workflow-templates', json('POST', body)),
};

