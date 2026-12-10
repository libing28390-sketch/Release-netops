import { apiRequest } from './http';

export type AssetImportJobStatus = 'pending' | 'running' | 'completed' | 'failed' | 'interrupted';

export const ASSET_IMPORT_JOB_TERMINAL_STATUSES: readonly AssetImportJobStatus[] = ['completed', 'failed', 'interrupted'];

/** Reference returned by POST /api/assets/import when background enrichment is pending. */
export type AssetImportJobRef = {
  batch_id: string;
  status: AssetImportJobStatus | string;
};

/** Response of GET /api/assets/import-jobs/{batch_id}. */
export type AssetImportJob = {
  batch_id: string;
  status: AssetImportJobStatus | string;
  total: number;
  processed: number;
  succeeded: number;
  failed: number;
  summary: Record<string, unknown>;
  error: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  finished_at?: string | null;
};

/** Fields added to the detailed asset import response for background enrichment tracking. */
export type AssetImportJobResponseFields = {
  enrichment_pending?: boolean;
  batch_id?: string | null;
  import_job?: AssetImportJobRef | null;
};

export const isAssetImportJobTerminal = (status: unknown): boolean => (
  typeof status === 'string' && (ASSET_IMPORT_JOB_TERMINAL_STATUSES as readonly string[]).includes(status)
);

/** Returns the batch id to poll, or null when the backend did not start a tracked job (older backends). */
export const getAssetImportJobBatchId = (response: AssetImportJobResponseFields | null | undefined): string | null => {
  if (!response || !response.enrichment_pending) return null;
  const direct = typeof response.batch_id === 'string' ? response.batch_id.trim() : '';
  if (direct) return direct;
  const nested = response.import_job && typeof response.import_job.batch_id === 'string'
    ? response.import_job.batch_id.trim()
    : '';
  return nested || null;
};

const toCount = (value: unknown): number => {
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed > 0 ? Math.floor(parsed) : 0;
};

export const normalizeAssetImportJob = (payload: unknown, batchId: string): AssetImportJob => {
  const raw = payload && typeof payload === 'object' ? payload as Record<string, unknown> : {};
  return {
    batch_id: typeof raw.batch_id === 'string' && raw.batch_id ? raw.batch_id : batchId,
    status: typeof raw.status === 'string' ? raw.status : 'pending',
    total: toCount(raw.total),
    processed: toCount(raw.processed),
    succeeded: toCount(raw.succeeded),
    failed: toCount(raw.failed),
    summary: raw.summary && typeof raw.summary === 'object' && !Array.isArray(raw.summary)
      ? raw.summary as Record<string, unknown>
      : {},
    error: typeof raw.error === 'string' && raw.error.trim() ? raw.error : null,
    created_at: typeof raw.created_at === 'string' ? raw.created_at : null,
    updated_at: typeof raw.updated_at === 'string' ? raw.updated_at : null,
    finished_at: typeof raw.finished_at === 'string' ? raw.finished_at : null,
  };
};

export async function fetchAssetImportJob(batchId: string, init: RequestInit = {}): Promise<AssetImportJob> {
  const payload = await apiRequest<unknown>(`/api/assets/import-jobs/${encodeURIComponent(batchId)}`, init);
  return normalizeAssetImportJob(payload, batchId);
}
