import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WanProbeBindingsPanel } from './WanProbeBindingsPanel';

const capabilities = {
  executors: [{
    id: 'platform-1',
    type: 'platform',
    label: '平台执行器',
    online: true,
    supports_path_verification: false,
    route_modes: [
      { mode: 'default', supported: true },
      { mode: 'source_ip', supported: true },
      { mode: 'source_interface', supported: false, reason: '尚无来源接口适配器' },
      { mode: 'vrf', supported: false, reason: '当前执行器不支持 VRF' },
    ],
    probe_scopes: [
      { scope: 'access_segment', supported: true },
      { scope: 'end_to_end_service', supported: false, reason: '当前线路探测器不支持端到端服务范围' },
      { scope: 'application', supported: true },
    ],
  }],
  endpoints: [
    { id: 'endpoint-a', side: 'A', endpoint_type: 'managed', binding_valid: true, tenant_id: 'tenant-default', device_id: 'device-a', interface_id: 'interface-a', if_index: 7, endpoint_name: 'GE0/0', cmdb_device_id: 'device-a', cmdb_device_tenant_id: 'tenant-default', cmdb_interface_id: 'interface-a', cmdb_interface_device_id: 'device-a', cmdb_if_index: 7 },
    { id: 'endpoint-z', side: 'Z', endpoint_type: 'managed', binding_valid: true, tenant_id: 'tenant-default', device_id: 'device-z', interface_id: 'interface-z', if_index: 8, endpoint_name: 'GE0/1', cmdb_device_id: 'device-z', cmdb_device_tenant_id: 'tenant-default', cmdb_interface_id: 'interface-z', cmdb_interface_device_id: 'device-z', cmdb_if_index: 8 },
  ],
};

const response = (body: unknown, status = 200) => ({
  ok: status >= 200 && status < 300,
  status,
  json: vi.fn().mockResolvedValue(body),
}) as unknown as Response;

