import { describe, expect, it } from 'vitest';
import {
  appendAssetVersion,
  PHASE4_FACILITY_VENDORS,
  ROOM_FACILITY_BASE_SIZES,
  ROOM_FACILITY_GLB_SPECS,
  resolveCracSubtype,
  resolvePowerDistSubtype,
  resolveRoomFacilityAssetKey,
  resolveRoomFacilityGlbUrl,
} from './RoomFacilityGlbUnit';
import { resolveOdfAssetKey, resolveOdfGlbUrl } from './OdfCabinetUnit';
import {
  isWallMountedMepProp,
  resolveMepPropVisible,
  WALL_MOUNTED_MEP_PROPS,
} from './DataCenterMepFireLayer';
import type { DataCenterEquipmentPlacement } from './fleetLayout';

function makePlacement(
  overrides: Partial<DataCenterEquipmentPlacement>,
): DataCenterEquipmentPlacement {
  return {
    id: 'unit-1',
    label: 'Unit 1',
    sublabel: '',
    kind: 'ups',
    position: [0, 0.9, 0],
    rotationY: 0,
    width: 0.8,
    height: 1.8,
    depth: 1.0,
    ...overrides,
  };
}

describe('Phase 4 CRAC perimeter vs inrow split', () => {
  it('respects explicit cracRole over dimensions or label heuristics', () => {
    expect(
      resolveCracSubtype(
        makePlacement({ kind: 'crac', cracRole: 'inrow', label: 'CRAC-PEX', width: 1.2, depth: 0.9 }),
      ),
    ).toBe('crac_inrow');
    expect(
      resolveCracSubtype(
        makePlacement({ kind: 'crac', cracRole: 'perimeter', label: 'InRow-1', width: 0.6, depth: 1.0 }),
      ),
    ).toBe('crac_perimeter');
  });

  it('infers crac_inrow vs crac_perimeter from model hints and narrow cabinet geometry', () => {
    expect(
      resolveCracSubtype(makePlacement({ kind: 'crac', label: 'NetCol5000-A 列间空调', width: 1.2, depth: 0.9 })),
    ).toBe('crac_inrow');
    expect(
      resolveCracSubtype(makePlacement({ kind: 'crac', label: 'Liebert CRV', width: 1.2, depth: 0.9 })),
    ).toBe('crac_inrow');
    expect(
      resolveCracSubtype(makePlacement({ kind: 'crac', label: 'AC-01', width: 0.6, depth: 1.0 })),
    ).toBe('crac_inrow');
    expect(
      resolveCracSubtype(makePlacement({ kind: 'crac', label: 'Vertiv PEX', width: 1.2, depth: 0.9 })),
    ).toBe('crac_perimeter');
    expect(ROOM_FACILITY_BASE_SIZES.crac_inrow[0]).toBeLessThan(ROOM_FACILITY_BASE_SIZES.crac_perimeter[0]);
  });

  it('maps perimeter and inrow CRAC vendors to distinct Phase 4 asset keys', () => {
    for (const v of PHASE4_FACILITY_VENDORS.crac_perimeter) {
      const key = resolveRoomFacilityAssetKey(
        makePlacement({ kind: 'crac', cracRole: 'perimeter', label: 'CRAC' }),
        v,
      );
      expect(key).toBe(`room_crac_perimeter_${v}`);
    }
    for (const v of PHASE4_FACILITY_VENDORS.crac_inrow) {
      const key = resolveRoomFacilityAssetKey(
        makePlacement({ kind: 'crac', cracRole: 'inrow', label: 'CRAC' }),
        v,
      );
      expect(key).toBe(`room_crac_inrow_${v}`);
    }
    // Aliases
    expect(
      resolveRoomFacilityAssetKey(makePlacement({ kind: 'crac', cracRole: 'perimeter', label: 'Emerson Liebert PEX' })),
    ).toBe('room_crac_perimeter_vertiv');
    expect(
      resolveRoomFacilityAssetKey(makePlacement({ kind: 'crac', cracRole: 'inrow', label: '依米康 列间' })),
    ).toBe('room_crac_inrow_envicool');
    expect(
      resolveRoomFacilityAssetKey(makePlacement({ kind: 'crac', cracRole: 'inrow', label: 'UnknownBrand' })),
    ).toBe('room_crac_inrow_generic');
  });
});

