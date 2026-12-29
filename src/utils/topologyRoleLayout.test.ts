import { describe, expect, it } from 'vitest';
import {
  buildTopologyRoleLayeredPositions, countTopologyLayerCrossings,
  estimateTopologyRoleLabelHalfExtent,
  repairTopologyRoleLayeredPositions, selectTopologyLayoutLayers,
  TOPOLOGY_WIRELESS_CONTROL_HALF_WIDTH,
  type TopologyRoleLayoutDevice, type TopologyRoleLayoutLink,
} from './topologyRoleLayout';

const whDc02Devices: TopologyRoleLayoutDevice[] = [
  { id: 'fw-10', hostname: 'F1090-10', role: 'firewall' }, { id: 'fw-9', hostname: 'F1090-9', role: 'firewall' },
  { id: 'core-1', hostname: 'S6850-1', role: 'core' }, { id: 'core-2', hostname: 'S6850-2', role: 'core' },
  { id: 'dist-3', hostname: 'S6850-3', role: 'distribution' }, { id: 'dist-4', hostname: 'S6850-4', role: 'distribution' },
  { id: 'access-5', hostname: 'S6850-5', role: 'access' }, { id: 'access-6', hostname: 'S6850-6', role: 'access' },
];
const crossingDevices: TopologyRoleLayoutDevice[] = [
  { id: 'core-a', hostname: 'CORE-A', role: 'core' }, { id: 'core-b', hostname: 'CORE-B', role: 'core' },
  { id: 'access-a', hostname: 'ACCESS-A', role: 'access' }, { id: 'access-b', hostname: 'ACCESS-B', role: 'access' },
];
const lldpLink = (source: string, target: string): TopologyRoleLayoutLink => ({
  source_device_id: source, target_device_id: target, relation_type: 'PHYSICAL', discovery_source: 'lldp',
});
const crossingLinks: TopologyRoleLayoutLink[] = [lldpLink('core-a', 'access-b'), lldpLink('core-b', 'access-a')];

