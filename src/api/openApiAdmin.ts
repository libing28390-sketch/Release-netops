import { apiRequest, buildQueryString } from './http';

export type ExternalResourceType = 'asset' | 'site' | 'rack';
export type ImportJobResourceType = 'asset' | 'site' | 'rack' | 'tag';

export interface OpenAPIScopeOption {
  value: string;
  labelZh: string;
  labelEn: string;
}

export const OPEN_API_SCOPE_OPTIONS: readonly OpenAPIScopeOption[] = [
  { value: 'assets:read', labelZh: '资产读取', labelEn: 'Assets Read' },
  { value: 'assets:write', labelZh: '资产写入', labelEn: 'Assets Write' },
  { value: 'assets:delete', labelZh: '资产删除', labelEn: 'Assets Delete' },
  { value: 'master_data:read', labelZh: '主数据读取', labelEn: 'Master Data Read' },
  { value: 'master_data:write', labelZh: '主数据写入', labelEn: 'Master Data Write' },
  { value: 'master_data:delete', labelZh: '主数据删除', labelEn: 'Master Data Delete' },
  { value: 'tags:create', labelZh: '创建标签', labelEn: 'Tags Create' },
  { value: 'credentials:read', labelZh: '凭据摘要读取', labelEn: 'Credentials Read' },
  { value: 'credentials:bind', labelZh: '绑定凭据', labelEn: 'Credentials Bind' },
  { value: 'identify:trigger', labelZh: '触发识别', labelEn: 'Identify Trigger' },
  { value: 'monitor:enroll', labelZh: '加入监控', labelEn: 'Monitor Enroll' },
  { value: 'import_jobs:read', labelZh: '导入任务查询', labelEn: 'Import Jobs Read' },
  { value: 'import_jobs:write', labelZh: '导入任务提交/重试', labelEn: 'Import Jobs Write' },
] as const;

