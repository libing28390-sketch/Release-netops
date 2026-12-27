import * as THREE from 'three';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';

type Point = [number, number, number];
const graphite = '#24313c', alloy = '#95a6b4', recess = '#0b131c';

// Keep repeated hardware in one mesh per assembly, independent of rack count.
function assembly() {
  const parts: THREE.BufferGeometry[] = [];
  function box(color: string, size: Point, position: Point) {
    const g = new THREE.BoxGeometry(...size).translate(...position);
    const tint = new THREE.Color(color);
    const colors = new Float32Array(g.attributes.position.count * 3);
    for (let i = 0; i < colors.length; i += 3) tint.toArray(colors, i);
    g.setAttribute('color', new THREE.BufferAttribute(colors, 3));
    parts.push(g);
  }
  return { box, build: () => mergeGeometries(parts, false) };
}

export function cabinetHardware() {
  const { box, build } = assembly();
  for (const s of [-1, 1]) {
    // Front and rear hinge stiles, kick plates and top brush-entry plates.
    for (const face of [-1, 1]) {
      box(graphite, [.036, 1.93, .035], [s * .386, 0, face * .486]);
      box('#53616f', [.006, 1.88, .008], [s * .377, 0, face * .505]);
      box(recess, [.051, .049, .033], [s * .367, -.965, face * .486]);
    }
    box(graphite, [.684, .012, .216], [0, 1.005, s * .306]);
    for (let j = 0; j < 7; j++) {
      box(recess, [.537, .006, .012], [0, 1.013, s * (.226 + .026 * j)]);
    }
    for (const x of [-.31, .31]) box(alloy, [.012, .006, .013], [x, 1.014, s * .305]);
    // Folded side panel edges and latches.
    for (const z of [-.418, .418]) box(graphite, [.006, 1.86, .014], [s * .411, 0, z]);
    for (const y of [-.92, .0, .92]) box(graphite, [.007, .013, .84], [s * .411, y, 0]);
    for (const y of [-.107, .814]) box(recess, [.011, .042, .12], [s * .412, y, 0]);
  }
  box(graphite, [.021, 1.85, .025], [0, 0, -.492]);
  for (const [x, face] of [[-.323, 1], [.036, -1]]) {
    box(recess, [.058, .307, .04], [x, .012, face * .503]);
    box(alloy, [.018, .196, .037], [x, .033, face * .532]);
    box('#b5bec5', [.019, .019, .009], [x, -.102, face * .526]);
  }
  return build();
}

export function aisleHardware(span: number, width: number, height: number) {
  const { box, build } = assembly();
  const bays = Math.max(1, Math.min(64, Math.round(span / 1.2)));
  for (let i = 0; i <= bays; i++) {
    const x = span * (i / bays - .5);
    box(alloy, [.038, .042, width], [x, height + .012, 0]);
  }
  for (const side of [-1, 1]) {
    const x = side * span / 2;
    box(graphite, [.064, .026, width], [x, .025, 0]);
    box('#536b7c', [.042, height - .09, .023], [x, height / 2, 0]);
    box('#bdd1dd', [.023, .028, width - .07], [x + side * .018, 1.22, 0]);
    for (const edge of [-1, 1]) {
      const z = edge * Math.min(.105, width * .165);
      box(alloy, [.021, .46, .024], [x + side * .074, 1, z]);
      for (const y of [.799, 1.201]) box(graphite, [.083, .024, .026], [x + side * .04, y, z]);
      box(graphite, [.088, .14, .076], [x, .077, edge * (width / 2 - .04)]);
    }
  }
  return build();
}

export function tileRepeat(metres: number) {
  return Math.max(1, Math.round(metres / .6));
}

export function rackPoint(center: Point, yaw: number, scale: Point, local: Point): Point {
  const x = local[0] * scale[0], z = local[2] * scale[2];
  return [
    center[0] + Math.cos(yaw) * x + Math.sin(yaw) * z,
    center[1] + local[1] * scale[1],
    center[2] - Math.sin(yaw) * x + Math.cos(yaw) * z,
  ];
}

export const MAX_DETAIL_RACKS = 32;

export function nearbyCabinets(placements: readonly { position: Point }[], eye: THREE.Vector3) {
  if (placements.length <= MAX_DETAIL_RACKS) return placements.map((_, i) => i);
  if (eye.y > 16) return [];
  const near: { index: number; distance: number }[] = [];
  for (let index = 0; index < placements.length; index++) {
    const [x, y, z] = placements[index].position;
    const distance = (x - eye.x) ** 2 + (y - eye.y) ** 2 + (z - eye.z) ** 2;
    if (distance <= 100) near.push({ index, distance });
  }
  return near.sort((a, b) => a.distance - b.distance).slice(0, MAX_DETAIL_RACKS).map(item => item.index);
}
