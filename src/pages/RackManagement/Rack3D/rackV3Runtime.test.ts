import * as THREE from 'three';
import { afterEach, describe, expect, it } from 'vitest';
import {
  checkGlbHeightMismatch,
  clearDeviceFocusZonesRegistry,
  computeGlbPlacementTransform,
  detectAssetSpecVersion,
  extractFocusZonesFromScene,
  extractSlotAnchorsFromScene,
  getDeviceFocusZones,
  isNexoraV3Asset,
  registerDeviceFocusZones,
  resolveFruUrlForAnchor,
  transformGlbLocalToRackSpace,
} from './RackDeviceItem';
import {
  clearPortAnchorRegistry,
  extractPortAnchorsFromScene,
  getDevicePortAnchors,
  lookupPortAnchorForInterface,
  registerDevicePortAnchors,
  unregisterDevicePortAnchors,
} from './RackCableLayer';
import {
  clearInfraAnchorRegistry,
  extractPowerInletAnchorsFromScene,
  getDevicePowerInlets,
  hasDeviceV3EarBolts,
  registerDevicePowerInlets,
  registerDeviceV3Status,
  resolveDevicePowerEndpoints,
} from './RackInfrastructureLayer';
import { extractRackGlbMetadata } from './RackAssetFrame';
import { applyCanvasSizeSync } from './RackScene';

afterEach(() => {
  clearPortAnchorRegistry();
  clearInfraAnchorRegistry();
  clearDeviceFocusZonesRegistry();
});

describe('v3.1 asset detection and height-mismatch guard', () => {
  it('detects v3.1 nexoraAssetSpec on root scene or NEXORA_ASSET_ROOT child', () => {
    const rootScene = new THREE.Scene();
    expect(isNexoraV3Asset(rootScene)).toBe(false);
    expect(detectAssetSpecVersion(rootScene)).toBeNull();

    rootScene.userData = { nexoraAssetSpec: '3.1' };
    expect(isNexoraV3Asset(rootScene)).toBe(true);
    expect(detectAssetSpecVersion(rootScene)).toBe('3.1');

    const nestedScene = new THREE.Scene();
    const assetRoot = new THREE.Group();
    assetRoot.name = 'NEXORA_ASSET_ROOT';
    assetRoot.userData = { extras: { nexoraAssetSpec: '3.1' } };
    nestedScene.add(assetRoot);
    expect(isNexoraV3Asset(nestedScene)).toBe(true);
  });

  it('rejects a 1U GLB mapped onto a 3U device (>0.5U tolerance)', () => {
    const check = checkGlbHeightMismatch({
      nativeHeightM: 0.04355,
      declaredHeightU: 1,
      deviceHeightU: 3,
    });
    expect(check.mismatched).toBe(true);
    expect(check.deltaU).toBeGreaterThan(0.5);
  });

  it('accepts a 1U GLB with small bezel/ear tolerance (<=0.5U)', () => {
    const check = checkGlbHeightMismatch({
      nativeHeightM: 0.0448,
      declaredHeightU: 1,
      deviceHeightU: 1,
    });
    expect(check.mismatched).toBe(false);
    expect(check.deltaU).toBeLessThanOrEqual(0.5);
  });

  it('detects mismatch on legacy GLB without declaredHeightU using measured bbox height', () => {
    const check = checkGlbHeightMismatch({
      nativeHeightM: 0.04355,
      declaredHeightU: null,
      deviceHeightU: 2,
    });
    expect(check.mismatched).toBe(true);
  });
});

