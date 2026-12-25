import React, { Suspense } from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, cleanup, fireEvent } from '@testing-library/react';
import { AppRuntimeBoundary } from '../components/AppRuntimeBoundary';
import {
  CHUNK_RELOAD_GUARD_KEY,
  __resetChunkLoadStateForTests,
  clearChunkReloadGuard,
  installChunkPreloadRecovery,
  isChunkLoadError,
  lazyWithRetry,
  loadChunkWithRetry,
  runBackgroundPreload,
  tryReloadForChunkError,
} from './lazyWithRetry';

const WAN_CHUNK_ERR =
  'Failed to fetch dynamically imported module: https://223.70.163.12/assets/WanCircuitsPage-o0GfHjZR.js';

beforeEach(() => {
  window.sessionStorage.clear();
  __resetChunkLoadStateForTests();
  window.history.replaceState({}, '', '/monitor/circuits');
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.sessionStorage.clear();
  __resetChunkLoadStateForTests();
});

describe('isChunkLoadError', () => {
  it('matches browser dynamic import and Vite CSS preload failures', () => {
    expect(isChunkLoadError(new TypeError(WAN_CHUNK_ERR))).toBe(true);
    expect(isChunkLoadError(new Error('error loading dynamically imported module: /assets/Foo.js'))).toBe(true);
    expect(isChunkLoadError(new Error('Importing a module script failed.'))).toBe(true);
    expect(isChunkLoadError(new Error('Unable to preload CSS for /assets/index.css'))).toBe(true);
    const named = new Error('network error');
    named.name = 'ChunkLoadError';
    expect(isChunkLoadError(named)).toBe(true);
  });

  it('ignores normal JS runtime and API errors', () => {
    expect(isChunkLoadError(new TypeError("Cannot read properties of undefined (reading 'id')"))).toBe(false);
    expect(isChunkLoadError(new Error('HTTP 500 Internal Server Error'))).toBe(false);
    expect(isChunkLoadError(null)).toBe(false);
  });
});

describe('lazyWithRetry & AppRuntimeBoundary recovery', () => {
  it('recovers invisibly in-place on transient WanCircuitsPage fetch failure without crashing or reloading', async () => {
    let calls = 0;
    const sleep = vi.fn(async () => {});
    const reload = vi.fn();

    const ResilientWanPage = lazyWithRetry(
      () => {
        calls += 1;
        if (calls === 1) {
          return Promise.reject(new TypeError(WAN_CHUNK_ERR));
        }
        return Promise.resolve({ default: () => <div>WAN Circuits Loaded</div> });
      },
      { sleep, reload },
    );

    render(
      <AppRuntimeBoundary language="zh" resetKey="/monitor/circuits">
        <Suspense fallback={<div>Loading...</div>}>
          <ResilientWanPage />
        </Suspense>
      </AppRuntimeBoundary>,
    );

    await waitFor(() => {
      expect(screen.getByText('WAN Circuits Loaded')).toBeTruthy();
    });
    expect(calls).toBe(2);
    expect(sleep).toHaveBeenCalledTimes(1);
    expect(sleep).toHaveBeenCalledWith(250);
    expect(reload).not.toHaveBeenCalled();
  });

  it('triggers a single guarded page reload when stale chunk retries are exhausted, keeping fallback visible', async () => {
    let calls = 0;
    const sleep = vi.fn(async () => {});
    const reload = vi.fn();

    const StaleWanPage = lazyWithRetry(
      () => {
        calls += 1;
        return Promise.reject(new TypeError(WAN_CHUNK_ERR));
      },
      { sleep, reload },
    );

    render(
      <AppRuntimeBoundary language="zh" resetKey="/monitor/circuits">
        <Suspense fallback={<div>Loading...</div>}>
          <StaleWanPage />
        </Suspense>
      </AppRuntimeBoundary>,
    );

    await waitFor(() => {
      expect(reload).toHaveBeenCalledTimes(1);
    });
    expect(calls).toBe(3);
    expect(sleep).toHaveBeenNthCalledWith(1, 250);
    expect(sleep).toHaveBeenNthCalledWith(2, 750);
    // Suspense fallback remains mounted while reload navigates, never flashing crash UI.
    expect(screen.getByText('Loading...')).toBeTruthy();
    expect(screen.queryByText('页面运行异常，已阻止白屏')).toBeNull();
    expect(window.sessionStorage.getItem(CHUNK_RELOAD_GUARD_KEY)).toContain('/monitor/circuits');
  });

  it('prevents reload loops within cooldown, shows chunk recovery UI, and resets boundary on route change', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    window.sessionStorage.setItem(
      CHUNK_RELOAD_GUARD_KEY,
      JSON.stringify({ ts: Date.now(), path: '/monitor/circuits' }),
    );
    const sleep = vi.fn(async () => {});
    const reload = vi.fn();

    const PermanentlyMissingPage = lazyWithRetry(
      () => Promise.reject(new TypeError(WAN_CHUNK_ERR)),
      { sleep, reload },
    );

    const { rerender } = render(
      <AppRuntimeBoundary language="zh" resetKey="/monitor/circuits">
        <Suspense fallback={<div>Loading...</div>}>
          <PermanentlyMissingPage />
        </Suspense>
      </AppRuntimeBoundary>,
    );

    await waitFor(() => {
      expect(screen.getByText('页面资源加载失败')).toBeTruthy();
      expect(screen.getByText(new RegExp('WanCircuitsPage-o0GfHjZR\\.js'))).toBeTruthy();
    });
    expect(reload).not.toHaveBeenCalled();

    // Navigating to a healthy route resets the boundary automatically.
    rerender(
      <AppRuntimeBoundary language="zh" resetKey="/dashboard">
        <div>Dashboard Healthy</div>
      </AppRuntimeBoundary>,
    );
    expect(screen.getByText('Dashboard Healthy')).toBeTruthy();
  });

  it('does not retry or auto-reload on regular non-chunk runtime errors', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    let calls = 0;
    const sleep = vi.fn(async () => {});
    const reload = vi.fn();

    const BrokenModule = lazyWithRetry(
      () => {
        calls += 1;
        return Promise.reject(new TypeError("Cannot read properties of undefined (reading 'foo')"));
      },
      { sleep, reload },
    );

    render(
      <AppRuntimeBoundary language="zh" resetKey="/monitor/circuits">
        <Suspense fallback={<div>Loading...</div>}>
          <BrokenModule />
        </Suspense>
      </AppRuntimeBoundary>,
    );

    await waitFor(() => {
      expect(screen.getByText('页面运行异常，已阻止白屏')).toBeTruthy();
    });
    expect(calls).toBe(1);
    expect(sleep).not.toHaveBeenCalled();
    expect(reload).not.toHaveBeenCalled();
  });

  it('clears the reload guard when a chunk loads cleanly or manual reload is clicked', async () => {
    window.sessionStorage.setItem(
      CHUNK_RELOAD_GUARD_KEY,
      JSON.stringify({ ts: Date.now(), path: '/monitor/circuits' }),
    );
    await loadChunkWithRetry(() => Promise.resolve({ default: () => null }));
    expect(window.sessionStorage.getItem(CHUNK_RELOAD_GUARD_KEY)).toBeNull();

    // Verify manual clear helper removes guard across paths too.
    window.sessionStorage.setItem(
      CHUNK_RELOAD_GUARD_KEY,
      JSON.stringify({ ts: Date.now(), path: '/other' }),
    );
    clearChunkReloadGuard();
    expect(window.sessionStorage.getItem(CHUNK_RELOAD_GUARD_KEY)).toBeNull();
  });
});

