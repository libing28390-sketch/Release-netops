import { describe, expect, it } from 'vitest';
import {
  DCIM_SECTIONS,
  LEGACY_DCIM_REDIRECT_RULES,
  buildDcimBuildingPath,
  buildDcimBuildingsPath,
  buildDcimOdfPath,
  buildDcimOdfRoute,
  buildDcimOverviewPath,
  buildDcimRackDetailPath,
  buildDcimRacksPath,
  buildDcimRoomDetailPath,
  buildDcimRoomsPath,
  isDcimPath,
  parseDcimPath,
  resolveDefaultDcimPath,
  resolveLegacyDcimRedirect,
  sanitizeDcimQuery,
} from './dcimRoutes';

describe('dcimRoutes builders', () => {
  it('exposes the exact 4 DCIM sections', () => {
    expect(DCIM_SECTIONS).toEqual(['overview', 'rooms', 'racks', 'odf']);
  });

  it('builds exact overview paths with safe query params', () => {
    expect(buildDcimOverviewPath()).toBe('/dcim/overview');
    expect(buildDcimOverviewPath('default')).toBe('/dcim/overview');
    expect(buildDcimOverviewPath('map')).toBe('/dcim/overview/map');
    expect(buildDcimOverviewPath('globe')).toBe('/dcim/overview/globe');
    expect(buildDcimOverviewPath('map', { siteId: 'site-bj', scope: 'dc-1' })).toBe(
      '/dcim/overview/map?siteId=site-bj&scope=dc-1',
    );
  });

  it('builds exact rooms and buildings paths', () => {
    expect(buildDcimRoomsPath()).toBe('/dcim/rooms');
    expect(buildDcimRoomsPath({ siteId: 's1' })).toBe('/dcim/rooms?siteId=s1');
    expect(buildDcimBuildingsPath()).toBe('/dcim/rooms/buildings');
    expect(buildDcimBuildingPath('bld-01')).toBe('/dcim/rooms/buildings/bld-01');
    expect(buildDcimBuildingPath('bld/01', { siteId: 's1' })).toBe(
      '/dcim/rooms/buildings/bld%2F01?siteId=s1',
    );
    expect(buildDcimRoomDetailPath('rm-101')).toBe('/dcim/rooms/rm-101');
    expect(buildDcimRoomDetailPath('rm-101', 'layout')).toBe('/dcim/rooms/rm-101/layout');
    expect(buildDcimRoomDetailPath('rm-101', 'scene', { siteId: 's1' })).toBe(
      '/dcim/rooms/rm-101/scene?siteId=s1',
    );
  });

  it('builds exact racks paths', () => {
    expect(buildDcimRacksPath()).toBe('/dcim/racks');
    expect(buildDcimRacksPath({ siteId: 's1', roomId: 'rm-1' })).toBe(
      '/dcim/racks?siteId=s1&roomId=rm-1',
    );
    expect(buildDcimRackDetailPath('rk-01')).toBe('/dcim/racks/rk-01');
    expect(buildDcimRackDetailPath('rk-01', 'elevation')).toBe('/dcim/racks/rk-01/elevation');
    expect(buildDcimRackDetailPath('rk-01', 'scene')).toBe('/dcim/racks/rk-01/scene');
  });

  it('builds exact ODF paths and convenience alias', () => {
    expect(buildDcimOdfPath()).toBe('/dcim/odf');
    expect(buildDcimOdfPath({ frameId: 'odf-1' })).toBe('/dcim/odf/frames/odf-1');
    expect(buildDcimOdfPath({ panelId: 'pnl-9' })).toBe('/dcim/odf/panels/pnl-9');
    expect(buildDcimOdfPath({ tab: 'cables' })).toBe('/dcim/odf/cables');
    expect(buildDcimOdfPath({ tab: 'jumpers' })).toBe('/dcim/odf/jumpers');
    expect(buildDcimOdfPath({ tab: 'trace', query: { siteId: 's1' } })).toBe(
      '/dcim/odf/trace?siteId=s1',
    );
    expect(buildDcimOdfRoute('odf-2')).toBe('/dcim/odf/frames/odf-2');
    expect(buildDcimOdfRoute()).toBe('/dcim/odf');
  });

  it('strips sensitive or unknown query parameters', () => {
    const query = {
      siteId: 's1',
      roomId: 'r1',
      token: 'secret-jwt',
      password: '123',
      apiKey: 'abc',
    } as Record<string, string>;
    const params = sanitizeDcimQuery(query);
    expect(params.get('siteId')).toBe('s1');
    expect(params.get('roomId')).toBe('r1');
    expect(params.get('token')).toBeNull();
    expect(params.get('password')).toBeNull();
    expect(params.get('apiKey')).toBeNull();
  });
});

