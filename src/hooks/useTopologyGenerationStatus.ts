import { useCallback } from 'react';
import { apiRequest } from '../api/http';
import { useApiQuery } from './useApiQuery';

export type TopologyGenerationStatus = {
  generation: {
    strategy: string;
    automatic: { enabled: boolean; job_id: string; interval_seconds: number; scope: string };
    manual: { enabled: boolean; scopes: string[] };
    evidence_ttl_seconds: number;
    stale_retention_seconds: number;
    pipeline: Array<{ stage: string; description: string }>;
  };
  inventory: {
    managed_devices: number; eligible_devices: number; total_observations: number;
    matched_observations: number; ambiguous_observations: number; unmatched_observations: number;
    managed_links: number; multi_evidence_links: number; stale_links: number; last_observation_at?: string | null;
  };
  latest_manual_run?: {
    id: string; scope: string; site_id?: string; status: string; started_at?: string; completed_at?: string | null;
    total_devices?: number; success_devices?: number; failed_devices?: number; last_error_code?: string;
  } | null;
  warnings: Array<{ code: string; count: number; message: string; severity?: string; blocking?: boolean }>;
  health: 'healthy' | 'degraded' | 'empty';
};

export const useTopologyGenerationStatus = (refreshKey?: string) => {
  const { data, error, isLoading, refetch } = useApiQuery<TopologyGenerationStatus>(
    ['topology-generation-status', refreshKey ?? 'default'],
    ({ signal }) => apiRequest<TopologyGenerationStatus>('/api/topology/generation-status', { signal }),
    { keepPreviousData: true },
  );
  const refresh = useCallback(async () => { await refetch(); }, [refetch]);
  return { status: data ?? null, error: error ? error.message : '', loading: isLoading, refresh };
};
