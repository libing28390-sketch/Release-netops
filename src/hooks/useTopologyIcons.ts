import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { authHeaders } from '../api/http';
import { getTopologyIconCatalog, type TopologyIcon, type TopologyIconCatalog } from '../api/topologyIcons';
import { getBuiltInTopologyIconUrl, getTopologyDeviceIconType } from '../domain/topologyDeviceIcons';
import { LICENSE_CHANGED_EVENT } from './useSystem';

type IconDevice = Parameters<typeof getTopologyDeviceIconType>[0] & { id: string };

const ICONS_ENDPOINT = '/api/topology/icons';

let cachedSessionToken: string | null = null;
let cachedCatalog: TopologyIconCatalog | null = null;
let inFlightCatalogRequest: Promise<TopologyIconCatalog> | null = null;
const cachedIconDataUrls = new Map<string, Promise<string>>();

const readAuthToken = (): string | null => {
  if (typeof window === 'undefined' || typeof window.localStorage === 'undefined') return null;
  return window.localStorage.getItem('netops_token');
};

export function clearTopologyIconsCache(): void {
  cachedSessionToken = null;
  cachedCatalog = null;
  inFlightCatalogRequest = null;
  cachedIconDataUrls.clear();
}

function syncIconCacheSession(token: string | null): void {
  if (cachedSessionToken !== token) {
    clearTopologyIconsCache();
    cachedSessionToken = token;
  }
}

function fetchSharedIconCatalog(token: string, force = false): Promise<TopologyIconCatalog> {
  syncIconCacheSession(token);
  if (!force && cachedCatalog && cachedSessionToken === token) {
    return Promise.resolve(cachedCatalog);
  }
  if (!force && inFlightCatalogRequest && cachedSessionToken === token) {
    return inFlightCatalogRequest;
  }
  const request = getTopologyIconCatalog()
    .then((next) => {
      if (cachedSessionToken === token) {
        cachedCatalog = next;
      }
      return next;
    })
    .finally(() => {
      if (inFlightCatalogRequest === request) {
        inFlightCatalogRequest = null;
      }
    });
  inFlightCatalogRequest = request;
  return request;
}

const blobToDataUrl = async (blob: Blob): Promise<string> => {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let binary = '';
  const chunkSize = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + chunkSize));
  }
  return `data:${blob.type || 'application/octet-stream'};base64,${btoa(binary)}`;
};

const resolveSameOriginIconUrl = (contentUrl: string): URL => {
  const url = new URL(contentUrl, window.location.origin);
  if (url.origin !== window.location.origin || !url.pathname.startsWith(`${ICONS_ENDPOINT}/`)) {
    throw new Error('Icon URLs must use the same-origin topology icon endpoint.');
  }
  return url;
};

function fetchSessionIconDataUrl(icon: TopologyIcon, token: string): Promise<string> {
  syncIconCacheSession(token);
  const cached = cachedIconDataUrls.get(icon.id);
  if (cached) return cached;
  const request = (async () => {
    const url = resolveSameOriginIconUrl(icon.content_url);
    const response = await fetch(url, { headers: authHeaders(), credentials: 'same-origin' });
    if (!response.ok) {
      if (response.status === 401) window.dispatchEvent(new Event('netops:auth-expired'));
      throw new Error(`Icon request failed with status ${response.status}.`);
    }
    const blob = await response.blob();
    if (blob.size === 0) throw new Error('The icon file is empty.');
    if (blob.type !== 'image/png' && blob.type !== 'image/svg+xml') {
      throw new Error('The icon response is not PNG or SVG.');
    }
    return blobToDataUrl(blob);
  })();
  cachedIconDataUrls.set(icon.id, request);
  void request.catch(() => {
    if (cachedIconDataUrls.get(icon.id) === request) {
      cachedIconDataUrls.delete(icon.id);
    }
  });
  return request;
}

