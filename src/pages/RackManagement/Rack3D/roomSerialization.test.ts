import * as THREE from 'three';
import { describe, expect, it } from 'vitest';
import { buildDataCenterRoomModel, buildRackFleetLayout } from './fleetLayout';
import { createSimulationRacks } from './roomMetrics';
import {
  buildExportableSceneGroup, buildRoomBlueprintJson, GLB_CHUNK_JSON_UINT32, GLB_MAGIC_UINT32,
  ImportedGlbAsset, parseAndValidateRoomBlueprintJson, stripProtectedCmdbMetadata, validateGlbBuffer,
} from './roomSerialization';
import { makeRackSummary } from '../../../test/rackFixtures';

const makeRack = (index: number) => makeRackSummary({
  id: `rack-${index}`, name: `R-${String(index).padStart(3, '0')}`, floor: '1F', room: 'Room-1',
  row: String.fromCharCode(65 + (Math.floor(index / 20) % 20)), created_at: '2026-08-28T00:00:00Z',
  updated_at: '2026-08-28T00:00:00Z', device_count: 8, front_used: 8, used_u: 8, available_u: 34,
  u_utilization_pct: 19, power_used_watts: 1200, power_utilization_pct: 24,
  monitored_device_count: 8, healthy_device_count: 8, health_status: 'healthy', data_quality_status: 'complete',
});

