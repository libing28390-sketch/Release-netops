import { describe, expect, it } from 'vitest';
import {
  buildFlattenedLocationTree,
  buildUnifiedInfraTree,
  computeMaxContiguousFreeU,
  evaluateTreeDropTarget,
  getDescendantIds,
  getEligibleParentLocations,
  getLocationHierarchyRule,
  isIndustrialRack,
  isRackAlerting,
  resolveImportRackLocation,
  resolveNewRackScope,
  validateImportRackTypes,
  validateLocationHierarchy,
  type SpatialLocationNode,
} from './spatialTree';
import type { RackLayout, RackSummary, RackType } from './types';

function makeLoc(overrides: Partial<SpatialLocationNode> & { id: string; name: string }): SpatialLocationNode {
  return {
    site_id: 'site-1',
    parent_id: null,
    location_type: 'server_room',
    code: overrides.id,
    revision: 1,
    ...overrides,
  };
}

function makeRack(overrides: Partial<RackSummary> & { id: string; name: string }): RackSummary {
  return {
    datacenter: 'WH-DC-01',
    room: '',
    row: '',
    total_u: 42,
    description: '',
    status: 'active',
    created_at: '',
    updated_at: '',
    site_id: 'site-1',
    site_label: 'WH-DC-01',
    device_count: 0,
    front_used: 0,
    rear_used: 0,
    used_u: 0,
    available_u: 42,
    u_utilization_pct: 0,
    power_used_watts: 0,
    power_utilization_pct: null,
    monitored_device_count: 0,
    healthy_device_count: 0,
    offline_device_count: 0,
    unknown_monitoring_device_count: 0,
    unlinked_asset_count: 0,
    unmonitored_device_count: 0,
    invalid_device_count: 0,
    health_status: 'empty',
    data_quality_status: 'empty',
    ...overrides,
  };
}

