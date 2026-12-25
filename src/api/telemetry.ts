import { apiRequest, buildQueryString, createCrudClient } from './http';
import type {
  TelemetryActionAccepted,
  TelemetryCollectorCapacity,
  TelemetryCollectorOption,
  TelemetryDeviceConfig,
  TelemetryPage,
  TelemetryProtocolProfile,
  TelemetrySimulationResult,
  TelemetrySubscription,
  TelemetrySubscriptionAction,
  TelemetrySubscriptionStatus,
  TelemetrySubscriptionTemplate,
  TelemetryTlsProfile,
} from '../types/telemetry';

export const TELEMETRY_API_PREFIX = '/api/monitoring/telemetry';

export type TelemetrySubscriptionStateFilter = 'all' | 'connected' | 'awaiting' | 'disabled' | 'failed';

export interface TelemetrySubscriptionListParams { page?: number; page_size?: number; q?: string; state?: TelemetrySubscriptionStateFilter;}

const templatesClient = createCrudClient<TelemetrySubscriptionTemplate, Record<string, unknown>, Record<string, unknown>, TelemetryPage<TelemetrySubscriptionTemplate>>(
  `${TELEMETRY_API_PREFIX}/templates`,
  { updateMethod: 'PATCH' },
);
const tlsClient = createCrudClient<TelemetryTlsProfile, Record<string, unknown>, Record<string, unknown>, { items: TelemetryTlsProfile[] }>(
  `${TELEMETRY_API_PREFIX}/tls-profiles`,
);
const subscriptionsClient = createCrudClient<TelemetrySubscription, Record<string, unknown>, Record<string, unknown>, TelemetryPage<TelemetrySubscription>>(
  `${TELEMETRY_API_PREFIX}/subscriptions`,
);

export const getTelemetryProfiles = (signal?: AbortSignal) =>
  apiRequest<TelemetryPage<TelemetryProtocolProfile>>(`${TELEMETRY_API_PREFIX}/profiles`, { signal });

export const getTelemetryTemplates = (signal?: AbortSignal) => templatesClient.list({ page: 1, page_size: 100 }, { signal });

export const createTelemetryTemplate = (payload: {
  profile_id: string;
  template_key: string;
  version: number;
  metric_mappings: Array<Record<string, unknown>>;
  estimated_series: number;
  default_interval_seconds: number;
}) => templatesClient.create(payload);

export const updateTelemetryTemplateDraft = (templateId: string, payload: {
  metric_mappings?: Array<Record<string, unknown>>;
  estimated_series?: number;
  default_interval_seconds?: number;
}) => templatesClient.patch(templateId, payload);

export const publishTelemetryTemplate = (templateId: string) =>
  apiRequest<TelemetrySubscriptionTemplate>(templatesClient.url(`${encodeURIComponent(templateId)}/publish`), { method: 'POST' });

export const getTelemetryTlsProfiles = (signal?: AbortSignal) => tlsClient.list(undefined, { signal });

export const createTelemetryTlsProfile = (payload: {
  name: string;
  ca_certificate_ref: string;
  client_certificate_ref: string;
  encrypted_private_key_ref: string;
  fingerprint: string;
}) => tlsClient.create(payload);

export const getTelemetryCollectors = (signal?: AbortSignal) =>
  apiRequest<{ items: TelemetryCollectorOption[] }>(`${TELEMETRY_API_PREFIX}/collectors`, { signal });

export const getTelemetryDeviceConfig = (deviceId: string, signal?: AbortSignal) =>
  apiRequest<TelemetryDeviceConfig | null>(`${TELEMETRY_API_PREFIX}/devices/${encodeURIComponent(deviceId)}/config`, { signal });

export const saveTelemetryDeviceConfig = (deviceId: string, payload: TelemetryDeviceConfig) =>
  apiRequest<TelemetryDeviceConfig>(`${TELEMETRY_API_PREFIX}/devices/${encodeURIComponent(deviceId)}/config`, {method: 'PUT', body: JSON.stringify(payload),});

export const createTelemetrySubscription = (deviceId: string, payload: {
  name: string;
  template_id: string;
  template_version: number;
  interval_seconds: number;
  path_filters: string[];
}) => apiRequest<TelemetrySubscription>(`${TELEMETRY_API_PREFIX}/devices/${encodeURIComponent(deviceId)}/subscriptions`, {method: 'POST', body: JSON.stringify(payload),});

export const getTelemetrySubscriptions = (params: TelemetrySubscriptionListParams = {}, signal?: AbortSignal) => {
  const qs = buildQueryString({
    page: params.page,
    page_size: params.page_size,
    q: params.q?.trim() || undefined,
    state: params.state && params.state !== 'all' ? params.state : undefined,
  });
  return apiRequest<TelemetryPage<TelemetrySubscription>>(`${TELEMETRY_API_PREFIX}/subscriptions${qs}`, { signal });
};

export const getTelemetrySubscriptionStatus = (subscriptionId: string, signal?: AbortSignal) =>
  apiRequest<TelemetrySubscriptionStatus>(subscriptionsClient.url(`${encodeURIComponent(subscriptionId)}/status`), { signal });

export const getTelemetryCollectorCapacity = (collectorId: string, signal?: AbortSignal) =>
  apiRequest<TelemetryCollectorCapacity>(`${TELEMETRY_API_PREFIX}/collectors/${encodeURIComponent(collectorId)}/capacity`, { signal });

export const runTelemetrySubscriptionAction = (subscriptionId: string, action: TelemetrySubscriptionAction) =>
  apiRequest<TelemetryActionAccepted>(subscriptionsClient.url(`${encodeURIComponent(subscriptionId)}/${action}`), { method: 'POST' });

export const simulateTelemetrySubscription = (subscriptionId: string) =>
  apiRequest<TelemetrySimulationResult>(subscriptionsClient.url(`${encodeURIComponent(subscriptionId)}/simulate`), { method: 'POST' });

export const deleteTelemetrySubscription = (subscriptionId: string) =>
  apiRequest<TelemetryActionAccepted>(subscriptionsClient.url(encodeURIComponent(subscriptionId)), { method: 'DELETE' });

