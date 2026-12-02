export const DCIM_SECTIONS = ['overview', 'rooms', 'racks', 'odf'] as const;
export type DcimSection = (typeof DCIM_SECTIONS)[number];

export type DcimOverviewSubView = 'default' | 'map' | 'globe';
export type DcimRoomDetailSubView = 'overview' | 'layout' | 'scene';
export type DcimRackDetailSubView = 'detail' | 'elevation' | 'scene';
export type DcimOdfTab = 'frames' | 'cables' | 'jumpers' | 'trace';

export type DcimParsedSubView =
  | 'default'
  | 'map'
  | 'globe'
  | 'list'
  | 'buildings'
  | 'building-detail'
  | 'room-detail'
  | 'room-layout'
  | 'room-scene'
  | 'directory'
  | 'rack-detail'
  | 'rack-elevation'
  | 'rack-scene'
  | 'frames'
  | 'frame-detail'
  | 'panel-detail'
  | 'cables'
  | 'jumpers'
  | 'trace'
  | 'invalid';

export interface DcimRouteQuery {
  siteId?: string;
  buildingId?: string;
  floorId?: string;
  roomId?: string;
  scope?: string;
}

export interface ParsedDcimRoute {
  section: DcimSection;
  subView: DcimParsedSubView;
  isRoot?: boolean;
  buildingId?: string;
  floorId?: string;
  roomId?: string;
  rackId?: string;
  frameId?: string;
  panelId?: string;
  siteId?: string;
  scope?: string;
  isValid: boolean;
  invalidPath?: string;
}

export interface DcimPermissionMap {
  overview?: boolean;
  rooms?: boolean;
  racks?: boolean;
  odf?: boolean;
}

export interface LegacyDcimRedirectRule {
  from: string;
  to: string;
}

export const LEGACY_DCIM_REDIRECT_RULES: readonly LegacyDcimRedirectRule[] = [
  { from: '/cmdb/racks', to: '/dcim/rooms' },
  { from: '/cmdb/odf', to: '/dcim/odf' },
  { from: '/racks', to: '/dcim/racks' },
  { from: '/assets/racks', to: '/dcim/racks' },
] as const;

const SAFE_QUERY_KEYS: readonly (keyof DcimRouteQuery)[] = [
  'siteId',
  'buildingId',
  'floorId',
  'roomId',
  'scope',
] as const;

const STATIC_ROOM_SEGMENTS = new Set(['buildings']);

function normalizePathname(pathname: string): string {
  const raw = (pathname || '').trim();
  if (!raw) return '/';
  const collapsed = raw.replace(/\/{2,}/g, '/');
  if (collapsed.length > 1 && collapsed.endsWith('/')) {
    return collapsed.slice(0, -1);
  }
  return collapsed;
}

function safeDecodeSegment(segment: string): string | null {
  try {
    const decoded = decodeURIComponent(segment).trim();
    return decoded || null;
  } catch {
    return null;
  }
}

export function sanitizeDcimQuery(query?: DcimRouteQuery): URLSearchParams {
  const params = new URLSearchParams();
  if (!query) return params;
  for (const key of SAFE_QUERY_KEYS) {
    const value = query[key];
    if (typeof value === 'string') {
      const trimmed = value.trim();
      if (trimmed) {
        params.set(key, trimmed);
      }
    }
  }
  return params;
}

function appendSafeQuery(basePath: string, query?: DcimRouteQuery): string {
  const params = sanitizeDcimQuery(query);
  const qs = params.toString();
  return qs ? `${basePath}?${qs}` : basePath;
}

export function isDcimPath(pathname: string): boolean {
  const norm = normalizePathname(pathname);
  return norm === '/dcim' || norm.startsWith('/dcim/');
}

export function buildDcimOverviewPath(
  subView: DcimOverviewSubView = 'default',
  query?: DcimRouteQuery,
): string {
  const base =
    subView === 'map'
      ? '/dcim/overview/map'
      : subView === 'globe'
        ? '/dcim/overview/globe'
        : '/dcim/overview';
  return appendSafeQuery(base, query);
}

