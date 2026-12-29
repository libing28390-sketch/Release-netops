export type TopologyLodTier = 'overview' | 'mid' | 'near' | 'fine';

export const TOPOLOGY_LOD_BASE_NODE_SIZE = 58;

/**
 * Bidirectional hysteresis thresholds measured on effective projected node size
 * (`scale * baseNodeSize * dprFactor`, in logical screen pixels).
 *
 * Each boundary separates zoom-in (`enter`) and zoom-out (`exit`) thresholds
 * by a wide deadband (~16–22%) so wheel oscillations near a boundary never flicker.
 */
export const TOPOLOGY_LOD_HYSTERESIS = {
  overviewToMid: { enter: 30, exit: 24, midpoint: 27 },
  midToNear: { enter: 68, exit: 56, midpoint: 62 },
  nearToFine: { enter: 104, exit: 88, midpoint: 96 },
} as const;

export const TOPOLOGY_LOD_TIER_ORDER: readonly TopologyLodTier[] = [
  'overview',
  'mid',
  'near',
  'fine',
] as const;

export const TOPOLOGY_LOD_TIER_LABELS: Record<TopologyLodTier, { zh: string; en: string }> = {
  overview: { zh: '全景', en: 'Overview' },
  mid: { zh: '中景', en: 'Mid' },
  near: { zh: '近景', en: 'Near' },
  fine: { zh: '精细', en: 'Fine' },
};

export interface TopologyLodInput {
  scale: number;
  dpr?: number;
  baseNodeSize?: number;
}

export interface TopologyLodPolicy {
  tier: TopologyLodTier;
  projectedSize: number;
  showSiteSummaries: boolean;
  showSiteAnomalyBadges: boolean;
  showDeviceIcons: boolean;
  showDeviceHostnames: boolean;
  showDeviceNearMetrics: boolean;
  showPortsAndMembers: boolean;
}

export interface TopologyNodeLodOverrideContext {
  smartDetailMode: boolean;
  tier: TopologyLodTier;
  isSelected?: boolean;
  isHovered?: boolean;
  isSearchFocused?: boolean;
  isOverlayHighlighted?: boolean;
  manualShowPorts?: boolean;
}

export interface TopologyNodeLodVisibility {
  showIcon: boolean;
  showHostname: boolean;
  showNearMetrics: boolean;
  showPorts: boolean;
  overridden: boolean;
}

export interface TopologyLinkLodOverrideContext {
  smartDetailMode: boolean;
  tier: TopologyLodTier;
  portLabelMode: 'auto' | 'visible' | 'hidden';
  isSelectedOrFocused?: boolean;
  isHovered?: boolean;
  touchesSearchFocused?: boolean;
  touchesOverlayHighlight?: boolean;
}

/**
 * Compute effective projected screen size of a topology node.
 * Uses `sqrt(clamp(dpr, 1, 3))` so HiDPI displays reveal fine details slightly
 * earlier for sharper typography without collapsing overview zoom into near/fine.
 */
export function computeTopologyProjectedNodeSize({
  scale,
  dpr = 1,
  baseNodeSize = TOPOLOGY_LOD_BASE_NODE_SIZE,
}: TopologyLodInput): number {
  const safeScale = Number.isFinite(scale) && scale > 0 ? scale : 0;
  const safeBase = Number.isFinite(baseNodeSize) && baseNodeSize > 0 ? baseNodeSize : TOPOLOGY_LOD_BASE_NODE_SIZE;
  const clampedDpr = Number.isFinite(dpr) ? Math.max(1, Math.min(3, dpr)) : 1;
  return safeScale * safeBase * Math.sqrt(clampedDpr);
}

/**
 * Resolve the next LOD tier with bidirectional hysteresis.
 * When `currentTier` is null/undefined, evaluates cleanly against midpoints.
 * Multi-tier jumps (e.g., Fit-All <-> 250% zoom) step monotonically across bands.
 */
