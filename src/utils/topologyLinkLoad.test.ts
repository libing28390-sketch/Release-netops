import { describe, expect, it } from 'vitest';
import {
  formatTopologyLinkLoadLabel,
  formatTopologyLinkUtilization,
  getTopologyLinkLoadState,
  getTopologyLinkLoadTier,
  getTopologyLinkSemanticLegendItems,
  getTopologyLinkUtilization,
  getTopologyLinkVisualSemantics,
  TOPOLOGY_LINK_DOWN_COLOR,
  TOPOLOGY_LINK_DOWN_DASH,
  TOPOLOGY_LINK_INFERRED_DASH,
  TOPOLOGY_LINK_LOAD_TIERS,
  TOPOLOGY_LINK_UNKNOWN_LOAD_COLOR,
} from './topologyLinkLoad';

describe('topology link load', () => {
  it('distinguishes a small nonzero reading from zero', () => {
    expect(formatTopologyLinkUtilization(0)).toBe('0%');
    expect(formatTopologyLinkUtilization(0.02)).toBe('<0.1%');
    expect(formatTopologyLinkUtilization(84.99)).toBe('84.9%');
  });
  it('uses the higher measured endpoint and preserves a valid zero', () => {
    expect(getTopologyLinkUtilization({ source_interface_snapshot: { maxUtilizationPct: 52 }, target_interface_snapshot: { maxUtilizationPct: 89 }, })).toBe(89);
    expect(getTopologyLinkUtilization({ source_interface_snapshot: { maxUtilizationPct: 0 }, target_interface_snapshot: null, })).toBe(0);
  });
  it('excludes missing, invalid, down, and stale measurements', () => {
    expect(getTopologyLinkUtilization({
      source_interface_snapshot: { maxUtilizationPct: Number.NaN },
      target_interface_snapshot: { status: 'down', maxUtilizationPct: 95 },
    })).toBeNull();
    for (const operational_state of ['down', 'stale']) {
      expect(getTopologyLinkUtilization({ operational_state, source_interface_snapshot: { maxUtilizationPct: 95 }, })).toBeNull();
    }
  });
  it('uses inclusive lower boundaries for orange and red', () => {
    expect(getTopologyLinkLoadTier(null)).toBe(TOPOLOGY_LINK_LOAD_TIERS[3]);
    expect(getTopologyLinkLoadTier(69.99)).toBe(TOPOLOGY_LINK_LOAD_TIERS[0]);
    expect(getTopologyLinkLoadTier(70)).toBe(TOPOLOGY_LINK_LOAD_TIERS[1]);
    expect(getTopologyLinkLoadTier(84.99)).toBe(TOPOLOGY_LINK_LOAD_TIERS[1]);
    expect(getTopologyLinkLoadTier(85)).toBe(TOPOLOGY_LINK_LOAD_TIERS[2]);
  });

  it('never treats unknown/null load as 0% and distinguishes unknown vs 0% vs high load vs down', () => {
    expect(formatTopologyLinkLoadLabel(null, 'zh')).toBe('负载未知');
    expect(formatTopologyLinkLoadLabel(null, 'en')).toBe('Unknown load');
    expect(formatTopologyLinkLoadLabel(0, 'zh')).toBe('0%');
    expect(formatTopologyLinkLoadLabel(92.4, 'en')).toBe('92.4%');

    const unknownState = getTopologyLinkLoadState({ operational_state: 'up' });
    const zeroState = getTopologyLinkLoadState({ operational_state: 'up', source_interface_snapshot: { maxUtilizationPct: 0 } });
    const highState = getTopologyLinkLoadState({ operational_state: 'up', source_interface_snapshot: { maxUtilizationPct: 91 } });
    const downState = getTopologyLinkLoadState({ operational_state: 'down', source_interface_snapshot: { maxUtilizationPct: 91 } });

    expect(unknownState.kind).toBe('unknown');
    expect(unknownState.isUnknown).toBe(true);
    expect(unknownState.isZero).toBe(false);
    expect(unknownState.color).toBe(TOPOLOGY_LINK_UNKNOWN_LOAD_COLOR);

    expect(zeroState.kind).toBe('zero');
    expect(zeroState.isUnknown).toBe(false);
    expect(zeroState.isZero).toBe(true);
    expect(zeroState.color).toBe(TOPOLOGY_LINK_LOAD_TIERS[0].color);
    expect(zeroState.color).not.toBe(unknownState.color);

    expect(highState.kind).toBe('high');
    expect(highState.color).toBe(TOPOLOGY_LINK_LOAD_TIERS[2].color);

    expect(downState.kind).toBe('down');
    expect(downState.utilization).toBeNull();
    expect(downState.color).toBe(TOPOLOGY_LINK_DOWN_COLOR);
  });

  it('separates physical, aggregate, inferred/unidirectional, and down link dash & badge semantics', () => {
    const physical = getTopologyLinkVisualSemantics({ operational_state: 'up', evidence_status: 'bidirectional_confirmed' }, 'zh');
    const aggregate = getTopologyLinkVisualSemantics({
      operational_state: 'up', evidence_status: 'bidirectional_confirmed',
      link_kind: 'aggregation', source_aggregation_name: 'Eth-Trunk1', member_count: 2,
    }, 'zh');
    const inferred = getTopologyLinkVisualSemantics({ operational_state: 'up', inferred: true, evidence_status: 'single_sided_evidence' }, 'zh');
    const unidirectional = getTopologyLinkVisualSemantics({ operational_state: 'up', evidence_status: 'single_sided_evidence' }, 'zh');
    const down = getTopologyLinkVisualSemantics({ operational_state: 'down', evidence_status: 'bidirectional_confirmed' }, 'zh');

    expect(physical.semanticKind).toBe('physical');
    expect(physical.dashArray).toBe('');
    expect(aggregate.semanticKind).toBe('aggregation');
    expect(aggregate.isAggregate).toBe(true);
    expect(aggregate.strokeWidthBonus).toBeGreaterThan(0);
    expect(aggregate.badgeSymbol).toBe('LAG');

    expect(inferred.semanticKind).toBe('inferred');
    expect(inferred.dashArray).toBe(TOPOLOGY_LINK_INFERRED_DASH);
    expect(unidirectional.semanticKind).toBe('unidirectional');
    expect(unidirectional.dashArray).toBe(TOPOLOGY_LINK_INFERRED_DASH);

    expect(down.semanticKind).toBe('down');
    expect(down.isDown).toBe(true);
    expect(down.dashArray).toBe(TOPOLOGY_LINK_DOWN_DASH);
    // CRITICAL: down/interrupted link MUST NOT share the same dashed line as inferred evidence
    expect(down.dashArray).not.toBe(inferred.dashArray);
    expect(down.badgeSymbol).toBe('×');
    expect(down.overrideColor).toBe(TOPOLOGY_LINK_DOWN_COLOR);

    const legend = getTopologyLinkSemanticLegendItems('zh');
    expect(legend.map((i) => i.key)).toEqual(['physical', 'aggregation', 'inferred', 'down']);
    expect(legend.find((i) => i.key === 'down')?.dashArray).not.toBe(legend.find((i) => i.key === 'inferred')?.dashArray);
  });
});

