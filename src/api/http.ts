export class ApiError extends Error {
  status: number;
  detail: unknown;
  requestId?: string;
  code?: string;
  constructor(status: number, message: string, detail?: unknown, requestId?: string, code?: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
    this.requestId = requestId;
    this.code = code;
  }
}

export const authHeaders = (json = false): HeadersInit => {
  const token = localStorage.getItem('netops_token');
  return {
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(json ? { 'Content-Type': 'application/json' } : {}),
  };
};

export function createClientRequestId(prefix = 'web'): string {
  const randomUUID = globalThis.crypto?.randomUUID?.bind(globalThis.crypto);
  if (typeof randomUUID === 'function') return `${prefix}_${randomUUID()}`;
  return `${prefix}_${Date.now()}_${Math.random().toString(36).slice(2, 14)}`;
}

const isGenericValidationSummary = (value: unknown): boolean => typeof value === 'string'
  && /^(?:保存校验失败，请检查填写内容。?|validation failed\. check the form and retry\.?)$/i.test(value.trim());

export async function apiRequest<T>(url: string, init: RequestInit = {}): Promise<T> {
  const bodyIsFormData = typeof FormData !== 'undefined' && init.body instanceof FormData;
  const headers = new Headers(authHeaders(Boolean(init.body) && !bodyIsFormData));
  new Headers(init.headers || {}).forEach((value, key) => headers.set(key, value));
  if (!headers.has('X-Request-ID')) headers.set('X-Request-ID', createClientRequestId());
  const response = await fetch(url, {
    ...init,
    // Let the browser set the multipart boundary for FormData uploads.
    headers,
  });
  const requestId = response.headers.get('X-Request-ID') || undefined;
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401) {
      window.dispatchEvent(new Event('netops:auth-expired'));
    }
    const errorContract = payload?.error && typeof payload.error === 'object' ? payload.error : undefined;
    const responseDetail = payload?.detail;
    const contractMessage = errorContract?.message;
    const rawDetail = errorContract ?? responseDetail ?? payload?.message ?? `HTTP ${response.status}`;
    const code = typeof errorContract?.code === 'string' ? errorContract.code : undefined;
    const responseDetailMessage = typeof responseDetail === 'string' && responseDetail.trim() && !isGenericValidationSummary(responseDetail) ? responseDetail : undefined;
    const contractDetailMessage = typeof contractMessage === 'string' && !isGenericValidationSummary(contractMessage) ? contractMessage : undefined;
    let message = responseDetailMessage || contractDetailMessage || (typeof rawDetail === 'string' ? rawDetail : rawDetail?.message || JSON.stringify(rawDetail));
    if (requestId) {
      message = `${message} (Request ID: ${requestId})`;
    }
    throw new ApiError(response.status, message, rawDetail, requestId, code);
  }
  return payload as T;
}

export type QueryParamValue =
  | string
  | number
  | boolean
  | null
  | undefined
  | readonly (string | number | boolean)[];

export type QueryParams = Record<string, QueryParamValue>;

export interface PaginatedResponse<T> { items: T[]; total: number; page?: number; page_size?: number;}

export function buildQueryString(params?: QueryParams): string {
  if (!params) return '';
  const search = new URLSearchParams();
  for (const [key, raw] of Object.entries(params)) {
    if (raw === undefined || raw === null || raw === '') continue;
    if (Array.isArray(raw)) {
      for (const item of raw) {
        if (item !== undefined && item !== null && item !== '') {
          search.append(key, String(item));
        }
      }
    } else {
      search.set(key, String(raw));
    }
  }
  const qs = search.toString();
  return qs ? `?${qs}` : '';
}

export interface CrudClientOptions {
  /** HTTP method used by `update()`. Defaults to `'PUT'`. */
  updateMethod?: 'PUT' | 'PATCH';
}

export interface CrudClient<
  T,
  TCreate = Partial<T>,
  TUpdate = Partial<T>,
  TListRes = T[],
  TListParams extends QueryParams = QueryParams,
> {
  readonly baseUrl: string;
  url: (suffix?: string, params?: QueryParams) => string;
  list: (params?: TListParams, init?: RequestInit) => Promise<TListRes>;
  get: (id: string | number, init?: RequestInit) => Promise<T>;
  create: (body: TCreate, init?: RequestInit) => Promise<T>;
  update: (id: string | number, body: TUpdate, init?: RequestInit) => Promise<T>;
  patch: (id: string | number, body: Partial<TUpdate>, init?: RequestInit) => Promise<T>;
  remove: (id: string | number, init?: RequestInit) => Promise<void>;
  batch: <TRes = unknown>(action: string, body: unknown, init?: RequestInit) => Promise<TRes>;
}

/**
 * Generic typed REST CRUD client built on `apiRequest`.
 * Eliminates repetitive `fetch` / `authHeaders` / URL-building wrappers across API modules.
 */
export function createCrudClient<
  T,
  TCreate = Partial<T>,
  TUpdate = Partial<T>,
  TListRes = T[],
  TListParams extends QueryParams = QueryParams,
>(baseUrl: string, options: CrudClientOptions = {}): CrudClient<T, TCreate, TUpdate, TListRes, TListParams> {
  const normalizedBase = baseUrl.replace(/\/+$/, '');
  const updateMethod = options.updateMethod ?? 'PUT';
  const url = (suffix = '', params?: QueryParams): string => {
    const cleanSuffix = suffix ? (suffix.startsWith('/') ? suffix : `/${suffix}`) : '';
    return `${normalizedBase}${cleanSuffix}${buildQueryString(params)}`;
  };
  const itemUrl = (id: string | number) => `${normalizedBase}/${encodeURIComponent(String(id))}`;
  return {
    baseUrl: normalizedBase,
    url,
    list: (params, init) => apiRequest<TListRes>(url('', params), { method: 'GET', ...init }),
    get: (id, init) => apiRequest<T>(itemUrl(id), { method: 'GET', ...init }),
    create: (body, init) => apiRequest<T>(normalizedBase, { method: 'POST', body: JSON.stringify(body), ...init }),
    update: (id, body, init) => apiRequest<T>(itemUrl(id), { method: updateMethod, body: JSON.stringify(body), ...init }),
    patch: (id, body, init) => apiRequest<T>(itemUrl(id), { method: 'PATCH', body: JSON.stringify(body), ...init }),
    remove: async (id, init) => {
      await apiRequest<unknown>(itemUrl(id), { method: 'DELETE', ...init });
    },
    batch: <TRes = unknown>(action: string, body: unknown, init?: RequestInit) =>
      apiRequest<TRes>(url(action), { method: 'POST', body: JSON.stringify(body), ...init }),
  };
}

