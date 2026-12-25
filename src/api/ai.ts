import { apiRequest, authHeaders, buildQueryString, createClientRequestId, createCrudClient, type QueryParams } from './http';
import { readSSEStream } from './sseParser';

type Rec = Record<string, unknown>;
type AnyRec = Record<string, any>;
type PagedMeta = { page: number; page_size: number; total: number; total_pages: number; sort_by?: string; sort_order?: string };
type ApiEnvelope<T> = { success: boolean; data: T; message?: string; meta?: { pagination?: PagedMeta } };
export interface AISecurityPage<T> { items: T[]; total: number; page: number; page_size: number; total_pages: number }

interface HealthMeta { health_status?: string; last_health_check_at?: string | null; last_success_at?: string | null; last_error_code?: string | null }
interface SlaMeta { sla_window_hours?: number; sla_check_count?: number; sla_success_count?: number; sla_failure_count?: number; sla_availability_percent?: number | null; sla_avg_latency_ms?: number | null }

const enc = (v: string | number) => encodeURIComponent(String(v));
const cleanParams = (q: Record<string, string | number | boolean | null | undefined> = {}): QueryParams => {
  const out: QueryParams = {};
  for (const [k, v] of Object.entries(q)) {
    if (typeof v === 'boolean' || typeof v === 'number') out[k] = v;
    else if (typeof v === 'string' && v.trim()) out[k] = v.trim();
  }
  return out;
};
const getJson = <T>(url: string, params?: Record<string, string | number | boolean | null | undefined>, init?: RequestInit) =>
  apiRequest<T>(`${url}${buildQueryString(cleanParams(params))}`, init);
const postJson = <T>(url: string, body?: unknown, init?: RequestInit) =>
  apiRequest<T>(url, { method: 'POST', ...(body !== undefined ? { body: JSON.stringify(body) } : {}), ...init });
const putJson = <T>(url: string, body: unknown, init?: RequestInit) => apiRequest<T>(url, { method: 'PUT', body: JSON.stringify(body), ...init });
const patchJson = <T>(url: string, body: unknown, init?: RequestInit) => apiRequest<T>(url, { method: 'PATCH', body: JSON.stringify(body), ...init });
const delJson = <T = void>(url: string, init?: RequestInit) => apiRequest<T>(url, { method: 'DELETE', ...init });
const unwrap = <T>(payload: T | ApiEnvelope<T>): T =>
  payload && typeof payload === 'object' && 'success' in payload && 'data' in payload ? (payload as ApiEnvelope<T>).data : payload as T;

const providersClient = createCrudClient<AIProvider, Partial<AIProvider> & { api_key?: string; default_model_code?: string }, Partial<AIProvider> & { api_key?: string }>('/api/ai/providers');
const modelsClient = createCrudClient<AIModel>('/api/ai/models');
const promptsClient = createCrudClient<AIPrompt, Partial<AIPrompt> & { change_reason?: string }>('/api/ai/prompts');
const conversationsClient = createCrudClient<AIConversationSummary, { title: string }, { title: string }>('/api/v1/ai/conversations');

// --- Providers, Models, Routes, Security, Prompts, Analysis, Usage ---
export interface AIProvider extends HealthMeta {
  id: string; name: string; provider_type: string; base_url?: string; api_key_masked?: string;
  timeout: number; max_retries: number; proxy_url?: string; enabled: boolean; created_by?: string;
  created_at: string; updated_at: string; tags?: string[]; data_region?: string; allowed_data_classification?: string;
  no_training_confirmed?: boolean; retention_days?: number | null; data_processing_agreement_ref?: string | null;
  agreement_reviewed_at?: string | null; approved_endpoint_patterns?: string[];
}
export interface AIProviderPage extends AISecurityPage<AIProvider> { facets?: { data_regions?: string[]; health_statuses?: string[]; provider_types?: string[]; tags?: string[] };}
export interface AIProviderDeletePreview {
  provider_id: string; provider_name: string; enabled: boolean; model_count: number;
  models: Array<{ id: string; name: string; enabled: boolean }>; route_count: number;
  routes: Array<{ scene: string; model_id: string; fallback_model_id?: string | null }>; can_delete: boolean;
}
export interface AIModel extends HealthMeta, SlaMeta {
  id: string; provider_id: string; name: string; model_code: string; model_type: string;
  thinking_supported: boolean; tool_call_supported: boolean; json_supported: boolean;
  context_length: number; max_output_tokens: number; default_temperature: number; default_max_tokens: number;
  enabled: boolean; is_default: boolean; priority: number; created_at: string; updated_at: string;
  stream_supported?: boolean; display_name?: string; cost_input_per_1k?: number; cost_output_per_1k?: number; last_latency_ms?: number | null;
}
export interface AIModelHealthCheckResponse extends SlaMeta {
  model_id: string; model_name?: string | null; model_code?: string | null; success: boolean;
  health_status: string; latency_ms: number; last_health_check_at?: string | null; error_code?: string | null; message: string;
  sla_window_hours: number; sla_check_count: number; sla_success_count: number; sla_failure_count: number;
}
export interface AIModelHealthTimelinePoint {
  bucket_date: string; status: string; check_count: number; success_count: number; failure_count: number;
  availability_percent?: number | null; avg_latency_ms?: number | null;
}
export interface AIModelHealthService {
  model_id: string; provider_id: string; provider_name: string; model_name: string; model_code: string;
  model_type: string; enabled: boolean; health_status: string; last_health_check_at?: string | null;
  window_check_count: number; window_success_count: number; window_failure_count: number;
  window_availability_percent?: number | null; window_avg_latency_ms?: number | null; timeline: AIModelHealthTimelinePoint[];
}
export interface AIModelHealthSummary {
  window_days: number; window_start: string; generated_at: string; overall_status: string;
  service_count: number; monitored_service_count: number; checked_service_count: number;
  total_check_count: number; total_success_count: number; total_failure_count: number;
  availability_percent?: number | null; avg_latency_ms?: number | null; services: AIModelHealthService[];
}
export interface AIModelDeletePreview {
  model_id: string; model_name: string; model_code: string; route_count: number;
  routes: Array<{ scene: string; model_id: string; fallback_model_id?: string | null }>; message_count: number; can_delete: boolean;
}
export interface AIModelRoute extends HealthMeta {
  id: string; scene: string; model_id: string; fallback_model_id?: string; enabled: boolean;
  priority?: number; data_classification?: string; created_at: string; updated_at: string;
  tags?: string[]; data_region?: string; allowed_data_classification?: string;
}
export interface AISecurityPolicy {
  external_ai_enabled: boolean; kill_switch: boolean; max_payload_bytes: number;
  identifiers_must_be_tokenized: boolean; allow_sensitive_minimization: boolean; allowed_provider_types: string[];
  policy_version?: string; allowed_classifications?: string[]; allowed_data_regions?: string[];
  provider_kill_switches?: Record<string, boolean>; tenant_kill_switches?: Record<string, boolean>;
  deployment?: { provider_type_allowlist_count?: number; provider_endpoint_allowlist_configured?: boolean; provider_endpoint_allowlist_count?: number; outbound_web_proxy_configured?: boolean };
  dev_passthrough?: { supported: boolean; configured: boolean; enabled: boolean; expires_at?: string | null; remaining_seconds: number; max_minutes: number; environment: string; mode?: 'blacklist' | string };
}
export interface AISecurityDryRunResult {
  decision: string; max_data_level: string; finding_categories: string[]; payload_bytes?: number;
  reason?: string; reason_code?: string; user_message?: string; external_call_made: false; security_mode?: 'blacklist' | 'classification' | string;
}
export interface AIPrompt {
  id: string; code: string; name: string; scene: string; vendor: string; platform: string;
  system_prompt: string; user_prompt_template: string; output_schema: string; temperature: number;
  max_tokens: number; version: number; enabled: boolean; created_by?: string; created_at: string; updated_at: string;
}
export interface CommandAnalysisRequest { command: string; output: string; vendor?: string; platform?: string }
export interface CommandAnalysisResponse { request_id: string; command_purpose: string; summary: string; important_fields: AnyRec[]; abnormalities: string[]; recommendations: string[] }
export interface ConfigAnalysisRequest { config_text: string; vendor?: string; platform?: string }
export interface ConfigAnalysisResponse { request_id: string; summary: string; routing_protocols: string[]; security_risks: AnyRec[]; network_services: string[]; management_services: string[]; risk_items: AnyRec[]; recommendations: string[] }
export interface DiffAnalysisRequest { diff_text: string; vendor?: string; platform?: string }
export interface DiffAnalysisResponse { request_id: string; summary: string; risk_level: 'LOW' | 'MEDIUM' | 'HIGH' | 'CRITICAL'; changes: Array<{ type: string; risk: string; description: string; possible_impact: string[] }>; affected_services: string[]; verification_commands: string[]; rollback_recommendation: string[] }
export interface AlarmAnalysisRequest { alarm_title: string; severity: string; fingerprint?: string; raw_content?: string; context_data?: AnyRec }
export interface AlarmAnalysisResponse { request_id: string; incident_summary: string; suspected_root_cause: string; confidence: number; evidence: string[]; affected_scope: string[]; recommended_actions: string[] }
export interface AIUsageSummary {
  total_requests: number; total_input_tokens: number; total_output_tokens: number; total_tokens: number;
  avg_latency_ms: number; scene_breakdown: Record<string, number>; estimated_cost_usd?: number;
  daily_estimated_cost_usd?: number; budget_usd?: number; budget_percent?: number; budget_alert?: boolean;
  provider_breakdown?: Record<string, { requests: number; success?: number; errors?: number; error_rate?: number; input_tokens: number; output_tokens: number; estimated_cost_usd: number; avg_latency_ms: number }>;
}
export interface AgentRunResponse {
  run_id: string; agent_code: string; question: string; status: string;
  steps: Array<{ step_no: number; step_type?: string; tool_name?: string; tool_input?: any; tool_output?: any; status?: string }>;
  final_result: string;
}
export interface AIProviderKeyVersion { key_version: number; status: 'active' | 'retired' | 'invalidated' | string; created_by?: string | null; created_at?: string | null; retired_at?: string | null; invalidated_at?: string | null; ciphertext_retained: boolean }
export interface AIProviderKeyAuditEntry { key_version?: number | null; action: 'rotate' | 'invalidate' | string; actor?: string | null; reason_code?: string | null; created_at?: string | null }
export interface AIProviderKeyHistory { provider_id: string; retention_days: number; versions: AIProviderKeyVersion[]; audit: AIProviderKeyAuditEntry[] }
export interface AIPlatformMetrics {
  requests: Record<string, number>;
  by_scene: Record<string, { requests: number; avg_latency_ms: number; p95_latency_ms: number }>;
  providers?: Record<string, { requests: number; success: number; errors: number; error_rate: number; avg_latency_ms: number; p95_latency_ms: number; input_tokens: number; output_tokens: number; estimated_cost_usd: number }>;
  limits?: Record<string, number>; fallbacks?: Record<string, number>;
  retrieval?: { queries: number; no_match: number; no_match_rate: number; wrong_vendor: number; version_conflict: number; low_confidence: number; errors: number };
  jobs?: {
    events: Record<string, number>; queues: Record<string, Record<string, number>>;
    observability?: { observed_at: string; sources: Record<string, string>; queues: Record<string, Record<string, number>>; alerts: Array<{ code: string; severity: string; kind: string; value: number; threshold: number; message: string }>; alert_thresholds: { backlog: number; failed: number; lease_anomalies: number } };
  };
  database?: {
    backend: string; status: string; read_only?: boolean; production_authority?: string;
    relation_stats?: { status: string; tables?: Array<{ table: string; status: string; live_rows?: number; dead_rows?: number; total_bytes?: number; index_bytes?: number; dead_to_live_ratio?: number; vacuum_signal?: string | null }> };
    cache?: { status: string; hits?: number; reads?: number; hit_rate?: number };
    slow_queries?: { status: string; threshold_ms?: number; sample_size?: number; slow_query_count?: number; query_text_included?: boolean };
    capacity?: { status: string; database_bytes?: number; budget_bytes?: number; usage_ratio?: number; synthetic_rows_inserted?: boolean };
  };
  tools: Record<string, number>; agents: Record<string, number>; cache: { hits: number; misses: number; note?: string };
}
export interface AISecurityEvent { id: string; request_id: string; policy_version: string; classification: string; data_region: string; decision: string; disposition: string; provider_id?: string | null; model_id?: string | null; finding_categories: string[]; payload_bytes: number; error_code?: string | null; created_at: string }
export interface AISecurityIncident { id: string; task_id?: string | null; request_id?: string | null; incident_type: string; severity: string; category: string; status: string; created_at: string; resolved_at?: string | null; resolved_by?: string | null }
export interface AIProviderCatalogModel { model_code: string; name: string; model_type: 'chat' | 'embedding' | 'rerank' | 'unknown'; already_registered: boolean }
export interface AIProviderModelImportItem { model_code: string; name: string; model_type: 'chat' | 'embedding' | 'reasoning' | 'rerank' }
export interface AIPromptPage extends AISecurityPage<AIPrompt> {
  filters?: { search?: string; scene?: string; enabled?: boolean | null };
  facets?: { total_all?: number; enabled_count?: number; max_version?: number; scene_counts?: Record<string, number> };
}
export interface AIPromptVersion { id: string; prompt_id: string; version: number; system_prompt: string; user_prompt_template: string; output_schema: string; temperature: number; max_tokens: number; created_by?: string; created_at: string; change_reason?: string | null; change_type?: string | null; restored_from_version?: number | null }
export interface AIPromptVersionCompare { prompt_id: string; left: AIPromptVersion; right: AIPromptVersion; changed_fields: string[]; diff: Record<string, string[]> }
export interface AIPromptAuditEvent { id: string; event_type: string; category: string; severity: string; status: string; actor_username?: string | null; actor_role?: string | null; target_type?: string | null; target_id?: string | null; target_name?: string | null; summary: string; details: Rec; before: Rec; after: Rec; created_at: string }
export type AIPromptAuditPage = AISecurityPage<AIPromptAuditEvent>;
export interface AIAuditLog { id: string; request_id: string; user_id?: string | null; scene: string; provider_id?: string | null; provider_name?: string | null; model_id?: string | null; model_name?: string | null; model_code?: string | null; prompt_id?: string | null; input_tokens?: number | null; output_tokens?: number | null; cached_tokens?: number | null; latency_ms?: number | null; status: string; error_code?: string | null; error_message?: string | null; created_at: string }

