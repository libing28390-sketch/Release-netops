import { describe, expect, it } from 'vitest';
import type { RackLayout, RackSummary } from '../types';
import { computeRackMetrics, computeRoomAggregateMetrics, createSimulationRacks, filterProductionRacks, isSimulationRack, reconcileRoomAssets, type ReconcilablePlanItem } from './roomMetrics';
import { makeRackSummary } from '../../../test/rackFixtures';

const makeRack = (overrides: Partial<RackSummary> = {}): RackSummary => makeRackSummary({
  floor: '1F', room: 'A1', row: 'A', created_at: '2026-08-28T00:00:00Z', updated_at: '2026-08-28T00:00:00Z',
  device_count: 4, front_used: 8, used_u: 8, available_u: 34, u_utilization_pct: 19,
  power_capacity_watts: 6000, power_used_watts: 1800, power_utilization_pct: 30,
  monitored_device_count: 4, healthy_device_count: 4, health_status: 'healthy', data_quality_status: 'complete',
  ...overrides,
});

describe('ROOM-001 & ROOM-003: reconcileRoomAssets', () => {
  it('reconciles registered vs located vs unlocated vs filtered strictly by CMDB rack ID and excludes non-rack items', () => {
    const racks = [makeRack({ id: 'rack-1', name: 'A-01' }), makeRack({ id: 'rack-2', name: 'A-02' }), makeRack({ id: 'rack-3', name: 'A-03' }), makeRack({ id: 'rack-2', name: 'A-02' })];
    const planItems: ReconcilablePlanItem[] = [
      { id: 'pi-1', item_type: 'rack', label: 'A-01', rack_id: 'rack-1' },
      { id: 'pi-2', item_type: 'rack', label: 'A-02', asset_id: 'rack-2' },
      { id: 'pi-dup', item_type: 'rack', label: 'A-01-dup', rack_id: 'rack-1' },
      { id: 'pi-unbound', item_type: 'rack', label: 'Phantom-99', rack_id: null },
      { id: 'pi-odf', item_type: 'odf', label: 'ODF-01' },
      { id: 'pi-crac', item_type: 'crac', label: 'CRAC-01' },
      { id: 'pi-wall', item_type: 'wall', label: 'North Wall' },
      { id: 'pi-tray', item_type: 'fiber_tray', label: 'Tray-A' },
    ];
    const res = reconcileRoomAssets(racks, planItems);
    expect(res).toMatchObject({ registeredCount: 3, locatedCount: 2, visibleCount: 2, filteredOutCount: 0, excludedNonRackItemCount: 4, unboundPlanItemIds: ['pi-unbound'], summaryLabel: '已登记 3 · 已定位 2 · 待定位 1' });
    expect(res.unlocatedRacks.map((r) => r.id)).toEqual(['rack-3']);
    expect(res.missingReasons.some((m) => m.code === 'unlocated_in_2d_plan' && m.rackId === 'rack-3')).toBe(true);
    expect(res.missingReasons.some((m) => m.code === 'unbound_plan_rack' && m.planItemId === 'pi-unbound')).toBe(true);
    expect(res.missingReasons.some((m) => m.code === 'duplicate_plan_binding' && m.rackId === 'rack-1')).toBe(true);
    const filtered = reconcileRoomAssets(racks, planItems, ['rack-1', '__preview__:fake-1']);
    expect(filtered.visibleCount).toBe(1);
    expect(filtered.filteredOutCount).toBe(1);
    expect(filtered.summaryLabel).toContain('当前可见 1');
  });

  it('never counts simulation or synthetic preview racks as registered CMDB assets', () => {
    const res = reconcileRoomAssets([makeRack({ id: 'cmdb-1', name: 'Real-01' }), makeRack({ id: '__preview__:item-1', name: 'Preview' }), ...createSimulationRacks(10, 'test')], [{ id: 'pi-1', item_type: 'rack', rack_id: 'cmdb-1' }]);
    expect(res).toMatchObject({ registeredCount: 1, locatedCount: 1, summaryLabel: '已登记 1 · 已定位 1' });
    expect(res.unlocatedRacks).toHaveLength(0);
  });
});

