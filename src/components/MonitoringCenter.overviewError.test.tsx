import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useMonitoringStore } from '../store/monitoringStore';
import { MemoryRouter } from 'react-router-dom';
import MonitoringCenter, { MonitoringOverviewStatus, visibleCollectionAnomalies } from './MonitoringCenter';

it('retains only the first 20 effective anomalies from a legacy full response', () => {
  const rows = Array.from({ length: 30000 }, (_, id) => ({
    id, status: 'success', effective_status: id % 20 === 0 ? 'stale' : 'OK',
  }));
  expect(visibleCollectionAnomalies(rows).map(row => row.id)).toEqual(Array.from({ length: 20 }, (_, i) => i * 20));
  expect(visibleCollectionAnomalies([{ status: 'HEALTHY' }, { status: 'success' }, { status: 'failed' }])).toEqual([{ status: 'failed' }]);
});

describe('MonitoringOverviewStatus', () => {
  afterEach(() => cleanup());
  it('shows a safe permission error, retained-data timestamp, and retry action', () => {
    const onRetry = vi.fn();
    render(
      <MonitoringOverviewStatus
        hasData
        loading={false}
        error={{status: 403, message: 'You do not have permission to view the monitoring overview.', permissionDenied: true,}}
        updatedAt={new Date('2026-10-07T01:02:00.000Z')}
        language="en"
        onRetry={onRetry}
      />,
    );
    expect(screen.getByRole('alert').textContent).toContain('You do not have permission to view the monitoring overview.');
    expect(screen.getByRole('alert').textContent).toContain('Showing data last updated:');
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
  it('shows an explicit loading state before the first successful overview', () => {
    render( <MonitoringOverviewStatus hasData={false} loading error={null} updatedAt={null} language="en" onRetry={vi.fn()} />,);
    expect(screen.getByRole('status').textContent).toContain('Loading monitoring overview…');
  });
});


it('cancels collapsed collection reads and never presents a failed response as healthy', async () => {
  const read = vi.fn()
    .mockImplementationOnce(() => new Promise<Response>(() => {}))
    .mockResolvedValueOnce(new Response(JSON.stringify({ detail: 'Collection unavailable' }), { status: 503 }));
  vi.stubGlobal('fetch', read);
  useMonitoringStore.getState().setMonitorOverview({ collection_anomaly_devices: 1 });
  try {
    render(<MemoryRouter><MonitoringCenter language="en" devices={[]} isAuthenticated={false} showToast={vi.fn()} /></MemoryRouter>);
    const open = screen.getByText('Collection Integrity');
    fireEvent.click(open);
    fireEvent.click(open);
    expect(read).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByText('Collapse'));
    expect(read.mock.calls[0][1].signal.aborted).toBe(true);
    fireEvent.click(open);
    expect(await screen.findByText('Collection unavailable')).toBeTruthy();
    expect(screen.queryByText('No independent collection anomalies.')).toBeNull();
  } finally {
    cleanup();
    useMonitoringStore.getState().resetMonitoringState();
    vi.unstubAllGlobals();
  }
});
