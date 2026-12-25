import { fireEvent, render } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { fmtFullTime, formatSampleTime, MonitoringTimeControls, NETWORK_RANGES, SERVER_RANGES } from './MonitoringTimeControls';

it('keeps the server-only month and dashboard slot without changing refresh controls', () => {
  const props = { rangeHours: 24, setRangeHours: vi.fn(), autoRefresh: true, setAutoRefresh: vi.fn(), refreshing: false, onRefresh: vi.fn(), zh: false, };
  const view = render(<MonitoringTimeControls {...props} ranges={NETWORK_RANGES} />);
  const labels = () => view.getAllByRole('button').map(button => button.textContent);
  expect(labels()).toEqual(['1h', '6h', '24h', '7d', '30s', 'Refresh']);
  fireEvent.click(view.getByText('7d'));
  fireEvent.click(view.getByText('30s'));
  fireEvent.click(view.getByText('Refresh'));
  expect(props.setRangeHours).toHaveBeenCalledWith(168);
  expect(props.setAutoRefresh).toHaveBeenCalledWith(false);
  expect(props.onRefresh).toHaveBeenCalledTimes(1);
  view.rerender( <MonitoringTimeControls {...props} ranges={SERVER_RANGES} autoRefresh={false} refreshing zh> <a href="/monitor/grafana">Grafana</a> </MonitoringTimeControls>,);
  expect(labels()).toEqual(['1h', '6h', '24h', '7d', '30d', 'OFF', '刷新']);
  expect(view.getByRole('link').nextElementSibling).toBe(view.getByRole('button', { name: '刷新' }));
  fireEvent.click(view.getByRole('button', { name: '刷新' }));
  expect(props.onRefresh).toHaveBeenCalledTimes(1);
  fireEvent.click(view.getByText('30d'));
  expect(props.setRangeHours).toHaveBeenLastCalledWith(720);
});

it('keeps local sample time, coarse ticks, precise tooltips and invalid timestamps distinct', () => {
  const ts = '2026-02-04T03:07:09';
  expect(SERVER_RANGES.map(({ h }) => formatSampleTime(ts, h))).toEqual(['03:07', '03:07', '03:07', '02-04 03:00', '02-04']);
  expect(fmtFullTime(ts)).toBe('2026-02-04 03:07:09');
  expect(fmtFullTime(ts, 'minute')).toBe('2026-02-04 03:07');
  expect(formatSampleTime('unknown', 1)).toBe('unknown');
  expect(fmtFullTime()).toBe('');
});

