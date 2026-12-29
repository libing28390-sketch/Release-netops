import { canonicalTopologyRole, topologyRoleVisualTier } from '../domain/topologyRoles';

export type TopologyRoleLayoutDevice = {id: string; hostname?: string; role?: unknown; role_identity?: unknown; device_category?: unknown;};
export type TopologyRoleLayoutPoint = {x: number; y: number;};

export type TopologyRoleLayoutLink = {
  source_device_id?: unknown;
  target_device_id?: unknown;
  relation_type?: unknown;
  discovery_source?: unknown;
  discovery_sources?: unknown;
  inferred?: unknown;
};

export type TopologyLayerSource = 'role';

export type TopologyLayerSelection = {layers: Array<number | null>; source: TopologyLayerSource;};

const getRoleLayer = (device: TopologyRoleLayoutDevice): number | null => {
  const role1 = canonicalTopologyRole(device.role_identity);
  if (role1 && role1 !== 'unknown') {
    const layer1 = topologyRoleVisualTier(role1);
    if (layer1 !== null) return layer1;
  }
  const role2 = canonicalTopologyRole(device.role);
  if (role2 && role2 !== 'unknown') {
    const layer2 = topologyRoleVisualTier(role2);
    if (layer2 !== null) return layer2;
  }
  const role3 = canonicalTopologyRole(device.device_category);
  if (role3 && role3 !== 'unknown') {
    const layer3 = topologyRoleVisualTier(role3);
    if (layer3 !== null) return layer3;
  }
  return null;
};

export const topologyDeviceRole = (device: TopologyRoleLayoutDevice): string => {
  const role1 = canonicalTopologyRole(device.role_identity);
  if (role1 && role1 !== 'unknown') return role1;
  const role2 = canonicalTopologyRole(device.role);
  if (role2 && role2 !== 'unknown') return role2;
  const role3 = canonicalTopologyRole(device.device_category);
  if (role3 && role3 !== 'unknown') return role3;
  return 'unknown';
};

export const isTopologyWirelessController = (device: TopologyRoleLayoutDevice): boolean => ( topologyDeviceRole(device) === 'wireless_controller' );

const wirelessMainWidth = (width: number): number => ( width - (width >= 700 ? Math.min(320, Math.max(240, width * 0.24)) : width * 0.42) );

export const TOPOLOGY_WIRELESS_CONTROL_HALF_WIDTH = 118;
export const TOPOLOGY_SITE_SIDE_PADDING = 88;

/**
 * Use only explicit device roles for visual hierarchy. Link structure does
 * not create user-facing hierarchy rows.
 */
export const selectTopologyLayoutLayers = (
  devices: TopologyRoleLayoutDevice[],
): TopologyLayerSelection | null => {
  const count = devices.length;
  const roleLayers = new Array<number | null>(count);
  let firstLayer: number | null = null;
  let hasDistinctLayers = false;
  let maxLayer = Number.NEGATIVE_INFINITY;
  for (let i = 0; i < count; i += 1) {
    const layer = getRoleLayer(devices[i]);
    roleLayers[i] = layer;
    if (layer !== null) {
      if (firstLayer === null) firstLayer = layer;
      else if (layer !== firstLayer) hasDistinctLayers = true;
      if (layer > maxLayer) maxLayer = layer;
    }
  }
  if (hasDistinctLayers) {
    // A missing role is not evidence that the device belongs to the highest
    // known tier. Putting it there makes blank/UNKNOWN assets share a row with
    // access devices and causes the row separator labels to overlap. Reserve
    // the next visual tier for those devices instead.
    const fallbackLayer = Math.max(4, maxLayer + 1);
    for (let i = 0; i < count; i += 1) {
      if (roleLayers[i] === null) roleLayers[i] = fallbackLayer;
    }
    return { layers: roleLayers, source: 'role' };
  }
  return null;
};

const clampPosition = (value: number, min: number, max: number) => Math.max(min, Math.min(max, value));
const MIN_NODE_CENTER_GAP = 72;
const NODE_LABEL_GAP = 12;
const MAX_NODES_PER_TOPOLOGY_ROW = 6;
const MIN_TOPOLOGY_SUBROW_GAP = 160;
const MIN_WIRED_ACCESS_SUBROW_GAP = 125;
const MAX_TOPOLOGY_NODE_LABEL_WIDTH = 220;
const TOPOLOGY_NODE_LABEL_MARGIN = MAX_TOPOLOGY_NODE_LABEL_WIDTH / 2 + 12;

const normalizeMaxNodesPerRow = (maxNodesPerRow: number): number => ( Number.isFinite(maxNodesPerRow) ? Math.max(1, Math.floor(maxNodesPerRow)) : MAX_NODES_PER_TOPOLOGY_ROW );

const estimateTopologyLabelWidth = (value: unknown): number => {
  const text = String(value || '').trim();
  let width = 0;
  for (let i = 0; i < text.length;) {
    const cp = text.codePointAt(i)!;
    const isWide = (cp >= 0x2e80 && cp <= 0x9fff)
      || (cp >= 0xf900 && cp <= 0xfaff)
      || (cp >= 0xff00 && cp <= 0xffef);
    width += isWide ? 12 : 7.2;
    i += cp > 0xffff ? 2 : 1;
  }
  return Math.max(56, Math.min(MAX_TOPOLOGY_NODE_LABEL_WIDTH, Math.ceil(width + 16)));
};

/**
 * Estimate the horizontal half-width (including inter-label gap) needed to
 * keep a device's bold uppercase hostname clear of neighboring role-band
 * dividers or the wireless controller gutter.
 */
export const estimateTopologyRoleLabelHalfExtent = (hostname: unknown): number => (
  Math.max(MIN_NODE_CENTER_GAP / 2, estimateTopologyLabelWidth(hostname) / 2)
);

const getCachedLabelWidth = (
  device: TopologyRoleLayoutDevice,
  widthCache?: Map<TopologyRoleLayoutDevice, number>,
): number => {
  if (!widthCache) return estimateTopologyLabelWidth(device.hostname);
  let width = widthCache.get(device);
  if (width === undefined) {
    width = estimateTopologyLabelWidth(device.hostname);
    widthCache.set(device, width);
  }
  return width;
};

const getTopologyRowLabelMargin = (
  devices: TopologyRoleLayoutDevice[],
  widthCache?: Map<TopologyRoleLayoutDevice, number>,
): number => {
  if (devices.length === 0) return TOPOLOGY_NODE_LABEL_MARGIN;
  let largest = 48;
  for (let i = 0; i < devices.length; i += 1) {
    const margin = getCachedLabelWidth(devices[i], widthCache) / 2 + NODE_LABEL_GAP;
    if (margin > largest) largest = margin;
  }
  return largest;
};

const getTopologyRowSideInset = (width: number, labelMargin: number): number => (
  labelMargin > 48
    ? Math.min(width * 0.32, Math.max(72, width * 0.06, labelMargin))
    : Math.min(72, Math.max(48, width * 0.06))
);