export const getAIProviders = () => providersClient.list();
export const getAIProvidersPage = (query: { page?: number; page_size?: number; search?: string; data_region?: string; health_status?: string; enabled?: boolean; provider_type?: string; tag?: string } = {}) =>
  getJson<AIProviderPage>('/api/ai/providers', query);
export const createAIProvider = (data: Partial<AIProvider> & { api_key?: string; default_model_code?: string }) => providersClient.create(data);
export const updateAIProvider = (id: string, data: Partial<AIProvider> & { api_key?: string }) => providersClient.update(id, data);
export const deleteAIProvider = (id: string) => providersClient.remove(id);
export const testAIProvider = (id: string) =>
  postJson<{ success: boolean; latency_ms: number; message: string; model_tested?: string | null; sample_response?: string | null; error_code?: string | null }>(`/api/ai/providers/${id}/test`);
export const rotateAIProviderKey = (id: string, api_key: string) => postJson<AIProvider>(`/api/ai/providers/${id}/rotate-key`, { api_key });
export const invalidateAIProviderKey = (id: string, reason?: string) =>
  postJson<AIProvider>(`/api/ai/providers/${id}/invalidate-key`, reason?.trim() ? { reason: reason.trim() } : {});
export const getAIProviderKeyHistory = (id: string) => apiRequest<AIProviderKeyHistory>(`/api/ai/providers/${enc(id)}/key-history`);
export const getAIProviderDeletePreview = (id: string) => apiRequest<AIProviderDeletePreview>(`/api/ai/providers/${id}/delete-preview`);

export const getAISecurityPolicy = () => apiRequest<AISecurityPolicy>('/api/ai/security/policy');
export const updateAISecurityPolicy = (payload: Partial<AISecurityPolicy>) => putJson<AISecurityPolicy>('/api/ai/security/policy', payload);
export const setAIKillSwitch = (enabled: boolean, reason?: string) => postJson<{ enabled: boolean }>('/api/ai/security/kill-switch', { enabled, reason });
export const setAITenantKillSwitch = (tenantId: string, enabled: boolean, reason?: string) =>
  postJson<{ tenant_id: string; enabled: boolean }>('/api/ai/security/tenant-kill-switch', { tenant_id: tenantId, enabled, reason });
export const setAIDevPassthrough = (enabled: boolean, durationMinutes?: number) =>
  postJson<NonNullable<AISecurityPolicy['dev_passthrough']>>('/api/ai/security/dev-passthrough', { enabled, duration_minutes: durationMinutes });
export const testAISecurityPayload = (messages: Array<{ role: string; content: string }>, tools?: unknown[]) =>
  postJson<AISecurityDryRunResult>('/api/ai/security/test-payload', { messages, tools });
export const getAISecurityEvents = (limit = 100, offset = 0) => apiRequest<AISecurityEvent[]>(`/api/ai/security/events?limit=${limit}&offset=${offset}`);
export const getAISecurityEventsPage = (query: { page?: number; page_size?: number; search?: string; decision?: string; classification?: string } = {}) =>
  getJson<AISecurityPage<AISecurityEvent>>('/api/ai/security/events/page', query);
export async function exportAISecurityEvents(): Promise<string> {
  const response = await fetch('/api/ai/security/events/export', { headers: { Authorization: `Bearer ${localStorage.getItem('netops_token') || localStorage.getItem('token') || ''}` } });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.text();
}
export const getAISecurityIncidents = (status = '') => getJson<AISecurityIncident[]>('/api/ai/security/incidents', { status });
export const getAISecurityIncidentsPage = (query: { page?: number; page_size?: number; search?: string; status?: string; severity?: string } = {}) =>
  getJson<AISecurityPage<AISecurityIncident>>('/api/ai/security/incidents/page', query);
export const resolveAISecurityIncident = (id: string) =>
  postJson<{ id: string; status: string; resolved_at: string }>(`/api/ai/security/incidents/${enc(id)}/resolve`);

export const getAIModels = () => modelsClient.list();
export const getAIProviderModelCatalog = (providerId: string) =>
  apiRequest<{ items: AIProviderCatalogModel[]; source?: 'account' | 'public' }>(`/api/ai/models/catalog/${enc(providerId)}`);
export const importAIProviderModels = (providerId: string, items: AIProviderModelImportItem[]) =>
  postJson<{ created: number; skipped: number }>(`/api/ai/models/catalog/${enc(providerId)}/import`, { items });
export const createAIModel = (data: Partial<AIModel>) => modelsClient.create(data);
export const updateAIModel = (id: string, data: Partial<AIModel>) => modelsClient.update(id, data);
export const deleteAIModel = (id: string) => modelsClient.remove(id);
export const getAIModelDeletePreview = (id: string) => apiRequest<AIModelDeletePreview>(`/api/ai/models/${id}/delete-preview`);
export const checkAIModelHealth = (id: string) => postJson<AIModelHealthCheckResponse>(`/api/ai/models/${id}/health-check`);
export const checkAllEnabledAIModelsHealth = () => postJson<{ checked: number; healthy: number; unhealthy: number; skipped: number }>('/api/ai/models/health-check-all');
export const getAIModelHealthSummary = (windowDays = 90) =>
  apiRequest<AIModelHealthSummary>(`/api/ai/models/health-summary?window_days=${enc(windowDays)}`);
export const getAIModelRoutes = () => apiRequest<AIModelRoute[]>('/api/ai/models/routes');
export const upsertAIModelRoute = (data: Partial<AIModelRoute>) => postJson<AIModelRoute>('/api/ai/models/routes', data);
export const deleteAIModelRoute = (scene: string) => delJson<void>(`/api/ai/models/routes/${enc(scene)}`);
export const setAIUserDefaultModel = (model_id: string) =>
  postJson<{ model_id: string; tenant_id: string; updated_at: string }>('/api/ai/models/preferences/default', { model_id });
