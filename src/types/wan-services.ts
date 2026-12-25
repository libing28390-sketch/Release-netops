export type WanLogicalServiceType =
  | 'unknown'
  | 'l3vpn'
  | 'l2vpn'
  | 'sdwan_overlay'
  | 'ipsec_vpn'
  | 'cloud_private'
  | 'other';

export type WanLogicalServiceStatus = 'active' | 'inactive' | 'retired' | string;
export type WanLogicalServiceEndpointRole =
  | 'unknown'
  | 'ce'
  | 'pe'
  | 'internet_edge'
  | 'isp_gateway'
  | 'wan_edge'
  | 'dc_edge'
  | 'cloud_gateway'
  | 'handoff';

export interface WanLogicalServiceEndpoint {
  endpoint_key: string;
  endpoint_role: WanLogicalServiceEndpointRole | string;
  endpoint_type: string;
  site_id: string;
  site_name?: string | null;
  endpoint_name: string;
  device_id?: string | null;
  interface_id?: string | null;
  if_index?: number | null;
}

export interface WanLogicalServiceMember {
  circuit_id: string;
  circuit_name?: string | null;
  link_name?: string | null;
  membership_role?: string | null;
  sort_order?: number | null;
  [key: string]: unknown;
}

export interface WanLogicalServiceItem {
  id: string;
  name?: string | null;
  service_code?: string | null;
  service_type?: WanLogicalServiceType | string | null;
  description?: string | null;
  status?: WanLogicalServiceStatus | null;
  configuration_version?: number | null;
  endpoints?: WanLogicalServiceEndpoint[] | null;
  members?: WanLogicalServiceMember[] | null;
  service_path_status?: string | null;
  service_path_reason?: string | null;
}

export interface WanLogicalServiceSummary {
  total_services?: number | null;
  active_services?: number | null;
  inactive_services?: number | null;
  retired_services?: number | null;
  path_healthy_services?: number | null;
  path_degraded_services?: number | null;
  path_unhealthy_services?: number | null;
  path_unknown_services?: number | null;
}

export interface WanLogicalServiceOverviewResponse extends WanLogicalServiceSummary {
  summary?: WanLogicalServiceSummary | null;
  items?: WanLogicalServiceItem[];
  generated_at?: string | null;
}

export interface WanLogicalServiceListResponse {
  items: WanLogicalServiceItem[];
  total: number;
  summary?: WanLogicalServiceSummary | null;
  page: number;
  page_size: number;
  pages: number;
}

export interface WanLogicalServicePayload {
  name: string;
  service_code: string;
  service_type: WanLogicalServiceType;
  description: string;
  status: 'active' | 'inactive' | 'retired';
  endpoints: WanLogicalServiceEndpoint[];
  members: Array<Pick<WanLogicalServiceMember, 'circuit_id' | 'membership_role' | 'sort_order'>>;
  expected_version?: number;
}

export type WanServicePathScope = 'ce_pe' | 'ce_ce' | 'end_to_end';

export interface WanServicePathEvidenceSample {
  id?: string;
  path_scope?: WanServicePathScope | string | null;
  status?: string | null;
  effective_status?: string | null;
  effective_path_status?: string | null;
  reason?: string | null;
  effective_reason?: string | null;
  effective_path_reason?: string | null;
  source?: string | null;
  observed_at?: string | null;
  is_stale?: boolean;
  is_future_dated?: boolean;
  latency_ms?: number | null;
  packet_loss_percent?: number | null;
  latest_path_status?: string | null;
  latest_path_reason?: string | null;
  path_status?: string | null;
  path_reason?: string | null;
}

export interface WanServiceSlaResponse {
  service_id: string;
  configuration_version?: number;
  sla_status?: string | null;
  sla_reason?: string | null;
  latest_path_status?: string | null;
  latest_path_reason?: string | null;
  path_scope?: WanServicePathScope | string | null;
  last_observed_at?: string | null;
  evidence_count?: number;
  window_hours?: number;
  samples?: WanServicePathEvidenceSample[];
}

export interface WanServiceCorrelationEvent {
  id: string;
  resource_type?: string;
  resource_id?: string;
  association_type?: string;
  association_label?: string;
  service_health_evidence?: boolean;
  title?: string;
  summary?: string;
  root_cause_code?: string;
  severity?: string;
  status?: string;
  starts_at?: string;
  [key: string]: unknown;
}

export interface WanServiceCorrelationListResponse {
  service_id: string;
  resource_type?: string;
  resource_id?: string;
  association_type?: string;
  association_label?: string;
  service_health_evidence?: boolean;
  items: WanServiceCorrelationEvent[];
  total: number;
  page?: number;
  page_size?: number;
  pages?: number;
}