describe('installChunkPreloadRecovery & Vite vite:preloadError coordination', () => {
  it('does not pre-empt managed lazyWithRetry retries when Vite emits vite:preloadError', async () => {
    const reload = vi.fn();
    const uninstall = installChunkPreloadRecovery({ reload });
    const sleep = vi.fn(async () => {});
    let calls = 0;

    try {
      const result = await loadChunkWithRetry(
        async () => {
          calls += 1;
          if (calls === 1) {
            const err = new TypeError(WAN_CHUNK_ERR);
            const ev = new Event('vite:preloadError', { cancelable: true }) as Event & { payload?: unknown };
            ev.payload = err;
            window.dispatchEvent(ev);
            expect(ev.defaultPrevented).toBe(false);
            throw err;
          }
          return { ok: true };
        },
        { sleep, reload },
      );

      expect(result).toEqual({ ok: true });
      expect(calls).toBe(2);
      expect(reload).not.toHaveBeenCalled();
    } finally {
      uninstall();
    }
  });

  it('ignores vite:preloadError triggered during silent background route preloads', async () => {
    const reload = vi.fn();
    const uninstall = installChunkPreloadRecovery({ reload });

    try {
      await expect(
        runBackgroundPreload(async () => {
          const err = new TypeError(WAN_CHUNK_ERR);
          const ev = new Event('vite:preloadError', { cancelable: true }) as Event & { payload?: unknown };
          ev.payload = err;
          window.dispatchEvent(ev);
          expect(ev.defaultPrevented).toBe(false);
          throw err;
        }),
      ).rejects.toThrow(WAN_CHUNK_ERR);
      expect(reload).not.toHaveBeenCalled();
    } finally {
      uninstall();
    }
  });

  it('reloads once with preventDefault for unmanaged vite:preloadError and blocks repeat within cooldown', () => {
    const reload = vi.fn();
    const uninstall = installChunkPreloadRecovery({ reload, cooldownMs: 30_000 });

    try {
      const ev1 = new Event('vite:preloadError', { cancelable: true }) as Event & { payload?: unknown };
      ev1.payload = new TypeError(WAN_CHUNK_ERR);
      window.dispatchEvent(ev1);
      expect(ev1.defaultPrevented).toBe(true);
      expect(reload).toHaveBeenCalledTimes(1);

      const ev2 = new Event('vite:preloadError', { cancelable: true }) as Event & { payload?: unknown };
      ev2.payload = new TypeError(WAN_CHUNK_ERR);
      window.dispatchEvent(ev2);
      expect(ev2.defaultPrevented).toBe(false);
      expect(reload).toHaveBeenCalledTimes(1);
    } finally {
      uninstall();
    }
  });

  it('fails closed without reloading if sessionStorage is blocked', () => {
    const reload = vi.fn();
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('Blocked', 'SecurityError');
    });
    expect(tryReloadForChunkError({ reload })).toBe(false);
    expect(reload).not.toHaveBeenCalled();
  });

  it('clears reload guard when user clicks manual reload button in AppRuntimeBoundary', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    window.sessionStorage.setItem(
      CHUNK_RELOAD_GUARD_KEY,
      JSON.stringify({ ts: Date.now(), path: '/monitor/circuits' }),
    );
    const Exploding = () => {
      throw new TypeError(WAN_CHUNK_ERR);
    };
    render(
      <AppRuntimeBoundary language="zh" resetKey="/monitor/circuits">
        <Exploding />
      </AppRuntimeBoundary>,
    );
    const btn = await screen.findByRole('button', { name: '重新加载' });
    // jsdom marks location.reload non-configurable, so just assert guard is cleared on click.
    fireEvent.click(btn);
    expect(window.sessionStorage.getItem(CHUNK_RELOAD_GUARD_KEY)).toBeNull();
  });
});
