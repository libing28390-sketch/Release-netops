import { useState, useEffect, useCallback } from 'react';

export interface SystemLicenseInfo {
  valid: boolean;
  tier?: 'commercial' | 'trial' | 'free' | 'expired_readonly' | 'recovery' | string;
  policy_version?: number;
  policy_revision?: number;
  effective_state?: 'active' | 'trial' | 'degraded_free' | 'expired_readonly' | 'minimal_recovery' | string;
  requires_activation?: boolean;
  degraded_to_free?: boolean;
  trial_active?: boolean;
  trial_expired?: boolean;
  trial_started_at?: string | null;
  trial_expires_at?: string | null;
  trial_days_remaining?: number;
  license_id?: string | null;
  customer_id: string | null;
  company?: string;
  edition: string;
  license_type?: string;
  issued_at?: string | null;
  not_before?: string | null;
  expire_at?: string | null;
  expiration_date: string | null;
  days_remaining?: number;
  max_version?: string | null;
  current_version: string;
  machine_id?: string;
  bound_machine_id?: string | null;
  deployment_id?: string | null;
  issue_seq?: number | null;
  modules?: string[];
  purchased_modules?: string[];
  admin_enabled_modules?: string[];
  admin_paused_modules?: string[];
  pending_modules?: string[];
  readonly_modules?: string[];
  base_modules?: string[];
  paid_modules?: string[];
  all_paid_modules?: string[];
  features?: string[];
  quotas?: Record<string, number | null>;
  usage?: Record<string, number> | null;
  usage_error?: boolean;
  device_limit?: number | null;
  device_current?: number | null;
  rack_limit?: number | null;
  rack_current?: number | null;
  site_limit?: number | null;
  site_current?: number | null;
  odf_frame_limit?: number | null;
  odf_frame_current?: number | null;
  warnings?: string[];
  error_code?: string | null;
  error?: string | null;
}

export interface SystemInfo {
  version: string;
  edition: 'Basic' | 'Standard' | 'Professional' | 'Enterprise' | 'Trial' | string;
  build_date: string;
  project_name: string;
  system_name: string;
  managed_devices?: number | null;
  environment?: string;
  requires_activation?: boolean;
  usage_error?: boolean;
  license: SystemLicenseInfo;
}

export const SYSTEM_LICENSE_REVISION_KEY = 'nexora_license_revision';
export const LICENSE_CHANGED_EVENT = 'nexora:license-changed';

const SYSTEM_INFO_CACHE_TTL_MS = 300_000;
const SYSTEM_INFO_POLL_INTERVAL_MS = 15_000;
const FOCUS_REFRESH_THROTTLE_MS = 5_000;

interface SystemInfoSnapshot {
  info: SystemInfo | null;
  error: string | null;
  loading: boolean;
}

let cachedSystemInfo: SystemInfo | null = null;
let cachedSystemInfoError: string | null = null;
let cachedSystemInfoAt = 0;
let cachedSystemInfoToken = '';
let systemInfoRequestSeq = 0;
let inFlightSystemInfoPromise: Promise<SystemInfo | null> | null = null;
let inFlightSystemInfoToken = '';
let lastFocusCheckAt = 0;
let backgroundPollTimer: ReturnType<typeof setInterval> | null = null;
const systemInfoListeners = new Set<(snapshot: SystemInfoSnapshot) => void>();

const readAuthToken = (): string => (
  typeof localStorage !== 'undefined' ? (localStorage.getItem('netops_token') || '') : ''
);

const stopBackgroundPoll = () => {
  if (backgroundPollTimer !== null) {
    clearInterval(backgroundPollTimer);
    backgroundPollTimer = null;
  }
};

