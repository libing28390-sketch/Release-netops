/**
 * Shared frontend test entity factories to avoid repeating boilerplate fixtures
 * across Vitest suites.
 */

export interface TestDevice {
  id: string;
  name: string;
  ip: string;
  vendor: string;
  device_type: string;
  status: 'online' | 'offline' | 'warning';
  site_id: string;
  tenant_id: string;
}

export interface TestPrefix { id: string; prefix: string; vrf: string; status: 'active' | 'reserved' | 'deprecated'; utilization: number; site_id: string; tenant_id: string;}

export interface TestRack { id: string; name: string; site_id: string; room_id: string; u_height: number; used_u: number;}

export interface TestUser { id: string; username: string; role: 'Administrator' | 'Operator' | 'Viewer'; tenant_id: string;}

let seq = 1;
const nextId = (prefix: string) => `${prefix}-${seq++}`;

export function makeDevice(overrides: Partial<TestDevice> = {}): TestDevice {
  const id = overrides.id ?? nextId('dev');
  return {
    id,
    name: `sw-${id}`,
    ip: `10.0.1.${(seq % 250) + 1}`,
    vendor: 'Huawei',
    device_type: 'Switch',
    status: 'online',
    site_id: 'site-1',
    tenant_id: 'tenant-default',
    ...overrides,
  };
}

export function makePrefix(overrides: Partial<TestPrefix> = {}): TestPrefix {
  const id = overrides.id ?? nextId('pfx');
  return {
    id,
    prefix: `10.${(seq % 250) + 1}.0.0/24`,
    vrf: 'default',
    status: 'active',
    utilization: 25,
    site_id: 'site-1',
    tenant_id: 'tenant-default',
    ...overrides,
  };
}

export function makeRack(overrides: Partial<TestRack> = {}): TestRack {
  const id = overrides.id ?? nextId('rack');
  return {
    id,
    name: `RACK-${id.toUpperCase()}`,
    site_id: 'site-1',
    room_id: 'room-1',
    u_height: 42,
    used_u: 12,
    ...overrides,
  };
}

export function makeUser(overrides: Partial<TestUser> = {}): TestUser {
  const id = overrides.id ?? nextId('user');
  return {
    id,
    username: `user_${id}`,
    role: 'Operator',
    tenant_id: 'tenant-default',
    ...overrides,
  };
}