describe('topology role-tier layout', () => {
  it('places the WH-DC-02 roles in firewall/core/distribution/access rows', () => {
    const positions = buildTopologyRoleLayeredPositions(whDc02Devices, 1000, 480);
    expect(positions).not.toBeNull();
    expect(positions?.['fw-9'].y).toBe(positions?.['fw-10'].y);
    expect(positions?.['fw-10'].y).toBeLessThan(positions?.['core-1'].y ?? 0);
    expect(positions?.['core-1'].y).toBeLessThan(positions?.['dist-3'].y ?? 0);
    expect(positions?.['dist-3'].y).toBeLessThan(positions?.['access-5'].y ?? 0);
    expect(positions?.['core-1'].y).toBe(positions?.['core-2'].y);
    expect(positions?.['dist-3'].y).toBe(positions?.['dist-4'].y);
    expect(positions?.['access-5'].y).toBe(positions?.['access-6'].y);
    expect(positions?.['core-1'].x).toBeLessThan(positions?.['core-2'].x ?? 0);
  });

  it('uses explicit device role tiers for visual ordering', () => {
    expect(selectTopologyLayoutLayers([{ id: 'a', role: 'core' }, { id: 'b', role: 'distribution' }, { id: 'c', role: 'access' }])).toEqual({ layers: [1, 2, 3], source: 'role' });
  });

  it('puts devices without a role in a separate fallback tier', () => {
    expect(selectTopologyLayoutLayers([{ id: 'core', role: 'core' }, { id: 'access', role: 'access' }, { id: 'unknown' }])).toEqual({ layers: [1, 3, 4], source: 'role' });
  });

  it('prefers the canonical topology identity over a generic device role', () => {
    expect(selectTopologyLayoutLayers([
      { id: 'a', role_identity: 'CORE_SWITCH', role: 'switch' },
      { id: 'b', role_identity: 'AGGREGATION_SWITCH', role: 'switch' },
      { id: 'c', role_identity: 'ACCESS_SWITCH', role: 'switch' },
    ])).toEqual({ layers: [1, 2, 3], source: 'role' });
  });

  it('does not invent role tiers for devices with unknown roles', () => {
    expect(selectTopologyLayoutLayers([{ id: 'a', role: 'unknown' }, { id: 'b', role: 'unknown' }])).toBeNull();
  });

  it('does not invent rows when every device has the same role', () => {
    expect(buildTopologyRoleLayeredPositions([{ id: 'a', hostname: 'S1', role: 'access' }, { id: 'b', hostname: 'S2', role: 'access' }], 1000, 480)).toBeNull();
  });

  it('keeps semantic rows separate when the viewport is shorter than the hierarchy', () => {
    const positions = buildTopologyRoleLayeredPositions(whDc02Devices, 1000, 180);
    expect(positions).not.toBeNull();
    expect(new Set(whDc02Devices.map((device) => positions?.[device.id]?.y)).size).toBe(4);
    expect(positions?.['fw-10'].y).toBeLessThan(positions?.['core-1'].y ?? 0);
    expect(positions?.['core-1'].y).toBeLessThan(positions?.['dist-3'].y ?? 0);
    expect(positions?.['dist-3'].y).toBeLessThan(positions?.['access-5'].y ?? 0);
  });

  it('keeps horizontal row spacing proportional to role-layer separation', () => {
    const positions = buildTopologyRoleLayeredPositions(whDc02Devices, 2000, 600);
    expect(positions).not.toBeNull();
    const firewallGap = Math.abs((positions?.['fw-10'].x ?? 0) - (positions?.['fw-9'].x ?? 0));
    expect(firewallGap).toBeGreaterThanOrEqual(410);
    expect(firewallGap).toBeLessThanOrEqual(430);
    const ultrawide = buildTopologyRoleLayeredPositions(whDc02Devices, 3000, 600);
    expect(Math.abs((ultrawide?.['fw-10'].x ?? 0) - (ultrawide?.['fw-9'].x ?? 0))).toBeLessThanOrEqual(430);
  });

  it('keeps distinct access uplink parent groups on separate rows even when row capacity increases', () => {
    const parentIds = ['dist-a', 'dist-b', 'dist-c'];
    const devices: TopologyRoleLayoutDevice[] = [
      ...parentIds.map((id) => ({ id, hostname: id.toUpperCase(), role: 'distribution' })),
      ...parentIds.flatMap((parentId) => Array.from({ length: 4 }, (_, i) => ({ id: `access-${parentId}-${i + 1}`, hostname: `ACCESS-${parentId}-${i + 1}`, role: 'access' }))),
    ];
    const links = parentIds.flatMap((parentId) => devices.filter((d) => d.id.startsWith(`access-${parentId}-`)).map((d) => lldpLink(parentId, d.id)));
    const defaultPositions = buildTopologyRoleLayeredPositions(devices, 1800, 600, links);
    const widePositions = buildTopologyRoleLayeredPositions(devices, 1800, 600, links, 8);
    const accessDevices = devices.filter((d) => d.role === 'access');
    const wideAccessRows = new Set(accessDevices.map((d) => widePositions?.[d.id].y));
    expect(new Set(accessDevices.map((d) => defaultPositions?.[d.id].y)).size).toBe(3);
    expect(wideAccessRows.size).toBe(3);
    expect(Array.from(wideAccessRows, (rowY) => accessDevices.filter((d) => widePositions?.[d.id].y === rowY).length).every((size) => size <= 8)).toBe(true);
    parentIds.forEach((parentId) => {
      expect(new Set(accessDevices.filter((d) => d.id.startsWith(`access-${parentId}-`)).map((d) => widePositions?.[d.id].y)).size).toBe(1);
    });
  });

  it('wraps 37 access devices to the available name space when the row ceiling is 60', () => {
    const distribution = ['dist-a', 'dist-b', 'dist-c'].map((id) => ({ id, hostname: id.toUpperCase(), role: 'distribution' }));
    const access = Array.from({ length: 37 }, (_, i) => ({ id: `access-${String(i + 1).padStart(2, '0')}`, hostname: `ACCESS-SW-${String(i + 1).padStart(2, '0')}`, role: 'access' }));
    const controller: TopologyRoleLayoutDevice = { id: 'wireless-controller', hostname: 'AC-01', role: 'wireless_controller' };
    const links = [...access.map((d, i) => lldpLink(i < 13 ? 'dist-a' : i < 25 ? 'dist-b' : 'dist-c', d.id)), lldpLink('dist-a', controller.id)];
    const mainDevices = [...distribution, ...access];
    const positions = buildTopologyRoleLayeredPositions([...mainDevices, controller], 1920, 700, links, 60);
    const orderedRows = Array.from(new Set(access.map((d) => positions?.[d.id].y))).sort((a, b) => (a ?? 0) - (b ?? 0));
    expect(orderedRows.length).toBe(3);
    expect(orderedRows.length).toBeLessThan(60);
    expect(access.every((d) => Number.isFinite(positions?.[d.id].x))).toBe(true);
    expect(orderedRows[1]! - orderedRows[0]!).toBe(125);
    expect(orderedRows[2]! - orderedRows[1]!).toBe(125);
    expect(positions?.[controller.id].x).toBeGreaterThan(Math.max(...mainDevices.map((d) => positions?.[d.id].x ?? 0)));
  });

  it('isolates access uplink groups on narrow viewports without mixing unrelated parents', () => {
    const distribution = ['dist-a', 'dist-b', 'dist-c', 'dist-d'].map((id) => ({ id, hostname: id.toUpperCase(), role: 'distribution' }));
    const access = Array.from({ length: 8 }, (_, i) => ({ id: `access-${String(i + 1).padStart(2, '0')}`, hostname: `ACCESS-SW-${String(i + 1).padStart(2, '0')}`, role: 'access' }));
    const links = access.map((d, i) => lldpLink(`dist-${String.fromCharCode(97 + Math.floor(i / 2))}`, d.id));
    const positions = buildTopologyRoleLayeredPositions([...distribution, ...access], 600, 600, links, 60);
    expect(new Set(access.map((d) => positions?.[d.id].y)).size).toBe(4);
  });

  it('groups dense distribution layers by physical uplink with compact subrow spacing', () => {
    const cores: TopologyRoleLayoutDevice[] = [
      { id: 'core-a', hostname: 'CORE-A', role: 'core' },
      { id: 'core-b', hostname: 'CORE-B', role: 'core' },
    ];
    const distribution = Array.from({ length: 8 }, (_, i) => ({
      id: `dist-${String(i + 1).padStart(2, '0')}`,
      hostname: `DIST-SW-${String(i + 1).padStart(2, '0')}`,
      role: 'distribution',
    }));
    const links = distribution.map((d, i) => lldpLink(i < 4 ? 'core-a' : 'core-b', d.id));
    const positions = buildTopologyRoleLayeredPositions([...cores, ...distribution], 1800, 700, links, 8);
    expect(positions).not.toBeNull();
    const distRows = Array.from(new Set(distribution.map((d) => positions?.[d.id].y))).sort((a, b) => (a ?? 0) - (b ?? 0));
    expect(distRows).toHaveLength(2);
    expect(distRows[1]! - distRows[0]!).toBe(125);
    const row0Ids = distribution.filter((d) => positions?.[d.id].y === distRows[0]).map((d) => d.id);
    const row1Ids = distribution.filter((d) => positions?.[d.id].y === distRows[1]).map((d) => d.id);
    expect(row0Ids).toHaveLength(4);
    expect(row1Ids).toHaveLength(4);
    expect(row0Ids.every((id) => Number(id.slice(-2)) <= 4)).toBe(true);
    expect(row1Ids.every((id) => Number(id.slice(-2)) > 4)).toBe(true);
  });

  it('keeps 50 devices grouped by every physical higher-tier uplink and isolates unlinked access devices', () => {
    const upstream: TopologyRoleLayoutDevice[] = [
      { id: 'core-a', hostname: 'CORE-A', role: 'core' }, { id: 'core-b', hostname: 'CORE-B', role: 'core' },
      { id: 'dist-a', hostname: 'DIST-A', role: 'distribution' },
    ];
    const access = Array.from({ length: 47 }, (_, i) => ({ id: `access-${String(i + 1).padStart(2, '0')}`, hostname: `ACCESS-SW-${String(i + 1).padStart(2, '0')}`, role: 'access' }));
    const uplinkById = new Map<string, string>();
    const links = access.flatMap((d, i) => {
      if (i >= 45) { uplinkById.set(d.id, 'unlinked'); return []; }
      const coreId = i < 22 ? 'core-a' : 'core-b';
      uplinkById.set(d.id, `${coreId}+dist-a`);
      return [lldpLink(coreId, d.id), lldpLink('dist-a', d.id)];
    });
    const devices = [...upstream, ...access];
    const positions = buildTopologyRoleLayeredPositions(devices, 1920, 700, links, 60);
    const reversed = buildTopologyRoleLayeredPositions(devices, 1920, 700, [...links].reverse(), 60);
    const accessRows = Array.from(new Set(access.map((d) => positions?.[d.id].y))).sort((a, b) => (a ?? 0) - (b ?? 0)).map((rowY) => {
      const combos = new Set(access.filter((d) => positions?.[d.id].y === rowY).map((d) => uplinkById.get(d.id)));
      expect(combos.size).toBe(1);
      return Array.from(combos)[0];
    });
    const linkedRows = accessRows.slice(0, -1);
    expect(accessRows[accessRows.length - 1]).toBe('unlinked');
    expect(new Set(linkedRows)).toEqual(new Set(['core-a+dist-a', 'core-b+dist-a']));
    expect(linkedRows[0]).toBe(linkedRows[1]);
    expect(linkedRows[2]).toBe(linkedRows[3]);
    expect(linkedRows[1]).not.toBe(linkedRows[2]);
    expect(reversed).toEqual(positions);
  });

  it('keeps wireless AP groups on separate parent rows when the row capacity increases', () => {
    const devices: TopologyRoleLayoutDevice[] = [
      { id: 'dist-a', hostname: 'DIST-A', role: 'distribution' }, { id: 'dist-b', hostname: 'DIST-B', role: 'distribution' },
      { id: 'ap-a-1', hostname: 'AP-A-1', role: 'wireless_ap' }, { id: 'ap-a-2', hostname: 'AP-A-2', role: 'wireless_ap' },
      { id: 'ap-b-1', hostname: 'AP-B-1', role: 'wireless_ap' }, { id: 'ap-b-2', hostname: 'AP-B-2', role: 'wireless_ap' },
    ];
    const links = [lldpLink('dist-a', 'ap-a-1'), lldpLink('dist-a', 'ap-a-2'), lldpLink('dist-b', 'ap-b-1'), lldpLink('dist-b', 'ap-b-2')];
    const positions = buildTopologyRoleLayeredPositions(devices, 1800, 600, links, 12);
    expect(new Set(devices.slice(2).map((d) => positions?.[d.id].y)).size).toBe(2);
  });

  it('repairs collapsed saved x coordinates while keeping the role rows', () => {
    const structured = buildTopologyRoleLayeredPositions(whDc02Devices, 1000, 480);
    expect(structured).not.toBeNull();
    const collapsed = Object.fromEntries(whDc02Devices.map((d) => [d.id, { x: 500, y: 200 }]));
    const repaired = repairTopologyRoleLayeredPositions(whDc02Devices, structured || {}, collapsed, 1000, 480);
    expect(repaired['core-1'].y).toBe(structured?.['core-1'].y);
    expect(repaired['dist-3'].y).toBe(structured?.['dist-3'].y);
    expect(repaired['access-5'].y).toBe(structured?.['access-5'].y);
    expect(repaired['access-5'].x).not.toBe(repaired['access-6'].x);
  });

  it('orders rows from LLDP adjacency to remove a crossing edge pair', () => {
    const hostnameOrder = buildTopologyRoleLayeredPositions(crossingDevices, 1000, 480);
    const lldpOrder = buildTopologyRoleLayeredPositions(crossingDevices, 1000, 480, crossingLinks);
    expect(hostnameOrder).not.toBeNull();
    expect(lldpOrder).not.toBeNull();
    expect(countTopologyLayerCrossings(crossingDevices, crossingLinks, hostnameOrder || {})).toBe(1);
    expect(countTopologyLayerCrossings(crossingDevices, crossingLinks, lldpOrder || {})).toBe(0);
    expect(lldpOrder?.['core-a'].x).toBeGreaterThan(lldpOrder?.['core-b'].x ?? 0);
  });

  it('does not use inferred logical links to reorder physical layers', () => {
    const logicalLinks: TopologyRoleLayoutLink[] = [
      { source_device_id: 'core-a', target_device_id: 'access-b', relation_type: 'L3_NEIGHBOR', discovery_source: 'ospf', inferred: true },
      { source_device_id: 'core-b', target_device_id: 'access-a', relation_type: 'L3_NEIGHBOR', discovery_source: 'ospf', inferred: true },
    ];
    expect(buildTopologyRoleLayeredPositions(crossingDevices, 1000, 480, logicalLinks)).toEqual(buildTopologyRoleLayeredPositions(crossingDevices, 1000, 480));
  });

  it('replaces saved positions when they create more crossings than LLDP order', () => {
    const structured = buildTopologyRoleLayeredPositions(crossingDevices, 1000, 480, crossingLinks) || {};
    const savedCrossing = buildTopologyRoleLayeredPositions(crossingDevices, 1000, 480) || {};
    expect(countTopologyLayerCrossings(crossingDevices, crossingLinks, repairTopologyRoleLayeredPositions(crossingDevices, structured, savedCrossing, 1000, 480, crossingLinks))).toBe(0);
  });
});


