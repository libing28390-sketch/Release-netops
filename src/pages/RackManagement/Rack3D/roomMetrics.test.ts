import { describe, expect, it } from 'vitest';
import type { RackLayout, RackSummary } from '../types';
import {
  computeRackMetrics,
  computeRoomAggregateMetrics,
  createSimulationRacks,
  filterProductionRacks,
  isSimulationRack,
  reconcileRoomAssets,
  type ReconcilablePlanItem,
} from './roomMetrics';

const makeRack = (overrides: Partial<RackSummary> = {}): RackSummary => ({
  id: 'rack-1',
  name: 'R-001',
  datacenter: 'DC-A',
  floor: '1F',
  room: 'A1',
  row: 'A',
  total_u: 42,
  description: '',
  status: 'active',
  created_at: '2026-08-28T00:00:00Z',
  updated_at: '2026-08-28T00:00:00Z',
  site_label: 'DC-A',
  device_count: 4,
  front_used: 8,
  rear_used: 0,
  used_u: 8,
  available_u: 34,
  u_utilization_pct: 19,
  power_capacity_watts: 6000,
  power_used_watts: 1800,
  power_utilization_pct: 30,
  monitored_device_count: 4,
  healthy_device_count: 4,
  offline_device_count: 0,
  unknown_monitoring_device_count: 0,
  unlinked_asset_count: 0,
  unmonitored_device_count: 0,
  invalid_device_count: 0,
  health_status: 'healthy',
  data_quality_status: 'complete',
  ...overrides,
});

describe('ROOM-001 & ROOM-003: reconcileRoomAssets', () => {
  it('reconciles registered vs located vs unlocated vs filtered strictly by CMDB rack ID and excludes non-rack items', () => {
    const racks = [
      makeRack({ id: 'rack-1', name: 'A-01' }),
      makeRack({ id: 'rack-2', name: 'A-02' }),
      makeRack({ id: 'rack-3', name: 'A-03' }),
      // Duplicate CMDB row must be deduplicated
      makeRack({ id: 'rack-2', name: 'A-02' }),
    ];

    const planItems: ReconcilablePlanItem[] = [
      { id: 'pi-1', item_type: 'rack', label: 'A-01', rack_id: 'rack-1' },
      { id: 'pi-2', item_type: 'rack', label: 'A-02', asset_id: 'rack-2' },
      // Duplicate binding for rack-1 must NOT inflate locatedCount
      { id: 'pi-dup', item_type: 'rack', label: 'A-01-dup', rack_id: 'rack-1' },
      // Unbound plan rack must NOT be fabricated into CMDB counts
      { id: 'pi-unbound', item_type: 'rack', label: 'Phantom-99', rack_id: null },
      // Non-rack facilities must NEVER count as racks
      { id: 'pi-odf', item_type: 'odf', label: 'ODF-01' },
      { id: 'pi-crac', item_type: 'crac', label: 'CRAC-01' },
      { id: 'pi-wall', item_type: 'wall', label: 'North Wall' },
      { id: 'pi-tray', item_type: 'fiber_tray', label: 'Tray-A' },
    ];

    const res = reconcileRoomAssets(racks, planItems);
    expect(res.registeredCount).toBe(3);
    expect(res.locatedCount).toBe(2);
    expect(res.unlocatedRacks.map((r) => r.id)).toEqual(['rack-3']);
    expect(res.visibleCount).toBe(2);
    expect(res.filteredOutCount).toBe(0);
    expect(res.excludedNonRackItemCount).toBe(4);
    expect(res.unboundPlanItemIds).toEqual(['pi-unbound']);
    expect(res.summaryLabel).toBe('已登记 3 · 已定位 2 · 待定位 1');
    expect(res.missingReasons.some((m) => m.code === 'unlocated_in_2d_plan' && m.rackId === 'rack-3')).toBe(true);
    expect(res.missingReasons.some((m) => m.code === 'unbound_plan_rack' && m.planItemId === 'pi-unbound')).toBe(true);
    expect(res.missingReasons.some((m) => m.code === 'duplicate_plan_binding' && m.rackId === 'rack-1')).toBe(true);

    // Filtering down to 1 visible rack reports honest filteredOutCount
    const filtered = reconcileRoomAssets(racks, planItems, ['rack-1', '__preview__:fake-1']);
    expect(filtered.visibleCount).toBe(1);
    expect(filtered.filteredOutCount).toBe(1);
    expect(filtered.summaryLabel).toContain('当前可见 1');
  });

  it('never counts simulation or synthetic preview racks as registered CMDB assets', () => {
    const simRacks = createSimulationRacks(10, 'test');
    const previewRack = makeRack({ id: '__preview__:item-1', name: 'Preview' });
    const realRack = makeRack({ id: 'cmdb-1', name: 'Real-01' });

    const res = reconcileRoomAssets([realRack, previewRack, ...simRacks], [
      { id: 'pi-1', item_type: 'rack', rack_id: 'cmdb-1' },
    ]);

    expect(res.registeredCount).toBe(1);
    expect(res.locatedCount).toBe(1);
    expect(res.unlocatedRacks).toHaveLength(0);
    expect(res.summaryLabel).toBe('已登记 1 · 已定位 1');
  });
});

