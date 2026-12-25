import { authHeaders as baseAuthHeaders } from '../../api/http';
import { ROLE_COLORS, U_PX } from './constants';
import { DeviceType, RackLayout, RackDevice } from './types';

const ROLE_MATCHERS: readonly [RegExp, keyof typeof ROLE_COLORS][] = [
  [/server|srv|host|blade|compute|node|vm|esxi|ubuntu|linux|centos|windows|poweredge|proliant/, 'server'],
  [/switch|sw|tor|core|dist|spine|leaf|access|acc|load|balancer|lb/, 'switch'],
  [/router|rtr|gateway|isr|asr|wan|border/, 'router'],
  [/firewall|fw|security|sec|usg|asa|forti|palo/, 'firewall'],
  [/storage|san|nas|disk/, 'storage'],
  [/pdu|power/, 'pdu'],
  [/ups|battery|apc/, 'ups'],
  [/patch|panel|pp/, 'patch_panel'],
];

export function getNormalizedRoleColor(role?: string, name?: string, model?: string) {
  if (!role && !name && !model) return ROLE_COLORS.other;
  const roleNorm = (role || '').trim().toLowerCase();
  if (ROLE_COLORS[roleNorm]) return ROLE_COLORS[roleNorm];
  const combined = `${role || ''} ${name || ''} ${model || ''}`.trim().toLowerCase();
  // Preserve server priority when combined string matches both switch and server keywords.
  if (/(switch|sw|tor|core|dist|spine|leaf|access|acc)/.test(combined)
    && /(server|srv|ubuntu|linux|win|dell|hpe)/.test(combined)) {
    return ROLE_COLORS.server;
  }
  for (const [pattern, key] of ROLE_MATCHERS) {
    if (pattern.test(combined)) return ROLE_COLORS[key];
  }
  return ROLE_COLORS.other;
}

export function authHeaders(): Record<string, string> {
  return { 'Content-Type': 'application/json', ...(baseAuthHeaders(false) as Record<string, string>) };
}

export function formatErrorDetail(detail: unknown): string {
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    return detail.map((err: any) => {
      if (err && typeof err === 'object' && err.msg) {
        const field = Array.isArray(err.loc) ? err.loc[err.loc.length - 1] : 'field';
        return `${field}: ${err.msg}`;
      }
      return String(err);
    }).join('; ');
  }
  if (detail && typeof detail === 'object') return JSON.stringify(detail);
  return 'Request failed';
}

async function requestRackJson<T>(
  url: string,
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE',
  body?: Record<string, unknown>,
  signal?: AbortSignal,
): Promise<T> {
  const res = await fetch(url, { method, headers: authHeaders(), ...(body ? { body: JSON.stringify(body) } : {}), signal, });
  const raw = await res.text();
  let json: any;
  if (!raw || !raw.trim()) {
    json = res.ok ? {} : { success: false, detail: `HTTP ${res.status} ${res.statusText || 'Empty response'}`.trim() };
  } else {
    try {
      json = JSON.parse(raw);
    } catch {
      json = { success: false, detail: `HTTP ${res.status}: ${raw.slice(0, 160)}` };
    }
  }
  if (!res.ok || !json.success) {
    throw new Error(formatErrorDetail(json.detail || json.message || `HTTP ${res.status}`));
  }
  return json.data as T;
}

export const fetchJson = <T,>(url: string, signal?: AbortSignal): Promise<T> => requestRackJson<T>(url, 'GET', undefined, signal);
export const postJson = <T,>(url: string, body: Record<string, unknown>): Promise<T> => requestRackJson<T>(url, 'POST', body);
export const putJson = <T,>(url: string, body: Record<string, unknown>): Promise<T> => requestRackJson<T>(url, 'PUT', body);
export const patchJson = <T,>(url: string, body: Record<string, unknown>): Promise<T> => requestRackJson<T>(url, 'PATCH', body);
export const deleteJson = async (url: string): Promise<void> => { await requestRackJson<unknown>(url, 'DELETE'); };

