import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import TicketsPage from './index';
import type { UnifiedTicket } from './types';

vi.mock('./TicketSummaryPanel', () => ({ default: () => <div data-testid="ticket-summary" /> }));
vi.mock('./api', async () => {
  const actual = await vi.importActual<typeof import('./api')>('./api');
  return {
    ...actual,
    listUnifiedTickets: vi.fn(),
    getTicketAssignmentGroups: vi.fn().mockResolvedValue([]),
  };
});

import { listUnifiedTickets } from './api';

const sampleTicket: UnifiedTicket = {
  ticket_key: 'INC-2026-0042',
  source_type: 'incident',
  source_id: 'inc-42',
  title: 'Core uplink packet loss',
  status: 'in_progress',
  priority: 'high',
  assignee_username: 'alice',
  assignment_group_name: 'NetOps-Core',
  created_at: '2026-12-01T08:00:00Z',
  updated_at: '2026-12-01T09:30:00Z',
};

describe('TicketsPage mobile card view', () => {
  const origMatchMedia = window.matchMedia;

  beforeEach(() => {
    vi.mocked(listUnifiedTickets).mockResolvedValue({
      items: [sampleTicket],
      total: 1,
    });
  });

  afterEach(() => {
    cleanup();
    Object.defineProperty(window, 'matchMedia', { writable: true, value: origMatchMedia });
    vi.clearAllMocks();
  });

  it('renders mobile cards without a horizontal table below 768px', async () => {
    Object.defineProperty(window, 'matchMedia', {
      writable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: query.includes('max-width: 767px'),
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        addListener: vi.fn(),
        removeListener: vi.fn(),
      })),
    });

    render(
      <MemoryRouter initialEntries={['/tickets']}>
        <TicketsPage
          language="en"
          currentUser={{ id: 'u-1', username: 'alice', role: 'Operator' }}
          showToast={vi.fn()}
        />
      </MemoryRouter>,
    );

    const titleEl = await screen.findByText('Core uplink packet loss');
    const card = titleEl.closest('article')!;
    expect(screen.queryByRole('table')).toBeNull();
    expect(within(card).getByText('INC-2026-0042')).toBeTruthy();
    expect(within(card).getByText('In progress')).toBeTruthy();
    expect(within(card).getByText('alice · NetOps-Core')).toBeTruthy();
    expect(within(card).getByText('Incident · High')).toBeTruthy();
    expect(within(card).getByRole('button', { name: 'Open' })).toBeTruthy();
  });
});
