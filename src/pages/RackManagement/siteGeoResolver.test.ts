import { describe, expect, it } from 'vitest';
import {
  MAP_DATA_REGISTRY,
  aggregateHealthStatus,
  clusterSitesByCity,
  deriveRackHealthStatus,
  partitionResolvedSites,
  resolveSiteGeo,
  validateGeoCoordinates,
} from './siteGeoResolver';
import type { RackSummary } from './types';

function makeRack(
  id: string,
  siteId: string,
  usedU: number,
  powerW: number | undefined,
  offline = 0,
  overrides: Partial<RackSummary> = {},
): RackSummary {
  return {
    id,
    name: id,
    site_id: siteId,
    total_u: 42,
    used_u: usedU,
    device_count: usedU > 0 ? 3 : 0,
    power_used_watts: powerW as number,
    offline_device_count: offline,
    health_status: offline > 0 ? 'offline' : 'healthy',
    ...overrides,
  } as RackSummary;
}

describe('siteGeoResolver', () => {
  it('resolves Chinese city/province addresses and clusters same-city districts cleanly', () => {
    const sites = [
      { id: 's1', site_code: 'S1', site_name: 'WH-DC-01', country: '中国', state_province: '湖北', city: '武汉', district: '武昌区', address: '楚天大厦数据中心', timezone: 'Asia/Shanghai' },
      { id: 's2', site_code: 'S2', site_name: 'WH-DC-02', country: '中国', state_province: '湖北', city: '武汉', district: '洪山区', address: '东湖高新区数据中心二', timezone: 'Asia/Shanghai' },
      { id: 's3', site_code: 'S3', site_name: 'WH-DC-03', country: '中国', state_province: '湖北', city: '武汉', district: '硚口区', address: '数据中心大厦', timezone: 'Asia/Shanghai' },
    ];
    const racks = [
      makeRack('r1', 's1', 9, 1800, 0),
      makeRack('r2', 's2', 10, 2200, 1),
    ];

    const clusters = clusterSitesByCity(sites, racks, true);
    expect(clusters).toHaveLength(1);
    expect(clusters[0].cityLabel).toBe('武汉');
    expect(clusters[0].sites).toHaveLength(3);
    expect(clusters[0].rackCount).toBe(2);
    expect(clusters[0].powerW).toBe(4000);
    expect(clusters[0].measuredPowerW).toBe(4000);
    expect(clusters[0].alerting).toBe(true);
    expect(clusters[0].healthStatus).toBe('critical');
    expect(clusters[0].lon).toBeCloseTo(114.3, 1);
    expect(clusters[0].lat).toBeCloseTo(30.6, 1);
  });

  it('resolves global English DC hubs and falls back cleanly on timezone', () => {
    const sg = resolveSiteGeo({ id: 'sg', site_code: 'SG', site_name: 'SG-DC-01', country: 'Singapore', city: 'Singapore' });
    expect(sg.precision).toBe('city');
    expect(sg.hasValidCoord).toBe(true);
    expect(sg.lon).toBeCloseTo(103.8, 1);

    const fra = resolveSiteGeo({ id: 'de', site_code: 'DE', site_name: 'FRA-01', country: 'Germany', city: 'Frankfurt' });
    expect(fra.precision).toBe('city');
    expect(fra.lat).toBeCloseTo(50.1, 1);

    const tzOnly = resolveSiteGeo({ id: 'tz', site_code: 'TZ', site_name: 'Unknown-01', timezone: 'Asia/Tokyo' });
    expect(tzOnly.precision).toBe('timezone');
    expect(tzOnly.lon).toBeCloseTo(139.7, 1);
  });

  // MAP-004 / T04 / T05: Strict coordinate validation, legal (0, 0), and no silent default to China center
  it('T04: validates explicit WGS84 coordinates strictly and accepts legal (0, 0)', () => {
    expect(validateGeoCoordinates(0, 0)).toEqual({ valid: true, lat: 0, lon: 0 });
    expect(validateGeoCoordinates(-90, -180)).toEqual({ valid: true, lat: -90, lon: -180 });
    expect(validateGeoCoordinates(90, 180)).toEqual({ valid: true, lat: 90, lon: 180 });

    expect(validateGeoCoordinates(90.1, 0).valid).toBe(false);
    expect(validateGeoCoordinates(-91, 0).valid).toBe(false);
    expect(validateGeoCoordinates(0, 180.5).valid).toBe(false);
    expect(validateGeoCoordinates(0, -181).valid).toBe(false);
    expect(validateGeoCoordinates(Number.NaN, 114).valid).toBe(false);
    expect(validateGeoCoordinates(30, Number.POSITIVE_INFINITY).valid).toBe(false);
    expect(validateGeoCoordinates(null, 114).valid).toBe(false);

    const nullIsland = resolveSiteGeo({
      id: 'eq-0',
      site_code: 'EQ0',
      site_name: 'Gulf-of-Guinea-Buoy',
      latitude: 0,
      longitude: 0,
    });
    expect(nullIsland.precision).toBe('exact');
    expect(nullIsland.hasValidCoord).toBe(true);
    expect(nullIsland.invalidExplicitCoord).toBe(false);
    expect(nullIsland.lat).toBe(0);
    expect(nullIsland.lon).toBe(0);
  });

  it('T05: never silently defaults missing or invalid coordinates to Beijing/Wuhan/China center', () => {
    const missing = resolveSiteGeo({
      id: 'missing-1',
      site_code: 'M1',
      site_name: 'Unconfigured-Site',
    });
    expect(missing.precision).toBe('unmatched');
    expect(missing.hasValidCoord).toBe(false);
    expect(missing.lon).toBeNull();
    expect(missing.lat).toBeNull();

    const invalid = resolveSiteGeo({
      id: 'invalid-1',
      site_code: 'INV1',
      site_name: 'Broken-GPS-Site',
      latitude: 999,
      longitude: -999,
    });
    expect(invalid.precision).toBe('unmatched');
    expect(invalid.hasValidCoord).toBe(false);
    expect(invalid.invalidExplicitCoord).toBe(true);
    expect(invalid.lon).toBeNull();
    expect(invalid.lat).toBeNull();

    const partitioned = partitionResolvedSites(
      [
        { id: 'bj', site_code: 'BJ', site_name: 'BJ-1', city: '北京' },
        { id: 'bj', site_code: 'BJ', site_name: 'BJ-1-DUP', city: '北京' }, // duplicate ID
        { id: 'missing-1', site_code: 'M1', site_name: 'Unconfigured-Site' },
      ],
      [],
      true,
    );
    expect(partitioned.located).toHaveLength(1);
    expect(partitioned.unlocated).toHaveLength(1);
    expect(partitioned.all).toHaveLength(2);
  });

  it('MAP-004: exports traceable MAP_DATA_REGISTRY with DataV GS(2024)0650 review note and world-atlas metadata', () => {
    const chinaMeta = MAP_DATA_REGISTRY.find((m) => m.id === 'china-standard-full');
    const worldMeta = MAP_DATA_REGISTRY.find((m) => m.id === 'world-countries-110m');

    expect(chinaMeta).toBeDefined();
    expect(chinaMeta?.reviewNumber).toBe('GS(2024)0650');
    expect(chinaMeta?.reviewVerificationStatus).toBe('pending_external_verification');
    expect(chinaMeta?.source).toContain('100000_full.json');

    expect(worldMeta).toBeDefined();
    expect(worldMeta?.file).toBe('world-atlas/countries-110m.json');
    expect(worldMeta?.license).toContain('ISC');
  });

  // MAP-009 / T07 / T08: Honest 5-state health semantics + rated vs measured power
  it('T07: derives honest 5-state health status (empty is not fault; unmonitored is unknown; maintenance never masks critical)', () => {
    // Empty site -> unknown, not alerting, uUtilizationPct null
    const emptySite = resolveSiteGeo({ id: 'empty', site_code: 'E1', site_name: 'Empty-DC', city: '上海', status: 'active' }, []);
    expect(emptySite.healthStatus).toBe('unknown');
    expect(emptySite.alerting).toBe(false);
    expect(emptySite.uUtilizationPct).toBeNull();
    expect(emptySite.ratedPowerW).toBeNull();
    expect(emptySite.measuredPowerW).toBeNull();

    // Empty rack -> unknown (NOT fault)
    const emptyRack = makeRack('r-empty', 's-empty', 0, undefined, 0, { health_status: 'empty', device_count: 0 });
    expect(deriveRackHealthStatus(emptyRack)).toBe('unknown');

    // Unmonitored rack without explicit healthy evidence -> unknown
    const unmonitoredRack = makeRack('r-unk', 's-unk', 10, undefined, 0, { health_status: 'unknown' });
    expect(deriveRackHealthStatus(unmonitoredRack)).toBe('unknown');

    // Explicit healthy rack -> normal
    const healthyRack = makeRack('r-ok', 's-ok', 10, 1200, 0, { health_status: 'healthy' });
    expect(deriveRackHealthStatus(healthyRack)).toBe('normal');

    // Aggregation precedence: critical > warning > normal > maintenance > unknown
    expect(aggregateHealthStatus([])).toBe('unknown');
    expect(aggregateHealthStatus(['unknown', 'maintenance'])).toBe('maintenance');
    expect(aggregateHealthStatus(['maintenance', 'normal'])).toBe('normal');
    expect(aggregateHealthStatus(['normal', 'warning'])).toBe('warning');
    expect(aggregateHealthStatus(['maintenance', 'critical'])).toBe('critical');
    expect(aggregateHealthStatus(['warning', 'maintenance'])).toBe('warning');

    // Site in maintenance WITH a critical rack MUST report critical
    const maintWithCritical = resolveSiteGeo(
      { id: 's-mc', site_code: 'MC', site_name: 'Maint-Crit', city: '北京', status: 'maintenance' },
      [makeRack('r-crit', 's-mc', 12, 2000, 2, { health_status: 'offline' })],
    );
    expect(maintWithCritical.healthStatus).toBe('critical');
    expect(maintWithCritical.alerting).toBe(true);
  });

  it('T08: distinguishes ratedPowerW from measuredPowerW and deduplicates racks', () => {
    const rackA = makeRack('r1', 's1', 21, undefined, 0, {
      power_capacity_watts: 8000,
      power_used_watts: undefined as unknown as number,
      health_status: 'healthy',
    });
    const rackADup = { ...rackA };
    const resolved = resolveSiteGeo(
      { id: 's1', site_code: 'S1', site_name: 'SZ-DC-01', city: '深圳' },
      [rackA, rackADup],
    );
    expect(resolved.rackCount).toBe(1);
    expect(resolved.ratedPowerW).toBe(8000);
    expect(resolved.measuredPowerW).toBeNull();
    expect(resolved.uUtilizationPct).toBe(50);
  });
});