describe('ROOM-004 & ROOM-013: computeRackMetrics provenance & honesty', () => {
  it('computes deduplicated U intervals and exact maxContiguousFreeU from RackLayout', () => {
    const rack = makeRack({ id: 'rack-u', total_u: 10, used_u: 99 });
    const layout: RackLayout = {
      id: 'rack-u',
      name: 'R-U',
      datacenter: 'DC-A',
      room: 'A1',
      row: 'A',
      total_u: 10,
      description: '',
      status: 'active',
      power_capacity_watts: 4000,
      front_used: 4,
      rear_used: 2,
      total_used: 6,
      available_u: 4,
      devices: [
        // U1..U2 (2U)
        {
          id: 'd1', name: 'sw-1', rack_id: 'rack-u', device_type_id: 'dt', start_u: 1, position: 'front',
          status: 'active', serial_number: 's1', asset_id: 'a1', model: 'm', vendor: 'v', u_height: 2,
          device_role: 'switch', is_full_depth: 1, power_watts: 600,
        },
        // Overlapping rear device on U2..U3 -> union is U1..U3 (3U, NOT 4U!)
        {
          id: 'd2', name: 'sw-2', rack_id: 'rack-u', device_type_id: 'dt', start_u: 2, position: 'rear',
          status: 'active', serial_number: 's2', asset_id: 'a2', model: 'm', vendor: 'v', u_height: 2,
          device_role: 'switch', is_full_depth: 0, power_watts: 400,
        },
        // U8 (1U) -> free gaps are U4..U7 (4U contiguous) and U9..U10 (2U contiguous)
        {
          id: 'd3', name: 'fw-1', rack_id: 'rack-u', device_type_id: 'dt', start_u: 8, position: 'front',
          status: 'active', serial_number: 's3', asset_id: 'a3', model: 'm', vendor: 'v', u_height: 1,
          device_role: 'firewall', is_full_depth: 1, power_watts: 200,
        },
        // Zero-U PDU must not consume standard U slots
        {
          id: 'd4', name: 'pdu-0u', rack_id: 'rack-u', device_type_id: 'dt', start_u: 4, position: 'left_side',
          mount_kind: 'zero_u', status: 'active', serial_number: 's4', asset_id: 'a4', model: 'm', vendor: 'v',
          u_height: 2, device_role: 'pdu', is_full_depth: 0, power_watts: 0,
        },
      ],
    };

    const m = computeRackMetrics(rack, layout);
    expect(m.usedU.value).toBe(4);
    expect(m.usedU.source).toBe('cmdb_calc');
    expect(m.freeU.value).toBe(6);
    expect(m.maxContiguousFreeU.value).toBe(4);
    expect(m.uUtilizationPct.value).toBe(40);
    // Rated power summed from device ledger (600 + 400 + 200 = 1200W), measuredPowerW stays no_data!
    expect(m.ratedPowerW.value).toBe(1200);
    expect(m.ratedPowerW.source).toBe('cmdb_calc');
    expect(m.measuredPowerW.value).toBeNull();
    expect(m.measuredPowerW.source).toBe('no_data');
    expect(m.powerLoadPct.value).toBe(30); // 1200 / 4000
    expect(m.powerDenominatorW).toBe(4000);
    expect(m.powerLoadPct.formulaNote).toContain('4000W');
  });

  it('distinguishes realtime PDU/sensor telemetry vs model_estimate vs no_data and never claims fake sensor', () => {
    const rack = makeRack({ power_used_watts: 2000, power_capacity_watts: 5000 });
    const nowMs = Date.parse('2026-12-01T12:00:00Z');

    // Case 1: No telemetry -> measuredPowerW is no_data, exhaustTempC is model_estimate with formula disclosure
    const estimated = computeRackMetrics(rack, null, { nowMs });
    expect(estimated.measuredPowerW.source).toBe('no_data');
    expect(estimated.ratedPowerW.source).toBe('cmdb_calc');
    expect(estimated.exhaustTempC.source).toBe('model_estimate');
    expect(estimated.exhaustTempC.quality).toBe('estimated');
    expect(estimated.exhaustTempC.modelVersion).toBe('ashrae-linear-v1');
    expect(estimated.exhaustTempC.formulaNote).toContain('非实测传感器');
    expect(estimated.exhaustTempC.value).toBeCloseTo(32.5, 1);

    // Case 2: Live PDU + sensor telemetry -> realtime + verified
    const live = computeRackMetrics(rack, null, {
      nowMs,
      telemetry: {
        measuredPowerW: 2500,
        exhaustTempC: 36.4,
        observedAt: '2026-12-01T11:55:00Z',
      },
    });
    expect(live.measuredPowerW.source).toBe('realtime');
    expect(live.measuredPowerW.quality).toBe('verified');
    expect(live.measuredPowerW.value).toBe(2500);
    expect(live.powerLoadPct.value).toBe(50);
    expect(live.powerLoadPct.source).toBe('realtime');
    expect(live.exhaustTempC.source).toBe('realtime');
    expect(live.exhaustTempC.value).toBe(36.4);
    expect(live.thermalHealth.value).toBe('warning');

    // Case 3: Missing power and sensor -> exhaustTempC is no_data, thermalHealth is unknown
    const noDataRack = makeRack({
      device_count: 2,
      power_used_watts: 0,
      power_capacity_watts: undefined,
      power_capacity_w: undefined,
    });
    const missing = computeRackMetrics(noDataRack);
    expect(missing.exhaustTempC.source).toBe('no_data');
    expect(missing.exhaustTempC.value).toBeNull();
    expect(missing.thermalHealth.value).toBe('unknown');
    expect(missing.powerLoadPct.source).toBe('no_data');
    expect(missing.powerDenominatorW).toBeNull();
  });

  it('never defaults unmonitored, empty, or stale racks to normal health', () => {
    const nowMs = Date.parse('2026-12-01T12:00:00Z');

    const unmonitored = makeRack({
      health_status: 'healthy',
      device_count: 3,
      monitored_device_count: 0,
      healthy_device_count: 0,
      unmonitored_device_count: 3,
    });
    expect(computeRackMetrics(unmonitored).healthStatus.value).toBe('unknown');

    const empty = makeRack({ device_count: 0, health_status: 'empty' });
    expect(computeRackMetrics(empty).healthStatus.value).toBe('unknown');

    const stale = makeRack({ health_status: 'healthy', monitored_device_count: 4 });
    const staleMetrics = computeRackMetrics(stale, null, {
      nowMs,
      monitoringObservedAt: '2026-12-01T10:00:00Z', // 2 hours old > 15 min
    });
    expect(staleMetrics.healthStatus.value).toBe('unknown');
    expect(staleMetrics.healthStatus.quality).toBe('stale');

    const critical = makeRack({ offline_device_count: 1, health_status: 'offline' });
    expect(computeRackMetrics(critical).healthStatus.value).toBe('critical');

    const maintenance = makeRack({ status: 'maintenance', health_status: 'unknown', offline_device_count: 0 });
    expect(computeRackMetrics(maintenance).healthStatus.value).toBe('maintenance');
  });
});

