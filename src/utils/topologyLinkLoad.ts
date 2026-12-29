import { getTopologyLinkEvidenceDash } from './topologyGraphLinks';

export const TOPOLOGY_LINK_LOAD_TIERS = [
  { key: 'normal', color: '#16a34a', label: '0–<70%', labelZh: '0–<70%' },
  { key: 'elevated', color: '#d97706', label: '70–<85%', labelZh: '70–<85%' },
  { key: 'high', color: '#dc2626', label: '≥85%', labelZh: '≥85%' },
  { key: 'unknown', color: '#64748b', label: 'No data', labelZh: '无数据' },
] as const;

export type TopologyLinkLoadTier = typeof TOPOLOGY_LINK_LOAD_TIERS[number];

export type TopologyLinkLoadKind = 'down' | 'stale' | 'unknown' | 'zero' | 'normal' | 'elevated' | 'high';

export type TopologyLinkSemanticKind = 'down' | 'inferred' | 'unidirectional' | 'aggregation' | 'physical';

export interface TopologyLinkLike {
  operational_state?: string;
  source_interface_snapshot?: unknown;
  target_interface_snapshot?: unknown;
  link_kind?: string;
  source_aggregation_name?: string;
  target_aggregation_name?: string;
  member_count?: number;
  active_member_count?: number;
  members?: unknown[];
  inferred?: boolean;
  evidence_status?: string;
  reverse_confirmed?: boolean;
  metadata?: { reverse_seen?: boolean };
  is_unmanaged?: boolean;
}

export interface TopologyLinkLoadState {
  kind: TopologyLinkLoadKind;
  utilization: number | null;
  tier: TopologyLinkLoadTier;
  isUnknown: boolean;
  isZero: boolean;
  color: string;
}

export interface TopologyLinkVisualSemantics {
  semanticKind: TopologyLinkSemanticKind;
  isDown: boolean;
  isAggregate: boolean;
  isInferredOrUnidirectional: boolean;
  dashArray: string;
  strokeWidthBonus: number;
  overrideColor: string | null;
  badgeSymbol: '×' | 'LAG' | '~' | null;
  label: string;
  loadState: TopologyLinkLoadState;
}

export interface TopologyLinkSemanticLegendItem {
  key: TopologyLinkSemanticKind | 'unknown_load' | 'zero_load';
  color: string;
  dashArray: string;
  strokeWidth: number;
  isAggregate?: boolean;
  badgeSymbol?: '×' | 'LAG' | '~' | null;
  label: string;
}

/** Distinct short break dash for down/interrupted links (NEVER shared with inferred '6,5'). */
export const TOPOLOGY_LINK_DOWN_DASH = '2,4';
/** Distinct long dash for inferred / unidirectional links. */
export const TOPOLOGY_LINK_INFERRED_DASH = '6,5';
/** Distinct crimson color for down/interrupted links. */
export const TOPOLOGY_LINK_DOWN_COLOR = '#b91c1c';
/** Distinct unknown load color (slate, never confused with 0% green). */
export const TOPOLOGY_LINK_UNKNOWN_LOAD_COLOR = '#64748b';

export function isTopologyAggregationLink(link: TopologyLinkLike): boolean {
  return String(link.link_kind || '').toLowerCase() === 'aggregation' && Boolean(
    String(link.source_aggregation_name || '').trim()
    || String(link.target_aggregation_name || '').trim()
    || Number(link.member_count || 0) > 0
    || (Array.isArray(link.members) && link.members.length > 0),
  );
}

export function getTopologyLinkUtilization(link: {
  operational_state?: string;
  source_interface_snapshot?: unknown;
  target_interface_snapshot?: unknown;
}): number | null {
  if (link.operational_state === 'stale' || link.operational_state === 'down') return null;
  const values = [link.source_interface_snapshot, link.target_interface_snapshot]
    .map((snapshot) => {
      if (!snapshot || typeof snapshot !== 'object') return undefined;
      const endpoint = snapshot as { status?: string; maxUtilizationPct?: unknown };
      return endpoint.status === 'down' ? undefined : endpoint.maxUtilizationPct;
    })
    .filter((value): value is number => typeof value === 'number' && Number.isFinite(value) && value >= 0);
  return values.length ? Math.max(...values) : null;
}

export function getTopologyLinkLoadTier(utilization: number | null): TopologyLinkLoadTier {
  if (utilization === null || !Number.isFinite(utilization) || utilization < 0) {
    return TOPOLOGY_LINK_LOAD_TIERS[3];
  }
  if (utilization >= 85) return TOPOLOGY_LINK_LOAD_TIERS[2];
  if (utilization >= 70) return TOPOLOGY_LINK_LOAD_TIERS[1];
  return TOPOLOGY_LINK_LOAD_TIERS[0];
}

export function formatTopologyLinkUtilization(utilization: number): string {
  if (!Number.isFinite(utilization) || utilization < 0) return '—';
  if (utilization > 0 && utilization < 0.1) return '<0.1%';
  return `${Math.floor(utilization * 10) / 10}%`;
}

/**
 * Format link utilization while NEVER collapsing unknown/null load to `0%`.
 */
export function formatTopologyLinkLoadLabel(utilization: number | null | undefined, language = 'zh'): string {
  const zh = !String(language || '').toLowerCase().startsWith('en');
  if (utilization === null || utilization === undefined || !Number.isFinite(utilization) || utilization < 0) {
    return zh ? '负载未知' : 'Unknown load';
  }
  return formatTopologyLinkUtilization(utilization);
}

