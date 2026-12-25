import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DeviceInterfaceSelect } from './DeviceInterfaceSelect';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('DeviceInterfaceSelect', () => {
  it('lazy-loads physical interfaces, shows occupancy hint, and toggles virtual interfaces', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes('include_virtual=true')) {
        return new Response(JSON.stringify({
          total_interfaces: 2,
          items: [
            { id: 'if-1', interface_name: 'GigabitEthernet0/0/1', oper_status: 'up', speed: 1000000000, description: 'Seat 99', is_virtual: false, bound_ips: ['10.88.1.99'] },
            { id: 'if-v10', interface_name: 'Vlanif10', oper_status: 'up', is_virtual: true, bound_ips: [] },
          ],
        }), { status: 200, headers: { 'Content-Type': 'application/json' } });
      }
      return new Response(JSON.stringify({
        total_interfaces: 2,
        items: [
          { id: 'if-1', interface_name: 'GigabitEthernet0/0/1', oper_status: 'up', speed: 1000000000, description: 'Seat 99', is_virtual: false, bound_ips: ['10.88.1.99'] },
        ],
      }), { status: 200, headers: { 'Content-Type': 'application/json' } });
    });

    const onChange = vi.fn();
    render(
      <DeviceInterfaceSelect
        deviceId="sw-1"
        interfaceId=""
        interfaceName=""
        onChange={onChange}
        zh
        authHeaders={() => ({})}
      />,
    );

    const input = screen.getByRole('combobox');
    fireEvent.focus(input);
    await waitFor(() => expect(screen.getByText('GigabitEthernet0/0/1')).toBeTruthy());
    expect(screen.getByText('已登记 10.88.1.99')).toBeTruthy();

    fireEvent.click(screen.getByText('GigabitEthernet0/0/1'));
    expect(onChange).toHaveBeenCalledWith({ interface_id: 'if-1', interface_name: 'GigabitEthernet0/0/1' });

    fireEvent.click(screen.getByLabelText('显示虚拟/逻辑口'));
    fireEvent.focus(input);
    await waitFor(() => expect(screen.getByText('Vlanif10')).toBeTruthy());
    expect(fetchMock).toHaveBeenCalledTimes(2);

    // Free-text input clears interface_id
    fireEvent.change(input, { target: { value: 'Eth-Trunk1' } });
    expect(onChange).toHaveBeenLastCalledWith({ interface_id: '', interface_name: 'Eth-Trunk1' });
  });
});
