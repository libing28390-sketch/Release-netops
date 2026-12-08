import type {
  WanAccessMedium,
  WanBusinessPurpose,
  WanHealthStatus,
  WanLink,
  WanLinkHistoryResponse,
  WanLinkOptionsResponse,
  WanOverlayType,
  WanServiceType,
} from './wan';

export type WanCircuitSide = 'A' | 'Z';
export type WanCircuitEndpointType = 'managed' | 'unmanaged';
export type WanCircuitCounterOrientation = 'normal' | 'reversed';
export type WanCircuitMeasurementScope = 'dedicated' | 'shared_interface';
export type WanEndpointRole =
  | 'unknown'
  | 'ce'
  | 'pe'
  | 'internet_edge'
  | 'isp_gateway'
  | 'wan_edge'
  | 'dc_edge'
  | 'cloud_gateway'
  | 'handoff';
export type WanManagementDomain = 'unknown' | 'enterprise' | 'provider' | 'partner';

export type WanCircuitOptionQuery =
  | {
      mode: 'devices';
      site_id?: string;
      device_id?: string;
      page: number;
      page_size: number;
      keyword: string;
      service_type: WanServiceType;
      recommended_only: boolean;
    }
  | {
      mode: 'interfaces';
      device_id: string;
      page: number;
      page_size: number;
      keyword?: string;
    };

export interface WanCircuitEndpoint {
  id?: string;
  side: WanCircuitSide;
  endpoint_type: WanCircuitEndpointType;
  site_id: string;
  device_id?: string | null;
  interface_id?: string | null;
  interface_name?: string | null;
  if_index?: number | null;
  site_name?: string;
  endpoint_name?: string;
  endpoint_role?: WanEndpointRole;
  management_domain?: WanManagementDomain;
  vrf_name?: string | null;
  peer_ip?: string | null;
  vlan_id?: number | null;
  counter_orientation: WanCircuitCounterOrientation;
  measurement_scope: WanCircuitMeasurementScope;
  binding_version?: number | null;
  measurement_binding_version?: number | null;
  current?: WanEndpointSample | null;
  created_at?: string;
  updated_at?: string;
}

export interface WanEndpointSample {
  sampled_at?: string | null;
  fresh?: boolean;
  admin_status?: string;
  oper_status?: string;
  collection_status?: string;
  download_bps?: number | null;
  upload_bps?: number | null;
  download_util_pct?: number | null;
  upload_util_pct?: number | null;
  quality_flags?: Record<string, unknown> | string;
}

export interface WanCircuitCurrentStatus extends Partial<WanLink> {
  z_admin_status?: string;
  z_oper_status?: string;
  transport_status?: string;
  application_status?: string;
  endpoints?: WanCircuitEndpoint[];
}

export interface WanCircuitItem extends WanLink {
  archived_at?: string | null;
  endpoints?: WanCircuitEndpoint[];
  configuration_version?: number;
  current?: WanCircuitCurrentStatus | null;
  contract_start?: string | null;
  contract_end?: string | null;
  sla_target_pct?: number | null;
  grafana_url?: string | null;
  diagnostics_url?: string | null;
  probe_health?: { connectivity: string; coverage_percent: number | null };
  probe_samples?: {
    context_id: string;
    protocol: string;
    executor_type: string;
    executor_id: string;
    target_host: string;
    source_ip: string;
    vrf_name: string;
    execution_status: string;
    success: boolean | null;
    scheduled_at: string;
    finished_at: string | null;
    latency_ms: number | null;
    sent_count: number | null;
    received_count: number | null;
    packet_loss_percent: number | null;
    rtt_jitter_ms: number | null;
    error_type: string;
    stale: boolean;
    path_status: string;
    path_expires_at: string | null;
    path_direction: string | null;
  }[];
  traffic_comparison?: {
    status: 'unknown' | 'comparable';
    reason?: string;
    max_skew_seconds?: number;
    overlap_ratio?: number;
    directions?: Record<string, { egress_bps: number; ingress_bps: number; difference_bps: number }>;
  };
  nqa_results?: {
    binding_id?: string;
    adapter: string;
    instance_id: string;
    target_ip: string;
    sampled_at?: string | null;
    poll_status: string;
    sample_age_seconds?: number | null;
    fresh: boolean;
    binding_current?: boolean;
    path_verified: boolean;
    outcome?: 'reply' | 'timeout' | null;
    rtt_ms?: number | null;
    packet_loss_percent?: number | null;
  }[];
}

export interface WanCircuitListResponse {
  items: WanCircuitItem[];
  total: number;
  page: number;
  page_size: number;
  summary?: Record<string, number | string | null>;
}

export interface WanCircuitDetailResponse {
  item: WanCircuitItem;
}

export interface WanCircuitHistoryResponse extends Omit<WanLinkHistoryResponse, 'link'> {
  link?: WanCircuitItem;
  endpoint_history?: Record<WanCircuitSide, WanEndpointHistoryPoint[]>;
}

export type WanProbeHistorySource = 'probe' | 'nqa';

export interface WanProbeHistoryPoint {
  bucket_at: string;
  timestamp?: string;
  status?: string;
  latency_ms?: number | null;
  packet_loss_percent?: number | null;
  rtt_jitter_ms?: number | null;
}

export interface WanEndpointHistoryPoint {
  sampled_at: string;
  download_bps?: number | null;
  upload_bps?: number | null;
  in_error_rate?: number | null;
  out_error_rate?: number | null;
  in_discard_rate?: number | null;
  out_discard_rate?: number | null;
  collection_status?: string;
}