const ensureBackgroundPoll = () => {
  if (backgroundPollTimer !== null) return;
  if (typeof window === 'undefined' || typeof document === 'undefined') return;
  if (systemInfoListeners.size === 0 || !readAuthToken()) return;
  backgroundPollTimer = setInterval(() => {
    if (systemInfoListeners.size === 0 || !readAuthToken()) {
      stopBackgroundPoll();
      return;
    }
    if (document.visibilityState !== 'visible') return;
    if (inFlightSystemInfoPromise) return;
    void fetchSharedSystemInfo(true);
  }, SYSTEM_INFO_POLL_INTERVAL_MS);
};

const buildEntitlementSignature = (info: SystemInfo | null): string => {
  const lic = info?.license;
  if (!lic) return '';
  return JSON.stringify([
    lic.policy_version ?? '',
    lic.policy_revision ?? '',
    lic.effective_state ?? '',
    lic.valid,
    lic.tier ?? '',
    Array.isArray(lic.modules) ? [...lic.modules].sort() : null,
    Array.isArray(lic.pending_modules) ? [...lic.pending_modules].sort() : null,
    Array.isArray(lic.admin_paused_modules) ? [...lic.admin_paused_modules].sort() : null,
    Array.isArray(lic.readonly_modules) ? [...lic.readonly_modules].sort() : null,
  ]);
};

const notifySystemInfoListeners = (snapshot: SystemInfoSnapshot) => {
  systemInfoListeners.forEach((listener) => listener(snapshot));
};

const dispatchLicenseChanged = (license: SystemLicenseInfo | null) => {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(LICENSE_CHANGED_EVENT, { detail: license }));
  }
};

export function broadcastLicenseRevision(revision?: number | string | null): void {
  if (typeof localStorage === 'undefined') return;
  try {
    localStorage.setItem(SYSTEM_LICENSE_REVISION_KEY, `${revision ?? ''}:${Date.now()}`);
  } catch {
    // ignore storage quota/private mode errors
  }
}

export function resetSystemInfoCache(): void {
  stopBackgroundPoll();
  const hadData = cachedSystemInfo !== null;
  systemInfoRequestSeq += 1;
  cachedSystemInfo = null;
  cachedSystemInfoError = null;
  cachedSystemInfoAt = 0;
  cachedSystemInfoToken = '';
  inFlightSystemInfoPromise = null;
  inFlightSystemInfoToken = '';
  lastFocusCheckAt = 0;
  notifySystemInfoListeners({ info: null, error: null, loading: false });
  if (hadData) {
    dispatchLicenseChanged(null);
  }
}

export function setSharedLicenseData(license: SystemLicenseInfo, options: { broadcast?: boolean } = {}): void {
  const prevSig = buildEntitlementSignature(cachedSystemInfo);
  const nextInfo: SystemInfo = cachedSystemInfo
    ? { ...cachedSystemInfo, edition: license.edition || cachedSystemInfo.edition, usage_error: license.usage_error, requires_activation: license.requires_activation, license }
    : {
        version: license.current_version || '',
        edition: license.edition || 'Basic',
        build_date: '',
        project_name: 'Nexora',
        system_name: 'Nexora',
        usage_error: license.usage_error,
        requires_activation: license.requires_activation,
        license,
      };
  cachedSystemInfo = nextInfo;
  cachedSystemInfoError = null;
  cachedSystemInfoAt = Date.now();
  cachedSystemInfoToken = readAuthToken();
  notifySystemInfoListeners({ info: nextInfo, error: null, loading: false });
  if (buildEntitlementSignature(nextInfo) !== prevSig) {
    dispatchLicenseChanged(license);
  }
  if (options.broadcast) {
    broadcastLicenseRevision(license.policy_revision ?? Date.now());
  }
}