export function buildDcimRoomsPath(query?: DcimRouteQuery): string {
  return appendSafeQuery('/dcim/rooms', query);
}

export function buildDcimBuildingsPath(query?: DcimRouteQuery): string {
  return appendSafeQuery('/dcim/rooms/buildings', query);
}

export function buildDcimBuildingPath(
  buildingId?: string,
  query?: DcimRouteQuery,
): string {
  const cleanId = (buildingId || '').trim();
  const base = cleanId
    ? `/dcim/rooms/buildings/${encodeURIComponent(cleanId)}`
    : '/dcim/rooms/buildings';
  return appendSafeQuery(base, query);
}

export function buildDcimRoomDetailPath(
  roomId: string,
  subView: DcimRoomDetailSubView = 'overview',
  query?: DcimRouteQuery,
): string {
  const cleanId = (roomId || '').trim();
  if (!cleanId) {
    return buildDcimRoomsPath(query);
  }
  const encodedId = encodeURIComponent(cleanId);
  const base =
    subView === 'layout'
      ? `/dcim/rooms/${encodedId}/layout`
      : subView === 'scene'
        ? `/dcim/rooms/${encodedId}/scene`
        : `/dcim/rooms/${encodedId}`;
  return appendSafeQuery(base, query);
}

export function buildDcimRacksPath(query?: DcimRouteQuery): string {
  return appendSafeQuery('/dcim/racks', query);
}

export function buildDcimRackDetailPath(
  rackId: string,
  subView: DcimRackDetailSubView = 'detail',
  query?: DcimRouteQuery,
): string {
  const cleanId = (rackId || '').trim();
  if (!cleanId) {
    return buildDcimRacksPath(query);
  }
  const encodedId = encodeURIComponent(cleanId);
  const base =
    subView === 'elevation'
      ? `/dcim/racks/${encodedId}/elevation`
      : subView === 'scene'
        ? `/dcim/racks/${encodedId}/scene`
        : `/dcim/racks/${encodedId}`;
  return appendSafeQuery(base, query);
}

export interface BuildDcimOdfOptions {
  frameId?: string;
  panelId?: string;
  tab?: DcimOdfTab;
  query?: DcimRouteQuery;
}

export function buildDcimOdfPath(options?: BuildDcimOdfOptions): string {
  const frameId = (options?.frameId || '').trim();
  const panelId = (options?.panelId || '').trim();
  const tab = options?.tab;
  const query = options?.query;

  if (frameId) {
    return appendSafeQuery(`/dcim/odf/frames/${encodeURIComponent(frameId)}`, query);
  }
  if (panelId) {
    return appendSafeQuery(`/dcim/odf/panels/${encodeURIComponent(panelId)}`, query);
  }
  if (tab === 'cables' || tab === 'jumpers' || tab === 'trace') {
    return appendSafeQuery(`/dcim/odf/${tab}`, query);
  }
  return appendSafeQuery('/dcim/odf', query);
}

export function buildDcimOdfRoute(frameId?: string, query?: DcimRouteQuery): string {
  return buildDcimOdfPath({ frameId, query });
}

function extractSafeQuery(search?: string): DcimRouteQuery & { legacyFrameId?: string } {
  const out: DcimRouteQuery & { legacyFrameId?: string } = {};
  if (!search) return out;
  const params = new URLSearchParams(search.startsWith('?') ? search.slice(1) : search);
  for (const key of SAFE_QUERY_KEYS) {
    const val = params.get(key)?.trim();
    if (val) out[key] = val;
  }
  const legacyFrameId = params.get('frameId')?.trim();
  if (legacyFrameId) {
    out.legacyFrameId = legacyFrameId;
  }
  return out;
}

