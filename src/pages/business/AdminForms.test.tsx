import React from 'react';
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { ApiError } from '../../api/http';
import { businessApi } from './api';
import { useAdminSubmit } from './adminForms';
import BusinessOwnershipPage from './BusinessOwnershipPage';
import BusinessSettingsPage from './BusinessSettingsPage';
import CustomersPage from './CustomersPage';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const change = (field: HTMLElement, value: string) => fireEvent.change(field, { target: { value } });
const page = { total: 1, page: 1, page_size: 20 };
const customer = { id: 'c1', customer_code: 'EX', name: 'Example', status: 'active' as const };
const service = { id: 's1', name: 'Demo', service_code: 'WAN01', service_type: 'internet', status: 'active',
  assignment_id: 'v1', sales_user_id: 'sales1', sales_status: 'active', sales_name: 'Alice' };

function mockOwnership() {
  vi.spyOn(businessApi, 'salesOptions').mockResolvedValue({ items: [{ id: 'sales1', display_name: 'Alice' }] });
  return vi.spyOn(businessApi, 'services').mockResolvedValue({ ...page, items: [service] });
}

it('checks customer fields before saving and preserves the form for one retry on a duplicate code', async () => {
  const list = vi.spyOn(businessApi, 'customers').mockResolvedValue({ ...page, items: [customer] });
  const create = vi.spyOn(businessApi, 'createCustomer') .mockRejectedValueOnce(new ApiError(409, 'duplicate', { code: 'CUSTOMER_CODE_EXISTS' })) .mockResolvedValueOnce(customer);
  const toast = vi.fn();
  render(<CustomersPage language="en" showToast={toast} />);
  await screen.findByText('Example');
  fireEvent.click(screen.getByRole('button', { name: 'New customer' }));
  const dialog = within(screen.getByRole('dialog'));
  const save = dialog.getByRole('button', { name: 'Save' });
  fireEvent.click(save);
  expect(dialog.getByText('Code and name are required.')).toBeTruthy();
  expect(create).not.toHaveBeenCalled();
  change(dialog.getByLabelText('Code (required)'), ' EX ');
  change(dialog.getByLabelText('Name (required)'), ' Example ');
  fireEvent.click(save);
  fireEvent.click(save);
  expect(await dialog.findByText('Customer code exists.')).toBeTruthy();
  expect(create).toHaveBeenCalledTimes(1);
  expect(create).toHaveBeenCalledWith({ customer_code: 'EX', name: 'Example', contact_name: '', contact_phone: '' });
  change(dialog.getByLabelText('Code (required)'), 'EX2');
  fireEvent.click(save);
  await waitFor(() => expect(toast).toHaveBeenCalledWith('Customer saved', 'success'));
  expect(create).toHaveBeenLastCalledWith(expect.objectContaining({ customer_code: 'EX2', name: 'Example' }));
  expect(list).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('retains assignment version and reason, refreshes the list once on conflict and leaves the dialog open', async () => {
  const list = mockOwnership();
  const assign = vi.spyOn(businessApi, 'assign').mockRejectedValue(new ApiError(409, 'conflict', null, undefined, 'ASSIGNMENT_VERSION_CONFLICT'));
  const toast = vi.fn();
  render(<BusinessOwnershipPage language="zh" showToast={toast} />);
  fireEvent.click(await screen.findByRole('button', { name: '转交或解除 WAN01' }));
  const dialog = within(screen.getByRole('dialog'));
  const save = dialog.getByRole('button', { name: '保存' });
  change(dialog.getByLabelText('负责销售'), '');
  expect(save.hasAttribute('disabled')).toBe(true);
  change(dialog.getByLabelText('原因（必填）'), ' 解除归属 ');
  fireEvent.click(save);
  expect(await dialog.findByText('负责人已被其他人修改，已刷新，请重新操作。')).toBeTruthy();
  expect(assign).toHaveBeenCalledWith('s1', { sales_user_id: null, expected_assignment_id: 'v1', reason: '解除归属' });
  expect(list).toHaveBeenCalledTimes(2);
  expect((dialog.getByLabelText('原因（必填）') as HTMLTextAreaElement).value).toBe(' 解除归属 ');
  expect(toast).not.toHaveBeenCalled();
});

it('preserves source details on failure and resets only the reference after a successful registration', async () => {
  mockOwnership();
  vi.spyOn(businessApi, 'assignmentHistory').mockResolvedValue({ items: [] });
  vi.spyOn(businessApi, 'serviceChanges').mockResolvedValue({ items: [] });
  const sources = vi.spyOn(businessApi, 'evidenceSources').mockResolvedValue({ items: [] });
  const register = vi.spyOn(businessApi, 'addEvidenceSource').mockRejectedValueOnce(new ApiError(400, 'Invalid source')).mockResolvedValueOnce({});
  render(<BusinessOwnershipPage language="en" showToast={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: 'History & sources' }));
  const dialog = within(screen.getByRole('dialog'));
  const ref = await dialog.findByLabelText('Source ID') as HTMLInputElement;
  const submit = dialog.getByRole('button', { name: 'Register' });
  change(dialog.getByLabelText('Kind'), 'nqa');
  change(ref, ' NQA1 ');
  fireEvent.click(submit);
  expect(await dialog.findByText('Invalid source')).toBeTruthy();
  expect(ref.value).toBe(' NQA1 ');
  fireEvent.click(submit);
  await waitFor(() => expect(ref.value).toBe(''));
  expect(dialog.getByDisplayValue('NQA')).toBeTruthy();
  expect(register.mock.calls[0]).toEqual(register.mock.calls[1]);
  expect(sources).toHaveBeenCalledTimes(2);
  expect(dialog.queryByRole('alert')).toBeNull();
});

it('keeps the template, selected groups and due time after a rejected publication', async () => {
  vi.spyOn(businessApi, 'settings').mockResolvedValue({ enabled: false });
  vi.spyOn(businessApi, 'templates').mockResolvedValue({ items: [] });
  vi.spyOn(businessApi, 'groups').mockResolvedValue({ items: [{ id: 'g1', name: 'Group A', member_count: 1 }] });
  const publish = vi.spyOn(businessApi, 'publishTemplate').mockRejectedValue(new ApiError(422, 'bad group', { code: 'TEMPLATE_GROUP' }));
  render(<BusinessSettingsPage language="en" showToast={vi.fn()} />);
  fireEvent.click((await screen.findAllByRole('button', { name: 'Configure & publish' }))[0]);
  const dialog = within(screen.getByRole('dialog'));
  for (const group of dialog.getAllByLabelText('Group')) change(group, 'g1');
  change(dialog.getAllByLabelText('Due (min)')[0], '45');
  fireEvent.click(dialog.getByRole('button', { name: 'Publish' }));
  expect(await dialog.findByText('Each group needs at least one active member.')).toBeTruthy();
  expect(publish.mock.calls[0][0].steps.map(step => step.group_id)).toEqual(['g1', 'g1', 'g1']);
  expect(publish.mock.calls[0][0].steps[0].due_minutes).toBe(45);
  expect(dialog.getByDisplayValue('45')).toBeTruthy();
  expect(dialog.getAllByDisplayValue(/Group A/)).toHaveLength(3);
});

it('does not submit the immutable customer code when editing a status', async () => {
  vi.spyOn(businessApi, 'customers').mockResolvedValue({ ...page, items: [customer] });
  const update = vi.spyOn(businessApi, 'updateCustomer').mockResolvedValue({ ...customer, status: 'inactive' });
  const toast = vi.fn();
  render(<CustomersPage language="zh" showToast={toast} />);
  fireEvent.click(await screen.findByRole('button', { name: '编辑 Example' }));
  const dialog = within(screen.getByRole('dialog'));
  expect(dialog.getByLabelText('客户编码（必填）').hasAttribute('disabled')).toBe(true);
  change(dialog.getByLabelText('状态'), 'inactive');
  change(dialog.getByLabelText('联系人'), ' 张三 ');
  fireEvent.click(dialog.getByRole('button', { name: '保存' }));
  await waitFor(() => expect(toast).toHaveBeenCalledWith('客户已保存', 'success'));
  expect(update).toHaveBeenCalledWith('c1', { name: 'Example', contact_name: '张三', contact_phone: '', status: 'inactive' });
});

it('blocks same-turn reentry before the disabled button renders, then unlocks after an exception', async () => {
  const save = vi.fn<() => Promise<void>>().mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(undefined);
  const { result } = renderHook(() => useAdminSubmit(false, save, () => undefined));
  await act(async () => { await Promise.all([result.current.submit(), result.current.submit()]); });
  expect(save).toHaveBeenCalledTimes(1);
  expect(result.current.error).toBe('Error: offline');
  expect(result.current.busy).toBe(false);
  await act(() => result.current.submit());
  expect(save).toHaveBeenCalledTimes(2);
  expect(result.current.error).toBe('');
});

it('surfaces salesOptions and serviceChanges errors and hides pagination during errors', async () => {
  vi.spyOn(businessApi, 'salesOptions').mockRejectedValue(new Error('sales down'));
  const svcList = vi.spyOn(businessApi, 'services').mockRejectedValueOnce(new Error('list down')).mockResolvedValueOnce({ ...page, items: [service] });
  vi.spyOn(businessApi, 'assignmentHistory').mockResolvedValue({ items: [] });
  vi.spyOn(businessApi, 'evidenceSources').mockResolvedValue({ items: [] });
  const changesSpy = vi.spyOn(businessApi, 'serviceChanges').mockRejectedValueOnce(new Error('changes down')).mockResolvedValueOnce({ items: [] });

  render(<BusinessOwnershipPage language="en" showToast={vi.fn()} />);
  expect(await screen.findByText(/Failed to load sales accounts: sales down/)).toBeTruthy();
  expect(screen.queryByRole('navigation')).toBeNull();
  fireEvent.click(within(screen.getByText('Could not load').closest('[role="alert"]')!).getByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(svcList).toHaveBeenCalledTimes(2));

  fireEvent.click(await screen.findByRole('button', { name: 'History & sources' }));
  const dialog = within(screen.getByRole('dialog'));
  expect(await dialog.findByText(/Failed to load change history: changes down/)).toBeTruthy();
  fireEvent.click(dialog.getByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(changesSpy).toHaveBeenCalledTimes(2));
  expect(dialog.queryByText(/Failed to load change history/)).toBeNull();
});

it('steps back from an empty page > 1 after assigning the last row', async () => {
  vi.spyOn(businessApi, 'salesOptions').mockResolvedValue({ items: [{ id: 'sales1', display_name: 'Alice' }] });
  const servicesSpy = vi.spyOn(businessApi, 'services').mockImplementation(async ({ page: reqPage = 1 }) => {
    if (reqPage === 1 && servicesSpy.mock.calls.length === 1) {
      return { items: [service], total: 21, page: 1, page_size: 20 };
    }
    if (reqPage === 2 && servicesSpy.mock.calls.length === 2) {
      return { items: [{ ...service, id: 's2', service_code: 'WAN02' }], total: 21, page: 2, page_size: 20 };
    }
    if (reqPage === 2) {
      return { items: [], total: 20, page: 2, page_size: 20 };
    }
    return { items: [service], total: 20, page: 1, page_size: 20 };
  });
  vi.spyOn(businessApi, 'assign').mockResolvedValue({});

  render(<BusinessOwnershipPage language="en" showToast={vi.fn()} />);
  await screen.findByText('WAN01');
  fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
  await screen.findByText('WAN02');
  fireEvent.click(screen.getByRole('button', { name: 'Transfer / clear' }));
  const dialog = within(await screen.findByRole('dialog'));
  change(dialog.getByLabelText('Sales owner'), '');
  change(dialog.getByLabelText('Reason (required)'), 'Clear last row');
  fireEvent.click(dialog.getByRole('button', { name: 'Save' }));
  expect(await screen.findByText('WAN01')).toBeTruthy();
  expect(servicesSpy.mock.calls.some(([args]) => args.page === 1)).toBe(true);
});

it('reloads settings in finally on partial quickPublishAndEnable failure and surfaces /api/users errors in group manager', async () => {
  const settingsSpy = vi.spyOn(businessApi, 'settings').mockResolvedValue({ enabled: false });
  const tplSpy = vi.spyOn(businessApi, 'templates').mockResolvedValue({ items: [] });
  vi.spyOn(businessApi, 'groups').mockResolvedValue({ items: [{ id: 'g1', name: 'Group A', member_count: 1 }] });
  vi.spyOn(businessApi, 'publishTemplate')
    .mockResolvedValueOnce({ version: 1 })
    .mockRejectedValueOnce(new ApiError(500, 'second failed'));
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url === '/api/users') return new Response(JSON.stringify({ detail: 'users down' }), { status: 500, headers: { 'Content-Type': 'application/json' } });
    if (url.includes('/members')) return new Response(JSON.stringify([]), { status: 200, headers: { 'Content-Type': 'application/json' } });
    return new Response(JSON.stringify({}), { status: 200, headers: { 'Content-Type': 'application/json' } });
  });
  vi.stubGlobal('fetch', fetchMock);
  try {
    render(<BusinessSettingsPage language="en" showToast={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Quick publish & enable' }));
    await waitFor(() => expect(settingsSpy.mock.calls.length).toBeGreaterThanOrEqual(2));
    expect(tplSpy.mock.calls.length).toBeGreaterThanOrEqual(2);

    fireEvent.click(screen.getByRole('button', { name: 'Manage groups' }));
    const dialog = within(await screen.findByRole('dialog'));
    expect(await dialog.findByText(/Failed to load users: users down/)).toBeTruthy();
  } finally {
    vi.unstubAllGlobals();
  }
});