export function getTopologyLinkLoadState(link: TopologyLinkLike): TopologyLinkLoadState {
  const state = String(link.operational_state || '').trim().toLowerCase();
  if (state === 'down') {
    return {
      kind: 'down',
      utilization: null,
      tier: TOPOLOGY_LINK_LOAD_TIERS[3],
      isUnknown: true,
      isZero: false,
      color: TOPOLOGY_LINK_DOWN_COLOR,
    };
  }
  if (state === 'stale') {
    return {
      kind: 'stale',
      utilization: null,
      tier: TOPOLOGY_LINK_LOAD_TIERS[3],
      isUnknown: true,
      isZero: false,
      color: TOPOLOGY_LINK_UNKNOWN_LOAD_COLOR,
    };
  }
  const utilization = getTopologyLinkUtilization(link);
  const tier = getTopologyLinkLoadTier(utilization);
  if (utilization === null) {
    return {
      kind: 'unknown',
      utilization: null,
      tier,
      isUnknown: true,
      isZero: false,
      color: TOPOLOGY_LINK_UNKNOWN_LOAD_COLOR,
    };
  }
  if (utilization === 0) {
    return {
      kind: 'zero',
      utilization: 0,
      tier,
      isUnknown: false,
      isZero: true,
      color: tier.color,
    };
  }
  const kind: TopologyLinkLoadKind = utilization >= 85 ? 'high' : utilization >= 70 ? 'elevated' : 'normal';
  return {
    kind,
    utilization,
    tier,
    isUnknown: false,
    isZero: false,
    color: tier.color,
  };
}

/**
 * Resolve complete line semantics separating:
 * - down/interrupted (`2,4` break dash + crimson `#b91c1c` + `×` marker)
 * - inferred/unidirectional evidence (`6,5` long dash + `~` marker)
 * - aggregate/LAG (thicker double-track width + `LAG` badge)
 * - confirmed physical (solid line)
 * Down/interrupted links NEVER share the inferred `'6,5'` dash pattern.
 */
export function getTopologyLinkVisualSemantics(
  link: TopologyLinkLike,
  language = 'zh',
): TopologyLinkVisualSemantics {
  const zh = !String(language || '').toLowerCase().startsWith('en');
  const opState = String(link.operational_state || '').trim().toLowerCase();
  const isDown = opState === 'down';
  const isAggregate = isTopologyAggregationLink(link);
  const evidenceDash = getTopologyLinkEvidenceDash(link);
  const isInferred = Boolean(link.inferred);
  const isUnidirectional = !isInferred && evidenceDash !== '';
  const loadState = getTopologyLinkLoadState(link);

  if (isDown) {
    return {
      semanticKind: 'down',
      isDown: true,
      isAggregate,
      isInferredOrUnidirectional: isInferred || isUnidirectional,
      dashArray: TOPOLOGY_LINK_DOWN_DASH,
      strokeWidthBonus: isAggregate ? 1.0 : 0.4,
      overrideColor: TOPOLOGY_LINK_DOWN_COLOR,
      badgeSymbol: '×',
      label: zh ? '链路中断' : 'Link down',
      loadState,
    };
  }

  if (isAggregate) {
    return {
      semanticKind: 'aggregation',
      isDown: false,
      isAggregate: true,
      isInferredOrUnidirectional: isInferred || isUnidirectional,
      dashArray: evidenceDash,
      strokeWidthBonus: 1.4,
      overrideColor: null,
      badgeSymbol: 'LAG',
      label: zh ? '链路聚合' : 'Aggregate LAG',
      loadState,
    };
  }

  if (isInferred) {
    return {
      semanticKind: 'inferred',
      isDown: false,
      isAggregate: false,
      isInferredOrUnidirectional: true,
      dashArray: TOPOLOGY_LINK_INFERRED_DASH,
      strokeWidthBonus: 0,
      overrideColor: null,
      badgeSymbol: '~',
      label: zh ? '推断链路' : 'Inferred link',
      loadState,
    };
  }

  if (isUnidirectional) {
    return {
      semanticKind: 'unidirectional',
      isDown: false,
      isAggregate: false,
      isInferredOrUnidirectional: true,
      dashArray: TOPOLOGY_LINK_INFERRED_DASH,
      strokeWidthBonus: 0,
      overrideColor: null,
      badgeSymbol: '~',
      label: zh ? '单向证据' : 'Unidirectional evidence',
      loadState,
    };
  }

  return {
    semanticKind: 'physical',
    isDown: false,
    isAggregate: false,
    isInferredOrUnidirectional: false,
    dashArray: '',
    strokeWidthBonus: 0,
    overrideColor: null,
    badgeSymbol: null,
    label: zh ? '双向物理链路' : 'Confirmed physical',
    loadState,
  };
}

export function getTopologyLinkSemanticLegendItems(language = 'zh'): TopologyLinkSemanticLegendItem[] {
  const zh = !String(language || '').toLowerCase().startsWith('en');
  return [
    {
      key: 'physical',
      color: '#334155',
      dashArray: '',
      strokeWidth: 2.5,
      badgeSymbol: null,
      label: zh ? '物理确认' : 'Confirmed',
    },
    {
      key: 'aggregation',
      color: '#0369a1',
      dashArray: '',
      strokeWidth: 4.2,
      isAggregate: true,
      badgeSymbol: 'LAG',
      label: zh ? '链路聚合' : 'Aggregate',
    },
    {
      key: 'inferred',
      color: '#475569',
      dashArray: TOPOLOGY_LINK_INFERRED_DASH,
      strokeWidth: 2.4,
      badgeSymbol: '~',
      label: zh ? '推断/单向' : 'Inferred/1-way',
    },
    {
      key: 'down',
      color: TOPOLOGY_LINK_DOWN_COLOR,
      dashArray: TOPOLOGY_LINK_DOWN_DASH,
      strokeWidth: 2.8,
      badgeSymbol: '×',
      label: zh ? '链路中断' : 'Down',
    },
  ];
}
