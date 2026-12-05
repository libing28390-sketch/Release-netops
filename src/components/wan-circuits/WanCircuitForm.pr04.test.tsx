import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WanCircuitForm } from './WanCircuitForm';
import type { WanCircuitOptionQuery, WanCircuitOptions, WanCircuitItem } from '../../types/wan-circuits';

const siteOptions: WanCircuitOptions = {
  sites: [{ id: 'site-a', site_name: 'Site A', timezone: 'Asia/Shanghai' }],
  devices: [],
  interfaces: [],
};

afterEach(() => cleanup());

describe('WanCircuitForm structured WAN model', () => {
  it('loads candidates without polling and submits structured classification and endpoint roles', async () => {
    const device = { id: 'device-a', site_id: 'site-a', hostname: 'edge-a' };
    const iface = { id: 'interface-a', device_id: 'device-a', interface_name: 'GigabitEthernet0/0', if_index: 17, vrf_name: 'branch-blue' };
    const onLoadOptions = vi.fn(async (query: WanCircuitOptionQuery) => {
      if (query.mode === 'devices') {
        return { sites: [], devices: [device], interfaces: [], total: 1, page: 1, page_size: 50, has_more: false };
      }
      return { sites: [], devices: [], device, interfaces: [iface], total: 1, page: 1, page_size: 100, has_more: false };
    });
    const onRefreshDeviceInterfaces = vi.fn().mockResolvedValue(undefined);
    const onSubmit = vi.fn();

    render(
      <WanCircuitForm
        item={null}
        options={siteOptions}
        language="zh"
        onLoadOptions={onLoadOptions}
        onRefreshDeviceInterfaces={onRefreshDeviceInterfaces}
        onSubmit={onSubmit}
        onClose={vi.fn()}
      />,
    );

    fireEvent.change(screen.getByLabelText('线路名称 *'), { target: { value: 'Branch MPLS' } });
    fireEvent.change(screen.getByLabelText('本端站点 *'), { target: { value: 'site-a' } });
    await screen.findByRole('option', { name: /edge-a/ });
    fireEvent.change(screen.getByLabelText('本端设备 *'), { target: { value: 'device-a' } });
    await waitFor(() => expect(
      Array.from((screen.getByLabelText('本端连接专线的端口 *') as HTMLSelectElement).options).some((option) => option.value === 'interface-a'),
    ).toBe(true));
    expect(onRefreshDeviceInterfaces).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText('本端连接专线的端口 *'), { target: { value: 'interface-a' } });
    fireEvent.change(screen.getByLabelText('接入服务类型 *'), { target: { value: 'mpls_l3vpn' } });
    fireEvent.change(screen.getByLabelText('双向对称带宽（Mbps）'), { target: { value: '200' } });
    fireEvent.change(screen.getByLabelText('对端名称 *'), { target: { value: 'Carrier PE' } });

    fireEvent.click(screen.getByText('高级分类与端点属性'));
    fireEvent.change(screen.getByLabelText('A 端角色'), { target: { value: 'ce' } });
    fireEvent.change(screen.getByLabelText('Z 端角色'), { target: { value: 'pe' } });
    expect((screen.getByLabelText('A 端 VRF') as HTMLInputElement).value).toBe('branch-blue');
    fireEvent.change(screen.getByLabelText('Z 端 VLAN（1–4094）'), { target: { value: '321' } });
    fireEvent.click(screen.getByRole('button', { name: '保存线路' }));

    await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
    expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({
      service_type: 'mpls_l3vpn',
      business_purpose: 'unknown',
      endpoints: expect.arrayContaining([
        expect.objectContaining({ side: 'A', endpoint_role: 'ce', vrf_name: 'branch-blue', measurement_scope: 'shared_interface' }),
        expect.objectContaining({ side: 'Z', endpoint_role: 'pe', vlan_id: 321, endpoint_type: 'unmanaged' }),
      ]),
    }));

    fireEvent.click(screen.getByRole('button', { name: '刷新本端端口' }));
    await waitFor(() => expect(onRefreshDeviceInterfaces).toHaveBeenCalledWith('device-a', 'create'));
  });

  it('keeps an unknown legacy circuit editable without inferring its raw type', async () => {
    const device = { id: 'device-a', site_id: 'site-a', hostname: 'edge-a' };
    const iface = { id: 'interface-a', device_id: 'device-a', interface_name: 'GigabitEthernet0/0', if_index: 17 };
    const onLoadOptions = vi.fn(async (query: WanCircuitOptionQuery) => query.mode === 'devices'
      ? { sites: [], devices: [device], interfaces: [], total: 1, page: 1, page_size: 50, has_more: false }
      : { sites: [], devices: [], device, interfaces: [iface], total: 1, page: 1, page_size: 100, has_more: false });
    const onSubmit = vi.fn();
    const legacy = {
      id: 'wan-link-legacy',
      link_name: 'Legacy circuit',
      site_id: 'site-a',
      site_name: 'Site A',
      device_id: 'device-a',
      interface_id: 'interface-a',
      interface_name: iface.interface_name,
      if_index: iface.if_index,
      link_type: 'MPLS 专线',
      service_type: 'unknown',
      business_purpose: 'unknown',
      overlay_type: 'unknown',
      access_medium: 'unknown',
      link_role: 'standalone',
      direction_mode: 'normal',
      contracted_download_bps: 200_000_000,
      contracted_upload_bps: 200_000_000,
      configuration_version: 4,
      endpoints: [
        { side: 'A', endpoint_type: 'managed', site_id: 'site-a', device_id: 'device-a', interface_id: 'interface-a', endpoint_name: iface.interface_name, if_index: 17, counter_orientation: 'normal', measurement_scope: 'shared_interface', endpoint_role: 'unknown', management_domain: 'unknown' },
        { side: 'Z', endpoint_type: 'unmanaged', site_id: '', endpoint_name: 'Carrier handoff', counter_orientation: 'normal', measurement_scope: 'shared_interface', endpoint_role: 'unknown', management_domain: 'unknown' },
      ],
    } as WanCircuitItem;

    render(
      <WanCircuitForm
        item={legacy}
        options={siteOptions}
        language="zh"
        onLoadOptions={onLoadOptions}
        onRefreshDeviceInterfaces={vi.fn().mockResolvedValue(undefined)}
        onSubmit={onSubmit}
        onClose={vi.fn()}
      />,
    );

    await waitFor(() => expect((screen.getByLabelText('本端连接专线的端口 *') as HTMLSelectElement).value).toBe('interface-a'));
    fireEvent.click(screen.getByRole('button', { name: '保存线路' }));

    await waitFor(() => expect(onSubmit).toHaveBeenCalledOnce());
    expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({
      service_type: 'unknown',
      link_type: 'MPLS 专线',
      expected_version: 4,
    }));
  });
});
