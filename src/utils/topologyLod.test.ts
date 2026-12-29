import { describe, expect, it } from 'vitest';
import {
  computeTopologyProjectedNodeSize,
  getTopologyLodPolicy,
  getTopologyLodTierLabel,
  resolveTopologyLodTier,
  resolveTopologyNodeLodVisibility,
  shouldShowTopologyLinkPorts,
  TOPOLOGY_LOD_BASE_NODE_SIZE,
  TOPOLOGY_LOD_HYSTERESIS,
  type TopologyLodTier,
} from './topologyLod';

describe('topologyLod engine & bidirectional hysteresis', () => {
  it('computes effective projected screen size from scale, base node size, and clamped DPR', () => {
    const dpr1 = computeTopologyProjectedNodeSize({ scale: 1, dpr: 1 });
    const dpr2 = computeTopologyProjectedNodeSize({ scale: 1, dpr: 2 });
    const dprExtreme = computeTopologyProjectedNodeSize({ scale: 1, dpr: 10 });
    expect(dpr1).toBe(TOPOLOGY_LOD_BASE_NODE_SIZE);
    expect(dpr2).toBeCloseTo(TOPOLOGY_LOD_BASE_NODE_SIZE * Math.SQRT2, 5);
    expect(dprExtreme).toBeCloseTo(TOPOLOGY_LOD_BASE_NODE_SIZE * Math.sqrt(3), 5);
    expect(computeTopologyProjectedNodeSize({ scale: Number.NaN, dpr: 1 })).toBe(0);
  });

  it('resolves all four LOD tiers cleanly from initial evaluation', () => {
    expect(resolveTopologyLodTier({ scale: 0.3, dpr: 1 })).toBe('overview');
    expect(resolveTopologyLodTier({ scale: 0.75, dpr: 1 })).toBe('mid');
    expect(resolveTopologyLodTier({ scale: 1.3, dpr: 1 })).toBe('near');
    expect(resolveTopologyLodTier({ scale: 2.0, dpr: 1 })).toBe('fine');

    expect(getTopologyLodPolicy({ scale: 0.3, dpr: 1 })).toMatchObject({
      tier: 'overview',
      showSiteSummaries: true,
      showSiteAnomalyBadges: true,
      showDeviceIcons: false,
      showDeviceHostnames: false,
      showDeviceNearMetrics: false,
      showPortsAndMembers: false,
    });
    expect(getTopologyLodPolicy({ scale: 0.75, dpr: 1 })).toMatchObject({
      tier: 'mid',
      showDeviceIcons: true,
      showDeviceHostnames: true,
      showDeviceNearMetrics: false,
      showPortsAndMembers: false,
    });
    expect(getTopologyLodPolicy({ scale: 1.3, dpr: 1 })).toMatchObject({
      tier: 'near',
      showDeviceIcons: true,
      showDeviceHostnames: true,
      showDeviceNearMetrics: true,
      showPortsAndMembers: false,
    });
    expect(getTopologyLodPolicy({ scale: 2.0, dpr: 1 })).toMatchObject({
      tier: 'fine',
      showDeviceIcons: true,
      showDeviceHostnames: true,
      showDeviceNearMetrics: true,
      showPortsAndMembers: true,
    });
  });

  it('prevents flickering across 30 rapid wheel oscillations inside every hysteresis deadband', () => {
    const boundaries: Array<{ lower: TopologyLodTier; upper: TopologyLodTier; enter: number; exit: number }> = [
      { lower: 'overview', upper: 'mid', ...TOPOLOGY_LOD_HYSTERESIS.overviewToMid },
      { lower: 'mid', upper: 'near', ...TOPOLOGY_LOD_HYSTERESIS.midToNear },
      { lower: 'near', upper: 'fine', ...TOPOLOGY_LOD_HYSTERESIS.nearToFine },
    ];

    for (const { lower, upper, enter, exit } of boundaries) {
      // Starting from lower tier, oscillating inside (exit, enter) 30 times MUST stay on lower tier
      let tier: TopologyLodTier = lower;
      let transitions = 0;
      for (let step = 0; step < 30; step += 1) {
        const projected = step % 2 === 0 ? enter - 0.5 : exit + 0.5;
        const scale = projected / TOPOLOGY_LOD_BASE_NODE_SIZE;
        const next = resolveTopologyLodTier({ scale, dpr: 1 }, tier);
        if (next !== tier) transitions += 1;
        tier = next;
      }
      expect(transitions).toBe(0);
      expect(tier).toBe(lower);

      // Crossing above enter transitions once to upper; then 30 oscillations inside (exit, enter) stay on upper
      tier = resolveTopologyLodTier({ scale: (enter + 1) / TOPOLOGY_LOD_BASE_NODE_SIZE, dpr: 1 }, tier);
      expect(tier).toBe(upper);
      transitions = 0;
      for (let step = 0; step < 30; step += 1) {
        const projected = step % 2 === 0 ? exit + 0.5 : enter - 0.5;
        const scale = projected / TOPOLOGY_LOD_BASE_NODE_SIZE;
        const next = resolveTopologyLodTier({ scale, dpr: 1 }, tier);
        if (next !== tier) transitions += 1;
        tier = next;
      }
      expect(transitions).toBe(0);
      expect(tier).toBe(upper);

      // Dropping below exit transitions cleanly back to lower
      tier = resolveTopologyLodTier({ scale: (exit - 1) / TOPOLOGY_LOD_BASE_NODE_SIZE, dpr: 1 }, tier);
      expect(tier).toBe(lower);
    }
  });

  it('supports multi-tier jumps cleanly (overview -> fine and fine -> overview)', () => {
    expect(resolveTopologyLodTier({ scale: 2.2, dpr: 1 }, 'overview')).toBe('fine');
    expect(resolveTopologyLodTier({ scale: 0.25, dpr: 1 }, 'fine')).toBe('overview');
  });

  it('always overrides LOD hiding for selected, hovered, search-focused, overlay-highlighted, and manual Show Ports', () => {
    // Baseline mode (smartDetailMode=false) never hides icons/hostnames
    expect(resolveTopologyNodeLodVisibility({ smartDetailMode: false, tier: 'overview' })).toEqual({
      showIcon: true,
      showHostname: true,
      showNearMetrics: false,
      showPorts: false,
      overridden: false,
    });

    // Overview hides un-overridden devices
    expect(resolveTopologyNodeLodVisibility({ smartDetailMode: true, tier: 'overview' })).toMatchObject({
      showIcon: false,
      showHostname: false,
      showNearMetrics: false,
      showPorts: false,
    });

    // Selected, hovered, search-focused each force full visibility at overview
    for (const override of [
      { isSelected: true },
      { isHovered: true },
      { isSearchFocused: true },
      { isOverlayHighlighted: true },
    ]) {
      expect(resolveTopologyNodeLodVisibility({ smartDetailMode: true, tier: 'overview', ...override })).toMatchObject({
        showIcon: true,
        showHostname: true,
        showNearMetrics: true,
        showPorts: true,
        overridden: true,
      });
    }

    // Manual "Show Ports" ALWAYS shows ports even in overview tier
    expect(shouldShowTopologyLinkPorts({
      smartDetailMode: true,
      tier: 'overview',
      portLabelMode: 'visible',
    })).toBe(true);
    // Fine tier shows ports automatically in 'auto' mode, but respects explicit 'hidden'
    expect(shouldShowTopologyLinkPorts({
      smartDetailMode: true,
      tier: 'fine',
      portLabelMode: 'auto',
    })).toBe(true);
    expect(shouldShowTopologyLinkPorts({
      smartDetailMode: true,
      tier: 'fine',
      portLabelMode: 'hidden',
    })).toBe(false);
    // Baseline (smartDetailMode=false) does NOT auto-expand ports at fine tier
    expect(shouldShowTopologyLinkPorts({
      smartDetailMode: false,
      tier: 'fine',
      portLabelMode: 'auto',
    })).toBe(false);
  });

  it('provides localized tier labels', () => {
    expect(getTopologyLodTierLabel('overview', 'zh')).toBe('全景');
    expect(getTopologyLodTierLabel('fine', 'en')).toBe('Fine');
  });
});