const getTopologyRowCapacity = (
  devices: TopologyRoleLayoutDevice[],
  width: number,
  maxNodesPerRow: number,
  labelMargin = getTopologyRowLabelMargin(devices),
  layerGap = MIN_TOPOLOGY_SUBROW_GAP,
  widthCache?: Map<TopologyRoleLayoutDevice, number>,
): number => {
  const rowCeiling = normalizeMaxNodesPerRow(maxNodesPerRow);
  if (devices.length === 0) return rowCeiling;
  const sideInset = getTopologyRowSideInset(width, labelMargin);
  const availableWidth = Math.max(0, width - sideInset * 2);
  let widestLabel = 56;
  for (let i = 0; i < devices.length; i += 1) {
    const w = getCachedLabelWidth(devices[i], widthCache);
    if (w > widestLabel) widestLabel = w;
  }
  const requiredCenterGap = Math.max(MIN_NODE_CENTER_GAP, widestLabel + NODE_LABEL_GAP);
  const maxCenterGap = Math.max(250, Math.min(width * 0.42, layerGap * 3.2));
  const widthCapacity = requiredCenterGap > maxCenterGap ? 1 : Math.max(1, Math.floor(availableWidth / requiredCenterGap) + 1);
  return Math.min(rowCeiling, widthCapacity);
};

const isFinitePoint = (point: TopologyRoleLayoutPoint | undefined): point is TopologyRoleLayoutPoint => ( Number.isFinite(point?.x) && Number.isFinite(point?.y) );

const getNodeHalfExtent = (
  device: TopologyRoleLayoutDevice,
  widthCache?: Map<TopologyRoleLayoutDevice, number>,
): number => ( Math.max(MIN_NODE_CENTER_GAP / 2, getCachedLabelWidth(device, widthCache) / 2) );

const deviceOrder = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
const compareDevices = (left: TopologyRoleLayoutDevice, right: TopologyRoleLayoutDevice) => (
  deviceOrder.compare(String(left.hostname || left.id), String(right.hostname || right.id))
);

const sortDevicesByOrder = (devices: TopologyRoleLayoutDevice[]): TopologyRoleLayoutDevice[] => {
  const count = devices.length;
  if (count <= 1) return devices.slice();
  const keys = new Array<string>(count);
  const indices = new Array<number>(count);
  for (let i = 0; i < count; i += 1) {
    keys[i] = String(devices[i].hostname || devices[i].id);
    indices[i] = i;
  }
  indices.sort((a, b) => deviceOrder.compare(keys[a], keys[b]));
  const result = new Array<TopologyRoleLayoutDevice>(count);
  for (let i = 0; i < count; i += 1) result[i] = devices[indices[i]];
  return result;
};

type TopologyLayoutEdge = {sourceId: string; targetId: string;};

type TopologyLayoutPositionRow = {ids: string[]; compactAccessGap: boolean;};

const normalizeLinkEndpoint = (value: unknown): string => (typeof value === 'string' ? value.trim() : String(value ?? '').trim());

const hasLldpDiscoverySource = (value: unknown): boolean => {
  if (!value) return false;
  const text = typeof value === 'string' ? value : String(value);
  if (!text) return false;
  if (text === 'lldp' || text === 'LLDP') return true;
  const parts = text.split(/[+,\s]+/u);
  for (let i = 0; i < parts.length; i += 1) {
    if (parts[i].trim().toUpperCase() === 'LLDP') return true;
  }
  return false;
};

const isPhysicalLayoutLink = (link: TopologyRoleLayoutLink): boolean => {
  if (link.inferred === true || Number(link.inferred) === 1) return false;
  const rawRel = link.relation_type;
  if (rawRel === 'PHYSICAL' || rawRel === '' || rawRel === undefined || rawRel === null) return true;
  const relation = (typeof rawRel === 'string' ? rawRel : String(rawRel)).trim().toUpperCase();
  if (relation === 'PHYSICAL' || !relation) return true;
  // Legacy physical-link responses may not expose relation_type, and links with
  // explicit LLDP discovery evidence are treated as physical layout edges.
  if (hasLldpDiscoverySource(link.discovery_source)) return true;
  const sources = link.discovery_sources;
  if (Array.isArray(sources)) {
    for (let i = 0; i < sources.length; i += 1) {
      if (hasLldpDiscoverySource(sources[i])) return true;
    }
    return false;
  }
  return hasLldpDiscoverySource(sources);
};

const collectPhysicalLayoutEdges = (links: TopologyRoleLayoutLink[]): TopologyLayoutEdge[] => {
  const seen = new Set<string>();
  const edges: TopologyLayoutEdge[] = [];
  for (let i = 0; i < links.length; i += 1) {
    const link = links[i];
    if (!isPhysicalLayoutLink(link)) continue;
    const sourceId = normalizeLinkEndpoint(link.source_device_id);
    const targetId = normalizeLinkEndpoint(link.target_device_id);
    if (!sourceId || !targetId || sourceId === targetId) continue;
    const left = sourceId < targetId ? sourceId : targetId;
    const right = sourceId < targetId ? targetId : sourceId;
    const key = `${left}::${right}`;
    if (seen.has(key)) continue;
    seen.add(key);
    edges.push({ sourceId: left, targetId: right });
  }
  return edges;
};

const countCrossingsWithPackedKeys = (
  keys: Float64Array,
  count: number,
  stride: number,
  maxLower: number,
  fenwick: Uint32Array,
): number => {
  // Sort common upper endpoints by lower position so they never count
  // as crossings. A Fenwick tree counts strictly greater prior endpoints.
  keys.subarray(0, count).sort();
  const treeLen = maxLower + 2;
  fenwick.fill(0, 0, treeLen);
  let crossings = 0;
  for (let seen = 0; seen < count; seen += 1) {
    const lower = keys[seen] % stride;
    let greater = seen;
    for (let i = lower + 1; i > 0; i -= i & -i) greater -= fenwick[i];
    crossings += greater;
    for (let i = lower + 1; i < treeLen; i += i & -i) fenwick[i] += 1;
  }
  return crossings;
};