export const setAIModelAccess = (id: string, data: { tenant_id?: string; subject_type: 'role' | 'user' | 'tenant'; subject_id: string; allow_access: boolean }) =>
  postJson<any>(`/api/ai/models/${id}/access`, data);

export const getAIPrompts = () => promptsClient.list();
export const getAIPromptsPage = (query: { page?: number; page_size?: number; search?: string; scene?: string; enabled?: boolean } = {}) =>
  getJson<AIPromptPage>('/api/ai/prompts', query);
export const createAIPrompt = (data: Partial<AIPrompt> & { change_reason?: string }) => promptsClient.create(data);
export const updateAIPrompt = (id: string, data: Partial<Omit<AIPrompt, 'id' | 'code' | 'version' | 'created_by' | 'created_at' | 'updated_at'>> & { expected_version?: number; change_reason?: string }) =>
  putJson<AIPrompt>(`/api/ai/prompts/${enc(id)}`, data);
export const getAIPromptVersions = (id: string) => apiRequest<AIPromptVersion[]>(`/api/ai/prompts/${enc(id)}/versions`);
export const copyAIPrompt = (id: string, data: { code: string; name?: string; change_reason?: string }) => postJson<AIPrompt>(`/api/ai/prompts/${enc(id)}/copy`, data);
export const compareAIPromptVersions = (id: string, leftVersion: number, rightVersion: number) =>
  apiRequest<AIPromptVersionCompare>(`/api/ai/prompts/${enc(id)}/versions/compare?left_version=${leftVersion}&right_version=${rightVersion}`);
export const restoreAIPromptVersion = (id: string, version: number, data: { change_reason: string; expected_current_version?: number }) =>
  postJson<AIPrompt>(`/api/ai/prompts/${enc(id)}/versions/${version}/restore`, data);
export const getAIPromptAudit = (id: string, query: { page?: number; page_size?: number; search?: string } = {}) =>
  getJson<AIPromptAuditPage>(`/api/ai/prompts/${enc(id)}/audit`, query);

export const analyzeCommand = (data: CommandAnalysisRequest) => postJson<CommandAnalysisResponse>('/api/ai/analyze/command', data);
export const analyzeConfig = (data: ConfigAnalysisRequest) => postJson<ConfigAnalysisResponse>('/api/ai/analyze/config', data);
export const analyzeDiff = (data: DiffAnalysisRequest) => postJson<DiffAnalysisResponse>('/api/ai/analyze/diff', data);
export const analyzeAlarm = (data: AlarmAnalysisRequest) => postJson<AlarmAnalysisResponse>('/api/ai/analyze/alarm', data);
export const getAIUsageSummary = () => apiRequest<AIUsageSummary>('/api/ai/usage/summary');
export const getAIAuditLogs = (limit = 50) => apiRequest<AIAuditLog[]>(`/api/ai/audit?limit=${limit}`);
export const getAIPlatformMetrics = () => apiRequest<AIPlatformMetrics>('/api/ai/metrics');

// --- P2 Copilot, Conversations & SSE Streaming ---
export type AssistantProcessStepStatus = 'running' | 'completed' | 'error';
export type AIExecutionMode = 'local_knowledge' | 'local_operation' | 'local_clarification' | 'local_sensitive_identifier' | 'local_security_block' | 'provider_generated' | 'local_fallback' | 'legacy_unknown';
export type AITokenSource = 'provider_reported' | 'estimated' | 'local_zero';
export type AIConversationStatus = 'active' | 'archived';

interface StreamEventHeader { event_version?: string; stream_id?: string; sequence?: number }
export interface AssistantProcessStep extends StreamEventHeader { id: string; label: string; status: AssistantProcessStepStatus; detail?: string; operation?: string; command?: string }
export interface AssistantStreamDoneMeta extends StreamEventHeader {
  finish_reason?: string; status?: 'completed' | 'cancelled' | 'error' | string; duration_ms?: number; latency_ms?: number;
  input_tokens?: number; output_tokens?: number; cached_tokens?: number; model_id?: string; provider_id?: string;
  route_reason?: string; execution_mode?: AIExecutionMode; external_egress?: boolean; token_source?: AITokenSource;
}
export interface AssistantStreamCitation extends StreamEventHeader { index?: number; citation: Rec }
export interface AssistantClarificationOption { field?: string; value: string; label: string }
export interface AssistantClarification {
  required?: boolean; state_id?: string | null; revision?: number; request_kind?: string; risk?: string;
  risk_level?: 'R0' | 'R1' | 'R2' | 'R3' | 'R4' | string; intent?: string; requires_confirmation?: boolean;
  reason_code?: string | null; missing_fields?: string[]; recognized_fields?: Record<string, string>;
  question?: string; options?: AssistantClarificationOption[]; allow_free_text?: boolean;
  allow_generic_reference?: boolean; retrieval_allowed?: boolean; expires_at?: string | null;
}
export interface AssistantClarificationAnswer { state_id?: string; revision?: number; values?: Record<string, string>; action?: 'submit' | 'cancel' }
export interface AssistantRetrievalTrace {
  request_id?: string | null; trace_id?: string | null; source?: 'local_rag' | string; status?: 'hit' | 'no_match' | 'not_run' | string;
  metadata_candidate_documents?: number; candidate_count?: number; dedup_document_count?: number; final_document_count?: number;
  vector_top_n?: number; request?: Rec; resolution?: { ambiguous?: boolean; platform_candidates?: string[]; evidence?: string };
  clarification_required?: boolean; content_retrieval_skipped?: boolean; clarification?: AssistantClarification;
  runtime?: { quality?: { no_match?: boolean; wrong_vendor_count?: number; version_conflict_count?: number; low_confidence_count?: number; low_confidence_threshold?: number; top_relevance_score?: number | null; error?: boolean } };
}
export interface CopilotContract {
  contract_version?: string; intent?: string; risk?: string; confirmed_facts?: string[]; assumptions?: string[];
  confidence?: number; required_evidence?: string[]; clarification?: AssistantClarification; next_checks?: string[]; source_labels?: string[];
  recognized?: { vendor?: string; model?: string; os?: string; version?: string; ambiguous_candidates?: string[] };
  runtime?: { device_connected?: boolean; cli_executed?: boolean; external_egress?: boolean; provider_id?: string; model_id?: string; execution_mode?: AIExecutionMode; input_tokens?: number; output_tokens?: number; latency_ms?: number; knowledge_fallback?: 'cloud_web_reference' | 'cloud_general_reference' | null };
  context_budget?: { limit_chars?: number; used_chars?: number; truncated?: boolean; summary?: string };
  engineer_evidence?: { citations?: any[]; trace_available?: boolean }; developer_trace?: Rec;
}
export interface AssistantStreamMeta extends StreamEventHeader {
  request_id?: string; intent?: string; assistant_message_id?: string; conversation_id?: string; citations?: any[];
  facts_retrieved?: boolean; retrieval?: AssistantRetrievalTrace; clarification?: AssistantClarification; copilot?: CopilotContract;
  model_id?: string; requested_model_id?: string; provider_id?: string; input_tokens?: number; output_tokens?: number;
  cached_tokens?: number; latency_ms?: number; route_reason?: string; selection_source?: string;
  execution_mode?: AIExecutionMode; external_egress?: boolean; token_source?: AITokenSource;
}
export interface AssistantStreamError extends StreamEventHeader { request_id?: string; code?: string; message?: string; retryable?: boolean }
export interface AssistantStreamSession { stream_id: string; last_event_id: number }
export interface AIConversationSummary {
  id: string; tenant_id?: string; title: string; status: AIConversationStatus; context_budget?: number;
  selected_model_id?: string | null; model_locked?: boolean; pending_clarification?: AssistantClarification | null;
  clarification_state_version?: number; created_at: string; updated_at: string;
}
export interface AIConversationMessage {
  id: string; conversation_id?: string; sequence_no?: number; role: 'system' | 'user' | 'assistant' | 'tool';
  content: string; citations?: any[]; requested_model_id?: string; actual_model_id?: string; provider_id?: string;
  route_reason?: string; fallback_used?: boolean; execution_mode?: AIExecutionMode; external_egress?: boolean | null;
  input_tokens?: number | null; output_tokens?: number | null; cached_tokens?: number | null;
  latency_ms?: number | null; token_source?: AITokenSource | null; created_at: string;
}
export interface AIConversationContext { conversation: AIConversationSummary; messages: AIConversationMessage[] }
export interface AIConversationList { items: AIConversationSummary[]; total: number; page: number; page_size: number }

export const listAIConversations = (includeArchived = true, search = '', page = 1, pageSize = 100) =>
  getJson<AIConversationList>('/api/v1/ai/conversations', { page, page_size: pageSize, include_archived: includeArchived || undefined, search });
export const createAIConversation = (title = '新对话') => conversationsClient.create({ title });
export const getAIConversation = (id: string) => apiRequest<AIConversationContext>(`/api/v1/ai/conversations/${enc(id)}`);
export const renameAIConversation = (id: string, title: string) => conversationsClient.update(id, { title });
export const archiveAIConversation = (id: string, archived: boolean) => postJson<AIConversationSummary>(`/api/v1/ai/conversations/${enc(id)}/archive`, { archived });
export const deleteAIConversation = (id: string) => conversationsClient.remove(id);
export const clearAIConversation = (id: string) => delJson<AIConversationSummary>(`/api/v1/ai/conversations/${enc(id)}/messages`);
export const importAIConversationMessages = (id: string, messages: Array<{ role: 'user' | 'assistant'; content: string }>) =>
  postJson<{ conversation: AIConversationSummary; imported: number; skipped: number }>(`/api/v1/ai/conversations/${enc(id)}/messages/import`, { messages });
export const chatAssistant = (message: string, history?: Array<{ role: string; content: string }>, modelId?: string) =>
  postJson<{ answer: string; intent: string; citations: any[]; retrieval?: AssistantRetrievalTrace; clarification?: AssistantClarification; execution_mode?: AIExecutionMode; external_egress?: boolean; request_id: string }>('/api/ai/assistant/chat', { message, history, model_id: modelId });

