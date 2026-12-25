import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { useScheduleTargets } from './useScheduleTargets';

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it.each(['once', 'cron'] as const)('%s keeps target defaults and confirms only checked rows', async jobType => {
  const first = '192.0.2.1', second = '192.0.2.2';
  const lookup = vi.fn(async () => ({ ok: true, json: async () => ({ items: [first, second].map(ip_address => ({ ip_address })) }), }));
  vi.stubGlobal('fetch', lookup);
  const { result } = renderHook(() => useScheduleTargets({ authHeaders: {}, zh: false, jobType }));
  await act(async () => result.current.validateAndAddIps('sample'));
  const once = jobType === 'once';
  expect(result.current.candidateList.map(row => row.selected)).toEqual([once, once]);
  expect(result.current.ipDevices).toEqual([]);
  if (!once) {
    act(() => result.current.confirmAddCandidates());
    expect(result.current.ipDevices).toEqual([]);
    expect(result.current.candidateModalOpen).toBe(true);
  }
  act(() => result.current.toggleCandidateSelected(once ? 0 : 1));
  act(() => result.current.confirmAddCandidates());
  expect(result.current.ipDevices.map(row => row.ip)).toEqual([second]);
  expect(result.current.candidateModalOpen).toBe(false);
  expect(lookup).toHaveBeenCalledTimes(1);
});