const installFetch = (options: {
  bindings?: unknown[];
  capabilitiesBody?: unknown;
  capabilitiesStatus?: number;
  bindingsStatus?: number;
  refreshEvidenceBody?: unknown;
} = {}) => {
  const requests: Array<{ url: string; init?: RequestInit }> = [];
  let currentBindings = options.bindings || [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    requests.push({ url, init });
    if (url.includes('/outbound-targets')) {
      return response({ items: [
        { id: 'target-1', target_name: 'Public DNS', host: '1.1.1.1', probe_type: 'ICMP_PING', is_active: true },
        { id: 'target-http', target_name: 'Application check', host: 'app.example.test', probe_type: 'HTTP_GET', is_active: true },
        { id: 'target-dns-host', target_name: 'DNS hostname check', host: 'resolver.example.test', probe_type: 'DNS_RESOLVE', is_active: true },
        { id: 'target-dns-ip', target_name: 'DNS IP check', host: '192.0.2.53', probe_type: 'DNS_RESOLVE', is_active: true },
      ] });
    }
    if (url.includes('/wan-probe-capabilities')) {
      return response(options.capabilitiesBody ?? capabilities, options.capabilitiesStatus ?? 200);
    }
    if (url.includes('/wan-probe-bindings?')) {
      return response({ items: currentBindings }, options.bindingsStatus ?? 200);
    }
    if (url.includes('/refresh-evidence') && init?.method === 'POST') {
      const refreshedBody = options.refreshEvidenceBody ?? {
        success: true,
        item: {
          binding_id: 'binding-1',
          route_evidence: {
            evidence_status: 'unsupported',
            reason_code: 'route_observer_unavailable',
            reason: '平台路径观察器未配置',
          },
        },
      };
      const refreshedEvidence = (refreshedBody as { item?: { route_evidence?: unknown } }).item?.route_evidence;
      currentBindings = currentBindings.map((binding) => (binding as { id?: string }).id === 'binding-1'
        ? { ...binding as object, route_evidence: refreshedEvidence }
        : binding);
      return response(refreshedBody);
    }
    if (url.includes('/wan-probe-bindings') && (init?.method === 'POST' || init?.method === 'PATCH')) {
      return response({ success: true, item: { id: 'binding-new' } });
    }
    if (url.includes('/wan-probe-bindings') && init?.method === 'DELETE') {
      return response({ success: true });
    }
    return response({}, 404);
  });
  vi.stubGlobal('fetch', fetchMock);
  return { fetchMock, requests };
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('WanProbeBindingsPanel capability-aware bindings', () => {
  it('loads capabilities and submits the explicit probe context', async () => {
    const { requests } = installFetch();
    render(<WanProbeBindingsPanel linkId="link-1" language="zh" canEdit showToast={vi.fn()} />);

    await screen.findByRole('heading', { name: '探针绑定' });
    await waitFor(() => expect((screen.getByLabelText('执行器') as HTMLSelectElement).value).toBe('platform-1'));
    expect(requests.some((request) => request.url === '/api/monitoring/wan-probe-capabilities?link_id=link-1')).toBe(true);
    const applicationScopeOption = Array.from((screen.getByLabelText('测量范围') as HTMLSelectElement).options)
      .find((option) => option.value === 'application');
    expect(applicationScopeOption?.disabled).toBe(true);

    fireEvent.change(screen.getByLabelText('探针目标'), { target: { value: 'target-1' } });
    fireEvent.change(screen.getByLabelText('测量范围'), { target: { value: 'access_segment' } });
    fireEvent.change(screen.getByLabelText('端点'), { target: { value: 'Z' } });
    fireEvent.change(screen.getByLabelText('路由模式'), { target: { value: 'source_ip' } });
    fireEvent.change(screen.getByLabelText('来源 IP'), { target: { value: '192.0.2.20' } });
    fireEvent.click(screen.getByRole('button', { name: '添加绑定' }));

    await waitFor(() => expect(requests.some((request) => request.init?.method === 'POST')).toBe(true));
    const createRequest = requests.find((request) => request.init?.method === 'POST');
    const payload = JSON.parse(String(createRequest?.init?.body));
    expect(payload).toEqual(expect.objectContaining({
      link_id: 'link-1',
      target_id: 'target-1',
      purpose: 'availability',
      probe_scope: 'access_segment',
      endpoint_side: 'Z',
      executor_type: 'platform',
      executor_id: 'platform-1',
      route_mode: 'source_ip',
      source_ip: '192.0.2.20',
      source_interface_id: '',
      vrf_name: '',
    }));
    expect(payload).not.toHaveProperty('verified');
  });

  it('preserves a stored unsupported route context and refuses to silently replace it', async () => {
    const { requests } = installFetch({
      bindings: [{
        id: 'binding-vrf',
        link_id: 'link-1',
        target_id: 'target-1',
        target_name: 'Public DNS',
        host: '1.1.1.1',
        probe_type: 'ICMP_PING',
        purpose: 'availability',
        binding_configuration_version: 4,
        probe_scope: 'end_to_end_service',
        endpoint_side: 'Z',
        executor_type: 'platform',
        executor_id: 'platform-1',
        source_interface_id: 'interface-z',
        vrf_name: 'branch-blue',
        route_mode: 'vrf',
        source_ip: '',
        route_evidence: { evidence_status: 'unsupported', reason: '当前执行器不支持 VRF' },
      }],
    });
    render(<WanProbeBindingsPanel linkId="link-1" language="zh" canEdit />);

    await screen.findByRole('heading', { name: '探针绑定' });
    fireEvent.click(screen.getByRole('button', { name: '编辑绑定' }));

    expect((screen.getByLabelText('路由模式') as HTMLSelectElement).value).toBe('vrf');
    expect((screen.getByLabelText('测量范围') as HTMLSelectElement).value).toBe('end_to_end_service');
    expect((screen.getByLabelText('测量范围') as HTMLSelectElement).selectedOptions[0].disabled).toBe(true);
    expect((screen.getByLabelText('端点') as HTMLSelectElement).value).toBe('Z');
    expect((screen.getByLabelText('执行器') as HTMLSelectElement).value).toBe('platform-1');
    expect((screen.getByLabelText('VRF') as HTMLInputElement).value).toBe('branch-blue');
    expect((screen.getByRole('button', { name: '保存修改' }) as HTMLButtonElement).disabled).toBe(true);
    expect(requests.some((request) => request.init?.method === 'PATCH')).toBe(false);
    expect(screen.queryByLabelText('路径已验证')).toBeNull();
  });

  it('allows application scope only for a managed endpoint and application protocol', async () => {
    const applicationCapabilities = {
      ...capabilities,
      endpoints: [
        capabilities.endpoints[0],
        { ...capabilities.endpoints[1], endpoint_type: 'unmanaged', binding_valid: false, interface_id: null },
      ],
    };
    installFetch({ capabilitiesBody: applicationCapabilities });
    render(<WanProbeBindingsPanel linkId="link-1" language="zh" canEdit />);

    await screen.findByRole('heading', { name: '探针绑定' });
    fireEvent.change(screen.getByLabelText('探针目标'), { target: { value: 'target-http' } });
    await waitFor(() => expect((screen.getByLabelText('探针用途') as HTMLSelectElement).value).toBe('application'));
    const scopeSelect = screen.getByLabelText('测量范围') as HTMLSelectElement;
    expect(scopeSelect.value).toBe('application');
    const applicationOption = Array.from(scopeSelect.options).find((option) => option.value === 'application');
    expect(applicationOption?.disabled).toBe(false);

    fireEvent.change(screen.getByLabelText('端点'), { target: { value: 'Z' } });
    const unmanagedApplicationOption = Array.from(scopeSelect.options).find((option) => option.value === 'application');
    expect(unmanagedApplicationOption?.disabled).toBe(true);
    expect(screen.getByRole('button', { name: '添加绑定' }).hasAttribute('disabled')).toBe(true);
  });

  it('synchronizes scope with purpose changes only while creating a binding', async () => {
    installFetch();
    render(<WanProbeBindingsPanel linkId="link-1" language="zh" canEdit />);

    await screen.findByRole('heading', { name: '探针绑定' });
    const targetSelect = screen.getByLabelText('探针目标');
    const purposeSelect = screen.getByLabelText('探针用途') as HTMLSelectElement;
    const scopeSelect = screen.getByLabelText('测量范围') as HTMLSelectElement;

    fireEvent.change(targetSelect, { target: { value: 'target-http' } });
    await waitFor(() => expect(purposeSelect.value).toBe('application'));
    expect(scopeSelect.value).toBe('application');

    fireEvent.change(targetSelect, { target: { value: 'target-1' } });
    await waitFor(() => expect(purposeSelect.value).toBe('availability'));
    expect(scopeSelect.value).toBe('access_segment');
  });

  it('keeps stored purpose and scope when the target changes while editing', async () => {
    installFetch({
      bindings: [{
        id: 'binding-edit-target',
        link_id: 'link-1',
        target_id: 'target-1',
        target_name: 'Public DNS',
        host: '1.1.1.1',
        probe_type: 'ICMP_PING',
        purpose: 'availability',
        probe_scope: 'application',
        endpoint_side: 'A',
        executor_type: 'platform',
        executor_id: 'platform-1',
        route_mode: 'default',
        route_evidence: { evidence_status: 'unverified' },
      }],
    });
    render(<WanProbeBindingsPanel linkId="link-1" language="zh" canEdit />);

    await screen.findByRole('heading', { name: '探针绑定' });
    fireEvent.click(screen.getByRole('button', { name: '编辑绑定' }));
    fireEvent.change(screen.getByLabelText('探针目标'), { target: { value: 'target-http' } });

    expect((screen.getByLabelText('探针用途') as HTMLSelectElement).value).toBe('availability');
    expect((screen.getByLabelText('测量范围') as HTMLSelectElement).value).toBe('application');
  });

  it('blocks source IP for DNS hostname targets but allows an IP literal target', async () => {
    installFetch();
    render(<WanProbeBindingsPanel linkId="link-1" language="zh" canEdit />);

    await screen.findByRole('heading', { name: '探针绑定' });
    await waitFor(() => expect((screen.getByLabelText('执行器') as HTMLSelectElement).value).toBe('platform-1'));
    fireEvent.change(screen.getByLabelText('探针目标'), { target: { value: 'target-dns-host' } });
    await waitFor(() => expect((screen.getByLabelText('探针用途') as HTMLSelectElement).value).toBe('application'));
    fireEvent.change(screen.getByLabelText('路由模式'), { target: { value: 'source_ip' } });
    fireEvent.change(screen.getByLabelText('来源 IP'), { target: { value: '192.0.2.20' } });

    expect(screen.getByText('DNS 主机名目标不支持来源 IP 绑定；仅 IP 字面量目标支持。')).toBeTruthy();
    expect((screen.getByRole('button', { name: '添加绑定' }) as HTMLButtonElement).disabled).toBe(true);

    fireEvent.change(screen.getByLabelText('探针目标'), { target: { value: 'target-dns-ip' } });
    await waitFor(() => expect(screen.queryByText('DNS 主机名目标不支持来源 IP 绑定；仅 IP 字面量目标支持。')).toBeNull());
    await waitFor(() => expect((screen.getByRole('button', { name: '添加绑定' }) as HTMLButtonElement).disabled).toBe(false));
  });

  it('does not save an unsupported scope when the route mode itself is supported', async () => {
    installFetch({
      bindings: [{
        id: 'binding-e2e',
        link_id: 'link-1',
        target_id: 'target-1',
        target_name: 'Public DNS',
        host: '1.1.1.1',
        probe_type: 'ICMP_PING',
        purpose: 'availability',
        probe_scope: 'end_to_end_service',
        endpoint_side: 'A',
        executor_type: 'platform',
        executor_id: 'platform-1',
        route_mode: 'default',
        binding_configuration_version: 2,
        route_evidence: { evidence_status: 'unverified' },
      }],
    });
    render(<WanProbeBindingsPanel linkId="link-1" language="zh" canEdit />);

    await screen.findByRole('heading', { name: '探针绑定' });
    fireEvent.click(await screen.findByRole('button', { name: '编辑绑定' }));

    expect((screen.getByLabelText('路由模式') as HTMLSelectElement).value).toBe('default');
    expect((screen.getByLabelText('测量范围') as HTMLSelectElement).value).toBe('end_to_end_service');
    expect((screen.getByRole('button', { name: '保存修改' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('blocks an access-segment binding on an unmanaged endpoint', async () => {
    const unmanagedEndpointCapabilities = {
      ...capabilities,
      endpoints: [
        capabilities.endpoints[0],
        { ...capabilities.endpoints[1], endpoint_type: 'unmanaged', binding_valid: false, interface_id: null },
      ],
    };
    installFetch({
      capabilitiesBody: unmanagedEndpointCapabilities,
      bindings: [{
        id: 'binding-unmanaged',
        link_id: 'link-1',
        target_id: 'target-1',
        target_name: 'Public DNS',
        host: '1.1.1.1',
        probe_type: 'ICMP_PING',
        purpose: 'availability',
        probe_scope: 'access_segment',
        endpoint_side: 'Z',
        executor_type: 'platform',
        executor_id: 'platform-1',
        route_mode: 'default',
        binding_configuration_version: 3,
        route_evidence: { evidence_status: 'unverified' },
      }],
    });
    render(<WanProbeBindingsPanel linkId="link-1" language="zh" canEdit />);

    await screen.findByRole('heading', { name: '探针绑定' });
    fireEvent.click(screen.getByRole('button', { name: '编辑绑定' }));

    expect((screen.getByLabelText('端点') as HTMLSelectElement).value).toBe('Z');
    expect((screen.getByLabelText('端点') as HTMLSelectElement).selectedOptions[0].disabled).toBe(true);
    expect((screen.getByLabelText('测量范围') as HTMLSelectElement).value).toBe('access_segment');
    expect((screen.getByLabelText('测量范围') as HTMLSelectElement).selectedOptions[0].disabled).toBe(true);
    expect(screen.getAllByText('非托管端点不能用于探测绑定。').length).toBeGreaterThan(0);
    expect((screen.getByRole('button', { name: '保存修改' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('blocks a managed endpoint with a stale CMDB ifIndex mapping and explains the cause', async () => {
    const staleMappingCapabilities = {
      ...capabilities,
      endpoints: [
        capabilities.endpoints[0],
        { ...capabilities.endpoints[1], binding_valid: false, cmdb_if_index: 18 },
      ],
    };
    installFetch({
      capabilitiesBody: staleMappingCapabilities,
      bindings: [{
        id: 'binding-stale-cmdb',
        link_id: 'link-1',
        target_id: 'target-1',
        target_name: 'Public DNS',
        host: '1.1.1.1',
        probe_type: 'ICMP_PING',
        purpose: 'availability',
        probe_scope: 'access_segment',
        endpoint_side: 'Z',
        executor_type: 'platform',
        executor_id: 'platform-1',
        route_mode: 'default',
        binding_configuration_version: 3,
        route_evidence: { evidence_status: 'unverified' },
      }],
    });
    render(<WanProbeBindingsPanel linkId="link-1" language="zh" canEdit />);

    await screen.findByRole('heading', { name: '探针绑定' });
    fireEvent.click(await screen.findByRole('button', { name: '编辑绑定' }));

    const endpointSelect = screen.getByLabelText('端点') as HTMLSelectElement;
    expect(endpointSelect.value).toBe('Z');
    expect(endpointSelect.selectedOptions[0].disabled).toBe(true);
    expect(screen.getAllByText('接口 ifIndex 与 CMDB 当前值不一致或无效。').length).toBeGreaterThan(0);
    expect((screen.getByRole('button', { name: '保存修改' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('sends the binding configuration version when editing', async () => {
    const { requests } = installFetch({
      bindings: [{
        id: 'binding-versioned',
        link_id: 'link-1',
        target_id: 'target-1',
        target_name: 'Public DNS',
        host: '1.1.1.1',
        probe_type: 'ICMP_PING',
        purpose: 'availability',
        probe_scope: 'access_segment',
        endpoint_side: 'A',
        executor_type: 'platform',
        executor_id: 'platform-1',
        route_mode: 'default',
        source_ip: '',
        binding_configuration_version: 9,
        route_evidence: { evidence_status: 'unverified' },
      }],
    });
    render(<WanProbeBindingsPanel linkId="link-1" language="zh" canEdit />);

    await screen.findByRole('heading', { name: '探针绑定' });
    fireEvent.click(screen.getByRole('button', { name: '编辑绑定' }));
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));

    await waitFor(() => expect(requests.some((request) => request.init?.method === 'PATCH')).toBe(true));
    const updateRequest = requests.find((request) => request.init?.method === 'PATCH');
    expect(JSON.parse(String(updateRequest?.init?.body))).toEqual(expect.objectContaining({
      expected_version: 9,
      probe_scope: 'access_segment',
      endpoint_side: 'A',
      route_mode: 'default',
    }));
  });

  it('keeps bindings visible but disables editing when capabilities fail to load', async () => {
    installFetch({
      bindings: [{
        id: 'binding-1', link_id: 'link-1', target_id: 'target-1', target_name: 'Public DNS',
        host: '1.1.1.1', probe_type: 'ICMP_PING', purpose: 'availability', route_mode: 'default',
        route_evidence: { evidence_status: 'unverified' },
      }],
      capabilitiesStatus: 503,
    });
    render(<WanProbeBindingsPanel linkId="link-1" language="zh" canEdit />);

    await screen.findByText(/能力加载失败/);
    expect(screen.getAllByText(/Public DNS/).length).toBeGreaterThan(0);
    expect((screen.getByRole('button', { name: '添加绑定' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('shows a forbidden state when the binding scope is denied', async () => {
    installFetch({ bindingsStatus: 403 });
    render(<WanProbeBindingsPanel linkId="link-1" language="zh" canEdit={false} />);

    expect(await screen.findByText('当前账号无权查看或编辑探针绑定。')).toBeTruthy();
  });

  it('refreshes evidence with a body-less request and displays unsupported status and reason', async () => {
    const showToast = vi.fn();
    const { requests } = installFetch({
      bindings: [{
        id: 'binding-1', link_id: 'link-1', target_id: 'target-1', target_name: 'Public DNS',
        host: '1.1.1.1', probe_type: 'ICMP_PING', purpose: 'availability', route_mode: 'default',
        route_evidence: { evidence_status: 'unverified' },
      }],
      refreshEvidenceBody: {
        success: true,
        item: {
          binding_id: 'binding-1',
          configuration_version: 3,
          evidence_updated_at: '2026-12-04T10:00:00+00:00',
          route_evidence: {
            evidence_status: 'unsupported',
            reason_code: 'route_observer_unavailable',
            reason: '平台路径观察器未配置',
          },
        },
      },
    });
    render(<WanProbeBindingsPanel linkId="link-1" language="zh" canEdit showToast={showToast} />);

    await screen.findByText(/未验证/);
    fireEvent.click(screen.getByRole('button', { name: '刷新路径证据' }));

    await screen.findByText(/平台路径观察器未配置/);
    expect(screen.getByText(/执行能力不足/)).toBeTruthy();
    const refreshRequest = requests.find((request) => request.url.endsWith('/wan-probe-bindings/binding-1/refresh-evidence'));
    expect(refreshRequest?.init?.method).toBe('POST');
    expect(refreshRequest?.init).not.toHaveProperty('body');
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('执行能力不足'), 'info');
  });

  it('shows forward-only and bidirectional evidence direction explicitly', async () => {
    installFetch({
      bindings: [
        {
          id: 'binding-forward', link_id: 'link-1', target_id: 'target-1', target_name: 'Forward path',
          host: '192.0.2.1', probe_type: 'ICMP_PING', purpose: 'availability', route_mode: 'default',
          route_evidence: { evidence_status: 'verified', path_direction: 'forward_only' },
        },
        {
          id: 'binding-bidirectional', link_id: 'link-1', target_id: 'target-1', target_name: 'Bidirectional path',
          host: '192.0.2.2', probe_type: 'ICMP_PING', purpose: 'availability', route_mode: 'default',
          route_evidence: { evidence_status: 'verified', path_direction: 'bidirectional' },
        },
      ],
    });
    render(<WanProbeBindingsPanel linkId="link-1" language="zh" canEdit={false} />);

    const forwardEvidence = await screen.findByText((_content, element) => (
      element?.tagName.toLowerCase() === 'p'
      && Boolean(element.textContent?.includes('仅正向路径已验证 / 不代表双向线路 SLA'))
    ));
    expect(forwardEvidence.textContent).toContain('仅正向路径已验证 / 不代表双向线路 SLA');

    const bidirectionalEvidence = screen.getByText((_content, element) => (
      element?.tagName.toLowerCase() === 'p'
      && Boolean(element.textContent?.includes('双向路径已验证'))
    ));
    expect(bidirectionalEvidence.textContent).toContain('双向路径已验证');
    expect(bidirectionalEvidence.textContent).toContain('SLA 仍按覆盖和策略判断');
  });
});
