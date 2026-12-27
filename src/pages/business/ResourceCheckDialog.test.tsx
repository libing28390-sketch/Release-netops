import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { businessApi } from './api';
import ResourceCheckDialog, { EMPTY_CHECK_FORM, validateCheckForm } from './ResourceCheckDialog';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it('validates dates as calendar days and checks the rounded bps sent to the API', () => {
  const form = { ...EMPTY_CHECK_FORM, customer_name: 'Example', a_name: 'A', z_name: 'Z', date: '2000-02-29' };
  expect(validateCheckForm({ ...form, down: '0.000001', up: '400000' }, false)).toEqual({});
  expect(validateCheckForm({ ...form, date: '0001-01-01' }, false)).toEqual({});
  for (const date of ['1900-02-29', '2026-04-31', '0000-01-01', '2026-13-30']) {
    expect(validateCheckForm({ ...form, date }, false).date).toBe('Enter a valid calendar date');
  }
  expect(validateCheckForm({ ...form, date: '11/4', down: '', up: '400001' }, false)).toEqual({ date: 'Use YYYY-MM-DD', down: 'Required', up: 'Use 1 bps to 400,000 Mbps', });
  expect(validateCheckForm({ ...form, down: '0.0000001', up: 'Infinity' }, false)).toMatchObject({ down: expect.any(String), up: expect.any(String), });
});

it('focuses the first error in display order, clears corrected messages, and drops a hidden Z end', async () => {
  vi.spyOn(businessApi, 'customers').mockRejectedValue(new Error('unavailable'));
  const submit = vi.spyOn(businessApi, 'createCheck').mockResolvedValue({ id: 'r1', request_number: 'RC-1' });
  const created = vi.fn();
  render(<ResourceCheckDialog language="zh" onClose={vi.fn()} onCreated={created} />);
  expect(await screen.findByText(/客户档案加载失败/)).toBeTruthy();
  const send = screen.getByRole('button', { name: '提交核查' });
  const customer = screen.getByLabelText(/客户名称/);
  const date = screen.getByLabelText(/期望开通日期/);
  fireEvent.click(send);
  expect(document.activeElement).toBe(customer);
  expect(customer.getAttribute('aria-invalid')).toBe('true');
  fireEvent.change(customer, { target: { value: ' 客户甲 ' } });
  expect(customer.hasAttribute('aria-invalid')).toBe(false);
  fireEvent.change(date, { target: { value: '2026-02-29' } });
  fireEvent.click(send);
  expect(document.activeElement).toBe(date);
  expect(document.getElementById(date.getAttribute('aria-describedby')!)?.textContent).toBe('请输入有效的日历日期');
  expect(submit).not.toHaveBeenCalled();
  fireEvent.change(date, { target: { value: '2028-02-29' } });
  expect(screen.queryByText('请输入有效的日历日期')).toBeNull();
  fireEvent.change(screen.getByLabelText(/A 端名称/), { target: { value: 'A' } });
  fireEvent.change(screen.getByLabelText(/业务类型/), { target: { value: 'internet' } });
  expect(screen.queryByLabelText(/Z 端名称/)).toBeNull();
  expect(screen.queryByRole('alert')).toBeNull();
  fireEvent.click(send);
  await waitFor(() => expect(created).toHaveBeenCalledWith('r1', 'RC-1'));
  expect(submit).toHaveBeenCalledWith(expect.objectContaining({
    business_type: 'internet', customer_name: '客户甲', customer_id: null, endpoint_z: null,
    expected_activation_date: '2028-02-29', bandwidth_down_bps: 100_000_000,
  }), expect.any(String));
});

it('keeps both endpoints and reuses the idempotency key after a failed submission', async () => {
  vi.spyOn(businessApi, 'customers').mockResolvedValue({ items: [], page: 1, page_size: 100, total: 0 });
  const submit = vi.spyOn(businessApi, 'createCheck') .mockRejectedValueOnce(new Error('retry me')) .mockResolvedValueOnce({ id: 'r2', request_number: 'RC-2' });
  const created = vi.fn();
  render(<ResourceCheckDialog language="en" onClose={vi.fn()} onCreated={created} />);
  for (const [label, value] of [['Customer', 'Test'], ['Expected date', '2026-12-28'], ['A end', 'Site A'], ['Z end', 'Site Z']]) {
    fireEvent.change(screen.getByLabelText(label + ' (required)'), { target: { value } });
  }
  const send = screen.getByRole('button', { name: 'Submit' });
  fireEvent.click(send);
  fireEvent.click(send);
  expect(await screen.findByText(/retry me/)).toBeTruthy();
  expect(submit).toHaveBeenCalledTimes(1);
  fireEvent.click(send);
  await waitFor(() => expect(created).toHaveBeenCalledWith('r2', 'RC-2'));
  expect(submit.mock.calls[0]).toEqual(submit.mock.calls[1]);
  expect(submit.mock.calls[0][0]).toMatchObject({ endpoint_a: { name: 'Site A' }, endpoint_z: { name: 'Site Z' } });
});

it('shows truncation hint when total > loaded customers and aborts customer lookup on unmount', async () => {
  let capturedSignal: AbortSignal | undefined;
  vi.spyOn(businessApi, 'customers').mockImplementation(async (_params, signal) => {
    capturedSignal = signal;
    return { items: [{ id: 'c1', customer_code: 'C1', name: 'Corp One', status: 'active' }], page: 1, page_size: 100, total: 150 };
  });
  const view = render(<ResourceCheckDialog language="en" onClose={vi.fn()} onCreated={vi.fn()} />);
  expect(await screen.findByText(/Loaded first 1 of 150 customers/)).toBeTruthy();
  view.unmount();
  expect(capturedSignal?.aborted).toBe(true);
});

