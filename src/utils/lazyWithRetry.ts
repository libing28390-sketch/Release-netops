import React, { type ComponentType, type LazyExoticComponent } from 'react';

export const CHUNK_RELOAD_GUARD_KEY = 'nexora:chunk-reload-guard';
const DEFAULT_RETRY_DELAYS_MS = [250, 750] as const;
const DEFAULT_RELOAD_COOLDOWN_MS = 30_000;

const CHUNK_LOAD_ERROR_PATTERN =
  /failed to fetch dynamically imported module|error loading dynamically imported module|importing a module script failed|failed to load module script|unable to preload css|loading chunk [\w-]+ failed|loading css chunk [\w-]+ failed/i;

let managedChunkLoadDepth = 0;
let backgroundPreloadDepth = 0;

export interface LazyRetryOptions {
  maxRetries?: number;
  retryDelaysMs?: readonly number[];
  reloadOnExhausted?: boolean;
  reloadCooldownMs?: number;
  sleep?: (ms: number) => Promise<void>;
  reload?: () => void;
}

export interface ChunkReloadGuardOptions {
  cooldownMs?: number;
  reload?: () => void;
  pathname?: string;
  now?: number;
}

interface StoredReloadGuard {
  ts: number;
  path: string;
}

const defaultSleep = (ms: number): Promise<void> =>
  new Promise((resolve) => {
    setTimeout(resolve, ms);
  });

const defaultReload = (): void => {
  if (typeof window !== 'undefined' && typeof window.location?.reload === 'function') {
    window.location.reload();
  }
};

function getCurrentPathname(): string {
  if (typeof window === 'undefined') return '/';
  return window.location?.pathname || '/';
}