describe('parseDcimPath', () => {
  it('recognizes /dcim root and overview sub-routes', () => {
    expect(isDcimPath('/dcim')).toBe(true);
    expect(isDcimPath('/dcim/overview')).toBe(true);
    expect(isDcimPath('/cmdb/racks')).toBe(false);

    expect(parseDcimPath('/dcim')).toEqual({
      section: 'overview',
      subView: 'default',
      isRoot: true,
      isValid: true,
    });
    expect(parseDcimPath('/dcim/overview')).toEqual({
      section: 'overview',
      subView: 'default',
      isValid: true,
    });
    expect(parseDcimPath('/dcim/overview/map', '?siteId=s-1')).toEqual({
      section: 'overview',
      subView: 'map',
      siteId: 's-1',
      isValid: true,
    });
    expect(parseDcimPath('/dcim/overview/globe')).toEqual({
      section: 'overview',
      subView: 'globe',
      isValid: true,
    });
  });

  it('enforces static-before-dynamic precedence for /dcim/rooms/buildings', () => {
    const listBuildings = parseDcimPath('/dcim/rooms/buildings');
    expect(listBuildings.isValid).toBe(true);
    expect(listBuildings.section).toBe('rooms');
    expect(listBuildings.subView).toBe('buildings');
    expect(listBuildings.roomId).toBeUndefined();

    const singleBuilding = parseDcimPath('/dcim/rooms/buildings/bld-42', '?siteId=site-a');
    expect(singleBuilding).toEqual({
      section: 'rooms',
      subView: 'building-detail',
      buildingId: 'bld-42',
      siteId: 'site-a',
      isValid: true,
    });
    expect(singleBuilding.roomId).toBeUndefined();

    expect(parseDcimPath('/dcim/rooms/rm-1')).toEqual({
      section: 'rooms',
      subView: 'room-detail',
      roomId: 'rm-1',
      isValid: true,
    });
    expect(parseDcimPath('/dcim/rooms/rm-1/layout')).toEqual({
      section: 'rooms',
      subView: 'room-layout',
      roomId: 'rm-1',
      isValid: true,
    });
    expect(parseDcimPath('/dcim/rooms/rm-1/scene')).toEqual({
      section: 'rooms',
      subView: 'room-scene',
      roomId: 'rm-1',
      isValid: true,
    });
  });

  it('parses rack directory and detail sub-routes', () => {
    expect(parseDcimPath('/dcim/racks')).toEqual({
      section: 'racks',
      subView: 'directory',
      isValid: true,
    });
    expect(parseDcimPath('/dcim/racks/rk-9')).toEqual({
      section: 'racks',
      subView: 'rack-detail',
      rackId: 'rk-9',
      isValid: true,
    });
    expect(parseDcimPath('/dcim/racks/rk-9/elevation')).toEqual({
      section: 'racks',
      subView: 'rack-elevation',
      rackId: 'rk-9',
      isValid: true,
    });
    expect(parseDcimPath('/dcim/racks/rk-9/scene')).toEqual({
      section: 'racks',
      subView: 'rack-scene',
      rackId: 'rk-9',
      isValid: true,
    });
  });

  it('enforces static-before-dynamic precedence for /dcim/odf/cables|jumpers|trace', () => {
    for (const staticTab of ['cables', 'jumpers', 'trace'] as const) {
      const parsed = parseDcimPath(`/dcim/odf/${staticTab}`);
      expect(parsed).toEqual({
        section: 'odf',
        subView: staticTab,
        isValid: true,
      });
      expect(parsed.frameId).toBeUndefined();
      expect(parsed.panelId).toBeUndefined();
    }

    expect(parseDcimPath('/dcim/odf/frames/f-01')).toEqual({
      section: 'odf',
      subView: 'frame-detail',
      frameId: 'f-01',
      isValid: true,
    });
    expect(parseDcimPath('/dcim/odf/panels/p-02')).toEqual({
      section: 'odf',
      subView: 'panel-detail',
      panelId: 'p-02',
      isValid: true,
    });
    expect(parseDcimPath('/dcim/odf', '?frameId=f-legacy')).toEqual({
      section: 'odf',
      subView: 'frames',
      frameId: 'f-legacy',
      isValid: true,
    });
  });

  it('rejects unknown or malformed /dcim subpaths cleanly (T06)', () => {
    const invalidCases = [
      '/dcim/unknown',
      '/dcim/overview/3d-invalid',
      '/dcim/rooms/buildings/b1/extra',
      '/dcim/rooms/rm-1/unknown',
      '/dcim/racks/rk-1/unknown',
      '/dcim/odf/frames',
      '/dcim/odf/panels',
      '/dcim/odf/unknown-tab',
    ];
    for (const path of invalidCases) {
      const parsed = parseDcimPath(path);
      expect(parsed.isValid, `Expected ${path} to be invalid`).toBe(false);
      expect(parsed.subView).toBe('invalid');
    }
  });

  it('ignores sensitive query params while preserving safe ones', () => {
    const parsed = parseDcimPath('/dcim/rooms', '?siteId=s1&buildingId=b1&floorId=f1&roomId=r1&scope=all&token=secret');
    expect(parsed).toEqual({
      section: 'rooms',
      subView: 'list',
      siteId: 's1',
      buildingId: 'b1',
      floorId: 'f1',
      roomId: 'r1',
      scope: 'all',
      isValid: true,
    });
    expect((parsed as unknown as Record<string, unknown>).token).toBeUndefined();
  });
});