const countCrossingsForLayerOrder = (
  order: Map<number, string[]>,
  layerById: Map<string, number>,
  edges: TopologyLayoutEdge[],
): number => {
  const layerOrder = Array.from(order.keys()).sort((left, right) => left - right);
  const layerCount = layerOrder.length;
  if (layerCount < 2 || edges.length < 2) return 0;
  const rowIndexByLayer = new Map<number, number>();
  const rowLengths = new Int32Array(layerCount);
  const positionById = new Map<string, number>();
  let maxRowLen = 0;
  for (let r = 0; r < layerCount; r += 1) {
    const layer = layerOrder[r];
    rowIndexByLayer.set(layer, r);
    const ids = order.get(layer) || [];
    rowLengths[r] = ids.length;
    if (ids.length > maxRowLen) maxRowLen = ids.length;
    for (let idx = 0; idx < ids.length; idx += 1) {
      positionById.set(ids[idx], idx);
    }
  }
  const bucketUpper = new Map<number, number[]>();
  const bucketLower = new Map<number, number[]>();
  const bucketRowStride = new Map<number, number>();
  for (let i = 0; i < edges.length; i += 1) {
    const { sourceId, targetId } = edges[i];
    const sourceLayer = layerById.get(sourceId);
    const targetLayer = layerById.get(targetId);
    if (sourceLayer === undefined || targetLayer === undefined || sourceLayer === targetLayer) continue;
    const sourceRow = rowIndexByLayer.get(sourceLayer);
    const targetRow = rowIndexByLayer.get(targetLayer);
    const sourcePosition = positionById.get(sourceId);
    const targetPosition = positionById.get(targetId);
    if (sourceRow === undefined || targetRow === undefined || sourcePosition === undefined || targetPosition === undefined) continue;
    const isSourceAbove = sourceRow < targetRow;
    const upperRow = isSourceAbove ? sourceRow : targetRow;
    const lowerRow = isSourceAbove ? targetRow : sourceRow;
    const upperPosition = isSourceAbove ? sourcePosition : targetPosition;
    const lowerPosition = isSourceAbove ? targetPosition : sourcePosition;
    const bucketKey = upperRow * layerCount + lowerRow;
    let ups = bucketUpper.get(bucketKey);
    let lows = bucketLower.get(bucketKey);
    if (!ups) {
      ups = [];
      lows = [];
      bucketUpper.set(bucketKey, ups);
      bucketLower.set(bucketKey, lows);
      bucketRowStride.set(bucketKey, rowLengths[lowerRow]);
    }
    ups.push(upperPosition);
    lows!.push(lowerPosition);
  }
  let crossings = 0;
  let fenwick: Uint32Array | null = null;
  bucketUpper.forEach((ups, bucketKey) => {
    const m = ups.length;
    if (m < 2) return;
    const lows = bucketLower.get(bucketKey)!;
    const stride = bucketRowStride.get(bucketKey)!;
    let maxLower = 0;
    const keys = new Float64Array(m);
    for (let k = 0; k < m; k += 1) {
      const lPos = lows[k];
      if (lPos > maxLower) maxLower = lPos;
      keys[k] = ups[k] * stride + lPos;
    }
    if (!fenwick || fenwick.length < maxLower + 2) {
      fenwick = new Uint32Array(Math.max(maxRowLen, maxLower) + 2);
    }
    crossings += countCrossingsWithPackedKeys(keys, m, stride, maxLower, fenwick);
  });
  return crossings;
};

const orderLayeredRowsByLinks = (
  grouped: Map<number, TopologyRoleLayoutDevice[]>,
  layerKeys: number[],
  layerById: Map<string, number>,
  edges: TopologyLayoutEdge[],
): Map<number, string[]> => {
  const order = new Map<number, string[]>();
  const layerCount = layerKeys.length;
  let totalNodes = 0;
  for (let r = 0; r < layerCount; r += 1) {
    const layer = layerKeys[r];
    const rowDevices = grouped.get(layer) || [];
    const sortedDevices = sortDevicesByOrder(rowDevices);
    const ids = new Array<string>(sortedDevices.length);
    for (let i = 0; i < sortedDevices.length; i += 1) ids[i] = sortedDevices[i].id;
    order.set(layer, ids);
    totalNodes += ids.length;
  }
  if (edges.length === 0 || layerCount < 2) return order;

  // Assign dense integer IDs so the 8-pass barycenter sweep and crossing counts
  // operate purely on flat typed arrays with zero per-pass Map/array churn.
  const idByNode = new Array<string>(totalNodes);
  const nodeById = new Map<string, number>();
  const nodeRow = new Int32Array(totalNodes);
  const currentPos = new Int32Array(totalNodes);
  const rows = new Array<number[]>(layerCount);
  const rowLenMinus1 = new Float64Array(layerCount);
  let maxRowLen = 0;
  let nextNode = 0;
  for (let r = 0; r < layerCount; r += 1) {
    const ids = order.get(layerKeys[r])!;
    const len = ids.length;
    if (len > maxRowLen) maxRowLen = len;
    rowLenMinus1[r] = len - 1;
    const row = new Array<number>(len);
    for (let idx = 0; idx < len; idx += 1) {
      const id = ids[idx];
      const u = nextNode++;
      idByNode[u] = id;
      nodeById.set(id, u);
      nodeRow[u] = r;
      currentPos[u] = idx;
      row[idx] = u;
    }
    rows[r] = row;
  }

  // Precompute cross-layer neighbors (sorted once by ID string for bit-exact
  // floating-point summation order) and edge buckets by (upperRow, lowerRow).
  const rawNeighborIds: Array<string[] | undefined> = new Array(totalNodes);
  const bucketUpperRaw = new Map<number, number[]>();
  const bucketLowerRaw = new Map<number, number[]>();
  let totalCrossDirEdges = 0;
  for (let i = 0; i < edges.length; i += 1) {
    const { sourceId, targetId } = edges[i];
    const u = nodeById.get(sourceId);
    const v = nodeById.get(targetId);
    if (u === undefined || v === undefined) continue;
    const ur = nodeRow[u];
    const vr = nodeRow[v];
    if (ur === vr) continue;
    let uNbrs = rawNeighborIds[u];
    if (!uNbrs) { uNbrs = []; rawNeighborIds[u] = uNbrs; }
    uNbrs.push(targetId);
    let vNbrs = rawNeighborIds[v];
    if (!vNbrs) { vNbrs = []; rawNeighborIds[v] = vNbrs; }
    vNbrs.push(sourceId);
    totalCrossDirEdges += 2;

    const isUAbove = ur < vr;
    const upperRow = isUAbove ? ur : vr;
    const lowerRow = isUAbove ? vr : ur;
    const upperNode = isUAbove ? u : v;
    const lowerNode = isUAbove ? v : u;
    const bucketKey = upperRow * layerCount + lowerRow;
    let ups = bucketUpperRaw.get(bucketKey);
    let lows = bucketLowerRaw.get(bucketKey);
    if (!ups) {
      ups = [];
      lows = [];
      bucketUpperRaw.set(bucketKey, ups);
      bucketLowerRaw.set(bucketKey, lows);
    }
    ups.push(upperNode);
    lows!.push(lowerNode);
  }
  if (totalCrossDirEdges === 0) return order;

  const nbrOffset = new Int32Array(totalNodes + 1);
  const nbrList = new Int32Array(totalCrossDirEdges);
  let cursor = 0;
  for (let u = 0; u < totalNodes; u += 1) {
    nbrOffset[u] = cursor;
    const nbrs = rawNeighborIds[u];
    if (nbrs) {
      if (nbrs.length > 1) nbrs.sort();
      for (let k = 0; k < nbrs.length; k += 1) {
        nbrList[cursor++] = nodeById.get(nbrs[k])!;
      }
    }
  }
  nbrOffset[totalNodes] = cursor;

  type CrossingBucket = {
    upperNodes: Int32Array;
    lowerNodes: Int32Array;
    lowerStride: number;
    keys: Float64Array;
  };
  const buckets: CrossingBucket[] = [];
  bucketUpperRaw.forEach((ups, bucketKey) => {
    const m = ups.length;
    if (m < 2) return;
    const lowerRow = bucketKey % layerCount;
    buckets.push({
      upperNodes: Int32Array.from(ups),
      lowerNodes: Int32Array.from(bucketLowerRaw.get(bucketKey)!),
      lowerStride: rows[lowerRow].length,
      keys: new Float64Array(m),
    });
  });

  const fenwick = new Uint32Array(maxRowLen + 2);
  const countCrossingsFast = (): number => {
    let crossings = 0;
    for (let b = 0; b < buckets.length; b += 1) {
      const bucket = buckets[b];
      const upperNodes = bucket.upperNodes;
      const lowerNodes = bucket.lowerNodes;
      const m = upperNodes.length;
      const stride = bucket.lowerStride;
      const keys = bucket.keys;
      let maxLower = 0;
      for (let k = 0; k < m; k += 1) {
        const uPos = currentPos[upperNodes[k]];
        const lPos = currentPos[lowerNodes[k]];
        if (lPos > maxLower) maxLower = lPos;
        keys[k] = uPos * stride + lPos;
      }
      crossings += countCrossingsWithPackedKeys(keys, m, stride, maxLower, fenwick);
    }
    return crossings;
  };

  let bestCrossings = countCrossingsFast();
  if (bestCrossings === 0) return order;

  const bestRows = rows.map((row) => row.slice());
  const barycenters = new Float64Array(totalNodes);
  for (let pass = 0; pass < 8; pass += 1) {
    const forward = pass % 2 === 0;
    let passChanged = false;
    for (let step = 0; step < layerCount; step += 1) {
      const r = forward ? step : layerCount - 1 - step;
      const row = rows[r];
      const rowLen = row.length;
      if (rowLen < 2) continue;
      const currentRowLength = rowLen - 1;
      const halfCurrentRowLength = currentRowLength / 2;
      let alreadySorted = true;
      let prevBary = Number.NEGATIVE_INFINITY;
      for (let idx = 0; idx < rowLen; idx += 1) {
        const u = row[idx];
        const start = nbrOffset[u];
        const end = nbrOffset[u + 1];
        let bary = idx;
        if (start < end) {
          let sum = 0;
          for (let p = start; p < end; p += 1) {
            const v = nbrList[p];
            const vDenom = rowLenMinus1[nodeRow[v]];
            sum += vDenom > 0 ? (currentPos[v] / vDenom) * currentRowLength : halfCurrentRowLength;
          }
          bary = sum / (end - start);
        }
        barycenters[u] = bary;
        if (bary < prevBary) alreadySorted = false;
        prevBary = bary;
      }
      if (!alreadySorted) {
        passChanged = true;
        row.sort((left, right) => (
          barycenters[left] - barycenters[right]
          || currentPos[left] - currentPos[right]
        ));
        for (let idx = 0; idx < rowLen; idx += 1) {
          currentPos[row[idx]] = idx;
        }
      }
    }
    if (!passChanged) break;
    const crossings = countCrossingsFast();
    if (crossings < bestCrossings) {
      bestCrossings = crossings;
      for (let r = 0; r < layerCount; r += 1) {
        const src = rows[r];
        const dst = bestRows[r];
        for (let idx = 0; idx < src.length; idx += 1) dst[idx] = src[idx];
      }
    }
    if (bestCrossings === 0) break;
  }

  for (let r = 0; r < layerCount; r += 1) {
    const best = bestRows[r];
    const ids = new Array<string>(best.length);
    for (let idx = 0; idx < best.length; idx += 1) ids[idx] = idByNode[best[idx]];
    order.set(layerKeys[r], ids);
  }
  return order;
};

