import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import TopologyImpactPanel, {
  type TopologyImpactAnalysisResult,
  type TopologyImpactHighlight,
} from './TopologyImpactPanel';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function makeResult(overrides: Partial<TopologyImpactAnalysisResult> = {}): TopologyImpactAnalysisResult {
  return {
    authorized: true,
    error: null,
    read_only: true,
    analyzed_at: '2026-12-29T12:00:00+00:00',
    analysis_duration_ms: 14.2,
    target: {
      kind: 'node',
      node_id: 'dist-1',
      device_id: 'dist-1',
      hostname: 'DIST-SW-1',
      label: 'DIST-SW-1',
    },
    scope: {
      tenant_id: 'tenant-default',
      site_id: null,
      partial_scope: false,
      include_stale: false,
      include_alerts: false,
      has_core_anchor: true,
      anchor_count: 1,
    },
    summary: {
      total: 4,
      direct_adjacent: 1,
      potential_impact: 1,
      verified_alternate_path: 1,
      insufficient_evidence: 1,
    },
    disclaimers: ['physical_dependency_only', 'partial_scope_boundary'],
    incomplete: false,
    truncation_reason: null,
    page: 1,
    page_size: 2,
    total: 4,
    has_more: true,
    items: [
      {
        device_id: 'acc-1',
        hostname: 'ACC-SW-1',
        category: 'potential_impact',
        reason_code: 'no_alternate_physical_path',
        reason: 'Loses physical path to core anchor with no verified alternate path.',
        evidence_source: 'lldp',
        observed_at: '2026-12-29T11:45:00+00:00',
        stale: false,
      },
      {
        device_id: 'acc-2',
        hostname: 'ACC-SW-2',
        category: 'insufficient_evidence',
        reason_code: 'stale_evidence',
        reason: 'Topology evidence is stale or expired.',
        evidence_source: 'lldp',
        observed_at: '2026-12-20T09:00:00+00:00',
        stale: true,
      },
    ],
    highlight: {
      targetIds: ['dist-1'],
      directAdjacentIds: ['core-1'],
      potentialImpactIds: ['acc-1'],
      alternatePathIds: ['acc-3'],
      insufficientEvidenceIds: ['acc-2'],
      affectedEdgeKeys: ['edge-1', 'edge-2'],
    },
    ...overrides,
  };
}

