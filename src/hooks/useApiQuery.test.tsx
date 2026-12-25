// @vitest-environment jsdom
import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, act, cleanup } from '@testing-library/react';
import { clearApiQueryCache, invalidateApiQuery, useApiMutation, useApiQuery } from './useApiQuery';

describe('useApiQuery & useApiMutation', () => {
  beforeEach(() => { clearApiQueryCache(); vi.restoreAllMocks(); });
  afterEach(() => { cleanup(); clearApiQueryCache(); vi.useRealTimers(); });
  it('deduplicates concurrent in-flight requests for the same key', async () => {
    let resolveFetch!: (value: { count: number }) => void;
    const fetcher = vi.fn( () => new Promise<{ count: number }>((resolve) => { resolveFetch = resolve; }), );
    const Consumer: React.FC<{ id: string }> = ({ id }) => {
      const { data, isLoading } = useApiQuery(['items', { page: 1 }], fetcher, { staleTimeMs: 30_000 });
      return <div data-testid={id}>{isLoading ? 'loading' : data?.count ?? 'none'}</div>;
    };
    render( <> <Consumer id="a" /> <Consumer id="b" /> </>,);
    expect(fetcher).toHaveBeenCalledTimes(1);
    await act(async () => { resolveFetch({ count: 42 }); });
    await waitFor(() => { expect(screen.getByTestId('a').textContent).toBe('42'); expect(screen.getByTestId('b').textContent).toBe('42'); });
  });
  it('aborts in-flight fetch on unmount when sole subscriber unmounts', async () => {
    let capturedSignal: AbortSignal | undefined;
    const fetcher = vi.fn(({ signal }: { signal: AbortSignal }) => { capturedSignal = signal; return new Promise<string>(() => {}); });
    const View: React.FC = () => { useApiQuery(['abort-check'], fetcher); return <div>mounted</div>; };
    const { unmount } = render(<View />);
    expect(capturedSignal?.aborted).toBe(false);
    unmount();
    expect(capturedSignal?.aborted).toBe(true);
  });
  it('fails closed on errors and exposes error state without fabricating empty data', async () => {
    const fetcher = vi.fn(async () => { throw new Error('upstream collector failed'); });
    const View: React.FC = () => {
      const { data, error, isError } = useApiQuery<string[]>(['fail-closed'], fetcher);
      return (
        <div> <span data-testid="data">{data === undefined ? 'undefined' : JSON.stringify(data)}</span> <span data-testid="error">{isError ? error?.message : 'ok'}</span> </div>
      );
    };
    render(<View />);
    await waitFor(() => { expect(screen.getByTestId('error').textContent).toBe('upstream collector failed'); });
    expect(screen.getByTestId('data').textContent).toBe('undefined');
  });
  it('pauses polling while document.hidden is true and resumes on visibilitychange', async () => {
    vi.useFakeTimers();
    let hidden = false;
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden, });
    let calls = 0;
    const fetcher = vi.fn(async () => { calls += 1; return { calls }; });
    const View: React.FC = () => { const { data } = useApiQuery(['poll-test'], fetcher, { pollIntervalMs: 1000 }); return <div data-testid="calls">{data?.calls ?? 0}</div>; };
    render(<View />);
    await act(async () => { await Promise.resolve(); });
    expect(fetcher).toHaveBeenCalledTimes(1);
    await act(async () => { vi.advanceTimersByTime(1000); await Promise.resolve(); });
    expect(fetcher).toHaveBeenCalledTimes(2);
    // Hide tab -> no polling calls should occur while hidden
    hidden = true;
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')); vi.advanceTimersByTime(5000); await Promise.resolve(); });
    expect(fetcher).toHaveBeenCalledTimes(2);
    // Show tab -> catches up immediately
    hidden = false;
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')); await Promise.resolve(); });
    expect(fetcher).toHaveBeenCalledTimes(3);
  });
  it('invalidates matching queries via useApiMutation invalidateKeys', async () => {
    let version = 1;
    const fetcher = vi.fn(async () => `v${version}`);
    const View: React.FC = () => {
      const { data } = useApiQuery(['users', 'list'], fetcher, { staleTimeMs: 60_000 });
      const mutation = useApiMutation(async () => { version += 1; return 'saved'; }, { invalidateKeys: [['users']] });
      return ( <div> <span data-testid="ver">{data ?? 'none'}</span> <button type="button" onClick={() => void mutation.mutate(undefined)}>Save</button> </div> );
    };
    render(<View />);
    await waitFor(() => expect(screen.getByTestId('ver').textContent).toBe('v1'));
    await act(async () => { screen.getByRole('button', { name: 'Save' }).click(); });
    await waitFor(() => expect(screen.getByTestId('ver').textContent).toBe('v2'));
    expect(fetcher).toHaveBeenCalledTimes(2);
    // Direct invalidation also refreshes
    version += 1;
    await act(async () => { invalidateApiQuery(['users']); });
    await waitFor(() => expect(screen.getByTestId('ver').textContent).toBe('v3'));
  });
  it('does not loop or abort when callers pass an inline initialData array literal', async () => {
    const fetcher = vi.fn(async () => ['router-1', 'router-2']);
    const View: React.FC = () => {
      const { data } = useApiQuery<string[]>(['inline-initial-data'], fetcher, { initialData: [] });
      return <div data-testid="items">{(data ?? []).join(',')}</div>;
    };
    render(<View />);
    await waitFor(() => { expect(screen.getByTestId('items').textContent).toBe('router-1,router-2'); });
    expect(fetcher).toHaveBeenCalledTimes(1);
  });
});