export async function chatAssistantStream(
  message: string,
  history: Array<{ role: string; content: string }> | undefined,
  onToken: (token: string) => void,
  onMeta?: (meta: AssistantStreamMeta) => void,
  onProgress?: (step: AssistantProcessStep) => void,
  onDone?: (meta: AssistantStreamDoneMeta) => void,
  onError?: (error: AssistantStreamError) => void,
  conversationId?: string,
  modelId?: string,
  context?: Rec,
  signal?: AbortSignal,
  onCitation?: (citation: AssistantStreamCitation) => void,
  streamId?: string,
  lastEventId?: number,
  onStreamPosition?: (session: AssistantStreamSession) => void,
  clarification?: AssistantClarificationAnswer,
): Promise<void> {
  const token = localStorage.getItem('netops_token') || localStorage.getItem('token');
  const headers: Record<string, string> = { 'Content-Type': 'application/json', 'X-Request-ID': createClientRequestId() };
  if (token) headers['Authorization'] = `Bearer ${token}`;
  const activeRequestStreamId = streamId || createClientRequestId('sse');
  const activeRequestLastEventId = Math.max(0, Number(lastEventId || 0));
  const response = await fetch('/api/ai/assistant/chat-stream', {
    method: 'POST', headers, signal,
    body: JSON.stringify({
      message, history, conversation_id: conversationId, model_id: modelId,
      context: context || {}, clarification: clarification || undefined,
      stream_id: activeRequestStreamId, last_event_id: activeRequestLastEventId,
    }),
  });
  if (!response.ok) {
    const errText = await response.text();
    let parsed: any = null;
    try { parsed = JSON.parse(errText); } catch { /* keep upstream body out of UI */ }
    const detail = parsed?.detail;
    const detailObject = detail && typeof detail === 'object' ? detail : parsed?.error;
    const detailText = typeof detail === 'string' ? detail : typeof parsed?.message === 'string' ? parsed.message : '';
    const code = String(
      detailObject?.code || detailObject?.error?.code
      || (detailText.toLowerCase().includes('cannot be stored safely') ? 'AI_SECURITY_SENSITIVE_DATA' : '')
      || (response.status >= 500 ? 'AI_INTERNAL_ERROR' : 'AI_REQUEST_REJECTED'),
    ).trim().toUpperCase();
    const error = new Error(code) as Error & { code?: string; status?: number; requestId?: string };
    error.code = code;
    error.status = response.status;
    error.requestId = response.headers?.get?.('X-Request-ID') || headers['X-Request-ID'];
    throw error;
  }
  const reader = response.body?.getReader();
  if (!reader) return;
  let activeStreamId: string | null = streamId || response.headers?.get?.('X-Stream-ID') || null;
  let lastSequence = activeRequestLastEventId;
  await readSSEStream(reader, (event) => {
    const dataStr = event.data.trim();
    if (!dataStr) return;
    let parsed: any;
    try { parsed = JSON.parse(dataStr); } catch { return; }
    const currentEvent = event.type === 'message' ? 'token' : event.type;
    const eventId = event.id;
    const parsedStreamId = typeof parsed?.stream_id === 'string' ? parsed.stream_id : eventId?.includes(':') ? eventId.slice(0, eventId.lastIndexOf(':')) : null;
    const parsedSequence = typeof parsed?.sequence === 'number' ? parsed.sequence : eventId?.includes(':') ? Number(eventId.slice(eventId.lastIndexOf(':') + 1)) : null;
    if (parsedStreamId) {
      if (activeStreamId && parsedStreamId !== activeStreamId) return;
      activeStreamId = parsedStreamId;
      if (typeof parsedSequence === 'number' && Number.isFinite(parsedSequence)) {
        if (parsedSequence <= lastSequence) return;
        lastSequence = parsedSequence;
        onStreamPosition?.({ stream_id: activeStreamId, last_event_id: lastSequence });
      }
    }
    if (parsed?.type === 'persisted' && parsed?.assistant_message_id && onMeta) onMeta(parsed);
    else if (currentEvent === 'meta' && onMeta) onMeta(parsed);
    else if (currentEvent === 'progress' && onProgress) onProgress(parsed);
    else if (currentEvent === 'citation' && onCitation && parsed.citation && typeof parsed.citation === 'object') onCitation(parsed as AssistantStreamCitation);
    else if (currentEvent === 'done' && onDone) onDone(parsed);
    else if (currentEvent === 'error') { if (onError) onError(parsed); else if (parsed.code) throw new Error(parsed.code); }
    else if (currentEvent === 'token' && parsed.content) onToken(parsed.content);
  });
}

export const locateIP = (ip: string) => postJson<any>('/api/ai/assistant/ip-location', { ip });
export const locateMAC = (mac: string) => postJson<any>('/api/ai/assistant/mac-location', { mac });

// --- P3 Agents, P4 Governance, Copilot Tools & Diagnostics ---
export interface RegisteredAgent { id: string; code: string; name: string; description: string; system_prompt?: string; allowed_tools: string[]; max_steps: number; timeout: number; enabled: boolean; created_at?: string; updated_at?: string }
export const getRegisteredAgents = () => apiRequest<RegisteredAgent[]>('/api/ai/agents');
export const getRegisteredTools = () => apiRequest<any[]>('/api/ai/agents/tools');
export const runAgent = (question: string, agentCode = 'troubleshooting_agent') => postJson<AgentRunResponse>('/api/ai/agents/run', { agent_code: agentCode, question });
export const getAgentRunTrace = (runId: string) => apiRequest<any>(`/api/ai/agents/runs/${runId}/trace`);

export const generateAIConfig = (intent: string, vendor = 'Huawei', platform = 'huawei_vrp') => postJson<any>('/api/ai/governance/generate-config', { intent, vendor, platform });
export const createChangeDraft = (data: { title: string; device_id: string; commands: string[]; verification_commands?: string[]; rollback_commands?: string[]; plan_token: string; risk_acknowledged?: boolean }) =>
  postJson<any>('/api/ai/governance/create-draft', data);
export const getKnowledgeStats = (signal?: AbortSignal) => apiRequest<{ total_documents: number; total_chunks: number; total_vendors: number; ready_indexes: number }>('/api/ai/assistant/knowledge-stats', { signal });
export const submitCopilotFeedback = (data: { conversation_id: string; message_id: string; rating: 'positive' | 'negative'; reasons?: string[]; comment?: string }) =>
  postJson<{ id: string; rating: string; reasons: string[] }>('/api/ai/assistant/feedback', data);
export const createCopilotCase = (data: { title: string; symptom?: string; conversation_id?: string; context?: Rec; plan?: Rec[] }) => postJson<any>('/api/ai/assistant/cases', data);
export const handoffCopilotCase = (caseId: string, data: { summary?: string; assignee?: string; ticket_draft?: string }) => postJson<any>(`/api/ai/assistant/cases/${enc(caseId)}/handoff`, data);
export const checkCopilotAttachment = (text: string, format = 'txt') =>
  postJson<{ decision: string; classification: string; reason_codes?: string[]; user_message: string }>('/api/ai/security/attachment-check', { text, format });
export const createDiagnosticPlan = (data: { symptom: string; playbook?: string; vendor?: string; platform?: string; target: string; device_id?: string }) => postJson<any>('/api/ai/diagnostics/plan', data);
export const runDiagnosticPlan = (data: { plan: Rec; authorized_steps: number[]; context?: Rec }) => postJson<any>('/api/ai/diagnostics/run', data);

// --- Knowledge Retrieval, Evaluation, UAT, Catalog, Sources, Documents & Ingestion ---
export interface RetrievalTestResult {
  contract_version: string; normalized_query?: string | null; entities: Rec; filters: Rec;
  resolution: { outcome?: string; ambiguous: boolean; candidates: Rec[]; platform_candidates: string[]; match_method?: string; match_score?: number | null };
  final_chunks: Array<{ chunk_id?: string; document_id?: string; document_name?: string; source?: string; knowledge_source_type?: string; vendor?: string; product_series?: string; section?: string; platform?: string; score?: number; score_components?: Rec; version_evidence?: string; content?: string; context_chunk_ids?: string[] }>;
  explanation: Rec; debug: Rec;
}
export const runKnowledgeRetrievalTest = (query: string, filters: Rec = {}, topK = 5) =>
  postJson<RetrievalTestResult>('/api/ai/assistant/knowledge-retrieval-test', { query, filters, top_k: topK });

export interface KnowledgeEvaluationGate { metric: string; actual: number; operator: '>=' | '<=' | string; threshold: number; passed: boolean }
export interface KnowledgeEvaluationCase { id: string; retrieval_correct: boolean; citation_precision: number; vendor_mismatch: boolean; version_conflict: boolean; latency_ms: number }
export interface KnowledgeEvaluationReport {
  contract_version: string; suite: string; status: 'not_run' | 'passed' | 'failed' | string; tenant_id: string;
  baseline_id: string; system_under_test: string; database: 'PostgreSQL' | string; execution_mode: string;
  production_database_write: boolean; external_network_call: boolean; rollback: string; case_count: number;
  dataset?: { baseline_id: string; case_count: number; domains: string[]; database: string };
  metrics: { retrieval_accuracy: number; wrong_vendor_rate: number; version_conflict_rate: number; citation_accuracy: number; citation_recall: number; latency_ms: { average: number; p50: number; p95: number; max: number } } | null;
  gates: KnowledgeEvaluationGate[]; cases: KnowledgeEvaluationCase[]; thresholds?: Record<string, { operator: string; threshold: number }>;
  started_at?: string; duration_ms?: number; last_run?: unknown;
}
export const getKnowledgeEvaluation = async (includeCases = true) =>
  (await apiRequest<ApiEnvelope<KnowledgeEvaluationReport>>(`/api/knowledge/evaluation?include_cases=${includeCases ? 'true' : 'false'}`)).data;
export const runKnowledgeEvaluation = async (suite = 'v1_baseline_postgresql') =>
  (await postJson<ApiEnvelope<KnowledgeEvaluationReport>>('/api/knowledge/evaluation/run', { suite })).data;

