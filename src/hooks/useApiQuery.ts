import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError, apiRequest } from '../api/http';

export type ApiQueryKey = string | readonly unknown[] | null | false;

interface CacheEntry<T = unknown> { data: T; updatedAt: number;}

interface InFlightEntry<T = unknown> { promise: Promise<T>; controller: AbortController; subscribers: number;}

const MAX_CACHE_ENTRIES = 500;
const queryCache = new Map<string, CacheEntry>();
const inFlightRequests = new Map<string, InFlightEntry>();
const cacheListeners = new Map<string, Set<() => void>>();

function stableStringify(value: unknown): string {
  if (value === null || typeof value !== 'object') return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(stableStringify).join(',')}]`;
  const entries = Object.entries(value as Record<string, unknown>) .filter(([, v]) => v !== undefined) .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
  return `{${entries.map(([k, v]) => `${JSON.stringify(k)}:${stableStringify(v)}`).join(',')}}`;
}

export function serializeQueryKey(key: ApiQueryKey): string | null {
  if (key === null || key === false) return null;
  if (typeof key === 'string') return key;
  return stableStringify(key);
}

function setCacheEntry<T>(serializedKey: string, data: T): number {
  const updatedAt = Date.now();
  if (queryCache.size >= MAX_CACHE_ENTRIES && !queryCache.has(serializedKey)) {
    const oldestKey = queryCache.keys().next().value;
    if (oldestKey !== undefined) queryCache.delete(oldestKey);
  }
  queryCache.set(serializedKey, { data, updatedAt });
  return updatedAt;
}

function notifyKeyListeners(serializedKey: string) {
  const listeners = cacheListeners.get(serializedKey);
  if (!listeners) return;
  listeners.forEach((listener) => listener());
}

/**
 * Invalidate cached entries matching a key prefix (or all entries if omitted)
 * and trigger active subscribers to refetch.
 */
export function invalidateApiQuery(prefix?: string | readonly unknown[]): void {
  if (prefix === undefined) {
    queryCache.clear();
    cacheListeners.forEach((listeners) => listeners.forEach((fn) => fn()));
    return;
  }
  const normalizedPrefix = typeof prefix === 'string' ? prefix : stableStringify(prefix).slice(0, -1); // strip trailing ']' for array prefix match
  const matchedKeys = new Set<string>();
  for (const key of queryCache.keys()) {
    if (key === normalizedPrefix || key.startsWith(normalizedPrefix)) {
      queryCache.delete(key);
      matchedKeys.add(key);
    }
  }
  for (const key of cacheListeners.keys()) {
    if (key === normalizedPrefix || key.startsWith(normalizedPrefix)) {
      matchedKeys.add(key);
    }
  }
  matchedKeys.forEach(notifyKeyListeners);
}

export function setApiQueryData<T>(key: Exclude<ApiQueryKey, null | false>, data: T): void {
  const serialized = serializeQueryKey(key);
  if (!serialized) return;
  setCacheEntry(serialized, data);
  notifyKeyListeners(serialized);
}

export function clearApiQueryCache(): void {
  queryCache.clear();
  inFlightRequests.forEach((entry) => entry.controller.abort());
  inFlightRequests.clear();
}

export interface ApiQueryFetcherContext { signal: AbortSignal;}

export type ApiQueryFetcher<T> = (ctx: ApiQueryFetcherContext) => Promise<T>;

export interface UseApiQueryOptions<T> {
  /** Disable automatic fetching when false. Defaults to true. */
  enabled?: boolean;
  /** Duration in ms before cached data is considered stale. Defaults to 0. */
  staleTimeMs?: number;
  /** Visibility-aware polling interval in ms. Pauses automatically when `document.hidden === true`. */
  pollIntervalMs?: number;
  /** Keep showing previous key's data while loading the next key. */
  keepPreviousData?: boolean;
  /** Optional RequestInit passed to default `apiRequest` when key is a URL string. */
  requestInit?: RequestInit;
  /** Optional initial fallback data (never masks errors). */
  initialData?: T;
  onSuccess?: (data: T) => void;
  onError?: (error: ApiError | Error) => void;
}

export interface UseApiQueryResult<T> {
  data: T | undefined;
  error: ApiError | Error | null;
  isError: boolean;
  isLoading: boolean;
  isFetching: boolean;
  updatedAt: number | null;
  refetch: () => Promise<T | undefined>;
  mutate: (updater: T | ((prev: T | undefined) => T)) => void;
}

function isAbortError(err: unknown): boolean {
  return Boolean( err && typeof err === 'object' && ((err as { name?: string }).name === 'AbortError' || (err as { code?: number }).code === 20), );
}

/**
 * Shared API query hook built on `apiRequest`.
 * - Automatic AbortController cleanup on unmount / key change
 * - In-memory TTL + stale-while-revalidate cache + in-flight request deduplication
 * - Visibility-aware polling (pauses when tab is hidden)
 * - Fail-closed error handling (never fabricates healthy/empty states)
 */
export function useApiQuery<T>(
  key: ApiQueryKey,
  options?: UseApiQueryOptions<T>,
): UseApiQueryResult<T>;
export function useApiQuery<T>(
  key: ApiQueryKey,
  fetcher: ApiQueryFetcher<T>,
  options?: UseApiQueryOptions<T>,
): UseApiQueryResult<T>;
export function useApiQuery<T>(
  key: ApiQueryKey,
  fetcherOrOptions?: ApiQueryFetcher<T> | UseApiQueryOptions<T>,
  maybeOptions?: UseApiQueryOptions<T>,
): UseApiQueryResult<T> {
  const fetcher = typeof fetcherOrOptions === 'function' ? fetcherOrOptions : undefined;
  const options: UseApiQueryOptions<T> = typeof fetcherOrOptions === 'function' ? (maybeOptions ?? {}) : (fetcherOrOptions ?? {});
  const { enabled = true, staleTimeMs = 0, pollIntervalMs = 0, keepPreviousData = false, requestInit, initialData, onSuccess, onError, } = options;
  const serializedKey = serializeQueryKey(key);
  const canFetch = Boolean(enabled && serializedKey);
  const cachedNow = serializedKey ? (queryCache.get(serializedKey) as CacheEntry<T> | undefined) : undefined;
  const [data, setData] = useState<T | undefined>(() => cachedNow?.data ?? initialData);
  const [error, setError] = useState<ApiError | Error | null>(null);
  const [isFetching, setIsFetching] = useState<boolean>(false);
  const [updatedAt, setUpdatedAt] = useState<number | null>(() => cachedNow?.updatedAt ?? null);
  const keyRef = useRef(key);
  keyRef.current = key;
  const initialDataRef = useRef(initialData);
  initialDataRef.current = initialData;
  const fetcherRef = useRef(fetcher);
  fetcherRef.current = fetcher;
  const requestInitRef = useRef(requestInit);
  requestInitRef.current = requestInit;
  const onSuccessRef = useRef(onSuccess);
  onSuccessRef.current = onSuccess;
  const onErrorRef = useRef(onError);
  onErrorRef.current = onError;
  const mountedRef = useRef(true);
  const activeKeyRef = useRef<string | null>(serializedKey);
  activeKeyRef.current = serializedKey;
  useEffect(() => { mountedRef.current = true; return () => { mountedRef.current = false; }; }, []);
  const executeFetch = useCallback(async (force = false): Promise<T | undefined> => {
    if (!serializedKey || !enabled) return undefined;
    const cached = queryCache.get(serializedKey) as CacheEntry<T> | undefined;
    if (!force && cached && staleTimeMs > 0 && Date.now() - cached.updatedAt < staleTimeMs) {
      if (mountedRef.current && activeKeyRef.current === serializedKey) {
        setData(cached.data);
        setUpdatedAt(cached.updatedAt);
        setError(null);
      }
      return cached.data;
    }
    if (mountedRef.current && activeKeyRef.current === serializedKey) {
      setIsFetching(true);
    }
    let entry = inFlightRequests.get(serializedKey) as InFlightEntry<T> | undefined;
    if (!entry || force) {
      if (force && entry) {
        inFlightRequests.delete(serializedKey);
      }
      const controller = new AbortController();
      const runFetcher = (): Promise<T> => {
        if (fetcherRef.current) {
          return fetcherRef.current({ signal: controller.signal });
        }
        if (typeof keyRef.current === 'string') {
          return apiRequest<T>(keyRef.current, { ...requestInitRef.current, signal: controller.signal });
        }
        return Promise.reject(new Error('useApiQuery requires a fetcher function when key is not a URL string'));
      };
      const promise = runFetcher().finally(() => { if (inFlightRequests.get(serializedKey)?.promise === promise) { inFlightRequests.delete(serializedKey); } });
      entry = { promise, controller, subscribers: 0 };
      inFlightRequests.set(serializedKey, entry);
    }
    entry.subscribers += 1;
    const currentEntry = entry;
    try {
      const result = await currentEntry.promise;
      const ts = setCacheEntry(serializedKey, result);
      if (mountedRef.current && activeKeyRef.current === serializedKey) {
        setData(result);
        setUpdatedAt(ts);
        setError(null);
        setIsFetching(false);
      }
      onSuccessRef.current?.(result);
      return result;
    } catch (err) {
      if (isAbortError(err)) {
        if (mountedRef.current && activeKeyRef.current === serializedKey) {
          setIsFetching(false);
        }
        return undefined;
      }
      const normalized = err instanceof Error ? err : new Error(String(err));
      if (mountedRef.current && activeKeyRef.current === serializedKey) {
        setError(normalized);
        setIsFetching(false);
      }
      onErrorRef.current?.(normalized);
      return undefined;
    } finally {
      currentEntry.subscribers = Math.max(0, currentEntry.subscribers - 1);
    }
  }, [enabled, serializedKey, staleTimeMs]);
  useEffect(() => {
    if (!canFetch || !serializedKey) {
      setIsFetching(false);
      return;
    }
    const cached = queryCache.get(serializedKey) as CacheEntry<T> | undefined;
    if (cached) {
      setData(cached.data);
      setUpdatedAt(cached.updatedAt);
      setError(null);
    } else if (!keepPreviousData) {
      setData(initialDataRef.current);
      setUpdatedAt(null);
      setError(null);
    }
    void executeFetch(false);
    const onInvalidated = () => {
      const latest = queryCache.get(serializedKey) as CacheEntry<T> | undefined;
      if (latest) {
        if (mountedRef.current && activeKeyRef.current === serializedKey) {
          setData(latest.data);
          setUpdatedAt(latest.updatedAt);
        }
      } else {
        void executeFetch(true);
      }
    };
    let listeners = cacheListeners.get(serializedKey);
    if (!listeners) {
      listeners = new Set();
      cacheListeners.set(serializedKey, listeners);
    }
    listeners.add(onInvalidated);
    return () => {
      listeners?.delete(onInvalidated);
      if (listeners && listeners.size === 0) {
        cacheListeners.delete(serializedKey);
      }
      const pending = inFlightRequests.get(serializedKey);
      if (pending && pending.subscribers <= 1) {
        pending.controller.abort();
        inFlightRequests.delete(serializedKey);
      }
    };
  }, [canFetch, executeFetch, keepPreviousData, serializedKey]);
  // Visibility-aware polling: pauses when tab is hidden, catches up when visible again.
  useEffect(() => {
    if (!canFetch || !pollIntervalMs || pollIntervalMs <= 0 || typeof document === 'undefined') {
      return;
    }
    let timer: ReturnType<typeof setInterval> | null = null;
    const startPolling = () => {
      if (timer !== null || document.hidden) return;
      timer = setInterval(() => { if (!document.hidden) { void executeFetch(true); } }, pollIntervalMs);
    };
    const stopPolling = () => { if (timer !== null) { clearInterval(timer); timer = null; } };
    const handleVisibility = () => {
      if (document.hidden) {
        stopPolling();
      } else {
        const cached = serializedKey ? queryCache.get(serializedKey) : undefined;
        if (!cached || Date.now() - cached.updatedAt >= pollIntervalMs) {
          void executeFetch(true);
        }
        startPolling();
      }
    };
    startPolling();
    document.addEventListener('visibilitychange', handleVisibility);
    return () => { stopPolling(); document.removeEventListener('visibilitychange', handleVisibility); };
  }, [canFetch, executeFetch, pollIntervalMs, serializedKey]);
  const refetch = useCallback(() => executeFetch(true), [executeFetch]);
  const mutate = useCallback(
    (updater: T | ((prev: T | undefined) => T)) => {
      setData((prev) => {
        const next = typeof updater === 'function' ? (updater as (current: T | undefined) => T)(prev) : updater;
        if (serializedKey) {
          const ts = setCacheEntry(serializedKey, next);
          setUpdatedAt(ts);
        }
        return next;
      });
    },
    [serializedKey],
  );
  return { data, error, isError: error !== null, isLoading: isFetching && data === undefined, isFetching, updatedAt, refetch, mutate, };
}

export interface UseApiMutationOptions<TArgs, TRes> {
  onSuccess?: (data: TRes, args: TArgs) => void | Promise<void>;
  onError?: (error: ApiError | Error, args: TArgs) => void;
  /** Query key prefixes to invalidate automatically upon success. */
  invalidateKeys?: readonly (string | readonly unknown[])[];
}

export interface UseApiMutationResult<TArgs, TRes> {
  mutate: (args: TArgs) => Promise<TRes | undefined>;
  mutateAsync: (args: TArgs) => Promise<TRes>;
  data: TRes | undefined;
  error: ApiError | Error | null;
  isError: boolean;
  isPending: boolean;
  reset: () => void;
}

/**
 * Shared mutation hook with fail-closed error tracking and automatic query invalidation.
 */
export function useApiMutation<TArgs, TRes = unknown>(
  mutationFn: (args: TArgs) => Promise<TRes>,
  options: UseApiMutationOptions<TArgs, TRes> = {},
): UseApiMutationResult<TArgs, TRes> {
  const [data, setData] = useState<TRes | undefined>(undefined);
  const [error, setError] = useState<ApiError | Error | null>(null);
  const [isPending, setIsPending] = useState(false);
  const fnRef = useRef(mutationFn);
  fnRef.current = mutationFn;
  const optionsRef = useRef(options);
  optionsRef.current = options;
  const mountedRef = useRef(true);
  useEffect(() => { mountedRef.current = true; return () => { mountedRef.current = false; }; }, []);
  const mutateAsync = useCallback(async (args: TArgs): Promise<TRes> => {
    if (mountedRef.current) {
      setIsPending(true);
      setError(null);
    }
    try {
      const result = await fnRef.current(args);
      if (mountedRef.current) {
        setData(result);
        setIsPending(false);
      }
      optionsRef.current.invalidateKeys?.forEach((prefix) => invalidateApiQuery(prefix));
      await optionsRef.current.onSuccess?.(result, args);
      return result;
    } catch (err) {
      const normalized = err instanceof Error ? err : new Error(String(err));
      if (mountedRef.current) {
        setError(normalized);
        setIsPending(false);
      }
      optionsRef.current.onError?.(normalized, args);
      throw normalized;
    }
  }, []);
  const mutate = useCallback(async (args: TArgs): Promise<TRes | undefined> => { try { return await mutateAsync(args); } catch { return undefined; } }, [mutateAsync]);
  const reset = useCallback(() => { setData(undefined); setError(null); setIsPending(false); }, []);
  return { mutate, mutateAsync, data, error, isError: error !== null, isPending, reset, };
}