export function formatDeviceModelLabel(vendor?: string | null, model?: string | null): string {
  const v = (vendor || '').trim();
  const m = (model || '').trim();
  if (!v && !m) return '';
  if (!v) return m;
  if (!m) return v;
  const ml = m.toLowerCase();
  const vl = v.toLowerCase();
  if (ml === vl || ml.startsWith(`${vl} `)) return m;
  return `${v} ${m}`;
}

export function matchDeviceTypeId(
  asset: { vendor: string; model: string; u_height?: number },
  types: DeviceType[],
): string {
  if (!types.length) return '';
  const norm = (s: string) => (s || '').trim().toLowerCase().replace(/\s+/g, ' ');
  const av = norm(asset.vendor);
  const am = norm(asset.model);
  if (!am && !av) return '';
  const exacts = types.filter(dt => norm(dt.vendor) === av && norm(dt.model) === am);
  if (exacts.length === 1) return exacts[0].id;
  if (exacts.length > 1 && asset.u_height && asset.u_height > 0) {
    const byH = exacts.find(dt => dt.u_height === asset.u_height);
    if (byH) return byH.id;
  }
  if (exacts.length > 0) return exacts[0].id;
  const single = (list: DeviceType[]) => (list.length === 1 ? list[0].id : '');
  return (
    single(types.filter(dt => norm(dt.model) === am))
    || single(types.filter(dt => av && norm(dt.vendor) === av && am && (norm(dt.model).includes(am) || am.includes(norm(dt.model)))))
    || single(types.filter(dt => am && (am.includes(norm(dt.model)) || norm(dt.model).includes(am))))
  );
}

export const uToY = (uNumber: number, totalU: number): number => (totalU - uNumber) * U_PX;
export const yToU = (y: number, totalU: number): number => Math.max(1, Math.min(totalU, totalU - Math.floor(y / U_PX)));

export function hasConflict(
  targetU: number,
  uHeight: number,
  totalU: number,
  devices: RackDevice[],
  excludeId?: string,
): boolean {
  if (targetU < 1 || targetU + uHeight - 1 > totalU) return true;
  const tTop = targetU + uHeight - 1;
  for (const d of devices) {
    if (d.id === excludeId) continue;
    if ((d.mount_kind || 'u_mount') !== 'u_mount' || d.start_u == null) continue;
    const dHeight = d.height_u ?? d.u_height ?? 0;
    if (dHeight < 1) continue;
    if (targetU <= d.start_u + dHeight - 1 && tTop >= d.start_u) return true;
  }
  return false;
}

export function findFirstFreeStartU(
  totalU: number,
  uHeight: number,
  onSideDevices: RackDevice[],
  strategy?: 'bottom_first' | 'top_first',
): number | null {
  if (uHeight < 1 || totalU < 1) return null;
  if (strategy === 'top_first') {
    for (let u = totalU - uHeight + 1; u >= 1; u--) {
      if (!hasConflict(u, uHeight, totalU, onSideDevices)) return u;
    }
  } else {
    for (let u = 1; u <= totalU - uHeight + 1; u++) {
      if (!hasConflict(u, uHeight, totalU, onSideDevices)) return u;
    }
  }
  return null;
}

export function pickStartUForAsset(
  layout: RackLayout,
  position: string,
  uH: number,
  asset: { planned_start_u?: number | null; rack_unit?: string },
): number {
  const side = layout.devices.filter(d => d.position === position);
  let candidate: number | null = asset.planned_start_u && asset.planned_start_u >= 1 ? asset.planned_start_u : null;
  if (candidate == null) {
    const ru = String(asset.rack_unit || '').trim();
    if (/^\d+$/.test(ru)) {
      const n = parseInt(ru, 10);
      if (n >= 1 && n <= layout.total_u) candidate = n;
    }
  }
  if (candidate != null && !hasConflict(candidate, uH, layout.total_u, side)) return candidate;
  return findFirstFreeStartU(layout.total_u, uH, side, layout.placement_strategy) ?? 1;
}

