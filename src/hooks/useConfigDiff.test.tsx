import { act, cleanup, renderHook } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import type { ConfigSnapshot } from '../types';
import { useConfigDiff } from './useConfigDiff';

afterEach(cleanup);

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