/** Count physical-link crossings for a rendered role-layer position map. */
export const countTopologyLayerCrossings = (
  devices: TopologyRoleLayoutDevice[],
  links: TopologyRoleLayoutLink[],
  positions: Record<string, TopologyRoleLayoutPoint>,
): number => {
  const selection = selectTopologyLayoutLayers(devices);
  if (!selection) return 0;
  // Group devices by (role layer, rendered subrow Y) so multi-subrow dense
  // layers are NOT flattened onto a single 1D X-line when counting crossings.
  const subrowGroups = new Map<string, { layer: number; y: number; devices: TopologyRoleLayoutDevice[] }>();
  for (let index = 0; index < devices.length; index += 1) {
    const device = devices[index];
    const layer = selection.layers[index];
    const pt = positions[device.id];
    if (layer === null || !isFinitePoint(pt)) continue;
    const roundedY = Math.round(pt.y * 1000) / 1000;
    const key = `${layer}:${roundedY}`;
    let group = subrowGroups.get(key);
    if (!group) {
      group = { layer, y: roundedY, devices: [] };
      subrowGroups.set(key, group);
    }
    group.devices.push(device);
  }
  const sortedRows = Array.from(subrowGroups.values()).sort(
    (left, right) => left.layer - right.layer || left.y - right.y,
  );
  if (sortedRows.length < 2) return 0;
  const rowIndexById = new Map<string, number>();
  const order = new Map<number, string[]>();
  for (let rowIndex = 0; rowIndex < sortedRows.length; rowIndex += 1) {
    const rowDevices = sortedRows[rowIndex].devices;
    const count = rowDevices.length;
    const indices = new Array<number>(count);
    const xs = new Float64Array(count);
    const keys = new Array<string>(count);
    for (let i = 0; i < count; i += 1) {
      const dev = rowDevices[i];
      rowIndexById.set(dev.id, rowIndex);
      indices[i] = i;
      xs[i] = positions[dev.id].x;
      keys[i] = String(dev.hostname || dev.id);
    }
    indices.sort((left, right) => xs[left] - xs[right] || deviceOrder.compare(keys[left], keys[right]));
    const ids = new Array<string>(count);
    for (let i = 0; i < count; i += 1) ids[i] = rowDevices[indices[i]].id;
    order.set(rowIndex, ids);
  }
  return countCrossingsForLayerOrder(order, rowIndexById, collectPhysicalLayoutEdges(links));
};

const assignHorizontalRowPositions = (
  target: Record<string, TopologyRoleLayoutPoint>,
  ids: string[],
  width: number,
  y: number,
  layerGap: number,
  labelMargin = 48,
): void => {
  const sideInset = getTopologyRowSideInset(width, labelMargin);
  const availableWidth = Math.max(0, width - sideInset * 2);
  // Relate horizontal row spread to the actual tier separation. Using total
  // canvas height makes four-tier topologies look much wider than they are tall.
  const maxSpacing = Math.max(250, Math.min(width * 0.42, layerGap * 3.2));
  const spacing = ids.length > 1 ? Math.min(maxSpacing, availableWidth / (ids.length - 1)) : 0;
  const totalWidth = spacing * Math.max(ids.length - 1, 0);
  const startX = Math.max(sideInset, (width - totalWidth) / 2);
  const maxX = Math.max(48, width - 48);
  const clampedY = Math.max(56, y);
  for (let index = 0; index < ids.length; index += 1) {
    target[ids[index]] = {
      x: clampPosition(startX + index * spacing, 48, maxX),
      // A short viewport must not collapse multiple semantic layers onto the
      // same row. The SVG zoom-to-fit step can scale this virtual height back
      // into the available viewport; clamping here loses the layer separation.
      y: clampedY,
    };
  }
};