export type KnowledgeUATSignoffStatus = 'pending' | 'approved' | 'partial' | 'rejected';
export type KnowledgeUATDecision = Exclude<KnowledgeUATSignoffStatus, 'pending'>;
export interface KnowledgeUATCase {
  case_id: string; suite: 'UAT-01' | 'UAT-02' | 'UAT-03' | string; vendor: string; scope_summary: string;
  observed_status: string; source_summary: string; risk_level: string; clarification_required: boolean;
  external_egress: boolean; cli_executed: boolean; observation_note?: string; evidence_ref: string;
  signoff_status: KnowledgeUATSignoffStatus; reviewer_id?: string | null; reviewer_name?: string | null;
  signed_at?: string | null; comment: string; signoff_evidence_ref: string; history_count: number;
}
export interface KnowledgeUATSummary { total: number; signed: number; pending: number; approved: number; partial: number; rejected: number; overall_status: 'PASS' | 'PARTIAL' | 'FAIL' | 'PENDING_HUMAN_REVIEW' | 'NOT_READY' | string; release_gate: 'PASS' | 'HOLD' | string }
export interface KnowledgeUATCampaign { campaign_id: string; campaign_label: string; evidence_ref: string; items: KnowledgeUATCase[]; total: number; summary: KnowledgeUATSummary; campaign_summary: KnowledgeUATSummary; suites: Array<{ id: string; label: string; summary: KnowledgeUATSummary }>; vendors: string[]; can_sign: boolean; current_reviewer: { id: string; name: string } }
export interface KnowledgeUATSignoffResult { item: KnowledgeUATCase; summary: KnowledgeUATSummary; campaign_summary: KnowledgeUATSummary; audit_event_id: string }
export interface KnowledgeUATSignoffEvent { id: string; case_id: string; previous_status: KnowledgeUATSignoffStatus; new_status: KnowledgeUATSignoffStatus; reviewer_id: string; reviewer_name: string; comment: string; evidence_ref: string; created_at: string }

export const getKnowledgeUATCampaign = async (query: { campaignId?: string; suite?: string; vendor?: string; status?: KnowledgeUATSignoffStatus | 'all'; search?: string } = {}) =>
  (await getJson<ApiEnvelope<KnowledgeUATCampaign>>('/api/knowledge/uat', {
    campaign_id: query.campaignId || 'browser-uat-20260906', suite: query.suite, vendor: query.vendor,
    status: query.status && query.status !== 'all' ? query.status : undefined, search: query.search,
  })).data;
export const signKnowledgeUATCase = async (campaignId: string, caseId: string, payload: { decision: KnowledgeUATDecision; comment?: string; evidence_ref?: string }) =>
  (await postJson<ApiEnvelope<KnowledgeUATSignoffResult>>(`/api/knowledge/uat/${enc(campaignId)}/cases/${enc(caseId)}/signoff`, payload)).data;
export const getKnowledgeUATCaseHistory = async (campaignId: string, caseId: string) =>
  (await apiRequest<ApiEnvelope<KnowledgeUATSignoffEvent[]>>(`/api/knowledge/uat/${enc(campaignId)}/cases/${enc(caseId)}/history`)).data || [];

export interface KnowledgeGold400FixtureBucket { key: string; count: number }
export interface KnowledgeGold400FixtureSummary {
  dataset_id: string; status: string; purpose: string; test_only: boolean; synthetic_data: boolean;
  production_eligible: boolean; production_gate: string; case_count: number; database: 'PostgreSQL' | string;
  collection: { mode: string; source_manifest: string; source_manifest_sha256: string; collected_at: string; content_origin: string };
  source_policy: { database: string; external_network: string; secrets: string; production_data: string; official_sources: string; source_collection: string };
  coverage: { categories: KnowledgeGold400FixtureBucket[]; vendors: KnowledgeGold400FixtureBucket[]; splits: KnowledgeGold400FixtureBucket[] };
  review: { mode: string; minimum_double_review_cases: number; human_review_required: boolean; human_review_ready: boolean };
  redacted: boolean; contains_case_content: boolean;
}
export const getKnowledgeGold400FixtureSummary = async () => (await apiRequest<ApiEnvelope<KnowledgeGold400FixtureSummary>>('/api/knowledge/evaluation/fixtures/gold-400')).data;

export interface KnowledgeExperimentRunSummary {
  run_id: string; dataset_id: string; git_sha: string; prompt_version: string; parser_version: string; chunker_config_hash: string;
  embedding_model: string; embedding_dimensions: number; distance_algorithm: string; reranker_version: string; provider_model: string;
  status: string; metrics: Record<string, number | null>; version: number; created_at?: string | null; updated_at?: string | null; started_at?: string | null; finished_at?: string | null;
}
export interface KnowledgeExperimentRolloutSummary { rollout_id: string; component: string; mode: string; rollout_percent: number; baseline_version: string; candidate_version: string; kill_switch: boolean; version: number; updated_at?: string | null }
export interface KnowledgeShadowObservationSummary {
  observation_id: string; experiment_run_id?: string | null; component: string; request_hash: string; baseline_count: number; candidate_count: number;
  order_changed: boolean; rank_deltas: Array<{ candidate_hash: string; baseline_rank?: number | null; candidate_rank?: number | null; rank_delta?: number | null }>;
  baseline_latency_ms?: number | null; candidate_latency_ms?: number | null; status: string; reason_code?: string | null;
  metrics: Record<string, number | null>; retention_days: number; observed_at?: string | null; expires_at?: string | null;
}
export interface KnowledgeExperimentObservability {
  schema_version: string; tenant_id: string; database: 'PostgreSQL' | string; redacted: boolean;
  contains_prompt_or_answer: boolean; contains_document_or_chunk_identity: boolean;
  runs: KnowledgeExperimentRunSummary[]; rollouts: KnowledgeExperimentRolloutSummary[]; shadow_observations: KnowledgeShadowObservationSummary[];
}
export const getKnowledgeExperimentObservability = async (limit = 50) =>
  (await apiRequest<ApiEnvelope<KnowledgeExperimentObservability>>(`/api/knowledge/evaluation/observability?limit=${limit}`)).data;

export interface KnowledgeRetrievalTrace {
  trace_id: string; request_id?: string | null; tenant_id: string; actor_hash?: string | null; query_hash: string; created_at: string;
  source: string; status: 'hit' | 'no_match' | 'not_run' | string; metadata_candidate_documents: number; candidate_count: number;
  dedup_document_count: number; final_document_count: number; vector_top_n: number; clarification_required: boolean;
  cross_platform_search: boolean; request: Record<string, string>; resolution: { ambiguous: boolean; platform_candidates: string[]; evidence: string };
  citations: Array<{ citation_id: string; vendor: string; product: string; software_version: string; source_type: string; status: string; trust: string; validation: string; warning_count: number }>;
  citation_warning_count: number; redaction: { default: boolean; raw_query_included: false; raw_chunk_included: false; raw_sql_included: false; credentials_included: false };
}
export const listKnowledgeRetrievalTraces = async (status = 'all', limit = 50) =>
  (await apiRequest<ApiEnvelope<{ items: KnowledgeRetrievalTrace[]; limit: number; status: string; redacted: boolean }>>(`/api/knowledge/retrieval-traces?status=${enc(status)}&limit=${limit}`)).data;
export const getKnowledgeRetrievalTrace = async (traceId: string) =>
  (await apiRequest<ApiEnvelope<KnowledgeRetrievalTrace>>(`/api/knowledge/retrieval-traces/${enc(traceId)}`)).data;

export interface KnowledgeCatalogModel {
  product_model_id: string; tenant_id: string; vendor_id: string; vendor_name: string; family_code: string; family_name: string;
  series_code: string; series_name: string; model_code: string; display_name: string; status: string; review_status: string;
  source_refs: string[]; software_scope: Rec; platform_binding_advisory: Rec; source_artifact: string;
  collection_kind?: string; official?: boolean; read_only?: boolean; mutable?: boolean; custom_collection_id?: string | null;
  description?: string; created_at?: string | null; updated_at?: string | null;
}
export interface KnowledgeCatalogHierarchyModel { product_model_id: string; model_code: string; display_name: string; status: string }
export interface KnowledgeCatalogHierarchySeries { series_code: string; series_name: string; model_count: number; models: KnowledgeCatalogHierarchyModel[] }
export interface KnowledgeCatalogHierarchyFamily { family_code: string; family_name: string; model_count: number; series: KnowledgeCatalogHierarchySeries[] }
export interface KnowledgeCatalogHierarchyVendor { vendor_id: string; vendor_name: string; model_count: number; families: KnowledgeCatalogHierarchyFamily[] }
export interface KnowledgeCatalogResponse {
  persistence_status: string; tenant_id: string; items: KnowledgeCatalogModel[]; total: number; read_only: boolean; source_artifacts: string[];
  facets?: { vendors: string[]; families: string[]; series: string[]; software_versions: string[]; hierarchy?: KnowledgeCatalogHierarchyVendor[] };
  meta?: { pagination: Required<PagedMeta>; filters: Rec };
}
export interface KnowledgeCatalogAlias {
  id: string; tenant_id: string; product_model_id: string; alias: string; normalized_alias: string;
  alias_kind: 'exact' | 'canonical' | 'prefix' | 'trigram' | string; seed_status: string; expected_outcome: string;
  conflict_status: string; conflict_group: string; conflict_reason: string; conflict_count: number; model?: KnowledgeCatalogModel;
}
export interface KnowledgeCatalogAliasesResponse {
  persistence_status: string; tenant_id: string; items: KnowledgeCatalogAlias[]; conflicts: Rec[]; total: number;
  read_only: boolean; source_artifact: string; meta?: { pagination: Required<PagedMeta>; filters: Rec };
}
export interface KnowledgeCatalogResolveResponse {
  outcome: 'unique' | 'ambiguous' | 'candidates' | 'unknown' | string; query: string; normalized_query: string;
  candidates: Array<Rec & { model?: KnowledgeCatalogModel }>; candidate_count: number; conflict_groups: string[];
  requires_clarification: boolean; selection_allowed: boolean; manual_review_required: boolean; persistence_status: string;
  tenant_id: string; dry_run: boolean; read_only: boolean; driver_selection_allowed: boolean;
}
export interface KnowledgeCatalogCustomModelInput {
  vendor_code: string; vendor_name: string; family_code: string; family_name: string; series_code: string; series_name: string;
  model_code: string; display_name: string; status?: 'draft' | 'active' | 'disabled' | 'archived' | 'deleted';
  description?: string; software_scope?: Rec; platform_binding_advisory?: Rec; source_refs?: string[]; change_reason?: string;
}
export interface KnowledgeCatalogCustomModelUpdate {
  display_name?: string; status?: 'draft' | 'active' | 'disabled' | 'archived' | 'deleted'; description?: string;
  software_scope?: Rec; platform_binding_advisory?: Rec; source_refs?: string[]; expected_updated_at?: string; change_reason?: string;
}

