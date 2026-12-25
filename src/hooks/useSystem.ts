import { useState, useEffect, useCallback } from 'react';

export interface SystemLicenseInfo {
  valid: boolean;
  tier?: 'commercial' | 'trial' | 'free';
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
  modules?: string[];
  base_modules?: string[];
  paid_modules?: string[];
  all_paid_modules?: string[];
  features?: string[];
  quotas?: Record<string, number | null>;
  usage?: Record<string, number>;
  device_limit?: number | null;
  device_current?: number;
  rack_limit?: number | null;
  rack_current?: number;
  site_limit?: number | null;
  site_current?: number;
  odf_frame_limit?: number | null;
  odf_frame_current?: number;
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
  environment?: string;
  license: SystemLicenseInfo;
}

const SYSTEM_INFO_CACHE_TTL_MS = 300_000;

let cachedSystemInfo: SystemInfo | null = null;
let cachedSystemInfoAt = 0;
let cachedSystemInfoToken = '';
let inFlightSystemInfoPromise: Promise<SystemInfo | null> | null = null;
const systemInfoListeners = new Set<(info: SystemInfo | null) => void>();

const notifySystemInfoListeners = (info: SystemInfo | null) => {
  systemInfoListeners.forEach((listener) => listener(info));
};

export function resetSystemInfoCache(): void {
  cachedSystemInfo = null;
  cachedSystemInfoAt = 0;
  cachedSystemInfoToken = '';
  inFlightSystemInfoPromise = null;
  notifySystemInfoListeners(null);
}

async function fetchSharedSystemInfo(force = false): Promise<SystemInfo | null> {
  const token = typeof localStorage !== 'undefined' ? (localStorage.getItem('netops_token') || '') : '';
  const cacheFresh =
    cachedSystemInfo !== null &&
    cachedSystemInfoToken === token &&
    Date.now() - cachedSystemInfoAt < SYSTEM_INFO_CACHE_TTL_MS;
  if (!force && cacheFresh) {
    return cachedSystemInfo;
  }
  if (!force && inFlightSystemInfoPromise && cachedSystemInfoToken === token) {
    return inFlightSystemInfoPromise;
  }
  cachedSystemInfoToken = token;
  const request = (async (): Promise<SystemInfo | null> => {
    try {
      const resp = await fetch('/api/system/info', {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!resp.ok) return cachedSystemInfo;
      const data: SystemInfo = await resp.json();
      cachedSystemInfo = data;
      cachedSystemInfoAt = Date.now();
      notifySystemInfoListeners(data);
      return data;
    } catch (err) {
      console.error('Failed to fetch system info:', err);
      return cachedSystemInfo;
    } finally {
      if (inFlightSystemInfoPromise === request) {
        inFlightSystemInfoPromise = null;
      }
    }
  })();
  inFlightSystemInfoPromise = request;
  return request;
}

export function useSystem() {
  const [systemInfo, setSystemInfo] = useState<SystemInfo | null>(() => cachedSystemInfo);
  const [loading, setLoading] = useState<boolean>(() => cachedSystemInfo === null);
  const fetchSystemInfo = useCallback(async (force = false) => {
    const info = await fetchSharedSystemInfo(force);
    setSystemInfo(info);
    setLoading(false);
    return info;
  }, []);

  useEffect(() => {
    let active = true;
    const listener = (next: SystemInfo | null) => {
      if (active) {
        setSystemInfo(next);
        setLoading(false);
      }
    };
    systemInfoListeners.add(listener);
    if (cachedSystemInfo === null || Date.now() - cachedSystemInfoAt >= SYSTEM_INFO_CACHE_TTL_MS) {
      void fetchSharedSystemInfo(false).then((info) => {
        if (!active) return;
        setSystemInfo(info);
        setLoading(false);
      });
    } else {
      setSystemInfo(cachedSystemInfo);
      setLoading(false);
    }
    return () => {
      active = false;
      systemInfoListeners.delete(listener);
    };
  }, []);

  const hasModule = useCallback(
    (moduleKey: string): boolean => {
      if (!moduleKey) return true;
      if (!systemInfo?.license) return true; // Avoid premature lock flash before system info resolves
      const mods = systemInfo.license.modules;
      if (!Array.isArray(mods)) return true;
      const norm = moduleKey.trim().toLowerCase();
      return mods.includes('*') || mods.includes('all') || mods.includes(norm);
    },
    [systemInfo],
  );

  const isFeatureEnabled = useCallback(
    (feature: string) => {
      if (!systemInfo) return true;
      const licenseMods = systemInfo.license?.modules;
      if (Array.isArray(licenseMods) && licenseMods.length > 0) {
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
      const edition = systemInfo.edition;
      switch (feature) {
        case 'compliance':
        case 'monitoring_advanced':
          return edition === 'Professional' || edition === 'Enterprise' || edition === 'Trial';
        case 'user_management':
        case 'audit_logs':
          return true;
        default:
          return true;
      }
    },
    [systemInfo, hasModule],
  );

  return {
    systemInfo,
    loading,
    fetchSystemInfo,
    hasModule,
    isFeatureEnabled,
    edition: systemInfo?.edition || 'Basic',
  };
}
