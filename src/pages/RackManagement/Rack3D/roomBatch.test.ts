import * as THREE from 'three';
import { describe, expect, it } from 'vitest';
import { calculateRoomCameraPose, roomCameraRange } from './CameraController';
import { facilityMatrix, groupFacilities } from './FacilityBatch';
import { buildTrayInstances } from './DataCenterRoomScene';
import { MAX_DETAIL_RACKS, nearbyCabinets } from './roomDetail';
import type { DataCenterEquipmentPlacement } from './fleetLayout';

const unit: DataCenterEquipmentPlacement = {
  id: 'cooling-1', label: 'generic', sublabel: '', kind: 'crac', cracRole: 'inrow',
  position: [5, 1.2, -4], rotationY: Math.PI / 2, width: .9, depth: 1.4, height: 2.4,
};

describe('high density room batches', () => {
  it('keeps per-model picking order when vendors and types are interleaved', () => {
    const group = groupFacilities([unit, { ...unit, id: 'ups', kind: 'ups' },
      { ...unit, id: 'cooling-2' }, { ...unit, id: 'brand', label: 'huawei' }]);
    expect(group.size).toBe(3);
    expect([...group.values()][0].map(p => p.id)).toEqual(['cooling-1', 'cooling-2']);
    expect(groupFacilities([]).size).toBe(0);
  });

  it('places the source floor origin under the unit and rotates scaled local offsets', () => {
    const transform = facilityMatrix(unit);
    expect(new THREE.Vector3().applyMatrix4(transform).toArray()).toEqual([5, 0, -4]);
    const corner = new THREE.Vector3(.3, 2, .5).applyMatrix4(transform);
    expect(corner.x).toBeCloseTo(5.7);
    expect(corner.y).toBeCloseTo(2.4);
    expect(corner.z).toBeCloseTo(-4.45);
  });

  it('keeps both power feeds and both fiber strands on perpendicular routes', () => {
    const batch = buildTrayInstances([
      { id: 'a', kind: 'power', start: [0, 2, 1], end: [6, 2, 1], width: .4 },
      { id: 'b', kind: 'fiber', start: [4, 3, 0], end: [4, 3, 8], width: .3 },
    ]);
    expect(batch.feeds).toHaveLength(2);
    expect(batch.rails.map(b => b.position[2])).toEqual([1.2, .8]);
    expect(batch.bundles).toHaveLength(2);
    expect(batch.fiber[0].position).toEqual([4, 2.96, 4]);
    expect(batch.rails[0].yaw).toBeCloseTo(Math.PI / 2);
  });

  it('bounds close-up hardware and switches the active set when the camera moves', () => {
    const row = Array.from({length: 1000}, (_, i) => ({position: [i % 50, 1, Math.floor(i / 50)] as [number,number,number]}));
    expect(nearbyCabinets(row, new THREE.Vector3(10, 40, 10))).toEqual([]);
    const near = nearbyCabinets(row, new THREE.Vector3(48, 1, 19));
    expect(near).toHaveLength(MAX_DETAIL_RACKS);
    expect(near[0]).toBe(998);
    expect(near).not.toContain(0);
    expect(nearbyCabinets(row, new THREE.Vector3(0, 1, 0))[0]).toBe(0);
  });
});

describe('full hall framing', () => {
  it.each(['cutaway', 'top', 'section', 'trays'] as const)('fits all corners in %s without clipping', preset => {
    const room = { centerX: 12, centerZ: 206, minX: 0, maxX: 24, minZ: 0, maxZ: 412, width: 24, depth: 412, ceilingY: 4.25 };
    for (const aspect of [.35, 1, 16 / 9]) {
      const pose = calculateRoomCameraPose(room, preset, aspect, { lowFovMode: true });
      const range = roomCameraRange(room.depth);
      expect(pose.distance).toBeLessThan(range.maxDistance);
      const camera = new THREE.PerspectiveCamera(pose.fov, aspect, .05, range.far);
      camera.position.set(...pose.position);
      camera.lookAt(...pose.target);
      camera.updateMatrixWorld();
      for (const x of [0, 24]) for (const z of [0, 412]) for (const y of [0, 4.25]) {
        const screen = new THREE.Vector3(x, y, z).project(camera);
        expect(Math.max(Math.abs(screen.x), Math.abs(screen.y), Math.abs(screen.z))).toBeLessThan(1);
      }
    }
  });
});
