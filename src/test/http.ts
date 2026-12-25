import { vi } from 'vitest';

export function jsonResponse(payload: unknown, status = 200, headers?: HeadersInit): Response {
  const merged = new Headers(headers);
  if (!merged.has('Content-Type')) {
    merged.set('Content-Type', 'application/json');
  }
  return new Response(JSON.stringify(payload), { status, headers: merged });
}

export function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

export type FetchRouteHandler = (
  url: string,
  init: RequestInit | undefined,
  parsed: URL,
) => Response | Promise<Response> | undefined | null;

export function stubFetchRoutes(handler: FetchRouteHandler, fallback: unknown = []) {
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
    const parsed = new URL(url, 'http://localhost');
    const result = await handler(url, init, parsed);
    if (result) return result;
    return fallback instanceof Response ? fallback.clone() : jsonResponse(fallback);
  });
  vi.stubGlobal('fetch', mock);
  return mock;
}

export function parseJsonBody<T = Record<string, unknown>>(init?: RequestInit): T {
  return JSON.parse(String(init?.body ?? '{}')) as T;
}
