import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { mergeGeometries, mergeVertices } from 'three/examples/jsm/utils/BufferGeometryUtils.js';

export const U_M = 0.04445;

// ---------------------------------------------------------------------------
// Minimal deterministic binary glTF 2.0 (.glb) writer (zero browser DOM deps)
// ---------------------------------------------------------------------------
function exportSceneToGlbBuffer(materialsList, meshDefs, { beforeSerialize } = {}) {
  const bufferChunks = [];
  let byteOffset = 0;
  const bufferViews = [];
  const accessors = [];
  const meshes = [];
  const nodes = [];

  const align4 = (len) => (4 - (len % 4)) % 4;
  const pushTypedArray = (arr, target) => {
    const buf = Buffer.from(arr.buffer, arr.byteOffset, arr.byteLength);
    const pad = align4(buf.length);
    bufferChunks.push(buf);
    if (pad > 0) bufferChunks.push(Buffer.alloc(pad));
    const viewIndex = bufferViews.length;
    bufferViews.push({
      buffer: 0,
      byteOffset,
      byteLength: buf.length,
      ...(target ? { target } : {}),
    });
    byteOffset += buf.length + pad;
    return viewIndex;
  };

  const gltfMaterials = materialsList.map((m) => ({
    name: m.name,
    doubleSided: Boolean(m.doubleSided),
    ...(m.alphaBlend ? { alphaMode: 'BLEND' } : {}),
    ...(m.emissive ? { emissiveFactor: m.emissive } : {}),
    pbrMetallicRoughness: {
      baseColorFactor: m.baseColor,
      metallicFactor: m.metallic ?? 0.5,
      roughnessFactor: m.roughness ?? 0.5,
    },
  }));

  for (const def of meshDefs) {
    const geo = def.geometry;
    if (!geo.hasAttribute('normal')) geo.computeVertexNormals();
    const posAttr = geo.getAttribute('position');
    const normAttr = geo.getAttribute('normal');
    const posArr = new Float32Array(posAttr.array);
    const normArr = new Float32Array(normAttr.array);

    const min = [Infinity, Infinity, Infinity];
    const max = [-Infinity, -Infinity, -Infinity];
    for (let i = 0; i < posArr.length; i += 3) {
      for (let k = 0; k < 3; k++) {
        const v = posArr[i + k];
        if (v < min[k]) min[k] = v;
        if (v > max[k]) max[k] = v;
      }
    }

    const posView = pushTypedArray(posArr, 34962);
    const posAcc = accessors.length;
    accessors.push({
      bufferView: posView,
      componentType: 5126,
      count: posAttr.count,
      type: 'VEC3',
      min,
      max,
    });

    const normView = pushTypedArray(normArr, 34962);
    const normAcc = accessors.length;
    accessors.push({
      bufferView: normView,
      componentType: 5126,
      count: normAttr.count,
      type: 'VEC3',
    });

    let idxAcc;
    if (geo.index) {
      const useU32 = posAttr.count > 65535;
      const idxArr = useU32 ? new Uint32Array(geo.index.array) : new Uint16Array(geo.index.array);
      const idxView = pushTypedArray(idxArr, 34963);
      idxAcc = accessors.length;
      accessors.push({
        bufferView: idxView,
        componentType: useU32 ? 5125 : 5123,
        count: idxArr.length,
        type: 'SCALAR',
      });
    }

    const meshIdx = meshes.length;
    meshes.push({
      name: def.name,
      primitives: [
        {
          attributes: { POSITION: posAcc, NORMAL: normAcc },
          ...(idxAcc !== undefined ? { indices: idxAcc } : {}),
          material: def.materialIndex,
        },
      ],
    });

    const nodeIdx = nodes.length;
    nodes.push({
      name: def.name,
      mesh: meshIdx,
      ...(def.translation ? { translation: def.translation } : {}),
      ...(def.extras ? { extras: def.extras } : {}),
    });
  }

  const rootNodeIdx = nodes.length;
  nodes.push({
    name: 'RACKVISION_V2_ROOT',
    children: nodes.map((_, i) => i),
    extras: { rackvision_spec: 'v2_yup_merged' },
  });

  const binBuffer = Buffer.concat(bufferChunks);
  const gltfJson = {
    asset: { version: '2.0', generator: 'Nexora RackVision v2 PBR Builder' },
    scene: 0,
    scenes: [{ name: 'Scene', nodes: [rootNodeIdx] }],
    nodes,
    meshes,
    materials: gltfMaterials,
    accessors,
    bufferViews,
    buffers: [{ byteLength: binBuffer.length }],
  };

  beforeSerialize?.(gltfJson);
  const jsonStr = JSON.stringify(gltfJson);
  const jsonBuf = Buffer.from(jsonStr, 'utf8');
  const jsonPad = align4(jsonBuf.length);
  const jsonChunk = jsonPad > 0 ? Buffer.concat([jsonBuf, Buffer.alloc(jsonPad, 0x20)]) : jsonBuf;

  const binPad = align4(binBuffer.length);
  const binChunk = binPad > 0 ? Buffer.concat([binBuffer, Buffer.alloc(binPad, 0x00)]) : binBuffer;

  const totalLength = 12 + 8 + jsonChunk.length + 8 + binChunk.length;
  const header = Buffer.alloc(12);
  header.writeUInt32LE(0x46546c67, 0); // 'glTF'
  header.writeUInt32LE(2, 4);
  header.writeUInt32LE(totalLength, 8);

  const jsonHeader = Buffer.alloc(8);
  jsonHeader.writeUInt32LE(jsonChunk.length, 0);
  jsonHeader.writeUInt32LE(0x4e4f534a, 4); // 'JSON'

  const binHeader = Buffer.alloc(8);
  binHeader.writeUInt32LE(binChunk.length, 0);
  binHeader.writeUInt32LE(0x004e4942, 4); // 'BIN\0'

  return Buffer.concat([header, jsonHeader, jsonChunk, binHeader, binChunk]);
}

