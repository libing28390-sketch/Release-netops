import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import HomePage from './HomePage';

const assetSummary = {
  total: 7,
  by_type: { network_device: 3, server: 1 },
  by_online_status: { online: 3, offline: 1 },
  by_platform: { huawei_vrp: 2, h3c_comware: 1, unknown: 1 },
};

const criticalAlerts = {
  items: [],
  total: 5,
  page: 1,
  page_size: 1,
  status_counts: { open: 5 },
};

describe('HomePage dashboard metrics', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const payload = String(input).startsWith('/api/alerts?') ? criticalAlerts : assetSummary;
      return Promise.resolve({
        ok: true,
        status: 200,
        json: vi.fn().mockResolvedValue(payload),
      });
    }));
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('uses the asset inventory and alert list as metric sources and links the critical count to its matching filter', async () => {
    const navigate = vi.fn();
    render(
      <HomePage
        language="zh"
        navigate={navigate}
        isAuthenticated
        autoRefreshEnabled={false}
        jobs={[]}
        notifications={[{ id: 'unread-notification', severity: 'critical', read: false } as any]}
        hostResources={null}
        userCount={0}
      />,
    );

    await waitFor(() => expect(screen.getByText('75.00%')).toBeTruthy());

    expect(screen.getByText('3 / 4')).toBeTruthy();
    const alertCard = await screen.findByRole('button', { name: /严重告警/ });
    expect(alertCard.textContent).toContain('5');
    fireEvent.click(alertCard);
    expect(navigate).toHaveBeenCalledWith('/alerts/desk?status=open&severity=critical');

    expect(fetch).toHaveBeenCalledWith(
      '/api/assets/summary',
      expect.objectContaining({ headers: expect.any(Object) }),
    );
    const alertRequest = vi.mocked(fetch).mock.calls.find(([input]) => String(input).startsWith('/api/alerts?'));
    expect(alertRequest).toBeTruthy();
    const alertParams = new URL(String(alertRequest?.[0]), window.location.origin).searchParams;
    expect(alertParams.get('status')).toBe('open');
    expect(alertParams.get('severity')).toBe('critical');
  });
});