describe('TopologyImpactPanel', () => {
  it('renders disclaimers, 4 category counts, item metadata, omits alerts when absent, and syncs highlight', () => {
    const onHighlightChange = vi.fn();
    const onClose = vi.fn();
    const onPageChange = vi.fn();
    const res = makeResult();

    render(
      <TopologyImpactPanel
        open
        language="zh"
        result={res}
        onHighlightChange={onHighlightChange}
        onPageChange={onPageChange}
        onClose={onClose}
      />,
    );

    expect(screen.getByTestId('impact-target-label').textContent).toBe('DIST-SW-1');
    const disclaimerText = screen.getByTestId('impact-disclaimer-banner').textContent || '';
    expect(disclaimerText).toContain('物理依赖');
    expect(disclaimerText).toContain('单点故障');

    expect(screen.getByTestId('impact-summary-potential_impact').textContent).toContain('1');
    expect(screen.getByTestId('impact-summary-direct_adjacent').textContent).toContain('1');
    expect(screen.getByTestId('impact-summary-verified_alternate_path').textContent).toContain('1');
    expect(screen.getByTestId('impact-summary-insufficient_evidence').textContent).toContain('1');

    // Alert badge MUST be omitted when open_alert_count is absent (include_alerts=false).
    expect(screen.queryByTestId('impact-alert-badge-acc-1')).toBeNull();
    expect(screen.queryByTestId('impact-alert-badge-acc-2')).toBeNull();
    expect(screen.getByTestId('impact-item-acc-2').textContent).toContain('证据过期');

    // Highlight emitted matching TopologyGraph contract.
    expect(onHighlightChange).toHaveBeenCalledWith(res.highlight);

    // Pagination triggers onPageChange(2).
    fireEvent.click(screen.getByTestId('impact-next-page'));
    expect(onPageChange).toHaveBeenCalledWith(2);

    // Clicking exit/close clears highlight and restores original view.
    fireEvent.click(screen.getByTestId('impact-exit-btn'));
    expect(onHighlightChange).toHaveBeenLastCalledWith(null);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('shows open alert count ONLY when present and renders timeout incomplete banner in English', () => {
    const res = makeResult({
      incomplete: true,
      truncation_reason: 'timeout',
      disclaimers: ['physical_dependency_only', 'analysis_timeout_incomplete'],
      items: [
        {
          device_id: 'acc-1',
          hostname: 'ACC-SW-1',
          category: 'potential_impact',
          reason: 'No alternate path.',
          evidence_source: 'lldp',
          observed_at: '2026-12-29T11:45:00+00:00',
          stale: false,
          open_alert_count: 3,
        },
      ],
    });

    render(<TopologyImpactPanel open language="en" result={res} onClose={vi.fn()} />);

    expect(screen.getByTestId('impact-incomplete-banner').textContent).toContain('timeout');
    expect(screen.getByTestId('impact-alert-badge-acc-1').textContent).toContain('3');
    expect(screen.getByTestId('impact-disclaimer-banner').textContent).toContain('Physical dependency analysis only');
  });

  it('handles fail-closed unauthorized result without emitting stale highlight', () => {
    const onHighlightChange = vi.fn();
    const unauthorized = makeResult({
      authorized: false,
      error: 'target_out_of_scope',
      target: null,
      items: [],
      total: 0,
      has_more: false,
      summary: {
        total: 0,
        direct_adjacent: 0,
        potential_impact: 0,
        verified_alternate_path: 0,
        insufficient_evidence: 0,
      },
      highlight: {
        targetIds: [],
        directAdjacentIds: [],
        potentialImpactIds: [],
        alternatePathIds: [],
        insufficientEvidenceIds: [],
        affectedEdgeKeys: [],
      },
    });

    render(
      <TopologyImpactPanel
        open
        language="zh"
        result={unauthorized}
        onHighlightChange={onHighlightChange}
        onClose={vi.fn()}
      />,
    );

    expect(screen.getByTestId('impact-unauthorized-banner')).toBeTruthy();
    expect(onHighlightChange).toHaveBeenCalledWith(null);
  });

  it('supports self-fetching mode with pagination and clears highlight on unmount', async () => {
    const highlights: Array<TopologyImpactHighlight | null> = [];
    const fetcher = vi.fn().mockImplementation(async ({ page }: { page: number }) =>
      makeResult({
        page,
        has_more: page < 2,
        items: [
          {
            device_id: `dev-p${page}`,
            hostname: `DEV-PAGE-${page}`,
            category: 'verified_alternate_path',
            reason: 'Healthy redundant uplink remains active.',
            evidence_source: 'lag',
            observed_at: '2026-12-29T11:50:00+00:00',
            stale: false,
          },
        ],
      }),
    );

    const { unmount } = render(
      <TopologyImpactPanel
        open
        language="en"
        targetDeviceId="dist-1"
        siteId="site-hq"
        onFetchAnalysis={fetcher}
        onHighlightChange={(h) => highlights.push(h)}
        onClose={vi.fn()}
      />,
    );

    await waitFor(() => expect(screen.getByTestId('impact-item-dev-p1')).toBeTruthy());
    expect(fetcher).toHaveBeenCalledWith(
      expect.objectContaining({ target_device_id: 'dist-1', site_id: 'site-hq', page: 1 }),
      expect.any(AbortSignal),
    );
    expect(highlights[highlights.length - 1]?.targetIds).toEqual(['dist-1']);

    fireEvent.click(screen.getByTestId('impact-next-page'));
    await waitFor(() => expect(screen.getByTestId('impact-item-dev-p2')).toBeTruthy());
    expect(fetcher).toHaveBeenLastCalledWith(
      expect.objectContaining({ page: 2 }),
      expect.any(AbortSignal),
    );

    unmount();
    expect(highlights[highlights.length - 1]).toBeNull();
  });
});
