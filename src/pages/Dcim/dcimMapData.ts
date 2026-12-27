import type { RackSummary, RackSummaryPage } from '../RackManagement/types';

// Publish a complete snapshot only. Never label a partial page as the site total.
export async function loadMapRacks(
  fetchPage: (page: number, size: number) => Promise<RackSummaryPage>,
): Promise<RackSummary[]> {
  const rows = new Map<string, RackSummary>();
  const size = 500;
  let total: number | undefined;
  for (let page = 1; ; page++) {
    const batch = await fetchPage(page, size);
    total ??= batch.total;
    if (batch.page !== page || batch.page_size !== size || !Number.isSafeInteger(total) ||
        total < 0 || batch.total !== total || !Array.isArray(batch.items) ||
        batch.items.length !== Math.min(size, total - rows.size)) {
      throw new Error('Incomplete rack summary');
    }
    for (const rack of batch.items) {
      if (!rack.id || rows.has(rack.id)) throw new Error('Invalid rack snapshot');
      rows.set(rack.id, rack);
    }
    if (rows.size === total) return Array.from(rows.values());
  }
}
