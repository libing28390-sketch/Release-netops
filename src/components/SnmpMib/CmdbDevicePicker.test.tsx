import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { apiRequest } from '../../api/http';
import CmdbDevicePicker from './CmdbDevicePicker';

vi.mock('../../api/http', () => ({ apiRequest: vi.fn() }));
afterEach(() => { cleanup(); vi.useRealTimers(); vi.clearAllMocks(); });

it('discards late responses after clearing the search', async () => {
  vi.useFakeTimers();
  let finish!: (value: unknown) => void;
  vi.mocked(apiRequest).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  render(<CmdbDevicePicker open onClose={vi.fn()} onSelect={vi.fn()} />);
  const input = screen.getByRole('searchbox');
  fireEvent.change(input, { target: { value: 'router' } });
  act(() => vi.advanceTimersByTime(220));
  expect(apiRequest).toHaveBeenCalledTimes(1);
  fireEvent.change(input, { target: { value: '' } });
  await act(async () => finish({ items: [{ id: 'd1', hostname: 'router-old', ip: '192.0.2.1' }] }));
  expect(screen.queryByText(/router-old/)).toBeNull();
});
