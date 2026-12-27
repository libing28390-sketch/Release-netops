import * as THREE from 'three';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';

/** Unit-diameter fan and protective grille, one draw batch at either scale. */
export function createRoofFan() {
  const parts: THREE.BufferGeometry[] = [];
  function add(geometry: THREE.BufferGeometry, color: string) {
    const rgb = new THREE.Color(color);
    const colors = new Float32Array(geometry.getAttribute('position').count * 3);
    for (let i = 0; i < colors.length; i += 3) rgb.toArray(colors, i);
    geometry.setAttribute('color', new THREE.BufferAttribute(colors, 3));
    parts.push(geometry);
  }
  add(new THREE.CylinderGeometry(.5, .5, .034, 32), '#132733');
  for (let i = 0; i < 9; i++) {
    add(new THREE.BoxGeometry(.32, .019, .105).rotateY(.37).translate(.26, .029, 0)
      .rotateY(i * Math.PI * 2 / 9), '#667f8b');
  }
  add(new THREE.CylinderGeometry(.103, .119, .062, 16).translate(0, .045, 0), '#b0bdc3');
  for (const r of [.17, .25, .33, .41, .48]) {
    add(new THREE.TorusGeometry(r, r === .48 ? .017 : .006, 4, 32)
      .rotateX(Math.PI / 2).translate(0, .067, 0), '#a1b4bf');
  }
  for (const angle of [0, Math.PI / 2]) {
    add(new THREE.BoxGeometry(.95, .014, .018).rotateY(angle).translate(0, .078, 0), '#a1b4bf');
  }
  return mergeGeometries(parts, false);
}