const splitDenseRoleRow = (
  ids: string[],
  layer: number,
  devicesById: Map<string, TopologyRoleLayoutDevice>,
  layerById: Map<string, number>,
  edges: TopologyLayoutEdge[],
  xById: Map<string, number>,
  groupEveryParent = false,
  maxNodesPerRow = MAX_NODES_PER_TOPOLOGY_ROW,
  groupByParentCombination = false,
): string[][] => {
  if (ids.length === 0) return [];
  if (ids.length <= maxNodesPerRow && !groupEveryParent && !groupByParentCombination) return [ids];
  const originalOrder = new Map<string, number>();
  let hasDuplicateIds = false;
  for (let i = 0; i < ids.length; i += 1) {
    const id = ids[i];
    if (originalOrder.has(id)) hasDuplicateIds = true;
    originalOrder.set(id, i);
  }
  const candidatesByChild = new Map<string, string[]>();
  for (let i = 0; i < edges.length; i += 1) {
    const edge = edges[i];
    const sourceLayer = layerById.get(edge.sourceId);
    const targetLayer = layerById.get(edge.targetId);
    if (sourceLayer === undefined || targetLayer === undefined || sourceLayer === targetLayer) continue;
    const childId = sourceLayer === layer ? edge.sourceId : targetLayer === layer ? edge.targetId : '';
    const parentId = sourceLayer === layer ? edge.targetId : targetLayer === layer ? edge.sourceId : '';
    const parentLayer = layerById.get(parentId);
    if (!childId || !originalOrder.has(childId) || parentLayer === undefined || parentLayer >= layer) continue;
    let candidates = candidatesByChild.get(childId);
    if (!candidates) {
      candidates = [];
      candidatesByChild.set(childId, candidates);
    }
    candidates.push(parentId);
  }
  const childrenByParent = new Map<string, string[]>();
  const parentIdsByGroup = new Map<string, string[]>();
  const parentLoads = new Map<string, number>();
  const combineParents = groupEveryParent || groupByParentCombination;
  for (let i = 0; i < ids.length; i += 1) {
    const id = ids[i];
    const candidates = candidatesByChild.get(id);
    let parentId = '__unlinked__';
    if (candidates && candidates.length === 1) {
      parentId = candidates[0];
      if (!parentIdsByGroup.has(parentId)) parentIdsByGroup.set(parentId, candidates);
      parentLoads.set(parentId, (parentLoads.get(parentId) || 0) + 1);
    } else if (candidates && candidates.length > 1) {
      let nearestLayer = Number.NEGATIVE_INFINITY;
      for (let k = 0; k < candidates.length; k += 1) {
        const pl = layerById.get(candidates[k]) ?? Number.NEGATIVE_INFINITY;
        if (pl > nearestLayer) nearestLayer = pl;
      }
      const nearestParents: string[] = [];
      for (let k = 0; k < candidates.length; k += 1) {
        if (layerById.get(candidates[k]) === nearestLayer) nearestParents.push(candidates[k]);
      }
      if (combineParents) {
        const groupingParents = (groupByParentCombination ? candidates : nearestParents).slice().sort();
        parentId = groupingParents.join('|') || '__unlinked__';
        if (parentId !== '__unlinked__') {
          parentIdsByGroup.set(parentId, groupingParents);
          parentLoads.set(parentId, (parentLoads.get(parentId) || 0) + 1);
        }
      } else {
        nearestParents.sort((left, right) => (
          (parentLoads.get(left) || 0) - (parentLoads.get(right) || 0)
          || (xById.get(left) ?? Number.MAX_SAFE_INTEGER) - (xById.get(right) ?? Number.MAX_SAFE_INTEGER)
          || compareDevices(devicesById.get(left) || { id: left }, devicesById.get(right) || { id: right })
        ));
        parentId = nearestParents[0] || '__unlinked__';
        if (parentId !== '__unlinked__') {
          parentIdsByGroup.set(parentId, [parentId]);
          parentLoads.set(parentId, (parentLoads.get(parentId) || 0) + 1);
        }
      }
    }
    let group = childrenByParent.get(parentId);
    if (!group) {
      group = [];
      childrenByParent.set(parentId, group);
    }
    group.push(id);
  }
  const orderedGroups: Array<{ parentId: string; children: string[]; meanX: number }> = [];
  childrenByParent.forEach((children, parentId) => {
    let meanX = Number.POSITIVE_INFINITY;
    if (parentId !== '__unlinked__') {
      const parents = parentIdsByGroup.get(parentId);
      if (!parents || parents.length === 1) {
        const pid = parents ? parents[0] : parentId;
        meanX = xById.get(pid) ?? Number.MAX_SAFE_INTEGER;
      } else {
        let sum = 0;
        for (let k = 0; k < parents.length; k += 1) sum += xById.get(parents[k]) ?? Number.MAX_SAFE_INTEGER;
        meanX = sum / parents.length;
      }
    }
    orderedGroups.push({ parentId, children, meanX });
  });
  orderedGroups.sort((left, right) => {
    if (left.parentId === '__unlinked__') return 1;
    if (right.parentId === '__unlinked__') return -1;
    return left.meanX - right.meanX || left.parentId.localeCompare(right.parentId);
  });
  const splitGroup = (children: string[]): string[][] => {
    if (hasDuplicateIds && children.length > 1) {
      children.sort((left, right) => (originalOrder.get(left) || 0) - (originalOrder.get(right) || 0));
    }
    const rows: string[][] = [];
    for (let offset = 0; offset < children.length; offset += maxNodesPerRow) {
      rows.push(children.slice(offset, offset + maxNodesPerRow));
    }
    return rows;
  };
  if (groupEveryParent || (groupByParentCombination && orderedGroups.length > 1) || (maxNodesPerRow <= MAX_NODES_PER_TOPOLOGY_ROW && !groupByParentCombination)) {
    const out: string[][] = [];
    for (let g = 0; g < orderedGroups.length; g += 1) {
      const chunks = splitGroup(orderedGroups[g].children);
      for (let c = 0; c < chunks.length; c += 1) out.push(chunks[c]);
    }
    return out;
  }
  const rows: string[][] = [];
  let currentRow: string[] = [];
  const flushCurrentRow = () => { if (currentRow.length === 0) return; rows.push(currentRow); currentRow = []; };
  for (let g = 0; g < orderedGroups.length; g += 1) {
    const { parentId, children } = orderedGroups[g];
    if (hasDuplicateIds && children.length > 1) {
      children.sort((left, right) => (originalOrder.get(left) || 0) - (originalOrder.get(right) || 0));
    }
    if (groupByParentCombination && parentId === '__unlinked__') {
      flushCurrentRow();
      const chunks = splitGroup(children);
      for (let c = 0; c < chunks.length; c += 1) rows.push(chunks[c]);
      continue;
    }
    if (children.length <= maxNodesPerRow) {
      if (currentRow.length + children.length > maxNodesPerRow) flushCurrentRow();
      for (let c = 0; c < children.length; c += 1) currentRow.push(children[c]);
      continue;
    }
    flushCurrentRow();
    let offset = 0;
    while (offset + maxNodesPerRow <= children.length) {
      rows.push(children.slice(offset, offset + maxNodesPerRow));
      offset += maxNodesPerRow;
    }
    currentRow = children.slice(offset);
  }
  flushCurrentRow();
  return rows;
};

