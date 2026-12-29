export interface TopologyGraphNodeRef { id: string;}

export interface TopologyGraphLinkRef { source_device_id: string; target_device_id: string;}

/** The canvas uses one visual rule: mutual evidence is solid, otherwise dashed. */
export const getTopologyLinkEvidenceDash = (link: {evidence_status?: string; reverse_confirmed?: boolean; metadata?: { reverse_seen?: boolean };}): string => {
  if (link.reverse_confirmed || link.metadata?.reverse_seen) return '';
  const raw = link.evidence_status;
  if (raw === 'bidirectional_confirmed') return '';
  if (!raw) return '6,5';
  return String(raw).trim().toLowerCase() === 'bidirectional_confirmed' ? '' : '6,5';
};

/**
 * Resolve link endpoints for D3 without merging rows. The API read model owns
 * link identity and de-duplication; the canvas must render every link row that
 * survives the active device filters.
 */
export const buildTopologyGraphLinks = <
  TNode extends TopologyGraphNodeRef,
  TLink extends TopologyGraphLinkRef,
>(
  nodes: TNode[],
  links: TLink[],
): Array<TLink & { source: TNode; target: TNode }> => {
  const nodeById = new Map<string, TNode>();
  for (let i = 0; i < nodes.length; i += 1) {
    const node = nodes[i];
    nodeById.set(node.id, node);
  }
  const resolvedLinks: Array<TLink & { source: TNode; target: TNode }> = [];
  for (let i = 0; i < links.length; i += 1) {
    const link = links[i];
    const source = nodeById.get(link.source_device_id);
    const target = nodeById.get(link.target_device_id);
    if (!source || !target) continue;
    resolvedLinks.push({ ...link, source, target });
  }
  return resolvedLinks;
};

