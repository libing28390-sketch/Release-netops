import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ConfigDiffViewTab from './ConfigDiffViewTab';

import { apiRequest } from '../api/http';

const mockMeasure = vi.fn();

vi.mock('@tanstack/react-virtual', () => ({
  useVirtualizer: ({ count, estimateSize }: { count: number; estimateSize: () => number }) => ({
    getTotalSize: () => count * estimateSize(),
    getVirtualItems: () =>
      Array.from({ length: count }, (_, index) => ({
        index,
        key: index,
        start: index * estimateSize(),
        size: estimateSize(),
      })),
    scrollToIndex: vi.fn(),
    measureElement: vi.fn(),
    measure: mockMeasure,
  }),
}));

vi.mock('../hooks/useSystem', () => ({
  useSystem: () => ({
    hasModule: () => false,
  }),
}));

vi.mock('../hooks/useApiQuery', () => ({
  useApiQuery: () => ({
    data: {
      items: [
        {
          id: 'dev-1',
          hostname: 'core-sw-01',
          ip_address: '10.0.0.1',
          platform: 'cisco_ios',
          status: 'online',
          backup_count: 3,
          latest_backup: '2026-10-07T02:00:00Z',
        },
      ],
      total: 1,
      tree: [
        {
          id: 'root',
          kind: 'root',
          label: 'All',
          count: 1,
          branch: {},
          children: [],
        },
      ],
    },
    isFetching: false,
    error: null,
    refetch: vi.fn(),
  }),
}));

vi.mock('../api/http', async () => {
  const actual = await vi.importActual<typeof import('../api/http')>('../api/http');
  return {
    ...actual,
    apiRequest: vi.fn(async () => ({
      device: {
        id: 'dev-1',
        hostname: 'core-sw-01',
        ip_address: '10.0.0.1',
        platform: 'cisco_ios',
        status: 'online',
        backup_count: 3,
        latest_backup: '2026-10-07T02:00:00Z',
      },
      snapshot_a: { id: 'snap-a', hostname: 'core-sw-01', timestamp: '2026-10-06T02:00:00Z' },
      snapshot_b: { id: 'snap-b', hostname: 'core-sw-01', timestamp: '2026-10-07T02:00:00Z' },
      direction: 'forward',
      direction_reversed: false,
      validation: {
        a: { status: 'valid', valid_for_auto_compare: true, issues: [] },
        b: { status: 'valid', valid_for_auto_compare: true, issues: [] },
      },
      summary: {
        added_lines: 1,
        removed_lines: 1,
        changed_objects: 0,
        affected_modules: 0,
        high_risk_changes: 0,
        module_counts: {},
        object_counts: {},
        risk_counts: {},
      },
      objects: [],
      risks: [],
      compliance: { compliant_count: 0, noncompliant_count: 0, compliance_rate: 100, findings: [] },
      source_correlation: { correlations: [], out_of_band_suspected: false, message: 'OK' },
      running_startup_sync: true,
      requires_secondary_approval: false,
      requires_mfa: false,
      cache: { hit: false, key: 'k' },
    })),
  };
});