describe('Phase 4 PDF vs PDU split and vendor mapping', () => {
  it('separates pdf (列头柜) and pdu (配电柜) default GLB specs', () => {
    expect(ROOM_FACILITY_GLB_SPECS.pdf.url).toBe('/assets/3d/room_pdf_generic.glb');
    expect(ROOM_FACILITY_GLB_SPECS.pdu.url).toBe('/assets/3d/room_pdu_generic.glb');
    expect(ROOM_FACILITY_GLB_SPECS.pdf.url).not.toBe(ROOM_FACILITY_GLB_SPECS.pdu.url);
    expect(resolvePowerDistSubtype(makePlacement({ kind: 'pdf' }))).toBe('pdf');
    expect(resolvePowerDistSubtype(makePlacement({ kind: 'pdu' }))).toBe('pdu');
  });

  it('resolves all Phase 4 PDF and PDU vendors with generic fallback', () => {
    for (const v of PHASE4_FACILITY_VENDORS.pdf) {
      expect(resolveRoomFacilityAssetKey(makePlacement({ kind: 'pdf' }), v)).toBe(`room_pdf_${v}`);
    }
    for (const v of PHASE4_FACILITY_VENDORS.pdu) {
      expect(resolveRoomFacilityAssetKey(makePlacement({ kind: 'pdu' }), v)).toBe(`room_pdu_${v}`);
    }
    // KEBOS is valid for PDF but not in the PDU vendor matrix -> falls back to generic
    expect(resolveRoomFacilityAssetKey(makePlacement({ kind: 'pdf', label: 'KEBOS 列头柜' }))).toBe('room_pdf_kebos');
    expect(resolveRoomFacilityAssetKey(makePlacement({ kind: 'pdu', label: 'KEBOS 配电柜' }))).toBe('room_pdu_generic');
    expect(resolveRoomFacilityAssetKey(makePlacement({ kind: 'pdu', label: 'APC Galaxy' }))).toBe('room_pdu_schneider');
  });
});