export function parseDcimPath(pathname: string, search = ''): ParsedDcimRoute {
  const norm = normalizePathname(pathname);
  const q = extractSafeQuery(search);
  const baseQueryFields: Partial<ParsedDcimRoute> = {};
  if (q.siteId) baseQueryFields.siteId = q.siteId;
  if (q.buildingId) baseQueryFields.buildingId = q.buildingId;
  if (q.floorId) baseQueryFields.floorId = q.floorId;
  if (q.roomId) baseQueryFields.roomId = q.roomId;
  if (q.scope) baseQueryFields.scope = q.scope;

  if (norm === '/dcim') {
    return {
      section: 'overview',
      subView: 'default',
      isRoot: true,
      ...baseQueryFields,
      isValid: true,
    };
  }

  if (!norm.startsWith('/dcim/')) {
    return {
      section: 'overview',
      subView: 'invalid',
      ...baseQueryFields,
      isValid: false,
      invalidPath: norm,
    };
  }

  const segments = norm.slice('/dcim/'.length).split('/').filter(Boolean);
  const [sectionSeg, seg1, seg2, seg3] = segments;

  if (sectionSeg === 'overview') {
    if (segments.length === 1) {
      return { section: 'overview', subView: 'default', ...baseQueryFields, isValid: true };
    }
    if (segments.length === 2 && (seg1 === 'map' || seg1 === 'globe')) {
      return { section: 'overview', subView: seg1, ...baseQueryFields, isValid: true };
    }
    return {
      section: 'overview',
      subView: 'invalid',
      ...baseQueryFields,
      isValid: false,
      invalidPath: norm,
    };
  }

  if (sectionSeg === 'rooms') {
    if (segments.length === 1) {
      return { section: 'rooms', subView: 'list', ...baseQueryFields, isValid: true };
    }
    // Static precedence: /dcim/rooms/buildings and /dcim/rooms/buildings/:buildingId
    if (seg1 === 'buildings') {
      if (segments.length === 2) {
        return { section: 'rooms', subView: 'buildings', ...baseQueryFields, isValid: true };
      }
      if (segments.length === 3 && !seg3) {
        const buildingId = safeDecodeSegment(seg2);
        if (buildingId) {
          return {
            section: 'rooms',
            subView: 'building-detail',
            ...baseQueryFields,
            buildingId,
            isValid: true,
          };
        }
      }
      return {
        section: 'rooms',
        subView: 'invalid',
        ...baseQueryFields,
        isValid: false,
        invalidPath: norm,
      };
    }

    if (STATIC_ROOM_SEGMENTS.has(seg1)) {
      return {
        section: 'rooms',
        subView: 'invalid',
        ...baseQueryFields,
        isValid: false,
        invalidPath: norm,
      };
    }

    const roomId = safeDecodeSegment(seg1);
    if (!roomId) {
      return {
        section: 'rooms',
        subView: 'invalid',
        ...baseQueryFields,
        isValid: false,
        invalidPath: norm,
      };
    }

    if (segments.length === 2) {
      return {
        section: 'rooms',
        subView: 'room-detail',
        ...baseQueryFields,
        roomId,
        isValid: true,
      };
    }
    if (segments.length === 3 && seg2 === 'layout') {
      return {
        section: 'rooms',
        subView: 'room-layout',
        ...baseQueryFields,
        roomId,
        isValid: true,
      };
    }
    if (segments.length === 3 && seg2 === 'scene') {
      return {
        section: 'rooms',
        subView: 'room-scene',
        ...baseQueryFields,
        roomId,
        isValid: true,
      };
    }
    return {
      section: 'rooms',
      subView: 'invalid',
      ...baseQueryFields,
      roomId,
      isValid: false,
      invalidPath: norm,
    };
  }

  if (sectionSeg === 'racks') {
    if (segments.length === 1) {
      return { section: 'racks', subView: 'directory', ...baseQueryFields, isValid: true };
    }
    const rackId = safeDecodeSegment(seg1);
    if (!rackId) {
      return {
        section: 'racks',
        subView: 'invalid',
        ...baseQueryFields,
        isValid: false,
        invalidPath: norm,
      };
    }
    if (segments.length === 2) {
      return {
        section: 'racks',
        subView: 'rack-detail',
        ...baseQueryFields,
        rackId,
        isValid: true,
      };
    }
    if (segments.length === 3 && seg2 === 'elevation') {
      return {
        section: 'racks',
        subView: 'rack-elevation',
        ...baseQueryFields,
        rackId,
        isValid: true,
      };
    }
    if (segments.length === 3 && seg2 === 'scene') {
      return {
        section: 'racks',
        subView: 'rack-scene',
        ...baseQueryFields,
        rackId,
        isValid: true,
      };
    }
    return {
      section: 'racks',
      subView: 'invalid',
      ...baseQueryFields,
      rackId,
      isValid: false,
      invalidPath: norm,
    };
  }

  if (sectionSeg === 'odf') {
    if (segments.length === 1) {
      return {
        section: 'odf',
        subView: 'frames',
        ...baseQueryFields,
        ...(q.legacyFrameId ? { frameId: q.legacyFrameId } : {}),
        isValid: true,
      };
    }
    // Static precedence: /dcim/odf/cables, /dcim/odf/jumpers, /dcim/odf/trace
    if (segments.length === 2 && (seg1 === 'cables' || seg1 === 'jumpers' || seg1 === 'trace')) {
      return {
        section: 'odf',
        subView: seg1,
        ...baseQueryFields,
        isValid: true,
      };
    }
    if (seg1 === 'frames' && segments.length === 3) {
      const frameId = safeDecodeSegment(seg2);
      if (frameId) {
        return {
          section: 'odf',
          subView: 'frame-detail',
          ...baseQueryFields,
          frameId,
          isValid: true,
        };
      }
    }
    if (seg1 === 'panels' && segments.length === 3) {
      const panelId = safeDecodeSegment(seg2);
      if (panelId) {
        return {
          section: 'odf',
          subView: 'panel-detail',
          ...baseQueryFields,
          panelId,
          isValid: true,
        };
      }
    }
    return {
      section: 'odf',
      subView: 'invalid',
      ...baseQueryFields,
      isValid: false,
      invalidPath: norm,
    };
  }

  return {
    section: 'overview',
    subView: 'invalid',
    ...baseQueryFields,
    isValid: false,
    invalidPath: norm,
  };
}