describe('mountReference scale and rail-face placement math', () => {
  it('uses uniform 10x metric scale and anchors front_rail ear face at +4.2dm for half-depth front mount', () => {
    const t = computeGlbPlacementTransform({
      isV3: true,
      mountReference: 'front_rail',
      railFaceZ: 0.42,
      nativeHeightM: 0.04355,
      width: 4.786,
      height: 0.4245,
      depth: 4.2,
      centerY: 10,
      centerZ: 2.1,
      face: 'front',
    });
    expect(t.scale).toEqual([10, 10, 10]);
    expect(t.localOffsetZ).toBeCloseTo(-2.1, 4);
    const earWorld = transformGlbLocalToRackSpace([0, 0, 0.42], t);
    expect(earWorld[2]).toBeCloseTo(4.2, 4);
  });

  it('rotates rear_rail devices 180deg and anchors ear face at -4.2dm', () => {
    const t = computeGlbPlacementTransform({
      isV3: true,
      mountReference: 'rear_rail',
      railFaceZ: 0.42,
      nativeHeightM: 0.04355,
      width: 4.786,
      height: 0.4245,
      depth: 4.2,
      centerY: 5,
      centerZ: -2.1,
      face: 'rear',
    });
    expect(t.scale).toEqual([10, 10, 10]);
    expect(t.rotationY).toBeCloseTo(Math.PI, 6);
    const earWorld = transformGlbLocalToRackSpace([0, 0, 0.42], t);
    expect(earWorld[2]).toBeCloseTo(-4.2, 4);
  });

  it('anchors front_rail devices flush to 1200mm rack front rails without stretching depth', () => {
    const t = computeGlbPlacementTransform({
      isV3: true,
      mountReference: 'front_rail',
      railFaceZ: 0.42,
      nativeHeightM: 0.4436,
      width: 4.786,
      height: 4.425,
      depth: 10.08,
      centerY: 4,
      centerZ: 0,
      face: 'front',
    });
    expect(t.scale).toEqual([10, 10, 10]);
    expect(t.localOffsetZ).toBeCloseTo(0.84, 4);
    expect(transformGlbLocalToRackSpace([0, 0, 0.42], t)[2]).toBeCloseTo(5.04, 4);
  });

  it('keeps legacy v2 scaling for non-v3 full-depth assets', () => {
    const t = computeGlbPlacementTransform({
      isV3: false,
      mountReference: null,
      railFaceZ: 0.42,
      nativeHeightM: 0.04355,
      width: 4.786,
      height: 0.4355,
      depth: 8.4,
      centerY: 2,
      centerZ: 0,
      face: 'front',
    });
    expect(t.scale[0]).toBeCloseTo(10, 4);
    expect(t.scale[1]).toBeCloseTo(10, 4);
    expect(t.scale[2]).toBeCloseTo(10, 4);
    expect(t.localOffsetZ).toBe(0);
  });
});

describe('SLOT_*_ANCHOR extraction and FRU resolution fallback', () => {
  it('extracts slot anchors and resolves backend assignments before default_fru_key', () => {
    const root = new THREE.Group();
    const slot3 = new THREE.Object3D();
    slot3.name = 'SLOT_03_ANCHOR';
    slot3.position.set(0, 0.05, 0.42);
    slot3.userData = {
      component_type: 'slot_anchor',
      slot_id: 'SLOT_03',
      slot_number: 3,
      slot_kind: 'mpu',
      default_fru_key: 'fru_cisco_c9400_sup',
    };
    const subslot = new THREE.Object3D();
    subslot.name = 'SUBSLOT_1_ANCHOR';
    subslot.position.set(0.14, 0, 0.42);
    subslot.userData = {
      component_type: 'slot_anchor',
      slot_id: 'SUBSLOT_1',
      default_fru_key: 'fru_cisco_nm_blank',
    };
    const portAnchor = new THREE.Object3D();
    portAnchor.name = 'PORT_ANCHOR_FRONT_1_1';
    portAnchor.userData = { component_type: 'port_anchor' };
    root.add(slot3, subslot, portAnchor);

    const anchors = extractSlotAnchorsFromScene(root);
    expect(anchors.map(a => a.slotId)).toEqual(['SLOT_03', 'SUBSLOT_1']);

    // Falls back to default_fru_key when backend supplies no slot_assignments
    expect(resolveFruUrlForAnchor(anchors[0], null)).toBe('/assets/3d/fru_cisco_c9400_sup.glb');
    expect(resolveFruUrlForAnchor(anchors[1], null)).toBe('/assets/3d/fru_cisco_nm_blank.glb');

    // Explicit backend object assignment with version overrides default_fru_key
    expect(
      resolveFruUrlForAnchor(anchors[1], {
        SUBSLOT_1: { fru_key: 'fru_cisco_nm8x', asset_version: '3.1.0-abc12345' },
      }),
    ).toBe('/assets/3d/fru_cisco_nm8x.glb?v=3.1.0-abc12345');

    // Explicit empty assignment suppresses mounting
    expect(resolveFruUrlForAnchor(anchors[1], { SUBSLOT_1: 'empty' })).toBeNull();

    // Backend-resolver array shape: available=false suppresses, default_or_unknown falls back to default_fru_key
    expect(
      resolveFruUrlForAnchor(anchors[0], [
        { slot_id: 'SLOT_03', status: 'default_or_unknown', fru_key: null, asset_url: null, available: false },
      ]),
    ).toBe('/assets/3d/fru_cisco_c9400_sup.glb');
    expect(
      resolveFruUrlForAnchor(anchors[0], [
        { slot_id: 'SLOT_03', status: 'populated', fru_key: 'fru_cisco_c9400_sup', asset_url: '/assets/3d/fru_cisco_c9400_sup.glb?v=3.1.0', available: true },
      ]),
    ).toBe('/assets/3d/fru_cisco_c9400_sup.glb?v=3.1.0');
    expect(
      resolveFruUrlForAnchor(anchors[0], [
        { slot_id: 'SLOT_03', status: 'populated', fru_key: 'fru_cisco_c9400_sup', available: false },
      ]),
    ).toBeNull();
  });
});