describe('roomSerialization', () => {
  it('builds a clean JSON-serializable Data Center Hall blueprint payload', () => {
    const placements = buildRackFleetLayout([0, 1, 20, 21].map(makeRack));
    const room = buildDataCenterRoomModel(placements);
    const customModel: ImportedGlbAsset = { id: 'glb-test-1', name: 'vendor-ups.glb', object: new THREE.Group(), position: [1.2, 0, -2.4], rotationY: Math.PI / 2, scale: 1, sizeMeters: [0.8, 2.0, 0.9], attachedRackId: 'rack-0' };
    const roundTrip = JSON.parse(JSON.stringify(buildRoomBlueprintJson({
      room, placements, analysisMode: 'physical',
      layers: { trays: true, cooling: true, odf: true, containment: true, airflow: true, architecture: true, fireMep: true },
      interRackLinks: [{ id: 'l1', sourceRackId: 'rack-0', targetRackId: 'rack-1', linkCount: 4, label: '4 LLDP' }],
      customModels: [customModel],
    })));
    expect(roundTrip.schema).toBe('nexora.datacenter3d.blueprint/v1');
    expect(roundTrip.standards).toContain('GB 50174-2017');
    expect(roundTrip.racks).toHaveLength(4);
    expect(roundTrip.infrastructure.upsUnits).toHaveLength(2);
    expect(roundTrip.infrastructure.batteryUnits).toHaveLength(2);
    expect(roundTrip.infrastructure.cracUnits.length).toBeGreaterThanOrEqual(4);
    expect(roundTrip.coldAisles).toHaveLength(1);
    expect(roundTrip.customModels).toEqual([{ id: 'glb-test-1', name: 'vendor-ups.glb', position: [1.2, 0, -2.4], rotationY: Math.PI / 2, scale: 1, sizeMeters: [0.8, 2.0, 0.9], attachedRackId: 'rack-0' }]);
  });

  it('flattens InstancedMesh instances with colors and skips excluded subtrees for GLB/Scene JSON export', () => {
    const root = new THREE.Group();
    root.name = 'DataCenterHall3D';
    const geo = new THREE.BoxGeometry(1, 1, 1);
    const mat = new THREE.MeshStandardMaterial({ color: '#ffffff' });
    const regularMesh = new THREE.Mesh(geo, mat);
    regularMesh.name = 'floor_slab';
    regularMesh.position.set(2, 0, -1);
    root.add(regularMesh);
    const inst = new THREE.InstancedMesh(geo, mat, 3);
    inst.name = 'rack_hull';
    const dummy = new THREE.Object3D();
    [[0, 1, 0, 0.8, 2, 0.96, '#22d3ee'], [0, 0, 0, 0, 0, 0, '#000000'], [0.84, 1, 0, 0.8, 2, 0.96, '#f59e0b']].forEach(([x, y, z, sx, sy, sz, color], i) => {
      dummy.position.set(x as number, y as number, z as number);
      dummy.scale.set(sx as number, sy as number, sz as number);
      dummy.updateMatrix();
      inst.setMatrixAt(i, dummy.matrix);
      inst.setColorAt(i, new THREE.Color(color as string));
    });
    root.add(inst);
    const excludedGroup = new THREE.Group();
    excludedGroup.userData = { excludeFromExport: true };
    excludedGroup.add(new THREE.Mesh(geo, mat));
    root.add(excludedGroup);
    const { group, dispose } = buildExportableSceneGroup(root);
    try {
      expect(group.children).toHaveLength(3);
      expect(group.children.map(c => c.name)).toEqual(['floor_slab', 'rack_hull_0', 'rack_hull_2']);
      const [rack0Mat, rack2Mat] = [1, 2].map(i => (group.children[i] as THREE.Mesh).material as THREE.MeshStandardMaterial);
      expect(rack0Mat.color.getHexString()).not.toBe(rack2Mat.color.getHexString());
      const jsonObj = group.toJSON() as { object?: unknown; geometries?: unknown[] };
      expect(jsonObj.object).toBeDefined();
      expect(jsonObj.geometries.length).toBeGreaterThanOrEqual(1);
    } finally { dispose(); geo.dispose(); mat.dispose(); }
  });

  it('ROOM-016: validates GLB binary header, magic, version, chunk type, and size limits', () => {
    const jsonBytes = new TextEncoder().encode('{"asset":{"version":"2.0"}}');
    const paddedLen = Math.ceil(jsonBytes.byteLength / 4) * 4;
    const totalLen = 20 + paddedLen;
    const validBuf = new ArrayBuffer(totalLen);
    const view = new DataView(validBuf);
    [[0, GLB_MAGIC_UINT32], [4, 2], [8, totalLen], [12, paddedLen], [16, GLB_CHUNK_JSON_UINT32]].forEach(([off, val]) => view.setUint32(off, val, true));
    new Uint8Array(validBuf, 20).set(jsonBytes);
    expect(validateGlbBuffer(validBuf).valid).toBe(true);
    expect(validateGlbBuffer(validBuf, { maxBytes: 16 }).valid).toBe(false);
    expect(validateGlbBuffer(new ArrayBuffer(0)).valid).toBe(false);
    expect(validateGlbBuffer(new ArrayBuffer(12)).valid).toBe(false);
    for (const [offset, bad] of [[0, 0xdeadbeef], [4, 1], [8, totalLen + 128]] as const) {
      const copy = validBuf.slice(0);
      new DataView(copy).setUint32(offset, bad, true);
      expect(validateGlbBuffer(copy).valid).toBe(false);
    }
  });

  it('ROOM-016: rejects malformed JSON, invalid dimensions/units, and prevents CMDB ownership hijacking', () => {
    expect(parseAndValidateRoomBlueprintJson('{corrupt json').valid).toBe(false);
    expect(parseAndValidateRoomBlueprintJson('').valid).toBe(false);
    const placements = buildRackFleetLayout([makeRack(0), makeRack(1)]);
    const validPayload = buildRoomBlueprintJson({ room: buildDataCenterRoomModel(placements), placements, analysisMode: 'physical', layers: { trays: true } });
    const ok = parseAndValidateRoomBlueprintJson(JSON.stringify(validPayload), { existingCmdbRackIds: ['rack-0'] });
    expect(ok.valid).toBe(true);
    expect(ok.warnings.some((w) => w.includes('rack-0'))).toBe(true);
    expect(parseAndValidateRoomBlueprintJson(JSON.stringify({ ...validPayload, unit: 'mm' })).valid).toBe(false);
    expect(parseAndValidateRoomBlueprintJson(JSON.stringify({ ...validPayload, bounds: { ...validPayload.bounds, width: -5 } })).valid).toBe(false);
    const hijackRes = parseAndValidateRoomBlueprintJson(JSON.stringify({ ...validPayload, customModels: [{ id: 'rack-0', name: 'hijack.glb', position: [0, 0, 0], rotationY: 0, scale: 1, sizeMeters: [0.8, 2.0, 0.9], attachedRackId: null }] }), { existingCmdbRackIds: ['rack-0'] });
    expect(hijackRes.valid).toBe(false);
    expect(hijackRes.errors.some((e) => e.includes('cannot overwrite CMDB ownership'))).toBe(true);
    const importedGroup = new THREE.Group();
    importedGroup.userData = { rack_id: 'rack-0', ownerId: 'admin', benignTag: 'ok' };
    const mesh = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), new THREE.MeshStandardMaterial());
    mesh.userData = { asset_id: 'asset-99', isAuthoritative: true, vendor: 'Custom' };
    importedGroup.add(mesh);
    expect(stripProtectedCmdbMetadata(importedGroup)).toBe(4);
    expect(importedGroup.userData.rack_id).toBeUndefined();
    expect(importedGroup.userData.ownerId).toBeUndefined();
    expect(importedGroup.userData.entitySource).toBe('imported_glb');
    expect(importedGroup.userData.benignTag).toBe('ok');
    expect(mesh.userData.asset_id).toBeUndefined();
    expect(mesh.userData.isAuthoritative).toBeUndefined();
    expect(mesh.userData.entitySource).toBe('imported_glb');
    mesh.geometry.dispose();
    (mesh.material as THREE.Material).dispose();
  });

  it('ROOM-016: enforces scope and simulation isolation on blueprint JSON and 3D scene exports', () => {
    const allPlacements = buildRackFleetLayout([...[0, 1, 2].map(makeRack), ...createSimulationRacks(2, 'scope')]);
    const scopedPayload = buildRoomBlueprintJson({
      room: buildDataCenterRoomModel(allPlacements), placements: allPlacements, analysisMode: 'standard', layers: { trays: true },
      interRackLinks: [{ id: 'l-in', sourceRackId: 'rack-0', targetRackId: 'rack-1', linkCount: 2, label: '2 LLDP' }, { id: 'l-out', sourceRackId: 'rack-0', targetRackId: 'rack-2', linkCount: 1, label: '1 LLDP' }],
      scope: { roomId: 'room-a1', roomName: 'A1', allowedRackIds: ['rack-0', 'rack-1'] },
    });
    expect(scopedPayload.unit).toBe('m');
    expect(scopedPayload.racks.map((r) => r.id)).toEqual(['rack-0', 'rack-1']);
    expect(scopedPayload.interRackLinks.map((l) => l.id)).toEqual(['l-in']);
    expect(scopedPayload.exportScope?.roomId).toBe('room-a1');
    expect(scopedPayload.exportScope?.isSimulation).toBe(false);
    const root = new THREE.Group();
    const geo = new THREE.BoxGeometry(1, 1, 1);
    const mat = new THREE.MeshStandardMaterial();
    [['room_a1_rack', { roomId: 'room-a1' }], ['room_b2_rack', { roomId: 'room-b2' }], ['sim_rack', { roomId: 'room-a1', isSimulation: true }]].forEach(([name, userData]) => {
      const mesh = new THREE.Mesh(geo, mat);
      mesh.name = name as string;
      mesh.userData = userData as Record<string, unknown>;
      root.add(mesh);
    });
    const { group, dispose } = buildExportableSceneGroup(root, { allowedRoomId: 'room-a1', excludeSimulation: true });
    try { expect(group.children.map((c) => c.name)).toEqual(['room_a1_rack']); }
    finally { dispose(); geo.dispose(); mat.dispose(); }
  });
});