describe('ROOM-014: Simulation Isolation & 10/100/300/1000-rack Benchmarks', () => {
  it('isolates simulation racks from production CMDB aggregates and marks simulation mode explicitly', () => {
    const realRacks = [
      makeRack({ id: 'prod-1', name: 'P-01', power_used_watts: 1500, power_capacity_watts: 6000 }),
      makeRack({ id: 'prod-2', name: 'P-02', power_used_watts: 2500, power_capacity_watts: 6000 }),
    ];
    const simRacks = createSimulationRacks(100, 'bench-100');

    expect(simRacks).toHaveLength(100);
    expect(simRacks.every((r) => isSimulationRack(r) && r.metricSource === 'simulation')).toBe(true);
    expect(filterProductionRacks([...realRacks, ...simRacks])).toHaveLength(2);

    // Production aggregate MUST strip all 100 simulation racks
    const prodAgg = computeRoomAggregateMetrics([...realRacks, ...simRacks], { mode: 'production' });
    expect(prodAgg.rackCount).toBe(2);
    expect(prodAgg.excludedSimulationCount).toBe(100);
    expect(prodAgg.simulationIsolated).toBe(true);
    expect(prodAgg.ratedPowerW.value).toBe(4000);
    expect(prodAgg.ratedPowerW.source).toBe('cmdb_calc');

    // Simulation aggregate explicitly tags every metric with source: 'simulation'
    const simAgg = computeRoomAggregateMetrics(simRacks, { mode: 'simulation' });
    expect(simAgg.rackCount).toBe(100);
    expect(simAgg.ratedPowerW.source).toBe('simulation');
    expect(simAgg.hottestExhaustTempC.source).toBe('simulation');
    expect(simAgg.healthStatus.source).toBe('simulation');
  });

  for (const count of [10, 100, 300, 1000]) {
    it(`benchmarks metrics + reconciliation for ${count} racks within budget`, () => {
      const simRacks = createSimulationRacks(count, `bench-${count}`);
      const t0 = performance.now();
      const agg = computeRoomAggregateMetrics(simRacks, { mode: 'simulation' });
      const elapsedMs = performance.now() - t0;

      expect(agg.rackCount).toBe(count);
      expect(agg.ratedPowerW.source).toBe('simulation');
      expect(elapsedMs).toBeLessThan(250);
    });
  }
});
