import { apiRequest } from './http';

export type AccessEndpointProtocol = 'ssh' | 'http' | 'https' | 'rdp' | 'vnc' | string;
export type AccessEndpointMode = 'pam_terminal' | 'pam_web_agent' | 'pam_guacamole' | string;

/** A server-authorized, secret-free summary used by the Access Center. */
export interface AccessEndpointSummary {
  id: string;
  profile_id: string;
  asset_id: string;
  name: string;
  protocol: AccessEndpointProtocol;
  host: string;
  port: number;
  path: string;
  source_type: string;
  access_mode: AccessEndpointMode;
  normal_allowed: boolean;
  privileged_allowed: boolean;
  enabled: boolean;
}

interface EndpointCollection { items?: AccessEndpointSummary[];}

function getItems(payload: EndpointCollection | AccessEndpointSummary[]): AccessEndpointSummary[] {
  const items = Array.isArray(payload) ? payload : payload?.items;
  if (!Array.isArray(items)) throw new Error('Invalid access endpoint response');
  return items;
}

/** Load endpoint summaries in requests containing at most 200 asset IDs. */
export async function listAccessEndpointSummariesBatch(
  assetIds: string[],
  signal?: AbortSignal,
): Promise<AccessEndpointSummary[]> {
  const uniqueIds = Array.from(new Set(assetIds.map(id => String(id).trim()).filter(Boolean)));
  const batches: string[][] = [];
  for (let index = 0; index < uniqueIds.length; index += 200) {
    batches.push(uniqueIds.slice(index, index + 200));
  }
  const results: AccessEndpointSummary[][] = [];
  const controller = new AbortController();
  const abort = () => controller.abort();
  signal?.throwIfAborted();
  signal?.addEventListener('abort', abort, { once: true });
  let next = 0;
  const worker = async () => {
    while (next < batches.length && !controller.signal.aborted) {
      const index = next++;
      const params = new URLSearchParams({ asset_ids: batches[index].join(',') });
      const payload = await apiRequest<EndpointCollection | AccessEndpointSummary[]>(
        `/api/pam/access-endpoints?${params.toString()}`,
        { signal: controller.signal, cache: 'no-store' },
      );
      results[index] = getItems(payload);
    }
  };
  try {
    await Promise.all(Array.from({ length: Math.min(4, batches.length) }, worker));
    signal?.throwIfAborted();
  } catch (error) {
    abort();
    throw error;
  } finally {
    signal?.removeEventListener('abort', abort);
  }
  return results.flat();
}