describe('ROOM-004 & ROOM-013: computeRackMetrics provenance & honesty', () => {
  it('computes deduplicated U intervals and exact maxContiguousFreeU from RackLayout', () => {
    const dev = (id: string, start_u: number, u_height: number, position: string, power_watts: number, extra: Record<string, unknown> = {}) => ({
      id, name: id, rack_id: 'rack-u', device_type_id: 'dt', start_u, position, status: 'active',
      serial_number: id, asset_id: id, model: 'm', vendor: 'v', u_height, device_role: 'switch',
      is_full_depth: position === 'front' ? 1 : 0, power_watts, ...extra,
    });
    const layout: RackLayout = {
      id: 'rack-u', name: 'R-U', datacenter: 'DC-A', room: 'A1', row: 'A', total_u: 10, description: '',
      status: 'active', power_capacity_watts: 4000, front_used: 4, rear_used: 2, total_used: 6, available_u: 4,
      devices: [dev('d1', 1, 2, 'front', 600), dev('d2', 2, 2, 'rear', 400), dev('d3', 8, 1, 'front', 200, { device_role: 'firewall' }), dev('d4', 4, 2, 'left_side', 0, { mount_kind: 'zero_u', device_role: 'pdu' })],
    };
    const m = computeRackMetrics(makeRack({ id: 'rack-u', total_u: 10, used_u: 99 }), layout);
    expect(m.usedU).toMatchObject({ value: 4, source: 'cmdb_calc' });
    expect(m.freeU.value).toBe(6);
    expect(m.maxContiguousFreeU.value).toBe(4);
    expect(m.uUtilizationPct.value).toBe(40);
    expect(m.ratedPowerW).toMatchObject({ value: 1200, source: 'cmdb_calc' });
    expect(m.measuredPowerW).toMatchObject({ value: null, source: 'no_data' });
    expect(m.powerLoadPct.value).toBe(30);
    expect(m.powerDenominatorW).toBe(4000);
    expect(m.powerLoadPct.formulaNote).toContain('4000W');
  });

  it('distinguishes realtime PDU/sensor telemetry vs model_estimate vs no_data and never claims fake sensor', () => {
    const rack = makeRack({ power_used_watts: 2000, power_capacity_watts: 5000 });
    const nowMs = Date.parse('2026-12-01T12:00:00Z');
    const estimated = computeRackMetrics(rack, null, { nowMs });
    expect(estimated.measuredPowerW.source).toBe('no_data');
    expect(estimated.ratedPowerW.source).toBe('cmdb_calc');
    expect(estimated.exhaustTempC).toMatchObject({ source: 'model_estimate', quality: 'estimated', modelVersion: 'ashrae-linear-v1' });
    expect(estimated.exhaustTempC.formulaNote).toContain('非实测传感器');
    expect(estimated.exhaustTempC.value).toBeCloseTo(32.5, 1);
    const live = computeRackMetrics(rack, null, { nowMs, telemetry: { measuredPowerW: 2500, exhaustTempC: 36.4, observedAt: '2026-12-01T11:55:00Z' } });
    expect(live.measuredPowerW).toMatchObject({ source: 'realtime', quality: 'verified', value: 2500 });
    expect(live.powerLoadPct).toMatchObject({ value: 50, source: 'realtime' });
    expect(live.exhaustTempC).toMatchObject({ source: 'realtime', value: 36.4 });
    expect(live.thermalHealth.value).toBe('warning');
    const missing = computeRackMetrics(makeRack({ device_count: 2, power_used_watts: 0, power_capacity_watts: undefined, power_capacity_w: undefined }));
    expect(missing.exhaustTempC).toMatchObject({ source: 'no_data', value: null });
    expect(missing.thermalHealth.value).toBe('unknown');
    expect(missing.powerLoadPct.source).toBe('no_data');
    expect(missing.powerDenominatorW).toBeNull();
  });

  it('never defaults unmonitored, empty, or stale racks to normal health', () => {
    const nowMs = Date.parse('2026-12-01T12:00:00Z');
    expect(computeRackMetrics(makeRack({ health_status: 'healthy', device_count: 3, monitored_device_count: 0, healthy_device_count: 0, unmonitored_device_count: 3 })).healthStatus.value).toBe('unknown');
    expect(computeRackMetrics(makeRack({ device_count: 0, health_status: 'empty' })).healthStatus.value).toBe('unknown');
    expect(computeRackMetrics(makeRack({ health_status: 'healthy', monitored_device_count: 4 }), null, { nowMs, monitoringObservedAt: '2026-12-01T10:00:00Z' }).healthStatus).toMatchObject({ value: 'unknown', quality: 'stale' });
    expect(computeRackMetrics(makeRack({ offline_device_count: 1, health_status: 'offline' })).healthStatus.value).toBe('critical');
    expect(computeRackMetrics(makeRack({ status: 'maintenance', health_status: 'unknown', offline_device_count: 0 })).healthStatus.value).toBe('maintenance');
  });
});

describe('ROOM-014: Simulation Isolation & 10/100/300/1000-rack Benchmarks', () => {
  it('isolates simulation racks from production CMDB aggregates and marks simulation mode explicitly', () => {
    const realRacks = [makeRack({ id: 'prod-1', name: 'P-01', power_used_watts: 1500, power_capacity_watts: 6000 }), makeRack({ id: 'prod-2', name: 'P-02', power_used_watts: 2500, power_capacity_watts: 6000 })];
    const simRacks = createSimulationRacks(100, 'bench-100');
    expect(simRacks).toHaveLength(100);
    expect(simRacks.every((r) => isSimulationRack(r) && r.metricSource === 'simulation')).toBe(true);
    expect(filterProductionRacks([...realRacks, ...simRacks])).toHaveLength(2);
    const prodAgg = computeRoomAggregateMetrics([...realRacks, ...simRacks], { mode: 'production' });
    expect(prodAgg).toMatchObject({ rackCount: 2, excludedSimulationCount: 100, simulationIsolated: true });
    expect(prodAgg.ratedPowerW).toMatchObject({ value: 4000, source: 'cmdb_calc' });
    const simAgg = computeRoomAggregateMetrics(simRacks, { mode: 'simulation' });
    expect(simAgg.rackCount).toBe(100);
    expect(simAgg.ratedPowerW.source).toBe('simulation');
    expect(simAgg.hottestExhaustTempC.source).toBe('simulation');
    expect(simAgg.healthStatus.source).toBe('simulation');
  });

  it.each([10, 100, 300, 1000])('benchmarks metrics + reconciliation for %i racks within budget', (count) => {
    const simRacks = createSimulationRacks(count, `bench-${count}`);
    const t0 = performance.now();
    const agg = computeRoomAggregateMetrics(simRacks, { mode: 'simulation' });
    expect(agg.rackCount).toBe(count);
    expect(agg.ratedPowerW.source).toBe('simulation');
    expect(performance.now() - t0).toBeLessThan(250);
  });
});
