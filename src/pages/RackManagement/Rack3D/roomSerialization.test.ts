import * as THREE from 'three';
import { describe, expect, it } from 'vitest';
import { RackSummary } from '../types';
import { buildDataCenterRoomModel, buildRackFleetLayout } from './fleetLayout';
import { createSimulationRacks } from './roomMetrics';
import {
  buildExportableSceneGroup,
  buildRoomBlueprintJson,
  GLB_CHUNK_JSON_UINT32,
  GLB_MAGIC_UINT32,
  ImportedGlbAsset,
  parseAndValidateRoomBlueprintJson,
  stripProtectedCmdbMetadata,
  validateGlbBuffer,
} from './roomSerialization';

const makeRack = (index: number): RackSummary => ({
  id: `rack-${index}`,
  name: `R-${String(index).padStart(3, '0')}`,
  datacenter: 'DC-A',
  floor: '1F',
  room: 'Room-1',
  row: String.fromCharCode(65 + (Math.floor(index / 20) % 20)),
  total_u: 42,
  description: '',
  status: 'active',
  created_at: '2026-08-28T00:00:00Z',
  updated_at: '2026-08-28T00:00:00Z',
  site_label: 'DC-A',
  device_count: 8,
  front_used: 8,
  rear_used: 0,
  used_u: 8,
  available_u: 34,
  u_utilization_pct: 19,
  power_used_watts: 1200,
  power_utilization_pct: 24,
  monitored_device_count: 8,
  healthy_device_count: 8,
  offline_device_count: 0,
  unknown_monitoring_device_count: 0,
  unlinked_asset_count: 0,
  unmonitored_device_count: 0,
  invalid_device_count: 0,
  health_status: 'healthy',
  data_quality_status: 'complete',
});