/**
 * Build the deterministic role-tier layout used by hierarchy mode. When
 * physical LLDP links are available, their adjacency orders each row to
 * reduce crossings; the returned null means that this graph has no usable
 * hierarchy signal and should continue through the existing force/chain
 * fallback. `maxNodesPerRow` is an upper bound; the viewport and estimated
 * label widths can reduce the effective capacity.
 */
export const buildTopologyRoleLayeredPositions = (
  devices: TopologyRoleLayoutDevice[],
  width: number,
  height: number,
  links: TopologyRoleLayoutLink[] = [],
  maxNodesPerRow = MAX_NODES_PER_TOPOLOGY_ROW,
): Record<string, TopologyRoleLayoutPoint> | null => {
  if (devices.length === 0) return null;
  const rowCapacityCeiling = normalizeMaxNodesPerRow(maxNodesPerRow);
  const roleByDevice = new Map<TopologyRoleLayoutDevice, string>();
  const controllers: TopologyRoleLayoutDevice[] = [];
  const mainDevices: TopologyRoleLayoutDevice[] = [];
  for (let i = 0; i < devices.length; i += 1) {
    const device = devices[i];
    const role = topologyDeviceRole(device);
    roleByDevice.set(device, role);
    if (role === 'wireless_controller') controllers.push(device);
    else mainDevices.push(device);
  }
  const widthCache = new Map<TopologyRoleLayoutDevice, number>();
  if (controllers.length > 0 && mainDevices.length > 0) {
    const sortedControllers = sortDevicesByOrder(controllers);
    const mainWidth = wirelessMainWidth(width);
    let mainPositions = buildTopologyRoleLayeredPositions(mainDevices, mainWidth, height, links, rowCapacityCeiling);
    if (!mainPositions) {
      mainPositions = {};
      const orderedMain = sortDevicesByOrder(mainDevices);
      const fallbackCapacity = getTopologyRowCapacity(orderedMain, mainWidth, rowCapacityCeiling, getTopologyRowLabelMargin(orderedMain, widthCache), MIN_TOPOLOGY_SUBROW_GAP, widthCache);
      for (let offset = 0; offset < orderedMain.length; offset += fallbackCapacity) {
        const slice = orderedMain.slice(offset, offset + fallbackCapacity);
        assignHorizontalRowPositions(
          mainPositions,
          slice.map((device) => device.id),
          mainWidth,
          120 + (offset / fallbackCapacity) * MIN_TOPOLOGY_SUBROW_GAP,
          MIN_TOPOLOGY_SUBROW_GAP,
          getTopologyRowLabelMargin(slice, widthCache),
        );
      }
    }
    let wiredRight = Number.NEGATIVE_INFINITY;
    let wiredLabelRight = Number.NEGATIVE_INFINITY;
    let minMainY = Number.POSITIVE_INFINITY;
    for (let i = 0; i < mainDevices.length; i += 1) {
      const dev = mainDevices[i];
      const point = mainPositions[dev.id];
      if (!point) continue;
      if (point.x > wiredRight) wiredRight = point.x;
      if (point.y < minMainY) minMainY = point.y;
      const rightEdge = point.x + getNodeHalfExtent(dev, widthCache);
      if (rightEdge > wiredLabelRight) wiredLabelRight = rightEdge;
    }
    // Match the left site padding when placing the control band beside a sparse
    // wired layout, while ensuring wide rightmost wired labels never cross into
    // the wireless controller band (`controllerX - TOPOLOGY_WIRELESS_CONTROL_HALF_WIDTH`).
    const nominalControllerX = Math.min(
      mainWidth + (width - mainWidth) / 2,
      wiredRight + TOPOLOGY_SITE_SIDE_PADDING + TOPOLOGY_WIRELESS_CONTROL_HALF_WIDTH,
    );
    const minClearControllerX = wiredLabelRight + NODE_LABEL_GAP + TOPOLOGY_WIRELESS_CONTROL_HALF_WIDTH;
    const controllerX = Math.max(nominalControllerX, minClearControllerX);
    const edges = collectPhysicalLayoutEdges(links);
    const positions = { ...mainPositions };
    const occupied: number[] = [];
    for (let c = 0; c < sortedControllers.length; c += 1) {
      const controller = sortedControllers[c];
      let neighborSum = 0;
      let neighborCount = 0;
      for (let e = 0; e < edges.length; e += 1) {
        const edge = edges[e];
        const peerId = edge.sourceId === controller.id ? edge.targetId : edge.targetId === controller.id ? edge.sourceId : '';
        if (peerId && mainPositions[peerId]) {
          neighborSum += mainPositions[peerId].y;
          neighborCount += 1;
        }
      }
      let y = neighborCount > 0 ? neighborSum / neighborCount : minMainY;
      while (occupied.some((otherY) => Math.abs(otherY - y) < MIN_TOPOLOGY_SUBROW_GAP)) y += MIN_TOPOLOGY_SUBROW_GAP;
      occupied.push(y);
      positions[controller.id] = { x: controllerX, y };
    }
    return positions;
  }
  // Reuse already-resolved roles to select layers in a single pass without
  // re-normalizing role strings for every device.
  const deviceCount = devices.length;
  const roleLayers = new Array<number | null>(deviceCount);
  let firstLayer: number | null = null;
  let hasDistinctLayers = false;
  let maxLayer = Number.NEGATIVE_INFINITY;
  for (let i = 0; i < deviceCount; i += 1) {
    const device = devices[i];
    const role = roleByDevice.get(device)!;
    let layer: number | null = null;
    if (role !== 'unknown') {
      layer = topologyRoleVisualTier(role);
      if (layer === null) layer = getRoleLayer(device);
    }
    roleLayers[i] = layer;
    if (layer !== null) {
      if (firstLayer === null) firstLayer = layer;
      else if (layer !== firstLayer) hasDistinctLayers = true;
      if (layer > maxLayer) maxLayer = layer;
    }
  }
  if (!hasDistinctLayers) return null;
  const fallbackLayer = Math.max(4, maxLayer + 1);
  const grouped = new Map<number, TopologyRoleLayoutDevice[]>();
  const deviceById = new Map<string, TopologyRoleLayoutDevice>();
  const layerById = new Map<string, number>();
  for (let index = 0; index < deviceCount; index += 1) {
    const device = devices[index];
    deviceById.set(device.id, device);
    const layer = roleLayers[index] ?? fallbackLayer;
    layerById.set(device.id, layer);
    let current = grouped.get(layer);
    if (!current) {
      current = [];
      grouped.set(layer, current);
    }
    current.push(device);
  }
  const layerKeys = Array.from(grouped.keys()).sort((left, right) => left - right);
  if (layerKeys.length < 2) return null;
  const positions: Record<string, TopologyRoleLayoutPoint> = {};
  const topInset = Math.min(118, Math.max(88, height * 0.18));
  const bottomInset = Math.min(106, Math.max(82, height * 0.16));
  const layerCount = Math.max(layerKeys.length - 1, 1);
  const availableLayerHeight = Math.max(0, height - topInset - bottomInset);
  const layerGap = Math.min(170, Math.max(82, availableLayerHeight / layerCount));
  const allPhysicalEdges = collectPhysicalLayoutEdges(links);
  const edges: TopologyLayoutEdge[] = [];
  for (let i = 0; i < allPhysicalEdges.length; i += 1) {
    const edge = allPhysicalEdges[i];
    if (deviceById.has(edge.sourceId) && deviceById.has(edge.targetId)) edges.push(edge);
  }
  const orderedRows = orderLayeredRowsByLinks(grouped, layerKeys, layerById, edges);
  const xById = new Map<string, number>();
  for (let k = 0; k < layerKeys.length; k += 1) {
    const ordered = orderedRows.get(layerKeys[k]) || [];
    const denom = Math.max(ordered.length, 1);
    for (let index = 0; index < ordered.length; index += 1) {
      xById.set(ordered[index], ((index + 0.5) / denom) * width);
    }
  }
  const rowsByLayer = new Map<number, TopologyLayoutPositionRow[]>();
  for (let k = 0; k < layerKeys.length; k += 1) {
    const layer = layerKeys[k];
    const ids = orderedRows.get(layer) || [];
    const apIds: string[] = [];
    const apDevices: TopologyRoleLayoutDevice[] = [];
    const otherIds: string[] = [];
    const otherDevices: TopologyRoleLayoutDevice[] = [];
    let hasAccessRole = false;
    let allAccessOrSwitch = true;
    let hasDistributionRole = false;
    let allDistributionOrSwitch = true;
    for (let i = 0; i < ids.length; i += 1) {
      const id = ids[i];
      const dev = deviceById.get(id)!;
      const role = roleByDevice.get(dev) ?? topologyDeviceRole(dev);
      if (role === 'wireless_ap') {
        apIds.push(id);
        apDevices.push(dev);
      } else {
        otherIds.push(id);
        otherDevices.push(dev);
        if (role === 'access') hasAccessRole = true;
        if (role !== 'access' && role !== 'switch') allAccessOrSwitch = false;
        if (role === 'distribution') hasDistributionRole = true;
        if (role !== 'distribution' && role !== 'switch') allDistributionOrSwitch = false;
      }
    }
    const otherCapacity = getTopologyRowCapacity(
      otherDevices,
      width,
      rowCapacityCeiling,
      getTopologyRowLabelMargin(otherDevices, widthCache),
      layerGap,
      widthCache,
    );
    const shouldGroupAccessByUplink = hasAccessRole && allAccessOrSwitch;
    let shouldGroupDistributionByUplink = false;
    if (
      !shouldGroupAccessByUplink
      && hasDistributionRole
      && allDistributionOrSwitch
      && otherIds.length > Math.min(otherCapacity, MAX_NODES_PER_TOPOLOGY_ROW)
    ) {
      const otherIdSet = new Set(otherIds);
      for (let e = 0; e < edges.length; e += 1) {
        const edge = edges[e];
        const sourceLayer = layerById.get(edge.sourceId);
        const targetLayer = layerById.get(edge.targetId);
        if (sourceLayer === undefined || targetLayer === undefined || sourceLayer === targetLayer) continue;
        if ((otherIdSet.has(edge.sourceId) && targetLayer < layer) || (otherIdSet.has(edge.targetId) && sourceLayer < layer)) {
          shouldGroupDistributionByUplink = true;
          break;
        }
      }
    }
    const shouldGroupByUplink = shouldGroupAccessByUplink || shouldGroupDistributionByUplink;
    const otherRows = splitDenseRoleRow(
      otherIds, layer, deviceById, layerById, edges, xById, false,
      otherCapacity,
      shouldGroupByUplink,
    );
    const apRows = apIds.length > 0
      ? splitDenseRoleRow(
        apIds, layer, deviceById, layerById, edges, xById, true,
        getTopologyRowCapacity(apDevices, width, rowCapacityCeiling, getTopologyRowLabelMargin(apDevices, widthCache), layerGap, widthCache),
      )
      : [];
    const rows: TopologyLayoutPositionRow[] = [];
    for (let r = 0; r < otherRows.length; r += 1) rows.push({ ids: otherRows[r], compactAccessGap: shouldGroupByUplink });
    for (let r = 0; r < apRows.length; r += 1) rows.push({ ids: apRows[r], compactAccessGap: false });
    rowsByLayer.set(layer, rows);
  }
  const rowGap = Math.max(layerGap, MIN_TOPOLOGY_SUBROW_GAP);
  const rowSequence: Array<{ layer: number; ids: string[]; compactAccessGap: boolean }> = [];
  for (let k = 0; k < layerKeys.length; k += 1) {
    const layer = layerKeys[k];
    const layerRows = rowsByLayer.get(layer) || [];
    for (let r = 0; r < layerRows.length; r += 1) {
      rowSequence.push({ layer, ids: layerRows[r].ids, compactAccessGap: layerRows[r].compactAccessGap });
    }
  }
  let totalLayoutHeight = 0;
  const rowGaps = new Float64Array(Math.max(0, rowSequence.length - 1));
  for (let index = 1; index < rowSequence.length; index += 1) {
    const previous = rowSequence[index - 1];
    const row = rowSequence[index];
    const gap = row.layer === previous.layer && row.compactAccessGap && previous.compactAccessGap
      ? MIN_WIRED_ACCESS_SUBROW_GAP
      : rowGap;
    rowGaps[index - 1] = gap;
    totalLayoutHeight += gap;
  }
  const firstRowY = topInset + Math.max(0, (availableLayerHeight - totalLayoutHeight) / 2);
  let rowY = firstRowY;
  for (let index = 0; index < rowSequence.length; index += 1) {
    if (index > 0) rowY += rowGaps[index - 1];
    const rowIds = rowSequence[index].ids;
    let labelMargin = rowIds.length > 0 ? 48 : TOPOLOGY_NODE_LABEL_MARGIN;
    for (let j = 0; j < rowIds.length; j += 1) {
      const dev = deviceById.get(rowIds[j]);
      if (!dev) continue;
      const margin = getCachedLabelWidth(dev, widthCache) / 2 + NODE_LABEL_GAP;
      if (margin > labelMargin) labelMargin = margin;
    }
    assignHorizontalRowPositions(positions, rowIds, width, rowY, layerGap, labelMargin);
  }
  return positions;
};

