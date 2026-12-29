import { describe, expect, it } from 'vitest';
import { buildTopologyGraphLinks, getTopologyLinkEvidenceDash } from './topologyGraphLinks';

describe('buildTopologyGraphLinks', () => {
  it('preserves distinct physical links between the same devices', () => {
    const devices = [{ id: 'a' }, { id: 'b' }];
    const links = [
      { id: 'link-1', source_device_id: 'a', target_device_id: 'b', source_port: 'GE1/0/1', target_port: 'GE1/0/2' },
      { id: 'link-2', source_device_id: 'a', target_device_id: 'b', source_port: 'GE1/0/2', target_port: 'GE1/0/1' },
    ];
    const graphLinks = buildTopologyGraphLinks(devices, links);
    expect(graphLinks).toHaveLength(2);
    expect(graphLinks.map((link) => link.id)).toEqual(['link-1', 'link-2']);
    expect(graphLinks.every((link) => link.source === devices[0] && link.target === devices[1])).toBe(true);
  });
  it('skips a link only when one of its endpoint devices is absent', () => {
    const devices = [{ id: 'a' }, { id: 'b' }];
    const links = [ { id: 'visible', source_device_id: 'a', target_device_id: 'b' }, { id: 'missing-peer', source_device_id: 'a', target_device_id: 'unknown' }, ];
    expect(buildTopologyGraphLinks(devices, links).map((link) => link.id)).toEqual(['visible']);
  });
});

describe('getTopologyLinkEvidenceDash', () => {
  it('uses a solid line only for mutual confirmation and one dashed pattern otherwise', () => {
    expect(getTopologyLinkEvidenceDash({ evidence_status: 'bidirectional_confirmed' })).toBe('');
    expect(getTopologyLinkEvidenceDash({ evidence_status: 'single_sided_evidence' })).toBe('6,5');
    expect(getTopologyLinkEvidenceDash({ evidence_status: 'neighbor_mismatch' })).toBe('6,5');
    expect(getTopologyLinkEvidenceDash({ evidence_status: 'stale' })).toBe('6,5');
    expect(getTopologyLinkEvidenceDash({ evidence_status: 'unknown' })).toBe('6,5');
    expect(getTopologyLinkEvidenceDash({ reverse_confirmed: true })).toBe('');
    expect(getTopologyLinkEvidenceDash({ metadata: { reverse_seen: true } })).toBe('');
    expect(getTopologyLinkEvidenceDash({ evidence_status: '  BIDIRECTIONAL_CONFIRMED ' })).toBe('');
  });
});

describe('100-seed link projection parity', () => {
  it('preserves parallel, logical, and aggregate links identically across 100 seeds', () => {
    const mulberry32 = (seed: number) => {
      let a = seed >>> 0;
      return () => {
        a = (a + 0x6d2b79f5) >>> 0;
        let t = Math.imul(a ^ (a >>> 15), 1 | a);
        t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
      };
    };
    for (let seed = 0; seed < 100; seed += 1) {
      const rng = mulberry32(seed + 4242);
      const nodeCount = 10 + Math.floor(rng() * 40);
      const nodes = Array.from({ length: nodeCount }, (_, i) => ({ id: `dev-${i}`, label: `SW-${i}` }));
      const nodeMap = new Map(nodes.map((n) => [n.id, n]));
      const linkCount = 20 + Math.floor(rng() * 80);
      const statuses = ['bidirectional_confirmed', 'single_sided_evidence', 'neighbor_mismatch', 'stale', ' BIDIRECTIONAL_CONFIRMED ', ''];
      const links = Array.from({ length: linkCount }, (_, i) => {
        const s = rng() < 0.9 ? `dev-${Math.floor(rng() * nodeCount)}` : `missing-${i}`;
        const t = rng() < 0.9 ? `dev-${Math.floor(rng() * nodeCount)}` : `missing-t-${i}`;
        return {
          id: `lnk-${i}`,
          source_device_id: s,
          target_device_id: t,
          relation_type: i % 4 === 0 ? 'L3_NEIGHBOR' : 'PHYSICAL',
          link_kind: i % 5 === 0 ? 'aggregation' : 'physical',
          evidence_status: statuses[Math.floor(rng() * statuses.length)],
          reverse_confirmed: rng() < 0.15,
          metadata: rng() < 0.15 ? { reverse_seen: true } : undefined,
        };
      });
      const projected = buildTopologyGraphLinks(nodes, links);
      const expected = links
        .filter((l) => nodeMap.has(l.source_device_id) && nodeMap.has(l.target_device_id))
        .map((l) => ({ ...l, source: nodeMap.get(l.source_device_id)!, target: nodeMap.get(l.target_device_id)! }));
      expect(projected).toEqual(expected);
      projected.forEach((l, idx) => {
        expect(l.source).toBe(expected[idx].source);
        expect(l.target).toBe(expected[idx].target);
        const expectedDash = (
          String(l.evidence_status || '').trim().toLowerCase() === 'bidirectional_confirmed'
          || Boolean(l.reverse_confirmed || l.metadata?.reverse_seen)
        ) ? '' : '6,5';
        expect(getTopologyLinkEvidenceDash(l)).toBe(expectedDash);
      });
    }
  });
});