describe('PORT_ANCHOR / STACK_PORT / POWER_INLET extraction and registries', () => {
  it('extracts PORT_ANCHOR_* and STACK_PORT_*_ANCHOR and matches interfaces cleanly', () => {
    const root = new THREE.Group();
    const p24 = new THREE.Object3D();
    p24.name = 'PORT_ANCHOR_FRONT_1_24';
    p24.position.set(0.11, -0.01, 0.435);
    p24.userData = {
      component_type: 'port_anchor',
      slot: 1,
      port_index: 24,
      media: 'sfp28',
      connection_face: 'front',
    };
    const p49 = new THREE.Object3D();
    p49.name = 'PORT_ANCHOR_FRONT_1_49';
    p49.position.set(0.15, 0.01, 0.436);
    p49.userData = {
      component_type: 'port_anchor',
      slot: 1,
      port_index: 49,
      media: 'qsfp28',
      connection_face: 'front',
    };
    const stack1 = new THREE.Object3D();
    stack1.name = 'STACK_PORT_1_ANCHOR';
    stack1.position.set(-0.12, 0.0, -0.435);
    stack1.userData = {
      component_type: 'stack_port_anchor',
      stack_port_id: '1',
      media: 'stack_dedicated',
      connection_face: 'rear',
    };
    root.add(p24, p49, stack1);

    const extracted = extractPortAnchorsFromScene(root);
    expect(extracted).toHaveLength(3);

    const transform = computeGlbPlacementTransform({
      isV3: true,
      mountReference: 'center_full_depth',
      railFaceZ: 0.42,
      nativeHeightM: 0.04355,
      width: 4.786,
      height: 0.4355,
      depth: 8.4,
      centerY: 10,
      centerZ: 0,
      face: 'front',
    });

    registerDevicePortAnchors(
      'dev-1',
      extracted.map(a => ({ ...a, position: transformGlbLocalToRackSpace(a.localPosition, transform) })),
      'base',
    );
    const registered = getDevicePortAnchors('dev-1');
    const match24 = lookupPortAnchorForInterface(registered, 'Ten-GigabitEthernet1/0/24', 'front');
    expect(match24?.portIndex).toBe(24);
    expect(match24?.position[0]).toBeCloseTo(1.1, 4);
    expect(match24?.position[1]).toBeCloseTo(9.9, 4);
    expect(match24?.position[2]).toBeCloseTo(4.35, 4);

    const matchQsfpCompact = lookupPortAnchorForInterface(registered, 'QSFP+1', 'front');
    expect(matchQsfpCompact?.portIndex).toBe(49);
    expect(matchQsfpCompact?.isQsfp).toBe(true);

    const matchStack = lookupPortAnchorForInterface(registered, 'StackWise-1', 'rear');
    expect(matchStack?.isStack).toBe(true);
    expect(matchStack?.position[2]).toBeCloseTo(-4.35, 4);

    unregisterDevicePortAnchors('dev-1', 'base');
    expect(getDevicePortAnchors('dev-1')).toHaveLength(0);
  });

  it('extracts POWER_INLET_*_ANCHOR coordinates and falls back to legacy offsets when absent', () => {
    const root = new THREE.Group();
    const inlet1 = new THREE.Object3D();
    inlet1.name = 'POWER_INLET_PSU1_ANCHOR';
    inlet1.position.set(-0.18, 0.0, -0.43);
    inlet1.userData = { component_type: 'power_inlet_anchor', psu_id: 'PSU_1', feed_preference: 'A' };
    const inlet2 = new THREE.Object3D();
    inlet2.name = 'POWER_INLET_PSU2_ANCHOR';
    inlet2.position.set(0.16, 0.0, -0.43);
    inlet2.userData = { component_type: 'power_inlet_anchor', psu_id: 'PSU_2', feed_preference: 'B' };
    root.add(inlet1, inlet2);

    const inlets = extractPowerInletAnchorsFromScene(root);
    expect(inlets).toHaveLength(2);
    expect(inlets[0].feedPreference).toBe('A');
    expect(inlets[1].feedPreference).toBe('B');

    const dev = {
      id: 'sw-1',
      coordinates: { centerY: 12, centerZ: 0, width: 4.786, height: 0.4355, depth: 8.4 },
    };
    // Legacy fallback when no inlets are registered
    const legacy = resolveDevicePowerEndpoints(dev, [], 2.54, -3.3);
    expect(legacy[0].start[0]).toBeCloseTo(-1.77, 3);
    expect(legacy[1].start[0]).toBeCloseTo(1.33, 3);

    registerDevicePowerInlets('sw-1', inlets.map(a => ({
      psuId: a.psuId,
      feedPreference: a.feedPreference,
      position: [a.localPosition[0] * 10, 12 + a.localPosition[1] * 10, a.localPosition[2] * 10],
    })));
    const exact = resolveDevicePowerEndpoints(dev, getDevicePowerInlets('sw-1'), 2.54, -3.3);
    expect(exact[0].start[0]).toBeCloseTo(-1.8, 6);
    expect(exact[0].start[1]).toBeCloseTo(12, 6);
    expect(exact[0].start[2]).toBeCloseTo(-4.3, 6);
    expect(exact[1].start[0]).toBeCloseTo(1.6, 6);
    expect(exact[1].start[1]).toBeCloseTo(12, 6);
    expect(exact[1].start[2]).toBeCloseTo(-4.3, 6);

    registerDeviceV3Status('sw-1', true);
    expect(hasDeviceV3EarBolts('sw-1')).toBe(true);
    registerDeviceV3Status('sw-1', false);
    expect(hasDeviceV3EarBolts('sw-1')).toBe(false);
  });
});