describe('roomSerialization', () => {
  it('builds a clean JSON-serializable Data Center Hall blueprint payload', () => {
    const placements = buildRackFleetLayout([makeRack(0), makeRack(1), makeRack(20), makeRack(21)]);
    const room = buildDataCenterRoomModel(placements);
    const customModel: ImportedGlbAsset = {
      id: 'glb-test-1',
      name: 'vendor-ups.glb',
      object: new THREE.Group(),
      position: [1.2, 0, -2.4],
      rotationY: Math.PI / 2,
      scale: 1,
      sizeMeters: [0.8, 2.0, 0.9],
      attachedRackId: 'rack-0',
    };

    const payload = buildRoomBlueprintJson({
      room,
      placements,
      analysisMode: 'physical',
      layers: { trays: true, cooling: true, odf: true, containment: true, airflow: true, architecture: true, fireMep: true },
      interRackLinks: [{ id: 'l1', sourceRackId: 'rack-0', targetRackId: 'rack-1', linkCount: 4, label: '4 LLDP' }],
      customModels: [customModel],
    });

    const roundTrip = JSON.parse(JSON.stringify(payload));
    expect(roundTrip.schema).toBe('nexora.datacenter3d.blueprint/v1');
    expect(roundTrip.standards).toContain('GB 50174-2017');
    expect(roundTrip.racks).toHaveLength(4);
    expect(roundTrip.infrastructure.upsUnits).toHaveLength(2);
    expect(roundTrip.infrastructure.batteryUnits).toHaveLength(2);
    expect(roundTrip.infrastructure.cracUnits.length).toBeGreaterThanOrEqual(4);
    expect(roundTrip.coldAisles).toHaveLength(1);
    expect(roundTrip.customModels).toEqual([
      {
        id: 'glb-test-1',
        name: 'vendor-ups.glb',
        position: [1.2, 0, -2.4],
        rotationY: Math.PI / 2,
        scale: 1,
        sizeMeters: [0.8, 2.0, 0.9],
        attachedRackId: 'rack-0',
      },
    ]);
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
    // Instance 0: visible cyan
    dummy.position.set(0, 1, 0);
    dummy.scale.set(0.8, 2, 0.96);
    dummy.updateMatrix();
    inst.setMatrixAt(0, dummy.matrix);
    inst.setColorAt(0, new THREE.Color('#22d3ee'));
    // Instance 1: zero-scale hidden (must be skipped)
    dummy.position.set(0, 0, 0);
    dummy.scale.set(0, 0, 0);
    dummy.updateMatrix();
    inst.setMatrixAt(1, dummy.matrix);
    inst.setColorAt(1, new THREE.Color('#000000'));
    // Instance 2: visible amber
    dummy.position.set(0.84, 1, 0);
    dummy.scale.set(0.8, 2, 0.96);
    dummy.updateMatrix();
    inst.setMatrixAt(2, dummy.matrix);
    inst.setColorAt(2, new THREE.Color('#f59e0b'));
    root.add(inst);

    const excludedGroup = new THREE.Group();
    excludedGroup.userData = { excludeFromExport: true };
    excludedGroup.add(new THREE.Mesh(geo, mat));
    root.add(excludedGroup);

    const { group, dispose } = buildExportableSceneGroup(root);
    try {
      expect(group.children).toHaveLength(3);
      expect(group.children.map(c => c.name)).toEqual(['floor_slab', 'rack_hull_0', 'rack_hull_2']);

      const rack0Mat = (group.children[1] as THREE.Mesh).material as THREE.MeshStandardMaterial;
      const rack2Mat = (group.children[2] as THREE.Mesh).material as THREE.MeshStandardMaterial;
      expect(rack0Mat.color.getHexString()).not.toBe(rack2Mat.color.getHexString());

      const jsonObj = group.toJSON() as { object?: unknown; geometries?: unknown[] };
      expect(jsonObj.object).toBeDefined();
      expect(jsonObj.geometries.length).toBeGreaterThanOrEqual(1);
    } finally {
      dispose();
      geo.dispose();
      mat.dispose();
    }
  });

  it('ROOM-016: validates GLB binary header, magic, version, chunk type, and size limits', () => {
    // Build a minimal valid GLB header + JSON chunk
    const jsonBytes = new TextEncoder().encode('{"asset":{"version":"2.0"}}');
    const paddedLen = Math.ceil(jsonBytes.byteLength / 4) * 4;
    const totalLen = 12 + 8 + paddedLen;
    const validBuf = new ArrayBuffer(totalLen);
    const view = new DataView(validBuf);
    view.setUint32(0, GLB_MAGIC_UINT32, true);
    view.setUint32(4, 2, true);
    view.setUint32(8, totalLen, true);
    view.setUint32(12, paddedLen, true);
    view.setUint32(16, GLB_CHUNK_JSON_UINT32, true);
    new Uint8Array(validBuf, 20).set(jsonBytes);

    expect(validateGlbBuffer(validBuf).valid).toBe(true);
    expect(validateGlbBuffer(validBuf, { maxBytes: 16 }).valid).toBe(false);

    // Reject empty and truncated buffers
    expect(validateGlbBuffer(new ArrayBuffer(0)).valid).toBe(false);
    expect(validateGlbBuffer(new ArrayBuffer(12)).valid).toBe(false);

    // Reject corrupted magic header & wrong version & mismatched byte length
    const badMagic = validBuf.slice(0);
    new DataView(badMagic).setUint32(0, 0xdeadbeef, true);
    expect(validateGlbBuffer(badMagic).valid).toBe(false);

    const badVersion = validBuf.slice(0);
    new DataView(badVersion).setUint32(4, 1, true);
    expect(validateGlbBuffer(badVersion).valid).toBe(false);

    const badLength = validBuf.slice(0);
    new DataView(badLength).setUint32(8, totalLen + 128, true);
    expect(validateGlbBuffer(badLength).valid).toBe(false);
  });

  it('ROOM-016: rejects malformed JSON, invalid dimensions/units, and prevents CMDB ownership hijacking', () => {
    expect(parseAndValidateRoomBlueprintJson('{corrupt json').valid).toBe(false);
    expect(parseAndValidateRoomBlueprintJson('').valid).toBe(false);

    const placements = buildRackFleetLayout([makeRack(0), makeRack(1)]);
    const room = buildDataCenterRoomModel(placements);
    const validPayload = buildRoomBlueprintJson({
      room,
      placements,
      analysisMode: 'physical',
      layers: { trays: true },
    });

    const ok = parseAndValidateRoomBlueprintJson(JSON.stringify(validPayload), {
      existingCmdbRackIds: ['rack-0'],
    });
    expect(ok.valid).toBe(true);
    expect(ok.warnings.some((w) => w.includes('rack-0'))).toBe(true);

    // Reject non-meter units
    const wrongUnit = { ...validPayload, unit: 'mm' };
    expect(parseAndValidateRoomBlueprintJson(JSON.stringify(wrongUnit)).valid).toBe(false);

    // Reject negative / invalid dimensions
    const badBounds = { ...validPayload, bounds: { ...validPayload.bounds, width: -5 } };
    expect(parseAndValidateRoomBlueprintJson(JSON.stringify(badBounds)).valid).toBe(false);

    // Reject customModel trying to hijack an existing CMDB rack ID
    const hijackPayload = {
      ...validPayload,
      customModels: [
        {
          id: 'rack-0',
          name: 'hijack.glb',
          position: [0, 0, 0],
          rotationY: 0,
          scale: 1,
          sizeMeters: [0.8, 2.0, 0.9],
          attachedRackId: null,
        },
      ],
    };
    const hijackRes = parseAndValidateRoomBlueprintJson(JSON.stringify(hijackPayload), {
      existingCmdbRackIds: ['rack-0'],
    });
    expect(hijackRes.valid).toBe(false);
    expect(hijackRes.errors.some((e) => e.includes('cannot overwrite CMDB ownership'))).toBe(true);

    // Strip protected CMDB metadata from imported Three.js GLB scene graph
    const importedGroup = new THREE.Group();
    importedGroup.userData = { rack_id: 'rack-0', ownerId: 'admin', benignTag: 'ok' };
    const mesh = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 1), new THREE.MeshStandardMaterial());
    mesh.userData = { asset_id: 'asset-99', isAuthoritative: true, vendor: 'Custom' };
    importedGroup.add(mesh);

    const stripped = stripProtectedCmdbMetadata(importedGroup);
    expect(stripped).toBe(4);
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
    const prodRacks = [makeRack(0), makeRack(1), makeRack(2)];
    const simRacks = createSimulationRacks(2, 'scope');
    const allPlacements = buildRackFleetLayout([...prodRacks, ...simRacks]);
    const room = buildDataCenterRoomModel(allPlacements);

    const scopedPayload = buildRoomBlueprintJson({
      room,
      placements: allPlacements,
      analysisMode: 'standard',
      layers: { trays: true },
      interRackLinks: [
        { id: 'l-in', sourceRackId: 'rack-0', targetRackId: 'rack-1', linkCount: 2, label: '2 LLDP' },
        { id: 'l-out', sourceRackId: 'rack-0', targetRackId: 'rack-2', linkCount: 1, label: '1 LLDP' },
      ],
      scope: {
        roomId: 'room-a1',
        roomName: 'A1',
        allowedRackIds: ['rack-0', 'rack-1'],
      },
    });

    expect(scopedPayload.unit).toBe('m');
    expect(scopedPayload.racks.map((r) => r.id)).toEqual(['rack-0', 'rack-1']);
    expect(scopedPayload.interRackLinks.map((l) => l.id)).toEqual(['l-in']);
    expect(scopedPayload.exportScope?.roomId).toBe('room-a1');
    expect(scopedPayload.exportScope?.isSimulation).toBe(false);

    // Scene export enforces allowedRoomId and excludeSimulation
    const root = new THREE.Group();
    const geo = new THREE.BoxGeometry(1, 1, 1);
    const mat = new THREE.MeshStandardMaterial();
    const inRoomMesh = new THREE.Mesh(geo, mat);
    inRoomMesh.name = 'room_a1_rack';
    inRoomMesh.userData = { roomId: 'room-a1' };
    const otherRoomMesh = new THREE.Mesh(geo, mat);
    otherRoomMesh.name = 'room_b2_rack';
    otherRoomMesh.userData = { roomId: 'room-b2' };
    const simMesh = new THREE.Mesh(geo, mat);
    simMesh.name = 'sim_rack';
    simMesh.userData = { roomId: 'room-a1', isSimulation: true };
    root.add(inRoomMesh, otherRoomMesh, simMesh);

    const { group, dispose } = buildExportableSceneGroup(root, {
      allowedRoomId: 'room-a1',
      excludeSimulation: true,
    });
    try {
      expect(group.children.map((c) => c.name)).toEqual(['room_a1_rack']);
    } finally {
      dispose();
      geo.dispose();
      mat.dispose();
    }
  });
});