describe('Phase 4 UPS, battery, and ODF vendor mapping + cache busting', () => {
  it('maps UPS and battery vendors and aliases cleanly', () => {
    for (const v of PHASE4_FACILITY_VENDORS.ups) {
      expect(resolveRoomFacilityAssetKey(makePlacement({ kind: 'ups' }), v)).toBe(`room_ups_${v}`);
    }
    for (const v of PHASE4_FACILITY_VENDORS.battery) {
      expect(resolveRoomFacilityAssetKey(makePlacement({ kind: 'battery' }), v)).toBe(`room_battery_${v}`);
    }
    expect(resolveRoomFacilityAssetKey(makePlacement({ kind: 'ups', label: '科博思 UPS 120kVA' }))).toBe('room_ups_kebos');
    expect(resolveRoomFacilityAssetKey(makePlacement({ kind: 'ups', label: 'Eaton 93PM' }))).toBe('room_ups_eaton');
    expect(resolveRoomFacilityAssetKey(makePlacement({ kind: 'battery', label: '华为 锂电柜' }))).toBe('room_battery_huawei');
    expect(resolveRoomFacilityAssetKey(makePlacement({ kind: 'ups', label: 'NoMatch' }))).toBe('room_ups_generic');
  });

  it('resolves ODF vendor keys and URLs with cache-busting ?v=<hash>', () => {
    expect(resolveOdfAssetKey('Huawei')).toBe('room_odf_huawei');
    expect(resolveOdfAssetKey('烽火通信')).toBe('room_odf_fiberhome');
    expect(resolveOdfAssetKey('CommScope')).toBe('room_odf_commscope');
    expect(resolveOdfAssetKey('OtherVendor')).toBe('room_odf_generic');
    expect(resolveOdfAssetKey(null)).toBe('room_odf_generic');
    expect(resolveOdfGlbUrl('Huawei', 'a1b2c3d4')).toBe('/assets/3d/room_odf_huawei.glb?v=a1b2c3d4');
    expect(resolveOdfGlbUrl('Generic')).toBe('/assets/3d/room_odf_generic.glb');
  });

  it('appends ?v=<hash> idempotently and handles empty URLs', () => {
    expect(appendAssetVersion('', 'abc123')).toBe('');
    expect(appendAssetVersion('/assets/3d/room_ups_kebos.glb', '')).toBe('/assets/3d/room_ups_kebos.glb');
    expect(appendAssetVersion('/assets/3d/room_ups_kebos.glb', 'v4.0-deadbeef')).toBe(
      '/assets/3d/room_ups_kebos.glb?v=v4.0-deadbeef',
    );
    expect(appendAssetVersion('/assets/3d/room_ups_kebos.glb?v=existing', 'new')).toBe(
      '/assets/3d/room_ups_kebos.glb?v=existing',
    );
    expect(resolveRoomFacilityGlbUrl('room_pdf_schneider', '1234abcd')).toBe(
      '/assets/3d/room_pdf_schneider.glb?v=1234abcd',
    );
    expect(resolveRoomFacilityGlbUrl('')).toBe('');
  });

  it('keeps static room facility keys and fiber_tray fallback intact', () => {
    expect(resolveRoomFacilityAssetKey(makePlacement({ kind: 'column' }))).toBe('room_column');
    expect(resolveRoomFacilityAssetKey(makePlacement({ kind: 'door' }))).toBe('room_door');
    expect(resolveRoomFacilityAssetKey(makePlacement({ kind: 'fire' }))).toBe('room_fire');
    expect(resolveRoomFacilityAssetKey(makePlacement({ kind: 'console' }))).toBe('room_console');
    expect(resolveRoomFacilityAssetKey(makePlacement({ kind: 'fiber_tray' }))).toBe('');
  });
});

describe('Phase 4 wall-mounted MEP prop visibility binding', () => {
  it('classifies all 5 wall-mounted MEP props accurately', () => {
    expect([...WALL_MOUNTED_MEP_PROPS].sort()).toEqual([
      'exit_sign',
      'gas_warning_sign',
      'leak_panel',
      'meb_panel',
      'relief_damper',
    ]);
    for (const prop of WALL_MOUNTED_MEP_PROPS) {
      expect(isWallMountedMepProp(prop)).toBe(true);
    }
    expect(isWallMountedMepProp('fm200_bank')).toBe(false);
    expect(isWallMountedMepProp('co2_extinguisher')).toBe(false);
  });

  it('hides wall-mounted MEP props whenever walls are hidden, top-down cutaway is active, or host wall is culled', () => {
    for (const prop of WALL_MOUNTED_MEP_PROPS) {
      expect(resolveMepPropVisible(prop, { showWalls: true, hideOverhead: false, wallVisible: true })).toBe(true);
      expect(resolveMepPropVisible(prop, { showWalls: false, hideOverhead: false, wallVisible: true })).toBe(false);
      expect(resolveMepPropVisible(prop, { showWalls: true, hideOverhead: true, wallVisible: true })).toBe(false);
      expect(resolveMepPropVisible(prop, { showWalls: true, hideOverhead: false, wallVisible: false })).toBe(false);
    }
    // Floor-standing props stay visible even when walls or overhead are hidden
    expect(resolveMepPropVisible('co2_extinguisher', { showWalls: false, hideOverhead: true, wallVisible: false })).toBe(true);
    expect(resolveMepPropVisible('fm200_bank', { showWalls: false, hideOverhead: true, wallVisible: false })).toBe(true);
  });
});