export const getKnowledgeCatalog = async (filters: { search?: string; vendor_id?: string; family_code?: string; series_code?: string; model?: string; software_version?: string; status?: string; page?: number; page_size?: number; sort_by?: string; sort_order?: string } = {}) =>
  unwrap(await getJson<KnowledgeCatalogResponse | ApiEnvelope<KnowledgeCatalogResponse>>('/api/knowledge/catalog', filters));
export const createKnowledgeCatalogCustomModel = async (data: KnowledgeCatalogCustomModelInput) =>
  unwrap(await postJson<KnowledgeCatalogModel | ApiEnvelope<KnowledgeCatalogModel>>('/api/knowledge/catalog/custom/models', data));
export const updateKnowledgeCatalogCustomModel = async (id: string, data: KnowledgeCatalogCustomModelUpdate) =>
  unwrap(await patchJson<KnowledgeCatalogModel | ApiEnvelope<KnowledgeCatalogModel>>(`/api/knowledge/catalog/custom/models/${enc(id)}`, data));
export const deleteKnowledgeCatalogCustomModel = async (id: string, reason = 'Archived from catalog management') =>
  unwrap(await delJson<KnowledgeCatalogModel | ApiEnvelope<KnowledgeCatalogModel>>(`/api/knowledge/catalog/custom/models/${enc(id)}?reason=${enc(reason)}`));
export const getKnowledgeCatalogAliases = async (filters: { alias?: string; alias_kind?: string; conflict_status?: string; page?: number; page_size?: number; sort_by?: string; sort_order?: string } = {}) =>
  unwrap(await getJson<KnowledgeCatalogAliasesResponse | ApiEnvelope<KnowledgeCatalogAliasesResponse>>('/api/knowledge/catalog/aliases', filters));
export const resolveKnowledgeCatalogAlias = async (query: string, limit = 20) =>
  unwrap(await postJson<KnowledgeCatalogResolveResponse | ApiEnvelope<KnowledgeCatalogResolveResponse>>('/api/knowledge/catalog/resolve', { query, limit }));

export interface KnowledgeAssetPlatformOption { value: string; label: string; asset_count: number }
export interface KnowledgeAssetVendorOption { value: string; label: string; platforms: KnowledgeAssetPlatformOption[] }
export interface KnowledgeAssetOptionsResponse { source: string; asset_count: number; vendors: KnowledgeAssetVendorOption[] }
export const getKnowledgeAssetOptions = () => apiRequest<KnowledgeAssetOptionsResponse>('/api/ai/assistant/knowledge-options');

export interface KnowledgeDirectoryNode { id: string; knowledge_base_id: string; tenant_id: string; parent_id?: string | null; name: string; path: string; depth: number; is_system: boolean; sort_order: number; created_by?: string | null; created_at: string; updated_at: string; children: KnowledgeDirectoryNode[] }
export interface KnowledgeDirectoriesResponse { items: KnowledgeDirectoryNode[]; total: number }
export const getKnowledgeDirectories = () => apiRequest<KnowledgeDirectoriesResponse>('/api/ai/assistant/knowledge-directories');
export const createKnowledgeDirectory = (data: { name: string; parent_id?: string | null }) => postJson<KnowledgeDirectoryNode>('/api/ai/assistant/knowledge-directories', data);
export const renameKnowledgeDirectory = (directoryId: string, name: string) => patchJson<KnowledgeDirectoryNode>(`/api/ai/assistant/knowledge-directories/${enc(directoryId)}`, { name });
export const deleteKnowledgeDirectory = (directoryId: string) => delJson<{ deleted_count: number; directory_id: string }>(`/api/ai/assistant/knowledge-directories/${enc(directoryId)}`);

export interface KnowledgeDocument {
  id: string; knowledge_base_id: string; name: string; source?: string; vendor: string; platform?: string | null; cli_platform?: string | null;
  document_id?: string | null; document_category?: string | null; product_family?: string | null; product_series?: string | null;
  product_model?: string | null; os_family?: string | null; os_generation?: string | null; software_train?: string | null;
  software_release?: string | null; feature_domain?: string | null; feature?: string | null; subfeature?: string | null;
  risk_level?: string | null; verification_level?: string | null; rag_priority?: number | null; metadata_parse_status?: string | null;
  metadata_governance_status?: string | null; metadata_governance_reason?: string | null; exclude_from_rag?: boolean;
  status: string; knowledge_source_type: string; tenant_id?: string; acl?: Rec; source_trust_level?: string; created_at: string; chunk_count: number;
}
export interface KnowledgeDocumentChunkContext { id: string; page?: number; section?: string; ordinal?: number; chunk_role?: string | null; content?: string }
export interface KnowledgeDocumentChunk {
  id: string; page: number; section: string; content: string; created_at?: string; parent_chunk_id?: string | null;
  parent_chunk?: KnowledgeDocumentChunkContext | null; neighbors?: KnowledgeDocumentChunkContext[]; chunk_role?: string | null;
  chunk_type?: string | null; ordinal?: number; metadata?: Rec; heading_path?: unknown[]; token_count?: number;
  content_hash?: string | null; source_locator?: Rec; chunking_version?: string | null; document_version?: string | null;
  index_version?: string | null; parser_version?: string | null; is_retrieval_candidate?: boolean;
}
export interface KnowledgeDocumentDetail extends KnowledgeDocument {
  updated_at?: string; original_content?: string; normalized_content?: string; metadata?: Rec;
  document_version?: string | null; index_version?: string | null; parser_version?: string | null;
  raw_source?: { source?: string | null; references?: Rec[] };
  source_version_history?: Array<{ id: string; version_no: number; source_version_id?: string | null; content_hash?: string | null; status?: string | null; lifecycle_status?: string | null; mime_type?: string | null; byte_size?: number; created_at?: string | null; updated_at?: string | null }>;
  chunks: KnowledgeDocumentChunk[];
}
export interface KnowledgeDocumentVersion {
  id: string; version_no: number; source_version_id?: string | null; content_hash?: string | null; metadata_hash?: string | null;
  normalized_content_hash?: string | null; status?: string | null; lifecycle_status?: string | null; mime_type?: string | null;
  byte_size?: number; parser_name?: string | null; parser_version?: string | null; trust_level?: string | null;
  metadata_keys?: string[]; created_at?: string | null; updated_at?: string | null;
}
export interface KnowledgeDocumentVersionComparison {
  document_id: string; left: KnowledgeDocumentVersion; right: KnowledgeDocumentVersion; changed_fields: string[];
  content_changed: boolean; metadata_changed: boolean;
  line_diff: { available: boolean; left_lines: number; right_lines: number; added_lines: number; removed_lines: number };
  raw_content_included: false;
}
export interface KnowledgeSourceRegistry { id: string; tenant_id: string; source_type: string; source_kind: string; name: string; description?: string; canonical_url: string; allowed_host: string; trust_level: string; status: string; fetch_enabled: boolean; validation_status: string; validation?: Rec; metadata?: Rec; updated_at?: string; created_at?: string }
export interface KnowledgeSourceRefreshObservation { id: string; source_registry_id: string; source_version_id?: string | null; checked_at?: string; outcome: string; detection_type?: string; content_hash?: string; byte_size?: number; http_status?: number | null; error_code?: string; metadata?: Rec; version_signal?: Rec }
export interface KnowledgeSourceRefreshStatus {
  source_id: string; tenant_id: string; registry_status: string; validation_status: string; fetch_enabled: boolean;
  freshness_status: 'healthy' | 'failed' | 'attention' | 'never_checked' | 'not_configured' | string;
  last_checked_at?: string | null; last_outcome?: string | null; last_detection_type?: string; last_error_code?: string;
  last_content_hash?: string; last_source_version_id?: string; last_http_status?: number | null; observation_count: number;
  counts: Record<string, number>; latest_version?: { id: string; content_hash: string; byte_size: number; fetched_at?: string; status?: string } | null; error_code?: string;
}
export interface OfficialSourceSuggestion {
  id: string; trace_id: string; request_id?: string | null; vendor: string; product_model?: string | null; software_release?: string | null;
  feature?: string | null; label: string; suggested_url: string; reviewed_url?: string | null; source_kind: string;
  status: 'pending' | 'approved' | 'collecting' | 'imported' | 'failed' | 'rejected' | string;
  recheck_trace_id?: string | null; recheck_status?: string | null; error_code?: string | null; created_at: string; updated_at: string;
}
export type KnowledgeSourcePage = AISecurityPage<KnowledgeSourceRegistry>;
export type KnowledgeDocumentsResponse = AISecurityPage<KnowledgeDocument>;
export interface KnowledgeDocumentFacet { value: string; count: number }
export interface KnowledgeDocumentFacets { vendors: KnowledgeDocumentFacet[]; families: KnowledgeDocumentFacet[]; series: KnowledgeDocumentFacet[]; unknown_count?: number }
export interface KnowledgeDocumentsQuery {
  sourceType?: string; knowledgeScope?: 'all' | 'official' | 'enterprise'; search?: string; directoryPath?: string;
  vendor?: string; productFamily?: string; productSeries?: string; productModel?: string; osFamily?: string;
  osGeneration?: string; softwareTrain?: string; softwareRelease?: string; cliPlatform?: string; documentCategory?: string;
  featureDomain?: string; status?: string; sourceTrustLevel?: string; metadataGovernanceStatus?: string;
  page?: number; pageSize?: number; signal?: AbortSignal;
}