export function hexToRgba(hex, alpha = 1) {
  const c = new THREE.Color(hex);
  return [Number(c.r.toFixed(4)), Number(c.g.toFixed(4)), Number(c.b.toFixed(4)), alpha];
}

export function box(w, h, d, x = 0, y = 0, z = 0) {
  const g = new THREE.BoxGeometry(w, h, d);
  if (x !== 0 || y !== 0 || z !== 0) g.translate(x, y, z);
  return g;
}

export function cyl(rt, rb, h, segs, x = 0, y = 0, z = 0, rotX = 0, rotZ = 0) {
  const g = new THREE.CylinderGeometry(rt, rb, h, segs);
  if (rotX) g.rotateX(rotX);
  if (rotZ) g.rotateZ(rotZ);
  if (x !== 0 || y !== 0 || z !== 0) g.translate(x, y, z);
  return g;
}

export class BatchBuilder {
  constructor() {
    this.materials = [];
    this.matMap = new Map();
    this.buckets = new Map();
    this.standaloneNodes = [];
  }

  mat(name, hex, metallic = 0.6, roughness = 0.38, extra = {}) {
    if (this.matMap.has(name)) return this.matMap.get(name);
    const idx = this.materials.length;
    this.materials.push({
      name,
      baseColor: hexToRgba(hex, extra.alpha ?? 1),
      metallic,
      roughness,
      doubleSided: extra.doubleSided ?? false,
      alphaBlend: extra.alphaBlend ?? false,
      emissive: extra.emissive ?? undefined,
    });
    this.matMap.set(name, idx);
    this.buckets.set(idx, []);
    return idx;
  }

  add(matIdx, geometry) {
    // Strip UVs so mergeGeometries never mismatches attributes across primitives
    if (geometry.getAttribute('uv')) geometry.deleteAttribute('uv');
    this.buckets.get(matIdx).push(geometry.index ? geometry : mergeVertices(geometry, 1e-7));
  }

  addNode(name, matIdx, geometry, translation = undefined, extras = undefined) {
    if (geometry.getAttribute('uv')) geometry.deleteAttribute('uv');
    this.standaloneNodes.push({ name, materialIndex: matIdx, geometry, translation, extras });
  }

  toGlb(options) {
    const meshDefs = [];
    for (const [matIdx, geos] of this.buckets.entries()) {
      if (!geos.length) continue;
      const merged = geos.length === 1 ? geos[0] : mergeGeometries(geos, false);
      meshDefs.push({
        name: `BATCH_${this.materials[matIdx].name}`,
        materialIndex: matIdx,
        geometry: merged,
      });
    }
    for (const node of this.standaloneNodes) {
      meshDefs.push(node);
    }
    return exportSceneToGlbBuffer(this.materials, meshDefs, options);
  }
}

/** Weld the UV seams, preserving the analytic normals across the fillets. */
export function rounded(w, h, d, x, y, z, radius = Math.min(w, h, d) * 0.12) {
  const g = new RoundedBoxGeometry(w, h, d, 1, Math.min(radius, Math.min(w, h, d) * 0.49));
  g.deleteAttribute('uv');
  return mergeVertices(g, 1e-7).translate(x, y, z);
}
