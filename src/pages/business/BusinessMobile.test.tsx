import React from 'react';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { stubFetchRoutes, jsonResponse } from '../../test/http';
import { businessApi } from './api';
import BusinessPortal from './BusinessPortal';
import WorkbenchPage from './WorkbenchPage';
import RequestListPage from './RequestListPage';
import BusinessOwnershipPage from './BusinessOwnershipPage';
import CustomersPage from './CustomersPage';
import BusinessSettingsPage from './BusinessSettingsPage';
import MyServicesPage from './MyServicesPage';
import RequestDetailDialog from './RequestDetailDialog';

const reply = (body: unknown, status = 200) => jsonResponse(body, status);

function mockMobileMatchMedia(matches = true) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value: vi.fn((query: string) => ({
      matches: query === '(max-width: 767px)' ? matches : false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
}

describe('business pages mobile (<768px)', () => {
  const initialUrl = window.location.href;
  const origMatchMedia = window.matchMedia;

  beforeEach(() => {
    mockMobileMatchMedia(true);
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    window.history.replaceState(null, '', initialUrl);
    Object.defineProperty(window, 'matchMedia', {
      writable: true,
      configurable: true,
      value: origMatchMedia,
    });
  });

  it('BusinessPortal renders horizontally scrollable non-wrapping nav pills with 44px touch targets', () => {
    stubFetchRoutes((url) => url.includes('/workbench/summary')
      ? reply({ pending_for_me: 0, open_checks: 0, open_activations: 0, my_services: 0, abnormal_services: 0 })
      : reply({ items: [], total: 0, page: 1, page_size: 20 }));

    render(<BusinessPortal session={{ username: 'alice', role_profile: 'Sales', preferred_language: 'en' }} />);
    const nav = screen.getByRole('navigation', { name: 'Business navigation' });
    const list = within(nav).getByRole('list');
    expect(list.className).toContain('overflow-x-auto');
    expect(list.className).not.toContain('grid-cols-4');

    const links = within(nav).getAllByRole('link');
    expect(links).toHaveLength(4);
    for (const link of links) {
      expect(link.className).toContain('whitespace-nowrap');
      expect(link.className).toContain('min-h-[44px]');
    }
  });

  it('MyServicesPage renders MobileCard list instead of table and opens detail dialog', async () => {
    stubFetchRoutes((url) => url.includes('/quality')
      ? reply({ points: [] })
      : url.includes('/changes')
        ? reply({ items: [] })
        : reply({
            items: [{
              id: 'svc-1',
              service_code: 'MPLS-101',
              name: '上海-杭州专线',
              service_type: 'l3vpn',
              status: 'active',
              delivery_status: 'delivered',
              monitoring_status: 'normal',
              customer_name: '华东科技',
              contracted_down_bps: 500_000_000,
              contracted_up_bps: 500_000_000,
              latest_rtt_ms: 8.2,
              latest_loss_percent: 0,
              endpoints: [{ endpoint_key: 'a', name: '上海站' }, { endpoint_key: 'z', name: '杭州站' }],
            }],
            total: 1,
            page: 1,
            page_size: 20,
          }));

    render(<MyServicesPage language="zh" />);
    const title = await screen.findByText('上海-杭州专线');
    expect(title.closest('article')).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.getByText('RTT: 8.2 ms')).toBeTruthy();
    fireEvent.click(title);
    expect(await screen.findByRole('dialog')).toBeTruthy();
  });

  it('WorkbenchPage renders MobileCard queue items and opens detail on tap', async () => {
    const row = {
      id: 'rc-m1',
      request_number: 'RC-MOB-01',
      title: '移动待办勘察',
      business_kind: 'resource_check',
      workflow_state: 'network_check',
      status: 'in_progress',
      row_version: 1,
      requester_username: 'bob',
      customer_name: '移动客户',
      current_step: 'network_check',
      current_step_state: 'ready',
      current_group_name: '网络组',
      current_step_since: '2026-12-10T01:00:00Z',
      updated_at: '2026-12-10T01:00:00Z',
    };
    stubFetchRoutes((url) => {
      if (url.includes('/workbench/summary')) return reply({ pending_for_me: 1, open_checks: 1, open_activations: 0, my_services: 1, abnormal_services: 0 });
      if (url.endsWith('/requests/rc-m1')) return reply({ ...row, details: {}, steps: [], timeline: [], reservations: [], allowed_actions: [], required_fields: [] });
      return reply(url.includes('scope=todo') ? { items: [row], total: 1, page: 1, page_size: 10 } : { items: [], total: 0, page: 1, page_size: 10 });
    });

    render(<WorkbenchPage language="zh" />);
    const pending = await screen.findByRole('region', { name: '待我处理' });
    const card = await within(pending).findByRole('button', { name: /RC-MOB-01/ });
    expect(card.tagName.toLowerCase()).toBe('article');
    fireEvent.click(card);
    expect(await screen.findByRole('dialog')).toBeTruthy();
  });

  it('RequestListPage renders MobileCard items instead of desktop table', async () => {
    stubFetchRoutes(() => reply({
      items: [{
        id: 'rc-2',
        request_number: 'RC-2026-002',
        title: '成都分支核查',
        business_kind: 'resource_check',
        workflow_state: 'network_check',
        status: 'in_progress',
        row_version: 1,
        requester_username: 'li',
        customer_name: '西南客户',
        business_type: 'mpls_l3vpn',
        bandwidth_down_bps: 100_000_000,
        current_step: 'network_check',
        current_step_state: 'ready',
        current_group_name: '资源组',
        check_state: 'not_approved',
        updated_at: '2026-12-10T02:00:00Z',
      }],
      total: 1,
      page: 1,
      page_size: 20,
    }));

    render(<RequestListPage language="zh" kind="resource_check" />);
    const heading = await screen.findByText('成都分支核查');
    expect(heading.closest('article')).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.getByRole('button', { name: '查看 RC-2026-002' })).toBeTruthy();
  });

  it('BusinessOwnershipPage renders MobileCard rows and history cards on mobile', async () => {
    vi.spyOn(businessApi, 'salesOptions').mockResolvedValue({ items: [{ id: 'u1', display_name: 'Alice' }] });
    vi.spyOn(businessApi, 'services').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      items: [{
        id: 's1',
        name: '核心专线',
        service_code: 'WAN-900',
        service_type: 'l3vpn',
        status: 'active',
        customer_name: '甲客户',
        sales_user_id: 'u1',
        sales_name: 'Alice',
        sales_status: 'active',
        assigned_at: '2026-12-01T00:00:00Z',
      }],
    });
    vi.spyOn(businessApi, 'assignmentHistory').mockResolvedValue({
      items: [{ id: 'h1', sales_user_id: 'u1', sales_name: 'Alice', assigned_at: '2026-12-01T00:00:00Z', assigned_by: 'admin', reason: '初始化分配' }],
    });
    vi.spyOn(businessApi, 'evidenceSources').mockResolvedValue({ items: [] });
    vi.spyOn(businessApi, 'serviceChanges').mockResolvedValue({ items: [] });

    render(<BusinessOwnershipPage language="zh" showToast={vi.fn()} />);
    const nameEl = await screen.findByText('核心专线');
    expect(nameEl.closest('article')).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: '归属历史与监控来源 WAN-900' }));
    const dialog = await screen.findByRole('dialog');
    const historyReason = await within(dialog).findByText('初始化分配');
    expect(historyReason.closest('article')).toBeTruthy();
    expect(within(dialog).queryByRole('table')).toBeNull();
  });

  it('CustomersPage renders MobileCard rows instead of desktop table', async () => {
    vi.spyOn(businessApi, 'customers').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      items: [{ id: 'c1', customer_code: 'C001', name: '云启网络', contact_name: '张工', contact_phone: '13800000001', status: 'active' }],
    });

    render(<CustomersPage language="zh" showToast={vi.fn()} />);
    const title = await screen.findByText('云启网络');
    expect(title.closest('article')).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.getByRole('button', { name: '编辑 云启网络' })).toBeTruthy();
  });

  it('BusinessSettingsPage renders workflow steps as MobileCard items on mobile', async () => {
    vi.spyOn(businessApi, 'settings').mockResolvedValue({ enabled: true });
    vi.spyOn(businessApi, 'templates').mockResolvedValue({
      items: [{
        id: 'tpl-1',
        template_key: 'resource_check',
        name: '资源核查',
        current_version: 1,
        business_kind: 'resource_check',
        published_by: 'admin',
        published_at: '2026-12-01T00:00:00Z',
        steps: [
          { step_key: 'network_check', ordinal: 1, action_kind: 'check', group_id: 'g1', group_name: '网络组', member_count: 2, required_fields: ['conclusion'], allowed_return_step: null, due_minutes: 60 },
        ],
      }],
    });
    vi.spyOn(businessApi, 'groups').mockResolvedValue({ items: [{ id: 'g1', name: '网络组', member_count: 2 }] });

    render(<BusinessSettingsPage language="zh" showToast={vi.fn()} />);
    const step = await screen.findByText('1. 网络资源核查');
    expect(step.closest('article')).toBeTruthy();
    expect(screen.getByText('60m')).toBeTruthy();
  });

  it('RequestDetailDialog renders reservations as MobileCard items on mobile', async () => {
    vi.spyOn(businessApi, 'getRequest').mockResolvedValue({
      id: 'rc-res',
      request_number: 'RC-RES-1',
      business_kind: 'resource_check',
      title: '预留核查',
      status: 'in_progress',
      workflow_state: 'network_check',
      row_version: 1,
      requester_username: 'wang',
      current_step: 'network_check',
      current_group_name: '网络组',
      current_assignee_name: '',
      details: { business_type: 'mpls_l3vpn', customer_name: '测试客户' },
      steps: [],
      allowed_actions: [],
      required_fields: [],
      timeline: [],
      check_result: null,
      activation: null,
      can_start_activation: false,
      can_reserve: false,
      can_confirm_conditions: false,
      reservations: [{
        id: 'res-1',
        resource_type: 'pe_port',
        resource_id: 'PE1 Gi0/0/2',
        quantity: 1,
        mode: 'manual',
        state: 'pending_manual',
        expires_at: '2026-12-20T00:00:00Z',
      }],
    });

    render(<RequestDetailDialog requestId="rc-res" language="zh" onClose={vi.fn()} />);
    const dialog = await screen.findByRole('dialog');
    const port = await within(dialog).findByText('PE1 Gi0/0/2');
    expect(port.closest('article')).toBeTruthy();
    expect(within(dialog).queryByRole('table')).toBeNull();
  });
});