export function resolveLegacyDcimRedirect(
  pathname: string,
  search = '',
  hash = '',
): string | null {
  const norm = normalizePathname(pathname);
  // Loop-free guarantee: canonical /dcim routes never redirect as legacy
  if (norm === '/dcim' || norm.startsWith('/dcim/')) {
    return null;
  }

  const normalizedSearch = search ? (search.startsWith('?') ? search : `?${search}`) : '';
  const normalizedHash = hash ? (hash.startsWith('#') ? hash : `#${hash}`) : '';

  for (const rule of LEGACY_DCIM_REDIRECT_RULES) {
    if (norm === rule.from) {
      return `${rule.to}${normalizedSearch}${normalizedHash}`;
    }
    if (norm.startsWith(`${rule.from}/`)) {
      const suffix = norm.slice(rule.from.length);
      return `${rule.to}${suffix}${normalizedSearch}${normalizedHash}`;
    }
  }

  return null;
}

export function resolveDefaultDcimPath(
  canViewMap: DcimPermissionMap | boolean,
  query?: DcimRouteQuery,
): string | null {
  if (typeof canViewMap === 'boolean') {
    return canViewMap ? buildDcimOverviewPath('default', query) : buildDcimRoomsPath(query);
  }
  if (canViewMap.overview) {
    return buildDcimOverviewPath('default', query);
  }
  if (canViewMap.rooms) {
    return buildDcimRoomsPath(query);
  }
  if (canViewMap.racks) {
    return buildDcimRacksPath(query);
  }
  if (canViewMap.odf) {
    return buildDcimOdfPath({ query });
  }
  return null;
}