describe('cabinet v3.1 metadata and focusZones extraction', () => {
  it('detects native HINGE_DOOR_* nodes and floorOffsetY on rack_42u_600x1000', () => {
    const rack = new THREE.Scene();
    rack.userData = { nexoraAssetSpec: '3.1', floorOffsetY: -0.108, railFaceZ: 0.42 };
    const door = new THREE.Object3D();
    door.name = 'HINGE_DOOR_FRONT';
    rack.add(door);

    const meta = extractRackGlbMetadata(rack);
    expect(meta.isV3).toBe(true);
    expect(meta.hasBuiltInDoors).toBe(true);
    expect(meta.floorOffsetY).toBeCloseTo(-0.108, 4);
  });

  it('transforms GLB focusZones into rack space and respects front PSU face', () => {
    const deviceScene = new THREE.Scene();
    deviceScene.userData = {
      nexoraAssetSpec: '3.1',
      focusZones: {
        psu: { center: [0, -0.17, 0.435], face: 'front', distanceM: 0.24 },
      },
    };
    const t = computeGlbPlacementTransform({
      isV3: true,
      mountReference: 'front_rail',
      railFaceZ: 0.42,
      nativeHeightM: 0.4436,
      width: 4.786,
      height: 4.425,
      depth: 4.2,
      centerY: 10,
      centerZ: 2.1,
      face: 'front',
    });
    const zones = extractFocusZonesFromScene(deviceScene, t, 'front');
    registerDeviceFocusZones('c9407r', zones);
    expect(getDeviceFocusZones('c9407r')?.psu).toEqual({
      center: [0, 8.3, 4.35],
      face: 'front',
      distanceM: 0.24,
    });
  });

  it('syncs expanded container size and restores fluid 100% canvas CSS style', () => {
    const calls: string[] = [];
    const style = { width: '1138.4px', height: '720px', display: 'block' };
    const camera = new THREE.PerspectiveCamera(42, 1138.4 / 720, 0.03, 1000);
    const updated = applyCanvasSizeSync(
      { width: 1406, height: 720 },
      {
        storeSize: { width: 1138.4, height: 720 },
        gl: {
          setSize: (w, h, updateStyle) => {
            calls.push(`gl:${w}x${h}:${String(updateStyle)}`);
            if (updateStyle) {
              style.width = `${w}px`;
              style.height = `${h}px`;
            }
          },
          domElement: { style },
        },
        camera,
        setSize: (w, h) => {
          calls.push(`store:${w}x${h}`);
          // Simulate R3F rootStore subscriber temporarily setting inline px width
          style.width = `${w}px`;
          style.height = `${h}px`;
        },
        invalidate: () => calls.push('invalidate'),
      },
    );
    expect(updated).toBe(true);
    expect(camera.aspect).toBeCloseTo(1406 / 720, 4);
    expect(calls).toEqual(['store:1406x720', 'gl:1406x720:false', 'invalidate']);
    expect(style).toEqual({ width: '100%', height: '100%', display: 'block' });

    // No-op when size already matches and CSS style is fluid
    const noop = applyCanvasSizeSync(
      { width: 1406, height: 720 },
      {
        storeSize: { width: 1406, height: 720 },
        gl: { setSize: () => { throw new Error('should not resize'); }, domElement: { style } },
        camera,
        setSize: () => { throw new Error('should not update store'); },
        invalidate: () => { throw new Error('should not invalidate'); },
      },
    );
    expect(noop).toBe(false);
  });
});