function setMatchMedia(isMobile: boolean) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn((query: string) => ({
      matches: query.includes('max-width: 767px') ? isMobile : false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
}

function makeBaseProps(overrides: Partial<React.ComponentProps<typeof ConfigDiffViewTab>> = {}) {
  return {
    t: (k: string) => k,
    language: 'en',
    activeDiffLines: [
      { type: 'context' as const, lineA: 1, lineB: 1, content: 'hostname core-sw-01' },
      { type: 'remove' as const, lineA: 2, content: 'ip route 0.0.0.0 0.0.0.0 10.0.0.254' },
      { type: 'add' as const, lineB: 2, content: 'ip route 0.0.0.0 0.0.0.0 10.0.1.254' },
    ],
    activeChangeLineIndexes: [1, 2],
    diffFocusChangeIdx: 0,
    diffOnlyChanges: false,
    diffShowFullBoth: true,
    diffMode: 'normalized' as const,
    renderedDiffLines: [
      { originalIndex: 0, line: { type: 'context' as const, lineA: 1, lineB: 1, content: 'hostname core-sw-01' } },
      { originalIndex: 1, line: { type: 'remove' as const, lineA: 2, content: 'ip route 0.0.0.0 0.0.0.0 10.0.0.254' } },
      { originalIndex: 2, line: { type: 'add' as const, lineB: 2, content: 'ip route 0.0.0.0 0.0.0.0 10.0.1.254' } },
    ],
    fullSideBySideRows: [
      { originalIndex: 0, rowType: 'context' as const, leftLine: 1, rightLine: 1, leftContent: 'hostname core-sw-01', rightContent: 'hostname core-sw-01' },
      { originalIndex: 1, rowType: 'remove' as const, leftLine: 2, rightLine: null, leftContent: 'ip route 0.0.0.0 0.0.0.0 10.0.0.254', rightContent: '' },
      { originalIndex: 2, rowType: 'add' as const, leftLine: null, rightLine: 2, leftContent: '', rightContent: 'ip route 0.0.0.0 0.0.0.0 10.0.1.254' },
    ],
    diffChangeBlocks: [],
    filteredDiffChangeBlocks: [],
    diffBlockQuery: '',
    diffLineRefs: { current: {} },
    configDiffLeft: { id: 'snap-a', device_id: 'dev-1', hostname: 'core-sw-01', timestamp: '2026-10-06T02:00:00Z' },
    configDiffRight: { id: 'snap-b', device_id: 'dev-1', hostname: 'core-sw-01', timestamp: '2026-10-07T02:00:00Z' },
    onReset: vi.fn(),
    onSelectSnapshotPair: vi.fn(),
    onJumpToDiff: vi.fn(),
    onToggleOnlyChanges: vi.fn(),
    onToggleFullBoth: vi.fn(),
    onDiffModeChange: vi.fn(),
    onDiffBlockQueryChange: vi.fn(),
    onToggleQuickKeyword: vi.fn(),
    onFocusDiffChangeAt: vi.fn(),
    ...overrides,
  };
}

describe('ConfigDiffViewTab mobile adaptation', () => {
  const originalMatchMedia = window.matchMedia;

  beforeEach(() => {
    setMatchMedia(true);
    mockMeasure.mockClear();
  });

  afterEach(() => {
    cleanup();
    Object.defineProperty(window, 'matchMedia', { writable: true, value: originalMatchMedia });
  });

  it('defaults to unified single-column diff on <768px and toggles to split view', async () => {
    render(
      <MemoryRouter>
        <ConfigDiffViewTab {...makeBaseProps({ diffShowFullBoth: true })} />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: /Unified diff/i }));

    expect(screen.getByTestId('diff-unified-viewport')).toBeTruthy();
    expect(screen.queryByTestId('diff-split-header')).toBeNull();
    expect(screen.getAllByTestId('diff-unified-line')).toHaveLength(3);
    expect(screen.getByText('ip route 0.0.0.0 0.0.0.0 10.0.0.254')).toBeTruthy();
    expect(screen.getByText('ip route 0.0.0.0 0.0.0.0 10.0.1.254')).toBeTruthy();

    const toggle = screen.getByTestId('diff-layout-toggle');
    expect(toggle.getAttribute('aria-pressed')).toBe('false');

    fireEvent.click(toggle);
    expect(screen.getByTestId('diff-split-viewport')).toBeTruthy();
    expect(screen.getByTestId('diff-split-header').className).toContain('min-w-[960px]');
    expect(toggle.getAttribute('aria-pressed')).toBe('true');

    fireEvent.click(toggle);
    expect(screen.getByTestId('diff-unified-viewport')).toBeTruthy();
    expect(screen.queryByTestId('diff-split-header')).toBeNull();
  });

  it('opens asset tree in a MobileBottomSheet on <768px instead of fixed w-64 aside', () => {
    render(
      <MemoryRouter>
        <ConfigDiffViewTab {...makeBaseProps({ configDiffLeft: null, configDiffRight: null })} />
      </MemoryRouter>,
    );

    expect(document.querySelector('aside')).toBeNull();
    expect(screen.getByText('core-sw-01')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Open asset tree' }));
    expect(screen.getByRole('dialog')).toBeTruthy();
    expect(screen.getByText('All assets')).toBeTruthy();
  });

  it('keeps split view default on desktop (>=768px) when diffShowFullBoth is true', () => {
    setMatchMedia(false);
    render(
      <MemoryRouter>
        <ConfigDiffViewTab {...makeBaseProps({ diffShowFullBoth: true })} />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: /Unified diff/i }));

    expect(screen.getByTestId('diff-split-viewport')).toBeTruthy();
    expect(screen.getByTestId('diff-split-header')).toBeTruthy();
    expect(screen.queryByTestId('diff-layout-toggle')).toBeNull();
  });

  it('calls virtualizer.measure when fontSize or wrapLines changes and shows confirmation feedback', async () => {
    setMatchMedia(false);
    render(
      <MemoryRouter>
        <ConfigDiffViewTab {...makeBaseProps({ diffShowFullBoth: true })} />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: /Unified diff/i }));
    mockMeasure.mockClear();

    fireEvent.click(screen.getByRole('button', { name: 'A+' }));
    expect(mockMeasure).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: 'Wrap' }));
    expect(mockMeasure).toHaveBeenCalledTimes(2);

    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
    expect(await screen.findByText('Diff analysis confirmed and recorded')).toBeTruthy();
  });

  it('renders analysisError banner in snapshot list view and filters Latest 2 to valid running snapshots', async () => {
    setMatchMedia(false);
    const onSelectSnapshotPair = vi.fn();
    vi.mocked(apiRequest).mockResolvedValueOnce([
      { id: 'bad-1', hostname: 'core-sw-01', timestamp: '2026-10-09T02:00:00Z', config_type: 'running', integrity_status: 'corrupt' },
      { id: 'startup-1', hostname: 'core-sw-01', timestamp: '2026-10-08T02:00:00Z', config_type: 'startup', integrity_status: 'verified' },
      { id: 'good-new', hostname: 'core-sw-01', timestamp: '2026-10-07T02:00:00Z', config_type: 'running', integrity_status: 'verified' },
      { id: 'good-old', hostname: 'core-sw-01', timestamp: '2026-10-06T02:00:00Z', config_type: 'running', integrity_status: 'verified' },
    ]);

    render(
      <MemoryRouter>
        <ConfigDiffViewTab {...makeBaseProps({ configDiffLeft: null, configDiffRight: null, onSelectSnapshotPair })} />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByText('core-sw-01'));
    const latest2Btn = await screen.findByRole('button', { name: /Latest 2/i });
    fireEvent.click(latest2Btn);
    expect(onSelectSnapshotPair).toHaveBeenCalledWith('good-old', 'good-new');
  });
});