export async function listKnowledgeSources(status = 'all', page = 1, pageSize = 20): Promise<KnowledgeSourcePage> {
  const payload = await getJson<ApiEnvelope<KnowledgeSourceRegistry[]>>('/api/knowledge/sources', { status, page, page_size: pageSize });
  const pagination = payload.meta?.pagination;
  const items = payload.data || [];
  return { items, page: pagination?.page || page, page_size: pagination?.page_size || pageSize, total: pagination?.total ?? items.length, total_pages: pagination?.total_pages || 1 };
}
export const getKnowledgeSourceRefreshStatus = async (sourceId: string) =>
  (await apiRequest<ApiEnvelope<KnowledgeSourceRefreshStatus>>(`/api/knowledge/sources/${enc(sourceId)}/refresh-status`)).data;
export const listKnowledgeSourceRefreshObservations = async (sourceId: string, limit = 50) =>
  (await apiRequest<ApiEnvelope<KnowledgeSourceRefreshObservation[]>>(`/api/knowledge/sources/${enc(sourceId)}/refresh-observations?limit=${limit}`)).data || [];
export const validateKnowledgeSource = async (sourceId: string) =>
  (await postJson<ApiEnvelope<Rec>>(`/api/knowledge/sources/${enc(sourceId)}/validate`)).data;
export const refreshKnowledgeSource = async (sourceId: string) =>
  (await postJson<ApiEnvelope<Rec>>(`/api/knowledge/sources/${enc(sourceId)}/fetch`, { method: 'GET' })).data;
export const listOfficialSourceSuggestions = async (status = 'pending', search = '') =>
  (await getJson<ApiEnvelope<AISecurityPage<OfficialSourceSuggestion>>>('/api/knowledge/ingestion/official-source-suggestions', { status, search, page: 1, page_size: 100 })).data;
export const reviewOfficialSourceSuggestion = async (suggestionId: string, fields: { decision: 'approve' | 'reject'; vendor?: string; product_model?: string; software_release?: string; feature?: string; url?: string; source_kind?: string }) =>
  (await postJson<ApiEnvelope<OfficialSourceSuggestion>>(`/api/knowledge/ingestion/official-source-suggestions/${enc(suggestionId)}/review`, fields)).data;

const CATEGORY_ALIASES: Record<string, string> = {
  '01_product': 'hardware', '02_commands': 'command', '03_configuration': 'configuration',
  '04_cli_outputs': 'cli_output', '05_troubleshooting': 'troubleshooting', '06_examples': 'example',
};
const canonicalCategory = (v?: string) => { const n = v?.trim().toLowerCase().replace(/-/g, '_'); return n ? (CATEGORY_ALIASES[n] || n) : undefined; };
const knowledgeDocFilterParams = (q: KnowledgeDocumentsQuery) => ({
  source_type: q.sourceType, knowledge_scope: q.knowledgeScope && q.knowledgeScope !== 'all' ? q.knowledgeScope : undefined,
  search: q.search, directory_path: q.directoryPath, vendor: q.vendor, product_family: q.productFamily,
  product_series: q.productSeries, product_model: q.productModel, os_family: q.osFamily, os_generation: q.osGeneration,
  software_train: q.softwareTrain, software_release: q.softwareRelease, cli_platform: q.cliPlatform,
  document_category: canonicalCategory(q.documentCategory), feature_domain: q.featureDomain,
  status: q.status, source_trust_level: q.sourceTrustLevel, metadata_governance_status: q.metadataGovernanceStatus,
});

export const getKnowledgeDocuments = (query: KnowledgeDocumentsQuery = {}) =>
  getJson<KnowledgeDocumentsResponse>('/api/ai/assistant/documents', { page: query.page ?? 1, page_size: query.pageSize ?? 20, ...knowledgeDocFilterParams(query) }, { signal: query.signal });

export async function exportKnowledgeDocuments(query: Omit<KnowledgeDocumentsQuery, 'page' | 'pageSize' | 'signal'> = {}): Promise<{ blob: Blob; filename: string; documentCount: number; contentBytes: number }> {
  const response = await fetch(`/api/ai/assistant/knowledge-export${buildQueryString(cleanParams(knowledgeDocFilterParams(query)))}`, { headers: authHeaders(false) });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    const detail = payload?.detail;
    throw new Error(typeof detail === 'string' ? detail : detail?.message || payload?.message || `HTTP ${response.status}`);
  }
  const filenameMatch = (response.headers.get('Content-Disposition') || '').match(/filename="?([^";]+)"?/i);
  return {
    blob: await response.blob(),
    filename: filenameMatch?.[1] || 'nexora-knowledge-export.zip',
    documentCount: Number(response.headers.get('X-Knowledge-Export-Documents') || 0),
    contentBytes: Number(response.headers.get('X-Knowledge-Export-Content-Bytes') || 0),
  };
}

export const importKnowledgeBundle = (file: File) => {
  const form = new FormData(); form.append('file', file);
  return apiRequest<{ success: boolean; data: { document_count: number; atomic: boolean; official_claims?: string } }>('/api/ai/assistant/documents/import-bundle', { method: 'POST', body: form });
};
export const getKnowledgeDocumentFacets = (q: { sourceType?: string; knowledgeScope?: 'all' | 'official' | 'enterprise'; directoryPath?: string; status?: string; vendor?: string; productFamily?: string; productSeries?: string; metadataGovernanceStatus?: string; signal?: AbortSignal } = {}) =>
  getJson<KnowledgeDocumentFacets>('/api/ai/assistant/documents/facets', {
    source_type: q.sourceType, knowledge_scope: q.knowledgeScope && q.knowledgeScope !== 'all' ? q.knowledgeScope : undefined,
    directory_path: q.directoryPath, status: q.status ?? 'active', vendor: q.vendor,
    product_family: q.productFamily, product_series: q.productSeries, metadata_governance_status: q.metadataGovernanceStatus,
  }, { signal: q.signal });
export const getKnowledgeDocument = (docId: string) => apiRequest<KnowledgeDocumentDetail>(`/api/ai/assistant/documents/${enc(docId)}`);
export async function listKnowledgeDocumentVersions(docId: string): Promise<KnowledgeDocumentVersion[]> {
  const payload = await apiRequest<KnowledgeDocumentVersion[] | { data?: { items?: KnowledgeDocumentVersion[] } }>(`/api/knowledge/documents/${enc(docId)}/versions`);
  return Array.isArray(payload) ? payload : (Array.isArray(payload?.data?.items) ? payload.data.items : []);
}
export async function compareKnowledgeDocumentVersions(docId: string, leftVersionId: string, rightVersionId: string): Promise<KnowledgeDocumentVersionComparison> {
  const payload = await getJson<KnowledgeDocumentVersionComparison | { data?: KnowledgeDocumentVersionComparison }>(`/api/knowledge/documents/${enc(docId)}/versions/compare`, { left_version_id: leftVersionId, right_version_id: rightVersionId });
  return payload && typeof payload === 'object' && 'data' in payload && payload.data ? payload.data : payload as KnowledgeDocumentVersionComparison;
}
export const publishKnowledgeDocumentVersion = (docId: string, versionId: string, reason = 'published by knowledge administrator') =>
  postJson<Rec>(`/api/knowledge/documents/${enc(docId)}/versions/${enc(versionId)}/publish`, { confirm: true, reason });
export const supersedeKnowledgeDocumentVersion = (docId: string, versionId: string, replacementVersionId: string, reason = 'superseded by knowledge administrator') =>
  postJson<Rec>(`/api/knowledge/documents/${enc(docId)}/versions/${enc(versionId)}/supersede`, { confirm: true, replacement_version_id: replacementVersionId, reason });
export const rollbackKnowledgeDocumentVersion = (docId: string, versionId: string, reason = 'rollback by knowledge administrator') =>
  postJson<Rec>(`/api/knowledge/documents/${enc(docId)}/versions/${enc(versionId)}/rollback`, { confirm: true, reason });

