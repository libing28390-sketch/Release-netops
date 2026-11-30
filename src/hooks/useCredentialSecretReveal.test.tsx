import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useCredentialSecretReveal } from './useCredentialSecretReveal';

function mockSecretFetchResponse(secret: string) {
  return new Response(JSON.stringify({ success: true, data: { secret } }), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  });
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('useCredentialSecretReveal (F-08)', () => {
  it('aborts earlier in-flight requests and ignores out-of-order late responses', async () => {
    let resolveFirst: ((resp: Response) => void) | undefined;
    let firstSignal: AbortSignal | undefined;

    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = String(input);
      if (url.includes('cred-a')) {
        firstSignal = init?.signal as AbortSignal;
        return new Promise<Response>((resolve) => {
          resolveFirst = resolve;
        });
      }
      return Promise.resolve(mockSecretFetchResponse('secret-B'));
    });

    const { result } = renderHook(() =>
      useCredentialSecretReveal({ enabled: true, autoHideMs: 30000 }),
    );

    let firstPromise: Promise<void> | undefined;
    await act(async () => {
      firstPromise = result.current.revealSecret('cred-a', 'password');
      await Promise.resolve();
    });

    await act(async () => {
      await result.current.revealSecret('cred-b', 'password');
    });

    expect(firstSignal?.aborted).toBe(true);
    expect(result.current.revealedSecret).toEqual({
      id: 'cred-b',
      type: 'password',
      secret: 'secret-B',
    });

    // Late resolution of cred-a must not overwrite cred-b.
    await act(async () => {
      resolveFirst?.(mockSecretFetchResponse('secret-A'));
      await firstPromise;
    });

    expect(fetchSpy).toHaveBeenCalledTimes(2);
    expect(result.current.revealedSecret).toEqual({
      id: 'cred-b',
      type: 'password',
      secret: 'secret-B',
    });
  });

  it('auto-hides revealed secrets after autoHideMs elapses', async () => {
    vi.useFakeTimers();
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(mockSecretFetchResponse('ephemeral-pass'));

    const { result } = renderHook(() =>
      useCredentialSecretReveal({ enabled: true, autoHideMs: 5000 }),
    );

    await act(async () => {
      await result.current.revealSecret('cred-1', 'password');
    });
    expect(result.current.revealedSecret?.secret).toBe('ephemeral-pass');

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(result.current.revealedSecret).toBeNull();
  });

  it('clears secret and aborts in-flight fetch when disabled (tab switch) or unmounted', async () => {
    let inflightSignal: AbortSignal | undefined;
    vi.spyOn(globalThis, 'fetch').mockImplementation((_input, init) => {
      inflightSignal = init?.signal as AbortSignal;
      return Promise.resolve(mockSecretFetchResponse('tab-secret'));
    });

    const { result, rerender, unmount } = renderHook(
      ({ enabled }) => useCredentialSecretReveal({ enabled, autoHideMs: 30000 }),
      { initialProps: { enabled: true } },
    );

    await act(async () => {
      await result.current.revealSecret('cred-1', 'password');
    });
    expect(result.current.revealedSecret?.secret).toBe('tab-secret');

    rerender({ enabled: false });
    expect(result.current.revealedSecret).toBeNull();

    // Start a pending fetch when re-enabled, then unmount before completion.
    vi.spyOn(globalThis, 'fetch').mockImplementation((_input, init) => {
      inflightSignal = init?.signal as AbortSignal;
      return new Promise<Response>(() => {});
    });
    rerender({ enabled: true });
    await act(async () => {
      void result.current.revealSecret('cred-2', 'password');
      await Promise.resolve();
    });
    expect(inflightSignal?.aborted).toBe(false);

    unmount();
    expect(inflightSignal?.aborted).toBe(true);
  });
});
