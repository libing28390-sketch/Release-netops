import React from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { apiRequest } from '../api/http';
import { useIsMobile } from '../hooks/useIsMobile';
import ConfigSearchTab from './ConfigSearchTab';

vi.mock('../hooks/useIsMobile', () => ({ useIsMobile: vi.fn() }));
vi.mock('../hooks/useApiQuery', () => ({ useApiQuery: () => ({ data: [], refetch: vi.fn() }) }));
vi.mock('../api/http', () => ({ apiRequest: vi.fn(), authHeaders: vi.fn() }));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it.each([true, false])('supports searching from a quick example with mobile=%s', async mobile => {
  vi.mocked(useIsMobile).mockReturnValue(mobile);
  vi.mocked(apiRequest).mockRejectedValue(new Error('Search unavailable'));
  render(<MemoryRouter><ConfigSearchTab t={key => key} /></MemoryRouter>);
  const input = screen.getByPlaceholderText(/输入 IP/);
  const submit = screen.queryByRole('button', { name: '搜索' });
  if (mobile) {
    expect(document.activeElement).not.toBe(input);
    expect(submit?.hasAttribute('disabled')).toBe(true);
  } else {
    expect(document.activeElement).toBe(input);
    expect(submit).toBeNull();
  }
  fireEvent.click(screen.getByRole('button', { name: 'OSPF' }));
  if (mobile) fireEvent.click(submit!);
  else fireEvent.keyDown(input, { key: 'Enter' });
  expect(await screen.findByText('Search unavailable')).toBeTruthy();
  expect(apiRequest).toHaveBeenCalledWith('/api/configs/search/query', expect.objectContaining({
    method: 'POST', body: expect.stringContaining('"query":"ospf"'),
  }));
});
