/**
 * Restricted business accounts (Sales / Business Staff).
 *
 * These accounts may only use the business operations API.  The frontend
 * renders a dedicated portal for them instead of the operations console, so
 * they never trigger device, alert or monitoring requests.  This is a UX
 * boundary only; the backend enforces the real one.
 */
export const SALES_PROFILE = 'Sales';
export const BUSINESS_STAFF_PROFILE = 'Business Staff';
export const BUSINESS_PROFILES = new Set<string>([SALES_PROFILE, BUSINESS_STAFF_PROFILE]);
export const BUSINESS_PORTAL_PATH = '/business/my-services';

const SESSION_SNAPSHOT_KEY = 'netops_session_snapshot';

export const isBusinessProfile = (profile?: string | null): boolean => BUSINESS_PROFILES.has(String(profile || ''));

export interface BusinessSession { id?: string; username: string; display_name?: string; role_profile: string; preferred_language?: 'zh' | 'en';}

/** Business session from the stored snapshot, or null for every other account. */
export function readBusinessSession(): BusinessSession | null {
  try {
    if (typeof localStorage === 'undefined' || typeof sessionStorage === 'undefined') return null;
    if (!localStorage.getItem('netops_token')) return null;
    const parsed = JSON.parse(sessionStorage.getItem(SESSION_SNAPSHOT_KEY) || 'null');
    if (parsed && typeof parsed.username === 'string' && isBusinessProfile(parsed.role_profile)) {
      return parsed as BusinessSession;
    }
  } catch {
    // malformed snapshot: fall back to the normal app, which re-verifies the session
  }
  return null;
}

/** After login, switch business accounts to their portal with a full reload. */
export function enterBusinessPortalIfNeeded(user?: { role_profile?: string } | null): boolean {
  if (!user || !isBusinessProfile(user.role_profile)) return false;
  if (typeof window !== 'undefined') {
    window.location.replace(user.role_profile === BUSINESS_STAFF_PROFILE ? '/business/workbench' : BUSINESS_PORTAL_PATH);
  }
  return true;
}

export function formatBandwidth(bps?: number | null, zh = true): string {
  if (!bps || bps <= 0) return zh ? '未填写' : 'Not set';
  if (bps >= 1_000_000_000 && bps % 1_000_000_000 === 0) return `${bps / 1_000_000_000}G`;
  if (bps >= 1_000_000) return `${Math.round(bps / 1_000_000)}M`;
  if (bps >= 1_000) return `${Math.round(bps / 1_000)}K`;
  return `${bps} bps`;
}

export type MonitoringStatus = 'normal' | 'degraded' | 'down' | 'unknown' | 'not_configured' | 'stale';

export function monitoringStatusLabel(status: string | undefined, zh = true): string {
  const labels: Record<MonitoringStatus, [string, string]> = {
    normal: ['正常', 'Normal'],
    degraded: ['质量下降', 'Degraded'],
    down: ['中断', 'Down'],
    unknown: ['状态未知', 'Unknown'],
    not_configured: ['监控未配置', 'Monitoring not configured'],
    stale: ['数据过期', 'Stale'],
  };
  const pair = labels[(status || 'unknown') as MonitoringStatus] || labels.unknown;
  return zh ? pair[0] : pair[1];
}

