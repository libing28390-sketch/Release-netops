import { describe, expect, it } from 'vitest';
import {
  ceilToStandardFiberLength,
  computeFiberRoute,
  uPositionToHeightM,
} from './fiberRouting';
import type { SpatialLayoutItem } from './spatialCoordinates';

const BASE_PLAN = {
  width_m: 12,
  depth_m: 8,
  origin_x_m: 0,
  origin_y_m: 0,
};

function makeItem(partial: Partial<SpatialLayoutItem> & Pick<SpatialLayoutItem, 'id' | 'item_type' | 'x_m' | 'y_m'>): SpatialLayoutItem {
  return {
    label: partial.id,
    z_m: 0,
    width_m: 0.6,
    depth_m: 1.0,
    height_m: 2.0,
    rotation_deg: 0,
    mount_surface: 'floor',
    ...partial,
  };
}

describe('fiberRouting L2 engine', () => {
  it('maps U positions and rounds up to standard cable SKUs', () => {
    expect(uPositionToHeightM(1)).toBeCloseTo(0.172, 2);
    expect(uPositionToHeightM(42)).toBeCloseTo(1.995, 2);
    expect(ceilToStandardFiberLength(0.8)).toBe(1);
    expect(ceilToStandardFiberLength(7.01)).toBe(10);
    expect(ceilToStandardFiberLength(14.9)).toBe(15);
    expect(ceilToStandardFiberLength(52.1)).toBe(55);
  });

  it('routes along connected L-shaped fiber_tray segments via Dijkstra', () => {
    const items: SpatialLayoutItem[] = [
      makeItem({ id: 'rack-a', item_type: 'rack', label: 'JG-01', x_m: 2, y_m: 2 }),
      makeItem({ id: 'rack-b', item_type: 'rack', label: 'JG-02', x_m: 8, y_m: 6 }),
      // Horizontal overhead tray at y=2 from x=2..8 (width=6m, center x=5)
      makeItem({
        id: 'tray-1',
        item_type: 'fiber_tray',
        label: '主干槽道1',
        x_m: 5,
        y_m: 2,
        z_m: 2.4,
        width_m: 6,
        depth_m: 0.3,
        height_m: 0.12,
        mount_surface: 'ceiling',
      }),
      // Vertical overhead tray at x=8 from y=2..6 (depth=4m, center y=4)
      makeItem({
        id: 'tray-2',
        item_type: 'fiber_tray',
        label: '支路槽道2',
        x_m: 8,
        y_m: 4,
        z_m: 2.4,
        width_m: 0.3,
        depth_m: 4,
        height_m: 0.12,
        mount_surface: 'ceiling',
      }),
    ];

    const res = computeFiberRoute(BASE_PLAN, items, {
      sourceItemId: 'rack-a',
      targetItemId: 'rack-b',
      sourceU: 10,
      targetU: 30,
      routingMode: 'overhead',
    });

    expect(res).not.toBeNull();
    expect(res!.resolution).toBe('tray_graph');
    expect(res!.hops).toHaveLength(1);
    const hop = res!.hops[0];
    // Horizontal path along tray-1 (6m) + tray-2 (4m) = 10m
    expect(hop.horizontalRawM).toBeCloseTo(10.0, 1);
    expect(hop.trayElevationM).toBeCloseTo(2.4, 2);
    expect(hop.verticalSourceM).toBeGreaterThan(1.5);
    expect(hop.verticalTargetM).toBeGreaterThan(0.8);
    expect(hop.exactLengthM).toBeGreaterThan(14);
    expect(hop.recommendedSkuM).toBeGreaterThanOrEqual(15);
    expect(hop.path3D.length).toBeGreaterThanOrEqual(4);
  });

  it('falls back to orthogonal Manhattan routing when no fiber trays exist', () => {
    const items: SpatialLayoutItem[] = [
      makeItem({ id: 'rack-a', item_type: 'rack', label: 'JG-01', x_m: 1, y_m: 1 }),
      makeItem({ id: 'rack-b', item_type: 'rack', label: 'JG-02', x_m: 4, y_m: 5 }),
    ];

    const res = computeFiberRoute(BASE_PLAN, items, {
      sourceItemId: 'rack-a',
      targetItemId: 'rack-b',
      routingMode: 'overhead',
    });

    expect(res).not.toBeNull();
    expect(res!.resolution).toBe('orthogonal_fallback');
    // |4-1| + |5-1| = 7.0m orthogonal distance
    expect(res!.hops[0].horizontalRawM).toBeCloseTo(7.0, 2);
  });

  it('splits into 2 independent patch cords when routed via an ODF intermediate hop', () => {
    const items: SpatialLayoutItem[] = [
      makeItem({ id: 'rack-a', item_type: 'rack', label: 'JG-01', x_m: 1, y_m: 2 }),
      makeItem({ id: 'odf-1', item_type: 'odf', label: 'ODF-01', x_m: 5, y_m: 2 }),
      makeItem({ id: 'rack-b', item_type: 'rack', label: 'JG-02', x_m: 9, y_m: 2 }),
      makeItem({
        id: 'tray-main',
        item_type: 'fiber_tray',
        label: '主干光纤槽道',
        x_m: 5,
        y_m: 2,
        z_m: 2.5,
        width_m: 10,
        depth_m: 0.3,
        height_m: 0.12,
        mount_surface: 'ceiling',
      }),
    ];

    const res = computeFiberRoute(BASE_PLAN, items, {
      sourceItemId: 'rack-a',
      targetItemId: 'rack-b',
      odfItemId: 'odf-1',
    });

    expect(res).not.toBeNull();
    expect(res!.resolution).toBe('tray_graph');
    expect(res!.hops).toHaveLength(2);
    expect(res!.hops[0].fromLabel).toBe('JG-01');
    expect(res!.hops[0].toLabel).toBe('ODF-01');
    expect(res!.hops[1].fromLabel).toBe('ODF-01');
    expect(res!.hops[1].toLabel).toBe('JG-02');
    expect(res!.totalRecommendedSkuM).toBe(
      res!.hops[0].recommendedSkuM + res!.hops[1].recommendedSkuM,
    );
  });
});