async function fetchSharedSystemInfo(force = false): Promise<SystemInfo | null> {
  const token = readAuthToken();
  if (token) {
    ensureBackgroundPoll();
  } else {
    stopBackgroundPoll();
  }
  if (cachedSystemInfoToken !== token) {
    // Token changed (login/logout/account switch): drop prior entitlement state immediately.
    systemInfoRequestSeq += 1;
    cachedSystemInfo = null;
    cachedSystemInfoError = null;
    cachedSystemInfoAt = 0;
    cachedSystemInfoToken = token;
    inFlightSystemInfoPromise = null;
    inFlightSystemInfoToken = '';
    dispatchLicenseChanged(null);
  }
  const cacheFresh =
    cachedSystemInfo !== null &&
    cachedSystemInfoToken === token &&
    Date.now() - cachedSystemInfoAt < SYSTEM_INFO_CACHE_TTL_MS;
  if (!force && cacheFresh) {
    return cachedSystemInfo;
  }
  if (!force && inFlightSystemInfoPromise && inFlightSystemInfoToken === token) {
    return inFlightSystemInfoPromise;
  }
  const requestSeq = ++systemInfoRequestSeq;
  const requestToken = token;
  cachedSystemInfoToken = token;
  inFlightSystemInfoToken = token;
  if (cachedSystemInfo === null) {
    cachedSystemInfoError = null;
    notifySystemInfoListeners({ info: null, error: null, loading: true });
  }
  const request = (async (): Promise<SystemInfo | null> => {
    try {
      const resp = await fetch('/api/system/info', {
        headers: requestToken ? { Authorization: `Bearer ${requestToken}` } : {},
      });
      if (requestSeq !== systemInfoRequestSeq || readAuthToken() !== requestToken) {
        return null;
      }
      if (!resp.ok) {
        const errMsg = `HTTP ${resp.status}`;
        cachedSystemInfoError = errMsg;
        if (cachedSystemInfo === null) {
          notifySystemInfoListeners({ info: null, error: errMsg, loading: false });
        } else {
          notifySystemInfoListeners({ info: cachedSystemInfo, error: errMsg, loading: false });
        }
        return cachedSystemInfo;
      }
      const data: SystemInfo = await resp.json();
      if (requestSeq !== systemInfoRequestSeq || readAuthToken() !== requestToken) {
        return null;
      }
      // An invalid bearer can receive anonymous branding with HTTP 200.
      // Do not keep an earlier grant when the response is no longer a policy.
      if (requestToken && (!Array.isArray(data?.license?.modules) || typeof data.license.valid !== 'boolean')) {
        const hadPolicy = Boolean(cachedSystemInfo);
        cachedSystemInfo = null;
        cachedSystemInfoAt = 0;
        if (hadPolicy) dispatchLicenseChanged(null);
        throw new Error('Incomplete system information');
      }
      if (
        cachedSystemInfo !== null &&
        cachedSystemInfoError === null &&
        JSON.stringify(cachedSystemInfo) === JSON.stringify(data)
      ) {
        cachedSystemInfoAt = Date.now();
        return cachedSystemInfo;
      }
      const prevSig = buildEntitlementSignature(cachedSystemInfo);
      cachedSystemInfo = data;
      cachedSystemInfoError = null;
      cachedSystemInfoAt = Date.now();
      notifySystemInfoListeners({ info: data, error: null, loading: false });
      if (prevSig && buildEntitlementSignature(data) !== prevSig) {
        dispatchLicenseChanged(data.license);
      }
      return data;
    } catch (err) {
      if (requestSeq !== systemInfoRequestSeq || readAuthToken() !== requestToken) {
        return null;
      }
      console.error('Failed to fetch system info:', err);
      const errMsg = err instanceof Error ? err.message : 'Failed to fetch system info';
      cachedSystemInfoError = errMsg;
      notifySystemInfoListeners({ info: cachedSystemInfo, error: errMsg, loading: false });
      return cachedSystemInfo;
    } finally {
      if (inFlightSystemInfoPromise === request) {
        inFlightSystemInfoPromise = null;
        inFlightSystemInfoToken = '';
      }
    }
  })();
  inFlightSystemInfoPromise = request;
  return request;
}

export async function refreshSystemInfoBroadcast(): Promise<SystemInfo | null> {
  const info = await fetchSharedSystemInfo(true);
  broadcastLicenseRevision(info?.license?.policy_revision ?? Date.now());
  return info;
}