/**
 * Keep manual coordinates when they are valid, but rebuild a complete row if
 * a saved layout has collapsed two nodes or their labels onto each other.
 * Y is always taken from the current structured layout so a role change or a
 * newly imported device cannot inherit a stale layer coordinate.
 */
export const repairTopologyRoleLayeredPositions = (
  devices: TopologyRoleLayoutDevice[],
  structuredPositions: Record<string, TopologyRoleLayoutPoint>,
  preferredPositions: Record<string, Partial<TopologyRoleLayoutPoint>> = {},
  width: number,
  height: number,
  links: TopologyRoleLayoutLink[] = [],
): Record<string, TopologyRoleLayoutPoint> => {
  const controllers: TopologyRoleLayoutDevice[] = [];
  const mainDevices: TopologyRoleLayoutDevice[] = [];
  for (let i = 0; i < devices.length; i += 1) {
    const device = devices[i];
    if (isTopologyWirelessController(device)) controllers.push(device);
    else mainDevices.push(device);
  }
  const widthCache = new Map<TopologyRoleLayoutDevice, number>();
  if (controllers.length > 0 && mainDevices.length > 0) {
    // A sparse graph pulls the controller band inside the nominal wired width.
    // Restore only labels crossing its edge, then repair any row collisions.
    let minControllerX = Number.POSITIVE_INFINITY;
    for (let i = 0; i < controllers.length; i += 1) {
      const pt = structuredPositions[controllers[i].id];
      if (isFinitePoint(pt) && pt.x < minControllerX) minControllerX = pt.x;
    }
    const bandLeft = minControllerX - TOPOLOGY_WIRELESS_CONTROL_HALF_WIDTH;
    const wiredPreferred = { ...preferredPositions };
    for (let i = 0; i < mainDevices.length; i += 1) {
      const device = mainDevices[i];
      const x = Number(wiredPreferred[device.id]?.x);
      if (x + getNodeHalfExtent(device, widthCache) + NODE_LABEL_GAP > bandLeft) {
        wiredPreferred[device.id] = structuredPositions[device.id];
      }
    }
    const repaired = repairTopologyRoleLayeredPositions( mainDevices, structuredPositions, wiredPreferred, wirelessMainWidth(width), height, links, );
    for (let i = 0; i < controllers.length; i += 1) {
      const id = controllers[i].id;
      if (structuredPositions[id]) repaired[id] = { ...structuredPositions[id] };
    }
    return repaired;
  }
  const repaired: Record<string, TopologyRoleLayoutPoint> = {};
  const rows = new Map<number, TopologyRoleLayoutDevice[]>();
  const structuredDevices: TopologyRoleLayoutDevice[] = [];
  let hasCompletePreferredPositions = true;
  const maxPreferredX = width - 48;
  for (let i = 0; i < devices.length; i += 1) {
    const device = devices[i];
    const base = structuredPositions[device.id];
    if (!isFinitePoint(base)) continue;
    structuredDevices.push(device);
    let row = rows.get(base.y);
    if (!row) {
      row = [];
      rows.set(base.y, row);
    }
    row.push(device);
    if (hasCompletePreferredPositions) {
      const prefX = Number(preferredPositions[device.id]?.x);
      if (!Number.isFinite(prefX) || prefX < 48 || prefX > maxPreferredX) {
        hasCompletePreferredPositions = false;
      }
    }
  }
  if (structuredDevices.length === 0) hasCompletePreferredPositions = false;
  const rowKeys = Array.from(rows.keys()).sort((left, right) => left - right);
  let minObservedGap = Number.POSITIVE_INFINITY;
  for (let i = 1; i < rowKeys.length; i += 1) {
    const gap = rowKeys[i] - rowKeys[i - 1];
    if (gap > 0 && gap < minObservedGap) minObservedGap = gap;
  }
  const layerGap = Number.isFinite(minObservedGap) ? minObservedGap : Math.min(170, Math.max(82, height * 0.22));
  let usePreferredPositions = false;
  if (hasCompletePreferredPositions) {
    const preferredLayeredPositions: Record<string, TopologyRoleLayoutPoint> = {};
    for (let i = 0; i < structuredDevices.length; i += 1) {
      const device = structuredDevices[i];
      preferredLayeredPositions[device.id] = {
        x: Number(preferredPositions[device.id].x),
        y: structuredPositions[device.id].y,
      };
    }
    const structuredCrossings = countTopologyLayerCrossings(devices, links, structuredPositions);
    const preferredCrossings = countTopologyLayerCrossings(devices, links, preferredLayeredPositions);
    // Keep a valid manual layout when it is at least as clear as the generated
    // LLDP order. If old/saved coordinates introduce more crossings, use the
    // relationship-aware order instead of preserving a bad automatic layout.
    usePreferredPositions = preferredCrossings <= structuredCrossings;
  }
  const maxX = Math.max(48, width - 48);
  rows.forEach((rowDevices, rowKey) => {
    const count = rowDevices.length;
    const candidates = new Array<{ device: TopologyRoleLayoutDevice; x: number; key: string }>(count);
    for (let i = 0; i < count; i += 1) {
      const device = rowDevices[i];
      const base = structuredPositions[device.id];
      const preferredX = usePreferredPositions ? Number(preferredPositions[device.id]?.x) : Number.NaN;
      candidates[i] = {
        device,
        x: Number.isFinite(preferredX) ? preferredX : base.x,
        key: String(device.hostname || device.id),
      };
    }
    candidates.sort((left, right) => (
      left.x - right.x
      || deviceOrder.compare(left.key, right.key)
    ));
    let hasCollision = false;
    for (let i = 1; i < count; i += 1) {
      const previous = candidates[i - 1];
      const entry = candidates[i];
      const requiredGap = getNodeHalfExtent(previous.device, widthCache) + getNodeHalfExtent(entry.device, widthCache) + NODE_LABEL_GAP;
      if (entry.x - previous.x < requiredGap) {
        hasCollision = true;
        break;
      }
    }
    if (hasCollision) {
      const candidateIds = new Array<string>(count);
      for (let i = 0; i < count; i += 1) candidateIds[i] = candidates[i].device.id;
      assignHorizontalRowPositions(repaired, candidateIds, width, rowKey, layerGap, MAX_TOPOLOGY_NODE_LABEL_WIDTH / 2 + 12);
      return;
    }
    const clampedY = Math.max(56, rowKey);
    for (let i = 0; i < count; i += 1) {
      const { device, x } = candidates[i];
      repaired[device.id] = { x: clampPosition(x, 48, maxX), y: clampedY };
    }
  });
  for (let i = 0; i < devices.length; i += 1) {
    const device = devices[i];
    if (repaired[device.id]) continue;
    const base = structuredPositions[device.id];
    if (isFinitePoint(base)) repaired[device.id] = { ...base };
  }
  return repaired;
};