function readReloadGuard(): StoredReloadGuard | null {
  if (typeof window === 'undefined') return null;
  try {
    const raw = window.sessionStorage.getItem(CHUNK_RELOAD_GUARD_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<StoredReloadGuard> | null;
    if (!parsed || typeof parsed.ts !== 'number' || typeof parsed.path !== 'string') {
      return null;
    }
    return { ts: parsed.ts, path: parsed.path };
  } catch {
    return null;
  }
}

export function clearChunkReloadGuard(pathname?: string): void {
  if (typeof window === 'undefined') return;
  try {
    if (pathname) {
      const existing = readReloadGuard();
      if (!existing || existing.path !== pathname) return;
    }
    window.sessionStorage.removeItem(CHUNK_RELOAD_GUARD_KEY);
  } catch {
    // Ignore restricted storage environments.
  }
}

export function isChunkLoadError(error: unknown): boolean {
  if (!error) return false;
  if (typeof error === 'string') {
    return CHUNK_LOAD_ERROR_PATTERN.test(error);
  }
  if (typeof error === 'object') {
    const maybeErr = error as { name?: unknown; message?: unknown };
    if (typeof maybeErr.name === 'string' && maybeErr.name === 'ChunkLoadError') {
      return true;
    }
    if (typeof maybeErr.message === 'string' && CHUNK_LOAD_ERROR_PATTERN.test(maybeErr.message)) {
      return true;
    }
  }
  return false;
}

/**
 * Trigger at most one automatic page reload per pathname within `cooldownMs`
 * to recover from post-deploy stale chunk hashes without risking a reload loop.
 * Fails closed (returns false) if `sessionStorage` is unavailable.
 */
export function tryReloadForChunkError(options: ChunkReloadGuardOptions = {}): boolean {
  if (typeof window === 'undefined') return false;
  const cooldownMs = options.cooldownMs ?? DEFAULT_RELOAD_COOLDOWN_MS;
  const pathname = options.pathname ?? getCurrentPathname();
  const now = options.now ?? Date.now();

  let raw: string | null = null;
  try {
    raw = window.sessionStorage.getItem(CHUNK_RELOAD_GUARD_KEY);
  } catch {
    return false;
  }

  if (raw) {
    try {
      const parsed = JSON.parse(raw) as Partial<StoredReloadGuard> | null;
      if (parsed && typeof parsed.ts === 'number' && parsed.path === pathname && now - parsed.ts < cooldownMs) {
        return false;
      }
    } catch {
      // Malformed guard value will be overwritten below.
    }
  }

  try {
    window.sessionStorage.setItem(CHUNK_RELOAD_GUARD_KEY, JSON.stringify({ ts: now, path: pathname }));
  } catch {
    return false;
  }

  (options.reload ?? defaultReload)();
  return true;
}

export async function runBackgroundPreload<T>(loader: () => Promise<T>): Promise<T> {
  backgroundPreloadDepth += 1;
  try {
    return await loader();
  } finally {
    backgroundPreloadDepth = Math.max(0, backgroundPreloadDepth - 1);
  }
}

export async function loadChunkWithRetry<T>(
  importer: () => Promise<T>,
  options: LazyRetryOptions = {},
): Promise<T> {
  const retryDelaysMs = options.retryDelaysMs ?? DEFAULT_RETRY_DELAYS_MS;
  const maxRetries = options.maxRetries ?? retryDelaysMs.length;
  const reloadOnExhausted = options.reloadOnExhausted ?? true;
  const reloadCooldownMs = options.reloadCooldownMs ?? DEFAULT_RELOAD_COOLDOWN_MS;
  const sleep = options.sleep ?? defaultSleep;

  for (let attempt = 0; attempt <= maxRetries; attempt += 1) {
    let caughtError: unknown;
    let succeeded = false;
    let resolvedModule: T | undefined;

    managedChunkLoadDepth += 1;
    try {
      resolvedModule = await importer();
      succeeded = true;
    } catch (error) {
      caughtError = error;
    } finally {
      managedChunkLoadDepth = Math.max(0, managedChunkLoadDepth - 1);
    }

    if (succeeded) {
      clearChunkReloadGuard(getCurrentPathname());
      return resolvedModule as T;
    }

    if (!isChunkLoadError(caughtError)) {
      throw caughtError;
    }
    if (attempt < maxRetries) {
      const delayMs = retryDelaysMs[Math.min(attempt, retryDelaysMs.length - 1)] ?? 250;
      await sleep(delayMs);
      continue;
    }
    if (reloadOnExhausted && tryReloadForChunkError({ cooldownMs: reloadCooldownMs, reload: options.reload })) {
      return new Promise<T>(() => {});
    }
    throw caughtError;
  }

  // Unreachable, kept for TypeScript exhaustiveness.
  throw new Error('Chunk load retry loop exited unexpectedly');
}

export function lazyWithRetry<T extends ComponentType<any>>(
  importer: () => Promise<{ default: T }>,
  options?: LazyRetryOptions,
): LazyExoticComponent<T> {
  return React.lazy(() => loadChunkWithRetry(importer, options));
}

/**
 * Safety net for Vite's `vite:preloadError` event on any unmanaged dynamic
 * import or CSS preload failure. Managed `lazyWithRetry` calls retry in-place
 * first, and background `routePreload` failures never reload the page.
 */
export function installChunkPreloadRecovery(
  options: Pick<ChunkReloadGuardOptions, 'cooldownMs' | 'reload'> = {},
): () => void {
  if (typeof window === 'undefined') {
    return () => {};
  }
  const onPreloadError = (event: Event): void => {
    if (managedChunkLoadDepth > 0 || backgroundPreloadDepth > 0) {
      return;
    }
    const payload = (event as Event & { payload?: unknown }).payload;
    if (payload !== undefined && !isChunkLoadError(payload)) {
      return;
    }
    if (tryReloadForChunkError(options)) {
      event.preventDefault();
    }
  };
  window.addEventListener('vite:preloadError', onPreloadError);
  return () => {
    window.removeEventListener('vite:preloadError', onPreloadError);
  };
}

export function __resetChunkLoadStateForTests(): void {
  managedChunkLoadDepth = 0;
  backgroundPreloadDepth = 0;
}
