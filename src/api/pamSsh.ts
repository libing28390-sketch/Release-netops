import { apiRequest } from './http';

export interface SshAccessProfile {
  id: string;
  asset_id: string;
  profile_name: string;
  target_host?: string;
  port: number;
  enabled: boolean;
}

export interface SshAccessProfileInput {
  profile_name: string;
  target_host: string;
  port: number;
  enabled: boolean;
}

interface SshProfileCollection {
  items?: SshAccessProfile[];
}

interface SshProfileEnvelope {
  success?: boolean;
  data?: SshAccessProfile;
}

function unwrapProfile(payload: SshProfileEnvelope | SshAccessProfile): SshAccessProfile {
  if (payload && typeof payload === 'object' && 'success' in payload && 'data' in payload) {
    if (payload.success === false || !payload.data) throw new Error('SSH profile request failed');
    return payload.data;
  }
  return payload as SshAccessProfile;
}

export async function listSshAccessProfiles(assetId: string, signal?: AbortSignal): Promise<SshAccessProfile[]> {
  const payload = await apiRequest<SshProfileCollection | SshAccessProfile[]>(
    `/api/assets/${encodeURIComponent(assetId)}/ssh-profiles`,
    { signal, cache: 'no-store' },
  );
  const items = Array.isArray(payload) ? payload : payload?.items;
  if (!Array.isArray(items)) throw new Error('Invalid SSH profile response');
  return items;
}

export async function createSshAccessProfile(assetId: string, input: SshAccessProfileInput): Promise<SshAccessProfile> {
  const payload = await apiRequest<SshProfileEnvelope | SshAccessProfile>(
    `/api/assets/${encodeURIComponent(assetId)}/ssh-profiles`,
    { method: 'POST', body: JSON.stringify(input) },
  );
  return unwrapProfile(payload);
}

export async function updateSshAccessProfile(
  assetId: string,
  profileId: string,
  input: SshAccessProfileInput,
): Promise<SshAccessProfile> {
  const payload = await apiRequest<SshProfileEnvelope | SshAccessProfile>(
    `/api/assets/${encodeURIComponent(assetId)}/ssh-profiles/${encodeURIComponent(profileId)}`,
    { method: 'PUT', body: JSON.stringify(input) },
  );
  return unwrapProfile(payload);
}

export async function deleteSshAccessProfile(assetId: string, profileId: string): Promise<void> {
  await apiRequest<unknown>(
    `/api/assets/${encodeURIComponent(assetId)}/ssh-profiles/${encodeURIComponent(profileId)}`,
    { method: 'DELETE' },
  );
}