export interface KnowledgeOfficialUrlImportPayload { url: string; source_kind: string; vendor: string; product_family: string; version_scope: Record<string, string>; terms_review_status: string; publish_to_knowledge_base?: boolean; reviewer?: string; name?: string; description?: string; idempotency_key?: string }
export interface KnowledgeOfficialSeedBatchResult {
  batch_id: string; tenant_id?: string; item_count: number; succeeded_count: number; failed_count: number;
  rate_limit_per_minute?: number; concurrency?: number; elapsed_ms?: number;
  items: Array<{ index: number; url: string; success: boolean; replayed?: boolean; continuation_required?: boolean; source_id?: string; source_version_id?: string; job?: { id?: string; execution_state?: string; phase?: string; progress_percent?: number }; error?: { code?: string; retryable?: boolean } | null }>;
  alerts?: Rec[];
}
export interface KnowledgeMetadataPreviewRequest { name: string; content: string; vendor?: string; platform?: string | null; knowledge_source_type?: string; source_trust_level?: string; chunk_size?: number; metadata?: Rec }
export interface KnowledgeMetadataPreview {
  preview_id: string; confirmation_token: string; expires_at: number; metadata_parse_status: string;
  normalized: { name: string; vendor: string; platform: string | null; knowledge_source_type: string; source_trust_level: string; chunk_size: number; metadata_parse_status: string; format: string; parser_name: string; parser_version: string; parse_warnings: string[]; metadata: Rec; metadata_columns: Rec; content_sha256: string; content_bytes: number; body_characters: number };
  warnings: string[]; requires_confirmation: true;
}
export type KnowledgeIngestionExecutionState = 'all' | 'queued' | 'running' | 'retry_wait' | 'paused' | 'cancel_requested' | 'cancelled' | 'succeeded' | 'failed';
export interface KnowledgeIngestionJobSummary {
  id: string; job_kind: string; status?: string; lifecycle_status?: string; execution_state: string; phase: string;
  phase_started_at?: string | null; started_at?: string | null; finished_at?: string | null; created_at?: string | null; updated_at?: string | null;
  retry_of_job_id?: string | null; total_count: number; processed_count: number; parsed_count: number; failed_count: number;
  succeeded_count: number; skipped_count: number; retryable_failed_count: number; error_count: number; progress_percent: number;
  retry_count: number; max_retries: number; attempt_no: number; next_retry_at?: string | null; last_error_code?: string | null;
  last_error_at?: string | null; cancel_requested_at?: string | null; cancelled_at?: string | null; lease_held?: boolean;
}
export type KnowledgeIngestionJobsResponse = AISecurityPage<KnowledgeIngestionJobSummary>;
export interface KnowledgeIngestionJobsQuery { executionState?: Exclude<KnowledgeIngestionExecutionState, 'all'> | ''; phase?: string; jobKind?: string; search?: string; page?: number; pageSize?: number; signal?: AbortSignal }
export interface KnowledgeIngestionJobErrors {
  job_id: string; phase: string; execution_state: string; last_error_code?: string | null; last_error_at?: string | null; error_count: number;
  errors: Array<{ code?: string; safe_message?: string; message?: string; phase?: string; attempt_no?: number; retryable?: boolean; occurred_at?: string; correlation_id?: string }>;
}
export async function listKnowledgeIngestionJobs(q: KnowledgeIngestionJobsQuery = {}): Promise<KnowledgeIngestionJobsResponse> {
  const page = q.page ?? 1; const pageSize = q.pageSize ?? 20;
  const payload = await getJson<{ items?: KnowledgeIngestionJobSummary[]; data?: KnowledgeIngestionJobSummary[]; total?: number; count?: number; page?: number; page_size?: number; total_pages?: number }>(
    '/api/knowledge/ingestion/jobs', { page, page_size: pageSize, execution_state: q.executionState || undefined, phase: q.phase, job_kind: q.jobKind, search: q.search }, { signal: q.signal },
  );
  const total = Number(payload.total ?? payload.count ?? 0);
  const resolvedPageSize = Number(payload.page_size ?? pageSize);
  return { items: payload.items ?? payload.data ?? [], total, page: Number(payload.page ?? page), page_size: resolvedPageSize, total_pages: Number(payload.total_pages ?? Math.max(1, Math.ceil(total / resolvedPageSize))) };
}
export const getKnowledgeIngestionJobErrors = async (jobId: string, signal?: AbortSignal) =>
  (await apiRequest<{ data: KnowledgeIngestionJobErrors }>(`/api/knowledge/ingestion/jobs/${enc(jobId)}/errors`, { signal })).data;
export const retryKnowledgeIngestionJob = async (jobId: string, requestId = '') =>
  (await postJson<{ data: KnowledgeIngestionJobSummary }>(`/api/knowledge/ingestion/jobs/${enc(jobId)}/retry`, requestId ? { request_id: requestId } : {})).data;
export const importKnowledgeOfficialUrl = (payload: KnowledgeOfficialUrlImportPayload) => postJson<Rec>('/api/knowledge/ingestion/official-url', payload);
export const importKnowledgeOfficialSeedBatch = async (items: KnowledgeOfficialUrlImportPayload[], options: { rateLimitPerMinute?: number; concurrency?: number; backoffBaseSeconds?: number; requestId?: string } = {}) =>
  (await postJson<{ data: KnowledgeOfficialSeedBatchResult }>('/api/knowledge/ingestion/official-seed-batch', {
    items, rate_limit_per_minute: options.rateLimitPerMinute ?? 6, concurrency: options.concurrency ?? 2,
    backoff_base_seconds: options.backoffBaseSeconds ?? 0.25, ...(options.requestId ? { request_id: options.requestId } : {}),
  })).data;
export const previewKnowledgeDocumentMetadata = async (payload: KnowledgeMetadataPreviewRequest) =>
  (await postJson<{ data: KnowledgeMetadataPreview }>('/api/ai/assistant/documents/metadata-preview', {
    name: payload.name, content: payload.content, vendor: payload.vendor ?? 'all', platform: payload.platform ?? null,
    knowledge_source_type: payload.knowledge_source_type ?? 'user_document', source_trust_level: payload.source_trust_level ?? 'internal',
    chunk_size: payload.chunk_size ?? 800, metadata: payload.metadata ?? {},
  })).data;
export const importKnowledgeEnterpriseSop = (file: File, fields: { title: string; owner: string; department: string; description?: string }) => {
  const form = new FormData();
  form.append('file', file); form.append('title', fields.title); form.append('owner', fields.owner);
  form.append('department', fields.department); form.append('classification', 'INTERNAL');
  if (fields.description) form.append('description', fields.description);
  return apiRequest<Rec>('/api/knowledge/ingestion/enterprise-sop', { method: 'POST', body: form });
};
export interface KnowledgeEnterpriseSopBatchItem { filename: string; status: 'queued' | 'succeeded' | 'failed'; success: boolean; job?: KnowledgeIngestionJobSummary | null; error?: { code?: string; message?: string } | null }
export const importKnowledgeEnterpriseSopBatch = (files: File[]) => {
  const form = new FormData();
  files.forEach((file) => form.append('files', file));
  form.append('classification', 'INTERNAL');
  return apiRequest<{ success: boolean; data: { strategy: 'file_level_commit'; total: number; accepted: number; failed: number; items: KnowledgeEnterpriseSopBatchItem[] } }>('/api/knowledge/ingestion/enterprise-sop/batch', { method: 'POST', body: form });
};
export const addKnowledgeDocument = (data: { name: string; content: string; vendor: string; platform?: string | null; knowledge_source_type?: string; metadata?: Rec; metadata_confirmation_token?: string; metadata_confirmed?: boolean }) =>
  postJson<any>('/api/ai/assistant/documents', data);
export const clearSampleKnowledge = () => postJson<any>('/api/ai/assistant/clear-sample-knowledge');

export type KnowledgeDocumentAction = 'delete' | 'disable' | 'enable' | 'reparse' | 'rechunk' | 'reindex';
export interface KnowledgeDocumentActionResult {
  action_id: string; action: KnowledgeDocumentAction; document_id: string; status: 'queued' | 'running' | 'succeeded' | 'failed';
  job_id?: string; idempotent?: boolean; previous_status?: string; current_status?: string;
  impact: { documents: number; chunks: number; indexes: number; references: number; reference_details?: Array<{ type: string; count: number }>; reference_scope?: string };
  recovery: { recovery: string }; job?: Rec;
}
export interface KnowledgeDocumentActionImpact { document_id: string; name: string; current_status: string; impact: KnowledgeDocumentActionResult['impact']; recovery: Record<string, string>; safe_to_confirm: boolean }
export const getKnowledgeDocumentActionImpact = (docId: string) => apiRequest<KnowledgeDocumentActionImpact>(`/api/ai/assistant/documents/${enc(docId)}/actions/impact`);
export const runKnowledgeDocumentAction = (docId: string, action: KnowledgeDocumentAction, data: { confirm: boolean; reason?: string }) =>
  postJson<KnowledgeDocumentActionResult>(`/api/ai/assistant/documents/${enc(docId)}/actions/${action}`, data);
const DEFAULT_REASON = 'confirmed by knowledge administrator';
export const deleteKnowledgeDocument = (docId: string, reason = DEFAULT_REASON) => runKnowledgeDocumentAction(docId, 'delete', { confirm: true, reason });
export const disableKnowledgeDocument = (docId: string, reason = DEFAULT_REASON) => runKnowledgeDocumentAction(docId, 'disable', { confirm: true, reason });
export const reparseKnowledgeDocument = (docId: string, reason = DEFAULT_REASON) => runKnowledgeDocumentAction(docId, 'reparse', { confirm: true, reason });
export const rechunkKnowledgeDocument = (docId: string, reason = DEFAULT_REASON) => runKnowledgeDocumentAction(docId, 'rechunk', { confirm: true, reason });
export const reindexKnowledgeDocument = (docId: string, reason = DEFAULT_REASON) => runKnowledgeDocumentAction(docId, 'reindex', { confirm: true, reason });
export const enableKnowledgeDocument = (docId: string, reason = DEFAULT_REASON) => runKnowledgeDocumentAction(docId, 'enable', { confirm: true, reason });
export const batchDeleteKnowledgeDocuments = (docIds: string[], reason = DEFAULT_REASON) =>
  postJson<any>('/api/ai/assistant/documents/batch-delete', { doc_ids: docIds, confirm: true, reason });

export interface CopilotToolDefinition { name: string; cmd: string; label: string; title: string; description: string; hint: string; category: string; risk_level: string; prompt_template: string; enable_web?: boolean; mcp_callable?: boolean }
export interface ParsedCopilotAttachment { filename: string; extension: string; size_bytes: number; char_count: number; truncated: boolean; decision: string; user_message: string; text: string }
export const getCopilotTools = () => apiRequest<{ tools: CopilotToolDefinition[]; mcp_endpoint: string | null }>('/api/ai/assistant/tools');
export const parseCopilotAttachment = (file: File) => {
  const formData = new FormData(); formData.append('file', file);
  return apiRequest<ParsedCopilotAttachment>('/api/ai/assistant/attachments/parse', { method: 'POST', body: formData });
};

export interface SemanticEmbeddingStatusResponse {
  available?: boolean; configured?: boolean; enabled?: boolean; model?: string; dimensions?: number; provider?: string; reason?: string;
  configured_embedding_models?: Array<{ id: string; name: string; model_code: string; provider_name: string; enabled: boolean }>;
  chunk_stats?: { total_chunks: number; semantic_v2_chunks: number; local_v1_chunks: number };
}
export interface KnowledgeReindexJobResponse { job_id?: string; id?: string; status?: string; total_documents?: number; processed_documents?: number; failed_documents?: number; message?: string }
export const getSemanticEmbeddingStatus = () => apiRequest<SemanticEmbeddingStatusResponse>('/api/ai/models/semantic-embedding/status');
export const startKnowledgeReindex = (payload: { scope?: string; reason?: string } = {}) => postJson<KnowledgeReindexJobResponse>('/api/ai/assistant/knowledge-reindex', payload);
export const getKnowledgeReindexStatus = (jobId: string) => apiRequest<KnowledgeReindexJobResponse>(`/api/ai/assistant/knowledge-reindex/${enc(jobId)}`);