export function resolveTopologyLodTier(
  input: TopologyLodInput,
  currentTier?: TopologyLodTier | null,
): TopologyLodTier {
  const projected = computeTopologyProjectedNodeSize(input);
  const { overviewToMid, midToNear, nearToFine } = TOPOLOGY_LOD_HYSTERESIS;

  if (!currentTier) {
    if (projected >= nearToFine.midpoint) return 'fine';
    if (projected >= midToNear.midpoint) return 'near';
    if (projected >= overviewToMid.midpoint) return 'mid';
    return 'overview';
  }

  let tier: TopologyLodTier = currentTier;
  // Zooming in: require crossing the higher `enter` threshold for each tier step.
  if (tier === 'overview' && projected >= overviewToMid.enter) tier = 'mid';
  if (tier === 'mid' && projected >= midToNear.enter) tier = 'near';
  if (tier === 'near' && projected >= nearToFine.enter) tier = 'fine';

  // Zooming out: require dropping below the lower `exit` threshold for each tier step.
  if (tier === 'fine' && projected <= nearToFine.exit) tier = 'near';
  if (tier === 'near' && projected <= midToNear.exit) tier = 'mid';
  if (tier === 'mid' && projected <= overviewToMid.exit) tier = 'overview';

  return tier;
}

export function getTopologyLodPolicy(
  input: TopologyLodInput,
  currentTier?: TopologyLodTier | null,
): TopologyLodPolicy {
  const projectedSize = computeTopologyProjectedNodeSize(input);
  const tier = resolveTopologyLodTier(input, currentTier);
  return {
    tier,
    projectedSize,
    showSiteSummaries: true,
    showSiteAnomalyBadges: true,
    showDeviceIcons: tier !== 'overview',
    showDeviceHostnames: tier !== 'overview',
    showDeviceNearMetrics: tier === 'near' || tier === 'fine',
    showPortsAndMembers: tier === 'fine',
  };
}

/**
 * Compute effective visibility for an individual device node.
 * Priority: selected, hovered, search-focused, overlay-highlighted, and manual
 * "Show Ports" ALWAYS override LOD hiding.
 */
export function resolveTopologyNodeLodVisibility(
  ctx: TopologyNodeLodOverrideContext,
): TopologyNodeLodVisibility {
  const overridden = Boolean(
    ctx.isSelected || ctx.isHovered || ctx.isSearchFocused || ctx.isOverlayHighlighted,
  );

  if (!ctx.smartDetailMode) {
    return {
      showIcon: true,
      showHostname: true,
      showNearMetrics: false,
      showPorts: Boolean(ctx.manualShowPorts || ctx.isSelected || ctx.isHovered),
      overridden,
    };
  }

  const showIcon = overridden || ctx.tier !== 'overview';
  const showHostname = overridden || ctx.tier !== 'overview';
  const showNearMetrics = overridden || ctx.tier === 'near' || ctx.tier === 'fine';
  const showPorts = Boolean(
    ctx.manualShowPorts
    || overridden
    || ctx.tier === 'fine',
  );

  return {
    showIcon,
    showHostname,
    showNearMetrics,
    showPorts,
    overridden,
  };
}

/**
 * Compute whether port & aggregate member labels should be shown for a link
 * under the current LOD mode and manual override rules.
 */
export function shouldShowTopologyLinkPorts(ctx: TopologyLinkLodOverrideContext): boolean {
  if (ctx.portLabelMode === 'hidden') return false;
  if (ctx.portLabelMode === 'visible') return true;
  if (ctx.isSelectedOrFocused || ctx.isHovered || ctx.touchesSearchFocused || ctx.touchesOverlayHighlight) {
    return true;
  }
  if (!ctx.smartDetailMode) return false;
  return ctx.tier === 'fine';
}

export function getTopologyLodTierLabel(tier: TopologyLodTier, language = 'zh'): string {
  const zh = !String(language || '').toLowerCase().startsWith('en');
  return zh ? TOPOLOGY_LOD_TIER_LABELS[tier].zh : TOPOLOGY_LOD_TIER_LABELS[tier].en;
}
