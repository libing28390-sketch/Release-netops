import { act, cleanup, renderHook } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ConfigSnapshot, ConfigVersion, Device } from '../types';
import { computeDiff } from '../utils/configDiffEngine';
import { useConfigDiff } from './useConfigDiff';
import { useConfigRollbackAction } from './useConfigRollbackAction';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('reuses the diff for change-map searches and invalidates it on mode or content changes', () => {
  const snap: ConfigSnapshot = { id: 'a', device_id: 'dev', hostname: 'demo', vendor: '', author: '', trigger: 'manual', created_at: '', content: 'old\nunchanged\nend', };
  const { result } = renderHook(() => useConfigDiff({ language: 'en', configSnapshots: [], loadSnapshotContent: vi.fn(), showToast: vi.fn(), }), { wrapper: MemoryRouter });
  act(() => { result.current.setConfigDiffLeft(snap); result.current.setConfigDiffRight({ ...snap, id: 'b', content: 'new\nunchanged\nend' }); });
  const initial = result.current;
  act(() => result.current.setDiffBlockQuery('absent'));
  expect(result.current.filteredDiffChangeBlocks).toEqual([]);
  expect(result.current.renderedDiffLines).toBe(initial.renderedDiffLines);
  act(() => result.current.setDiffBlockQuery(' NEW '));
  expect(result.current.filteredDiffChangeBlocks).toHaveLength(1);
  act(() => result.current.setDiffOnlyChanges(true));
  expect(result.current.activeDiffLines).toBe(initial.activeDiffLines);
  expect(result.current.fullSideBySideRows.map((row) => row.originalIndex)).toEqual(initial.activeChangeLineIndexes);
  act(() => result.current.setDiffMode('raw'));
  expect(result.current.activeDiffLines.at(-1)?.content).toBe('end');
  act(() => result.current.setConfigDiffRight({ ...snap, id: 'b' }));
  expect(result.current.activeChangeLineIndexes).toEqual([]);
});

describe('computeDiff Myers engine', () => {
  it('computes accurate prefix/suffix-trimmed Myers diff with correct line numbers', () => {
    const oldText = ['line1', 'line2', 'oldA', 'oldB', 'line5', 'line6'].join('\n');
    const newText = ['line1', 'line2', 'newA', 'line5', 'extra', 'line6'].join('\n');
    const diff = computeDiff(oldText, newText);

    const reconstructedOld = diff.filter((l) => l.type !== 'add').map((l) => l.content);
    const reconstructedNew = diff.filter((l) => l.type !== 'remove').map((l) => l.content);
    expect(reconstructedOld).toEqual(oldText.split('\n'));
    expect(reconstructedNew).toEqual(newText.split('\n'));
    expect(diff.filter((l) => l.type === 'context').map((l) => l.content)).toEqual(['line1', 'line2', 'line5', 'line6']);
  });

  it('falls back safely without OOM when middle diff exceeds 20,000 lines', () => {
    const oldLines = ['prefix', ...Array.from({ length: 10_005 }, (_, i) => `old-${i}`), 'suffix'];
    const newLines = ['prefix', ...Array.from({ length: 10_005 }, (_, i) => `new-${i}`), 'suffix'];
    const diff = computeDiff(oldLines.join('\n'), newLines.join('\n'));
    expect(diff[0]).toEqual({ type: 'context', lineA: 1, lineB: 1, content: 'prefix' });
    expect(diff.at(-1)).toEqual({ type: 'context', lineA: 10_007, lineB: 10_007, content: 'suffix' });
    expect(diff.filter((l) => l.type === 'remove')).toHaveLength(10_005);
    expect(diff.filter((l) => l.type === 'add')).toHaveLength(10_005);
  });
});

describe('useConfigDiff guards and navigation', () => {
  it('aborts opening snapshot with an error toast when loadSnapshotContent rejects', async () => {
    const showToast = vi.fn();
    const snap: ConfigSnapshot = { id: 's1', device_id: 'dev', hostname: 'sw1', vendor: 'cisco', author: '', trigger: 'manual', created_at: '' };
    const loadSnapshotContent = vi.fn().mockRejectedValue(new Error('network error'));
    const { result } = renderHook(
      () => useConfigDiff({ language: 'en', configSnapshots: [snap], loadSnapshotContent, showToast }),
      { wrapper: MemoryRouter },
    );

    await act(async () => {
      await result.current.handleSelectDiffSnapshot('left', 's1');
    });

    expect(result.current.configDiffLeft).toBeNull();
    expect(showToast).toHaveBeenCalledWith('Failed to load snapshot content', 'error');
  });

  it('skips scrollIntoView for virtualized rows with data-index', () => {
    const rafSpy = vi.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => {
      cb(0);
      return 1;
    });
    const snap: ConfigSnapshot = { id: 'a', device_id: 'dev', hostname: 'demo', vendor: '', author: '', trigger: 'manual', created_at: '', content: 'old\nkeep' };
    const { result } = renderHook(
      () => useConfigDiff({ language: 'en', configSnapshots: [], loadSnapshotContent: vi.fn(), showToast: vi.fn() }),
      { wrapper: MemoryRouter },
    );
    act(() => {
      result.current.setConfigDiffLeft(snap);
      result.current.setConfigDiffRight({ ...snap, id: 'b', content: 'new\nkeep' });
    });

    const virtualEl = document.createElement('div');
    virtualEl.setAttribute('data-index', '0');
    const scrollIntoView = vi.fn();
    virtualEl.scrollIntoView = scrollIntoView;
    result.current.diffLineRefs.current[result.current.activeChangeLineIndexes[0]] = virtualEl;

    act(() => result.current.focusDiffChangeAt(0));
    expect(scrollIntoView).not.toHaveBeenCalled();
    rafSpy.mockRestore();
  });
});

describe('useConfigRollbackAction safety', () => {
  it('does not call /api/execute or /api/devices/:id/config and reports governed workflow guidance', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    const showToast = vi.fn();
    const { result } = renderHook(() =>
      useConfigRollbackAction({
        selectedDevice: null,
        setSelectedDevice: vi.fn(),
        setDevices: vi.fn(),
        setViewingConfig: vi.fn(),
        setShowConfigModal: vi.fn(),
        showToast,
      }),
    );

    const device = { id: 'dev-1', hostname: 'core-sw-01', config_history: [] } as unknown as Device;
    const version: ConfigVersion = { id: 'v1', timestamp: '2026-01-01', content: 'hostname test', author: 'op', description: '' };

    await act(async () => {
      await result.current.handleRollbackConfig(device, version);
    });

    expect(fetchSpy).not.toHaveBeenCalled();
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('/api/config-drift/rollback-preview'), 'error');
  });
});