describe('spatialTree helpers', () => {
  const treeLocs: SpatialLocationNode[] = [
    makeLoc({ id: 'b1', name: '1号生产楼', location_type: 'building' }),
    makeLoc({ id: 'f1', name: '1F', location_type: 'floor', parent_id: 'b1' }),
    makeLoc({ id: 'r1', name: 'A1核心机房', location_type: 'server_room', parent_id: 'f1' }),
    makeLoc({ id: 'r2', name: 'A2弱电间', location_type: 'telecom_closet', parent_id: 'f1' }),
    makeLoc({ id: 'w1', name: '2号车间立柱', location_type: 'column', site_id: 'site-2' }),
  ];

  const racks = [
    { location_id: 'r1' },
    { location_id: 'r1' },
    { location_id: 'r2' },
    { location_id: 'w1' },
  ];

  it('nests locations by hierarchy and rolls up descendant rack counts', () => {
    const flat = buildFlattenedLocationTree(treeLocs, racks, new Set());
    expect(flat.map((n) => `${n.depth}:${n.loc.name}:${n.subtreeRackCount}`)).toEqual([
      '0:1号生产楼:3',
      '1:1F:3',
      '2:A1核心机房:2',
      '2:A2弱电间:1',
      '0:2号车间立柱:1',
    ]);
    expect(flat[0].hasChildren).toBe(true);
    expect(flat[0].directRackCount).toBe(0);
    expect(flat[2].hasChildren).toBe(false);
    expect(flat[2].directRackCount).toBe(2);
  });

  it('hides collapsed descendants while keeping rolled-up subtree rack count', () => {
    const flat = buildFlattenedLocationTree(treeLocs, racks, new Set(['f1']));
    expect(flat.map((n) => `${n.depth}:${n.loc.name}:${n.subtreeRackCount}`)).toEqual([
      '0:1号生产楼:3',
      '1:1F:3',
      '0:2号车间立柱:1',
    ]);
  });

  it('handles site filtering and promotes orphaned children to roots', () => {
    const partial = treeLocs.filter((l) => l.id !== 'b1');
    const flat = buildFlattenedLocationTree(partial, racks, new Set(), 'site-1');
    expect(flat.map((n) => `${n.depth}:${n.loc.id}`)).toEqual([
      '0:f1',
      '1:r1',
      '1:r2',
    ]);
  });

  it('collects descendants safely even on cyclic parent links', () => {
    const cyclic: SpatialLocationNode[] = [
      makeLoc({ id: 'a', name: 'A', parent_id: 'b' }),
      makeLoc({ id: 'b', name: 'B', parent_id: 'a' }),
      makeLoc({ id: 'c', name: 'C', parent_id: 'b' }),
    ];
    const desc = getDescendantIds(cyclic, 'a');
    expect(Array.from(desc).sort()).toEqual(['a', 'b', 'c']);
    const flat = buildFlattenedLocationTree(cyclic, [{ location_id: 'c' }], new Set());
    expect(flat).toHaveLength(3);
  });

  it('detects alerting racks and industrial racks accurately', () => {
    expect(isRackAlerting(makeRack({ id: '1', name: 'R1', offline_device_count: 1 }))).toBe(true);
    expect(isRackAlerting(makeRack({ id: '2', name: 'R2', health_status: 'partial' }))).toBe(true);
    expect(isRackAlerting(makeRack({ id: '3', name: 'R3', health_status: 'healthy' }))).toBe(false);

    const faultLayout = {
      id: '3',
      devices: [{ id: 'd1', name: 'SW-1', status: 'offline' }],
    } as unknown as RackLayout;
    expect(isRackAlerting(makeRack({ id: '3', name: 'R3', health_status: 'healthy' }), faultLayout)).toBe(true);

    expect(isIndustrialRack(makeRack({ id: '4', name: 'P1', mount_form: 'pillar_mount' }))).toBe(true);
    expect(isIndustrialRack(makeRack({ id: '5', name: 'W1' }), treeLocs[4])).toBe(true);
    expect(isIndustrialRack(makeRack({ id: '6', name: 'N1', mount_form: 'floor_standing' }), treeLocs[2])).toBe(false);
  });

  it('builds unified site -> unassigned/location -> rack tree and supports search auto-expand', () => {
    const sites = [
      { id: 'site-1', site_code: 'WH-DC-01', site_name: '武汉主站点' },
      { id: 'site-2', site_code: 'WH-DC-03', site_name: '武汉分站点' },
    ];
    const rackList = [
      makeRack({ id: 'rk-u1', name: 'J-01', site_id: 'site-1', location_id: null }),
      makeRack({ id: 'rk-r1', name: 'test', site_id: 'site-1', location_id: 'r1' }),
      makeRack({ id: 'rk-w1', name: 'P-01', site_id: 'site-2', location_id: 'w1' }),
    ];

    const full = buildUnifiedInfraTree(sites, treeLocs, rackList, new Set());
    expect(full.map((row) => `${row.depth}:${row.kind}:${row.key}:${row.rackCount}`)).toEqual([
      '0:site:site:site-2:1',
      '1:location:loc:w1:1',
      '2:rack:rack:rk-w1:1',
      '0:site:site:site-1:2',
      '1:unassigned:unassigned:site-1:1',
      '2:rack:rack:rk-u1:1',
      '1:location:loc:b1:1',
      '2:location:loc:f1:1',
      '3:location:loc:r1:1',
      '4:rack:rack:rk-r1:1',
      '3:location:loc:r2:0',
    ]);

    const collapsed = buildUnifiedInfraTree(sites, treeLocs, rackList, new Set(['site:site-1', 'loc:w1']));
    expect(collapsed.map((row) => row.key)).toEqual([
      'site:site-2',
      'loc:w1',
      'site:site-1',
    ]);

    const searched = buildUnifiedInfraTree(sites, treeLocs, rackList, new Set(['site:site-1', 'loc:b1']), 'test');
    expect(searched.map((row) => row.key)).toEqual([
      'site:site-1',
      'loc:b1',
      'loc:f1',
      'loc:r1',
      'rack:rk-r1',
    ]);
  });

  it('computes longest contiguous free U run accurately', () => {
    expect(computeMaxContiguousFreeU(42, undefined)).toBeNull();
    expect(
      computeMaxContiguousFreeU(10, { id: 'rk-1', total_u: 10, devices: [] } as unknown as RackLayout),
    ).toBe(10);
    expect(
      computeMaxContiguousFreeU(10, {
        id: 'rk-1',
        total_u: 10,
        devices: [
          { id: 'd1', mount_kind: 'u_mount', start_u: 3, height_u: 2 },
          { id: 'd2', mount_kind: 'zero_u', start_u: 8, height_u: 2 },
        ],
      } as unknown as RackLayout),
    ).toBe(6);
  });

  it('Item 07: resolves new rack scope strictly from current selection without leaking stale site/room', () => {
    // Selecting site-2 with no location selected -> siteId = site-2, locationId = ''
    expect(
      resolveNewRackScope({
        selectedSiteId: 'site-2',
        selectedLocationId: '',
        unassignedOnlySiteId: '',
        locations: treeLocs,
        fallbackSiteId: 'site-1',
      }),
    ).toEqual({ siteId: 'site-2', locationId: '', locationName: '' });

    // Stale selectedLocationId from site-1 while selectedSiteId is site-2 -> locationId cleared!
    expect(
      resolveNewRackScope({
        selectedSiteId: 'site-2',
        selectedLocationId: 'r1',
        unassignedOnlySiteId: '',
        locations: treeLocs,
        fallbackSiteId: 'site-1',
      }),
    ).toEqual({ siteId: 'site-2', locationId: '', locationName: '' });

    // Explicit room button under site-1 -> binds site-1 and r1
    expect(
      resolveNewRackScope({
        presetLocationId: 'r1',
        selectedSiteId: 'site-2',
        selectedLocationId: '',
        unassignedOnlySiteId: '',
        locations: treeLocs,
        fallbackSiteId: 'site-2',
      }),
    ).toEqual({ siteId: 'site-1', locationId: 'r1', locationName: 'A1核心机房' });
  });

  it('Item 06: validates imported rack types with exact Excel row numbers and allows blank types', () => {
    const rackTypes: RackType[] = [
      { id: 'rt-42', name: '标准42U机柜', total_u: 42 },
      { id: 'rt-24', name: '壁挂24U', total_u: 24 },
    ];
    const ok = validateImportRackTypes(
      [
        { excelRow: 2, rackTypeName: '标准42U机柜' },
        { excelRow: 3, rackTypeName: '' },
      ],
      rackTypes,
      true,
    );
    expect(ok.valid).toBe(true);
    expect(ok.matchedByExcelRow.get(2)?.id).toBe('rt-42');
    expect(ok.matchedByExcelRow.has(3)).toBe(false);

    const bad = validateImportRackTypes(
      [
        { excelRow: 2, rackTypeName: '标准42U机柜' },
        { excelRow: 4, rackTypeName: '不存在型号X' },
      ],
      rackTypes,
      true,
    );
    expect(bad.valid).toBe(false);
    expect(bad.errors[0]).toContain('第 4 行');
    expect(bad.errors[0]).toContain('不存在型号X');
  });

  it('enforces strict Site -> Building -> Floor -> Room hierarchy rules and eligible parent filtering', () => {
    const locs = [
      makeLoc({ id: 'b1', name: '1号数据中心', location_type: 'building', parent_id: null }),
      makeLoc({ id: 'b2', name: '4号楼', location_type: 'building', parent_id: null }),
      makeLoc({ id: 'f1', name: '1楼', location_type: 'floor', parent_id: 'b1' }),
      makeLoc({ id: 'f2', name: '2楼', location_type: 'floor', parent_id: null }),
      makeLoc({ id: 'r1', name: 'A1机房', location_type: 'server_room', parent_id: 'f1' }),
    ];

    // Building sits at site root only; canonical plan_kind is campus
    expect(getLocationHierarchyRule('building').planKind).toBe('campus');
    expect(getEligibleParentLocations(locs, 'site-1', 'building')).toEqual([]);
    expect(
      validateLocationHierarchy({ locationType: 'building', parentId: 'f1', siteId: 'site-1', locations: locs }).valid,
    ).toBe(false);
    expect(
      validateLocationHierarchy({ locationType: 'building', parentId: '', siteId: 'site-1', locations: locs }).valid,
    ).toBe(true);

    // Floor MUST select a building (never site root, never another floor)
    expect(getEligibleParentLocations(locs, 'site-1', 'floor').map((l) => l.id)).toEqual(['b1', 'b2']);
    expect(
      validateLocationHierarchy({ locationType: 'floor', parentId: '', siteId: 'site-1', locations: locs }).valid,
    ).toBe(false);
    expect(
      validateLocationHierarchy({ locationType: 'floor', parentId: 'f1', siteId: 'site-1', locations: locs }).valid,
    ).toBe(false);
    expect(
      validateLocationHierarchy({ locationType: 'floor', parentId: 'b1', siteId: 'site-1', locations: locs }).valid,
    ).toBe(true);

    // Server room MUST select a floor (never site root, never building directly); attached floors sorted first
    expect(getEligibleParentLocations(locs, 'site-1', 'server_room').map((l) => l.id)).toEqual(['f1', 'f2']);
    expect(
      validateLocationHierarchy({ locationType: 'server_room', parentId: '', siteId: 'site-1', locations: locs }).valid,
    ).toBe(false);
    expect(
      validateLocationHierarchy({ locationType: 'server_room', parentId: 'b1', siteId: 'site-1', locations: locs }).valid,
    ).toBe(false);
    expect(
      validateLocationHierarchy({ locationType: 'server_room', parentId: 'f1', siteId: 'site-1', locations: locs }).valid,
    ).toBe(true);
  });

  it('resolves imported rack Excel rows along Site -> Building -> Floor -> Room and rejects wrong levels', () => {
    const locs = [
      makeLoc({ id: 'b1', name: '1号数据中心', location_type: 'building', parent_id: null }),
      makeLoc({ id: 'b2', name: '4号楼', location_type: 'building', parent_id: null }),
      makeLoc({ id: 'f1', name: '1楼', location_type: 'floor', parent_id: 'b1' }),
      makeLoc({ id: 'f2', name: '1楼', location_type: 'floor', parent_id: 'b2' }),
      makeLoc({ id: 'r1', name: 'A1机房', location_type: 'server_room', parent_id: 'f1' }),
      makeLoc({ id: 'r2', name: 'A1机房', location_type: 'server_room', parent_id: 'f2' }),
    ];

    // Disambiguates identical floor/room names across two buildings
    const resB2 = resolveImportRackLocation({
      excelRow: 2,
      siteId: 'site-1',
      buildingName: '4号楼',
      floorName: '1楼',
      roomName: 'A1机房',
      locations: locs,
    });
    expect(resB2.valid).toBe(true);
    expect(resB2.locationId).toBe('r2');

    // Rejects putting a building or floor directly into room column
    const wrongLevel = resolveImportRackLocation({
      excelRow: 3,
      siteId: 'site-1',
      roomName: '1号数据中心',
      locations: locs,
    });
    expect(wrongLevel.valid).toBe(false);
    expect(wrongLevel.error).toContain('第 3 行');

    // Rejects missing floor under building
    const missingFloor = resolveImportRackLocation({
      excelRow: 4,
      siteId: 'site-1',
      buildingName: '4号楼',
      floorName: '9楼',
      roomName: 'A1机房',
      locations: locs,
    });
    expect(missingFloor.valid).toBe(false);
    expect(missingFloor.error).toContain('第 4 行');
  });

  it('evaluates tree drag-and-drop relocation targets across sites strictly by hierarchy', () => {
    const locs = [
      makeLoc({ id: 'b1', site_id: 'site-1', name: '1号楼', location_type: 'building', parent_id: null }),
      makeLoc({ id: 'f1', site_id: 'site-1', name: '1楼', location_type: 'floor', parent_id: 'b1' }),
      makeLoc({ id: 'r1', site_id: 'site-1', name: 'A1机房', location_type: 'server_room', parent_id: 'f1' }),
      makeLoc({ id: 'b2', site_id: 'site-2', name: '2号楼', location_type: 'building', parent_id: null }),
      makeLoc({ id: 'f2', site_id: 'site-2', name: '1楼', location_type: 'floor', parent_id: 'b2' }),
      makeLoc({ id: 'r2', site_id: 'site-2', name: 'B1机房', location_type: 'server_room', parent_id: 'f2' }),
    ];

    // Building -> another Site: allowed (cross-site)
    expect(
      evaluateTreeDropTarget(
        { kind: 'location', id: 'b1', siteId: 'site-1', locationType: 'building', parentId: null, name: '1号楼' },
        { kind: 'site', siteId: 'site-2', name: 'WH-DC-02' },
        locs,
      ),
    ).toMatchObject({ allowed: true, isCrossSite: true, targetSiteId: 'site-2', targetParentId: null });

    // Building -> a Floor: denied
    expect(
      evaluateTreeDropTarget(
        { kind: 'location', id: 'b1', siteId: 'site-1', locationType: 'building', parentId: null, name: '1号楼' },
        { kind: 'location', siteId: 'site-2', locationId: 'f2', locationType: 'floor', name: '1楼' },
        locs,
      ).allowed,
    ).toBe(false);

    // Floor -> Building in another site: allowed (cross-site)
    expect(
      evaluateTreeDropTarget(
        { kind: 'location', id: 'f1', siteId: 'site-1', locationType: 'floor', parentId: 'b1', name: '1楼' },
        { kind: 'location', siteId: 'site-2', locationId: 'b2', locationType: 'building', name: '2号楼' },
        locs,
      ),
    ).toMatchObject({ allowed: true, isCrossSite: true, targetSiteId: 'site-2', targetParentId: 'b2' });

    // Rack -> Room in another site: allowed; Rack -> Building: denied
    expect(
      evaluateTreeDropTarget(
        { kind: 'rack', id: 'rk-1', siteId: 'site-1', locationId: 'r1', name: 'J-01' },
        { kind: 'location', siteId: 'site-2', locationId: 'r2', locationType: 'server_room', name: 'B1机房' },
        locs,
      ),
    ).toMatchObject({ allowed: true, isCrossSite: true, targetSiteId: 'site-2', targetParentId: 'r2' });
    expect(
      evaluateTreeDropTarget(
        { kind: 'rack', id: 'rk-1', siteId: 'site-1', locationId: 'r1', name: 'J-01' },
        { kind: 'location', siteId: 'site-2', locationId: 'b2', locationType: 'building', name: '2号楼' },
        locs,
      ).allowed,
    ).toBe(false);
  });
});