it('counts strict crossings without including shared endpoints or reversed duplicates', () => {
  const devices = Array.from({ length: 26 }, (_, i) => ({ id: String(i), role: i < 13 ? 'core' : 'access' }));
  const positions = Object.fromEntries(devices.map((d, i) => [d.id, { x: i % 13, y: i < 13 ? 0 : 100 }]));
  const pairs = Array.from({ length: 61 }, (_, i) => [i % 13, (i * 7 + Math.floor(i / 13)) % 13]);
  const links = pairs.flatMap(([a, b]) => [lldpLink(String(a), String(13 + b)), lldpLink(String(13 + b), String(a))]);
  const expected = pairs.reduce((sum, [a, b], i) =>
    sum + pairs.slice(i + 1).filter(([c, d]) => (a - c) * (b - d) < 0).length, 0);
  expect(countTopologyLayerCrossings(devices, links, positions)).toBe(expected);
});

describe('100-seed deterministic parity and crossing invariants', () => {
  const mulberry32 = (seed: number) => {
    let a = seed >>> 0;
    return () => {
      a = (a + 0x6d2b79f5) >>> 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  };

  it('produces identical deterministic layouts and exact crossings across 100 seeds', () => {
    const rowCaps = [4, 6, 8, 12, 24, 60];
    for (let seed = 0; seed < 100; seed += 1) {
      const rng = mulberry32(seed + 1001);
      const n = 12 + Math.floor(rng() * 40);
      const includeControllers = seed % 4 === 0;
      const includeAp = seed % 3 === 0;
      const devices: TopologyRoleLayoutDevice[] = [];
      for (let i = 0; i < n; i += 1) {
        let role: string;
        if (includeControllers && i === n - 1) role = 'wireless_controller';
        else if (includeControllers && i === n - 2 && n > 20) role = 'wireless_controller';
        else if (includeAp && i >= n - 6 && i < n - (includeControllers ? 2 : 0)) role = 'wireless_ap';
        else {
          const r = rng();
          if (r < 0.1) role = 'firewall';
          else if (r < 0.25) role = 'core';
          else if (r < 0.5) role = 'distribution';
          else if (r < 0.85) role = 'access';
          else if (r < 0.93) role = 'switch';
          else role = 'unknown';
        }
        const hostname = rng() < 0.25 ? `机房设备-${seed}-${i}` : `SW-${role.slice(0, 4).toUpperCase()}-${i}`;
        devices.push({ id: `dev-${i}`, hostname, role });
      }
      const links: TopologyRoleLayoutLink[] = [];
      const linkCount = Math.floor(n * (1.2 + rng() * 1.4));
      for (let i = 0; i < linkCount; i += 1) {
        const a = Math.floor(rng() * n);
        const b = Math.floor(rng() * n);
        if (a === b) continue;
        const inferred = rng() < 0.15;
        links.push({
          source_device_id: devices[a].id,
          target_device_id: devices[b].id,
          relation_type: inferred ? 'L3_NEIGHBOR' : (rng() < 0.85 ? 'PHYSICAL' : ''),
          discovery_source: inferred ? 'ospf' : (rng() < 0.7 ? 'lldp' : 'cdp'),
          discovery_sources: rng() < 0.3 ? ['lldp', 'snmp'] : undefined,
          inferred,
        });
      }
      const width = 600 + Math.floor(rng() * 1600);
      const height = 240 + Math.floor(rng() * 640);
      const maxNodesPerRow = rowCaps[seed % rowCaps.length];

      const positions = buildTopologyRoleLayeredPositions(devices, width, height, links, maxNodesPerRow);
      const repeatedPositions = buildTopologyRoleLayeredPositions(devices, width, height, links, maxNodesPerRow);
      expect(repeatedPositions).toEqual(positions);
      const reversedLinkPositions = buildTopologyRoleLayeredPositions(devices, width, height, [...links].reverse(), maxNodesPerRow);
      if (!positions) {
        expect(reversedLinkPositions).toBeNull();
        continue;
      }
      expect(reversedLinkPositions).not.toBeNull();

      // Every device gets finite coordinates; wired devices are bit-exact under
      // reversed link order and wireless controller Y matches within 1e-10 (1-ULP
      // float summation order over neighbors).
      for (const d of devices) {
        expect(Number.isFinite(positions[d.id]?.x)).toBe(true);
        expect(Number.isFinite(positions[d.id]?.y)).toBe(true);
        expect(reversedLinkPositions?.[d.id]?.x).toBe(positions[d.id].x);
        if (d.role === 'wireless_controller') {
          expect(reversedLinkPositions?.[d.id]?.y).toBeCloseTo(positions[d.id].y, 10);
        } else {
          expect(reversedLinkPositions?.[d.id]?.y).toBe(positions[d.id].y);
        }
      }

      // Crossings match exact O(E^2) reference grouped by (layer, subrow Y).
      const selection = selectTopologyLayoutLayers(devices);
      if (selection) {
        const subrowMap = new Map<string, { layer: number; y: number; devices: TopologyRoleLayoutDevice[] }>();
        devices.forEach((d, idx) => {
          const layer = selection.layers[idx];
          if (layer === null) return;
          const ry = Math.round(positions[d.id].y * 1000) / 1000;
          const key = `${layer}:${ry}`;
          const entry = subrowMap.get(key) || { layer, y: ry, devices: [] };
          entry.devices.push(d);
          subrowMap.set(key, entry);
        });
        const sortedRows = Array.from(subrowMap.values()).sort((a, b) => a.layer - b.layer || a.y - b.y);
        const rowById = new Map<string, number>();
        const posInRowById = new Map<string, number>();
        const coll = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
        sortedRows.forEach((row, rIdx) => {
          const sorted = [...row.devices].sort((a, b) => positions[a.id].x - positions[b.id].x || coll.compare(String(a.hostname || a.id), String(b.hostname || b.id)));
          sorted.forEach((d, i) => {
            rowById.set(d.id, rIdx);
            posInRowById.set(d.id, i);
          });
        });
        const seen = new Set<string>();
        const pairMap = new Map<string, Array<[number, number]>>();
        for (const l of links) {
          if (l.inferred === true || Number(l.inferred) === 1) continue;
          const rel = String(l.relation_type || '').trim().toUpperCase();
          const srcs = [...(Array.isArray(l.discovery_sources) ? l.discovery_sources : [l.discovery_sources]), l.discovery_source]
            .flatMap((v) => String(v || '').split(/[+,\s]+/u))
            .map((v) => v.trim().toUpperCase())
            .filter(Boolean);
          if (!(rel === 'PHYSICAL' || !rel || srcs.includes('LLDP'))) continue;
          const s = String(l.source_device_id ?? '').trim();
          const t = String(l.target_device_id ?? '').trim();
          if (!s || !t || s === t) continue;
          const [u, v] = [s, t].sort();
          const key = `${u}::${v}`;
          if (seen.has(key)) continue;
          seen.add(key);
          const lu = rowById.get(u);
          const lv = rowById.get(v);
          if (lu === undefined || lv === undefined || lu === lv) continue;
          const upper = lu < lv ? u : v;
          const lower = lu < lv ? v : u;
          const ul = lu < lv ? lu : lv;
          const ll = lu < lv ? lv : lu;
          const pKey = `${ul}:${ll}`;
          const list = pairMap.get(pKey) || [];
          list.push([posInRowById.get(upper)!, posInRowById.get(lower)!]);
          pairMap.set(pKey, list);
        }
        let expectedCrossings = 0;
        pairMap.forEach((pairs) => {
          for (let i = 0; i < pairs.length; i += 1) {
            for (let j = i + 1; j < pairs.length; j += 1) {
              if ((pairs[i][0] - pairs[j][0]) * (pairs[i][1] - pairs[j][1]) < 0) expectedCrossings += 1;
            }
          }
        });
        expect(countTopologyLayerCrossings(devices, links, positions)).toBe(expectedCrossings);
      }

      // Repair is deterministic and preserves structured row Y coordinates.
      const preferred: Record<string, { x: number; y: number }> = {};
      for (const d of devices) {
        if (rng() < 0.85) preferred[d.id] = { x: 50 + Math.floor(rng() * Math.max(100, width - 100)), y: 999 };
      }
      const repairedA = repairTopologyRoleLayeredPositions(devices, positions, preferred, width, height, links);
      const repairedB = repairTopologyRoleLayeredPositions(devices, positions, preferred, width, height, [...links].reverse());
      expect(repairedB).toEqual(repairedA);
      for (const d of devices) {
        expect(repairedA[d.id].y).toBe(positions[d.id].y);
      }
    }
  });

  it('keeps wireless controller band clear of wide rightmost wired device labels on narrow viewports', () => {
    const devices: TopologyRoleLayoutDevice[] = [
      { id: 'dist-1', hostname: 'WH-DC-02-DISTRIBUTION-CORE-SWITCH-01', role: 'distribution' },
      { id: 'dist-2', hostname: 'WH-DC-02-DISTRIBUTION-CORE-SWITCH-02', role: 'distribution' },
      { id: 'acc-1', hostname: 'WH-DC-02-ACCESS-FLOOR-03-RACK-A01-SW01', role: 'access' },
      { id: 'acc-2', hostname: 'WH-DC-02-ACCESS-FLOOR-03-RACK-A01-SW02', role: 'access' },
      { id: 'ac-1', hostname: 'AC-MASTER-01', role: 'wireless_controller' },
    ];
    const links: TopologyRoleLayoutLink[] = [
      lldpLink('dist-1', 'acc-1'),
      lldpLink('dist-2', 'acc-2'),
      lldpLink('dist-1', 'ac-1'),
    ];
    const positions = buildTopologyRoleLayeredPositions(devices, 760, 600, links, 6);
    expect(positions).not.toBeNull();
    const controlLeft = positions!['ac-1'].x - TOPOLOGY_WIRELESS_CONTROL_HALF_WIDTH;
    for (const d of devices.slice(0, 4)) {
      const labelRight = positions![d.id].x + estimateTopologyRoleLabelHalfExtent(d.hostname);
      expect(controlLeft).toBeGreaterThanOrEqual(labelRight + 12);
    }
  });

  it('counts crossings per rendered (layer, subrow Y) instead of flattening multi-subrow tiers to 1D x', () => {
    const devices: TopologyRoleLayoutDevice[] = [
      { id: 'dist-l', hostname: 'DIST-L', role: 'distribution' },
      { id: 'dist-r', hostname: 'DIST-R', role: 'distribution' },
      { id: 'acc-r1', hostname: 'ACC-R1', role: 'access' },
      { id: 'acc-r2', hostname: 'ACC-R2', role: 'access' },
    ];
    const links: TopologyRoleLayoutLink[] = [
      lldpLink('dist-l', 'acc-r2'),
      lldpLink('dist-r', 'acc-r1'),
    ];
    // acc-r1 is on subrow y=300 at x=100; acc-r2 is on subrow y=425 at x=200.
    // On separate subrows, each (dist->subrow) bucket has only 1 edge => 0 crossings,
    // whereas flattening both subrows onto one 1D x-line falsely reports 1 crossing.
    const multiSubrowPositions = {
      'dist-l': { x: 100, y: 100 },
      'dist-r': { x: 200, y: 100 },
      'acc-r1': { x: 100, y: 300 },
      'acc-r2': { x: 200, y: 425 },
    };
    expect(countTopologyLayerCrossings(devices, links, multiSubrowPositions)).toBe(0);
    // When on the same subrow y=300 with crossed X (dist-l(100)->acc-r2(200) and
    // dist-r(200)->acc-r1(100)), it must report 1 crossing.
    const sameRowCrossedPositions = {
      'dist-l': { x: 100, y: 100 },
      'dist-r': { x: 200, y: 100 },
      'acc-r1': { x: 100, y: 300 },
      'acc-r2': { x: 200, y: 300 },
    };
    expect(countTopologyLayerCrossings(devices, links, sameRowCrossedPositions)).toBe(1);
  });
});
