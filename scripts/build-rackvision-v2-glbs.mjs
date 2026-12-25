/**
 * Rebuild the browser library and the local modelling mirror. All dimensions in metres.
 * RackVision uses +Y up, +Z front. The modular demo retains its +Z up assembly space.
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { buildingAssets } from './rackvision/building.mjs';
import { facilityAssets } from './rackvision/facilities.mjs';
import { deviceAssets } from './rackvision/devices.mjs';
import { modularAssets } from './rackvision/modular.mjs';

const root = fileURLToPath(new URL('../', import.meta.url));
const library = path.join(root, 'public/assets/3d');
const mirror = path.join(root, 'assets/build/glb');
const check = process.argv.includes('--check');
const assets = [...buildingAssets, ...facilityAssets, ...deviceAssets, ...modularAssets];
const files = new Set(assets.map(([name]) => name));
if (files.size !== assets.length) throw new Error('Duplicate GLB filename');
const loader = new GLTFLoader();
const built = new Map();
for (const [name, build] of assets) {
  const data = build();
  const gltf = await loader.parseAsync(data.buffer.slice(data.byteOffset, data.byteOffset + data.byteLength), '');
  let triangles = 0;
  gltf.scene.traverse(node => {
    if (!node.isMesh) return;
    const { attributes, index } = node.geometry;
    for (const attr of [attributes.position, attributes.normal]) {
      if (!attr?.array.every(Number.isFinite)) throw new Error(`${name}: invalid geometry on ${node.name}`);
    }
    triangles += (index ?? attributes.position).count / 3;
  });
  if (!triangles || !Number.isInteger(triangles)) throw new Error(`${name}: invalid triangle count`);
  built.set(name, data);
  console.log(`${name.padEnd(49)} ${triangles} triangles, ${(data.length / 1024).toFixed(1)} KiB`);
}

if (check) {
  for (const name of fs.readdirSync(library, {recursive: true})) {
    if (name.endsWith('.glb') && !files.has(name.replaceAll('\\', '/'))) throw new Error(`Missing builder for ${name}`);
  }
}
for (const [name, data] of built) {
  if (check) {
    if (!data.equals(fs.readFileSync(path.join(library, name)))) throw new Error(`Stale GLB: ${name}`);
    continue;
  }
  for (const dir of [library, mirror]) {
    const dest = path.join(dir, name);
    fs.mkdirSync(path.dirname(dest), {recursive: true});
    if (!fs.existsSync(dest) || !data.equals(fs.readFileSync(dest))) fs.writeFileSync(dest, data);
  }
}
console.log(`${check ? 'Checked' : 'Built'} ${files.size} GLB files.`);
