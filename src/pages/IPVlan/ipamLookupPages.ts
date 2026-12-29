/** IPAM list endpoints cap page_size at 100. Never return a partial option list on error. */
export async function* ipamLookupPages(
  endpoint: string, filters: URLSearchParams, options: { headers?: HeadersInit; signal?: AbortSignal; fetcher?: typeof fetch },
  allowPoolEnvelope = false,
) {
  const params = new URLSearchParams(filters);
  const seen = new Set<string>();
  params.set('page_size', '100');
  for (let page = 1; ; page++) {
    options.signal?.throwIfAborted();
    params.set('page', String(page));
    const res = await (options.fetcher ?? fetch)(endpoint + '?' + params, { headers: options.headers, signal: options.signal });
    if (!res.ok) { yield { status: res.status, items: null }; return; }
    const body = await res.json();
    options.signal?.throwIfAborted();
    const data = allowPoolEnvelope && body && typeof body === 'object' && 'data' in body ? body.data : body;
    const items: unknown[] | undefined = allowPoolEnvelope && Array.isArray(data) ? data : data?.items;
    if (!Array.isArray(items)) { yield { status: 0, items: null }; return; }
    const total = data.total ?? body.total;
    const hasMore = data.has_more ?? body.has_more;
    const previous = seen.size;
    for (const row of items) {
      if (row && typeof row === 'object' && 'id' in row && row.id) seen.add(String(row.id));
    }
    const more = hasMore === true || (Number.isSafeInteger(total) && seen.size < total);
    if ((more || page > 1) && previous === seen.size) { yield { status: 0, items: null }; return; }
    yield { status: res.status, items };
    if (!more) return;
  }
}

export async function fetchPoolOptions(filters: URLSearchParams, headers: HeadersInit, signal: AbortSignal) {
  const rows: unknown[] = [];
  for await (const page of ipamLookupPages('/api/ipam/pools', filters, { headers, signal }, true)) {
    if (!page.items) return { status: page.status, rows: null };
    rows.push(...page.items);
  }
  return { status: 200, rows };
}