export interface WanCircuitSlaResponse {
  status: 'insufficient_data' | 'available' | string;
  reason_code?: string | null;
  window_start?: string | null;
  window_end?: string | null;
  availability?: {
    value?: number | null;
    lower_bound?: number | null;
    upper_bound?: number | null;
  } | null;
  coverage_pct?: number | null;
  /** Current backend returns a numeric slot count; newer responses may return a distribution object. */
  slots?: number | {
    up?: number;
    down?: number;
    unknown?: number;
    maintenance?: number;
  } | null;
  availability_pct?: number | null;
  reason?: string | null;
  policy_version?: number | null;
  policy?: WanCircuitSlaPolicy | null;
}

export interface WanCircuitSlaPolicy {
  availability_target_pct: number;
  latency_target_ms?: number | null;
  loss_target_pct?: number | null;
  measurement_window_days: number;
  minimum_coverage_pct: number;
  minimum_rtt_samples: number;
  minimum_loss_packets: number;
  availability_rule: 'any_success' | 'all_success';
  timezone: string;
  maintenance_excluded: boolean;
}

export interface WanCircuitSlaPolicyPayload extends WanCircuitSlaPolicy {
  expected_version: number;
}

export interface WanProbeTarget {
  id: string;
  target_name: string;
  host: string;
  probe_type: string;
  is_active?: boolean;
}

export type WanProbePurpose = 'availability' | 'quality' | 'application';
export type WanProbeScope = 'access_segment' | 'end_to_end_service' | 'application';
export type WanProbeExecutorType = 'platform' | 'device_native' | 'agent';
export type WanProbeRouteMode = 'default' | 'source_ip' | 'source_interface' | 'vrf';

export interface WanProbeRouteEvidence {
  evidence_status?: string | null;
  path_direction?: string | null;
  reason_code?: string | null;
  reason?: string | null;
  [key: string]: unknown;
}

export interface WanProbeCapabilityOption<T extends string> {
  mode?: T;
  scope?: T;
  supported: boolean;
  reason?: string | null;
}

export interface WanProbeEndpointOption {
  id: string;
  side: WanCircuitSide;
  endpoint_type: WanCircuitEndpointType;
  binding_valid: boolean;
  tenant_id?: string | null;
  site_id?: string | null;
  device_id?: string | null;
  interface_id?: string | null;
  if_index?: number | null;
  endpoint_name?: string;
  cmdb_device_id?: string | null;
  cmdb_device_tenant_id?: string | null;
  cmdb_device_site_id?: string | null;
  cmdb_interface_id?: string | null;
  cmdb_interface_device_id?: string | null;
  cmdb_if_index?: number | null;
}

export interface WanProbeExecutorCapability {
  id: string;
  type: WanProbeExecutorType;
  label: string;
  online: boolean;
  supports_path_verification: boolean;
  route_modes: Array<WanProbeCapabilityOption<WanProbeRouteMode>>;
  vrf_names?: string[];
  probe_scopes: Array<WanProbeCapabilityOption<WanProbeScope>>;
  reason?: string | null;
}

export interface WanProbeCapabilitiesResponse {
  executors: WanProbeExecutorCapability[];
  endpoints: WanProbeEndpointOption[];
}

export interface WanProbeBinding {
  id: string;
  link_id: string;
  target_id: string;
  link_name?: string;
  target_name?: string;
  host?: string;
  probe_type?: string;
  purpose?: WanProbePurpose | string;
  probe_scope?: WanProbeScope | string;
  endpoint_side?: WanCircuitSide | string;
  endpoint_id?: string | null;
  endpoint_version?: number | null;
  measurement_binding_version?: number | null;
  executor_type?: WanProbeExecutorType | string;
  executor_id?: string | null;
  source_interface_id?: string | null;
  vrf_name?: string | null;
  route_mode: WanProbeRouteMode | string;
  source_ip?: string | null;
  binding_configuration_version?: number | null;
  priority?: number;
  enabled?: boolean;
  route_evidence?: WanProbeRouteEvidence | null;
}

export interface WanProbeBindingPayload {
  link_id: string;
  target_id: string;
  route_mode: WanProbeRouteMode | string;
  source_ip: string;
  priority: number;
  enabled: boolean;
  purpose: WanProbePurpose | string;
  probe_scope: WanProbeScope | string;
  endpoint_side: WanCircuitSide | string;
  executor_type: WanProbeExecutorType | string;
  executor_id: string;
  source_interface_id: string;
  vrf_name: string;
  expected_version?: number;
}

export interface WanProbeBindingEvidenceRefreshResponse {
  success: boolean;
  item: {
    binding_id: string;
    configuration_version?: number;
    evidence_updated_at?: string;
    route_evidence: WanProbeRouteEvidence;
  };
}

export interface WanCircuitFormPayload extends Partial<WanLink> {
  endpoints: WanCircuitEndpoint[];
  service_type: WanServiceType;
  business_purpose: WanBusinessPurpose;
  overlay_type: WanOverlayType;
  access_medium: WanAccessMedium;
  contracted_download_mbps: number;
  contracted_upload_mbps: number;
  expected_version?: number;
}

export type WanCircuitOptions = WanLinkOptionsResponse;

export type WanCircuitStatus = WanHealthStatus | 'unknown';