export interface OpenAPIClient {
  id: string;
  public_id: string;
  name: string;
  tenant_id: string;
  source_code: string;
  key_prefix: string;
  scopes: string[];
  allowed_site_ids: string[];
  writable_fields: string[];
  rate_limit_rpm: number;
  max_active_jobs: number;
  allowed_cidrs: string[];
  is_active: boolean;
  expires_at: string | null;
  revoked_at: string | null;
  last_used_at: string | null;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface OpenAPIClientCreatePayload {
  name: string;
  tenant_id?: string;
  source_code: string;
  scopes: string[];
  allowed_site_ids?: string[];
  writable_fields?: string[];
  rate_limit_rpm?: number;
  max_active_jobs?: number;
  allowed_cidrs?: string[];
  expires_at?: string | null;
}

export interface OpenAPIClientKeyResult {
  client: OpenAPIClient;
  api_key: string;
}

export interface ExternalResourceMapping {
  id: string;
  tenant_id: string;
  resource_type: ExternalResourceType;
  resource_public_id: string;
  source_code: string;
  external_id: string;
  created_at?: string | null;
  last_synced_at?: string | null;
  source_updated_at?: string | null;
}

export interface OpenAPIImportJobSummary {
  total: number;
  created: number;
  updated: number;
  unchanged: number;
  skipped: number;
  conflicts: number;
  invalid: number;
  failed: number;
}

export interface OpenAPIImportJob {
  batch_id: string;
  client_id: string;
  tenant_id: string;
  source_code: string;
  resource_type: ImportJobResourceType | string;
  operation: string;
  dry_run: boolean;
  status: string;
  attempt: number;
  on_conflict: string;
  enrollment_mode: string;
  summary: OpenAPIImportJobSummary;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface OpenAPIImportJobItem {
  id: string;
  batch_id: string;
  row: number;
  row_index: number;
  external_id: string;
  action: string | null;
  resource_public_id: string | null;
  field: string | null;
  code: string | null;
  message: string | null;
  changes: Record<string, unknown>;
  stage_inventory: string;
  stage_identify: string;
  stage_monitor: string;
  retryable: boolean;
}

export interface OpenAPIAuditLog {
  id?: string;
  request_id: string;
  client_id?: string | null;
  tenant_id?: string | null;
  source_code?: string | null;
  method?: string;
  path?: string;
  operation?: string;
  target_type?: string | null;
  target_id?: string | null;
  status_code?: number;
  result?: string;
  ip_address?: string | null;
  diff_json?: Record<string, unknown> | null;
  created_at?: string | null;
}

interface ApiEnvelope<T> {
  success: boolean;
  data: T;
}

const BASE = '/api/open-api';

export async function listOpenApiClients(params?: {
  tenant_id?: string;
  limit?: number;
  offset?: number;
}): Promise<OpenAPIClient[]> {
  const qs = buildQueryString(params);
  const res = await apiRequest<ApiEnvelope<OpenAPIClient[]>>(`${BASE}/clients${qs}`);
  return Array.isArray(res?.data) ? res.data : [];
}

export async function createOpenApiClient(
  payload: OpenAPIClientCreatePayload,
): Promise<OpenAPIClientKeyResult> {
  const res = await apiRequest<ApiEnvelope<OpenAPIClientKeyResult>>(`${BASE}/clients`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  return res.data;
}

export async function rotateOpenApiClientKey(
  clientId: string,
): Promise<OpenAPIClientKeyResult> {
  const res = await apiRequest<ApiEnvelope<OpenAPIClientKeyResult>>(
    `${BASE}/clients/${encodeURIComponent(clientId)}/rotate`,
    { method: 'POST' },
  );
  return res.data;
}

export async function revokeOpenApiClient(clientId: string): Promise<OpenAPIClient> {
  const res = await apiRequest<ApiEnvelope<OpenAPIClient>>(
    `${BASE}/clients/${encodeURIComponent(clientId)}/revoke`,
    { method: 'POST' },
  );
  return res.data;
}

export async function listExternalMappings(params?: {
  tenant_id?: string;
  resource_type?: ExternalResourceType | '';
  source_code?: string;
  external_id?: string;
  limit?: number;
  offset?: number;
}): Promise<ExternalResourceMapping[]> {
  const qs = buildQueryString(params);
  const res = await apiRequest<ApiEnvelope<ExternalResourceMapping[]>>(`${BASE}/mappings${qs}`);
  return Array.isArray(res?.data) ? res.data : [];
}

export async function listOpenApiImportJobs(params?: {
  tenant_id?: string;
  source_code?: string;
  resource_type?: ImportJobResourceType | '';
  status?: string;
  dry_run?: boolean | '';
  limit?: number;
  offset?: number;
}): Promise<OpenAPIImportJob[]> {
  const qs = buildQueryString(params);
  const res = await apiRequest<ApiEnvelope<OpenAPIImportJob[]>>(`${BASE}/import-jobs${qs}`);
  return Array.isArray(res?.data) ? res.data : [];
}

export async function listOpenApiImportJobItems(
  batchId: string,
  params?: {
    action?: string;
    limit?: number;
    offset?: number;
  },
): Promise<{ job: OpenAPIImportJob; items: OpenAPIImportJobItem[] }> {
  const qs = buildQueryString(params);
  const res = await apiRequest<ApiEnvelope<{ job: OpenAPIImportJob; items: OpenAPIImportJobItem[] }>>(
    `${BASE}/import-jobs/${encodeURIComponent(batchId)}/items${qs}`,
  );
  return res.data;
}

export async function listOpenApiAuditLogs(params?: {
  client_id?: string;
  source_code?: string;
  request_id?: string;
  limit?: number;
  offset?: number;
}): Promise<OpenAPIAuditLog[]> {
  const qs = buildQueryString(params);
  const res = await apiRequest<ApiEnvelope<OpenAPIAuditLog[]>>(`${BASE}/audit-logs${qs}`);
  return Array.isArray(res?.data) ? res.data : [];
}
