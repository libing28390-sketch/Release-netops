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

