import React, { type ComponentProps } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { ChangeOrderList } from './ChangeOrderList';
import type { ChangeOrder } from '../types';

type ChangeOrderListProps = ComponentProps<typeof ChangeOrderList>;

const createProps = (overrides: Partial<ChangeOrderListProps> = {}) => ({
  language: 'en',
  orders: [],
  total: 0,
  loading: false,
  loadError: null,
  page: 1,
  pageSize: 10,
  setPage: vi.fn(),
  setPageSize: vi.fn(),
  search: '',
  setSearch: vi.fn(),
  statusFilter: '',
  setStatusFilter: vi.fn(),
  priorityFilter: '',
  setPriorityFilter: vi.fn(),
  bookmarkFilter: false,
  setBookmarkFilter: vi.fn(),
  showAdvancedSearch: false,
  setShowAdvancedSearch: vi.fn(),
  requesterFilter: '',
  setRequesterFilter: vi.fn(),
  assigneeFilter: '',
  setAssigneeFilter: vi.fn(),
  orderTypeFilter: '',
  setOrderTypeFilter: vi.fn(),
  createdFrom: '',
  setCreatedFrom: vi.fn(),
  createdTo: '',
  setCreatedTo: vi.fn(),
  completedFrom: '',
  setCompletedFrom: vi.fn(),
  completedTo: '',
  setCompletedTo: vi.fn(),
  scheduledFrom: '',
  setScheduledFrom: vi.fn(),
  scheduledTo: '',
  setScheduledTo: vi.fn(),
  viewTab: 'all',
  myTodoSubTab: 'review',
  setMyTodoSubTab: vi.fn(),
  users: [],
  currentUser: { id: 'operator-1', username: 'operator', role: 'Operator' },
  bookmarkedIds: new Set<string>(),
  advancedFilterCount: 0,
  fetchOrders: vi.fn(),
  fetchSummary: vi.fn(),
  fetchBookmarks: vi.fn(),
  openDetail: vi.fn(),
  openEdit: vi.fn(),
  handleDelete: vi.fn(),
  summary: null,
  FEATURE_TODO_SUBTABS: false,
  DEFAULT_PAGE_SIZE: 10,
  ...overrides,
} satisfies ChangeOrderListProps);

