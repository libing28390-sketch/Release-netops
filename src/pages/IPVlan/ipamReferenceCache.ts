export interface CachedJsonResult<T = unknown> {
  ok: boolean;
  status: number;
  data: T | null;
}

export interface CachedFetchOptions {
  headers?: HeadersInit;
  signal?: AbortSignal;
  ttlMs?: number;
  forceRefresh?: boolean;
}

interface CacheEntry {
  expiresAt: number;
  data: unknown;
  status: number;
}

const DEFAULT_TTL_MS = 30_000;
const MAX_ENTRIES = 64;

let trackedFetch: typeof fetch | null = null;
let cacheGeneration = 0;
const responseCache = new Map<string, CacheEntry>();
const inFlightRequests = new Map<string, Promise<CachedJsonResult<unknown>>>();

function syncFetchIdentity(): void {
  const currentFetch = globalThis.fetch;
  if (trackedFetch !== currentFetch) {
    trackedFetch = currentFetch;
    cacheGeneration += 1;
    responseCache.clear();
    inFlightRequests.clear();
  }
}

function getAuthKey(headers?: HeadersInit): string {
  if (!headers) return '';
  if (headers instanceof Headers) {
    return headers.get('authorization') || headers.get('Authorization') || '';
  }
  if (Array.isArray(headers)) {
    for (const [k, v] of headers) {
      if (k.toLowerCase() === 'authorization') return String(v || '');
    }
    return '';
  }
  for (const [k, v] of Object.entries(headers)) {
    if (k.toLowerCase() === 'authorization') return String(v || '');
  }
  return '';
}

function makeCacheKey(url: string, headers?: HeadersInit): string {
  return `${getAuthKey(headers)}\u001f${url}`;
}

function cloneJson<T>(value: T): T {
  if (value === null || typeof value !== 'object') return value;
  if (typeof globalThis.structuredClone === 'function') {
    return globalThis.structuredClone(value);
  }
  return JSON.parse(JSON.stringify(value)) as T;
}

function awaitWithSignal<T>(promise: Promise<T>, signal?: AbortSignal): Promise<T> {
  if (!signal) return promise;
  if (signal.aborted) {
    return Promise.reject(new DOMException('The operation was aborted.', 'AbortError'));
  }
  return new Promise<T>((resolve, reject) => {
    const onAbort = () => reject(new DOMException('The operation was aborted.', 'AbortError'));
    signal.addEventListener('abort', onAbort, { once: true });
    promise.then(
      (value) => {
        signal.removeEventListener('abort', onAbort);
        resolve(value);
      },
      (err) => {
        signal.removeEventListener('abort', onAbort);
        reject(err);
      },
    );
  });
}

function pruneCache(now: number): void {
  for (const [k, entry] of responseCache.entries()) {
    if (now >= entry.expiresAt) responseCache.delete(k);
  }
  while (responseCache.size > MAX_ENTRIES) {
    const oldest = responseCache.keys().next().value;
    if (oldest === undefined) break;
    responseCache.delete(oldest);
  }
}

export function invalidateIpamReferenceCache(urlPrefix?: string): void {
  cacheGeneration += 1;
  if (!urlPrefix) {
    responseCache.clear();
    inFlightRequests.clear();
    return;
  }
  const suffix = `\u001f${urlPrefix}`;
  for (const key of Array.from(responseCache.keys())) {
    const url = key.slice(key.indexOf('\u001f') + 1);
    if (key.includes(suffix) || url.startsWith(urlPrefix)) responseCache.delete(key);
  }
  for (const key of Array.from(inFlightRequests.keys())) {
    const url = key.slice(key.indexOf('\u001f') + 1);
    if (key.includes(suffix) || url.startsWith(urlPrefix)) inFlightRequests.delete(key);
  }
}

/** Shared short-TTL JSON cache with in-flight deduplication and auth isolation. */
export async function cachedIpamFetchJson<T = unknown>(
  url: string,
  options: CachedFetchOptions = {},
): Promise<CachedJsonResult<T>> {
  syncFetchIdentity();
  const ttlMs = options.ttlMs ?? DEFAULT_TTL_MS;
  const key = makeCacheKey(url, options.headers);
  const now = Date.now();

  if (!options.forceRefresh && ttlMs > 0) {
    const cached = responseCache.get(key);
    if (cached && now < cached.expiresAt) {
      if (options.signal?.aborted) {
        throw new DOMException('The operation was aborted.', 'AbortError');
      }
      return { ok: true, status: cached.status, data: cloneJson(cached.data as T) };
    }
    if (cached) responseCache.delete(key);
    const pending = inFlightRequests.get(key);
    if (pending) {
      const result = await awaitWithSignal(pending, options.signal);
      return { ...result, data: cloneJson(result.data as T | null) };
    }
  }

  const capturedGeneration = cacheGeneration;
  const request = (async (): Promise<CachedJsonResult<unknown>> => {
    const response = await globalThis.fetch(url, { headers: options.headers });
    const data = await response.json().catch(() => null);
    const result: CachedJsonResult<unknown> = { ok: response.ok, status: response.status, data };
    if (response.ok && ttlMs > 0 && cacheGeneration === capturedGeneration) {
      responseCache.set(key, {
        expiresAt: Date.now() + ttlMs,
        data: cloneJson(data),
        status: response.status,
      });
      pruneCache(Date.now());
    }
    return result;
  })();

  if (!options.forceRefresh && ttlMs > 0) {
    inFlightRequests.set(key, request);
    void request.finally(() => {
      if (inFlightRequests.get(key) === request) {
        inFlightRequests.delete(key);
      }
    }).catch(() => {});
  } else {
    void request.catch(() => {});
  }
  const result = await awaitWithSignal(request, options.signal);
  return { ...result, data: cloneJson(result.data as T | null) };
}