function iconChoices(device: IconDevice, catalog: TopologyIconCatalog | null) {
  const type = getTopologyDeviceIconType(device);
  const override = catalog?.device_overrides[device.id];
  return {
    type,
    overrideId: override?.device_type === type ? override.icon_id : undefined,
    defaultId: catalog?.type_defaults[type],
  };
}

export function useTopologyIcons(devices: IconDevice[], enabled = true) {
  const authToken = readAuthToken();
  const [catalog, setCatalog] = useState<TopologyIconCatalog | null>(() => (
    enabled && authToken && cachedSessionToken === authToken ? cachedCatalog : null
  ));
  const [images, setImages] = useState<Record<string, string>>({});
  const mountedRef = useRef(true);
  const tokenRef = useRef<string | null>(authToken);
  tokenRef.current = authToken;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (typeof window === 'undefined') return;
    const handleSessionInvalidated = () => {
      clearTopologyIconsCache();
      if (mountedRef.current) {
        setCatalog(null);
        setImages({});
      }
    };
    window.addEventListener('netops:auth-expired', handleSessionInvalidated);
    window.addEventListener(LICENSE_CHANGED_EVENT, handleSessionInvalidated);
    return () => {
      window.removeEventListener('netops:auth-expired', handleSessionInvalidated);
      window.removeEventListener(LICENSE_CHANGED_EVENT, handleSessionInvalidated);
    };
  }, []);

  const reload = useCallback(async () => {
    const token = readAuthToken();
    if (!token) {
      clearTopologyIconsCache();
      if (mountedRef.current) {
        setCatalog(null);
        setImages({});
      }
      return;
    }
    const next = await fetchSharedIconCatalog(token, true);
    if (mountedRef.current && tokenRef.current === token) {
      setCatalog(next);
    }
  }, []);

  useEffect(() => {
    if (!authToken) {
      clearTopologyIconsCache();
      setCatalog(null);
      setImages({});
      return;
    }
    syncIconCacheSession(authToken);
    if (!enabled) {
      setCatalog(null);
      setImages({});
      return;
    }
    let active = true;
    setImages({});
    void fetchSharedIconCatalog(authToken, false)
      .then((next) => {
        if (active && mountedRef.current && tokenRef.current === authToken) {
          setCatalog(next);
        }
      })
      .catch(() => {
        // The built-in icons remain usable on an older or unavailable server.
      });
    return () => {
      active = false;
    };
  }, [authToken, enabled]);

  const usedIcons = useMemo(() => {
    if (!enabled || !catalog || !authToken) return [];
    const ids = new Set(devices.flatMap((device) => {
      const { overrideId, defaultId } = iconChoices(device, catalog);
      return [overrideId, defaultId];
    }));
    return catalog.icons.filter((icon) => ids.has(icon.id));
  }, [authToken, catalog, devices, enabled]);

  useEffect(() => {
    if (!enabled || !authToken || !usedIcons.length) {
      if (!enabled || !authToken) setImages({});
      return;
    }
    let active = true;
    void Promise.all(usedIcons.map(async (icon): Promise<[string, string] | null> => {
      try {
        return [icon.id, await fetchSessionIconDataUrl(icon, authToken)];
      } catch {
        return null;
      }
    })).then((items) => {
      if (active && mountedRef.current && tokenRef.current === authToken) {
        setImages(Object.fromEntries(items.filter((item) => item !== null)));
      }
    });
    return () => {
      active = false;
    };
  }, [authToken, enabled, usedIcons]);

  const customIconUrl = useCallback((device: IconDevice) => {
    const { overrideId, defaultId } = iconChoices(device, catalog);
    return (overrideId ? images[overrideId] : undefined) || (defaultId ? images[defaultId] : undefined);
  }, [catalog, images]);

  const iconUrl = useCallback((device: IconDevice) => (
    customIconUrl(device) || getBuiltInTopologyIconUrl(getTopologyDeviceIconType(device))
  ), [customIconUrl]);

  return { catalog, reload, customIconUrl, iconUrl };
}