describe('ChangeOrderList feedback and controls', () => {
  afterEach(() => cleanup());
  it('shows permission failure instead of an empty queue and retries the current query', () => {
    const props = createProps({ loadError: 'permission' });
    render(<ChangeOrderList {...props} />);
    expect(screen.getByRole('alert').textContent).toContain('not authorized to view change orders');
    expect(screen.queryByText('No change orders')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(props.fetchOrders).toHaveBeenCalledTimes(1);
  });
  it('provides accessible names for the queue search and bookmark toggle', () => {
    const props = createProps();
    render(<ChangeOrderList {...props} />);
    expect(screen.getByRole('searchbox', { name: 'Search order number or title' })).toBeTruthy();
    const bookmarkFilter = screen.getByRole('button', { name: 'Show bookmarked change orders' });
    expect(bookmarkFilter.getAttribute('aria-pressed')).toBe('false');
    fireEvent.click(bookmarkFilter);
    expect(props.setBookmarkFilter).toHaveBeenCalledWith(true);
    expect(props.setPage).toHaveBeenCalledWith(1);
  });
  it('renders 10 separate columns and shows the responsible reviewer with order details', () => {
    const order: ChangeOrder = {
      id: 'order-1',
      order_number: 'CO-1',
      title: 'Core switch change',
      description: '',
      order_type: 'config_change',
      priority: 'medium',
      status: 'initial_review',
      requester_id: 'requester-id',
      requester_username: 'requester',
      assigned_initial_reviewer_id: 'reviewer-id',
      assigned_initial_reviewer_username: 'reviewer',
      assigned_final_approver_id: '',
      assigned_final_approver_username: '',
      initial_reviewer_id: '',
      initial_reviewer_username: '',
      final_approver_id: '',
      final_approver_username: '',
      approver_id: '',
      approver_username: '',
      target_devices: [],
      commands: [],
      rollback_plan: '',
      risk_level: 'low',
      scheduled_start: '',
      scheduled_end: '',
      actual_start: '',
      actual_end: '',
      result_summary: '',
      result_detail: {},
      rejected_reason: '',
      created_at: '2026-10-24T08:00:00Z',
      updated_at: '2026-10-24T08:00:00Z',
    };
    const props = createProps({ orders: [order], total: 1, summary: { total: 1, by_status: { initial_review: 1 }, by_priority: {}, by_type: {} }, });
    render(<ChangeOrderList {...props} />);
    const table = screen.getByRole('table');
    const headers = screen.getAllByRole('columnheader');
    expect(headers.map((h) => h.textContent?.trim())).toEqual([
      'Order #', 'Title', 'Type', 'Priority', 'Status', 'Current handling', 'Requester', 'Change window', 'Created', 'Actions',
    ]);
    const dataRow = within(table).getAllByRole('row')[1];
    const cells = within(dataRow).getAllByRole('cell');
    expect(cells).toHaveLength(10);
    expect(cells[0].textContent).toContain('CO-1');
    expect(cells[1].textContent).toContain('Core switch change');
    expect(cells[2].textContent).toContain('Config Change');
    expect(cells[3].textContent).toContain('Medium');
    expect(cells[4].textContent).toContain('Initial Review');
    expect(cells[5].textContent).toContain('reviewer');
    expect(cells[5].textContent).toContain('Pending initial review');
    expect(cells[6].textContent?.trim()).toBe('requester');
    expect(cells[7].textContent?.trim()).toBe('—');
    expect(cells[8].querySelector('time')?.getAttribute('datetime')).toBe('2026-10-24T08:00:00Z');
    expect(headers[9].className).toContain('text-right');
    expect(cells[9].className).toContain('text-right');
    expect(screen.getByLabelText('Change order summary')).toBeTruthy();
  });
  it('renders Chinese 10-column headers accurately', () => {
    const order: ChangeOrder = {
      id: 'order-zh',
      order_number: 'CO-ZH',
      title: '核心交换机变更',
      description: '',
      order_type: 'config_change',
      priority: 'high',
      status: 'approved',
      requester_id: 'req-1',
      requester_username: 'alice',
      assigned_initial_reviewer_id: '',
      assigned_initial_reviewer_username: '',
      assigned_final_approver_id: '',
      assigned_final_approver_username: '',
      initial_reviewer_id: '',
      initial_reviewer_username: '',
      final_approver_id: '',
      final_approver_username: '',
      approver_id: '',
      approver_username: '',
      target_devices: [],
      commands: [],
      rollback_plan: '',
      risk_level: 'low',
      scheduled_start: '',
      scheduled_end: '',
      actual_start: '',
      actual_end: '',
      result_summary: '',
      result_detail: {},
      rejected_reason: '',
      created_at: '2026-10-24T08:00:00Z',
      updated_at: '2026-10-24T08:00:00Z',
    };
    render(<ChangeOrderList {...createProps({ language: 'zh', orders: [order], total: 1 })} />);
    expect(screen.getAllByRole('columnheader').map((h) => h.textContent?.trim())).toEqual([
      '工单号', '标题', '类型', '优先级', '状态', '当前处理', '申请人', '实施窗口', '创建时间', '操作',
    ]);
  });
  it('shows delete button only for Administrators on draft/cancelled orders', () => {
    const draftOrder: ChangeOrder = {
      id: 'order-draft',
      order_number: 'CO-DRAFT',
      title: 'Draft order',
      description: '',
      order_type: 'config_change',
      priority: 'low',
      status: 'draft',
      requester_id: 'op-1',
      requester_username: 'operator',
      assigned_initial_reviewer_id: '',
      assigned_initial_reviewer_username: '',
      assigned_final_approver_id: '',
      assigned_final_approver_username: '',
      initial_reviewer_id: '',
      initial_reviewer_username: '',
      final_approver_id: '',
      final_approver_username: '',
      approver_id: '',
      approver_username: '',
      target_devices: [],
      commands: [],
      rollback_plan: '',
      risk_level: 'low',
      scheduled_start: '',
      scheduled_end: '',
      actual_start: '',
      actual_end: '',
      result_summary: '',
      result_detail: {},
      rejected_reason: '',
      created_at: '2026-10-24T08:00:00Z',
      updated_at: '2026-10-24T08:00:00Z',
    };
    const { unmount } = render(<ChangeOrderList {...createProps({ orders: [draftOrder], total: 1, currentUser: { id: 'op-1', username: 'operator', role: 'Operator' } })} />);
    expect(screen.queryByRole('button', { name: 'Delete change order CO-DRAFT' })).toBeNull();
    unmount();
    render(<ChangeOrderList {...createProps({ orders: [draftOrder], total: 1, currentUser: { id: 'admin-1', username: 'admin', role: 'Administrator' } })} />);
    expect(screen.getByRole('button', { name: 'Delete change order CO-DRAFT' })).toBeTruthy();
  });
  it('shows expired window badge for past approved orders and clickable reconciled summary pills', async () => {
    const expiredApproved: ChangeOrder = {
      id: 'order-exp',
      order_number: 'CO-EXP',
      title: 'Expired approved',
      description: '',
      order_type: 'config_change',
      priority: 'high',
      status: 'approved',
      requester_id: 'req-1',
      requester_username: 'req',
      assigned_initial_reviewer_id: '',
      assigned_initial_reviewer_username: '',
      assigned_final_approver_id: '',
      assigned_final_approver_username: '',
      initial_reviewer_id: '',
      initial_reviewer_username: '',
      final_approver_id: '',
      final_approver_username: '',
      approver_id: '',
      approver_username: '',
      target_devices: [],
      commands: [],
      rollback_plan: '',
      risk_level: 'low',
      scheduled_start: '2020-01-01 08:00',
      scheduled_end: '2020-01-01 09:00',
      actual_start: '',
      actual_end: '',
      result_summary: '',
      result_detail: {},
      rejected_reason: '',
      created_at: '2020-01-01T00:00:00Z',
      updated_at: '2020-01-01T00:00:00Z',
    };
    const setStatusFilter = vi.fn();
    const onCopyOrder = vi.fn();
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true,
      json: async () => ({ success: true, data: [expiredApproved], total: 1 }),
    } as Response);
    try {
      render(
        <ChangeOrderList
          {...createProps({
            orders: [expiredApproved],
            total: 1,
            setStatusFilter,
            onCopyOrder,
            summary: { total: 6, by_status: { initial_review: 1, approved: 1, implementing: 1, completed: 1, failed: 1, draft: 1 }, by_priority: {}, by_type: {} },
          })}
        />,
      );
      expect(screen.getByText('Expired')).toBeTruthy();
      expect(screen.getByText('Window expired')).toBeTruthy();
      const copyBtn = screen.getByRole('button', { name: 'Copy & resubmit CO-EXP' });
      fireEvent.click(copyBtn);
      expect(onCopyOrder).toHaveBeenCalledWith(expiredApproved);
      const summaryBar = within(screen.getByLabelText('Change order summary'));
      const approvedPill = summaryBar.getByRole('button', { name: /Approved/i });
      fireEvent.click(approvedPill);
      expect(setStatusFilter).toHaveBeenCalledWith('approved');
      expect(summaryBar.getByRole('button', { name: /Failed \/ Rollback/i })).toBeTruthy();
      fireEvent.click(screen.getByRole('button', { name: 'Export table' }));
      await waitFor(() => expect(fetchMock).toHaveBeenCalled());
      expect(String(fetchMock.mock.calls[0][0])).toContain('mode=summary');
    } finally {
      fetchMock.mockRestore();
    }
  });
  it('hides status filter on my_drafts and narrows options on group_todo and my_todo', () => {
    const { unmount } = render(<ChangeOrderList {...createProps({ viewTab: 'my_drafts' })} />);
    expect(screen.queryByRole('combobox', { name: 'Filter change orders by status' })).toBeNull();
    unmount();
    const g = render(<ChangeOrderList {...createProps({ viewTab: 'group_todo' })} />);
    const groupSelect = screen.getByRole('combobox', { name: 'Filter change orders by status' }) as HTMLSelectElement;
    expect(Array.from(groupSelect.options).map((o) => o.value)).toEqual(['', 'initial_review', 'final_review']);
    g.unmount();
    render(<ChangeOrderList {...createProps({ viewTab: 'my_todo' })} />);
    const todoSelect = screen.getByRole('combobox', { name: 'Filter change orders by status' }) as HTMLSelectElement;
    const todoVals = Array.from(todoSelect.options).map((o) => o.value);
    expect(todoVals).not.toContain('completed');
    expect(todoVals).not.toContain('rolled_back');
    expect(todoVals).not.toContain('cancelled');
  });
  it('renders a mobile card list without a table on narrow viewports (<768px)', () => {
    const originalMatchMedia = window.matchMedia;
    const listeners = new Set<() => void>();
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: query.includes('max-width: 767px'),
      media: query,
      onchange: null,
      addEventListener: (_event: string, cb: () => void) => listeners.add(cb),
      removeEventListener: (_event: string, cb: () => void) => listeners.delete(cb),
      addListener: (cb: () => void) => listeners.add(cb),
      removeListener: (cb: () => void) => listeners.delete(cb),
      dispatchEvent: () => true,
    }));
    const mobileOrder: ChangeOrder = {
      id: 'order-mob',
      order_number: 'CO-MOB',
      title: 'Edge switch ACL update',
      description: '',
      order_type: 'config_change',
      priority: 'high',
      status: 'approved',
      requester_id: 'req-1',
      requester_username: 'alice',
      assigned_initial_reviewer_id: '',
      assigned_initial_reviewer_username: '',
      assigned_final_approver_id: '',
      assigned_final_approver_username: '',
      initial_reviewer_id: '',
      initial_reviewer_username: '',
      final_approver_id: '',
      final_approver_username: '',
      approver_id: '',
      approver_username: '',
      target_devices: [],
      commands: [],
      rollback_plan: '',
      risk_level: 'low',
      scheduled_start: '2020-01-01 08:00',
      scheduled_end: '2020-01-01 09:00',
      actual_start: '',
      actual_end: '',
      result_summary: '',
      result_detail: {},
      rejected_reason: '',
      created_at: '2020-01-01T00:00:00Z',
      updated_at: '2020-01-01T00:00:00Z',
    };
    const openDetail = vi.fn();
    const onCopyOrder = vi.fn();
    try {
      const { unmount } = render(
        <ChangeOrderList
          {...createProps({
            orders: [mobileOrder],
            total: 1,
            openDetail,
            onCopyOrder,
            currentUser: { id: 'op-1', username: 'operator', role: 'Operator' },
          })}
        />,
      );
      expect(screen.queryByRole('table')).toBeNull();
      const cardList = screen.getByTestId('change-order-mobile-list');
      expect(cardList.textContent).toContain('CO-MOB');
      expect(cardList.textContent).toContain('Edge switch ACL update');
      expect(cardList.textContent).toContain('Config Change');
      expect(cardList.textContent).toContain('Approved');
      expect(cardList.textContent).toContain('Window expired');
      expect(cardList.textContent).toContain('alice');
      const priorityBadge = within(cardList).getByTestId('priority-badge');
      expect(priorityBadge.textContent?.trim()).toBe('High');
      expect(priorityBadge.querySelector('svg')).toBeNull();
      fireEvent.click(within(cardList).getByRole('button', { name: 'View change order CO-MOB' }));
      expect(openDetail).toHaveBeenCalledWith(mobileOrder);
      fireEvent.click(within(cardList).getByRole('button', { name: 'Copy & resubmit CO-MOB' }));
      expect(onCopyOrder).toHaveBeenCalledWith(mobileOrder);
      expect(within(cardList).queryByRole('button', { name: 'Delete change order CO-MOB' })).toBeNull();
      unmount();

      render(
        <ChangeOrderList
          {...createProps({
            orders: [{ ...mobileOrder, id: 'order-mob-draft', order_number: 'CO-MOB-D', status: 'draft' }],
            total: 1,
            currentUser: { id: 'admin-1', username: 'admin', role: 'Administrator' },
          })}
        />,
      );
      expect(screen.getByRole('button', { name: 'Delete change order CO-MOB-D' })).toBeTruthy();
    } finally {
      window.matchMedia = originalMatchMedia;
    }
  });
});