describe('resolveLegacyDcimRedirect', () => {
  it('maps all legacy paths and preserves query & hash', () => {
    expect(resolveLegacyDcimRedirect('/cmdb/racks', '?siteId=s1', '#top')).toBe(
      '/dcim/rooms?siteId=s1#top',
    );
    expect(resolveLegacyDcimRedirect('/cmdb/odf', '?frameId=f1', '#tray-2')).toBe(
      '/dcim/odf?frameId=f1#tray-2',
    );
    expect(resolveLegacyDcimRedirect('/racks', '?roomId=r2', '#list')).toBe(
      '/dcim/racks?roomId=r2#list',
    );
    expect(resolveLegacyDcimRedirect('/assets/racks', '?siteId=s2', '')).toBe(
      '/dcim/racks?siteId=s2',
    );
    expect(resolveLegacyDcimRedirect('/cmdb/racks/rm-1/layout', '?siteId=s1', '')).toBe(
      '/dcim/rooms/rm-1/layout?siteId=s1',
    );
  });

  it('is guaranteed loop-free on canonical /dcim paths and redirect targets', () => {
    expect(resolveLegacyDcimRedirect('/dcim')).toBeNull();
    expect(resolveLegacyDcimRedirect('/dcim/overview')).toBeNull();
    expect(resolveLegacyDcimRedirect('/dcim/rooms')).toBeNull();
    expect(resolveLegacyDcimRedirect('/dcim/racks')).toBeNull();
    expect(resolveLegacyDcimRedirect('/dcim/odf')).toBeNull();
    expect(resolveLegacyDcimRedirect('/cmdb/assets')).toBeNull();

    for (const rule of LEGACY_DCIM_REDIRECT_RULES) {
      const redirected = resolveLegacyDcimRedirect(rule.from, '?siteId=1', '#h');
      expect(redirected).toBe(`${rule.to}?siteId=1#h`);
      const [nextPath, rest = ''] = (redirected || '').split('?');
      const [nextSearch = '', nextHash = ''] = rest.split('#');
      expect(resolveLegacyDcimRedirect(nextPath, nextSearch ? `?${nextSearch}` : '', nextHash ? `#${nextHash}` : '')).toBeNull();
    }
  });
});

describe('resolveDefaultDcimPath', () => {
  it('supports boolean canViewMap and permission map priority order', () => {
    expect(resolveDefaultDcimPath(true)).toBe('/dcim/overview');
    expect(resolveDefaultDcimPath(false)).toBe('/dcim/rooms');
    expect(resolveDefaultDcimPath({ overview: true, rooms: true, racks: true, odf: true })).toBe('/dcim/overview');
    expect(resolveDefaultDcimPath({ overview: false, rooms: true, racks: true, odf: true })).toBe('/dcim/rooms');
    expect(resolveDefaultDcimPath({ overview: false, rooms: false, racks: true, odf: true })).toBe('/dcim/racks');
    expect(resolveDefaultDcimPath({ overview: false, rooms: false, racks: false, odf: true })).toBe('/dcim/odf');
    expect(resolveDefaultDcimPath({ overview: false, rooms: false, racks: false, odf: false })).toBeNull();
  });
});