export function resolveEffectiveState(license?: SystemLicenseInfo | null): string {
  if (!license) return '';
  if (license.effective_state) return license.effective_state;
  if (license.tier === 'expired_readonly') return 'expired_readonly';
  if (license.tier === 'recovery') return 'minimal_recovery';
  if (license.trial_active) return 'trial';
  if (license.degraded_to_free) return 'degraded_free';
  return license.valid ? 'active' : 'minimal_recovery';
}

export function useSystem() {
  const currentToken = readAuthToken();
  const hasValidCache = cachedSystemInfo !== null && cachedSystemInfoToken === currentToken;
  const [receivedInfo, setSystemInfo] = useState<SystemInfo | null>(() => (hasValidCache ? cachedSystemInfo : null));
  const [receivedError, setError] = useState<string | null>(() => (hasValidCache ? cachedSystemInfoError : null));
  const [requestLoading, setLoading] = useState<boolean>(() => !hasValidCache);

  // Effects run after render. Never expose the previous token's policy in that gap.
  const sameSession = cachedSystemInfoToken === currentToken;
  const systemInfo = sameSession && receivedInfo === cachedSystemInfo ? receivedInfo : null;
  const error = sameSession && receivedError === cachedSystemInfoError ? receivedError : null;
  const loading = !sameSession || requestLoading;

  const fetchSystemInfo = useCallback(async (force = false) => {
    const info = await fetchSharedSystemInfo(force);
    if (info === null && inFlightSystemInfoPromise !== null) {
      return info;
    }
    setSystemInfo(cachedSystemInfoToken === readAuthToken() ? (info ?? cachedSystemInfo) : null);
    setError(cachedSystemInfoToken === readAuthToken() ? cachedSystemInfoError : null);
    setLoading(false);
    return info;
  }, []);

  useEffect(() => {
    let active = true;
    const listener = (snapshot: SystemInfoSnapshot) => {
      if (active) {
        setSystemInfo(snapshot.info);
        setError(snapshot.error);
        setLoading(snapshot.loading);
      }
    };
    systemInfoListeners.add(listener);
    const tokenNow = readAuthToken();
    if (
      cachedSystemInfo === null ||
      cachedSystemInfoToken !== tokenNow ||
      Date.now() - cachedSystemInfoAt >= SYSTEM_INFO_CACHE_TTL_MS
    ) {
      void fetchSharedSystemInfo(false).then((info) => {
        if (!active) return;
        if (info === null && inFlightSystemInfoPromise !== null) return;
        setSystemInfo(cachedSystemInfoToken === readAuthToken() ? (info ?? cachedSystemInfo) : null);
        setError(cachedSystemInfoToken === readAuthToken() ? cachedSystemInfoError : null);
        setLoading(false);
      });
    } else {
      setSystemInfo(cachedSystemInfo);
      setError(cachedSystemInfoError);
      setLoading(false);
    }

    if (tokenNow) {
      ensureBackgroundPoll();
    }

    const onStorage = (event: StorageEvent) => {
      if (event.key === 'netops_token' || event.key === null) {
        resetSystemInfoCache();
        if (readAuthToken()) {
          ensureBackgroundPoll();
          void fetchSharedSystemInfo(true);
        }
        return;
      }
      if (event.key === SYSTEM_LICENSE_REVISION_KEY) {
        void fetchSharedSystemInfo(true);
      }
    };
    const onFocus = () => {
      const now = Date.now();
      const tokenChanged = cachedSystemInfoToken !== readAuthToken();
      if (!tokenChanged && now - lastFocusCheckAt < FOCUS_REFRESH_THROTTLE_MS) return;
      lastFocusCheckAt = now;
      if (tokenChanged) {
        if (readAuthToken()) ensureBackgroundPoll();
        else stopBackgroundPoll();
        void fetchSharedSystemInfo(true);
      } else if (!inFlightSystemInfoPromise && now - cachedSystemInfoAt >= FOCUS_REFRESH_THROTTLE_MS) {
        void fetchSharedSystemInfo(true);
      }
    };
    const onVisibilityChange = () => {
      if (typeof document !== 'undefined' && document.visibilityState === 'visible' && readAuthToken()) {
        ensureBackgroundPoll();
        onFocus();
      }
    };
    if (typeof window !== 'undefined') {
      window.addEventListener('storage', onStorage);
      window.addEventListener('focus', onFocus);
    }
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', onVisibilityChange);
    }
    return () => {
      active = false;
      systemInfoListeners.delete(listener);
      if (systemInfoListeners.size === 0) {
        stopBackgroundPoll();
      }
      if (typeof window !== 'undefined') {
        window.removeEventListener('storage', onStorage);
        window.removeEventListener('focus', onFocus);
      }
      if (typeof document !== 'undefined') {
        document.removeEventListener('visibilitychange', onVisibilityChange);
      }
    };
  }, []);

  const effectiveState = resolveEffectiveState(systemInfo?.license);
  const isMinimalRecovery = Boolean(
    systemInfo?.license &&
      (effectiveState === 'minimal_recovery' || systemInfo.license.requires_activation),
  );
  const isExpiredReadonly = Boolean(
    systemInfo?.license &&
      (effectiveState === 'expired_readonly' || systemInfo.license.tier === 'expired_readonly'),
  );

  const hasModule = useCallback(
    (moduleKey: string): boolean => {
      if (!moduleKey) return true;
      const license = systemInfo?.license;
      if (!license) return false; // Fail closed until entitlement resolves
      const state = resolveEffectiveState(license);
      if (state === 'minimal_recovery' || state === 'expired_readonly') return false;
      if (!license.valid && !license.degraded_to_free) return false;
      const mods = license.modules;
      if (!Array.isArray(mods)) return false;
      const norm = moduleKey.trim().toLowerCase();
      return mods.some((entry) => {
        const key = String(entry || '').trim().toLowerCase();
        return key === '*' || key === 'all' || key === norm;
      });
    },
    [systemInfo],
  );

  const isReadOnlyModule = useCallback(
    (moduleKey: string): boolean => {
      if (!moduleKey || !isExpiredReadonly) return false;
      const readonlyMods = systemInfo?.license?.readonly_modules;
      if (!Array.isArray(readonlyMods)) return false;
      const norm = moduleKey.trim().toLowerCase();
      return readonlyMods.some((entry) => String(entry || '').trim().toLowerCase() === norm);
    },
    [isExpiredReadonly, systemInfo],
  );

  const isFeatureEnabled = useCallback(
    (feature: string) => {
      if (!systemInfo?.license) return false;
      const state = resolveEffectiveState(systemInfo.license);
      if (state === 'minimal_recovery') return false;
      if (state === 'expired_readonly') {
        if (feature === 'assets') return isReadOnlyModule('cmdb');
        if (feature === 'user_management' || feature === 'audit_logs') return true;
        return false;
      }
      const licenseMods = systemInfo.license.modules;
      if (Array.isArray(licenseMods)) {
        switch (feature) {
          case 'assets':
            return hasModule('cmdb');
          case 'compliance':
            return hasModule('automation');
          case 'monitoring_advanced':
            return hasModule('enterprise') || hasModule('topology');
          case 'user_management':
          case 'audit_logs':
            return true;
          default:
            return hasModule(feature);
        }
      }
      return false;
    },
    [systemInfo, hasModule, isReadOnlyModule],
  );

  return {
    systemInfo,
    loading,
    error,
    fetchSystemInfo,
    hasModule,
    isReadOnlyModule,
    isMinimalRecovery,
    isExpiredReadonly,
    effectiveState,
    isFeatureEnabled,
    edition: systemInfo?.edition || 'Basic',
  };
}
